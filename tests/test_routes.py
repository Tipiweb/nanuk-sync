"""Tests for routes.py, on a fake watch that keeps folders like the real one."""

import math
import os
import struct
import sys
import tempfile
import time
import unittest
import uuid
import xml.etree.ElementTree as ET
from contextlib import redirect_stderr, redirect_stdout
from datetime import UTC, datetime
from io import StringIO
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
from fake import FakeWatch

from nanuk_sync import cli, i18n, routes, wire
from nanuk_sync.device import GET, PUT, REMOVE, Port, StatusError, Watch
from nanuk_sync.routes import Point, Route

NOW = datetime(2026, 5, 4, 12, 30, tzinfo=UTC)
FOLDERS = ("/U/0/ROUTES/", "/U/0/FAV/")

GPX_TRK = """<?xml version="1.0" encoding="UTF-8"?>
<gpx version="1.1" creator="test" xmlns="http://www.topografix.com/GPX/1/1">
  <metadata><name>Metadata name</name></metadata>
  <trk>
    <name>Morning walk</name>
    <trkseg>
      <trkpt lat="45.0" lon="4.0"><ele>100.0</ele><time>2026-03-01T08:00:00Z</time></trkpt>
      <trkpt lat="45.001" lon="4.001"><ele>110.0</ele><time>2026-03-01T08:01:00Z</time></trkpt>
    </trkseg>
    <trkseg>
      <trkpt lat="45.002" lon="4.0"><ele>105.0</ele><time>2026-03-01T08:02:00Z</time></trkpt>
    </trkseg>
  </trk>
</gpx>
"""

GPX_RTE = """<?xml version="1.0" encoding="UTF-8"?>
<gpx version="1.0" creator="test" xmlns="http://www.topografix.com/GPX/1/0">
  <rte>
    <name>To the lake</name>
    <rtept lat="45.5" lon="4.5"><ele>80.0</ele></rtept>
    <rtept lat="45.6" lon="4.6"><ele>90.0</ele></rtept>
  </rte>
</gpx>
"""


def tst_route_id(raw):
    """The route id that a TST.BPB content points to."""
    for field in wire.parse(raw):
        if field.number == 6 and field.wire == wire.BYTES:
            for inner in wire.parse(field.value):
                if inner.number == 5 and inner.wire == wire.BYTES:
                    for link in wire.parse(inner.value):
                        if link.number == 1:
                            return link.value
    return None


class RouteWatch(FakeWatch):
    """A fake watch that keeps folders like the real one.

    PUT on a path ending in / creates the folder, writing into a folder that
    does not exist fails with status 200, an existing file is never overwritten,
    and chosen writes or removals can be made to fail, before or after storing.
    """

    def __init__(self, files=None, folders=(), fail_writes=(), corrupt_writes=(), fail_removes=(), after_writes=()):
        super().__init__(files)
        self.folders = {"/"}
        for path in self.files:
            self._add_parents(path)
        for path in folders:
            self.folders.add(path)
            self._add_parents(path)
        self.fail_writes = set(fail_writes)
        self.corrupt_writes = set(corrupt_writes)
        self.fail_removes = set(fail_removes)
        self.after_writes = set(after_writes)
        self.writes = []

    @staticmethod
    def _parent(path):
        return path.rstrip("/").rsplit("/", 1)[0] + "/"

    def _add_parents(self, path):
        parent = self._parent(path)
        while parent not in self.folders:
            self.folders.add(parent)
            parent = self._parent(parent)

    def _answer(self, message):
        head = int.from_bytes(message[:2], "little")
        if head & 0x8000:
            super()._answer(message)  # the queries, as before
            return
        operation = {f.number: f.value for f in wire.parse(message[2 : 2 + head])}
        command, path, content = operation[1], operation[2].decode(), message[2 + head :]
        if command == GET:
            if path.endswith("/"):
                self._list(path)
            elif path in self.files:
                self.reads.append(path)
                self._reply(self.files[path])
            else:
                self._status(103)
        elif command == PUT:
            self.writes.append(path)
            if path in self.fail_writes:
                self._status(200)
            elif path.endswith("/"):
                self._mkdir(path)
            else:
                self._write(path, content)
        elif command == REMOVE:
            self._remove(path)
        else:
            self._status(101)

    def _list(self, path):
        if path not in self.folders:
            self._status(103)
            return
        children = {}
        for name in self.folders:
            if name != path and self._parent(name) == path:
                children[name[len(path) :]] = 0
        for name, data in self.files.items():
            if self._parent(name) == path:
                children[name[len(path) :]] = len(data)
        entries = [wire.message(1, [wire.text(1, n), wire.uint(2, s)]) for n, s in sorted(children.items())]
        self._reply(wire.serialize(entries))

    def _mkdir(self, path):
        if path in self.folders:
            self._status(104)
        elif self._parent(path) not in self.folders:
            self._status(200)  # writing into a folder that does not exist
        else:
            self.folders.add(path)
            if path in self.after_writes:
                self._status(200)  # created, but the watch reports a failure
            else:
                self._reply(b"")

    def _write(self, path, content):
        if path in self.files:
            self._status(105)  # never overwrite
        elif self._parent(path) not in self.folders:
            self._status(200)
        else:
            self.files[path] = b"corrupted" if path in self.corrupt_writes else content
            if path in self.after_writes:
                self._status(200)  # stored, but the watch reports a failure
            else:
                self._reply(b"")

    def _remove(self, path):
        if path in self.fail_removes:
            self._status(200)
        elif path.endswith("/"):
            if path not in self.folders:
                self._status(103)
            elif any(self._parent(n) == path for n in (*self.folders, *self.files)):
                self._status(200)  # not empty
            else:
                self.folders.discard(path)
                self._reply(b"")
        elif path in self.files:
            del self.files[path]
            self._reply(b"")
        else:
            self._status(103)


