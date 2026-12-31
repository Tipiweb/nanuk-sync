"""Import a GPX file as a route on the watches that support it.

A route is written as /U/0/ROUTES/<n>/PROUTE.BPB, and a favourite that points
to it as /U/0/FAV/<nn>/ (ID.BPB and TST.BPB). The Grit X Pro accepts these
files; that the watch shows the new route is not confirmed yet.
"""

from __future__ import annotations

import heapq
import math
import struct
import xml.etree.ElementTree as ET
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from pathlib import Path
from random import randint
from uuid import uuid4

from . import settings, wire
from .device import DeviceError, StatusError, Watch, system_datetime
from .export import GPX
from .i18n import t

ROUTES = "/U/0/ROUTES/"
FAV = "/U/0/FAV/"
MAX_POINTS = 500  # the Grit X Pro keeps at most 500 points per route
MAX_GPX = 25 << 20  # bytes
MAX_NAME = 45  # bytes of UTF-8
METRE = 111320.0  # metres in a degree of latitude, approximately
WALKING = 4 / 3.6  # metres per second: a walking speed of 4 km/h


class RouteError(ValueError):
    """An unusable GPX file, or a route the watch cannot take."""


class NoRoutesError(RouteError):
    """A device without routes at all."""


class NoRouteError(RouteError):
    """No route with this number."""


@dataclass
class Point:
    lat: float
    lon: float
    altitude: float | None = None
    elapsed: float | None = None  # seconds after the first point


@dataclass
class Route:
    name: str
    points: list[Point]
    length: float = 0.0  # metres, computed on the original track
    number: int | None = None  # folder number under /U/0/ROUTES/
    route_id: int | None = None


# -- reading a GPX file ------------------------------------------------------


def _local(tag: str) -> str:
    """The name of a tag without its namespace, which varies between GPX files."""
    return tag.rsplit("}", 1)[-1]


def _child_text(element: ET.Element, name: str) -> str:
    for child in element:
        if _local(child.tag) == name and child.text:
            return child.text.strip()
    return ""


def _number(text: str) -> float | None:
    try:
        value = float(text)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def _when(text: str) -> datetime | None:
    if not text:
        return None
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment


def _gpx_point(element: ET.Element, n: int) -> tuple:
    """One trkpt or rtept; coordinates missing, not finite or out of range are refused."""
    try:
        lat, lon = float(element.get("lat")), float(element.get("lon"))
    except (TypeError, ValueError):
        raise RouteError(t("error.gpx_coordinates", n=n)) from None
    if not (math.isfinite(lat) and math.isfinite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180):
        raise RouteError(t("error.gpx_coordinates", n=n))
    return lat, lon, _number(_child_text(element, "ele")), _when(_child_text(element, "time"))


def _gpx_points(root: ET.Element) -> tuple[list[tuple], str]:
    """The points of the tracks (all segments), else of the routes, and the name in the file."""
    tracks = [e for e in root.iter() if _local(e.tag) == "trk"]
    containers = tracks or [e for e in root.iter() if _local(e.tag) == "rte"]
    segment_tag, point_tag = ("trkseg", "trkpt") if tracks else ("", "rtept")
    points, name = [], ""
    for container in containers:
        name = name or _child_text(container, "name")
        segments = [e for e in container.iter() if _local(e.tag) == segment_tag] if tracks else [container]
        for segment in segments:
            for element in segment:
                if _local(element.tag) == point_tag:
                    points.append(_gpx_point(element, len(points) + 1))
    return points, name


def _metadata_name(root: ET.Element) -> str:
    for element in root.iter():
        if _local(element.tag) == "metadata":
            return _child_text(element, "name")
    return ""


def _lon_delta(a: float, b: float) -> float:
    """The short way from longitude a to longitude b, in degrees."""
    return (b - a + 180) % 360 - 180


