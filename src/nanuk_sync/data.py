"""Decode the files copied from the watch into plain Python objects."""

from __future__ import annotations

import gzip
import json
import os
import re
import struct
import tempfile
import zlib
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from itertools import pairwise
from pathlib import Path

from . import wire
from .i18n import t


class Msg:
    """Read-only view of a protobuf message, addressed by field number.

    A damaged message inside this one reads as an empty message, and a damaged
    list of numbers stops at the damage: the rest of the file stays readable.
    """

    def __init__(self, raw: bytes = b""):
        self._fields: dict[int, list] = {}
        for f in wire.parse(raw):
            self._fields.setdefault(f.number, []).append(f.value)

    def __contains__(self, number: int) -> bool:
        return number in self._fields

    def _last(self, number: int):
        return self._fields.get(number, [None])[-1]

    def int(self, number: int, default=None):
        value = self._last(number)
        return wire.signed(value) if isinstance(value, int) else default

    def float(self, number: int, default=None):
        value = self._last(number)
        return struct.unpack("<f", value)[0] if isinstance(value, bytes) and len(value) == 4 else default

    def str(self, number: int, default=""):
        value = self._last(number)
        return value.decode("utf-8", "replace") if isinstance(value, bytes) else default

    def msg(self, number: int) -> Msg:
        value = self._last(number)
        return _readable(value if isinstance(value, bytes) else b"")

    def msgs(self, number: int) -> list[Msg]:
        return [_readable(v) for v in self._fields.get(number, []) if isinstance(v, bytes)]

    def varints(self, number: int) -> list[int]:
        out = []
        for value in self._fields.get(number, []):
            if isinstance(value, int):
                out.append(value)
                continue
            pos = 0
            while pos < len(value):
                try:
                    item, pos = wire.read_varint(value, pos)
                except wire.WireError:
                    break
                out.append(item)
        return out

    def _packed(self, number: int, fmt: str) -> list[float]:
        raw = b"".join(v for v in self._fields.get(number, []) if isinstance(v, bytes))
        size = struct.calcsize(fmt)
        return [v for (v,) in struct.iter_unpack(fmt, raw[: len(raw) - len(raw) % size])]

    def floats(self, number: int) -> list[float]:
        return self._packed(number, "<f")

    def doubles(self, number: int) -> list[float]:
        return self._packed(number, "<d")


def _readable(raw: bytes) -> Msg:
    """The message, or an empty one when it is damaged."""
    try:
        return Msg(raw)
    except wire.WireError:
        return Msg()


def load(path: Path) -> Msg:
    """Load a .BPB or .GZB file; a missing or damaged file is an empty message.

    One damaged file must not hide the others. An error reading the file itself
    (a refused permission, say) is still reported."""
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return Msg()
    if raw[:2] == b"\x1f\x8b":
        try:
            raw = gzip.decompress(raw)
        except (OSError, EOFError, zlib.error):
            return Msg()
    return _readable(raw)


def load_any(directory: Path, stem: str) -> Msg:
    for suffix in (".GZB", ".BPB"):
        if (directory / (stem + suffix)).exists():
            return load(directory / (stem + suffix))
    return Msg()


def seconds(m: Msg) -> float:
    return m.int(1, 0) * 3600 + m.int(2, 0) * 60 + m.int(3, 0) + m.int(4, 0) / 1000


def local_datetime(m: Msg) -> datetime | None:
    """PbLocalDateTime: wall-clock time plus UTC offset in minutes.

    None when the date is incomplete or impossible: one damaged file must not
    hide the others."""
    day, clock = m.msg(1), m.msg(2)
    try:
        return datetime(
            day.int(1), day.int(2), day.int(3),
            clock.int(1, 0), clock.int(2, 0), clock.int(3, 0), clock.int(4, 0) * 1000,
            timezone(timedelta(minutes=m.int(4, 0))),
        )  # fmt: skip
    except (TypeError, ValueError):
        return None


@dataclass
class Point:
    """One second of an exercise."""

    elapsed: float
    time: datetime
    hr: int | None = None
    altitude: float | None = None
    speed: float | None = None  # km/h
    distance: float | None = None  # m
    cadence: int | None = None
    temperature: float | None = None
    lat: float | None = None
    lon: float | None = None


