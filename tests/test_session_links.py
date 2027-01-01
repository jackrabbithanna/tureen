"""Session links and the desktop actions (WP-110): `tureen://session/ID` read strictly (`session_links`), the desktop
file's actions and scheme against the application's actions, and links opened by a registered application in a
real window over a real engine, the hosts scripted: in a window already open and from a cold start, where the
application has no window yet and the start-up window attaches (`open_context` hands over this test's engine, as
test_app_actions.py does). A link shows a session and does nothing else. The window tests need a display."""
from gettext import gettext as _
import configparser
import os
import shutil
import subprocess
import tempfile
import threading
import unittest
import uuid
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from gi.repository import Gdk, Gio, GLib, Gtk

import store_reads
from provider_fixture import provider_patch
from src import session_links
from src.cli import names
from src.engine import records as rec
from src.main import DESKTOP_ACTIONS, QUICK_ASK, TureenApplication
from src.providers import OllamaProvider
from src.runtime import Runtime
from src.widgets.project_windows import GIVEN
from src.window import TureenWindow
from test_chat_view import answer
from test_decision_view import ANSWER as DECIDED, QUESTIONS
from test_image_view import ANSWER as PAINTED, MODELS as PAINTERS
from test_ui import pump_until

ROOT = Path(__file__).resolve().parents[1]
DESKTOP = ROOT / 'data' / 'io.github.jackrabbithanna.Tureen.desktop.in'
APP_ID = 'io.github.jackrabbithanna.Tureen'
WAIT = 15
SOME_ID = '3f0c9a2e-5b1d-4c7e-9a40-1e2f3a4b5c6d'
# Each kind's section, and the words its run starts with, which its tab shows; a comparison's tab shows its answers.
REPLY = 'Stored answer'
KINDS = {'chat': ('chats', 'A chat about tides'), 'comparison': ('chats', 'A comparison of rivers'),
         'conversation': ('chats', 'A conversation on clouds'), 'decision': ('decisions', 'A decision on billing'),
         'image': ('images', 'A lighthouse at dusk'), 'agent': ('agents', 'An agent’s task on maps')}
# Links that name no session, each refused in words.
MALFORMED = ['', 'tureen:', 'tureen://', 'tureen://session', 'tureen://session/', f'tureen:session/{SOME_ID}',
             f'tureen:/session/{SOME_ID}', f'tureen:///session/{SOME_ID}', f'tureen://sessions/{SOME_ID}',
             f'tureen://history/{SOME_ID}', f'tureen://session/{SOME_ID}/', f'tureen://session/{SOME_ID}/runs',
             f'tureen://session/{SOME_ID}?run=1', f'tureen://session/{SOME_ID}#top', f'tureen://session/{SOME_ID}?',
             f'tureen://user@session/{SOME_ID}', f'tureen://user:secret@session/{SOME_ID}',
             f'tureen://session:80/{SOME_ID}', f'tureen://session/{SOME_ID.replace("-", "%2D", 1)}',
             f'tureen://session/..%2F{SOME_ID}', f'tureen://session/%2F{SOME_ID}', f'tureen://session//{SOME_ID}',
             f'tureen://session/{SOME_ID.upper()}', f'tureen://session/{SOME_ID[:-1]}',
             f'tureen://session/{SOME_ID}0', f'tureen://session/{SOME_ID}\n', f' tureen://session/{SOME_ID}',
             f'tureen://session/{SOME_ID[:-1]}ü', f'tureen://ſession/{SOME_ID}', 'tureen://session/' + 'a' * 5000,
             f'https://session/{SOME_ID}', f'file:///tmp/{SOME_ID}', f'tureens://session/{SOME_ID}',
             f'tureen://session/{SOME_ID};run', 'tureen://session/new-chat', 'tureen://session/approve']


