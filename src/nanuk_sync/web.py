"""Local web app. Listens on 127.0.0.1 only and loads nothing from the internet."""

from __future__ import annotations

import hmac
import json
import re
import secrets
import threading
import webbrowser
from dataclasses import asdict
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from . import __version__, cli, data, i18n, settings, wire
from .device import DeviceError
from .export import FORMATS
from .i18n import t
from .sync import pull

STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
}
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
                        clock = watch.clock()
                        item["read_only"] = watch.read_only
                        item["battery"] = watch.battery()
                        item["clock"] = clock and clock.isoformat()
                except (DeviceError, wire.WireError) as e:
                    item["error"] = cli.explain(e)
            out.append(item)
        return out

    def sync(self, serial: str) -> dict:
        port = cli.choose_port(serial)
        with self.lock, cli.open_watch(port) as watch:
            report = pull(watch, data.device_dir(self.root, port.serial))
            drift = cli.fix_clock(watch)
        return {"copied": len(report.copied), "drift": None if drift is None else round(drift)}

    def settings(self, serial: str) -> dict:
        with self.lock, cli.open_watch(cli.choose_port(serial)) as watch:
            values = settings.read_all(watch)
            read_only = watch.read_only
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
        return {"read_only": read_only, "settings": items}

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
                "title": s.name or s.sport,
            }
            for s in data.sessions(root, i18n.language())
        ]
        return {"sessions": found[::-1], "days": [asdict(d) for d in data.days(root)]}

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

    def log_message(self, *args) -> None:
        pass

    @property
    def _cookie(self) -> str:
        return f"nanuk-sync-{self.server.server_port}"

    def _send(self, status: int, body: bytes, content_type: str, **headers: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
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
        elif m := re.fullmatch(r"/api/([^/]+)/history", path):
            self._run(self.app.history, m[1])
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
        # A page from another origin cannot send this content type without a
        # CORS preflight, which this server never answers.
        if self.headers.get("Content-Type") != "application/json":
            self._error(415, t("error.request"))
            return
        try:
            size = int(self.headers.get("Content-Length", 0))
            if not 0 <= size <= 65536:
                raise ValueError
            body = json.loads(self.rfile.read(size))
        except ValueError:
            self._error(400, t("error.request"))
            return
        path = unquote(url.path)
        if m := re.fullmatch(r"/api/([^/]+)/sync", path):
            self._run(self.app.sync, m[1])
        elif m := re.fullmatch(r"/api/([^/]+)/settings", path):
            self._run(self.app.change, m[1], body)
        else:
            self._error(404, t("error.not_found"))


def make_server(app: App, http_port: int) -> ThreadingHTTPServer:
    handler = type("BoundHandler", (Handler,), {"app": app})
    server = ThreadingHTTPServer(("127.0.0.1", http_port), handler)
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
