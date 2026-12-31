"""Tests of the "Nanuk is already running" files and of the taken-port answers. Invented data only."""

import errno
import json
import os
import socket
import stat
import tempfile
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest import mock

from nanuk_sync import cli, i18n, running, web
from nanuk_sync.web import App, make_server


class RunningTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = Path(directory.name).resolve()  # a link on macOS
        self.runtime = self.dir / "runtime"
        self.runtime.mkdir()
        self.enterContext(
            mock.patch.dict(os.environ, XDG_RUNTIME_DIR=str(self.runtime), XDG_STATE_HOME=str(self.dir / "state"))
        )
        i18n.use("en")

    def write_file(self, port: int, content: str) -> Path:
        """The file of this port, written by hand with the permissions of a real one."""
        file = running.path(port)
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(content, encoding="utf-8")
        file.chmod(0o600)
        return file

    def start_server(self, root: Path):
        """A real Nanuk server on a free port, with its running file written."""
        app = App(root)
        self.addCleanup(app.stop)
        server = make_server(app, 0)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        port = server.server_port
        address = f"http://127.0.0.1:{port}/?token={app.token}"
        running.write(port, address, root)
        return app, server, port, address

    def free_port(self) -> int:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            return sock.getsockname()[1]

    # -- the folder and the file --------------------------------------------

    def test_the_folder_prefers_xdg_runtime_dir(self):
        self.assertEqual(running.directory(), self.runtime / "nanuk-sync")

    def test_the_folder_falls_back_to_the_state_folder(self):
        env = {k: v for k, v in os.environ.items() if k != "XDG_RUNTIME_DIR"}
        env["XDG_STATE_HOME"] = str(self.dir / "state")
        for runtime in (None, "relative/dir", str(self.dir / "missing")):
            with self.subTest(runtime):
                if runtime is not None:
                    env["XDG_RUNTIME_DIR"] = runtime
                with mock.patch.dict(os.environ, env, clear=True):
                    self.assertEqual(running.directory(), self.dir / "state" / "nanuk-sync")

    def test_write_is_private_from_its_creation(self):
        root = self.dir / "copy"
        file = running.write(8017, "http://127.0.0.1:8017/?token=abc", root)
        self.assertEqual(file, self.runtime / "nanuk-sync" / "8017.json")
        self.assertEqual(stat.S_IMODE(os.stat(file).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(file.parent).st_mode), 0o700)
        self.assertEqual(
            json.loads(file.read_text(encoding="utf-8")),
            {"pid": os.getpid(), "address": "http://127.0.0.1:8017/?token=abc", "root": str(root)},
        )

    # -- find ----------------------------------------------------------------

    def test_find_without_a_file(self):
        self.assertIsNone(running.find(8017))

    def test_find_with_a_damaged_file(self):
        for content in ("not json", "[]", '"text"', '{"pid": "x", "address": 1, "root": null}', '{"pid": 1}'):
            with self.subTest(content):
                self.write_file(8017, content)
                self.assertIsNone(running.find(8017))

    def test_find_with_a_file_readable_by_others(self):
        _, _, port, _ = self.start_server(self.dir / "copy")
        running.path(port).chmod(0o644)
        self.assertIsNone(running.find(port))

    def test_find_with_a_file_of_another_user(self):
        _, _, port, _ = self.start_server(self.dir / "copy")
        with mock.patch.object(running.os, "getuid", return_value=os.getuid() + 1):
            self.assertIsNone(running.find(port))

    def test_find_with_a_link(self):
        root = self.dir / "copy"
        content = json.dumps({"pid": os.getpid(), "address": "http://127.0.0.1:8017/?token=abc", "root": str(root)})
        file = self.write_file(8017, content)
        target = file.parent / "real.json"
        file.rename(target)
        file.symlink_to(target)  # a link is not the file of a running Nanuk
        self.assertIsNone(running.find(8017))

    def test_find_with_an_address_that_is_not_this_port(self):
        root = self.dir / "copy"
        port = self.free_port()
        for address in (
            f"http://127.0.0.1:{port + 1}/?token=abc",
            f"http://127.0.0.1:{port}/",
            f"http://127.0.0.1:{port}/?token=abc&extra=1",
            f"https://127.0.0.1:{port}/?token=abc",
            f"http://127.0.0.1:{port}/?token=with space",
            f"http://localhost:{port}/?token=abc",
        ):
            with self.subTest(address):
                running.write(port, address, root)
                self.assertIsNone(running.find(port))

    def test_find_with_a_live_server(self):
        root = self.dir / "copy"
        _, _, port, address = self.start_server(root)
        found = running.find(port)
        self.assertIsNotNone(found)
        self.assertEqual(found["pid"], os.getpid())
        self.assertEqual(found["address"], address)
        self.assertEqual(found["root"], str(root))

    def test_find_with_a_dead_server(self):
        port = self.free_port()
        running.write(port, f"http://127.0.0.1:{port}/?token=abc", self.dir / "copy")
        self.assertIsNone(running.find(port))

    def test_find_with_an_old_token(self):
        root = self.dir / "copy"
        _, _, port, _ = self.start_server(root)
        running.write(port, f"http://127.0.0.1:{port}/?token=notthetoken", root)
        self.assertIsNone(running.find(port))  # the server refuses the cookie: 403

    def test_find_with_another_port(self):
        _, _, port, _ = self.start_server(self.dir / "copy")
        self.assertIsNone(running.find(port + 1))  # no file for that port

    # -- remove ---------------------------------------------------------------

    def test_remove_ours(self):
        file = running.write(8017, "http://127.0.0.1:8017/?token=abc", self.dir / "copy")
        running.remove(8017)
        self.assertFalse(file.exists())

    def test_remove_keeps_a_file_of_another_process(self):
        content = json.dumps({"pid": os.getpid() + 1, "address": "http://127.0.0.1:8017/?token=abc", "root": "/tmp/x"})
        file = self.write_file(8017, content)
        running.remove(8017)
        self.assertTrue(file.exists())

    def test_remove_keeps_a_damaged_file(self):
        file = self.write_file(8017, "not json")
        running.remove(8017)
        self.assertTrue(file.exists())

    def test_remove_without_a_file(self):
        running.remove(8017)  # no exception

    # -- the taken port of `nanuk web` ----------------------------------------

    def test_a_port_taken_by_a_plain_socket(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            sock.listen(1)
            port = sock.getsockname()[1]
            with self.assertRaises(ValueError) as caught:
                web.serve(self.dir / "copy", port, False)
        message = str(caught.exception)
        self.assertIn("another program", message)
        self.assertIn("--http-port", message)

    def test_the_same_folder_is_already_running(self):
        root = self.dir / "copy"
        _, _, port, address = self.start_server(root)
        out = StringIO()
        with mock.patch.object(web.webbrowser, "open") as opened, redirect_stdout(out):
            web.serve(root, port, True)
        opened.assert_called_once_with(address)
        self.assertIn("already running", out.getvalue())
        self.assertIn(address, out.getvalue())

    def test_nanuk_web_exits_zero_when_it_is_already_running(self):
        root = self.dir / "copy"
        _, _, port, address = self.start_server(root)
        out = StringIO()
        with redirect_stdout(out):
            code = cli.main(["--lang", "en", "--dir", str(root), "web", "--http-port", str(port), "--no-browser"])
        self.assertEqual(code, 0)
        self.assertIn("already running", out.getvalue())
        self.assertIn(address, out.getvalue())

    def test_another_folder_names_that_folder_and_no_token(self):
        root = self.dir / "copy"
        app, _, port, _ = self.start_server(root)
        err = StringIO()
        with redirect_stderr(err):
            code = cli.main(
                ["--lang", "en", "--dir", str(self.dir / "other"), "web", "--http-port", str(port), "--no-browser"]
            )
        self.assertEqual(code, 1)
        message = err.getvalue()
        self.assertIn(str(root), message)
        self.assertIn("--http-port", message)
        self.assertNotIn(app.token, message)  # no token in any error

    def test_only_a_taken_port_is_concerned(self):
        root = self.dir / "copy"
        with (
            mock.patch.object(web, "make_server", side_effect=OSError(errno.EACCES, "denied")),
            mock.patch.object(running, "find") as find,
        ):
            with self.assertRaises(OSError):
                web.serve(root, 8017, False)
            find.assert_not_called()
        with (
            mock.patch.object(web, "make_server", side_effect=OSError(errno.EADDRINUSE, "taken")),
            mock.patch.object(running, "find") as find,
        ):
            with self.assertRaises(OSError):
                web.serve(root, 0, False)  # port 0 never asks
            find.assert_not_called()

    def test_serve_writes_its_file_and_removes_it_at_the_end(self):
        root = self.dir / "copy"
        real_make = web.make_server
        bound = []

        def fake_make(app, port):
            server = real_make(app, 0)
            server.serve_forever = lambda: None  # returns at once
            bound.append(server)
            return server

        seen = []
        real_remove = running.remove

        def spy_remove(port):
            seen.append(running.path(port).exists())
            real_remove(port)

        with (
            mock.patch.object(web, "make_server", fake_make),
            mock.patch.object(running, "remove", spy_remove),
            redirect_stdout(StringIO()),
        ):
            web.serve(root, 8017, False)
        (server,) = bound
        self.assertEqual(seen, [True])  # the file was there while the server ran
        self.assertFalse(running.path(server.server_port).exists())  # removed at the end


if __name__ == "__main__":
    unittest.main()
