"""Write training sessions as GPX or TCX."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from datetime import UTC, datetime

from .data import Exercise, Session

GPX = "http://www.topografix.com/GPX/1/1"
TPX = "http://www.garmin.com/xmlschemas/TrackPointExtension/v1"
TCX = "http://www.garmin.com/xmlschemas/TrainingCenterDatabase/v2"
AX = "http://www.garmin.com/xmlschemas/ActivityExtension/v2"
XSI = "http://www.w3.org/2001/XMLSchema-instance"

# Polar sport ids that map to one of the two sports TCX knows.
TCX_SPORTS = {1: "Running", 2: "Biking", 4: "Running", 5: "Biking"}


def _utc(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.") + f"{value.microsecond // 1000:03d}Z"


def _sub(parent: ET.Element, tag: str, value=None, **attributes) -> ET.Element:
    element = ET.SubElement(parent, tag, attributes)
    if value is not None:
        element.text = str(value)
    return element


def _render(root: ET.Element) -> bytes:
    ET.indent(root)
    return ET.tostring(root, encoding="UTF-8", xml_declaration=True) + b"\n"


def gpx(session: Session, exercises: list[Exercise]) -> bytes:
    root = ET.Element(
        "gpx",
        {
            "version": "1.1",
            "creator": "Nanuk Sync",
            "xmlns": GPX,
            "xmlns:gpxtpx": TPX,
            "xmlns:xsi": XSI,
            "xsi:schemaLocation": f"{GPX} {GPX}/gpx.xsd {TPX} {TPX[:-3]}v1.xsd",
        },
    )
    _sub(_sub(root, "metadata"), "time", _utc(session.start))
    for exercise in exercises:
        track = _sub(root, "trk")
        _sub(track, "name", session.name or exercise.sport)
        _sub(track, "type", exercise.sport)
        segment = _sub(track, "trkseg")
        for p in exercise.points:
            if p.lat is None:
                continue
            point = _sub(segment, "trkpt", lat=f"{p.lat:.7f}", lon=f"{p.lon:.7f}")
            if p.altitude is not None:
                _sub(point, "ele", f"{p.altitude:.1f}")
            _sub(point, "time", _utc(p.time))
            extras = [("atemp", p.temperature, ".1f"), ("hr", p.hr, "d"), ("cad", p.cadence, "d")]
            if any(value is not None for _, value, _ in extras):
                extension = _sub(_sub(point, "extensions"), "gpxtpx:TrackPointExtension")
                for tag, value, fmt in extras:
                    if value is not None:
                        _sub(extension, f"gpxtpx:{tag}", format(value, fmt))
    return _render(root)


def tcx(session: Session, exercises: list[Exercise]) -> bytes:
    root = ET.Element(
        "TrainingCenterDatabase",
        {"xmlns": TCX, "xmlns:xsi": XSI, "xsi:schemaLocation": f"{TCX} {TCX[:-3]}v2.xsd"},
    )
    activities = _sub(root, "Activities")
    for exercise in exercises:
        activity = _sub(activities, "Activity", Sport=TCX_SPORTS.get(exercise.sport_id, "Other"))
        _sub(activity, "Id", _utc(exercise.start))
        lap = _sub(activity, "Lap", StartTime=_utc(exercise.start))
        _sub(lap, "TotalTimeSeconds", f"{exercise.duration:.3f}")
        _sub(lap, "DistanceMeters", f"{exercise.distance:.1f}")
        _sub(lap, "Calories", exercise.calories)
        for tag, value in (("AverageHeartRateBpm", exercise.hr_avg), ("MaximumHeartRateBpm", exercise.hr_max)):
            if value:
                _sub(_sub(lap, tag), "Value", value)
        _sub(lap, "Intensity", "Active")
        _sub(lap, "TriggerMethod", "Manual")
        track = _sub(lap, "Track")
        for p in exercise.points:
            point = _sub(track, "Trackpoint")
            _sub(point, "Time", _utc(p.time))
            if p.lat is not None:
                position = _sub(point, "Position")
                _sub(position, "LatitudeDegrees", f"{p.lat:.7f}")
                _sub(position, "LongitudeDegrees", f"{p.lon:.7f}")
            if p.altitude is not None:
                _sub(point, "AltitudeMeters", f"{p.altitude:.1f}")
            if p.distance is not None:
                _sub(point, "DistanceMeters", f"{p.distance:.1f}")
            if p.hr is not None:
                _sub(_sub(point, "HeartRateBpm"), "Value", p.hr)
            if p.cadence is not None:
                _sub(point, "Cadence", min(p.cadence, 254))
            if p.speed is not None:
                extension = _sub(_sub(point, "Extensions"), "TPX", xmlns=AX)
                _sub(extension, "Speed", f"{p.speed / 3.6:.3f}")
    return _render(root)


FORMATS = {"gpx": gpx, "tcx": tcx}
