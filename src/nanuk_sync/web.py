"""Local web app. Listens on 127.0.0.1 only and loads nothing from the internet."""

from __future__ import annotations

import hmac
import json
import re
import secrets
import shutil
import tempfile
import threading
import webbrowser
from dataclasses import asdict
from datetime import date, datetime
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path
from socketserver import TCPServer
from urllib.parse import parse_qs, unquote, urlsplit

from . import __version__, answers, ask, backup, cli, data, encryption, heart, i18n, report, settings, trends, wire
from .device import DeviceError
from .export import FORMATS
from .i18n import t
from .sync import pull

STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
}
UPLOAD_MAX = 2 << 30
COLUMNS = ("elapsed", "hr", "altitude", "speed", "lat", "lon")


class App:
    def __init__(self, root: Path):
        self.root = root
        self.token = secrets.token_urlsafe(24)
        self.lock = threading.Lock()  # one conversation with a device at a time

    def devices(self) -> list[dict]:
        """Every device that is connected or has been copied."""
        names = data.devices(self.root)
        ports = {p.serial: p for p in cli.find_ports()}
        out = []
        for serial in sorted({*names, *ports}):
            port = ports.get(serial)
            item = {"serial": serial, "name": names.get(serial) or port.product, "connected": port is not None}
            if port:
                try:
                    with self.lock, cli.open_watch(port) as watch:
                        item["battery"] = watch.battery()
                        item["clock"] = watch.clock().isoformat()
                except (DeviceError, wire.WireError) as e:
                    item["error"] = cli.explain(e)
            out.append(item)
        return out

    def sync(self, serial: str) -> dict:
        port = cli.choose_port(serial)
        with self.lock, cli.open_watch(port) as watch:
            report = pull(watch, data.device_dir(self.root, port.serial))
            drift, zone_only = cli.fix_clock(watch)
        return {"copied": len(report.copied), "drift": round(drift), "zone": zone_only}

    def settings(self, serial: str) -> list[dict]:
        with self.lock, cli.open_watch(cli.choose_port(serial)) as watch:
            values = settings.read_all(watch)
        items = [
            {
                "key": key,
                "group": settings.SETTINGS[key].group,
                "value": value,
                **settings.SETTINGS[key].kind.describe(),
            }
            for key, value in values.items()
            if value is not None
        ]
        return items

    def change(self, serial: str, changes) -> dict:
        if not isinstance(changes, dict) or not all(isinstance(v, str) for v in changes.values()):
            raise settings.SettingError(t("error.request"))
        with self.lock, cli.open_watch(cli.choose_port(serial)) as watch:
            return {"changed": [asdict(c) for c in settings.change(watch, changes)]}

    def history(self, serial: str) -> dict:
        root = data.device_dir(self.root, serial)
        found = [
            {
                "id": s.id,
                "start": s.start.isoformat(),
                "duration": s.duration,
                "distance": s.distance,
                "calories": s.calories,
                "hr_avg": s.hr_avg,
                "hr_max": s.hr_max,
                "zones": [asdict(z) for z in s.zones],
                "title": s.name or s.sport,
            }
            for s in data.sessions(root, i18n.language())
        ]
        return {"sessions": found[::-1], "days": [asdict(d) for d in data.days(root)]}

    def overview(self, serial: str) -> dict:
        return trends.overview(data.device_dir(self.root, serial), i18n.language())

    def _ask_months(self, serial: str) -> list[str]:
        """The months that hold data on this device: the only months the model may name."""
        root = data.device_dir(self.root, serial)
        ids = answers.periods(data.days(root), data.sessions(root, i18n.language()), date.today())
        return [period for period in ids if period not in answers.PERIODS]

    def ask_menu(self, serial: str) -> dict:
        """The menus of the Questions tab. The error concerns the AI only: the menus always work."""
        root = data.device_dir(self.root, serial)
        days, sessions = data.days(root), data.sessions(root, i18n.language())
        try:
            found = ask.models()
            error = t("error.ask_no_model") if not found else None
        except ask.AskError as e:
            found, error = [], str(e)
        return {
            "labels": answers.labels(),
            "supported": {metric: list(answers.supported(metric)) for metric in answers.METRICS},
            "periods": [
                {"id": period, "label": answers.period_label(period)}
                for period in answers.periods(days, sessions, date.today())
            ],
            "models": found,
            "error": error,
        }

    def ask_question(self, serial: str, change: dict) -> dict:
        if (
            not isinstance(change, dict)
            or set(change) != {"question", "model"}
            or not isinstance(change["question"], str)
            or (change["model"] is not None and not isinstance(change["model"], str))
        ):
            raise ValueError(t("error.request"))
        root = data.device_dir(self.root, serial)
        # Deliberately no app.lock: a local model must not block watch conversations.
        result = ask.understand(change["question"], self._ask_months(serial), change["model"])
        calculations = [answers.calculate(root, c["metric"], c["measure"], c["period"]) for c in result["calculations"]]
        return {"model": result["model"], "calculations": calculations, "sent": result["sent"]}

    def answer(self, serial: str, change: dict) -> dict:
        """One calculation, chosen with the menus: no AI involved."""
        if (
            not isinstance(change, dict)
            or set(change) != {"metric", "measure", "period"}
            or not all(isinstance(change[key], str) for key in ("metric", "measure", "period"))
        ):
            raise ValueError(t("error.request"))
        root = data.device_dir(self.root, serial)
        return answers.calculate(root, change["metric"], change["measure"], change["period"])

    def report(self, serial: str, query: dict) -> dict:
        root = data.device_dir(self.root, serial)
        period = query.get("period", ["week"])[0]
        if period not in ("week", "month"):
            raise ValueError(t("error.request"))
        raw = query.get("start", [""])[0]
        start = data.parse_start(raw) if raw else date.today()
        lang = i18n.language()
        return report.report(root, data.days(root), data.sessions(root, lang), period, start)

    def night(self, serial: str, day: str) -> dict | None:
        return data.night(data.device_dir(self.root, serial), day)

    def heart(self, serial: str) -> dict:
        root = data.device_dir(self.root, serial)
        return {"days": heart.days(heart.slots(root)), "expected": heart.forecaster() is not None}

    def heart_day(self, serial: str, day: str) -> dict:
        return heart.day(heart.slots(data.device_dir(self.root, serial)), data.parse_start(day))

    def heart_expected(self, serial: str, day: str) -> dict:
        return heart.expected(heart.slots(data.device_dir(self.root, serial)), data.parse_start(day))

    def start_date(self, serial: str, change=None) -> dict:
        root = data.device_dir(self.root, serial)
        if change is None:
            found = data.start_date(root)
            return {"start": found.isoformat() if found else None}
        if not isinstance(change, dict) or set(change) != {"start"}:
            raise ValueError(t("error.request"))
        value = change["start"]
        if value is not None and not isinstance(value, str):
            raise ValueError(t("error.request"))
        day = data.parse_start(value) if value is not None else None
        with self.lock:  # not during a copy
            data.set_start_date(root, day)
        return {"start": day.isoformat() if day else None}

    def restore(self, source: Path) -> dict:
        if encryption.is_encrypted(source):
            raise backup.BackupError(t("error.encrypted_web"))
        with self.lock:  # not during a copy
            return asdict(backup.restore(source, self.root))

    def _session(self, serial: str, session_id: str):
        root = data.device_dir(self.root, serial)
        lang = i18n.language()
        session = next((s for s in data.sessions(root, lang) if s.id == session_id), None)
        return session, data.exercises(session, lang) if session else []

    def session(self, serial: str, session_id: str) -> dict | None:
        session, exercises = self._session(serial, session_id)
        if session is None:
            return None
        return {
            "exercises": [
                {
                    "sport": e.sport,
                    "ascent": e.ascent,
                    "descent": e.descent,
                    "zones": [asdict(z) for z in e.zones],
                    "points": {c: [getattr(p, c) for p in e.points] for c in COLUMNS},
                }
                for e in exercises
            ]
        }

    def export(self, serial: str, session_id: str, fmt: str) -> bytes | None:
        session, exercises = self._session(serial, session_id)
        return FORMATS[fmt](session, exercises) if session else None


