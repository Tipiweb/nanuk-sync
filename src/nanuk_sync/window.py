"""`nanuk app`: the web app in a window of its own, with GTK 3 and WebKit2GTK 4.1 through PyGObject.

`gi` is imported inside functions only, so that everything else works without it.
The decisions (which address stays in the window, which link goes out to the
browser, what a download is named, the size of the window, dark mode, the port)
are pure functions without `gi`, tested in tests/test_window.py. run() itself
needs a screen, so the tests do not run it: try it by hand after a change
(CONTRIBUTING.md says how).
"""

from __future__ import annotations

import errno
import sys
import threading
import traceback
from pathlib import Path
from urllib.parse import quote

from . import running, settings
from .cli import default_dir
from .i18n import t
from .web import App, make_server

APPLICATION_ID = "io.github.tipiweb.NanukSync"
ICON = Path(__file__).parent / "static" / "icon.svg"
WIDTH, HEIGHT = 1100, 800

STAY, BROWSER, REFUSE = "stay", "browser", "refuse"
REUSE, BIND = "reuse", "bind"


def available() -> bool:
    """Whether the window can run here: not on macOS, and with GTK 3 and WebKit2GTK 4.1."""
    if sys.platform == "darwin":
        return False
    try:
        import gi

        gi.require_version("Gdk", "3.0")
        gi.require_version("Gtk", "3.0")
        gi.require_version("WebKit2", "4.1")
        from gi.repository import Gdk, Gtk, WebKit2  # noqa: F401
    except (ImportError, ValueError):
        return False
    return Gdk.Display.get_default() is not None  # None over ssh, for example


def link_action(url: str, origin: str, new_window: bool = False) -> str:
    """What the window does with a link: STAY, BROWSER or REFUSE.

    Only our own server (`origin`, without a trailing slash) stays in the window.
    http and https links to elsewhere go to the default browser, and so does every
    link that asks for a new window. Any other scheme is refused, except about:blank
    and the blob: addresses of our own origin.
    """
    if url == "about:blank":
        return STAY
    if url.startswith("blob:"):
        return STAY if url.startswith(f"blob:{origin}/") else REFUSE
    scheme, separator, rest = url.partition("://")
    if not separator or scheme.lower() not in ("http", "https"):
        return REFUSE
    if not new_window and f"{scheme.lower()}://{rest.split('/', 1)[0]}" == origin:
        return STAY
    return BROWSER


def download_name(suggested: str) -> str:
    """The name a download is saved under: the suggested one, reduced to a plain file name."""
    name = suggested.replace("\\", "/").rsplit("/", 1)[-1].strip()
    return name if name not in ("", ".", "..") else "download"


def file_uri(path: str) -> str:
    """A local path as a file URI, for the destination of a download."""
    return "file://" + quote(path)


def prefers_dark(color_scheme: str) -> bool:
    """Whether the desktop color scheme asks for a dark window."""
    return color_scheme == "prefer-dark"


def window_size(screen_width: int, screen_height: int) -> tuple[int, int]:
    """The size of the window: 1100x800, smaller when the screen is."""
    return min(WIDTH, screen_width), min(HEIGHT, screen_height)


def server_choice(found: dict | None, root: Path, http_port: int) -> str:
    """The asked port: REUSE the Nanuk of the same folder that runs there, or BIND our own server."""
    if http_port and found is not None and Path(found["root"]).resolve() == root.resolve():
        return REUSE
    return BIND


def data_dir() -> Path:
    """The web data of the window (localStorage), in the state folder, never with the copied data."""
    return settings.backup_dir().parent / "window"


def language_tags(names: list[str]) -> list[str]:
    """Locale names such as fr_FR.UTF-8 as language tags such as fr-FR, without the C locale."""
    tags = []
    for name in names:
        tag = name.split(".", 1)[0].split("@", 1)[0].replace("_", "-")
        if tag not in ("", "C", "POSIX", *tags):
            tags.append(tag)
    return tags