@dataclass
class Zone:
    """Time spent in a heart rate zone."""

    low: int  # bpm
    high: int
    seconds: float


@dataclass
class Exercise:
    start: datetime
    duration: float
    sport_id: int
    sport: str
    distance: float
    calories: int
    ascent: float | None
    descent: float | None
    hr_avg: int | None
    hr_max: int | None
    zones: list[Zone] = field(default_factory=list)
    points: list[Point] = field(default_factory=list)


@dataclass
class Session:
    id: str
    start: datetime
    duration: float
    distance: float
    calories: int
    hr_avg: int | None
    hr_max: int | None
    name: str
    sport: str
    path: Path
    zones: list[Zone] = field(default_factory=list)
    ascent: float | None = None


def _ascent(directory: Path) -> float | None:
    return load(directory / "BASE.BPB").float(10)


def _zones(directory: Path) -> list[Zone]:
    found = []
    for zone in load(directory / "ZONES.BPB").msgs(1):
        limits = zone.msg(1)
        found.append(Zone(limits.int(1, 0), limits.int(2, 0), seconds(zone.msg(2))))
    return found


def _add_zones(parts: list[list[Zone]]) -> list[Zone]:
    """Add up the zones of a session's exercises; their limits may differ a little."""
    total: list[Zone] = []
    for zones in parts:
        for i, zone in enumerate(zones):
            if i < len(total):
                total[i].seconds += zone.seconds
            else:
                total.append(zone)
    return total


def _sport_name(directory: Path, lang: str) -> tuple[int, str]:
    sport = load(directory / "SPORT.BPB")
    names = {t.msg(1).str(1): t.msg(2).str(1) for t in sport.msgs(3)}
    sport_id = sport.msg(1).int(1, 0)
    return sport_id, names.get(lang) or names.get("en") or f"Sport {sport_id}"


def _exercise_dirs(directory: Path) -> list[Path]:
    return sorted(d for d in directory.iterdir() if d.is_dir() and (d / "BASE.BPB").exists())


def sessions(root: Path, lang: str = "en") -> list[Session]:
    first = start_date(root)
    stamp = first.strftime("%Y%m%d") if first else None
    found = []
    for tsess in root.glob("U/0/*/E/*/TSESS.BPB"):
        name = tsess.parent.parent.parent.name
        if stamp and len(name) == 8 and name.isdigit() and name < stamp:
            continue  # before the start date: kept on the computer, not shown
        m = load(tsess)
        start = local_datetime(m.msg(1))
        if start is None:
            continue
        directory = tsess.parent
        parts = _exercise_dirs(directory)
        sports = list(dict.fromkeys(_sport_name(p, lang)[1] for p in parts))
        heart = m.msg(8)
        found.append(
            Session(
                id=f"{directory.parent.parent.name}-{directory.name}",
                start=start,
                duration=seconds(m.msg(5)),
                distance=m.float(6, 0.0),
                calories=m.int(7, 0),
                hr_avg=heart.int(1),
                hr_max=heart.int(2),
                name=m.msg(11).str(1),
                sport=" + ".join(sports),
                path=directory,
                zones=_add_zones([_zones(p) for p in parts]),
                ascent=sum(climbs) if (climbs := [c for p in parts if (c := _ascent(p)) is not None]) else None,
            )
        )
    return sorted(found, key=lambda s: s.start)


def _offline(m: Msg, number: int) -> list[tuple[int, int]]:
    return [(o.int(1, 0), o.int(2, 0)) for o in m.msgs(number)]


