"""Tests for local-only questions, with invented data and a fake Ollama."""

import gzip
import http.client
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import StringIO
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
from fake import clock, local, packed

from nanuk_sync import ask, cli, data, i18n, wire
from nanuk_sync.web import App, make_server

SERIAL = "INVENTED-SERIAL-123"
DEVICE_NAME = "Invented Watch Name"
SESSION_NAME = "Invented secret place"
MISSING = object()


def write_device(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    content = [wire.text(7, DEVICE_NAME), wire.text(2, SERIAL)]
    (root / "DEVICE.BPB").write_bytes(wire.serialize(content))


def write_day(root: Path, on: date) -> None:
    directory = root / "U/0" / on.strftime("%Y%m%d")
    summary = directory / "DSUM"
    summary.mkdir(parents=True, exist_ok=True)
    classes = [0, 0, 670, 0, 20, 0, 10, 0]
    fields = [
        wire.message(1, [wire.uint(1, on.year)]),
        wire.uint(2, 8000),
        wire.message(7, [wire.message(n, clock(m // 60, m % 60)) for n, m in enumerate(classes, 1)]),
    ]
    (summary / "DSUM.BPB").write_bytes(wire.serialize(fields))

    night = directory / "NR"
    night.mkdir(exist_ok=True)
    (night / "NR.BPB").write_bytes(wire.serialize([wire.uint(8, 1200), wire.uint(9, 60)]))

    previous = on - timedelta(days=1)
    phases = [(0, -2), (1200, -6), (4800, -5), (22800, -3)]
    content = [
        wire.message(1, local(previous.year, previous.month, previous.day, 23, 0)),
        wire.message(2, local(on.year, on.month, on.day, 6, 40)),
        *[wire.message(5, [wire.uint(1, at), wire.uint(2, stage)]) for at, stage in phases],
    ]
    sleep = directory / "SLEEP"
    sleep.mkdir(exist_ok=True)
    (sleep / "SLEEPRES.BPB").write_bytes(wire.serialize(content))


def write_session(root: Path, on: date) -> None:
    directory = root / "U/0" / on.strftime("%Y%m%d") / "E/100000"
    exercise = directory / "00"
    exercise.mkdir(parents=True, exist_ok=True)
    start = local(on.year, on.month, on.day, 10, 0)
    length = clock(1, 2)
    (directory / "TSESS.BPB").write_bytes(
        wire.serialize(
            [
                wire.message(1, start),
                wire.message(5, length),
                wire.float32(6, 12500.0),
                wire.message(8, [wire.uint(1, 117), wire.uint(2, 130)]),
                wire.message(11, [wire.text(1, SESSION_NAME)]),
            ]
        )
    )
    (exercise / "BASE.BPB").write_bytes(
        wire.serialize(
            [
                wire.message(1, start),
                wire.message(2, length),
                wire.message(3, [wire.uint(1, 1)]),
                wire.float32(4, 12500.0),
                wire.float32(10, 123.0),
            ]
        )
    )
    translations = [
        wire.message(
            3,
            [wire.message(1, [wire.text(1, "en")]), wire.message(2, [wire.text(1, "Running")])],
        ),
        wire.message(
            3,
            [wire.message(1, [wire.text(1, "fr")]), wire.message(2, [wire.text(1, "Course à pied")])],
        ),
    ]
    sport = [wire.message(1, [wire.uint(1, 1)]), *translations]
    (exercise / "SPORT.BPB").write_bytes(wire.serialize(sport))
    route = [packed(2, [12.345678], "<d"), packed(3, [-98.765432], "<d")]
    (exercise / "ROUTE.GZB").write_bytes(gzip.compress(wire.serialize(route)))


SHOWN = [{"name": "small:latest", "size": 1_000_000_000}, {"name": "large:latest", "size": 4_000_000_000}]


def local_models() -> list[dict]:
    return [
        {"name": "small:latest", "size": 1_000_000_000, "capabilities": ["completion"]},
        {"name": "large:latest", "size": 4_000_000_000, "capabilities": ["completion", "tools"]},
    ]


class FakeOllama:
    """A loopback HTTP server; no request leaves this computer."""

    def __init__(self):
        self.requests = []
        self.tags = [
            *local_models(),
            {"name": "embed:latest", "size": 9_000_000_000, "capabilities": ["embedding"]},
            {"name": "remote:latest", "size": 8_000_000_000, "remote_host": "remote.invalid"},
            {"name": "remote-model:latest", "size": 8_000_000_000, "remote_model": "invented"},
            {"name": "tagged:cloud", "size": 8_000_000_000},
            {"name": "tagged:latest-cloud", "size": 8_000_000_000},
            {"name": "detail:latest", "size": 8_000_000_000, "details": {"tag": "cloud"}},
        ]
        self.tag_script = []
        self.chat_response = (200, {"message": {"content": "Invented answer"}})
        self.chat_delay = 0
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                owner.requests.append(("GET", self.path, None))
                if self.path != "/api/tags":
                    owner.respond(self, (404, {"error": "not found"}))
                    return
                response = owner.tag_script.pop(0) if owner.tag_script else (200, {"models": owner.tags})
                owner.respond(self, response)

            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                try:
                    body = json.loads(raw)
                except json.JSONDecodeError:
                    body = raw
                owner.requests.append(("POST", self.path, body))
                if owner.chat_delay:
                    time.sleep(owner.chat_delay)
                owner.respond(self, owner.chat_response)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True)
        self.thread.start()

    @staticmethod
    def respond(handler, response) -> None:
        status, body, *extra = response
        headers = extra[0] if extra else {}
        if body is None:
            raw = b""
        elif isinstance(body, bytes):
            raw = body
        else:
            raw = json.dumps(body).encode("utf-8")
        try:
            handler.send_response(status)
            for name, value in headers.items():
                handler.send_header(name, value)
            handler.send_header("Content-Length", str(len(raw)))
            handler.end_headers()
            if raw:
                handler.wfile.write(raw)
        except OSError:
            pass  # a short-timeout client has already gone away

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(2)

    def posts(self) -> list:
        return [request for request in self.requests if request[0] == "POST"]


class Base(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = Path(directory.name)
        self.root = self.dir / "copy" / SERIAL
        i18n.use("en")

    def make_data(self) -> None:
        write_device(self.root)
        write_day(self.root, date(2026, 11, 24))
        write_session(self.root, date(2026, 11, 24))


class FactsTest(Base):
    def test_old_data_and_days_little_worn_are_told(self):
        today = date.today()
        days = [
            data.Day((today - timedelta(days=ago)).isoformat(), steps=200, worn_minutes=worn)
            for ago, worn in ((12, 700), (11, 60), (10, None))
        ]
        with mock.patch.object(ask.data, "days", return_value=days):
            lines = ask.facts(self.root).splitlines()
        self.assertIn("Careful: this data stops 10 days ago. Nothing is known since then.", lines)
        told = ["activity incomplete" in next(line for line in lines if line.startswith(d.date + ":")) for d in days]
        self.assertEqual(told, [False, True, True])

    def test_what_is_unusual_is_told(self):
        self.make_data()
        for text in ({"items": [{"text": "Sleep was long."}], "none": None}, {"items": [], "none": "Sleep was long."}):
            with (
                self.subTest(text=text),
                mock.patch.object(ask.trends, "unusual_view", return_value={"title": "Odd", **text}),
            ):
                self.assertIn("Odd\nSleep was long.", ask.facts(self.root))

    def test_content_and_privacy(self):
        self.make_data()
        text = ask.facts(self.root)
        for expected in (
            "2026-11-24",
            "7 h 20",
            "23:00",
            "06:40",
            "20 min",
            "1 h 20",
            "5 h 00",
            "1 h 00",
            "50 bpm",
            "60 ms",
            "8,000",
            "40 min",  # a vigorous minute counts twice
            "Running",
            "1 h 02",
            "12.50 km",
            "117 bpm",
            "130 bpm",
            "123 m",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, text)
        secrets = (SERIAL, DEVICE_NAME, SESSION_NAME, "12.345678", "-98.765432", "12.35", "-98.77")
        for secret in secrets:
            with self.subTest(secret=secret):
                self.assertNotIn(secret, text)
        self.assertIn(date.today().isoformat(), text)

    def test_french_facts(self):
        self.make_data()
        i18n.use("fr")
        text = ask.facts(self.root)
        for expected in ("Résumé", "Coucher", "Lever", "Course à pied", "12,50 km", "7 h 20"):
            with self.subTest(expected=expected):
                self.assertIn(expected, text)
        self.assertNotIn(SESSION_NAME, text)
        self.assertIn("Répondez", i18n.t("web.ask.system"))
        self.assertIn("consulter", i18n.t("web.ask.system"))

    def test_no_data(self):
        with self.assertRaisesRegex(ValueError, "No copied data"):
            ask.facts(self.root)

    def test_averages_and_advice_sections(self):
        day = data.Day("2026-11-24", sleep_minutes=453)
        averages = {"sleep": {"recent": 453, "usual": 460}}
        with (
            mock.patch.object(ask.data, "days", return_value=[day]),
            mock.patch.object(ask.data, "sessions", return_value=[]),
            mock.patch.object(ask.trends, "averages", return_value=averages),
            mock.patch.object(ask.trends, "advice", return_value=[mock.Mock(text="Invented advice sentence")]),
        ):
            text = ask.facts(Path("invented"))
        self.assertIn("Sleep per night — recent average: 7 h 33; usual average: 7 h 40", text)
        self.assertIn("Invented advice sentence", text)

    def test_unknown_values_are_not_zero(self):
        self.assertEqual(ask._day_line(data.Day("2026-11-25")), "2026-11-25")
        line = ask._day_line(data.Day("2026-11-25", steps=0, night_hr=None))
        self.assertEqual(line, "2026-11-25: 0 steps; activity incomplete, watch little worn or wearing time unknown")
        self.assertNotIn("0 bpm", line)

    def test_fourteen_days_and_ten_sessions(self):
        days = [data.Day(f"2026-11-{n:02d}", steps=n) for n in range(1, 17)]
        sessions = [
            data.Session(
                id=f"invented-{n}",
                start=datetime(2025, 1, n, 10, 0),
                duration=60,
                distance=0,
                calories=0,
                hr_avg=None,
                hr_max=None,
                name=f"Secret session {n}",
                sport=f"Sport {n}",
                path=Path("invented"),
            )
            for n in range(1, 13)
        ]
        with (
            mock.patch.object(ask.data, "days", return_value=days),
            mock.patch.object(ask.data, "sessions", return_value=sessions),
            mock.patch.object(ask.trends, "averages", return_value={}),
            mock.patch.object(ask.trends, "advice", return_value=[]),
        ):
            text = ask.facts(Path("invented"))
        daily = text.split("Daily data\n", 1)[1].split("\n\n", 1)[0].splitlines()
        training = text.split("Sessions\n", 1)[1].splitlines()
        self.assertEqual(len(daily), 14)
        self.assertEqual(len(training), 10)
        self.assertTrue(daily[0].startswith("2026-11-03"))
        self.assertTrue(training[0].startswith("2025-01-03"))
        self.assertNotIn("Secret session", text)

    def test_old_days_are_dropped_first_and_disclosed(self):
        days = [data.Day(f"2026-11-{n:02d}", sleep_minutes=400 + n, steps=n) for n in range(1, 15)]
        with (
            mock.patch.object(ask.data, "days", return_value=days),
            mock.patch.object(ask.data, "sessions", return_value=[]),
            mock.patch.object(ask.trends, "averages", return_value={}),
            mock.patch.object(ask.trends, "advice", return_value=[]),
            mock.patch.object(ask, "FACTS_LIMIT", 500),
        ):
            text = ask.facts(Path("invented"))
        self.assertLessEqual(len(text), 500)
        self.assertIn("old days were left out", text)
        self.assertNotIn("2026-11-01:", text)
        self.assertIn("2026-11-14:", text)
        self.assertLess(text.count("2026-11-"), 14)

    def test_numbers_in_many_formats(self):
        fact_text = "Sleep: 7 h 33; steps: 8 000 and 9 000; ratio: 7.5; day: 2026-11-24; bedtime: 23:00"
        question = "Compare 12 and 7,5"
        cases = [
            ("7h33", []),
            ("7 h 33 and 7h33", []),
            ("7,5", []),
            ("8,000 / 8000 / 8 000", []),
            ("9,000", []),
            ("24/11", []),
            ("24/11/2026", []),
            ("24 novembre", []),
            ("24 novembre 2026", []),
            ("24 November", []),
            ("2026-11-24", []),
            ("23:00", []),
            ("12", []),
            ("1. 7h33\n2. 8,000", []),
            ("1. 42", ["42"]),
            ("1.", []),
            ("8 h 00", ["8 h 00"]),
            ("7.6 then 7,6 then 7.6", ["7.6"]),
            ("10 000 / 10,000 / 10000", ["10 000"]),
            ("25/11 and 25 novembre", ["25/11"]),
            ("2027-11-24", ["2027-11-24"]),
            ("24/11/2027", ["24/11/2027"]),
            ("22:45", ["22:45"]),
            ("42, 42, 43", ["42", "43"]),
        ]
        for answer, expected in cases:
            with self.subTest(answer=answer):
                self.assertEqual(ask._new_numbers(answer, fact_text, question), expected)

    def test_question_is_checked_before_any_request(self):
        for question, message in (("  ", "Write a question"), ("x" * 2001, "at most 2000")):
            with (
                self.subTest(message=message),
                mock.patch.object(ask, "models", side_effect=AssertionError("network")),
                self.assertRaisesRegex(ask.AskError, message),
            ):
                ask.answer(self.root, question)


class OllamaBase(Base):
    def setUp(self):
        super().setUp()
        self.make_data()
        self.fake = FakeOllama()
        self.addCleanup(self.fake.close)
        self.enterContext(mock.patch.object(ask, "PORT", self.fake.server.server_port))


class OllamaTest(OllamaBase):
    def test_models_filter_cloud_and_capabilities(self):
        found = ask.models()
        self.assertEqual(found, SHOWN)
        self.assertNotIn("cloud", " ".join(model["name"] for model in found))
        with mock.patch.object(self.fake, "tags", [{"name": "plain", "size": 12}]):
            self.assertEqual(ask.models(), [{"name": "plain", "size": 12}])

    def test_cloud_and_unknown_models_are_never_sent(self):
        refused = ("remote:latest", "remote-model:latest", "tagged:cloud", "tagged:latest-cloud", "unknown")
        for model in refused:
            with self.subTest(model=model):
                self.fake.requests.clear()
                with self.assertRaisesRegex(ask.AskError, "question was not sent"):
                    ask.answer(self.root, "How did I sleep?", model)
                self.assertEqual(self.fake.posts(), [])

    def test_model_disappears_between_list_and_question(self):
        self.fake.tag_script = [
            (200, {"models": local_models()}),
            (200, {"models": local_models()[:1]}),
        ]
        with self.assertRaisesRegex(ask.AskError, "question was not sent"):
            ask.answer(self.root, "How did I sleep?", "large:latest")
        self.assertEqual(len([r for r in self.fake.requests if r[0] == "GET"]), 2)
        self.assertEqual(self.fake.posts(), [])

    def test_answer_payload_default_model_and_result(self):
        self.fake.chat_response = (
            200,
            {"message": {"content": " You slept 7 h 20 on 2026-11-24. Unlisted 987654. "}},
        )
        result = ask.answer(self.root, "  How did I sleep?  ")
        self.assertEqual(result["model"], "large:latest")
        self.assertEqual(result["text"], "You slept 7 h 20 on 2026-11-24. Unlisted 987654.")
        self.assertEqual(result["numbers"], ["987654"])
        self.assertEqual(result["facts"], ask.facts(self.root))
        posts = self.fake.posts()
        self.assertEqual(len(posts), 1)
        self.assertEqual(posts[0][1], "/api/chat")
        payload = posts[0][2]
        self.assertEqual(payload["model"], "large:latest")
        self.assertFalse(payload["stream"])
        self.assertEqual(payload["options"], {"temperature": 0.2, "num_ctx": 8192})
        self.assertEqual([m["role"] for m in payload["messages"]], ["system", "user"])
        self.assertEqual(payload["messages"][0]["content"], i18n.t("web.ask.system"))
        self.assertIn(result["facts"], payload["messages"][1]["content"])
        self.assertIn("Question:\nHow did I sleep?", payload["messages"][1]["content"])
        self.assertNotIn("  How did I sleep?  ", payload["messages"][1]["content"])

    def test_redirect_is_not_followed(self):
        self.fake.chat_response = (302, None, {"Location": "/api/chat"})
        with self.assertRaisesRegex(ask.AskError, "302"):
            ask.answer(self.root, "How did I sleep?")
        self.assertEqual(len(self.fake.posts()), 1)
        self.fake.requests.clear()
        self.fake.tag_script = [(302, None, {"Location": "/api/tags"})]
        with self.assertRaisesRegex(ask.AskError, "302"):
            ask.models()
        self.assertEqual([r[0] for r in self.fake.requests], ["GET"])

    def test_proxy_environment_has_no_effect(self):
        environment = {"http_proxy": "http://127.0.0.1:1", "HTTP_PROXY": "http://127.0.0.1:1"}
        with mock.patch.dict(os.environ, environment):
            result = ask.answer(self.root, "How did I sleep?")
        self.assertEqual(result["text"], "Invented answer")
        self.assertEqual(len(self.fake.posts()), 1)

    def test_bad_json_empty_answer_and_500(self):
        cases = [
            ("bad json", (200, b"{bad"), "damaged"),
            ("empty body", (200, b""), "empty"),
            ("empty content", (200, {"message": {"content": "  "}}), "empty"),
            ("bad shape", (200, {}), "damaged"),
            ("status", (500, {"error": "invented"}), "500"),
        ]
        for name, response, message in cases:
            with self.subTest(case=name):
                self.fake.chat_response = response
                with self.assertRaisesRegex(ask.AskError, message):
                    ask.answer(self.root, "How did I sleep?")

    def test_timeout_is_short_when_patched(self):
        self.fake.chat_delay = 0.2
        with (
            mock.patch.object(ask, "TIMEOUT", 0.02),
            self.assertRaisesRegex(ask.AskError, "did not answer in time"),
        ):
            ask.answer(self.root, "How did I sleep?")
        self.fake.chat_delay = 0

    def test_ollama_missing_and_no_local_model(self):
        with (
            mock.patch.object(ask.http.client, "HTTPConnection", side_effect=ConnectionRefusedError),
            self.assertRaisesRegex(ask.AskError, "https://ollama.com"),
        ):
            ask.models()
        self.fake.tags = [self.fake.tags[3]]
        self.assertEqual(ask.models(), [])
        self.fake.requests.clear()
        with self.assertRaisesRegex(ask.AskError, "ollama pull NAME"):
            ask.answer(self.root, "How did I sleep?")
        self.assertEqual(self.fake.posts(), [])


class CliTest(OllamaBase):
    def invoke_cli(self, *argv, lang="en"):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(["--dir", str(self.dir / "copy"), "--lang", lang, "ask", *argv])
        return code, out.getvalue(), err.getvalue()

    def test_facts_are_exact_and_send_nothing(self):
        expected = ask.facts(self.root) + "\n"
        with (
            mock.patch.object(ask, "models", side_effect=AssertionError("network")),
            mock.patch.object(ask, "answer", side_effect=AssertionError("network")),
        ):
            code, out, err = self.invoke_cli("--facts")
        self.assertEqual((code, out, err), (0, expected, ""))
        self.assertEqual(self.fake.requests, [])

    def test_models_output(self):
        code, out, err = self.invoke_cli("--models")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("small:latest", out)
        self.assertIn("large:latest", out)
        self.assertIn("4.0 GB", out)
        self.assertNotIn("cloud", out)
        self.assertEqual(self.fake.posts(), [])

    def test_answer_output_and_joined_question(self):
        self.fake.chat_response = (200, {"message": {"content": "You slept 7 h 20. Unlisted 73."}})
        code, out, err = self.invoke_cli("--model", "small:latest", "How", "did", "I", "sleep?")
        self.assertEqual(code, 0)
        self.assertIn("Waiting for the local model", err)
        self.assertIn("You slept 7 h 20. Unlisted 73.", out)
        self.assertIn("Model: small:latest", out)
        self.assertIn("not medical advice", out)
        self.assertIn("Figures not found in the facts or the question: 73", out)
        self.assertNotIn("Traceback", err)
        payload = self.fake.posts()[0][2]
        self.assertIn("Question:\nHow did I sleep?", payload["messages"][1]["content"])

    def test_french_answer_output(self):
        self.fake.chat_response = (200, {"message": {"content": "Réponse inventée 73."}})
        code, out, err = self.invoke_cli("--model", "small:latest", "Question", lang="fr")
        self.assertEqual(code, 0)
        self.assertIn("Réflexion sur votre ordinateur", err)
        self.assertIn("Modèle : small:latest", out)
        self.assertIn("pas un avis médical", out)
        self.assertIn("ces nombres ne sont pas dans vos données : 73", out)
        payload = self.fake.posts()[0][2]
        self.assertIn("Répondez", payload["messages"][0]["content"])
        self.assertIn("Faits :", payload["messages"][1]["content"])

    def test_empty_question_has_no_traceback(self):
        code, out, err = self.invoke_cli("   ")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("Write a question first", err)
        self.assertNotIn("Traceback", err)
        self.assertEqual(self.fake.posts(), [])


class WebTest(OllamaBase):
    def setUp(self):
        super().setUp()
        self.app = App(self.dir / "copy")
        self.server = make_server(self.app, 0)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True).start()
        self.cookie = f"nanuk-sync-{self.server.server_port}={self.app.token}"

    def request(self, method, path, value=MISSING, lang="en"):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        self.addCleanup(connection.close)
        headers = {"Cookie": self.cookie, "Accept-Language": lang}
        body = None
        if value is not MISSING:
            body = json.dumps(value)
            headers["Content-Type"] = "application/json"
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        raw = response.read()
        return response.status, json.loads(raw) if raw else None

    def test_models_endpoint(self):
        status, found = self.request("GET", "/api/ask/models")
        self.assertEqual(status, 200)
        self.assertIsNone(found["error"])
        self.assertEqual(found["models"], SHOWN)
        with mock.patch.object(ask, "models", return_value=[]):
            status, found = self.request("GET", "/api/ask/models")
        self.assertEqual(status, 200)
        self.assertEqual(found["models"], [])
        self.assertIn("ollama pull NAME", found["error"])
        with mock.patch.object(ask, "models", side_effect=ask.AskError(i18n.t("error.ask_unavailable"))):
            status, found = self.request("GET", "/api/ask/models")
        self.assertEqual(status, 200)
        self.assertIn("https://ollama.com", found["error"])

    def test_answer_endpoint_and_french(self):
        self.fake.chat_response = (200, {"message": {"content": "Réponse inventée 73."}})
        status, found = self.request(
            "POST",
            f"/api/{SERIAL}/ask",
            {"question": "Comment ai-je dormi ?", "model": "small:latest"},
            lang="fr",
        )
        self.assertEqual(status, 200)
        self.assertEqual(found["text"], "Réponse inventée 73.")
        self.assertEqual(found["model"], "small:latest")
        self.assertEqual(found["numbers"], ["73"])
        self.assertIn("Résumé", found["facts"])
        payload = self.fake.posts()[0][2]
        self.assertIn("Répondez", payload["messages"][0]["content"])

    def test_wrong_bodies_give_400_and_send_nothing(self):
        bodies = [
            None,
            [],
            {"question": "missing model"},
            {"question": 3, "model": None},
            {"question": "bad model", "model": 3},
            {"question": "extra", "model": None, "extra": True},
            {"question": "", "model": None},
            {"question": "x" * 2001, "model": None},
        ]
        for body in bodies:
            with self.subTest(body=body):
                self.fake.requests.clear()
                status, found = self.request("POST", f"/api/{SERIAL}/ask", body)
                self.assertEqual(status, 400)
                self.assertIn("error", found)
                self.assertEqual(self.fake.posts(), [])

    def test_model_wait_does_not_hold_app_lock(self):
        def checking(*args):
            self.assertFalse(self.app.lock.locked())
            return {"text": "invented", "model": "small:latest", "facts": "facts", "numbers": []}

        with mock.patch.object(ask, "answer", side_effect=checking):
            found = self.app.ask_question(SERIAL, {"question": "Question", "model": "small:latest"})
        self.assertEqual(found["text"], "invented")

    def test_browser_uses_text_content_and_keeps_line_breaks(self):
        source = Path(cli.__file__).parent / "static"
        script = (source / "app.js").read_text("utf-8")
        style = (source / "app.css").read_text("utf-8")
        self.assertIn("textContent: result.text", script)
        self.assertIn("textContent: result.facts", script)
        self.assertIn("textContent: found.error", script)
        self.assertNotIn("innerHTML", script)
        self.assertIn("mine !== request || serial !== askedSerial || current !== askedTab", script)
        self.assertIn(".ask-answer, .ask-facts { white-space: pre-wrap;", style)


if __name__ == "__main__":
    unittest.main()
