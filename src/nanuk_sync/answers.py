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
from datetime import date, datetime, timedelta
from pathlib import Path
from statistics import fmean

from . import data, i18n, trends, weight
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
    "deep",
    "rem",
    "breathing",
    "distance",
    "calories",
    "weight",
    "overview",
)
MEASURES = (
    "judge",
    "average",
    "total",
    "highest",
    "lowest",
    "compare_with_before",
    "list",
    "by_weekday",
    "after_sport",
)
PERIODS = (
    "last_day",
    "yesterday",
    "last_7_days",
    "previous_7_days",
    "last_28_days",
    "last_90_days",
    "this_year",
    "everything",
)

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
    "deep": "answers.metric.deep",
    "rem": "answers.metric.rem",
    "breathing": "answers.metric.breathing",
    "distance": "answers.metric.distance",
    "calories": "answers.metric.calories",
    "weight": "answers.metric.weight",
    "overview": "answers.metric.overview",
}
_MEASURE_KEYS = {
    "judge": "answers.measure.judge",
    "average": "answers.measure.average",
    "total": "answers.measure.total",
    "highest": "answers.measure.highest",
    "lowest": "answers.measure.lowest",
    "compare_with_before": "answers.measure.compare_with_before",
    "list": "answers.measure.list",
    "by_weekday": "answers.measure.by_weekday",
    "after_sport": "answers.measure.after_sport",
}
_PERIOD_KEYS = {
    "last_day": "answers.period.last_day",
    "yesterday": "answers.period.yesterday",
    "last_7_days": "answers.period.last_7_days",
    "previous_7_days": "answers.period.previous_7_days",
    "last_28_days": "answers.period.last_28_days",
    "last_90_days": "answers.period.last_90_days",
    "this_year": "answers.period.this_year",
    "everything": "answers.period.everything",
}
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
    "deep": "answers.unit.nights",
    "rem": "answers.unit.nights",
    "breathing": "answers.unit.nights",
    "distance": "answers.unit.days",
    "calories": "answers.unit.days",
    "weight": "answers.unit.weigh_ins",
    "overview": "answers.unit.days",
}