class Base(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = Path(directory.name)
        self.enterContext(mock.patch.dict(os.environ, XDG_STATE_HOME=str(self.dir / "state")))
        i18n.use("en")

    def connect(self, files=None, folders=FOLDERS, **kwargs):
        self.fake = RouteWatch(files, folders=folders, **kwargs)
        self.addCleanup(self.fake.close)
        watch = Watch(self.fake.path, timeout=2)
        self.addCleanup(watch.close)
        return watch

    def write(self, content, name="track.gpx"):
        path = self.dir / name
        path.write_text(content)
        return path


class FakeTest(Base):
    def test_folders_like_the_real_watch(self):
        watch = self.connect()
        watch.write("/U/0/ROUTES/0/", b"")
        self.assertIn("/U/0/ROUTES/0/", self.fake.folders)
        watch.write("/U/0/ROUTES/0/PROUTE.BPB", b"abc")
        self.assertEqual([e.name for e in watch.listdir("/U/0/ROUTES/")], ["0/"])
        self.assertEqual([e.name for e in watch.listdir("/U/0/ROUTES/0/")], ["PROUTE.BPB"])
        # writing into a folder that does not exist fails with status 200
        with self.assertRaises(StatusError) as caught:
            watch.write("/U/0/ROUTES/9/PROUTE.BPB", b"x")
        self.assertEqual(caught.exception.code, 200)
        # and nothing is overwritten
        with self.assertRaises(StatusError) as caught:
            watch.write("/U/0/ROUTES/0/PROUTE.BPB", b"y")
        self.assertEqual(caught.exception.code, 105)
        self.assertEqual(self.fake.files["/U/0/ROUTES/0/PROUTE.BPB"], b"abc")
        # a folder is removed only once it is empty
        with self.assertRaises(StatusError):
            watch.remove("/U/0/ROUTES/0/")
        watch.remove("/U/0/ROUTES/0/PROUTE.BPB")
        watch.remove("/U/0/ROUTES/0/")
        self.assertNotIn("/U/0/ROUTES/0/", self.fake.folders)


class GpxTest(Base):
    def test_tracks_all_segments_and_their_times(self):
        route = routes.read_gpx(self.write(GPX_TRK))
        self.assertEqual(route.name, "Morning walk")
        self.assertEqual([(p.lat, p.lon) for p in route.points], [(45.0, 4.0), (45.001, 4.001), (45.002, 4.0)])
        self.assertEqual([p.altitude for p in route.points], [100.0, 110.0, 105.0])
        self.assertEqual([p.elapsed for p in route.points], [0.0, 60.0, 120.0])
        self.assertGreater(route.length, 0.0)

    def test_namespaces_do_not_matter(self):
        variants = (
            GPX_TRK,
            GPX_TRK.replace('xmlns="http://www.topografix.com/GPX/1/1"', 'xmlns="http://www.topografix.com/GPX/1/0"'),
            GPX_TRK.replace(' xmlns="http://www.topografix.com/GPX/1/1"', ""),
        )
        for content in variants:
            with self.subTest(content=content[:80]):
                route = routes.read_gpx(self.write(content))
                self.assertEqual(len(route.points), 3)
                self.assertEqual(route.name, "Morning walk")

    def test_routes_when_there_is_no_track(self):
        route = routes.read_gpx(self.write(GPX_RTE))
        self.assertEqual(route.name, "To the lake")
        self.assertEqual([(p.lat, p.lon) for p in route.points], [(45.5, 4.5), (45.6, 4.6)])
        # no times in the file: the offsets come from a walking speed of 4 km/h
        self.assertEqual(route.points[0].elapsed, 0.0)
        self.assertGreater(route.points[1].elapsed, 0.0)

    def test_name_fallbacks(self):
        bare = (
            '<gpx version="1.1" creator="test"><trk><trkseg><trkpt lat="45.0" lon="4.0"/>'
            '<trkpt lat="45.1" lon="4.1"/></trkseg></trk></gpx>'
        )
        metadata = (
            '<gpx version="1.1" creator="test"><metadata><name>Metadata name</name></metadata>'
            '<trk><trkseg><trkpt lat="45.0" lon="4.0"/><trkpt lat="45.1" lon="4.1"/></trkseg></trk></gpx>'
        )
        named = (
            '<gpx version="1.1" creator="test"><trk><name>Track name</name><trkseg>'
            '<trkpt lat="45.0" lon="4.0"/><trkpt lat="45.1" lon="4.1"/></trkseg></trk></gpx>'
        )
        self.assertEqual(routes.read_gpx(self.write(bare, "my walk.gpx")).name, "my walk")
        self.assertEqual(routes.read_gpx(self.write(metadata)).name, "Metadata name")
        self.assertEqual(routes.read_gpx(self.write(named)).name, "Track name")
        self.assertEqual(routes.read_gpx(self.write(named), "Given").name, "Given")

    def test_a_doctype_is_refused(self):
        content = """<?xml version="1.0"?>
<!DOCTYPE gpx [ <!ENTITY xxe "expanded"> ]>
<gpx version="1.1" creator="test"><trk><name>&xxe;</name><trkseg>
<trkpt lat="45.0" lon="4.0"/><trkpt lat="45.1" lon="4.1"/>
</trkseg></trk></gpx>"""
        with self.assertRaisesRegex(routes.RouteError, "DOCTYPE"):
            routes.read_gpx(self.write(content))

    def test_a_utf16_file_is_refused(self):
        content = """<?xml version="1.0"?>
<!DOCTYPE gpx [ <!ENTITY xxe "expanded"> ]>
<gpx version="1.1" creator="test"><trk><trkseg>
<trkpt lat="45.0" lon="4.0"/><trkpt lat="45.1" lon="4.1"/>
</trkseg></trk></gpx>"""
        path = self.dir / "utf16.gpx"
        path.write_bytes(content.encode("utf-16"))  # its NUL bytes hide the DOCTYPE from an ASCII search
        with self.assertRaisesRegex(routes.RouteError, "UTF-8"):
            routes.read_gpx(path)

    def test_a_file_over_25_mb_is_refused(self):
        path = self.dir / "big.gpx"
        with open(path, "wb") as f:
            f.truncate(routes.MAX_GPX + 1)
        with self.assertRaisesRegex(routes.RouteError, "25 MB"):
            routes.read_gpx(path)

    def test_a_damaged_file_is_refused(self):
        with self.assertRaisesRegex(routes.RouteError, "cannot read"):
            routes.read_gpx(self.write("<gpx><trk>"))

    def test_no_track_and_too_few_points(self):
        with self.assertRaisesRegex(routes.RouteError, "no track or route"):
            routes.read_gpx(self.write('<gpx version="1.1" creator="test"></gpx>'))
        one = '<gpx version="1.1" creator="test"><trk><trkseg><trkpt lat="45.0" lon="4.0"/></trkseg></trk></gpx>'
        with self.assertRaisesRegex(routes.RouteError, "at least two points"):
            routes.read_gpx(self.write(one))

    def test_bad_coordinates_are_refused(self):
        for lat, lon in (("91.0", "4.0"), ("45.0", "181.0"), ("nan", "4.0"), ("45.0", "inf"), (None, "4.0")):
            attr = f'lat="{lat}" ' if lat is not None else ""
            content = (
                f'<gpx version="1.1" creator="test"><trk><trkseg><trkpt {attr}lon="{lon}"/>'
                '<trkpt lat="45.1" lon="4.1"/></trkseg></trk></gpx>'
            )
            with self.subTest(lat=lat, lon=lon), self.assertRaisesRegex(routes.RouteError, "point 1"):
                routes.read_gpx(self.write(content))

    def test_times_that_do_not_increase_fall_back_to_walking_speed(self):
        template = '<gpx version="1.1" creator="test"><trk><trkseg>{}</trkseg></trk></gpx>'
        points = (
            '<trkpt lat="0.0" lon="0.0"><time>2026-03-01T08:00:00Z</time></trkpt>'
            '<trkpt lat="0.0" lon="0.001">{}</trkpt>'
        )
        for second in ("2026-03-01T08:00:00Z", "2026-03-01T07:59:00Z", None):
            moment = f"<time>{second}</time>" if second else ""
            with self.subTest(second=second):
                route = routes.read_gpx(self.write(template.format(points.format(moment))))
                # 0.001 degree of longitude at the equator: 111.32 m, walked at 4 km/h
                self.assertAlmostEqual(route.points[1].elapsed, 111.32 * 3.6 / 4, delta=0.01)
                self.assertAlmostEqual(route.length, 111.32, delta=0.01)

    def test_the_180th_meridian_is_taken_the_short_way(self):
        content = (
            '<gpx version="1.1" creator="test"><trk><trkseg>'
            '<trkpt lat="0.0" lon="179.9"/><trkpt lat="0.0" lon="-179.9"/>'
            "</trkseg></trk></gpx>"
        )
        route = routes.read_gpx(self.write(content))
        self.assertAlmostEqual(route.length, 0.2 * routes.METRE, delta=1.0)  # not 359.8 degrees

    def test_names_are_one_line_of_at_most_45_bytes(self):
        self.assertEqual(routes.clean_name("a\nb  c"), "a b c")
        self.assertEqual(len(routes.clean_name("x" * 100)), 45)
        shortened = routes.clean_name("é" * 30)
        self.assertEqual(shortened, "é" * 22)  # 44 bytes, no character cut
        route = routes.read_gpx(self.write(GPX_TRK), "n" * 100)
        self.assertEqual(len(route.name.encode("utf-8")), 45)


class SimplifyTest(unittest.TestCase):
    def test_a_short_track_is_kept_as_it_is(self):
        points = [Point(45.0, 4.0 + i * 0.0001) for i in range(10)]
        self.assertIs(routes.simplify(points), points)

    def test_collinear_points_reduce_to_the_ends(self):
        points = [Point(45.0, 4.0 + i * 0.0001) for i in range(100)]
        self.assertEqual(routes.simplify(points, 10), [points[0], points[-1]])

    def test_the_ends_are_kept_and_the_limit_is_met(self):
        points = [Point(45.0 + 0.001 * math.sin(i / 20), 4.0 + i * 0.00005) for i in range(1000)]
        kept = routes.simplify(points)
        self.assertLessEqual(len(kept), 500)
        self.assertIs(kept[0], points[0])
        self.assertIs(kept[-1], points[-1])

    def test_fewer_points_are_a_subset_of_more_points(self):
        points = [Point(45.0 + 0.001 * math.sin(i / 20), 4.0 + i * 0.00005) for i in range(1000)]
        small = {id(p) for p in routes.simplify(points, 10)}
        large = {id(p) for p in routes.simplify(points, 100)}
        self.assertEqual((len(small), len(large)), (10, 100))
        self.assertLessEqual(small, large)

    def test_the_turning_point_is_kept(self):
        points = [Point(45.0 + i * 0.0002, 4.0 + i * 0.0002) for i in range(6)]
        points += [Point(45.001 - (i - 5) * 0.0002, 4.001 + (i - 5) * 0.0002) for i in range(6, 11)]
        self.assertEqual(routes.simplify(points, 3), [points[0], points[5], points[10]])

    def test_a_hundred_thousand_points(self):
        count = 100_000
        points = [
            Point(45.0 + 0.01 * math.cos(2 * math.pi * i / count), 4.0 + 0.01 * math.sin(2 * math.pi * i / count))
            for i in range(count)
        ]
        start = time.monotonic()
        kept = routes.simplify(points)
        self.assertLess(time.monotonic() - start, 20)  # a few seconds on a normal machine
        self.assertLessEqual(len(kept), 500)
        self.assertIs(kept[0], points[0])
        self.assertIs(kept[-1], points[-1])


class EncodingTest(unittest.TestCase):
    def test_proute_structure(self):
        route = Route("Walk", [Point(45.0, 4.0, 100.0, 0.0), Point(45.001, 4.001, 110.0, 60.0)], 136.4)
        raw = routes.encode_proute(route, 0x40000001, NOW)
        fields = wire.parse(raw)
        self.assertEqual([f.number for f in fields], [1, 2, 3, 4, 5, 6, 6, 9, 10, 11, 12])
        by_number = {}
        for field in fields:
            by_number.setdefault(field.number, []).append(field)
        ident = wire.parse(by_number[1][0].value)
        self.assertEqual((ident[0].number, ident[0].value), (1, 0x40000001))
        self.assertEqual(wire.parse(by_number[2][0].value)[0].value.decode(), "Walk")
        first = {f.number: f.value for f in wire.parse(by_number[6][0].value)}
        self.assertEqual(first, {1: 0, 2: 0, 3: 0, 4: 0})  # the first point, all zeros
        self.assertEqual(by_number[9][0].value, 1)
        uuid.UUID(by_number[12][0].value.decode())
        for stamp in by_number[10] + by_number[11]:
            parsed = wire.parse(stamp.value)
            self.assertEqual([f.number for f in parsed], [1, 2, 3])
            self.assertEqual(parsed[2].value, 1)  # trusted, like device.system_datetime

    def test_offsets_are_zigzag_and_from_the_first_point(self):
        route = Route("W", [Point(45.0, 4.0, 100.0, 0.0), Point(45.0, 3.99999, 130.0, 90.0)], 1.0)
        raw = routes.encode_proute(route, 1, NOW)
        points = [f.value for f in wire.parse(raw) if f.number == 6]
        second = {f.number: f.value for f in wire.parse(points[1])}
        east = wire.zigzag(second[1])
        self.assertEqual(east, -round(0.00001 * routes.METRE * math.cos(math.radians(45.0))))  # west
        self.assertEqual(wire.zigzag(second[2]), 0)  # same latitude: no north offset
        self.assertEqual(second[3], 90000)  # milliseconds
        self.assertEqual(wire.zigzag(second[4]), 30)  # altitude difference

    def test_round_trip(self):
        points = [
            Point(45.0, 4.0, 100.0, 0.0),
            Point(45.0005, 4.0007, 123.0, 30.0),
            Point(45.001, 4.001, 99.0, 75.5),
        ]
        route = Route("Round trip", points, 234.5, route_id=0x50000000)
        back = routes.decode_proute(routes.encode_proute(route, 0x50000000, NOW))
        self.assertEqual((back.name, back.route_id), ("Round trip", 0x50000000))
        self.assertAlmostEqual(back.length, 234.5, delta=0.01)
        self.assertEqual(len(back.points), 3)
        for a, b in zip(points, back.points):
            self.assertAlmostEqual(a.lat, b.lat, delta=1e-5)
            self.assertAlmostEqual(a.lon, b.lon, delta=1e-5)
            self.assertAlmostEqual(a.altitude, b.altitude, delta=0.01)
            self.assertAlmostEqual(a.elapsed, b.elapsed, delta=0.001)

    def test_encode_id(self):
        fields = wire.parse(routes.encode_id(0x40000002, NOW))
        self.assertEqual([f.number for f in fields], [1, 2, 3])
        self.assertEqual(fields[0].value, 0x40000002)
        for stamp in fields[1:]:
            parsed = wire.parse(stamp.value)
            self.assertEqual([f.number for f in parsed], [1, 2, 3])
            self.assertEqual(parsed[2].value, 0)  # not marked trusted here

    def test_encode_tst(self):
        fields = wire.parse(routes.encode_tst("Morning walk", 0x40000001))
        self.assertEqual([f.number for f in fields], [2, 6])
        name = wire.parse(fields[0].value)
        self.assertEqual((name[0].number, name[0].value.decode()), (1, "Morning walk"))
        inner = wire.parse(fields[1].value)
        self.assertEqual([f.number for f in inner], [1, 4, 5])  # in this order
        self.assertEqual(inner[0].value, 3)
        self.assertEqual(inner[1].value, b"")
        link = wire.parse(inner[2].value)
        self.assertEqual((link[0].number, link[0].value), (1, 0x40000001))

    def test_round_trip_across_the_180th_meridian(self):
        points = [Point(0.0, 179.9, 10.0, 0.0), Point(0.0, -179.9, 20.0, 60.0)]
        route = Route("Dateline", points, 22264.0, route_id=0x40000001)
        back = routes.decode_proute(routes.encode_proute(route, 0x40000001, NOW))
        self.assertAlmostEqual(back.points[1].lon, -179.9, delta=1e-5)
        self.assertAlmostEqual(back.points[1].lat, 0.0, delta=1e-5)

    def test_to_gpx(self):
        route = Route("Walk", [Point(45.0, 4.0, 100.0, 0.0), Point(45.001, 4.001, 110.0, 60.0)], 136.4)
        root = ET.fromstring(routes.to_gpx(route))
        ns = {"g": "http://www.topografix.com/GPX/1/1"}
        self.assertEqual(root.find("g:trk/g:name", ns).text, "Walk")
        self.assertEqual(len(root.findall(".//g:trkpt", ns)), 2)


class WatchTest(Base):
    def setUp(self):
        super().setUp()
        self.route = Route(
            "Morning walk",
            [Point(45.0, 4.0, 100.0, 0.0), Point(45.001, 4.001, 110.0, 60.0), Point(45.002, 4.0, 105.0, 120.0)],
            272.8,
        )

    def test_add_route(self):
        watch = self.connect()
        stored = routes.add_route(watch, self.route, now=NOW)
        self.assertEqual(stored.number, 0)
        self.assertEqual(stored.name, "Morning walk")
        self.assertTrue(0x40000000 <= stored.route_id <= 0x7FFFFFFF)
        for path in ("/U/0/ROUTES/0/PROUTE.BPB", "/U/0/FAV/00/ID.BPB", "/U/0/FAV/00/TST.BPB"):
            self.assertIn(path, self.fake.files)
        self.assertIn("/U/0/ROUTES/0/", self.fake.folders)
        self.assertIn("/U/0/FAV/00/", self.fake.folders)
        self.assertEqual(tst_route_id(self.fake.files["/U/0/FAV/00/TST.BPB"]), stored.route_id)
        found = routes.list_routes(watch)
        self.assertEqual([(r.number, r.name, len(r.points)) for r in found], [(0, "Morning walk", 3)])

    def test_first_free_numbers_and_nothing_overwritten(self):
        watch = self.connect()
        routes.add_route(watch, self.route, now=NOW)
        before = dict(self.fake.files)
        stored = routes.add_route(watch, self.route, now=NOW)
        self.assertEqual(stored.number, 1)
        self.assertIn("/U/0/FAV/01/TST.BPB", self.fake.files)
        for path, content in before.items():
            self.assertEqual(self.fake.files[path], content)
        routes.remove_route(watch, 0, backups=self.dir / "backups", now=NOW)
        self.assertEqual(routes.add_route(watch, self.route, now=NOW).number, 0)

    def test_a_device_without_routes(self):
        watch = self.connect(folders=())
        with self.assertRaisesRegex(routes.RouteError, "no routes"):
            routes.add_route(watch, self.route, now=NOW)
        with self.assertRaisesRegex(routes.RouteError, "no routes"):
            routes.list_routes(watch)

    def test_a_failed_write_removes_only_what_this_call_created(self):
        failing = (
            "/U/0/ROUTES/0/",
            "/U/0/ROUTES/0/PROUTE.BPB",
            "/U/0/FAV/00/",
            "/U/0/FAV/00/ID.BPB",
            "/U/0/FAV/00/TST.BPB",
        )
        for path in failing:
            with self.subTest(path=path):
                watch = self.connect(fail_writes={path})
                before = dict(self.fake.files)
                with self.assertRaises(StatusError):
                    routes.add_route(watch, self.route, now=NOW)
                self.assertEqual(self.fake.files, before)
                self.assertEqual(self.fake.folders, {"/", "/U/", "/U/0/", "/U/0/S/", *FOLDERS})

    def test_a_write_that_reads_back_differently_is_removed(self):
        watch = self.connect(corrupt_writes={"/U/0/ROUTES/0/PROUTE.BPB"})
        before = dict(self.fake.files)
        with self.assertRaisesRegex(routes.RouteError, "did not store"):
            routes.add_route(watch, self.route, now=NOW)
        self.assertEqual(self.fake.files, before)
        self.assertNotIn("/U/0/ROUTES/0/", self.fake.folders)

    def test_the_id_is_not_already_used(self):
        watch = self.connect()
        with mock.patch.object(routes, "randint", return_value=0x40000001):
            first = routes.add_route(watch, self.route, now=NOW)
        with mock.patch.object(routes, "randint", side_effect=[0x40000001, 0x40000002, 0x40000003]):
            second = routes.add_route(watch, self.route, now=NOW)
        self.assertEqual((first.route_id, second.route_id), (0x40000001, 0x40000002))

    def test_long_tracks_are_simplified_but_their_length_is_kept(self):
        watch = self.connect()
        count = 600
        points = [
            (45.0 + 0.001 * math.cos(2 * math.pi * i / count), 4.0 + 0.001 * math.sin(2 * math.pi * i / count))
            for i in range(count)
        ]
        rows = "".join(f'<trkpt lat="{lat}" lon="{lon}"/>' for lat, lon in points)
        content = f'<gpx version="1.1" creator="test"><trk><name>Circle</name><trkseg>{rows}</trkseg></trk></gpx>'
        route = routes.read_gpx(self.write(content, "circle.gpx"))
        self.assertEqual(len(route.points), count)
        routes.add_route(watch, route, now=NOW)
        fields = wire.parse(self.fake.files["/U/0/ROUTES/0/PROUTE.BPB"])
        self.assertEqual(sum(1 for f in fields if f.number == 6), 500)
        stored = next(struct.unpack("<f", f.value)[0] for f in fields if f.number == 3)
        self.assertAlmostEqual(stored, route.length, delta=0.5)  # of the original track

    def test_a_write_that_fails_after_creating_is_cleaned_up(self):
        # the watch stored the file but reported a failure: nothing may remain
        watch = self.connect(after_writes={"/U/0/ROUTES/0/PROUTE.BPB"})
        before = dict(self.fake.files)
        with self.assertRaises(StatusError):
            routes.add_route(watch, self.route, now=NOW)
        self.assertEqual(self.fake.files, before)
        self.assertEqual(self.fake.folders, {"/", "/U/", "/U/0/", "/U/0/S/", *FOLDERS})

    def test_a_cleanup_failure_names_the_paths_that_remain(self):
        watch = self.connect(
            fail_writes={"/U/0/FAV/00/TST.BPB"},
            fail_removes={"/U/0/ROUTES/0/PROUTE.BPB"},
        )
        with self.assertRaises(routes.RouteError) as caught:
            routes.add_route(watch, self.route, now=NOW)
        self.assertIn("/U/0/ROUTES/0/PROUTE.BPB", str(caught.exception))
        self.assertIn("/U/0/ROUTES/0/", str(caught.exception))
        self.assertIn("/U/0/ROUTES/0/PROUTE.BPB", self.fake.files)  # still there, and said so

    def test_an_unreadable_file_does_not_block_the_others(self):
        watch = self.connect()
        routes.add_route(watch, self.route, now=NOW)
        other = Route("Other", [Point(46.0, 5.0), Point(46.001, 5.001)], 150.0)
        routes.add_route(watch, other, now=NOW)
        self.fake.files["/U/0/ROUTES/0/PROUTE.BPB"] = b"\x08"  # truncated varint: unreadable
        self.fake.files["/U/0/FAV/00/ID.BPB"] = b"\x08"
        self.assertEqual([r.number for r in routes.list_routes(watch)], [1])
        stored = routes.add_route(watch, self.route, now=NOW)
        self.assertEqual(stored.number, 2)  # the unreadable folder number is still used
        self.fake.files["/U/0/FAV/02/TST.BPB"] = b"\x08"
        routes.remove_route(watch, 1, backups=self.dir / "backups", now=NOW)
        self.assertNotIn("/U/0/ROUTES/1/PROUTE.BPB", self.fake.files)
        self.assertIn("/U/0/ROUTES/2/PROUTE.BPB", self.fake.files)

    def test_get_route(self):
        watch = self.connect()
        self.assertEqual(routes.list_routes(watch), [])
        routes.add_route(watch, self.route, now=NOW)
        found = routes.get_route(watch, 0)
        self.assertEqual((found.number, found.name, len(found.points)), (0, "Morning walk", 3))
        with self.assertRaisesRegex(routes.RouteError, "no route number 3"):
            routes.get_route(watch, 3)

    def test_remove_route(self):
        watch = self.connect()
        routes.add_route(watch, self.route, now=NOW)
        other = Route("Other", [Point(46.0, 5.0), Point(46.001, 5.001)], 150.0)
        routes.add_route(watch, other, now=NOW)
        removed_paths = ("/U/0/ROUTES/0/PROUTE.BPB", "/U/0/FAV/00/ID.BPB", "/U/0/FAV/00/TST.BPB")
        before = {path: self.fake.files[path] for path in removed_paths}
        backups = self.dir / "backups"
        removed = routes.remove_route(watch, 0, backups=backups, now=NOW)
        self.assertEqual(removed.name, "Morning walk")
        for path in removed_paths:
            self.assertNotIn(path, self.fake.files)
        self.assertNotIn("/U/0/ROUTES/0/", self.fake.folders)
        self.assertNotIn("/U/0/FAV/00/", self.fake.folders)
        # only what the caller named is gone
        self.assertIn("/U/0/ROUTES/1/PROUTE.BPB", self.fake.files)
        self.assertIn("/U/0/FAV/01/TST.BPB", self.fake.files)
        # a local copy of every removed file was saved first
        saved = sorted(p.read_bytes() for p in backups.iterdir())
        self.assertEqual(saved, sorted(before.values()))

    def test_remove_route_with_two_favourites(self):
        watch = self.connect()
        stored = routes.add_route(watch, self.route, now=NOW)
        # a second favourite pointing to the same route, as the watch could hold
        self.fake.folders.add("/U/0/FAV/01/")
        self.fake.files["/U/0/FAV/01/ID.BPB"] = routes.encode_id(0x40000099, NOW)
        self.fake.files["/U/0/FAV/01/TST.BPB"] = routes.encode_tst("Copy", stored.route_id)
        backups = self.dir / "backups"
        routes.remove_route(watch, 0, backups=backups, now=NOW)
        self.assertEqual(len(list(backups.iterdir())), 5)  # distinct names, nothing lost
        self.assertNotIn("/U/0/FAV/01/", self.fake.folders)
        self.assertNotIn("/U/0/ROUTES/0/", self.fake.folders)

    def test_remove_an_unknown_route(self):
        watch = self.connect()
        with self.assertRaisesRegex(routes.RouteError, "no route number 7"):
            routes.remove_route(watch, 7, backups=self.dir / "backups", now=NOW)


class CliTest(Base):
    def setUp(self):
        super().setUp()
        self.fake = RouteWatch(folders=FOLDERS)
        self.addCleanup(self.fake.close)
        port = Port(self.fake.path, "Fake", "AAA")
        self.enterContext(mock.patch.object(cli, "choose_port", lambda device=None: port))

    def run_cli(self, *argv, answers=()):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err), mock.patch("builtins.input", side_effect=list(answers)):
            code = cli.main(["--lang", "en", *argv])
        return code, out.getvalue() + err.getvalue()

    def add(self, route):
        with Watch(self.fake.path, timeout=2) as watch:
            return routes.add_route(watch, route, now=NOW)

    def test_routes_lists_the_routes(self):
        self.add(Route("Morning walk", [Point(45.0, 4.0), Point(45.001, 4.001)], 136.0))
        code, out = self.run_cli("routes")
        self.assertEqual(code, 0)
        self.assertIn("Morning walk", out)
        self.assertIn("km", out)
        self.assertIn("2 points", out)

    def test_routes_empty(self):
        code, out = self.run_cli("routes")
        self.assertEqual(code, 0)
        self.assertIn("no route", out)

    def test_import_route_asks_then_writes(self):
        path = self.write(GPX_TRK, "walk.gpx")
        code, out = self.run_cli("import-route", str(path), answers=["n"])
        self.assertEqual(code, 0)
        self.assertIn("Morning walk", out)
        self.assertIn("Experimental", out)
        self.assertNotIn("/U/0/ROUTES/0/PROUTE.BPB", self.fake.files)
        code, out = self.run_cli("import-route", str(path), answers=["y"])
        self.assertEqual(code, 0)
        self.assertIn("/U/0/ROUTES/0/PROUTE.BPB", self.fake.files)
        self.assertIn("number 0", out)

    def test_import_route_with_yes_and_a_name(self):
        path = self.write(GPX_TRK, "walk.gpx")
        code, _ = self.run_cli("import-route", str(path), "--name", "Given name", "--yes")
        self.assertEqual(code, 0)
        stored = routes.decode_proute(self.fake.files["/U/0/ROUTES/0/PROUTE.BPB"])
        self.assertEqual(stored.name, "Given name")
        self.assertEqual(len(stored.points), 3)

    def test_import_route_refuses_a_bad_file(self):
        path = self.write("<gpx><trk>", "bad.gpx")
        code, out = self.run_cli("import-route", str(path), "--yes")
        self.assertEqual(code, 1)
        self.assertIn("cannot read", out)
        self.assertEqual(self.fake.writes, [])

    def test_export_route(self):
        self.add(Route("Morning walk", [Point(45.0, 4.0, 100.0, 0.0), Point(45.001, 4.001, 110.0, 60.0)], 136.0))
        target = self.dir / "out.gpx"
        code, _ = self.run_cli("export-route", "0", "-o", str(target))
        self.assertEqual(code, 0)
        root = ET.fromstring(target.read_bytes())
        ns = {"g": "http://www.topografix.com/GPX/1/1"}
        self.assertEqual(root.find("g:trk/g:name", ns).text, "Morning walk")
        self.assertEqual(len(root.findall(".//g:trkpt", ns)), 2)

    def test_export_route_refuses_an_existing_file(self):
        self.add(Route("Morning walk", [Point(45.0, 4.0), Point(45.001, 4.001)], 136.0))
        target = self.dir / "out.gpx"
        target.write_text("keep me")
        code, out = self.run_cli("export-route", "0", "-o", str(target))
        self.assertEqual(code, 1)
        self.assertIn("already exists", out)
        self.assertEqual(target.read_text(), "keep me")

    def test_export_an_unknown_route(self):
        code, out = self.run_cli("export-route", "3", "-o", str(self.dir / "x.gpx"))
        self.assertEqual(code, 1)
        self.assertIn("no route number 3", out)

    def test_remove_route_asks(self):
        self.add(Route("Morning walk", [Point(45.0, 4.0), Point(45.001, 4.001)], 136.0))
        code, _ = self.run_cli("remove-route", "0", answers=["n"])
        self.assertEqual(code, 0)
        self.assertIn("/U/0/ROUTES/0/PROUTE.BPB", self.fake.files)
        code, out = self.run_cli("remove-route", "0", answers=["y"])
        self.assertEqual(code, 0)
        self.assertNotIn("/U/0/ROUTES/0/PROUTE.BPB", self.fake.files)
        self.assertIn("removed", out)


if __name__ == "__main__":
    unittest.main()
