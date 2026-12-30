"""Encrypt and decrypt backups by running the age program.

No cryptography is implemented here. age keeps its terminal for PINs and
hardware keys; this module never captures its output for an error message.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path

from .i18n import t

HEADER = b"age-encryption.org/v1"
ARMOR = b"-----BEGIN AGE ENCRYPTED FILE-----"  # the text form, made by age -a


class EncryptionError(ValueError):
    pass


def is_encrypted(source: Path) -> bool:
    """Whether the first line identifies an age file."""
    with source.open("rb") as f:
        return f.readline(len(ARMOR) + 3).rstrip(b"\r\n") in (HEADER, ARMOR)


def _private(value: str) -> bool:
    return value.lstrip().upper().startswith("AGE-SECRET-KEY-")


def validate_recipients(recipients: list[str]) -> None:
    for recipient in recipients:
        if recipient.lstrip().startswith("-"):
            raise EncryptionError(t("error.recipient_option"))
        if _private(recipient):
            raise EncryptionError(t("error.private_recipient"))


def validate_identities(identities: list[Path]) -> None:
    for identity in identities:
        if _private(str(identity)):
            raise EncryptionError(t("error.private_recipient"))


def recipient_count(recipients: list[str], recipients_file: Path | None = None) -> int:
    """Count recipients without printing their values."""
    count = len(recipients)
    if recipients_file is not None:
        with recipients_file.open(encoding="utf-8", errors="replace") as f:
            count += sum(bool(line.strip()) and not line.lstrip().startswith("#") for line in f)
    return count


def _run(arguments: list[str]) -> None:
    try:
        # Inherit stdin, stdout and stderr: plugins may need the terminal.
        result = subprocess.run(arguments, check=False)
    except FileNotFoundError:
        raise EncryptionError(t("error.age_missing")) from None
    if result.returncode:
        # Do not include age's output: it can contain sensitive material.
        raise EncryptionError(t("error.age_failed"))


def _publish(partial: Path, target: Path) -> None:
    """Publish without replacing an existing directory entry."""
    try:
        os.link(partial, target)
        return
    except FileExistsError:
        raise EncryptionError(t("error.exists", file=target)) from None
    except OSError:
        pass  # not every file system has links
    created = False
    try:
        descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        created = True
        with os.fdopen(descriptor, "wb") as output:
            with partial.open("rb") as source:
                shutil.copyfileobj(source, output)
            output.flush()
            os.fsync(output.fileno())
        target.chmod(0o600)
    except FileExistsError:
        raise EncryptionError(t("error.exists", file=target)) from None
    except BaseException:
        if created:
            target.unlink(missing_ok=True)
        raise


def encrypt(source: Path, target: Path, recipients: list[str], recipients_file: Path | None = None) -> int:
    """Encrypt source with age, then publish target without overwriting it."""
    validate_recipients(recipients)
    if not recipients and recipients_file is None:
        raise EncryptionError(t("error.recipient_required"))
    if os.path.lexists(target):
        raise EncryptionError(t("error.exists", file=target))
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".nanuk-sync-", dir=target.parent) as directory:
        partial = Path(directory) / "backup.age"
        arguments = ["age"]
        for recipient in recipients:
            arguments += ["-r", recipient]
        if recipients_file is not None:
            arguments += ["-R", str(recipients_file)]
        arguments += ["-o", str(partial), str(source)]
        _run(arguments)
        if not partial.is_file() or partial.stat().st_size == 0:
            raise EncryptionError(t("error.age_output"))
        partial.chmod(0o600)
        with partial.open("rb") as f:
            os.fsync(f.fileno())  # on the disk before it gets its name
        _publish(partial, target)
    if not target.is_file() or target.stat().st_size == 0:
        raise EncryptionError(t("error.age_output"))
    return target.stat().st_size


@contextmanager
def decrypt(source: Path, identities: list[Path]):
    """Yield a decrypted copy in a private directory, always removed."""
    validate_identities(identities)
    if not identities:
        raise EncryptionError(t("error.identity_required"))
    with tempfile.TemporaryDirectory(prefix="nanuk-sync-") as directory:
        output = Path(directory) / "backup.zip"
        arguments = ["age", "-d"]
        for identity in identities:
            arguments += ["-i", str(identity)]
        arguments += ["-o", str(output), str(source)]
        _run(arguments)
        if not output.is_file():
            raise EncryptionError(t("error.age_output"))
        output.chmod(0o600)
        yield output