def _points(directory: Path, start: datetime) -> list[Point]:
    samples = load_any(directory, "SAMPLES")
    route = load_any(directory, "ROUTE")
    interval = seconds(samples.msg(1)) or 1.0
    pauses = sorted((seconds(p.msg(1)), seconds(p.msg(2))) for p in samples.msgs(30))

    def at(elapsed: float) -> datetime:
        # Sample times exclude pauses; put them back to get the real time.
        paused = sum(length for begin, length in pauses if begin < elapsed)
        return start + timedelta(seconds=elapsed + paused)

    # The last additive calibration applies to the whole exercise. This gives
    # exactly the minimum and maximum the watch stores in STATS.BPB.
    offset = 0.0
    for calibration in samples.msgs(7):
        if calibration.int(3) == 2:
            offset = calibration.float(2, 0.0)

    series = {
        "hr": (samples.varints(2), _offline(samples, 3)),
        "cadence": (samples.varints(4), _offline(samples, 5)),
        "altitude": ([a + offset for a in samples.floats(6)], _offline(samples, 18)),
        "temperature": (samples.floats(8), _offline(samples, 19)),
        "speed": (samples.floats(9), _offline(samples, 10)),
        "distance": (samples.floats(11), _offline(samples, 12)),
    }
    count = max((len(values) for values, _ in series.values()), default=0)
    points = [Point(i * interval, at(i * interval)) for i in range(count)]
    for name, (values, offline) in series.items():
        for point, value in zip(points, values):
            setattr(point, name, value)
        for first, last in offline:
            for point in points[first : last + 1]:
                setattr(point, name, None)
    for point in points:
        if point.hr == 0:
            point.hr = None

    times = [t / 1000 for t in route.varints(1)]
    altitudes = [wire.zigzag(a) for a in route.varints(4)]
    for i, (elapsed, lat, lon) in enumerate(zip(times, route.doubles(2), route.doubles(3))):
        if not points or not count:
            break
        index = round(elapsed / interval)
        if index < len(points):
            points[index].lat, points[index].lon = lat, lon
            if points[index].altitude is None and i < len(altitudes):
                points[index].altitude = float(altitudes[i])
    if not count:
        for i, (elapsed, lat, lon) in enumerate(zip(times, route.doubles(2), route.doubles(3))):
            altitude = float(altitudes[i]) if i < len(altitudes) else None
            points.append(Point(elapsed, at(elapsed), altitude=altitude, lat=lat, lon=lon))
    return points


def exercises(session: Session, lang: str = "en") -> list[Exercise]:
    return exercises_in(session.path, lang)


def exercises_in(path: Path, lang: str = "en") -> list[Exercise]:
    out = []
    session_start = local_datetime(load(path / "TSESS.BPB").msg(1))
    for directory in _exercise_dirs(path):
        base = load(directory / "BASE.BPB")
        heart = load(directory / "STATS.BPB").msg(1)
        start = local_datetime(base.msg(1)) or session_start
        sport_id, sport = _sport_name(directory, lang)
        out.append(
            Exercise(
                start=start,
                duration=seconds(base.msg(2)),
                sport_id=sport_id,
                sport=sport,
                distance=base.float(4, 0.0),
                calories=base.int(5, 0),
                ascent=base.float(10),
                descent=base.float(11),
                hr_avg=heart.int(2),
                hr_max=heart.int(3),
                zones=_zones(directory),
                points=_points(directory, start),
            )
        )
    return out


@dataclass
class Day:
    date: str
    steps: int | None = None
    distance: float | None = None
    calories: int | None = None
    worn_minutes: int | None = None  # awake and on the wrist
    moderate_minutes: int | None = None
    vigorous_minutes: int | None = None
    sleep_start: str | None = None
    sleep_end: str | None = None
    sleep_minutes: int | None = None
    rem_minutes: int | None = None
    light_minutes: int | None = None
    deep_minutes: int | None = None
    awake_minutes: int | None = None
    night_hr: int | None = None
    night_hrv: int | None = None
    night_breathing: float | None = None  # breaths a minute
    night_balance: float | None = None  # computed by the watch: 0 is usual, below is less recovered


BREATH = (1500, 15000)  # milliseconds between two breaths: 40 to 4 breaths a minute
MAX_BALANCE = 15.71  # the limit that Polar documents; the watch seems to stop at 10
STAGES = {-2: "awake_minutes", -3: "rem_minutes", -5: "light_minutes", -6: "deep_minutes"}


def _add_sleep(day: Day, m: Msg) -> None:
    start, end = local_datetime(m.msg(1)), local_datetime(m.msg(2))
    if not start or not end or end <= start:
        return
    total = (end - start).total_seconds()
    phases = [(p.int(1, 0), p.int(2, 0)) for p in m.msgs(5)]
    lengths = dict.fromkeys(STAGES, 0.0)
    for (begin, state), (following, _) in zip(phases, phases[1:] + [(total, 0)]):
        if state in lengths:
            lengths[state] += max(0, following - begin)
    day.sleep_start = start.strftime("%H:%M")
    day.sleep_end = end.strftime("%H:%M")
    for state, name in STAGES.items():
        setattr(day, name, round(lengths[state] / 60))
    day.sleep_minutes = round((total - lengths[-2]) / 60)


