import logging
import sys
from gettext import gettext as _, pgettext
from typing import List, Optional, Any, Callable
import gi

gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')

from gi.repository import Gtk, Gio, GLib, Adw, Pango
from .window import TureenWindow
from .startup import StartupWindow
from .window_context import attached
from .notifications import ACTION as OPEN_SESSION
from .cli import names
from .settings_registry import QUICK_ASK_SHORTCUT
from .widgets import project_windows
from . import flatpak, session_links

log = logging.getLogger(__name__)

# The window's actions that open a new tab, offered to the desktop as application actions.
NEW_TAB_ACTIONS = ('new_tab', 'new_chat_tab', 'new_comparison', 'new_model_conversation', 'new_decision', 'new_image',
                   'new_agent')
# The desktop file's actions (its `Actions=`), each the name of the application action it activates over D-Bus, and
# the window's action that opens the tab. GLib takes no underscore in an action's name (`Gio.action_name_is_valid`),
# so these are names of their own beside the older ones above, which shortcuts and menus keep.
DESKTOP_ACTIONS = {'new-chat': 'new_chat_tab', 'new-decision': 'new_decision', 'new-image': 'new_image',
                   'new-agent': 'new_agent'}
# The actions that ask for a new chat, which a window that starts for them already shows.
NEW_CHAT = ('new_chat_tab', 'new-chat')
# Files handed to `open` (no action: nothing on the bus but `Open` reaches it), which attach to a new chat.
OPEN_FILES = 'open-files'
# The quick ask window's action (step 8, WP-209): it opens the window, and sends nothing. It is a desktop action too
# (WP-210), of the same name, beside `DESKTOP_ACTIONS`, and what `tureen quick-ask` activates (`main`).
QUICK_ASK = 'quick-ask'
# How a bind of quick ask's key through the desktop's portal ended (`global_shortcut`), named here so that nothing of
# that module is loaded until the key is wanted (held equal by `test_preferences`).
BOUND, CANCELLED = 'bound', 'cancelled'