# The measures that make sense for each metric, judge first when it exists.
# wake, session_distance and session_hr have no judge; sessions has no average
# and no highest or lowest; clock times and heart rates have no total.
_SUPPORTED = {
    "sleep": (
        "judge",
        "average",
        "total",
        "highest",
        "lowest",
        "compare_with_before",
        "list",
        "by_weekday",
        "after_sport",
    ),
    "bedtime": (
        "judge",
        "average",
        "highest",
        "lowest",
        "compare_with_before",
        "list",
        "by_weekday",
        "after_sport",
    ),
    "wake": ("average", "highest", "lowest", "compare_with_before", "list", "by_weekday"),
    "interruptions": (
        "judge",
        "average",
        "highest",
        "lowest",
        "compare_with_before",
        "list",
        "by_weekday",
        "after_sport",
    ),
    "night_hr": (
        "judge",
        "average",
        "highest",
        "lowest",
        "compare_with_before",
        "list",
        "by_weekday",
        "after_sport",
    ),
    "night_hrv": (
        "judge",
        "average",
        "highest",
        "lowest",
        "compare_with_before",
        "list",
        "by_weekday",
        "after_sport",
    ),
    "steps": (
        "judge",
        "average",
        "total",
        "highest",
        "lowest",
        "compare_with_before",
        "list",
        "by_weekday",
    ),
    "active": (
        "judge",
        "average",
        "total",
        "highest",
        "lowest",
        "compare_with_before",
        "list",
        "by_weekday",
    ),
    "sessions": ("judge", "total", "compare_with_before", "list", "by_weekday"),
    "session_time": ("judge", "average", "total", "highest", "lowest", "compare_with_before", "list"),
    "session_distance": ("average", "total", "highest", "lowest", "compare_with_before", "list"),
    "session_hr": ("average", "highest", "lowest", "compare_with_before", "list"),
    "deep": ("average", "highest", "lowest", "compare_with_before", "list", "by_weekday", "after_sport"),
    "rem": ("average", "highest", "lowest", "compare_with_before", "list", "by_weekday", "after_sport"),
    "breathing": ("average", "highest", "lowest", "compare_with_before", "list", "by_weekday", "after_sport"),
    "distance": ("average", "total", "highest", "lowest", "compare_with_before", "list", "by_weekday"),
    "calories": ("average", "total", "highest", "lowest", "compare_with_before", "list", "by_weekday"),
    "weight": ("average", "highest", "lowest", "compare_with_before", "list"),
    "overview": ("judge",),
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
_NIGHT_METRICS = ("sleep", "bedtime", "wake", "interruptions", "night_hr", "night_hrv", "deep", "rem", "breathing")
_WORN_METRICS = ("steps", "active", "distance", "calories")
_DAY_JUDGE_METRICS = ("sleep", "bedtime", "interruptions", "night_hr", "night_hrv", "steps", "active")
_OVERVIEW_METRICS = ("sleep", "night_hr", "night_hrv", "steps", "active")
_WEEKDAY_KEYS = (
    "answers.weekday.1",
    "answers.weekday.2",
    "answers.weekday.3",
    "answers.weekday.4",
    "answers.weekday.5",
    "answers.weekday.6",
    "answers.weekday.7",
)
_DAY_SPAN = {"last_day": 1, "last_7_days": 7, "last_28_days": 28, "last_90_days": 90}
# A comparison needs a previous period of the same length; these have none and
# are compared as the last 28 days instead, and the answer says so.
_NO_PREVIOUS = ("everything", "this_year", "last_day", "yesterday")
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
    "deep": 10,
    "rem": 10,
    "breathing": 0.5,
    "distance": 0.3,
    "calories": 50,
    "weight": 0.5,
}
_SAME_PERCENT = 5
_MIN_COMPARE = 3  # values needed on each side of a comparison of averages
_MIN_AFTER_SPORT = 5
_MIN_WEEKDAY = 2
_LIST_MAX = 31  # days or sessions shown by the list measure
_TIES_MAX = 3  # dates shown when several days or sessions tie
_MONTH = re.compile(r"(\d{4})-(\d{2})")


def supported(metric: str) -> tuple:
    """The measures that make sense for a metric, judge first when it exists."""
    if metric not in METRICS:
        raise ValueError(t("error.request"))
    return _SUPPORTED[metric]


def sports(sessions: list) -> list[str]:
    """The sports with sessions, most frequent first, then in name order."""
    counts = {name: sum(s.sport == name for s in sessions) for name in {s.sport for s in sessions}}
    return sorted(counts, key=lambda name: (-counts[name], name))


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
    return t("answers.period.month", month=t(i18n.MONTH_KEYS[first.month - 1]), year=first.year)


def _clock(minutes: float) -> str:
    """Minutes from midnight as a clock time, on either side of midnight."""
    whole = round(minutes) % 1440
    return f"{whole // 60:02d}:{whole % 60:02d}"


def _km(meters: float) -> str:
    return f"{meters / 1000:.2f}".replace(".", t("answers.decimal")) + " km"


def _decimal(value: float, digits: int) -> str:
    return f"{value:.{digits}f}".replace(".", t("answers.decimal"))


def _kg(value: float) -> str:
    return _decimal(value, 1) + " " + t("answers.unit.kg")


