"""Copy the watch's files to a local directory. Never writes to the watch."""

from __future__ import annotations

import json
import os
import re
import tempfile
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

from . import data
from .device import BUSY, StatusError, Watch
from .i18n import t

# Firmware resources (fonts, translations, satellite data): large and not personal data.
SKIP = ("/SYS/",)

HISTORY = re.compile(r"^/U/0/(\d{8})/")

# In the device's folder: the days before this one were copied when they were over.
SETTLED_FILE = "settled.json"

# A quick copy trusts the size of the files outside day folders above this one: logs and
# continuous heart rate, a megabyte that would be read again each time. Settings are smaller.
QUICK_LIMIT = 4096  # bytes

# What asking for one file costs, in bytes: many small files take longer than a large one.
FILE_COST = 1024


def last_copy(root: Path) -> datetime | None:
    """The local time, to the second, of the last copy that reached its end."""
    try:
        modified = (root / SETTLED_FILE).stat().st_mtime
    except FileNotFoundError:
        return None
    return datetime.fromtimestamp(modified).replace(microsecond=0)


@dataclass
class Report:
    copied: list[str] = field(default_factory=list)
    unchanged: int = 0
    refused: list[str] = field(default_factory=list)


def _local(root: Path, remote: str) -> Path:
    path = (root / remote.lstrip("/")).resolve()
    if not path.is_relative_to(root.resolve()):
        raise ValueError(t("error.path", path=remote))
    return path


def _replace(path: Path, content: bytes) -> None:
    # A unique partial name: another process may be copying at the same time.
    handle, name = tempfile.mkstemp(prefix=path.name + ".", suffix=".part", dir=path.parent)
    with os.fdopen(handle, "wb") as f:
        f.write(content)
    Path(name).replace(path)


def _settled(root: Path) -> str:
    """The day, as YYYYMMDD, before which the copied days are complete; empty if not known."""
    try:
        day = json.loads((root / SETTLED_FILE).read_text("utf-8"))["before"]
    except (OSError, ValueError, KeyError, TypeError):
        return ""  # then every day is looked at again: slower, never wrong
    return day if isinstance(day, str) and re.fullmatch(r"\d{8}", day) else ""


def pull(
    watch: Watch, root: Path, everything: bool = False, progress=lambda path, share: None, quick: bool = False
) -> Report:
    """Copy new files. Files that are gone from the watch are kept locally.

    A file in a past day's folder is skipped when its size has not changed;
    the last days and files outside day folders are always read again, because
    their content can change without changing size. Day folders before the
    start date are not copied, and nothing is ever deleted.

    A quick copy, for a slow link, does not even list the past days that an
    earlier copy went through to its end when they were already over, and does
    not read a large file outside day folders again when its size is the same.

    The folders are listed first, then the files are read: how much there is to
    do is known. `progress` is called before each request, with the path and the
    share already done, from 0 to 1, or None while the folders are listed.
    """
    root.mkdir(parents=True, exist_ok=True, mode=0o700)  # health data: owner only
    report = Report()
    first = data.start_date(root)
    stamp = first.strftime("%Y%m%d") if first else None
    try:
        users = watch.listdir("/U/0/")
    except StatusError as e:
        if e.code in BUSY:
            raise  # busy: nothing was copied, and the caller must know it
        users = []
    seen = [m[1] for e in users if (m := HISTORY.match("/U/0/" + e.name))]
    # A flat battery can reset the clock to 2015: the last days listed count
    # as recent too, whatever their date.
    recent = {*sorted(seen)[-3:], *seen[-3:]}
    settled = _settled(root) if quick and not everything else ""

    wanted: list[tuple[str, int]] = []  # the files to read, with their size

    def visit(directory: str) -> None:
        progress(directory, None)
        try:
            entries = watch.listdir(directory)
        except StatusError as e:
            if directory == "/" or e.code in BUSY:
                raise  # the root, or a busy watch: the copy did not happen
            report.refused.append(directory)
            return
        for entry in entries:
            remote = directory + entry.name
            if entry.is_dir:
                # A day folder before the start date is neither copied nor deleted.
                day = HISTORY.match(remote)
                if stamp and day and day[1] < stamp:
                    continue
                if day and day[1] < settled and day[1] not in recent and _local(root, remote).is_dir():
                    continue
                if everything or remote not in SKIP:
                    visit(remote)
                continue
            local = _local(root, remote)
            day = HISTORY.match(remote)
            past = day[1] not in recent if day else quick and not everything and entry.size > QUICK_LIMIT
            if past and local.exists() and local.stat().st_size == entry.size:
                report.unchanged += 1
                continue
            wanted.append((remote, entry.size + FILE_COST))

    visit("/")
    total, done = sum(cost for _, cost in wanted), 0
    for remote, cost in wanted:
        progress(remote, done / total)
        done += cost
        try:
            content = watch.read(remote)
        except StatusError as e:
            if e.code in BUSY:
                raise  # busy: the copy did not happen
            report.refused.append(remote)
            continue
        local = _local(root, remote)
        if local.exists() and local.read_bytes() == content:
            report.unchanged += 1
            continue
        local.parent.mkdir(parents=True, exist_ok=True)
        _replace(local, content)
        report.copied.append(remote)
    if seen and not any(HISTORY.match(path) for path in report.refused):
        # Not later than the computer's own date: a watch once set to 2100 has days of that year.
        before = min(sorted(seen)[-3:][0], f"{date.today() - timedelta(days=2):%Y%m%d}")
        _replace(root / SETTLED_FILE, json.dumps({"before": before}).encode() + b"\n")
    return report
