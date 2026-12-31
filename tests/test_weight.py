"""Tests for weight.py, the `nanuk weight` command and the weigh-in of the web app. Invented data, no scale."""

import http.client
import json
import os
import tempfile
import threading
import unittest
import zipfile
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, datetime, timedelta
from io import StringIO
from pathlib import Path
from unittest import mock

from nanuk_sync import backup, cli, data, i18n, scale, web, weight
from nanuk_sync.device import DeviceError
from nanuk_sync.web import App, make_server

SERIAL = "INVENTED001"
OTHER = "INVENTED002"
WHEN = datetime(2026, 3, 1, 7, 0, 0)


def fixed_now(moment: datetime):
    """A stand-in for the datetime class of cli and web: now() is the invented moment."""

    class FixedDatetime:
        @classmethod
        def now(cls):
            return moment

    return FixedDatetime


class StorageTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name) / SERIAL
        i18n.use("en")

    def test_round_trip(self):
        stamp = weight.add(self.root, WHEN, 70.0)
        self.assertEqual(stamp, "20260301T070000")
        self.assertEqual(weight.read(self.root), [{"id": stamp, "time": "2026-03-01T07:00:00", "kg": 70.0}])
        raw = json.loads((self.root / "weight" / f"{stamp}.json").read_text("utf-8"))
        self.assertEqual(raw, {"time": "2026-03-01T07:00:00", "kg": 70.0})

    def test_the_edges_of_the_range_are_accepted_and_just_outside_refused(self):
        self.assertEqual(weight.add(self.root, WHEN, 15), "20260301T070000")
        self.assertEqual(weight.add(self.root, WHEN + timedelta(seconds=1), 300), "20260301T070001")
        for kg in (14.9, 300.1):
            with self.subTest(kg=kg), self.assertRaises(ValueError):
                weight.add(self.root, WHEN + timedelta(seconds=2), kg)
        self.assertEqual([w["kg"] for w in weight.read(self.root)], [15.0, 300.0])

    def test_what_is_not_a_weight_is_refused(self):
        for kg in (float("nan"), float("inf"), float("-inf"), True, "70", None):
            with self.subTest(kg=kg), self.assertRaises(ValueError):
                weight.add(self.root, WHEN, kg)
        self.assertFalse((self.root / "weight").exists())

    def test_the_same_second_twice_gives_two_weigh_ins(self):
        first = weight.add(self.root, WHEN, 70.0)
        second = weight.add(self.root, WHEN, 70.2)
        self.assertEqual((first, second), ("20260301T070000", "20260301T070001"))
        self.assertEqual([w["kg"] for w in weight.read(self.root)], [70.0, 70.2])

    def test_oldest_first(self):
        weight.add(self.root, WHEN + timedelta(days=2), 70.2)
        weight.add(self.root, WHEN, 70.0)
        weight.add(self.root, WHEN + timedelta(days=1), 70.1)
        self.assertEqual(
            [w["id"] for w in weight.read(self.root)],
            ["20260301T070000", "20260302T070000", "20260303T070000"],
        )

    def test_damaged_files_are_ignored_next_to_a_good_one(self):
        stamp = weight.add(self.root, WHEN, 70.0)
        folder = self.root / "weight"
        damaged = {
            "20260301T080000.json": "not json",  # not JSON
            "20260301T090000.json": json.dumps([1, 2]),  # JSON that is a list
            "20260301T100000.json": json.dumps({"kg": 70.0}),  # a missing key
            "20260301T120000.json": '{"time": "2026-03-01T12:00:00", "kg": NaN}',  # not a finite weight
        }
        for name, content in damaged.items():
            (folder / name).write_text(content, "utf-8")
        (folder / "20260301T110000.json").write_bytes(b"\xff\xfe\x00{}")  # bytes that are not UTF-8
        (folder / "notes.json").write_text("{}", "utf-8")  # not the name of a weigh-in
        self.assertEqual([w["id"] for w in weight.read(self.root)], [stamp])

    def test_the_start_date_hides_older_ones_without_deleting(self):
        old = weight.add(self.root, WHEN, 70.0)
        new = weight.add(self.root, WHEN + timedelta(days=9), 70.5)
        data.set_start_date(self.root, date(2026, 3, 5))
        self.assertEqual([w["id"] for w in weight.read(self.root)], [new])
        self.assertTrue((self.root / "weight" / f"{old}.json").exists())  # kept on the computer
        data.set_start_date(self.root, None)
        self.assertEqual([w["id"] for w in weight.read(self.root)], [old, new])

    def test_remove_once_true_then_false(self):
        stamp = weight.add(self.root, WHEN, 70.0)
        self.assertTrue(weight.remove(self.root, stamp))
        self.assertFalse(weight.remove(self.root, stamp))
        self.assertEqual(weight.read(self.root), [])

    def test_an_id_with_a_path_is_refused_and_deletes_nothing(self):
        stamp = weight.add(self.root, WHEN, 70.0)
        outside = self.root / "x.json"  # where "weight/../x.json" would lead
        outside.write_text("keep me", "utf-8")
        for bad in ("../x", "..\\x", "20260301T070000/../x", ""):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                weight.remove(self.root, bad)
        self.assertEqual(outside.read_text("utf-8"), "keep me")
        self.assertEqual([w["id"] for w in weight.read(self.root)], [stamp])

    def test_the_file_is_readable_by_its_owner_only(self):
        stamp = weight.add(self.root, WHEN, 70.0)
        self.assertEqual((self.root / "weight" / f"{stamp}.json").stat().st_mode & 0o777, 0o600)


class BackupTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = Path(directory.name)
        self.enterContext(mock.patch.dict(os.environ, XDG_STATE_HOME=str(self.dir / "state")))
        i18n.use("en")

    def test_weigh_ins_of_two_computers_merge_on_restore_and_nothing_is_overwritten(self):
        here, there = self.dir / "here", self.dir / "there"
        kept = weight.add(here / SERIAL, WHEN, 70.0)
        added = weight.add(here / SERIAL, WHEN + timedelta(hours=1), 70.5)
        weight.add(there / SERIAL, WHEN, 72.0)  # the same second, another weight: it stays as it is
        source = self.dir / "backup.zip"
        self.assertEqual(backup.create(here, source), 2)
        result = backup.restore(source, there)
        self.assertEqual((result.added, result.unchanged, result.kept), (1, 0, 1))
        found = weight.read(there / SERIAL)
        self.assertEqual([w["id"] for w in found], [kept, added])
        self.assertEqual([w["kg"] for w in found], [72.0, 70.5])

    def test_a_device_with_weigh_ins_and_no_copied_day_is_saved_too(self):
        root = self.dir / "data"
        stamp = weight.add(root / SERIAL, WHEN, 70.0)  # no U folder: the watch was never copied
        source = self.dir / "backup.zip"
        self.assertEqual(backup.create(root, source), 1)
        with zipfile.ZipFile(source) as z:
            self.assertIn(f"devices/{SERIAL}/weight/{stamp}.json", z.namelist())
        result = backup.restore(source, self.dir / "new")
        self.assertEqual(result.added, 1)
        self.assertEqual([w["kg"] for w in weight.read(self.dir / "new" / SERIAL)], [70.0])


class CommandTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = Path(directory.name)
        self.root = self.dir / SERIAL
        (self.root / "U").mkdir(parents=True)  # a copied device: the command works in its folder
        i18n.use("en")

    def run_cli(self, *argv):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(["--lang", "en", "--dir", str(self.dir), *argv])
        return code, out.getvalue() + err.getvalue()

    def test_empty_list(self):
        code, out = self.run_cli("weight")
        self.assertEqual(code, 0)
        self.assertIn(i18n.t("cli.weight.none"), out)

    def test_list_with_id_and_signed_difference(self):
        first = weight.add(self.root, WHEN, 70.0)
        weight.add(self.root, WHEN + timedelta(days=1), 70.5)
        weight.add(self.root, WHEN + timedelta(days=2), 70.5)
        weight.add(self.root, WHEN + timedelta(days=3), 70.2)
        code, out = self.run_cli("weight")
        self.assertEqual(code, 0)
        lines = out.strip().split("\n")
        self.assertEqual(len(lines), 4)
        self.assertTrue(lines[0].startswith(f"{first}  2026-03-01 07:00"))
        self.assertIn("70.0 kg", lines[0])
        self.assertNotIn("+", lines[0])  # the first weigh-in has no difference
        self.assertIn("+0.5 kg", lines[1])
        self.assertIn("0.0 kg", lines[2])
        self.assertIn("-0.3 kg", lines[3])

    def test_only_the_last_30_are_listed(self):
        for n in range(35):
            weight.add(self.root, WHEN + timedelta(seconds=n), 70.0 + n * 0.1)
        code, out = self.run_cli("weight")
        self.assertEqual(code, 0)
        lines = out.strip().split("\n")
        self.assertEqual(len(lines), 30)
        self.assertIn("20260301T070005", lines[0])
        self.assertNotIn("20260301T070004", out)

    def test_weigh_keeps_the_weight(self):
        self.enterContext(mock.patch.object(scale, "weigh", lambda seconds: 70.2))
        self.enterContext(mock.patch.object(cli, "datetime", fixed_now(WHEN)))
        code, out = self.run_cli("weight", "--weigh")
        self.assertEqual(code, 0)
        self.assertIn(i18n.t("cli.weight.waiting"), out)
        self.assertIn("70.2 kg kept", out)
        self.assertEqual(weight.read(self.root), [{"id": "20260301T070000", "time": "2026-03-01T07:00:00", "kg": 70.2}])

    def test_nobody_came_keeps_nothing(self):
        self.enterContext(mock.patch.object(scale, "weigh", lambda seconds: None))
        code, out = self.run_cli("weight", "--weigh")
        self.assertEqual(code, 1)
        self.assertIn(i18n.t("error.weight_nobody"), out)
        self.assertEqual(weight.read(self.root), [])
        self.assertFalse((self.root / "weight").exists())

    def test_a_scale_error_is_told(self):
        def broken(seconds):
            raise DeviceError("the scale went away")

        self.enterContext(mock.patch.object(scale, "weigh", broken))
        code, out = self.run_cli("weight", "--weigh")
        self.assertEqual(code, 1)
        self.assertIn("the scale went away", out)
        self.assertEqual(weight.read(self.root), [])

    def test_remove(self):
        stamp = weight.add(self.root, WHEN, 70.0)
        code, out = self.run_cli("weight", "--remove", stamp)
        self.assertEqual(code, 0)
        self.assertIn(i18n.t("cli.weight.removed", id=stamp), out)
        self.assertEqual(weight.read(self.root), [])

    def test_remove_of_an_unknown_id(self):
        code, out = self.run_cli("weight", "--remove", "20260301T070000")
        self.assertEqual(code, 1)
        self.assertIn(i18n.t("error.weight_unknown", id="20260301T070000"), out)

    def test_weigh_and_remove_together_are_refused(self):
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit) as caught:
            cli.main(["--lang", "en", "--dir", str(self.dir), "weight", "--weigh", "--remove", "20260301T070000"])
        self.assertEqual(caught.exception.code, 2)


class FakeScale:
    """Stands in for scale.weigh and scale.paired: it waits on Events, as the test commands.

    weigh() blocks until release is set or stopped() becomes true, then raises error
    when one is set, and otherwise returns kg (None: nobody came).
    """

    def __init__(self):
        self.calls = 0
        self.started = threading.Event()  # set once weigh() has been called
        self.release = threading.Event()  # set by the test to let weigh() answer
        self.kg = 70.0
        self.error = None
        self.is_paired = True

    def weigh(self, seconds, stopped=lambda: False):
        self.calls += 1
        self.started.set()
        while not self.release.wait(0.01):
            if stopped():
                return None
        if self.error is not None:
            raise self.error
        return self.kg

    def paired(self):
        return self.is_paired


class WeighInTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = Path(directory.name)
        i18n.use("en")
        self.app = App(self.dir)
        self.addCleanup(self.app.stop)
        self.fake = FakeScale()
        self.enterContext(mock.patch.object(scale, "weigh", self.fake.weigh))
        self.enterContext(mock.patch.object(scale, "paired", self.fake.paired))
        self.enterContext(mock.patch.object(web, "datetime", fixed_now(WHEN)))

    def start(self, serial=SERIAL):
        """Start a weigh-in and wait until the fake scale is waited on. Return its thread."""
        state = self.app.weigh(serial, {"weigh": True})
        self.assertTrue(state["weighing"]["running"])
        self.assertTrue(self.fake.started.wait(5), "the weigh-in did not reach the scale")
        return self.app._weigh_thread  # white-box: to wait for the weigh-in thread

    def finish(self, thread):
        """Let the fake scale answer, and wait for the weigh-in thread, bounded."""
        self.fake.release.set()
        thread.join(5)
        self.assertFalse(thread.is_alive(), "the weigh-in did not end")

    def test_no_weigh_in_yet(self):
        self.assertEqual(
            self.app.weight(SERIAL),
            {"weights": [], "scale": True, "weighing": {"running": False, "kg": None}},
        )
        self.fake.is_paired = False
        self.assertFalse(self.app.weight(SERIAL)["scale"])

    def test_a_whole_weigh_in_is_stored_once(self):
        thread = self.start()
        self.finish(thread)
        found = self.app.weight(SERIAL)
        self.assertEqual([w["kg"] for w in found["weights"]], [70.0])
        self.assertEqual(found["weights"][0]["time"], "2026-03-01T07:00:00")
        self.assertEqual(found["weighing"], {"running": False, "kg": 70.0})
        self.assertEqual(len(self.app.weight(SERIAL)["weights"]), 1)  # asking again adds nothing

    def test_every_malformed_body_is_a_value_error(self):
        bodies = (
            ["weigh"],
            "text",
            42,
            None,
            {},
            {"weigh": "yes"},
            {"weigh": 1},
            {"weigh": None},
            {"weigh": 0},
            {"extra": True},
            {"weigh": True, "remove": "x"},
            {"remove": 5},
            {"remove": None},
            {"remove": ["x"]},
        )
        for body in bodies:
            with self.subTest(body=body):
                with self.assertRaises(ValueError) as caught:
                    self.app.weigh(SERIAL, body)
                self.assertEqual(str(caught.exception), i18n.t("error.request"))
        self.assertEqual(self.fake.calls, 0)
        self.assertEqual(self.app.weight(SERIAL)["weighing"], {"running": False, "kg": None})

    def test_a_second_start_on_the_same_device_starts_nothing(self):
        thread = self.start()
        state = self.app.weigh(SERIAL, {"weigh": True})
        self.assertTrue(state["weighing"]["running"])
        self.assertEqual(self.fake.calls, 1)
        self.finish(thread)

    def test_another_device_is_refused_and_neither_sees_nor_cancels_it(self):
        thread = self.start()
        with self.assertRaises(DeviceError) as caught:
            self.app.weigh(OTHER, {"weigh": True})
        self.assertEqual(str(caught.exception), i18n.t("error.weight_busy"))
        self.assertEqual(self.app.weight(OTHER)["weighing"], {"running": False, "kg": None})
        self.app.weigh(OTHER, {"weigh": False})  # must not cancel the weigh-in of SERIAL
        self.assertTrue(self.app.weight(SERIAL)["weighing"]["running"])
        self.assertEqual(self.fake.calls, 1)
        self.finish(thread)

    def test_cancel(self):
        thread = self.start()
        self.app.weigh(SERIAL, {"weigh": False})
        thread.join(5)
        self.assertFalse(thread.is_alive(), "the cancel did not end the weigh-in")
        found = self.app.weight(SERIAL)
        self.assertEqual(found["weighing"], {"running": False, "kg": None})
        self.assertEqual(found["weights"], [])

    def test_nobody_came(self):
        self.fake.kg = None
        thread = self.start()
        self.finish(thread)
        found = self.app.weight(SERIAL)
        self.assertEqual(found["weighing"], {"running": False, "kg": None})
        self.assertEqual(found["weights"], [])

    def test_a_scale_error_is_told(self):
        self.fake.error = DeviceError("the scale went away")
        thread = self.start()
        self.finish(thread)
        state = self.app.weight(SERIAL)["weighing"]
        self.assertFalse(state["running"])
        self.assertEqual(state["error"], "the scale went away")
        self.assertEqual(self.app.weight(SERIAL)["weights"], [])

    def test_a_weight_out_of_range_is_told_as_an_error(self):
        for kg in (5.0, 400.0):
            with self.subTest(kg=kg):
                self.fake.kg = kg
                self.fake.started.clear()
                self.fake.release.clear()
                thread = self.start()
                self.finish(thread)
                state = self.app.weight(SERIAL)["weighing"]
                self.assertFalse(state["running"])
                self.assertEqual(state["error"], i18n.t("error.weight_range", low=15, high=300))
                self.assertEqual(self.app.weight(SERIAL)["weights"], [])

    def test_the_result_stays_after_the_end(self):
        thread = self.start()
        self.finish(thread)
        self.app.weigh(SERIAL, {"weigh": False})  # a cancel with nothing running changes nothing
        found = self.app.weight(SERIAL)
        self.assertEqual(found["weighing"], {"running": False, "kg": 70.0})
        self.assertEqual([w["kg"] for w in found["weights"]], [70.0])
        self.assertEqual(self.app.weight(OTHER)["weighing"], {"running": False, "kg": None})

    def test_stop_ends_a_weigh_in(self):
        thread = self.start()
        self.app.stop()
        self.assertFalse(thread.is_alive(), "stop() did not join the weigh-in thread")
        self.assertFalse(self.app.weight(SERIAL)["weighing"]["running"])
        self.assertEqual(self.app.weight(SERIAL)["weights"], [])

    def test_a_start_after_an_ended_one_works(self):
        thread = self.start()
        self.finish(thread)
        self.fake.started.clear()
        self.fake.release.clear()
        self.fake.kg = 71.0
        thread = self.start()
        self.assertEqual(self.fake.calls, 2)
        self.finish(thread)
        found = self.app.weight(SERIAL)
        self.assertEqual([w["kg"] for w in found["weights"]], [70.0, 71.0])
        self.assertEqual(found["weighing"], {"running": False, "kg": 71.0})

    def test_remove(self):
        stamp = weight.add(self.dir / SERIAL, WHEN, 70.0)
        found = self.app.weigh(SERIAL, {"remove": stamp})
        self.assertEqual(found["weights"], [])
        self.assertFalse((self.dir / SERIAL / "weight" / f"{stamp}.json").exists())
        with self.assertRaises(ValueError) as caught:
            self.app.weigh(SERIAL, {"remove": stamp})
        self.assertEqual(str(caught.exception), i18n.t("error.weight_unknown", id=stamp))


