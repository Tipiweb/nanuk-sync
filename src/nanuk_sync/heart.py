"""The heart rate over a day, from the measurements the watch takes by itself.

AUTOS files hold heart rates (one value, or one value a second for some
minutes) and series of intervals between beats. They exist twice: one file for
each day in <day>/NR/, and the last days in more detail in AUTOS/. Both are
read, and the same moment counts once. A watch that stopped in the middle of a
write leaves a file cut in its last measurement: what comes before is good.

A day is cut into 5-minute slots, each with the median of what is known. The
heart rates come first. Intervals only fill the slots without any, and those
taken while moving are left out, because they read too high. A slot without
measurements stays unknown.
"""

from __future__ import annotations

import json
import os
import subprocess
from collections import defaultdict
from datetime import date, datetime, time, timedelta
from functools import lru_cache
from pathlib import Path
from statistics import median

from . import data, wire
from .i18n import t

SLOT = 300  # seconds
SLOTS = 24 * 3600 // SLOT  # in a day
HOUR = 3600 // SLOT
MIN_BPM, MAX_BPM = 30, 220  # outside: not a heart rate (the watch writes 0 when it finds none)
MIN_BEATS = 20  # intervals needed for a slot
MOVING = 2  # bit of an interval's state

# The conditions under which the forecast was compared with simple rules; see docs/heart.md.
CONTEXT = 7 * SLOTS  # slots before the hour that the model sees
MIN_KNOWN = 48  # known slots in the 24 hours before
RECENT = 3  # one of the last slots before the hour must be known
TIMEOUT = 180  # seconds


def _entries(raw: bytes):
    """The top level messages of a file, up to the first damage."""
    pos = 0
    while pos < len(raw):
        try:
            key, start = wire.read_varint(raw, pos)
            size, start = wire.read_varint(raw, start)
            if key & 7 != wire.BYTES or start + size > len(raw):
                return
            yield key >> 3, data.Msg(raw[start : start + size])
        except wire.WireError:
            return
        pos = start + size


def _file_day(m: data.Msg) -> datetime | None:
    try:
        return datetime(m.int(1), m.int(2), m.int(3))
    except (TypeError, ValueError):
        return None


@lru_cache(maxsize=1024)
def _read(path: Path, modified: int, size: int) -> tuple[dict[datetime, list[int]], dict[datetime, list[int]]]:
    """Heart rates and intervals (ms, negative when moving) of one file, by the moment each series begins."""
    rates: dict[datetime, list[int]] = {}
    beats: dict[datetime, list[int]] = {}
    day = None
    for number, m in _entries(path.read_bytes()):
        if number == 1:
            day = _file_day(m)
        if day is None or number not in (2, 3):
            continue
        moment = day + timedelta(seconds=data.seconds(m.msg(2)))
        if number == 2:
            rates[moment] = m.varints(3)
            continue
        series = m.msg(3)
        states = series.varints(3)
        length, kept = 0, []
        for i, change in enumerate(series.varints(1)):
            length += wire.zigzag(change)
            moving = i < len(states) and states[i] & MOVING
            kept.append(-length if moving else length)  # its duration still counts
        beats[moment] = kept
    return rates, beats


def _files(root: Path) -> list[Path]:
    found = [*root.glob("U/0/[0-9]*/NR/AUTOS.BPB"), *root.glob("U/0/AUTOS/AUTOS*.BPB")]
    return sorted(p for p in found if p.is_file())