class TureenApplication(Adw.Application):
    """The main application singleton class."""

    def __init__(self, version="0.21.0", open_context: Optional[Callable] = None, **attach: Any) -> None:
        super().__init__(application_id='io.github.jackrabbithanna.Tureen',
                         flags=Gio.ApplicationFlags.HANDLES_OPEN,
                         resource_base_path='/io/github/jackrabbithanna/Tureen')
        self.version = version
        # How the window's context is made, off the main loop: a client of the daemon for the data folder, which
        # `attach` finds and starts (its options, `data`, `runtime` and `command`, by default the user's and the
        # launcher's). Tests name folders and a daemon of their own, or hand over an engine in process.
        self.data = attach.get('data')
        self.open_context = open_context or (lambda: attached(self.version, progress=self._progress, **attach))
        self.connect('startup', self._set_text_direction)
        self.create_action('quit', self.request_quit, ['<control>q'])
        self.create_action('about', self.on_about_action)
        self.create_action(QUICK_ASK, self.quick_ask)
        # The quick ask window while it is open; the application is held for it until it has gone.
        self.quick: Any = None
        # The desktop's portal's client for quick ask's key (step 8, WP-211): one for the process's life, made when
        # the setting is on as the first context is made, or when Preferences asks (`global_shortcut`). `None` for
        # the session bus's address; a test gives its own bus's.
        self.shortcut: Any = None
        self.shortcut_address: Optional[str] = None
        self._shortcut_read = False
        self.connect('shutdown', lambda *args: self.shortcut.close() if self.shortcut is not None else None)
        self.set_accels_for_action('win.new_chat_tab', ['<control>n'])
        self.set_accels_for_action('win.new_comparison', ['<control><shift>n'])
        self.set_accels_for_action('win.new_decision', ['<control><shift>e'])
        self.set_accels_for_action('win.new_image', ['<control><shift>g'])
        self.set_accels_for_action('win.new_agent', ['<control><shift>a'])
        self.set_accels_for_action('win.close_tab', ['<control>w'])
        self.set_accels_for_action('win.next_tab', ['<control>Page_Down'])
        self.set_accels_for_action('win.previous_tab', ['<control>Page_Up'])
        self.set_accels_for_action('win.toggle_sidebar', ['F9'])
        self.set_accels_for_action('win.toggle_side_pane', ['<shift>F9'])
        self.set_accels_for_action('win.preferences', ['<control>comma'])
        # Desktop actions, notifications, links and D-Bus calls open things in the window; they never start runs.
        self._pending: List[tuple] = []
        for name, opens in [(name, name) for name in NEW_TAB_ACTIONS] + list(DESKTOP_ACTIONS.items()):
            self._window_action(name, None, lambda window, param, opens=opens: window.lookup_action(opens).activate(None))
        # Named with a hyphen: a notification's action may hold no underscore (WP-109).
        self._window_action(OPEN_SESSION, GLib.VariantType.new('s'),
                            lambda window, param: window.open_session(param.get_string()))
        # The windows of a project's plan and diagram, which are over none: the main window stays where it is.
        for name, given in project_windows.GIVEN.items():
            self._window_action(name, GLib.VariantType.new(given), lambda window, param, name=name: window.project_windows.asked(name, param), raises=False)
        self.connect('window-removed', self._window_removed)

    def _set_text_direction(self, application):
        # Translators: Translate "ltr" as "rtl" for right-to-left languages.
        # Use the app's language even when GTK's language pack is not installed.
        direction = pgettext('text direction', 'ltr')
        Gtk.Widget.set_default_direction(Gtk.TextDirection.RTL if direction == 'rtl' else Gtk.TextDirection.LTR)

    def request_quit(self, *args):
        main = self.main_window()
        if main is not None:
            main.request_shutdown()  # which closes quick ask first
            return
        starting = [window for window in self.get_windows() if isinstance(window, StartupWindow)]
        for window in starting:
            window.close()
        if self.quick is not None:
            self.quick.close()  # which deletes its session, then lets the application go
        elif not starting:
            self.quit()

    def do_activate(self) -> None:
        """Called when the application is activated.

        We raise the application's main window, creating it if
        necessary: on quick ask's context when it has one whose
        connection holds. A lost one stays quick ask's, which attaches
        it again itself; the main window then starts with its own.
        """
        win = self.props.active_window
        if win is None or win is self.quick:
            win = self.main_window() or next((window for window in self.get_windows()
                                              if isinstance(window, StartupWindow)), None)
        if not win:
            quick = self.quick
            if quick is not None and quick.context is not None and quick.context.lost is None and not quick.finished:
                self._context_ready(quick.context)
                return
            win = StartupWindow(application=self, open_context=lambda: self.open_context(), on_ready=self._context_ready,
                                on_failed=lambda: self._pending.clear(), data=self.data)
        win.present()

    def quick_ask(self, *args, token: Optional[str] = None) -> None:
        """Present the quick ask window (`quick_ask.QuickAskWindow`), one at a time, and build no main window: with
        none, the window makes its own context, as any start does. It sends nothing until asked. `token`: the
        desktop's activation token of the key pressed, given to the window so that it takes the focus."""
        if self.quick is not None:
            if token:
                self.quick.set_startup_id(token)
            self.quick.present()
            return
        main = self.main_window()
        if main is not None and main._shutting_down:
            return
        from .quick_ask import QuickAskWindow
        self.hold()
        self.quick = QuickAskWindow(application=self, context=main.context if main is not None else None,
                                    open_context=lambda: self.open_context(), data=self.data,
                                    closed=self._quick_closed)
        if token:
            self.quick.set_startup_id(token)
        self.quick.present()

    def quick_ask_from_command(self, *args) -> int:
        """`tureen quick-ask`, before the application runs: quick ask on the application already running, which this
        process asks over D-Bus and then ends, having built nothing; with none, quick ask here, alone, holding the
        application as long as it is open. Never the main window. The exit status of the command line's part."""
        try:
            self.register(None)
        except GLib.Error as error:
            print(error.message, file=sys.stderr)  # as GApplication says it of any start it cannot register
            return 1
        self.activate_action(QUICK_ASK, None)
        return 0

    def global_shortcut(self) -> Any:
        """The portal's client for quick ask's key (`global_shortcut.GlobalShortcut`), made on first use; None in a
        process that hands its work to the Tureen already running, and for an application of another id (a test's)
        than the one the desktop knows."""
        if not self.get_is_registered() or self.get_is_remote():
            return None
        if self.shortcut is None:
            self.shortcut = self.make_shortcut()
        return self.shortcut

    def make_shortcut(self) -> Any:
        if self.get_application_id() != flatpak.APP_ID:
            return None
        from .global_shortcut import GlobalShortcut
        return GlobalShortcut(self.shortcut_address, self.get_application_id(), activated=self.shortcut_pressed)

    def context_made(self, context) -> None:
        """A context exists (the main window's or quick ask's), once a process: with `quick_ask.shortcut` on, the key
        is bound again, which the desktop answers with no dialog while it remembers it. Read off the main loop."""
        if self._shortcut_read or not self.get_is_registered() or self.get_is_remote():
            return
        self._shortcut_read = True
        engine = context.engine

        def work():
            try:
                on = engine.get_settings({'keys': [QUICK_ASK_SHORTCUT]})['values'][QUICK_ASK_SHORTCUT]['value']
            except Exception:
                log.warning('Whether quick ask has a key could not be read', exc_info=True)
                return
            if on is True:
                GLib.idle_add(self._bind_shortcut, context)
        try:
            context.services.control.submit(work)
        except RuntimeError:
            pass  # the workers were shut down as the application quit

    def _bind_shortcut(self, context) -> bool:
        client = self.global_shortcut()
        if client is not None:
            client.bind(lambda state, words: self._shortcut_bound(context, state, words))
        return False

    def _shortcut_bound(self, context, state: str, words: Optional[str]) -> None:
        """Cancelled (the user said no to the desktop's dialog): the setting is written false and not asked again.
        Refused, failed or unanswered: it stays, and the next start asks again."""
        if state != CANCELLED:
            if state != BOUND:
                log.warning('Quick ask\'s key was not bound (%s): %s', state, words or '')
            return
        main = self.main_window()
        live = main.context if main is not None else self.quick.context if self.quick is not None else None
        engine = (live or context).engine

        def work():
            try:
                engine.set_setting({'key': QUICK_ASK_SHORTCUT, 'value': False})
            except Exception:
                log.warning('Quick ask\'s key could not be turned off', exc_info=True)
        try:
            (live or context).services.control.submit(work)
        except RuntimeError:
            log.warning('Quick ask\'s key could not be turned off: Tureen is closing')

    def shortcut_pressed(self, token: Optional[str]) -> None:
        """The desktop's key for quick ask: quick ask presented, with the key's activation token. Nothing else."""
        self.quick_ask(token=token)

    def _quick_closed(self, window) -> None:
        if self.quick is window:
            self.quick = None
            self.release()

    def _progress(self, message: str) -> None:
        """What the daemon opening says it does, shown by the start-up window; from the attaching thread."""
        def show():
            for window in self.get_windows():
                if isinstance(window, StartupWindow):
                    window.show_progress(message)
            return False
        GLib.idle_add(show)

    def main_window(self) -> Optional[TureenWindow]:
        return next((window for window in self.get_windows() if isinstance(window, TureenWindow)), None)

    def _window_action(self, name: str, parameter_type: Optional[GLib.VariantType], forward: Callable, raises: bool = True) -> None:
        action = Gio.SimpleAction.new(name, parameter_type)
        action.connect('activate', lambda action, param: self._in_window(name, param, forward, raises))
        self.add_action(action)

    def do_open(self, files, n_files, hint) -> None:
        """What the desktop or the launcher hands over: each link (`tureen://session/ID`) opened in turn, and the
        other files together, once, in the window (`TureenWindow.open_files`), which attaches or asks and never sends."""
        others = []
        for file in files:
            if GLib.Uri.peek_scheme(file.get_uri()) == session_links.SCHEME:
                self.open_link(file.get_uri())
            else:
                others.append(file)
        if others:
            self._in_window(OPEN_FILES, others, lambda window, opened: window.open_files(opened))

    def open_link(self, text: str) -> None:
        """Show the session a link names, through `open-session` as a notification's Open does; a link that names
        none presents the window and says so. A link reaches nothing else: it never sends, answers or changes
        anything."""
        session_id = session_links.session_of(text)
        if session_id is None:
            self._in_window('link', _('This link does not name a session'), lambda window, words: window.say(words))
        else:
            self.activate_action(OPEN_SESSION, GLib.Variant('s', session_id))

    def _in_window(self, name, param, forward, raises=True):
        """Present the main window and act in it, or act without presenting it; with none yet, start it and act once it is ready."""
        window = self.main_window()
        if window is None:
            self._pending.append((name, param, forward))
            self.activate()
        elif not window._shutting_down:
            if raises:
                window.present()
            forward(window, param)

    def _window_removed(self, application, window):
        # A start-up window closed without opening the main window: what it was opened for is dropped.
        if isinstance(window, StartupWindow) and self.main_window() is None:
            self._pending.clear()

    def _context_ready(self, context):
        win = TureenWindow(application=self, context=context)
        win.present()
        self.context_made(context)
        pending = list(self._pending)
        self._pending.clear()
        # A new window starts with an empty chat, which is the one the first waiting request for a chat asked for,
        # or the one the first files opened attach to.
        chat = next((entry for entry in pending if entry[0] in NEW_CHAT or entry[0] == OPEN_FILES), None)
        if chat is not None:
            pending.remove(chat)
            if chat[0] == OPEN_FILES:
                win.open_files(chat[1], chat=next(iter(win.tabs()), None))
        for name, param, forward in pending:
            self._in_window(name, param, forward)
        # An earlier daemon taken over as this window opened: the runs it had in progress were interrupted (PM7),
        # each saying so in its own session.
        working = (context.took_over or {}).get('working') or 0
        if working:
            win.toast_overlay.add_toast(Adw.Toast(title=_('Runs interrupted by the update: {0}').format(working)))
        engine = context.engine

        def ask():
            try:
                notices = engine.get_notices()
            except Exception:
                return  # the window says so if the connection went
            GLib.idle_add(lambda: self._show_notices(win, engine, notices) and False)
        context.services.control.submit(ask)

    @staticmethod
    def _show_notices(win, engine, notices):
        """What the database's upgrade owes the user, as the engine gives it (`notices/get`). The warning about the
        sessions version 47 removed is shown in place of the notice of any upgrade, until read; the notice of an
        upgrade until shown. Each is settled once the user has read it, so one the window closed on comes again.
        A write the store holds is said as its notice would have said it."""
        if win._shutting_down:
            return
        if 'storageFailed' in notices:
            win._storage_failed(notices['storageFailed']['message'])
        if 'removedSessions' in notices:
            def read():
                win.context.services.control.submit(lambda: engine.settle_notices())
            removed_sessions_dialog(notices['removedSessions']['backupPath'], read).present(win)
        elif 'upgraded' in notices:
            dialog = Adw.AlertDialog(heading=_('Database Upgraded'),
                                    body=_('Your data is ready. A backup of the previous database was saved at:\n{0}').format(notices['upgraded']['backupPath']))
            dialog.add_response('close', _('Close'))
            dialog.connect('response', lambda *args: win.context.services.control.submit(
                lambda: engine.settle_notices({'notice': 'upgraded'})))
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
    """The application's entry point. `tureen quick-ask` (`cli.names.QUICK_ASK`, alone: the launcher sends nothing
    else here) opens quick ask in place of the window."""
    app = TureenApplication(version)
    if sys.argv[1:] == [names.QUICK_ASK]:
        app.connect('handle-local-options', app.quick_ask_from_command)
        return app.run(sys.argv[:1])
    return app.run(sys.argv)
