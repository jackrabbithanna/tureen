"""The application as it ships: its window a client of a daemon in a process of its own, started by its own start.

Each test starts the application on folders of its own (the runtime, data, config, cache and home folders all
temporary), and its start attaches to `daemon_child.py --app`: the application's kinds, with every Ollama host
patched in that process to list one model whose answer waits for a gate (`open` in the data folder). No host is
asked anything, and its keys are kept in memory. Every daemon ends itself (its alarm, and its grace once no window
is attached), and the module ends any left by its exact process id. A connection is lost in two ways: the daemon
ended by its exact process id, or the window's socket shut under it with the daemon left serving (`drop`).

The pieces with no daemon are tested at the end: the records the daemon writes for a client, the daemon's life
while its store holds writes, the notice of a failed write to a marked connection, the launcher, and the question
of a quit while runs wait."""
import json
import logging
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from gi.repository import Adw, Gdk, Gio, Gtk

from src import daemon as daemons
from src import window as windows
from src.chat_run import send_params
from src.engine import attach as attaching
from src.engine.artifacts import read_whole, write_whole
from src.engine import reader as rd
from src.engine import records as rec
from src.engine.calls import _change
from src.engine.client import EngineClient
from src.engine.connection import Connection, ConnectionClosed, hello
from src.engine.own import STORAGE_FAILED, HOSTS_CHANGED
from src.engine.server import Caller
from src import window_link
from src.main import TureenApplication
from src.preferences import RulesList
from src.records import ModelTarget, RequestSettings
from src.window_context import OtherVersion
from test_daemon import cmdline, gone, ours, signal_exactly
from test_ui import pump_until, wait_for_model

