"""The window's link to its engine beyond its own calls: what other clients change, a connection lost and made
again, and the runs that carry on after the window.

Notices followed: `notifications/sessions/list_changed` reloads the sidebar in view, each other as its section is shown, and the Activity window's list and gives an open tab the
title its session now has, and an agent's tab reads its session's plan document again (`session_noticed`);
`notifications/tasks/list_changed` reloads these too, the sidebars ordering sessions by their
last run, and what the header says waits and works (`attention.Attention`, WP-435), and is handed to the window's notifications (`window_notices`); an agent's tab in view then looks who else has an
unfinished run in its folder (`runs_moved`, WP-440), and a tab whose own run is queued, how many begin before it
(`queued_run.QueuedRun`, WP-435). A run of the session in view that moves has that session marked as read (`see_session`).
Both are gathered for `NOTICE_MS`, since one change of the window's own brings several. A session deleted
elsewhere leaves its open tab open, showing what it showed, and a run another client starts in a session open here
is not followed into its tab, which is only told of it, for the Undo of a compact it takes away (`run_noticed`): the
tab shows it when opened again. Hosts, models, collections, jobs, settings and a write the store could not make are the directory's (`Directory`).

A lost connection (the daemon ended, or was ended, or only the connection went) is said in a banner over the
window, which stays as it was and readable; a run that was followed ends interrupted. The window attaches again on
a thread, starting a daemon when none is left, `ATTEMPTS` times, waiting longer before each; then offers Retry. A
daemon of another version stops the attempts at once. A daemon that said, before it went, that a later version
took it over (`EngineClient.exiting`) is not attached to again: the banner says Tureen was updated, to be closed
and started again, and nothing more is tried, so this window never starts a daemon of its own version beside the
later one. So it is with another build of this window's own version, which the banner names as such: told of as the
daemon went, by a version that is this window's, or found as the window attaches again (`attach.OtherBuild`), when it is
left as it is. Once attached, what
could not be written while there was no connection (a draft, a closed tab's too, a call of the history) is written,
the sidebars and the header's counts read again, a write the store holds is read (`notices/get`), and each open tab reads its session again
and follows the runs that have not ended (`rejoin`), and the settings file's imports that wait are read and offered
(`import_confirm.SettingsImports.attached`). A connection lost before that is lost again, not attached."""
import logging
import threading
from gettext import gettext as _

from gi.repository import Adw, GLib, Gtk
from .attach_failure import explain
from .engine import attach
from .engine import records as rec
from .engine.connection import ConnectionClosed
from .window_context import OtherVersion

log = logging.getLogger(__name__)

NOTICE_MS = 150
# How many times the window attaches again on its own, and how long it waits before each.
ATTEMPTS = (0.0, 1.0, 2.0, 4.0)


