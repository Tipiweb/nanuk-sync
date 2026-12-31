"""Build the online demo of the web app: static files, invented data, no server.

    python3 tools/build_demo.py [--output site]

The real App runs over the invented devices of tools/demo.py, in each language, and
what the server would send is stored as compact JSON files. demo.js answers the
page's requests from these files, so the demo follows the app without a server.
Nothing real is read or written: the data lives in a temporary directory.
"""

import json
import os
import random
import re
import sys
import tempfile
from argparse import ArgumentParser
from datetime import date, datetime, timedelta
from importlib.resources import files
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests"), str(ROOT / "tools")]

import demo

from nanuk_sync import __version__, answers, ask, bluetooth, cli, data, heart, i18n, scale
from nanuk_sync.device import Watch
from nanuk_sync.web import App

# The sentence the Questions tab shows instead of "no AI model found". The other texts
# of the demo live in demo.js; this one is needed here, inside the stored answers.
ASK = {
    "en": "In the demo, use the menus. Asking in your own words needs an AI model on your own computer.",
    "fr": "Dans la démo, utilisez les menus. Poser une question avec vos propres mots demande un modèle d'IA "
    "sur votre propre ordinateur.",
}

CANONICAL = "https://tipiweb.github.io/nanuk-sync/"
SUMMARY = (
    "Your Polar watch on your own computer, without a Polar account and without the cloud. Demo with invented data."
)
DESCRIPTION = "Online demo of Nanuk Sync, with invented data. Nothing leaves this page."
# The policy of the header of web.py, less frame-ancestors, which browsers ignore in a page.
CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
    "img-src 'self' data:; base-uri 'none'; form-action 'none'"
)
PLAIN = re.compile(r"[A-Za-z0-9._/-]+")


def request_key(method: str, path: str, **params: str) -> str:
    """The key of a request in index.json: the method, the path, the query sorted, without `lang`.

    One rule with demo.js, which rebuilds the same key from the address it is asked.
    """
    query = "&".join(f"{name}={value}" for name, value in sorted(params.items()))
    return f"{method} {path}" + (f"?{query}" if query else "")


def file_of(key: str, lang: str | None) -> str:
    """The file that answers a request: the request as a plain path, the language as first folder.

    Letters, digits, ``-``, ``_``, ``/`` and ``.`` only. index.json gives the name to
    demo.js, which has no rule of its own.
    """
    path = key.split(" ", 1)[1].lstrip("/")
    path = path.replace("?", "/").replace("&", "/").replace("=", "-")
    if path.endswith((".gpx", ".tcx")):
        name = f"{lang}/{path}" if lang else path
    else:
        name = f"{lang}/{path}.json" if lang else f"{path}.json"
    if not PLAIN.fullmatch(name):
        raise ValueError(f"the file name of {key!r} is not plain: {name!r}")
    return name


def answer_id(metric: str, measure: str, period: str) -> str:
    """The key of one calculation inside the group file of a device and a language."""
    return f"{metric}/{measure}/{period}"


def _period_start(day: date, period: str) -> date:
    """The first day of the week (Monday) or of the month of a date, as the page computes it."""
    return day - timedelta(days=day.weekday()) if period == "week" else day.replace(day=1)


def _shift(day: date, period: str) -> date:
    """The period of the same kind one step later, as the page computes it."""
    return day + timedelta(days=7) if period == "week" else (day + timedelta(days=32)).replace(day=1)