ROOT = Path(__file__).resolve().parents[1]
CHILD = ROOT / 'tests' / 'daemon_child.py'
VERSION = '0.0-test'
# A later version, which takes the daemon of `VERSION` over.
LATER = '0.1-test'
WAIT = 30.0
# The folders the application finds by itself, each made temporary for the module.
FOLDERS = ('XDG_RUNTIME_DIR', 'XDG_DATA_HOME', 'XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'HOME')
BASES: list = []
saved: dict = {}


def setUpModule():
    base = tempfile.mkdtemp(prefix='twd')
    BASES.append(base)
    for name in FOLDERS:
        saved[name] = os.environ.get(name)
        folder = os.path.join(base, name.lower())
        os.makedirs(folder, 0o700)
        os.environ[name] = folder


def tearDownModule():
    end = time.monotonic() + WAIT
    while any(ours(base) for base in BASES) and time.monotonic() < end:
        time.sleep(0.1)
    left = [(pid, cmdline(pid)) for base in BASES for pid in ours(base)]
    for pid, _line in left:
        signal_exactly(pid, BASES[0])
    for name, value in saved.items():
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value
    for base in BASES:
        shutil.rmtree(base, True)
    BASES.clear()  # the next module that takes these up (`test_rejoin`) has a base of its own
    if left:
        raise AssertionError(f'Processes were left: {left}')


class DaemonCase(unittest.TestCase):
    """The application started on folders of the test's own, attaching to `daemon_child.py --app`, and what its
    tests do with it; `test_rejoin` takes it up."""

    def setUp(self):
        self.base = tempfile.mkdtemp(dir=BASES[0])
        self.runtime, self.data = os.path.join(self.base, 'r'), os.path.join(self.base, 'd')
        os.makedirs(self.runtime, 0o700)
        self.apps: list = []

    def tearDown(self):
        # A window a failed test left open lets go of its daemon, which then ends after its grace.
        for app in self.apps:
            for window in app.get_windows():
                context = getattr(window, 'context', None)
                if context is not None:
                    window.link.close()
                    context.close()
                window.destroy()

    def command(self, *extra):
        return [sys.executable, str(CHILD), '--app', *extra, '--grace', '0.5']

    def start(self, version=VERSION, extra=()):
        """The application as a user starts it, attaching on its own thread; returns it once a window is up."""
        app = TureenApplication(version, runtime=self.runtime, data=self.data, command=self.command(*extra))
        app.set_application_id('io.github.jackrabbithanna.Tureen.Test' + uuid.uuid4().hex)
        app.set_flags(Gio.ApplicationFlags.NON_UNIQUE)
        app.register(None)
        self.apps.append(app)
        app.activate()
        return app

    def window(self, app):
        pump_until(lambda: app.main_window() is not None, timeout=WAIT)
        window = app.main_window()
        pump_until(lambda: window.context.services.idle, timeout=WAIT)
        return window

    def daemon_pid(self, window):
        pid = self.state(window)['pid']
        self.assertIn(self.base, cmdline(pid))
        return pid

    def state(self, window):
        return window.context.engine.connection.call('test/state', {}, WAIT)

    @staticmethod
    def drop(window):
        """The window's connection shut under it, its daemon left serving."""
        window.context.engine.current.connection._sock.shutdown(socket.SHUT_RDWR)

    def presenting(self):
        """The window's dialogs, recorded instead of shown."""
        presented: list = []
        self.addCleanup(patch.stopall)
        patch('src.window.Adw.AlertDialog.present', lambda dialog, parent: presented.append(dialog)).start()
        return presented

    def quit_now(self, window):
        window.request_shutdown()
        pump_until(lambda: window._allow_close, timeout=WAIT)

    def other_client(self):
        """A second client of the same daemon, as another window or a command would be."""
        connection = Connection.open(attaching.socket_path(self.runtime), hello('other', VERSION, 'window'))
        client = EngineClient(connection)
        self.addCleanup(client.close)
        return client

    def send(self, window, session):
        engine = window.context.engine
        host = window.context.directory.hosts[0]
        task = engine.send(send_params(RequestSettings(ModelTarget(host['id'], None, 'test')), 'Question',
                                       context_id=session))
        pump_until(lambda: engine.get_task({'id': task['id'], 'historyLength': 0})['status']['state'] == rec.WORKING,
                   timeout=WAIT)
        return task['id']

    def quit_with(self, window, choice):
        """Quit while a tab shows a run working: the window asks, and is answered `choice`."""
        presented = []
        with patch('src.window_link.Adw.AlertDialog.present', lambda dialog, parent: presented.append(dialog)):
            window.request_shutdown()
            pump_until(lambda: presented, timeout=WAIT)
        dialog, = presented
        self.assertEqual(dialog.get_heading(), 'Quit While Runs Are Working?')
        dialog.emit('response', choice)
        pump_until(lambda: window._allow_close, timeout=WAIT)

    def open_working(self, window, session):
        window.open_session(session)
        pump_until(lambda: bool(window.working_runs()), timeout=WAIT)

    def finished(self, task_id):
        """The run as a window started again reads it."""
        window = self.window(self.start())
        engine = window.context.engine
        pump_until(lambda: engine.get_task({'id': task_id, 'historyLength': 0})['status']['state'] in rec.TERMINAL,
                   timeout=WAIT)
        state = engine.get_task({'id': task_id, 'historyLength': 0})['status']['state']
        window.request_shutdown()
        pump_until(lambda: window._allow_close, timeout=WAIT)
        return state


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK smoke tests require a display')
class WindowDaemonTests(DaemonCase):
    def test_the_window_holds_no_engine_and_a_run_outlives_it(self):
        app = self.start()
        window = self.window(app)
        # The shipped path: a client of the daemon, which is another process; no store in this one.
        self.assertTrue(window.context.runs_outlive)
        self.assertNotEqual(self.daemon_pid(window), os.getpid())
        self.assertFalse(hasattr(window.context, 'storage'))
        self.assertEqual(type(window.context.engine.current), EngineClient)
        session = 'outlives-' + uuid.uuid4().hex
        task_id = self.send(window, session)
        self.open_working(window, session)
        self.quit_with(window, 'quit')
        self.assertTrue(window.context.closed)
        # The window has gone; the run has not.
        Path(self.data, 'open').touch()
        self.assertEqual(self.finished(task_id), rec.COMPLETED)

    def test_stop_and_quit_stops_the_run_first(self):
        window = self.window(self.start())
        session = 'stopped-' + uuid.uuid4().hex
        task_id = self.send(window, session)
        self.open_working(window, session)
        self.quit_with(window, 'stop')
        self.assertEqual(self.finished(task_id), rec.CANCELED)

    def test_a_lost_connection_is_said_the_window_attaches_again_and_keeps_the_draft(self):
        window = self.window(self.start())
        first = self.daemon_pid(window)
        session = 'lost-' + uuid.uuid4().hex
        self.send(window, session)
        self.open_working(window, session)
        tab = next(tab for tab in window.tabs() if tab.strategy.chat_id == session)
        # The first attempt to attach again waits a while: what is typed meanwhile has no connection to go to.
        with patch.object(window_link, 'ATTEMPTS', (0.5, 0.5, 1.0)):
            self.assertTrue(signal_exactly(first, self.base))
            pump_until(lambda: window.link.banner.get_revealed(), timeout=WAIT)
            self.assertIn('was lost', window.link.banner.get_title())
            tab.chat_input.entry.restore_draft('Typed while there was no connection')
            tab.draft.changed()
            tab.draft.flush()
            self.assertIsNotNone(window.link.lost)
            self.assertTrue(tab.draft.dirty or tab.draft.failing)  # kept, to be written once attached
            # The screen stays as it was, the run it followed no longer working.
            pump_until(lambda: not window.working_runs(), timeout=WAIT)
            self.assertIn(tab, window.tabs())
        # Attached again, to a daemon started anew; the draft is written there.
        pump_until(lambda: not window.link.banner.get_revealed(), timeout=WAIT)
        second = self.daemon_pid(window)
        self.assertNotEqual(second, first)
        self.assertTrue(gone(first))
        engine = window.context.engine
        pump_until(lambda: (engine.get_draft({'id': tab.draft.id}) or {}).get('text')
                   == 'Typed while there was no connection', timeout=WAIT)
        self.assertIsNone(window.get_visible_dialog())  # no save error was said for it
        window.request_shutdown()
        pump_until(lambda: window._allow_close, timeout=WAIT)

    def test_another_clients_change_shows_in_the_sidebar_and_the_open_tab(self):
        window = self.window(self.start())
        session = 'shared-' + uuid.uuid4().hex
        self.send(window, session)
        Path(self.data, 'open').touch()
        window.open_session(session)
        pump_until(lambda: session in window.chat_rows, timeout=WAIT)
        other = self.other_client()
        other.update_session({'contextId': session, 'title': 'Renamed elsewhere'})
        pump_until(lambda: window.chat_rows.get(session) is not None
                   and window.chat_rows[session].get_title() == 'Renamed elsewhere', timeout=WAIT)
        tab = next(tab for tab in window.tabs() if tab.strategy.chat_id == session)
        pump_until(lambda: tab.title == 'Renamed elsewhere', timeout=WAIT)
        window.request_shutdown()
        pump_until(lambda: window._allow_close, timeout=WAIT)

    def test_attached_again_preferences_reads_what_changed_meanwhile_and_an_import_that_waits_is_offered(self):
        # Step 2's row 20 and WP-229: what changed while the window had no connection was told to no one.
        window = self.window(self.start())
        toasts: list = []
        added = Adw.ToastOverlay.add_toast
        self.addCleanup(patch.stopall)
        patch.object(Adw.ToastOverlay, 'add_toast',
                     lambda overlay, toast: (toasts.append(toast.get_title()), added(overlay, toast))[1]).start()
        dialog = window.show_preferences()
        rules = next(row for row in dialog.column_rows if isinstance(row, RulesList))
        pump_until(lambda: dialog.loaded and rules.loaded, timeout=WAIT)
        turns = dialog.setting_rows['limits.max_turns']
        self.assertNotEqual(turns.row.get_text(), '7')
        other = self.other_client()
        document = json.loads(read_whole(other, other.export_settings()['artifactId'])[0])

        def imported(name, **members):
            data = json.dumps(dict(document, **members)).encode('utf-8')
            artifact = write_whole(other, data, 'application/json')['artifactId']
            return other.import_settings({'artifactId': artifact, 'filename': name})
        with patch.object(window_link, 'ATTEMPTS', (2.0, 0.5, 1.0)):
            self.drop(window)
            pump_until(lambda: window.link.banner.get_revealed(), timeout=WAIT)
            other.set_setting({'key': 'limits.max_turns', 'value': 7})
            made = imported('rule.json', rules=[{'kind': 'command', 'effect': 'allow', 'profile': '',
                                                 'prefix': ['ls']}])
            other.confirm_import({'importId': made['importId'], 'accept': ['rules[1]']})
            waiting = imported('meanwhile.json', settings=[{'key': 'limits.max_tool_calls', 'profile': '',
                                                            'value': 9}])
        pump_until(lambda: not window.link.banner.get_revealed(), timeout=WAIT)
        pump_until(lambda: turns.row.get_text() == '7', timeout=WAIT)
        pump_until(lambda: 'Always allow commands starting with ls' in [row.get_title() for row in rules.rows.values()],
                   timeout=WAIT)
        pump_until(lambda: 'meanwhile.json: 1 change waits for confirmation' in toasts, timeout=WAIT)
        self.assertIn(waiting['importId'], window.imports.offered)
        dialog.force_close()
        window.request_shutdown()
        pump_until(lambda: window._allow_close, timeout=WAIT)

    def refused(self, app):
        starting, = app.get_windows()
        pump_until(lambda: not starting.busy, timeout=WAIT)
        self.assertIsNone(app.main_window())
        return starting.page.get_title(), starting.page.get_description()

    def test_a_daemon_that_cannot_open_the_data_folder_is_said(self):
        title, text = self.refused(self.start(extra=('--fail-open',)))
        self.assertEqual(title, 'Could Not Open the Database')
        self.assertIn('The database could not be upgraded.', text)
        self.assertIn('Database backup: ' + os.path.join(self.data, 'tureen.db.bak'), text)

    def test_a_later_version_takes_over_the_earlier_windows_run_is_interrupted_by_the_update_and_both_say_so(self):
        # The earlier version's window, its daemon (the child at `VERSION`) and a run of it at work in a tab.
        old = self.window(self.start())
        pid = self.daemon_pid(old)
        session = 'updated-' + uuid.uuid4().hex
        task_id = self.send(old, session)
        self.open_working(old, session)
        tab = next(tab for tab in old.tabs() if tab.strategy.chat_id == session)
        pump_until(lambda: tab.timeline.session is not None and task_id in tab.timeline.session.runs
                   and 'Partial' in said(tab.timeline.session.runs[task_id]), timeout=WAIT)
        # The later version starts: it asks nothing, the earlier daemon exits by itself, and its window opens.
        toasts, add = [], Adw.ToastOverlay.add_toast
        with patch.object(Adw.ToastOverlay, 'add_toast', lambda overlay, toast: toasts.append(toast.get_title())
                          or add(overlay, toast)):
            new = self.window(self.start(version=LATER, extra=('--version', LATER)))
        self.assertTrue(gone(pid))
        self.assertNotEqual(self.daemon_pid(new), pid)
        self.assertEqual(new.context.took_over, {'exiting': True, 'version': VERSION, 'working': 1})
        self.assertEqual([said_ for said_ in toasts if 'update' in said_], ['Runs interrupted by the update: 1'])
        # The earlier window says it was updated, and attaches to nothing: no daemon of its version comes back.
        pump_until(lambda: old.link.updated is not None, timeout=WAIT)
        self.assertEqual(old.link.banner.get_title(), 'Tureen was updated to version 0.1-test while this window was '
                                                      'open. Close Tureen and start it again.')
        self.assertIsNone(old.link.banner.get_button_label())
        self.assertFalse(old.link._attaching)
        # The run, in the later window: its partial answer, and that the update interrupted it.
        new.open_session(session)
        pump_until(lambda: any(tab.strategy.chat_id == session for tab in new.tabs()), timeout=WAIT)
        shown = next(tab for tab in new.tabs() if tab.strategy.chat_id == session)
        reason = 'Interrupted by the update to Tureen 0.1-test'
        pump_until(lambda: reason in ' '.join(texts(shown)), timeout=WAIT)
        self.assertIn('Partial', ' '.join(texts(shown)))
        self.assertEqual(new.context.engine.get_task({'id': task_id, 'historyLength': 0})['status']['state'],
                         rec.FAILED)
        old.request_shutdown()
        pump_until(lambda: old._allow_close, timeout=WAIT)
        self.quit_now(new)

    def built(self, stamp):
        """This process, so each window started from here on, of the build `stamp`."""
        patcher = patch.object(attaching, 'BUILD', stamp)
        patcher.start()
        self.addCleanup(patcher.stop)

    OTHER_BUILD = ('Another build of Tureen 0.0-test was installed while this window was open. Close Tureen and start '
                   'it again.')

    def test_a_window_of_another_build_takes_over_and_the_open_one_says_so_and_attaches_to_nothing(self):
        self.built('aaaa1111')
        old = self.window(self.start(extra=('--build', 'aaaa1111')))
        pid = self.daemon_pid(old)
        task_id = self.send(old, 'rebuilt-' + uuid.uuid4().hex)
        self.built('bbbb2222')
        toasts, add = [], Adw.ToastOverlay.add_toast
        with patch.object(Adw.ToastOverlay, 'add_toast', lambda overlay, toast: toasts.append(toast.get_title())
                          or add(overlay, toast)):
            new = self.window(self.start(extra=('--build', 'bbbb2222')))
        self.assertTrue(gone(pid))
        self.assertNotEqual(self.daemon_pid(new), pid)
        self.assertEqual(new.context.engine.connection.server['build'], 'bbbb2222')
        self.assertIn('Runs interrupted by the update: 1', toasts)
        self.assertEqual(new.context.engine.get_task({'id': task_id, 'historyLength': 0})['status']['state'],
                         rec.FAILED)
        pump_until(lambda: old.link.updated is not None, timeout=WAIT)
        self.assertEqual(old.link.banner.get_title(), self.OTHER_BUILD)
        self.assertIsNone(old.link.banner.get_button_label())
        self.assertTrue(old.link.banner.get_revealed())
        self.assertFalse(old.link._attaching)
        self.quit_now(old)
        self.quit_now(new)

    def test_a_window_attaching_again_leaves_a_daemon_of_another_build_and_says_so(self):
        self.built('aaaa1111')
        window = self.window(self.start(extra=('--build', 'aaaa1111')))
        pid = self.daemon_pid(window)
        other = self.other_client()  # which keeps the daemon
        # The daemon it finds as it attaches again is of another build than this window.
        self.built('bbbb2222')
        self.drop(window)
        pump_until(lambda: window.link.updated is not None, timeout=WAIT)
        self.assertEqual(window.link.banner.get_title(), self.OTHER_BUILD)
        self.assertIsNone(window.link.banner.get_button_label())
        self.assertFalse(window.link._attaching)
        answered: list = []
        window.link.attach_once(answered.append)
        self.assertEqual(answered, [False])
        self.assertEqual(other.connection.call('test/state', {}, WAIT)['pid'], pid)
        self.assertNotIn('takes this daemon over', Path(self.data, 'daemon.log').read_text())
        self.quit_now(window)

    def test_a_data_folder_another_daemon_holds_is_said(self):
        window = self.window(self.start())
        # Another runtime folder, as another session's: its daemon finds the data folder held.
        self.runtime = os.path.join(self.base, 'elsewhere')
        os.makedirs(self.runtime, 0o700)
        title, text = self.refused(self.start())
        self.assertEqual(title, 'Could Not Start Tureen')
        self.assertIn('Another Tureen engine is using the data folder', text)
        window.request_shutdown()
        pump_until(lambda: window._allow_close, timeout=WAIT)

    def test_a_draft_written_with_no_connection_holds_the_quit_until_it_is_saved(self):
        presented = self.presenting()
        window = self.window(self.start())
        first = self.daemon_pid(window)
        kept, closed = window.tabs()[0], window.new_chat_tab()
        with patch.object(window_link, 'ATTEMPTS', (WAIT,)):
            self.assertTrue(signal_exactly(first, self.base))
            pump_until(lambda: window.link.lost is not None, timeout=WAIT)
            closed.chat_input.entry.restore_draft('Closed with no connection')
            closed.draft.changed()
            window.close_tab(closed)
            kept.chat_input.entry.restore_draft('Typed with no connection')
            kept.draft.changed()
            window.request_shutdown()
            pump_until(lambda: presented, timeout=WAIT)
            asked, = presented
            self.assertEqual(asked.get_heading(), 'Changes could not be saved')
            self.assertIn('not known whether runs are still working', asked.get_body())
            self.assertFalse(asked.has_response('quit'))
            # Retry attaches once, at once; it fails, and then Quit Anyway is offered, saying what it loses.
            connect = window.context._connect

            def refused():
                raise TimeoutError('no engine answered')
            window.context._connect = refused
            asked.emit('response', 'retry')
            pump_until(lambda: len(presented) == 2, timeout=WAIT)
            again = presented[1]
            self.assertTrue(again.has_response('quit'))
            self.assertIn('Drafts not saved: 2', again.get_body())
            self.assertFalse(window._allow_close)
            # Retry again, attaching this time to a daemon started anew: the drafts are saved, then the quit goes on.
            window.context._connect = connect
            again.emit('response', 'retry')
            pump_until(lambda: window._allow_close, timeout=WAIT)
        self.assertEqual(len(presented), 2)
        engine = self.window(self.start()).context.engine
        self.assertEqual(engine.get_draft({'id': kept.draft.id})['text'], 'Typed with no connection')
        self.assertEqual(engine.get_draft({'id': closed.draft.id})['text'], 'Closed with no connection')

    def test_a_write_the_store_holds_is_told_to_a_window_attached_later_and_retry_holds_the_quit(self):
        self.presenting()
        first = self.window(self.start())
        first.context.engine.connection.call('test/failWrites', {'times': 2}, WAIT)
        pump_until(lambda: first._store_error == 'The disk is full', timeout=WAIT)
        # A window attached after the notice reads it as it opens.
        second = self.window(self.start())
        pump_until(lambda: second._store_error == 'The disk is full', timeout=WAIT)
        pump_until(lambda: second._save_error_dialog is not None, timeout=WAIT)
        second.request_shutdown()
        asked = second._save_error_dialog
        self.assertEqual(asked.get_heading(), 'Changes could not be saved')
        asked.emit('response', 'retry')
        # The write fails once more: said again, and the quit waits.
        pump_until(lambda: second._save_error_dialog not in (None, asked), timeout=WAIT)
        self.assertIn('The disk is full', second._save_error_dialog.get_body())
        self.assertFalse(second._allow_close)
        second._save_error_dialog.emit('response', 'retry')
        pump_until(lambda: second._allow_close, timeout=WAIT)
        # The first window was told; its Retry asks the engine whether or not anything is held now.
        first.request_shutdown()
        first._save_error_dialog.emit('response', 'retry')
        pump_until(lambda: first._allow_close, timeout=WAIT)

    def test_a_send_whose_answer_was_lost_is_found_and_a_run_cut_off_is_followed_again_whole(self):
        window = self.window(self.start())
        pid = self.daemon_pid(window)
        self.assertEqual(self.state(window)['keys'], 'MemoryKeys')
        tab = window.tabs()[0]
        wait_for_model(tab)
        sent = EngineClient.send

        def answer_lost(client, params, *args, **named):
            task = sent(client, params, *args, **named)
            client.connection._sock.shutdown(socket.SHUT_RDWR)
            raise ConnectionClosed(f'lost before the answer to {task["id"]}')
        with patch.object(EngineClient, 'send', answer_lost):
            tab.chat_input.entry.restore_draft('Question')
            tab.send()
            pump_until(lambda: tab._unanswered is not None or tab.task_id is not None, timeout=WAIT)
        # Attached again to the same daemon: the run it stored is the tab's, followed; no second one was made.
        pump_until(lambda: tab.task_id is not None and tab.state == rd.WORKING, timeout=WAIT)
        self.assertEqual(self.daemon_pid(window), pid)
        self.assertEqual(tab.chat_input.entry.read_draft(), '')
        self.assertEqual(len(window.context.engine.read_session({'contextId': tab.session_id})['runs']), 1)
        reader = tab.timeline.session.runs[tab.task_id]
        pump_until(lambda: 'Partial' in said(reader), timeout=WAIT)
        # Cut off mid-run with the daemon alive: followed again from where it was, once attached.
        following = tab.timeline._followers[tab.task_id]
        self.drop(window)
        pump_until(lambda: tab.timeline._followers.get(tab.task_id) not in (None, following), timeout=WAIT)
        self.assertEqual(following.state, following.TRUNCATED)
        self.assertIsNone(window.link.lost)
        self.assertEqual(tab.state, rd.WORKING)
        Path(self.data, 'open').touch()
        pump_until(lambda: tab.state == rd.FINISHED_STATE, timeout=WAIT)
        self.assertEqual(said(reader), 'Partial answer')
        self.assertEqual(self.daemon_pid(window), pid)
        self.quit_now(window)

    def projects(self, window):
        engine = window.context.engine
        made = [engine.put_project({'name': name})['project']['id'] for name in ('One', 'Two')]
        pump_until(lambda: len(window.context.directory.projects) == 2 and not window.context.directory.projects_due, timeout=WAIT)
        return made

    def test_a_tab_moved_as_the_answer_to_its_first_message_is_lost_is_moved_once_its_session_is_found(self):
        window = self.window(self.start())
        one, two = self.projects(window)
        tab = window.tabs()[0]
        wait_for_model(tab)
        tab.project.put(one)
        sent, go, owed = EngineClient.send, threading.Event(), []
        self.addCleanup(go.set)
        found = tab._find_unanswered
        tab._find_unanswered = lambda: (owed.append(tab.project.project_id), found())

        def answer_lost(client, params, *args, **named):
            task = sent(client, params, *args, **named)
            go.wait(WAIT)
            client.connection._sock.shutdown(socket.SHUT_RDWR)
            raise ConnectionClosed(f'lost before the answer to {task["id"]}')
        with patch.object(EngineClient, 'send', answer_lost):
            tab.chat_input.entry.restore_draft('Question')
            tab.send()
            window.moves.move(window.moves.of_tab(tab), two)
            pump_until(lambda: tab.project.project_id == two, timeout=WAIT)
            go.set()
            pump_until(lambda: tab.strategy.chat_id is not None, timeout=WAIT)
        self.assertEqual(owed[-1:], [two])
        session = {'contextId': tab.strategy.chat_id}
        pump_until(lambda: window.context.engine.get_session(session)['projectId'] == two, timeout=WAIT)
        self.assertEqual(tab.project.label.get_text(), 'Two')
        Path(self.data, 'open').touch()
        pump_until(lambda: tab.state == rd.FINISHED_STATE, timeout=WAIT)
        self.assertEqual(tab.project.project_id, two)
        self.quit_now(window)

    def test_a_session_moved_while_there_was_no_connection_shows_its_project_once_attached(self):
        window = self.window(self.start())
        one, two = self.projects(window)
        tab = window.tabs()[0]
        wait_for_model(tab)
        tab.project.put(one)
        tab.chat_input.entry.restore_draft('Question')
        tab.send()
        pump_until(lambda: tab.strategy.chat_id is not None and tab.state == rd.WORKING, timeout=WAIT)
        Path(self.data, 'open').touch()
        pump_until(lambda: tab.state == rd.FINISHED_STATE and window.context.services.idle, timeout=WAIT)
        reattach, go = window.context.reattach, threading.Event()
        self.addCleanup(go.set)

        def held():
            go.wait(WAIT)
            reattach()
        window.context.reattach = held
        self.drop(window)
        pump_until(lambda: window.link.lost is not None, timeout=WAIT)
        self.other_client().update_session({'contextId': tab.strategy.chat_id, 'projectId': two, 'title': 'Named meanwhile'})
        self.assertEqual(tab.project.project_id, one)
        go.set()
        pump_until(lambda: tab.project.label.get_text() == 'Two', timeout=WAIT)
        pump_until(lambda: tab.title == 'Named meanwhile', timeout=WAIT)
        self.quit_now(window)

    def test_attaching_again_to_a_connection_lost_at_once_or_to_another_version_and_quit_anyway(self):
        window = self.window(self.start())
        reattach, made = window.context.reattach, []

        def dying():
            # Attached, and lost before the window could use it.
            reattach()
            made.append('dying')
            self.drop(window)
            window.context.engine.current.connection.closed.wait(WAIT)

        def then():
            made.append('kept')
            reattach()
        attempts = iter([dying, then])
        window.context.reattach = lambda: next(attempts)()
        self.drop(window)
        # The connection made first was lost before it was used: lost again, not attached; the next is kept.
        pump_until(lambda: made == ['dying', 'kept'] and window.link.lost is None, timeout=WAIT)
        self.assertFalse(window.context.stopped)
        self.assertFalse(window.link.banner.get_revealed())
        # A daemon of another version, here a later one: not tried again, and said.
        tried = []

        def other():
            tried.append(True)
            raise OtherVersion('0.1-test', '0.0-test')
        window.context.reattach = reattach
        window.context._connect = other
        self.drop(window)
        pump_until(lambda: window.link.failed_once, timeout=WAIT)
        self.assertEqual(tried, [True])
        self.assertIn('Tureen was updated to version 0.1-test', window.link.banner.get_title())
        # Quitting with a draft that cannot be saved: Quit Anyway, offered once attaching has failed, quits.
        presented = self.presenting()
        window.tabs()[0].chat_input.entry.restore_draft('Lost on purpose')
        window.tabs()[0].draft.changed()
        window.request_shutdown()
        pump_until(lambda: presented, timeout=WAIT)
        asked, = presented
        self.assertTrue(asked.has_response('quit'))
        self.assertIn('Drafts not saved: 1', asked.get_body())
        asked.emit('response', 'quit')
        pump_until(lambda: window._allow_close, timeout=WAIT)

    def test_the_quit_leaves_reads_asks_once_and_stop_and_quit_is_bounded(self):
        window = self.window(self.start())
        hung = threading.Event()
        self.addCleanup(hung.set)
        self.addCleanup(lambda: Path(self.data, 'open').touch())
        # A server that never answers: a read of it, which the quit does not wait for.
        window.context.services.lookups.submit('silent', hung.wait, WAIT)
        session = 'bounded-' + uuid.uuid4().hex
        self.send(window, session)
        self.open_working(window, session)
        single = window.new_tab()
        single.session_id = 'single-' + uuid.uuid4().hex
        deleting = []
        window.context.engine.delete_session = lambda params: deleting.append(threading.current_thread())
        presented = []
        with patch('src.window_link.Adw.AlertDialog.present', lambda dialog, parent: presented.append(dialog)):
            window.request_shutdown()
            window.request_shutdown()  # Ctrl+Q twice: one question
            pump_until(lambda: presented, timeout=WAIT)
        self.assertEqual(len(presented), 1)
        # A stop that never ends: the quit waits for it `STOP_SECONDS` and no more.
        window.link.stop_runs = lambda ids: window.context.services.control.submit(hung.wait, WAIT)
        began = time.monotonic()
        with patch.object(windows, 'STOP_SECONDS', 0.5), self.assertLogs('src.window', logging.WARNING) as said_:
            presented[0].emit('response', 'stop')
            pump_until(lambda: window._allow_close, timeout=WAIT)
        self.assertLess(time.monotonic() - began, 6)
        self.assertIn('may still be working', said_.output[0])
        # The single responses' session was asked to go, off the main loop.
        self.assertEqual(len(deleting), 1)
        self.assertIsNot(deleting[0], threading.main_thread())

    def test_the_start_window_shows_what_the_daemon_opening_says_and_an_old_failure_goes(self):
        os.makedirs(self.data, 0o700)
        Path(attaching.failure_path(self.data)).write_text('{"message": "An old failure"}')
        app = self.start(extra=('--migrate', '0.6'))
        starting, = app.get_windows()
        seen = set()
        pump_until(lambda: (seen.add(starting.page.get_description()) if app.main_window() is None else None)
                   or app.main_window() is not None, timeout=WAIT)
        self.assertLessEqual({'Backing up the database…', 'Upgrading the database to version 20…'}, seen)
        self.assertFalse(os.path.exists(attaching.status_path(self.data)))
        self.assertFalse(os.path.exists(attaching.failure_path(self.data)))
        self.quit_now(self.window(app))


def texts(widget):
    """Every text a widget and those inside it show."""
    found = []
    if isinstance(widget, Gtk.TextView):
        buffer = widget.get_buffer()
        found.append(buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), False))
    for getter in ('get_label', 'get_text', 'get_title', 'get_subtitle'):
        method = getattr(widget, getter, None)
        if method is not None and not isinstance(widget, Gtk.Editable):
            try:
                value = method()
            except TypeError:
                continue
            if isinstance(value, str) and value:
                found.append(value)
    child = widget.get_first_child()
    while child is not None:
        found += texts(child)
        child = child.get_next_sibling()
    return found


