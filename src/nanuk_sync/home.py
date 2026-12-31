"""The home page: the last night, the heart at night, activity, weight, the last session and the week.

Everything is computed from the copied files, each read once. The one or two sentences
compare the last night with the person's own past, never with a score, and more or less is
never called good or bad. How they are chosen is explained in docs/advice.md.
"""

from __future__ import annotations

import math
from datetime import date, timedelta
from pathlib import Path
from statistics import fmean, median, quantiles

from . import data, trends, weight
from .i18n import day_text, t

PAST_VALUES = 60  # values of the past that a comparison uses
PAST_DAYS = 365  # a value older than this is no longer the person's past
MIN_PAST = 14  # past nights needed for a band and a usual value
SERIES_DAYS = 14  # consecutive days in the series of a night metric
ACTIVITY_DAYS = 7  # days in the activity series
WEIGHT_DAYS = 30  # days before the last weigh-in in the weight series
METRICS = {
    **trends.METRICS,
    "night_breathing": (lambda d: d.night_breathing, lambda d: d.night_breathing is not None),
}
TRACK_POINTS = 60  # points at most in the track of the last session
STALE_DAYS = 3  # last data at least this many days old earns a sentence that invites to sync
SLEEP_GAP = 30  # minutes from the median before a night outside the band is called longer or shorter
HR_GAP = 3  # bpm from the median before a heart outside the band is called lower or higher


def _when(day: date, today: date) -> str:
    """The opening of a sentence: today's night is named, an older one is dated."""
    if day == today:
        return t("home.when.tonight")
    return t("home.when.date", date=day_text(day))


def _band(past: list[float]) -> tuple[float, float, float]:
    """The low and the high of the band that holds 8 of 10 past values, and the median."""
    cuts = quantiles(past, n=10, method="inclusive")
    return cuts[0], cuts[-1], median(past)


def _past(days: list[data.Day], name: str, before: date) -> list[float]:
    """The last 60 values of the metric strictly before `before`, at most 365 days old."""
    value, counts = METRICS[name]
    found = []
    for d in days:
        day = date.fromisoformat(d.date)
        if counts(d) and 0 < (before - day).days <= PAST_DAYS:
            found.append((day, value(d)))
    found.sort()
    return [v for _, v in found[-PAST_VALUES:]]


def _metric(days: list[data.Day], name: str) -> dict | None:
    """The last value of a night metric, its series over 14 days, and its band against the past."""
    value, counts = METRICS[name]
    known = sorted((date.fromisoformat(d.date), value(d)) for d in days if counts(d))
    if not known:
        return None
    when, current = known[-1]
    lookup = dict(known)
    series = []
    for shift in range(SERIES_DAYS - 1, -1, -1):
        day = when - timedelta(days=shift)
        series.append({"date": day.isoformat(), "value": lookup.get(day)})
    past = _past(days, name, when)
    low = high = usual = None
    if len(past) >= MIN_PAST:
        low, high, usual = _band(past)
        low, high, usual = round(low, 1), round(high, 1), round(usual, 1)
    return {
        "date": when.isoformat(),
        "value": current,
        "series": series,
        "low": low,
        "high": high,
        "usual": usual,
        "count": len(past),
    }


def _balance(days: list[data.Day]) -> dict | None:
    """The balance of the nervous system on the last recorded night, which may lack it, and 14 days of it.

    The watch computes it against the person's own nights: there is no band to add. None when it never did.
    """
    if all(d.night_balance is None for d in days):
        return None
    lookup = {d.date: d.night_balance for d in days if d.night_hr is not None or d.night_balance is not None}
    when = date.fromisoformat(max(lookup))
    series = [(when - timedelta(days=shift)).isoformat() for shift in range(SERIES_DAYS - 1, -1, -1)]
    return {
        "date": when.isoformat(),
        "value": lookup[when.isoformat()],
        "series": [{"date": day, "value": lookup.get(day)} for day in series],
    }