def _wake_minutes(day) -> int:
    """A wake time as minutes after midnight; it is after midnight, but can be 12:30."""
    hours, minutes = map(int, day.sleep_end.split(":"))
    return hours * 60 + minutes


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

    Steps, active minutes, distance and calories count only on days worn at
    least 10 waking hours, the rule of trends.worn; the others count when measured.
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
    if metric == "deep" and day.deep_minutes is not None:
        return _Entry(when, day.deep_minutes)
    if metric == "rem" and day.rem_minutes is not None:
        return _Entry(when, day.rem_minutes)
    if metric == "breathing" and day.night_breathing is not None:
        return _Entry(when, day.night_breathing)
    if metric == "steps" and day.steps is not None and trends.worn(day):
        return _Entry(when, day.steps)
    if metric == "active" and day.moderate_minutes is not None and trends.worn(day):
        return _Entry(when, trends.active(day))
    if metric == "distance" and day.distance is not None and trends.worn(day):
        return _Entry(when, day.distance)
    if metric == "calories" and day.calories is not None and trends.worn(day):
        return _Entry(when, day.calories)
    return None


def _raw_day_entry(metric: str, day) -> _Entry | None:
    """The value of a day without the worn rule, for records and for counting left-out days."""
    when = date.fromisoformat(day.date)
    if metric == "steps" and day.steps is not None:
        return _Entry(when, day.steps)
    if metric == "active" and day.moderate_minutes is not None:
        return _Entry(when, trends.active(day))
    if metric == "distance" and day.distance is not None:
        return _Entry(when, day.distance)
    if metric == "calories" and day.calories is not None:
        return _Entry(when, day.calories)
    return None


def _weight_entries(root: Path) -> list[_Entry]:
    """The last weigh-in of each day, oldest day first."""
    last = {}
    for found in weight.read(root):
        when = datetime.fromisoformat(found["time"]).date()
        last[when] = _Entry(when, found["kg"])
    return sorted(last.values(), key=lambda e: e.day)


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
    if metric in ("sleep", "deep", "rem"):
        return trends._hours(value)
    if metric in _CLOCK_METRICS:
        return _clock(value)
    if metric in ("interruptions", "active"):
        return f"{round(value)} min"
    if metric in ("night_hr", "session_hr"):
        return f"{round(value)} bpm"
    if metric == "night_hrv":
        return f"{round(value)} ms"
    if metric == "breathing":
        return _decimal(value, 1) + " " + t("answers.unit.breathing")
    if metric == "steps":
        whole = round(value)
        return f"{i18n.number(whole)} {t('answers.unit.steps', n=whole)}"
    if metric == "sessions":
        return i18n.number(round(value))
    if metric == "session_time":
        return trends._hours(value / 60)
    if metric in ("distance", "session_distance"):
        return _km(value)
    if metric == "calories":
        return i18n.number(round(value)) + " " + t("answers.unit.kcal")
    if metric == "weight":
        return _kg(value)
    return _km(value)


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
        return t("answers.coverage.day", date=i18n.day_text(first), count=count, unit=unit)
    return t("answers.coverage.range", first=i18n.day_text(first), last=i18n.day_text(last), count=count, unit=unit)


def _worn_note(metric: str, left: int) -> list[dict]:
    """The note about the days left out by the worn rule, when there are some."""
    if metric not in _WORN_METRICS or left <= 0:
        return []
    return [_item("info", t("answers.left_out.worn", n=left))]


def _bounds(period: str, entries: list[_Entry], today: date) -> tuple[date | None, date | None]:
    """The dates a period covers; a None bound is unbounded, and no data gives (None, None).

    The relative periods end on the last day with data for the metric, not on
    today, because people wear the watch in periods.
    """
    if period == "yesterday":
        try:
            high = today - timedelta(days=1)
        except OverflowError:
            raise ValueError(t("error.date_range")) from None
        return high, high
    if period in _DAY_SPAN:
        if not entries:
            return None, None
        high = entries[-1].day
        try:
            return high - timedelta(days=_DAY_SPAN[period] - 1), high
        except OverflowError:
            raise ValueError(t("error.date_range")) from None
    if period == "previous_7_days":
        if not entries:
            return None, None
        try:
            high = entries[-1].day - timedelta(days=7)
            return high - timedelta(days=6), high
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