def night(root: Path, day: str) -> dict | None:
    """One night: when each phase begins, in seconds after falling asleep.

    Devices without SLEEPRES get sleep and interruptions from their activity
    classes instead, and no stages.
    """
    name = date.fromisoformat(day).strftime("%Y%m%d")
    first = start_date(root)
    if first and name < first.strftime("%Y%m%d"):
        return None  # before the start date: kept on the computer, not shown
    m = load(root / f"U/0/{name}/SLEEP/SLEEPRES.BPB")
    begin, end = local_datetime(m.msg(1)), local_datetime(m.msg(2))
    if not begin or not end or end <= begin:
        return _class_night(root, date.fromisoformat(day))
    phases = [
        {"at": p.int(1, 0), "stage": STAGES[p.int(2)].removesuffix("_minutes")} for p in m.msgs(5) if p.int(2) in STAGES
    ]
    return {
        "start": begin.isoformat(),
        "seconds": (end - begin).total_seconds(),
        "phases": phases,
        "stages": True,
    }


# Devices without SLEEPRES, such as the Loop 2, write activity classes in
# ACT/ASAMPL<n>.BPB instead: 1 sleep, 2 sedentary, 3 light, 4 and 5 moderate,
# 6 and 7 vigorous, 8 not worn. A file covers a known time only: from its first
# sample (field 1), for as many intervals (field 3) as it has step counts (field 5).
SLEEP_CLASS = 1
NOT_WORN = 8
LONG_BREAK = 3600  # seconds: a break at least this long ends a rest
MIN_SLEEP = 2 * 3600  # seconds of sleep needed for a rest to count as a night
MAX_STILL = 12 * 3600  # seconds of uninterrupted sleep class before it counts as not worn
MIN_STEPS = 20  # steps from 18:00 to 18:00 that show that someone wore the device
SHORT_GAP = 300  # seconds: a file often stops a minute before the next one starts
MIN_YEAR = 2000  # a file whose clock year is outside this range is ignored
MAX_YEAR = 2100
KNOWN_UNTIL = datetime(MAX_YEAR + 1, 1, 1)  # no file reaches past this


@dataclass
class Activity:
    """One ACT/ASAMPL<n>.BPB file, read once: its number, path, message and step counts."""

    number: int
    path: Path
    msg: Msg
    counts: list[int]


def _file_number(path: Path) -> int:
    """The n of ASAMPL<n>.BPB."""
    match = re.fullmatch(r"ASAMPL(\d+)\.BPB", path.name)
    return int(match[1]) if match else 0


def _activity(path: Path) -> Activity:
    """Read one activity file once."""
    msg = load(path)
    return Activity(_file_number(path), path, msg, msg.varints(5))


def _file_times(m: Msg, counts: list[int]) -> tuple[datetime, datetime, float] | None:
    """The time a file covers and its sample interval; None when the time is unknown or absurd.

    The times keep their UTC offset, so durations, overlaps and sorting are real
    time. A file whose offset is missing is placed as if it were UTC."""
    if 1 not in m:
        return None
    start = local_datetime(m.msg(1))
    if start is None:
        return None  # a wrong clock can write impossible dates
    if not MIN_YEAR <= start.year <= MAX_YEAR:
        return None
    interval = seconds(m.msg(3)) or 60.0  # normally one minute
    span = min(len(counts) * interval, (KNOWN_UNTIL - start.replace(tzinfo=None)).total_seconds())
    return start, start + timedelta(seconds=span), interval


def _classes(m: Msg) -> list[tuple[datetime, int]]:
    """When each activity class of one file begins, in the order of the file.

    A file opens with a placeholder class 8, whose time can be half a minute after
    the true first class that follows it: the order counts, not the time. The times
    keep their UTC offset, so that they compare in real time.
    """
    found = []
    for entry in m.msgs(7):
        when = local_datetime(entry.msg(2))
        kind = entry.int(1)
        if when is not None and kind is not None:
            found.append((when, kind))
    return found


