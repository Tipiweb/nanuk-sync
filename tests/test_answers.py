"""Tests of the answers engine: three choices, computed sentences, both languages.

All data is invented. Nothing here runs a model, a network call or a command.
"""

import json
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))

from nanuk_sync import answers, data, i18n, trends, weight

TODAY = date(2026, 3, 10)


def day(iso, **values):
    return data.Day(iso, **values)


def night(iso, minutes=440, start="23:00", end="06:20", awake=20, deep=60, hr=None, hrv=None, rem=None, breathing=None):
    """A day whose night, ended on this day, lasted the given minutes."""
    return day(
        iso,
        sleep_minutes=minutes,
        awake_minutes=awake,
        sleep_start=start,
        sleep_end=end,
        deep_minutes=deep,
        rem_minutes=rem,
        night_hr=hr,
        night_hrv=hrv,
        night_breathing=breathing,
    )


def session(on, minutes=60, distance=10000.0, hr=140, sport="Running", name="Secret Loop", seq=0):
    """One invented session; its name must never appear in an answer."""
    return data.Session(
        id=f"{on.strftime('%Y%m%d')}-{seq}",
        start=datetime(on.year, on.month, on.day, 10, 0),
        duration=minutes * 60.0,
        distance=distance,
        calories=300,
        hr_avg=hr,
        hr_max=160,
        name=name,
        sport=sport,
        path=Path("/nowhere"),
    )


def weigh_in(iso, kg, at="12:00:00"):
    """One invented weigh-in, with the shape returned by weight.read()."""
    stamp = f"{iso.replace('-', '')}T{at.replace(':', '')}"
    return {"id": stamp, "time": f"{iso}T{at}", "kg": kg}


def weekday_nights():
    """Four of each weekday, with a different invented average for each."""
    values = (480, 420, 440, 460, 500, 520, 540)  # Monday to Sunday
    start = date(2026, 2, 11)
    return [night((on := start + timedelta(days=n)).isoformat(), minutes=values[on.weekday()]) for n in range(28)]


def overview_days():
    """Seven recent nights of 7 h 12, after 28 nights of 7 h 25."""
    start = date(2026, 2, 4)
    return [
        night((on := start + timedelta(days=n)).isoformat(), minutes=432 if on >= date(2026, 3, 4) else 445)
        for n in range(35)
    ]


def sport_nights():
    """Five Sunday sessions, their Monday nights, and five other Tuesday nights."""
    sundays = [date(2026, 2, 1) + timedelta(days=7 * n) for n in range(5)]
    days = [night((on + timedelta(days=1)).isoformat(), minutes=480) for on in sundays]
    days += [night((on + timedelta(days=2)).isoformat(), minutes=400) for on in sundays]
    sessions = [session(on, seq=n) for n, on in enumerate(sundays)]
    return sorted(days, key=lambda d: d.date), sessions