def _short_period(period: str, today: date) -> bool:
    """Whether a weekday or after-sport answer must use everything instead."""
    if period in ("last_day", "yesterday", "last_7_days", "previous_7_days"):
        return True
    if period == "this_year":
        return today.timetuple().tm_yday < 28
    if _MONTH.fullmatch(period):
        first, last = _month_bounds(period)
        high = max(first, min(last, today))
        return (high - first).days < 27
    return False


def _average(metric: str, chosen: list[_Entry], coverage: str, left_worn: int, single: bool = False) -> list[dict]:
    value = _mean(metric, chosen)
    if single:
        text = t(
            "answers.single", metric=t(_METRIC_KEYS[metric]), value=_format_value(metric, value), coverage=coverage
        )
        return [_item("info", text)] + _worn_note(metric, left_worn)
    text = t(
        "answers.average",
        metric=t(_METRIC_KEYS[metric]),
        value=_format_value(metric, value),
        coverage=coverage,
    )
    items = [_item("info", text)]
    if len(chosen) < _MIN_COMPARE:
        items.append(_item("info", t("answers.average.weak")))
    return items + _worn_note(metric, left_worn)


def _total(metric: str, chosen: list[_Entry], coverage: str, left_worn: int, single: bool = False) -> list[dict]:
    value = sum(e.value for e in chosen)
    if single:
        text = t(
            "answers.single", metric=t(_METRIC_KEYS[metric]), value=_format_value(metric, value), coverage=coverage
        )
        return [_item("info", text)] + _worn_note(metric, left_worn)
    text = t(
        "answers.total",
        metric=t(_METRIC_KEYS[metric]),
        value=_format_value(metric, value),
        coverage=coverage,
    )
    items = [_item("info", text)]
    if metric not in _SESSION_METRICS and len(chosen) > 1:
        # "121 h of sleep" says little without what it makes for one night.
        items.append(_item("info", t("answers.total.each", value=_format_value(metric, _mean(metric, chosen)))))
    return items + _worn_note(metric, left_worn)


def _extreme(metric: str, measure: str, chosen: list[_Entry], coverage: str, left_worn: int) -> list[dict]:
    values = [e.value for e in chosen]
    best = max(values) if measure == "highest" else min(values)
    ties = sorted((e for e in chosen if e.value == best), key=lambda e: e.day, reverse=True)[:_TIES_MAX]
    if metric in _EXTREME_WORDS:
        word = t(_EXTREME_WORDS[metric][0 if measure == "highest" else 1])
    else:
        word = t("answers.word.highest" if measure == "highest" else "answers.word.lowest")
    dates = ", ".join(i18n.day_text(e.day) + (f" ({e.sport})" if e.sport else "") for e in ties)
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


def _magnitude(value: float, unit: str = "") -> str:
    if unit == " min" and abs(value) >= 60:
        return trends._hours(abs(value))
    return f"{round(abs(value))}{unit}"


def _worded_difference(gap: float, value: str) -> str:
    return t("answers.compare.less" if gap < 0 else "answers.compare.more", value=value)