def run(root: Path, http_port: int) -> int:
    """Open the web app in its own window, and run until the window is closed."""
    import gi

    gi.require_version("Gtk", "3.0")
    gi.require_version("WebKit2", "4.1")
    from gi.repository import Gio, GLib, Gtk, WebKit2

    # One window for the usual folder. Another folder (--dir) has its own, never the window of the first one.
    usual = root.resolve() == default_dir().resolve()
    flags = Gio.ApplicationFlags.FLAGS_NONE if usual else Gio.ApplicationFlags.NON_UNIQUE

    def downloads_folder() -> str:
        folder = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_DOWNLOAD)
        return folder or str(Path.home())

    class Window(Gtk.Application):
        """One window and one server; the server starts with the primary instance only."""

        def __init__(self):
            super().__init__(application_id=APPLICATION_ID, flags=flags)
            self.app: App | None = None
            self.server = None
            self.address = ""
            self.origin = ""
            self.window = None
            self.view = None
            self.stack = None
            self.error_label = None
            self.gnome = None  # kept here: without a reference, its signal is lost
            self.closing = False
            self.failed = False

        # -- the server ------------------------------------------------------

        def do_startup(self):
            # Emitted on the primary instance only: a second launch starts no second server.
            Gtk.Application.do_startup(self)
            found = running.find(http_port) if http_port else None
            if server_choice(found, root, http_port) == REUSE:
                # The `nanuk web` of a terminal is shown in the window, and never stopped here.
                self.address = found["address"]
                self.origin = self.address.split("/?", 1)[0]
                return
            self.app = App(root)
            try:
                self.server = make_server(self.app, http_port)
            except OSError as e:
                if e.errno != errno.EADDRINUSE:
                    raise
                self.server = make_server(self.app, 0)  # taken by anything else: a free port
            self.origin = f"http://127.0.0.1:{self.server.server_port}"
            self.address = f"{self.origin}/?token={self.app.token}"
            try:
                running.write(self.server.server_port, self.address, root)
            except OSError as e:
                # The window still works; only the note that `nanuk web` reads would be missing.
                print(f"nanuk: {e}", file=sys.stderr)
            threading.Thread(target=self.server.serve_forever, daemon=True).start()

        def do_shutdown(self):
            if self.app is not None:
                self.app.stop()  # already done when the window was closed: instant then
            if self.server is not None:
                self.server.shutdown()
                self.server.server_close()
                running.remove(self.server.server_port)
            Gtk.Application.do_shutdown(self)

        # -- the window ------------------------------------------------------

        def do_activate(self):
            if self.closing:
                return  # the server is stopping: its page would be dead
            if self.window is not None:
                self.window.present()  # a second launch raises the window that is there
                return
            try:
                self._open()
            except Exception:  # noqa: BLE001 - whatever it is, never a program without a window behind the icon
                traceback.print_exc()
                self.failed = True
                self.quit()

        def _open(self) -> None:
            if not self.address:
                raise RuntimeError("the server did not start")
            self.window = Gtk.ApplicationWindow(application=self, title="Nanuk Sync")
            self.window.set_default_size(*window_size(*self._screen_size()))
            theme = Gtk.IconTheme.get_default()
            if theme is not None and theme.has_icon(APPLICATION_ID):
                self.window.set_icon_name(APPLICATION_ID)  # the icon of the desktop file
            elif ICON.exists():
                self.window.set_icon_from_file(str(ICON))  # the svg of the source tree
            self.view = self._make_view()
            self.stack = Gtk.Stack()
            self.stack.add_named(self.view, "view")
            self.stack.add_named(self._make_error_box(), "error")
            self.window.add(self.stack)
            self._add_keys()
            self._follow_dark_mode()
            self.window.connect("delete-event", self._on_delete_event)
            self.window.show_all()
            self.view.load_uri(self.address)

        def _screen_size(self) -> tuple[int, int]:
            display = self.window.get_display()
            monitor = display.get_primary_monitor() or display.get_monitor(0)
            if monitor is None:
                return WIDTH, HEIGHT
            geometry = monitor.get_geometry()
            return geometry.width, geometry.height

        def _make_view(self):
            manager = WebKit2.WebsiteDataManager(
                base_data_directory=str(data_dir()), base_cache_directory=str(data_dir() / "cache")
            )
            context = WebKit2.WebContext.new_with_website_data_manager(manager)
            view = WebKit2.WebView.new_with_context(context)
            view.get_settings().set_enable_developer_extras(False)  # developer tools off
            # navigator.languages, and so the language of the page, follows the system.
            context.set_preferred_languages(language_tags(GLib.get_language_names()))
            view.connect("decide-policy", self._on_decide_policy)
            view.connect("create", self._on_create)
            view.connect("load-failed", self._on_load_failed)
            view.connect("web-process-terminated", self._on_process_ended)
            context.connect("download-started", self._on_download)
            return view

        def _make_error_box(self):
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
            box.set_border_width(24)
            box.set_halign(Gtk.Align.CENTER)
            box.set_valign(Gtk.Align.CENTER)
            self.error_label = Gtk.Label()
            button = Gtk.Button(label=t("web.window.try_again"))
            button.connect("clicked", self._on_try_again)
            box.pack_start(self.error_label, False, False, 0)
            box.pack_start(button, False, False, 0)
            return box

        def _show_error(self, message: str) -> None:
            """A short sentence and a Try again button, not a white window."""
            self.error_label.set_text(message)
            self.stack.set_visible_child_name("error")

        def _on_try_again(self, button) -> None:
            self.stack.set_visible_child_name("view")
            self.view.load_uri(self.address)

        # -- navigation ------------------------------------------------------

        def _on_decide_policy(self, view, decision, decision_type):
            if decision_type != WebKit2.PolicyDecisionType.NAVIGATION_ACTION:
                return False  # responses keep the default handling, downloads included
            uri = decision.get_navigation_action().get_request().get_uri()
            action = link_action(uri, self.origin)
            if action == STAY:
                return False
            if action == BROWSER:
                Gio.AppInfo.launch_default_for_uri(uri, None)
            decision.ignore()
            return True

        def _on_create(self, view, navigation_action):
            """A link that asks for a new window: the browser, or nothing; never a new window."""
            if navigation_action is None:
                return
            uri = navigation_action.get_request().get_uri()
            if link_action(uri, self.origin, new_window=True) == BROWSER:
                Gio.AppInfo.launch_default_for_uri(uri, None)
            return

        def _on_load_failed(self, view, load_event, failing_uri, error):
            # A download and a link sent to the browser also end their load: the page is still there.
            interrupted = error.matches(
                WebKit2.PolicyError.quark(), WebKit2.PolicyError.FRAME_LOAD_INTERRUPTED_BY_POLICY_CHANGE
            )
            cancelled = error.matches(WebKit2.NetworkError.quark(), WebKit2.NetworkError.CANCELLED)
            if link_action(failing_uri, self.origin) == STAY and not interrupted and not cancelled:
                self._show_error(t("web.window.load_failed"))
                return True
            return False

        def _on_process_ended(self, view, *args) -> None:
            self._show_error(t("web.window.process_ended"))

        # -- downloads -------------------------------------------------------

        def _on_download(self, owner, download) -> None:
            download.connect("decide-destination", self._on_decide_destination)
            download.connect("failed", self._on_download_failed)

        def _on_decide_destination(self, download, suggested_name):
            """A native save-as dialog, in the Downloads folder; cancelling cancels the download."""
            dialog = Gtk.FileChooserNative.new(
                t("web.window.save_as"), self.window, Gtk.FileChooserAction.SAVE, None, None
            )
            dialog.set_current_folder(downloads_folder())
            dialog.set_current_name(download_name(suggested_name))
            dialog.set_do_overwrite_confirmation(True)
            if dialog.run() == Gtk.ResponseType.ACCEPT:
                download.set_allow_overwrite(True)  # the dialog has asked
                download.set_destination(file_uri(dialog.get_filename()))
            else:
                download.cancel()
            dialog.destroy()
            return True  # the destination is decided here, not by WebKit

        def _on_download_failed(self, download, error) -> None:
            if error.matches(WebKit2.DownloadError.quark(), WebKit2.DownloadError.CANCELLED_BY_USER):
                return
            dialog = Gtk.MessageDialog(
                self.window,
                Gtk.DialogFlags.MODAL,
                Gtk.MessageType.ERROR,
                Gtk.ButtonsType.CLOSE,
                t("web.window.download_failed", reason=error.message),
            )
            dialog.run()
            dialog.destroy()

        # -- keys, printing, dark mode ---------------------------------------

        def _add_keys(self) -> None:
            def action(name, keys, handler) -> None:
                item = Gio.SimpleAction.new(name, None)
                item.connect("activate", handler)
                self.add_action(item)
                self.set_accels_for_action(f"app.{name}", keys)

            action("close", ["<Ctrl>q", "<Ctrl>w"], lambda *args: self.window.close())
            action("reload", ["<Ctrl>r", "F5"], lambda *args: self.view.reload())
            action("print", ["<Ctrl>p"], lambda *args: self._print())
            action("zoom-in", ["<Ctrl>plus", "<Ctrl>equal", "<Ctrl>KP_Add"], lambda *args: self._zoom(0.1))
            action("zoom-out", ["<Ctrl>minus", "<Ctrl>KP_Subtract"], lambda *args: self._zoom(-0.1))
            action("zoom-reset", ["<Ctrl>0", "<Ctrl>KP_0"], lambda *args: self.view.set_zoom_level(1.0))

        def _zoom(self, step: float) -> None:
            self.view.set_zoom_level(min(3.0, max(0.5, self.view.get_zoom_level() + step)))

        def _print(self) -> None:
            WebKit2.PrintOperation.new(self.view).run_dialog(self.window)

        def _follow_dark_mode(self) -> None:
            # The lookup comes first: asking Gio.Settings for a missing schema aborts the process.
            source = Gio.SettingsSchemaSource.get_default()
            schema = source.lookup("org.gnome.desktop.interface", True) if source is not None else None
            if schema is None:
                return  # no GNOME desktop here: the default theme stays
            self.gnome = Gio.Settings.new_full(schema, None, None)
            self.gnome.connect("changed::color-scheme", self._apply_dark_mode)
            self._apply_dark_mode(self.gnome)

        def _apply_dark_mode(self, gnome, key=None) -> None:
            gtk_settings = Gtk.Settings.get_default()
            if gtk_settings is not None:
                dark = prefers_dark(gnome.get_string("color-scheme"))
                gtk_settings.set_property("gtk-application-prefer-dark-theme", dark)

        # -- closing ----------------------------------------------------------

        def _on_delete_event(self, window, event):
            if self.app is not None and self.app.busy() and not self._confirm_close():
                return True  # keep open
            self.closing = True
            window.hide()  # at once, in front of the person
            # The copies and the server stop outside the GTK thread, so that nothing
            # makes the person wait in front of a window that is already hidden.
            threading.Thread(target=self._stop_server, daemon=True).start()
            return True  # hidden, not destroyed: the app quits when the server is stopped

        def _confirm_close(self) -> bool:
            dialog = Gtk.MessageDialog(
                self.window,
                Gtk.DialogFlags.MODAL,
                Gtk.MessageType.QUESTION,
                Gtk.ButtonsType.NONE,
                t("web.window.busy"),
            )
            dialog.add_button(t("web.window.keep_open"), Gtk.ResponseType.CANCEL)
            dialog.add_button(t("web.window.close_anyway"), Gtk.ResponseType.OK)
            dialog.set_default_response(Gtk.ResponseType.CANCEL)  # Keep open is the default
            response = dialog.run()
            dialog.destroy()
            return response == Gtk.ResponseType.OK

        def _stop_server(self) -> None:
            if self.app is not None:
                self.app.stop()  # a stopped copy goes on at the next sync
            if self.server is not None:
                self.server.shutdown()
            GLib.idle_add(self.quit)

    window = Window()
    return window.run(None) or int(window.failed)
