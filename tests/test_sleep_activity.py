"""Tests for sleep derived from activity classes, and for the start date of a device."""

import http.client
import json
import os
import sys
import tempfile
import threading
import unittest
import zipfile
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
from io import StringIO
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
from fake import FakeWatch, local, packed, session_files

from nanuk_sync import backup, cli, data, i18n, settings, wire
from nanuk_sync.device import Port, Watch
from nanuk_sync.sync import pull
from nanuk_sync.web import App, make_server


def put(root, name, content):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def asampl(entries, first=(2026, 1, 1, 0, 0), minutes=1440, steps=30):
    """An ASAMPL file from `first` for `minutes` minutes, with `steps` steps in its last minutes."""
    counts = [0] * minutes
    for i in range(max(0, minutes - steps), minutes):
        counts[i] = 1
    fields = [
        wire.message(1, local(*first)),
        wire.message(3, [wire.uint(2, 1)]),  # one minute per sample
        packed(5, counts),
    ]
    for kind, when in entries:
        fields.append(wire.message(7, [wire.uint(1, kind), wire.message(2, local(*when)), wire.float32(3, 0.0)]))
    return wire.serialize(fields)


def asampl_zoned(entries, first, first_offset, minutes=1440, steps=30):
    """An ASAMPL file whose start and class entries carry their own UTC offsets (minutes)."""
    counts = [0] * minutes
    for i in range(max(0, minutes - steps), minutes):
        counts[i] = 1
    fields = [
        wire.message(1, local(*first, offset=first_offset)),
        wire.message(3, [wire.uint(2, 1)]),  # one minute per sample
        packed(5, counts),
    ]
    for kind, when, offset in entries:
        fields.append(
            wire.message(7, [wire.uint(1, kind), wire.message(2, local(*when, offset=offset)), wire.float32(3, 0.0)])
        )
    return wire.serialize(fields)


def dsum(year, steps):
    return wire.serialize([wire.message(1, [wire.uint(1, year)]), wire.uint(2, steps)])


def sleepres(start, end):
    fields = [wire.message(1, local(*start)), wire.message(2, local(*end))]
    fields.append(wire.message(5, [wire.uint(1, 0), wire.uint(2, -5)]))
    return wire.serialize(fields)


