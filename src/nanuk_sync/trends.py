"""Averages, records and advice, computed from the copied files.

Everything here is a measurement or a simple comparison with published
recommendations or with the person's own past. Polar's scores are not
reproduced, and nothing here is a diagnosis. The choices are explained in
docs/advice.md.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path
from statistics import fmean, quantiles, stdev

from . import data
from .data import Day
from .i18n import day_text, number, t

RECENT = 7  # days in a recent average
MIN_RECENT = 3  # values needed for one
USUAL = 28  # days before the recent ones
MIN_USUAL = 7
STALE = 7

WORN = 600  # minutes awake with the watch on for a day to count
MIN_WORN_DAYS = 4

ADULT_SLEEP = 7 * 60
EFFICIENCY = 85  # percent
REGULAR = 60  # minutes
MIN_REGULAR_NIGHTS = 5

BASELINE = 60  # days before the recent ones
MIN_BASELINE = 14
SMALLEST_CHANGE = 0.5  # standard deviations

ACTIVE = 150  # minutes a week
STEPS = 8000

EFFORTS = (1000, 5000, 10000, 21097)  # meters

SOURCES = {
    "duration": "https://pmc.ncbi.nlm.nih.gov/articles/PMC4434546/",
    "young": "https://pubmed.ncbi.nlm.nih.gov/29073412/",
    "regularity": "https://pmc.ncbi.nlm.nih.gov/articles/PMC10782501/",
    "efficiency": "https://pubmed.ncbi.nlm.nih.gov/28346153/",
    "recovery": "https://www.ais.gov.au/__data/assets/pdf_file/0013/1130260/HRV-BPG_FINAL.pdf",
    "activity": "https://pmc.ncbi.nlm.nih.gov/articles/PMC7719906/",
    "steps": "https://pmc.ncbi.nlm.nih.gov/articles/PMC9289978/",
}


def worn(day: Day) -> bool:
    return (day.worn_minutes or 0) >= WORN


def efficiency(day: Day) -> float:
    """Share of the night spent asleep, in percent. Time to fall asleep is not known."""
    return 100 * day.sleep_minutes / ((day.sleep_minutes + day.awake_minutes) or 1)


def bedtime(day: Day) -> int:
    """Minutes from midnight, negative in the evening."""
    hours, minutes = map(int, day.sleep_start.split(":"))
    return (hours * 60 + minutes + 720) % 1440 - 720


def active(day: Day) -> int:
    """One vigorous minute is worth two moderate ones."""
    return (day.moderate_minutes or 0) + 2 * (day.vigorous_minutes or 0)


# Name: value of a day, and whether the day counts.
METRICS: dict[str, tuple[Callable[[Day], float], Callable[[Day], bool]]] = {
    "sleep": (lambda d: d.sleep_minutes, lambda d: d.sleep_minutes is not None),
    "night_hr": (lambda d: d.night_hr, lambda d: d.night_hr is not None),
    "night_hrv": (lambda d: d.night_hrv, lambda d: d.night_hrv is not None),
    "steps": (lambda d: d.steps, lambda d: d.steps is not None and worn(d)),
    "active": (active, lambda d: d.moderate_minutes is not None and worn(d)),
}

# Like report.py, bedtime has its own mapping: averages() keeps its existing keys.
UNUSUAL_METRICS = {
    "sleep": METRICS["sleep"],
    "bedtime": (bedtime, lambda d: d.sleep_start is not None),
    "night_hr": METRICS["night_hr"],
    "night_hrv": METRICS["night_hrv"],
    "steps": METRICS["steps"],
}
UNUSUAL_LABELS = {
    "sleep": "web.sleep",
    "bedtime": "web.report.bedtime",
    "night_hr": "web.night_hr",
    "night_hrv": "web.hrv",
    "steps": "web.steps",
}
UNUSUAL_PAST_VALUES = 60
UNUSUAL_PAST_DAYS = 365
MIN_UNUSUAL_PAST = 14
# These smallest gaps are our choice, not limits published by Polar or a study.
UNUSUAL_GAPS = {
    "sleep": 60,
    "bedtime": 60,
    "night_hr": 5,
    "night_hrv": math.log(1.2),
    "steps": 3000,
}


def _between(days: list[Day], end: date, first: int, last: int) -> list[Day]:
    """The days from first to last days before end, both included."""
    low, high = (end - timedelta(days=n) for n in (first, last))
    return [d for d in days if low <= date.fromisoformat(d.date) <= high]


def averages(days: list[Day]) -> dict[str, dict]:
    """The last week with data for each measurement, next to the four weeks before it."""
    out = {}
    for name, (value, counts) in METRICS.items():
        known = [d for d in days if counts(d)]
        if not known:
            continue
        end = date.fromisoformat(known[-1].date)
        recent = [value(d) for d in _between(known, end, RECENT - 1, 0)]
        usual = [value(d) for d in _between(known, end, RECENT + USUAL - 1, RECENT)]
        out[name] = {
            "end": end.isoformat(),
            "count": len(recent),
            "recent": fmean(recent) if len(recent) >= MIN_RECENT else None,
            "usual": fmean(usual) if len(usual) >= MIN_USUAL else None,
        }
    return out


def unusual(days: list[Day]) -> dict:
    """Recent values outside their own past, without saying whether that is good or bad."""
    ordered = sorted(days, key=lambda d: d.date)
    known = {}
    for name, (value, counts) in UNUSUAL_METRICS.items():
        entries = []
        for day in ordered:
            if not counts(day):
                continue
            raw = value(day)
            # A logarithm cannot represent zero or a negative value. Real copies already omit them.
            if name == "night_hrv" and raw <= 0:
                continue
            entries.append((date.fromisoformat(day.date), raw))
        known[name] = entries

    end = max((entries[-1][0] for entries in known.values() if entries), default=None)
    if end is None:
        return {"end": None, "items": [], "judged": [], "few": []}

    items = []
    judged = []
    few = []
    for name, entries in known.items():
        recent = [entry for entry in entries if 0 <= (end - entry[0]).days < RECENT]
        if not recent:
            continue
        available = []
        enough = False
        for day, raw in recent:
            eligible = [entry for entry in entries if 0 < (day - entry[0]).days <= UNUSUAL_PAST_DAYS]
            past = eligible[-UNUSUAL_PAST_VALUES:]
            available.append(len(past))
            if len(past) < MIN_UNUSUAL_PAST:
                continue
            enough = True
            scale = math.log if name == "night_hrv" else float
            current = scale(raw)
            q1, middle, q3 = quantiles([scale(value) for _, value in past], n=4, method="inclusive")
            spread = q3 - q1
            outside = current < q1 - 1.5 * spread or current > q3 + 1.5 * spread
            if not outside or abs(current - middle) < UNUSUAL_GAPS[name]:
                continue
            items.append(
                {
                    "metric": name,
                    "date": day.isoformat(),
                    "value": raw,
                    "usual": math.exp(middle) if name == "night_hrv" else middle,
                    "high": current > middle,
                    "count": len(past),
                    "since": past[0][0].isoformat(),
                }
            )
        if enough:
            judged.append(name)
        else:
            few.append({"metric": name, "count": max(available), "wanted": MIN_UNUSUAL_PAST})

    items.sort(key=lambda item: item["date"], reverse=True)
    return {"end": end.isoformat(), "items": items, "judged": judged, "few": few}


@dataclass
class Advice:
    topic: str
    level: str  # good, watch or info
    text: str
    source: str | None = None


def _hours(minutes: float) -> str:
    whole = round(minutes)
    return f"{whole // 60} h {whole % 60:02d}"


def _unusual_value(name: str, value: float) -> str:
    if name == "sleep":
        return _hours(value)
    if name == "bedtime":
        whole = round(value) % 1440
        return f"{whole // 60:02d}:{whole % 60:02d}"
    if name == "night_hr":
        return f"{round(value)} bpm"
    if name == "night_hrv":
        return f"{round(value)} ms"
    return number(round(value))


def _unusual_item_text(item: dict) -> str:
    name = item["metric"]
    label = t(UNUSUAL_LABELS[name]).split(" (")[0]
    if name == "bedtime":
        direction = t("web.unusual.later" if item["high"] else "web.unusual.earlier")
    else:
        direction = t("web.unusual.higher" if item["high"] else "web.unusual.lower")
    return t(
        "web.unusual.item",
        metric=label,
        date=day_text(date.fromisoformat(item["date"])),
        value=_unusual_value(name, item["value"]),
        direction=direction,
        usual=_unusual_value(name, item["usual"]),
        count=item["count"],
        since=day_text(date.fromisoformat(item["since"])),
    )


def unusual_view(days: list[Day]) -> dict:
    """The unusual values with the sentences shared by the command line and the web app."""
    found = unusual(days)
    items = [{**item, "text": _unusual_item_text(item)} for item in found["items"]]
    few = [
        {
            **entry,
            "text": t(
                "web.unusual.few",
                metric=t(UNUSUAL_LABELS[entry["metric"]]).split(" (")[0],
                n=entry["count"],
                count=entry["count"],
                wanted=entry["wanted"],
            ),
        }
        for entry in found["few"]
    ]
    none = (
        t("web.unusual.none", end=day_text(date.fromisoformat(found["end"]))) if found["judged"] and not items else None
    )
    return {
        **found,
        "items": items,
        "few": few,
        "none": none,
        "title": t("web.unusual.title"),
        "note": t("web.unusual.note"),
    }


def age(root: Path, on: date) -> int | None:
    born = data.load(root / "U/0/S/PHYSDATA.BPB").msg(1).msg(1)
    if 3 not in born:
        return None
    return on.year - born.int(1) - ((on.month, on.day) < (born.int(2), born.int(3)))


def _sleep_advice(nights: list[Day], end: date, years: int | None) -> list[Advice]:
    recent = _between(nights, end, RECENT - 1, 0)
    if len(recent) < MIN_RECENT:
        return [Advice("sleep", "info", t("advice.sleep.few", n=len(recent), wanted=MIN_RECENT))]
    out = []
    young = years is not None and years < 18
    wanted = ADULT_SLEEP + (60 if young else 0)
    source = SOURCES["young" if young else "duration"]
    mean = fmean(d.sleep_minutes for d in recent)
    values = {"n": len(recent), "mean": _hours(mean), "wanted": wanted // 60}
    if round(mean) < wanted:
        missing = math.ceil((wanted - round(mean)) / 5) * 5
        out.append(Advice("duration", "watch", t("advice.duration.short", **values, missing=missing), source))
    else:
        out.append(Advice("duration", "good", t("advice.duration.enough", **values), source))

    month = _between(nights, end, USUAL - 1, 0)
    if len(month) >= MIN_REGULAR_NIGHTS:
        spread = round(stdev(bedtime(d) for d in month))
        level, key = ("watch", "irregular") if spread > REGULAR else ("good", "regular")
        text = t(f"advice.regularity.{key}", n=len(month), spread=spread)
        out.append(Advice("regularity", level, text, SOURCES["regularity"]))

    if any(d.deep_minutes is None for d in recent):
        return out  # from activity classes: too rough to count the interruptions
    share = round(fmean(efficiency(d) for d in recent))
    level, key = ("watch", "low") if share < EFFICIENCY else ("good", "high")
    text = t(f"advice.efficiency.{key}", share=share, wanted=EFFICIENCY)
    out.append(Advice("efficiency", level, text, SOURCES["efficiency"]))
    return out


def _change(recent: list[float], baseline: list[float]) -> int:
    """-1, 0 or 1: below, within or above the usual range."""
    middle, margin = fmean(baseline), SMALLEST_CHANGE * stdev(baseline)
    mean = fmean(recent)
    return (mean > middle + margin) - (mean < middle - margin)


def _recovery_advice(days: list[Day]) -> list[Advice]:
    nights = [d for d in days if d.night_hrv and d.night_hr]
    if not nights:
        return []
    end = date.fromisoformat(nights[-1].date)
    recent = _between(nights, end, RECENT - 1, 0)
    baseline = _between(nights, end, RECENT + BASELINE - 1, RECENT)
    if len(recent) < MIN_RECENT or len(baseline) < MIN_BASELINE:
        text = t(
            "advice.recovery.few",
            n=len(recent), wanted=MIN_RECENT, before=len(baseline), baseline=MIN_BASELINE,
        )  # fmt: skip
        return [Advice("recovery", "info", text, SOURCES["recovery"])]
    # The variability is compared on a logarithmic scale, where it is close to normal.
    variability = _change([math.log(d.night_hrv) for d in recent], [math.log(d.night_hrv) for d in baseline])
    heart = _change([d.night_hr for d in recent], [d.night_hr for d in baseline])
    if variability < 0:
        level, key = ("watch", "low") if heart > 0 else ("info", "mixed")
    else:
        level, key = ("info", "heart") if heart > 0 else ("good", "usual")
    values = {"hrv": round(fmean(d.night_hrv for d in recent)), "hr": round(fmean(d.night_hr for d in recent))}
    values |= {
        "usual_hrv": round(fmean(d.night_hrv for d in baseline)),
        "usual_hr": round(fmean(d.night_hr for d in baseline)),
    }
    return [Advice("recovery", level, t(f"advice.recovery.{key}", **values), SOURCES["recovery"])]


def _activity_advice(days: list[Day], years: int | None) -> list[Advice]:
    known = [d for d in days if METRICS["active"][1](d)]
    if not known:
        return []
    week = _between(known, date.fromisoformat(known[-1].date), RECENT - 1, 0)
    total = sum(map(active, week))
    few = len(week) < MIN_WORN_DAYS
    out = []
    # The recommendations differ for minors.
    if years is None or years >= 18:
        if total >= ACTIVE:
            text = t("advice.activity.enough", total=total, n=len(week), wanted=ACTIVE)
            out.append(Advice("activity", "good", text, SOURCES["activity"]))
        elif not few:
            text = t("advice.activity.short", total=total, n=len(week), wanted=ACTIVE, missing=ACTIVE - total)
            out.append(Advice("activity", "watch", text, SOURCES["activity"]))
        steps = [d.steps for d in week if d.steps is not None]
        if len(steps) >= MIN_WORN_DAYS:
            mean = fmean(steps)
            level, key = ("good", "enough") if mean >= STEPS else ("watch", "short")
            values = {"mean": number(round(mean)), "next": number(math.ceil((mean + 1000) / 500) * 500)}
            out.append(Advice("steps", level, t(f"advice.steps.{key}", **values), SOURCES["steps"]))
    if few and total < ACTIVE:
        text = t("advice.activity.few", n=len(week), wanted=MIN_WORN_DAYS)
        out.append(Advice("activity", "info", text))
    return out


def advice(root: Path, days: list[Day]) -> list[Advice]:
    nights = [d for d in days if d.sleep_minutes is not None]
    out = []
    if nights:
        end = date.fromisoformat(nights[-1].date)
        out += _sleep_advice(nights, end, age(root, end))
    out += _recovery_advice(days)
    if days:
        out += _activity_advice(days, age(root, date.fromisoformat(days[-1].date)))
    order = {"watch": 0, "info": 1, "good": 2}
    return sorted(out, key=lambda a: order[a.level])


@lru_cache(maxsize=4096)
def _efforts(directory: Path, modified: tuple[int, ...]) -> dict[int, float]:
    """The best time over each distance, pauses included."""
    best: dict[int, float] = {}
    for exercise in data.exercises_in(directory):
        points = [(p.time.timestamp(), p.distance) for p in exercise.points if p.distance is not None]
        for wanted in EFFORTS:
            first = 0
            for index, (at, reached) in enumerate(points):
                # Never let first pass the current point: with a distance that goes
                # down that could give a negative time or run past the list.
                while first < index and reached - points[first][1] >= wanted:
                    seconds = at - points[first][0]
                    # Scaled, because the points are not exactly this far apart.
                    seconds *= wanted / (reached - points[first][1])
                    best[wanted] = min(best.get(wanted, math.inf), seconds)
                    first += 1
    return best


def sport_bests(sessions: list[data.Session]) -> dict:
    """The highest values for each sport, and the best times over each distance."""
    sports: dict[str, dict] = {}
    for s in sessions:
        kept = sports.setdefault(s.sport, {"count": 0, "best": {}, "efforts": {}})
        kept["count"] += 1
        where = {"id": s.id, "date": s.start.date().isoformat()}
        for name, value in (("distance", s.distance), ("duration", s.duration), ("ascent", s.ascent)):
            if value and value > kept["best"].get(name, {"value": 0})["value"]:
                kept["best"][name] = {"value": value, **where}
        modified = tuple(p.stat().st_mtime_ns for p in sorted(s.path.glob("*/SAMPLES.*")))
        for meters, seconds in _efforts(s.path, modified).items():
            if seconds < kept["efforts"].get(meters, {"value": math.inf})["value"]:
                kept["efforts"][meters] = {"value": seconds, **where}
    return dict(sorted(sports.items(), key=lambda item: -item[1]["count"]))


def day_bests(days: list[Day]) -> dict:
    """The most steps in a day and the longest night among the days."""
    best = {}
    for name in ("steps", "sleep"):
        value, counts = METRICS[name]
        # A day with many steps is a record even if the watch was not worn for long.
        known = [d for d in days if (value(d) if name == "steps" else counts(d))]
        if known:
            top = max(known, key=value)
            best[name] = {"value": value(top), "date": top.date}
    return best


def records(root: Path, days: list[Day], lang: str) -> dict:
    """The highest values for each sport, and among the days."""
    return {"sports": sport_bests(data.sessions(root, lang)), "days": day_bests(days)}


def stale(days: list[Day], today: date) -> int | None:
    """How many days old the last useful data is, when that is worth saying."""
    ends = [date.fromisoformat(a["end"]) for a in averages(days).values()]
    old = (today - max(ends)).days if ends else 0
    return old if old > STALE else None


def overview(root: Path, lang: str) -> dict:
    days = data.days(root)
    return {
        "stale": stale(days, date.today()),
        "averages": averages(days),
        "advice": [asdict(a) for a in advice(root, days)],
        "unusual": unusual_view(days),
        "records": records(root, days, lang),
    }
