"""Questions turned into calculations by Ollama, on this computer only.

The model never sees health data and never writes a word that is shown: it only
chooses (metric, measure, period, sport) among fixed lists, and answers.py
computes every figure and every judgement from the copied files.
"""

from __future__ import annotations

import http.client
import json
from datetime import date, timedelta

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
    "deep": "sommeil profond",
    "rem": "sommeil paradoxal, rêves",
    "breathing": "respiration la nuit",
    "distance": "kilomètres parcourus dans la journée, hors séance de sport",
    "calories": "calories dépensées",
    "weight": "poids sur la balance, maigrir, grossir",
    "overview": "bilan général : comment je vais, forme, fatigue, récupération, stress, résumé",
}
# What the model can also answer instead of a metric. Neither is a calculation.
HELP = "help"
NOT_MEASURED = "not_measured"
# Two months that the model names by their place; Python knows which ones they are.
_RELATIVE_MONTHS = ("this_month", "previous_month")
ANY_SPORT = "any"
# The metrics that a sport can narrow; it also chooses the days of after_sport.
_SPORT_METRICS = ("sessions", "session_time", "session_distance", "session_hr")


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


def _offered_months(months: list[str], today: date) -> list[str]:
    """The months with data and the last twelve, newest first.

    A month without data must be offered too: without it, the model picks its neighbour, and the answer is wrong.
    With it, the answer says that there is no data.
    """
    last = today.year * 12 + today.month - 1
    recent = [f"{n // 12:04d}-{n % 12 + 1:02d}" for n in range(last, max(last - 12, 11), -1)]
    return sorted({*months, *recent}, reverse=True)


def _checked_sports(sports) -> list[str]:
    if not isinstance(sports, (list, tuple)) or not all(isinstance(s, str) and s for s in sports):
        raise ValueError(t("error.request"))
    return [s for s in dict.fromkeys(sports) if s != ANY_SPORT]


def _checked_before(before, months: list[str], sports: list[str]) -> dict | None:
    """The previous question with its calculations, checked like an answer of the model; None without one."""
    if before is None:
        return None
    if not isinstance(before, dict) or set(before) != {"question", "calculations"}:
        raise ValueError(t("error.request"))
    question = _checked_question(before["question"])
    items = before["calculations"]
    if not isinstance(items, list) or not 1 <= len(items) <= 3:
        raise ValueError(t("error.request"))
    kept = []
    for item in items:
        if not isinstance(item, dict) or set(item) != {"metric", "measure", "period", "sport"}:
            raise ValueError(t("error.request"))
        item = {**item, "sport": ANY_SPORT if item["sport"] is None else item["sport"]}
        # A month without data can have been asked: its answer said so.
        asked = [item["period"]] if isinstance(item["period"], str) and _is_month(item["period"]) else []
        if not _is_choice(item, [*months, *asked], sports):
            raise ValueError(t("error.request"))
        kept.append(item)
    return {"question": question, "calculations": kept}


def _example_month(months: list[str], today: date) -> str:
    """A month for the examples that name one: neither this month nor the previous one."""
    near = (f"{today:%Y-%m}", _previous_month(today))
    return next((m for m in months if m not in near), months[0])


def _previous_month(today: date) -> str:
    return f"{today.replace(day=1) - timedelta(days=1):%Y-%m}"


def _system(months: list[str], sports: list[str], today: date) -> str:
    available = ", ".join(f"{_month_name(m, _MONTHS_FR)} {m[:4]} = {m}" for m in months)
    metrics = "\n".join(f"- {metric} : {_METRIC_HELP.get(metric, metric)}" for metric in answers.METRICS)
    return (
        "Traduisez la question d'une personne sur les données de sa montre en calculs. "
        "Ne répondez pas à la question.\n"
        f"Aujourd'hui : {today.isoformat()}. Mois disponibles : {available}.\n"
        "\n"
        "metric :\n"
        f"{metrics}\n"
        f"- {HELP} : la personne salue, remercie, ou demande ce que vous savez faire, quoi demander, comment cela marche\n"
        f"- {NOT_MEASURED} : la montre ne le sait pas (alimentation, maladie, humeur, météo, avenir, autre sujet)\n"
        "\n"
        "measure :\n"
        "- judge : assez ? trop ? bien ? normal ? inhabituel ?\n"
        "- average : moyenne, en général, d'habitude, ou une simple valeur\n"
        "- total : combien en tout\n"
        "- highest / lowest : record, le plus, le moins (long, tard, haut...)\n"
        "- compare_with_before : évolution, tendance, plus ou moins qu'avant\n"
        "- list : détail jour par jour, toutes les valeurs\n"
        "- by_weekday : quel jour de la semaine, le week-end ou la semaine\n"
        "- after_sport : effet du sport sur la nuit qui suit, dormir mieux ou moins bien quand on fait du sport\n"
        "\n"
        "period :\n"
        "- last_day : cette nuit, la nuit dernière, aujourd'hui, maintenant\n"
        "- yesterday : hier, yesterday\n"
        "- last_7_days : cette semaine, this week, en ce moment, ou quand la question ne précise rien\n"
        "- previous_7_days : la semaine dernière, last week\n"
        "- last_28_days : ces dernières semaines\n"
        "- last_90_days : ces derniers mois, ce trimestre\n"
        "- this_month / previous_month : ce mois-ci / le mois dernier, last month\n"
        "- un mois disponible, si la question le nomme\n"
        "- this_year : cette année\n"
        "- everything : record, depuis toujours, d'habitude\n"
        "\n"
        f"sport : {', '.join([ANY_SPORT, *sports])}. Le sport nommé par la question, sinon {ANY_SPORT}.\n"
        "\n"
        "Un seul calcul suffit presque toujours : une question générale est un overview, pas une liste de mesures. Deux périodes comparées = deux calculs, un par période. "
        "Une question courte comme « et en mai ? » reprend le calcul précédent et ne change que ce qu'elle nomme."
    )


