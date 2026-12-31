"""Run the web app with two simulated devices and invented data.

    python3 tools/demo.py [--http-port 8018] [--no-browser | --window]

Nothing real is read or written: the data lives in a temporary directory.
"""

import gzip
import math
import os
import random
import sys
import tempfile
import time
from argparse import ArgumentParser
from datetime import datetime, timedelta
from itertools import accumulate, pairwise
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]

from fake import FakeLoop, RouteWatch, clock, date, local, packed

from nanuk_sync import bluetooth, cli, i18n, routes, scale, weight, window, wire
from nanuk_sync.device import Port, Watch
from nanuk_sync.web import serve

DAYS = 200
HEART_MAX = 185
SPORTS = {
    1: {"en": "Running", "fr": "Course à pied"},
    2: {"en": "Cycling", "fr": "Cyclisme"},
    11: {"en": "Hiking", "fr": "Randonnée"},
}


def device(name):
    return wire.serialize([wire.text(7, name)])


def activity(day, steps):
    fields = [wire.message(1, date(day.year, day.month, day.day)), wire.uint(2, steps), wire.uint(3, steps // 25)]
    brisk, hard = steps // 250, max(0, steps - 9000) // 400
    spent = [0, 460, 700, 280 - brisk - hard, brisk, 0, hard, 0]  # minutes, from not worn to vigorous
    times = [wire.message(n, clock(m // 60, m % 60)) for n, m in enumerate(spent, 1)]
    return wire.serialize([*fields, wire.uint(5, 1600), wire.message(7, times), wire.float32(8, steps * 0.75)])


def sleep(rng, day):
    begin = datetime(day.year, day.month, day.day, 22, 30) - timedelta(days=1) + timedelta(minutes=rng.randrange(75))
    at, phases = 0, [(0, -2)]
    at += rng.randrange(5, 15) * 60
    for cycle in range(5):
        for state, low, high in (
            (-5, 25, 45),
            (-6, 30 - 5 * cycle, 45 - 7 * cycle),
            (-5, 10, 20),
            (-3, 10, 20 + 4 * cycle),
        ):
            phases.append((at, state))
            at += rng.randrange(low, high) * 60
    end = begin + timedelta(seconds=at)
    times = [
        wire.message(n, local(t.year, t.month, t.day, t.hour, t.minute, t.second)) for n, t in ((1, begin), (2, end))
    ]
    return wire.serialize([*times, *(wire.message(5, [wire.uint(1, a), wire.uint(2, s)]) for a, s in phases)])


def heart(rng, day, rest):
    """One heart rate every five minutes, higher in the daytime, with the watch off for a while."""
    off = rng.randrange(8, 20)
    fields = [wire.message(1, date(day.year, day.month, day.day))]
    for minute in range(rng.randrange(5), 24 * 60, 5):
        hour = minute / 60
        if hour >= 23 or hour < 6.5:
            bpm = rng.gauss(rest, 2)
        elif off <= hour < off + 1.5:
            continue
        else:
            bpm = rest + 18 + 8 * math.sin(hour) + 35 * math.exp(-((hour - 17.5) ** 2)) + rng.gauss(0, 5)
        moment = wire.message(2, clock(minute // 60, minute % 60, rng.randrange(60)))
        fields.append(wire.message(2, [wire.uint(1, 3), moment, packed(3, [round(bpm)])]))
    return wire.serialize(fields)


def classes(rng, day, steps):
    """One day of activity classes, as a band without sleep stages writes them: midnight to midnight."""
    wake = rng.randrange(380, 450)
    changes = [(0, 1)]  # asleep since the evening before
    for start in sorted(rng.sample(range(40, wake - 40), rng.randrange(1, 4))):
        changes += [(start, 2), (start + rng.randrange(3, 14), 1)]
    changes += [(wake, 3), (wake + 90, 2), (1080, 3), (1200, 2), (rng.randrange(1330, 1420), 1)]
    counts = [0] * 1439
    for minute in rng.sample(range(wake, 1300), 200):
        counts[minute] = steps // 200
    entries = [
        [wire.uint(1, kind), wire.message(2, local(day.year, day.month, day.day, m // 60, m % 60)), wire.float32(3, 1)]
        for m, kind in sorted(changes, key=lambda change: change[0])
    ]
    start = local(day.year, day.month, day.day, 0, 0)
    fields = [wire.message(1, start), wire.message(3, clock(0, 1)), packed(5, counts)]
    return wire.serialize([*fields, *(wire.message(7, entry) for entry in entries)])


def session(rng, start, sport, minutes, speed, heart):
    """A loop with hills around Nuuk, Greenland."""
    count = minutes * 60
    turn = [2 * math.pi * i / count for i in range(count)]
    speeds = [speed * (1 + 0.15 * math.sin(5 * a) + rng.gauss(0, 0.02)) for a in turn]
    hearts = [round(heart * (1 - 0.35 * math.exp(-i / 150)) + 9 * math.sin(5 * a + 2)) for i, a in enumerate(turn)]
    heights = [60 + 45 * math.sin(a - 1) + 14 * math.sin(4 * a) for a in turn]
    distance = sum(speeds) / 3.6
    radius = distance / (2 * math.pi) / 111_000
    radii = [radius * (1 + 0.28 * math.sin(3 * a) + 0.1 * math.sin(7 * a + 1)) for a in turn]
    latitude = [64.175 + r * math.sin(a) for r, a in zip(radii, turn)]
    longitude = [-51.70 + r * math.cos(a) / math.cos(math.radians(64.175)) for r, a in zip(radii, turn)]

    moment = local(start.year, start.month, start.day, start.hour, start.minute)
    duration = clock(minutes // 60, minutes % 60)
    average, highest, calories = sum(hearts) // count, max(hearts), minutes * 11
    climb = sum(max(0, b - a) for a, b in pairwise(heights))
    names = [
        wire.message(3, [wire.message(1, [wire.text(1, code)]), wire.message(2, [wire.text(1, name)])])
        for code, name in SPORTS[sport].items()
    ]
    prefix = f"/U/0/{start:%Y%m%d}/E/{start:%H%M%S}/"
    totals = [wire.float32(6, distance), wire.uint(7, calories)]
    heart_rates = wire.message(8, [wire.uint(1, average), wire.uint(2, highest)])
    base = [wire.message(3, [wire.uint(1, sport)]), wire.float32(4, distance), wire.uint(5, calories)]
    base += [wire.float32(10, climb), wire.float32(11, climb)]
    samples = [wire.message(1, [wire.uint(3, 1)]), packed(2, hearts), packed(6, heights, "<f"), packed(9, speeds, "<f")]
    samples.append(packed(11, list(accumulate(v / 3.6 for v in speeds)), "<f"))
    limits = [HEART_MAX * n // 10 for n in range(5, 11)]
    zones = []
    for low, high in pairwise(limits):
        spent = sum(low <= h < high for h in hearts)
        times = clock(spent // 3600, spent // 60 % 60, spent % 60)
        zones.append(
            wire.message(1, [wire.message(1, [wire.uint(1, low), wire.uint(2, high)]), wire.message(2, times)])
        )
    route = [packed(1, [i * 1000 for i in range(count)]), packed(2, latitude, "<d"), packed(3, longitude, "<d")]
    return {
        prefix + "TSESS.BPB": wire.serialize(
            [wire.message(1, moment), wire.message(5, duration), *totals, heart_rates]
        ),
        prefix + "00/BASE.BPB": wire.serialize([wire.message(1, moment), wire.message(2, duration), *base]),
        prefix + "00/STATS.BPB": wire.serialize([wire.message(1, [wire.uint(2, average), wire.uint(3, highest)])]),
        prefix + "00/ZONES.BPB": wire.serialize(zones),
        prefix + "00/SPORT.BPB": wire.serialize([wire.message(1, [wire.uint(1, sport)]), *names]),
        prefix + "00/SAMPLES.GZB": gzip.compress(wire.serialize(samples)),
        prefix + "00/ROUTE.GZB": gzip.compress(wire.serialize(route)),
    }


def route_files(today):
    """Two invented routes on the watch, around the same point of the ocean as the sessions."""
    files = {}
    shapes = (("Lighthouse loop", 0.021, 3, 60), ("Long ridge", 0.055, 5, 340))
    for number, (name, size, waves, height) in enumerate(shapes):
        points, length = [], 0.0
        for i in range(161):
            angle = 2 * math.pi * i / 160
            radius = size * (1 + 0.25 * math.sin(waves * angle) + 0.1 * math.sin(7 * angle + number))
            lat, lon = 45 + radius * math.sin(angle), -30 + 1.4 * radius * math.cos(angle)
            altitude = 40 + height * (1 - math.cos(angle)) / 2 + height / 9 * math.sin(waves * angle)
            if points:
                length += routes._metres((points[-1].lat, points[-1].lon), (lat, lon))
            points.append(routes.Point(lat, lon, altitude, length / 1.2))
        route = routes.Route(name, points, length)
        files[f"{routes.ROUTES}{number}/PROUTE.BPB"] = routes.encode_proute(route, 1000 + number, today)
        files[f"{routes.FAV}{number}/TST.BPB"] = routes.encode_tst(name, 1000 + number)
        files[f"{routes.FAV}{number}/ID.BPB"] = routes.encode_id(2000 + number, today)
    return files


def watch_files(rng, today, days=DAYS):
    """The files of the demo watch: `days` days of data ending today, and the sessions."""
    files = {"/DEVICE.BPB": device("Demo watch"), **route_files(today)}
    for ago in range(days):
        day = today - timedelta(days=ago)
        folder = f"/U/0/{day:%Y%m%d}"
        files[f"{folder}/DSUM/DSUM.BPB"] = activity(day, rng.randrange(4000, 15000))
        files[f"{folder}/SLEEP/SLEEPRES.BPB"] = sleep(rng, day)
        # A slow change over the months, and a tired week at the end.
        tired = 5 if ago < 7 else 0
        beat = 60000 // round(rng.gauss(51 + 2 * math.sin(ago / 30) + tired, 1.5))
        variability = round(rng.gauss(62 - 5 * math.sin(ago / 30) - 3 * tired, 5))
        if ago < 30:
            files[f"{folder}/NR/AUTOS.BPB"] = heart(rng, day, 60000 / beat)
        files[f"{folder}/NR/NR.BPB"] = wire.serialize(
            [
                wire.float32(3, max(-10, min(10, rng.gauss(1 - 1.2 * tired, 4)))),
                wire.uint(8, beat),
                wire.uint(9, variability),
                wire.uint(10, round(60000 / rng.gauss(13.5 + tired / 8, 0.3))),
            ]
        )
    plan = (
        (1, 1, 42, 10.8, 152),
        (4, 11, 95, 4.6, 118),
        (8, 2, 70, 24.5, 138),
        (11, 1, 30, 12.1, 164),
        (16, 1, 55, 10.2, 148),
        *((ago, 1, rng.randrange(25, 65), rng.uniform(9.5, 12), rng.randrange(138, 162)) for ago in range(20, days, 9)),
    )
    for ago, *details in plan:
        if ago < days:
            files |= session(rng, today.replace(hour=17, minute=5) - timedelta(days=ago), *details)
    return files


def weigh(seconds, stopped=lambda: False):
    """A scale on which someone steps after a few seconds."""
    for _ in range(20):
        if stopped():
            return None
        time.sleep(0.2)
    return round(random.uniform(69, 71), 1)


class DemoWatch(RouteWatch):
    overwrites = True


def devices(rng, today, days=DAYS):
    """The simulated devices of the demo as ports: the watch and the band on a cable, and the wireless one.

    The random draw is the one main() made, so that tools/build_demo.py gets the very same
    data. `days` shortens the history; the default is unchanged.
    """
    old = {"/DEVICE.BPB": device("Demo band")}
    for ago in range(min(40, days)):
        day = today - timedelta(days=ago)
        steps = rng.randrange(3000, 12000)
        old[f"/U/0/{day:%Y%m%d}/DSUM/DSUM.BPB"] = activity(day, steps)
        old[f"/U/0/{day:%Y%m%d}/ACT/ASAMPL0.BPB"] = classes(rng, day, steps)
    ports = [
        Port(DemoWatch(watch_files(rng, today, days)).path, "Demo watch", "DEMO0001"),
        Port(FakeLoop(old).path, "Demo band", "DEMO0002", hid=True),
    ]
    paired = [Port(DemoWatch(watch_files(rng, today, days)).path, "Demo wireless", "DEMO0003", bluetooth=True)]
    return ports, paired


def weigh_ins(rng, today, root, days=DAYS):
    """Add the invented weigh-ins of the demo watch to its copied folder, oldest first."""
    for ago in range(min(88, days), 0, -4):
        when = today.replace(hour=7) - timedelta(days=ago, minutes=rng.randrange(40))
        weight.add(root / "DEMO0001", when, round(70 + math.sin(ago / 20) + rng.gauss(0, 0.4), 1))


def main():
    options = ArgumentParser(description="Nanuk Sync with simulated devices")
    options.add_argument("--http-port", type=int, default=8018)
    options.add_argument("--no-browser", action="store_true")
    options.add_argument("--window", action="store_true", help="in a window of its own, like `nanuk app`")
    args = options.parse_args()

    i18n.use(i18n.system_language())
    rng = random.Random(1)
    today = datetime.now().replace(minute=0, second=0, microsecond=0)
    ports, paired = devices(rng, today)
    with (
        tempfile.TemporaryDirectory() as directory,
        mock.patch.dict(os.environ, XDG_STATE_HOME=f"{directory}/state"),
        mock.patch.object(cli, "find_ports", lambda: ports),
        mock.patch.object(bluetooth, "find_ports", lambda: paired),
        mock.patch.object(cli, "open_watch", lambda port: Watch(port.path, port.hid)),
        mock.patch.object(scale, "paired", lambda: True),
        mock.patch.object(scale, "weigh", weigh),
    ):
        weigh_ins(rng, today, Path(directory) / "data")
        try:
            if args.window:
                window.run(Path(directory) / "data", args.http_port)
            else:
                serve(Path(directory) / "data", args.http_port, not args.no_browser)
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
