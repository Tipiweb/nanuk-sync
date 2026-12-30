"""Copy the watch's files to a local directory. Never writes to the watch."""

from __future__ import annotations

import os
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from . import data
from .device import BUSY, StatusError, Watch
from .i18n import t

# Firmware resources (fonts, translations, satellite data): large and not personal data.
SKIP = ("/SYS/",)

HISTORY = re.compile(r"^/U/0/(\d{8})/")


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


def pull(watch: Watch, root: Path, everything: bool = False, progress=lambda path: None) -> Report:
    """Copy new files. Files that are gone from the watch are kept locally.

    A file in a past day's folder is skipped when its size has not changed;
    the last days and files outside day folders are always read again, because
    their content can change without changing size. Day folders before the
    start date are not copied, and nothing is ever deleted.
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

    def visit(directory: str) -> None:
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
                if stamp and (day := HISTORY.match(remote)) and day[1] < stamp:
                    continue
                if everything or remote not in SKIP:
                    visit(remote)
                continue
            local = _local(root, remote)
            day = HISTORY.match(remote)
            if day and day[1] not in recent and local.exists() and local.stat().st_size == entry.size:
                report.unchanged += 1
                continue
            progress(remote)
            try:
                content = watch.read(remote)
            except StatusError as e:
                if e.code in BUSY:
                    raise  # busy: the copy did not happen
                report.refused.append(remote)
                continue
            if local.exists() and local.read_bytes() == content:
                report.unchanged += 1
                continue
            local.parent.mkdir(parents=True, exist_ok=True)
            # A unique partial name: another process may be copying at the same time.
            handle, name = tempfile.mkstemp(prefix=local.name + ".", suffix=".part", dir=local.parent)
            with os.fdopen(handle, "wb") as f:
                f.write(content)
            Path(name).replace(local)
            report.copied.append(remote)

    visit("/")
    return report
