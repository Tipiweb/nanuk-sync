"""Questions turned into calculations by Ollama, on this computer only.

The model never sees health data and never writes a word that is shown: it only
chooses (metric, measure, period) among fixed lists, and answers.py computes
every figure and every judgement from the copied files.
"""

from __future__ import annotations

import http.client
import json
from datetime import date

from . import answers
from .i18n import t

PORT = 11434
TIMEOUT = 300
QUESTION_LIMIT = 2000

# The prompt is not shown to people: it stays here, in French, not in the locales.
_MONTHS_FR = (
    "janvier",
    "février",
    "mars",
    "avril",
    "mai",
    "juin",
    "juillet",
    "août",
    "septembre",
    "octobre",
    "novembre",
    "décembre",
)
_MONTHS_EN = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)
# The French description of each metric in the prompt, as the prototype wrote it.
_METRIC_HELP = {
    "sleep": "durée de sommeil",
    "bedtime": "heure de coucher",
    "wake": "heure de lever",
    "interruptions": "temps éveillé la nuit",
    "night_hr": "fréquence cardiaque la nuit",
    "night_hrv": "variabilité cardiaque la nuit (VFC, récupération)",
    "steps": "pas, marche quotidienne",
    "active": "minutes actives",
    "sessions": "nombre de séances de sport",
    "session_time": "durée de sport",
    "session_distance": "distance en séance",
    "session_hr": "fréquence cardiaque en séance",
}


class AskError(ValueError):
    """An error that can be shown without a traceback."""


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


def _is_month(period: str) -> bool:
    """Whether a period id is a month, as 'YYYY-MM'."""
    return (
        len(period) == 7
        and period[4] == "-"
        and period[:4].isdigit()
        and period[5:].isdigit()
        and 1 <= int(period[5:]) <= 12
    )


def _month_name(period: str, names: tuple[str, ...]) -> str:
    return names[int(period[5:]) - 1]


def _checked_question(question) -> str:
    if not isinstance(question, str) or not question.strip():
        raise AskError(t("error.ask_question_empty"))
    question = question.strip()
    if len(question) > QUESTION_LIMIT:
        raise AskError(t("error.ask_question_long", n=QUESTION_LIMIT))
    return question


def _checked_months(months) -> list[str]:
    if not isinstance(months, (list, tuple)) or not all(isinstance(m, str) and _is_month(m) for m in months):
        raise ValueError(t("error.request"))
    return list(dict.fromkeys(months))


def _example_periods(months: list[str]) -> tuple[str, str]:
    """Two different periods for the examples that name a month: real months first."""
    slots = list(dict.fromkeys(months))[:2]
    for fallback in ("last_28_days", "this_year"):
        if len(slots) >= 2:
            break
        if fallback not in slots:
            slots.append(fallback)
    return slots[0], slots[1]


def _fr_when(period: str, months: list[str]) -> str:
    """How a French example question names a period: 'en juin', 'ces dernières semaines'."""
    if _is_month(period):
        name = _month_name(period, _MONTHS_FR)
        if sum(_month_name(m, _MONTHS_FR) == name for m in months) > 1:
            return f"en {name} {period[:4]}"  # two available months share this name
        return f"en {name}"
    names = {"last_7_days": "cette semaine", "last_28_days": "ces dernières semaines", "this_year": "cette année"}
    return names.get(period, period)


def _en_when(period: str) -> str:
    if _is_month(period):
        return f"in {_month_name(period, _MONTHS_EN)}"
    names = {"last_28_days": "over the last 28 days", "this_year": "this year"}
    return names.get(period, period)


def _system(months: list[str], today: date) -> str:
    available = ", ".join(f"{_month_name(m, _MONTHS_FR)} {m[:4]} = {m}" for m in months) or "aucun"
    metrics = "\n".join(f"- {metric} : {_METRIC_HELP.get(metric, metric)}" for metric in answers.METRICS)
    return (
        "Traduisez la question d'une personne sur les données de sa montre en calculs. "
        "Ne répondez pas à la question.\n"
        f"Aujourd'hui : {today.isoformat()}. Mois disponibles : {available}.\n"
        "\n"
        "metric :\n"
        f"{metrics}\n"
        "- not_measured : la montre ne le sait pas (poids, alimentation, maladie, humeur, météo, avenir, "
        "autre sujet)\n"
        "\n"
        "measure :\n"
        "- judge : assez ? trop ? bien ? normal ? inhabituel ?\n"
        "- average : moyenne, en général, d'habitude\n"
        "- total : combien en tout\n"
        "- highest / lowest : record, le plus, le moins (long, tard, haut...)\n"
        "- compare_with_before : évolution, plus ou moins qu'avant\n"
        "- list : détail jour par jour\n"
        "\n"
        "period :\n"
        "- last_day : cette nuit, hier, aujourd'hui\n"
        "- last_7_days : cette semaine, ou quand la question ne précise rien\n"
        "- last_28_days : ces dernières semaines\n"
        "- un mois disponible, si la question le nomme\n"
        "- this_year, everything : cette année ; record, depuis toujours\n"
        "\n"
        "Un seul calcul suffit presque toujours. Deux mois comparés = deux calculs."
    )


