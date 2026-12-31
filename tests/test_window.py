"""Tests of the pure decisions of window.py and of the fallback of `nanuk app`. No gi, no screen."""

import ast
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
from unittest import mock

from nanuk_sync import cli, i18n, web, window


class LinkActionTest(unittest.TestCase):
    ORIGIN = "http://127.0.0.1:8017"

    def test_our_own_address_stays(self):
        for url in (
            "http://127.0.0.1:8017/?token=abc",
            "http://127.0.0.1:8017/",
            "http://127.0.0.1:8017/app.js",
            "HTTP://127.0.0.1:8017/x",
            "about:blank",
            "blob:http://127.0.0.1:8017/31d4c7b0",
        ):
            with self.subTest(url):
                self.assertEqual(window.link_action(url, self.ORIGIN), window.STAY)

    def test_elsewhere_goes_to_the_browser(self):
        for url in (
            "http://example.com/",
            "https://example.com/",
            "https://127.0.0.1:8017/",  # the same host and port, but not our server
            "http://127.0.0.1:8017.evil.test/",
            "http://user@127.0.0.1:8017/",
            "http://127.0.0.1:8018/",
        ):
            with self.subTest(url):
                self.assertEqual(window.link_action(url, self.ORIGIN), window.BROWSER)

    def test_a_new_window_goes_to_the_browser(self):
        for url in ("http://127.0.0.1:8017/x", "https://example.com/"):
            with self.subTest(url):
                self.assertEqual(window.link_action(url, self.ORIGIN, new_window=True), window.BROWSER)

    def test_other_schemes_are_refused(self):
        for url in (
            "file:///etc/passwd",
            "mailto:a@b.c",
            "ftp://example.com/x",
            "chrome://settings",
            "about:srcdoc",
            "blob:http://example.com/31d4c7b0",
            "/app.js",  # relative: no scheme at all
        ):
            with self.subTest(url):
                self.assertEqual(window.link_action(url, self.ORIGIN), window.REFUSE)
                self.assertEqual(window.link_action(url, self.ORIGIN, new_window=True), window.REFUSE)

    def test_the_exceptions_of_a_new_window_stay_unopened(self):
        # about:blank and our own blob: are not refused, but no new window is created either
        own_blob = f"blob:{self.ORIGIN}/31d4c7b0"
        self.assertEqual(window.link_action("about:blank", self.ORIGIN, new_window=True), window.STAY)
        self.assertEqual(window.link_action(own_blob, self.ORIGIN, new_window=True), window.STAY)


class DownloadNameTest(unittest.TestCase):
    def test_a_plain_name_is_kept(self):
        self.assertEqual(window.download_name("nanuk-sync-2026-05-04.zip"), "nanuk-sync-2026-05-04.zip")
        self.assertEqual(window.download_name("20260301-100000.gpx"), "20260301-100000.gpx")

    def test_a_path_is_reduced_to_its_name(self):
        self.assertEqual(window.download_name("../../etc/passwd"), "passwd")
        self.assertEqual(window.download_name("a\\b\\c.tcx"), "c.tcx")
        self.assertEqual(window.download_name("  x.csv  "), "x.csv")

    def test_an_empty_or_dot_name_gets_a_default(self):
        for suggested in ("", "   ", ".", ".."):
            with self.subTest(suggested):
                self.assertEqual(window.download_name(suggested), "download")


class FileUriTest(unittest.TestCase):
    def test_a_path_becomes_a_uri(self):
        self.assertEqual(window.file_uri("/home/jane/Downloads/a b.zip"), "file:///home/jane/Downloads/a%20b.zip")
        self.assertEqual(window.file_uri("/tmp/é.gpx"), "file:///tmp/%C3%A9.gpx")


class PrefersDarkTest(unittest.TestCase):
    def test_only_prefer_dark_is_dark(self):
        self.assertTrue(window.prefers_dark("prefer-dark"))
        for scheme in ("default", "prefer-light", ""):
            with self.subTest(scheme):
                self.assertFalse(window.prefers_dark(scheme))


class WindowSizeTest(unittest.TestCase):
    def test_1100_by_800_smaller_when_the_screen_is(self):
        self.assertEqual(window.window_size(1920, 1080), (1100, 800))
        self.assertEqual(window.window_size(1100, 800), (1100, 800))
        self.assertEqual(window.window_size(1000, 700), (1000, 700))
        self.assertEqual(window.window_size(800, 1000), (800, 800))


class ServerChoiceTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name) / "copy"

    def found(self, root: Path) -> dict:
        return {"pid": 1, "address": "http://127.0.0.1:8017/?token=abc", "root": str(root)}

    def test_the_same_folder_is_reused(self):
        self.assertEqual(window.server_choice(self.found(self.root), self.root, 8017), window.REUSE)

    def test_the_comparison_resolves_the_paths(self):
        other = self.root.parent / "sub" / ".." / self.root.name
        self.assertEqual(window.server_choice(self.found(self.root), other, 8017), window.REUSE)

    def test_anything_else_binds_our_own_server(self):
        self.assertEqual(window.server_choice(self.found(self.root), self.root, 0), window.BIND)  # port 0 never asks
        self.assertEqual(window.server_choice(self.found(self.root), self.root.parent, 8017), window.BIND)
        self.assertEqual(window.server_choice(None, self.root, 8017), window.BIND)


class DataDirTest(unittest.TestCase):
    def test_the_window_data_lives_in_the_state_folder(self):
        with tempfile.TemporaryDirectory() as directory:
            with mock.patch.dict(os.environ, {"XDG_STATE_HOME": directory, "XDG_DATA_HOME": f"{directory}/data"}):
                data = window.data_dir()
            self.assertEqual(data, Path(directory) / "nanuk-sync" / "window")
            self.assertNotIn(Path(f"{directory}/data"), data.parents)  # never with the copied data


class LanguageTagsTest(unittest.TestCase):
    def test_locale_names_become_language_tags(self):
        self.assertEqual(
            window.language_tags(["fr_FR.UTF-8", "fr", "en_US", "en", "C"]), ["fr-FR", "fr", "en-US", "en"]
        )
        self.assertEqual(window.language_tags(["de_DE@euro", "C", "POSIX"]), ["de-DE"])
        self.assertEqual(window.language_tags([]), [])


class AvailableTest(unittest.TestCase):
    def test_without_gi_there_is_no_window(self):
        with mock.patch.dict(sys.modules, {"gi": None}):
            self.assertFalse(window.available())

    def test_on_macos_there_is_no_window(self):
        with mock.patch.object(sys, "platform", "darwin"):
            self.assertFalse(window.available())

    def test_gi_is_imported_inside_functions_only(self):
        tree = ast.parse(Path(window.__file__).read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, ast.Import):
                names = [alias.name.split(".")[0] for alias in node.names]
                self.assertNotIn("gi", names, f"line {node.lineno}")
            elif isinstance(node, ast.ImportFrom):
                self.assertNotEqual((node.module or "").split(".")[0], "gi", f"line {node.lineno}")


class AppFallbackTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = Path(directory.name)
        i18n.use("en")

    def test_app_falls_back_to_the_browser_without_gi(self):
        with mock.patch.dict(sys.modules, {"gi": None}), mock.patch.object(web, "serve") as serve:
            err = StringIO()
            with redirect_stderr(err):
                code = cli.main(["--lang", "en", "--dir", str(self.dir), "app"])
        self.assertEqual(code, 0)
        serve.assert_called_once_with(self.dir, 8017, True)
        self.assertEqual(err.getvalue(), i18n.t("cli.app_no_gtk") + "\n")  # one line that says so

    def test_app_passes_the_asked_port_to_the_browser(self):
        with (
            mock.patch.dict(sys.modules, {"gi": None}),
            mock.patch.object(web, "serve") as serve,
            redirect_stderr(StringIO()),
        ):
            code = cli.main(["--lang", "en", "--dir", str(self.dir), "app", "--http-port", "1234"])
        self.assertEqual(code, 0)
        serve.assert_called_once_with(self.dir, 1234, True)

    def test_app_runs_the_window_when_it_is_available(self):
        with (
            mock.patch.object(window, "available", return_value=True),
            mock.patch.object(window, "run", return_value=3) as run,
            mock.patch.object(web, "serve") as serve,
            self.assertRaises(SystemExit) as caught,
        ):
            cli.main(["--lang", "en", "--dir", str(self.dir), "app"])
        self.assertEqual(caught.exception.code, 3)
        run.assert_called_once_with(self.dir, 8017)
        serve.assert_not_called()


if __name__ == "__main__":
    unittest.main()
