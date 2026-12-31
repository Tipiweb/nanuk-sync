"""Tests for nanuk auto: a simulated clock, fake ports, no real sleep,
and no real systemctl, launchctl, notify-send or osascript.

The watch is the simulated one of tests/fake.py, on a pseudo-terminal; the
loop gets a scripted list of scans, a clock that only the fake sleep moves
forward, and a sleep that raises KeyboardInterrupt when the script is over,
which is how Ctrl+C stops the loop.
"""

import os
import plistlib
import re
import subprocess
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
from fake import FakeWatch

from nanuk_sync import auto, cli, device, i18n, wire
from nanuk_sync.device import GET, DeviceError, Port, StatusError, Watch
from nanuk_sync.sync import pull
from nanuk_sync.web import App

SERIAL = "INVENTED001"


def fake_subprocess(record) -> types.SimpleNamespace:
    """A subprocess module whose run() is replaced, seen by auto.py only."""
    return types.SimpleNamespace(
        run=record,
        CalledProcessError=subprocess.CalledProcessError,
        SubprocessError=subprocess.SubprocessError,
    )


class RefusingWatch(FakeWatch):
    """A simulated watch that answers a status code to the listing of chosen folders."""

    def __init__(self, refusals, files=None):
        super().__init__(files)
        self.refusals = refusals

    def _answer(self, message):
        head = int.from_bytes(message[:2], "little")
        if not head & 0x8000:
            operation = {f.number: f.value for f in wire.parse(message[2 : 2 + head])}
            path = operation[2].decode()
            if operation[1] == GET and path.endswith("/") and path in self.refusals:
                self._status(self.refusals[path])
                return
        super()._answer(message)


class BusyWatch(FakeWatch):
    """A simulated watch that answers 202 (system busy) to every folder listing."""

    def _answer(self, message):
        head = int.from_bytes(message[:2], "little")
        if not head & 0x8000:
            operation = {f.number: f.value for f in wire.parse(message[2 : 2 + head])}
            if operation[1] == GET and operation[2].decode().endswith("/"):
                self._status(202)
                return
        super()._answer(message)


class ClockRefusingWatch(FakeWatch):
    """A simulated watch whose copy succeeds but whose clock query is refused."""

    def _answer(self, message):
        head = int.from_bytes(message[:2], "little")
        if head & 0x8000 and (head & 0x7FFF) == 4:  # the local time query
            self._status(200)
            return
        super()._answer(message)


class RunTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = Path(directory.name)
        i18n.use("en")

    def start(self, files=None) -> Port:
        self.fake = FakeWatch(files)
        self.addCleanup(self.fake.close)
        return Port(self.fake.path, "Invented Watch", SERIAL)

    def run_loop(self, scans, interval=30.0, device=None):
        """Run auto.run over scripted scans; return (lines, notifications, sleeps).

        Each entry of scans is a list of ports, or an exception that
        find_ports raises. When the script is over, the fake sleep raises
        KeyboardInterrupt.
        """
        clock = [0.0]
        count = [0]
        lines, notes, sleeps = [], [], []

        def find_ports():
            scan = scans[count[0]]
            count[0] += 1
            if isinstance(scan, Exception):
                raise scan
            return scan

        def sleep(seconds):
            sleeps.append(seconds)
            clock[0] += seconds
            if count[0] >= len(scans):
                raise KeyboardInterrupt

        with mock.patch.object(auto, "find_ports", find_ports), self.assertRaises(KeyboardInterrupt):
            auto.run(
                self.dir,
                device,
                interval=interval,
                sleep=sleep,
                now=lambda: clock[0],
                notify=lambda title, text: notes.append((title, text)),
                out=lines.append,
            )
        return lines, notes, sleeps

    def copied(self, lines):
        return [line for line in lines if "files copied" in line]

    def test_copies_once_when_plugged_in(self):
        port = self.start()
        lines, notes, sleeps = self.run_loop([[], [port], [port], [port]])
        self.assertEqual(len(self.copied(lines)), 1)
        self.assertEqual(notes, [("Nanuk Sync", "3 files copied from the watch.")])
        self.assertEqual(sleeps, [30.0] * 4)
        self.assertTrue((self.dir / SERIAL / "U/0/S/PREFS.BPB").exists())

    def test_copied_again_after_six_hours(self):
        port = self.start()
        lines, notes, _ = self.run_loop([[port]] * 8, interval=3600.0)
        self.assertEqual(len(self.copied(lines)), 2)
        # The copy after six hours copied nothing new: no notification for it.
        self.assertEqual(notes, [("Nanuk Sync", "3 files copied from the watch.")])

    def test_absent_before_a_second_copy(self):
        port = self.start()
        lines, notes, _ = self.run_loop([[port], [], [port], [port]])
        self.assertEqual(len(self.copied(lines)), 2)
        # Plugged in again with nothing new: "up to date", not "0 files".
        self.assertEqual(
            notes,
            [
                ("Nanuk Sync", "3 files copied from the watch."),
                ("Nanuk Sync", "The watch is already up to date."),
            ],
        )

    def test_only_the_asked_device_is_copied(self):
        port = self.start()
        other = Port("/nonexistent-invented", "Other Watch", "INVENTED002")
        lines, _, _ = self.run_loop([[other, port]], device=SERIAL)
        self.assertEqual(len(self.copied(lines)), 1)
        self.assertFalse([line for line in lines if "trying again" in line])

    def test_a_failing_device_is_tried_again_with_growing_pauses(self):
        gone = Port("/nonexistent-invented", "Invented Watch", SERIAL)
        lines, notes, sleeps = self.run_loop([[gone]] * 7, interval=600.0)
        failed = [line for line in lines if "trying again in" in line]
        pauses = [int(re.search(r"in (\d+) seconds", line).group(1)) for line in failed]
        self.assertEqual(pauses, [60, 120, 240, 480, 600, 600, 600])  # capped at ten minutes
        self.assertEqual(notes, [])
        self.assertEqual(sleeps, [600.0] * 7)

    def test_a_busy_device_does_not_stop_the_loop(self):
        port = self.start()
        real = cli.sync_port
        calls = [0]

        def sometimes_busy(port, directory, **kwargs):
            calls[0] += 1
            if calls[0] < 3:
                raise DeviceError("system busy")
            return real(port, directory, **kwargs)

        with mock.patch.object(cli, "sync_port", sometimes_busy):
            lines, notes, _ = self.run_loop([[port]] * 5, interval=60.0)
        self.assertEqual(calls[0], 3)
        self.assertEqual(len([line for line in lines if "trying again in" in line]), 2)
        self.assertEqual(len(self.copied(lines)), 1)
        self.assertEqual(len(notes), 1)

    def test_a_failed_look_changes_nothing(self):
        port = self.start()
        lines, _, _ = self.run_loop([DeviceError("ioreg failed"), [port], [port]])
        self.assertEqual(len([line for line in lines if "cannot look for devices" in line]), 1)
        self.assertEqual(len(self.copied(lines)), 1)  # still seen as newly connected

    def test_a_watch_busy_to_every_folder_is_retried(self):
        fake = BusyWatch()
        self.addCleanup(fake.close)
        port = Port(fake.path, "Invented Watch", SERIAL)
        with mock.patch.object(device, "BUSY_DELAY", 0):
            lines, notes, _ = self.run_loop([[port]] * 4, interval=60.0)
        failed = [line for line in lines if "trying again in" in line]
        pauses = [int(re.search(r"in (\d+) seconds", line).group(1)) for line in failed]
        self.assertEqual(pauses, [60, 120, 240])
        self.assertFalse(self.copied(lines))  # no false success with "0 files copied"
        self.assertEqual(notes, [])

    def test_auto_says_what_was_copied_when_the_clock_fails(self):
        fake = ClockRefusingWatch()
        self.addCleanup(fake.close)
        port = Port(fake.path, "Invented Watch", SERIAL)
        lines, notes, _ = self.run_loop([[port], [port]], interval=60.0)
        self.assertTrue(self.copied(lines))  # the copy is said before the clock fails
        self.assertTrue([line for line in lines if "trying again in" in line])
        self.assertEqual(notes, [])

    def test_each_line_is_flushed(self):
        port = self.start()
        stdout = mock.Mock()

        def find_ports():
            return [port]

        def sleep(seconds):
            raise KeyboardInterrupt

        with (
            mock.patch.object(auto, "find_ports", find_ports),
            mock.patch("sys.stdout", stdout),
            self.assertRaises(KeyboardInterrupt),
        ):
            auto.run(self.dir, sleep=sleep, now=lambda: 0.0, notify=lambda *args: None)
        self.assertGreaterEqual(stdout.flush.call_count, 2)  # started, copied, clock


class PullRefusalTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = Path(directory.name)
        i18n.use("en")

    def open(self, fake):
        self.addCleanup(fake.close)
        watch = Watch(fake.path, timeout=2)
        self.addCleanup(watch.close)
        return watch

    def test_a_watch_busy_to_every_folder_is_raised(self):
        with mock.patch.object(device, "BUSY_DELAY", 0), self.assertRaises(StatusError) as caught:
            pull(self.open(BusyWatch()), self.dir / "copy")
        self.assertEqual(caught.exception.code, 202)

    def test_a_refusal_of_the_root_is_raised(self):
        with self.assertRaises(StatusError) as caught:
            pull(self.open(RefusingWatch({"/": 106})), self.dir / "copy")
        self.assertEqual(caught.exception.code, 106)

    def test_busy_inside_the_tree_is_raised(self):
        for code in device.BUSY:
            with (
                self.subTest(code=code),
                mock.patch.object(device, "BUSY_DELAY", 0),
                self.assertRaises(StatusError) as caught,
            ):
                pull(self.open(RefusingWatch({"/U/0/S/": code})), self.dir / "copy")
            self.assertEqual(caught.exception.code, code)

    def test_the_service_always_names_the_folder(self):
        with mock.patch.object(auto, "install") as install:
            cli.main(["--dir", str(self.dir), "auto", "--install"])
            install.assert_called_once_with(self.dir, None)
        with mock.patch.object(auto, "install") as install:
            cli.main(["auto", "--install"])
            install.assert_called_once_with(cli.default_dir(), None)

    def test_other_refusals_stay_counted(self):
        report = pull(self.open(RefusingWatch({"/U/0/S/": 106})), self.dir / "copy")
        self.assertEqual(report.refused, ["/U/0/S/"])
        self.assertEqual(report.copied, [])

    def test_the_web_app_shows_the_error(self):
        """A busy watch is an error for the page, never a copy of 0 files."""
        fake = BusyWatch()
        self.addCleanup(fake.close)
        port = Port(fake.path, "Invented Watch", SERIAL)
        app = App(self.dir)
        with (
            mock.patch.object(device, "BUSY_DELAY", 0),
            mock.patch.object(cli, "find_ports", return_value=[port]),
        ):
            app.sync(SERIAL, {})
            for thread in list(app._threads.values()):
                thread.join(10)
        state = app.sync_state(SERIAL)
        self.assertFalse(state["running"])
        self.assertIn("202", state["error"])
        self.assertNotIn("copied", state)


class SyncCommandTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = Path(directory.name)
        i18n.use("en")

    def test_sync_says_what_was_copied_when_the_clock_fails(self):
        fake = ClockRefusingWatch()
        self.addCleanup(fake.close)
        port = Port(fake.path, "Invented Watch", SERIAL)
        out, err = StringIO(), StringIO()
        with (
            mock.patch.object(cli, "find_ports", return_value=[port]),
            redirect_stdout(out),
            redirect_stderr(err),
        ):
            code = cli.main(["--lang", "en", "--dir", str(self.dir), "sync"])
        self.assertEqual(code, 1)
        self.assertIn("files copied", out.getvalue())  # said before the clock failed
        self.assertIn("refused", err.getvalue())


class InstallTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = Path(directory.name)
        i18n.use("en")
        self.commands = []

        def record(command, **kwargs):
            self.commands.append(command)
            return subprocess.CompletedProcess(command, 0, stdout=b"", stderr=b"")

        patcher = mock.patch.object(auto, "subprocess", fake_subprocess(record))
        patcher.start()
        self.addCleanup(patcher.stop)

    def linux(self):
        env = {"XDG_CONFIG_HOME": str(self.dir / "config"), "HOME": str(self.dir / "home")}
        return mock.patch.dict(os.environ, env, clear=True), mock.patch.object(sys, "platform", "linux")

    def mac(self):
        env = mock.patch.dict(os.environ, {"HOME": str(self.dir / "home")}, clear=True)
        return env, mock.patch.object(sys, "platform", "darwin")

    def checked(self, *extra):
        """The pre-install check: the installed command with --version."""
        return [sys.executable, "-m", "nanuk_sync", *extra, "--version"]

    def test_install_linux(self):
        env, platform = self.linux()
        out = StringIO()
        with env, platform, redirect_stdout(out):
            auto.install()
        unit = self.dir / "config/systemd/user" / auto.UNIT
        content = unit.read_text("utf-8")
        self.assertTrue(content.startswith(auto.MARKER))
        self.assertIn(sys.executable, content)
        self.assertIn('"nanuk_sync" "auto"', content)  # every argument is quoted
        self.assertNotIn("--dir", content)  # not given: not in the command
        self.assertIn("Restart=on-failure", content)  # a crash must not end the service for ever
        self.assertIn(f"RestartSec={auto.RESTART_SEC}", content)
        self.assertEqual(out.getvalue().strip(), str(unit))  # every file written is printed
        self.assertEqual(
            self.commands,
            [
                self.checked(),
                ["systemctl", "--user", "daemon-reload"],
                ["systemctl", "--user", "enable", auto.UNIT],
                ["systemctl", "--user", "restart", auto.UNIT],
            ],
        )
        self.assertFalse(any("sudo" in part for command in self.commands for part in command))

    def test_install_keeps_dir_and_device_when_given(self):
        env, platform = self.linux()
        given = self.dir / "elsewhere"
        with env, platform, redirect_stdout(StringIO()):
            auto.install(given, "INVENTED009")
        content = (self.dir / "config/systemd/user" / auto.UNIT).read_text("utf-8")
        self.assertIn(f'"--dir" "{given}"', content)
        self.assertIn('"--device" "INVENTED009"', content)
        self.assertEqual(self.commands[0], self.checked("--dir", str(given), "--device", "INVENTED009"))

    def test_install_linux_refuses_a_file_we_did_not_write(self):
        env, platform = self.linux()
        unit = self.dir / "config/systemd/user" / auto.UNIT
        unit.parent.mkdir(parents=True)
        unit.write_text("# someone else's unit\n", "utf-8")
        with env, platform, self.assertRaises(DeviceError):
            auto.install()
        self.assertEqual(unit.read_text("utf-8"), "# someone else's unit\n")
        self.assertEqual(self.commands, [self.checked()])  # the check ran, nothing was enabled

    def test_a_second_install_restarts_the_service(self):
        env, platform = self.linux()
        with env, platform, redirect_stdout(StringIO()):
            auto.install()
            auto.install()
        once = [
            self.checked(),
            ["systemctl", "--user", "daemon-reload"],
            ["systemctl", "--user", "enable", auto.UNIT],
            ["systemctl", "--user", "restart", auto.UNIT],
        ]
        self.assertEqual(self.commands, once + once)  # restart, not just enable --now

    def test_the_deb_starts_its_own_command(self):
        # The .deb keeps the package out of Python's path: `python3 -m nanuk_sync` would not find it.
        with mock.patch.object(auto, "__file__", "/usr/share/nanuk-sync/nanuk_sync/auto.py"):
            self.assertEqual(auto._program(Path("/invented"), None), ["/usr/bin/nanuk", "--dir", "/invented", "auto"])

    def test_install_macos(self):
        env, platform = self.mac()
        out = StringIO()
        with env, platform, redirect_stdout(out):
            auto.install()
        plist = self.dir / "home/Library/LaunchAgents" / auto.PLIST
        found = plistlib.loads(plist.read_bytes())
        self.assertEqual(found["Label"], auto.LABEL)
        self.assertEqual(found["ProgramArguments"], [sys.executable, "-m", "nanuk_sync", "auto"])
        self.assertTrue(found["RunAtLoad"])
        self.assertEqual(found["KeepAlive"], {"SuccessfulExit": False})  # relaunched when it crashes
        self.assertEqual(found["ThrottleInterval"], auto.RESTART_SEC)
        self.assertEqual(out.getvalue().strip(), str(plist))
        self.assertEqual(
            self.commands,
            [
                self.checked(),
                ["launchctl", "unload", str(plist)],
                ["launchctl", "load", str(plist)],
            ],
        )

    def test_a_second_install_works_when_the_agent_is_loaded(self):
        env, platform = self.mac()
        loaded = [False]

        def record(command, **kwargs):
            self.commands.append(command)
            if command[:2] == ["launchctl", "unload"]:
                if not loaded[0]:
                    raise subprocess.CalledProcessError(1, command, stderr=b"not loaded")
                loaded[0] = False
            if command[:2] == ["launchctl", "load"]:
                if loaded[0]:
                    raise subprocess.CalledProcessError(1, command, stderr=b"already loaded")
                loaded[0] = True
            return subprocess.CompletedProcess(command, 0, stdout=b"", stderr=b"")

        with (
            mock.patch.object(auto, "subprocess", fake_subprocess(record)),
            env,
            platform,
            redirect_stdout(StringIO()),
        ):
            auto.install()
            auto.install()  # already loaded: unload must come before load
        loads = [c for c in self.commands if c[:2] == ["launchctl", "load"]]
        unloads = [c for c in self.commands if c[:2] == ["launchctl", "unload"]]
        self.assertEqual((len(loads), len(unloads)), (2, 2))

    def test_install_macos_refuses_a_foreign_file(self):
        env, platform = self.mac()
        plist = self.dir / "home/Library/LaunchAgents" / auto.PLIST
        plist.parent.mkdir(parents=True)
        for content in (plistlib.dumps({"Label": "someone-else"}), b"this is not a plist"):
            with self.subTest(content=content[:20]):
                plist.write_bytes(content)
                with env, platform, self.assertRaises(DeviceError):
                    auto.install()
                self.assertEqual(plist.read_bytes(), content)
        self.assertEqual(self.commands, [self.checked(), self.checked()])  # checks ran, nothing loaded

    def test_install_checks_the_command_before_writing(self):
        env = {
            "XDG_CONFIG_HOME": str(self.dir / "config"),
            "HOME": str(self.dir / "home"),
            "PYTHONPATH": str(self.dir / "src"),
        }
        calls = []

        def record(command, **kwargs):
            calls.append((command, kwargs))
            if command[-1] == "--version":
                raise subprocess.CalledProcessError(1, command, stderr=b"No module named nanuk_sync")
            return subprocess.CompletedProcess(command, 0, stdout=b"", stderr=b"")

        with (
            mock.patch.object(auto, "subprocess", fake_subprocess(record)),
            mock.patch.dict(os.environ, env, clear=True),
            mock.patch.object(sys, "platform", "linux"),
            self.assertRaises(DeviceError) as caught,
        ):
            auto.install()
        self.assertIn("must be installed", str(caught.exception))
        self.assertFalse((self.dir / "config/systemd/user" / auto.UNIT).exists())  # nothing written
        self.assertEqual(len(calls), 1)  # only the check ran
        command, kwargs = calls[0]
        self.assertEqual(command, self.checked())
        self.assertEqual(kwargs["cwd"], "/")
        self.assertNotIn("PYTHONPATH", kwargs["env"])

    def test_install_unsupported_platform(self):
        with mock.patch.object(sys, "platform", "win32"), self.assertRaises(DeviceError):
            auto.install()
        self.assertEqual(self.commands, [])

    def test_quote_escapes_what_systemd_expands(self):
        self.assertEqual(auto._quote("plain"), '"plain"')  # always quoted
        self.assertEqual(auto._quote('a%b$c\\d"e'), '"a%%b$$c\\\\d\\"e"')

    def test_uninstall_linux_removes_only_our_file(self):
        env, platform = self.linux()
        out = StringIO()
        with env, platform, redirect_stdout(out):
            auto.install()
            auto.uninstall()
        unit = self.dir / "config/systemd/user" / auto.UNIT
        self.assertFalse(unit.exists())
        self.assertEqual(out.getvalue().splitlines(), [str(unit), str(unit)])  # written, then removed
        self.assertEqual(
            self.commands,
            [
                self.checked(),
                ["systemctl", "--user", "daemon-reload"],
                ["systemctl", "--user", "enable", auto.UNIT],
                ["systemctl", "--user", "restart", auto.UNIT],
                ["systemctl", "--user", "disable", "--now", auto.UNIT],
                ["systemctl", "--user", "daemon-reload"],
            ],
        )

    def test_uninstall_keeps_a_foreign_file(self):
        env, platform = self.linux()
        unit = self.dir / "config/systemd/user" / auto.UNIT
        unit.parent.mkdir(parents=True)
        unit.write_text("# not ours\n", "utf-8")
        with env, platform, self.assertRaises(DeviceError):
            auto.uninstall()
        self.assertTrue(unit.exists())
        self.assertEqual(self.commands, [])

    def test_uninstall_when_nothing_was_installed(self):
        env, platform = self.linux()
        out = StringIO()
        with env, platform, redirect_stdout(out):
            auto.uninstall()
        self.assertIn("does not exist", out.getvalue())
        self.assertEqual(self.commands, [])

    def test_uninstall_continues_when_the_stop_fails(self):
        env, platform = self.linux()

        def record(command, **kwargs):
            self.commands.append(command)
            if command[:2] == ["systemctl", "--user"] and "disable" in command:
                raise subprocess.CalledProcessError(1, command, stderr=b"boom")
            return subprocess.CompletedProcess(command, 0, stdout=b"", stderr=b"")

        with (
            mock.patch.object(auto, "subprocess", fake_subprocess(record)),
            env,
            platform,
            redirect_stdout(StringIO()),
            redirect_stderr(StringIO()),
        ):
            auto.install()
            auto.uninstall()
        self.assertFalse((self.dir / "config/systemd/user" / auto.UNIT).exists())

    def test_uninstall_macos(self):
        env, platform = self.mac()
        with env, platform, redirect_stdout(StringIO()):
            auto.install()
            auto.uninstall()
        plist = self.dir / "home/Library/LaunchAgents" / auto.PLIST
        self.assertFalse(plist.exists())
        self.assertEqual(
            self.commands,
            [
                self.checked(),
                ["launchctl", "unload", str(plist)],
                ["launchctl", "load", str(plist)],
                ["launchctl", "unload", str(plist)],
            ],
        )


