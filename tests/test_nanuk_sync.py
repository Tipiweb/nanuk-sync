import http.client
import json
import os
import re
import shutil
import socket
import sys
import tempfile
import threading
import time
import unittest
import xml.etree.ElementTree as ET
import zipfile
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta, timezone
from importlib.resources import files
from io import StringIO
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
from fake import FakeLoop, FakeWatch, clock, local, packed, session_files

import nanuk_sync
from nanuk_sync import backup, bluetooth, cli, data, device, export, i18n, settings, trends, wire
from nanuk_sync.device import DeviceError, Port, StatusError, Watch
from nanuk_sync.sync import SETTLED_FILE, last_copy, pull
from nanuk_sync.web import App, Handler, make_server

NOW = datetime(2026, 5, 4, 12, 30, tzinfo=timezone(timedelta(hours=2)))


class Base(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = Path(directory.name).resolve()  # on a Mac, the temporary folder is behind a link
        self.enterContext(mock.patch.dict(os.environ, XDG_STATE_HOME=str(self.dir / "state")))
        i18n.use("en")

    def connect(self, files=None):
        self.fake = FakeWatch(files)
        self.addCleanup(self.fake.close)
        watch = Watch(self.fake.path, timeout=2)
        self.addCleanup(watch.close)
        return watch


class WireTest(unittest.TestCase):
    def test_round_trip(self):
        fields = [wire.uint(1, 300), wire.text(2, "é"), wire.float32(3, 1.5), wire.uint(4, -2)]
        parsed = wire.parse(wire.serialize(fields))
        self.assertEqual(parsed[:3], fields[:3])
        self.assertEqual(wire.signed(parsed[3].value), -2)

    def test_truncated(self):
        for raw in (b"\x08", b"\x12\x05ab", b"\x08" + b"\xff" * 11, b"\x00\x00"):
            with self.subTest(raw), self.assertRaises(wire.WireError):
                wire.parse(raw)

    def test_zigzag(self):
        self.assertEqual([wire.zigzag(v) for v in (0, 1, 2, 3)], [0, -1, 1, -2])


class LanguageTest(Base):
    def forms(self, text):
        return text if isinstance(text, dict) else {"other": text}

    def test_every_language_is_complete(self):
        english = i18n.catalog("en")
        for code in i18n.languages():
            texts = i18n._read(code)
            self.assertEqual(list(texts), list(english), f"{code}.json: same keys in the same order as en.json")
            for key, text in texts.items():
                with self.subTest(language=code, key=key):
                    self.assertEqual(isinstance(text, dict), isinstance(english[key], dict))
                    self.assertIn("other", self.forms(text))
                    self.assertTrue(all(self.forms(text).values()))
                    wanted = set(re.findall(r"\{(\w+)\}", self.forms(english[key])["other"]))
                    self.assertEqual(set(re.findall(r"\{(\w+)\}", self.forms(text)["other"])), wanted)

    def test_texts_match_the_code(self):
        source = Path(nanuk_sync.__file__).parent
        code = "".join(p.read_text() for p in [*source.glob("*.py"), source / "static/app.js"])
        used = set(re.findall(r"""["'`]((?:error|cli|web|answers|home)\.[\w.]+)["'`]""", code))
        used |= {f"cli.help.{name}" for name in re.findall(r'command\("(\w+)"', code)}
        script = (source / "static/app.js").read_text()
        used |= {f"web.{tab}" for tab in re.findall(r"(\w+): show[A-Z]", script)}
        used |= {f"web.range.{name}" for name in ("days", "weeks", "months")}
        used |= {f"web.level.{name}" for name in ("good", "watch", "info")}
        used |= {f"web.{stage}" for stage in ("awake", "rem", "light", "deep", "moderate", "vigorous")}
        for topic, *ends in (
            ("sleep", "few"),
            ("duration", "short", "enough"),
            ("regularity", "irregular", "regular"),
            ("efficiency", "low", "high"),
            ("recovery", "few", "low", "mixed", "heart", "usual"),
            ("activity", "few", "short", "enough"),
            ("steps", "short", "enough"),
        ):
            used |= {f"advice.{topic}.{end}" for end in ends}
        for key, setting in settings.SETTINGS.items():
            used |= {f"setting.{key}", f"group.{setting.group}"}
            used |= {f"value.{value}" for value in setting.kind.describe().get("choices", [])}
        known = {
            key for key in i18n.catalog("en") if key not in ("language", "thousands") and not key.startswith("status.")
        }
        self.assertEqual(used, known)

    def test_choice(self):
        self.assertEqual(i18n.match(["xx", "fr-CA;q=0.8", "en"]), "fr")
        self.assertEqual(i18n.match(["*", ""]), "en")
        for environment, expected in (
            ({"LANG": "fr_FR.UTF-8"}, "fr"),
            ({"LANG": "fr_FR.UTF-8", "LC_ALL": "C.UTF-8"}, "en"),
            ({"LANG": "xx_XX", "LANGUAGE": "xx:fr"}, "fr"),
            ({}, "en"),
        ):
            with self.subTest(environment), mock.patch.dict(os.environ, environment, clear=True):
                self.assertEqual(i18n.system_language(), expected)

    def test_plurals(self):
        def copied(n):
            return i18n.t("cli.copied", n=n, unchanged=0, directory="x").split(",")[0]

        self.assertEqual([copied(n) for n in (0, 1, 2)], ["0 files copied", "1 file copied", "2 files copied"])
        i18n.use("fr")
        self.assertEqual([copied(n) for n in (0, 1, 2)], ["0 fichier copié", "1 fichier copié", "2 fichiers copiés"])

    def test_command_line(self):
        def run(*argv):
            out, err = StringIO(), StringIO()
            with redirect_stdout(out), redirect_stderr(err), self.assertRaises(SystemExit):
                raise SystemExit(cli.main(["--dir", str(self.dir), *argv]))
            return out.getvalue() + err.getvalue()

        self.assertIn("nothing in", run("--lang", "en", "days"))
        self.assertIn("lancez nanuk sync", run("--lang", "fr", "days"))
        self.assertIn("ouvre l'application web", run("--lang=fr", "--help"))


class DeviceTest(Base):
    def test_long_messages_and_notifications(self):
        content = bytes(range(256)) * 9
        watch = self.connect({"/A.BIN": content})
        self.assertEqual(watch.read("/A.BIN"), content)
        watch.write("/A.BIN", content[::-1])
        self.assertEqual(self.fake.files["/A.BIN"], content[::-1])
        self.assertEqual(watch.notifications[0], b"\x03\x08\x32")

    def test_listing_and_errors(self):
        watch = self.connect()
        self.assertEqual([(e.name, e.is_dir) for e in watch.listdir("/U/0")], [("S/", True)])
        with self.assertRaises(StatusError) as caught:
            watch.read("/missing")
        self.assertEqual(caught.exception.code, 103)

    def test_clock(self):
        watch = self.connect()
        watch.set_clock(NOW)
        self.assertEqual(watch.clock(), NOW)
        self.assertEqual(self.fake.queries, [1, 3, 4])
        with self.assertRaises(ValueError):
            watch.set_clock(NOW.replace(tzinfo=None))

    def test_fix_clock_only_when_off(self):
        watch = self.connect()
        cli.fix_clock(watch)
        cli.fix_clock(watch)
        self.assertEqual(self.fake.queries.count(3), 1)

    def test_a_strange_answer_is_a_device_error(self):
        watch = self.connect()
        with mock.patch.object(watch, "query", return_value=b"\x08"):
            with self.assertRaises(DeviceError):
                watch.clock()
            with self.assertRaises(DeviceError):
                watch.disk()
        with mock.patch.object(watch, "read", return_value=b"\x08"), self.assertRaises(DeviceError):
            watch.listdir("/")

    def test_fix_clock_reports_real_drift_and_the_zone(self):
        watch = self.connect()
        now = datetime(2026, 5, 4, 12, 0, tzinfo=timezone(timedelta(hours=2)))
        # the watch holds the same instant, but in UTC: only the zone differs
        watch.set_clock(now.astimezone(UTC))
        drift, zone_only = cli.fix_clock(watch, now)
        self.assertEqual((drift, zone_only), (0, True))
        self.assertEqual(watch.clock().utcoffset(), timedelta(hours=2))
        # one hour late in real time, in another zone: the drift is real time
        watch.set_clock((now - timedelta(hours=1)).astimezone(UTC))
        drift, zone_only = cli.fix_clock(watch, now)
        self.assertEqual((drift, zone_only), (-3600, False))

    def test_no_answer(self):
        master, slave = os.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        with Watch(os.ttyname(slave), timeout=0.1) as watch, self.assertRaisesRegex(DeviceError, "timeout"):
            watch.read("/")

    def test_port_is_exclusive(self):
        self.connect()
        with self.assertRaises(DeviceError):
            Watch(self.fake.path)


class OlderDeviceTest(Base):
    def setUp(self):
        super().setUp()
        self.content = bytes(range(256)) * 70  # packet numbers wrap around
        self.fake = FakeLoop({"/U/0/20200101/A.BPB": self.content, "/EMPTY": b""})
        self.addCleanup(self.fake.close)
        self.watch = Watch(self.fake.path, hid=True, timeout=2)
        self.addCleanup(self.watch.close)

    def test_read(self):
        self.assertEqual(self.watch.read("/U/0/20200101/A.BPB"), self.content)
        self.assertEqual(self.watch.read("/EMPTY"), b"")
        self.assertEqual(self.watch.notifications[0], b"\x03\x08\x32")
        with self.assertRaises(StatusError) as caught:
            self.watch.read("/missing")
        self.assertEqual(caught.exception.code, 103)

    def test_sync_and_clock(self):
        self.assertIn("/U/0/20200101/A.BPB", pull(self.watch, self.dir / "copy").copied)
        self.watch.set_clock(NOW)
        self.assertEqual(self.watch.clock(), NOW)
        self.assertEqual((self.watch.battery(), self.watch.disk()), (80, (5_120_000, 12_800_000)))

    def test_long_writes(self):
        for size in (0, 30, 31, 32, 33, 61, 400, 61 * 300):  # around packet limits, and past number 255
            with self.subTest(size):
                self.watch.write("/EMPTY", self.content[:size])
                self.assertEqual(self.fake.files["/EMPTY"], self.content[:size])

    def test_settings(self):
        settings.change(self.watch, {"alarm.time": "07:45", "weight": "71.5"}, now=NOW)
        values = settings.read_all(self.watch)
        self.assertEqual((values["alarm.time"], values["weight"]), ("07:45", "71.5"))

    def test_busy_device_is_asked_again(self):
        self.enterContext(mock.patch.object(device, "BUSY_DELAY", 0))
        self.fake.busy = 3
        self.assertEqual(self.watch.read("/EMPTY"), b"")
        self.fake.busy = 100
        with self.assertRaises(StatusError):
            self.watch.read("/EMPTY")

    def test_day_after_a_clock_reset_is_read_again(self):
        path = "/U/0/20150101/A.BPB"
        for day in range(1, 6):
            self.fake.files[f"/U/0/2020020{day}/A.BPB"] = b"old"
        self.fake.files[path] = b"abc"
        pull(self.watch, self.dir / "copy")
        self.fake.files[path] = b"xyz"
        self.assertEqual(pull(self.watch, self.dir / "copy").copied, [path])

    def test_steps_without_distance(self):
        root = self.dir / "loop"
        (root / "U/0/20240630/DSUM").mkdir(parents=True)
        summary = [wire.message(1, [wire.uint(1, 2024)]), wire.uint(2, 1472), wire.float32(8, 0.0)]
        (root / "U/0/20240630/DSUM/DSUM.BPB").write_bytes(wire.serialize(summary))
        [day] = data.days(root)
        self.assertEqual((day.steps, day.distance), (1472, None))


class SettingsTest(Base):
    def copy_settings(self):
        watch = self.connect()
        root = self.dir / "copy"
        for file in settings.LAST_MODIFIED:
            path = root / file.lstrip("/")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(self.fake.files[file])
        return root, watch

    def test_read_copy(self):
        root, watch = self.copy_settings()
        self.assertEqual(settings.read_copy(root), settings.read_all(watch))

    def test_read_copy_with_an_absent_file(self):
        root, watch = self.copy_settings()
        (root / settings.PHYSICAL.lstrip("/")).unlink()
        expected = settings.read_all(watch)
        for key, setting in settings.SETTINGS.items():
            if setting.file == settings.PHYSICAL:
                expected[key] = None
        self.assertEqual(settings.read_copy(root), expected)

    def test_read_copy_with_a_damaged_file(self):
        root, watch = self.copy_settings()
        expected = settings.read_all(watch)
        path = root / settings.PHYSICAL.lstrip("/")
        bad_value = wire.serialize([wire.message(3, [wire.uint(1, 70)]), wire.message(17, [wire.uint(1, 480)])])
        for content in (b"\x08", bad_value):
            with self.subTest(content=content):
                path.write_bytes(content)
                found = settings.read_copy(root)
                for key, setting in settings.SETTINGS.items():
                    if setting.file == settings.PHYSICAL:
                        self.assertIsNone(found[key])
                    else:
                        self.assertEqual(found[key], expected[key])

    def test_change_keeps_everything_else(self):
        watch = self.connect()
        before = self.fake.files[settings.DEVICE]
        done = settings.change(watch, {"alarm.time": "07:45"}, now=NOW)
        self.assertEqual([(c.old, c.new) for c in done], [("06:00", "07:45")])
        old, new = wire.parse(before), wire.parse(self.fake.files[settings.DEVICE])
        self.assertEqual([f.number for f in old], [f.number for f in new])
        self.assertEqual([a.number for a, b in zip(old, new) if a != b], [2, 101])
        self.assertEqual(next(settings.backup_dir().iterdir()).read_bytes(), before)

    def test_dated_and_sourced_value_in_two_frames(self):
        watch = self.connect()
        settings.change(watch, {"weight": "71,5"}, now=NOW)
        weight = data.Msg(self.fake.files[settings.PHYSICAL]).msg(3)
        self.assertEqual((weight.float(1), weight.int(3)), (71.5, settings.SOURCE_USER))
        self.assertEqual(weight.msg(2).msg(2).int(1), 10)  # stored in UTC

    def test_nothing_is_written_if_one_change_is_invalid(self):
        watch = self.connect()
        before = dict(self.fake.files)
        for bad in ({"weight": "5"}, {"alarm.time": "24:00"}, {"units": "x"}, {"nope": "1"}, {"dnd.start": "22:00"}):
            with self.subTest(bad), self.assertRaises(settings.SettingError):
                settings.change(watch, {"alarm.mode": "daily", **bad}, now=NOW)
        self.assertEqual(self.fake.files, before)

    def test_refused_or_useless_changes_are_not_written(self):
        watch = self.connect()
        before = dict(self.fake.files)
        self.assertEqual(settings.change(watch, {"alarm.time": "08:00"}, confirm=lambda changes: False), [])
        self.assertEqual(settings.change(watch, {"alarm.time": "06:00"}), [])
        self.assertEqual(self.fake.files, before)

    def test_bad_write_is_rolled_back(self):
        watch = self.connect()
        before = self.fake.files[settings.DEVICE]
        self.fake.corrupt_next_write = True
        with self.assertRaisesRegex(DeviceError, "previous settings were restored"):
            settings.change(watch, {"alarm.mode": "off"}, now=NOW)
        self.assertEqual(self.fake.files[settings.DEVICE], before)

    def test_a_disconnect_after_the_write_leaves_the_result_unknown(self):
        watch = self.connect()
        before = self.fake.files[settings.DEVICE]
        self.fake.disconnect_on_put = 1
        with self.assertRaisesRegex(DeviceError, "unknown"):
            settings.change(watch, {"alarm.mode": "off"}, now=NOW)
        # the watch stored the new content and then disappeared
        self.assertNotEqual(self.fake.files[settings.DEVICE], before)

    def test_a_read_back_that_fails_puts_the_previous_value_back(self):
        watch = self.connect()
        before = self.fake.files[settings.DEVICE]
        self.fake.deaf_after_put = True
        with self.assertRaisesRegex(DeviceError, "restored"):
            settings.change(watch, {"alarm.mode": "off"}, now=NOW)
        self.assertEqual(self.fake.files[settings.DEVICE], before)

    def test_a_failure_on_the_second_file_names_the_first_changes(self):
        watch = self.connect()
        before = dict(self.fake.files)
        self.fake.disconnect_on_put = 2
        with self.assertRaisesRegex(DeviceError, "alarm.mode"):
            settings.change(watch, {"alarm.mode": "off", "units": "imperial"}, now=NOW)
        self.assertNotEqual(self.fake.files[settings.DEVICE], before[settings.DEVICE])

    def test_restore(self):
        watch = self.connect()
        settings.change(watch, {"alarm.time": "07:45"}, now=NOW)
        settings.restore(watch, next(settings.backup_dir().iterdir()), NOW + timedelta(minutes=1))
        self.assertEqual(settings.read_all(watch)["alarm.time"], "06:00")
        wrong = self.dir / "x-UDEVSET.BPB"
        wrong.write_bytes(b"not a backup")
        with self.assertRaises(settings.SettingError):
            settings.restore(watch, wrong)

    def test_only_settings_files_are_writable(self):
        with self.assertRaises(DeviceError):
            settings.write_checked(self.connect(), "/DEVICE.BPB", b"", b"")


class SyncTest(Base):
    def test_last_copy(self):
        root = self.dir / "copy"
        self.assertIsNone(last_copy(root))
        root.mkdir()
        path = root / SETTLED_FILE
        path.write_bytes(b"{}\n")
        moment = datetime(2026, 5, 4, 12, 30, 45, 123456)
        os.utime(path, (moment.timestamp(), moment.timestamp()))
        self.assertEqual(last_copy(root), moment.replace(microsecond=0))
        path.unlink()
        self.assertIsNone(last_copy(root))

    def test_incremental_copy(self):
        old = "/U/0/20200101/ACT/A.BPB"
        days = {f"/U/0/2026030{n}/ACT/A.BPB": b"abc" for n in range(1, 5)}
        watch = self.connect({old: b"abc", "/SYS/FONT/BIG": b"font", **days})
        root = self.dir / "copy"
        self.assertIn(old, pull(watch, root).copied)
        self.assertFalse((root / "SYS").exists())
        self.fake.reads.clear()
        self.fake.files["/U/0/20260304/ACT/A.BPB"] = b"xyz"  # same size, recent day
        self.assertEqual(pull(watch, root).copied, ["/U/0/20260304/ACT/A.BPB"])
        self.assertNotIn(old, self.fake.reads)
        del self.fake.files[old]
        pull(watch, root)
        self.assertEqual((root / old[1:]).read_bytes(), b"abc")

    def test_a_copy_tells_how_far_it_is(self):
        small, large = "/U/0/20260301/ACT/A.BPB", "/U/0/20260301/ACT/B.BPB"
        watch, seen = self.connect({small: b"a" * 1024, large: b"b" * 5120}), []
        pull(watch, self.dir / "copy", progress=lambda path, share: seen.append((path, share)))
        listed = [path for path, share in seen if share is None]
        self.assertEqual(listed[0], "/")
        self.assertEqual(listed, [path for path, _ in seen[: len(listed)]])  # every folder before the first file
        # By size, with 1024 bytes more for each file.
        read = seen[len(listed) :]
        costs = [len(self.fake.files[path]) + 1024 for path, _ in read]
        self.assertTrue({small, large} <= {path for path, _ in read})
        self.assertEqual([share for _, share in read], [sum(costs[:n]) / sum(costs) for n in range(len(costs))])

    def test_paths_cannot_leave_the_directory(self):
        with self.assertRaises(ValueError):
            pull(self.connect({"/../../evil": b"x"}), self.dir / "copy")
        self.assertFalse((self.dir.parent / "evil").exists())

    def test_two_pulls_at_once_do_not_share_a_partial_file(self):
        fakes = []
        for content in (b"first", b"second"):
            fake = FakeWatch({})
            fake.files = {"/U/0/20260101/A.BPB": content}
            self.addCleanup(fake.close)
            fakes.append(fake)
        root = self.dir / "copy"
        barrier = threading.Barrier(2)
        real_write = Path.write_bytes

        def synchronized(path, data):
            real_write(path, data)
            if path.name == "A.BPB.part":
                barrier.wait(timeout=10)

        errors = []

        def run(fake):
            try:
                with Watch(fake.path, timeout=2) as watch:
                    pull(watch, root)
            except (DeviceError, ValueError, OSError) as e:
                errors.append(e)

        with mock.patch.object(Path, "write_bytes", synchronized):
            threads = [threading.Thread(target=run, args=(fake,)) for fake in fakes]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        self.assertEqual(errors, [])
        self.assertIn((root / "U/0/20260101/A.BPB").read_bytes(), (b"first", b"second"))


class GetTest(Base):
    def setUp(self):
        super().setUp()
        self.fake = FakeWatch({"/DEVICE.BPB": b"dev"})
        self.addCleanup(self.fake.close)
        port = Port(self.fake.path, "Fake", "AAA")
        self.enterContext(mock.patch.object(cli, "choose_port", lambda device=None: port))

    def run_cli(self, *argv):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(["--lang", "en", *argv])
        return code, out.getvalue() + err.getvalue()

    def test_get_does_not_replace_an_existing_file(self):
        target = self.dir / "DEVICE.BPB"
        target.write_bytes(b"keep me")
        code, out = self.run_cli("get", "/DEVICE.BPB", str(target))
        self.assertEqual(code, 1)
        self.assertIn("already exists", out)
        self.assertEqual(target.read_bytes(), b"keep me")
        fresh = self.dir / "fresh.BPB"
        code, _ = self.run_cli("get", "/DEVICE.BPB", str(fresh))
        self.assertEqual(code, 0)
        self.assertEqual(fresh.read_bytes(), b"dev")


class DataTest(Base):
    def setUp(self):
        super().setUp()
        for name, content in session_files().items():
            path = self.dir / name[1:]
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        (self.session,) = data.sessions(self.dir)
        self.exercises = data.exercises(self.session)

    def test_points(self):
        points = self.exercises[0].points
        self.assertEqual([p.hr for p in points], [100, None, 120, 130])
        self.assertEqual([p.altitude for p in points], [110, 111, 112, 113])
        self.assertIsNone(points[3].speed)
        self.assertEqual([p.lat for p in points], [None, 47.5, None, 47.6])
        seconds = [(p.time - self.session.start).total_seconds() for p in points]
        self.assertEqual(seconds, [0, 1, 12, 13])

    def test_gpx(self):
        root = ET.fromstring(export.gpx(self.session, self.exercises))
        ns = {"g": export.GPX, "t": export.TPX}
        points = root.findall(".//g:trkpt", ns)
        self.assertEqual([p.get("lon") for p in points], ["-5.0000000", "-5.1000000"])
        self.assertEqual(points[1].find("g:time", ns).text, "2026-03-01T09:00:13.000Z")
        self.assertEqual(points[1].find(".//t:hr", ns).text, "130")
        self.assertEqual(root.find("g:trk/g:name", ns).text, "Run & fun")

    def test_tcx(self):
        root = ET.fromstring(export.tcx(self.session, self.exercises))
        ns = {"t": export.TCX}
        self.assertEqual(root.find(".//t:Activity", ns).get("Sport"), "Running")
        self.assertEqual(len(root.findall(".//t:Trackpoint", ns)), 4)

    def test_sleep(self):
        phases = [(0, -2), (600, -6), (4200, -5), (6000, -3)]
        night = [wire.message(1, local(2026, 3, 1, 23, 0)), wire.message(2, local(2026, 3, 2, 1, 0))]
        night += [wire.message(5, [wire.uint(1, at), wire.uint(2, state)]) for at, state in phases]
        path = self.dir / "U/0/20260302/SLEEP/SLEEPRES.BPB"
        path.parent.mkdir(parents=True)
        path.write_bytes(wire.serialize(night))
        (day,) = data.days(self.dir)
        self.assertEqual((day.date, day.sleep_start, day.sleep_end), ("2026-03-02", "23:00", "01:00"))
        stages = (day.awake_minutes, day.deep_minutes, day.light_minutes, day.rem_minutes, day.sleep_minutes)
        self.assertEqual(stages, (10, 60, 30, 20, 110))

    def test_night(self):
        phases = [
            wire.message(5, [wire.uint(1, at), wire.uint(2, state)]) for at, state in ((0, -5), (600, -3), (900, 0))
        ]
        times = [wire.message(1, local(2026, 3, 1, 23, 0)), wire.message(2, local(2026, 3, 2, 1, 0))]
        self.write("U/0/20260302/SLEEP/SLEEPRES.BPB", wire.serialize(times + phases))
        night = data.night(self.dir, "2026-03-02")
        self.assertEqual((night["start"], night["seconds"]), ("2026-03-01T23:00:00+01:00", 7200))
        self.assertEqual(night["phases"], [{"at": 0, "stage": "light"}, {"at": 600, "stage": "rem"}])
        self.assertIsNone(data.night(self.dir, "2026-03-03"))

    def write(self, name, content):
        path = self.dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)

    def test_zones(self):
        def zones(low, *times):
            return wire.serialize(
                [
                    wire.message(
                        1, [wire.message(1, [wire.uint(1, low), wire.uint(2, low + 9)]), wire.message(2, clock(*x))]
                    )
                    for x in times
                ]
            )

        self.write("U/0/20260301/E/100000/00/ZONES.BPB", zones(90, (0, 1, 0), (0, 0, 30)))
        self.write("U/0/20260301/E/100000/01/BASE.BPB", b"")
        self.write("U/0/20260301/E/100000/01/ZONES.BPB", zones(90, (0, 2, 0)))
        [session] = data.sessions(self.dir)
        self.assertEqual([(z.low, z.high, z.seconds) for z in session.zones], [(90, 99, 180), (90, 99, 30)])

    def test_activity(self):
        def day(name, steps, minutes, samples=()):
            times = [wire.message(n, clock(m // 60, m % 60)) for n, m in enumerate(minutes, 1)]
            fields = [wire.message(1, [wire.uint(1, 2026)]), wire.uint(2, steps), wire.uint(5, 1500)]
            fields += [wire.message(7, times), wire.float32(8, steps * 0.7)]
            self.write(f"U/0/{name}/DSUM/DSUM.BPB", wire.serialize(fields))
            for i, counts in enumerate(samples):
                self.write(f"U/0/{name}/ACT/ASAMPL{i}.BPB", wire.serialize([packed(5, counts)]))

        day("20260401", 5000, (0, 480, 500, 400, 30, 10, 15, 5), [[4990]])
        day("20260402", 0, (1440, 0, 0, 0, 0, 0, 0, 0))
        day("20260403", 12, (100, 480, 500, 360, 0, 0, 0, 0), [[3000, 2800], [12]])
        normal, unworn, restarted = data.days(self.dir)
        self.assertEqual((normal.steps, normal.worn_minutes), (5000, 960))
        self.assertEqual((normal.moderate_minutes, normal.vigorous_minutes), (40, 20))
        self.assertEqual((unworn.steps, unworn.worn_minutes), (None, 0))
        self.assertEqual((restarted.steps, restarted.distance, restarted.calories), (5812, None, None))

    def test_duration(self):
        self.assertEqual(data.seconds(data.Msg(wire.serialize(clock(1, 2, 3, 500)))), 3723.5)


class TrendsTest(Base):
    END = date(2026, 5, 31)

    def day(self, ago, **values):
        return data.Day((self.END - timedelta(days=ago)).isoformat(), **values)

    def night(self, ago, minutes=440, start="22:30", awake=20, hr=50, hrv=60):
        values = {"sleep_minutes": minutes, "awake_minutes": awake, "sleep_start": start}
        return self.day(ago, night_hr=hr, night_hrv=hrv, deep_minutes=60, **values)

    def advice(self, days):
        days = sorted(days, key=lambda d: d.date)
        return {a.topic: (a.level, a.text) for a in trends.advice(self.dir, days)}

    def level(self, days, topic):
        return self.advice(days)[topic][0]

    def test_averages(self):
        nights = [self.night(ago, 400 if ago < 7 else 460) for ago in range(40, -1, -1)]
        found = trends.averages(nights)["sleep"]
        self.assertEqual((found["end"], found["count"], found["recent"], found["usual"]), ("2026-05-31", 7, 400, 460))
        self.assertIsNone(trends.averages(nights[-2:])["sleep"]["recent"])
        self.assertEqual(trends.averages([]), {})
        # A day with the watch in a drawer is not a day without walking.
        moved = [self.day(ago, steps=9000, worn_minutes=700) for ago in (3, 2, 1)]
        moved.append(self.day(0, steps=10, worn_minutes=30))
        self.assertEqual(trends.averages(moved)["steps"]["recent"], 9000)

    def test_stale(self):
        nights = [self.night(0)]
        self.assertIsNone(trends.stale(nights, self.END + timedelta(days=7)))
        self.assertEqual(trends.stale(nights, self.END + timedelta(days=30)), 30)
        self.assertIsNone(trends.stale([], self.END))

    def test_sleep_advice(self):
        found = self.advice([self.night(ago, 398) for ago in range(6)])
        self.assertEqual(found["duration"][0], "watch")
        self.assertIn("6 h 38", found["duration"][1])
        self.assertIn("25 minutes earlier", found["duration"][1])
        self.assertEqual(self.level([self.night(ago, 420) for ago in range(6)], "duration"), "good")
        self.assertEqual(self.advice([self.night(0), self.night(1)])["sleep"][0], "info")
        self.assertEqual(self.level([self.night(ago, awake=90) for ago in range(6)], "efficiency"), "watch")
        rough = [replace(self.night(ago), deep_minutes=None) for ago in range(6)]  # a device without stages
        self.assertNotIn("efficiency", self.advice(rough))
        self.assertEqual(self.advice([]), {})

    def test_bedtimes_around_midnight(self):
        self.assertEqual([trends.bedtime(self.night(0, start=s)) for s in ("23:50", "00:10")], [-10, 10])
        around = ["23:50", "00:10"] * 3
        self.assertEqual(self.level([self.night(i, start=s) for i, s in enumerate(around)], "regularity"), "good")
        apart = ["21:30", "01:30"] * 3
        self.assertEqual(self.level([self.night(i, start=s) for i, s in enumerate(apart)], "regularity"), "watch")

    def test_minors_need_more_sleep(self):
        path = self.dir / "U/0/S/PHYSDATA.BPB"
        path.parent.mkdir(parents=True)
        nights = [self.night(ago, 440) for ago in range(6)]
        for year, age, level in ((2010, 15, "watch"), (1980, 45, "good")):
            born = wire.message(1, [wire.uint(1, year), wire.uint(2, 6), wire.uint(3, 1)])
            path.write_bytes(wire.serialize([wire.message(1, [born])]))
            self.assertEqual(trends.age(self.dir, self.END), age)
            self.assertEqual(self.level(nights, "duration"), level)

    def test_recovery(self):
        before = [self.night(ago, hr=50 + ago % 3, hrv=60 + ago % 5) for ago in range(7, 40)]
        for hr, hrv, level in (
            (51, 62, "good"),
            (57, 45, "watch"),
            (51, 45, "info"),
            (57, 62, "info"),
            (45, 90, "good"),
        ):
            with self.subTest(hr=hr, hrv=hrv):
                week = [self.night(ago, hr=hr, hrv=hrv) for ago in range(7)]
                self.assertEqual(self.level(week + before, "recovery"), level)
        self.assertIn("5 (14 needed)", self.advice(week + before[:5])["recovery"][1])

    def test_activity_advice(self):
        def week(count, **values):
            return [self.day(ago, worn_minutes=800, **values) for ago in range(count)]

        found = self.advice(week(5, steps=5200, moderate_minutes=10, vigorous_minutes=5))
        self.assertEqual((found["activity"][0], found["steps"][0]), ("watch", "watch"))
        self.assertIn("100 active minutes", found["activity"][1])
        self.assertIn("6,500", found["steps"][1])
        found = self.advice(week(5, steps=9000, moderate_minutes=40, vigorous_minutes=0))
        self.assertEqual((found["activity"][0], found["steps"][0]), ("good", "good"))
        # Two days are not enough to say that somebody moves too little, but enough to see the goal reached.
        self.assertEqual(self.advice(week(2, steps=900, moderate_minutes=1))["activity"][0], "info")
        self.assertEqual(self.advice(week(2, steps=900, moderate_minutes=90))["activity"][0], "good")

    def test_records(self):
        folder = self.dir / "U/0/20260301/E/100000"
        for name, content in session_files().items():
            path = self.dir / name[1:]
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        # 3 m/s, then 5 m/s for 1200 m, then 3 m/s.
        reached, total = [], 0
        for i in range(700):
            total += 5 if 200 <= i < 440 else 3
            reached.append(total)
        samples = [wire.message(1, [wire.uint(3, 1)]), packed(11, reached, "<f")]
        (folder / "00/SAMPLES.GZB").write_bytes(wire.serialize(samples))
        found = trends.records(self.dir, [self.day(0, steps=100), self.day(1, steps=300)], "en")
        running = found["sports"]["Run & fun"]
        self.assertEqual(running["best"]["distance"], {"value": 8.0, "id": "20260301-100000", "date": "2026-03-01"})
        self.assertEqual(list(running["efforts"]), [1000])
        self.assertAlmostEqual(running["efforts"][1000]["value"], 200, delta=1)
        self.assertEqual(found["days"], {"steps": {"value": 300, "date": "2026-05-30"}})

    def test_efforts_with_a_distance_that_goes_down(self):
        folder = self.dir / "U/0/20260301/E/100000"
        for name, content in session_files().items():
            path = self.dir / name[1:]
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        # the distance goes up, then down, then up again
        reached = [0, 600, 1200, 300, 900, 1500]
        samples = [wire.message(1, [wire.uint(3, 1)]), packed(11, reached, "<f")]
        (folder / "00/SAMPLES.GZB").write_bytes(wire.serialize(samples))
        found = trends.records(self.dir, [], "en")
        efforts = found["sports"]["Run & fun"]["efforts"]
        self.assertTrue(efforts)
        for record in efforts.values():
            self.assertGreater(record["value"], 0)


class BackupTest(Base):
    def setUp(self):
        super().setUp()
        self.root = self.dir / "data"
        for name in ("AAA/DEVICE.BPB", "AAA/U/0/a.BPB", "BBB/U/0/b.BPB", "AAA/U/0/c.BPB.part", "notes/x.txt"):
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(name.encode() * 50)
        settings.save_backup(settings.backup_dir(), settings.DEVICE, b"old", NOW)
        self.file = self.dir / "backup.zip"

    def test_round_trip(self):
        self.assertEqual(backup.create(self.root, self.file), 4)
        self.assertEqual(self.file.stat().st_mode & 0o777, 0o600)
        self.assertEqual([p.name for p in self.dir.glob("*.part")], [])
        self.assertEqual(backup.check(self.file), 4)
        with mock.patch.dict(os.environ, XDG_STATE_HOME=str(self.dir / "other")):
            result = backup.restore(self.file, self.dir / "new")
            self.assertEqual((result.added, result.unchanged, result.kept), (4, 0, 0))
            self.assertEqual([p.read_bytes() for p in settings.backup_dir().iterdir()], [b"old"])
        for name in ("AAA/DEVICE.BPB", "AAA/U/0/a.BPB", "BBB/U/0/b.BPB"):
            self.assertEqual((self.dir / "new" / name).read_bytes(), (self.root / name).read_bytes())
        self.assertFalse((self.dir / "new/notes").exists())

    def test_nothing_is_replaced(self):
        backup.create(self.root, self.file)
        before = self.file.read_bytes()
        with self.assertRaisesRegex(backup.BackupError, "exists"):
            backup.create(self.root, self.file)
        self.assertEqual(self.file.read_bytes(), before)
        (self.root / "AAA/U/0/a.BPB").write_bytes(b"newer")
        (self.root / "BBB/U/0/b.BPB").unlink()
        result = backup.restore(self.file, self.root)
        self.assertEqual((result.added, result.unchanged, result.kept), (1, 2, 1))
        self.assertEqual((self.root / "AAA/U/0/a.BPB").read_bytes(), b"newer")

    def test_nothing_to_save(self):
        with self.assertRaises(backup.BackupError):
            backup.create(self.dir / "empty", self.file)
        self.assertFalse(self.file.exists())

    def rewrite(self, change):
        """Make a backup, then write it again after changing its files or manifest."""
        self.file.unlink(missing_ok=True)
        backup.create(self.root, self.file)
        with zipfile.ZipFile(self.file) as z:
            content = {name: z.read(name) for name in z.namelist()}
        manifest = json.loads(content.pop(backup.MANIFEST))
        change(content, manifest)
        with zipfile.ZipFile(self.file, "w") as z:
            for name, data_ in content.items():
                z.writestr(name, data_)
            z.writestr(backup.MANIFEST, json.dumps(manifest))

    def test_damaged_or_hostile_files(self):
        first = "devices/AAA/U/0/a.BPB"

        def altered(files, manifest):
            files[first] = files[first][::-1]

        def missing(files, manifest):
            del files[first]

        def extra(files, manifest):
            files["devices/AAA/U/0/z.BPB"] = b"x"

        def newer(files, manifest):
            manifest["format"] = 2

        def renamed(name):
            def change(files, manifest):
                files[name], manifest["files"][name] = files.pop(first), manifest["files"].pop(first)

            return change

        outside = (
            "../evil",
            "/tmp/evil",
            "devices/../../evil",
            "devices/AAA/../../../evil",
            "other/AAA/x",
            "devices/x",
        )
        changes = [altered, missing, extra, newer, *map(renamed, [*outside, "settings/a/b", "devices/AAA//x"])]
        for number, change in enumerate(changes):
            with self.subTest(number):
                self.rewrite(change)
                with self.assertRaises(backup.BackupError):
                    backup.restore(self.file, self.dir / "new")
                self.assertFalse((self.dir / "new").exists())
        for content in (b"", b"not a zip", self.file.read_bytes()[:-30]):
            self.file.write_bytes(content)
            with self.assertRaises(backup.BackupError):
                backup.check(self.file)

    def test_links_do_not_lead_outside(self):
        backup.create(self.root, self.file)
        (self.dir / "outside").mkdir()
        (self.dir / "new/AAA").mkdir(parents=True)
        (self.dir / "new/AAA/U").symlink_to(self.dir / "outside")
        with self.assertRaises(backup.BackupError):
            backup.restore(self.file, self.dir / "new")
        self.assertEqual(list((self.dir / "outside").iterdir()), [])

    def test_two_restores_at_once_do_not_share_a_partial_file(self):
        roots = []
        for label in (b"first", b"second"):
            root = self.dir / label.decode()
            path = root / "AAA/U/0/a.BPB"
            path.parent.mkdir(parents=True)
            path.write_bytes(label)
            roots.append(root)
        with mock.patch.dict(os.environ, XDG_STATE_HOME=str(self.dir / "state2")):
            sources = []
            for number, root in enumerate(roots):
                source = self.dir / f"backup{number}.zip"
                backup.create(root, source)
                sources.append(source)
            barrier = threading.Barrier(2)
            real_write = Path.write_bytes

            def synchronized(path, data):
                real_write(path, data)
                if path.name == "a.BPB.part":
                    barrier.wait(timeout=10)

            errors = []

            def run(source):
                try:
                    backup.restore(source, self.dir / "new")
                except (DeviceError, ValueError, OSError) as e:
                    errors.append(e)

            with mock.patch.object(Path, "write_bytes", synchronized):
                threads = [threading.Thread(target=run, args=(source,)) for source in sources]
                for thread in threads:
                    thread.start()
                for thread in threads:
                    thread.join()
        self.assertEqual(errors, [])
        self.assertIn((self.dir / "new/AAA/U/0/a.BPB").read_bytes(), (b"first", b"second"))

    def test_an_entry_over_the_limit_is_refused(self):
        backup.create(self.root, self.file)
        with mock.patch.object(backup, "ENTRY_MAX", 10), self.assertRaises(backup.BackupError):
            backup.restore(self.file, self.dir / "new")
        self.assertFalse((self.dir / "new").exists())

    def test_restore_refuses_when_the_disk_is_too_full(self):
        backup.create(self.root, self.file)
        usage = shutil.disk_usage(self.dir)
        full = mock.patch.object(backup.shutil, "disk_usage", return_value=usage._replace(free=1))
        with full, self.assertRaisesRegex(backup.BackupError, "disk"):
            backup.restore(self.file, self.dir / "new")
        self.assertFalse((self.dir / "new").exists())


class WebTest(Base):
    def setUp(self):
        super().setUp()
        self.fake = FakeWatch(session_files())
        self.addCleanup(self.fake.close)
        ports = [Port(self.fake.path, "Fake", "AAA")]
        self.enterContext(mock.patch.object(cli, "find_ports", lambda: ports))
        self.enterContext(mock.patch.object(bluetooth, "find_ports", list))  # no real D-Bus in the tests
        (self.dir / "copy/BBB/U").mkdir(parents=True)  # a second device, not connected
        self.app = App(self.dir / "copy")
        self.server = make_server(self.app, 0)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.cookie = f"nanuk-sync-{self.server.server_port}={self.app.token}"

    def test_starting_does_not_ask_the_network_for_a_name(self):
        # That question took more than half a minute on a Mac.
        with mock.patch.object(socket, "getfqdn", side_effect=AssertionError("asked")):
            server = make_server(self.app, 0)
        server.server_close()
        self.assertEqual(server.server_address[0], "127.0.0.1")

    def request(self, method, path, body=None, **headers):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        self.addCleanup(connection.close)
        connection.request(method, path, body, {"Cookie": self.cookie, **headers})
        response = connection.getresponse()
        return response, response.read()

    def post(self, path, value):
        response, body = self.request("POST", path, json.dumps(value), **{"Content-Type": "application/json"})
        return response.status, json.loads(body)

    def put(self, root, name, content):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def storage_data(self):
        contents = {name.lstrip("/"): content for name, content in session_files().items()}
        contents["U/0/20260302/DSUM/DSUM.BPB"] = wire.serialize(
            [wire.message(1, [wire.uint(1, 2026)]), wire.uint(2, 123)]
        )
        contents["U/0/20260303/SLEEP/SLEEPRES.BPB"] = wire.serialize(
            [wire.message(1, local(2026, 3, 2, 23, 0)), wire.message(2, local(2026, 3, 3, 7, 0))]
        )
        root = self.app.root / "BBB"
        for name, content in contents.items():
            self.put(root, name, content)
        return root, contents

    def sync(self, serial):
        """Post a sync, then poll GET until the copy ends (10 s at most). Return the final state."""
        status, state = self.post(f"/api/{serial}/sync", {})
        self.assertEqual(status, 200)
        deadline = time.monotonic() + 10
        while state["running"]:
            if time.monotonic() > deadline:
                self.fail("the copy did not end in 10 s")
            time.sleep(0.05)
            state = json.loads(self.request("GET", f"/api/{serial}/sync")[1])
        return state

    def test_access(self):
        self.assertEqual(self.request("GET", "/api/AAA/history")[0].status, 200)
        self.assertEqual(self.request("GET", "/api/AAA/history", Cookie="")[0].status, 403)
        self.assertEqual(self.request("GET", "/?token=wrong", Cookie="")[0].status, 403)
        self.assertEqual(self.request("GET", "/", Host="evil.test")[0].status, 403)
        self.assertEqual(self.request("POST", "/api/AAA/sync", "{}", **{"Content-Type": "text/plain"})[0].status, 415)
        response, _ = self.request("GET", f"/?token={self.app.token}", Cookie="")
        self.assertEqual((response.status, response.getheader("Location")), (303, "/"))
        self.assertIn("HttpOnly; SameSite=Strict", response.getheader("Set-Cookie"))

    def test_javascript_routes(self):
        for name in ("app.js", "aurora.js", "arrange.js"):
            with self.subTest(name=name):
                response, body = self.request("GET", f"/{name}")
                self.assertEqual(response.status, 200)
                self.assertEqual(response.getheader("Content-Type"), "text/javascript; charset=utf-8")
                self.assertEqual(body, files("nanuk_sync").joinpath("static", name).read_bytes())

    def test_language(self):
        for headers, path, expected in (
            ({"Accept-Language": "fr-FR,fr;q=0.9"}, "/api/texts", "Français"),
            ({"Accept-Language": "fr"}, "/api/texts?lang=en", "English"),
            ({}, "/api/texts", "English"),
        ):
            with self.subTest(path, **headers):
                self.assertEqual(json.loads(self.request("GET", path, **headers)[1])["language"], expected)
        body = self.request("GET", "/api/BBB/settings", **{"Accept-Language": "fr"})[1]
        self.assertIn("n'est pas branché", json.loads(body)["error"])
        self.assertEqual(json.loads(self.request("GET", "/api/app")[1])["languages"], i18n.languages())

    def test_sync_then_browse(self):
        result = self.sync("AAA")
        self.assertEqual(result["copied"], 8)
        history = json.loads(self.request("GET", "/api/AAA/history")[1])
        session_id = history["sessions"][0]["id"]
        detail = json.loads(self.request("GET", f"/api/AAA/session/{session_id}")[1])
        self.assertEqual(detail["exercises"][0]["points"]["hr"], [100, None, 120, 130])
        response, body = self.request("GET", f"/export/AAA/{session_id}.gpx")
        self.assertIn(f'filename="{session_id}.gpx"', response.getheader("Content-Disposition"))
        self.assertIn(b"<gpx", body)
        self.assertEqual(self.request("GET", "/api/AAA/session/0-0")[0].status, 404)
        overview = json.loads(self.request("GET", "/api/AAA/overview")[1])
        self.assertEqual(overview["records"]["sports"]["Run & fun"]["count"], 1)
        self.assertEqual(self.request("GET", "/api/AAA/night/2026-03-01")[0].status, 404)
        self.assertEqual(self.request("GET", "/api/AAA/night/2026-99-99")[0].status, 400)

    def test_backup(self):
        self.assertEqual(self.request("GET", "/backup.zip", Cookie="")[0].status, 403)
        self.sync("AAA")
        response, body = self.request("GET", "/backup.zip")
        self.assertEqual((response.status, response.getheader("Content-Type")), (200, "application/zip"))
        self.assertRegex(response.getheader("Content-Disposition"), r'filename="nanuk-sync-[\d-]+\.zip"')
        lost = next((self.dir / "copy/AAA/U/0").rglob("TSESS.BPB"))
        content = lost.read_bytes()
        lost.unlink()
        response, answer = self.request("POST", "/api/restore", body, **{"Content-Type": "application/zip"})
        self.assertEqual((response.status, json.loads(answer)["added"]), (200, 1))
        self.assertEqual(lost.read_bytes(), content)
        for kind, sent, status in (
            ("application/zip", b"no", 400),
            ("text/plain", body, 415),
            ("application/json", body, 415),
        ):
            with self.subTest(kind):
                self.assertEqual(self.request("POST", "/api/restore", sent, **{"Content-Type": kind})[0].status, status)

    def test_devices_are_kept_apart(self):
        self.sync("AAA")
        devices = json.loads(self.request("GET", "/api/devices")[1])
        self.assertEqual([(d["serial"], d["connected"]) for d in devices], [("AAA", True), ("BBB", False)])
        self.assertIsNotNone(devices[0]["last_copy"])
        self.assertIsNone(devices[1]["last_copy"])
        self.assertEqual(json.loads(self.request("GET", "/api/BBB/history")[1]), {"sessions": [], "days": []})
        self.assertEqual(self.request("GET", "/api/BBB/overview")[0].status, 200)
        self.assertEqual(self.request("GET", "/api/BBB/settings")[0].status, 503)
        for path in ("/api/../history", "/api/%2e%2e/history", "/api/..%2fAAA/history", "/export/%2e%2e/1-1.gpx"):
            with self.subTest(path):
                self.assertIn(self.request("GET", path)[0].status, (400, 404))

    def test_settings(self):
        self.assertEqual(self.post("/api/AAA/settings", {"weight": "9999"})[0], 400)
        self.assertEqual(self.post("/api/AAA/settings", {"weight": 80})[0], 400)
        self.assertEqual(self.post("/api/AAA/settings", ["weight"])[0], 400)
        status, result = self.post("/api/AAA/settings", {"alarm.time": "07:15"})
        self.assertEqual((status, result["changed"][0]["new"]), (200, "07:15"))
        response, body = self.request("GET", "/api/AAA/settings")
        found = json.loads(body)
        self.assertEqual(response.status, 200)
        self.assertTrue(found["live"])
        self.assertIsNone(found["date"])
        values = {item["key"]: item["value"] for item in found["items"]}
        self.assertEqual(values["alarm.time"], "07:15")

    def test_settings_come_from_copy_when_unplugged(self):
        self.sync("AAA")
        live = json.loads(self.request("GET", "/api/AAA/settings")[1])
        with mock.patch.object(cli, "find_ports", list):
            response, body = self.request("GET", "/api/AAA/settings")
        found = json.loads(body)
        stamp = last_copy(self.app.root / "AAA")
        self.assertEqual(response.status, 200)
        self.assertFalse(found["live"])
        self.assertIsNotNone(stamp)
        self.assertEqual(found["date"], stamp.isoformat())
        self.assertEqual(found["items"], live["items"])

    def test_settings_without_watch_or_copy_is_503(self):
        response, body = self.request("GET", "/api/CCC/settings")
        self.assertEqual(response.status, 503)
        self.assertIn("error", json.loads(body))

    def test_storage_route(self):
        root, contents = self.storage_data()
        with mock.patch.object(Path, "home", return_value=self.dir):
            response, body = self.request("GET", "/api/BBB/storage")
        self.assertEqual(response.status, 200)
        self.assertEqual(
            json.loads(body),
            {
                "directory": "~/copy",
                "real": None,
                "files": len(contents),
                "bytes": sum(len(content) for content in contents.values()),
                "days": 2,
                "nights": 1,
                "sessions": 1,
                "first": "2026-03-01",
                "last": "2026-03-03",
                "settings_backups": "~/state/nanuk-sync/backups",
            },
        )
        data.set_start_date(root, date(2026, 3, 2))
        filtered = self.app.storage("BBB")
        self.assertEqual((filtered["days"], filtered["sessions"]), (2, 0))
        self.assertEqual((filtered["first"], filtered["last"]), ("2026-03-02", "2026-03-03"))

    def test_storage_route_with_a_symbolic_link(self):
        self.storage_data()
        link = self.dir / "linked"
        link.symlink_to(self.app.root, target_is_directory=True)
        self.app.root = link
        with mock.patch.object(Path, "home", return_value=self.dir):
            response, body = self.request("GET", "/api/BBB/storage")
        found = json.loads(body)
        self.assertEqual(response.status, 200)
        self.assertEqual(found["directory"], "~/linked")
        self.assertEqual(found["real"], "~/copy")

    def test_storage_skips_a_file_that_vanishes(self):
        root, contents = self.storage_data()
        name = "U/0/20260301/E/100000/00/SPORT.BPB"
        missing = root / name
        real_stat = Path.stat

        def vanish(path, *args, **kwargs):
            if path == missing:
                path.unlink()
                raise FileNotFoundError(path)
            return real_stat(path, *args, **kwargs)

        with mock.patch.object(Path, "stat", vanish):
            found = self.app.storage("BBB")
        self.assertEqual(found["files"], len(contents) - 1)
        self.assertEqual(found["bytes"], sum(len(content) for content in contents.values()) - len(contents[name]))
        self.assertEqual(found["sessions"], 1)

    def test_a_client_that_stops_is_dropped(self):
        with mock.patch.object(Handler, "timeout", 0.3):
            server = make_server(self.app, 0)
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            with socket.create_connection(("127.0.0.1", server.server_port), timeout=5) as connection:
                connection.settimeout(5)
                try:
                    data = connection.recv(1)
                except ConnectionResetError:
                    data = b""
                self.assertEqual(data, b"")  # the server closed the idle connection


if __name__ == "__main__":
    unittest.main()
