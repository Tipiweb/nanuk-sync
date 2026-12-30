import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest import mock

from nanuk_sync import backup, cli, encryption, i18n
from nanuk_sync.web import App

HEADER = b"age-encryption.org/v1\n"
RECIPIENT = "age1inventedexample"
OTHER = "age1yubikey1inventedexample"
SECRET = "AGE-SECRET-KEY-1INVENTEDEXAMPLE"
REAL_AGE = shutil.which("age") and shutil.which("age-keygen")

FAKE_AGE = """import json
import os
import sys
from pathlib import Path

arguments = sys.argv[1:]
with open(os.environ["FAKE_AGE_LOG"], "a", encoding="utf-8") as log:
    log.write(json.dumps(arguments) + "\\n")
output = Path(arguments[arguments.index("-o") + 1])
content = Path(arguments[-1]).read_bytes()
if "-d" in arguments:
    header = b"age-encryption.org/v1\\n"
    if not content.startswith(header):
        raise SystemExit(1)
    content = content[len(header):]
else:
    content = b"age-encryption.org/v1\\n" + content
output.write_bytes(content)
"""


def copied_data(root: Path) -> None:
    source = root / "AAA/U/0/example.BPB"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"invented watch data")


class Case(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = Path(directory.name)
        self.root = self.dir / "data"
        copied_data(self.root)
        self.enterContext(mock.patch.dict(os.environ, XDG_STATE_HOME=str(self.dir / "state")))
        i18n.use("en")


class EncryptionTest(Case):
    def setUp(self):
        super().setUp()
        self.bin = self.dir / "bin"
        self.bin.mkdir()
        self.log = self.dir / "age.jsonl"
        self.log.write_text("")
        program = self.bin / "age"
        program.write_text(f"#!{sys.executable}\n{FAKE_AGE}")
        program.chmod(0o755)
        path = str(self.bin) + os.pathsep + os.environ.get("PATH", "")
        self.enterContext(mock.patch.dict(os.environ, PATH=path, FAKE_AGE_LOG=str(self.log)))
        self.target = self.dir / "backup.zip.age"
        self.identity = self.dir / "identity.txt"
        self.identity.write_text("invented identity")

    def invoke(self, *arguments, root=None):
        out, err = StringIO(), StringIO()
        argv = ["--lang", "en", "--dir", str(root or self.root), *map(str, arguments)]
        with redirect_stdout(out), redirect_stderr(err):
            status = cli.main(argv)
        return status, out.getvalue(), err.getvalue()

    def calls(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def create_encrypted(self):
        status, _, err = self.invoke("backup", "--recipient", RECIPIENT, "--recipient", OTHER, self.target)
        self.assertEqual(status, 0, err)
        self.log.write_text("")

    def test_backup_checks_then_encrypts_in_private_temporary_directories(self):
        status, out, err = self.invoke("backup", "--recipient", RECIPIENT, "--recipient", OTHER, self.target)
        self.assertEqual(status, 0, err)
        self.assertEqual(self.target.stat().st_mode & 0o777, 0o600)
        self.assertTrue(self.target.read_bytes().startswith(HEADER))
        self.assertIn("checked before encryption", out)
        self.assertIn("only presence and size", out)
        self.assertIn("nanuk verify", out)
        self.assertNotIn("Warning", err)
        [call] = self.calls()
        self.assertEqual(call[:4], ["-r", RECIPIENT, "-r", OTHER])
        source = Path(call[-1])
        self.assertFalse(source.exists())
        self.assertFalse(source.parent.exists())
        with encryption.decrypt(self.target, [self.identity]) as decoded:
            self.assertEqual(backup.check(decoded), 1)
        self.assertFalse(decoded.exists())

    def test_default_name_and_one_recipient_warning(self):
        name = "nanuk-sync-20260504-123000.zip"
        with mock.patch.object(backup, "default_name", return_value=name):
            previous = Path.cwd()
            try:
                os.chdir(self.dir)
                status, _, err = self.invoke("backup", "--recipient", RECIPIENT)
            finally:
                os.chdir(previous)
        target = self.dir / (name + ".age")
        self.assertEqual(status, 0, err)
        self.assertTrue(target.name.endswith(".zip.age"))
        self.assertTrue(target.is_file())
        self.assertIn("Warning", err)
        self.assertIn("second recipient", err)
        self.assertIn("--recipient", err)

    def test_recipients_file_is_passed_to_age(self):
        recipients = self.dir / "recipients.txt"
        recipients.write_text(f"# invented recipients\n{RECIPIENT}\n\n{OTHER}\n")
        status, _, err = self.invoke("backup", "--recipients-file", recipients, self.target)
        self.assertEqual(status, 0, err)
        [call] = self.calls()
        self.assertEqual(call[:2], ["-R", str(recipients)])
        self.assertNotIn("-r", call)
        self.assertNotIn("Warning", err)

    def test_all_age_recipient_forms_are_passed_through(self):
        recipients = [RECIPIENT, OTHER, "ssh-ed25519 invented-ed25519", "ssh-rsa invented-rsa"]
        arguments = ["backup"]
        for recipient in recipients:
            arguments += ["--recipient", recipient]
        status, _, err = self.invoke(*arguments, self.target)
        self.assertEqual(status, 0, err)
        [call] = self.calls()
        for recipient in recipients:
            self.assertIn(recipient, call)

    def test_private_keys_and_option_like_recipients_are_refused(self):
        status, out, err = self.invoke("backup", f"--recipient={SECRET}", self.target)
        self.assertEqual(status, 1)
        self.assertIn("private age key", err)
        self.assertNotIn(SECRET, out + err)
        self.assertFalse(self.target.exists())
        status, _, err = self.invoke("backup", "--recipient=-r", self.target)
        self.assertEqual(status, 1)
        self.assertIn("starting", err)
        self.target.write_bytes(HEADER + b"invented")
        status, out, err = self.invoke("verify", self.target, f"--identity={SECRET}")
        self.assertEqual(status, 1)
        self.assertNotIn(SECRET, out + err)
        self.assertEqual(self.calls(), [])

    def test_existing_file_is_never_overwritten(self):
        self.target.write_bytes(b"keep this file")
        status, _, err = self.invoke("backup", "--recipient", RECIPIENT, self.target)
        self.assertEqual(status, 1)
        self.assertIn("already exists", err)
        self.assertEqual(self.target.read_bytes(), b"keep this file")
        self.assertEqual(self.calls(), [])

    def test_verify_and_import_decrypt_with_repeated_identities(self):
        self.create_encrypted()
        status, _, err = self.invoke("verify", self.target)
        self.assertEqual(status, 1)
        self.assertIn("--identity", err)
        self.assertEqual(self.calls(), [])
        second = self.dir / "second-identity.txt"
        second.write_text("another invented identity")
        status, out, err = self.invoke("verify", self.target, "--identity", self.identity, "--identity", second)
        self.assertEqual(status, 0, err)
        self.assertIn("intact", out)
        restored = self.dir / "restored"
        status, out, err = self.invoke("import", self.target, "--identity", self.identity, root=restored)
        self.assertEqual(status, 0, err)
        self.assertIn("1 file added", out)
        self.assertEqual((restored / "AAA/U/0/example.BPB").read_bytes(), b"invented watch data")
        calls = self.calls()
        self.assertEqual([call[0] for call in calls], ["-d", "-d"])
        identities = [calls[0][i + 1] for i, value in enumerate(calls[0]) if value == "-i"]
        self.assertEqual(identities, [str(self.identity), str(second)])
        for call in calls:
            decoded = Path(call[call.index("-o") + 1])
            self.assertFalse(decoded.exists())
            self.assertFalse(decoded.parent.exists())

    def test_plain_verify_and_import_need_no_identity(self):
        plain = self.dir / "plain.zip"
        backup.create(self.root, plain)
        status, _, err = self.invoke("verify", plain)
        self.assertEqual(status, 0, err)
        restored = self.dir / "restored"
        status, _, err = self.invoke("import", plain, root=restored)
        self.assertEqual(status, 0, err)
        self.assertTrue((restored / "AAA/U/0/example.BPB").is_file())
        self.assertEqual(self.calls(), [])

    def test_missing_age_names_the_packages(self):
        empty = self.dir / "empty-path"
        empty.mkdir()
        with mock.patch.dict(os.environ, PATH=str(empty)):
            status, _, err = self.invoke("backup", "--recipient", RECIPIENT, self.target)
        self.assertEqual(status, 1)
        self.assertIn("apt install age", err)
        self.assertIn("brew install age", err)
        self.assertFalse(self.target.exists())

    def test_web_points_encrypted_restore_to_the_terminal(self):
        self.target.write_bytes(HEADER + b"invented")
        with self.assertRaises(backup.BackupError) as caught:
            App(self.root).restore(self.target)
        self.assertIn("nanuk import", str(caught.exception))
        self.assertIn("terminal", str(caught.exception))
        self.assertEqual(self.calls(), [])


class RealAgeTest(Case):
    @unittest.skipUnless(REAL_AGE, "age and age-keygen are not installed")
    def test_real_age_round_trip(self):
        identity = self.dir / "identity.txt"
        subprocess.run(
            ["age-keygen", "-o", str(identity)],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        match = re.search(r"^# public key: (age1\S+)$", identity.read_text(), re.MULTILINE)
        self.assertIsNotNone(match)
        plain = self.dir / "plain.zip"
        encrypted = self.dir / "backup.zip.age"
        backup.create(self.root, plain)
        encryption.encrypt(plain, encrypted, [match.group(1)])
        self.assertTrue(encryption.is_encrypted(encrypted))
        self.assertEqual(encrypted.stat().st_mode & 0o777, 0o600)
        with encryption.decrypt(encrypted, [identity]) as decoded:
            self.assertEqual(backup.check(decoded), 1)
        self.assertFalse(decoded.exists())


if __name__ == "__main__":
    unittest.main()