def _difference(metric: str, now: float, before: float, words: bool = False) -> str:
    """The text of the difference slot: a signed change, or about the same.

    The means are rounded as they are displayed, and the difference is computed
    from those rounded values, so that the numbers a reader sees agree. A change
    is never called good or bad. `words` says less/more instead of a sign.
    """
    if metric in ("breathing", "weight"):
        now, before = round(now, 1), round(before, 1)
        gap = round(now - before, 1)
        if abs(gap) < _SAME[metric]:
            return t("answers.compare.same")
        unit = t("answers.unit.breathing" if metric == "breathing" else "answers.unit.kg")
        if words:
            return _worded_difference(gap, _decimal(abs(gap), 1) + " " + unit)
        return ("+" if gap > 0 else "") + _decimal(gap, 1) + " " + unit
    if metric == "distance":
        now, before = round(now / 1000, 2), round(before / 1000, 2)
        gap = round(now - before, 2)
        if abs(gap) < _SAME[metric]:
            return t("answers.compare.same")
        if words:
            return _worded_difference(gap, _decimal(abs(gap), 2) + " km")
        return ("+" if gap > 0 else "") + _decimal(gap, 2) + " km"
    now, before = round(now), round(before)
    if metric in _CLOCK_METRICS:
        gap = now - before
        if abs(gap) < _SAME[metric]:
            return t("answers.compare.same")
        direction = t("answers.word.later" if gap > 0 else "answers.word.earlier")
        return t("answers.compare.clock_diff", n=abs(gap), direction=direction)
    if metric == "night_hrv":
        if before == 0:
            gap = now - before
            if words and gap:
                return _worded_difference(gap, _magnitude(gap, " ms"))
            return _signed(gap, " ms")
        percent = 100 * (now - before) / before
        if abs(percent) < _SAME_PERCENT:
            return t("answers.compare.same")
        if words:
            return _worded_difference(percent, f"{round(abs(percent))} %")
        return f"{'+' if percent > 0 else ''}{round(percent)} %"
    gap = now - before
    if abs(gap) < _SAME[metric]:
        return t("answers.compare.same")
    if words:
        if metric == "steps":
            value = i18n.number(abs(gap))
        else:
            unit = " bpm" if metric in ("night_hr", "session_hr") else " min"
            if metric == "calories":
                unit = " " + t("answers.unit.kcal")
            value = _magnitude(gap, unit)
        return _worded_difference(gap, value)
    if metric == "steps":
        return ("+" if gap > 0 else "") + i18n.number(gap)
    if metric == "calories":
        return ("+" if gap > 0 else "") + i18n.number(gap) + " " + t("answers.unit.kcal")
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
    wanted = 1 if metric == "weight" else _MIN_COMPARE
    if len(now) < wanted or len(before) < wanted:
        items.append(_item("info", t("answers.compare.few", count=len(now), before=len(before), wanted=wanted)))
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
            items.append(
                _item("info", t("answers.list.session", date=i18n.day_text(e.day), sport=e.sport, value=value))
            )
        else:
            text = t("answers.list.day", date=i18n.day_text(e.day), value=_format_value(metric, e.value))
            items.append(_item("info", text))
    left = len(ordered) - _LIST_MAX
    if left > 0:
        if metric == "weight":
            key = "answers.list.left_out.weight"
        else:
            key = "answers.list.left_out.sessions" if metric in _SESSION_METRICS else "answers.list.left_out.days"
        items.append(_item("info", t(key, n=left)))
    return items + _worn_note(metric, left_worn)


