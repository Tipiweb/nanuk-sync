"""Tests of neutral comparisons between recent measurements and this person's own past."""

import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, timedelta
from io import StringIO
from pathlib import Path
from unittest import mock

from nanuk_sync import cli, data, i18n, trends

END = date(2026, 6, 30)


def at(ago):
    return END - timedelta(days=ago)


def raw_value(name, value):
    if name == "bedtime":
        return trends.bedtime(data.Day(END.isoformat(), sleep_start=value))
    return value


def measured(name, ago, value):
    values = {
        "sleep": {"sleep_minutes": value},
        "bedtime": {"sleep_start": value},
        "night_hr": {"night_hr": value},
        "night_hrv": {"night_hrv": value},
        "steps": {"steps": value, "worn_minutes": 700},
    }[name]
    return data.Day(at(ago).isoformat(), **values)


def series(name, past, recent, count=14):
    """Create equal past values, oldest first, then one recent value."""
    return [measured(name, ago, past) for ago in range(count, 0, -1)] + [measured(name, 0, recent)]


def values_series(name, values, recent):
    """Different past values, oldest first, then one recent value."""
    days = [measured(name, ago, value) for ago, value in zip(range(len(values), 0, -1), values)]
    return days + [measured(name, 0, recent)]


class Base(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = Path(directory.name)
        i18n.use("en")

    def invoke_cli(self, language, days):
        out, err = StringIO(), StringIO()
        with (
            mock.patch.object(cli, "copied_dir", return_value=self.dir),
            mock.patch.object(cli.data, "days", return_value=days),
            mock.patch.object(cli.trends, "advice", return_value=[]),
            mock.patch.object(cli.trends, "stale", return_value=None),
            redirect_stdout(out),
            redirect_stderr(err),
        ):
            status = cli.main(["--dir", str(self.dir), "--lang", language, "advice"])
        return status, out.getvalue(), err.getvalue()

    def overview_json(self, language, days):
        i18n.use(language)
        with (
            mock.patch.object(trends.data, "days", return_value=days),
            mock.patch.object(trends, "advice", return_value=[]),
            mock.patch.object(trends, "stale", return_value=None),
            mock.patch.object(trends, "records", return_value={"sports": {}, "days": {}}),
        ):
            found = trends.overview(self.dir, language)
        return json.loads(json.dumps(found))


class UnusualTest(Base):
    def test_clear_outlier_each_way_for_each_measurement(self):
        cases = {
            "sleep": (420, 600, 240),
            "bedtime": ("23:30", "01:30", "21:30"),
            "night_hr": (50, 70, 30),
            "night_hrv": (60, 100, 40),
            "steps": (5000, 10000, 1000),
        }
        for name, (usual, high, low) in cases.items():
            for direction, recent in (("high", high), ("low", low)):
                with self.subTest(metric=name, direction=direction):
                    found = trends.unusual(series(name, usual, recent))
                    self.assertEqual(found["end"], END.isoformat())
                    self.assertEqual(found["judged"], [name])
                    self.assertEqual(found["few"], [])
                    self.assertEqual(len(found["items"]), 1)
                    item = found["items"][0]
                    self.assertEqual(item["metric"], name)
                    self.assertEqual(item["date"], END.isoformat())
                    self.assertEqual(item["value"], raw_value(name, recent))
                    self.assertAlmostEqual(item["usual"], raw_value(name, usual))
                    self.assertEqual(item["high"], direction == "high")
                    self.assertEqual(item["count"], 14)
                    self.assertEqual(item["since"], at(14).isoformat())

    def test_bedtime_across_midnight(self):
        cases = (
            ("23:45", "01:30", 90, -15, True, "01:30", "23:45", "later than usual"),
            ("00:15", "22:00", -120, 15, False, "22:00", "00:15", "earlier than usual"),
        )
        for usual, recent, value, middle, high, clock, usual_clock, direction in cases:
            with self.subTest(usual=usual, recent=recent):
                days = series("bedtime", usual, recent)
                item = trends.unusual(days)["items"][0]
                self.assertEqual((item["value"], item["usual"], item["high"]), (value, middle, high))
                text = trends.unusual_view(days)["items"][0]["text"]
                self.assertIn(clock, text)
                self.assertIn(usual_clock, text)
                self.assertIn(direction, text)
                self.assertIn(i18n.day_text(at(14)), text)

    def test_too_little_past(self):
        found = trends.unusual(series("sleep", 420, 600, count=13))
        self.assertEqual(found["items"], [])
        self.assertEqual(found["judged"], [])
        self.assertEqual(found["few"], [{"metric": "sleep", "count": 13, "wanted": 14}])
        text = trends.unusual_view(series("sleep", 420, 600, count=13))["few"][0]["text"]
        self.assertIn("13 earlier values", text)
        self.assertIn("14 needed", text)

    def test_counted_values_are_not_required_in_sixty_calendar_days(self):
        days = [data.Day(at(ago).isoformat(), sleep_minutes=420) for ago in range(140, 0, -10)]
        days.append(data.Day(END.isoformat(), sleep_minutes=600))
        found = trends.unusual(days)
        self.assertEqual(found["judged"], ["sleep"])
        self.assertEqual(found["items"][0]["count"], 14)
        self.assertEqual(found["items"][0]["since"], at(140).isoformat())

    def test_past_older_than_365_days(self):
        old = [measured("sleep", ago, 420) for ago in range(379, 365, -1)]
        found = trends.unusual(old + [measured("sleep", 0, 600)])
        self.assertEqual(found["few"], [{"metric": "sleep", "count": 0, "wanted": 14}])

        days = [measured("sleep", ago, 420) for ago in range(13, 0, -1)]
        days += [measured("sleep", 366, 1000), measured("sleep", 365, 420), measured("sleep", 0, 600)]
        found = trends.unusual(list(reversed(days)))
        self.assertEqual(found["few"], [])
        self.assertEqual(found["items"][0]["count"], 14)
        self.assertEqual(found["items"][0]["since"], at(365).isoformat())

    def test_small_change_for_a_very_regular_person_is_not_flagged(self):
        days = series("sleep", 420, 425)
        found = trends.unusual(days)
        self.assertEqual(found["judged"], ["sleep"])
        self.assertEqual(found["items"], [])
        self.assertIsNotNone(trends.unusual_view(days)["none"])

    def test_zero_iqr_still_uses_the_smallest_gap(self):
        for recent, wanted in ((54, 0), (56, 1)):
            with self.subTest(recent=recent):
                found = trends.unusual(series("night_hr", 50, recent))
                self.assertEqual(found["judged"], ["night_hr"])
                self.assertEqual(len(found["items"]), wanted)

    def test_seven_day_window_and_an_outlier_in_the_past(self):
        days = [measured("sleep", ago, 420) for ago in range(21, 7, -1)]
        days += [measured("sleep", 7, 600), measured("sleep", 6, 600), measured("steps", 0, 5000)]
        found = trends.unusual(days)
        self.assertEqual(found["end"], END.isoformat())
        self.assertEqual(found["judged"], ["sleep"])
        self.assertEqual(len(found["items"]), 1)
        item = found["items"][0]
        self.assertEqual(item["date"], at(6).isoformat())  # ago 7 is outside the window ending today
        self.assertEqual(item["count"], 15)  # the earlier outlier stays in this day's past
        self.assertEqual(item["since"], at(21).isoformat())

    def test_an_outlier_in_the_past_does_not_make_a_normal_value_unusual(self):
        found = trends.unusual(values_series("sleep", [600] + [420] * 13, 420))
        self.assertEqual(found["judged"], ["sleep"])
        self.assertEqual(found["items"], [])

    def test_a_day_not_worn_does_not_count_for_steps(self):
        days = [measured("steps", ago, 5000) for ago in range(21, 7, -1)]
        days.append(data.Day(END.isoformat(), sleep_minutes=420, steps=20000, worn_minutes=30))
        found = trends.unusual(days)
        self.assertEqual(found["end"], END.isoformat())
        self.assertNotIn("steps", found["judged"])
        self.assertNotIn("steps", {entry["metric"] for entry in found["few"]})
        self.assertEqual(found["items"], [])

    def test_active_is_not_a_measurement(self):
        days = [data.Day(at(ago).isoformat(), moderate_minutes=10, worn_minutes=700) for ago in range(14, -1, -1)]
        self.assertEqual(trends.unusual(days), {"end": None, "items": [], "judged": [], "few": []})

    def test_hrv_zero_or_none_is_missing(self):
        for invalid in (0, None):
            for placement in ("past", "recent"):
                with self.subTest(invalid=invalid, placement=placement):
                    if placement == "past":
                        days = [measured("night_hrv", ago, 60) for ago in range(13, 0, -1)]
                        days += [measured("night_hrv", 14, invalid), measured("night_hrv", 0, 100)]
                        found = trends.unusual(days)
                        self.assertEqual(found["end"], END.isoformat())
                    else:
                        found = trends.unusual(series("night_hrv", 60, invalid))
                        self.assertEqual(found["end"], at(1).isoformat())
                    self.assertEqual(found["items"], [])
                    self.assertEqual(found["judged"], [])
                    self.assertEqual(found["few"], [{"metric": "night_hrv", "count": 13, "wanted": 14}])

    def test_empty_list(self):
        self.assertEqual(trends.unusual([]), {"end": None, "items": [], "judged": [], "few": []})

    def test_hand_computed_quartiles_and_strict_fence(self):
        values = list(range(40, 68, 2))  # 40, 42, ..., 66
        # Inclusive quartiles: q1=46.5, median=53, q3=59.5, IQR=13.
        # The fences are 27 and 79. At 79 the value is not strictly outside; at 80 it is.
        found = trends.unusual(values_series("night_hr", values, 80))
        self.assertEqual(
            found["items"],
            [
                {
                    "metric": "night_hr",
                    "date": END.isoformat(),
                    "value": 80,
                    "usual": 53,
                    "high": True,
                    "count": 14,
                    "since": at(14).isoformat(),
                }
            ],
        )
        found = trends.unusual(values_series("night_hr", values, 79))
        self.assertEqual(found["judged"], ["night_hr"])
        self.assertEqual(found["items"], [])

    def test_only_the_last_sixty_past_values_are_used(self):
        days = [measured("night_hr", ago, 1000 if ago == 61 else 50) for ago in range(61, 0, -1)]
        days.append(measured("night_hr", 0, 60))
        item = trends.unusual(days)["items"][0]
        self.assertEqual(item["count"], 60)
        self.assertEqual(item["since"], at(60).isoformat())
        self.assertEqual(item["usual"], 50)

    def test_items_are_newest_first(self):
        days = []
        for ago in range(15, -1, -1):
            values = {}
            if 2 <= ago <= 15:
                values["sleep_minutes"] = 420
            elif ago == 1:
                values["sleep_minutes"] = 600
            if 1 <= ago <= 14:
                values["night_hr"] = 50
            elif ago == 0:
                values["night_hr"] = 70
            days.append(data.Day(at(ago).isoformat(), **values))
        found = trends.unusual(days)
        self.assertEqual([item["date"] for item in found["items"]], [END.isoformat(), at(1).isoformat()])
        self.assertEqual([item["metric"] for item in found["items"]], ["night_hr", "sleep"])

    def test_averages_do_not_gain_bedtime(self):
        days = [data.Day(at(ago).isoformat(), sleep_minutes=420, sleep_start="23:30") for ago in range(14, -1, -1)]
        self.assertEqual(set(trends.averages(days)), {"sleep"})


class UnusualDisplayTest(Base):
    def test_cli_output_in_both_languages(self):
        cases = {
            "en": ("Unusual for you", "higher than usual", "not a medical opinion"),
            "fr": (
                "Inhabituel pour vous",
                "au-dessus de votre habitude",
                "pas un avis médical",
            ),
        }
        for language, (title, direction, note) in cases.items():
            with self.subTest(language=language):
                status, out, err = self.invoke_cli(language, series("sleep", 420, 600))
                self.assertEqual((status, err), (0, ""))
                self.assertIn(title, out)
                self.assertIn("10 h 00", out)
                self.assertIn("7 h 00", out)
                self.assertIn(direction, out)
                self.assertIn("14 values" if language == "en" else "14 valeurs", out)
                self.assertIn(i18n.day_text(at(14)), out)
                self.assertIn(note, out)

    def test_cli_keeps_the_existing_no_advice_case(self):
        status, out, err = self.invoke_cli("en", [])
        self.assertEqual((status, err), (0, ""))
        self.assertEqual(out, "not enough data yet\n")

    def test_overview_json_in_both_languages(self):
        cases = {
            "en": ("Unusual for you", "higher than usual", "neither good nor bad"),
            "fr": (
                "Inhabituel pour vous",
                "au-dessus de votre habitude",
                "ni bonne ni mauvaise",
            ),
        }
        for language, (title, direction, note) in cases.items():
            with self.subTest(language=language):
                found = self.overview_json(language, series("sleep", 420, 600))
                unusual = found["unusual"]
                self.assertEqual(unusual["title"], title)
                self.assertEqual(unusual["end"], END.isoformat())
                self.assertEqual(unusual["judged"], ["sleep"])
                self.assertEqual(len(unusual["items"]), 1)
                text = unusual["items"][0]["text"]
                self.assertIn(direction, text)
                self.assertIn("10 h 00", text)
                self.assertIn("7 h 00", text)
                self.assertIn(i18n.day_text(at(14)), text)
                self.assertIn(note, unusual["note"])

    def test_web_card_uses_text_content_and_server_sentences(self):
        script = Path(trends.__file__).parent.joinpath("static/app.js").read_text("utf-8")
        start = script.index("  const unusual = found.unusual;")
        end = script.index("  const { sports, days } = found.records;", start)
        block = script[start:end]
        self.assertIn("item => item.text", block)
        self.assertIn("entry => entry.text", block)
        self.assertIn("textContent: text", block)
        self.assertIn("textContent: unusual.title", block)
        self.assertIn("textContent: unusual.note", block)
        self.assertNotIn("innerHTML", block)


if __name__ == "__main__":
    unittest.main()
