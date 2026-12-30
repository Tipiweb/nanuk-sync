"""Questions about copied data, answered by Ollama on this computer only."""

from __future__ import annotations

import http.client
import json
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

from . import data, i18n, trends
from .i18n import t

PORT = 11434
TIMEOUT = 300
FACTS_LIMIT = 14_000
QUESTION_LIMIT = 2000


class AskError(ValueError):
    """An error that can be shown without a traceback."""


@dataclass
class _Section:
    title: str
    lines: list[str]
    kind: str = ""


@dataclass
class _Number:
    keys: tuple[tuple, ...]
    text: str


def _duration(minutes: float) -> str:
    whole = round(minutes)
    return f"{whole // 60} h {whole % 60:02d}"


def _fixed(value: float, digits: int = 2) -> str:
    return f"{value:.{digits}f}".replace(".", t("web.ask.decimal"))


def _steps(value: float) -> str:
    whole = round(value)
    return f"{i18n.number(whole)} {t('web.ask.steps_unit', n=whole)}"


def _summary_lines(days: list[data.Day], sessions: list[data.Session]) -> list[str]:
    last = max([date.fromisoformat(d.date) for d in days] + [s.start.date() for s in sessions])
    lines = [
        f"{t('web.ask.today')}: {date.today().isoformat()}",
        f"{t('web.ask.last_data')}: {last.isoformat()}",
    ]
    if (old := (date.today() - last).days) > trends.STALE:
        lines.append(t("web.ask.old_data", n=old))
    return lines


def _average_lines(days: list[data.Day]) -> list[str]:
    found = trends.averages(days)
    lines = []
    formats = (
        ("sleep", "web.sleep_average", _duration),
        ("night_hr", "web.night_hr", lambda value: f"{round(value)} bpm"),
        ("night_hrv", "web.ask.hrv", lambda value: f"{round(value)} ms"),
        ("steps", "web.steps_average", _steps),
        ("active", "web.active_average", lambda value: f"{round(value)} min"),
    )
    for name, label, format_value in formats:
        if name not in found:
            continue
        average = found[name]
        values = []
        if average["recent"] is not None:
            values.append(f"{t('web.ask.recent')}: {format_value(average['recent'])}")
        if average["usual"] is not None:
            values.append(f"{t('web.ask.usual')}: {format_value(average['usual'])}")
        if values:
            lines.append(f"{t(label)} — " + "; ".join(values))
    return lines


def _unusual_section(days: list[data.Day]) -> _Section:
    found = trends.unusual_view(days)
    return _Section(found["title"], [item["text"] for item in found["items"]] or [found["none"]] * bool(found["none"]))


def _day_line(day: data.Day) -> str:
    parts = []
    if day.sleep_minutes is not None:
        parts.append(f"{t('web.sleep')}: {_duration(day.sleep_minutes)}")
    if day.sleep_start is not None:
        parts.append(f"{t('web.ask.bedtime')}: {day.sleep_start}")
    if day.sleep_end is not None:
        parts.append(f"{t('web.ask.wake')}: {day.sleep_end}")
    if day.awake_minutes is not None:
        parts.append(f"{t('web.awake')}: {day.awake_minutes} min")
    for name, label in (
        ("rem_minutes", "web.rem"),
        ("light_minutes", "web.light"),
        ("deep_minutes", "web.deep"),
    ):
        value = getattr(day, name)
        if value is not None:
            parts.append(f"{t(label)}: {_duration(value)}")
    if day.night_hr is not None:
        parts.append(f"{t('web.night_hr')}: {day.night_hr} bpm")
    if day.night_hrv is not None:
        parts.append(f"{t('web.ask.hrv')}: {day.night_hrv} ms")
    if day.steps is not None:
        parts.append(_steps(day.steps))
    if day.moderate_minutes is not None and day.vigorous_minutes is not None:
        parts.append(f"{t('web.ask.active')}: {trends.active(day)} min")
    if day.steps is not None and not trends.worn(day):
        parts.append(t("web.ask.little_worn"))
    return day.date + (": " + "; ".join(parts) if parts else "")