def _by_weekday(metric: str, chosen: list[_Entry], left_worn: int) -> list[dict]:
    """One average per weekday, Monday first; a night counts on the day it ends."""
    groups = {}
    for entry in chosen:
        groups.setdefault(entry.day.weekday(), []).append(entry)
    if metric == "sessions":
        order = [i for i in range(7) if groups.get(i)]
        if len(order) < 2:
            return [_item("info", t("answers.weekday.few"))]
        items = []
        for i in order:
            count = len(groups[i])
            items.append(
                _item(
                    "info",
                    t(
                        "answers.weekday.sessions",
                        weekday=t(_WEEKDAY_KEYS[i]),
                        count=i18n.number(count),
                        unit=t(_UNIT_KEYS[metric], n=count),
                    ),
                )
            )
        return items

    shown = {i: entries for i, entries in groups.items() if len(entries) >= _MIN_WEEKDAY}
    order = [i for i in range(7) if i in shown]
    items = []
    if metric in _NIGHT_METRICS:
        items.append(_item("info", t("answers.weekday.night")))
    if len(order) < 2:
        return items + [_item("info", t("answers.weekday.few"))] + _worn_note(metric, left_worn)
    if len(order) >= 5:
        highest = max(order, key=lambda i: _mean(metric, shown[i]))
        lowest = min(order, key=lambda i: _mean(metric, shown[i]))
        items.append(
            _item(
                "info",
                t(
                    "answers.weekday.extremes",
                    highest=t(_WEEKDAY_KEYS[highest]),
                    lowest=t(_WEEKDAY_KEYS[lowest]),
                ),
            )
        )
    weekend = [e for i in (5, 6) if i in shown for e in shown[i]]
    weekdays = [e for i in range(5) if i in shown for e in shown[i]]
    if weekend and weekdays:
        items.append(
            _item(
                "info",
                t(
                    "answers.weekday.weekend",
                    weekend=_format_value(metric, _mean(metric, weekend)),
                    weekdays=_format_value(metric, _mean(metric, weekdays)),
                    difference=_difference(metric, _mean(metric, weekend), _mean(metric, weekdays)),
                ),
            )
        )
    for i in order:
        entries = shown[i]
        count = len(entries)
        items.append(
            _item(
                "info",
                t(
                    "answers.weekday.item",
                    weekday=t(_WEEKDAY_KEYS[i]),
                    value=_format_value(metric, _mean(metric, entries)),
                    count=i18n.number(count),
                    unit=t(_UNIT_KEYS[metric], n=count),
                ),
            )
        )
    return items + _worn_note(metric, left_worn)


def _after_sport(metric: str, chosen: list[_Entry], sessions: list) -> list[dict]:
    """Nights ending after a session day, against the other nights."""
    sport_days = {s.start.date().toordinal() for s in sessions}
    after = [e for e in chosen if e.day.toordinal() - 1 in sport_days]
    other = [e for e in chosen if e.day.toordinal() - 1 not in sport_days]
    if len(after) < _MIN_AFTER_SPORT or len(other) < _MIN_AFTER_SPORT:
        return [
            _item(
                "info",
                t("answers.after_sport.few", count=len(after), before=len(other), wanted=_MIN_AFTER_SPORT),
            )
        ]
    after_coverage = f"{i18n.number(len(after))} {t(_UNIT_KEYS[metric], n=len(after))}"
    other_coverage = f"{i18n.number(len(other))} {t(_UNIT_KEYS[metric], n=len(other))}"
    text = t(
        "answers.after_sport.compare",
        metric=t(_METRIC_KEYS[metric]),
        value=_format_value(metric, _mean(metric, after)),
        after=after_coverage,
        before=_format_value(metric, _mean(metric, other)),
        other=other_coverage,
        difference=_difference(metric, _mean(metric, after), _mean(metric, other)),
    )
    return [_item("info", text), _item("info", t("answers.after_sport.caution"))]


def _no_data(metric: str, entries: list[_Entry]) -> list[dict]:
    """One item that says there is no data, plus the months that do have data."""
    items = [_item("info", t("answers.no_data", metric=t(_METRIC_KEYS[metric])))]
    months = sorted({e.day.isoformat()[:7] for e in entries}, reverse=True)
    if months:
        items.append(_item("info", t("answers.no_data.months", months=", ".join(period_label(m) for m in months))))
    if metric == "weight" and not entries:
        items.append(_item("info", t("answers.weight.scale")))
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


def _judge_day(metric: str, entries: list[_Entry], chosen: list[_Entry]) -> dict | None:
    """One day against the 28 calendar days before it, when seven are known."""
    if not chosen:
        return None
    current = chosen[0]
    before = [e for e in entries if 0 < (current.day - e.day).days <= 28]
    if len(before) < trends.MIN_USUAL:
        return None
    count = len(before)
    coverage = t("answers.judge.day_coverage", count=i18n.number(count), unit=t(_UNIT_KEYS[metric], n=count))
    text = t(
        "answers.judge.day",
        metric=t(_METRIC_KEYS[metric]),
        value=_format_value(metric, current.value),
        date=i18n.day_text(current.day),
        before=_format_value(metric, _mean(metric, before)),
        coverage=coverage,
        difference=_difference(metric, current.value, _mean(metric, before), words=True),
    )
    return _item("info", text)


