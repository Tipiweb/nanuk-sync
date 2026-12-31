"""Copy the data by itself when a watch is plugged in.

`nanuk auto` looks for devices until Ctrl+C and copies each one once when it
is connected, then again every six hours while it stays plugged in. The copy
is the code of `nanuk sync` (cli.sync_port): same files, same clock check,
same start date. A device that is busy, held by another program or unplugged
in the middle does not stop the loop: one line is printed, and the next try
comes later, with a pause that grows up to ten minutes.

`nanuk auto --install` writes the file that starts it at login (a systemd user
unit on Linux, a LaunchAgent plist on macOS) and enables it; `--uninstall`
removes only that file. No sudo, and a file that we did not write is never
replaced.
"""

from __future__ import annotations

import os
import plistlib
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from xml.parsers.expat import ExpatError

from . import cli
from .device import DeviceError, find_ports
from .i18n import t

# Looking for devices reads a few sysfs files on Linux, but on macOS it runs
# ioreg (a whole process, and a large plist to parse) and enumerates the HID
# devices through IOKit: that costs CPU, so the loop looks less often there.
# A watch plugged in is seen within a minute on both systems, which is soon
# enough for a copy.
INTERVAL = 60.0 if sys.platform == "darwin" else 30.0

RESYNC_AFTER = 6 * 3600.0  # a watch that stays plugged in is copied again after six hours
RETRY_BASE = 60.0  # the first pause after a failed copy, in seconds
MAX_PAUSE = 10 * 60.0  # the pause grows from one failure to the next, up to ten minutes
RESTART_SEC = 60  # seconds before systemd or launchd starts a crashed copy again

PACKAGED = Path("/usr/share/nanuk-sync")  # see tools/build_deb.py
PACKAGED_COMMAND = "/usr/bin/nanuk"
UNIT = "nanuk-sync-auto.service"
PLIST = "nanuk-sync-auto.plist"
LABEL = "nanuk-sync-auto"
MARKER = "# Written by nanuk auto --install; nanuk auto --uninstall removes this file."


def say(text: str) -> None:
    """Print one line and flush it: under systemd, stdout reaches the journal in blocks otherwise."""
    print(text, flush=True)


def notify(title: str, text: str) -> None:
    """A desktop notification when that is simple; every failure is silent.

    The texts are passed as arguments, never built into a script.
    """
    try:
        if sys.platform == "darwin":
            subprocess.run(
                [
                    "osascript",
                    "-e",
                    "on run argv",
                    "-e",
                    "display notification (item 2 of argv) with title (item 1 of argv)",
                    "-e",
                    "end run",
                    "--",
                    title,
                    text,
                ],
                capture_output=True,
                timeout=10,
                check=False,
            )
        elif shutil.which("notify-send"):
            subprocess.run(["notify-send", title, text], capture_output=True, timeout=10, check=False)
    except (OSError, subprocess.SubprocessError):
        pass


def run(
    directory: Path,
    device: str | None = None,
    interval: float = INTERVAL,
    sleep=time.sleep,
    now=time.monotonic,
    notify=notify,
    out=say,
) -> None:
    """Copy each watch once when it is plugged in, until Ctrl+C."""

    def shown(report, target) -> None:
        # Said once the copy is done, even when the clock check fails afterwards.
        out(t("cli.copied", n=len(report.copied), unchanged=report.unchanged, directory=target))
        if report.refused:
            out(t("cli.refused", n=len(report.refused)))

    present: set[str] = set()  # the serials seen at the previous look
    attempted: dict[str, float] = {}  # the last try, successful or not
    retry: dict[str, float] = {}  # when to try again after a failure
    failures: dict[str, int] = {}  # failures in a row, for the growing pause
    out(t("cli.auto.started", interval=round(interval)))
    while True:
        try:
            ports = find_ports()
        except DeviceError as e:
            # A failed look changes nothing: the devices seen before stay present.
            out(t("cli.auto.lookup_failed", reason=cli.explain(e)))
            sleep(interval)
            continue
        current = set()
        for port in ports:
            if device not in (None, port.serial, port.path):
                continue
            if port.serial in current:
                continue  # the same watch listed twice: once is enough
            current.add(port.serial)
            new = port.serial not in present
            last = attempted.get(port.serial)
            if (
                not new
                and (last is None or now() - last < RESYNC_AFTER)
                and now() < retry.get(port.serial, float("inf"))
            ):
                continue  # copied already, and not yet time for the next try
            try:
                report, clock, _ = cli.sync_port(port, directory, copied=shown)
            except (DeviceError, ValueError, OSError) as e:
                failures[port.serial] = failures.get(port.serial, 0) + 1
                pause = min(RETRY_BASE * 2 ** (failures[port.serial] - 1), MAX_PAUSE)
                attempted[port.serial] = now()
                retry[port.serial] = now() + pause
                out(
                    t(
                        "cli.auto.failed",
                        device=port.product or port.serial,
                        reason=cli.explain(e),
                        pause=round(pause),
                    )
                )
                continue
            attempted[port.serial] = now()
            retry.pop(port.serial, None)
            failures.pop(port.serial, None)
            if clock:
                out(cli.clock_text(*clock))
            if report.copied:
                notify(t("cli.auto.notify_title"), t("cli.auto.notify_text", n=len(report.copied)))
            elif new:
                # Just plugged in and nothing new: say so, rather than "0 files".
                notify(t("cli.auto.notify_title"), t("cli.auto.up_to_date"))
            # A copy after six hours with nothing new gets no notification.
        for serial in present - current:
            # Unplugged: the next connection is a new one, and its failures are forgotten.
            attempted.pop(serial, None)
            retry.pop(serial, None)
            failures.pop(serial, None)
        present = current
        sleep(interval)