def _timeline(files: list[Activity]) -> list[tuple[datetime, datetime, int]]:
    """Merge the classes of every file into one timeline, oldest first.

    A class holds until the next entry of the same file or the end of that file,
    never beyond. Where files overlap, a class other than 8 wins over 8, and
    between two others the lower file number wins. Time that no file covers is
    unknown and counts as not worn, except a short gap: the class goes on.
    Times compare in real time: their UTC offset is kept.
    """
    events = []
    for sample in files:
        times = _file_times(sample.msg, sample.counts)
        if times is None:
            continue
        start, end, _ = times
        key = (sample.number, str(sample.path))
        events.append((start, key, NOT_WORN))  # before the first entry, the class is unknown
        for when, kind in _classes(sample.msg):
            when = start = max(when, start)  # never back in time: see _classes
            if when < end:
                events.append((when, key, kind))
        events.append((end, key, None))  # None: the file stops covering
    events.sort(key=lambda event: event[0])  # stable: a file's own events keep their order

    runs = []
    active: dict[tuple[int, str], int] = {}
    index = 0
    while index < len(events):
        when = events[index][0]
        while index < len(events) and events[index][0] == when:
            _, key, change = events[index]
            if change is None:
                active.pop(key, None)
            else:
                active[key] = change
            index += 1
        if index == len(events):
            break
        following = events[index][0]
        if active:
            kind = _effective(active)
        else:  # no file covers this time
            kind = runs[-1][2] if runs and (following - when).total_seconds() <= SHORT_GAP else NOT_WORN
        if runs and runs[-1][2] == kind:
            runs[-1] = (runs[-1][0], following, kind)
        else:
            runs.append((when, following, kind))
    return runs


def _effective(active: dict[tuple[int, str], int]) -> int:
    """The class of a moment: a class other than 8 wins over 8, else the lower file number wins."""
    best = None
    for key, kind in active.items():
        if kind != NOT_WORN and (best is None or key < best[0]):
            best = (key, kind)
    return best[1] if best else NOT_WORN


def _still(runs: list[tuple[datetime, datetime, int]]) -> list[tuple[datetime, datetime, int]]:
    """Treat an uninterrupted sleep class of more than twelve hours as not worn.

    A watch that lies still can report sleep for days. Twelve hours is our
    convention, not Polar's.
    """
    out = []
    for begin, end, kind in runs:
        if kind == SLEEP_CLASS and (end - begin).total_seconds() > MAX_STILL:
            kind = NOT_WORN
        if out and out[-1][2] == kind:
            out[-1] = (out[-1][0], end, kind)
        else:
            out.append((begin, end, kind))
    return out


def _window_end(moment: datetime) -> date:
    """The day a moment belongs to: a night runs from 18:00 to 18:00 and belongs to the day it ends."""
    day = moment.date()
    if moment.hour < 18 or day == date.max:
        return day
    return day + timedelta(days=1)


def _clip(runs: list[tuple[datetime, datetime, int]]) -> dict[date, list[tuple[datetime, datetime, int]]]:
    """Split the class timeline, oldest first, into 18:00-to-18:00 windows.

    The windows stay in the local time of the entry; the spans between them are
    real time."""
    windows: dict[date, list[tuple[datetime, datetime, int]]] = {}
    for begin, end, kind in runs:
        start = begin
        while start < end:
            stop = min(end, datetime.combine(_window_end(start), time(18), start.tzinfo))
            if stop <= start:
                break  # date.max: there is no next window
            windows.setdefault(_window_end(start), []).append((start, stop, kind))
            start = stop
    return windows


def _longer(best: tuple | None, candidate: tuple) -> tuple:
    """The rest with the longest span, and the most sleep when two spans are equal."""
    if best is None:
        return candidate
    return candidate if (candidate[1] - candidate[0], candidate[2]) > (best[1] - best[0], best[2]) else best


def _rest(segments: list[tuple[datetime, datetime, int]]) -> tuple | None:
    """The longest rest of one window: start, end, seconds asleep, seconds of breaks.

    A break under one hour does not end the rest but is not counted as sleep;
    a longer break ends it, and so does not worn time over one hour.
    """
    best = None
    start = end = None
    asleep = awake = pending = 0.0
    for begin, stop, kind in segments:
        if kind == SLEEP_CLASS:
            if start is None or pending >= LONG_BREAK:
                if start is not None:
                    best = _longer(best, (start, end, asleep, awake))
                start, asleep, awake = begin, 0.0, 0.0
            else:
                awake += pending
            asleep += (stop - begin).total_seconds()
            end = stop
            pending = 0.0
        elif start is not None:
            pending += (stop - begin).total_seconds()
    if start is not None:
        best = _longer(best, (start, end, asleep, awake))
    return best