def _activity(days: list[data.Day], today: date) -> dict | None:
    """Today, or else the last day that counts for steps, the seven days that end on it, and the person's usual steps."""
    value, counts = trends.METRICS["steps"]
    # A day counts once the watch was worn long enough; today counts at once, and the page says "so far".
    now = today.isoformat()
    known = sorted((d for d in days if counts(d) or (d.date == now and value(d))), key=lambda d: d.date)
    if not known:
        return None
    last = known[-1]
    when = date.fromisoformat(last.date)
    lookup = {d.date: value(d) for d in known}
    week = [(when - timedelta(days=shift)).isoformat() for shift in range(ACTIVITY_DAYS - 1, -1, -1)]
    past = _past(days, "steps", when)
    usual = round(median(past)) if len(past) >= MIN_PAST else None
    return {
        "date": last.date,
        "steps": value(last),
        "active": trends.active(last) if last.moderate_minutes is not None else None,
        "series": [{"date": day, "value": lookup.get(day)} for day in week],
        "usual": usual,
        "today": when == today,
    }


def _weight(weigh_ins: list[dict]) -> dict | None:
    """The last weigh-in, and the daily averages from 30 days before it to its own day, only days with one."""
    if not weigh_ins:
        return None
    last = weigh_ins[-1]
    last_day = date.fromisoformat(last["time"][:10])
    per_day: dict[date, list[float]] = {}
    for w in weigh_ins:
        day = date.fromisoformat(w["time"][:10])
        if last_day - timedelta(days=WEIGHT_DAYS) <= day <= last_day:
            per_day.setdefault(day, []).append(w["kg"])
    series = [{"date": day.isoformat(), "value": round(fmean(kgs), 2)} for day, kgs in sorted(per_day.items())]
    return {"time": last["time"], "kg": last["kg"], "series": series}


def _track(session: data.Session, lang: str) -> list | None:
    """The positions of the session in a unit box that keeps their proportions, y downwards.

    None when the session has no position. The longitude is scaled by the cosine of the
    mean latitude, so that the box keeps the proportions of the real track.
    """
    points = sorted(
        (p.time, p.lat, p.lon)
        for exercise in data.exercises(session, lang)
        for p in exercise.points
        if p.lat is not None and p.lon is not None
    )
    if not points:
        return None
    if len(points) > TRACK_POINTS:
        step = (len(points) - 1) / (TRACK_POINTS - 1)
        points = [points[round(i * step)] for i in range(TRACK_POINTS)]
    cosine = math.cos(math.radians(fmean(p[1] for p in points)))
    xs = [p[2] * cosine for p in points]
    ys = [p[1] for p in points]
    span = max(max(xs) - min(xs), max(ys) - min(ys))
    if span <= 0:
        return [[0.5, 0.5]]
    center_x = (max(xs) + min(xs)) / 2
    center_y = (max(ys) + min(ys)) / 2
    return [
        [
            round(min(max(0.5 + (x - center_x) / span, 0.0), 1.0), 4),
            round(min(max(0.5 - (y - center_y) / span, 0.0), 1.0), 4),
        ]
        for x, y in zip(xs, ys)
    ]


def _session(sessions: list[data.Session], lang: str) -> dict | None:
    """The last session, with its track when it has positions."""
    if not sessions:
        return None
    last = sessions[-1]
    return {
        "id": last.id,
        "title": last.name or last.sport,
        "start": last.start.isoformat(),
        "duration": last.duration,
        "distance": last.distance,
        "track": _track(last, lang),
    }


def _week(sessions: list[data.Session], today: date) -> dict:
    """The sessions from Monday to today, next to the same weekdays of the previous week."""
    monday = today - timedelta(days=today.weekday())
    elapsed = today.weekday()  # the days gone by since Monday, so that the comparison is fair

    def totals(first: date) -> tuple[int, int]:
        chosen = [s for s in sessions if first <= s.start.date() <= first + timedelta(days=elapsed)]
        return len(chosen), round(sum(s.duration for s in chosen))

    count, seconds = totals(monday)
    before_count, before_seconds = totals(monday - timedelta(days=7))
    return {
        "start": monday.isoformat(),
        "sessions": count,
        "seconds": seconds,
        "before_sessions": before_count,
        "before_seconds": before_seconds,
    }


def _night(root: Path, day: data.Day) -> dict | None:
    """The night of a day that has one: its hours, awake minutes, real length and phases."""
    detail = data.night(root, day.date)
    if detail is None:
        # The day has sleep but the night cannot be read again: show nothing rather than guess.
        return None
    return {
        "date": day.date,
        "minutes": day.sleep_minutes,
        "awake": day.awake_minutes,
        "start": day.sleep_start,
        "end": day.sleep_end,
        "seconds": detail["seconds"],
        "stages": detail["stages"],
        "phases": detail["phases"],
    }