def _session_line(session: data.Session) -> str:
    parts = [f"{t('web.sport')}: {session.sport}"]
    if session.duration > 0:
        parts.append(f"{t('web.duration')}: {_duration(session.duration / 60)}")
    if session.distance:
        parts.append(f"{t('web.distance')}: {_fixed(session.distance / 1000)} km")
    if session.hr_avg:
        parts.append(f"{t('web.avg_hr')}: {session.hr_avg} bpm")
    if session.hr_max:
        parts.append(f"{t('web.max_hr')}: {session.hr_max} bpm")
    if session.ascent is not None:
        parts.append(f"{t('web.ascent')}: {_fixed(session.ascent, 0)} m")
    return session.start.date().isoformat() + ": " + "; ".join(parts)


def _render_facts(sections: list[_Section], dropped_days: int, dropped_sessions: int) -> str:
    notes = []
    if dropped_days:
        notes.append(t("web.ask.days_dropped", n=dropped_days))
    if dropped_sessions:
        notes.append(t("web.ask.sessions_dropped", n=dropped_sessions))
    blocks = ["\n".join(notes)] if notes else []
    for section in sections:
        if section.lines:
            blocks.append(section.title + "\n" + "\n".join(section.lines))
    return "\n\n".join(blocks)


def _fit_facts(sections: list[_Section]) -> str:
    """Drop old days first, then old sessions, and say that information is missing."""
    days = next(section for section in sections if section.kind == "days")
    sessions = next(section for section in sections if section.kind == "sessions")
    dropped_days = dropped_sessions = 0
    while len(_render_facts(sections, dropped_days, dropped_sessions)) > FACTS_LIMIT and days.lines:
        days.lines.pop(0)
        dropped_days += 1
    while len(_render_facts(sections, dropped_days, dropped_sessions)) > FACTS_LIMIT and sessions.lines:
        sessions.lines.pop(0)
        dropped_sessions += 1
    text = _render_facts(sections, dropped_days, dropped_sessions)
    if len(text) > FACTS_LIMIT:
        raise AskError(t("error.ask_facts_long"))
    return text


def facts(root: Path) -> str:
    """The only person-related text sent to the model, in the current language.

    Each section is independent, so another section can be added without changing
    the transport or the question. Session names, paths, device data and points
    are deliberately never read into these lines.
    """
    lang = i18n.language()
    days = data.days(root)
    sessions = data.sessions(root, lang)
    if not days and not sessions:
        raise ValueError(t("error.ask_no_data"))
    sections = [
        _Section(t("web.ask.summary"), _summary_lines(days, sessions)),
        _Section(t("web.averages"), _average_lines(days)),
        _Section(t("web.advice"), [item.text for item in trends.advice(root, days)]),
        _unusual_section(days),
        _Section(t("web.ask.days"), [_day_line(day) for day in days[-14:]], "days"),
        _Section(t("web.sessions"), [_session_line(session) for session in sessions[-10:]], "sessions"),
    ]
    return _fit_facts(sections)