def _window_steps(files: list[Activity]) -> Counter:
    """The steps of each 18:00-to-18:00 window."""
    total = Counter()
    for sample in files:
        times = _file_times(sample.msg, sample.counts) if any(sample.counts) else None
        if times is None:
            continue
        start, _, interval = times
        for i, value in enumerate(sample.counts):
            if value > 0:
                total[_window_end(start + timedelta(seconds=i * interval))] += value
    return total


def _nights(files: list[Activity]) -> dict[date, tuple[tuple, list]]:
    """The best rest of each window, with the segments of the window.

    It must hold at least two hours of sleep, and the window some steps: a device
    left in a drawer reports sleep too, but nobody walks with it.
    """
    steps = _window_steps(files)
    found = {}
    for end, segments in _clip(_still(_timeline(files))).items():
        rest = _rest(segments)
        if rest is not None and rest[2] >= MIN_SLEEP and steps[end] >= MIN_STEPS:
            found[end] = rest, segments
    return found


def _add_rest(day: Day, rest: tuple) -> None:
    """Fill the sleep of a day from a rest found in the activity classes. There are no stages."""
    start, end, asleep, awake = rest
    day.sleep_start = start.strftime("%H:%M")
    day.sleep_end = end.strftime("%H:%M")
    day.sleep_minutes = round(asleep / 60)
    day.awake_minutes = round(awake / 60)


def _class_night(root: Path, end: date) -> dict | None:
    """A night derived from the activity classes, for devices without SLEEPRES."""
    first = start_date(root)
    stamp = first.strftime("%Y%m%d") if first else None
    files = []
    for path in sorted(root.glob("U/0/[0-9]*/ACT/ASAMPL*.BPB")):
        name = path.parent.parent.name
        if stamp and len(name) == 8 and name.isdigit() and name < stamp:
            continue  # before the start date: kept on the computer, not shown
        files.append(_activity(path))
    found = _nights(files).get(end)
    if found is None:
        return None
    (onset, stop, _, _), segments = found
    phases = []
    for begin, last, kind in segments:
        if last <= onset or begin >= stop:
            continue
        stage = "asleep" if kind == SLEEP_CLASS else "awake"
        if not phases or phases[-1]["stage"] != stage:
            phases.append({"at": round(max(0, (begin - onset).total_seconds())), "stage": stage})
    return {
        "start": onset.replace(tzinfo=None).isoformat(),
        "seconds": (stop - onset).total_seconds(),
        "phases": phases,
        "stages": False,
    }


