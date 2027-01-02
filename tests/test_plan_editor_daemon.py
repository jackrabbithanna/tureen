"""A text of a project's plan that is not saved, and the daemon (step 25, WP-471a): typed while there is no connection it is kept as soon as there is one, by a daemon started anew; after Tureen was quit and
started again the plan's window says that it is there, and the editor goes on with it; and a quit with no connection waits for it as for a draft. The application as it ships, over `daemon_child.py`, as
`test_window_daemon` starts it. Needs a display."""
import unittest
from unittest.mock import patch

from gi.repository import Gdk

from src import window_link
from test_daemon import gone, signal_exactly
from test_ui import pump_until
from test_window_daemon import WAIT, DaemonCase, setUpModule, tearDownModule  # noqa: F401


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class PlanTextDaemonTests(DaemonCase):
    def made(self, window):
        """A plan of a new project, with one version."""
        engine = window.context.engine
        project = engine.put_project({'name': 'Heron'})['project']['id']
        plan = engine.put_project_plan({'projectId': project, 'name': 'One'})['plan']['id']
        engine.write_plan_version({'id': plan, 'text': 'One.', 'from': None})
        return plan

    def shows(self, window, plan):
        shown = window.show_plan(plan)
        pump_until(lambda: shown.get_mapped() and shown.still() and shown.drawn == (1, None), timeout=WAIT)
        return shown

    def edits(self, shown):
        shown.edit()
        pump_until(lambda: shown.editor is not None and shown.editor.still, timeout=WAIT)
        return shown.editor

    def types(self, editor, text):
        buffer = editor.view.get_buffer()
        buffer.insert(buffer.get_end_iter(), text)

    def test_what_is_typed_with_no_connection_is_kept_by_the_next_daemon_and_there_after_a_restart(self):
        window = self.window(self.start())
        plan, first = self.made(window), self.daemon_pid(window)
        shown = self.shows(window, plan)
        editor = self.edits(shown)
        self.types(editor, ' Before.')
        pump_until(lambda: editor.still, timeout=WAIT)
        with patch.object(window_link, 'ATTEMPTS', (2.5, 0.5, 1.0)):
            self.assertTrue(signal_exactly(first, self.base))
            pump_until(lambda: window.link.banner.get_revealed(), timeout=WAIT)
            self.types(editor, ' Meanwhile.')
            pump_until(lambda: editor.keeping.failing, timeout=WAIT)
            self.assertTrue(editor.keeping.dirty)
        pump_until(lambda: not window.link.banner.get_revealed(), timeout=WAIT)
        self.assertTrue(gone(first))
        pump_until(lambda: editor.still and not editor.keeping.failing, timeout=WAIT)
        self.assertEqual(window.context.engine.project_plan_text({'id': plan})['text'], 'One. Before. Meanwhile.')
        self.assertIsNone(window.get_visible_dialog())  # no save error was said for it
        self.types(editor, ' At last.')
        self.quit_now(window)  # which waits for what was typed a moment ago
        window = self.window(self.start())
        shown = self.shows(window, plan)
        pump_until(shown.unsaved_line.get_mapped, timeout=WAIT)
        editor = self.edits(shown)
        self.assertEqual((editor.text(), editor.made_from), ('One. Before. Meanwhile. At last.', 1))
        editor.press_save()
        pump_until(lambda: shown.editor is None and shown.drawn == (2, None) and shown.still(), timeout=WAIT)
        self.assertFalse(shown.unsaved_line.get_visible())
        self.quit_now(window)

    def test_a_quit_with_no_connection_waits_for_it(self):
        presented = self.presenting()
        window = self.window(self.start())
        plan, first = self.made(window), self.daemon_pid(window)
        editor = self.edits(self.shows(window, plan))
        with patch.object(window_link, 'ATTEMPTS', (WAIT,)):
            self.assertTrue(signal_exactly(first, self.base))
            pump_until(lambda: window.link.lost is not None, timeout=WAIT)
            self.types(editor, ' Not yet kept.')
            window.request_shutdown()
            pump_until(lambda: presented, timeout=WAIT)
            asked, = presented
            self.assertEqual(asked.get_heading(), 'Changes could not be saved')
            self.assertFalse(window._allow_close)
            asked.emit('response', 'retry')
            pump_until(lambda: window._allow_close, timeout=WAIT)
        window = self.window(self.start())
        self.assertEqual(window.context.engine.project_plan_text({'id': plan})['text'], 'One. Not yet kept.')
        self.quit_now(window)


if __name__ == '__main__':
    unittest.main()