class WindowLink:
    """See the module. Made by the window once its sidebars are; `close` as it closes."""

    def __init__(self, window) -> None:
        self.window, self.context = window, window.context
        self.lost = None
        self.closed = False
        self._reload_source = 0
        self._sessions: set = set()
        self._attaching = False
        # The later version that took the daemon over, or this window's own where another build did, once it said so as
        # it went or was found: nothing is attached again.
        self.updated = None
        # Told whether the attempts under way attached (`attach_once`); whether the last attempts failed.
        self._then: list = []
        self.failed_once = False
        # Set to make the next attempt at once (a Retry asked), and as the window closes.
        self._hurry = threading.Event()
        content = window.toast_overlay.get_child()
        window.toast_overlay.set_child(None)
        self.banner = Adw.Banner(revealed=False)
        self.banner.connect('button-clicked', lambda *args: self._attach())
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.append(self.banner)
        box.append(content)
        window.toast_overlay.set_child(box)
        from .widgets.chatgpt import command_question
        self._disconnect_plan = self.context.directory.connect('command-plan', lambda item: command_question(window, item))
        self._listen()
        if self.context.runs_outlive:
            self.context.on_lost(lambda reason: GLib.idle_add(self._lost, reason))

    # Notices.

    def _listen(self):
        engine = self.context.engine
        try:
            engine.listen_sessions(lambda item: GLib.idle_add(self._noticed, item.get('contextIds') or []))
            engine.listen(lambda item: GLib.idle_add(self._task_noticed, item))
            if self.context.runs_outlive:
                self.context.services.control.submit(lambda: engine.prepare_plan({'action': 'listen'}))
        except Exception:
            log.warning('The window does not follow the sessions', exc_info=True)

    def _task_noticed(self, item):
        self._noticed([])
        self.window.notices.noticed(item)
        if not self.closed and not self.window._shutting_down:
            if item.get('contextId') == self.window.session_in_view():
                self.window.see_session()
            for tab in self.window.tabs():
                if hasattr(tab, 'run_noticed') and getattr(tab.strategy, 'chat_id', None) == item.get('contextId'):
                    tab.run_noticed(item.get('taskId'))
        return False

    def _noticed(self, sessions):
        if self.closed or self.window._shutting_down:
            return False
        self._sessions.update(sessions)
        if not self._reload_source:
            self._reload_source = GLib.timeout_add(NOTICE_MS, self._reload)
        return False

    def _reload(self):
        self._reload_source = 0
        if self.closed or self.window._shutting_down or getattr(self.context.services.control, 'closed', False):
            return False  # nor at the window's teardown, its workers already shut down
        self.window.sidebars_moved()
        recipes = getattr(self.window, 'recipes', None)
        if recipes is not None:
            recipes.reload()
        self.window.projects_view.moved()
        self.window.project_windows.sessions_moved(self._sessions)
        self.window.attention.moved()
        if self.window.activity is not None:
            self.window.activity.reload()
        for tab in self.window.tabs():
            if hasattr(tab, 'runs_moved') and not tab.closing:
                tab.runs_moved()
            queued = getattr(tab, 'queued', None)
            if queued is not None and not tab.closing:
                queued.moved()
        shown = {getattr(tab.strategy, 'chat_id', None) for tab in self.window.tabs()}
        changed, self._sessions = self._sessions & shown, set()
        for tab in self.window.tabs() if changed else ():
            if getattr(tab.strategy, 'chat_id', None) in changed and hasattr(tab, 'session_noticed') and not tab.closing:
                tab.session_noticed()
        self._read_again(changed)
        return False

    def _read_again(self, sessions):
        """Read the title, the project and the plan of it these sessions have now, for their open tabs. What a tab chose since it was asked stands
        (`WorksOn.take`)."""
        engine = self.context.engine
        marks = {tab: tab.works_on.mark() for tab in self.window.tabs() if getattr(tab, 'works_on', None) is not None}

        def read():
            titles = {}
            for session_id in sessions:
                try:
                    session = engine.get_session({'contextId': session_id})
                except Exception:
                    continue
                if session is not None:  # deleted elsewhere: its tab stays as it is
                    titles[session_id] = session
            GLib.idle_add(self._retitle, titles, marks)
        if sessions:
            self.context.services.control.submit(read)

    def _retitle(self, sessions, marks):
        if not self.closed:
            for session_id, session in sessions.items():
                self.window.update_tab_title(session_id, session['title'])
                for tab in self.window.tabs():
                    if getattr(tab.strategy, 'chat_id', None) == session_id:
                        tab.project.follow(session['projectId'])
                        if tab in marks:
                            tab.works_on.take(session, marks[tab])
        return False

    # A lost connection.

    def connection_lost(self, error) -> bool:
        """Whether a write failed for want of a connection: made again once attached, without asking."""
        return self.lost is not None or isinstance(error, ConnectionClosed)

    def _lost(self, reason):
        if self.closed:
            return False
        self.lost = reason or 'lost'
        log.warning('The connection to the engine was lost: %s', self.lost)
        for tab in self.window.tabs():
            if hasattr(tab, 'lost_connection'):
                tab.lost_connection()  # what can no longer be pressed is drawn so until the tab rejoins
        exiting = getattr(self.context.engine, 'exiting', None)
        if exiting and exiting.get('reason') == attach.UPDATE:
            self._updated(str(exiting.get('version')))
            return False
        self._attach()
        return False

    def _updated(self, version):
        """A later version, or another build of this window's own `version`, took the daemon over: said, and nothing
        attached again; a quit with what could not be
        written offers to quit anyway, as after attempts that failed."""
        self.updated = version
        self.failed_once = True
        own = version == getattr(self.window.get_application(), 'version', None)
        self.banner.set_title((_('Another build of Tureen {0} was installed while this window was open. Close Tureen '
                                 'and start it again.') if own
                               else _('Tureen was updated to version {0} while this window was open. Close Tureen and '
                                      'start it again.')).format(version))
        self.banner.set_button_label(None)
        self.banner.set_revealed(True)
        self._told(False)

    @property
    def retrying(self) -> bool:
        """Whether the window is attaching again for a Retry it was asked (`attach_once`)."""
        return bool(self._then)

    def attach_once(self, then):
        """Retry asked while there is no connection: attach again, once and at once (the attempts under way, if
        any), then `then(attached)` on the main loop."""
        if self.updated is not None:
            then(False)
            return
        self._then.append(then)
        if self._attaching:
            self._hurry.set()
        else:
            self._attach(attempts=(0.0,))

    def _attach(self, attempts=None):
        if self._attaching or self.closed or self.updated is not None:
            return
        self._attaching = True
        self.banner.set_title(_('The connection to Tureen’s background service was lost. Reconnecting…'))
        self.banner.set_button_label(None)
        self.banner.set_revealed(True)
        threading.Thread(target=self._attempt, args=(attempts or ATTEMPTS,), name='TureenReattach',
                         daemon=True).start()

    def _attempt(self, attempts):
        error = None
        for delay in attempts:
            self._hurry.wait(delay)
            self._hurry.clear()
            if self.closed:
                return
            try:
                self.context.reattach()
            except OtherVersion as exc:
                error = exc  # not taken over: trying again does not help
                break
            except Exception as exc:
                error = exc
                log.warning('Attaching again failed', exc_info=True)
                continue
            GLib.idle_add(self._attached)
            return
        GLib.idle_add(self._failed, error)

    def _told(self, attached):
        then, self._then = self._then, []
        for callback in then:
            callback(attached)

    def _failed(self, error):
        self._attaching = False
        if self.closed:
            return False
        if isinstance(error, attach.OtherBuild):
            self._updated(error.version)
            return False
        self.failed_once = True
        self.banner.set_title(_('Could not reconnect to Tureen’s background service: {0}').format(
            explain(error, getattr(self.window.get_application(), 'data', None) or attach.data_folder())[1]
            if error is not None else ''))
        self.banner.set_button_label(_('Retry'))
        self._told(False)
        return False

    def _attached(self):
        self._attaching = False
        if self.closed:
            return False
        if self.context.stopped:
            # Lost again before it could be used: as lost, not attached.
            self._attaching_lost()
            return False
        self.lost = None
        self.failed_once = False
        self.banner.set_revealed(False)
        self._listen()
        window = self.window
        window.load_history_sidebar()
        window.attention.moved()
        window.see_session()
        # What could not be written meanwhile is written now: the drafts, then the history's calls.
        for draft in list(window._failed_drafts):
            draft.retry()
        for tab in window.tabs():
            tab.draft.flush()
        calls, window._failed_calls = window._failed_calls, []
        for call, then, _error in calls:
            window._in_worker(call, then)
        # A write the store holds, which no notice told this connection; then each tab's runs, followed again.
        window._storage_noticed()
        if not window._shutting_down:
            for tab in window.tabs():
                if hasattr(tab, 'rejoin') and not tab.closing:
                    tab.rejoin()
            # What was renamed or moved meanwhile, which no notice told this connection.
            self._read_again({tab.strategy.chat_id for tab in window.tabs() if tab.strategy.chat_id is not None})
            if window.activity is not None:
                window.activity.rejoin()
            imports = getattr(window, 'imports', None)
            if imports is not None:
                imports.attached()  # an import a command made meanwhile, which no notice told this connection
        self._told(True)
        return False

    def _attaching_lost(self):
        self.lost = self.context.lost or 'lost'
        log.warning('The connection made again was lost at once: %s', self.lost)
        self._attach()

    # Closing.

    def stop_runs(self, task_ids):
        """Stop the runs working, as the user asked on quitting; a run that has come to wait since stays."""
        engine = self.context.engine

        def stop(task_id):
            try:
                if engine.get_task({'id': task_id, 'historyLength': 0})['status']['state'] in (
                        rec.SUBMITTED, rec.WORKING):
                    engine.cancel_task({'id': task_id})
            except Exception:
                pass  # it ended first
        for task_id in task_ids:
            self.context.services.control.submit(stop, task_id)

    def close(self):
        self._disconnect_plan()
        self.closed = True
        self._hurry.set()
        if self._reload_source:
            GLib.source_remove(self._reload_source)
            self._reload_source = 0


