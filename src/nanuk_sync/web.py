"""Local web app. Listens on 127.0.0.1 only and loads nothing from the internet."""

from __future__ import annotations

import contextvars
import errno
import hmac
import json
import re
import secrets
import shutil
import stat
import sys
import tempfile
import threading
import time
import webbrowser
from contextlib import contextmanager
from dataclasses import asdict
from datetime import date, datetime
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path
from socketserver import TCPServer
from urllib.parse import parse_qs, unquote, urlsplit

from . import (
    __version__,
    answers,
    ask,
    backup,
    bluetooth,
    cli,
    data,
    encryption,
    heart,
    home,
    i18n,
    report,
    routes,
    running,
    scale,
    settings,
    sync,
    trends,
    weight,
    wire,
)
from .device import DeviceError, Port
from .export import FORMATS
from .i18n import t

STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/aurora.js": ("aurora.js", "text/javascript; charset=utf-8"),
    "/arrange.js": ("arrange.js", "text/javascript; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/icon.svg": ("icon.svg", "image/svg+xml"),
}
UPLOAD_MAX = 2 << 30
JSON_MAX = 65536
# Seconds that a request waits for the end of a conversation with a device. A copy can last minutes.
PATIENCE = 15
COLUMNS = ("elapsed", "hr", "altitude", "speed", "lat", "lon")


def _display_path(path: Path) -> str:
    """Write the user's home as ~ in a path shown by the API."""
    try:
        relative = path.relative_to(Path.home())
    except ValueError:
        return str(path)
    return str(Path("~") / relative)


class _Stopped(Exception):
    """Raised in the progress callback once App.stop() has been called."""


