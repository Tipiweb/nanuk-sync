"""Decode the files copied from the watch into plain Python objects."""

from __future__ import annotations

import gzip
import re
import struct
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import wire
from .i18n import t


class Msg:
    """Read-only view of a protobuf message, addressed by field number."""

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
        return Msg(value if isinstance(value, bytes) else b"")

    def msgs(self, number: int) -> list[Msg]:
        return [Msg(v) for v in self._fields.get(number, []) if isinstance(v, bytes)]

    def varints(self, number: int) -> list[int]:
        out = []
        for value in self._fields.get(number, []):
            if isinstance(value, int):
                out.append(value)
                continue
            pos = 0
            while pos < len(value):
                item, pos = wire.read_varint(value, pos)
                out.append(item)
        return out

    def _packed(self, number: int, fmt: str) -> list[float]:
        raw = b"".join(v for v in self._fields.get(number, []) if isinstance(v, bytes))
        return [v for (v,) in struct.iter_unpack(fmt, raw)]

    def floats(self, number: int) -> list[float]:
        return self._packed(number, "<f")

    def doubles(self, number: int) -> list[float]:
        return self._packed(number, "<d")


def load(path: Path) -> Msg:
    """Load a .BPB or .GZB file; a missing file is an empty message."""
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return Msg()
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    return Msg(raw)


def load_any(directory: Path, stem: str) -> Msg:
    for suffix in (".GZB", ".BPB"):
        if (directory / (stem + suffix)).exists():
            return load(directory / (stem + suffix))
    return Msg()


def seconds(m: Msg) -> float:
    return m.int(1, 0) * 3600 + m.int(2, 0) * 60 + m.int(3, 0) + m.int(4, 0) / 1000


def local_datetime(m: Msg) -> datetime | None:
    """PbLocalDateTime: wall-clock time plus UTC offset in minutes."""
    day, clock = m.msg(1), m.msg(2)
    if 1 not in day:
        return None
    return datetime(
        day.int(1), day.int(2), day.int(3),
        clock.int(1, 0), clock.int(2, 0), clock.int(3, 0), clock.int(4, 0) * 1000,
        timezone(timedelta(minutes=m.int(4, 0))),
    )  # fmt: skip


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
    found = []
    for tsess in root.glob("U/0/*/E/*/TSESS.BPB"):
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
    """The stages of one night: when each begins, in seconds after falling asleep."""
    name = date.fromisoformat(day).strftime("%Y%m%d")
    m = load(root / f"U/0/{name}/SLEEP/SLEEPRES.BPB")
    start, end = local_datetime(m.msg(1)), local_datetime(m.msg(2))
    if not start or not end or end <= start:
        return None
    phases = [
        {"at": p.int(1, 0), "stage": STAGES[p.int(2)].removesuffix("_minutes")} for p in m.msgs(5) if p.int(2) in STAGES
    ]
    return {"start": start.isoformat(), "seconds": (end - start).total_seconds(), "phases": phases}


def _add_activity(day: Day, directory: Path) -> None:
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
    counted = sum(sum(load(p).varints(5)) for p in directory.glob("ACT/ASAMPL*.BPB"))
    if counted > (day.steps or 0) * 1.05 + 50:
        day.steps = counted
        day.distance = day.calories = None
    if not day.steps and not day.worn_minutes:
        day.steps = day.distance = None  # not worn, which is not the same as no steps


def _positive(value):
    return value if value is not None and value >= 0 else None


def days(root: Path) -> list[Day]:
    out = []
    for directory in sorted(root.glob("U/0/[0-9]*")):
        name = directory.name
        try:
            day = Day(date(int(name[:4]), int(name[4:6]), int(name[6:])).isoformat())
        except ValueError:
            continue
        _add_activity(day, directory)
        _add_sleep(day, load(directory / "SLEEP/SLEEPRES.BPB"))
        night = load(directory / "NR/NR.BPB")
        if (night.int(8) or 0) > 0:
            day.night_hr = round(60000 / night.int(8))
        if (night.int(9) or 0) > 0:
            day.night_hrv = night.int(9)
        if any(v is not None for k, v in vars(day).items() if k != "date"):
            out.append(day)
    return out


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
