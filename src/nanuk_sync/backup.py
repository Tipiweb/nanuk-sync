"""Save everything that was copied in one verified file, and bring it back.

A backup is an ordinary zip file: it can be opened without this program.
manifest.json lists each file with its size and SHA-256.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
import zipfile
import zlib
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PurePosixPath

from . import __version__, data, settings, weight
from .i18n import t

MANIFEST = "manifest.json"
FORMAT = 1
DEVICES, SETTINGS = "devices", "settings"  # top directories of a backup
CHUNK = 1 << 20
MANIFEST_MAX = 64 << 20
ENTRY_MAX = 256 << 20  # bytes; a watch file is far smaller


class BackupError(ValueError):
    pass


@dataclass
class Restored:
    added: int = 0
    unchanged: int = 0
    kept: int = 0  # different here: this computer's file stays


def default_name(now: datetime) -> str:
    return f"nanuk-sync-{now:%Y-%m-%d-%H%M%S}.zip"


def _sources(root: Path) -> dict[str, Path]:
    """The files to save, by their name in the backup."""
    copied = data.devices(root)
    places = [(f"{DEVICES}/{serial}", root / serial) for serial in copied]
    # Weigh-ins are saved too, even for a device whose watch was never copied.
    places += [
        (f"{DEVICES}/{path.name}", path)
        for path in sorted(root.glob("*/"))
        if path.name not in copied and data.valid_serial(path.name) and (path / weight.FOLDER).is_dir()
    ]
    places.append((SETTINGS, settings.backup_dir()))
    found = {}
    for name, directory in places:
        for path in sorted(directory.rglob("*")):
            if path.is_file() and not path.is_symlink() and path.suffix != ".part":
                found[f"{name}/{path.relative_to(directory).as_posix()}"] = path
    return found


def create(root: Path, target: Path) -> int:
    """Write a backup, read it again to check it, and only then give it its name."""
    sources = _sources(root)
    if not any(name.startswith(f"{DEVICES}/") for name in sources):
        raise BackupError(t("error.nothing_copied", directory=root))
    target.parent.mkdir(parents=True, exist_ok=True)
    # mkstemp makes a file that only its owner can read: this is health data.
    handle, name = tempfile.mkstemp(prefix=target.name, suffix=".part", dir=target.parent)
    partial = Path(name)
    try:
        with os.fdopen(handle, "wb") as raw:
            files = {}
            with zipfile.ZipFile(raw, "w", zipfile.ZIP_DEFLATED) as z:
                for name, path in sources.items():
                    content = path.read_bytes()
                    files[name] = {"size": len(content), "sha256": hashlib.sha256(content).hexdigest()}
                    z.writestr(name, content)
                manifest = {
                    "format": FORMAT,
                    "program": f"Nanuk Sync {__version__}",
                    "created": datetime.now().astimezone().isoformat(timespec="seconds"),
                    "files": files,
                }
                z.writestr(MANIFEST, json.dumps(manifest, indent=1))
            raw.flush()
            os.fsync(raw.fileno())
        check(partial)
        # A link, unlike a rename, never replaces an existing file.
        try:
            os.link(partial, target)
        except FileExistsError:
            raise BackupError(t("error.exists", file=target)) from None
        except OSError:  # not every file system has links
            if target.exists():
                raise BackupError(t("error.exists", file=target)) from None
            partial.replace(target)
    finally:
        partial.unlink(missing_ok=True)
    return len(sources)


def _safe(name: str) -> bool:
    """Whether a name stays inside the directories a backup may contain."""
    parts = PurePosixPath(name).parts
    if name != "/".join(parts) or "\\" in name or "\0" in name or ".." in parts:
        return False
    if parts[0] == SETTINGS:
        return len(parts) == 2
    return parts[0] == DEVICES and len(parts) > 2 and data.valid_serial(parts[1])


@contextmanager
def _opened(source: Path):
    """The zip file and its list of files, after checking that they agree."""
    try:
        with zipfile.ZipFile(source) as z:
            info = z.getinfo(MANIFEST)
            if info.file_size > MANIFEST_MAX:
                raise BackupError(t("error.not_a_backup", file=source.name))
            manifest = json.loads(z.read(info))
            if manifest["format"] != FORMAT:
                raise BackupError(t("error.newer_backup", file=source.name))
            files = manifest["files"]
            names = [i.filename for i in z.infolist() if i.filename != MANIFEST]
            if sorted(names) != sorted(files) or not all(map(_safe, names)):
                raise BackupError(t("error.damaged_backup", file=source.name))
            for name, entry in files.items():
                if entry["size"] > ENTRY_MAX:
                    raise BackupError(t("error.too_large"))
                if z.getinfo(name).file_size != entry["size"] or not re.fullmatch("[0-9a-f]{64}", entry["sha256"]):
                    raise BackupError(t("error.damaged_backup", file=name))
            yield z, files
    except (KeyError, TypeError, AttributeError, UnicodeDecodeError, json.JSONDecodeError):
        raise BackupError(t("error.not_a_backup", file=source.name)) from None
    except (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError, RuntimeError):
        raise BackupError(t("error.damaged_backup", file=source.name)) from None


def _read(z: zipfile.ZipFile, name: str, entry: dict) -> bytes:
    with z.open(name) as f:
        content = f.read(entry["size"] + 1)
    if len(content) != entry["size"] or hashlib.sha256(content).hexdigest() != entry["sha256"]:
        raise BackupError(t("error.damaged_backup", file=name))
    return content


def check(source: Path) -> int:
    """Read every file of a backup. Return how many there are."""
    with _opened(source) as (z, files):
        for name, entry in files.items():
            _read(z, name, entry)
        return len(files)


def _free_space(path: Path) -> int:
    """The free bytes of the filesystem that would hold path."""
    while not path.exists():
        path = path.parent
    return shutil.disk_usage(path).free


def restore(source: Path, root: Path) -> Restored:
    """Add the files that are missing here. Existing files are never replaced."""
    check(source)  # all of it, before writing anything
    result = Restored()
    tops = {DEVICES: root, SETTINGS: settings.backup_dir()}
    with _opened(source) as (z, files):
        # Refuse before writing anything when the disk cannot hold what is missing.
        destined: dict[Path, int] = {}
        for name, entry in files.items():
            top, _, rest = name.partition("/")
            if not (tops[top] / rest).exists():
                destined[tops[top]] = destined.get(tops[top], 0) + entry["size"]
        for base, size in destined.items():
            free = _free_space(base)
            if size > free:
                raise BackupError(t("error.no_space", needed=size, free=free))
        for name, entry in files.items():
            top, _, rest = name.partition("/")
            base = tops[top]
            target = base / rest
            if not target.resolve().is_relative_to(base.resolve()):
                raise BackupError(t("error.path", path=name))
            content = _read(z, name, entry)
            if target.exists():
                same = target.is_file() and target.read_bytes() == content
                result.unchanged += same
                result.kept += not same
                continue
            base.mkdir(parents=True, exist_ok=True, mode=0o700)
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            # A unique partial name: another process may be restoring at the same time.
            handle, partial = tempfile.mkstemp(prefix=target.name + ".", suffix=".part", dir=target.parent)
            with os.fdopen(handle, "wb") as f:
                f.write(content)
            Path(partial).replace(target)
            result.added += 1
    return result
