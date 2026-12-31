"""Tests for home.py, the home page of the web app. Invented data only."""

import http.client
import json
import sys
import tempfile
import threading
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from statistics import median

sys.path.insert(0, str(Path(__file__).parent))
from fake import clock, local, packed

from nanuk_sync import data, home, i18n, weight, wire
from nanuk_sync.web import App, make_server

SERIAL = "INVENTED001"
TODAY = date(2026, 3, 10)  # a Tuesday
KEYS = {
    "today",
    "last",
    "sentences",
    "night",
    "night_hr",
    "night_hrv",
    "breathing",
    "balance",
    "activity",
    "weight",
    "session",
    "week",
}


def put(root, name, content):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def dsum(root, day, steps, minutes=(0, 480, 500, 400, 30, 10, 15, 5)):
    """The summary of a day: steps, and the eight clocks that give worn and active minutes."""
    times = [wire.message(n, clock(m // 60, m % 60)) for n, m in enumerate(minutes, 1)]
    fields = [wire.message(1, [wire.uint(1, day.year)]), wire.uint(2, steps), wire.message(7, times)]
    put(root, f"U/0/{day:%Y%m%d}/DSUM/DSUM.BPB", wire.serialize(fields))


def night(root, end, start, stop, hr=None, hrv=None, phases=((0, -5),), breath=None, balance=None):
    """A night in the folder of the day it ends, with an optional heart rate and variability."""
    fields = [wire.message(1, local(*start)), wire.message(2, local(*stop))]
    for at, state in phases:
        fields.append(wire.message(5, [wire.uint(1, at), wire.uint(2, state)]))
    put(root, f"U/0/{end:%Y%m%d}/SLEEP/SLEEPRES.BPB", wire.serialize(fields))
    if hr is not None or hrv is not None:
        fields = []
        if hr is not None:
            fields.append(wire.uint(8, round(60000 / hr)))
        if hrv is not None:
            fields.append(wire.uint(9, hrv))
        if breath is not None:
            fields.append(wire.uint(10, breath))
        if balance is not None:
            fields.append(wire.float32(3, balance))
        put(root, f"U/0/{end:%Y%m%d}/NR/NR.BPB", wire.serialize(fields))


def session(root, day, hour=10, track=((45.0, 4.0), (45.001, 4.001))):
    """One session of one hour on `day`; track holds its (lat, lon) positions, or None for none."""
    prefix = f"U/0/{day:%Y%m%d}/E/100000/"
    start = local(day.year, day.month, day.day, hour, 0)
    length = clock(1, 0, 0)
    put(
        root,
        prefix + "TSESS.BPB",
        wire.serialize([wire.message(1, start), wire.message(5, length), wire.float32(6, 5000.0)]),
    )
    put(
        root,
        prefix + "00/BASE.BPB",
        wire.serialize(
            [
                wire.message(1, start),
                wire.message(2, length),
                wire.message(3, [wire.uint(1, 1)]),
                wire.float32(4, 5000.0),
            ]
        ),
    )
    put(root, prefix + "00/SPORT.BPB", wire.serialize([wire.message(1, [wire.uint(1, 1)])]))
    if track:
        put(
            root,
            prefix + "00/ROUTE.BPB",
            wire.serialize(
                [
                    packed(1, [i * 60000 for i in range(len(track))]),
                    packed(2, [p[0] for p in track], "<d"),
                    packed(3, [p[1] for p in track], "<d"),
                ]
            ),
        )


def day(iso, **values):
    return data.Day(iso, **values)


class Base(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = Path(directory.name)
        self.root = self.dir / SERIAL
        self.root.mkdir()
        i18n.use("en")


class PastTest(unittest.TestCase):
    def test_the_past_is_strictly_before_the_date_and_at_most_365_days_old(self):
        days = [
            day("2026-03-09", night_hr=50),  # 1 day before: counts
            day("2026-03-10", night_hr=99),  # the value itself: never
            day("2025-03-11", night_hr=40),  # 364 days before: counts
            day("2025-03-10", night_hr=41),  # 365 days before: counts
            day("2025-03-09", night_hr=42),  # 366 days before: too old
        ]
        self.assertEqual(home._past(days, "night_hr", date(2026, 3, 10)), [41, 40, 50])

    def test_at_most_60_values(self):
        first = date(2026, 3, 9) - timedelta(days=99)
        days = [day((first + timedelta(days=i)).isoformat(), night_hr=i) for i in range(100)]
        found = home._past(days, "night_hr", date(2026, 3, 10))
        self.assertEqual(len(found), 60)
        self.assertEqual((found[0], found[-1]), (40, 99))

    def test_the_past_uses_what_counts_as_a_day(self):
        days = [
            day("2026-03-08", steps=5000, worn_minutes=700),
            day("2026-03-09", steps=9000, worn_minutes=60),  # hardly worn: does not count
        ]
        self.assertEqual(home._past(days, "steps", date(2026, 3, 10)), [5000])


class BandTest(unittest.TestCase):
    def test_the_band_holds_8_of_10_past_values(self):
        low, high, usual = home._band(list(range(1, 15)))
        self.assertAlmostEqual(low, 2.3)  # 10th percentile, method "inclusive"
        self.assertAlmostEqual(high, 12.7)  # 90th percentile
        self.assertAlmostEqual(usual, 7.5)  # median


class MetricTest(unittest.TestCase):
    def test_none_when_the_metric_was_never_measured(self):
        self.assertIsNone(home._metric([], "night_hr"))
        self.assertIsNone(home._metric([day("2026-03-10", steps=100)], "night_hr"))

    def test_the_last_value_and_its_series_over_14_consecutive_days(self):
        days = [day("2026-03-08", night_hr=48), day("2026-03-10", night_hr=50)]
        found = home._metric(days, "night_hr")
        self.assertEqual(found["date"], "2026-03-10")
        self.assertEqual(found["value"], 50)
        self.assertEqual(len(found["series"]), 14)
        self.assertEqual(found["series"][0], {"date": "2026-02-25", "value": None})
        self.assertEqual(found["series"][-3], {"date": "2026-03-08", "value": 48})
        self.assertEqual(found["series"][-2], {"date": "2026-03-09", "value": None})  # a gap
        self.assertEqual(found["series"][-1], {"date": "2026-03-10", "value": 50})
        self.assertEqual(found["count"], 1)
        self.assertIsNone(found["low"])

    def test_13_past_nights_give_no_band(self):
        days = [day((TODAY - timedelta(days=i)).isoformat(), night_hr=50) for i in range(14)]
        found = home._metric(days, "night_hr")
        self.assertEqual(found["count"], 13)
        self.assertIsNone(found["low"])
        self.assertIsNone(found["high"])
        self.assertIsNone(found["usual"])

    def test_14_past_nights_give_a_band(self):
        days = [day((TODAY - timedelta(days=i)).isoformat(), night_hr=40 + i) for i in range(15)]
        found = home._metric(days, "night_hr")
        self.assertEqual(found["count"], 14)
        self.assertAlmostEqual(found["low"], 42.3)
        self.assertAlmostEqual(found["high"], 52.7)
        self.assertAlmostEqual(found["usual"], 47.5)


class ActivityTest(unittest.TestCase):
    def test_none_without_a_counted_day(self):
        self.assertIsNone(home._activity([], TODAY))
        self.assertIsNone(home._activity([day("2026-03-09", steps=100, worn_minutes=60)], TODAY))

    def test_today_counts_at_once(self):
        # Worn for an hour so far: the page shows today's steps, not those of the last full day.
        days = [day("2026-03-08", steps=7000, worn_minutes=700), day("2026-03-10", steps=100, worn_minutes=60)]
        found = home._activity(days, TODAY)
        self.assertEqual((found["date"], found["steps"], found["today"]), ("2026-03-10", 100, True))
        self.assertIsNone(home._activity([day("2026-03-10", steps=0, worn_minutes=0)], TODAY))

    def test_the_last_counted_day(self):
        days = [
            day("2026-03-09", steps=7000, worn_minutes=700, moderate_minutes=30, vigorous_minutes=10),
            day("2026-03-10", steps=8000, worn_minutes=700, moderate_minutes=40, vigorous_minutes=20),
        ]
        found = home._activity(days, TODAY)
        self.assertEqual(found["date"], "2026-03-10")
        self.assertEqual(found["steps"], 8000)
        self.assertEqual(found["active"], 80)  # 40 + 2 * 20
        self.assertTrue(found["today"])
        self.assertEqual([s["value"] for s in found["series"]], [None] * 5 + [7000, 8000])  # seven calendar days
        self.assertIsNone(found["usual"])  # one past day: under 14

    def test_yesterday_is_not_today_and_active_can_be_null(self):
        found = home._activity([day("2026-03-09", steps=100, worn_minutes=700)], TODAY)
        self.assertFalse(found["today"])
        self.assertIsNone(found["active"])

    def test_the_series_holds_the_last_seven_counted_days_and_the_usual_steps(self):
        first = TODAY - timedelta(days=19)
        days = [
            day((first + timedelta(days=i)).isoformat(), steps=7000 + i, worn_minutes=700, moderate_minutes=10)
            for i in range(20)
        ]
        found = home._activity(days, TODAY)
        self.assertEqual(len(found["series"]), 7)
        self.assertEqual(found["series"][0]["date"], (TODAY - timedelta(days=6)).isoformat())
        self.assertEqual(found["series"][-1]["value"], 7019)
        self.assertEqual(found["usual"], round(median([7000 + i for i in range(19)])))


class WeightTest(unittest.TestCase):
    def test_the_series_covers_the_30_days_before_the_last_weigh_in(self):
        weigh_ins = [
            {"id": "a", "time": "2026-02-07T07:00:00", "kg": 70.0},  # exactly 30 days before: counts
            {"id": "b", "time": "2026-02-06T07:00:00", "kg": 69.0},  # 31 days before: too old
            {"id": "c", "time": "2026-03-08T07:00:00", "kg": 71.0},  # the day before: counts
            {"id": "d", "time": "2026-03-09T07:00:00", "kg": 70.5},  # the last day itself: averaged with the next one
            {"id": "e", "time": "2026-03-09T08:00:00", "kg": 70.7},
        ]
        found = home._weight(weigh_ins)
        self.assertEqual(found["time"], "2026-03-09T08:00:00")
        self.assertEqual(found["kg"], 70.7)
        self.assertEqual(
            found["series"],
            [
                {"date": "2026-02-07", "value": 70.0},
                {"date": "2026-03-08", "value": 71.0},
                {"date": "2026-03-09", "value": 70.6},
            ],
        )

    def test_daily_averages_and_no_weigh_in(self):
        self.assertIsNone(home._weight([]))
        weigh_ins = [
            {"id": "a", "time": "2026-03-01T07:00:00", "kg": 70.0},
            {"id": "b", "time": "2026-03-01T08:00:00", "kg": 71.0},
            {"id": "c", "time": "2026-03-09T07:00:00", "kg": 70.5},
        ]
        found = home._weight(weigh_ins)
        self.assertEqual(
            [(s["date"], s["value"]) for s in found["series"]], [("2026-03-01", 70.5), ("2026-03-09", 70.5)]
        )


class SentencesTest(unittest.TestCase):
    def setUp(self):
        i18n.use("en")

    def fact(self, when, value, past):
        return {"date": when, "value": value, "past": past}

    def test_no_data_at_all(self):
        self.assertEqual(home.sentences(None, None, TODAY, None, True), [i18n.t("web.empty")])

    def test_no_night_at_all(self):
        self.assertEqual(home.sentences(None, None, TODAY, TODAY, False), [i18n.t("web.no_nights")])

    def test_within_the_band(self):
        found = home.sentences(self.fact(TODAY, 470, [480] * 14), None, TODAY, TODAY, False)
        self.assertEqual(len(found), 1)
        self.assertIn("Last night", found[0])
        self.assertIn("7 h 50", found[0])
        self.assertIn("within your usual range", found[0])

    def test_the_edges_of_the_band_and_of_the_gap(self):
        def sentence(value):
            return home.sentences(self.fact(TODAY, value, [480] * 14), None, TODAY, TODAY, False)[0]

        self.assertIn("within your usual range", sentence(480))  # on the band
        self.assertIn("within your usual range", sentence(481))  # outside, but 1 minute from the median
        self.assertIn("within your usual range", sentence(451))  # 29 minutes: under the gap
        self.assertIn("shorter than usual (8 h 00)", sentence(450))  # exactly 30 minutes: counts
        self.assertIn("longer than usual (8 h 00)", sentence(510))
        self.assertIn("shorter than usual (8 h 00)", sentence(440))

    def test_the_heart_sentence(self):
        def sentence(value):
            return home.sentences(None, self.fact(TODAY, value, [50] * 14), TODAY, TODAY, False)[0]

        self.assertIn("lower than usual (50)", sentence(46))
        self.assertIn("higher than usual (50)", sentence(54))
        self.assertIn("within your usual range", sentence(52))  # 2 bpm: under the gap
        self.assertIn("higher than usual (50)", sentence(53))  # exactly 3 bpm: counts
        self.assertIn("within your usual range", sentence(50))  # on the band

    def test_a_heart_sentence_without_sleep_never_says_that_no_night_exists(self):
        found = home.sentences(None, self.fact(TODAY, 46, [50] * 14), TODAY, TODAY, False)
        self.assertEqual(found, ["Last night: heart at 46 bpm, lower than usual (50)."])

    def test_the_heart_of_another_night_is_dated(self):
        night = self.fact(TODAY, 480, [480] * 14)
        found = home.sentences(night, self.fact(date(2026, 3, 8), 50, [50] * 14), TODAY, TODAY, False)
        self.assertEqual(found[1], "Night of 8 March 2026: heart at 50 bpm, within your usual range.")

    def test_fewer_than_14_past_nights_says_how_many_more_are_needed(self):
        found = home.sentences(self.fact(TODAY, 480, [480] * 13), None, TODAY, TODAY, False)[0]
        self.assertIn("1 more night is needed", found)
        found = home.sentences(self.fact(TODAY, 480, [480] * 5), None, TODAY, TODAY, False)[0]
        self.assertIn("9 more nights are needed", found)
        found = home.sentences(None, self.fact(TODAY, 50, [50] * 13), TODAY, TODAY, False)[0]
        self.assertIn("1 more night is needed", found)

    def test_an_older_night_is_dated(self):
        when = date(2026, 3, 8)
        found = home.sentences(self.fact(when, 480, [480] * 14), None, TODAY, TODAY, False)[0]
        self.assertIn("Night of 8 March 2026", found)
        self.assertNotIn("Last night", found)

    def test_stale_data_comes_first_and_the_others_keep_their_date(self):
        last = TODAY - timedelta(days=3)
        night = self.fact(last, 480, [480] * 14)
        heart = self.fact(last, 50, [50] * 14)
        found = home.sentences(night, heart, TODAY, last, False)
        self.assertEqual(len(found), 2)  # never more than two sentences
        self.assertIn("The latest data is from 7 March 2026", found[0])
        self.assertIn("Night of 7 March 2026", found[1])
        self.assertNotIn("Last night", found[1])

    def test_two_days_old_is_not_stale(self):
        last = TODAY - timedelta(days=2)
        found = home.sentences(self.fact(last, 480, [480] * 14), None, TODAY, last, False)
        self.assertEqual(len(found), 1)
        self.assertNotIn("latest data", found[0])

    def test_french(self):
        i18n.use("fr")
        night = self.fact(TODAY, 444, [480] * 14)
        heart = self.fact(TODAY, 46, [50] * 14)
        found = home.sentences(night, heart, TODAY, TODAY, False)
        self.assertEqual(len(found), 2)
        self.assertIn("Cette nuit", found[0])
        self.assertIn("vous avez dormi 7 h 24", found[0])
        self.assertIn("moins longtemps que d'habitude (8 h 00)", found[0])
        self.assertIn("Cœur à 46 bpm", found[1])
        self.assertIn("plus bas que d'habitude (50)", found[1])


class HomeTest(Base):
    def test_no_data_at_all(self):
        found = home.home(self.root, TODAY, "en")
        self.assertEqual(set(found), KEYS)
        self.assertEqual(found["today"], "2026-03-10")
        self.assertIsNone(found["last"])
        self.assertEqual(found["sentences"], [i18n.t("web.empty")])
        for key in ("night", "night_hr", "night_hrv", "breathing", "balance", "activity", "weight", "session"):
            self.assertIsNone(found[key])
        self.assertEqual(
            found["week"],
            {"start": "2026-03-09", "sessions": 0, "seconds": 0, "before_sessions": 0, "before_seconds": 0},
        )

    def test_every_field(self):
        self.assertEqual(TODAY.weekday(), 1)  # a Tuesday: the week began yesterday
        first = TODAY - timedelta(days=18)
        for i in range(19):
            end = first + timedelta(days=i)
            begin = end - timedelta(days=1)
            start = (begin.year, begin.month, begin.day, 23, 0)
            if end == TODAY:
                night(self.root, end, start, (end.year, end.month, end.day, 6, 24), hr=46, hrv=55)
                dsum(self.root, end, 8000)
            else:
                night(self.root, end, start, (end.year, end.month, end.day, 7, 0), hr=50, hrv=60)
                dsum(self.root, end, 7000)
        weight.add(self.root, datetime(2026, 3, 1, 7, 0), 70.0)
        weight.add(self.root, datetime(2026, 3, 5, 7, 0), 70.5)
        weight.add(self.root, datetime(2026, 3, 5, 8, 0), 71.0)
        weight.add(self.root, datetime(2026, 3, 9, 7, 0), 70.2)
        session(self.root, date(2026, 3, 2))
        session(self.root, date(2026, 3, 4), track=None)  # last week, outside the compared days
        session(self.root, date(2026, 3, 9))
        session(self.root, TODAY)

        found = home.home(self.root, TODAY, "en")
        self.assertEqual(set(found), KEYS)
        self.assertEqual((found["today"], found["last"]), ("2026-03-10", "2026-03-10"))

        self.assertEqual(len(found["sentences"]), 2)
        self.assertIn("Last night", found["sentences"][0])
        self.assertIn("7 h 24", found["sentences"][0])
        self.assertIn("shorter than usual (8 h 00)", found["sentences"][0])
        self.assertEqual(found["sentences"][1], "Heart at 46 bpm, lower than usual (50).")
        self.assertIn("lower than usual (50)", found["sentences"][1])

        self.assertEqual(
            found["night"],
            {
                "date": "2026-03-10",
                "minutes": 444,
                "awake": 0,
                "start": "23:00",
                "end": "06:24",
                "seconds": 26640.0,
                "stages": True,
                "phases": [{"at": 0, "stage": "light"}],
            },
        )

        hr = found["night_hr"]
        self.assertEqual((hr["date"], hr["value"], hr["count"]), ("2026-03-10", 46, 18))
        self.assertEqual((hr["low"], hr["high"], hr["usual"]), (50.0, 50.0, 50.0))
        self.assertEqual(len(hr["series"]), 14)
        self.assertEqual(hr["series"][0], {"date": "2026-02-25", "value": 50})
        self.assertEqual(hr["series"][-1], {"date": "2026-03-10", "value": 46})
        hrv = found["night_hrv"]
        self.assertEqual((hrv["value"], hrv["count"], hrv["usual"]), (55, 18, 60.0))

        activity = found["activity"]
        self.assertEqual((activity["date"], activity["steps"], activity["active"]), ("2026-03-10", 8000, 80))
        self.assertTrue(activity["today"])
        self.assertEqual(activity["usual"], 7000)
        expected = [(TODAY - timedelta(days=n)).isoformat() for n in range(6, -1, -1)]
        self.assertEqual([s["date"] for s in activity["series"]], expected)
        self.assertEqual([s["value"] for s in activity["series"]], [7000] * 6 + [8000])

        self.assertEqual(
            found["weight"],
            {
                "time": "2026-03-09T07:00:00",
                "kg": 70.2,
                "series": [
                    {"date": "2026-03-01", "value": 70.0},
                    {"date": "2026-03-05", "value": 70.75},
                    {"date": "2026-03-09", "value": 70.2},
                ],
            },
        )

        found_session = found["session"]
        self.assertEqual(found_session["id"], "20260310-100000")
        self.assertEqual(found_session["title"], "Sport 1")
        self.assertEqual(found_session["start"], "2026-03-10T10:00:00+01:00")
        self.assertEqual((found_session["duration"], found_session["distance"]), (3600.0, 5000.0))
        track = found_session["track"]
        self.assertEqual(len(track), 2)
        for x, y in track:
            self.assertTrue(0.0 <= x <= 1.0 and 0.0 <= y <= 1.0)
        self.assertEqual((track[0][1], track[1][1]), (1.0, 0.0))  # y downwards: the north is up
        self.assertLess(track[0][0], track[1][0])  # the west is left
        self.assertAlmostEqual(track[0][0], 0.14, delta=0.02)
        self.assertAlmostEqual(track[1][0], 0.86, delta=0.02)

        self.assertEqual(
            found["week"],
            {"start": "2026-03-09", "sessions": 2, "seconds": 7200, "before_sessions": 1, "before_seconds": 3600},
        )

    def test_breathing_and_balance(self):
        for n, (breath, balance) in enumerate(((4000, -2.54), (5000, 12.0), (4800, -100.0))):
            end = date(2026, 3, 8 + n)
            begin = end - timedelta(days=1)
            start, stop = (begin.year, begin.month, begin.day, 23, 0), (end.year, end.month, end.day, 7, 0)
            night(self.root, end, start, stop, hr=50, hrv=60, breath=breath, balance=balance)
        found = home.home(self.root, TODAY, "en")
        self.assertEqual((found["breathing"]["date"], found["breathing"]["value"]), ("2026-03-10", 12.5))
        self.assertEqual([s["value"] for s in found["breathing"]["series"]][-3:], [15.0, 12.0, 12.5])
        self.assertIsNone(found["breathing"]["low"])  # under 14 past nights
        balance = found["balance"]
        # -100 means not computed: the last night is shown without a value, never an older one as if it were new.
        self.assertEqual((balance["date"], balance["value"]), ("2026-03-10", None))
        self.assertEqual([s["value"] for s in balance["series"]][-4:], [None, -2.5, 12.0, None])

    def test_impossible_breathing_and_no_balance(self):
        start, stop = (2026, 3, 9, 23, 0), (2026, 3, 10, 7, 0)
        for breath in (0, 1000, 60000, 2**64 - 1):
            with self.subTest(breath):
                night(self.root, TODAY, start, stop, hr=50, hrv=60, breath=breath)
                found = home.home(self.root, TODAY, "en")
                self.assertIsNone(found["breathing"])
                self.assertIsNone(found["balance"])

    def test_only_sleep(self):
        night(self.root, TODAY, (2026, 3, 9, 23, 0), (2026, 3, 10, 7, 0))
        found = home.home(self.root, TODAY, "en")
        self.assertEqual(found["night"]["minutes"], 480)
        self.assertIsNone(found["night_hr"])
        self.assertIsNone(found["night_hrv"])
        self.assertIsNone(found["activity"])
        self.assertIsNone(found["session"])
        self.assertIsNone(found["weight"])
        self.assertEqual(found["last"], "2026-03-10")
        self.assertEqual(len(found["sentences"]), 1)
        self.assertIn("14 more nights are needed", found["sentences"][0])

    def test_night_includes_awake_minutes(self):
        night(
            self.root,
            TODAY,
            (2026, 3, 9, 23, 0),
            (2026, 3, 10, 7, 0),
            phases=((0, -2), (600, -5)),
        )
        found = home.home(self.root, TODAY, "en")
        self.assertEqual(found["night"]["awake"], 10)
        self.assertEqual(found["night"]["minutes"], 470)

    def test_only_sessions(self):
        when = TODAY - timedelta(days=10)
        session(self.root, when, track=None)
        found = home.home(self.root, TODAY, "en")
        self.assertIsNone(found["night"])
        self.assertIsNone(found["activity"])
        self.assertEqual(found["last"], when.isoformat())
        found_session = found["session"]
        self.assertEqual(found_session["id"], f"{when:%Y%m%d}-100000")
        self.assertIsNone(found_session["track"])  # no position
        self.assertEqual((found_session["duration"], found_session["distance"]), (3600.0, 5000.0))
        self.assertEqual(found["week"]["sessions"], 0)
        self.assertEqual(len(found["sentences"]), 2)
        self.assertIn("latest data", found["sentences"][0])  # 10 days old: invite to sync

    def test_only_weight(self):
        weight.add(self.root, datetime(2026, 3, 9, 7, 0), 70.2)
        found = home.home(self.root, TODAY, "en")
        self.assertIsNone(found["last"])  # a weigh-in comes from the scale, not from the watch
        self.assertEqual(found["weight"]["kg"], 70.2)
        self.assertEqual(found["weight"]["series"], [{"date": "2026-03-09", "value": 70.2}])
        self.assertEqual(found["sentences"], [i18n.t("web.no_nights")])

    def test_the_start_date_hides_older_days(self):
        night(self.root, date(2026, 3, 8), (2026, 3, 7, 23, 0), (2026, 3, 8, 7, 0), hr=50)
        night(self.root, TODAY, (2026, 3, 9, 23, 0), (2026, 3, 10, 7, 0), hr=46)
        data.set_start_date(self.root, date(2026, 3, 9))
        found = home.home(self.root, TODAY, "en")
        self.assertEqual(found["night"]["date"], "2026-03-10")
        self.assertEqual(found["night_hr"]["count"], 0)  # the older night is hidden
        self.assertIsNone(found["night_hr"]["low"])
        self.assertEqual(found["last"], "2026-03-10")

    def test_gaps_in_the_series(self):
        night(self.root, date(2026, 3, 8), (2026, 3, 7, 23, 0), (2026, 3, 8, 7, 0), hr=50, hrv=60)
        night(self.root, TODAY, (2026, 3, 9, 23, 0), (2026, 3, 10, 7, 0), hr=46, hrv=55)
        found = home.home(self.root, TODAY, "en")
        series = found["night_hr"]["series"]
        self.assertEqual(len(series), 14)
        self.assertEqual(series[-1], {"date": "2026-03-10", "value": 46})
        self.assertEqual(series[-2], {"date": "2026-03-09", "value": None})
        self.assertEqual(series[-3], {"date": "2026-03-08", "value": 50})
        self.assertEqual(found["night_hr"]["count"], 1)

    def test_a_long_track_is_reduced_to_60_points(self):
        track = [(45.0 + i * 0.0001, 4.0 + i * 0.0001) for i in range(100)]
        session(self.root, TODAY, track=track)
        found = home.home(self.root, TODAY, "en")
        kept = found["session"]["track"]
        self.assertEqual(len(kept), 60)
        for x, y in kept:
            self.assertTrue(0.0 <= x <= 1.0 and 0.0 <= y <= 1.0)
        self.assertEqual((kept[0][1], kept[-1][1]), (1.0, 0.0))  # the first and last points are kept

    def test_a_week_that_begins_today(self):
        monday = TODAY - timedelta(days=TODAY.weekday())
        session(self.root, monday)
        session(self.root, monday - timedelta(days=7))
        found = home.home(self.root, monday, "en")
        self.assertEqual(
            found["week"],
            {
                "start": monday.isoformat(),
                "sessions": 1,
                "seconds": 3600,
                "before_sessions": 1,
                "before_seconds": 3600,
            },
        )

    def test_a_week_across_a_new_year(self):
        today = date(2027, 1, 1)  # a Friday
        self.assertEqual(today.weekday(), 4)
        session(self.root, date(2026, 12, 31))
        session(self.root, date(2026, 12, 24))
        found = home.home(self.root, today, "en")
        self.assertEqual(found["week"]["start"], "2026-12-28")
        self.assertEqual(found["week"]["sessions"], 1)
        self.assertEqual(found["week"]["before_sessions"], 1)

    def test_a_future_date_in_the_files(self):
        night(self.root, TODAY, (2026, 3, 9, 23, 0), (2026, 3, 10, 7, 0), hr=50)
        dsum(self.root, TODAY + timedelta(days=5), 3000)  # a wrong clock
        session(self.root, TODAY + timedelta(days=10))
        found = home.home(self.root, TODAY, "en")
        self.assertEqual(found["last"], (TODAY + timedelta(days=10)).isoformat())
        self.assertNotIn("latest data", found["sentences"][0])  # future data is not old
        self.assertEqual(found["week"]["sessions"], 0)  # the future session is not this week
        self.assertEqual(found["activity"]["date"], (TODAY + timedelta(days=5)).isoformat())
        self.assertFalse(found["activity"]["today"])

    def test_french(self):
        i18n.use("fr")
        night(self.root, TODAY, (2026, 3, 9, 23, 0), (2026, 3, 10, 6, 24), hr=46)
        found = home.home(self.root, TODAY, "fr")
        self.assertEqual(len(found["sentences"]), 2)
        self.assertIn("vous avez dormi 7 h 24", found["sentences"][0])
        self.assertIn("Encore 14 nuits", found["sentences"][0])
        self.assertIn("Cœur à 46 bpm", found["sentences"][1])


class HttpTest(Base):
    def setUp(self):
        super().setUp()
        self.app = App(self.dir)
        self.addCleanup(self.app.stop)
        self.server = make_server(self.app, 0)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.cookie = f"nanuk-sync-{self.server.server_port}={self.app.token}"

    def request(self, path, **headers):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        self.addCleanup(connection.close)
        connection.request("GET", path, headers={"Cookie": self.cookie, **headers})
        response = connection.getresponse()
        return response.status, json.loads(response.read())

    def test_the_home_route(self):
        today = date.today()
        eve = today - timedelta(days=1)
        night(
            self.root,
            today,
            (eve.year, eve.month, eve.day, 23, 0),
            (today.year, today.month, today.day, 7, 0),
            hr=50,
        )
        status, found = self.request(f"/api/{SERIAL}/home")
        self.assertEqual(status, 200)
        self.assertEqual(set(found), KEYS)
        self.assertEqual(found["today"], today.isoformat())
        self.assertEqual(found["last"], today.isoformat())
        self.assertEqual(found["night"]["date"], today.isoformat())
        self.assertEqual(found["night_hr"]["value"], 50)
        self.assertEqual(len(found["sentences"]), 2)

    def test_the_language_of_the_request(self):
        today = date.today()
        eve = today - timedelta(days=1)
        night(
            self.root,
            today,
            (eve.year, eve.month, eve.day, 23, 0),
            (today.year, today.month, today.day, 7, 0),
        )
        status, found = self.request(f"/api/{SERIAL}/home", **{"Accept-Language": "fr"})
        self.assertEqual(status, 200)
        self.assertIn("vous avez dormi", found["sentences"][0])

    def test_the_token_is_required(self):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        self.addCleanup(connection.close)
        connection.request("GET", f"/api/{SERIAL}/home")
        self.assertEqual(connection.getresponse().status, 403)

    def test_an_unknown_serial_has_no_data(self):
        status, found = self.request("/api/INVENTED002/home")
        self.assertEqual(status, 200)
        self.assertIsNone(found["last"])
        self.assertIsNone(found["night"])
        self.assertEqual(found["sentences"], [i18n.t("web.empty")])


if __name__ == "__main__":
    unittest.main()
