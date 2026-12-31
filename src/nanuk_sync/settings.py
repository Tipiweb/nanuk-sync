"""Read and change the watch's settings.

A setting is one field in one of three files. To change it, the file is read,
only that field is replaced, and everything else is written back as it was,
including fields this project does not know.
"""

from __future__ import annotations

import os
import re
import struct
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from . import wire
from .device import DeviceError, StatusError, Watch, system_datetime
from .i18n import t

DEVICE = "/U/0/S/UDEVSET.BPB"
PREFERENCES = "/U/0/S/PREFS.BPB"
PHYSICAL = "/U/0/S/PHYSDATA.BPB"
LAST_MODIFIED = {DEVICE: 101, PREFERENCES: 101, PHYSICAL: 100}
SOURCE_USER = 2


class SettingError(ValueError):
    """Unknown setting or invalid value."""


# -- value types ------------------------------------------------------------


@dataclass(frozen=True)
class Choice:
    values: dict[str, int]

    def decode(self, raw) -> str:
        return next((k for k, v in self.values.items() if v == raw), f"unknown ({raw})")

    def encode(self, number: int, text: str) -> wire.Field:
        if text not in self.values:
            raise SettingError(t("error.expected_choice", choices=", ".join(self.values)))
        return wire.uint(number, self.values[text])

    def describe(self) -> dict:
        return {"type": "choice", "choices": list(self.values)}


@dataclass(frozen=True)
class Number:
    low: int
    high: int
    unit: str
    is_float: bool = False

    def decode(self, raw) -> str:
        return f"{round(struct.unpack('<f', raw)[0], 1):g}" if self.is_float else str(raw)

    def encode(self, number: int, text: str) -> wire.Field:
        try:
            value = float(text.replace(",", ".")) if self.is_float else int(text)
        except ValueError:
            raise SettingError(t("error.expected_number")) from None
        if not self.low <= value <= self.high:
            raise SettingError(t("error.expected_range", low=self.low, high=self.high, unit=self.unit))
        return wire.float32(number, value) if self.is_float else wire.uint(number, value)

    def describe(self) -> dict:
        step = 0.1 if self.is_float else 1
        return {"type": "number", "min": self.low, "max": self.high, "unit": self.unit, "step": step}


@dataclass(frozen=True)
class Time:
    def decode(self, raw) -> str:
        fields = {f.number: f.value for f in wire.parse(raw)}
        return f"{fields.get(1, 0):02d}:{fields.get(2, 0):02d}"

    def encode(self, number: int, text: str) -> wire.Field:
        match = re.fullmatch(r"(\d{1,2}):(\d{2})", text)
        if not match or int(match[1]) > 23 or int(match[2]) > 59:
            raise SettingError(t("error.expected_time"))
        values = (int(match[1]), int(match[2]), 0, 0)
        return wire.message(number, [wire.uint(i, v) for i, v in enumerate(values, 1)])

    def describe(self) -> dict:
        return {"type": "time"}


SWITCH = Choice({"off": 0, "on": 1})


@dataclass(frozen=True)
class Setting:
    key: str
    group: str
    file: str
    path: tuple[int, ...]
    kind: Choice | Number | Time
    # Physical data keeps a timestamp, and often the origin, next to each value.
    dated: bool = False
    sourced: bool = False