def _metres(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Distance in metres between two (lat, lon) pairs."""
    lat = math.radians((a[0] + b[0]) / 2)
    return math.hypot(_lon_delta(a[1], b[1]) * METRE * math.cos(lat), (b[0] - a[0]) * METRE)


def _elapsed(raw_points: list[tuple], coordinates: list[tuple[float, float]]) -> list[float]:
    """Seconds after the first point: from the GPX times if they all increase, else at 4 km/h."""
    times = [p[3] for p in raw_points]
    if all(times) and all(b > a for a, b in pairwise(times)):
        return [(moment - times[0]).total_seconds() for moment in times]
    out = [0.0]
    for a, b in pairwise(coordinates):
        out.append(out[-1] + _metres(a, b) / WALKING)
    return out


def parse_gpx(raw: bytes, name: str | None = None, fallback: str = "") -> Route:
    """Parse a GPX file: all the points of its tracks, else of its routes."""
    if len(raw) > MAX_GPX:
        raise RouteError(t("error.gpx_too_large"))
    if b"\x00" in raw:
        raise RouteError(t("error.gpx_encoding"))
    if b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():
        raise RouteError(t("error.gpx_doctype"))
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as e:
        raise RouteError(t("error.gpx_parse", reason=e)) from None
    raw_points, found = _gpx_points(root)
    if not raw_points:
        raise RouteError(t("error.gpx_empty"))
    if len(raw_points) < 2:
        raise RouteError(t("error.gpx_points"))
    coordinates = [(p[0], p[1]) for p in raw_points]
    length = sum(_metres(a, b) for a, b in pairwise(coordinates))
    elapsed = _elapsed(raw_points, coordinates)
    points = [Point(p[0], p[1], p[2], e) for p, e in zip(raw_points, elapsed)]
    return Route(clean_name(name or found or _metadata_name(root) or fallback), points, length)


def read_gpx(path: Path, name: str | None = None) -> Route:
    """Read a GPX file: all the points of its tracks, else of its routes."""
    if path.stat().st_size > MAX_GPX:
        raise RouteError(t("error.gpx_too_large"))
    return parse_gpx(path.read_bytes(), name, path.stem)


# -- simplifying -------------------------------------------------------------


def _offsets(points: list[Point]) -> tuple[list[float], list[float]]:
    """Metres east and north of the first point, for each point."""
    first = points[0]
    cos_lat = math.cos(math.radians(first.lat))
    xs = [_lon_delta(first.lon, p.lon) * METRE * cos_lat for p in points]
    ys = [(p.lat - first.lat) * METRE for p in points]
    return xs, ys


def simplify(points: list[Point], limit: int = MAX_POINTS) -> list[Point]:
    """At most limit points, kept by Ramer-Douglas-Peucker, run iteratively.

    Segments wait in a heap, and the one whose farthest point would be kept at
    the largest tolerance is split first, until limit points are kept: the
    tolerance that fits is found by itself, and the first and last points stay.
    """
    if len(points) <= limit:
        return points
    xs, ys = _offsets(points)
    kept = {0, len(points) - 1}
    heap: list[tuple[float, int, int, int]] = []

    def push(a: int, b: int, upper: float) -> None:
        """Push the segment (a, b) with the tolerance at which its farthest point is kept."""
        best, best_cross = -1, 0.0
        ax, ay = xs[a], ys[a]
        dx, dy = xs[b] - ax, ys[b] - ay
        for i in range(a + 1, b):
            cross = abs(dx * (ys[i] - ay) - dy * (xs[i] - ax))
            if cross > best_cross:
                best, best_cross = i, cross
        if best < 0:
            return  # all the points are on the chord
        chord = math.hypot(dx, dy)
        distance = best_cross / chord if chord else math.hypot(xs[best] - ax, ys[best] - ay)
        heapq.heappush(heap, (-min(distance, upper), a, b, best))

    push(0, len(points) - 1, math.inf)
    while heap and len(kept) < limit:
        negative, a, b, i = heapq.heappop(heap)
        kept.add(i)
        push(a, i, -negative)
        push(i, b, -negative)
    return [points[i] for i in sorted(kept)]


def climb(points: list[Point]) -> float | None:
    """Metres climbed, ignoring rises of at most 5 m above the last retained low."""
    altitudes = [p.altitude for p in points if p.altitude is not None]
    if len(altitudes) < 2:
        return None
    total, low = 0.0, altitudes[0]
    for altitude in altitudes[1:]:
        if altitude < low:
            low = altitude
        elif altitude - low > 5:
            # Keeping only rises over 5 m keeps small altitude oscillations from adding up.
            total += altitude - low
            low = altitude
    return total


def outline(route: Route) -> dict:
    """The route as the web page shows it, with at most MAX_POINTS coordinates."""
    kept = simplify(route.points, MAX_POINTS)
    return {
        "number": route.number,
        "route_id": route.route_id,
        "name": route.name,
        "length": float(route.length),
        "climb": climb(kept),
        "count": len(kept),
        "points": [[point.lat, point.lon, point.altitude] for point in kept],
    }


# -- encoding and decoding ---------------------------------------------------


def clean_name(name: str) -> str:
    """One line of at most 45 bytes of UTF-8, without cutting a character."""
    return " ".join(name.split()).encode("utf-8")[:MAX_NAME].decode("utf-8", "ignore")


def sint(number: int, value: int) -> wire.Field:
    """A sint32 field: zigzag-encoded, as the watch writes it."""
    return wire.uint(number, (value << 1) ^ (value >> 31))


def double(number: int, value: float) -> wire.Field:
    return wire.Field(number, wire.FIXED64, struct.pack("<d", value))


def encode_proute(route: Route, route_id: int, now: datetime) -> bytes:
    """Encode a route as the content of a PROUTE.BPB file."""
    points = route.points
    first = points[0]
    altitude0 = first.altitude or 0.0
    xs, ys = _offsets(points)
    stamp = system_datetime(now)
    fields = [
        wire.message(1, [wire.uint(1, route_id)]),
        wire.message(2, [wire.text(1, clean_name(route.name))]),
        wire.float32(3, route.length),
        wire.message(4, [double(1, first.lat), double(2, first.lon)]),
        wire.float32(5, altitude0),
    ]
    for point, east, north in zip(points, xs, ys):
        offsets = [
            sint(1, round(east)),
            sint(2, round(north)),
            wire.uint(3, round((point.elapsed or 0.0) * 1000)),
            sint(4, round((point.altitude or 0.0) - altitude0)),
        ]
        fields.append(wire.message(6, offsets))
    fields += [
        wire.uint(9, 1),
        wire.message(10, stamp),
        wire.message(11, stamp),
        wire.text(12, str(uuid4())),
    ]
    return wire.serialize(fields)


def encode_id(favourite_id: int, now: datetime) -> bytes:
    """Encode the content of an ID.BPB file; its times are not marked trusted."""
    stamp = system_datetime(now, 0)
    return wire.serialize([wire.uint(1, favourite_id), wire.message(2, stamp), wire.message(3, stamp)])


def encode_tst(name: str, route_id: int) -> bytes:
    """Encode the content of a TST.BPB file: a favourite that points to a route."""
    link = wire.message(
        6,
        [
            wire.uint(1, 3),
            wire.Field(4, wire.BYTES, b""),
            wire.message(5, [wire.uint(1, route_id)]),
        ],
    )
    return wire.serialize([wire.message(2, [wire.text(1, clean_name(name))]), link])


def _index(raw: bytes) -> dict[int, list[wire.Field]]:
    fields: dict[int, list[wire.Field]] = {}
    for field in wire.parse(raw):
        fields.setdefault(field.number, []).append(field)
    return fields


def _last(fields: dict[int, list[wire.Field]], number: int) -> wire.Field | None:
    found = fields.get(number)
    return found[-1] if found else None


def _raw(fields: dict[int, list[wire.Field]], number: int) -> bytes:
    field = _last(fields, number)
    return field.value if field is not None and field.wire == wire.BYTES else b""


def _uint(fields: dict[int, list[wire.Field]], number: int, default: int | None = None) -> int:
    field = _last(fields, number)
    if field is not None and field.wire == wire.VARINT:
        return field.value
    if default is not None:
        return default
    raise wire.WireError(f"field {number} is not an integer")


def _text(fields: dict[int, list[wire.Field]], number: int) -> str:
    field = _last(fields, number)
    if field is None or field.wire != wire.BYTES:
        return ""
    return field.value.decode("utf-8", "replace")


def _float32(fields: dict[int, list[wire.Field]], number: int) -> float:
    field = _last(fields, number)
    if field is None or field.wire != wire.FIXED32 or len(field.value) != 4:
        return 0.0
    return struct.unpack("<f", field.value)[0]


def _double(fields: dict[int, list[wire.Field]], number: int) -> float:
    field = _last(fields, number)
    if field is None or field.wire != wire.FIXED64 or len(field.value) != 8:
        raise wire.WireError(f"field {number} is not a double")
    return struct.unpack("<d", field.value)[0]


def _unproject(lat0: float, lon0: float, east: float, north: float) -> tuple[float, float]:
    """Back from metres east and north of the first point to lat and lon."""
    cos_lat = math.cos(math.radians(lat0))
    lat = lat0 + north / METRE
    lon = lon0 + east / (METRE * cos_lat) if abs(cos_lat) > 1e-12 else lon0
    return lat, (lon + 180) % 360 - 180


def decode_proute(raw: bytes) -> Route:
    """Decode the content of a PROUTE.BPB file."""
    fields = _index(raw)
    route_id = _uint(_index(_raw(fields, 1)), 1)
    name = _text(_index(_raw(fields, 2)), 1)
    first = _index(_raw(fields, 4))
    lat0, lon0 = _double(first, 1), _double(first, 2)
    altitude0 = _float32(fields, 5)
    points = []
    for field in fields.get(6, []):
        if field.wire != wire.BYTES:
            continue
        point = _index(field.value)
        east = wire.zigzag(_uint(point, 1, 0))
        north = wire.zigzag(_uint(point, 2, 0))
        lat, lon = _unproject(lat0, lon0, east, north)
        altitude = altitude0 + wire.zigzag(_uint(point, 4, 0))
        points.append(Point(lat, lon, altitude, _uint(point, 3, 0) / 1000))
    return Route(name, points, _float32(fields, 3), route_id=route_id)


def to_gpx(route: Route) -> bytes:
    """Write a route as a GPX file, the way export.py writes sessions."""
    root = ET.Element("gpx", {"version": "1.1", "creator": "Nanuk Sync", "xmlns": GPX})
    track = ET.SubElement(root, "trk")
    ET.SubElement(track, "name").text = route.name
    segment = ET.SubElement(track, "trkseg")
    for point in route.points:
        element = ET.SubElement(segment, "trkpt", {"lat": f"{point.lat:.7f}", "lon": f"{point.lon:.7f}"})
        if point.altitude is not None:
            ET.SubElement(element, "ele").text = f"{point.altitude:.1f}"
    ET.indent(root)
    return ET.tostring(root, encoding="UTF-8", xml_declaration=True) + b"\n"


# -- on the watch ------------------------------------------------------------


def _folder(watch: Watch, path: str) -> None:
    try:
        watch.listdir(path)
    except StatusError:
        raise NoRoutesError(t("error.no_routes")) from None


def _free(used: set[int]) -> int:
    number = 0
    while number in used:
        number += 1
    return number


def _new_id(used: set[int]) -> int:
    while True:
        candidate = randint(0x40000000, 0x7FFFFFFF)
        if candidate not in used:
            return candidate


def _numbers(watch: Watch, path: str) -> set[int]:
    """The folder numbers already used under path."""
    return {int(e.name[:-1]) for e in watch.listdir(path) if e.is_dir and e.name[:-1].isdigit()}


def _fav_id(raw: bytes) -> int | None:
    for field in wire.parse(raw):
        if field.number == 1 and field.wire == wire.VARINT:
            return field.value
    return None


def _tst_route_id(raw: bytes) -> int | None:
    """The route id that a TST.BPB file points to, if any."""
    for field in wire.parse(raw):
        if field.number != 6 or field.wire != wire.BYTES:
            continue
        for inner in wire.parse(field.value):
            if inner.number != 5 or inner.wire != wire.BYTES:
                continue
            for link in wire.parse(inner.value):
                if link.number == 1 and link.wire == wire.VARINT:
                    return link.value
    return None


def copied_folder(root: Path) -> Path | None:
    """The routes folder in a copied device directory; None for a device without routes."""
    try:
        folder = (root / ROUTES.lstrip("/")).resolve()
        return folder if folder.is_relative_to(root.resolve()) and folder.is_dir() else None
    except (OSError, RuntimeError):
        return None


def read_copy(root: Path) -> list[Route]:
    """The routes in a copied device directory, sorted by folder number.

    A copy never forgets: a route removed from the watch since then is still in it.
    """
    folder = copied_folder(root)
    if folder is None:
        return []
    base, entries = root.resolve(), list(folder.iterdir())
    found = []
    for entry in entries:
        if not entry.name.isdigit():
            continue
        try:
            directory = entry.resolve()
            path = (directory / "PROUTE.BPB").resolve()
            if not directory.is_relative_to(base) or not directory.is_dir() or not path.is_relative_to(base):
                continue
            route = decode_proute(path.read_bytes())
        except (OSError, RuntimeError, wire.WireError):
            continue  # one unreadable file must not hide the others
        route.number = int(entry.name)
        found.append(route)
    return sorted(found, key=lambda r: r.number)


def list_routes(watch: Watch) -> list[Route]:
    """The routes on the watch, sorted by folder number."""
    _folder(watch, ROUTES)
    found = []
    for entry in watch.listdir(ROUTES):
        name = entry.name[:-1] if entry.is_dir else ""
        if not name.isdigit():
            continue
        try:
            route = decode_proute(watch.read(ROUTES + entry.name + "PROUTE.BPB"))
        except (StatusError, wire.WireError):
            continue  # one unreadable file must not hide the others
        route.number = int(name)
        found.append(route)
    return sorted(found, key=lambda r: r.number)


def get_route(watch: Watch, number: int) -> Route:
    """One route, by its folder number."""
    _folder(watch, ROUTES)
    try:
        raw = watch.read(f"{ROUTES}{number}/PROUTE.BPB")
    except StatusError:
        raise NoRouteError(t("error.no_route", n=number)) from None
    route = decode_proute(raw)
    route.number = number
    return route


def add_route(watch: Watch, route: Route, now: datetime | None = None) -> Route:
    """Write a route and its favourite on the watch, and read them back.

    The first free numbers are used and nothing is overwritten. If anything
    fails, what this call created is removed again; the error names any path
    that could not be removed.
    """
    now = now or datetime.now(UTC)
    _folder(watch, ROUTES)
    _folder(watch, FAV)
    if len(route.points) < 2:
        raise RouteError(t("error.gpx_points"))
    number = _free(_numbers(watch, ROUTES))
    favourite = _free(_numbers(watch, FAV))
    route_ids = {r.route_id for r in list_routes(watch)}
    favourite_ids = set()
    for entry in watch.listdir(FAV):
        if entry.is_dir and entry.name[:-1].isdigit():
            try:
                favourite_ids.add(_fav_id(watch.read(FAV + entry.name + "ID.BPB")))
            except (StatusError, wire.WireError):
                pass
    route_id = _new_id(route_ids)
    route = replace(route, name=clean_name(route.name), points=simplify(route.points), route_id=route_id)
    route_dir, fav_dir = f"{ROUTES}{number}/", f"{FAV}{favourite:02d}/"
    files = [
        (route_dir, b""),
        (route_dir + "PROUTE.BPB", encode_proute(route, route_id, now)),
        (fav_dir, b""),
        (fav_dir + "ID.BPB", encode_id(_new_id(favourite_ids), now)),
        (fav_dir + "TST.BPB", encode_tst(route.name, route_id)),
    ]
    created = []
    try:
        for path, content in files:
            created.append(path)  # the numbers were free: a failed write may still have created it
            watch.write(path, content)
        for path, content in files:
            if not path.endswith("/") and watch.read(path) != content:
                raise RouteError(t("error.route_readback", file=path))
    except Exception as e:
        left = []
        for path in reversed(created):
            try:
                watch.remove(path)
            except StatusError as error:
                if error.code != 103:  # already gone: nothing left to remove
                    left.append(path)
            except DeviceError:
                left.append(path)
        if left:
            raise RouteError(t("error.route_leftover", paths=", ".join(left))) from e
        raise
    return replace(route, number=number)


def remove_route(watch: Watch, number: int, backups: Path | None = None, now: datetime | None = None) -> Route:
    """Remove the route with this number and the favourites that point to it.

    Only what the caller names is removed, and a local copy of every removed
    file is saved first, the way settings.save_backup saves settings.
    """
    now = now or datetime.now(UTC)
    _folder(watch, ROUTES)
    _folder(watch, FAV)
    route = get_route(watch, number)
    route_dir = f"{ROUTES}{number}/"
    favourites = []
    for entry in watch.listdir(FAV):
        if not entry.is_dir:
            continue
        try:
            pointed = _tst_route_id(watch.read(FAV + entry.name + "TST.BPB"))
        except (StatusError, wire.WireError):
            continue
        if pointed == route.route_id:
            favourites.append(FAV + entry.name)
    doomed = [route_dir + e.name for e in watch.listdir(route_dir) if not e.is_dir]
    for directory in favourites:
        doomed += [directory + e.name for e in watch.listdir(directory) if not e.is_dir]
    target = backups or settings.backup_dir()
    for i, path in enumerate(doomed):
        # save_backup names the copy after the time: keep the names distinct
        settings.save_backup(target, path, watch.read(path), now + timedelta(microseconds=i))
    for path in doomed:
        watch.remove(path)
    watch.remove(route_dir)
    for directory in favourites:
        watch.remove(directory)
    return route
