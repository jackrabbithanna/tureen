from contextlib import ExitStack
import tempfile
import unittest
from unittest.mock import Mock, patch

from gi.repository import Gdk, Gio
from provider_fixture import provider_patch
from src import window_state
from src.runtime import Runtime
from src.window import TureenWindow
from test_ui import pump_until


@unittest.skipUnless(Gdk.Display.get_default(), 'Window tests require a display')
class WindowStateTests(unittest.TestCase):
    def setUp(self):
        # Never the user's dconf: every value a window saves here stays in this process.
        self.assertEqual(Gio.SettingsBackend.get_default().__gtype__.name, 'GMemorySettingsBackend')
        self.settings = window_state.window_settings()
        self.assertIsNotNone(self.settings, 'tests/run.py points GSETTINGS_SCHEMA_DIR at the compiled schema')
        self.temp = tempfile.TemporaryDirectory()
        self.runtime = Runtime(self.temp.name).start()
        self.context = self.runtime.context
        self.stack = ExitStack()
        self.stack.enter_context(provider_patch('list_models', return_value=['test']))
        self.stack.enter_context(provider_patch('show_model', return_value={'capabilities': ['completion']}))
        self.windows = []

    def tearDown(self):
        for window in self.windows:
            for tab in window.tabs():
                tab.draft.close(discard=True)
                tab.chat_input.cancel_fetches()
        pump_until(lambda: self.context.services.idle and self.context.storage.writer.idle)
        self.runtime.stop()
        for window in self.windows:
            window.destroy()
        for key in self.settings.props.settings_schema.list_keys():
            self.settings.reset(key)
        self.stack.close()
        self.temp.cleanup()

    def make_window(self):
        window = TureenWindow(context=self.runtime.window_context())
        self.windows.append(window)
        pump_until(lambda: self.context.services.idle)
        return window

    def close(self, window):
        """The window gone, as after a quit; what it saved stays in this process's settings."""
        for tab in window.tabs():
            tab.draft.close(discard=True)
            tab.chat_input.cancel_fetches()
        self.windows.remove(window)
        window.destroy()

    def shown(self, window):
        return [section.split_view.get_show_sidebar() for section in window.sections.values()]

    def collapse(self, window, collapsed):
        # What the window's breakpoint does when the window is narrower than it.
        for section in window.sections.values():
            section.split_view.set_collapsed(collapsed)

    def saved(self):
        values = {key: self.settings.get_user_value(key) for key in self.settings.props.settings_schema.list_keys()}
        return {key: None if value is None else value.unpack() for key, value in values.items()}

    def test_a_first_start_opens_at_the_default_size_with_the_sidebars_shown(self):
        window = self.make_window()
        self.assertEqual(window.get_default_size(), (900, 800))
        self.assertFalse(window.is_maximized())
        self.assertEqual(self.shown(window), [True, True, True, True])
        self.assertEqual(set(self.saved().values()), {None})

    def test_size_and_a_hidden_sidebar_are_restored_in_the_next_window(self):
        window = self.make_window()
        window.set_default_size(1100, 650)
        window.lookup_action('toggle_sidebar').activate(None)
        # The four sections' sidebars are one: hidden in one, hidden in all.
        self.assertEqual(self.shown(window), [False, False, False, False])
        self.assertEqual(self.saved(), {'window-width': 1100, 'window-height': 650, 'window-maximized': None,
                                        'sidebar-shown': False, 'side-pane-shown': None, 'side-pane-width': None,
                                        'folded-projects': None})
        self.close(window)
        window = self.make_window()
        self.assertEqual(window.get_default_size(), (1100, 650))
        self.assertEqual(self.shown(window), [False, False, False, False])
        window.sections['images'].split_view.set_show_sidebar(True)
        self.assertEqual(self.shown(window), [True, True, True, True])
        self.assertTrue(self.settings.get_boolean('sidebar-shown'))

    def test_folded_groups_are_kept_by_section_without_the_projects_that_are_gone_and_no_more_than_the_most(self):
        for settings in (self.settings, None):  # and with no schema, while the window is there
            with self.subTest(settings=settings):
                folds = window_state.Folds(settings)
                folds.fold('chats', 'one', True, ['one', 'two'])
                folds.fold('agents', 'one', True, ['one', 'two'])
                folds.fold('chats', 'two', True, ['one', 'two'])
                again = window_state.Folds(settings) if settings is not None else folds
                self.assertEqual([again.folded(section) for section in ('chats', 'agents', 'images')],
                                 [{'one', 'two'}, {'one'}, set()])
                again.fold('chats', 'one', False, ['one', 'two'])
                self.assertEqual([again.folded(section) for section in ('chats', 'agents')], [{'two'}, {'one'}])
                again.fold('images', 'two', True, ['two'])  # the project one is gone
                self.assertEqual(again._read(), ['chats:two', 'images:two'])
                with patch.object(window_state, 'MOST_FOLDS', 2):
                    again.fold('decisions', 'two', True, ['two'])
                self.assertEqual(again._read(), ['images:two', 'decisions:two'])

    def test_a_maximized_window_keeps_its_normal_size(self):
        # Asked of a window not yet shown, so the answer is GTK's own: a display with no window manager (the
        # test server's) never maximizes a window it shows.
        window = self.make_window()
        window.set_default_size(1100, 650)
        window.maximize()
        self.assertTrue(window.is_maximized())
        self.assertTrue(self.settings.get_boolean('window-maximized'))
        self.assertEqual((self.settings.get_int('window-width'), self.settings.get_int('window-height')), (1100, 650))
        self.close(window)
        window = self.make_window()
        self.assertEqual(window.get_default_size(), (1100, 650))
        self.assertTrue(window.is_maximized())
        window.unmaximize()
        self.assertFalse(window.is_maximized())
        self.assertFalse(self.settings.get_boolean('window-maximized'))
        self.assertEqual(window.get_default_size(), (1100, 650))

    def test_a_narrow_window_hiding_the_sidebar_is_not_saved_as_hidden(self):
        window = self.make_window()
        self.collapse(window, True)
        self.assertEqual(self.shown(window), [False, False, False, False])
        # Opened over the tabs and closed again, for the moment.
        window.lookup_action('toggle_sidebar').activate(None)
        self.assertTrue(window.split_view.get_show_sidebar())
        window.lookup_action('toggle_sidebar').activate(None)
        self.assertIsNone(self.settings.get_user_value('sidebar-shown'))
        self.collapse(window, False)
        self.assertEqual(self.shown(window), [True, True, True, True])
        # Hidden by the user while wide, it stays hidden when the window widens again after narrowing.
        window.lookup_action('toggle_sidebar').activate(None)
        self.collapse(window, True)
        window.lookup_action('toggle_sidebar').activate(None)
        self.collapse(window, False)
        self.assertEqual(self.shown(window), [False, False, False, False])
        self.assertFalse(self.settings.get_boolean('sidebar-shown'))

    def test_without_the_schema_the_window_opens_at_its_defaults_and_saves_nothing(self):
        self.assertIsNone(window_state.window_settings(Mock(lookup=Mock(return_value=None))))
        with patch.object(Gio.SettingsSchemaSource, 'get_default', return_value=None), \
                self.assertLogs('src.window_state', 'WARNING') as logged:
            window = self.make_window()
        self.assertEqual(len(logged.output), 1)
        self.assertIsNone(window.settings)
        self.assertEqual(window.get_default_size(), (900, 800))
        self.assertEqual(self.shown(window), [True, True, True, True])
        window.set_default_size(1100, 650)
        window.lookup_action('toggle_sidebar').activate(None)
        self.assertEqual(self.shown(window), [False, False, False, False])
        self.assertEqual(set(self.saved().values()), {None})


if __name__ == '__main__':
    unittest.main()