def _request(method: str, path: str, payload: dict | None = None) -> dict:
    connection = None
    try:
        # http.client does not use proxy environment variables or follow redirects.
        connection = http.client.HTTPConnection("127.0.0.1", PORT, timeout=TIMEOUT)
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
        headers = {"Accept": "application/json"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        raw = response.read()
        if response.status != 200:
            raise AskError(t("error.ask_http", status=response.status))
        if not raw.strip():
            raise AskError(t("error.ask_empty"))
        try:
            answer = json.loads(raw)
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise AskError(t("error.ask_bad_answer")) from None
        if not isinstance(answer, dict):
            raise AskError(t("error.ask_bad_answer"))
        return answer
    except AskError:
        raise
    except TimeoutError:
        raise AskError(t("error.ask_timeout")) from None
    except ConnectionRefusedError:
        raise AskError(t("error.ask_unavailable")) from None
    except http.client.HTTPException:
        raise AskError(t("error.ask_bad_answer")) from None
    except OSError:
        raise AskError(t("error.ask_unavailable")) from None
    finally:
        if connection is not None:
            connection.close()


def _is_cloud(model: dict) -> bool:
    if any(model.get(key) not in (None, "") for key in ("remote_host", "remote_model")):
        return True
    details = model.get("details")
    tags = [model.get("tag")]
    if isinstance(details, dict):
        tags.append(details.get("tag"))
    for key in ("name", "model"):
        name = model.get(key)
        if isinstance(name, str):
            tags.append(name.rsplit(":", 1)[-1])
    return any(isinstance(tag, str) and (tag.lower() == "cloud" or tag.lower().endswith("-cloud")) for tag in tags)


def models() -> list[dict]:
    """Local completion models only, as name and size in bytes."""
    answer = _request("GET", "/api/tags")
    if not isinstance(answer.get("models"), list):
        raise AskError(t("error.ask_bad_answer"))
    found = []
    for model in answer["models"]:
        if not isinstance(model, dict):
            raise AskError(t("error.ask_bad_answer"))
        name = model.get("name") or model.get("model")
        if not isinstance(name, str) or not name.strip():
            raise AskError(t("error.ask_bad_answer"))
        if _is_cloud(model):
            continue
        if "capabilities" in model:
            capabilities = model["capabilities"]
            if not isinstance(capabilities, list) or "completion" not in capabilities:
                continue
        size = model.get("size")
        if isinstance(size, bool) or not isinstance(size, (int, float)) or size < 0:
            raise AskError(t("error.ask_bad_answer"))
        found.append({"name": name.strip(), "size": int(size)})
    return found


def _available_models() -> list[dict]:
    found = models()
    if not found:
        raise AskError(t("error.ask_no_model"))
    return found


def _chosen_model(model: str | None, available: list[dict]) -> str:
    chosen = model.strip() if isinstance(model, str) else model
    if chosen is None:
        chosen = max(available, key=lambda item: item["size"])["name"]
    if not isinstance(chosen, str) or chosen not in {item["name"] for item in available}:
        raise AskError(t("error.ask_model_refused", model=chosen))
    return chosen


_MONTHS = {
    "january": 1,
    "february": 2,
    "march": 3,
    "april": 4,
    "may": 5,
    "june": 6,
    "july": 7,
    "august": 8,
    "september": 9,
    "october": 10,
    "november": 11,
    "december": 12,
    "janvier": 1,
    "février": 2,
    "mars": 3,
    "avril": 4,
    "mai": 5,
    "juin": 6,
    "juillet": 7,
    "août": 8,
    "septembre": 9,
    "octobre": 10,
    "novembre": 11,
    "décembre": 12,
}
_MONTH_PATTERN = "|".join(sorted((re.escape(name) for name in _MONTHS), key=len, reverse=True))
_NUMBER_PATTERN = re.compile(
    rf"""
    (?P<iso>(?<!\w)\d{{4}}-\d{{2}}-\d{{2}}(?!\w))
    |(?P<duration>(?<!\w)\d+\s*h\s*[0-5]?\d(?:\s*min)?(?!\w))
    |(?P<text_date>(?<!\w)\d{{1,2}}\s+(?:{_MONTH_PATTERN})(?:\s+\d{{4}})?(?!\w))
    |(?P<slash_date>(?<!\w)\d{{1,2}}/\d{{1,2}}(?:/\d{{4}})?(?!\w))
    |(?P<clock>(?<!\w)\d{{1,2}}:\d{{2}}(?!\w))
    |(?P<number>(?<!\w)[+-]?
        (?:\d{{1,3}}(?:[ \u00a0\u202f,]\d{{3}})+|\d+(?:[.,]\d+)?)(?!\w))
    """,
    re.IGNORECASE | re.VERBOSE,
)
_LIST_MARKER = re.compile(r"(?m)^[ \t]*\d+[.)](?=\s|$)")


def _date_keys(value: date, full: bool, expand: bool) -> tuple[tuple, ...]:
    keys = [("date", value.isoformat())] if full else [("month-day", value.month, value.day)]
    if full and expand:
        keys.append(("month-day", value.month, value.day))
    return tuple(keys)


def _tokens(text: str, expand_dates: bool = False) -> list[_Number]:
    # A list marker is not a figure. Replacing it with spaces preserves all offsets.
    text = _LIST_MARKER.sub(lambda match: " " * (match.end() - match.start()), text)
    found = []
    for match in _NUMBER_PATTERN.finditer(text):
        kind = match.lastgroup
        raw = match.group()
        keys = None
        if kind == "iso":
            try:
                keys = _date_keys(date.fromisoformat(raw), True, expand_dates)
            except ValueError:
                pass
        elif kind == "duration":
            parts = re.fullmatch(r"(\d+)\s*h\s*([0-5]?\d)(?:\s*min)?", raw, re.IGNORECASE)
            keys = (("duration", int(parts[1]) * 60 + int(parts[2])),)
        elif kind == "clock":
            hour, minute = map(int, raw.split(":"))
            if hour < 24 and minute < 60:
                keys = (("clock", hour * 60 + minute),)
        elif kind == "slash_date":
            day, month, *year = map(int, raw.split("/"))
            try:
                value = date(year[0] if year else 2000, month, day)
                keys = _date_keys(value, bool(year), expand_dates)
            except ValueError:
                pass
        elif kind == "text_date":
            parts = re.fullmatch(r"(\d{1,2})\s+(\D+?)(?:\s+(\d{4}))?", raw)
            month = _MONTHS.get(parts[2].lower())
            try:
                value = date(int(parts[3]) if parts[3] else 2000, month, int(parts[1]))
                keys = _date_keys(value, bool(parts[3]), expand_dates)
            except (TypeError, ValueError):
                pass
        else:
            cleaned = raw.replace(" ", "").replace("\u00a0", "").replace("\u202f", "")
            if re.fullmatch(r"[+-]?\d{1,3}(?:,\d{3})+", cleaned):
                cleaned = cleaned.replace(",", "")
            else:
                cleaned = cleaned.replace(",", ".")
            keys = (("number", Decimal(cleaned)),)
        if keys is not None:
            found.append(_Number(keys, raw))
    return found


def _new_numbers(answer: str, fact_text: str, question: str) -> list[str]:
    known = set()
    for token in _tokens(fact_text + "\n" + question, expand_dates=True):
        known.update(token.keys)
    out = []
    seen = set()
    for token in _tokens(answer):
        if any(key in known for key in token.keys):
            continue
        key = token.keys[0]
        if key not in seen:
            seen.add(key)
            out.append(token.text)
    return out


def answer(root: Path, question: str, model: str | None = None) -> dict:
    """Ask a question without ever sending the facts to a non-local model."""
    if not isinstance(question, str) or not question.strip():
        raise AskError(t("error.ask_question_empty"))
    question = question.strip()
    if len(question) > QUESTION_LIMIT:
        raise AskError(t("error.ask_question_long", n=QUESTION_LIMIT))
    fact_text = facts(root)

    available = _available_models()
    chosen = _chosen_model(model, available)
    payload = {
        "model": chosen,
        "messages": [
            {"role": "system", "content": t("web.ask.system")},
            {"role": "user", "content": t("web.ask.user", facts=fact_text, question=question)},
        ],
        "stream": False,
        "options": {"temperature": 0.2, "num_ctx": 8192},
    }
    # The list can change while facts are read or a person chooses a model.
    # This second check is the last network request before the chat POST.
    chosen = _chosen_model(chosen, _available_models())
    result = _request("POST", "/api/chat", payload)
    message = result.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, str):
        raise AskError(t("error.ask_bad_answer"))
    text = content.strip()
    if not text:
        raise AskError(t("error.ask_empty"))
    return {
        "text": text,
        "model": chosen,
        "facts": fact_text,
        "numbers": _new_numbers(text, fact_text, question),
    }
