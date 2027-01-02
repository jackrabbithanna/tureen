"""Application actions: what a desktop action, notification or D-Bus call opens in the window."""
import configparser
import tempfile
import threading
import unittest
import uuid
from contextlib import ExitStack
from unittest.mock import patch

from gi.repository import Gdk, Gio, GLib

from pathlib import Path

from src import startup
from src.main import DESKTOP_ACTIONS, QUICK_ASK, TureenApplication
from src.widgets.project_windows import GIVEN
from src.runtime import Runtime
from src.window import TureenWindow
from provider_fixture import provider_patch
from test_decision_view import ANSWER, QUESTIONS
from test_ui import pump_until
import store_reads

NEW_TABS = {'new_tab': 'generate', 'new_chat_tab': 'chat', 'new_comparison': 'comparison',
            'new_model_conversation': 'conversation', 'new_decision': 'decision', 'new_image': 'image',
            'new_agent': 'agent'}
# The desktop file's actions, by the names it gives them (`main.DESKTOP_ACTIONS`).
DESKTOP = {'new-chat': 'chat', 'new-decision': 'decision', 'new-image': 'image', 'new-agent': 'agent'}
# The desktop file's actions that open no tab: Quick Ask (WP-210), quick ask's own action.
DESKTOP_OTHERS = ('quick-ask',)
DESKTOP_FILE = Path(__file__).resolve().parents[1] / 'data' / 'io.github.jackrabbithanna.Tureen.desktop.in'
# The preset whose default an agent tab's tools are, by the action that opens it: one kind of agent, the New
# Agent's (WP-268).
PRESETS = {'new_agent': 'agent', 'new-agent': 'agent'}


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK smoke tests require a display')
class AppActionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.runtime = Runtime(self.temp.name).start()
        self.context = self.runtime.context
        self.storage = self.context.storage
        self.stack = ExitStack()
        for name, value in [('list_models', ['test']), ('show_model', {'capabilities': ['completion']}),
                            ('list_decision_models', []), ('list_image_models', [])]:
            self.stack.enter_context(provider_patch(name, return_value=value))
        self.app = TureenApplication('0.0.0')
        # Its own name, so that the test never reaches a running Tureen.
        self.app.set_application_id('io.github.jackrabbithanna.Tureen.Test' + uuid.uuid4().hex)
        self.app.set_flags(Gio.ApplicationFlags.NON_UNIQUE)
        self.app.register(None)
        self.addCleanup(self.close)

    def close(self):
        window = self.app.main_window()
        tabs = window.tabs() if window else []
        for tab in tabs:
            tab.draft.close(discard=True)
            tab.chat_input.cancel_fetches()
            if hasattr(tab, 'picker'):
                tab.picker.input.cancel_fetches()
        pump_until(lambda: self.context.services.idle and all(t.request is None for t in tabs))
        pump_until(lambda: store_reads.settled(self.storage) and not self.storage.pending_callbacks)
        self.runtime.stop()
        for window in self.app.get_windows():
            window.destroy()
        self.stack.close()
        self.temp.cleanup()

    def make_window(self):
        window = TureenWindow(application=self.app, context=self.runtime.window_context())
        pump_until(lambda: self.context.services.idle)
        return window

    def selected(self, window):
        page = window.visible_section().tab_view.get_selected_page()
        return page.get_child() if page else None

    def stored_chat(self):
        """A chat session stored through the engine, as a tab would have sent it; its id."""
        from src.chat_run import send_params
        from src.engine import records as rec
        from src.records import ModelTarget, RequestSettings
        host = self.storage.get_all_hosts()[0]
        engine = self.runtime.engine
        with provider_patch('chat', return_value=iter([{'message': {'content': 'Stored answer'}, 'done': True}])):
            task = engine.send(send_params(RequestSettings(ModelTarget(host['id'], None, 'test')), 'Stored question'))
            pump_until(lambda: engine.get_task({'id': task['id']})['status']['state'] in rec.TERMINAL)
        return task['contextId']

    def stored_decision(self):
        """A decision session stored through the engine, as a tab would have sent it; its id."""
        from src.decision_run import send_params
        from src.engine import records as rec
        from src.records import DecisionSettings
        host = self.storage.get_all_hosts()[0]
        settings = DecisionSettings.from_stored(dict(questions=QUESTIONS, target=dict(host_id=host['id'], model='seeing')))
        engine = self.runtime.engine
        with provider_patch('decide', return_value=ANSWER):
            task = engine.send(send_params(settings, 'A message.', context_id='decided'))
            pump_until(lambda: engine.get_task({'id': task['id']})['status']['state'] in rec.TERMINAL)
        return 'decided'

    def open_session(self, window, chat_id):
        self.app.activate_action('open-session', GLib.Variant('s', chat_id))
        pump_until(lambda: self.context.services.idle)
        # The read hands the session back on the main loop before the worker counts as idle.
        pump_until(lambda: True)
        return [tab for tab in window.tabs() if getattr(tab.strategy, 'chat_id', None) == chat_id]

    def test_only_actions_that_open_things_are_on_the_application(self):
        # Adw.Application adds 'shortcuts', for the shortcuts dialog in the app's resources.
        self.assertEqual(set(self.app.list_actions()),
                         {'quit', 'about', 'shortcuts', 'open-session', 'quick-ask', *GIVEN, *NEW_TABS, *DESKTOP})
        for name in [*NEW_TABS, *DESKTOP, 'quick-ask']:
            self.assertIsNone(self.app.lookup_action(name).get_parameter_type(), name)
        self.assertEqual(self.app.lookup_action('open-session').get_parameter_type().dup_string(), 's')
        self.assertEqual({name: self.app.lookup_action(name).get_parameter_type().dup_string() for name in GIVEN}, GIVEN)

    def test_every_desktop_action_is_an_application_action(self):
        entry = configparser.ConfigParser(interpolation=None, delimiters=('=',))
        entry.optionxform = str
        entry.read(DESKTOP_FILE, encoding='utf-8')
        listed = [name for name in entry['Desktop Entry']['Actions'].split(';') if name]
        self.assertEqual(listed, [*DESKTOP, *DESKTOP_OTHERS])
        self.assertEqual(sorted(DESKTOP), sorted(DESKTOP_ACTIONS))
        self.assertEqual(DESKTOP_OTHERS, (QUICK_ASK,))
        for name in listed:
            self.assertIsNotNone(self.app.lookup_action(name), name)

    def test_each_new_tab_action_presents_the_window_and_opens_its_kind(self):
        window = self.make_window()
        for name, mode in [*NEW_TABS.items(), *DESKTOP.items()]:
            with self.subTest(action=name), patch.object(window, 'present', wraps=window.present) as present:
                count = len(window.tabs())
                self.app.activate_action(name, None)
                present.assert_called_once()
                self.assertEqual(len(window.tabs()), count + 1)
                self.assertEqual(self.selected(window).mode, mode)
                if name in PRESETS:
                    self.assertEqual(self.selected(window)._kind, PRESETS[name])

    def test_the_desktop_s_new_agent_opens_the_agent_preset_and_starts_nothing(self):
        window = self.make_window()
        with patch.object(self.runtime.engine, 'send', wraps=self.runtime.engine.send) as send:
            self.app.activate_action('new-agent', None)
            pump_until(lambda: self.selected(window).mode == 'agent' and self.selected(window)._kind == 'agent')
            tab = self.selected(window)
            pump_until(lambda: self.context.services.idle)
            send.assert_not_called()
        self.assertIsNone(tab.request)
        self.assertEqual(self.runtime.engine.list_tasks({'pageSize': 100})['tasks'], [])

    def test_open_session_opens_a_stored_session_of_any_kind_once(self):
        window = self.make_window()
        first = self.selected(window)
        for chat_id, mode in [(self.stored_chat(), 'chat'), (self.stored_decision(), 'decision')]:
            with self.subTest(mode=mode):
                with patch.object(window, 'present', wraps=window.present) as present:
                    opened = self.open_session(window, chat_id)
                    present.assert_called_once()
                self.assertEqual(len(opened), 1)
                self.assertEqual(opened[0].mode, mode)
                self.assertIs(self.selected(window), opened[0])
                window.select_tab(first)
                count = len(window.tabs())
                self.assertEqual(self.open_session(window, chat_id), opened)
                self.assertEqual(len(window.tabs()), count)
                self.assertIs(self.selected(window), opened[0])
        self.assertEqual(self.selected(window).strategy.chat_id, 'decided')

    def test_an_unknown_session_presents_the_window_and_does_nothing_else(self):
        window = self.make_window()
        tab = self.selected(window)
        with patch.object(window, 'present', wraps=window.present) as present:
            self.assertEqual(self.open_session(window, 'missing'), [])
            present.assert_called_once()
        self.assertEqual(window.tabs(), [tab])
        self.assertEqual(window.get_dialogs().get_n_items(), 0)

    def test_actions_are_ignored_while_the_window_shuts_down(self):
        window = self.make_window()
        count = len(window.tabs())
        with patch.object(window, '_shutting_down', True), patch.object(window, 'present') as present:
            self.app.activate_action('new_decision', None)
            self.open_session(window, self.stored_chat())
            present.assert_not_called()
        self.assertEqual(len(window.tabs()), count)
        self.assertEqual(self.app._pending, [])

    def opening(self, release=None, error=None):
        """Stands in for attaching to the daemon, which the start-up window does on its thread: the window is
        given this test's engine, in process."""
        started = threading.Event()
        def open_context():
            started.set()
            if release is not None:
                release.wait(4)
            if error is not None:
                raise error
            return self.runtime.window_context()
        return patch.object(self.app, 'open_context', open_context), started

    def test_with_no_window_the_actions_wait_for_it_and_run_in_order(self):
        chat_id = self.stored_chat()
        release = threading.Event()
        opening, started = self.opening(release)
        with opening:
            self.app.activate_action('new_image', None)
            pump_until(started.is_set)
            starting, = self.app.get_windows()
            self.assertIsInstance(starting, startup.StartupWindow)
            self.app.activate_action('new_decision', None)
            self.app.activate_action('open-session', GLib.Variant('s', chat_id))
            # One start-up window, and nothing done until the main window exists.
            self.assertEqual(self.app.get_windows(), [starting])
            self.assertEqual([entry[0] for entry in self.app._pending], ['new_image', 'new_decision', 'open-session'])
            release.set()
            pump_until(lambda: self.app.main_window() is not None and starting not in self.app.get_windows())
        window = self.app.main_window()
        pump_until(lambda: any(getattr(t.strategy, 'chat_id', None) == chat_id for t in window.tabs()))
        modes = [tab.mode for tab in window.tabs()]
        self.assertEqual(sorted(modes), ['chat', 'chat', 'decision', 'image'])
        self.assertEqual(self.selected(window).strategy.chat_id, chat_id)
        self.assertEqual(self.app._pending, [])

    def test_a_new_tab_action_starts_the_app_when_nothing_is_open(self):
        opening, started = self.opening()
        with opening:
            self.app.activate_action('new_decision', None)
            pump_until(lambda: self.app.main_window() is not None)
        window = self.app.main_window()
        self.assertEqual(self.selected(window).mode, 'decision')
        self.assertEqual(self.app._pending, [])
        # The window was handed the context the start-up window made.
        self.assertIs(window.context, self.runtime.window_context())

    def test_a_new_chat_asked_for_with_nothing_open_is_the_chat_the_window_starts_with(self):
        opening, started = self.opening()
        with opening:
            self.app.activate_action('new_chat_tab', None)
            pump_until(lambda: self.app.main_window() is not None)
        self.assertEqual([tab.mode for tab in self.app.main_window().tabs()], ['chat'])
        self.assertEqual(self.app._pending, [])

    def test_the_desktop_s_new_chat_with_nothing_open_is_the_chat_the_window_starts_with(self):
        opening, started = self.opening()
        with opening:
            self.app.activate_action('new-chat', None)
            pump_until(lambda: self.app.main_window() is not None)
        self.assertEqual([tab.mode for tab in self.app.main_window().tabs()], ['chat'])
        self.assertEqual(self.app._pending, [])

    def test_the_desktop_s_new_agent_with_nothing_open_opens_the_agent_preset_and_starts_nothing(self):
        opening, started = self.opening()
        with opening, patch.object(self.runtime.engine, 'send', wraps=self.runtime.engine.send) as send:
            self.app.activate_action('new-agent', None)
            pump_until(lambda: self.app.main_window() is not None and self.selected(self.app.main_window()) is not None
                       and self.selected(self.app.main_window()).mode == 'agent')
            window = self.app.main_window()
            tab = self.selected(window)
            pump_until(lambda: self.context.services.idle)
            send.assert_not_called()
        self.assertEqual(tab._kind, 'agent')  # the New Agent's default (WP-268)
        self.assertEqual(sorted(t.mode for t in window.tabs()), ['agent', 'chat'])
        self.assertIsNone(tab.request)
        self.assertEqual(self.runtime.engine.list_tasks({'pageSize': 100})['tasks'], [])
        self.assertEqual(self.app._pending, [])

    def test_a_failed_start_drops_the_waiting_actions(self):
        opening, started = self.opening(error=RuntimeError('cannot open'))
        with opening:
            self.app.activate_action('new_decision', None)
            starting, = self.app.get_windows()
            pump_until(lambda: started.is_set() and not starting.busy)
        self.assertTrue(starting.retry.get_visible())
        self.assertEqual(self.app._pending, [])
        opening, started = self.opening()
        with opening:
            starting.retry.emit('clicked')
            pump_until(lambda: self.app.main_window() is not None)
        self.assertEqual([tab.mode for tab in self.app.main_window().tabs()], ['chat'])

    def test_closing_the_start_up_window_drops_the_waiting_actions(self):
        other = tempfile.TemporaryDirectory()
        self.addCleanup(other.cleanup)
        release = threading.Event()
        opened = []
        def open_context():
            release.wait(4)
            opened.append(Runtime(other.name).start())
            return opened[-1].window_context()
        with patch.object(self.app, 'open_context', open_context):
            self.app.activate_action('new_decision', None)
            starting, = self.app.get_windows()
            # Closed at once, while it attaches: what it was opened for is dropped.
            starting.close()
            pump_until(lambda: not self.app.get_windows())
            self.assertEqual(self.app._pending, [])
            release.set()
            # The context made after all is let go of as it comes.
            pump_until(lambda: bool(opened) and opened[0].stopped)
        self.assertIsNone(self.app.main_window())


if __name__ == '__main__':
    unittest.main()