def ask_about_runs(window, then, working=True, waiting=False, ending=0):
    """Quitting while runs work or wait for an answer: they carry on (`then(False)`), or those working are stopped
    first (`then(True)`). Runs that wait stay stored as they wait (PM7), which the question says. `working` may be how
    many work, and `ending` how many of them use a ChatGPT plan they may not use without the window (`plans/ending`)."""
    if working:
        body = _('Runs that are working carry on after Tureen closes, and what they finish is '
                 'kept for when you open it again. Stop them instead to keep only what they '
                 'have done so far.')
        if ending:
            body = _('Runs that may use a ChatGPT plan only while the window is open end when Tureen closes. What they '
                     'have done so far is kept.')
            if working > ending:
                body += '\n\n' + _('Other runs that are working carry on, and what they finish is kept for when you '
                                   'open Tureen again. Stop them instead to keep only what they have done so far.')
        dialog = Adw.AlertDialog(heading=_('Quit While Runs Are Working?'), body=body)
    else:
        dialog = Adw.AlertDialog(heading=_('Quit While Runs Wait for an Answer?'), body='')
    if waiting:
        said = dialog.get_body()
        dialog.set_body((said + '\n\n' if said else '') + _('Runs waiting for an answer keep waiting: answer them '
                                                            'when you open Tureen again.'))
    dialog.add_response('cancel', _('Cancel'))
    if working:
        dialog.add_response('stop', _('Stop and Quit'))
        dialog.set_response_appearance('stop', Adw.ResponseAppearance.DESTRUCTIVE)
    dialog.add_response('quit', _('Quit'))
    dialog.set_default_response('quit')
    dialog.set_close_response('cancel')

    def response(dialog, choice):
        if choice in ('stop', 'quit'):
            then(choice == 'stop')
    dialog.connect('response', response)
    dialog.present(window)
    return dialog