class Handler(BaseHTTPRequestHandler):
    app: App
    server_version = "NanukSync"
    sys_version = ""
    timeout = 60  # seconds: a client that stops answering must not hold a thread

    def log_message(self, *args) -> None:
        pass

    @property
    def _cookie(self) -> str:
        return f"nanuk-sync-{self.server.server_port}"

    def _head(self, status: int, length: int, content_type: str, **headers: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
            "img-src 'self' data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
        )
        for name, value in headers.items():
            self.send_header(name.replace("_", "-"), value)
        self.end_headers()

    def _send(self, status: int, body: bytes, content_type: str, **headers: str) -> None:
        self._head(status, len(body), content_type, **headers)
        self.wfile.write(body)

    def _json(self, value, status: int = 200) -> None:
        self._send(status, json.dumps(value).encode(), "application/json")

    def _error(self, status: int, text: str) -> None:
        self._json({"error": text}, status)

    def _allowed(self, url) -> bool:
        """Only this computer's own address, and only with the start-up token.

        The Host check stops DNS rebinding; the token stops other local users
        and other pages open in the browser.
        """
        port = self.server.server_port
        if self.headers.get("Host") not in (f"127.0.0.1:{port}", f"localhost:{port}"):
            self._error(403, t("error.request"))
            return False
        given = parse_qs(url.query).get("token", [""])[0]
        if url.path == "/" and hmac.compare_digest(given.encode(), self.app.token.encode()):
            cookie = f"{self._cookie}={self.app.token}; HttpOnly; SameSite=Strict; Path=/"
            self._send(303, b"", "text/plain", Location="/", Set_Cookie=cookie)
            return False
        morsel = SimpleCookie(self.headers.get("Cookie", "")).get(self._cookie)
        if morsel is None or not hmac.compare_digest(morsel.value.encode(), self.app.token.encode()):
            self._error(403, t("error.token"))
            return False
        return True

    def _run(self, function, *args) -> None:
        try:
            result = function(*args)
        except (DeviceError, wire.WireError, OSError) as e:
            self._error(503, cli.explain(e))
        except ValueError as e:
            self._error(400, str(e))
        else:
            self._error(404, t("error.not_found")) if result is None else self._json(result)

    def _backup(self) -> None:
        with tempfile.TemporaryDirectory(prefix="nanuk-sync-") as directory:
            target = Path(directory) / backup.default_name(datetime.now())
            try:
                with self.app.lock:  # not during a copy
                    backup.create(self.app.root, target)
            except (ValueError, OSError) as e:
                self._error(400 if isinstance(e, ValueError) else 503, str(e))
                return
            name = f'attachment; filename="{target.name}"'
            with open(target, "rb") as f:
                self._head(200, target.stat().st_size, "application/zip", Content_Disposition=name)
                shutil.copyfileobj(f, self.wfile)

    def _restore(self, size: int) -> None:
        if size > UPLOAD_MAX:
            self._error(413, t("error.too_large"))
            return
        with tempfile.TemporaryDirectory(prefix="nanuk-sync-") as directory:
            source = Path(directory) / "backup.zip"
            with open(source, "wb") as f:
                while size > 0 and (chunk := self.rfile.read(min(size, 1 << 20))):
                    f.write(chunk)
                    size -= len(chunk)
            self._run(self.app.restore, source)

    def _choose_language(self, url) -> None:
        wanted = parse_qs(url.query).get("lang") or self.headers.get("Accept-Language", "").split(",")
        i18n.use(i18n.match(wanted))

    def do_GET(self) -> None:
        url = urlsplit(self.path)
        self._choose_language(url)
        if not self._allowed(url):
            return
        path = unquote(url.path)
        if url.path in STATIC:
            name, content_type = STATIC[url.path]
            self._send(200, files(__package__).joinpath("static", name).read_bytes(), content_type)
        elif url.path == "/api/app":
            self._json({"version": __version__, "languages": i18n.languages()})
        elif url.path == "/api/texts":
            self._json(i18n.catalog(i18n.language()))
        elif url.path == "/api/devices":
            self._run(self.app.devices)
        elif url.path == "/backup.zip":
            self._backup()
        elif m := re.fullmatch(r"/api/([^/]+)/history", path):
            self._run(self.app.history, m[1])
        elif m := re.fullmatch(r"/api/([^/]+)/overview", path):
            self._run(self.app.overview, m[1])
        elif m := re.fullmatch(r"/api/([^/]+)/ask", path):
            self._run(self.app.ask_menu, m[1])
        elif m := re.fullmatch(r"/api/([^/]+)/report", path):
            self._run(self.app.report, m[1], parse_qs(url.query))
        elif m := re.fullmatch(r"/api/([^/]+)/night/([\d-]+)", path):
            self._run(self.app.night, m[1], m[2])
        elif m := re.fullmatch(r"/api/([^/]+)/heart", path):
            self._run(self.app.heart, m[1])
        elif m := re.fullmatch(r"/api/([^/]+)/heart/([\d-]+)", path):
            self._run(self.app.heart_day, m[1], m[2])
        elif m := re.fullmatch(r"/api/([^/]+)/heart/([\d-]+)/expected", path):
            self._run(self.app.heart_expected, m[1], m[2])
        elif m := re.fullmatch(r"/api/([^/]+)/start-date", path):
            self._run(self.app.start_date, m[1])
        elif m := re.fullmatch(r"/api/([^/]+)/settings", path):
            self._run(self.app.settings, m[1])
        elif m := re.fullmatch(r"/api/([^/]+)/session/([\d-]+)", path):
            self._run(self.app.session, m[1], m[2])
        elif m := re.fullmatch(r"/export/([^/]+)/([\d-]+)\.(gpx|tcx)", path):
            try:
                body = self.app.export(*m.groups())
            except ValueError:
                body = None
            if body is None:
                self._error(404, t("error.not_found"))
            else:
                name = f'attachment; filename="{m[2]}.{m[3]}"'
                self._send(200, body, "application/xml", Content_Disposition=name)
        else:
            self._error(404, t("error.not_found"))

    def do_POST(self) -> None:
        url = urlsplit(self.path)
        self._choose_language(url)
        if not self._allowed(url):
            return
        # A page from another origin cannot send these content types without a
        # CORS preflight, which this server never answers.
        wanted = "application/zip" if url.path == "/api/restore" else "application/json"
        if self.headers.get("Content-Type") != wanted:
            self._error(415, t("error.request"))
            return
        try:
            size = int(self.headers.get("Content-Length", 0))
            if url.path == "/api/restore" and size >= 0:
                self._restore(size)
                return
            if not 0 <= size <= 65536:
                raise ValueError
            body = json.loads(self.rfile.read(size))
        except ValueError:
            self._error(400, t("error.request"))
            return
        path = unquote(url.path)
        if m := re.fullmatch(r"/api/([^/]+)/ask", path):
            self._run(self.app.ask_question, m[1], body)
        elif m := re.fullmatch(r"/api/([^/]+)/answer", path):
            self._run(self.app.answer, m[1], body)
        elif m := re.fullmatch(r"/api/([^/]+)/sync", path):
            self._run(self.app.sync, m[1])
        elif m := re.fullmatch(r"/api/([^/]+)/settings", path):
            self._run(self.app.change, m[1], body)
        elif m := re.fullmatch(r"/api/([^/]+)/start-date", path):
            self._run(self.app.start_date, m[1], body)
        else:
            self._error(404, t("error.not_found"))


class Server(ThreadingHTTPServer):
    def server_bind(self) -> None:
        # HTTPServer looks up the name of this computer here, which can take more
        # than half a minute on a Mac before the address is shown. We do not need it.
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


def make_server(app: App, http_port: int) -> ThreadingHTTPServer:
    handler = type("BoundHandler", (Handler,), {"app": app})
    server = Server(("127.0.0.1", http_port), handler)
    server.daemon_threads = True
    return server


def serve(root: Path, http_port: int, browser: bool) -> None:
    app = App(root)
    server = make_server(app, http_port)
    address = f"http://127.0.0.1:{server.server_port}/?token={app.token}"
    print(f"{address}\n{t('cli.stop')}", flush=True)
    if browser:
        webbrowser.open(address)
    with server:
        server.serve_forever()