class ParseTests(unittest.TestCase):
    def test_a_link_names_one_session_by_its_stored_id(self):
        session = str(uuid.uuid4())
        self.assertEqual(session_links.link(session), f'tureen://session/{session}')
        for text in (session_links.link(session), f'TUREEN://session/{session}', f'Tureen://SESSION/{session}'):
            with self.subTest(text=text):
                self.assertEqual(session_links.session_of(text), session)

    def test_anything_else_names_none(self):
        for text in [*MALFORMED, None, b'tureen://session/' + SOME_ID.encode(), 42]:
            with self.subTest(text=text):
                self.assertIsNone(session_links.session_of(text))

    def test_the_launcher_sends_a_link_to_the_window(self):
        for text in (session_links.link(SOME_ID), *MALFORMED[1:4]):
            with self.subTest(text=text):
                self.assertEqual(names.branch([text]), names.WINDOW)


class DesktopFileTests(unittest.TestCase):
    """The desktop file as the source has it: what it names, read against the application."""

    def setUp(self):
        self.entry = configparser.ConfigParser(interpolation=None, delimiters=('=',))
        self.entry.optionxform = str
        self.entry.read(DESKTOP, encoding='utf-8')

    def test_each_desktop_action_is_a_valid_registered_action_that_opens_a_new_tab_or_quick_ask(self):
        main = self.entry['Desktop Entry']
        actions = [name for name in main['Actions'].split(';') if name]
        self.assertEqual(actions, ['new-chat', 'new-decision', 'new-image', 'new-agent', 'quick-ask'])
        self.assertEqual(sorted(actions), sorted([*DESKTOP_ACTIONS, QUICK_ASK]))
        app = TureenApplication('0.0.0')
        app.set_application_id('io.github.jackrabbithanna.Tureen.Test' + uuid.uuid4().hex)
        app.set_flags(app.get_flags() | Gio.ApplicationFlags.NON_UNIQUE)
        app.register(None)
        registered = set(app.list_actions())
        for name in actions:
            with self.subTest(action=name):
                # D-Bus activation calls ActivateAction with the desktop action's id: it is the action's name.
                self.assertTrue(Gio.action_name_is_valid(name))
                self.assertIn(name, registered)
                self.assertIsNone(app.lookup_action(name).get_parameter_type())
                group = self.entry[f'Desktop Action {name}']
                self.assertTrue(group['Name'])
                # Quick ask's runs the word the launcher sends to the window (WP-210), as a key bound to it does.
                self.assertEqual(group['Exec'], f'tureen {names.QUICK_ASK}' if name == QUICK_ASK
                                 else f'gapplication action {APP_ID} {name}')
        self.assertEqual(self.entry[f'Desktop Action {QUICK_ASK}']['Name'], 'Quick Ask')
        self.assertEqual(names.branch(self.entry[f'Desktop Action {QUICK_ASK}']['Exec'].split()[1:]), names.WINDOW)
        # Only these and those that open: no action on the bus answers, runs or changes anything (C38); quick ask's opens a
        # window and sends nothing (WP-209), and those of a project's plan and diagram open theirs (WP-469).
        self.assertEqual({name for name in registered if '-' in name}, {*actions, 'open-session', *GIVEN})

    def test_the_entry_declares_the_scheme_and_takes_a_link(self):
        main = self.entry['Desktop Entry']
        # And the four images and the three documents Open With offers it for (test_open_files.py), none of them as
        # their default.
        self.assertEqual(main['MimeType'], 'x-scheme-handler/tureen;image/png;image/jpeg;image/webp;image/gif;'
                         'application/pdf;text/plain;text/markdown;')
        # Several files reach one start.
        self.assertEqual(main['Exec'], 'tureen %U')
        self.assertNotIn('InitialPreference', main)
        self.assertEqual(main['DBusActivatable'], 'true')
        self.assertTrue(TureenApplication('0.0.0').get_flags() & Gio.ApplicationFlags.HANDLES_OPEN)

    @unittest.skipUnless(shutil.which('desktop-file-validate'), 'desktop-file-validate is not installed')
    def test_the_desktop_file_is_valid(self):
        # The build's own check (`meson test`, "Validate desktop file") runs on the file with its translations.
        with tempfile.TemporaryDirectory() as folder:
            copy = Path(folder) / f'{APP_ID}.desktop'
            copy.write_text(DESKTOP.read_text())
            found = subprocess.run(['desktop-file-validate', str(copy)], capture_output=True, text=True, timeout=30)
        self.assertEqual((found.returncode, found.stdout, found.stderr), (0, '', ''))


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class LinkTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.runtime = Runtime(self.temp.name).start()
        self.context = self.runtime.context
        self.storage = self.context.storage
        self.engine = self.runtime.engine
        self.host = self.storage.get_all_hosts()[0]
        self.stack = ExitStack()
        self.stack.enter_context(patch.object(OllamaProvider, 'capabilities',
                                              replace(OllamaProvider.capabilities, image_generation=True)))
        for name, value in [('list_models', ['test', 'two']), ('list_decision_models', []), ('running', []),
                            ('list_image_models', PAINTERS), ('generate_image', PAINTED), ('decide', DECIDED)]:
            self.stack.enter_context(provider_patch(name, return_value=value))
        self.stack.enter_context(provider_patch('show_model', return_value={'capabilities': ['completion', 'tools']}))
        self.stack.enter_context(provider_patch('chat', side_effect=answer(REPLY)))
        self.app = TureenApplication('0.0.0')
        # Its own name, so that the test never reaches a running Tureen.
        self.app.set_application_id('io.github.jackrabbithanna.Tureen.Test' + uuid.uuid4().hex)
        self.app.set_flags(self.app.get_flags() | Gio.ApplicationFlags.NON_UNIQUE)
        self.app.register(None)
        self.said: list = []
        say = TureenWindow.say
        self.stack.enter_context(patch.object(TureenWindow, 'say', autospec=True,
                                              side_effect=lambda window, words: (self.said.append(words),
                                                                                 say(window, words))))
        self.addCleanup(self.close)

    def close(self):
        window = self.app.main_window()
        tabs = window.tabs() if window else []
        for tab in tabs:
            tab.draft.close(discard=True)
            tab.chat_input.cancel_fetches()
            if hasattr(tab, 'picker'):
                tab.picker.input.cancel_fetches()
        pump_until(lambda: self.context.services.idle and all(getattr(t, 'request', None) is None for t in tabs),
                   timeout=WAIT)
        pump_until(lambda: store_reads.settled(self.storage) and not self.storage.pending_callbacks, timeout=WAIT)
        self.runtime.stop()
        for window in self.app.get_windows():
            window.destroy()
        self.stack.close()
        self.temp.cleanup()

    # Sessions, each stored through the engine as its tab would have sent it.

    def sent(self, params, profile='tab'):
        task = self.engine.send(params, profile)
        pump_until(lambda: self.engine.get_task({'id': task['id']})['status']['state'] in rec.TERMINAL, timeout=WAIT)
        return task['contextId']

    def stored(self, kind):
        """A session of `kind`, its run ended; its id."""
        prompt = KINDS[kind][1]
        host = self.host['id']
        from src.records import DecisionSettings, ImageSettings, ModelTarget, RequestSettings
        if kind == 'chat':
            from src.chat_run import send_params
            return self.sent(send_params(RequestSettings(ModelTarget(host, None, 'test')), prompt))
        if kind == 'comparison':
            from src.comparison import send_params as compare
            return self.sent(compare(RequestSettings(), [dict(host_id=host, model=m) for m in ('test', 'two')], prompt))
        if kind == 'conversation':
            from src.model_conversation import send_params as converse
            return self.sent(converse([RequestSettings(ModelTarget(host, None, m)) for m in ('test', 'two')], 1, prompt))
        if kind == 'decision':
            from src.decision_run import send_params as decide
            settings = DecisionSettings.from_stored(dict(questions=QUESTIONS, target=dict(host_id=host, model='seeing')))
            return self.sent(decide(settings, prompt))
        if kind == 'image':
            from src.image_run import send_params as draw
            return self.sent(draw(ImageSettings(ModelTarget(host, model='painter'), {}), prompt))
        from src.agent.request import send_params as run
        return self.sent(run(prompt, rec.target(host, 'test'), tools=()))

    def make_window(self):
        window = TureenWindow(application=self.app, context=self.runtime.window_context())
        window.present()
        pump_until(lambda: self.context.services.idle, timeout=WAIT)
        return window

    def open_links(self, *texts):
        """The links as the desktop or the launcher hands them over: `Open`, which GApplication gives `do_open`."""
        self.app.open([Gio.File.new_for_uri(text) for text in texts], '')

    @staticmethod
    def tab_of(window, session):
        return next((tab for tab in window.tabs() if getattr(tab.strategy, 'chat_id', None) == session
                     and not tab.closing), None)

    @staticmethod
    def selected(window):
        section = window.visible_section()
        page = section.tab_view.get_selected_page() if section else None
        return page.get_child() if page else None

    @staticmethod
    def texts(tab):
        """What the tab's labels and text views say."""
        def walk(widget):
            yield widget
            child = widget.get_first_child()
            while child:
                yield from walk(child)
                child = child.get_next_sibling()
        for widget in walk(tab):
            if isinstance(widget, Gtk.Label):
                yield widget.get_text()
            elif isinstance(widget, Gtk.TextView):
                buffer = widget.get_buffer()
                yield buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), True)

    def shows(self, tab, text):
        """Whether the tab shows `text`, in a label or a text view."""
        return any(text in said for said in self.texts(tab))

    def runs(self):
        return [task['id'] for task in self.engine.list_tasks({'pageSize': 100})['tasks']]

    def session_runs(self, session):
        return [(run['id'], run['state'], len(run['events'])) for run in
                self.engine.read_session({'contextId': session})['runs']]

    def assert_shown(self, window, session, kind):
        """The session's tab is the one selected, in its kind's section, and shows what its run was asked."""
        section, prompt = KINDS[kind]
        prompt = REPLY if kind == 'comparison' else prompt
        pump_until(lambda: self.tab_of(window, session) is not None, timeout=WAIT)
        tab = self.tab_of(window, session)
        self.assertEqual(tab.mode, kind)
        pump_until(lambda: window.section_stack.get_visible_child_name() == section and self.selected(window) is tab,
                   timeout=WAIT)
        try:
            pump_until(lambda: self.shows(tab, prompt), timeout=WAIT)
        except AssertionError:
            raise AssertionError(f'{kind} shows {[t for t in self.texts(tab) if t.strip()]}')
        self.assertEqual(window.sections[section].tabs().count(tab), 1)
        return tab

    def opening(self, release=None):
        """Stands in for attaching to the daemon, which the start-up window does on its thread."""
        started = threading.Event()

        def open_context():
            started.set()
            if release is not None:
                release.wait(4)
            return self.runtime.window_context()
        return patch.object(self.app, 'open_context', open_context), started

    # In a window already open.

    def test_a_link_to_a_session_of_each_kind_opens_it_in_its_section_and_tab_once(self):
        sessions = {kind: self.stored(kind) for kind in KINDS}
        window = self.make_window()
        first = self.selected(window)
        runs = self.runs()
        with patch.object(self.engine, 'send', wraps=self.engine.send) as send:
            for kind, session in sessions.items():
                with self.subTest(kind=kind):
                    window.select_tab(first)
                    with patch.object(window, 'present', wraps=window.present) as present:
                        self.open_links(session_links.link(session))
                        tab = self.assert_shown(window, session, kind)
                        present.assert_called()
                    # The same link again selects the tab it opened; no second one.
                    window.select_tab(first)
                    count = len(window.tabs())
                    self.open_links(session_links.link(session))
                    pump_until(lambda: self.selected(window) is tab, timeout=WAIT)
                    self.assertEqual(len(window.tabs()), count)
            send.assert_not_called()
        self.assertEqual(self.runs(), runs)
        self.assertEqual(self.said, [])

    def test_a_link_never_starts_a_run_even_with_a_draft_written(self):
        session, draft = self.stored('chat'), str(uuid.uuid4())
        self.assertTrue(store_reads.keep_draft(self.storage.db.runs, dict(
            id=draft, mode='chat', session_id=session, text='Not to be sent', settings={}, targets=[], revision=1)))
        window = self.make_window()
        before = self.session_runs(session)
        runs = self.runs()
        with patch.object(self.engine, 'send', wraps=self.engine.send) as send, \
                patch.object(self.app, 'activate_action', wraps=self.app.activate_action) as activated:
            self.open_links(session_links.link(session))
            self.assert_shown(window, session, 'chat')
            pump_until(lambda: self.context.services.idle and store_reads.settled(self.storage), timeout=WAIT)
            send.assert_not_called()
        # The handler reaches the one action that shows a session, and nothing else.
        self.assertEqual([call.args[0] for call in activated.call_args_list], ['open-session'])
        self.assertEqual(self.runs(), runs)
        self.assertEqual(self.session_runs(session), before)
        kept = self.storage.db.runs.get_draft_row(draft)
        self.assertEqual((kept['session_id'], kept['text'], kept['revision']), (session, 'Not to be sent', 1))

    def test_a_link_to_a_session_there_is_none_of_says_so_and_opens_nothing(self):
        window = self.make_window()
        tabs = window.tabs()
        with patch.object(window, 'present', wraps=window.present) as present:
            self.open_links(session_links.link(str(uuid.uuid4())))
            pump_until(lambda: self.said == [_('This session does not exist')], timeout=WAIT)
            present.assert_called_once()
        self.assertEqual(window.tabs(), tabs)
        self.assertEqual(window.get_dialogs().get_n_items(), 0)

    def test_a_link_that_names_no_session_is_refused_in_words_and_opens_nothing(self):
        window = self.make_window()
        tabs = window.tabs()
        with patch.object(window, 'open_session') as opened, \
                patch.object(self.app, 'activate_action', wraps=self.app.activate_action) as activated:
            for text in MALFORMED:
                with self.subTest(text=text):
                    self.said.clear()
                    self.app.open_link(text)
                    pump_until(lambda: self.said == [_('This link does not name a session')], timeout=WAIT)
            # Through GApplication's Open too, as the desktop hands a link over.
            self.said.clear()
            self.open_links(f'tureen://session/{SOME_ID}?run=1', f'tureen://history/{SOME_ID}')
            pump_until(lambda: self.said == [_('This link does not name a session')] * 2, timeout=WAIT)
            opened.assert_not_called()
            activated.assert_not_called()
        self.assertEqual(window.tabs(), tabs)
        self.assertEqual(window.get_dialogs().get_n_items(), 0)

    def commands_session(self):
        """A chat a command made (profile `cli`), kept in the activity record; its id."""
        from src.chat_run import send_params
        from src.records import ModelTarget, RequestSettings
        session = self.sent(send_params(RequestSettings(ModelTarget(self.host['id'], None, 'test')),
                                        'A command’s question'), 'cli')
        self.assertEqual(self.engine.get_session({'contextId': session})['origin'], 'cli')
        return session

    def activity_on(self, window, session):
        """The Activity window open on a command's `session`, its page shown; it is closed as the test ends."""
        pump_until(lambda: window.activity is not None, timeout=WAIT)
        activity = window.activity
        self.addCleanup(activity.close)
        pump_until(lambda: activity.page is not None and activity.page.session_id == session
                   and activity.navigation.get_visible_page() is activity.page, timeout=WAIT)
        return activity

    def test_a_link_to_a_command_s_session_opens_it_in_the_activity_window(self):
        session = self.commands_session()
        window = self.make_window()
        tabs = window.tabs()
        self.open_links(session_links.link(session))
        activity = self.activity_on(window, session)
        self.assertEqual(window.tabs(), tabs)
        self.assertEqual(self.said, [])
        # The action open-session, as a notice's open sends it, opens it the same way: the same window and page.
        page = activity.page
        self.app.activate_action('open-session', GLib.Variant('s', session))
        pump_until(lambda: activity.get_visible() and self.context.services.idle, timeout=WAIT)
        self.assertIs(window.activity, activity)
        self.assertIs(activity.page, page)
        self.assertEqual(window.tabs(), tabs)

    # From a cold start: no window yet.

    def test_from_a_cold_start_links_open_once_the_window_is_ready(self):
        sessions = {kind: self.stored(kind) for kind in KINDS}
        runs = self.runs()
        release = threading.Event()
        opening, started = self.opening(release)
        with opening, patch.object(self.engine, 'send', wraps=self.engine.send) as send:
            self.open_links(*(session_links.link(session) for session in sessions.values()),
                            session_links.link(str(uuid.uuid4())), 'tureen://nothing')
            pump_until(started.is_set, timeout=WAIT)
            # Nothing is opened until the main window exists; the start-up window is shown meanwhile.
            self.assertIsNone(self.app.main_window())
            self.assertEqual(len(self.app._pending), len(sessions) + 2)
            release.set()
            pump_until(lambda: self.app.main_window() is not None, timeout=WAIT)
            window = self.app.main_window()
            pump_until(lambda: all(self.tab_of(window, session) for session in sessions.values()), timeout=WAIT)
            for kind, session in sessions.items():
                with self.subTest(kind=kind):
                    window.select_tab(self.tab_of(window, session))
                    self.assert_shown(window, session, kind)
            pump_until(lambda: sorted(self.said) == sorted([_('This session does not exist'),
                                                            _('This link does not name a session')]), timeout=WAIT)
            send.assert_not_called()
        # The window's own first chat, and a tab for each session.
        self.assertEqual(sorted(tab.mode for tab in window.tabs()), sorted(['chat', *KINDS]))
        self.assertEqual(self.app._pending, [])
        self.assertEqual(self.runs(), runs)

    def test_from_a_cold_start_a_link_to_a_command_s_session_opens_the_activity_window(self):
        session = self.commands_session()
        opening, started = self.opening()
        with opening:
            self.open_links(session_links.link(session))
            pump_until(lambda: self.app.main_window() is not None, timeout=WAIT)
        window = self.app.main_window()
        self.activity_on(window, session)
        self.assertEqual(self.said, [])
        self.assertEqual([tab.mode for tab in window.tabs()], ['chat'])
        self.assertIsNone(self.tab_of(window, session))

    def test_a_link_over_the_bus_reaches_the_window(self):
        """GApplication's `Open` on the application's own object, called over the test's bus from another
        connection, as the desktop calls it for a D-Bus activatable application."""
        address = os.environ.get('DBUS_SESSION_BUS_ADDRESS', '')
        connection = self.app.get_dbus_connection()
        if not address or connection is None:
            self.skipTest('no session bus of the test runner')
        # The runner's own bus (dbus-run-session), never the desktop's.
        self.assertFalse(address.startswith('unix:path=/run/user'), address)
        session = self.stored('decision')
        window = self.make_window()
        other = Gio.DBusConnection.new_for_address_sync(
            address, Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION,
            None, None)
        self.addCleanup(other.close_sync, None)
        done = []
        other.call(connection.get_unique_name(), self.app.get_dbus_object_path(), 'org.freedesktop.Application',
                   'Open', GLib.Variant('(asa{sv})', ([session_links.link(session)], {})), None,
                   Gio.DBusCallFlags.NONE, 5000, None, lambda source, result: done.append(source.call_finish(result)))
        pump_until(lambda: bool(done), timeout=WAIT)
        self.assert_shown(window, session, 'decision')


if __name__ == '__main__':
    unittest.main()
