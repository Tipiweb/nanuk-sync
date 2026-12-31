"""Tests of the online demo: the built site answers every request of the page. Invented data only."""

import json
import re
import sys
import tempfile
import unittest
from datetime import date, timedelta
from importlib.resources import files
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests"), str(ROOT / "tools")]

import build_demo

DAYS = 10  # fewer days than the real demo: the test must stay quick
COPIED = ("app.js", "aurora.js", "arrange.js", "app.css", "icon.svg")  # copied without any change


def period_start(day: date, period: str) -> date:
    """The first day of the week (Monday) or of the month of a date, as app.js computes it."""
    return day - timedelta(days=day.weekday()) if period == "week" else day.replace(day=1)


def shift(day: date, period: str) -> date:
    """The period of the same kind one step later, as app.js computes it."""
    return day + timedelta(days=7) if period == "week" else (day + timedelta(days=32)).replace(day=1)


class DemoSiteTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.site = Path(cls.tmp.name) / "site"
        build_demo.build(cls.site, days=DAYS)
        cls.index = json.loads((cls.site / "index.json").read_text("utf-8"))

    def read(self, name: str) -> str:
        return (self.site / name).read_text("utf-8")

    def answer(self, key: str, lang: str = "en"):
        """The stored answer of a request, in one language."""
        entry = self.index[key]
        return json.loads(self.read(entry if isinstance(entry, str) else entry[lang]))

    def serials(self) -> list[str]:
        return sorted({key.split("/")[2] for key in self.index if re.fullmatch(r"GET /api/[^/]+/history", key)})

    def test_every_request_of_the_page_has_its_file(self):
        self.assertEqual(self.serials(), ["DEMO0001", "DEMO0002"])
        for serial in self.serials():
            history = self.answer(f"GET /api/{serial}/history")
            menu = self.answer(f"GET /api/{serial}/ask")
            heart = self.answer(f"GET /api/{serial}/heart")
            today = date.fromisoformat(self.answer(f"GET /api/{serial}/home")["today"])
            expected = {
                "GET /api/app",
                "GET /api/texts",
                "GET /api/devices",
                f"GET /api/{serial}/history",
                f"GET /api/{serial}/overview",
                f"GET /api/{serial}/home",
                f"GET /api/{serial}/ask",
                f"GET /api/{serial}/heart",
                f"GET /api/{serial}/start-date",
                f"GET /api/{serial}/weight",
                f"GET /api/{serial}/sync",
                f"GET /api/{serial}/settings",
                f"GET /api/{serial}/storage",
                f"POST /api/{serial}/answer",
            }
            # The nights and the heart days the page can ask for.
            for day in history["days"]:
                if day["sleep_minutes"] is not None:
                    expected.add(f"GET /api/{serial}/night/{day['date']}")
            for day in heart["days"]:
                expected.add(f"GET /api/{serial}/heart/{day['date']}")
            # The sessions and their exports.
            for session in history["sessions"]:
                expected.add(f"GET /api/{serial}/session/{session['id']}")
                for fmt in ("gpx", "tcx"):
                    expected.add(f"GET /export/{serial}/{session['id']}.{fmt}")
            # The reports: week and month, from the first day with data to today, and without a start.
            first = min([d["date"] for d in history["days"]] + [s["start"][:10] for s in history["sessions"]])
            for period in ("week", "month"):
                expected.add(f"GET /api/{serial}/report?period={period}")
                start, end = period_start(date.fromisoformat(first), period), period_start(today, period)
                while start <= end:
                    expected.add(f"GET /api/{serial}/report?period={period}&start={start.isoformat()}")
                    start = shift(start, period)
            for key in expected:
                with self.subTest(key=key):
                    self.assertIn(key, self.index)
            # Every calculation the menus can ask for is in the group file of the device.
            group = self.answer(f"POST /api/{serial}/answer")
            combos = {
                build_demo.answer_id(metric, measure, period["id"])
                for metric, measures in menu["supported"].items()
                for measure in measures
                for period in menu["periods"]
            }
            self.assertEqual(set(group), combos)

    def test_no_absolute_path_remains(self):
        # Files in COPIED are unchanged: the "/api" strings of app.js are request keys that
        # demo.js answers, not addresses. Every other file must be relative.
        machine = (str(ROOT), str(Path.home()), tempfile.gettempdir())
        for path in sorted(self.site.rglob("*")):
            if not path.is_file() or path.name in COPIED:
                continue
            text = path.read_text("utf-8", errors="replace")
            with self.subTest(file=str(path.relative_to(self.site))):
                self.assertNotIn('"/api', text)
                self.assertNotIn('"/app.js', text)
                for prefix in machine:
                    self.assertNotIn(prefix, text)
        html = self.read("index.html")
        self.assertIsNone(re.search(r'(?:href|src|action)="/', html))

    def test_the_two_languages_differ_where_they_must(self):
        history = self.answer("GET /api/DEMO0001/history")
        session = history["sessions"][0]["id"]
        night = next(d["date"] for d in history["days"] if d["sleep_minutes"] is not None)
        beat = self.answer("GET /api/DEMO0001/heart")["days"][0]["date"]
        differing = [
            "GET /api/texts",
            "GET /api/DEMO0001/history",
            "GET /api/DEMO0001/overview",
            "GET /api/DEMO0001/home",
            "GET /api/DEMO0001/ask",
            "POST /api/DEMO0001/answer",
            f"GET /api/DEMO0001/session/{session}",
        ]
        for key in differing:
            with self.subTest(key=key):
                entry = self.index[key]
                self.assertIsInstance(entry, dict)
                self.assertNotEqual(self.read(entry["en"]), self.read(entry["fr"]))
        # The same answer in every language is stored once.
        same = [
            "GET /api/app",
            "GET /api/devices",
            "GET /api/DEMO0001/heart",
            f"GET /api/DEMO0001/heart/{beat}",
            f"GET /api/DEMO0001/night/{night}",
            "GET /api/DEMO0001/start-date",
            "GET /api/DEMO0001/weight",
            "GET /api/DEMO0001/sync",
            "GET /api/DEMO0001/settings",
            "GET /api/DEMO0001/storage",
            f"GET /export/DEMO0001/{session}.gpx",
            f"GET /export/DEMO0001/{session}.tcx",
        ]
        for key in same:
            with self.subTest(key=key):
                self.assertIsInstance(self.index[key], str)

    def test_demo_settings_are_live(self):
        for serial in self.serials():
            with self.subTest(serial=serial):
                found = self.answer(f"GET /api/{serial}/settings")
                self.assertEqual(set(found), {"live", "date", "items"})
                self.assertTrue(found["live"])
                self.assertIsNone(found["date"])
                values = {item["key"]: item["value"] for item in found["items"]}
                self.assertEqual(values["alarm.time"], "06:00")

    def test_storage_uses_invented_paths(self):
        for serial in self.serials():
            with self.subTest(serial=serial):
                found = self.answer(f"GET /api/{serial}/storage")
                self.assertEqual(found["directory"], "~/.local/share/nanuk-sync")
                self.assertIsNone(found["real"])
                self.assertEqual(found["settings_backups"], "~/.local/state/nanuk-sync/backups")
                published = json.dumps(found)
                for prefix in (str(ROOT), str(Path.home()), tempfile.gettempdir()):
                    self.assertNotIn(prefix, published)

    def test_only_demo_serial_numbers(self):
        serials = set()
        for key in self.index:
            for pattern in (r"(?:GET|POST) /api/([^/]+)/", r"GET /export/([^/]+)/"):
                match = re.match(pattern, key)
                if match:
                    serials.add(match[1])
        self.assertEqual(serials, {"DEMO0001", "DEMO0002"})
        for item in self.answer("GET /api/devices"):
            self.assertTrue(item["serial"].startswith("DEMO"))
        for path in self.site.rglob("*"):
            if path.is_file() and path.name not in COPIED:
                self.assertNotIn("DEMO0003", path.read_text("utf-8", errors="replace"))  # the wireless one

    def test_every_index_entry_exists_and_is_valid(self):
        for key, entry in self.index.items():
            names = [entry] if isinstance(entry, str) else list(entry.values())
            for name in names:
                with self.subTest(key=key, name=name):
                    self.assertFalse(name.startswith("/"))
                    self.assertIsNotNone(re.fullmatch(r"[A-Za-z0-9._/-]+", name))
                    path = self.site / name
                    self.assertTrue(path.is_file(), f"{name} is missing")
                    if name.endswith(".json"):
                        json.loads(path.read_text("utf-8"))
                    else:
                        self.assertTrue(name.endswith((".gpx", ".tcx")))
                        self.assertTrue(path.read_bytes().startswith(b"<?xml"))

    def test_the_build_refuses_a_non_empty_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "site"
            target.mkdir()
            kept = target / "keep.txt"
            kept.write_text("do not delete me", "utf-8")
            with self.assertRaises(SystemExit):
                build_demo.build(target, days=DAYS)
            self.assertEqual(kept.read_text("utf-8"), "do not delete me")
            self.assertEqual(list(target.iterdir()), [kept])

    def test_index_html_loads_demo_js_before_app_js(self):
        html = self.read("index.html")
        demo = html.index('<script src="demo.js"></script>')
        app = html.index('<script type="module" src="app.js"></script>')
        self.assertLess(demo, app)
        self.assertIn("<title>Nanuk Sync – demo</title>", html)
        self.assertIn(f'<link rel="canonical" href="{build_demo.CANONICAL}">', html)
        self.assertIn('<meta name="description" content="', html)
        self.assertIn('http-equiv="Content-Security-Policy"', html)
        self.assertIn('<link rel="stylesheet" href="demo.css">', html)
        self.assertEqual((self.site / ".nojekyll").read_bytes(), b"")
        for name in COPIED:
            expected = files("nanuk_sync").joinpath("static", name).read_bytes()
            self.assertEqual((self.site / name).read_bytes(), expected)
        self.assertEqual((self.site / "demo.js").read_bytes(), (ROOT / "tools/demo_site/demo.js").read_bytes())
        self.assertEqual((self.site / "demo.css").read_bytes(), (ROOT / "tools/demo_site/demo.css").read_bytes())

    def test_demo_js_texts_have_the_same_keys_in_both_languages(self):
        source = self.read("demo.js")
        block = source.split("const TEXTS = {", 1)[1].split("\n  };", 1)[0]
        keys = {}
        for lang in re.findall(r"^    (\w+): \{$", block, re.MULTILINE):
            inner = block.split(f"    {lang}: {{\n", 1)[1].split("\n    },", 1)[0]
            keys[lang] = set(re.findall(r"^      (\w+):", inner, re.MULTILINE))
        self.assertEqual(set(keys), {"en", "fr"})
        self.assertEqual(keys["en"], keys["fr"])
        self.assertTrue(keys["en"])


if __name__ == "__main__":
    unittest.main()
