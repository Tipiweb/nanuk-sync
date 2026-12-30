"""A summary of one calendar week or month, next to the previous one.

The figures reuse the rules of trends.py: a day counts when the watch was
worn long enough, a night without data is missing, and the averages are the
same ones. Each figure is rounded as it is displayed, and the difference is
computed from those rounded values, so that the numbers a reader sees agree.
A period that is not finished is compared with the same number of first days
of the previous one, and says so; its days are counted over the days that
have passed. With fewer than three days of data on either side, an average
is shown but no difference is computed; training totals are exact counts and
always show their difference. A record needs at least three earlier values
to beat. A difference is a signed number, or earlier or later for a bedtime,
never good or bad. Nothing here is a score or a diagnosis.
"""

from __future__ import annotations

import math
from datetime import date, timedelta
from pathlib import Path
from statistics import fmean

from . import data, trends
from .data import Day, Session
from .i18n import t

MIN_DAYS = 3  # days with data needed on each side for a difference to mean something

# Name: value of a day, and whether the day counts. The rules of trends.py are
# reused as they are, plus the bedtime, which trends.py knows but does not average.
METRICS = {
    "sleep": trends.METRICS["sleep"],
    "bedtime": (trends.bedtime, lambda d: d.sleep_start is not None),
    "night_hr": trends.METRICS["night_hr"],
    "night_hrv": trends.METRICS["night_hrv"],
    "steps": trends.METRICS["steps"],
    "active": trends.METRICS["active"],
}


def _round(value: float) -> int:
    """Round half up, as the web app's Math.round does, so that both show the same figure."""
    return math.floor(value + 0.5)