class Base(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = Path(directory.name)
        i18n.use("en")
        # The expected sentences below hold ISO dates; DateTest checks the readable ones.
        self.enterContext(mock.patch.object(i18n, "day_text", date.isoformat))

    def calculate(self, metric, measure, period, days=(), sessions=(), today=TODAY, sport=None, weigh_ins=()):
        with (
            mock.patch.object(data, "days", return_value=list(days)),
            mock.patch.object(data, "sessions", return_value=list(sessions)),
            mock.patch.object(weight, "read", return_value=list(weigh_ins)),
        ):
            return answers.calculate(self.dir, metric, measure, period, today, sport)

    def texts(self, found):
        return [item["text"] for item in found["items"]]


class InterfaceTest(Base):
    def test_constants(self):
        self.assertEqual(
            answers.METRICS,
            (
                "sleep",
                "bedtime",
                "wake",
                "interruptions",
                "night_hr",
                "night_hrv",
                "steps",
                "active",
                "sessions",
                "session_time",
                "session_distance",
                "session_hr",
                "deep",
                "rem",
                "breathing",
                "distance",
                "calories",
                "weight",
                "overview",
            ),
        )
        self.assertEqual(
            answers.MEASURES,
            (
                "judge",
                "average",
                "total",
                "highest",
                "lowest",
                "compare_with_before",
                "list",
                "by_weekday",
                "after_sport",
            ),
        )
        self.assertEqual(
            answers.PERIODS,
            (
                "last_day",
                "yesterday",
                "last_7_days",
                "previous_7_days",
                "last_28_days",
                "last_90_days",
                "this_year",
                "everything",
            ),
        )

    def test_supported(self):
        self.assertEqual(
            answers.supported("sleep"),
            (
                "judge",
                "average",
                "total",
                "highest",
                "lowest",
                "compare_with_before",
                "list",
                "by_weekday",
                "after_sport",
            ),
        )
        self.assertEqual(answers.supported("sessions"), ("judge", "total", "compare_with_before", "list", "by_weekday"))
        self.assertEqual(answers.supported("overview"), ("judge",))
        self.assertNotIn("judge", answers.supported("weight"))
        for metric in ("wake", "session_distance", "session_hr"):
            with self.subTest(metric=metric):
                self.assertNotIn("judge", answers.supported(metric))
        self.assertNotIn("total", answers.supported("bedtime"))  # a clock time
        self.assertNotIn("total", answers.supported("night_hr"))  # a heart rate
        self.assertNotIn("highest", answers.supported("sessions"))
        with self.assertRaises(ValueError):
            answers.supported("nope")

    def test_periods_lists_the_months_that_hold_data(self):
        days = [day("2026-01-15"), day("2026-03-01")]
        sessions = [session(date(2026, 2, 10))]
        found = answers.periods(days, sessions, TODAY)
        self.assertEqual(
            found,
            [
                "last_day",
                "yesterday",
                "last_7_days",
                "previous_7_days",
                "last_28_days",
                "last_90_days",
                "this_year",
                "everything",
                "2026-03",
                "2026-02",
                "2026-01",
            ],
        )
        # A month after today's is not offered, even if a wrong clock wrote data there.
        found = answers.periods(days + [day("2026-04-01")], sessions, TODAY)
        self.assertNotIn("2026-04", found)

    def test_labels_in_both_languages(self):
        found = answers.labels()
        self.assertEqual(set(found["metrics"]), set(answers.METRICS))
        self.assertEqual(set(found["measures"]), set(answers.MEASURES))
        self.assertEqual(set(found["periods"]), set(answers.PERIODS))
        self.assertEqual(found["metrics"]["sleep"], "Sleep")
        self.assertEqual(found["metrics"]["session_hr"], "Heart rate in sessions")
        self.assertEqual(found["measures"]["average"], "average")
        self.assertEqual(found["periods"]["last_7_days"], "Last 7 days")
        i18n.use("fr")
        found = answers.labels()
        self.assertEqual(found["metrics"]["sleep"], "Sommeil")
        self.assertEqual(found["metrics"]["wake"], "Heure du lever")
        self.assertEqual(found["periods"]["everything"], "Depuis le début")

    def test_period_label(self):
        self.assertEqual(answers.period_label("last_day"), "Last day with data")
        self.assertEqual(answers.period_label("yesterday"), "Yesterday")
        self.assertEqual(answers.period_label("previous_7_days"), "Previous 7 days")
        self.assertEqual(answers.period_label("last_90_days"), "Last 90 days")
        self.assertEqual(answers.period_label("2026-05"), "May 2026")
        self.assertEqual(answers.period_label("2026-12"), "December 2026")
        i18n.use("fr")
        self.assertEqual(answers.period_label("2026-05"), "mai 2026")
        self.assertEqual(answers.period_label("last_28_days"), "28 derniers jours")
        for bad in ("2026-13", "2026-1", "abc", "2026-02-01", ""):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                answers.period_label(bad)

    def test_unknown_choices_are_refused(self):
        for metric, measure, period in (
            ("nope", "average", "last_7_days"),
            ("sleep", "nope", "last_7_days"),
            ("sleep", "average", "nope"),
            ("sleep", "average", "2026-13"),
        ):
            with self.subTest(metric=metric, measure=measure, period=period), self.assertRaises(ValueError):
                self.calculate(metric, measure, period, [night("2026-03-10")])

    def test_an_unsupported_measure_is_replaced_by_the_first_supported_one(self):
        found = self.calculate("wake", "judge", "last_7_days", [night("2026-03-10", end="06:30")])
        self.assertEqual(found["measure"], "average")  # wake has no judge
        self.assertIn("average", found["understood"])
        found = self.calculate("sessions", "highest", "last_7_days", [], [session(date(2026, 3, 10))])
        self.assertEqual(found["measure"], "judge")  # sessions has no highest
        self.assertTrue(found["items"])


class AverageTest(Base):
    def test_sleep_average_over_the_last_7_days(self):
        days = [night(f"2026-03-{n:02d}") for n in range(5, 11)]  # 6 nights of 7 h 20
        found = self.calculate("sleep", "average", "last_7_days", days)
        self.assertEqual(found["count"], 6)
        self.assertEqual((found["first"], found["last"]), ("2026-03-04", "2026-03-10"))
        self.assertEqual(found["understood"], "Sleep · average · Last 7 days")
        self.assertEqual(
            self.texts(found),
            ["Sleep: 7 h 20 on average, from 2026-03-04 to 2026-03-10, 6 nights."],
        )

    def test_last_day_says_its_date(self):
        days = [night(f"2026-03-{n:02d}") for n in range(5, 11)]
        found = self.calculate("sleep", "average", "last_day", days)
        self.assertEqual((found["first"], found["last"], found["count"]), ("2026-03-10", "2026-03-10", 1))
        texts = self.texts(found)
        self.assertEqual(texts, ["Sleep: 7 h 20, on 2026-03-10, 1 night."])
        self.assertNotIn("last night", texts[0])
        self.assertNotIn("yesterday", texts[0])
        self.assertNotIn("on average", texts[0])

    def test_bedtime_average_across_midnight(self):
        days = [
            night("2026-03-02", start="23:50"),
            night("2026-03-03", start="00:10"),
            night("2026-03-04", start="23:50"),
            night("2026-03-05", start="00:10"),
        ]
        found = self.calculate("bedtime", "average", "last_7_days", days, today=date(2026, 3, 5))
        # 23:50 is -10 minutes from midnight and 00:10 is +10: the average is 00:00.
        self.assertEqual(found["count"], 4)
        self.assertEqual(
            self.texts(found)[0],
            "Bedtime: 00:00 on average, from 2026-02-27 to 2026-03-05, 4 nights.",
        )

    def test_wake_average_and_weak_average(self):
        days = [night("2026-03-09", end="06:30"), night("2026-03-10", end="07:30")]
        found = self.calculate("wake", "average", "last_7_days", days)
        self.assertEqual(found["count"], 2)
        self.assertEqual(
            self.texts(found),
            [
                "Wake time: 07:00 on average, from 2026-03-04 to 2026-03-10, 2 nights.",
                "Fewer than 3 values: this average is weak.",
            ],
        )

    def test_interruptions_average(self):
        days = [night("2026-03-09", awake=30), night("2026-03-10", awake=50)]
        found = self.calculate("interruptions", "average", "last_7_days", days)
        self.assertEqual(
            self.texts(found)[0],
            "Awake during the night: 40 min on average, from 2026-03-04 to 2026-03-10, 2 nights.",
        )

    def test_session_hr_average_is_weighted_by_duration(self):
        sessions = [
            session(date(2026, 3, 5), minutes=60, hr=100, seq=1),
            session(date(2026, 3, 6), minutes=30, hr=200, seq=2),
            session(date(2026, 3, 7), minutes=30, hr=None, seq=3),  # no heart rate: left out
        ]
        found = self.calculate("session_hr", "average", "everything", [], sessions)
        # (100 x 60 min + 200 x 30 min) / 90 min = 133.3 bpm
        self.assertEqual(found["count"], 2)
        self.assertEqual(
            self.texts(found)[0],
            "Heart rate in sessions: 133 bpm on average, from 2026-03-05 to 2026-03-06, 2 sessions.",
        )


class TotalTest(Base):
    def test_total_steps_and_the_days_left_out(self):
        days = [day(f"2026-03-0{n}", steps=8000, worn_minutes=700) for n in (7, 8, 9)]
        days.append(day("2026-03-10", steps=100, worn_minutes=30))  # hardly worn
        found = self.calculate("steps", "total", "last_7_days", days)
        self.assertEqual(found["count"], 3)
        self.assertEqual(
            self.texts(found),
            [
                "Steps: 24,000 steps in total, from 2026-03-03 to 2026-03-09, 3 days.",
                "That makes 8,000 steps on average.",
                "1 day was left out: the watch was worn too little.",
            ],
        )

    def test_total_sleep_and_sessions(self):
        days = [night(f"2026-03-{n:02d}") for n in range(5, 11)]
        found = self.calculate("sleep", "total", "last_7_days", days)
        self.assertEqual(
            self.texts(found)[0],
            "Sleep: 44 h 00 in total, from 2026-03-04 to 2026-03-10, 6 nights.",
        )
        sessions = [session(date(2026, 3, n), seq=n) for n in (8, 9, 10)]
        found = self.calculate("sessions", "total", "last_7_days", [], sessions)
        self.assertEqual(
            self.texts(found)[0],
            "Sessions: 3 in total, from 2026-03-04 to 2026-03-10, 3 sessions.",
        )

    def test_one_day_is_not_an_average_except_for_the_sessions_count(self):
        found = self.calculate("sleep", "total", "last_day", [night("2026-03-10")])
        self.assertEqual(self.texts(found), ["Sleep: 7 h 20, on 2026-03-10, 1 night."])
        found = self.calculate("sessions", "total", "last_day", [], [session(date(2026, 3, 10))])
        self.assertEqual(self.texts(found), ["Sessions: 1 in total, on 2026-03-10, 1 session."])


class CorrectedTest(Base):
    """Faults found when this module was first read again."""

    def test_a_steps_record_is_found_when_no_day_was_worn_enough(self):
        days = [day("2026-03-08", steps=9000, worn_minutes=100)]
        self.assertIn("9,000 steps", self.texts(self.calculate("steps", "highest", "everything", days))[0])
        self.assertIn("no data", self.texts(self.calculate("steps", "average", "everything", days))[0])

    def test_a_session_without_distance_is_unknown_not_zero(self):
        sessions = [session(date(2026, 3, 9), distance=0.0), session(date(2026, 3, 10), distance=8000.0)]
        found = self.calculate("session_distance", "average", "last_7_days", [], sessions)
        self.assertEqual(found["count"], 1)
        self.assertIn("8.00 km", self.texts(found)[0])
        found = self.calculate("session_distance", "lowest", "last_7_days", [], sessions[:1])
        self.assertIn("no data", self.texts(found)[0])

    def test_a_month_in_progress_is_compared_with_the_same_first_days(self):
        sessions = [session(date(2026, 3, 5)), session(date(2026, 2, 5)), session(date(2026, 2, 20))]
        found = self.calculate("sessions", "compare_with_before", "2026-03", [], sessions)
        text = self.texts(found)[0]
        self.assertIn("from 2026-03-01 to 2026-03-10, 1 session", text)
        self.assertIn("from 2026-02-01 to 2026-02-10, 1 session", text)
        found = self.calculate("sessions", "compare_with_before", "2026-02", [], sessions)
        self.assertIn("from 2026-01-01 to 2026-01-31", self.texts(found)[0])
        # 31 March, compared with a February of 28 days; the month is then complete.
        found = self.calculate("sessions", "compare_with_before", "2026-03", [], sessions, date(2026, 3, 30))
        self.assertIn("from 2026-02-01 to 2026-02-28, 2 sessions", self.texts(found)[0])

    def test_judging_sessions_never_gives_an_average_of_one(self):
        sessions = [session(date(2026, 2, 5)), session(date(2026, 2, 20))]
        texts = self.texts(self.calculate("sessions", "judge", "2026-02", [], sessions))
        self.assertTrue(any("2 in total" in text for text in texts))
        self.assertFalse(any("on average" in text for text in texts))

    def test_without_a_judgement_the_known_average_is_given(self):
        days = [day("2026-03-10", steps=5000, worn_minutes=700)]
        texts = self.texts(self.calculate("steps", "judge", "last_7_days", days))
        self.assertTrue(any("5,000 steps on average" in text for text in texts), texts)

    def test_a_year_in_progress_ends_today(self):
        found = self.calculate("sleep", "average", "this_year", [night("2026-03-10")])
        self.assertEqual((found["first"], found["last"]), ("2026-01-01", "2026-03-10"))


class DateTest(unittest.TestCase):
    def test_dates_are_readable(self):
        self.addCleanup(i18n.use, i18n.language())
        i18n.use("fr")
        self.assertEqual(i18n.day_text(date(2026, 8, 3)), "3 août 2026")
        self.assertEqual(i18n.day_text(date(2026, 8, 1)), "1er août 2026")
        i18n.use("en")
        self.assertEqual(i18n.day_text(date(2026, 8, 3)), "3 August 2026")


class ExtremeTest(Base):
    def test_highest_steps_may_use_a_day_little_worn(self):
        days = [day(f"2026-03-0{n}", steps=8000, worn_minutes=700) for n in (7, 8, 9)]
        days.append(day("2026-03-10", steps=12000, worn_minutes=30))  # hardly worn, but a record
        found = self.calculate("steps", "highest", "last_7_days", days)
        self.assertEqual(
            self.texts(found),
            ["Steps: 12,000 steps (highest): 2026-03-10. Looked at: from 2026-03-04 to 2026-03-10, 4 days."],
        )

    def test_lowest_steps_uses_only_worn_days_and_lists_the_ties(self):
        days = [day(f"2026-03-0{n}", steps=8000, worn_minutes=700) for n in (7, 8, 9)]
        days.append(day("2026-03-10", steps=100, worn_minutes=30))
        found = self.calculate("steps", "lowest", "last_7_days", days)
        texts = self.texts(found)
        self.assertIn("8,000 steps (lowest)", texts[0])
        self.assertIn(": 2026-03-09, 2026-03-08, 2026-03-07. Looked at", texts[0])
        self.assertEqual(texts[1], "1 day was left out: the watch was worn too little.")

    def test_ties_are_capped_at_three_dates(self):
        days = [night(f"2026-03-{n:02d}", minutes=500) for n in range(6, 11)]  # 5 equal nights
        found = self.calculate("sleep", "highest", "last_7_days", days)
        self.assertEqual(
            self.texts(found)[0],
            "Sleep: 8 h 20 (longest): 2026-03-10, 2026-03-09, 2026-03-08. "
            "Looked at: from 2026-03-04 to 2026-03-10, 5 nights.",
        )

    def test_clock_extremes_say_latest_and_earliest(self):
        days = [night("2026-03-09", start="23:00"), night("2026-03-10", start="23:30")]
        found = self.calculate("bedtime", "highest", "last_7_days", days)
        self.assertIn("23:30 (latest)", self.texts(found)[0])
        found = self.calculate("bedtime", "lowest", "last_7_days", days)
        self.assertIn("23:00 (earliest)", self.texts(found)[0])

    def test_session_extreme_names_the_sport_never_the_name(self):
        sessions = [
            session(date(2026, 3, 5), minutes=30, sport="Running", seq=1),
            session(date(2026, 3, 6), minutes=90, sport="Cycling", seq=2),
        ]
        found = self.calculate("session_time", "highest", "everything", [], sessions)
        text = self.texts(found)[0]
        self.assertIn("1 h 30 (highest)", text)
        self.assertIn("2026-03-06 (Cycling)", text)
        self.assertNotIn("Secret Loop", text)


class CompareTest(Base):
    def _two_windows(self, now_minutes=440, before_minutes=400):
        """6 nights in the last 7 days and 6 in the 7 days before, ending 2026-03-10."""
        days = [night(f"2026-03-{n:02d}", minutes=now_minutes) for n in range(5, 11)]
        days += [night(f"2026-02-{n:02d}", minutes=before_minutes) for n in (26, 27, 28)]
        days += [night(f"2026-03-0{n}", minutes=before_minutes) for n in (1, 2, 3)]
        return days

    def test_compare_gives_both_averages_and_the_difference(self):
        found = self.calculate("sleep", "compare_with_before", "last_7_days", self._two_windows())
        self.assertEqual(found["count"], 6)
        self.assertEqual(
            self.texts(found),
            [
                (
                    "Sleep: 7 h 20 (from 2026-03-04 to 2026-03-10, 6 nights) against 6 h 40 "
                    "(from 2026-02-25 to 2026-03-03, 6 nights); difference: +40 min."
                )
            ],
        )

    def test_compare_about_the_same(self):
        found = self.calculate("sleep", "compare_with_before", "last_7_days", self._two_windows(before_minutes=430))
        self.assertTrue(self.texts(found)[0].endswith("difference: about the same."))

    def test_compare_bedtime_says_later(self):
        days = [night(f"2026-03-{n:02d}", start="23:30") for n in range(7, 11)]
        days += [night(f"2026-02-{n:02d}", start="23:00") for n in (26, 27, 28)]
        days += [night(f"2026-03-0{n}", start="23:00") for n in (1, 2)]
        found = self.calculate("bedtime", "compare_with_before", "last_7_days", days)
        self.assertEqual(
            self.texts(found)[0],
            "Bedtime: 23:30 (from 2026-03-04 to 2026-03-10, 4 nights) against 23:00 "
            "(from 2026-02-25 to 2026-03-03, 5 nights); difference: 30 min later.",
        )

    def test_compare_needs_three_values_on_each_side(self):
        days = [night(f"2026-03-{n:02d}") for n in range(5, 11)]
        days += [night("2026-02-27"), night("2026-02-28")]  # only 2 before
        found = self.calculate("sleep", "compare_with_before", "last_7_days", days)
        self.assertEqual(
            self.texts(found),
            ["Cannot be compared: 6 in this period and 2 in the previous one, at least 3 needed on each side."],
        )

    def test_compare_substitutes_the_last_28_days(self):
        days = [night(f"2026-03-{n:02d}") for n in range(5, 11)]
        days += [night(f"2026-02-{n:02d}", minutes=400) for n in range(1, 7)]
        found = self.calculate("sleep", "compare_with_before", "everything", days)
        self.assertEqual(found["period"], "last_28_days")
        self.assertIn("Last 28 days", found["understood"])
        self.assertEqual(
            self.texts(found)[0],
            "This period cannot be compared with a previous one; the last 28 days are used instead.",
        )

    def test_compare_a_month_against_the_previous_month(self):
        days = [night(f"2026-03-{n:02d}") for n in range(2, 8)]
        days += [night(f"2026-02-{n:02d}", minutes=400) for n in range(2, 8)]
        found = self.calculate("sleep", "compare_with_before", "2026-03", days, today=date(2026, 4, 2))
        self.assertEqual(
            self.texts(found)[0],
            "Sleep: 7 h 20 (from 2026-03-01 to 2026-03-31, 6 nights) against 6 h 40 "
            "(from 2026-02-01 to 2026-02-28, 6 nights); difference: +40 min.",
        )

    def test_compare_session_totals(self):
        sessions = [session(date(2026, 3, n), minutes=60, seq=n) for n in (5, 6, 7)]
        sessions += [session(date(2026, 2, n), minutes=30, seq=n) for n in (5, 6)]
        found = self.calculate("session_time", "compare_with_before", "2026-03", [], sessions, date(2026, 4, 2))
        self.assertEqual(
            self.texts(found)[0],
            "Training time: 3 h 00 (from 2026-03-01 to 2026-03-31, 3 sessions) against 1 h 00 "
            "(from 2026-02-01 to 2026-02-28, 2 sessions); difference: +2 h 00.",
        )
        found = self.calculate("sessions", "compare_with_before", "2026-03", [], sessions, date(2026, 4, 2))
        self.assertEqual(
            self.texts(found)[0],
            "Sessions: 3 (from 2026-03-01 to 2026-03-31, 3 sessions) against 2 "
            "(from 2026-02-01 to 2026-02-28, 2 sessions); difference: +1.",
        )

    def test_compare_never_calls_a_change_good_or_bad(self):
        found = self.calculate("sleep", "compare_with_before", "last_7_days", self._two_windows())
        for item in found["items"]:
            self.assertEqual(item["level"], "info")
            for word in ("good", "bad", "better", "worse"):
                self.assertNotIn(word, item["text"].lower())


class ListTest(Base):
    def test_list_is_newest_first_and_capped_at_31(self):
        days = [night((date(2026, 2, 1) + timedelta(days=n)).isoformat()) for n in range(40)]
        found = self.calculate("sleep", "list", "everything", days)
        texts = self.texts(found)
        self.assertEqual(len(texts), 32)  # 31 shown + the note
        self.assertEqual(texts[0], "2026-03-12: 7 h 20")
        self.assertEqual(texts[1], "2026-03-11: 7 h 20")
        self.assertEqual(texts[-1], "9 older days are not shown.")

    def test_list_of_sessions_names_the_sport(self):
        sessions = [session(date(2026, 3, n), minutes=45, sport="Cycling", seq=n) for n in (8, 9, 10)]
        found = self.calculate("sessions", "list", "last_7_days", [], sessions)
        self.assertEqual(
            self.texts(found),
            [
                "2026-03-10: Cycling, 0 h 45",
                "2026-03-09: Cycling, 0 h 45",
                "2026-03-08: Cycling, 0 h 45",
            ],
        )


class NoDataTest(Base):
    def test_no_data_in_the_period_names_the_months_that_have_data(self):
        days = [night("2026-03-05"), night("2026-01-15")]
        found = self.calculate("sleep", "average", "2026-02", days)
        self.assertEqual((found["first"], found["last"], found["count"]), (None, None, 0))
        self.assertEqual(
            self.texts(found),
            ["Sleep: no data in this period.", "Months with data: March 2026, January 2026."],
        )

    def test_no_data_anywhere_is_one_item(self):
        found = self.calculate("night_hr", "average", "last_7_days", [night("2026-03-10")])
        self.assertEqual(self.texts(found), ["Heart rate at night: no data in this period."])

    def test_a_last_value_35_days_old_is_said(self):
        found = self.calculate("sleep", "average", "last_7_days", [night("2026-02-03")], today=date(2026, 3, 10))
        self.assertEqual(self.texts(found)[0], "The last value is 35 days old.")

    def test_no_stale_note_on_a_calendar_month(self):
        found = self.calculate("sleep", "average", "2026-02", [night("2026-02-03")], today=date(2026, 3, 10))
        self.assertNotIn("days old", " ".join(self.texts(found)))


class JudgeTest(Base):
    def test_judge_sleep_gives_the_duration_advice_with_its_source(self):
        days = [night(f"2026-03-{n:02d}") for n in range(5, 11)]
        found = self.calculate("sleep", "judge", "last_7_days", days)
        self.assertEqual(len(found["items"]), 1)
        item = found["items"][0]
        self.assertEqual(item["level"], "good")
        self.assertEqual(item["source"], trends.SOURCES["duration"])
        self.assertIn("7 h 20", item["text"])

    def test_judge_on_another_period_says_so_and_gives_the_average(self):
        days = [night(f"2026-03-{n:02d}") for n in range(5, 11)]
        found = self.calculate("sleep", "judge", "2026-03", days)
        texts = self.texts(found)
        self.assertEqual(texts[0], "Only the most recent data is judged, not the asked period.")
        self.assertIn("7 h 20", texts[1])
        self.assertEqual(texts[-1], "Sleep: 7 h 20 on average, from 2026-03-01 to 2026-03-10, 6 nights.")

    def test_judge_without_any_night_says_what_is_missing(self):
        found = self.calculate("sleep", "judge", "last_7_days", [])
        self.assertEqual(
            self.texts(found),
            ["No night is recorded yet. Wear the watch at night, then synchronize."],
        )

    def test_judge_interruptions_without_stages(self):
        days = [night(f"2026-03-{n:02d}", deep=None) for n in range(5, 11)]
        found = self.calculate("interruptions", "judge", "last_7_days", days)
        self.assertEqual(
            self.texts(found),
            ["These nights have no sleep stages; interruptions from activity classes are too rough to judge."],
        )

    def test_judge_night_hr_gives_recovery_and_the_own_past_sentence(self):
        days = []
        for n in range(25):
            on = date(2026, 3, 10) - timedelta(days=n)
            days.append(night(on.isoformat(), hr=50, hrv=60))
        found = self.calculate("night_hr", "judge", "last_7_days", days)
        sources = {item["source"] for item in found["items"]}
        self.assertIn(trends.SOURCES["recovery"], sources)
        self.assertTrue(any("no good value" in item["text"] for item in found["items"]))

    def test_judge_steps_gives_the_steps_advice(self):
        days = [
            day(f"2026-03-{n:02d}", steps=9000, worn_minutes=700, moderate_minutes=40, vigorous_minutes=0)
            for n in range(6, 11)
        ]
        found = self.calculate("steps", "judge", "last_7_days", days)
        item = found["items"][0]
        self.assertEqual(item["source"], trends.SOURCES["steps"])
        self.assertEqual(item["level"], "good")


class MatrixTest(Base):
    """Every supported (metric, measure, period) triple must answer without error."""

    def _rich_days(self, deep=60):
        days = []
        for n in range(40):
            on = date(2026, 3, 10) - timedelta(days=n)
            days.append(
                day(
                    on.isoformat(),
                    sleep_minutes=440,
                    awake_minutes=20,
                    sleep_start="23:00",
                    sleep_end="06:20",
                    deep_minutes=deep,
                    rem_minutes=90 if deep is not None else None,
                    light_minutes=200 if deep is not None else None,
                    night_hr=50,
                    night_hrv=60,
                    night_breathing=14.4,
                    steps=8000,
                    distance=5000.0,
                    calories=2200,
                    worn_minutes=700,
                    moderate_minutes=20,
                    vigorous_minutes=10,
                )
            )
        return days

    def _rich_sessions(self):
        return [
            session(
                date(2026, 3, 10) - timedelta(days=n),
                minutes=30 + 10 * n,
                sport="Running" if n % 2 else "Cycling",
                seq=n,
            )
            for n in range(6)
        ]

    def check_all(self, days, sessions):
        period_ids = list(answers.PERIODS) + ["2026-03", "2026-02", "2025-12"]
        for metric in answers.METRICS:
            for measure in answers.supported(metric):
                for period in period_ids:
                    with self.subTest(metric=metric, measure=measure, period=period):
                        found = self.calculate(metric, measure, period, days, sessions)
                        self.assertEqual(found["metric"], metric)
                        self.assertIn(found["measure"], answers.supported(metric))
                        self.assertTrue(found["items"])
                        self.assertTrue(found["understood"])
                        for item in found["items"]:
                            self.assertIn(item["level"], ("good", "watch", "info"))
                            self.assertTrue(item["text"])
                        self.assertNotIn("Secret Loop", json.dumps(found))  # never the session name
                        json.dumps(found)  # the web endpoint sends this as JSON

    def test_every_supported_triple_answers_on_rich_data(self):
        self.check_all(self._rich_days(), self._rich_sessions())

    def test_every_supported_triple_answers_on_empty_data(self):
        self.check_all([], [])

    def test_every_supported_triple_answers_on_one_single_day(self):
        self.check_all(self._rich_days()[:1], self._rich_sessions()[:1])

    def test_every_supported_triple_answers_without_sleep_stages(self):
        self.check_all(self._rich_days(deep=None), self._rich_sessions())


class FrenchTest(Base):
    def test_french_sentences(self):
        i18n.use("fr")
        days = [night(f"2026-03-{n:02d}") for n in range(5, 11)]
        found = self.calculate("sleep", "average", "last_7_days", days)
        self.assertEqual(found["understood"], "Sommeil · moyenne · 7 derniers jours")
        self.assertEqual(
            self.texts(found),
            ["Sommeil : 7 h 20 en moyenne, du 2026-03-04 au 2026-03-10, 6 nuits."],
        )

    def test_french_month_and_compare(self):
        i18n.use("fr")
        self.assertEqual(answers.period_label("2026-05"), "mai 2026")
        days = [night(f"2026-03-{n:02d}", start="23:30") for n in range(7, 11)]
        days += [night(f"2026-02-{n:02d}", start="23:00") for n in (26, 27, 28)]
        days += [night(f"2026-03-0{n}", start="23:00") for n in (1, 2)]
        found = self.calculate("bedtime", "compare_with_before", "last_7_days", days)
        self.assertTrue(self.texts(found)[0].endswith("différence : 30 min plus tard."))


class CalendarTest(Base):
    def test_a_period_crossing_the_year(self):
        days = [night((date(2025, 12, 30) + timedelta(days=n)).isoformat()) for n in range(7)]
        found = self.calculate("sleep", "average", "last_7_days", days, today=date(2026, 1, 5))
        self.assertEqual((found["first"], found["last"], found["count"]), ("2025-12-30", "2026-01-05", 7))
        self.assertIn("from 2025-12-30 to 2026-01-05", self.texts(found)[0])

    def test_a_month_compares_with_the_previous_month_across_the_year(self):
        days = [night(f"2026-01-{n:02d}") for n in range(2, 8)]
        days += [night(f"2025-12-{n:02d}", minutes=400) for n in range(26, 32)]
        found = self.calculate("sleep", "compare_with_before", "2026-01", days, today=date(2026, 2, 15))
        self.assertIn("from 2025-12-01 to 2025-12-31", self.texts(found)[0])

    def test_february_leap_and_plain(self):
        days = [night("2024-02-27"), night("2024-02-28"), night("2024-02-29")]
        days += [night(f"2024-03-{n:02d}") for n in range(2, 8)]
        found = self.calculate("sleep", "list", "2024-02", days, today=date(2024, 3, 5))
        self.assertEqual(self.texts(found)[0], "2024-02-29: 7 h 20")
        found = self.calculate("sleep", "compare_with_before", "2024-03", days, today=date(2024, 4, 5))
        self.assertIn("to 2024-02-29", self.texts(found)[0])
        # 2026 is not a leap year: February stops on the 28th (see CompareTest too).
        found = self.calculate("sleep", "list", "2026-02", [night("2026-02-28")], today=date(2026, 3, 5))
        self.assertEqual(self.texts(found)[0], "2026-02-28: 7 h 20")


class NewMetricTest(Base):
    def comparison(self, metric, now, before):
        field = {
            "deep": "deep_minutes",
            "rem": "rem_minutes",
            "breathing": "night_breathing",
            "distance": "distance",
            "calories": "calories",
        }[metric]
        days = []
        for n, value in ((1, before), (2, before), (3, before), (8, now), (9, now), (10, now)):
            days.append(day(f"2026-03-{n:02d}", worn_minutes=700, **{field: value}))
        return self.calculate(metric, "compare_with_before", "last_7_days", days)

    def test_deep_rem_and_breathing_are_formatted_like_their_units(self):
        days = [night("2026-03-10", deep=85, rem=85, breathing=14.44)]
        cases = (
            ("deep", "Deep sleep: 1 h 25, on 2026-03-10, 1 night."),
            ("rem", "REM sleep: 1 h 25, on 2026-03-10, 1 night."),
            ("breathing", "Breathing at night: 14.4 breaths/min, on 2026-03-10, 1 night."),
        )
        for metric, expected in cases:
            with self.subTest(metric=metric):
                found = self.calculate(metric, "average", "last_day", days)
                self.assertEqual(self.texts(found), [expected])

    def test_new_difference_thresholds(self):
        cases = (
            ("deep", 85, 74, "+11 min"),
            ("rem", 85, 74, "+11 min"),
            ("breathing", 14.44, 13.54, "+0.9 breaths/min"),
            ("distance", 5000, 4600, "+0.40 km"),
            ("calories", 2000, 1900, "+100 kcal"),
        )
        for metric, now, before, difference in cases:
            with self.subTest(metric=metric):
                text = self.texts(self.comparison(metric, now, before))[0]
                self.assertTrue(text.endswith(f"difference: {difference}."), text)
        same = (
            ("deep", 85, 76),
            ("rem", 85, 76),
            ("breathing", 14.44, 14.04),
            ("distance", 5000, 4800),
            ("calories", 2000, 1960),
        )
        for metric, now, before in same:
            with self.subTest(metric=metric, same=True):
                text = self.texts(self.comparison(metric, now, before))[0]
                self.assertTrue(text.endswith("difference: about the same."), text)

    def test_breathing_difference_is_not_rounded_to_integers(self):
        found = self.comparison("breathing", 14.44, 13.54)
        self.assertEqual(
            self.texts(found),
            [
                (
                    "Breathing at night: 14.4 breaths/min (from 2026-03-04 to 2026-03-10, 3 nights) "
                    "against 13.5 breaths/min (from 2026-02-25 to 2026-03-03, 3 nights); "
                    "difference: +0.9 breaths/min."
                )
            ],
        )

    def test_distance_and_calories_use_worn_days_and_say_what_was_left_out(self):
        days = [
            day("2026-03-08", distance=5000, calories=2000, worn_minutes=700),
            day("2026-03-09", distance=7000, calories=2200, worn_minutes=700),
            day("2026-03-10", distance=9000, calories=2400, worn_minutes=30),
        ]
        found = self.calculate("distance", "average", "last_7_days", days)
        self.assertEqual(
            self.texts(found),
            [
                "Distance: 6.00 km on average, from 2026-03-03 to 2026-03-09, 2 days.",
                "Fewer than 3 values: this average is weak.",
                "1 day was left out: the watch was worn too little.",
            ],
        )
        found = self.calculate("calories", "total", "last_7_days", days)
        self.assertEqual(
            self.texts(found),
            [
                "Calories: 4,200 kcal in total, from 2026-03-03 to 2026-03-09, 2 days.",
                "That makes 2,100 kcal on average.",
                "1 day was left out: the watch was worn too little.",
            ],
        )


class WeightTest(Base):
    def test_only_the_last_weigh_in_of_each_day_counts(self):
        found_weights = [
            weigh_in("2026-03-08", 70.0, "08:00:00"),
            weigh_in("2026-03-09", 69.4, "08:00:00"),
            weigh_in("2026-03-09", 69.5, "18:00:00"),
            weigh_in("2026-03-10", 69.5, "09:00:00"),
        ]
        found = self.calculate("weight", "average", "last_7_days", weigh_ins=found_weights)
        self.assertEqual(found["count"], 3)
        self.assertEqual(
            self.texts(found),
            ["Weight: 69.7 kg on average, from 2026-03-04 to 2026-03-10, 3 weigh-ins."],
        )
        found = self.calculate("weight", "list", "everything", weigh_ins=found_weights)
        self.assertEqual(
            self.texts(found),
            ["2026-03-10: 69.5 kg", "2026-03-09: 69.5 kg", "2026-03-08: 70.0 kg"],
        )

    def test_weight_comparison_needs_only_one_value_on_each_side(self):
        found = self.calculate(
            "weight",
            "compare_with_before",
            "last_7_days",
            weigh_ins=[weigh_in("2026-03-03", 69.4), weigh_in("2026-03-10", 70.0)],
        )
        self.assertEqual(
            self.texts(found),
            [
                (
                    "Weight: 70.0 kg (from 2026-03-04 to 2026-03-10, 1 weigh-in) against 69.4 kg "
                    "(from 2026-02-25 to 2026-03-03, 1 weigh-in); difference: +0.6 kg."
                )
            ],
        )
        found = self.calculate(
            "weight",
            "compare_with_before",
            "last_7_days",
            weigh_ins=[weigh_in("2026-03-03", 69.6), weigh_in("2026-03-10", 70.0)],
        )
        self.assertTrue(self.texts(found)[0].endswith("difference: about the same."))

    def test_weight_without_data_adds_the_scale_hint(self):
        found = self.calculate("weight", "average", "last_7_days")
        self.assertEqual(
            self.texts(found),
            [
                "Weight: no data in this period.",
                "A Polar Balance scale can be used from the weight widget of the home page.",
            ],
        )

    def test_french_weight_has_a_decimal_comma(self):
        i18n.use("fr")
        found = self.calculate("weight", "average", "last_day", weigh_ins=[weigh_in("2026-03-10", 69.5)])
        self.assertEqual(self.texts(found), ["Poids : 69,5 kg, le 2026-03-10, 1 pesée."])


class NewPeriodTest(Base):
    def test_yesterday_is_the_calendar_day_before_today(self):
        days = [night("2026-03-09", minutes=400), night("2026-03-10", minutes=440)]
        found = self.calculate("sleep", "average", "yesterday", days)
        self.assertEqual((found["first"], found["last"], found["count"]), ("2026-03-09", "2026-03-09", 1))
        self.assertEqual(self.texts(found), ["Sleep: 6 h 40, on 2026-03-09, 1 night."])
        found = self.calculate("sleep", "average", "yesterday", days[1:])
        self.assertEqual(
            self.texts(found),
            ["Sleep: no data in this period.", "Months with data: March 2026."],
        )

    def test_previous_7_days_compares_with_the_7_days_before_it(self):
        days = []
        for n in range(20, -1, -1):
            minutes = 440 if n < 7 else 400 if n < 14 else 420
            days.append(night((TODAY - timedelta(days=n)).isoformat(), minutes=minutes))
        found = self.calculate("sleep", "compare_with_before", "previous_7_days", days)
        self.assertEqual(found["period"], "previous_7_days")
        self.assertEqual(found["count"], 7)
        self.assertEqual(
            self.texts(found),
            [
                (
                    "Sleep: 6 h 40 (from 2026-02-25 to 2026-03-03, 7 nights) against 7 h 00 "
                    "(from 2026-02-18 to 2026-02-24, 7 nights); difference: -20 min."
                )
            ],
        )

    def test_last_90_days_compares_with_the_previous_90_days(self):
        days = [
            night((TODAY - timedelta(days=n)).isoformat(), minutes=440 if n < 90 else 400) for n in range(179, -1, -1)
        ]
        found = self.calculate("sleep", "compare_with_before", "last_90_days", days)
        self.assertEqual(found["count"], 90)
        self.assertEqual(
            self.texts(found),
            [
                (
                    "Sleep: 7 h 20 (from 2025-12-11 to 2026-03-10, 90 nights) against 6 h 40 "
                    "(from 2025-09-12 to 2025-12-10, 90 nights); difference: +40 min."
                )
            ],
        )

    def test_yesterday_comparison_is_substituted_like_last_day(self):
        found = self.calculate("sleep", "compare_with_before", "yesterday", overview_days())
        self.assertEqual(found["period"], "last_28_days")
        self.assertEqual(
            self.texts(found)[0],
            "This period cannot be compared with a previous one; the last 28 days are used instead.",
        )


class WeekdayTest(Base):
    def test_each_weekday_extremes_and_the_weekend_comparison(self):
        found = self.calculate("sleep", "by_weekday", "everything", weekday_nights())
        self.assertEqual(found["count"], 28)
        self.assertEqual(
            self.texts(found),
            [
                "A night belongs to the day it ends.",
                "Highest average: Sunday; lowest average: Tuesday.",
                "Saturday and Sunday: 8 h 50 on average, against 7 h 40 Monday to Friday (+1 h 10).",
                "Monday: 8 h 00 (4 nights)",
                "Tuesday: 7 h 00 (4 nights)",
                "Wednesday: 7 h 20 (4 nights)",
                "Thursday: 7 h 40 (4 nights)",
                "Friday: 8 h 20 (4 nights)",
                "Saturday: 8 h 40 (4 nights)",
                "Sunday: 9 h 00 (4 nights)",
            ],
        )

    def test_short_period_substitutes_everything_and_too_few_weekdays_are_said(self):
        days = [night("2026-03-02"), night("2026-03-09")]  # two Mondays, no second eligible weekday
        found = self.calculate("sleep", "by_weekday", "last_7_days", days)
        self.assertEqual(found["period"], "everything")
        self.assertEqual(
            self.texts(found),
            [
                "This period covers fewer than 28 days; everything is used instead.",
                "A night belongs to the day it ends.",
                "There is not enough data by weekday.",
            ],
        )

    def test_extremes_need_five_weekdays_with_two_values(self):
        days = []
        for start in (date(2026, 2, 2), date(2026, 2, 9)):
            days += [night((start + timedelta(days=n)).isoformat(), minutes=440 + n) for n in range(4)]
        found = self.calculate("sleep", "by_weekday", "everything", days, today=date(2026, 2, 13))
        self.assertFalse(any("Highest average" in text for text in self.texts(found)))
        days += [night("2026-02-06", minutes=444), night("2026-02-13", minutes=444)]
        found = self.calculate("sleep", "by_weekday", "everything", days, today=date(2026, 2, 13))
        self.assertIn("Highest average: Friday; lowest average: Monday.", self.texts(found))

    def test_sessions_are_counted_per_weekday_without_a_weekend_sentence(self):
        sessions = [
            session(date(2026, 3, 8), seq=1),
            session(date(2026, 3, 8), seq=2),
            session(date(2026, 3, 9), seq=3),
        ]
        found = self.calculate("sessions", "by_weekday", "everything", [], sessions)
        self.assertEqual(self.texts(found), ["Monday: 1 session", "Sunday: 2 sessions"])


class AfterSportTest(Base):
    def test_sunday_sport_compares_the_monday_night_with_other_nights(self):
        days, sessions = sport_nights()
        found = self.calculate("sleep", "after_sport", "last_7_days", days, sessions)
        self.assertEqual(found["period"], "everything")
        self.assertEqual(found["count"], 10)
        self.assertEqual(
            self.texts(found),
            [
                "This period covers fewer than 28 days; everything is used instead.",
                (
                    "Sleep: 8 h 00 after a day with a session (5 nights) against 6 h 40 on other nights "
                    "(5 nights); difference: +1 h 20."
                ),
                "This only compares the nights: a difference can come from chance, or from something other than sport.",
            ],
        )

    def test_after_one_sport(self):
        days, sessions = sport_nights()
        for one in sessions[1:]:
            one.sport = "Cycling"
        found = self.calculate("sleep", "after_sport", "everything", days, sessions, sport="Cycling")
        self.assertEqual(found["sport"], "Cycling")
        self.assertEqual(found["understood"], "Sleep (Cycling) · after sport · Everything")
        self.assertIn("a session: 4; other nights: 6", self.texts(found)[0])

    def test_after_sport_needs_five_nights_on_each_side(self):
        days, sessions = sport_nights()
        found = self.calculate("sleep", "after_sport", "everything", days, sessions[1:])
        self.assertEqual(
            self.texts(found),
            ["Nights after a day with a session: 4; other nights: 6. At least 5 are needed on each side."],
        )
        days = [d for d in days if d.date != "2026-02-03"]
        found = self.calculate("sleep", "after_sport", "everything", days, sessions)
        self.assertEqual(
            self.texts(found),
            ["Nights after a day with a session: 5; other nights: 4. At least 5 are needed on each side."],
        )


class JudgeDayTest(Base):
    def test_one_day_is_compared_with_the_28_days_before_it(self):
        days = [night((date(2026, 2, 14) + timedelta(days=n)).isoformat(), minutes=440) for n in range(24)]
        days.append(night("2026-03-10", minutes=420))
        found = self.calculate("sleep", "judge", "last_day", days)
        texts = self.texts(found)
        self.assertEqual(
            texts[0],
            "Sleep: 7 h 00 on 2026-03-10, against 7 h 20 usually (24 nights before): 20 min less.",
        )
        self.assertEqual(texts[1], "Only the most recent data is judged, not the asked period.")

    def test_one_day_comparison_needs_seven_values_before(self):
        for count in (6, 7):
            with self.subTest(count=count):
                start = date(2026, 3, 9) - timedelta(days=count - 1)
                days = [night((start + timedelta(days=n)).isoformat(), minutes=440) for n in range(count)]
                days.append(night("2026-03-10", minutes=420))
                texts = self.texts(self.calculate("sleep", "judge", "last_day", days))
                if count == 6:
                    self.assertEqual(texts[0], "Only the most recent data is judged, not the asked period.")
                else:
                    self.assertEqual(
                        texts[0],
                        "Sleep: 7 h 00 on 2026-03-10, against 7 h 20 usually (7 nights before): 20 min less.",
                    )

    def test_yesterday_can_be_compared_even_when_a_newer_day_exists(self):
        days = [night(f"2026-03-{n:02d}", minutes=440) for n in range(2, 9)]
        days += [night("2026-03-09", minutes=420), night("2026-03-10", minutes=500)]
        found = self.calculate("sleep", "judge", "yesterday", days)
        self.assertEqual(
            self.texts(found)[0],
            "Sleep: 7 h 00 on 2026-03-09, against 7 h 20 usually (7 nights before): 20 min less.",
        )

    def test_yesterday_without_a_value_keeps_the_no_data_path(self):
        days = [night((date(2026, 2, 20) + timedelta(days=n)).isoformat()) for n in range(7)]
        days.append(night("2026-03-10"))
        texts = self.texts(self.calculate("sleep", "judge", "yesterday", days))
        self.assertEqual(texts[0], "Only the most recent data is judged, not the asked period.")
        self.assertEqual(
            texts[-2:],
            ["Sleep: no data in this period.", "Months with data: March 2026, February 2026."],
        )
        self.assertFalse(any("usually (" in text for text in texts))

    def test_the_value_of_the_day_is_said_once(self):
        days = [night(f"2026-03-{n:02d}", minutes=440) for n in range(3, 10)] + [night("2026-03-10", minutes=420)]
        texts = self.texts(self.calculate("sleep", "judge", "last_day", days))
        self.assertEqual(sum("7 h 00" in text for text in texts), 1)
        # Nothing to compare with: the value is still said, and one night is not an average.
        texts = self.texts(self.calculate("sleep", "judge", "last_day", days[-1:]))
        self.assertEqual(texts[-1], "Sleep: 7 h 00, on 2026-03-10, 1 night.")


class OverviewTest(Base):
    def test_old_data_is_said_even_after_a_new_weigh_in(self):
        new = [weigh_in("2026-03-10", 70.0, "08:00:00")]
        found = self.calculate("overview", "judge", "last_7_days", [night("2026-02-20")], weigh_ins=new)
        texts = self.texts(found)
        self.assertEqual(texts[0], "The last value is 18 days old.")

    def test_overview_keeps_the_order_sources_sessions_and_last_weight(self):
        sessions = [session(date(2026, 3, 5), minutes=30, seq=1), session(date(2026, 3, 9), minutes=60, seq=2)]
        weights = [weigh_in("2026-03-10", 70.0, "08:00:00"), weigh_in("2026-03-10", 69.5, "18:00:00")]
        advice = trends.Advice("duration", "good", "Invented advice.", "invented-source")
        with mock.patch.object(trends, "advice", return_value=[advice]):
            found = self.calculate("overview", "average", "everything", overview_days(), sessions, weigh_ins=weights)
        self.assertEqual(found["measure"], "judge")
        self.assertEqual(found["period"], "last_7_days")
        self.assertEqual(found["understood"], "Overview · advice · Last 7 days")
        self.assertEqual((found["first"], found["last"], found["count"]), ("2026-03-04", "2026-03-10", 7))
        self.assertIsNone(found["sport"])
        self.assertEqual(
            self.texts(found),
            [
                "Invented advice.",
                (
                    "Sleep: 7 h 12 on average over the last 7 days, against 7 h 25 over the 28 days before "
                    "(about the same)."
                ),
                "Sessions: 2 sessions, 1 h 30 in total over the last 7 days.",
                "Weight: 69.5 kg on 2026-03-10 (last value).",
            ],
        )
        self.assertEqual(found["items"][0]["level"], "good")
        self.assertEqual(found["items"][0]["source"], "invented-source")

    def sparse_overview(self, recent, before):
        end = date(2026, 3, 3)
        days = [night((end - timedelta(days=n)).isoformat(), minutes=445) for n in range(before - 1, -1, -1)]
        days += [night((TODAY - timedelta(days=n)).isoformat(), minutes=432) for n in range(recent - 1, -1, -1)]
        with mock.patch.object(trends, "advice", return_value=[]):
            return self.calculate("overview", "judge", "everything", days)

    def test_overview_averages_need_three_recent_and_seven_earlier_values(self):
        for recent, before, shown in ((2, 7, False), (3, 6, False), (3, 7, True)):
            with self.subTest(recent=recent, before=before):
                texts = self.texts(self.sparse_overview(recent, before))
                self.assertEqual(any("on average over the last 7 days" in text for text in texts), shown)

    def test_overview_count_includes_session_and_weight_days(self):
        found = self.calculate(
            "overview",
            "judge",
            "everything",
            [],
            [session(date(2026, 3, 10))],
            weigh_ins=[weigh_in("2026-03-09", 70.0)],
        )
        self.assertEqual(found["count"], 2)
        self.assertEqual(
            self.texts(found),
            [
                "Sessions: 1 session, 1 h 00 in total over the last 7 days.",
                "Weight: 70.0 kg on 2026-03-09 (last value).",
            ],
        )

    def test_overview_without_any_data_has_one_item(self):
        found = self.calculate("overview", "judge", "everything")
        self.assertEqual((found["first"], found["last"], found["count"]), (None, None, 0))
        self.assertEqual(self.texts(found), ["Overview: no data in this period."])


class SportTest(Base):
    def may_sessions(self):
        return [
            session(date(2026, 5, 1), minutes=30, sport="Running", seq=1),
            session(date(2026, 5, 2), minutes=60, sport="Cycling", seq=2),
            session(date(2026, 5, 3), minutes=90, sport="Running", seq=3),
        ]

    def test_sports_are_ordered_by_count_then_name(self):
        sessions = [
            session(date(2026, 3, 1), sport="Running", seq=1),
            session(date(2026, 3, 2), sport="Cycling", seq=2),
            session(date(2026, 3, 3), sport="Running", seq=3),
            session(date(2026, 3, 4), sport="Cycling", seq=4),
            session(date(2026, 3, 5), sport="Swimming", seq=5),
        ]
        self.assertEqual(answers.sports(sessions), ["Cycling", "Running", "Swimming"])

    def test_one_sport_filters_all_session_metrics_and_names_the_answer(self):
        sessions = self.may_sessions()
        cases = (
            ("sessions", "total"),
            ("session_time", "average"),
            ("session_distance", "average"),
            ("session_hr", "average"),
        )
        for metric, measure in cases:
            with self.subTest(metric=metric):
                found = self.calculate(
                    metric, measure, "2026-05", [], sessions, today=date(2026, 6, 1), sport="Running"
                )
                self.assertEqual(found["count"], 2)
                self.assertEqual(found["sport"], "Running")
        found = self.calculate("sessions", "total", "2026-05", [], sessions, today=date(2026, 6, 1), sport="Running")
        self.assertEqual(found["understood"], "Sessions (Running) · total · May 2026")
        self.assertEqual(
            self.texts(found),
            ["Sessions: 2 in total, from 2026-05-01 to 2026-05-31, 2 sessions."],
        )
        found = self.calculate("sessions", "total", "2026-05", [], sessions, today=date(2026, 6, 1))
        self.assertIsNone(found["sport"])

    def test_judge_with_a_sport_uses_the_next_measure_without_advice(self):
        sessions = self.may_sessions()
        with mock.patch.object(trends, "advice", side_effect=AssertionError("advice must not be used")):
            found = self.calculate(
                "sessions", "judge", "2026-05", [], sessions, today=date(2026, 6, 1), sport="Running"
            )
            self.assertEqual(found["measure"], "total")
            found = self.calculate(
                "session_time", "judge", "2026-05", [], sessions, today=date(2026, 6, 1), sport="Running"
            )
            self.assertEqual(found["measure"], "average")

    def test_unknown_sport_is_refused_and_a_sport_is_ignored_for_other_metrics(self):
        sessions = self.may_sessions()
        with self.assertRaisesRegex(ValueError, "invalid request"):
            self.calculate("sessions", "total", "everything", [], sessions, sport="Swimming")
        found = self.calculate("sleep", "average", "last_day", [night("2026-03-10")], sessions, sport="Swimming")
        self.assertIsNone(found["sport"])
        self.assertEqual(self.texts(found), ["Sleep: 7 h 20, on 2026-03-10, 1 night."])


class NewFrenchTest(Base):
    def test_french_by_weekday_sentence(self):
        i18n.use("fr")
        found = self.calculate("sleep", "by_weekday", "everything", weekday_nights())
        texts = self.texts(found)
        self.assertEqual(texts[0], "Une nuit appartient au jour où elle se termine.")
        self.assertEqual(
            texts[2],
            "Samedi et dimanche : 8 h 50 en moyenne, contre 7 h 40 du lundi au vendredi (+1 h 10).",
        )
        self.assertEqual(texts[3], "Lundi : 8 h 00 (4 nuits)")

    def test_french_after_sport_sentence(self):
        i18n.use("fr")
        days, sessions = sport_nights()
        found = self.calculate("sleep", "after_sport", "everything", days, sessions)
        self.assertEqual(
            self.texts(found),
            [
                (
                    "Sommeil : 8 h 00 après un jour avec une séance (5 nuits) contre 6 h 40 les autres nuits "
                    "(5 nuits) ; différence : +1 h 20."
                ),
                "C'est une simple comparaison : un écart peut venir du hasard, ou d'autre chose que le sport.",
            ],
        )

    def test_french_overview_sentence(self):
        i18n.use("fr")
        with mock.patch.object(trends, "advice", return_value=[]):
            found = self.calculate("overview", "judge", "everything", overview_days())
        self.assertEqual(
            self.texts(found),
            [
                (
                    "Sommeil : 7 h 12 en moyenne sur les 7 derniers jours, contre 7 h 25 sur les 28 jours "
                    "précédents (environ pareil)."
                )
            ],
        )


if __name__ == "__main__":
    unittest.main()
