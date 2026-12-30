"""Answers to a question turned into three choices: a metric, a measure, a period.

A local AI model may turn a person's question into these three choices, but it
never sees the health data and never writes a word that is shown: every figure
and every judgement here is computed and written by Python, with the rules of
trends.py and report.py reused as they are. The three choices are also menus,
so everything works without any AI, and a misread question is corrected with
one click. The rules, their sources and their limits are in docs/answers.md.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from statistics import fmean

from . import data, i18n, trends
from .i18n import t

METRICS = (
    "sleep",
    "bedtime",
    "wake",
    "interruptions",
    "night_hr",
    "night_hrv",
    "steps",
    "active",
    "sessions",
    "session_time",
    "session_distance",
    "session_hr",
)
MEASURES = ("judge", "average", "total", "highest", "lowest", "compare_with_before", "list")
PERIODS = ("last_day", "last_7_days", "last_28_days", "this_year", "everything")

# Every text key appears here or at its call site as a whole quoted word, so
# that the test which compares the locale files with the code finds them.
_METRIC_KEYS = {
    "sleep": "answers.metric.sleep",
    "bedtime": "answers.metric.bedtime",
    "wake": "answers.metric.wake",
    "interruptions": "answers.metric.interruptions",
    "night_hr": "answers.metric.night_hr",
    "night_hrv": "answers.metric.night_hrv",
    "steps": "answers.metric.steps",
    "active": "answers.metric.active",
    "sessions": "answers.metric.sessions",
    "session_time": "answers.metric.session_time",
    "session_distance": "answers.metric.session_distance",
    "session_hr": "answers.metric.session_hr",
}
_MEASURE_KEYS = {
    "judge": "answers.measure.judge",
    "average": "answers.measure.average",
    "total": "answers.measure.total",
    "highest": "answers.measure.highest",
    "lowest": "answers.measure.lowest",
    "compare_with_before": "answers.measure.compare_with_before",
    "list": "answers.measure.list",
}
_PERIOD_KEYS = {
    "last_day": "answers.period.last_day",
    "last_7_days": "answers.period.last_7_days",
    "last_28_days": "answers.period.last_28_days",
    "this_year": "answers.period.this_year",
    "everything": "answers.period.everything",
}
_MONTH_KEYS = (
    "answers.month.1",
    "answers.month.2",
    "answers.month.3",
    "answers.month.4",
    "answers.month.5",
    "answers.month.6",
    "answers.month.7",
    "answers.month.8",
    "answers.month.9",
    "answers.month.10",
    "answers.month.11",
    "answers.month.12",
)
_UNIT_KEYS = {
    "sleep": "answers.unit.nights",
    "bedtime": "answers.unit.nights",
    "wake": "answers.unit.nights",
    "interruptions": "answers.unit.nights",
    "night_hr": "answers.unit.nights",
    "night_hrv": "answers.unit.nights",
    "steps": "answers.unit.days",
    "active": "answers.unit.days",
    "sessions": "answers.unit.sessions",
    "session_time": "answers.unit.sessions",
    "session_distance": "answers.unit.sessions",
    "session_hr": "answers.unit.sessions",
}

# The measures that make sense for each metric, judge first when it exists.
# wake, session_distance and session_hr have no judge; sessions has no average
# and no highest or lowest; clock times and heart rates have no total.
_SUPPORTED = {
    "sleep": ("judge", "average", "total", "highest", "lowest", "compare_with_before", "list"),
    "bedtime": ("judge", "average", "highest", "lowest", "compare_with_before", "list"),
    "wake": ("average", "highest", "lowest", "compare_with_before", "list"),
    "interruptions": ("judge", "average", "highest", "lowest", "compare_with_before", "list"),
    "night_hr": ("judge", "average", "highest", "lowest", "compare_with_before", "list"),
    "night_hrv": ("judge", "average", "highest", "lowest", "compare_with_before", "list"),
    "steps": ("judge", "average", "total", "highest", "lowest", "compare_with_before", "list"),
    "active": ("judge", "average", "total", "highest", "lowest", "compare_with_before", "list"),
    "sessions": ("judge", "total", "compare_with_before", "list"),
    "session_time": ("judge", "average", "total", "highest", "lowest", "compare_with_before", "list"),
    "session_distance": ("average", "total", "highest", "lowest", "compare_with_before", "list"),
    "session_hr": ("average", "highest", "lowest", "compare_with_before", "list"),
}

# The topics of trends.advice() that judge a metric. The topic sleep is the
# note that says when nights are missing, so that a judgement never stays silent.
_JUDGE_TOPICS = {
    "sleep": ("duration", "sleep"),
    "bedtime": ("regularity", "sleep"),
    "interruptions": ("efficiency", "sleep"),
    "night_hr": ("recovery",),
    "night_hrv": ("recovery",),
    "steps": ("steps",),
    "active": ("activity",),
    "sessions": ("activity",),
    "session_time": ("activity",),
}

_SESSION_METRICS = ("sessions", "session_time", "session_distance", "session_hr")
_CLOCK_METRICS = ("bedtime", "wake")
_DAY_SPAN = {"last_day": 1, "last_7_days": 7, "last_28_days": 28}
# A comparison needs a previous period of the same length; these have none and
# are compared as the last 28 days instead, and the answer says so.
_NO_PREVIOUS = ("everything", "this_year", "last_day")
# A change smaller than this is about the same. These limits are our choice,
# not published ones; night_hrv is compared in percent of the previous average.
_SAME = {
    "sleep": 15,
    "bedtime": 15,
    "wake": 15,
    "interruptions": 5,
    "night_hr": 2,
    "steps": 500,
    "active": 5,
    "session_hr": 2,
}
_SAME_PERCENT = 5
_MIN_COMPARE = 3  # values needed on each side of a comparison of averages
_LIST_MAX = 31  # days or sessions shown by the list measure
_TIES_MAX = 3  # dates shown when several days or sessions tie
_MONTH = re.compile(r"(\d{4})-(\d{2})")


def supported(metric: str) -> tuple:
    """The measures that make sense for a metric, judge first when it exists."""
    if metric not in METRICS:
        raise ValueError(t("error.request"))
    return _SUPPORTED[metric]


# Two words for the extreme of a clock time or of a night; the other metrics
# use the plain highest and lowest words at their call site.
_EXTREME_WORDS = {
    "sleep": ("answers.word.longest", "answers.word.shortest"),
    "bedtime": ("answers.word.latest", "answers.word.earliest"),
    "wake": ("answers.word.latest", "answers.word.earliest"),
}


def periods(days: list, sessions: list, today: date) -> list:
    """The period ids to offer: the fixed ones, then the months that hold data, newest first.

    A month after today's is not offered: a watch with a wrong clock must not
    create choices. days and sessions already respect the start date.
    """
    held = {d.date[:7] for d in days} | {s.start.date().isoformat()[:7] for s in sessions}
    current = today.isoformat()[:7]
    return list(PERIODS) + sorted((m for m in held if m <= current), reverse=True)


def labels() -> dict:
    """The menu texts of the three choices, in the current language."""
    return {
        "metrics": {m: t(_METRIC_KEYS[m]) for m in METRICS},
        "measures": {m: t(_MEASURE_KEYS[m]) for m in MEASURES},
        "periods": {p: t(_PERIOD_KEYS[p]) for p in PERIODS},
    }


def _month_bounds(period: str) -> tuple[date, date]:
    """The first and last day of a month id; ValueError when the id is not a real month."""
    match = _MONTH.fullmatch(period)
    if not match:
        raise ValueError(t("error.request"))
    try:
        first = date(int(match[1]), int(match[2]), 1)
    except ValueError:
        raise ValueError(t("error.request")) from None
    try:
        last = (first + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    except OverflowError:
        raise ValueError(t("error.date_range")) from None
    return first, last


def period_label(period: str) -> str:
    """The text of a period id: a fixed label, or a month name with its year."""
    if period in PERIODS:
        return t(_PERIOD_KEYS[period])
    first, _ = _month_bounds(period)
    return t("answers.period.month", month=t(_MONTH_KEYS[first.month - 1]), year=first.year)


def _clock(minutes: float) -> str:
    """Minutes from midnight as a clock time, on either side of midnight."""
    whole = round(minutes) % 1440
    return f"{whole // 60:02d}:{whole % 60:02d}"


def _km(meters: float) -> str:
    return f"{meters / 1000:.2f}".replace(".", t("answers.decimal")) + " km"


def _wake_minutes(day) -> int:
    """A wake time as minutes after midnight; it is after midnight, but can be 12:30."""
    hours, minutes = map(int, day.sleep_end.split(":"))
    return hours * 60 + minutes


def _date(day: date) -> str:
    if day.day == 1:
        return t("answers.date.first", month=t(_MONTH_KEYS[day.month - 1]), year=day.year)
    return t("answers.date", day=day.day, month=t(_MONTH_KEYS[day.month - 1]), year=day.year)


def _item(level: str, text: str, source: str | None = None) -> dict:
    return {"level": level, "text": text, "source": source}


@dataclass
class _Entry:
    """One counted value: a day for the daily metrics, a session for the session metrics."""

    day: date
    value: float
    sport: str = ""
    duration: float = 0.0  # seconds, for the duration-weighted heart rate of the sessions


def _day_entry(metric: str, day) -> _Entry | None:
    """The counted value of a day for a daily metric; None when the day does not count.

    Steps and active minutes count only on days worn at least 10 waking hours,
    the rule of trends.worn; the other metrics count when they were measured.
    """
    when = date.fromisoformat(day.date)
    if metric == "sleep" and day.sleep_minutes is not None:
        return _Entry(when, day.sleep_minutes)
    if metric == "bedtime" and day.sleep_start is not None:
        return _Entry(when, trends.bedtime(day))
    if metric == "wake" and day.sleep_end is not None:
        return _Entry(when, _wake_minutes(day))
    if metric == "interruptions" and day.awake_minutes is not None:
        return _Entry(when, day.awake_minutes)
    if metric == "night_hr" and day.night_hr is not None:
        return _Entry(when, day.night_hr)
    if metric == "night_hrv" and day.night_hrv is not None:
        return _Entry(when, day.night_hrv)
    if metric == "steps" and day.steps is not None and trends.worn(day):
        return _Entry(when, day.steps)
    if metric == "active" and day.moderate_minutes is not None and trends.worn(day):
        return _Entry(when, trends.active(day))
    return None


def _raw_day_entry(metric: str, day) -> _Entry | None:
    """The value of a day without the worn rule, for records and for counting left-out days."""
    when = date.fromisoformat(day.date)
    if metric == "steps" and day.steps is not None:
        return _Entry(when, day.steps)
    if metric == "active" and day.moderate_minutes is not None:
        return _Entry(when, trends.active(day))
    return None


def _session_entry(metric: str, session) -> _Entry | None:
    """The value of a session; the sport is named, the session name is never read."""
    when = session.start.date()
    if metric == "sessions":
        return _Entry(when, 1, session.sport, session.duration)
    if metric == "session_time" and session.duration > 0:
        return _Entry(when, session.duration, session.sport, session.duration)
    # A session without GPS or sensor has a distance of 0, which means unknown.
    if metric == "session_distance" and session.distance > 0:
        return _Entry(when, session.distance, session.sport, session.duration)
    if metric == "session_hr" and session.hr_avg is not None:
        return _Entry(when, session.hr_avg, session.sport, session.duration)
    return None


def _entries(metric: str, days: list, sessions: list, raw: bool = False) -> list[_Entry]:
    """Every counted value of the metric, oldest first."""
    if metric in _SESSION_METRICS:
        found = [e for e in (_session_entry(metric, s) for s in sessions) if e is not None]
    elif raw:
        found = [e for e in (_raw_day_entry(metric, d) for d in days) if e is not None]
    else:
        found = [e for e in (_day_entry(metric, d) for d in days) if e is not None]
    return sorted(found, key=lambda e: e.day)


def _format_value(metric: str, value: float) -> str:
    if metric == "sleep":
        return trends._hours(value)
    if metric in _CLOCK_METRICS:
        return _clock(value)
    if metric in ("interruptions", "active"):
        return f"{round(value)} min"
    if metric in ("night_hr", "session_hr"):
        return f"{round(value)} bpm"
    if metric == "night_hrv":
        return f"{round(value)} ms"
    if metric == "steps":
        whole = round(value)
        return f"{i18n.number(whole)} {t('answers.unit.steps', n=whole)}"
    if metric == "sessions":
        return i18n.number(round(value))
    if metric == "session_time":
        return trends._hours(value / 60)
    return _km(value)  # session_distance


def _mean(metric: str, chosen: list[_Entry]) -> float:
    """The average of the values; the heart rate of the sessions is weighted by duration."""
    if metric == "session_hr":
        span = sum(e.duration for e in chosen)
        if span > 0:
            return sum(e.value * e.duration for e in chosen) / span
    return fmean(e.value for e in chosen)


def _coverage(metric: str, first: date, last: date, count: int) -> str:
    """The dates an answer covers and how many nights, days or sessions were used."""
    unit = t(_UNIT_KEYS[metric], n=count)
    if first == last:
        return t("answers.coverage.day", date=_date(first), count=count, unit=unit)
    return t("answers.coverage.range", first=_date(first), last=_date(last), count=count, unit=unit)


def _worn_note(metric: str, left: int) -> list[dict]:
    """The note about the days left out by the worn rule, when there are some."""
    if metric not in ("steps", "active") or left <= 0:
        return []
    return [_item("info", t("answers.left_out.worn", n=left))]


def _bounds(period: str, entries: list[_Entry], today: date) -> tuple[date | None, date | None]:
    """The dates a period covers; a None bound is unbounded, and no data gives (None, None).

    The relative periods end on the last day with data for the metric, not on
    today, because people wear the watch in periods.
    """
    if period in _DAY_SPAN:
        if not entries:
            return None, None
        high = entries[-1].day
        try:
            return high - timedelta(days=_DAY_SPAN[period] - 1), high
        except OverflowError:
            raise ValueError(t("error.date_range")) from None
    if period == "this_year":
        return date(today.year, 1, 1), today
    if period == "everything":
        return None, None
    first, last = _month_bounds(period)
    return first, max(first, min(last, today))  # a month in progress ends today


def _inside(entries: list[_Entry], period: str, low: date | None, high: date | None) -> list[_Entry]:
    if period == "everything":
        return list(entries)
    if low is None or high is None:
        return []
    return [e for e in entries if low <= e.day <= high]


def _average(metric: str, chosen: list[_Entry], coverage: str, left_worn: int) -> list[dict]:
    text = t(
        "answers.average",
        metric=t(_METRIC_KEYS[metric]),
        value=_format_value(metric, _mean(metric, chosen)),
        coverage=coverage,
    )
    items = [_item("info", text)]
    if len(chosen) < _MIN_COMPARE:
        items.append(_item("info", t("answers.average.weak")))
    return items + _worn_note(metric, left_worn)


def _total(metric: str, chosen: list[_Entry], coverage: str, left_worn: int) -> list[dict]:
    text = t(
        "answers.total",
        metric=t(_METRIC_KEYS[metric]),
        value=_format_value(metric, sum(e.value for e in chosen)),
        coverage=coverage,
    )
    return [_item("info", text)] + _worn_note(metric, left_worn)


def _extreme(metric: str, measure: str, chosen: list[_Entry], coverage: str, left_worn: int) -> list[dict]:
    values = [e.value for e in chosen]
    best = max(values) if measure == "highest" else min(values)
    ties = sorted((e for e in chosen if e.value == best), key=lambda e: e.day, reverse=True)[:_TIES_MAX]
    if metric in _EXTREME_WORDS:
        word = t(_EXTREME_WORDS[metric][0 if measure == "highest" else 1])
    else:
        word = t("answers.word.highest" if measure == "highest" else "answers.word.lowest")
    dates = ", ".join(_date(e.day) + (f" ({e.sport})" if e.sport else "") for e in ties)
    text = t(
        "answers.extreme",
        metric=t(_METRIC_KEYS[metric]),
        value=_format_value(metric, best),
        word=word,
        dates=dates,
        coverage=coverage,
    )
    return [_item("info", text)] + _worn_note(metric, left_worn)


def _signed(value: float, unit: str = "") -> str:
    if unit == " min" and abs(value) >= 60:
        return ("+" if value > 0 else "-") + trends._hours(abs(value))
    return f"{'+' if value > 0 else ''}{round(value)}{unit}"


def _difference(metric: str, now: float, before: float) -> str:
    """The text of the difference slot: a signed change, or about the same.

    The means are rounded as they are displayed, and the difference is computed
    from those rounded values, so that the numbers a reader sees agree. A change
    is never called good or bad.
    """
    now, before = round(now), round(before)
    if metric in _CLOCK_METRICS:
        gap = now - before
        if abs(gap) < _SAME[metric]:
            return t("answers.compare.same")
        direction = t("answers.word.later" if gap > 0 else "answers.word.earlier")
        return t("answers.compare.clock_diff", n=abs(gap), direction=direction)
    if metric == "night_hrv":
        if before == 0:
            return _signed(now - before, " ms")
        percent = 100 * (now - before) / before
        if abs(percent) < _SAME_PERCENT:
            return t("answers.compare.same")
        return f"{'+' if percent > 0 else ''}{round(percent)} %"
    gap = now - before
    if abs(gap) < _SAME[metric]:
        return t("answers.compare.same")
    if metric == "steps":
        return ("+" if gap > 0 else "") + i18n.number(gap)
    unit = " bpm" if metric in ("night_hr", "session_hr") else " min"
    return _signed(gap, unit)


def _previous_bounds(period: str, low: date, high: date) -> tuple[date, date]:
    """The period of the same length just before; a month against the previous calendar month.

    A month in progress is compared with the same first days of the previous one, as in report.py.
    """
    try:
        if _MONTH.fullmatch(period):
            last = low - timedelta(days=1)
            if high != _month_bounds(period)[1]:
                last = last.replace(day=min(high.day, last.day))
            return last.replace(day=1), last
        span = (high - low).days + 1
        last = low - timedelta(days=1)
        return last - timedelta(days=span - 1), last
    except OverflowError:
        raise ValueError(t("error.date_range")) from None


def _compare(
    metric: str, entries: list[_Entry], raw: list[_Entry], period: str, low: date, high: date, substituted: bool
) -> list[dict]:
    """The period against the one just before it, of the same length."""
    prev_low, prev_high = _previous_bounds(period, low, high)
    now = [e for e in entries if low <= e.day <= high]
    before = [e for e in entries if prev_low <= e.day <= prev_high]
    items = []
    if substituted:
        items.append(_item("info", t("answers.compare.substituted")))
    label = t(_METRIC_KEYS[metric])
    now_coverage = _coverage(metric, low, high, len(now))
    before_coverage = _coverage(metric, prev_low, prev_high, len(before))
    if metric in ("sessions", "session_time", "session_distance"):
        # Totals are exact counts: the difference is always shown, and a side
        # without sessions counts as 0 rather than as missing.
        now_value = sum(e.value for e in now)
        before_value = sum(e.value for e in before)
        if metric == "session_distance":
            gap = round(now_value / 1000, 2) - round(before_value / 1000, 2)
            difference = f"{'+' if gap > 0 else ''}{gap:.2f}".replace(".", t("answers.decimal")) + " km"
        elif metric == "session_time":
            difference = _signed(round(now_value / 60) - round(before_value / 60), " min")
        else:
            difference = _signed(now_value - before_value)
        text = t(
            "answers.compare",
            metric=label,
            value=_format_value(metric, now_value),
            coverage=now_coverage,
            before=_format_value(metric, before_value),
            bcoverage=before_coverage,
            difference=difference,
        )
        items.append(_item("info", text))
        return items
    if len(now) < _MIN_COMPARE or len(before) < _MIN_COMPARE:
        items.append(_item("info", t("answers.compare.few", count=len(now), before=len(before), wanted=_MIN_COMPARE)))
        return items
    text = t(
        "answers.compare",
        metric=label,
        value=_format_value(metric, _mean(metric, now)),
        coverage=now_coverage,
        before=_format_value(metric, _mean(metric, before)),
        bcoverage=before_coverage,
        difference=_difference(metric, _mean(metric, now), _mean(metric, before)),
    )
    items.append(_item("info", text))
    left = sum(1 for e in raw if low <= e.day <= high) - len(now)
    left += sum(1 for e in raw if prev_low <= e.day <= prev_high) - len(before)
    return items + _worn_note(metric, left)


def _list(metric: str, chosen: list[_Entry], left_worn: int) -> list[dict]:
    """One item per day or session, newest first, at most _LIST_MAX."""
    ordered = sorted(chosen, key=lambda e: e.day, reverse=True)
    items = []
    for e in ordered[:_LIST_MAX]:
        if metric in _SESSION_METRICS:
            value = trends._hours(e.duration / 60) if metric == "sessions" else _format_value(metric, e.value)
            items.append(_item("info", t("answers.list.session", date=_date(e.day), sport=e.sport, value=value)))
        else:
            text = t("answers.list.day", date=_date(e.day), value=_format_value(metric, e.value))
            items.append(_item("info", text))
    left = len(ordered) - _LIST_MAX
    if left > 0:
        key = "answers.list.left_out.sessions" if metric in _SESSION_METRICS else "answers.list.left_out.days"
        items.append(_item("info", t(key, n=left)))
    return items + _worn_note(metric, left_worn)


def _no_data(metric: str, entries: list[_Entry]) -> list[dict]:
    """One item that says there is no data, plus the months that do have data."""
    items = [_item("info", t("answers.no_data", metric=t(_METRIC_KEYS[metric])))]
    months = sorted({e.day.isoformat()[:7] for e in entries}, reverse=True)
    if months:
        items.append(_item("info", t("answers.no_data.months", months=", ".join(period_label(m) for m in months))))
    return items


def _judge_missing(metric: str, days: list) -> str:
    """What is missing when no advice and no unusual value can be shown."""
    nights = [d for d in days if d.sleep_minutes is not None]
    if metric in ("sleep", "bedtime"):
        if not nights:
            return t("answers.judge.missing.nights")
        if metric == "bedtime":
            # Regularity needs at least 5 nights of the last 28 days with data.
            return t("answers.judge.missing.regularity")
        return t("answers.judge.missing.recent")
    if metric == "interruptions":
        if not nights:
            return t("answers.judge.missing.nights")
        end = date.fromisoformat(nights[-1].date)
        recent = [d for d in nights if 0 <= (end - date.fromisoformat(d.date)).days < trends.RECENT]
        if any(d.deep_minutes is None for d in recent):
            return t("answers.judge.missing.stages")
        return t("answers.judge.missing.recent")
    if metric in ("night_hr", "night_hrv"):
        if not any(d.night_hr and d.night_hrv for d in days):
            return t("answers.judge.missing.night_hr")
        return t("answers.judge.missing.recent")
    # steps, active, sessions, session_time: the activity advice needs worn days.
    if metric == "steps":
        counted = [d for d in days if d.steps is not None and trends.worn(d)]
    else:
        counted = [d for d in days if d.moderate_minutes is not None and trends.worn(d)]
    if not counted:
        return t("answers.judge.missing.worn")
    return t("answers.judge.missing.recent")


def _judge(
    root: Path, metric: str, days: list, entries: list[_Entry], period: str, chosen: list[_Entry], coverage: str
) -> list[dict]:
    """The judgement, always on the most recent data, then the average of the asked period."""
    items = []
    recent = period == "last_7_days"
    if not recent:
        items.append(_item("info", t("answers.judge.recent_only")))
    found = [_item(a.level, a.text, a.source) for a in trends.advice(root, days) if a.topic in _JUDGE_TOPICS[metric]]
    if metric in trends.UNUSUAL_METRICS:
        found += [
            _item("info", entry["text"]) for entry in trends.unusual_view(days)["items"] if entry["metric"] == metric
        ]
    missing = not found
    if missing:
        found = [_item("info", _judge_missing(metric, days))]
    items += found
    if metric in ("night_hr", "night_hrv"):
        items.append(_item("info", t("answers.judge.own_past", metric=t(_METRIC_KEYS[metric]))))
    # Without a judgement, what is known is still worth saying, unless it is too rough to be judged.
    if not recent or (missing and chosen and metric != "interruptions"):
        if not chosen:
            items += _no_data(metric, entries)
        elif "average" in supported(metric):
            items += _average(metric, chosen, coverage, 0)
        else:  # a number of sessions has a total, not an average
            items += _total(metric, chosen, coverage, 0)
    return items


def calculate(root: Path, metric: str, measure: str, period: str, today: date | None = None) -> dict:
    """The answer to one (metric, measure, period) choice, computed from the copied files.

    An unknown metric, measure or period raises ValueError. A measure the metric
    does not support is replaced by the first supported one, and a comparison
    asked for a period without a previous one uses the last 28 days; the answer
    names what was really used. first and last are the dates the answer covers
    (the period, or the data itself for everything), None when there is no data;
    count is the number of nights, days or sessions used. items is never empty,
    and no sentence holds a session name, a place, a serial number or a device name.
    """
    today = today or date.today()
    if metric not in METRICS or measure not in MEASURES:
        raise ValueError(t("error.request"))
    if period not in PERIODS:
        _month_bounds(period)  # raises ValueError when the id is not a real month
    if measure not in supported(metric):
        measure = supported(metric)[0]

    days = data.days(root)
    sessions = data.sessions(root, i18n.language())
    entries = _entries(metric, days, sessions)
    raw = _entries(metric, days, sessions, raw=True) if metric in ("steps", "active") else entries

    substituted = measure == "compare_with_before" and period in _NO_PREVIOUS
    if substituted:
        period = "last_28_days"

    # A steps record counts even on a day little worn, as trends.day_bests does.
    if metric == "steps" and measure == "highest":
        entries = raw
    low, high = _bounds(period, entries, today)
    chosen = _inside(entries, period, low, high)
    # A relative period ends on the last day that counts: the days left out after it are said too.
    raw_high = raw[-1].day if period in _DAY_SPAN and raw else high
    left_worn = len(_inside(raw, period, low, raw_high)) - len(chosen)

    if chosen:
        first = low if low is not None else chosen[0].day
        last = high if high is not None else chosen[-1].day
        coverage = _coverage(metric, first, last, len(chosen))
    else:
        first = last = None
        coverage = ""

    if measure == "judge":
        items = _judge(root, metric, days, entries, period, chosen, coverage)
    elif not chosen:
        items = _no_data(metric, entries)
    elif measure == "average":
        items = _average(metric, chosen, coverage, left_worn)
    elif measure == "total":
        items = _total(metric, chosen, coverage, left_worn)
    elif measure in ("highest", "lowest"):
        items = _extreme(metric, measure, chosen, coverage, left_worn)
    elif measure == "compare_with_before":
        items = _compare(metric, entries, raw, period, low, high, substituted)
    else:  # list
        items = _list(metric, chosen, left_worn)

    # A last value more than 7 days old is worth saying, except on a calendar
    # month, whose own dates say it.
    if period in PERIODS and entries and (today - entries[-1].day).days > trends.STALE:
        items.insert(0, _item("info", t("answers.stale", n=(today - entries[-1].day).days)))

    understood = t(
        "answers.understood",
        metric=t(_METRIC_KEYS[metric]),
        measure=t(_MEASURE_KEYS[measure]),
        period=period_label(period),
    )
    return {
        "metric": metric,
        "measure": measure,
        "period": period,
        "understood": understood,
        "first": first.isoformat() if first else None,
        "last": last.isoformat() if last else None,
        "count": len(chosen),
        "items": items,
    }
