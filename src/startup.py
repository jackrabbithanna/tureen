"""The window shown while the window's engine is reached: attached to the daemon for the data folder, which is
started when none serves it and may first upgrade the database, as it says (`show_progress`); or why it could not
be, with Retry. Closed while it attaches, the application quits at once: the attaching thread does not hold it."""
import os
import threading
from gettext import gettext as _

from gi.repository import Adw, Gtk, GLib
from .engine import attach
from .engine.errors import ExtensionSupportRequiredError, VersionNotSupportedError
from .engine.lock import FolderInUse
from .window_context import OtherVersion

# After this long, with nothing said by the daemon opening, the window says that opening takes a while.
SLOW_SECONDS = 3
# The daemon's exit code when another engine holds the data folder (`daemon.DATA_IN_USE`).
DATA_IN_USE = 5


def explain(error, data):
    """What the window says when it could not reach an engine for the data folder `data`: (title, text)."""
    title = _('Could Not Start Tureen')
    if isinstance(error, attach.NoRuntimeFolder):
        return title, _('There is no folder for the socket of Tureen’s background service: XDG_RUNTIME_DIR is not set.')
    if isinstance(error, attach.WrongDataFolder):
        return title, _('The Tureen background service of this session uses another data folder. Close what uses '
                        'it, then try again.')
    if isinstance(error, OtherVersion):
        if error.newer:
            return title, _('Tureen was updated to version {0} while this window was open. Close Tureen and start '
                            'it again.').format(error.version)
        if error.unordered:
            return title, _('Tureen {0} is running in the background, and which version is the later cannot be '
                            'told. Close every Tureen window, wait until it exits, and try again.').format(error.version)
        # An earlier version that did not take the request to make way.
        return title, _('Tureen {0} is still running in the background. Wait until its work ends: about half a '
                        'minute after that, it exits and Tureen can open.').format(error.version)
    if isinstance(error, attach.TakeOverFailed):
        return title, _('Tureen {0} is still running in the background and did not exit to make way for this '
                        'version within {1} seconds. Try again in a moment; if it still runs, log out and back in '
                        'to end it.').format(error.version, round(error.seconds))
    if isinstance(error, (VersionNotSupportedError, ExtensionSupportRequiredError)):
        return title, _('Another version of Tureen is running in the background. Try again once it has finished '
                        'its work and exited.')
    if isinstance(error, TimeoutError):
        return title, _('Tureen’s background service did not answer in time. Try again.')
    if isinstance(error, attach.DaemonFailed):
        if error.code == DATA_IN_USE:
            return title, str(FolderInUse(data))
        failure = attach.read_failure(data)
        if failure is not None:
            text = failure['message']
            if failure['backupPath']:
                text += '\n\n' + _('Database backup: {0}').format(failure['backupPath'])
            return _('Could Not Open the Database'), text
        return title, _('Tureen’s background service stopped as it started. Its log is {0}.').format(
            os.path.join(data, 'daemon.log'))
    return title, str(error)


class StartupWindow(Adw.ApplicationWindow):
    """`open_context()` makes the window's context on a thread of its own, for `on_ready(context)` on the main loop;
    `data` is the data folder it opens, named in what the window says when it cannot."""

    def __init__(self, application, open_context, on_ready, on_failed=None, data=None):
        super().__init__(application=application, title=_('Tureen'), default_width=480, default_height=360)
        self.open_context, self.on_ready, self.on_failed = open_context, on_ready, on_failed
        self.data = data or attach.data_folder()
        self.busy = False
        self.closing = False
        # The attempt under way (each Retry is another), its timer, and whether its daemon has said anything.
        self._attempt = 0
        self._slow_source = 0
        self._said = False
        self.toolbar = Adw.ToolbarView()
        self.toolbar.add_top_bar(Adw.HeaderBar())
        self.page = Adw.StatusPage(title=_('Opening Tureen'))
        self.controls = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                                halign=Gtk.Align.CENTER)
        self.spinner = Adw.Spinner(width_request=32, height_request=32)
        self.retry = Gtk.Button(label=_('Retry'))
        self.retry.add_css_class('suggested-action')
        self.retry.connect('clicked', lambda *args: self.start())
        self.close_button = Gtk.Button(label=_('Close'))
        self.close_button.connect('clicked', lambda *args: self.close())
        for widget in (self.spinner, self.retry, self.close_button):
            self.controls.append(widget)
        self.page.set_child(self.controls)
        self.toolbar.set_content(self.page)
        self.set_content(self.toolbar)
        self.connect('close-request', self._close_requested)
        self.start()

    def _close_requested(self, *args):
        # Closed while it attaches: the application quits now, and the connection made after all is let go at
        # once (the thread is a daemon's: the process does not wait for it); the daemon, with no client, exits
        # after its grace.
        self.closing = True
        self._stop_slow()
        application = self.get_application()
        if self.busy and application is not None and getattr(application, 'main_window', lambda: None)() is None:
            GLib.idle_add(lambda: application.quit() and False)
        return False

    def _stop_slow(self):
        if self._slow_source:
            GLib.source_remove(self._slow_source)
            self._slow_source = 0

    def start(self):
        if self.busy or self.closing:
            return
        self.busy = True
        self._attempt += 1
        self._said = False
        self.retry.set_visible(False)
        self.spinner.set_visible(True)
        self.page.set_title(_('Opening Tureen'))
        self.page.set_description(_('Checking the database…'))
        self._stop_slow()
        self._slow_source = GLib.timeout_add_seconds(SLOW_SECONDS, self._slow)

        def open_context():
            context, error = None, None
            try:
                context = self.open_context()
                context.directory.ensure_loaded()  # loaded here, once, and not on the window's loop
            except Exception as exc:
                error = exc
            if self.closing and context is not None:
                context.close()
                return
            GLib.idle_add(self._completed, context, error)

        threading.Thread(target=open_context, name='TureenStartup', daemon=True).start()

    def _slow(self):
        self._slow_source = 0
        if self.busy and not self.closing and not self._said:
            self.page.set_description(_('Still opening the database…'))
        return False

    def show_progress(self, message):
        """What the daemon opening says it does (a backup, an upgrade of the database), from any thread."""
        attempt = self._attempt

        def show():
            if self.busy and not self.closing and attempt == self._attempt:
                self._said = True
                self.page.set_description(message)
            return False
        GLib.idle_add(show)

    def _completed(self, context, error):
        self.busy = False
        self._stop_slow()
        if self.closing:
            if context is not None:
                context.close()
            return False
        if error is None:
            try:
                self.on_ready(context)
                self.destroy()
                return False
            except Exception as exc:
                error = exc
        if context is not None:
            context.close()
        if self.on_failed:
            self.on_failed()
        self.spinner.set_visible(False)
        self.retry.set_visible(True)
        title, text = explain(error, self.data)
        self.page.set_title(title)
        self.page.set_description(text)
        return False
