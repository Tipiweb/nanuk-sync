"""Tests of the week and month report: period limits, fair comparisons, CLI and web endpoint."""

import http.client
import json
import re
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
from io import StringIO
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from fake import clock, local

from nanuk_sync import cli, data, i18n, report, wire
from nanuk_sync.web import App, make_server


def day(iso, **values):
    return data.Day(iso, **values)


def slept(iso, minutes=440, start="23:00"):
    """A day whose night, ended on this day, lasted the given minutes."""
    return day(iso, sleep_minutes=minutes, awake_minutes=0, sleep_start=start)


def write_session(root, on, hour=10, minutes=60, distance=10000.0, sport="Running", seq=0, offset=60):
    """One session on the given day, with one exercise, as the watch would write it."""
    stamp = on.strftime("%Y%m%d")
    directory = root / f"U/0/{stamp}/E/{100000 + seq}"
    exercise = directory / "00"
    exercise.mkdir(parents=True)
    start = local(on.year, on.month, on.day, hour, 0, offset=offset)
    length = clock(minutes // 60, minutes % 60)
    (directory / "TSESS.BPB").write_bytes(
        wire.serialize([wire.message(1, start), wire.message(5, length), wire.float32(6, distance), wire.uint(7, 300)])
    )
    (exercise / "BASE.BPB").write_bytes(
        wire.serialize(
            [
                wire.message(1, start),
                wire.message(2, length),
                wire.message(3, [wire.uint(1, 1)]),
                wire.float32(4, distance),
            ]
        )
    )
    (exercise / "SPORT.BPB").write_bytes(
        wire.serialize(
            [
                wire.message(1, [wire.uint(1, 1)]),
                wire.message(3, [wire.message(1, [wire.text(1, "en")]), wire.message(2, [wire.text(1, sport)])]),
            ]
        )
    )


def write_day(root, on, steps=None, worn=None, moderate=0, vigorous=0, hr=None, hrv=None):
    """A day folder with a daily summary (DSUM) and, optionally, night heart rate (NR)."""
    directory = root / "U/0" / on.strftime("%Y%m%d")
    if steps is not None or worn is not None:
        summary = directory / "DSUM"
        summary.mkdir(parents=True, exist_ok=True)
        fields = [wire.message(1, [wire.uint(1, on.year)])]
        if steps is not None:
            fields.append(wire.uint(2, steps))
        if worn is not None:
            # Field 7 holds the eight activity classes; worn awake is the sum of the last six.
            classes = [0, 0, worn - moderate - vigorous, 0, moderate, 0, vigorous, 0]
            fields.append(wire.message(7, [wire.message(n, clock(m // 60, m % 60)) for n, m in enumerate(classes, 1)]))
        (summary / "DSUM.BPB").write_bytes(wire.serialize(fields))
    if hr is not None or hrv is not None:
        night_dir = directory / "NR"
        night_dir.mkdir(parents=True, exist_ok=True)
        fields = []
        if hr is not None:
            fields.append(wire.uint(8, round(60000 / hr)))
        if hrv is not None:
            fields.append(wire.uint(9, hrv))
        (night_dir / "NR.BPB").write_bytes(wire.serialize(fields))


def write_night(root, end, start, stop, awake=0):
    """A night written in the folder of the day it ends; start and stop are (y, m, d, h, mi)."""
    directory = root / "U/0" / end.strftime("%Y%m%d") / "SLEEP"
    directory.mkdir(parents=True, exist_ok=True)
    phases = [wire.message(5, [wire.uint(1, 0), wire.uint(2, -5)])]  # light sleep for the whole night
    if awake:
        phases = [
            wire.message(5, [wire.uint(1, 0), wire.uint(2, -2)]),
            wire.message(5, [wire.uint(1, awake * 60), wire.uint(2, -5)]),
        ]
    content = [wire.message(1, local(*start)), wire.message(2, local(*stop)), *phases]
    (directory / "SLEEPRES.BPB").write_bytes(wire.serialize(content))


def build_weeks(root):
    """Two invented weeks around 2024-03-04: nights, days, night heart rate and sessions."""
    # Previous week: 2024-02-26 to 2024-03-03, five nights of 6 h 40.
    for n in (27, 28, 29):
        write_night(root, date(2024, 2, n), (2024, 2, n - 1, 23, 0), (2024, 2, n, 5, 40))
    write_night(root, date(2024, 3, 1), (2024, 2, 29, 23, 0), (2024, 3, 1, 5, 40))
    write_night(root, date(2024, 3, 2), (2024, 3, 1, 23, 0), (2024, 3, 2, 5, 40))
    # Current week: 2024-03-04 to 2024-03-10, six nights of 7 h 20.
    for n in (5, 6, 7, 8, 9, 10):
        write_night(root, date(2024, 3, n), (2024, 3, n - 1, 23, 0), (2024, 3, n, 6, 20))
    for n in (26, 27, 28, 29):
        write_day(root, date(2024, 2, n), steps=6000, worn=700, moderate=10, hr=60, hrv=50)
    for n in (1, 2):
        write_day(root, date(2024, 3, n), steps=6000, worn=700, moderate=10, hr=60, hrv=50)
    write_day(root, date(2024, 3, 3), steps=6000, worn=700, moderate=10)
    for n in (4, 5, 6, 7, 8, 9, 10):
        write_day(
            root,
            date(2024, 3, n),
            steps=8000,
            worn=700,
            moderate=20,
            vigorous=10,
            hr=50 if n >= 5 else None,
            hrv=60 if n >= 5 else None,
        )
    for n, month in ((26, 2), (28, 2), (1, 3)):
        write_session(root, date(2024, month, n), minutes=30, distance=5000.0, seq=n)
    for n in (4, 6, 8):
        write_session(root, date(2024, 3, n), minutes=60, distance=10000.0, seq=n)


class Base(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = Path(directory.name)
        i18n.use("en")

    def summarize(self, days, period, start, today, sessions=(), root=None):
        return report.report(root or self.dir, days, list(sessions), period, start, today)


class ReportTest(Base):
    def test_week_limits(self):
        for start in (date(2026, 3, 2), date(2026, 3, 4), date(2026, 3, 8)):  # Monday, Wednesday, Sunday
            with self.subTest(start):
                found = self.summarize([], "week", start, date(2026, 3, 9))
                self.assertEqual((found["start"], found["end"]), ("2026-03-02", "2026-03-08"))
                self.assertEqual((found["previous_start"], found["previous_end"]), ("2026-02-23", "2026-03-01"))
                self.assertEqual(found["days"], 7)
        found = self.summarize([], "week", date(2026, 3, 9), date(2026, 3, 9))
        self.assertEqual((found["start"], found["end"]), ("2026-03-09", "2026-03-15"))

    def test_month_limits(self):
        for start, end in (
            (date(2026, 3, 1), "2026-03-31"),
            (date(2026, 3, 31), "2026-03-31"),
            (date(2026, 2, 15), "2026-02-28"),
            (date(2024, 2, 15), "2024-02-29"),  # leap year
        ):
            with self.subTest(start):
                found = self.summarize([], "month", start, date(2026, 4, 1))
                self.assertEqual((found["start"], found["end"]), (start.replace(day=1).isoformat(), end))
        found = self.summarize([], "month", date(2026, 3, 15), date(2026, 4, 1))
        self.assertEqual((found["previous_start"], found["previous_end"]), ("2026-02-01", "2026-02-28"))
        self.assertEqual(found["days"], 31)

    def test_unknown_period(self):
        with self.assertRaises(ValueError):
            self.summarize([], "day", date(2026, 3, 4), date(2026, 3, 9))

    def test_change_of_year(self):
        found = self.summarize([], "week", date(2026, 1, 1), date(2026, 1, 5))
        self.assertEqual((found["start"], found["end"]), ("2025-12-29", "2026-01-04"))
        self.assertEqual((found["previous_start"], found["previous_end"]), ("2025-12-22", "2025-12-28"))
        found = self.summarize([], "week", date(2025, 12, 31), date(2026, 1, 5))
        self.assertEqual((found["start"], found["end"]), ("2025-12-29", "2026-01-04"))
        found = self.summarize([], "month", date(2026, 1, 15), date(2026, 2, 1))
        self.assertEqual((found["previous_start"], found["previous_end"]), ("2025-12-01", "2025-12-31"))
        found = self.summarize([], "month", date(2025, 12, 15), date(2026, 1, 1))
        self.assertEqual((found["start"], found["end"]), ("2025-12-01", "2025-12-31"))
        self.assertEqual((found["previous_start"], found["previous_end"]), ("2025-11-01", "2025-11-30"))

    def test_unfinished_week_compares_the_same_first_days(self):
        days = [slept(f"2026-02-{n}", 400) for n in (23, 24, 25)]
        days += [slept(f"2026-02-{n}", 600) for n in (26, 27, 28)]
        days.append(slept("2026-03-01", 600))
        days += [slept(f"2026-03-0{n}", 420) for n in (2, 3, 4)]
        # On Wednesday, only Monday to Wednesday of the previous week are compared,
        # and the days are counted over the three days that have passed, not over 7.
        found = self.summarize(days, "week", date(2026, 3, 4), date(2026, 3, 4))
        self.assertTrue(found["partial"])
        self.assertEqual(found["days"], 3)
        self.assertEqual(found["previous_days"], 3)
        sleep = found["metrics"]["sleep"]
        self.assertEqual((sleep["value"], sleep["previous"], sleep["difference"]), (420, 400, 20))
        self.assertEqual((sleep["count"], sleep["previous_count"]), (3, 3))
        # Once the week is over, the whole previous week counts, and the days over 7.
        found = self.summarize(days, "week", date(2026, 3, 4), date(2026, 3, 9))
        self.assertFalse(found["partial"])
        self.assertEqual(found["days"], 7)
        self.assertEqual(found["previous_days"], 7)
        # The previous average is rounded as it is displayed, and the difference too.
        self.assertEqual(found["metrics"]["sleep"]["previous"], 514)  # 3600 / 7, rounded
        self.assertEqual(found["metrics"]["sleep"]["difference"], 420 - 514)

    def test_unfinished_month_is_capped_by_the_previous_month(self):
        # 30 first days of March cannot be compared with 30 days of February: it has 28.
        found = self.summarize([], "month", date(2026, 3, 15), date(2026, 3, 30))
        self.assertTrue(found["partial"])
        self.assertEqual(found["days"], 30)
        self.assertEqual(found["previous_days"], 28)
        found = self.summarize([], "month", date(2026, 3, 15), date(2026, 3, 15))
        self.assertEqual(found["days"], 15)
        self.assertEqual(found["previous_days"], 15)

    def test_too_few_days_shows_the_values_but_no_difference(self):
        days = [slept(f"2026-03-0{n}", 400) for n in (2, 3)]
        days += [slept(f"2026-02-{n}", 500) for n in (23, 24, 25, 26, 27)]
        found = self.summarize(days, "week", date(2026, 3, 4), date(2026, 3, 9))
        sleep = found["metrics"]["sleep"]
        self.assertEqual((sleep["value"], sleep["previous"]), (400, 500))
        self.assertIsNone(sleep["difference"])  # two nights on this side are too few
        self.assertEqual((sleep["count"], sleep["previous_count"]), (2, 5))
        days.append(slept("2026-03-04", 400))
        found = self.summarize(days, "week", date(2026, 3, 4), date(2026, 3, 9))
        self.assertEqual(found["metrics"]["sleep"]["difference"], -100)
        # The same when the previous side is too small.
        days = [slept(f"2026-03-0{n}", 400) for n in (2, 3, 4, 5, 6)]
        days += [slept(f"2026-02-{n}", 500) for n in (23, 24)]
        found = self.summarize(days, "week", date(2026, 3, 4), date(2026, 3, 9))
        self.assertEqual(found["metrics"]["sleep"]["value"], 400)
        self.assertIsNone(found["metrics"]["sleep"]["difference"])

    def test_steps_count_only_worn_days(self):
        days = [day(f"2026-03-0{n}", steps=8000, worn_minutes=700) for n in (2, 3, 4, 5)]
        days += [day(f"2026-03-0{n}", steps=100, worn_minutes=30) for n in (6, 7, 8)]  # hardly worn
        found = self.summarize(days, "week", date(2026, 3, 4), date(2026, 3, 9))
        steps = found["metrics"]["steps"]
        self.assertEqual((steps["value"], steps["count"]), (8000, 4))
        self.assertIsNone(steps["previous"])  # nothing the week before
        self.assertIsNone(steps["difference"])

    def test_bedtime_average_around_midnight(self):
        days = [slept(f"2026-03-0{n}", 400, s) for n, s in ((2, "23:50"), (3, "00:10"), (4, "23:50"), (5, "00:10"))]
        days += [slept(f"2026-02-{n}", 400, "23:40") for n in (23, 24, 25)]
        found = self.summarize(days, "week", date(2026, 3, 4), date(2026, 3, 9))
        bedtime = found["metrics"]["bedtime"]
        self.assertAlmostEqual(bedtime["value"], 0)  # 23:50 and 00:10 average to midnight
        self.assertAlmostEqual(bedtime["previous"], -20)
        self.assertAlmostEqual(bedtime["difference"], 20)

    def test_training_per_sport(self):
        root = self.dir / "device"
        for n in (2, 4, 6):
            write_session(root, date(2026, 3, n), minutes=60, distance=10000.0)
        for n in (23, 25, 27):
            write_session(root, date(2026, 2, n), minutes=30, distance=5000.0)
        write_session(root, date(2026, 3, 5), minutes=45, distance=12000.0, sport="Cycling")
        sessions = data.sessions(root, "en")
        found = self.summarize([], "week", date(2026, 3, 4), date(2026, 3, 9), sessions, root)
        running = found["training"]["Running"]
        self.assertEqual((running["count"]["value"], running["count"]["previous"]), (3, 3))
        self.assertEqual(running["count"]["difference"], 0)
        self.assertEqual((running["duration"]["value"], running["duration"]["previous"]), (3 * 3600, 3 * 1800))
        self.assertEqual(running["duration"]["difference"], 3 * 1800)
        self.assertEqual((running["distance"]["value"], running["distance"]["previous"]), (30000, 15000))
        self.assertEqual((running["days"], running["previous_days"]), (3, 3))
        cycling = found["training"]["Cycling"]
        self.assertEqual(cycling["count"]["value"], 1)
        self.assertEqual(cycling["count"]["previous"], 0)  # no session before: 0, not missing
        self.assertEqual(cycling["count"]["difference"], 1)

    def test_training_totals_always_show_the_difference(self):
        root = self.dir / "device"
        for n in (23, 25):  # two sessions the week before, none in this one
            write_session(root, date(2026, 2, n), minutes=30, distance=5000.0)
        write_session(root, date(2026, 3, 4), minutes=60, distance=10000.0, sport="Cycling")
        sessions = data.sessions(root, "en")
        found = self.summarize([], "week", date(2026, 3, 4), date(2026, 3, 9), sessions, root)
        running = found["training"]["Running"]
        self.assertEqual((running["count"]["value"], running["count"]["previous"]), (0, 2))
        self.assertEqual(running["count"]["difference"], -2)  # exact totals: always shown
        self.assertEqual(running["duration"]["value"], 0)
        self.assertEqual(running["distance"]["difference"], -10000)
        cycling = found["training"]["Cycling"]
        self.assertEqual((cycling["count"]["value"], cycling["count"]["previous"]), (1, 0))
        self.assertEqual(cycling["count"]["difference"], 1)

    def test_records_beaten_in_the_period(self):
        root = self.dir / "device"
        for n, distance in ((23, 4000.0), (24, 4500.0), (25, 5000.0)):
            write_session(root, date(2026, 2, n), minutes=30, distance=distance)
        write_session(root, date(2026, 3, 4), minutes=60, distance=15000.0)
        sessions = data.sessions(root, "en")
        days = [
            day("2026-02-23", steps=9000, sleep_minutes=380, awake_minutes=0, sleep_start="23:00"),
            day("2026-02-24", steps=9500, sleep_minutes=390, awake_minutes=0, sleep_start="23:00"),
            day("2026-02-25", steps=10000, sleep_minutes=400, awake_minutes=0, sleep_start="23:00"),
            day("2026-03-04", steps=12000),
            slept("2026-03-05", 450),
        ]
        found = self.summarize(days, "week", date(2026, 3, 4), date(2026, 3, 9), sessions, root)
        kinds = {(r["kind"], r.get("sport")): r for r in found["records"]}
        steps = kinds[("steps", None)]
        self.assertEqual((steps["value"], steps["previous"], steps["date"]), (12000, 10000, "2026-03-04"))
        self.assertEqual((kinds[("sleep", None)]["value"], kinds[("sleep", None)]["previous"]), (450, 400))
        distance = kinds[("distance", "Running")]
        self.assertEqual((distance["value"], distance["previous"]), (15000, 5000))
        self.assertIn(("duration", "Running"), kinds)
        # A record that is only equalled is not beaten, and the first one beats nothing.
        found = self.summarize(
            [
                day("2026-02-23", steps=10000),
                day("2026-02-24", steps=10000),
                day("2026-02-25", steps=10000),
                day("2026-03-04", steps=10000),
            ],
            "week",
            date(2026, 3, 4),
            date(2026, 3, 9),
        )
        self.assertEqual(found["records"], [])
        found = self.summarize([day("2026-03-04", steps=12000)], "week", date(2026, 3, 4), date(2026, 3, 9))
        self.assertEqual(found["records"], [])

    def test_records_need_three_earlier_values_to_beat(self):
        root = self.dir / "device"
        for n in (24, 25):  # only two earlier sessions of this sport
            write_session(root, date(2026, 2, n), minutes=30, distance=5000.0)
        write_session(root, date(2026, 3, 4), minutes=60, distance=15000.0)
        sessions = data.sessions(root, "en")
        days = [day("2026-02-24", steps=9000), day("2026-02-25", steps=10000), day("2026-03-04", steps=12000)]
        found = self.summarize(days, "week", date(2026, 3, 4), date(2026, 3, 9), sessions, root)
        # Two earlier days and two earlier sessions: with so few values, everything
        # would be a record, so none is shown.
        self.assertEqual(found["records"], [])

    def test_daylight_saving_time_keeps_the_wall_clock_day(self):
        root = self.dir / "device"
        # After the spring change (29 March 2026 in central Europe), a session at midnight
        # on 30 March is on the 30th, not on the 29th as a UTC conversion would say.
        write_session(root, date(2026, 3, 30), hour=0, minutes=30, offset=120)
        write_session(root, date(2026, 4, 1), hour=0, minutes=30, offset=120, seq=1)
        # On the autumn change (25 October 2026), 2:00 happens twice; both sessions are on the 25th.
        write_session(root, date(2026, 10, 25), hour=2, minutes=30, offset=120, seq=2)
        write_session(root, date(2026, 10, 25), hour=2, minutes=30, offset=60, seq=3)
        sessions = data.sessions(root, "en")
        # The week of Monday 30 March holds both sessions: on the 30th and on the 1st of April.
        # A UTC conversion would put the first one on the 29th, in the previous week.
        found = self.summarize([], "week", date(2026, 3, 30), date(2026, 4, 6), sessions, root)
        self.assertEqual(found["training"]["Running"]["count"]["value"], 2)
        found = self.summarize([], "week", date(2026, 3, 25), date(2026, 4, 6), sessions, root)
        self.assertEqual(found["training"], {})  # the session of the 30th is not in this week
        found = self.summarize([], "week", date(2026, 10, 25), date(2026, 11, 2), sessions, root)
        self.assertEqual(found["training"]["Running"]["count"]["value"], 2)  # both at 2:00, same day
        found = self.summarize([], "month", date(2026, 3, 15), date(2026, 5, 1), sessions, root)
        self.assertEqual(found["training"]["Running"]["count"]["value"], 1)  # 30 March
        found = self.summarize([], "month", date(2026, 4, 15), date(2026, 5, 1), sessions, root)
        self.assertEqual(found["training"]["Running"]["count"]["value"], 1)  # 1 April, wall clock

    def test_start_date_is_respected(self):
        root = self.dir / "device"
        data.set_start_date(root, date(2026, 3, 4))
        days = [slept(f"2026-03-0{n}", 400) for n in (2, 3, 4, 5, 6, 7, 8)]
        found = self.summarize(days, "week", date(2026, 3, 4), date(2026, 3, 9), root=root)
        self.assertEqual(found["days"], 5)  # 4 to 8 March: the days before the start date are hidden
        self.assertEqual(found["metrics"]["sleep"]["count"], 5)
        self.assertEqual(found["data_start"], "2026-03-04")
        self.assertEqual(found["previous_days"], 0)  # the previous week is entirely hidden
        self.assertIsNone(found["metrics"]["sleep"]["previous"])

    def test_device_without_heart_rate_or_sessions(self):
        days = [
            day(f"2026-03-0{n}", steps=8000, worn_minutes=700, moderate_minutes=20, vigorous_minutes=10)
            for n in (2, 3, 4, 5, 6, 7, 8)
        ]
        found = self.summarize(days, "week", date(2026, 3, 4), date(2026, 3, 9))
        self.assertIsNone(found["metrics"]["sleep"]["value"])
        self.assertIsNone(found["metrics"]["night_hr"]["value"])
        self.assertIsNone(found["metrics"]["night_hrv"]["value"])
        self.assertEqual(found["metrics"]["steps"]["value"], 8000)
        self.assertEqual(found["metrics"]["active"]["value"], 40)  # 20 moderate + 2 x 10 vigorous
        self.assertEqual(found["training"], {})
        json.dumps(found)  # the web endpoint sends this as JSON

    def test_difference_is_computed_from_the_displayed_values(self):
        days = [
            day("2026-03-02", steps=7301.6, worn_minutes=700, night_hrv=45.4),
            day("2026-03-03", steps=7302.4, worn_minutes=700, night_hrv=45.4),
            day("2026-03-04", steps=7302.4, worn_minutes=700, night_hrv=45.4),
            day("2026-02-23", steps=8396.4, worn_minutes=700, night_hrv=66.6),
            day("2026-02-24", steps=8396.4, worn_minutes=700, night_hrv=66.6),
            day("2026-02-25", steps=8396.4, worn_minutes=700, night_hrv=66.6),
        ]
        found = self.summarize(days, "week", date(2026, 3, 4), date(2026, 3, 9))
        steps = found["metrics"]["steps"]
        # The values are rounded as they are displayed, and the difference agrees with them.
        self.assertEqual((steps["value"], steps["previous"]), (7302, 8396))
        self.assertEqual(steps["difference"], 7302 - 8396)
        hrv = found["metrics"]["night_hrv"]
        self.assertEqual((hrv["value"], hrv["previous"], hrv["difference"]), (45, 67, 45 - 67))

    def test_dates_near_the_year_1_or_9999_are_refused(self):
        for period, start in (
            ("week", date(1, 1, 1)),
            ("month", date(1, 1, 15)),
            ("week", date(9999, 12, 31)),
            ("month", date(9999, 12, 15)),
        ):
            with self.subTest(period=period, start=start), self.assertRaises(ValueError):
                self.summarize([], period, start, date(2026, 3, 9))


class CliReportTest(Base):
    def setUp(self):
        super().setUp()
        build_weeks(self.dir / "AAA")

    def run_cli(self, *argv):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(["--dir", str(self.dir), "--lang", "en", *argv])
        return code, out.getvalue(), err.getvalue()

    def test_report_week(self):
        code, out, _ = self.run_cli("report", "2024-03-06")
        self.assertEqual(code, 0)
        self.assertIn("Week 2024-03-04 to 2024-03-10", out)
        lines = out.splitlines()
        # Labels are aligned in columns, without a colon, as the other commands do.
        sleep = next(l for l in lines if "7 h 20" in l)
        self.assertRegex(sleep, r"^Sleep per night +7 h 20 \(previously 6 h 40, \+40 min\), 6 of 7 days$")
        bedtime = next(l for l in lines if "23:00 (" in l)
        self.assertRegex(bedtime, r"^Bedtime +23:00 \(previously 23:00, 0 min\), 6 of 7 days$")
        hr = next(l for l in lines if "50 bpm" in l)
        self.assertRegex(hr, r"^Night HR +50 bpm \(previously 60 bpm, -10 bpm\), 6 of 7 days$")
        hrv = next(l for l in lines if "60 ms" in l)
        self.assertRegex(hrv, r"^HRV +60 ms \(previously 50 ms, \+10 ms\), 6 of 7 days$")
        steps = next(l for l in lines if "8,000 (" in l)
        self.assertRegex(steps, r"^Steps per day +8,000 \(previously 6,000, \+2000\), 7 of 7 days$")
        active = next(l for l in lines if "40 (previously" in l)
        self.assertRegex(active, r"^Active minutes per day +40 \(previously 10, \+30 min\), 7 of 7 days$")
        self.assertNotIn("higher", out)
        self.assertNotIn("lower", out)
        self.assertIn("Training", lines)
        running = next(l for l in lines if l.startswith("  Running"))
        self.assertRegex(
            running,
            r"^  Running +Sessions 3 \(previously 3, 0\), Duration 3:00:00 \(previously 1:30:00, \+90 min\),"
            r" Distance 30\.00 km \(previously 15\.00 km, \+15\.00 km\), 3 of 7 days$",
        )
        self.assertIn("Records beaten in this period", lines)
        record = next(l for l in lines if "Most steps in a day" in l)
        self.assertRegex(record, r"^  2024-03-04  Most steps in a day +8,000 \(previously 6,000\)$")
        night = next(l for l in lines if "Longest night" in l)
        self.assertRegex(night, r"^  2024-03-05  Longest night +7 h 20 \(previously 6 h 40\)$")

    def test_report_month_and_errors(self):
        code, out, _ = self.run_cli("report", "--month", "2024-03-15")
        self.assertEqual(code, 0)
        self.assertIn("Month 2024-03-01 to 2024-03-31", out)
        code, _, err = self.run_cli("report", "2024-13-01")
        self.assertEqual(code, 1)
        self.assertIn("expected a date", err)
        code, out, _ = self.run_cli("report", "2020-01-01")  # a week without any data
        self.assertEqual(code, 0)
        self.assertIn("No data in this period.", out)

    def test_dates_near_the_year_1_or_9999_are_refused(self):
        for bad in ("0001-01-01", "9999-12-31"):
            with self.subTest(bad):
                code, _, err = self.run_cli("report", bad)
                self.assertEqual(code, 1)
                self.assertIn("year 1 or 9999", err)
                self.assertNotIn("Traceback", err)


class BedtimeCliTest(Base):
    """A bedtime difference says earlier or later, never higher or lower."""

    def setUp(self):
        super().setUp()
        self.root = self.dir / "AAA"
        # Previous week (2024-02-26 to 2024-03-03): three nights beginning at 23:00.
        for n in (27, 28, 29):
            write_night(self.root, date(2024, 2, n), (2024, 2, n - 1, 23, 0), (2024, 2, n, 5, 0))

    def nights(self, start, end):
        """Three nights of the current week (2024-03-04 to 2024-03-10), beginning at start."""
        for n in (5, 6, 7):
            write_night(self.root, date(2024, 3, n), (2024, 3, n - 1, *start), (2024, 3, n, *end))

    def output(self):
        out = StringIO()
        with redirect_stdout(out):
            code = cli.main(["--dir", str(self.dir), "--lang", "en", "report", "2024-03-06"])
        return code, out.getvalue()

    def test_later(self):
        self.nights((23, 30), (5, 30))
        code, out = self.output()
        self.assertEqual(code, 0)
        line = next(l for l in out.splitlines() if "23:30 (" in l)
        self.assertRegex(line, r"^Bedtime +23:30 \(previously 23:00, 30 min later\), 3 of 7 days$")
        self.assertNotIn("higher", out)

    def test_earlier(self):
        self.nights((22, 30), (4, 30))
        code, out = self.output()
        self.assertEqual(code, 0)
        line = next(l for l in out.splitlines() if "22:30 (" in l)
        self.assertRegex(line, r"^Bedtime +22:30 \(previously 23:00, 30 min earlier\), 3 of 7 days$")
        self.assertNotIn("lower", out)


class ReportTextTest(Base):
    def test_french_wordings(self):
        i18n.use("fr")
        self.assertEqual(i18n.t("web.report.before", value="7 h 20"), "avant : 7 h 20")
        self.assertEqual(
            i18n.t("web.report.partial", n=1),
            "Période en cours : comparée au 1 premier jour de la période précédente.",
        )
        self.assertEqual(i18n.t("web.report.later"), "plus tard")
        self.assertEqual(i18n.t("web.report.earlier"), "plus tôt")

    def test_removed_words_are_gone(self):
        for code in ("en", "fr"):
            catalog = i18n.catalog(code)
            for key in ("web.report.higher", "web.report.lower", "web.report.same"):
                with self.subTest(code=code, key=key):
                    self.assertNotIn(key, catalog)


class WebReportTest(Base):
    def setUp(self):
        super().setUp()
        root = self.dir / "copy"
        build_weeks(root / "AAA")
        self.app = App(root)
        self.server = make_server(self.app, 0)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.cookie = f"nanuk-sync-{self.server.server_port}={self.app.token}"

    def get(self, path):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        self.addCleanup(connection.close)
        connection.request("GET", path, headers={"Cookie": self.cookie})
        response = connection.getresponse()
        return response.status, json.loads(response.read())

    def test_report_endpoint(self):
        status, found = self.get("/api/AAA/report?period=week&start=2024-03-06")
        self.assertEqual(status, 200)
        self.assertEqual((found["start"], found["end"]), ("2024-03-04", "2024-03-10"))
        self.assertEqual((found["previous_start"], found["previous_end"]), ("2024-02-26", "2024-03-03"))
        self.assertFalse(found["partial"])  # that week is long over
        self.assertEqual(found["days"], 7)
        sleep = found["metrics"]["sleep"]
        self.assertEqual((sleep["value"], sleep["previous"], sleep["difference"]), (440, 400, 40))
        self.assertEqual((sleep["count"], sleep["previous_count"]), (6, 5))
        self.assertEqual(found["metrics"]["steps"]["value"], 8000)
        self.assertEqual(found["metrics"]["steps"]["difference"], 2000)
        self.assertEqual(found["training"]["Running"]["count"]["value"], 3)
        self.assertEqual(found["training"]["Running"]["count"]["difference"], 0)  # totals: always shown
        self.assertEqual((found["data_start"], found["data_end"]), ("2024-02-26", "2024-03-10"))
        self.assertIn("steps", {r["kind"] for r in found["records"]})
        status, found = self.get("/api/AAA/report?period=month&start=2024-03-15")
        self.assertEqual(status, 200)
        self.assertEqual((found["start"], found["end"]), ("2024-03-01", "2024-03-31"))

    def test_report_endpoint_errors_and_defaults(self):
        self.assertEqual(self.get("/api/AAA/report?period=day")[0], 400)
        self.assertEqual(self.get("/api/AAA/report?start=not-a-date")[0], 400)
        self.assertEqual(self.get("/api/AAA/report?start=0001-01-01")[0], 400)
        self.assertEqual(self.get("/api/AAA/report?start=9999-12-31")[0], 400)
        status, found = self.get("/api/AAA/report")  # the period of today, whatever it is
        self.assertEqual(status, 200)
        self.assertIn("metrics", found)

    def test_print_stylesheet_forces_light_colours(self):
        # The chart fills (.f0-.f3, .z1-.z5), the lines and the SVG text use these
        # variables; the print block must override them with plain light values.
        css = (Path(cli.__file__).parent / "static" / "app.css").read_text("utf-8")
        printed = css[css.index("@media print") :]
        for name in (
            "--s1",
            "--s2",
            "--s3",
            "--axis",
            "--grid",
            "--muted",
            "--ink",
            "--surface",
            "--z1",
            "--z2",
            "--z3",
            "--z4",
            "--z5",
        ):
            with self.subTest(name):
                self.assertRegex(printed, rf"{re.escape(name)}:\s*#[0-9a-fA-F]{{6}}\b")


if __name__ == "__main__":
    unittest.main()