class Base(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = Path(directory.name)
        self.enterContext(mock.patch.dict(os.environ, XDG_STATE_HOME=str(self.dir / "state")))
        i18n.use("en")

    def watch(self, entries):
        """A device folder whose ASAMPL files hold these (class, begin) entries, one file per day."""
        root = self.dir / "watch"
        by_day = {}
        for kind, when in entries:
            by_day.setdefault(when[:3], []).append((kind, when))
        for n, (day, inside) in enumerate(sorted(by_day.items())):
            name = f"U/0/{day[0]:04d}{day[1]:02d}{day[2]:02d}/ACT/ASAMPL{n}.BPB"
            put(root, name, asampl(inside, first=(*day, 0, 0)))
        return root

    def file(self, day, entries=(), number=0, start=None, **kwargs):
        """Put one ASAMPL file in the day folder of the watch; the other keywords go to asampl."""
        root = self.dir / "watch"
        name = f"U/0/{day[0]:04d}{day[1]:02d}{day[2]:02d}/ACT/ASAMPL{number}.BPB"
        put(root, name, asampl(entries, first=start or (*day, 0, 0), **kwargs))
        return root


class SleepFromClassesTest(Base):
    def test_night_from_classes(self):
        root = self.watch(
            [
                (2, (2026, 3, 1, 22, 0)),
                (1, (2026, 3, 1, 23, 0)),
                (1, (2026, 3, 2, 0, 0)),  # the next file repeats the class at midnight
                (2, (2026, 3, 2, 7, 0)),
            ]
        )
        [day] = data.days(root)
        self.assertEqual(day.date, "2026-03-02")  # the night belongs to the day it ends
        self.assertEqual((day.sleep_start, day.sleep_end), ("23:00", "07:00"))
        self.assertEqual((day.sleep_minutes, day.awake_minutes), (480, 0))
        self.assertIsNone(day.rem_minutes)
        self.assertIsNone(day.light_minutes)
        self.assertIsNone(day.deep_minutes)

    def test_class_ends_with_its_file(self):
        # The evening file covers two hours only: its sleep class stops with the file, never beyond.
        root = self.file((2026, 3, 1), [(1, (2026, 3, 1, 19, 0))], start=(2026, 3, 1, 18, 0), minutes=120)
        self.file((2026, 3, 2), [(1, (2026, 3, 2, 0, 0)), (2, (2026, 3, 2, 7, 0))], number=1)
        [day] = data.days(root)
        self.assertEqual(day.date, "2026-03-02")
        self.assertEqual((day.sleep_start, day.sleep_end), ("00:00", "07:00"))
        self.assertEqual(day.sleep_minutes, 420)

    def test_weeks_without_data_give_no_night(self):
        root = self.watch(
            [
                (1, (2026, 3, 1, 23, 0)),
                (1, (2026, 3, 19, 23, 0)),
                (1, (2026, 3, 20, 0, 0)),
                (2, (2026, 3, 20, 7, 0)),
            ]
        )
        [day] = data.days(root)
        self.assertEqual(day.date, "2026-03-20")
        self.assertEqual((day.sleep_start, day.sleep_end), ("23:00", "07:00"))
        self.assertEqual(day.sleep_minutes, 480)
        self.assertIsNone(data.night(root, "2026-03-02"))
        self.assertIsNone(data.night(root, "2026-03-10"))

    def test_a_one_minute_gap_does_not_cut_a_night(self):
        # The evening file stops a minute before midnight, and the class goes on across the gap.
        root = self.file((2026, 3, 1), [(1, (2026, 3, 1, 23, 0))], minutes=1439)
        self.file((2026, 3, 2), [(1, (2026, 3, 2, 0, 0)), (2, (2026, 3, 2, 7, 0))], number=1)
        [day] = data.days(root)
        self.assertEqual((day.sleep_start, day.sleep_end), ("23:00", "07:00"))
        self.assertEqual((day.sleep_minutes, day.awake_minutes), (480, 0))

    def test_short_break_is_an_interruption(self):
        root = self.watch(
            [
                (1, (2026, 3, 1, 23, 0)),
                (1, (2026, 3, 2, 0, 0)),
                (2, (2026, 3, 2, 2, 0)),
                (1, (2026, 3, 2, 2, 30)),
                (2, (2026, 3, 2, 7, 0)),
            ]
        )
        [day] = data.days(root)
        self.assertEqual((day.sleep_start, day.sleep_end), ("23:00", "07:00"))
        self.assertEqual((day.sleep_minutes, day.awake_minutes), (450, 30))

    def test_long_break_ends_the_rest(self):
        root = self.watch(
            [
                (1, (2026, 3, 1, 23, 0)),
                (1, (2026, 3, 2, 0, 0)),
                (2, (2026, 3, 2, 1, 0)),
                (1, (2026, 3, 2, 3, 30)),
                (2, (2026, 3, 2, 7, 0)),
            ]
        )
        [day] = data.days(root)
        # Two rests: 23:00-01:00 and 03:30-07:00. The longest wins, and the break is not counted.
        self.assertEqual((day.sleep_start, day.sleep_end), ("03:30", "07:00"))
        self.assertEqual((day.sleep_minutes, day.awake_minutes), (210, 0))

    def test_one_hour_break_ends_the_rest(self):
        root = self.watch(
            [
                (1, (2026, 3, 1, 23, 0)),
                (1, (2026, 3, 2, 0, 0)),
                (2, (2026, 3, 2, 2, 0)),
                (1, (2026, 3, 2, 3, 0)),
                (2, (2026, 3, 2, 7, 0)),
            ]
        )
        [day] = data.days(root)
        # A break of exactly one hour ends the first rest; the second one is longer.
        self.assertEqual((day.sleep_start, day.sleep_end), ("03:00", "07:00"))
        self.assertEqual(day.sleep_minutes, 240)

    def test_stray_minute_after_a_restart_is_not_a_night(self):
        root = self.watch(
            [
                (1, (2026, 3, 1, 23, 0)),
                (1, (2026, 3, 2, 0, 0)),
                (2, (2026, 3, 2, 7, 0)),
                (1, (2026, 3, 2, 12, 0)),
                (2, (2026, 3, 2, 12, 1)),
            ]
        )
        [day] = data.days(root)
        self.assertEqual((day.sleep_start, day.sleep_end), ("23:00", "07:00"))
        self.assertEqual(day.sleep_minutes, 480)

    def test_only_a_stray_minute_gives_no_night(self):
        root = self.watch([(1, (2026, 3, 2, 12, 0)), (2, (2026, 3, 2, 12, 1))])
        self.assertEqual(data.days(root), [])

    def test_not_worn_over_an_hour_ends_the_night(self):
        root = self.watch(
            [
                (1, (2026, 3, 1, 23, 0)),
                (1, (2026, 3, 2, 0, 0)),
                (8, (2026, 3, 2, 2, 0)),
                (1, (2026, 3, 2, 5, 0)),
                (2, (2026, 3, 2, 7, 0)),
            ]
        )
        [day] = data.days(root)
        self.assertEqual((day.sleep_start, day.sleep_end), ("23:00", "02:00"))
        self.assertEqual(day.sleep_minutes, 180)

    def test_short_not_worn_is_an_interruption(self):
        root = self.watch(
            [
                (1, (2026, 3, 1, 23, 0)),
                (1, (2026, 3, 2, 0, 0)),
                (8, (2026, 3, 2, 2, 0)),
                (1, (2026, 3, 2, 2, 30)),
                (2, (2026, 3, 2, 7, 0)),
            ]
        )
        [day] = data.days(root)
        self.assertEqual((day.sleep_start, day.sleep_end), ("23:00", "07:00"))
        self.assertEqual((day.sleep_minutes, day.awake_minutes), (450, 30))

    def test_last_entry_ends_with_its_file(self):
        # The last entry holds until the end of its file: one hour of sleep is not a night.
        root = self.watch([(2, (2026, 3, 1, 22, 0)), (1, (2026, 3, 1, 23, 0))])
        self.assertEqual(data.days(root), [])

    def test_sleepres_wins_when_it_exists(self):
        root = self.watch(
            [
                (1, (2026, 3, 1, 23, 0)),
                (1, (2026, 3, 2, 0, 0)),
                (2, (2026, 3, 2, 7, 0)),
            ]
        )
        put(root, "U/0/20260302/SLEEP/SLEEPRES.BPB", sleepres((2026, 3, 1, 23, 30), (2026, 3, 2, 6, 30)))
        [day] = data.days(root)
        self.assertEqual((day.sleep_start, day.sleep_end), ("23:30", "06:30"))
        self.assertEqual(day.sleep_minutes, 420)
        self.assertIsNotNone(day.light_minutes)
        self.assertTrue(data.night(root, "2026-03-02")["stages"])

    def test_night_detail_from_classes(self):
        root = self.watch(
            [
                (1, (2026, 3, 1, 23, 0)),
                (1, (2026, 3, 2, 0, 0)),
                (2, (2026, 3, 2, 2, 0)),
                (1, (2026, 3, 2, 2, 30)),
                (2, (2026, 3, 2, 7, 0)),
            ]
        )
        found = data.night(root, "2026-03-02")
        self.assertFalse(found["stages"])
        self.assertEqual(found["start"], "2026-03-01T23:00:00")
        self.assertEqual(found["seconds"], 28800)
        self.assertEqual(
            found["phases"],
            [{"at": 0, "stage": "asleep"}, {"at": 10800, "stage": "awake"}, {"at": 12600, "stage": "asleep"}],
        )
        self.assertIsNone(data.night(root, "2026-03-03"))
        with self.assertRaises(ValueError):
            data.night(root, "2026-99-99")

    def test_wrong_clock_does_not_crash(self):
        # A flat battery can reset the clock to 2015.
        root = self.watch(
            [
                (1, (2015, 1, 1, 23, 0)),
                (1, (2015, 1, 2, 0, 0)),
                (2, (2015, 1, 2, 7, 0)),
                (1, (2026, 3, 1, 23, 0)),
                (1, (2026, 3, 2, 0, 0)),
                (2, (2026, 3, 2, 7, 0)),
            ]
        )
        found = {d.date: d for d in data.days(root)}
        self.assertEqual(found["2015-01-02"].sleep_minutes, 480)
        self.assertEqual(found["2026-03-02"].sleep_minutes, 480)

    def test_impossible_dates_are_skipped(self):
        root = self.dir / "watch"
        bad = asampl([(1, (2026, 13, 40, 23, 0)), (1, (2026, 3, 1, 23, 0))], first=(2026, 3, 1, 0, 0))
        put(root, "U/0/20260301/ACT/ASAMPL0.BPB", bad)
        self.file((2026, 3, 2), [(1, (2026, 3, 2, 0, 0)), (2, (2026, 3, 2, 7, 0))], number=1)
        self.file((2026, 3, 3), [(1, (2026, 3, 3, 23, 0))], number=2, start=(2026, 13, 1, 0, 0))
        [day] = data.days(root)
        self.assertEqual(day.date, "2026-03-02")
        self.assertEqual(day.sleep_minutes, 480)

    def test_each_file_is_read_once(self):
        root = self.watch(
            [
                (2, (2026, 3, 1, 22, 0)),
                (1, (2026, 3, 1, 23, 0)),
                (1, (2026, 3, 2, 0, 0)),
                (2, (2026, 3, 2, 7, 0)),
            ]
        )
        with mock.patch.object(data, "load", wraps=data.load) as mocked:
            data.days(root)
        samples = [c.args[0] for c in mocked.call_args_list if "ASAMPL" in c.args[0].name]
        self.assertEqual(len(samples), 2)
        self.assertEqual(len(samples), len(set(samples)))

    def test_steps_and_classes_share_the_same_files(self):
        root = self.file((2026, 3, 1), [(1, (2026, 3, 1, 23, 0))], steps=600)
        self.file((2026, 3, 2), [(1, (2026, 3, 2, 0, 0)), (2, (2026, 3, 2, 7, 0))], number=1)
        found = {d.date: d for d in data.days(root)}
        self.assertEqual(found["2026-03-01"].steps, 600)
        self.assertEqual(found["2026-03-02"].sleep_minutes, 480)

    def test_overlapping_files_worn_wins_over_not_worn(self):
        root = self.file((2026, 3, 1), number=0)  # not worn all day: no entries
        self.file((2026, 3, 1), [(1, (2026, 3, 1, 23, 0))], number=1)
        self.file((2026, 3, 2), [(1, (2026, 3, 2, 0, 0)), (2, (2026, 3, 2, 7, 0))], number=2)
        [day] = data.days(root)
        self.assertEqual((day.sleep_start, day.sleep_end), ("23:00", "07:00"))
        self.assertEqual(day.sleep_minutes, 480)

    def test_overlapping_files_lower_number_wins(self):
        root = self.file((2026, 3, 1), [(1, (2026, 3, 1, 23, 0))], number=0)
        self.file((2026, 3, 1), [(2, (2026, 3, 1, 0, 0))], number=1)
        self.file((2026, 3, 2), [(1, (2026, 3, 2, 0, 0)), (2, (2026, 3, 2, 7, 0))], number=2)
        [day] = data.days(root)
        self.assertEqual((day.sleep_start, day.sleep_end), ("23:00", "07:00"))
        self.assertEqual(day.sleep_minutes, 480)

    def test_overlapping_files_count_steps_once(self):
        root = self.file((2026, 3, 1), number=0, steps=100)
        self.file((2026, 3, 1), number=1, steps=100)
        [day] = data.days(root)
        self.assertEqual(day.steps, 100)

    def test_still_for_more_than_twelve_hours_is_no_night(self):
        root = self.watch(
            [
                (1, (2026, 3, 1, 20, 0)),
                (1, (2026, 3, 2, 0, 0)),
            ]
        )
        self.assertEqual(data.days(root), [])
        self.assertIsNone(data.night(root, "2026-03-02"))

    def test_the_same_sleep_without_steps_is_no_night(self):
        root = self.file((2026, 3, 1), [(1, (2026, 3, 1, 23, 0))], number=0, steps=0)
        self.file((2026, 3, 2), [(1, (2026, 3, 2, 0, 0)), (2, (2026, 3, 2, 7, 0))], number=1, steps=0)
        self.assertEqual(data.days(root), [])
        self.assertIsNone(data.night(root, "2026-03-02"))

    def test_opening_placeholder_with_a_later_time(self):
        # A file opens with a placeholder class 8 timed after the true first class: the order counts.
        root = self.file(
            (2026, 3, 1),
            [(8, (2026, 3, 1, 23, 1, 0)), (1, (2026, 3, 1, 23, 0, 0))],
            start=(2026, 3, 1, 23, 0),
            minutes=480,
        )
        found = data.night(root, "2026-03-02")
        self.assertEqual(found["start"], "2026-03-01T23:01:00")
        self.assertEqual(found["seconds"], 28740)

    def test_years_outside_the_range_are_ignored(self):
        root = self.file((1999, 6, 1), [(1, (1999, 6, 1, 22, 0))], number=0)
        self.file((2101, 6, 1), [(1, (2101, 6, 1, 22, 0))], number=1, steps=100)
        self.assertIsNone(data.night(root, "1999-06-02"))
        self.assertEqual(data.days(root), [])


class DamagedFilesTest(Base):
    def test_one_damaged_file_does_not_hide_the_others(self):
        root = self.file((2026, 3, 1), [(1, (2026, 3, 1, 23, 0))], number=0)
        self.file((2026, 3, 2), [(1, (2026, 3, 2, 0, 0)), (2, (2026, 3, 2, 7, 0))], number=1)
        # three kinds of damage, each on a day of its own
        put(root, "U/0/20260301/ACT/ASAMPL9.BPB", b"\x1f\x8bnot a gzip stream")
        put(root, "U/0/20260304/ACT/ASAMPL0.BPB", b"\x08")  # a truncated protobuf
        put(
            root,
            "U/0/20260305/ACT/ASAMPL0.BPB",
            wire.serialize(
                [
                    wire.message(1, [wire.message(1, [wire.uint(1, 2026)])]),  # a year without a month
                    wire.message(3, [wire.uint(2, 1)]),
                    packed(5, [10, 20]),
                ]
            ),
        )
        # damage inside a message that can be read itself
        put(root, "U/0/20260306/DSUM/DSUM.BPB", wire.serialize([wire.Field(1, wire.BYTES, b"\x08"), wire.uint(2, 9)]))
        put(
            root,
            "U/0/20260307/ACT/ASAMPL0.BPB",
            wire.serialize(
                [
                    wire.Field(1, wire.BYTES, b"\x08"),
                    wire.Field(5, wire.BYTES, b"\x0a\x80"),  # the second number has no end
                    wire.Field(7, wire.BYTES, b"\x07"),
                ]
            ),
        )
        days = {d.date: d for d in data.days(root)}
        self.assertIn("2026-03-02", days)
        self.assertEqual(days["2026-03-02"].sleep_minutes, 480)
        self.assertFalse(days.keys() & {"2026-03-01", "2026-03-04", "2026-03-05"})
        self.assertEqual(data.Msg(wire.serialize([wire.Field(5, wire.BYTES, b"\x0a\x80")])).varints(5), [10])


class DaylightSavingTest(Base):
    def test_the_night_of_the_autumn_change_counts_real_hours(self):
        # 25-26 October 2026: the clock goes back from +02:00 to +01:00 at 03:00.
        # Sleep from 23:00 (+02:00) to 07:00 (+01:00) is 9 real hours, 8 wall hours.
        root = self.dir / "watch"
        put(
            root,
            "U/0/20261025/ACT/ASAMPL0.BPB",
            asampl_zoned([(1, (2026, 10, 25, 23, 0), 120)], (2026, 10, 25, 18, 0), 120, minutes=360),
        )
        put(
            root,
            "U/0/20261026/ACT/ASAMPL1.BPB",
            asampl_zoned([(1, (2026, 10, 26, 0, 0), 120), (2, (2026, 10, 26, 7, 0), 60)], (2026, 10, 26, 0, 0), 120),
        )
        [day] = data.days(root)
        self.assertEqual(day.date, "2026-10-26")
        self.assertEqual((day.sleep_start, day.sleep_end), ("23:00", "07:00"))
        self.assertEqual(day.sleep_minutes, 540)

    def test_the_night_of_the_spring_change_counts_real_hours(self):
        # 28-29 March 2026: the clock goes forward from +01:00 to +02:00 at 02:00.
        # Sleep from 23:00 (+01:00) to 07:00 (+02:00) is 7 real hours, 8 wall hours.
        root = self.dir / "watch"
        put(
            root,
            "U/0/20260328/ACT/ASAMPL0.BPB",
            asampl_zoned([(1, (2026, 3, 28, 23, 0), 60)], (2026, 3, 28, 18, 0), 60, minutes=360),
        )
        put(
            root,
            "U/0/20260329/ACT/ASAMPL1.BPB",
            asampl_zoned([(1, (2026, 3, 29, 0, 0), 60), (2, (2026, 3, 29, 7, 0), 120)], (2026, 3, 29, 0, 0), 60),
        )
        [day] = data.days(root)
        self.assertEqual(day.date, "2026-03-29")
        self.assertEqual((day.sleep_start, day.sleep_end), ("23:00", "07:00"))
        self.assertEqual(day.sleep_minutes, 420)


class StartDateTest(Base):
    def device(self):
        """A copied device with two days of data, one before and one after 2025-01-01."""
        root = self.dir / "data" / "AAA"
        for day, steps in (("20200601", 1000), ("20260301", 2000)):
            put(root, f"U/0/{day}/DSUM/DSUM.BPB", dsum(int(day[:4]), steps))
            for name, content in session_files(f"/U/0/{day}/E/100000/").items():
                put(root, name[1:], content)
        return root

    def test_parse_start_is_strict(self):
        self.assertEqual(data.parse_start("2026-12-31"), date(2026, 12, 31))
        bad = ("", "2026-1-1", "2026-13-01", "2026-02-30")
        bad += ("31/12/2026", "20261231", "2026-12-31T00:00", " 2026-12-31")
        for text in bad:
            with self.subTest(text), self.assertRaises(ValueError):
                data.parse_start(text)

    def test_set_show_and_clear(self):
        root = self.dir / "data" / "AAA"
        self.assertIsNone(data.start_date(root))
        data.set_start_date(root, date(2026, 12, 31))
        self.assertEqual(data.start_date(root), date(2026, 12, 31))
        self.assertEqual(json.loads((root / "start-date.json").read_text()), {"start": "2026-12-31"})
        data.set_start_date(root, None)
        self.assertIsNone(data.start_date(root))
        self.assertFalse((root / "start-date.json").exists())

    def test_unreadable_start_date_is_refused(self):
        root = self.dir / "data" / "AAA"
        root.mkdir(parents=True)
        self.assertIsNone(data.start_date(root))  # no file: no start date
        path = root / "start-date.json"
        path.write_text("not json")
        with self.assertRaises(ValueError) as raised:
            data.start_date(root)
        self.assertIn("start-date.json", str(raised.exception))

    def test_days_and_sessions_before_the_start_date_are_hidden(self):
        root = self.device()
        self.assertEqual([d.date for d in data.days(root)], ["2020-06-01", "2026-03-01"])
        self.assertEqual(len(data.sessions(root)), 2)
        data.set_start_date(root, date(2025, 1, 1))
        self.assertEqual([d.date for d in data.days(root)], ["2026-03-01"])
        self.assertEqual([s.id for s in data.sessions(root)], ["20260301-100000"])
        # Nothing is deleted: the files are still there.
        self.assertTrue((root / "U/0/20200601/DSUM/DSUM.BPB").exists())

    def test_night_before_the_start_date_is_hidden(self):
        root = self.device()
        put(root, "U/0/20200602/SLEEP/SLEEPRES.BPB", sleepres((2020, 6, 1, 23, 0), (2020, 6, 2, 7, 0)))
        put(root, "U/0/20260302/SLEEP/SLEEPRES.BPB", sleepres((2026, 3, 1, 23, 0), (2026, 3, 2, 7, 0)))
        self.assertIsNotNone(data.night(root, "2020-06-02"))
        data.set_start_date(root, date(2025, 1, 1))
        self.assertIsNone(data.night(root, "2020-06-02"))
        self.assertIsNotNone(data.night(root, "2026-03-02"))

    def test_class_night_before_the_start_date_is_hidden(self):
        root = self.device()
        put(root, "U/0/20200601/ACT/ASAMPL0.BPB", asampl([(1, (2020, 6, 1, 23, 0))], first=(2020, 6, 1, 0, 0)))
        put(
            root,
            "U/0/20200602/ACT/ASAMPL1.BPB",
            asampl([(1, (2020, 6, 2, 0, 0)), (2, (2020, 6, 2, 7, 0))], first=(2020, 6, 2, 0, 0)),
        )
        self.assertIsNotNone(data.night(root, "2020-06-02"))
        data.set_start_date(root, date(2025, 1, 1))
        self.assertIsNone(data.night(root, "2020-06-02"))

    def test_backup_still_contains_everything(self):
        root = self.device()
        data.set_start_date(root, date(2025, 1, 1))
        settings.backup_dir().mkdir(parents=True, exist_ok=True)
        target = self.dir / "backup.zip"
        backup.create(self.dir / "data", target)
        with zipfile.ZipFile(target) as z:
            names = z.namelist()
        self.assertIn("devices/AAA/U/0/20200601/DSUM/DSUM.BPB", names)
        self.assertIn("devices/AAA/start-date.json", names)


class StartDateCommandTest(Base):
    def setUp(self):
        super().setUp()
        self.enterContext(mock.patch.object(cli, "find_ports", list))

    def copy(self):
        root = self.dir / "data" / "AAA"
        (root / "U/0").mkdir(parents=True)
        return root

    def run_cli(self, *argv):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(["--dir", str(self.dir / "data"), "--lang", "en", *argv])
        return code, out.getvalue() + err.getvalue()

    def test_set_show_and_clear(self):
        root = self.copy()
        code, out = self.run_cli("start-date", "2026-12-31")
        self.assertEqual(code, 0)
        self.assertIn("2026-12-31", out)
        self.assertIn("Nothing is deleted", out)
        self.assertEqual(data.start_date(root), date(2026, 12, 31))
        code, out = self.run_cli("start-date")
        self.assertEqual(code, 0)
        self.assertIn("2026-12-31", out)
        code, out = self.run_cli("start-date", "--clear")
        self.assertEqual(code, 0)
        self.assertIn("Nothing was deleted", out)
        self.assertIsNone(data.start_date(root))
        self.assertFalse((root / "start-date.json").exists())

    def test_bad_date_is_refused(self):
        self.copy()
        code, out = self.run_cli("start-date", "31/12/2026")
        self.assertEqual(code, 1)
        self.assertIn("expected a date", out)
        code, out = self.run_cli("start-date", "2026-02-30")
        self.assertEqual(code, 1)
        code, out = self.run_cli("start-date", "2026-12-31", "--clear")
        self.assertEqual(code, 1)

    def test_connected_watch_comes_first(self):
        root = self.copy()
        port = Port("/dev/fake0", "Fake", "BBB")
        with mock.patch.object(cli, "find_ports", lambda: [port]):
            code, _ = self.run_cli("start-date", "2026-12-31")
        self.assertEqual(code, 0)
        self.assertEqual(data.start_date(self.dir / "data" / "BBB"), date(2026, 12, 31))
        self.assertIsNone(data.start_date(root))


class SyncStartDateTest(Base):
    def connect(self):
        fake = FakeWatch(
            {
                "/DEVICE.BPB": b"dev",
                "/U/0/20200101/ACT/A.BPB": b"old",
                "/U/0/20260101/ACT/A.BPB": b"new",
            }
        )
        self.addCleanup(fake.close)
        watch = Watch(fake.path, timeout=2)
        self.addCleanup(watch.close)
        return watch

    def test_sync_skips_day_folders_before_the_start_date(self):
        watch = self.connect()
        root = self.dir / "copy"
        data.set_start_date(root, date(2025, 1, 1))
        report = pull(watch, root)
        self.assertIn("/U/0/20260101/ACT/A.BPB", report.copied)
        self.assertNotIn("/U/0/20200101/ACT/A.BPB", report.copied)
        self.assertFalse((root / "U/0/20200101").exists())
        self.assertTrue((root / "U/0/20260101/ACT/A.BPB").exists())
        # Files outside day folders are still copied, and nothing is deleted.
        self.assertIn("/DEVICE.BPB", report.copied)
        self.assertTrue((root / "U/0/S/UDEVSET.BPB").exists())
        self.assertTrue((root / "start-date.json").exists())

    def test_sync_without_a_start_date_copies_everything(self):
        watch = self.connect()
        report = pull(watch, self.dir / "copy")
        self.assertIn("/U/0/20200101/ACT/A.BPB", report.copied)
        self.assertIn("/U/0/20260101/ACT/A.BPB", report.copied)


class StartDateWebTest(Base):
    def setUp(self):
        super().setUp()
        self.enterContext(mock.patch.object(cli, "find_ports", list))
        self.root = self.dir / "copy"
        (self.root / "AAA/U/0").mkdir(parents=True)
        self.app = App(self.root)
        self.server = make_server(self.app, 0)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.cookie = f"nanuk-sync-{self.server.server_port}={self.app.token}"

    def request(self, method, path, body=None, **headers):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        self.addCleanup(connection.close)
        connection.request(method, path, body, {"Cookie": self.cookie, **headers})
        response = connection.getresponse()
        return response, response.read()

    def post(self, path, value, cookie=True):
        headers = {"Content-Type": "application/json"}
        if not cookie:
            headers["Cookie"] = ""
        response, body = self.request("POST", path, json.dumps(value), **headers)
        return response.status, json.loads(body)

    def test_start_date_endpoint(self):
        status, _ = self.post("/api/AAA/start-date", {"start": "2026-12-31"}, cookie=False)
        self.assertEqual(status, 403)
        status, result = self.post("/api/AAA/start-date", {"start": "2026-12-31"})
        self.assertEqual((status, result), (200, {"start": "2026-12-31"}))
        self.assertEqual(data.start_date(self.root / "AAA"), date(2026, 12, 31))
        response, body = self.request("GET", "/api/AAA/start-date")
        self.assertEqual((response.status, json.loads(body)), (200, {"start": "2026-12-31"}))
        for bad in ({"start": "31/12/2026"}, {"start": 20261231}, {"start": "2026-12-31", "extra": 1}, {}, ["x"]):
            with self.subTest(bad):
                self.assertEqual(self.post("/api/AAA/start-date", bad)[0], 400)
        status, result = self.post("/api/AAA/start-date", {"start": None})
        self.assertEqual((status, result), (200, {"start": None}))
        self.assertIsNone(data.start_date(self.root / "AAA"))

    def test_history_hides_days_before_the_start_date(self):
        device = self.root / "AAA"
        for day, steps in (("20200601", 1000), ("20260301", 2000)):
            put(device, f"U/0/{day}/DSUM/DSUM.BPB", dsum(int(day[:4]), steps))
        _, body = self.request("GET", "/api/AAA/history")
        self.assertEqual([d["date"] for d in json.loads(body)["days"]], ["2020-06-01", "2026-03-01"])
        self.post("/api/AAA/start-date", {"start": "2025-01-01"})
        _, body = self.request("GET", "/api/AAA/history")
        self.assertEqual([d["date"] for d in json.loads(body)["days"]], ["2026-03-01"])


if __name__ == "__main__":
    unittest.main()
