"""Build the nanuk-sync .deb package, with the standard library and dpkg-deb.

    python3 tools/build_deb.py [--output DIR] [--version VERSION]

The package puts the program in /usr/share/nanuk-sync, the `nanuk` command in
/usr/bin, a desktop entry that opens the app in its own window, the metainfo,
the icon and the udev rule. The build is reproducible: SOURCE_DATE_EPOCH fixes
the date of every file, and the date of the last commit is used when the
variable is not set. The templates of the package live in packaging/.
"""

from __future__ import annotations

import ast
import gzip
import hashlib
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
from argparse import ArgumentParser
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

PACKAGE = "nanuk-sync"
APP_ID = "io.github.tipiweb.NanukSync"

# The command installed as /usr/bin/nanuk. -I keeps the environment out of
# sys.path, so the package directory is added here, by hand.
LAUNCHER = '''#!/usr/bin/python3 -I
"""Nanuk Sync, installed by the nanuk-sync Debian package."""

import sys

sys.path.insert(0, "/usr/share/nanuk-sync")

from nanuk_sync.cli import main

sys.exit(main())
'''

# Files that must be executable; everything else is 0644, directories 0755.
SCRIPTS = ("usr/bin/nanuk", "DEBIAN/postinst", "DEBIAN/prerm", "DEBIAN/postrm")

UPSTREAM_RE = re.compile(r"[A-Za-z0-9.+:~-]+")
REVISION_RE = re.compile(r"[A-Za-z0-9+.~]+")
TOKEN_RE = re.compile(r"@[A-Z][A-Z0-9_]*@")


class BuildError(Exception):
    """What stops the build, said in one line to the person who runs it."""


def read_version(root: Path) -> str:
    """Read __version__ from src/nanuk_sync/__init__.py, without importing it."""
    source = root / "src" / "nanuk_sync" / "__init__.py"
    for node in ast.parse(source.read_text("utf-8")).body:
        if not isinstance(node, ast.Assign):
            continue
        for target in node.targets:
            if getattr(target, "id", None) == "__version__":
                value = ast.literal_eval(node.value)
                if isinstance(value, str):
                    return value
    raise BuildError(f"no __version__ found in {source}")


def check_version(version: str) -> None:
    """Raise BuildError unless the version follows Debian's rules (policy 5.6.12).

    The Debian revision is what follows the last hyphen, as dpkg reads it, so
    an upstream version never holds a hyphen without a revision.
    """
    rest = version
    epoch, separator, tail = version.partition(":")
    if separator:
        if not epoch.isdigit():
            raise BuildError(f"invalid Debian version {version!r}: the epoch must be a number")
        rest = tail
    upstream, dash, revision = rest.rpartition("-")
    if not dash:
        upstream, revision = rest, ""
    if not upstream or not upstream[0].isdigit():
        raise BuildError(f"invalid Debian version {version!r}: the upstream version must start with a digit")
    if not UPSTREAM_RE.fullmatch(upstream):
        raise BuildError(f"invalid Debian version {version!r}: unexpected character in the upstream version")
    if dash and not REVISION_RE.fullmatch(revision):
        raise BuildError(f"invalid Debian version {version!r}: unexpected character in the Debian revision")


def source_date_epoch(root: Path) -> int:
    """The build date: SOURCE_DATE_EPOCH, or the date of the last commit."""
    given = os.environ.get("SOURCE_DATE_EPOCH")
    if given is not None:
        if not given.isdigit():
            raise BuildError(f"SOURCE_DATE_EPOCH must be a number of seconds, not {given!r}")
        return int(given)
    try:
        done = subprocess.run(
            ["git", "log", "-1", "--format=%ct"], cwd=root, check=True, capture_output=True, text=True
        )
    except (OSError, subprocess.CalledProcessError) as e:
        raise BuildError(
            f"no SOURCE_DATE_EPOCH set and the date of the last commit cannot be read ({e}); "
            "set SOURCE_DATE_EPOCH to the build date, in seconds since 1970"
        ) from e
    text = done.stdout.strip()
    if not text.isdigit():
        raise BuildError(f"git log gave an unexpected date: {text!r}")
    return int(text)


def release_date(epoch: int) -> str:
    """The date of the release in the metainfo, taken from the build date."""
    return datetime.fromtimestamp(epoch, UTC).date().isoformat()


def render(root: Path, name: str, **tokens: str) -> str:
    """Read a template of packaging/ and replace its @TOKENS@."""
    text = (root / "packaging" / name).read_text("utf-8")
    for key, value in tokens.items():
        text = text.replace(f"@{key.upper()}@", value)
    left = TOKEN_RE.search(text)
    if left:
        raise BuildError(f"packaging/{name}: the token {left.group()} was not replaced")
    return text


