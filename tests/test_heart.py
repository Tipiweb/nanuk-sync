import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date as day_of
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from fake import clock, date, packed

from nanuk_sync import cli, data, heart, i18n, wire
from nanuk_sync.web import App

DAY = day_of(2026, 3, 10)


def rates(hour, minute, values, second=0):
    return wire.message(2, [wire.uint(1, 3), wire.message(2, clock(hour, minute, second)), packed(3, values)])


def beats(hour, minute, lengths, states=None):
    changes = [b - a for a, b in zip([0, *lengths], lengths)]
    series = [packed(1, [c << 1 if c >= 0 else -c * 2 - 1 for c in changes])]
    if states:
        series += [packed(2, [0] * len(lengths)), packed(3, states)]
    return wire.message(3, [wire.uint(1, 1), wire.message(2, clock(hour, minute)), wire.message(3, series)])


def autos(day, *parts):
    return wire.serialize([wire.message(1, date(day.year, day.month, day.day)), *parts])


class HeartCase(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.top = Path(self.temporary.name)
        self.root = self.top / "DEMO0001"
        self.root.mkdir()
        self.addCleanup(i18n.use, i18n.language())
        i18n.use("en")
        patch = mock.patch.dict(os.environ, {"NANUK_TIMESTRAL": str(self.top / "none")})
        patch.start()
        self.addCleanup(patch.stop)

    def write(self, day, raw, name=None):
        path = self.root / (f"U/0/AUTOS/{name}" if name else f"U/0/{day:%Y%m%d}/NR/AUTOS.BPB")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)

    def value(self, hour, minute, day=DAY):
        return heart.slots(self.root).get(datetime(day.year, day.month, day.day, hour, minute))

    def full_days(self, count, bpm=60, last=DAY):
        for ago in range(count):
            day = last - timedelta(days=ago)
            self.write(day, autos(day, *(rates(m // 60, m % 60, [bpm]) for m in range(0, 1440, 5))))


class SlotsTest(HeartCase):
    def test_median_of_a_slot_and_values_that_are_not_heart_rates(self):
        self.write(DAY, autos(DAY, rates(10, 1, [0]), rates(10, 2, [60]), rates(10, 3, [70]), rates(10, 4, [71])))
        self.assertEqual(self.value(10, 0), 70)
        self.write(DAY, autos(DAY, rates(10, 1, [0]), rates(10, 6, [250])))
        self.assertEqual(heart.slots(self.root), {})

    def test_a_series_has_one_value_a_second(self):
        self.write(DAY, autos(DAY, rates(10, 4, [60] * 60 + [80] * 60)))
        self.assertEqual((self.value(10, 0), self.value(10, 5)), (60, 80))

    def test_a_series_goes_past_midnight(self):
        self.write(DAY, autos(DAY, rates(23, 59, [60] * 60 + [80] * 60)))
        self.assertEqual(self.value(23, 55), 60)
        self.assertEqual(self.value(0, 0, DAY + timedelta(days=1)), 80)

    def test_intervals_only_fill_what_is_missing(self):
        self.write(DAY, autos(DAY, rates(10, 0, [90]), beats(10, 1, [1000] * 30), beats(11, 0, [1000] * 30)))
        self.assertEqual((self.value(10, 0), self.value(11, 0)), (90, 60))

    def test_few_intervals_say_nothing(self):
        self.write(DAY, autos(DAY, beats(11, 0, [1000] * 19)))
        self.assertEqual(heart.slots(self.root), {})

    def test_intervals_taken_while_moving_are_left_out_but_their_time_counts(self):
        # 300 s while moving at 120 bpm, then 30 still beats at 60 bpm: those belong to the next slot.
        self.write(DAY, autos(DAY, beats(11, 0, [500] * 600 + [1000] * 30, [3] * 600 + [1] * 30)))
        self.assertIsNone(self.value(11, 0))
        self.assertEqual(self.value(11, 5), 60)

    def test_the_same_moment_in_both_files_counts_once_and_the_detail_wins(self):
        self.write(DAY, autos(DAY, beats(11, 0, [500] * 40)))
        self.write(DAY, autos(DAY, beats(11, 0, [500] * 40, [3] * 40)), "AUTOS003.BPB")
        self.assertIsNone(self.value(11, 0))
        self.write(DAY, autos(DAY, rates(10, 0, [60])))
        self.write(DAY, autos(DAY, rates(10, 0, [60]), rates(10, 2, [62])), "AUTOS003.BPB")
        self.assertEqual(self.value(10, 0), 61)

    def test_a_cut_file_keeps_what_comes_before(self):
        whole = autos(DAY, rates(10, 0, [60]), rates(11, 0, [70]))
        self.write(DAY, whole[:-1])
        self.assertEqual((self.value(10, 0), self.value(11, 0)), (60, None))

    def test_files_that_say_nothing(self):
        self.assertEqual(heart.slots(self.root), {})
        for raw in (b"", b"\xff" * 40, wire.serialize([rates(10, 0, [60])]), autos(DAY)[:-1]):
            self.write(DAY, raw)
            self.assertEqual(heart.slots(self.root), {})
        bad = wire.serialize([wire.message(1, date(2026, 13, 40)), rates(10, 0, [60])])
        self.write(DAY, bad)
        self.assertEqual(heart.slots(self.root), {})

    def test_a_file_that_changes_is_read_again(self):
        self.write(DAY, autos(DAY, rates(10, 0, [60])))
        self.assertEqual(self.value(10, 0), 60)
        self.write(DAY, autos(DAY, rates(10, 0, [60]), rates(10, 5, [65])))
        self.assertEqual(self.value(10, 5), 65)

    def test_the_start_date_hides_earlier_days(self):
        self.full_days(3)
        data.set_start_date(self.root, DAY)
        known = heart.slots(self.root)
        self.assertEqual([d["date"] for d in heart.days(known)], ["2026-03-10"])
        # The days of another person must not reach the model either.
        for _, context in heart._hours(known, DAY):
            self.assertLessEqual(sum(v is not None for v in context), 288)
        self.assertEqual(heart._hours(known, DAY)[0][0], 4)  # 48 slots known before 04:00


class DayTest(HeartCase):
    def test_a_day(self):
        self.write(DAY, autos(DAY, rates(3, 10, [51]), rates(17, 25, [140]), rates(18, 0, [140])))
        known = heart.slots(self.root)
        self.assertEqual(heart.days(known), [{"date": "2026-03-10", "known": 3}])
        found = heart.day(known, DAY)
        self.assertEqual(len(found["values"]), 288)
        self.assertEqual((found["values"][38], found["values"][39]), (51, None))
        self.assertEqual(found["low"], {"value": 51, "time": "03:10"})
        self.assertEqual(found["high"], {"value": 140, "time": "17:25"})

    def test_a_day_without_anything(self):
        found = heart.day({}, DAY)
        self.assertEqual((found["known"], found["low"], found["high"]), (0, None, None))


FAKE = """#!{python}
import json, os, sys
asked = json.load(sys.stdin)
assert sys.argv[1] == "-I" and sys.argv[2].endswith("timestral_run.py") and sys.argv[3].endswith("model")
assert os.environ["HF_HUB_OFFLINE"] == "1"
{answer}
"""
GOOD = 'print(json.dumps([{"low": [55.4] * asked["length"], "high": [65.6] * asked["length"]} for _ in asked["contexts"]]))'


@unittest.skipIf(os.name != "posix", "needs an executable script")
class ExpectedTest(HeartCase):
    def install(self, answer=GOOD):
        base = self.top / "separate"
        (base / "venv/bin").mkdir(parents=True, exist_ok=True)
        (base / "model").mkdir(exist_ok=True)
        (base / "model/model.safetensors").write_bytes(b"")
        program = base / "venv/bin/python"
        program.write_text(FAKE.format(python=sys.executable, answer=answer))
        program.chmod(program.stat().st_mode | stat.S_IXUSR)
        os.environ["NANUK_TIMESTRAL"] = str(base)

    def test_not_installed(self):
        self.full_days(2)
        self.assertIsNone(heart.forecaster())
        with self.assertRaisesRegex(ValueError, "not installed"):
            heart.expected(heart.slots(self.root), DAY)

    def test_an_hour_never_sees_itself_or_what_follows(self):
        start = datetime(2026, 3, 10)
        known = {start + timedelta(minutes=5 * i): float(i + 288) for i in range(-288, 288)}
        hours = heart._hours(known, DAY)
        self.assertEqual([hour for hour, _ in hours], list(range(24)))
        for hour, context in hours:
            self.assertEqual(len(context), 7 * 288)
            self.assertEqual(context[-1], 288 + hour * 12 - 1)

    def test_hours_without_enough_before_are_left_out(self):
        start = datetime(2026, 3, 10)
        known = {start + timedelta(minutes=5 * i): 60.0 for i in range(48)}  # 00:00 to 04:00
        self.assertEqual([hour for hour, _ in heart._hours(known, DAY)], [4])
        del known[start]
        self.assertEqual(heart._hours(known, DAY), [])

    def test_expected_range(self):
        self.install()
        self.full_days(2)
        self.write(DAY, autos(DAY, rates(0, 0, [60]), rates(0, 5, [90])))
        found = heart.expected(heart.slots(self.root), DAY)
        self.assertEqual((found["low"][0], found["high"][11], found["low"][12]), (55, 66, None))
        self.assertEqual((found["compared"], found["inside"]), (2, 1))

    def test_nothing_to_forecast_does_not_start_the_model(self):
        self.write(DAY, autos(DAY, rates(10, 0, [60])))
        with mock.patch.object(heart, "_forecast", side_effect=AssertionError):
            self.assertEqual(heart.expected(heart.slots(self.root), DAY)["compared"], 0)

    def test_wrong_answers(self):
        self.full_days(2)
        for answer in ("sys.exit(1)", "print('no')", "print('[]')", "print('{}')", "print(json.dumps([1] * 24))"):
            self.install(answer)
            with self.subTest(answer), self.assertRaisesRegex(ValueError, "did not answer correctly"):
                heart.expected(heart.slots(self.root), DAY)

    def test_too_slow(self):
        self.install()
        self.full_days(2)
        with (
            mock.patch.object(heart.subprocess, "run", side_effect=subprocess.TimeoutExpired("python", 1)),
            self.assertRaisesRegex(ValueError, "too long"),
        ):
            heart.expected(heart.slots(self.root), DAY)

    def test_web(self):
        app = App(self.top)
        self.assertEqual(app.heart("DEMO0001"), {"days": [], "expected": False})
        self.install()
        self.full_days(2)
        self.assertTrue(app.heart("DEMO0001")["expected"])
        self.assertEqual(app.heart_day("DEMO0001", "2026-03-10")["known"], 288)
        self.assertEqual(app.heart_expected("DEMO0001", "2026-03-10")["inside"], 288)
        json.dumps(app.heart_expected("DEMO0001", "2026-03-10"))
        for wrong in ("2026-02-30", "20260310"):
            with self.assertRaises(ValueError):
                app.heart_day("DEMO0001", wrong)


class CommandTest(HeartCase):
    def run_heart(self, *arguments):
        out = io.StringIO()
        with redirect_stdout(out):
            code = cli.main(["--lang", "en", "--dir", str(self.top), "--device", "DEMO0001", "heart", *arguments])
        return code, out.getvalue()

    def test_command(self):
        self.write(DAY, autos(DAY, *(rates(10, m, [60 + m]) for m in range(0, 60, 5))))
        later = DAY + timedelta(days=1)
        self.write(later, autos(later, rates(9, 0, [70])))
        code, out = self.run_heart()
        self.assertFalse(code)
        self.assertIn("2026-03-10", out)  # the last day with an hour, not the last value
        self.assertIn("10:00  60–115 bpm", out)
        self.assertIn("2026-03-11", self.run_heart("2026-03-11")[1])


if __name__ == "__main__":
    unittest.main()