class NotifyTest(unittest.TestCase):
    def setUp(self):
        i18n.use("en")
        self.commands = []

        def record(command, **kwargs):
            self.commands.append(command)
            return subprocess.CompletedProcess(command, 0, stdout=b"", stderr=b"")

        patcher = mock.patch.object(auto, "subprocess", fake_subprocess(record))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_notify_send_when_present(self):
        with (
            mock.patch.object(auto.shutil, "which", return_value="/usr/bin/notify-send"),
            mock.patch.object(sys, "platform", "linux"),
        ):
            auto.notify("Title", "Text")
        self.assertEqual(self.commands, [["notify-send", "Title", "Text"]])

    def test_osascript_gets_the_texts_as_arguments(self):
        with mock.patch.object(sys, "platform", "darwin"):
            auto.notify("Title", "Text")
        [command] = self.commands
        self.assertEqual(command[0], "osascript")
        self.assertEqual(command[-2:], ["Title", "Text"])
        script = " ".join(command[1:-2])
        self.assertNotIn("Title", script)  # never built into the script
        self.assertNotIn("Text", script)

    def test_no_notify_send_means_no_notification(self):
        with (
            mock.patch.object(auto.shutil, "which", return_value=None),
            mock.patch.object(sys, "platform", "linux"),
        ):
            auto.notify("Title", "Text")
        self.assertEqual(self.commands, [])

    def test_failure_is_silent(self):
        def fail(command, **kwargs):
            raise OSError("no osascript")

        def slow(command, **kwargs):
            raise subprocess.TimeoutExpired(command, 10)

        for effect in (fail, slow):
            with (
                self.subTest(effect=effect.__name__),
                mock.patch.object(auto, "subprocess", fake_subprocess(effect)),
                mock.patch.object(sys, "platform", "darwin"),
            ):
                auto.notify("Title", "Text")  # must not raise


if __name__ == "__main__":
    unittest.main()