def _program(directory: Path | None = None, device: str | None = None) -> list[str]:
    """The command that runs this program, without relying on PATH.

    --dir and --device are kept when they were given, so that the service
    copies where the person copies.
    """
    # The .deb keeps the package out of Python's path: only its own command finds it.
    packaged = Path(__file__).resolve().parent.parent == PACKAGED
    command = [PACKAGED_COMMAND] if packaged else [sys.executable, "-m", "nanuk_sync"]
    if directory is not None:
        command += ["--dir", str(directory.absolute())]
    if device:
        command += ["--device", device]
    return [*command, "auto"]


def _quote(argument: str) -> str:
    """One ExecStart argument, always quoted: systemd expands % and $ even inside quotes."""
    escaped = argument.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%").replace("$", "$$")
    return f'"{escaped}"'


def _unit_content(program: list[str]) -> str:
    command = " ".join(_quote(argument) for argument in program)
    return (
        f"{MARKER}\n"
        "[Unit]\n"
        f"Description={t('cli.auto.description')}\n"
        "\n"
        "[Service]\n"
        f"ExecStart={command}\n"
        "Restart=on-failure\n"
        f"RestartSec={RESTART_SEC}\n"
        "\n"
        "[Install]\n"
        "WantedBy=default.target\n"
    )


def _unit_path() -> Path:
    config = os.environ.get("XDG_CONFIG_HOME")
    base = Path(config) if config else Path.home() / ".config"
    return base / "systemd" / "user" / UNIT


def _plist_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / PLIST


def _unit_is_ours(path: Path) -> bool:
    try:
        return path.read_text("utf-8").startswith(MARKER)
    except (OSError, ValueError):
        return False


def _plist_is_ours(path: Path) -> bool:
    try:
        found = plistlib.loads(path.read_bytes())
    except (OSError, ValueError, ExpatError):
        return False
    return isinstance(found, dict) and found.get("Label") == LABEL


def _write(path: Path, content: bytes, is_ours: Callable[[Path], bool]) -> None:
    """Write our file atomically, and refuse to replace a file that is not ours."""
    if path.exists() and not is_ours(path):
        raise DeviceError(t("error.auto_foreign", file=path))
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".part")
    partial.write_bytes(content)
    partial.replace(path)
    if path.read_bytes() != content:
        raise DeviceError(t("error.auto_write", file=path))


def _run(command: list[str], quiet: bool = False) -> None:
    """Run systemctl or launchctl; report a failure, unless quiet."""
    try:
        subprocess.run(command, check=True, capture_output=True)
    except OSError as e:
        error = DeviceError(t("error.auto_command", command=command[0], reason=e.strerror))
    except subprocess.CalledProcessError as e:
        reason = e.stderr.decode("utf-8", "replace").strip() or str(e)
        error = DeviceError(t("error.auto_command", command=command[0], reason=reason))
    else:
        return
    if quiet:
        print(f"nanuk: {error}", file=sys.stderr)
    else:
        raise error


def _check_runnable(program: list[str]) -> None:
    """The installed command must work outside the source tree: try it from /, without PYTHONPATH."""
    env = {name: value for name, value in os.environ.items() if name != "PYTHONPATH"}
    try:
        subprocess.run([*program[:-1], "--version"], cwd="/", env=env, check=True, capture_output=True)
    except (OSError, subprocess.CalledProcessError) as e:
        raise DeviceError(t("error.auto_not_installed")) from e


def install(directory: Path | None = None, device: str | None = None) -> None:
    """Start nanuk auto at login: write our file, print it, and enable it. Never sudo."""
    program = _program(directory, device)
    if sys.platform == "darwin":
        _check_runnable(program)
        path = _plist_path()
        content = plistlib.dumps(
            {
                "Label": LABEL,
                "ProgramArguments": program,
                "RunAtLoad": True,
                "KeepAlive": {"SuccessfulExit": False},
                "ThrottleInterval": RESTART_SEC,
            }
        )
        _write(path, content, _plist_is_ours)
        print(path)
        # A second install must work: load fails when the agent is already loaded.
        try:
            subprocess.run(["launchctl", "unload", str(path)], check=True, capture_output=True)
        except (OSError, subprocess.CalledProcessError):
            pass  # not loaded yet: the load below starts it
        _run(["launchctl", "load", str(path)])
    elif sys.platform.startswith("linux"):
        _check_runnable(program)
        path = _unit_path()
        _write(path, _unit_content(program).encode("utf-8"), _unit_is_ours)
        print(path)
        _run(["systemctl", "--user", "daemon-reload"])
        _run(["systemctl", "--user", "enable", UNIT])
        _run(["systemctl", "--user", "restart", UNIT])  # a running service keeps the old command
    else:
        raise DeviceError(t("error.auto_platform", platform=sys.platform))


def uninstall() -> None:
    """Remove only the file that install() wrote, and stop what it started."""
    if sys.platform == "darwin":
        path, is_ours = _plist_path(), _plist_is_ours
        stop = ["launchctl", "unload", str(path)]
        refresh = None
    elif sys.platform.startswith("linux"):
        path, is_ours = _unit_path(), _unit_is_ours
        stop = ["systemctl", "--user", "disable", "--now", UNIT]
        refresh = ["systemctl", "--user", "daemon-reload"]
    else:
        raise DeviceError(t("error.auto_platform", platform=sys.platform))
    if not path.exists():
        print(t("cli.auto.not_installed", file=path))
        return
    if not is_ours(path):
        raise DeviceError(t("error.auto_foreign", file=path))
    _run(stop, quiet=True)
    path.unlink()
    print(path)
    if refresh:
        _run(refresh, quiet=True)