def _judge(
    root: Path, metric: str, days: list, entries: list[_Entry], period: str, chosen: list[_Entry], coverage: str
) -> list[dict]:
    """The judgement, always on the most recent data, then the average of the asked period."""
    items = []
    one_day = period in ("last_day", "yesterday")
    comparison = _judge_day(metric, entries, chosen) if one_day and metric in _DAY_JUDGE_METRICS else None
    if comparison:
        items.append(comparison)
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
    # A day compared above has already said its value.
    if not comparison and (not recent or (missing and chosen and metric != "interruptions")):
        if not chosen:
            items += _no_data(metric, entries)
        elif "average" in supported(metric):
            items += _average(metric, chosen, coverage, 0, single=one_day and len(chosen) == 1)
        else:  # a number of sessions has a total, not an average
            items += _total(metric, chosen, coverage, 0)
    return items


def _understood(metric: str, measure: str, period: str, sport: str | None) -> str:
    key = "answers.understood.sport" if sport else "answers.understood"
    return t(
        key,
        metric=t(_METRIC_KEYS[metric]),
        measure=t(_MEASURE_KEYS[measure]),
        period=period_label(period),
        sport=sport,
    )


def _last_value(metric: str, entry: _Entry) -> dict:
    value, when = _format_value(metric, entry.value), i18n.day_text(entry.day)
    return _item("info", t("answers.overview.last", metric=t(_METRIC_KEYS[metric]), value=value, date=when))


def _overview(root: Path, days: list, sessions: list, weights: list[_Entry], today: date) -> dict:
    """Advice, then recent averages, sessions and the last weight."""
    stamps = [date.fromisoformat(d.date) for d in days]
    stamps += [s.start.date() for s in sessions]
    stamps += [e.day for e in weights]

    def result(items: list[dict], first: date | None, last: date | None, count: int) -> dict:
        return {
            "metric": "overview",
            "measure": "judge",
            "period": "last_7_days",
            "understood": _understood("overview", "judge", "last_7_days", None),
            "first": first.isoformat() if first else None,
            "last": last.isoformat() if last else None,
            "count": count,
            "items": items,
            "sport": None,
        }

    if not stamps:
        return result([_item("info", t("answers.no_data", metric=t(_METRIC_KEYS["overview"])))], None, None, 0)
    try:
        low = max(stamps) - timedelta(days=6)
    except OverflowError:
        raise ValueError(t("error.date_range")) from None
    high = max(stamps)
    items = [_item(a.level, a.text, a.source) for a in trends.advice(root, days)]
    averages = trends.averages(days)
    for metric in _OVERVIEW_METRICS:
        found = averages.get(metric)
        if not found or found["recent"] is None or found["usual"] is None:
            # Too little for an average: the last value is still worth saying when it is recent.
            known = _entries(metric, days, [])
            if known and (high - known[-1].day).days < trends.RECENT:
                items.append(_last_value(metric, known[-1]))
            continue
        text = t(
            "answers.overview.average",
            metric=t(_METRIC_KEYS[metric]),
            value=_format_value(metric, found["recent"]),
            before=_format_value(metric, found["usual"]),
            difference=_difference(metric, found["recent"], found["usual"]),
        )
        items.append(_item("info", text))
    recent_sessions = [s for s in sessions if low <= s.start.date() <= high]
    if recent_sessions:
        count = len(recent_sessions)
        items.append(
            _item(
                "info",
                t(
                    "answers.overview.sessions",
                    n=count,
                    count=i18n.number(count),
                    time=trends._hours(sum(s.duration for s in recent_sessions) / 60),
                ),
            )
        )
    if weights:
        items.append(_last_value("weight", weights[-1]))
    if not items:
        items = [_item("info", t("answers.no_data", metric=t(_METRIC_KEYS["overview"])))]
    # A weigh-in of this morning must not hide that the watch was last copied weeks ago.
    worn = max((date.fromisoformat(d.date) for d in days), default=None)
    if worn and (today - worn).days > trends.STALE:
        items.insert(0, _item("info", t("answers.stale", n=(today - worn).days)))
    count = len({day for day in stamps if low <= day <= high})
    return result(items, low, high, count)


