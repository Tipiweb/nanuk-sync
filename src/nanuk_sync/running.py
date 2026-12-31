"""Say that Nanuk is already running on a port, and ask it who it is.

After the server is bound, one small JSON file per port holds its pid, its
address (with the token) and its root folder. The file is readable by its owner
only from its creation, and removed at the end, only when it is still ours.
`find` trusts a file only when it belongs to this user, is private, holds the
address of exactly this port, and the server answers on /api/app with the cookie
of that token. A damaged, foreign or old file is None, never an exception.
"""

from __future__ import annotations

import http.client
import json
import os
import re
import stat
import tempfile
from pathlib import Path

from . import settings


def directory() -> Path:
    """The folder of the files: $XDG_RUNTIME_DIR/nanuk-sync, or the state folder."""
    runtime = os.environ.get("XDG_RUNTIME_DIR", "")
    if runtime and os.path.isabs(runtime) and os.path.isdir(runtime):
        return Path(runtime) / "nanuk-sync"
    return settings.backup_dir().parent


def path(port: int) -> Path:
    """The file of one port."""
    return directory() / f"{port}.json"


def write(port: int, address: str, root: Path) -> Path:
    """Write the file of this port, readable by its owner only from its creation."""
    folder = directory()
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(folder, 0o700)  # also when it was already there with other permissions
    target = folder / f"{port}.json"
    content = json.dumps({"pid": os.getpid(), "address": address, "root": str(root.resolve())})
    # A temporary file then a rename: the target appears complete, and mkstemp
    # creates the temporary file with mode 0o600, which the rename keeps.
    fd, temporary = tempfile.mkstemp(prefix=f".{port}-", dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(content)
        os.replace(temporary, target)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass  # the rename succeeded: there is nothing left to remove
        raise
    return target


def remove(port: int) -> None:
    """Remove the file of this port at the end, only when it still names this process."""
    try:
        data = json.loads(path(port).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return  # gone or damaged: nothing provably ours to remove
    if isinstance(data, dict) and data.get("pid") == os.getpid():
        try:
            path(port).unlink()
        except OSError:
            pass


def find(port: int) -> dict | None:
    """The content of the file of this port, when it is ours, well formed and answered.

    The file must be a regular file of this user, readable by its owner only, and
    hold the address of exactly this port with its token. The server must answer
    200 on /api/app with the cookie of that token. Anything else is None.
    """
    try:
        info = _read(port)
        if info is None:
            return None
        token = _token(info["address"], port)
        if token is None:
            return None
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
        try:
            connection.request("GET", "/api/app", headers={"Cookie": f"nanuk-sync-{port}={token}"})
            answer = connection.getresponse()
            if answer.status != 200:
                return None
            answer.read()
        finally:
            connection.close()
        return info
    except (OSError, ValueError, http.client.HTTPException):
        return None  # a dead server, a refused connection, a timeout: not running


def _read(port: int) -> dict | None:
    """The content of the file, when it is a private regular file of this user and well formed."""
    file = path(port)
    try:
        info = os.lstat(file)  # lstat: a link is not the file of a running Nanuk
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
            return None
        data = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    if not isinstance(data.get("pid"), int) or not isinstance(data.get("address"), str):
        return None
    if not isinstance(data.get("root"), str):
        return None
    return data


def _token(address: str, port: int) -> str | None:
    """The token of an address of exactly this port, or None when the address is not that."""
    match = re.fullmatch(rf"http://127\.0\.0\.1:{port}/\?token=([A-Za-z0-9_-]+)", address)
    return match[1] if match else None
