"""Body weight from a scale, kept as one small file per weigh-in.

The scale sends one weight, live: no date, no history, and it does not know who
stands on it. A weigh-in is therefore started from one device and belongs to
the person of that device. Each weigh-in is its own file, named after its local
time, so that backups made on different computers merge without a conflict.
"""

from __future__ import annotations

import json
import math
import os
import re
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

from . import data
from .i18n import t

FOLDER = "weight"
MIN_KG, MAX_KG = 15, 300  # kilograms; outside this range no scale measures a person
ID = re.compile(r"\d{8}T\d{6}")


def _folder(root: Path) -> Path:
    return root / FOLDER


def add(root: Path, when: datetime, kg: float) -> str:
    """Store one weigh-in in the device folder and return its id.

    `when` is a local time; a time zone on it is dropped, the wall clock is what
    is kept. A second weigh-in in the same second takes the next free second,
    so that it never replaces the first one.
    """
    if isinstance(kg, bool) or not isinstance(kg, (int, float)) or not math.isfinite(kg) or not MIN_KG <= kg <= MAX_KG:
        raise ValueError(t("error.weight_range", low=MIN_KG, high=MAX_KG))
    when = when.replace(tzinfo=None)
    folder = _folder(root)
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    while (target := folder / f"{when:%Y%m%dT%H%M%S}.json").exists():
        when += timedelta(seconds=1)
    # mkstemp makes a file that only its owner can read: this is health data.
    handle, name = tempfile.mkstemp(prefix=target.name + ".", suffix=".part", dir=folder)
    with os.fdopen(handle, "w", encoding="utf-8") as f:
        f.write(json.dumps({"time": when.isoformat(timespec="seconds"), "kg": float(kg)}) + "\n")
    Path(name).replace(target)
    return target.stem


def read(root: Path) -> list[dict]:
    """The weigh-ins of the device folder, oldest first, from the start date on.

    Each has an id (the file stem), a time and a weight in kg. A damaged file is
    ignored, never an error: one bad file must not hide the others.
    """
    first = data.start_date(root)
    found = []
    folder = _folder(root)
    if not folder.is_dir():
        return found
    for path in sorted(folder.glob("*.json")):
        if not ID.fullmatch(path.stem):
            continue
        try:
            raw = json.loads(path.read_text("utf-8"))
            when = datetime.fromisoformat(raw["time"])
            kg = float(raw["kg"])
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if not math.isfinite(kg):
            continue
        if first and when.date() < first:
            continue  # before the start date: kept on the computer, not shown
        found.append({"id": path.stem, "time": when.isoformat(timespec="seconds"), "kg": kg})
    return sorted(found, key=lambda w: w["time"])


def remove(root: Path, id: str) -> bool:
    """Remove one weigh-in; False when there is none.

    The id must be a file stem (YYYYMMDDTHHMMSS), never a path.
    """
    if not isinstance(id, str) or not ID.fullmatch(id):
        raise ValueError(t("error.weight_unknown", id=id))
    try:
        (_folder(root) / f"{id}.json").unlink()
    except FileNotFoundError:
        return False
    return True