def _steps(samples: list[Activity]) -> int:
    """The steps of a day: for each real minute, the largest count among the files.

    Files that overlap in time must not count the same minutes twice; files
    that do not overlap give the same total as a plain sum. A file without a
    start time cannot be placed in a minute and is added whole; one whose time
    is impossible or absurd is ignored.
    """
    whole = 0
    placed = []
    for sample in samples:
        if not sample.counts:
            continue
        if 1 not in sample.msg:
            whole += sum(sample.counts)
            continue
        times = _file_times(sample.msg, sample.counts)
        if times is None:
            continue  # a wrong clock or an absurd year: ignored
        placed.append((times, sample.counts))
    if not placed:
        return whole
    placed.sort(key=lambda item: item[0][0])
    if not any(a[0][1] > b[0][0] for a, b in pairwise(placed)):
        return whole + sum(sum(counts) for _, counts in placed)
    per_minute: dict[int, int] = {}
    for (start, _, interval), counts in placed:
        base = int(start.timestamp() // 60)  # real minutes, so a repeated hour is not merged
        for i, value in enumerate(counts):
            minute = base + int(i * interval // 60)
            if value > per_minute.get(minute, 0):
                per_minute[minute] = value
    return whole + sum(per_minute.values())


def _add_activity(day: Day, directory: Path, samples: list[Activity]) -> None:
    summary = load(directory / "DSUM/DSUM.BPB")
    if 1 in summary:
        day.steps = _positive(summary.int(2))
        # The Loop counts steps but leaves the distance at zero.
        day.distance = _positive(summary.float(8)) if summary.float(8) or not day.steps else None
        day.calories = sum(max(0, summary.int(n, 0)) for n in (3, 4, 5))
    if 7 in summary:
        minutes = [round(seconds(summary.msg(7).msg(n)) / 60) for n in range(1, 9)]
        day.worn_minutes = sum(minutes[2:])
        day.moderate_minutes = minutes[4] + minutes[5]
        day.vigorous_minutes = minutes[6] + minutes[7]
    # A restart, for example after charging, can empty the summary of the day.
    # The steps of each minute are still there.
    counted = _steps(samples)
    if counted > (day.steps or 0) * 1.05 + 50:
        day.steps = counted
        day.distance = day.calories = None
    if not day.steps and not day.worn_minutes:
        day.steps = day.distance = None  # not worn, which is not the same as no steps


def _positive(value):
    return value if value is not None and value >= 0 else None


def days(root: Path) -> list[Day]:
    first = start_date(root)
    out = []
    files: list[Activity] = []
    for directory in sorted(root.glob("U/0/[0-9]*")):
        name = directory.name
        try:
            current = date(int(name[:4]), int(name[4:6]), int(name[6:]))
        except ValueError:
            continue
        if first and current < first:
            continue  # before the start date: kept on the computer, not shown
        day = Day(current.isoformat())
        loaded = [_activity(p) for p in sorted(directory.glob("ACT/ASAMPL*.BPB"))]
        _add_activity(day, directory, loaded)
        files += loaded
        _add_sleep(day, load(directory / "SLEEP/SLEEPRES.BPB"))
        night = load(directory / "NR/NR.BPB")
        if (night.int(8) or 0) > 0:
            day.night_hr = round(60000 / night.int(8))
        if (night.int(9) or 0) > 0:
            day.night_hrv = night.int(9)
        if BREATH[0] <= (night.int(10) or 0) <= BREATH[1]:
            day.night_breathing = round(60000 / night.int(10), 1)
        balance = night.float(3)
        # The watch writes -100 when it has too few recent nights to compare with.
        if balance is not None and abs(balance) <= MAX_BALANCE:
            day.night_balance = round(balance, 1)
        out.append(day)
    # Devices without SLEEPRES write activity classes instead; SLEEPRES wins when it holds a night.
    nights = _nights(files)
    for day in out:
        found = nights.get(date.fromisoformat(day.date))
        if day.sleep_minutes is None and found is not None:
            _add_rest(day, found[0])
    return [day for day in out if any(v is not None for k, v in vars(day).items() if k != "date")]


def devices(root: Path) -> dict[str, str]:
    """Return the serial and model of each device copied under root."""
    found = {}
    for directory in sorted(root.glob("*/")):
        if (directory / "U").is_dir():
            found[directory.name] = load(directory / "DEVICE.BPB").str(7) or directory.name
    return found


def valid_serial(serial: str) -> bool:
    return re.fullmatch(r"[\w-][\w .-]*", serial) is not None


def device_dir(root: Path, serial: str) -> Path:
    """Each device has its own directory, so that their days do not mix."""
    if not valid_serial(serial):
        raise ValueError(t("error.serial", serial=repr(serial)))
    return root / serial


START_FILE = "start-date.json"


def start_date(root: Path) -> date | None:
    """The first day shown and copied for this device, if one was set."""
    path = root / START_FILE
    try:
        raw = json.loads(path.read_text("utf-8"))
        return date.fromisoformat(raw["start"])
    except FileNotFoundError:
        return None  # no file: no start date
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise ValueError(t("error.start_date_read", file=path)) from error


def parse_start(text: str) -> date:
    """A start date, strictly YYYY-MM-DD and a real day."""
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        raise ValueError(t("error.expected_date"))
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise ValueError(t("error.expected_date")) from None


def set_start_date(root: Path, day: date | None) -> None:
    """Store the start date in the device's folder, or remove it. Nothing else is touched."""
    path = root / START_FILE
    if day is None:
        path.unlink(missing_ok=True)
        return
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    handle, name = tempfile.mkstemp(prefix=path.name + ".", suffix=".part", dir=root)
    with os.fdopen(handle, "w", encoding="utf-8") as f:
        f.write(json.dumps({"start": day.isoformat()}) + "\n")
    Path(name).replace(path)