SETTINGS = {
    s.key: s
    for s in (
        Setting("alarm.mode", "alarm", DEVICE, (2, 1), Choice({"off": 1, "once": 2, "weekdays": 3, "daily": 4})),
        Setting("alarm.time", "alarm", DEVICE, (2, 2), Time()),
        Setting("dnd.mode", "quiet", DEVICE, (20, 1), Choice({"off": 0, "on": 1, "timed": 2})),
        Setting("dnd.start", "quiet", DEVICE, (20, 2, 1), Time()),
        Setting("dnd.end", "quiet", DEVICE, (20, 2, 2), Time()),
        Setting(
            "hr.mode",
            "heart",
            DEVICE,
            (21, 1, 1),
            Choice({"off": 0, "always": 1, "intelligent": 2, "timed": 3}),
        ),
        Setting("hr.start", "heart", DEVICE, (21, 1, 2, 1), Time()),
        Setting("hr.end", "heart", DEVICE, (21, 1, 2, 2), Time()),
        Setting("notifications", "watch", DEVICE, (9, 1), SWITCH),
        Setting("inactivity-alert", "watch", DEVICE, (1, 11), Choice({"off": 1, "on": 2})),
        Setting("vibration", "watch", DEVICE, (1, 18), Choice({"off": 0, "on": 2})),
        Setting("button-lock", "watch", DEVICE, (1, 4), Choice({"manual": 1, "auto": 2})),
        Setting("wrist", "watch", DEVICE, (1, 15), Choice({"left": 2, "right": 3})),
        Setting(
            "music",
            "watch",
            DEVICE,
            (25, 1),
            Choice({"off": 0, "always": 1, "training": 2, "not-training": 3}),
        ),
        Setting("units", "format", PREFERENCES, (1, 2), Choice({"metric": 1, "imperial": 2})),
        Setting("time-format", "format", PREFERENCES, (1, 3), Choice({"24h": 1, "12h": 2})),
        Setting("date-format", "format", PREFERENCES, (1, 5), Choice({"dmy": 1, "mdy": 2, "ymd": 3})),
        Setting(
            "week-start",
            "format",
            PREFERENCES,
            (1, 7),
            Choice({"monday": 1, "saturday": 2, "sunday": 3}),
        ),
        Setting("weight", "body", PHYSICAL, (3, 1), Number(15, 300, "kg", True), True, True),
        Setting("height", "body", PHYSICAL, (4, 1), Number(90, 240, "cm", True), True),
        Setting("hr-max", "body", PHYSICAL, (5, 1), Number(100, 240, "bpm"), True, True),
        Setting("hr-rest", "body", PHYSICAL, (6, 1), Number(20, 120, "bpm"), True, True),
        Setting("sleep-goal", "body", PHYSICAL, (17, 1), Number(300, 660, "min"), True),
    )
}


# -- editing a message ------------------------------------------------------


def _get(raw: bytes, path: tuple[int, ...]):
    for number in path:
        if not isinstance(raw, bytes):
            return None
        raw = next((f.value for f in reversed(wire.parse(raw)) if f.number == number), None)
        if raw is None:
            return None
    return raw


def _replace(raw: bytes, parents: tuple[int, ...], new: wire.Field) -> bytes:
    fields = wire.parse(raw)
    if not parents:
        kept = [f for f in fields if f.number != new.number]
        index = next((i for i, f in enumerate(fields) if f.number == new.number), None)
        if index is None:
            index = sum(f.number < new.number for f in kept)
        kept.insert(index, new)
        return wire.serialize(kept)
    for f in reversed(fields):
        if f.number == parents[0]:
            f.value = _replace(f.value, parents[1:], new)
            return wire.serialize(fields)
    raise SettingError(t("error.missing_setting"))


def read_value(setting: Setting, raw: bytes) -> str | None:
    value = _get(raw, setting.path)
    return None if value is None else setting.kind.decode(value)


def apply(file: str, raw: bytes, changes: dict[str, str], now: datetime) -> bytes:
    """Return the file with the changes that belong to it."""
    stamp = system_datetime(now)
    for key, text in changes.items():
        setting = SETTINGS[key]
        if setting.file != file:
            continue
        parents = setting.path[:-1]
        try:
            raw = _replace(raw, parents, setting.kind.encode(setting.path[-1], text))
            if setting.dated:
                raw = _replace(raw, parents, wire.message(2, stamp))
            if setting.sourced:
                raw = _replace(raw, parents, wire.uint(3, SOURCE_USER))
        except SettingError as e:
            raise SettingError(t("error.setting", key=key, reason=e)) from None
    return _replace(raw, (), wire.message(LAST_MODIFIED[file], stamp))


# -- on the watch -----------------------------------------------------------


@dataclass
class Change:
    key: str
    old: str | None
    new: str


def _decode(files: dict[str, bytes], tolerant: bool = False) -> dict[str, str | None]:
    """Decode each file separately; a tolerant read turns a damaged file into None values."""
    values = {}
    for file in LAST_MODIFIED:
        keys = [key for key, setting in SETTINGS.items() if setting.file == file]
        try:
            values.update({key: read_value(SETTINGS[key], files[file]) for key in keys})
        except (ValueError, TypeError, struct.error, OverflowError):
            if not tolerant:
                raise
            values.update(dict.fromkeys(keys))  # one damaged file must not hide the others
    return values


