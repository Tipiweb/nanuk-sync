"""Tests of the web app's background copies: states, Bluetooth, stopping. Invented data, no device, no D-Bus."""

import http.client
import json
import tempfile
import threading
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

from fake import device_settings, physical, preferences

from nanuk_sync import bluetooth, cli, i18n, settings, web
from nanuk_sync.device import DeviceError, Port
from nanuk_sync.sync import SETTLED_FILE, Report
from nanuk_sync.web import App, make_server

FILES = ("/U/0/20260301/A.BPB", "/U/0/20260302/B.BPB")


class Copy:
    """A fake cli.sync_port: reads two files, then waits or fails, as the test commands."""

    def __init__(self):
        self.calls = []  # the ports the copy was started with
        self.started = threading.Event()  # set once the files have been read
        self.release = threading.Event()  # set by the test to let the copy go on
        self.returned = threading.Event()  # set when the fake returns normally
        self.raised = threading.Event()  # set when the fake exits by an exception
        self.spin = False  # read files again and again until progress raises
        self.error = None  # called in the copy thread; the exception it returns is raised
        self.report = Report(copied=list(FILES), unchanged=1, refused=["/U/0/20260303/C.BPB"])
        self.clock_checked = (1.4, True)  # what fix_clock returns over USB

    def __call__(
        self, port, directory, everything=False, clock=True, progress=lambda path, share: None, copied=lambda r, t: None
    ):
        self.calls.append(port)
        try:
            return self._run(port, directory, progress)
        except Exception:
            self.raised.set()
            raise

    def _run(self, port, directory, progress):
        if self.spin:
            progress(FILES[0], 0.0)
            self.started.set()
            while True:
                progress(FILES[0], 0.0)
                self.release.wait(0.01)  # an Event wait with a timeout, not a sleep
        progress("/U/0/", None)  # a folder: not a file copied
        for n, path in enumerate(FILES):
            progress(path, n / len(FILES))
        self.started.set()
        self.release.wait(5)
        if self.error is not None:
            raise self.error()
        self.returned.set()
        # Like the real sync_port: over Bluetooth the clock is not checked.
        checked = None if port.bluetooth else self.clock_checked
        return self.report, checked, Path(directory) / port.serial


class StubWatch:
    """A watch that answers the battery and the clock, for devices()."""

    def __init__(self):
        self.opened = threading.Event()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def battery(self):
        self.opened.set()
        return 80

    def clock(self):
        self.opened.set()
        return datetime(2026, 5, 4, 12, 0, tzinfo=UTC)


class WebSyncTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = Path(directory.name)
        i18n.use("en")
        self.app = App(self.dir)
        self.addCleanup(self.app.stop)
        self.usb = Port("/dev/ttyACM0", "Polar Grit X Pro", "AAA")
        self.usb_ports = [self.usb]
        self.ble_ports = []
        self.ble_error = None
        self.copy = Copy()
        self.enterContext(mock.patch.object(cli, "find_ports", lambda: list(self.usb_ports)))
        self.enterContext(mock.patch.object(bluetooth, "find_ports", self._find_ble))
        self.enterContext(mock.patch.object(cli, "sync_port", self.copy))

    def _find_ble(self):
        if self.ble_error is not None:
            raise self.ble_error
        return list(self.ble_ports)

    def finish(self, serial="AAA"):
        """Let the running copy go on; stop() joins its thread. Return the final state."""
        self.assertTrue(self.copy.started.wait(5), "the copy did not start")
        self.copy.release.set()
        self.app.stop()
        return self.app.sync_state(serial)

    def test_no_copy_yet(self):
        self.assertEqual(self.app.sync_state("AAA"), {"running": False})

    def test_running_then_done(self):
        state = self.app.sync("AAA", {})
        self.assertTrue(state["running"])
        self.assertFalse(state["bluetooth"])
        self.assertTrue(self.copy.started.wait(5))
        self.assertEqual(self.app.sync_state("AAA"), {"running": True, "bluetooth": False, "files": 2, "share": 0.5})
        self.assertEqual(
            self.finish(),
            {
                "running": False,
                "bluetooth": False,
                "files": 2,
                "share": 0.5,
                "copied": 2,
                "refused": 1,
                "drift": 1,
                "zone": True,
            },
        )

    def test_error_state(self):
        self.copy.error = lambda: DeviceError(i18n.t("error.timeout"))
        self.app.sync("AAA", {})
        state = self.finish()
        self.assertFalse(state["running"])
        self.assertEqual(state["files"], 2)
        self.assertEqual(state["error"], i18n.t("error.timeout"))
        self.assertNotIn("copied", state)

    def test_unexpected_exception_ends_the_state(self):
        self.copy.error = lambda: RuntimeError("unexpected")
        self.app.sync("AAA", {})
        state = self.finish()
        self.assertFalse(state["running"])
        self.assertEqual(state["error"], "unexpected")
        self.assertEqual(state["files"], 2)

    def test_refused_bodies(self):
        bodies = (["bluetooth"], "text", {"bluetooth": "yes"}, {"bluetooth": 1}, {"bluetooth": None}, {"extra": True})
        for body in bodies:
            with self.subTest(body=body):
                with self.assertRaises(ValueError) as caught:
                    self.app.sync("AAA", body)
                self.assertEqual(str(caught.exception), i18n.t("error.request"))
        self.assertEqual(self.copy.calls, [])
        self.assertEqual(self.app.sync_state("AAA"), {"running": False})

    def test_second_post_starts_nothing(self):
        self.copy.spin = True
        self.app.sync("AAA", {})
        self.assertTrue(self.copy.started.wait(5))
        state = self.app.sync("AAA", {"bluetooth": False})
        self.assertTrue(state["running"])
        self.assertEqual(len(self.copy.calls), 1)
        self.app.stop()
        self.assertFalse(self.app.sync_state("AAA")["running"])

    def test_two_simultaneous_posts_start_one_copy(self):
        self.copy.spin = True
        barrier = threading.Barrier(3)
        states = []

        def post():
            barrier.wait(5)
            states.append(self.app.sync("AAA", {}))

        threads = [threading.Thread(target=post) for _ in range(2)]
        for thread in threads:
            thread.start()
        barrier.wait(5)
        for thread in threads:
            thread.join(5)
        self.assertTrue(self.copy.started.wait(5))
        self.assertEqual(len(self.copy.calls), 1)
        self.assertEqual(len(states), 2)
        self.assertTrue(all(state["running"] for state in states))
        self.app.stop()

    def test_devices_does_not_wait_for_a_copy(self):
        self.copy.spin = True
        stub = StubWatch()
        self.enterContext(mock.patch.object(cli, "open_watch", lambda port: stub))
        self.app.sync("AAA", {})
        self.assertTrue(self.copy.started.wait(5))  # the copy holds app.lock inside the fake
        done = threading.Event()
        items = []

        def browse():
            items.extend(self.app.devices())
            done.set()

        thread = threading.Thread(target=browse)
        thread.start()
        self.assertTrue(done.wait(5), "devices() waited for the copy")
        thread.join(5)
        self.assertFalse(stub.opened.is_set(), "devices() opened the watch during a copy")
        (item,) = items
        self.assertEqual(item["serial"], "AAA")
        self.assertTrue(item["connected"])
        self.assertFalse(item["bluetooth"])
        self.assertTrue(item["syncing"])
        self.assertNotIn("battery", item)
        self.assertNotIn("clock", item)
        self.app.stop()

    def test_paired_only_watch_is_listed(self):
        self.usb_ports.clear()
        self.ble_ports.append(Port("/org/bluez/hci0/dev_CC", "Polar Grit X Pro", "CCC", bluetooth=True))
        (item,) = self.app.devices()
        self.assertEqual(item["serial"], "CCC")
        self.assertEqual(item["name"], "Polar Grit X Pro")
        self.assertFalse(item["connected"])
        self.assertTrue(item["bluetooth"])
        self.assertFalse(item["syncing"])
        self.assertNotIn("battery", item)
        self.assertNotIn("clock", item)

    def test_bluetooth_error_is_ignored_by_devices(self):
        self.ble_error = DeviceError("no BlueZ")
        stub = StubWatch()
        self.enterContext(mock.patch.object(cli, "open_watch", lambda port: stub))
        (item,) = self.app.devices()
        self.assertEqual(item["serial"], "AAA")
        self.assertTrue(item["connected"])
        self.assertFalse(item["bluetooth"])
        self.assertFalse(item["syncing"])
        self.assertEqual(item["battery"], 80)
        self.assertIn("clock", item)
        self.assertTrue(stub.opened.is_set())

    def test_drift_and_zone_are_null_over_bluetooth(self):
        self.usb_ports.clear()
        self.ble_ports.append(Port("/org/bluez/hci0/dev_AA", "Polar Grit X Pro", "AAA", bluetooth=True))
        state = self.app.sync("AAA", {"bluetooth": True})
        self.assertTrue(state["running"])
        self.assertTrue(state["bluetooth"])
        final = self.finish()
        self.assertTrue(self.copy.calls[0].bluetooth)
        self.assertEqual(
            final,
            {
                "running": False,
                "bluetooth": True,
                "files": 2,
                "share": 0.5,
                "copied": 2,
                "refused": 1,
                "drift": None,
                "zone": None,
            },
        )

    def test_stop_during_a_copy(self):
        self.copy.spin = True
        self.app.sync("AAA", {})
        self.assertTrue(self.copy.started.wait(5))
        thread = self.app._threads["AAA"]  # white-box: to check that stop() joins it
        self.app.stop()
        self.assertFalse(thread.is_alive(), "stop() did not join the copy thread")
        state = self.app.sync_state("AAA")
        self.assertFalse(state["running"])
        self.assertGreaterEqual(state["files"], 1)
        self.assertNotIn("error", state)
        self.assertNotIn("copied", state)
        self.assertTrue(self.copy.raised.is_set(), "the copy was not interrupted inside sync_port")
        self.assertFalse(self.copy.returned.is_set())

    def test_stop_while_waiting_for_the_lock(self):
        self.copy.spin = True
        self.usb_ports.append(Port("/dev/ttyACM1", "Polar Grit X Pro", "BBB"))
        self.app.sync("AAA", {})
        self.assertTrue(self.copy.started.wait(5))  # AAA's copy holds app.lock
        waiting = self.app.sync("BBB", {})
        self.assertTrue(waiting["running"])  # BBB's thread started and waits for the lock
        self.app.stop()
        self.assertEqual([port.serial for port in self.copy.calls], ["AAA"])  # BBB never started its copy
        self.assertEqual(self.app.sync_state("BBB"), {"running": False, "bluetooth": False, "files": 0, "share": None})
        state = self.app.sync_state("AAA")
        self.assertFalse(state["running"])
        self.assertNotIn("error", state)

    def test_settings_during_a_copy_use_the_copy_without_waiting(self):
        self.enterContext(mock.patch.object(web, "PATIENCE", 0.01))
        root = self.dir / "AAA"
        for remote, content in (
            (settings.DEVICE, device_settings()),
            (settings.PREFERENCES, preferences()),
            (settings.PHYSICAL, physical()),
        ):
            path = root / remote.lstrip("/")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        (root / SETTLED_FILE).write_bytes(b"{}\n")
        self.copy.spin = True
        self.app.sync("AAA", {})
        self.assertTrue(self.copy.started.wait(5))
        found = self.app.settings("AAA")
        self.assertFalse(found["live"])
        self.assertIsNotNone(found["date"])
        values = {item["key"]: item["value"] for item in found["items"]}
        self.assertEqual(values["alarm.time"], "06:00")
        self.app.stop()

    def test_a_request_during_a_copy_is_answered_and_not_left_waiting(self):
        self.enterContext(mock.patch.object(web, "PATIENCE", 0.01))
        self.copy.spin = True
        self.app.sync("AAA", {})
        self.assertTrue(self.copy.started.wait(5))
        for request in (
            lambda: self.app.change("AAA", {"weight": "80"}),
            lambda: self.app.start_date("AAA", {"start": None}),
        ):
            with self.assertRaisesRegex(DeviceError, "a copy is running"):
                request()
        self.app.stop()
        self.assertEqual(self.app.start_date("AAA", {"start": None}), {"start": None})  # the lock is free again


