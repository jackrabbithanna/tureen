import sys
from gettext import gettext as _, pgettext
from typing import List, Optional, Any, Callable
import gi

gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')

from gi.repository import Gtk, Gio, GLib, Adw, Pango
from .window import TureenWindow
from .startup import StartupWindow

# The window's actions that open a new tab, offered to the desktop as application actions.
NEW_TAB_ACTIONS = ('new_tab', 'new_chat_tab', 'new_comparison', 'new_model_conversation', 'new_decision', 'new_image')

class TureenApplication(Adw.Application):
    """The main application singleton class."""

    def __init__(self, version="0.21.0") -> None:
        super().__init__(application_id='io.github.jackrabbithanna.Tureen',
                         flags=Gio.ApplicationFlags.DEFAULT_FLAGS,
                         resource_base_path='/io/github/jackrabbithanna/Tureen')
        self.version = version
        self.connect('startup', self._set_text_direction)
        self.create_action('quit', self.request_quit, ['<control>q'])
        self.create_action('about', self.on_about_action)
        self.set_accels_for_action('win.new_chat_tab', ['<control>n'])
        self.set_accels_for_action('win.new_comparison', ['<control><shift>n'])
        self.set_accels_for_action('win.new_decision', ['<control><shift>e'])
        self.set_accels_for_action('win.new_image', ['<control><shift>g'])
        self.set_accels_for_action('win.close_tab', ['<control>w'])
        self.set_accels_for_action('win.next_tab', ['<control>Page_Down'])
        self.set_accels_for_action('win.previous_tab', ['<control>Page_Up'])
        self.set_accels_for_action('win.toggle_sidebar', ['F9'])
        self.set_accels_for_action('win.preferences', ['<control>comma'])
        # Desktop actions, notifications and D-Bus calls open things in the window; they never start runs.
        self._pending: List[tuple] = []
        for name in NEW_TAB_ACTIONS:
            self._window_action(name, None, lambda window, param, name=name: window.lookup_action(name).activate(None))
        self._window_action('open_session', GLib.VariantType.new('s'),
                            lambda window, param: window.open_session(param.get_string()))
        self.connect('window-removed', self._window_removed)

    def _set_text_direction(self, application):
        # Translators: Translate "ltr" as "rtl" for right-to-left languages.
        # Use the app's language even when GTK's language pack is not installed.
        direction = pgettext('text direction', 'ltr')
        Gtk.Widget.set_default_direction(Gtk.TextDirection.RTL if direction == 'rtl' else Gtk.TextDirection.LTR)

    def request_quit(self, *args):
        for window in self.get_windows():
            if isinstance(window, TureenWindow):
                window.request_shutdown()
                return
            if isinstance(window, StartupWindow):
                window.close()
                return
        self.quit()

    def do_activate(self) -> None:
        """Called when the application is activated.

        We raise the application's main window, creating it if
        necessary.
        """
        win = self.props.active_window
        if not win:
            win = StartupWindow(application=self, on_ready=self._runtime_ready, on_failed=lambda: self._pending.clear())
        win.present()

    def main_window(self) -> Optional[TureenWindow]:
        return next((window for window in self.get_windows() if isinstance(window, TureenWindow)), None)

    def _window_action(self, name: str, parameter_type: Optional[GLib.VariantType], forward: Callable) -> None:
        action = Gio.SimpleAction.new(name, parameter_type)
        action.connect('activate', lambda action, param: self._in_window(name, param, forward))
        self.add_action(action)

    def _in_window(self, name, param, forward):
        """Present the main window and act in it; with none yet, start it and act once it is ready."""
        window = self.main_window()
        if window is None:
            self._pending.append((name, param))
            self.activate()
        elif not window._shutting_down:
            window.present()
            forward(window, param)

    def _window_removed(self, application, window):
        # A start-up window closed without opening the main window: what it was opened for is dropped.
        if isinstance(window, StartupWindow) and self.main_window() is None:
            self._pending.clear()

    def _runtime_ready(self, runtime):
        win = TureenWindow(application=self, context=runtime.context, runtime=runtime)
        win.present()
        pending = list(self._pending)
        self._pending.clear()
        # A new window starts with an empty chat, which is the one the first waiting request for a chat asked for.
        if ('new_chat_tab', None) in pending:
            pending.remove(('new_chat_tab', None))
        for name, param in pending:
            self.activate_action(name, param)
        storage = runtime.context.storage
        # The warning about the sessions version 19 removed is shown in place of the notice of any upgrade, until read.
        notice = storage.owed_notice()
        if notice is not None:
            removed_sessions_dialog(notice['backup_path'], storage.settle_notice).present(win)
        elif storage.backup_path:
            dialog = Adw.AlertDialog(heading=_('Database Upgraded'),
                                    body=_('Your data is ready. A backup of the previous database was saved at:\n{0}').format(storage.backup_path))
            dialog.add_response('close', _('Close'))
            dialog.present(win)

    def on_about_action(self, *args: Any) -> None:
        """Callback for the app.about action."""
        about = Adw.AboutDialog(application_name='Tureen',
                                application_icon='io.github.jackrabbithanna.Tureen',
                                developer_name='Jackrabbithanna',
                                version=self.version,
                                developers=['Jackrabbithanna'],
                                copyright='© 2026 Jackrabbithanna')
        # Translators: Replace "translator-credits" with your name/username, and optionally an email or URL.
        about.set_translator_credits(_('translator-credits'))
        about.present(self.props.active_window)

    def create_action(self, name: str, callback: Callable, shortcuts: Optional[List[str]] = None) -> None:
        """Add an application action.

        Args:
            name: the name of the action
            callback: the function to be called when the action is
              activated
            shortcuts: an optional list of accelerators
        """
        action = Gio.SimpleAction.new(name, None)
        action.connect("activate", callback)
        self.add_action(action)
        if shortcuts:
            self.set_accels_for_action(f"app.{name}", shortcuts)

def removed_sessions_dialog(backup_path: Optional[str], read: Callable[[], Any]) -> Adw.AlertDialog:
    """The warning that sessions of earlier versions were not carried over, naming the backup that holds them.
    `read` is called when the user closes it."""
    dialog = Adw.AlertDialog(heading=_('Earlier History Was Not Carried Over'),
                             body=_('This version of Tureen keeps your history in a new way. Chats, comparisons, '
                                    'model conversations, decisions, images and unsent drafts from earlier versions '
                                    'were not carried over. Your hosts, knowledge collections and API keys were kept.'
                                    '\n\nA backup of the previous database, which still holds your earlier history, '
                                    'was saved to the file below. It is kept until you remove it. Older versions of '
                                    'Tureen cannot open the upgraded database.'))
    if backup_path:
        path = Gtk.Label(label=backup_path, selectable=True, wrap=True, wrap_mode=Pango.WrapMode.CHAR, xalign=0)
        path.add_css_class('monospace')
        dialog.set_extra_child(path)
    dialog.add_response('close', _('Close'))
    dialog.connect('response', lambda dialog, response: read())
    return dialog

def main(version: str) -> int:
    """The application's entry point."""
    app = TureenApplication(version)
    return app.run(sys.argv)