def _sleep_sentence(night: dict, today: date) -> str:
    """One sentence about the sleep of the last night, against the person's own past."""
    when = _when(night["date"], today)
    value = trends._hours(night["value"])
    past = night["past"]
    if len(past) < MIN_PAST:
        return t("home.sleep.few", when=when, value=value, n=MIN_PAST - len(past))
    low, high, usual = _band(past)
    current = night["value"]
    if low <= current <= high or abs(current - usual) < SLEEP_GAP:
        return t("home.sleep.inside", when=when, value=value)
    usual_text = trends._hours(usual)
    if current > high:
        return t("home.sleep.longer", when=when, value=value, usual=usual_text)
    return t("home.sleep.shorter", when=when, value=value, usual=usual_text)


def _heart_text(heart: dict) -> str:
    """The heart rate of the last night that has one, as the end of a sentence."""
    value = round(heart["value"])
    past = heart["past"]
    if len(past) < MIN_PAST:
        return t("home.hr.few", value=value, n=MIN_PAST - len(past))
    low, high, usual = _band(past)
    current = heart["value"]
    if low <= current <= high or abs(current - usual) < HR_GAP:
        return t("home.hr.inside", value=value)
    usual_text = round(usual)
    if current > high:
        return t("home.hr.higher", value=value, usual=usual_text)
    return t("home.hr.lower", value=value, usual=usual_text)


def sentences(night: dict | None, heart: dict | None, today: date, last: date | None, empty: bool) -> list[str]:
    """One or two plain sentences about the last night, in the language of the request.

    night and heart hold {"date": date, "value": number, "past": [values before that date]}
    for the last night with sleep and the last one with a heart rate, or None when there is
    none; each sentence follows its own night, which may differ. last is the last day with
    any data, and empty means that nothing was copied at all. A value outside the band is
    only called longer, shorter, lower or higher when it also differs from the median by at
    least SLEEP_GAP minutes or HR_GAP bpm. Never more than two sentences, never good or bad.
    """
    if empty:
        return [t("web.empty")]
    out = []
    if night is not None:
        out.append(_sleep_sentence(night, today))
    elif heart is None:
        out.append(t("web.no_nights"))
    if heart is not None:
        text = _heart_text(heart)
        if night is not None and night["date"] == heart["date"]:
            out.append(text[0].upper() + text[1:])  # the first sentence already says which night
        else:
            out.append(t("home.dated", when=_when(heart["date"], today), text=text))
    if last is not None and (today - last).days >= STALE_DAYS:
        # The first sentence gives the date of the last data; the others keep their own date.
        out.insert(0, t("home.stale", date=day_text(last)))
    return out[:2]


def home(root: Path, today: date, lang: str) -> dict:
    """The widgets of the home page and its sentences, computed from the copied files.

    Each source is read once: the days, the sessions, the weigh-ins, the night of the last
    night and the exercises of the last session. `last` is the last day with a measurement
    of a day, a night or a session; a weigh-in comes from the scale and does not count.
    """
    days = data.days(root)
    sessions = data.sessions(root, lang)
    weigh_ins = weight.read(root)

    stamped = [date.fromisoformat(d.date) for d in days] + [s.start.date() for s in sessions]
    last = max(stamped) if stamped else None

    nights = sorted((d for d in days if d.sleep_minutes is not None), key=lambda d: d.date)
    last_night = nights[-1] if nights else None
    night_hr = _metric(days, "night_hr")

    sleep_fact = None
    if last_night is not None:
        when = date.fromisoformat(last_night.date)
        sleep_fact = {"date": when, "value": last_night.sleep_minutes, "past": _past(days, "sleep", when)}
    heart_fact = None
    if night_hr is not None:
        when = date.fromisoformat(night_hr["date"])
        heart_fact = {"date": when, "value": night_hr["value"], "past": _past(days, "night_hr", when)}

    return {
        "today": today.isoformat(),
        "last": last.isoformat() if last else None,
        "sentences": sentences(sleep_fact, heart_fact, today, last, not days and not sessions and not weigh_ins),
        "night": _night(root, last_night) if last_night is not None else None,
        "night_hr": night_hr,
        "night_hrv": _metric(days, "night_hrv"),
        "breathing": _metric(days, "night_breathing"),
        "balance": _balance(days),
        "activity": _activity(days, today),
        "weight": _weight(weigh_ins),
        "session": _session(sessions, lang),
        "week": _week(sessions, today),
    }