def _examples(months: list[str], sports: list[str], today: date) -> list[dict]:
    """Questions with their answers. The sport they name has sessions."""
    month = _example_month(months, today)
    in_month = f"en {_month_name(month, _MONTHS_FR)}"
    in_english = f"in {_month_name(month, _MONTHS_EN)}"
    sport = sports[0] if sports else ANY_SPORT
    pairs = [
        ("Est-ce que j'ai assez d'activité ?", [("active", "judge", "last_7_days", ANY_SPORT)]),
        ("tu peux m'aider sur quoi", [(HELP, "judge", "last_7_days", ANY_SPORT)]),
        ("hey, what can I ask", [(HELP, "judge", "last_7_days", ANY_SPORT)]),
        ("Quelle a été ma nuit la plus courte ?", [("sleep", "lowest", "everything", ANY_SPORT)]),
        ("Je suis en forme en ce moment ?", [("overview", "judge", "last_7_days", ANY_SPORT)]),
        ("Combien d'heures de sport ce mois-ci ?", [("session_time", "total", "this_month", ANY_SPORT)]),
        ("je me sens épuisé, c'est normal ?", [("overview", "judge", "last_7_days", ANY_SPORT)]),
        ("Est-ce que j'ai de la fièvre ?", [(NOT_MEASURED, "judge", "last_7_days", ANY_SPORT)]),
        (f"What was my average heart rate at night {in_english}?", [("night_hr", "average", month, ANY_SPORT)]),
        ("and my calories?", [("calories", "average", month, ANY_SPORT)]),
        ("Je me couche plus tôt qu'avant ?", [("bedtime", "compare_with_before", "last_28_days", ANY_SPORT)]),
        ("J'ai pris du poids ces derniers mois ?", [("weight", "compare_with_before", "last_90_days", ANY_SPORT)]),
        ("Combien de pas hier ?", [("steps", "total", "yesterday", ANY_SPORT)]),
        ("quel jour je marche le moins", [("steps", "by_weekday", "everything", ANY_SPORT)]),
        ("Mon cœur ralentit la nuit après une séance ?", [("night_hr", "after_sport", "everything", ANY_SPORT)]),
        ("Je pèse combien ?", [("weight", "average", "last_day", ANY_SPORT)]),
        (
            f"J'ai plus marché {in_month} que le mois dernier ?",
            [("steps", "average", month, ANY_SPORT), ("steps", "average", "previous_month", ANY_SPORT)],
        ),
        (f"Ma plus longue séance de {sport.lower()} ?", [("session_time", "highest", "everything", sport)])
        if sports
        else ("Ma plus longue séance ?", [("session_time", "highest", "everything", ANY_SPORT)]),
    ]
    messages = []
    for question, calculations in pairs:
        found = [{"metric": m, "measure": a, "period": p, "sport": s} for m, a, p, s in calculations]
        messages += _exchange(question, found)
    return messages


def _exchange(question: str, calculations: list[dict]) -> list[dict]:
    content = json.dumps({"calculations": calculations}, ensure_ascii=False)
    return [{"role": "user", "content": question}, {"role": "assistant", "content": content}]


def _schema(months: list[str], sports: list[str]) -> dict:
    calculation = {
        "type": "object",
        "properties": {
            "metric": {"enum": [*answers.METRICS, HELP, NOT_MEASURED]},
            "measure": {"enum": list(answers.MEASURES)},
            "period": {"enum": [*answers.PERIODS, *_RELATIVE_MONTHS, *months]},
            "sport": {"enum": [ANY_SPORT, *sports]},
        },
        "required": ["metric", "measure", "period", "sport"],
    }
    return {
        "type": "object",
        "properties": {"calculations": {"type": "array", "minItems": 1, "maxItems": 3, "items": calculation}},
        "required": ["calculations"],
    }