class HttpSyncTest(unittest.TestCase):
    """The sync routes over HTTP: the status codes and the language of the request."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = Path(directory.name)
        i18n.use("en")
        self.app = App(self.dir)
        self.addCleanup(self.app.stop)
        self.usb_ports = [Port("/dev/ttyACM0", "Polar Grit X Pro", "AAA")]
        self.copy = Copy()
        self.enterContext(mock.patch.object(cli, "find_ports", lambda: list(self.usb_ports)))
        self.enterContext(mock.patch.object(bluetooth, "find_ports", list))
        self.enterContext(mock.patch.object(cli, "sync_port", self.copy))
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

    def post(self, path, value, **headers):
        return self.request("POST", path, json.dumps(value), **{"Content-Type": "application/json", **headers})

    def test_refused_bodies_are_400(self):
        for body in ({"bluetooth": "yes"}, ["bluetooth"]):
            with self.subTest(body=body):
                status, answer = self.post("/api/AAA/sync", body)
                self.assertEqual(status, 400)
                self.assertEqual(answer, {"error": i18n.t("error.request")})
        self.assertEqual(self.copy.calls, [])

    def test_backup_during_a_copy(self):
        self.enterContext(mock.patch.object(web, "PATIENCE", 0.01))
        self.copy.spin = True
        self.post("/api/AAA/sync", {})
        self.assertTrue(self.copy.started.wait(5))
        status, answer = self.request("GET", "/backup.zip")
        self.assertEqual((status, answer), (503, {"error": i18n.catalog("en")["error.copying"]}))

    def test_absent_watch_is_503_at_once(self):
        status, answer = self.post("/api/ZZZ/sync", {})
        self.assertEqual(status, 503)
        self.assertIn("error", answer)
        self.assertEqual(self.copy.calls, [])

    def test_error_speaks_the_language_of_the_request(self):
        self.copy.error = lambda: DeviceError(i18n.t("error.timeout"))
        status, state = self.post("/api/AAA/sync", {}, **{"Accept-Language": "fr"})
        self.assertEqual(status, 200)
        self.assertTrue(state["running"])
        self.assertTrue(self.copy.started.wait(5))
        # The copy waits for release, so its thread is still registered here.
        thread = self.app._threads["AAA"]  # white-box: to wait for the copy thread
        self.copy.release.set()
        thread.join(5)
        self.assertFalse(thread.is_alive())
        status, state = self.request("GET", "/api/AAA/sync")
        self.assertEqual(status, 200)
        self.assertFalse(state["running"])
        self.assertEqual(state["error"], i18n.catalog("fr")["error.timeout"])
        self.assertNotEqual(state["error"], i18n.catalog("en")["error.timeout"])


if __name__ == "__main__":
    unittest.main()