class HttpWeightTest(unittest.TestCase):
    """The weight routes over HTTP: GET then POST, as the page of the Overview tab does."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = Path(directory.name)
        i18n.use("en")
        self.app = App(self.dir)
        self.addCleanup(self.app.stop)
        self.fake = FakeScale()
        self.enterContext(mock.patch.object(scale, "weigh", self.fake.weigh))
        self.enterContext(mock.patch.object(scale, "paired", self.fake.paired))
        self.enterContext(mock.patch.object(web, "datetime", fixed_now(WHEN)))
        self.server = make_server(self.app, 0)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.cookie = f"nanuk-sync-{self.server.server_port}={self.app.token}"

    def request(self, method, path, body=None, **headers):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        self.addCleanup(connection.close)
        connection.request(method, path, body, {"Cookie": self.cookie, **headers})
        response = connection.getresponse()
        return response.status, json.loads(response.read())

    def test_get_then_post(self):
        status, found = self.request("GET", f"/api/{SERIAL}/weight")
        self.assertEqual(status, 200)
        self.assertEqual(found, {"weights": [], "scale": True, "weighing": {"running": False, "kg": None}})
        status, found = self.request(
            "POST", f"/api/{SERIAL}/weight", json.dumps({"weigh": True}), **{"Content-Type": "application/json"}
        )
        self.assertEqual(status, 200)
        self.assertTrue(found["weighing"]["running"])
        self.assertTrue(self.fake.started.wait(5), "the weigh-in did not reach the scale")
        thread = self.app._weigh_thread  # white-box: to wait for the weigh-in thread
        self.fake.release.set()
        thread.join(5)
        self.assertFalse(thread.is_alive(), "the weigh-in did not end")
        status, found = self.request("GET", f"/api/{SERIAL}/weight")
        self.assertEqual(status, 200)
        self.assertEqual([w["kg"] for w in found["weights"]], [70.0])
        self.assertEqual(found["weighing"], {"running": False, "kg": 70.0})


if __name__ == "__main__":
    unittest.main()