def _is_choice(item: dict, months: list[str], sports: list[str]) -> bool:
    """Whether each of the four choices is in its list."""
    lists = {
        "metric": (*answers.METRICS, HELP, NOT_MEASURED),
        "measure": answers.MEASURES,
        "period": (*answers.PERIODS, *_RELATIVE_MONTHS, *months),
        "sport": (ANY_SPORT, *sports),
    }
    return all(isinstance(item.get(key), str) and item[key] in allowed for key, allowed in lists.items())


def _messages(question: str, months: list[str], sports: list[str], before: dict | None, today: date) -> list[dict]:
    return [
        {"role": "system", "content": _system(months, sports, today)},
        *_examples(months, sports, today),
        *(_exchange(before["question"], before["calculations"]) if before else []),
        {"role": "user", "content": question},
    ]


def _sent(messages: list[dict]) -> str:
    """The exact text of the messages, as sent and as shown under 'What the AI received'."""
    return json.dumps(messages, ensure_ascii=False, indent=2)


def prompt(question: str, months: list[str], sports=(), before: dict | None = None, today: date | None = None) -> str:
    """The exact text of the messages understand() would send. Sends nothing, needs no model."""
    question, months, sports = _checked_question(question), _checked_months(months), _checked_sports(sports)
    today = today or date.today()
    months = _offered_months(months, today)
    return _sent(_messages(question, months, sports, _checked_before(before, months, sports), today))


def understand(
    question: str, months: list[str], model: str | None = None, sports=(), before: dict | None = None
) -> dict:
    """Turn a question into 1 to 3 calculations, without sending any health data.

    The model only chooses among the fixed lists; answers.py computes the figures.
    `before` is the previous question with its calculations, for questions like
    "and in May?". `help` is true when the person asks what can be asked.
    """
    question, months, sports = _checked_question(question), _checked_months(months), _checked_sports(sports)
    today = date.today()
    months = _offered_months(months, today)
    messages = _messages(question, months, sports, _checked_before(before, months, sports), today)
    chosen = _chosen_model(model, _available_models())
    payload = {
        "model": chosen,
        "stream": False,
        "format": _schema(months, sports),
        "options": {"temperature": 0, "num_ctx": 8192},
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
    items = _items(content, months, sports)
    found = _calculations(items, today)
    return {
        "model": chosen,
        "calculations": found,
        "help": not found and any(item["metric"] == HELP for item in items),
        "sent": _sent(messages),
    }


def _items(content: str, months: list[str], sports: list[str]) -> list[dict]:
    """Check the answer again in Python: a model without schema support can answer anything."""
    try:
        received = json.loads(content)
    except json.JSONDecodeError:
        raise AskError(t("error.ask_bad_answer")) from None
    items = received.get("calculations") if isinstance(received, dict) else None
    if not isinstance(items, list) or not items:
        raise AskError(t("error.ask_bad_answer"))
    if not all(isinstance(item, dict) and _is_choice(item, months, sports) for item in items):
        raise AskError(t("error.ask_bad_answer"))
    return items


def _has_sport(item: dict) -> bool:
    return item["metric"] in _SPORT_METRICS or item["measure"] == "after_sport"


def _calculations(items: list[dict], today: date) -> list[dict]:
    """The calculations to do: what is not one is dropped, and each month has its real name."""
    real = {"this_month": f"{today:%Y-%m}", "previous_month": _previous_month(today)}
    found = []
    for item in items:
        if item["metric"] in (HELP, NOT_MEASURED):
            continue
        calculation = {
            "metric": item["metric"],
            "measure": item["measure"],
            "period": real.get(item["period"], item["period"]),
            "sport": item["sport"] if item["sport"] != ANY_SPORT and _has_sport(item) else None,
        }
        if calculation not in found:
            found.append(calculation)
    # "Better in November than in May?": each period is wanted, not each one against the period before it.
    compared = [c for c in found if c["measure"] == "compare_with_before"]
    for calculation in compared:
        if sum(other["metric"] == calculation["metric"] for other in compared) > 1:
            measures = answers.supported(calculation["metric"])
            calculation["measure"] = "average" if "average" in measures else "total"
    # A comparison already gives the value of the period: the same metric, sport and period are not said twice.
    compared = [{**c, "measure": None} for c in found if c["measure"] == "compare_with_before"]
    found = [c for c in found if c["measure"] == "compare_with_before" or {**c, "measure": None} not in compared]
    # Three metrics over the same time: a general question, that the overview answers better.
    if len({c["metric"] for c in found}) > 2 and len({c["period"] for c in found}) == 1:
        return [{"metric": "overview", "measure": "judge", "period": "last_7_days", "sport": None}]
    return found[:3]