def write(path: Path, content: str | bytes) -> None:
    """Write one file of the tree; the modes are fixed in a later pass."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content.encode("utf-8") if isinstance(content, str) else content)


def copy_package(root: Path, target: Path) -> None:
    """Copy src/nanuk_sync into the tree, without __pycache__, *.pyc or tests."""
    source = root / "src" / "nanuk_sync"
    if not source.is_dir():
        raise BuildError(f"{source} does not exist: run the build from a clone of the project")
    for path in sorted(source.rglob("*")):
        relative = path.relative_to(source)
        if any(part in ("__pycache__", "tests") for part in relative.parts):
            continue
        if path.is_file() and path.suffix in (".pyc", ".pyo"):
            continue
        destination = target / relative
        if path.is_dir():
            destination.mkdir(parents=True, exist_ok=True)
        else:
            write(destination, path.read_bytes())


def copyright_text(root: Path) -> str:
    """The DEP-5 copyright file, with the MIT text of LICENSE indented."""
    license_text = (root / "LICENSE").read_text("utf-8")
    indented = "\n".join(" ." if not line else f" {line}" for line in license_text.splitlines())
    return render(root, "copyright", LICENSE=indented)


def gzipped(content: bytes, epoch: int) -> bytes:
    """Gzip with no name and a fixed date in the header, so the bytes are stable."""
    buffer = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=buffer, mtime=epoch) as f:
        f.write(content)
    return buffer.getvalue()


def payload_files(tree: Path) -> list[Path]:
    """The installed files, which are everything but DEBIAN/."""
    return [p for p in sorted(tree.rglob("*")) if p.is_file() and p.relative_to(tree).parts[0] != "DEBIAN"]


def installed_size(tree: Path) -> int:
    """The Installed-Size field: the payload in KiB, rounded up."""
    total = sum(p.stat().st_size for p in payload_files(tree))
    return (total + 1023) // 1024


def md5sums(tree: Path) -> str:
    """DEBIAN/md5sums: the checksum of every installed file, sorted by path."""
    lines = []
    for path in payload_files(tree):
        digest = hashlib.md5(path.read_bytes(), usedforsecurity=False).hexdigest()  # a checksum, not a secret
        lines.append(f"{digest}  {path.relative_to(tree).as_posix()}")
    return "\n".join(lines) + "\n"


def assemble(root: Path, tree: Path, version: str, epoch: int) -> None:
    """Fill tree with everything the package installs; modes and dates are fixed."""
    tree.mkdir(parents=True, exist_ok=True)
    copy_package(root, tree / "usr/share/nanuk-sync/nanuk_sync")

    icon = root / "src" / "nanuk_sync" / "static" / "icon.svg"
    if not icon.is_file():
        raise BuildError(f"the icon {icon} is missing: draw it there before building the package")
    write(tree / f"usr/share/icons/hicolor/scalable/apps/{APP_ID}.svg", icon.read_bytes())

    write(tree / "usr/bin/nanuk", LAUNCHER)
    write(tree / f"usr/share/applications/{APP_ID}.desktop", render(root, f"{APP_ID}.desktop"))
    write(
        tree / f"usr/share/metainfo/{APP_ID}.metainfo.xml",
        render(root, f"{APP_ID}.metainfo.xml", VERSION=version, DATE=release_date(epoch)),
    )
    write(tree / "usr/lib/udev/rules.d/70-nanuk-sync.rules", (root / "udev/70-nanuk-sync.rules").read_bytes())
    write(tree / "usr/share/doc/nanuk-sync/copyright", copyright_text(root))
    write(tree / "usr/share/doc/nanuk-sync/changelog.gz", gzipped((root / "CHANGELOG.md").read_bytes(), epoch))

    for name in ("postinst", "prerm", "postrm"):
        write(tree / "DEBIAN" / name, render(root, name))
    write(tree / "DEBIAN/control", render(root, "control", VERSION=version, INSTALLED_SIZE=str(installed_size(tree))))
    write(tree / "DEBIAN/md5sums", md5sums(tree))

    # Fixed modes and dates everywhere, whatever the umask and the clock say.
    for path in [tree, *sorted(tree.rglob("*"))]:
        relative = path.relative_to(tree).as_posix()
        path.chmod(0o755 if path.is_dir() or relative in SCRIPTS else 0o644)
        os.utime(path, (epoch, epoch))


def build(root: Path, output: Path, version: str) -> Path:
    """Build nanuk-sync_<version>_all.deb in output, and return its path."""
    if shutil.which("dpkg-deb") is None:
        raise BuildError("dpkg-deb was not found: install dpkg (apt install dpkg) to build the package")
    check_version(version)
    epoch = source_date_epoch(root)
    output.mkdir(parents=True, exist_ok=True)
    file_version = version.rsplit(":", 1)[-1]  # the epoch is not part of the file name
    target = output / f"{PACKAGE}_{file_version}_all.deb"
    with tempfile.TemporaryDirectory(prefix="nanuk-sync-deb-") as tmp:
        tree = Path(tmp) / "tree"
        assemble(root, tree, version, epoch)
        # dpkg-deb also reads SOURCE_DATE_EPOCH, for its own timestamps.
        done = subprocess.run(
            ["dpkg-deb", "--build", "--root-owner-group", str(tree), str(target)],
            check=False,
            capture_output=True,
            text=True,
            env={**os.environ, "SOURCE_DATE_EPOCH": str(epoch)},
        )
    if done.returncode != 0:
        target.unlink(missing_ok=True)  # a half-written package is not kept
        raise BuildError(f"dpkg-deb failed: {done.stderr.strip() or done.stdout.strip()}")
    return target


def main(argv: list[str] | None = None) -> int:
    parser = ArgumentParser(prog="build_deb.py", description="Build the nanuk-sync .deb package (needs dpkg-deb).")
    parser.add_argument("--output", type=Path, default=Path("."), help="the directory of the .deb (default: .)")
    parser.add_argument("--version", help="the Debian version (default: the __version__ of the package)")
    args = parser.parse_args(argv)
    try:
        version = args.version if args.version is not None else read_version(ROOT)
        target = build(ROOT, args.output, version)
    except BuildError as e:
        print(f"build_deb: {e}", file=sys.stderr)
        return 1
    print(target)
    return 0


if __name__ == "__main__":
    sys.exit(main())