class App:
    def __init__(self, root: Path):
        self.root = root
        self.token = secrets.token_urlsafe(24)
        self.lock = threading.Lock()  # one conversation with a device at a time
        self._jobs_lock = threading.Lock()  # protects _jobs and _threads; never held while talking to a watch
        self._jobs: dict[str, dict] = {}  # the state of the last copy of each serial
        self._threads: dict[str, threading.Thread] = {}
        self._stopping = threading.Event()
        self._weigh_lock = threading.Lock()  # protects the fields below; never held while talking to the scale
        self._weigh_state: dict | None = None  # the state of the last weigh-in of the whole app
        self._weigh_serial: str | None = None  # the device it was started from
        self._weigh_thread: threading.Thread | None = None
        self._weigh_cancel: threading.Event | None = None

    @contextmanager
    def quiet(self):
        """No conversation with a device meanwhile. Say so during a long copy, rather than let the page wait."""
        if not self.lock.acquire(timeout=PATIENCE):
            raise DeviceError(t("error.copying"))
        try:
            yield
        finally:
            self.lock.release()

    def devices(self) -> list[dict]:
        """Every device that is connected, paired or has been copied."""
        names = data.devices(self.root)
        ports = {p.serial: p for p in cli.find_ports()}
        try:
            paired = {p.serial: p for p in bluetooth.find_ports()}
        except DeviceError:
            paired = {}  # another platform or no BlueZ: no Bluetooth watch, never an error for the page
        with self._jobs_lock:
            syncing = {serial for serial, state in self._jobs.items() if state["running"]}
        out = []
        for serial in sorted({*names, *ports, *paired}):
            port, ble = ports.get(serial), paired.get(serial)
            stamp = sync.last_copy(data.device_dir(self.root, serial))
            item = {
                "serial": serial,
                "name": names.get(serial) or (port or ble).product,
                "copied": serial in names,
                "connected": port is not None,
                "bluetooth": ble is not None,
                "syncing": serial in syncing,
                "routes": routes.copied_folder(data.device_dir(self.root, serial)) is not None,
                "last_copy": stamp.isoformat() if stamp else None,
            }
            if port and self.lock.acquire(blocking=False):
                # Never wait for a copy here: a first Bluetooth copy takes seven minutes.
                try:
                    with cli.open_watch(port) as watch:
                        item["battery"] = watch.battery()
                        item["clock"] = watch.clock().isoformat()
                except (DeviceError, wire.WireError) as e:
                    item["error"] = cli.explain(e)
                finally:
                    self.lock.release()
            out.append(item)
        return out

    def sync(self, serial: str, body) -> dict:
        """Start a copy in the background and answer at once with its state."""
        if (
            not isinstance(body, dict)
            or set(body) - {"bluetooth"}
            or not isinstance(body.get("bluetooth", False), bool)
        ):
            raise ValueError(t("error.request"))
        over_bluetooth = body.get("bluetooth", False)
        # Found in the request, not in the thread: an absent watch is a 503 at once.
        port = cli.choose_port(serial, over_bluetooth)
        with self._jobs_lock:
            state = self._jobs.get(serial)
            if state is not None and state["running"]:
                return dict(state)  # a copy of this serial already runs: start nothing
            state = {"running": True, "bluetooth": over_bluetooth, "files": 0, "share": None}
            self._jobs[serial] = state  # only the last copy of each serial is kept
            # The copy runs in the context of the request, so that its texts are in the request's language.
            context = contextvars.copy_context()
            thread = threading.Thread(target=context.run, args=(self._copy, serial, port, state), daemon=True)
            self._threads[serial] = thread
            thread.start()
            return dict(state)

    def sync_state(self, serial: str) -> dict:
        """The state of the last copy of this serial, or {"running": False} when there was none."""
        with self._jobs_lock:
            state = self._jobs.get(serial)
            return dict(state) if state is not None else {"running": False}

    def _copy(self, serial: str, port: Port, state: dict) -> None:
        """Copy one device in the background; every exception ends in the state, never leaving it running."""

        def progress(path: str, share: float | None) -> None:
            if self._stopping.is_set():
                raise _Stopped
            if share is None:
                return  # the folders are being listed: nothing is copied yet
            with self._jobs_lock:
                state["files"] += 1
                state["share"] = round(share, 3)

        end = {}
        try:
            with self.lock:  # one conversation with a device at a time
                if self._stopping.is_set():
                    raise _Stopped  # stop() came while this thread waited for the lock: start no copy
                report, checked, _ = cli.sync_port(port, self.root, progress=progress)
            drift, zone = checked if checked is not None else (None, None)
            end = {
                "copied": len(report.copied),
                "refused": len(report.refused),
                "drift": round(drift) if drift is not None else None,
                "zone": zone,
            }
        except _Stopped:
            pass  # the server is stopping: the copy is neither done nor failed
        except (DeviceError, wire.WireError, OSError) as e:
            end = {"error": cli.explain(e)}
        except Exception as e:  # noqa: BLE001 - the page must be told, whatever it is
            end = {"error": str(e) or type(e).__name__}
        finally:
            # Even a failure inside the handlers above must not leave the state running.
            with self._jobs_lock:
                state.update(end)
                state["running"] = False
                self._threads.pop(serial, None)

    def weight(self, serial: str) -> dict:
        """The weigh-ins of this device, whether a scale is paired, and the state of its weigh-in."""
        root = data.device_dir(self.root, serial)
        with self._weigh_lock:
            # A weight is only told on the page of its own device: another person may use the other one.
            mine = self._weigh_state is not None and self._weigh_serial == serial
            state = dict(self._weigh_state) if mine else {"running": False, "kg": None}
        return {"weights": weight.read(root), "scale": scale.paired(), "weighing": state}

    def weigh(self, serial: str, body) -> dict:
        """Start or stop the one weigh-in of the whole app, or remove one weigh-in."""
        asked = set(body) if isinstance(body, dict) else set()
        root = data.device_dir(self.root, serial)
        if asked == {"remove"} and isinstance(body["remove"], str):
            if not weight.remove(root, body["remove"]):
                raise ValueError(t("error.weight_unknown", id=body["remove"]))
            return self.weight(serial)
        if asked != {"weigh"} or not isinstance(body["weigh"], bool):
            raise ValueError(t("error.request"))
        if not body["weigh"]:
            with self._weigh_lock:
                cancel = self._weigh_cancel if self._weigh_serial == serial else None
            if cancel is not None:
                cancel.set()  # the thread ends by itself, with {"running": false, "kg": null}
            return self.weight(serial)
        with self._weigh_lock:
            state = self._weigh_state
            if state is not None and state["running"]:
                if self._weigh_serial != serial:
                    raise DeviceError(t("error.weight_busy"))
                # A weigh-in of this device already runs: start nothing.
            else:
                state = {"running": True, "kg": None}
                self._weigh_state, self._weigh_serial = state, serial
                cancel = threading.Event()
                self._weigh_cancel = cancel
                # It runs in the context of the request, so that its texts are in the request's language.
                context = contextvars.copy_context()
                thread = threading.Thread(target=context.run, args=(self._weigh_in, root, state, cancel), daemon=True)
                self._weigh_thread = thread
                thread.start()
        return self.weight(serial)

    def _weigh_in(self, root: Path, state: dict, cancel: threading.Event) -> None:
        """Wait for the scale in the background; the weight is stored here, once, even if the page is closed."""

        def stopped() -> bool:
            return self._stopping.is_set() or cancel.is_set()

        end = {}
        try:
            kg = scale.weigh(120, stopped)
            if kg is not None:
                weight.add(root, datetime.now(), kg)
                end = {"kg": kg}
            # None: nobody came, or it was stopped: the state keeps "kg": null.
        except DeviceError as e:
            end = {"error": cli.explain(e)}
        except (ValueError, OSError) as e:
            end = {"error": str(e)}
        except Exception as e:  # noqa: BLE001 - the page must be told, whatever it is
            end = {"error": str(e) or type(e).__name__}
        finally:
            # Even a failure inside the handlers above must not leave the state running.
            with self._weigh_lock:
                state.update(end)
                state["running"] = False
                self._weigh_thread = None
                self._weigh_cancel = None

    def stop(self) -> None:
        """Ask the running copies and the weigh-in to stop, then join their threads, 10 seconds at most in total."""
        self._stopping.set()
        deadline = time.monotonic() + 10
        with self._jobs_lock:
            threads = list(self._threads.values())
        with self._weigh_lock:
            if self._weigh_thread is not None:
                threads.append(self._weigh_thread)
        for thread in threads:
            thread.join(max(0.0, deadline - time.monotonic()))

    def busy(self) -> bool:
        """Whether a copy or a weigh-in is still running."""
        with self._jobs_lock:
            copying = any(state["running"] for state in self._jobs.values())
        with self._weigh_lock:
            weighing = self._weigh_state is not None and self._weigh_state["running"]
        return copying or weighing

    def settings(self, serial: str) -> dict:
        root = data.device_dir(self.root, serial)
        with self._jobs_lock:
            state = self._jobs.get(serial)
            copying = state is not None and state["running"]
        plugged = any(port.serial == serial for port in cli.find_ports())
        if plugged and not copying:
            with self.quiet(), cli.open_watch(cli.choose_port(serial)) as watch:
                values = settings.read_all(watch)
            live, copied = True, None
        else:
            # A copy in progress may still be writing: local reads never take the device lock.
            values = settings.read_copy(root)
            live, copied = False, sync.last_copy(root)
            if not plugged and all(value is None for value in values.values()):
                # Keep the old error when neither a watch nor a copied setting is available.
                port = cli.choose_port(serial)
                with self.quiet(), cli.open_watch(port) as watch:
                    values = settings.read_all(watch)
                live, copied = True, None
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
        return {"live": live, "date": copied.isoformat() if copied else None, "items": items}

    def routes(self, serial: str) -> dict:
        root = data.device_dir(self.root, serial)
        with self._jobs_lock:
            state = self._jobs.get(serial)
            copying = state is not None and state["running"]
        plugged = any(port.serial == serial for port in cli.find_ports())
        supported = True
        if plugged and not copying:
            try:
                with self.quiet(), cli.open_watch(cli.choose_port(serial)) as watch:
                    found = routes.list_routes(watch)
            except routes.NoRoutesError:
                found, supported = [], False
            live, copied = True, None
        else:
            # A copy in progress may still be writing: local reads never take the device lock.
            found = routes.read_copy(root)
            live, copied = False, sync.last_copy(root)
            supported = plugged or routes.copied_folder(root) is not None
        return {
            "live": live,
            "date": copied.isoformat() if copied else None,
            "supported": supported,
            "items": [routes.outline(route) for route in found],
        }

    @staticmethod
    def _parse_route(body) -> routes.Route:
        if (
            not isinstance(body, dict)
            or set(body) != {"gpx", "name"}
            or not isinstance(body["gpx"], str)
            or (body["name"] is not None and not isinstance(body["name"], str))
        ):
            raise ValueError(t("error.request"))
        try:
            raw = body["gpx"].encode("utf-8")
            if body["name"] is not None:
                body["name"].encode("utf-8")
        except UnicodeEncodeError:
            raise ValueError(t("error.request")) from None
        return routes.parse_gpx(raw, body["name"])

    def preview_route(self, serial: str, body) -> dict:
        route = self._parse_route(body)
        return {**routes.outline(route), "original": len(route.points)}

    def add_route(self, serial: str, body) -> dict:
        route = self._parse_route(body)
        with self.quiet(), cli.open_watch(cli.choose_port(serial)) as watch:
            stored = routes.add_route(watch, route)
        return routes.outline(stored)

    def remove_route(self, serial: str, number: int, body) -> dict:
        if (
            not isinstance(body, dict)
            or set(body) != {"route_id"}
            or not isinstance(body["route_id"], int)
            or isinstance(body["route_id"], bool)
        ):
            raise ValueError(t("error.request"))
        with self.quiet(), cli.open_watch(cli.choose_port(serial)) as watch:
            route = routes.get_route(watch, number)
            if route.route_id != body["route_id"]:
                raise ValueError(t("error.route_changed"))
            removed = routes.remove_route(watch, number)
        return {
            "removed": number,
            "name": removed.name,
            "backup": _display_path(settings.backup_dir()),
        }

    def export_route(self, serial: str, number: int) -> bytes | None:
        root = data.device_dir(self.root, serial)
        if any(port.serial == serial for port in cli.find_ports()):
            try:
                with self.quiet(), cli.open_watch(cli.choose_port(serial)) as watch:
                    route = routes.get_route(watch, number)
            except (routes.NoRoutesError, routes.NoRouteError):
                return None
        else:
            route = next((route for route in routes.read_copy(root) if route.number == number), None)
            if route is None:
                return None
        return routes.to_gpx(route)

    def change(self, serial: str, changes) -> dict:
        if not isinstance(changes, dict) or not all(isinstance(v, str) for v in changes.values()):
            raise settings.SettingError(t("error.request"))
        with self.quiet(), cli.open_watch(cli.choose_port(serial)) as watch:
            return {"changed": [asdict(c) for c in settings.change(watch, changes)]}

    def storage(self, serial: str) -> dict:
        """Where this device's data is, how much there is, and the days it covers."""
        directory = self.root.absolute()
        root = data.device_dir(directory, serial)
        file_count = byte_count = 0
        for path in root.rglob("*"):
            try:
                info = path.stat(follow_symlinks=False)
            except FileNotFoundError:
                continue  # a copy can make a file vanish during the count
            if stat.S_ISREG(info.st_mode):
                file_count += 1
                byte_count += info.st_size
        days = data.days(root)
        sessions = data.sessions(root, i18n.language())
        stamps = [day.date for day in days] + [session.start.date().isoformat() for session in sessions]
        resolved = directory.resolve()
        return {
            "directory": _display_path(directory),
            "real": _display_path(resolved) if resolved != directory else None,
            "files": file_count,
            "bytes": byte_count,
            "days": len(days),
            "nights": sum(day.sleep_minutes is not None for day in days),
            "sessions": len(sessions),
            "first": min(stamps) if stamps else None,
            "last": max(stamps) if stamps else None,
            "settings_backups": _display_path(settings.backup_dir()),
        }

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

    def home(self, serial: str) -> dict:
        """The home page; no lock: it only reads the copied files."""
        return home.home(data.device_dir(self.root, serial), date.today(), i18n.language())

    def _ask_months(self, serial: str) -> list[str]:
        """The months that hold data on this device: the only months the model may name."""
        root = data.device_dir(self.root, serial)
        ids = answers.periods(data.days(root), data.sessions(root, i18n.language()), date.today())
        return [period for period in ids if period not in answers.PERIODS]

    def _ask_sports(self, serial: str) -> list[str]:
        """The sports with sessions on this device: the only ones the model may name."""
        return answers.sports(data.sessions(data.device_dir(self.root, serial), i18n.language()))

    def ask_menu(self, serial: str) -> dict:
        """The menus of the assistant. The error concerns the AI only: the menus always work."""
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
            "sports": answers.sports(sessions),
            "models": found,
            "error": error,
        }

    def ask_question(self, serial: str, change: dict) -> dict:
        if (
            not isinstance(change, dict)
            or set(change) - {"before"} != {"question", "model"}
            or not isinstance(change["question"], str)
            or (change["model"] is not None and not isinstance(change["model"], str))
        ):
            raise ValueError(t("error.request"))
        root = data.device_dir(self.root, serial)
        # Deliberately no app.lock: a local model must not block watch conversations.
        months, sports = self._ask_months(serial), self._ask_sports(serial)
        result = ask.understand(change["question"], months, change["model"], sports, change.get("before"))
        calculations = [answers.calculate(root, **choice) for choice in result["calculations"]]
        return {**result, "calculations": calculations}

    def answer(self, serial: str, change: dict) -> dict:
        """One calculation, chosen with the menus: no AI involved."""
        if (
            not isinstance(change, dict)
            or set(change) - {"sport"} != {"metric", "measure", "period"}
            or not all(isinstance(value, str) for value in change.values())
        ):
            raise ValueError(t("error.request"))
        root = data.device_dir(self.root, serial)
        return answers.calculate(root, **change)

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
        with self.quiet():
            data.set_start_date(root, day)
        return {"start": day.isoformat() if day else None}

    def restore(self, source: Path) -> dict:
        if encryption.is_encrypted(source):
            raise backup.BackupError(t("error.encrypted_web"))
        with self.quiet():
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

    def _export_route(self, serial: str, number: int) -> None:
        try:
            body = self.app.export_route(serial, number)
        except (DeviceError, wire.WireError, OSError) as e:
            self._error(503, cli.explain(e))
        except ValueError as e:
            self._error(400, str(e))
        else:
            if body is None:
                self._error(404, t("error.not_found"))
                return
            name = f'attachment; filename="route-{number}.gpx"'
            self._send(200, body, "application/xml", Content_Disposition=name)

    def _backup(self) -> None:
        with tempfile.TemporaryDirectory(prefix="nanuk-sync-") as directory:
            target = Path(directory) / backup.default_name(datetime.now())
            try:
                with self.app.quiet():
                    backup.create(self.app.root, target)
            except (ValueError, OSError, DeviceError) as e:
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
            self._json({"version": __version__, "languages": i18n.languages(), "bluetooth": sys.platform == "linux"})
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
        elif m := re.fullmatch(r"/api/([^/]+)/home", path):
            self._run(self.app.home, m[1])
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
        elif m := re.fullmatch(r"/api/([^/]+)/weight", path):
            self._run(self.app.weight, m[1])
        elif m := re.fullmatch(r"/api/([^/]+)/sync", path):
            self._run(self.app.sync_state, m[1])
        elif m := re.fullmatch(r"/api/([^/]+)/settings", path):
            self._run(self.app.settings, m[1])
        elif m := re.fullmatch(r"/api/([^/]+)/routes", path):
            self._run(self.app.routes, m[1])
        elif m := re.fullmatch(r"/api/([^/]+)/storage", path):
            self._run(self.app.storage, m[1])
        elif m := re.fullmatch(r"/api/([^/]+)/session/([\d-]+)", path):
            self._run(self.app.session, m[1], m[2])
        elif m := re.fullmatch(r"/export/([^/]+)/route-(\d+)\.gpx", path):
            self._export_route(m[1], int(m[2]))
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
        path = unquote(url.path)
        gpx_request = re.fullmatch(r"/api/[^/]+/routes(?:/preview)?", path)
        try:
            size = int(self.headers.get("Content-Length", 0))
            if url.path == "/api/restore" and size >= 0:
                self._restore(size)
                return
            limit = routes.MAX_GPX * 2 if gpx_request else JSON_MAX
            if gpx_request and size > limit:
                self.close_connection = True
                self._error(413, t("error.gpx_too_large"))
                return
            if not 0 <= size <= limit:
                raise ValueError
            body = json.loads(self.rfile.read(size))
        except ValueError:
            self._error(400, t("error.request"))
            return
        if m := re.fullmatch(r"/api/([^/]+)/ask", path):
            self._run(self.app.ask_question, m[1], body)
        elif m := re.fullmatch(r"/api/([^/]+)/answer", path):
            self._run(self.app.answer, m[1], body)
        elif m := re.fullmatch(r"/api/([^/]+)/sync", path):
            self._run(self.app.sync, m[1], body)
        elif m := re.fullmatch(r"/api/([^/]+)/routes/preview", path):
            self._run(self.app.preview_route, m[1], body)
        elif m := re.fullmatch(r"/api/([^/]+)/routes", path):
            self._run(self.app.add_route, m[1], body)
        elif m := re.fullmatch(r"/api/([^/]+)/routes/(\d+)/remove", path):
            self._run(self.app.remove_route, m[1], int(m[2]), body)
        elif m := re.fullmatch(r"/api/([^/]+)/settings", path):
            self._run(self.app.change, m[1], body)
        elif m := re.fullmatch(r"/api/([^/]+)/start-date", path):
            self._run(self.app.start_date, m[1], body)
        elif m := re.fullmatch(r"/api/([^/]+)/weight", path):
            self._run(self.app.weigh, m[1], body)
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