def _bounds(period: str, start: date) -> tuple[date, date]:
    """The first and last day of the week (Monday to Sunday) or month of start."""
    if period == "week":
        first = start - timedelta(days=start.weekday())
        return first, first + timedelta(days=6)
    if period == "month":
        first = start.replace(day=1)
        return first, (first + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    raise ValueError(t("error.request"))


def _previous(period: str, first: date) -> tuple[date, date]:
    """The first and last day of the period of the same kind before this one."""
    last = first - timedelta(days=1)
    if period == "week":
        return last - timedelta(days=6), last
    return last.replace(day=1), last


def _average(dated: list[tuple[date, Day]], span: tuple[date, date] | None, name: str) -> tuple[float | None, int]:
    """The average of one metric over the days of the span that count, and how many they are."""
    if span is None:
        return None, 0
    low, high = span
    value, counts = METRICS[name]
    known = [value(d) for day, d in dated if low <= day <= high and counts(d)]
    return (fmean(known) if known else None), len(known)


def _totals(sessions: list[Session]) -> dict | None:
    """Count, total duration and distance, and distinct days of some sessions; None when there are none."""
    if not sessions:
        return None
    return {
        "count": len(sessions),
        "duration": sum(s.duration for s in sessions),
        "distance": sum(s.distance for s in sessions),
        "days": len({s.start.date() for s in sessions}),
    }


def _total(totals: dict | None, name: str) -> int:
    """One training total, rounded as it is displayed (seconds, two decimals of a km); 0 when there are none."""
    if totals is None:
        return 0
    value = totals[name]
    return _round(value / 10) * 10 if name == "distance" else _round(value)


def _better(before: dict | None, inside: dict | None, lower: bool) -> dict | None:
    """The record of the period when it beats the best before it; None otherwise."""
    if not before or not inside:
        return None  # nothing to beat, or nothing new
    better = inside["value"] < before["value"] if lower else inside["value"] > before["value"]
    return {**inside, "previous": before["value"]} if better else None


def _beaten(before_days: list[Day], period_days: list[Day], before: list[Session], inside: list[Session]) -> list[dict]:
    """The records of the period that beat at least three earlier values."""
    out = []
    old_days, new_days = trends.day_bests(before_days), trends.day_bests(period_days)
    for name in ("steps", "sleep"):
        value, counts = trends.METRICS[name]
        # As in day_bests: a day with many steps counts even if the watch was hardly worn.
        earlier = [d for d in before_days if (value(d) if name == "steps" else counts(d))]
        if len(earlier) < MIN_DAYS:
            continue  # fewer than three earlier values to beat
        if record := _better(old_days.get(name), new_days.get(name), lower=False):
            out.append({"kind": name, **record})
    old_sports, new_sports = trends.sport_bests(before), trends.sport_bests(inside)
    for sport, kept in new_sports.items():
        old = old_sports.get(sport, {})
        if old.get("count", 0) < MIN_DAYS:
            continue  # fewer than three earlier sessions of this sport to beat
        for name in ("distance", "duration", "ascent"):
            if record := _better(old.get("best", {}).get(name), kept["best"].get(name), lower=False):
                out.append({"kind": name, "sport": sport, **record})
        for meters, best in kept["efforts"].items():
            if record := _better(old.get("efforts", {}).get(meters), best, lower=True):
                out.append({"kind": "effort", "sport": sport, "meters": meters, **record})
    return out


def report(
    root: Path,
    days: list[Day],
    sessions: list[Session],
    period: str,
    start: date,
    today: date | None = None,
) -> dict:
    """The figures of the week or month that contains start, next to the previous one.

    days and sessions are the copied data, already limited by the start date;
    the start date is applied here too, so that a caller cannot show hidden days.
    """
    try:
        first, last = _bounds(period, start)
        prev_first, prev_last = _previous(period, first)
    except OverflowError:
        raise ValueError(t("error.date_range")) from None
    today = today or date.today()
    length = (last - first).days + 1
    elapsed = min(max((today - first).days + 1, 0), length)
    partial = elapsed < length
    # A period not finished is compared with the same number of first days of the previous one.
    compared = min(elapsed, (prev_last - prev_first).days + 1) if partial else (prev_last - prev_first).days + 1
    prev_end = prev_first + timedelta(days=compared - 1) if compared else None

    hidden = data.start_date(root)
    dated = [(date.fromisoformat(d.date), d) for d in days]
    timed = [(s.start.date(), s) for s in sessions]
    if hidden:  # the start date hides, never deletes
        dated = [(day, d) for day, d in dated if day >= hidden]
        timed = [(day, s) for day, s in timed if day >= hidden]

    def span(low: date, high: date | None) -> tuple[date, date] | None:
        if high is None or low > high:
            return None
        if hidden and low < hidden:
            low = hidden
        return (low, high) if low <= high else None

    # The days of the period are counted over the days that have passed, not over
    # the whole period: an unfinished week on Wednesday has 3 days, not 7.
    current = span(first, min(last, today))
    previous = span(prev_first, prev_end)

    metrics = {}
    for name in METRICS:
        value, count = _average(dated, current, name)
        before, before_count = _average(dated, previous, name)
        # Rounded as displayed, and the difference computed from those rounded values.
        value = _round(value) if value is not None else None
        before = _round(before) if before is not None else None
        enough = count >= MIN_DAYS and before_count >= MIN_DAYS
        difference = value - before if enough and value is not None and before is not None else None
        metrics[name] = {
            "value": value,
            "previous": before,
            "difference": difference,
            "count": count,
            "previous_count": before_count,
        }

    training = {}
    for sport in sorted({s.sport for _, s in timed}):
        inside = [s for day, s in timed if current and current[0] <= day <= current[1] and s.sport == sport]
        before = [s for day, s in timed if previous and previous[0] <= day <= previous[1] and s.sport == sport]
        now, old = _totals(inside), _totals(before)
        if now is None and old is None:
            continue
        entry = {"days": now["days"] if now else 0, "previous_days": old["days"] if old else 0}
        for name in ("count", "duration", "distance"):
            # Totals are exact counts, not averages: the difference is always shown,
            # and a side without sessions counts as 0 rather than as missing.
            value, previous_value = _total(now, name), _total(old, name)
            entry[name] = {"value": value, "previous": previous_value, "difference": value - previous_value}
        training[sport] = entry

    before_days = [d for day, d in dated if day < first]
    period_days = [d for day, d in dated if current and current[0] <= day <= current[1]]
    before_sessions = [s for day, s in timed if day < first]
    period_sessions = [s for day, s in timed if current and current[0] <= day <= current[1]]
    all_days = [day for day, _ in dated] + [day for day, _ in timed]

    return {
        "period": period,
        "start": first.isoformat(),
        "end": last.isoformat(),
        "previous_start": prev_first.isoformat(),
        "previous_end": prev_last.isoformat(),
        "partial": partial,
        "days": (current[1] - current[0]).days + 1 if current else 0,
        "previous_days": (previous[1] - previous[0]).days + 1 if previous else 0,
        "data_start": min(all_days).isoformat() if all_days else None,
        "data_end": max(all_days).isoformat() if all_days else None,
        "metrics": metrics,
        "training": training,
        "records": _beaten(before_days, period_days, before_sessions, period_sessions),
    }