def _slot(moment: datetime) -> datetime:
    return moment.replace(minute=moment.minute // 5 * 5, second=0, microsecond=0)


def _detail(values: list[int]) -> tuple[int, int]:
    return len(values), sum(v < 0 for v in values)


@lru_cache(maxsize=4)
def _known(files: tuple[tuple[Path, int, int], ...]) -> dict[datetime, float]:
    rates: dict[datetime, list[int]] = {}
    beats: dict[datetime, list[int]] = {}
    for file in files:
        for whole, part in zip((rates, beats), _read(*file)):
            for moment, values in part.items():
                if moment not in whole or _detail(values) > _detail(whole[moment]):
                    whole[moment] = values
    by_rate, by_beat = defaultdict(dict), defaultdict(list)
    for moment, values in rates.items():
        for i, bpm in enumerate(values):
            if MIN_BPM <= bpm <= MAX_BPM:
                at = moment + timedelta(seconds=i)
                by_rate[_slot(at)][at.replace(microsecond=0)] = bpm
    for moment, values in beats.items():
        for length in values:
            moment += timedelta(milliseconds=abs(length))
            if 60000 / MAX_BPM <= length <= 60000 / MIN_BPM:
                by_beat[_slot(moment)].append(length)
    known = {at: 60000 / median(values) for at, values in by_beat.items() if len(values) >= MIN_BEATS}
    known.update({at: float(median(values.values())) for at, values in by_rate.items()})
    return dict(sorted(known.items()))


def slots(root: Path) -> dict[datetime, float]:
    """The median heart rate of each 5-minute slot that is known, from the start date on."""
    stats = [(path, path.stat()) for path in _files(root)]
    known = _known(tuple((path, stat.st_mtime_ns, stat.st_size) for path, stat in stats))
    first = data.start_date(root)
    return {at: bpm for at, bpm in known.items() if not first or at.date() >= first}


def days(known: dict[datetime, float]) -> list[dict]:
    """The days with measurements, newest first, and how many slots of each are known."""
    count: dict[date, int] = defaultdict(int)
    for at in known:
        count[at.date()] += 1
    return [{"date": day.isoformat(), "known": count[day]} for day in sorted(count, reverse=True)]


def day(known: dict[datetime, float], wanted: date) -> dict:
    """One day: 288 values or None, the lowest and the highest with their time."""
    start = datetime.combine(wanted, time())
    values = [known.get(start + timedelta(seconds=SLOT * i)) for i in range(SLOTS)]
    rounded = [None if v is None else round(v) for v in values]
    found = [(v, i) for i, v in enumerate(rounded) if v is not None]

    def extreme(pick) -> dict | None:
        if not found:
            return None
        value = pick(v for v, _ in found)
        at = next(i for v, i in found if v == value)
        return {"value": value, "time": f"{at * 5 // 60:02d}:{at * 5 % 60:02d}"}

    return {
        "date": wanted.isoformat(),
        "values": rounded,
        "known": len(found),
        "low": extreme(min),
        "high": extreme(max),
    }


# The range that Mistral's Timestral model expected, computed by a separate
# Python that has PyTorch. Nanuk Sync never installs, imports or downloads it.


def forecaster() -> tuple[Path, Path] | None:
    """The Python and the model directory of the separate installation; None when it is not there."""
    home = os.environ.get("XDG_DATA_HOME")
    base = Path(home) if home and Path(home).is_absolute() else Path.home() / ".local/share"
    base = Path(os.environ.get("NANUK_TIMESTRAL") or base / "nanuk-timestral")
    python, model = base / "venv/bin/python", base / "model"
    return (python, model) if python.is_file() and (model / "model.safetensors").is_file() else None


def _hours(known: dict[datetime, float], wanted: date) -> list[tuple[int, list[float | None]]]:
    """The hours of a day that can be forecast, each with the 7 days before it and nothing after."""
    start = datetime.combine(wanted, time())
    before = [known.get(start + timedelta(seconds=SLOT * i)) for i in range(-CONTEXT, SLOTS)]
    out = []
    for hour in range(24):
        context = before[hour * HOUR : hour * HOUR + CONTEXT]
        enough = sum(v is not None for v in context[-SLOTS:]) >= MIN_KNOWN
        if enough and any(v is not None for v in context[-RECENT:]):
            out.append((hour, context))
    return out


def _forecast(contexts: list[list[float | None]]) -> list[dict]:
    found = forecaster()
    if not found:
        raise ValueError(t("error.expected_missing"))
    python, model = found
    script = Path(__file__).with_name("timestral_run.py")
    environment = {**os.environ, "HF_HUB_OFFLINE": "1", "HF_HUB_DISABLE_TELEMETRY": "1"}
    try:
        done = subprocess.run(
            [python, "-I", script, model],
            check=False,
            input=json.dumps({"contexts": contexts, "length": HOUR}),
            capture_output=True,
            text=True,
            timeout=TIMEOUT,
            env=environment,
        )
        answer = json.loads(done.stdout) if done.returncode == 0 else None
    except subprocess.TimeoutExpired:
        raise ValueError(t("error.expected_timeout")) from None
    except (OSError, ValueError):
        answer = None
    if not isinstance(answer, list) or len(answer) != len(contexts):
        raise ValueError(t("error.expected_failed"))
    for item in answer:
        for name in ("low", "high"):
            if not isinstance(item, dict) or not isinstance(item.get(name), list) or len(item[name]) != HOUR:
                raise ValueError(t("error.expected_failed"))
    return answer


def expected(known: dict[datetime, float], wanted: date) -> dict:
    """For each slot, the range where 80 % of the values were expected, hour after hour.

    inside and compared count the measured slots, so that a reader sees how
    often the range was right: about two slots in ten are normally outside.
    """
    low: list[int | None] = [None] * SLOTS
    high: list[int | None] = [None] * SLOTS
    hours = _hours(known, wanted)
    for (hour, _), found in zip(hours, _forecast([context for _, context in hours]) if hours else ()):
        low[hour * HOUR : (hour + 1) * HOUR] = [round(v) for v in found["low"]]
        high[hour * HOUR : (hour + 1) * HOUR] = [round(v) for v in found["high"]]
    measured = day(known, wanted)["values"]
    pairs = [(v, a, b) for v, a, b in zip(measured, low, high) if v is not None and a is not None]
    return {
        "date": wanted.isoformat(),
        "low": low,
        "high": high,
        "compared": len(pairs),
        "inside": sum(a <= v <= b for v, a, b in pairs),
    }