def _examples(months: list[str]) -> list[dict]:
    """The prototype's eight examples; the months they name are months that hold data."""
    first, second = _example_periods(months)
    before = _fr_when(second, months)
    elision = "qu'" if before.startswith("en ") else "que "
    pairs = [
        ("Est-ce que j'ai assez d'activité ?", [("active", "judge", "last_7_days")]),
        ("Quelle a été ma nuit la plus courte ?", [("sleep", "lowest", "everything")]),
        (f"Combien d'heures de sport {_fr_when(first, months)} ?", [("session_time", "total", first)]),
        ("Est-ce que j'ai de la fièvre ?", [("not_measured", "judge", "last_7_days")]),
        (f"What was my average heart rate at night {_en_when(second)}?", [("night_hr", "average", second)]),
        ("Je me couche plus tôt qu'avant ?", [("bedtime", "compare_with_before", "last_28_days")]),
        ("Combien de minutes actives aujourd'hui ?", [("active", "total", "last_day")]),
        (
            f"J'ai plus marché {_fr_when(first, months)} {elision}{before} ?",
            [("steps", "average", first), ("steps", "average", second)],
        ),
    ]
    messages = []
    for question, calculations in pairs:
        content = json.dumps(
            {"calculations": [{"metric": m, "measure": a, "period": p} for m, a, p in calculations]},
            ensure_ascii=False,
        )
        messages += [{"role": "user", "content": question}, {"role": "assistant", "content": content}]
    return messages


def _schema(months: list[str]) -> dict:
    calculation = {
        "type": "object",
        "properties": {
            "metric": {"enum": [*answers.METRICS, "not_measured"]},
            "measure": {"enum": list(answers.MEASURES)},
            "period": {"enum": [*answers.PERIODS, *months]},
        },
        "required": ["metric", "measure", "period"],
    }
    return {
        "type": "object",
        "properties": {"calculations": {"type": "array", "minItems": 1, "maxItems": 3, "items": calculation}},
        "required": ["calculations"],
    }


def _messages(question: str, months: list[str], today: date) -> list[dict]:
    return [
        {"role": "system", "content": _system(months, today)},
        *_examples(months),
        {"role": "user", "content": question},
    ]


def _sent(messages: list[dict]) -> str:
    """The exact text of the messages, as sent and as shown under 'What the AI received'."""
    return json.dumps(messages, ensure_ascii=False, indent=2)


def prompt(question: str, months: list[str], today: date | None = None) -> str:
    """The exact text of the messages understand() would send. Sends nothing, needs no model."""
    return _sent(_messages(_checked_question(question), _checked_months(months), today or date.today()))


def understand(question: str, months: list[str], model: str | None = None) -> dict:
    """Turn a question into 1 to 3 calculations, without sending any health data.

    The model only chooses among the fixed lists; answers.py computes the figures.
    """
    question = _checked_question(question)
    months = _checked_months(months)
    messages = _messages(question, months, date.today())
    chosen = _chosen_model(model, _available_models())
    payload = {
        "model": chosen,
        "stream": False,
        "format": _schema(months),
        "options": {"temperature": 0, "num_ctx": 4096},
        "messages": messages,
    }
    # The local list can change while a person chooses a model. This second
    # check is the last network request before the chat POST.
    chosen = _chosen_model(chosen, _available_models())
    payload["model"] = chosen
    result = _request("POST", "/api/chat", payload)
    message = result.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, str):
        raise AskError(t("error.ask_bad_answer"))
    if not content.strip():
        raise AskError(t("error.ask_empty"))
    return {"model": chosen, "calculations": _calculations(content, months), "sent": _sent(messages)}


def _calculations(content: str, months: list[str]) -> list[dict]:
    """Check the answer again in Python: a model without schema support can answer anything."""
    try:
        received = json.loads(content)
    except json.JSONDecodeError:
        raise AskError(t("error.ask_bad_answer")) from None
    items = received.get("calculations") if isinstance(received, dict) else None
    if not isinstance(items, list) or not items:
        raise AskError(t("error.ask_bad_answer"))
    metrics = {*answers.METRICS, "not_measured"}
    measures = set(answers.MEASURES)
    periods = {*answers.PERIODS, *months}
    found = []
    for item in items:
        if not isinstance(item, dict):
            raise AskError(t("error.ask_bad_answer"))
        metric, measure, period = item.get("metric"), item.get("measure"), item.get("period")
        if not all(isinstance(value, str) for value in (metric, measure, period)):
            raise AskError(t("error.ask_bad_answer"))
        if metric not in metrics or measure not in measures or period not in periods:
            raise AskError(t("error.ask_bad_answer"))
        if metric == "not_measured":
            continue
        calculation = {"metric": metric, "measure": measure, "period": period}
        if calculation not in found:
            found.append(calculation)
    # "Better in November than in May?": each period is wanted, not each one against the period before it.
    compared = [c for c in found if c["measure"] == "compare_with_before"]
    for calculation in compared:
        if sum(other["metric"] == calculation["metric"] for other in compared) > 1:
            measures = answers.supported(calculation["metric"])
            calculation["measure"] = "average" if "average" in measures else "total"
    return found[:3]
