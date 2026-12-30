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

from nanuk_sync import answers, data, i18n, trends

TODAY = date(2026, 3, 10)


def day(iso, **values):
    return data.Day(iso, **values)


def night(iso, minutes=440, start="23:00", end="06:20", awake=20, deep=60, hr=None, hrv=None):
    """A day whose night, ended on this day, lasted the given minutes."""
    return day(
        iso,
        sleep_minutes=minutes,
        awake_minutes=awake,
        sleep_start=start,
        sleep_end=end,
        deep_minutes=deep,
        night_hr=hr,
        night_hrv=hrv,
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


class Base(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = Path(directory.name)
        i18n.use("en")
        # The expected sentences below hold ISO dates; DateTest checks the readable ones.
        self.enterContext(mock.patch.object(answers, "_date", date.isoformat))

    def calculate(self, metric, measure, period, days=(), sessions=(), today=TODAY):
        with (
            mock.patch.object(data, "days", return_value=list(days)),
            mock.patch.object(data, "sessions", return_value=list(sessions)),
        ):
            return answers.calculate(self.dir, metric, measure, period, today)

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
            ),
        )
        self.assertEqual(
            answers.MEASURES, ("judge", "average", "total", "highest", "lowest", "compare_with_before", "list")
        )
        self.assertEqual(answers.PERIODS, ("last_day", "last_7_days", "last_28_days", "this_year", "everything"))

    def test_supported(self):
        self.assertEqual(
            answers.supported("sleep"),
            ("judge", "average", "total", "highest", "lowest", "compare_with_before", "list"),
        )
        self.assertEqual(answers.supported("sessions"), ("judge", "total", "compare_with_before", "list"))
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
            ["last_day", "last_7_days", "last_28_days", "this_year", "everything", "2026-03", "2026-02", "2026-01"],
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
        self.assertEqual(texts[0], "Sleep: 7 h 20 on average, on 2026-03-10, 1 night.")
        self.assertNotIn("last night", texts[0])
        self.assertNotIn("yesterday", texts[0])
        self.assertIn("Fewer than 3 values", texts[1])  # one value is a weak average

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
        self.assertEqual(answers._date(date(2026, 8, 3)), "3 août 2026")
        self.assertEqual(answers._date(date(2026, 8, 1)), "1er août 2026")
        i18n.use("en")
        self.assertEqual(answers._date(date(2026, 8, 3)), "3 August 2026")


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
                    steps=8000,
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


if __name__ == "__main__":
    unittest.main()
