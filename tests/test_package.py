"""Tests for tools/build_deb.py: the assembled tree, the templates, the
version rules and the build date, on an invented clone of the project.

Everything runs without dpkg-deb except the last test, which is skipped when
dpkg-deb is absent. No real data: the package tree and the icon are invented.
"""

import configparser
import gzip
import hashlib
import io
import os
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import build_deb

APP_ID = "io.github.tipiweb.NanukSync"
EPOCH = 1700000000  # 2023-11-14 22:13:20 UTC, an invented but fixed build date
INVENTED_SVG = '<svg xmlns="http://www.w3.org/2000/svg"><rect width="16" height="16"/></svg>\n'
LANG = "{http://www.w3.org/XML/1998/namespace}lang"


def control_fields(text: str) -> dict[str, str]:
    """The fields of a Debian control file, without the indented description."""
    fields = {}
    for line in text.splitlines():
        if line and not line.startswith(" "):
            key, _, value = line.partition(": ")
            fields[key] = value
    return fields


class TreeTest(unittest.TestCase):
    """An invented clone of the project, with an invented icon."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.root = self.base / "root"
        package = self.root / "src/nanuk_sync"
        package.mkdir(parents=True)
        (package / "__init__.py").write_text(
            '__version__ = "1.2.3"\nraise RuntimeError("this file must never be imported")\n', "utf-8"
        )
        (package / "cli.py").write_text("# invented module\n", "utf-8")
        (package / "locales").mkdir()
        (package / "locales/en.json").write_text("{}\n", "utf-8")
        (package / "static").mkdir()
        (package / "static/app.js").write_text("// invented\n", "utf-8")
        (package / "static/icon.svg").write_text(INVENTED_SVG, "utf-8")
        (package / "__pycache__").mkdir()
        (package / "__pycache__/cli.cpython-311.pyc").write_bytes(b"invented pyc")
        (package / "tests").mkdir()
        (package / "tests/test_invented.py").write_text("# not packaged\n", "utf-8")
        for name in ("packaging", "udev"):
            shutil.copytree(ROOT / name, self.root / name)
        for name in ("LICENSE", "CHANGELOG.md"):
            shutil.copy(ROOT / name, self.root / name)

    def assemble(self, version: str = "1.2.3", epoch: int = EPOCH) -> Path:
        tree = self.base / "tree"
        build_deb.assemble(self.root, tree, version, epoch)
        return tree

    def test_the_package_is_copied_without_pycache_pyc_or_tests(self):
        tree = self.assemble()
        copied = tree / "usr/share/nanuk-sync/nanuk_sync"
        self.assertEqual((copied / "cli.py").read_text("utf-8"), "# invented module\n")
        self.assertTrue((copied / "locales/en.json").is_file())
        self.assertTrue((copied / "static/app.js").is_file())
        self.assertEqual((copied / "static/icon.svg").read_text("utf-8"), INVENTED_SVG)
        self.assertEqual([p for p in tree.rglob("*") if p.name == "__pycache__"], [])
        self.assertEqual(list(tree.rglob("*.pyc")), [])
        self.assertFalse((copied / "tests").exists())

    def test_modes_and_dates_are_fixed_whatever_the_umask(self):
        old = os.umask(0o077)
        try:
            tree = self.assemble()
        finally:
            os.umask(old)
        scripts = {tree / name for name in build_deb.SCRIPTS}
        for path in [tree, *tree.rglob("*")]:
            with self.subTest(path=path):
                expected = 0o755 if path.is_dir() or path in scripts else 0o644
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), expected)
                self.assertEqual(int(path.stat().st_mtime), EPOCH)

    def test_the_launcher(self):
        tree = self.assemble()
        source = (tree / "usr/bin/nanuk").read_text("utf-8")
        self.assertTrue(source.startswith("#!/usr/bin/python3 -I\n"))
        self.assertIn('sys.path.insert(0, "/usr/share/nanuk-sync")', source)
        self.assertIn("from nanuk_sync.cli import main", source)
        compile(source, "nanuk", "exec")  # valid Python, or the test fails here

    def test_the_control_file(self):
        tree = self.assemble()
        text = (tree / "DEBIAN/control").read_text("utf-8")
        fields = control_fields(text)
        self.assertEqual(fields["Package"], "nanuk-sync")
        self.assertEqual(fields["Version"], "1.2.3")
        self.assertEqual(fields["Architecture"], "all")
        self.assertEqual(fields["Section"], "utils")
        self.assertEqual(fields["Priority"], "optional")
        self.assertEqual(fields["Maintainer"], "Tipiweb <1151121+Tipiweb@users.noreply.github.com>")
        self.assertEqual(fields["Homepage"], "https://github.com/Tipiweb/nanuk-sync")
        self.assertEqual(fields["Depends"], "python3 (>= 3.11), python3-gi, gir1.2-gtk-3.0, gir1.2-webkit2-4.1")
        self.assertEqual(fields["Recommends"], "bluez")
        self.assertEqual(fields["Suggests"], "age")
        self.assertEqual(fields["Description"], "Sync, export and configure Polar watches over USB")
        self.assertIn("\n Nanuk Sync copies", text)  # the long description, indented

    def test_the_installed_size_is_the_payload_in_kib(self):
        tree = self.assemble()
        total = 0
        for path in tree.rglob("*"):
            if path.is_file() and path.relative_to(tree).parts[0] != "DEBIAN":
                total += path.stat().st_size
        fields = control_fields((tree / "DEBIAN/control").read_text("utf-8"))
        self.assertEqual(int(fields["Installed-Size"]), (total + 1023) // 1024)
        self.assertGreater(int(fields["Installed-Size"]), 0)

    def test_the_desktop_file(self):
        tree = self.assemble()
        parser = configparser.ConfigParser(interpolation=None)
        parser.optionxform = str  # keep the case of the keys, as the spec does
        with open(tree / f"usr/share/applications/{APP_ID}.desktop", encoding="utf-8") as f:
            parser.read_file(f)
        entry = parser["Desktop Entry"]
        self.assertEqual(entry["Type"], "Application")
        self.assertEqual(entry["Name"], "Nanuk Sync")
        self.assertEqual(entry["Exec"], "/usr/bin/nanuk app")
        self.assertEqual(entry["Icon"], APP_ID)
        self.assertEqual(entry["Terminal"], "false")
        self.assertEqual(entry["Categories"], "Utility;")
        self.assertEqual(entry["StartupWMClass"], APP_ID)
        for key in ("GenericName", "GenericName[fr]", "Comment", "Comment[fr]", "Keywords", "Keywords[fr]"):
            self.assertTrue(entry[key].strip(), key)

    def test_the_metainfo(self):
        tree = self.assemble()
        component = ET.parse(tree / f"usr/share/metainfo/{APP_ID}.metainfo.xml").getroot()
        self.assertEqual(component.tag, "component")
        self.assertEqual(component.get("type"), "desktop-application")
        self.assertEqual(component.findtext("id"), APP_ID)
        self.assertEqual(component.findtext("metadata_license"), "CC0-1.0")
        self.assertEqual(component.findtext("project_license"), "MIT")
        launchable = component.find("launchable")
        self.assertEqual(launchable.get("type"), "desktop-id")
        self.assertEqual(launchable.text, f"{APP_ID}.desktop")
        urls = {url.get("type"): url.text for url in component.findall("url")}
        self.assertEqual(urls["homepage"], "https://github.com/Tipiweb/nanuk-sync")
        self.assertIn("bugtracker", urls)
        self.assertIn("vcs-browser", urls)
        self.assertIsNotNone(component.find("developer/name"))
        self.assertEqual(component.find("content_rating").get("type"), "oars-1.1")
        release = component.find("releases/release")
        self.assertEqual(release.get("version"), "1.2.3")
        self.assertEqual(release.get("date"), "2023-11-14")  # the date of EPOCH, in UTC
        names = {n.get(LANG) or "en": n.text for n in component.findall("name")}
        self.assertEqual(names["en"], "Nanuk Sync")
        self.assertIn("fr", names)
        summaries = {s.get(LANG) or "en": s.text for s in component.findall("summary")}
        self.assertIn("en", summaries)
        self.assertIn("fr", summaries)
        paragraphs = component.findall("description/p")
        english = " ".join(p.text or "" for p in paragraphs if p.get(LANG) is None)
        self.assertIn("independent", english)
        self.assertIn("Polar", english)
        french = " ".join(p.text or "" for p in paragraphs if p.get(LANG) == "fr")
        self.assertIn("indépendant", french)

    def test_the_scripts_pass_sh_n(self):
        if shutil.which("sh") is None:
            self.skipTest("no sh on this system")
        tree = self.assemble()
        for name in ("postinst", "prerm", "postrm"):
            with self.subTest(script=name):
                done = subprocess.run(["sh", "-n", str(tree / "DEBIAN" / name)], check=False, capture_output=True)
                self.assertEqual(done.returncode, 0, done.stderr.decode("utf-8", "replace"))

    def test_the_copyright_and_the_changelog(self):
        tree = self.assemble()
        text = (tree / "usr/share/doc/nanuk-sync/copyright").read_text("utf-8")
        format_line = "Format: https://www.debian.org/doc/packaging-manuals/copyright-format/1.0/"
        self.assertTrue(text.startswith(format_line))
        self.assertIn("License: MIT", text)
        self.assertIn("\n Permission is hereby granted", text)  # the text of LICENSE, indented
        raw = (tree / "usr/share/doc/nanuk-sync/changelog.gz").read_bytes()
        self.assertEqual(gzip.decompress(raw), (ROOT / "CHANGELOG.md").read_bytes())
        self.assertEqual(struct.unpack("<I", raw[4:8])[0], EPOCH)  # the date inside the gzip header

    def test_the_udev_rule_and_the_icon(self):
        tree = self.assemble()
        rule = tree / "usr/lib/udev/rules.d/70-nanuk-sync.rules"
        self.assertEqual(rule.read_bytes(), (ROOT / "udev/70-nanuk-sync.rules").read_bytes())
        icon = tree / f"usr/share/icons/hicolor/scalable/apps/{APP_ID}.svg"
        self.assertEqual(icon.read_text("utf-8"), INVENTED_SVG)

    def test_the_md5sums(self):
        tree = self.assemble()
        listed = {}
        for line in (tree / "DEBIAN/md5sums").read_text("utf-8").splitlines():
            digest, _, name = line.partition("  ")
            listed[name] = digest
        payload = {}
        for path in tree.rglob("*"):
            if path.is_file() and path.relative_to(tree).parts[0] != "DEBIAN":
                payload[path.relative_to(tree).as_posix()] = path
        self.assertEqual(set(listed), set(payload))
        for name, path in payload.items():
            digest = hashlib.md5(path.read_bytes(), usedforsecurity=False).hexdigest()
            self.assertEqual(listed[name], digest, name)

    def test_a_missing_icon_stops_the_build(self):
        (self.root / "src/nanuk_sync/static/icon.svg").unlink()
        with self.assertRaises(build_deb.BuildError) as caught:
            self.assemble()
        self.assertIn("icon.svg", str(caught.exception))

    @unittest.skipUnless(shutil.which("dpkg-deb"), "dpkg-deb is absent")
    def test_the_whole_build_is_reproducible(self):
        with mock.patch.dict(os.environ, {"SOURCE_DATE_EPOCH": str(EPOCH)}):
            first = build_deb.build(self.root, self.base / "first", "1.2.3")
            second = build_deb.build(self.root, self.base / "second", "1.2.3")
        self.assertEqual(first.name, "nanuk-sync_1.2.3_all.deb")
        self.assertEqual(first.read_bytes(), second.read_bytes())
        info = subprocess.run(["dpkg-deb", "--info", str(first)], check=False, capture_output=True, text=True)
        self.assertEqual(info.returncode, 0, info.stderr)
        self.assertIn("1.2.3", info.stdout)
        contents = subprocess.run(["dpkg-deb", "--contents", str(first)], check=False, capture_output=True, text=True)
        self.assertEqual(contents.returncode, 0, contents.stderr)
        self.assertIn("usr/bin/nanuk", contents.stdout)


class VersionTest(unittest.TestCase):
    def test_read_version_without_importing(self):
        with tempfile.TemporaryDirectory() as tmp:
            package = Path(tmp) / "src/nanuk_sync"
            package.mkdir(parents=True)
            (package / "__init__.py").write_text(
                '__version__ = "9.8.7"\nraise RuntimeError("must not be imported")\n', "utf-8"
            )
            self.assertEqual(build_deb.read_version(Path(tmp)), "9.8.7")

    def test_valid_versions(self):
        for version in ("0.1.0", "1.2.3-1", "2:1.0~rc1-3", "1.0+dfsg-2", "1.0-beta-2", "3.11"):
            with self.subTest(version=version):
                build_deb.check_version(version)  # must not raise

    def test_invalid_versions(self):
        for version in ("", "abc", "v1.0", "1.0 ", " 1.0", "1.0-", ":1.0", "x:1.0", "1.0_beta", "1.0\n"):
            with self.subTest(version=version), self.assertRaises(build_deb.BuildError):
                build_deb.check_version(version)

    def test_main_refuses_a_bad_version(self):
        err = io.StringIO()
        with mock.patch.object(build_deb.shutil, "which", return_value="/usr/bin/dpkg-deb"), redirect_stderr(err):
            code = build_deb.main(["--output", "out-invented", "--version", "not-a-version"])
        self.assertEqual(code, 1)
        self.assertIn("invalid Debian version", err.getvalue())


class DateTest(unittest.TestCase):
    def test_source_date_epoch_wins(self):
        with mock.patch.dict(os.environ, {"SOURCE_DATE_EPOCH": "1234567"}):
            self.assertEqual(build_deb.source_date_epoch(Path("/invented")), 1234567)

    def test_a_bad_source_date_epoch_is_refused(self):
        given = mock.patch.dict(os.environ, {"SOURCE_DATE_EPOCH": "tomorrow"})
        with given, self.assertRaises(build_deb.BuildError):
            build_deb.source_date_epoch(Path("."))

    def test_the_date_of_the_last_commit_otherwise(self):
        env = {k: v for k, v in os.environ.items() if k != "SOURCE_DATE_EPOCH"}
        done = subprocess.CompletedProcess([], 0, stdout="1700000000\n", stderr="")
        with (
            mock.patch.dict(os.environ, env, clear=True),
            mock.patch.object(build_deb.subprocess, "run", return_value=done) as git,
        ):
            self.assertEqual(build_deb.source_date_epoch(Path("/invented")), 1700000000)
        self.assertEqual(git.call_args.args[0][:3], ["git", "log", "-1"])

    def test_a_clear_error_when_neither_is_available(self):
        env = {k: v for k, v in os.environ.items() if k != "SOURCE_DATE_EPOCH"}
        with (
            mock.patch.dict(os.environ, env, clear=True),
            mock.patch.object(build_deb.subprocess, "run", side_effect=OSError("no git")),
            self.assertRaises(build_deb.BuildError) as caught,
        ):
            build_deb.source_date_epoch(Path("/invented"))
        self.assertIn("SOURCE_DATE_EPOCH", str(caught.exception))


class MissingDpkgTest(unittest.TestCase):
    def test_a_clear_message_when_dpkg_deb_is_absent(self):
        absent = mock.patch.object(build_deb.shutil, "which", return_value=None)
        with absent, self.assertRaises(build_deb.BuildError) as caught:
            build_deb.build(Path("/invented"), Path("/invented/out"), "1.2.3")
        self.assertIn("dpkg-deb", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