def said(reader):
    """What the assistant said in a run, as its reader has it."""
    return ''.join(item['fields']['text'] for item in rd.find_all(reader.tree(), rd.MESSAGE, role='assistant'))


class Pieces(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(dir=BASES[0])

    def test_a_record_is_read_only_as_a_small_regular_file(self):
        path = os.path.join(self.folder, 'record.json')
        Path(path).write_text('{"message": "Opening"}')
        self.assertEqual(attaching.read_record(path), {'message': 'Opening'})
        linked = os.path.join(self.folder, 'linked.json')
        os.symlink(path, linked)
        self.assertIsNone(attaching.read_record(linked))
        Path(path).write_text('{"message": "' + 'x' * attaching.MOST_BYTES + '"}')
        self.assertIsNone(attaching.read_record(path))
        fifo = os.path.join(self.folder, 'fifo.json')
        os.mkfifo(fifo)
        self.assertIsNone(attaching.read_record(fifo))
        Path(path).write_text('[1]')
        self.assertIsNone(attaching.read_record(path))

    def test_writes_held_keep_the_daemon_and_are_given_up_logged(self):
        writer = SimpleNamespace(error=OSError('The disk is full'), idle=False, waiting=3, retried=0)
        writer.retry = lambda: setattr(writer, 'retried', writer.retried + 1)
        made = daemons.Daemon(self.folder, self.folder, '0', 1.0, None, 0.1)
        made.runtime = SimpleNamespace(context=SimpleNamespace(storage=SimpleNamespace(writer=writer)),
                                       engine=SimpleNamespace(idle=True))
        clock = [100.0]
        with patch.object(daemons, 'time', SimpleNamespace(monotonic=lambda: clock[0])):
            self.assertFalse(made._idle())
            clock[0] += daemons.WRITES_RETRY_SECONDS
            self.assertFalse(made._idle())
            self.assertEqual(writer.retried, 1)
            clock[0] += daemons.WRITES_HELD_SECONDS
            with self.assertLogs('src.daemon', logging.ERROR) as said_:
                self.assertTrue(made._idle())
        self.assertIn('3 writes of the store not made', said_.output[0])
        writer.error, writer.idle = None, True
        self.assertTrue(made._idle())

    def test_a_failed_write_is_told_only_to_a_connection_that_may_write(self):
        told = []
        notify = lambda method, params: told.append(method)  # noqa: E731
        for marked in (True, False):
            caller = Caller('window', 'tab', marked, 1)
            _change(caller, notify, {'method': STORAGE_FAILED, 'params': {'message': 'full'}})
            _change(caller, notify, {'method': HOSTS_CHANGED, 'params': {'hostIds': []}})
        self.assertEqual(told, [HOSTS_CHANGED, STORAGE_FAILED, HOSTS_CHANGED])

    def test_the_launcher_is_the_installed_one_whatever_its_name(self):
        wrapped = os.path.join(self.folder, '.tureen-wrapped')
        Path(wrapped).write_text('')
        with patch.object(attaching, 'LAUNCHER', wrapped):
            self.assertEqual(attaching.launcher(), [sys.executable, wrapped, 'daemon'])
        with patch.object(attaching, 'LAUNCHER', None), patch.object(sys, 'argv', [__file__]):
            with self.assertRaises(ValueError):
                attaching.launcher()

    @unittest.skipUnless(Gdk.Display.get_default(), 'GTK smoke tests require a display')
    def test_a_quit_with_runs_waiting_alone_says_they_wait(self):
        with patch('src.window_link.Adw.AlertDialog.present', lambda dialog, parent: None):
            dialog = window_link.ask_about_runs(None, lambda stop: None, working=False, waiting=True)
        self.assertEqual(dialog.get_heading(), 'Quit While Runs Wait for an Answer?')
        self.assertIn('Runs waiting for an answer keep waiting', dialog.get_body())
        self.assertFalse(dialog.has_response('stop'))
        self.assertTrue(dialog.has_response('quit'))

    @unittest.skipUnless(Gdk.Display.get_default(), 'GTK smoke tests require a display')
    def test_a_quit_says_which_runs_end_with_the_window(self):
        for working, ending, ends, others in ((2, 0, False, True), (2, 1, True, True), (2, 2, True, False)):
            with self.subTest(ending=ending), patch('src.window_link.Adw.AlertDialog.present', lambda dialog, parent: None):
                body = window_link.ask_about_runs(None, lambda stop: None, working, ending=ending).get_body()
                self.assertEqual(('ChatGPT plan' in body, 'carry on' in body), (ends, others))


class Unique(unittest.TestCase):
    def test_the_application_is_one_process_with_one_window(self):
        # A second `tureen` asks the running one to activate (Gio's uniqueness): its window is the one.
        app = TureenApplication(VERSION, open_context=lambda: None)
        self.assertFalse(app.get_flags() & Gio.ApplicationFlags.NON_UNIQUE)
        self.assertEqual(app.get_application_id(), 'io.github.jackrabbithanna.Tureen')
        self.assertIsInstance(app, Adw.Application)


if __name__ == '__main__':
    unittest.main()