def read_all(watch: Watch) -> dict[str, str | None]:
    files = {}
    for path in LAST_MODIFIED:
        try:
            files[path] = watch.read(path)
        except StatusError:
            files[path] = b""  # this model does not have it
    return _decode(files)


def read_copy(root: Path) -> dict[str, str | None]:
    """Read the three settings files from a copy that keeps the watch's layout."""
    files = {}
    for path in LAST_MODIFIED:
        try:
            files[path] = (root / path.lstrip("/")).read_bytes()
        except FileNotFoundError:
            files[path] = b""
    return _decode(files, tolerant=True)


def backup_dir() -> Path:
    base = os.environ.get("XDG_STATE_HOME")
    if not base:
        if sys.platform == "darwin":
            from . import macos

            return macos.application_support() / "nanuk-sync/backups"
        base = Path.home() / ".local/state"
    return Path(base) / "nanuk-sync/backups"


def save_backup(directory: Path, file: str, content: bytes, now: datetime) -> Path:
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    name = f"{now.astimezone(UTC):%Y%m%dT%H%M%S%fZ}-{file.rsplit('/', 1)[1]}"
    with open(directory / name, "xb") as f:
        f.write(content)
    return directory / name


def write_checked(watch: Watch, file: str, content: bytes, previous: bytes) -> None:
    """Write a file, read it back, and put the previous one back if it differs or cannot be read."""
    if file not in LAST_MODIFIED:
        raise DeviceError(t("error.write_refused", file=file))
    watch.write(file, content)
    try:
        same = watch.read(file) == content
    except DeviceError:
        same = None  # the watch stopped answering: whether it stored the write is unknown
    if same:
        return
    try:
        watch.write(file, previous)
        restored = watch.read(file) == previous
    except DeviceError:
        restored = None
    if restored is None:
        raise DeviceError(t("error.write_unknown", file=file))
    raise DeviceError(t("error.write_restored" if restored else "error.write_failed", file=file))


def change(
    watch: Watch,
    changes: dict[str, str],
    confirm=lambda changes: True,
    now: datetime | None = None,
    backups: Path | None = None,
) -> list[Change]:
    """Change settings. Nothing is written unless every change is valid."""
    now = now or datetime.now(UTC)
    for key in changes:
        if key not in SETTINGS:
            raise SettingError(t("error.unknown_setting", key=key))
    planned, done = [], []
    for file in dict.fromkeys(SETTINGS[key].file for key in changes):
        old = watch.read(file)
        effective = {}
        new = apply(file, old, changes, now)
        for key, text in changes.items():
            setting = SETTINGS[key]
            if setting.file == file and read_value(setting, old) != read_value(setting, new):
                effective[key] = text
                done.append(Change(key, read_value(setting, old), read_value(setting, new)))
        if effective:
            planned.append((file, old, apply(file, old, effective, now)))
    if not planned or not confirm(done):
        return []
    written = []
    for file, old, new in planned:
        save_backup(backups or backup_dir(), file, old, now)
        try:
            write_checked(watch, file, new, old)
        except DeviceError as error:
            if written:
                keys = ", ".join(c.key for c in written)
                raise DeviceError(t("error.partial_change", keys=keys, reason=error)) from error
            raise
        written += [c for c in done if SETTINGS[c.key].file == file]
    return done


def restore(watch: Watch, backup: Path, now: datetime | None = None) -> str:
    """Write a backup made by change() back to the watch."""
    file = next((f for f in LAST_MODIFIED if backup.name.endswith("-" + f.rsplit("/", 1)[1])), None)
    if file is None:
        raise SettingError(t("error.backup_name"))
    content = backup.read_bytes()
    try:
        valid = any(f.number == LAST_MODIFIED[file] for f in wire.parse(content))
    except wire.WireError:
        valid = False
    if not valid:
        raise SettingError(t("error.backup_invalid", path=backup))
    now = now or datetime.now(UTC)
    content = _replace(content, (), wire.message(LAST_MODIFIED[file], system_datetime(now)))
    old = watch.read(file)
    save_backup(backup_dir(), file, old, now)
    write_checked(watch, file, content, old)
    return file