def already_running(root: Path, port: int, browser: bool) -> None:
    """The port is taken: open the Nanuk that runs there, or say why it cannot be used."""
    found = running.find(port)
    if found is not None and Path(found["root"]).resolve() == root.resolve():
        print(t("cli.already_running"), flush=True)
        print(found["address"], flush=True)
        if browser:
            webbrowser.open(found["address"])
        return
    if found is not None:
        raise ValueError(t("error.port_other_folder", port=port, directory=found["root"]))
    raise ValueError(t("error.port_other_program", port=port))


def serve(root: Path, http_port: int, browser: bool) -> None:
    app = App(root)
    try:
        server = make_server(app, http_port)
    except OSError as e:
        if e.errno != errno.EADDRINUSE or not http_port:
            raise  # only a taken port is concerned, and port 0 is never taken
        already_running(root, http_port, browser)
        return
    with server:
        address = f"http://127.0.0.1:{server.server_port}/?token={app.token}"
        try:
            running.write(server.server_port, address, root)
        except OSError as e:
            print(f"nanuk: {e}", file=sys.stderr)  # only the next start would miss it
        print(f"{address}\n{t('cli.stop')}", flush=True)
        if browser:
            webbrowser.open(address)
        try:
            server.serve_forever()
        finally:
            app.stop()
            running.remove(server.server_port)