def collect(app: App, serials: list[str], languages: list[str]) -> tuple[dict, dict[str, str]]:
    """Run the real App in each language and return what the server would send.

    The answers are {request key: {language: answer}}, where the language None means
    "the same in every language". The aliases are request keys answered with the file
    of another key: a report without a start answers with the period of today.
    """
    stored_routes = {serial: app.routes(serial) for serial in serials}
    found: dict[str, dict[str | None, object]] = {}
    aliases: dict[str, str] = {}

    def keep(key: str, lang: str | None, value) -> None:
        found.setdefault(key, {})[lang] = value

    keep(
        request_key("GET", "/api/app"),
        None,
        {
            "version": __version__,
            "languages": i18n.languages(),
            "bluetooth": False,  # a static page has no Bluetooth, whatever the machine that builds
        },
    )
    for lang in languages:
        i18n.use(lang)
        keep(request_key("GET", "/api/texts"), lang, i18n.catalog(lang))
        keep(request_key("GET", "/api/devices"), lang, app.devices())
        for serial in serials:
            base = f"/api/{serial}"
            history = app.history(serial)
            keep(request_key("GET", f"{base}/history"), lang, history)
            keep(request_key("GET", f"{base}/overview"), lang, app.overview(serial))
            keep(request_key("GET", f"{base}/home"), lang, app.home(serial))
            menu = app.ask_menu(serial)
            menu["error"] = ASK[lang]
            menu["sports"] = []  # one stored answer for each sport would be too many files
            keep(request_key("GET", f"{base}/ask"), lang, menu)
            group = {}
            for metric in answers.METRICS:
                for measure in answers.supported(metric):
                    for period in menu["periods"]:
                        choice = {"metric": metric, "measure": measure, "period": period["id"]}
                        group[answer_id(metric, measure, period["id"])] = app.answer(serial, choice)
            keep(request_key("POST", f"{base}/answer"), lang, group)
            for period in ("week", "month"):
                current = app.report(serial, {"period": [period]})
                today = current["start"]  # the period that holds today
                key = request_key("GET", f"{base}/report", period=period, start=today)
                keep(key, lang, current)
                aliases[request_key("GET", f"{base}/report", period=period)] = key
                # Every period the page can reach: from the first day with data to today.
                start = _period_start(date.fromisoformat(current["data_start"] or today), period)
                while start.isoformat() < today:
                    keep(
                        request_key("GET", f"{base}/report", period=period, start=start.isoformat()),
                        lang,
                        app.report(serial, {"period": [period], "start": [start.isoformat()]}),
                    )
                    start = _shift(start, period)
            for day in history["days"]:
                if day["sleep_minutes"] is not None:
                    night = app.night(serial, day["date"])
                    if night is not None:
                        keep(request_key("GET", f"{base}/night/{day['date']}"), lang, night)
            beat = app.heart(serial)
            keep(request_key("GET", f"{base}/heart"), lang, beat)
            for day in beat["days"]:
                keep(request_key("GET", f"{base}/heart/{day['date']}"), lang, app.heart_day(serial, day["date"]))
            keep(request_key("GET", f"{base}/start-date"), lang, app.start_date(serial))
            keep(request_key("GET", f"{base}/weight"), lang, app.weight(serial))
            keep(request_key("GET", f"{base}/sync"), lang, app.sync_state(serial))
            keep(request_key("GET", f"{base}/settings"), lang, app.settings(serial))
            keep(request_key("GET", f"{base}/routes"), lang, stored_routes[serial])
            for route in stored_routes[serial]["items"] if lang == languages[0] else ():
                number = route["number"]
                keep(request_key("GET", f"/export/{serial}/route-{number}.gpx"), None, app.export_route(serial, number))
            storage = app.storage(serial)
            storage.update(
                directory="~/.local/share/nanuk-sync",
                real=None,
                settings_backups="~/.local/state/nanuk-sync/backups",
            )
            keep(request_key("GET", f"{base}/storage"), lang, storage)
            for session in history["sessions"]:
                keep(request_key("GET", f"{base}/session/{session['id']}"), lang, app.session(serial, session["id"]))
                # The exports are most of the weight of the site and only their title changes: one language is enough.
                for fmt in ("gpx", "tcx") if lang == languages[0] else ():
                    keep(
                        request_key("GET", f"/export/{serial}/{session['id']}.{fmt}"),
                        None,
                        app.export(serial, session["id"], fmt),
                    )
    return found, aliases


def _memo(function, key=lambda *args: args):
    """Memoize a pure read: nothing writes to the copied files while the answers are collected.

    The answers are the ones the server would send; only the repeated reads are saved,
    which keeps the build quick even over the whole history of the demo.
    """
    cache = {}

    def wrapped(*args):
        notice = key(*args)
        if notice not in cache:
            cache[notice] = function(*args)
        return cache[notice]

    return wrapped


def _fingerprint(value) -> str:
    """What makes two answers equal: their JSON, or their bytes for an export."""
    return value if isinstance(value, bytes) else json.dumps(value, sort_keys=True, ensure_ascii=False)


