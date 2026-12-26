"""Undo of a compact made between runs (step 15, WP-342), in a real window over a real engine, the host's chat scripted: on a
chat's marker and on the note of an agent's timeline, there while the compact can be undone, gone once a message is sent or a
run begins, in this window and in another; pressed, the marker goes and the context estimate is what it was, and the agent's
note says that the compact was undone. Needs a display."""
from gettext import gettext as _
import unittest
from unittest.mock import patch

from gi.repository import Gdk, Gtk

import test_compact_dialog  # its case by the module's name, so that its tests are not run here too
from src.engine import events as ev
from src.engine.errors import UnsupportedOperationError
from src.run_words import undone_words
from src.widgets import timeline as tl
from test_agent_view import WAIT, AgentCase
from test_chat_view import answer
from test_compact_dialog import Held, reading
from test_compact_tab import FILLED, SAID, ChatCompactCase
from test_ui import pump_until

WIDEST = 336  # what the agent tab's narrowest page leaves a row


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class ChatUndoTests(ChatCompactCase):
    def marker(self, tab):
        """The row with the marker, looked up afresh and brought into view, since only rows near what is on screen have a
        widget; None while there is none."""
        if tab._marked is None:
            return None
        row_id = next((each for each in self.shown(tab, tl.USER) if each.startswith(tab._marked[0])), None)
        row = tab.timeline.row_widget(row_id) if row_id is not None else None
        if row is None or row.marker is None or not row.marker.get_visible() or not row.marker.get_mapped():
            if row_id is not None:
                tab.timeline.show_row(row_id)
            return None
        return row

    def press(self, tab):
        pump_until(lambda: self.offered(tab), timeout=WAIT)
        self.click(self.marker(tab).marker_undo)

    def offered(self, tab):
        """Whether the marker is there, and Undo on it."""
        row = self.marker(tab)
        return row is not None and row.marker_undo.get_visible() and row.marker_undo.get_sensitive()

    def withdrawn(self, tab):
        """Whether the marker is there with no Undo."""
        row = self.marker(tab)
        return row is not None and not row.marker_undo.get_visible()

    def made(self, tab, count=5):
        self.chat.side_effect = answer(SAID)
        self.ask(tab)
        self.compacted(tab, count)
        pump_until(lambda: self.offered(tab), timeout=WAIT)

    def second(self, tab):
        """The chat of `tab` opened in another window."""
        window, _first = self.window()
        window.open_session(tab.session_id)
        pump_until(lambda: any(each.strategy.chat_id == tab.session_id for each in window.tabs()), timeout=WAIT)
        other = next(each for each in window.tabs() if each.strategy.chat_id == tab.session_id)
        self.tabs.append(other)
        pump_until(lambda: other.timeline.complete and not other.loading, timeout=WAIT)
        self.settled(other)
        return other

    def test_undone_the_marker_goes_and_the_estimate_is_what_it_was(self):
        _window, tab = self.talk()
        tab.context_expander.set_expanded(True)
        whole = 8 * len(f'Question 1: {FILLED}') // 4  # four questions and answers, about as long
        pump_until(lambda: (self.tokens(tab) or 0) > whole - 100, timeout=WAIT)  # the last answer counted in
        before = self.tokens(tab)
        self.made(tab)
        pump_until(lambda: (self.tokens(tab) or before) < before // 2, timeout=WAIT)
        row = self.marker(tab)
        # On a line of its own, no wider than its word.
        self.assertIs(row.marker_undo.get_parent(), row.marker)
        self.assertEqual((row.marker_undo.get_label(), row.marker_undo.get_halign()), (_('Undo'), Gtk.Align.START))
        calls = self.chat.call_count
        self.click(row.marker_undo)
        pump_until(lambda: tab._marked is None and not self.marked(tab), timeout=WAIT)
        pump_until(lambda: self.tokens(tab) == before, timeout=WAIT)
        self.settled(tab)
        self.assertEqual((len(self.tasks(tab)), self.chat.call_count), (6, calls))  # a run of its own, no model asked
        self.assertIsNone(tab.compact_undo.offer)
        self.assertEqual(len(self.shown(tab, tl.USER)), 4)
        self.assertEqual(self.shown(tab, tl.NOTE) + self.shown(tab, tl.STEP), [])  # nothing of either run is drawn
        # The next message is sent the whole chat, and it may be compacted again.
        self.chat.side_effect = answer('Next.')
        self.send(tab, 'And next?')
        self.replied(tab, 'Next.')
        self.settled(tab)
        self.assertEqual(len(self.chat.call_args.kwargs['messages']), 9)
        self.assertNotIn(SAID, str(self.chat.call_args.kwargs['messages']))
        self.made(tab, 8)

    def test_it_goes_once_a_message_is_sent_and_the_marker_stays(self):
        _window, tab = self.talk()
        self.made(tab)
        held = Held(answer('Next.'))
        self.chat.side_effect = held
        self.send(tab, 'And next?')
        self.assertTrue(held.reached.wait(WAIT))
        pump_until(lambda: tab.request is not None and self.withdrawn(tab), timeout=WAIT)
        held.release.set()
        self.settled(tab)
        pump_until(lambda: self.withdrawn(tab), timeout=WAIT)

    def test_it_goes_in_another_window_and_there_the_marker_goes_once_undone(self):
        _window, tab = self.talk()
        self.made(tab)
        other = self.second(tab)
        pump_until(lambda: self.offered(other), timeout=WAIT)
        self.press(tab)
        pump_until(lambda: tab._marked is None and other._marked is None and not self.marked(other), timeout=WAIT)
        self.made(tab, 7)
        third = self.second(tab)
        pump_until(lambda: self.offered(third), timeout=WAIT)
        self.chat.side_effect = answer('Next.')
        self.send(tab, 'And next?')
        pump_until(lambda: self.withdrawn(third) and self.withdrawn(tab), timeout=WAIT)
        self.settled(tab)

    def test_a_refusal_is_said_and_nothing_changes(self):
        window, tab = self.talk()
        self.made(tab)
        said = self.toasts(window)
        with patch.object(self.runtime.engine, 'undo_compact', side_effect=UnsupportedOperationError('No.')):
            self.press(tab)
            pump_until(lambda: said, timeout=WAIT)
        self.assertEqual(said, [_('The compact was not undone: {0}').format('No.')])
        pump_until(lambda: self.offered(tab), timeout=WAIT)
        self.assertEqual(len(self.tasks(tab)), 5)


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class AgentUndoTests(AgentCase):
    worked = test_compact_dialog.CompactTabTests.worked
    dialog = test_compact_dialog.CompactTabTests.dialog
    ask = test_compact_dialog.CompactTabTests.ask

    def note(self, tab):
        """The widget of the last summary's note, looked up afresh."""
        rows = [row for row in self.rows(tab, tl.NOTE) if row.fields.get('name') == ev.SUMMARY]
        return self.widget(tab, rows[-1]) if rows else None

    def made(self, tab):
        self.chat.side_effect = answer(SAID)
        self.ask(tab)
        pump_until(lambda: self.offered(tab), timeout=WAIT)
        self.settled(tab)

    def offered(self, tab):
        note = self.note(tab)
        return note is not None and note.undo.get_visible() and note.undo.get_sensitive()

    def test_undone_its_note_says_so_and_stays(self):
        _window, tab = self.worked()
        last = tab._newest()
        self.made(tab)
        note, calls = self.note(tab), self.chat.call_count
        self.assertFalse(note.undone.get_visible())
        self.assertIs(note.undo.get_parent(), note)
        self.click(note.undo)
        pump_until(lambda: self.note(tab).undone.get_visible() and not self.note(tab).undo.get_visible(), timeout=WAIT)
        self.settled(tab)
        note = self.note(tab)
        self.assertEqual((note.undone.get_text(), note.title.get_text()), (undone_words(), _('Earlier work compacted')))
        self.assertLessEqual(note.measure(Gtk.Orientation.HORIZONTAL, -1).minimum, WIDEST)
        self.assertEqual(self.chat.call_count, calls)
        self.assertFalse([row for row in self.rows(tab, tl.NOTE) if row.fields.get('name') == ev.COMPACT_UNDONE])
        self.assertIs(tab._newest(), last)  # as the compact, no run of the agent's
        self.assertEqual(tab.progress.get_text(), _('Complete'))
        # The next run is sent the earlier work, and the note still says it.
        self.begin(tab, 'And next?', answer('Next.'))
        pump_until(lambda: tab._newest() is not last, timeout=WAIT)
        self.settled(tab)
        self.assertNotIn(SAID, str(self.chat.call_args.kwargs['messages']))
        self.assertIn('Read a: ', str(self.chat.call_args.kwargs['messages']))
        self.assertTrue(self.note(tab).undone.get_visible())

    def test_it_goes_once_a_run_begins_here_and_in_another_window(self):
        window, tab = self.worked()
        self.made(tab)
        another, _first = self.window()
        other = self.reopen(another, tab.strategy.chat_id)
        pump_until(lambda: self.offered(other), timeout=WAIT)
        self.begin(tab, 'And next?', answer('Next.'))
        pump_until(lambda: not self.note(tab).undo.get_visible() and not self.note(other).undo.get_visible(), timeout=WAIT)
        self.settled(tab)
        self.assertFalse(self.note(tab).undone.get_visible())

    def test_one_made_during_a_run_has_none(self):
        _window, tab = self.worked()
        held = Held(reading('d'))
        self.begin(tab, 'Again.', held, answer(SAID), answer('End.'))
        self.assertTrue(held.reached.wait(WAIT))
        self.ask(tab)
        held.release.set()
        pump_until(lambda: self.note(tab) is not None, timeout=WAIT)
        self.settled(tab)
        self.assertFalse(self.note(tab).undo.get_visible())


if __name__ == '__main__':
    unittest.main()
