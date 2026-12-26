"""The choice to rebuild a compact from the full history (step 15, WP-343), in the compact's dialog and in a real window over
a real engine, the host's chat scripted: there only where an earlier summary is in force, what the dialog says as it is
switched, the rebuild asked for from a chat's tab and from an agent's, and what the marker and the note then say. Needs a
display."""
from gettext import ngettext
import unittest
from unittest.mock import patch

from gi.repository import Gdk, Gtk

import test_compact_dialog  # its case by the module's name, so that its tests are not run here too
from src.widgets import timeline as tl
from src.widgets.compact_dialog import ACTION, CompactDialog, size_words
from test_agent_view import WAIT, AgentCase
from test_chat_view import answer
from test_compact_tab import FILLED, SAID, ChatCompactCase
from test_ui import pump_until


def requests(count):
    return ngettext('This takes about {0} request to the model.', 'This takes about {0} requests to the model.',
                    count).format(count)


def rebuilt(count):
    return ngettext('It was rebuilt from the full history, in {0} request to the model.',
                    'It was rebuilt from the full history, in {0} requests to the model.', count).format(count)


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class DialogTests(unittest.TestCase):
    FIGURES = {'tokens': 1200, 'older': 100, 'least': 200}
    FULL = {'state': 'ready', 'figures': {'tokens': 1200, 'older': 9000, 'least': 200, 'limit': 4096}, 'requests': 3,
            'attached': True, 'writer': {'hostId': 'h', 'model': 'tiny', 'hostName': 'Cheap'}}

    def test_there_only_with_an_earlier_summary(self):
        dialog = CompactDialog('ready', self.FIGURES, lambda words: None)
        self.assertEqual([each.get_visible() for each in (dialog.again, dialog.explained, dialog.requests)], [False] * 3)

    def test_switched_the_lines_and_compact_go_by_the_other_look(self):
        for chat in (False, True):
            with self.subTest(chat=chat):
                given = []
                dialog = CompactDialog('nothing', self.FIGURES, lambda *said: given.append(said), chat=chat,
                                       rebuild=self.FULL)
                shown = [dialog.line, dialog.files, dialog.writer, dialog.requests]
                self.assertTrue(dialog.again.get_visible() and dialog.explained.get_visible())
                self.assertEqual((dialog.again.get_active(), dialog.get_response_enabled(ACTION),
                                  [each.get_visible() for each in shown]), (False, False, [True, False, False, False]))
                dialog.again.set_active(True)
                self.assertEqual((dialog.get_response_enabled(ACTION), [each.get_visible() for each in shown]),
                                 (True, [False, True, True, True]))
                self.assertEqual((dialog.requests.get_text(), dialog.size.get_text()),
                                 (requests(3), size_words(self.FULL['figures'])))
                dialog.field.get_buffer().set_text(' The keys. ')
                dialog.emit('response', ACTION)
                dialog.again.set_active(False)
                self.assertEqual((dialog.get_response_enabled(ACTION), [each.get_visible() for each in shown]),
                                 (False, [True, False, False, False]))
                dialog.emit('response', ACTION)
                self.assertEqual(given, [('The keys.', True), ('The keys.',)])

    def test_one_request_is_said_so_and_the_choice_makes_the_dialog_no_wider(self):
        dialog = CompactDialog('ready', self.FIGURES, lambda *said: None, rebuild=dict(self.FULL, requests=1))
        dialog.again.set_active(True)
        self.assertEqual(dialog.requests.get_text(), requests(1))

        def least(shown):
            return shown.get_extra_child().measure(Gtk.Orientation.HORIZONTAL, -1).minimum
        self.assertLessEqual(least(dialog), 300)


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class ChatRebuildTests(ChatCompactCase):
    def setUp(self):
        super().setUp()
        self.asked: list = []
        real = self.runtime.engine.compact_session

        def compact_session(params, *args, **kwargs):
            self.asked.append(params)
            return real(params, *args, **kwargs)
        self.enterContext(patch.object(self.runtime.engine, 'compact_session', compact_session))

    def test_a_compacted_chat_is_rebuilt_and_its_marker_says_so(self):
        _window, tab = self.talk()
        dialog = self.dialog(tab)
        self.assertFalse(dialog.again.get_visible())
        dialog.force_close()
        pump_until(lambda: tab.compact_dialog is None, timeout=WAIT)
        self.chat.side_effect = answer('Lost.')
        self.ask(tab)
        self.compacted(tab, 5)
        dialog = self.dialog(tab)
        self.assertTrue(dialog.again.get_visible())
        dialog.again.set_active(True)
        self.assertEqual((dialog.requests.get_text(), dialog.get_response_enabled(ACTION)), (requests(1), True))
        self.chat.side_effect = answer(SAID)
        self.asked.clear()
        dialog.emit('response', ACTION)
        dialog.force_close()
        self.compacted(tab, 6)
        self.assertEqual(self.asked, [{'contextId': tab.session_id, 'rebuild': True}])
        self.assertIn(f'Question 1: {FILLED}'.strip(), self.given()[1]['content'])
        self.assertNotIn('Lost.', self.given()[1]['content'])
        pump_until(lambda: any(rebuilt(1) in row.marker_words.get_text() for _name, row in self.marked(tab)), timeout=WAIT)

    def test_a_rebuild_the_engine_cannot_look_at_is_not_offered(self):
        _window, tab = self.talk()
        self.chat.side_effect = answer(SAID)
        self.ask(tab)
        self.compacted(tab, 5)
        looks = self.runtime.engine.compact_session

        def refusing(params):
            if params.get('rebuild'):
                raise ValueError('No.')
            return looks(params)
        with patch.object(self.runtime.engine, 'compact_session', refusing):
            dialog = self.dialog(tab)
        self.assertFalse(dialog.again.get_visible())
        dialog.force_close()
        pump_until(lambda: tab.compact_dialog is None, timeout=WAIT)


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class AgentRebuildTests(AgentCase):
    worked = test_compact_dialog.CompactTabTests.worked
    dialog = test_compact_dialog.CompactTabTests.dialog
    ask = test_compact_dialog.CompactTabTests.ask

    def notes(self, tab):
        """What the notes of the timeline say, looked up afresh."""
        found = [self.widget(tab, row) for row in self.rows(tab, tl.NOTE)]
        return [note.content.get_text() for note in found if note is not None]

    def test_a_compacted_session_is_rebuilt_and_its_note_says_so(self):
        _window, tab = self.worked()
        self.chat.side_effect = answer('Lost.')
        self.ask(tab)
        pump_until(lambda: self.notes(tab), timeout=WAIT)
        self.settled(tab)
        dialog = self.dialog(tab)
        dialog.again.set_active(True)
        self.assertEqual((dialog.requests.get_text(), dialog.get_response_enabled(ACTION)), (requests(1), True))
        self.chat.side_effect = answer(SAID)
        dialog.field.get_buffer().set_text('The keys.')
        dialog.emit('response', ACTION)
        dialog.force_close()
        pump_until(lambda: any(rebuilt(1) in said for said in self.notes(tab)), timeout=WAIT)
        self.settled(tab)
        system, older = self.chat.call_args.kwargs['messages']
        self.assertIn('The keys.', system['content'])
        self.assertIn('Read them.', older['content'])
        self.assertNotIn('Lost.', older['content'])


if __name__ == '__main__':
    unittest.main()