def _write(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(value, bytes):
        path.write_bytes(value)
    else:
        path.write_text(json.dumps(value, ensure_ascii=False, separators=(",", ":")) + "\n", "utf-8")


def _index_html() -> str:
    """The real index.html, with relative addresses and the pieces the demo adds.

    Each replacement fails loudly when the text is not there, so that a change of the
    real page cannot silently produce a broken demo.
    """
    text = files("nanuk_sync").joinpath("static", "index.html").read_text("utf-8")

    def replace(old: str, new: str) -> None:
        nonlocal text
        if text.count(old) != 1:
            raise ValueError(f"index.html does not contain exactly one {old!r}: the demo cannot be built")
        text = text.replace(old, new)

    replace("<title>Nanuk Sync</title>", "<title>Nanuk Sync – demo</title>")
    replace(
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f'<link rel="canonical" href="{CANONICAL}">\n'
        f'<meta name="description" content="{DESCRIPTION}">\n'
        f'<meta http-equiv="Content-Security-Policy" content="{CSP}">\n'
        # What a message or a forum shows when someone shares the address.
        '<meta property="og:title" content="Nanuk Sync">\n'
        f'<meta property="og:description" content="{SUMMARY}">\n'
        f'<meta property="og:image" content="{CANONICAL}preview.jpg">\n'
        f'<meta property="og:url" content="{CANONICAL}">',
    )
    replace(
        '<link rel="icon" href="/icon.svg" type="image/svg+xml">',
        '<link rel="icon" href="icon.svg" type="image/svg+xml">',
    )
    replace(
        '<link rel="stylesheet" href="/app.css">',
        '<link rel="stylesheet" href="app.css">\n<link rel="stylesheet" href="demo.css">',
    )
    replace(
        '<script type="module" src="/app.js"></script>',
        '<script src="demo.js"></script>\n<script type="module" src="app.js"></script>',
    )
    return text


def write_site(output: Path, found: dict, aliases: dict[str, str]) -> None:
    """Write the answers, index.json, the page and the copies of the app's own files."""
    output.mkdir(parents=True, exist_ok=True)
    index = {}
    for key, variants in found.items():
        values = list(variants.values())
        if None in variants or len({_fingerprint(value) for value in values}) == 1:
            # The same answer in every language is stored once.
            name = file_of(key, None)
            _write(output / name, variants[None] if None in variants else values[0])
            index[key] = name
        else:
            index[key] = {}
            for lang, value in variants.items():
                name = file_of(key, lang)
                _write(output / name, value)
                index[key][lang] = name
    for alias, target in aliases.items():
        index[alias] = index[target]
    _write(output / "index.json", index)
    for name in ("app.js", "aurora.js", "arrange.js", "app.css", "icon.svg"):
        # Copied without any change, so that the demo always follows the app.
        (output / name).write_bytes(files("nanuk_sync").joinpath("static", name).read_bytes())
    for name in ("demo.js", "demo.css"):
        (output / name).write_bytes((ROOT / "tools" / "demo_site" / name).read_bytes())
    (output / "preview.jpg").write_bytes((ROOT / "docs/images/home.en.jpg").read_bytes())
    (output / "index.html").write_text(_index_html(), "utf-8")
    (output / ".nojekyll").write_bytes(b"")


def build(output: Path, days: int = demo.DAYS) -> None:
    """Build the demo in `output`, which must be absent or empty. Nothing is ever deleted."""
    if output.exists() and (not output.is_dir() or any(output.iterdir())):
        raise SystemExit(f"{output} is not an empty directory: nothing was written, choose another --output")
    languages = list(i18n.languages())
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory) / "data"
        rng = random.Random(1)
        today = datetime.now().replace(minute=0, second=0, microsecond=0)
        # The wireless device is built and dropped, as demo.py does, so that the random
        # draw — and so the weigh-ins — is the same. No real device is ever looked for.
        ports, _ = demo.devices(rng, today, days)
        with (
            mock.patch.dict(os.environ, XDG_STATE_HOME=f"{directory}/state"),
            mock.patch.object(cli, "find_ports", lambda: ports),
            mock.patch.object(bluetooth, "find_ports", list),
            mock.patch.object(cli, "open_watch", lambda port: Watch(port.path, port.hid)),
            mock.patch.object(scale, "paired", lambda: True),
            mock.patch.object(scale, "weigh", demo.weigh),
            mock.patch.object(heart, "forecaster", lambda: None),  # no forecast on the machine that builds
            mock.patch.object(ask, "models", list),  # no AI model on the machine that builds
        ):
            for port in ports:
                cli.sync_port(port, root)
            demo.weigh_ins(rng, today, root, days)
            app = App(root)
            with (
                mock.patch.object(data, "days", _memo(data.days)),
                mock.patch.object(data, "sessions", _memo(data.sessions)),
                mock.patch.object(data, "exercises", _memo(data.exercises, lambda session, lang: (session.path, lang))),
            ):
                found, aliases = collect(app, [port.serial for port in ports], languages)
    write_site(output, found, aliases)


def main() -> None:
    options = ArgumentParser(description="Build the online demo of the web app (static files, invented data)")
    options.add_argument(
        "--output", type=Path, default=Path("site"), help="the empty directory to write (default: ./site)"
    )
    args = options.parse_args()
    build(args.output)
    print(f"Built in {args.output}. Look at it with: python3 -m http.server -d {args.output}")


if __name__ == "__main__":
    main()