def calculate(
    root: Path, metric: str, measure: str, period: str, today: date | None = None, sport: str | None = None
) -> dict:
    """The answer to one (metric, measure, period) choice, computed from the copied files.

    An unknown metric, measure, period or requested sport raises ValueError. A
    measure the metric does not support is replaced by the first supported one,
    and a comparison asked for a period without a previous one uses the last 28
    days; the answer names what was really used. A sport filters the session
    metrics, where judge then yields to the next measure, and chooses the days
    of after_sport. first and last are the
    dates the answer covers, None when there is no data; count is the number of
    values used, except for overview, which counts days with any data. items is
    never empty, and no sentence holds a session name, place, serial or device name.
    """
    today = today or date.today()
    if metric not in METRICS or measure not in MEASURES:
        raise ValueError(t("error.request"))
    if period not in PERIODS:
        _month_bounds(period)  # raises ValueError when the id is not a real month

    days = data.days(root)
    sessions = data.sessions(root, i18n.language())
    if measure not in supported(metric):
        measure = supported(metric)[0]
    used_sport = sport if metric in _SESSION_METRICS or measure == "after_sport" else None
    if used_sport is not None:
        if used_sport not in sports(sessions):
            raise ValueError(t("error.request"))
        sessions = [s for s in sessions if s.sport == used_sport]
    if used_sport and measure == "judge":
        measure = next(m for m in supported(metric) if m != "judge")

    weights = _weight_entries(root) if metric in ("weight", "overview") else []
    if metric == "overview":
        return _overview(root, days, sessions, weights, today)
    entries = weights if metric == "weight" else _entries(metric, days, sessions)
    raw = _entries(metric, days, sessions, raw=True) if metric in _WORN_METRICS else entries

    substituted = measure == "compare_with_before" and period in _NO_PREVIOUS
    if substituted:
        period = "last_28_days"
    short = measure in ("by_weekday", "after_sport") and _short_period(period, today)
    if short:
        period = "everything"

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

    single = low is not None and low == high and len(chosen) == 1 and metric != "sessions"
    if measure == "judge":
        items = _judge(root, metric, days, entries, period, chosen, coverage)
    elif not chosen:
        items = _no_data(metric, entries)
    elif measure == "average":
        items = _average(metric, chosen, coverage, left_worn, single)
    elif measure == "total":
        items = _total(metric, chosen, coverage, left_worn, single)
    elif measure in ("highest", "lowest"):
        items = _extreme(metric, measure, chosen, coverage, left_worn)
    elif measure == "compare_with_before":
        items = _compare(metric, entries, raw, period, low, high, substituted)
    elif measure == "by_weekday":
        items = _by_weekday(metric, chosen, left_worn)
    elif measure == "after_sport":
        items = _after_sport(metric, chosen, sessions)
    else:  # list
        items = _list(metric, chosen, left_worn)
    if short:
        items.insert(0, _item("info", t("answers.short_period")))

    # A last value more than 7 days old is worth saying, except on a calendar
    # month, whose own dates say it.
    if period in PERIODS and entries and (today - entries[-1].day).days > trends.STALE:
        items.insert(0, _item("info", t("answers.stale", n=(today - entries[-1].day).days)))

    return {
        "metric": metric,
        "measure": measure,
        "period": period,
        "understood": _understood(metric, measure, period, used_sport),
        "first": first.isoformat() if first else None,
        "last": last.isoformat() if last else None,
        "count": len(chosen),
        "items": items,
        "sport": used_sport,
    }
