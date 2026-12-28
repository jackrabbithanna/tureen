"""A chat compacted from its tab (step 15, WP-338), in a real window over a real engine, the host's chat scripted: where
Compact… can be pressed and what its dialog says, the compact followed, stopped and failed, the marker above the first
turn kept word for word and the summary it opens to, the context estimate that falls, an edit that takes the marker away;
and a turn refused as too long, compacted and asked again from its notice. Needs a display."""
from gettext import gettext as _
import re
import threading
import unittest
from unittest.mock import patch

from gi.repository import Gdk, Gtk

from src.engine import records as rec
from src.engine.errors import UnsupportedOperationError
from src.providers import ProviderError
from src.widgets import timeline as tl
from src.widgets.answering import compacting
from src.widgets.compact_dialog import ACTION, CompactDialog
from test_chat_view import GIF, WAIT, ViewCase, answer, find, script, silent, texts
from test_compact_dialog import Held
from test_ui import pump_until, shown_row

SAID = 'What the user wants: <b>answers</b>.\nFacts: the door is blue.'
FILLED = 'lorem ipsum ' * 160
REFUSED = "This model's maximum context length is 4096 tokens. However, you requested 9000 tokens"


def refusing(**kwargs):
    raise ProviderError(REFUSED, 400, 'status')
    yield


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class DialogTests(unittest.TestCase):
    FIGURES = {'tokens': 1200, 'older': 900, 'least': 200}

    def dialog(self, state='ready', **given):
        return CompactDialog(state, self.FIGURES, lambda words: None, chat=True, **given)

    def test_a_chat_s_words_and_the_line_on_pictures_and_pdfs(self):
        dialog = self.dialog()
        self.assertEqual(dialog.get_heading(), _('Compact This Chat?'))
        self.assertEqual((dialog.files.get_visible(), dialog.line.get_visible()), (False, False))
        dialog = self.dialog(attached=True)
        self.assertTrue(dialog.files.get_visible())
        self.assertEqual(dialog.files.get_text(), _('Pictures, PDFs and attached texts in the older part are no longer sent to the model.'))
        dialog = self.dialog('nothing', attached=True)
        self.assertEqual((dialog.files.get_visible(), dialog.get_response_enabled(ACTION)), (False, False))
        self.assertEqual(dialog.line.get_text(), _('There is too little in the earlier messages to compact.'))


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class ChatCompactCase(ViewCase):

    def click(self, button):
        """As `ViewCase.click`; one that never comes on screen says where the conversation stands, which a timeout on
        CI's display did not (2026-12-27: a refused turn's notice in a row that was not mapped)."""
        try:
            super().click(button)
        except AssertionError as error:
            raise AssertionError(f'{error}; {self.where(button)}') from None

    @staticmethod
    def where(button) -> str:
        try:
            tab = button
            while tab is not None and not (hasattr(tab, 'timeline') and hasattr(tab, 'editor')):  # a row has a timeline too
                tab = tab.get_parent()
            if tab is None:
                return 'the button is in no tab'
            line, editor, root = tab.timeline, tab.editor, tab.get_root()
            adjustment = line.scrolled.get_vadjustment()
            count = line.shown.get_n_items()
            slots = [line._bound.get(line.shown.get_item(index)) for index in range(count)]
            return (f'following {line.following}, going {bool(line._end_tick)}, wanted {line._end_wanted}, '
                    f'at end {line.at_end()}, value {adjustment.get_value():.0f} page {adjustment.get_page_size():.0f} '
                    f'upper {adjustment.get_upper():.0f}, rows {count}, '
                    f'bound {[index for index, slot in enumerate(slots) if slot is not None]}, '
                    f'mapped {[index for index, slot in enumerate(slots) if slot is not None and slot.get_mapped()]}, '
                    f'heights {[slot.get_height() for slot in slots if slot is not None]}, '
                    f'jump {line.jump_button.get_visible()}, conversation {line.get_width()}x{line.get_height()}, '
                    f'editor folded {editor.folded} {editor.get_width()}x{editor.get_height()}, '
                    f'tab {tab.get_width()}x{tab.get_height()}, window {root.get_width()}x{root.get_height()}, '
                    f'focus {type(root.get_focus()).__name__}')
        except Exception as error:  # what is said of a failure never hides it
            return f'where it stands could not be read: {error!r}'

    def talk(self, count=4, images=()):
        """(the window, a tab whose chat holds `count` long turns)."""
        window, tab = self.window()
        self.assertFalse(tab.compact_button.get_sensitive())  # no reply yet
        self.assertTrue(tab.compact_button.get_visible())
        tab.chat_input.restore_images(list(images))
        for number in range(1, count + 1):
            self.chat.side_effect = answer(f'Answer {number}: {FILLED}')
            self.send(tab, f'Question {number}: {FILLED}')
            pump_until(lambda: len(self.tasks(tab)) == number if tab.session_id else False, timeout=WAIT)
            self.settled(tab)
        return window, tab

    def unasked(self, tab, act):
        """A turn that `act` sends and that fails before its host is asked."""
        count, asked = len(self.tasks(tab)), self.chat.call_count
        with patch('src.chat_run.check_target', side_effect=ValueError('Select an available model before sending.')):
            act()
            pump_until(lambda: len(self.tasks(tab)) == count + 1, timeout=WAIT)
            self.settled(tab)
        self.assertEqual((self.tasks(tab)[0]['status']['state'], self.chat.call_count), (rec.FAILED, asked))

    def dialog(self, tab):
        self.click(tab.compact_button)
        pump_until(lambda: tab.compact_dialog is not None, timeout=WAIT)
        return tab.compact_dialog

    def ask(self, tab, words=''):
        dialog = self.dialog(tab)
        dialog.field.get_buffer().set_text(words)
        dialog.emit('response', ACTION)
        dialog.force_close()
        pump_until(lambda: tab.compact_dialog is None, timeout=WAIT)

    def compacted(self, tab, count):
        """The chat's run `count` was a compact, and has ended."""
        pump_until(lambda: len(self.tasks(tab)) == count and compacting(tab.timeline) is None and tab.request is None,
                   timeout=WAIT)
        self.settled(tab)

    def toasts(self, window):
        said = []
        patcher = patch.object(window.toast_overlay, 'add_toast', side_effect=lambda toast: said.append(toast.get_title()))
        patcher.start()
        self.addCleanup(patcher.stop)
        return said

    def bound(self, tab, kind):
        """The widgets of the rows of a kind on screen now; read afresh each time, for a turn asked again hides rows."""
        return [row for row in map(tab.timeline.row_widget, self.shown(tab, kind)) if row is not None]

    def replied(self, tab, text):
        def last():
            rows = self.shown(tab, tl.ASSISTANT)
            row = tab.timeline.row_widget(rows[-1]) if rows else None
            return row is not None and row.bubble is not None and row.bubble.full_text == text and row._ended
        pump_until(last, timeout=WAIT)

    def marked(self, tab):
        """The text of each question with the marker above it, and its row."""
        return [(row.label.get_text().partition(':')[0], row) for row in self.bound(tab, tl.USER)
                if row.marker is not None and row.marker.get_visible()]

    def tokens(self, tab):
        """The next turn's text tokens, as the context estimate says them; None while it says none."""
        found = re.search(r'\d+', tab.editor.context_label.get_text().partition('\n')[0])
        return int(found.group()) if found else None

    def read(self, tab):
        tab.chat_input.pending_imports -= 1
        tab.chat_input.emit('attachments-ready')


class ChatCompactTests(ChatCompactCase):
    def test_it_is_followed_and_the_marker_opens_to_the_summary_and_the_estimate_falls(self):
        window, tab = self.talk()
        tab.editor.show_page('context')
        pump_until(lambda: (self.tokens(tab) or 0) > 3000, timeout=WAIT)
        calls = self.chat.call_count
        dialog = self.dialog(tab)
        self.assertEqual((dialog.get_response_enabled(ACTION), dialog.files.get_visible()), (True, False))
        self.assertEqual(self.chat.call_count, calls)  # a look asks no model
        dialog.force_close()
        pump_until(lambda: tab.compact_dialog is None, timeout=WAIT)
        held = Held(answer(SAID))
        self.chat.side_effect = held
        turn = tab.task_id
        self.ask(tab, 'The keys.')
        self.assertTrue(held.reached.wait(WAIT))
        pump_until(lambda: compacting(tab.timeline) is not None and self.shown(tab, tl.STEP), timeout=WAIT)
        pump_until(lambda: [step.name.get_text() for step in self.bound(tab, tl.STEP)] == [_('Compacting earlier work')],
                   timeout=WAIT)
        self.assertEqual(tab.working_runs(), [compacting(tab.timeline).task_id])
        self.assertFalse(tab.compact_button.get_sensitive())
        self.assertTrue(tab._send_blocked())
        held.release.set()
        self.compacted(tab, 5)
        self.assertEqual((tab.task_id, self.shown(tab, tl.STEP), self.shown(tab, tl.NOTE)), (turn, [], []))
        self.assertIn('The keys.', self.given()[0]['content'])
        pump_until(lambda: [name for name, _row in self.marked(tab)] == ['Question 4'], timeout=WAIT)
        (_name, row), = self.marked(tab)
        self.assertIn(_('Earlier messages compacted'), texts(row.marker))
        words = _('The model is sent this summary in place of the messages above: about {0} tokens became about {1}.')
        self.assertRegex(row.marker_words.get_text(), '^' + re.sub(r'\\{\d\\}', r'[\\d,]+', re.escape(words)) + '$')
        self.assertFalse(row.marker_expander.get_expanded())

        marked = self.shown(tab, tl.USER)[3]

        def opened():
            # The question's row is looked for each time and brought into view: the list binds widgets only to the rows
            # near what is on screen, which the chat's following of its end may leave the question out of, and what was
            # opened is the question's own (`ui`), which the widget bound to it then shows.
            found = shown_row(tab.timeline, marked)
            if found is None or found.marker is None or not found.marker.get_visible():
                return None
            if not found.marker_expander.get_expanded():
                found.marker_expander.set_expanded(True)
            if not found.marker_summary.get_mapped():
                tab.timeline.show_row(marked)
                return None
            return found
        pump_until(lambda: opened() is not None, timeout=WAIT)
        self.assertEqual(opened().marker_summary.get_text(), SAID)
        pump_until(lambda: self.tokens(tab) is not None and self.tokens(tab) < 2000, timeout=WAIT)
        # Opened again it is drawn the same, its panel the last turn's, and the next turn is sent the summary.
        session = tab.session_id
        self.close_tab(tab)
        again = self.reopen(window, session)
        self.settled(again)
        pump_until(lambda: [name for name, _row in self.marked(again)] == ['Question 4'], timeout=WAIT)
        self.assertEqual((again.task_id, again.chat_input.get_selected_model()), (turn, 'test'))
        self.chat.side_effect = answer('Next.')
        self.send(again, 'And next?')
        self.replied(again, 'Next.')
        self.settled(again)
        self.assertIn(SAID, self.given()[0]['content'])
        self.assertTrue(self.given()[1]['content'].startswith('Question 4'))
        self.assertEqual([name for name, _row in self.marked(again)], ['Question 4'])

    def test_an_edit_of_a_later_turn_keeps_the_marker_and_one_of_a_summarised_turn_takes_it_away(self):
        _window, tab = self.talk()
        self.chat.side_effect = answer(SAID)
        self.ask(tab)
        self.compacted(tab, 5)
        pump_until(lambda: len(self.marked(tab)) == 1, timeout=WAIT)

        def edit(index, text):
            row_id = self.shown(tab, tl.USER)[index]
            tab.timeline.show_row(row_id)
            pump_until(lambda: tab.timeline.row_widget(row_id) is not None, timeout=WAIT)
            self.click(tab.timeline.row_widget(row_id).edit_button)
            pump_until(lambda: tab._edit is not None and tab._edit.ready, timeout=WAIT)
            tab.chat_input.entry.restore_draft(text)
            self.chat.side_effect = answer('Edited.')
            self.click(tab.chat_input.send_button)
        edit(-1, 'Another fourth.')
        self.replied(tab, 'Edited.')
        self.settled(tab)
        self.assertIn(SAID, self.given()[0]['content'])
        pump_until(lambda: [name for name, _row in self.marked(tab)] == ['Another fourth.'], timeout=WAIT)
        edit(2, 'Another third.')
        pump_until(lambda: tab.replace_question is not None, timeout=WAIT)
        question = tab.replace_question
        self.assertIn('2', question.get_body())  # the turns: a compact is none
        question.emit('response', 'replace')
        question.force_close()
        pump_until(lambda: len(self.tasks(tab)) == 7, timeout=WAIT)
        self.settled(tab)
        self.assertTrue(self.given()[0]['content'].startswith('Question 1'))
        pump_until(lambda: self.marked(tab) == [], timeout=WAIT)

    def test_pictures_are_said_and_one_stopped_or_failed_or_refused_changes_nothing(self):
        window, tab = self.talk(images=(GIF,))
        dialog = self.dialog(tab)
        self.assertTrue(dialog.files.get_visible())
        dialog.force_close()
        pump_until(lambda: tab.compact_dialog is None, timeout=WAIT)
        entered = threading.Event()
        self.chat.side_effect = silent(entered)
        self.ask(tab)
        self.assertTrue(entered.wait(WAIT))
        pump_until(lambda: compacting(tab.timeline) is not None, timeout=WAIT)
        self.click(tab.chat_input.send_button)  # Stop
        self.compacted(tab, 5)
        self.assertEqual(self.tasks(tab)[0]['status']['state'], rec.CANCELED)
        self.chat.side_effect = answer('')
        self.ask(tab)
        self.compacted(tab, 6)
        pump_until(lambda: any('could not be compacted' in text for row in self.bound(tab, tl.ENDING)
                               for text in texts(row)), timeout=WAIT)
        self.assertEqual((self.marked(tab), tab.error), ([], ''))
        said = self.toasts(window)
        with patch.object(self.runtime.engine, 'compact_session', side_effect=UnsupportedOperationError('No.')):
            self.click(tab.compact_button)
            pump_until(lambda: said == [_('The chat was not compacted: {0}').format('No.')], timeout=WAIT)
        self.assertIsNone(tab.compact_dialog)
        pump_until(tab.compact_button.get_sensitive, timeout=WAIT)

    def refused(self, tab, prompt='And next?'):
        """A turn its host refused as too long: its notice, drawn."""
        count = len(self.tasks(tab)) if tab.session_id else 0
        self.chat.side_effect = refusing
        self.send(tab, prompt)
        pump_until(lambda: tab.session_id is not None and len(self.tasks(tab)) == count + 1, timeout=WAIT)
        self.settled(tab)
        return self.notice(tab)

    def notice(self, tab):
        def last():
            rows = self.shown(tab, tl.ASSISTANT)
            row = shown_row(tab.timeline, rows[-1]) if rows else None
            shown = row is not None and row.refused is not None and row.refused.get_visible()
            return row.refused.get_last_child() if shown else None

        def ready():
            notice = last()
            return (notice is not None and notice.compact is not None and notice.compact.get_mapped()
                    and notice.compact.get_sensitive())

        pump_until(ready, timeout=WAIT)
        return last()

    def test_a_refused_turn_is_compacted_and_asked_again(self):
        _window, tab = self.talk()
        notice = self.refused(tab)
        labels = [button.get_label() for button in find(notice.actions, Gtk.Button)]
        self.assertEqual(labels, [_('Set Context Size…'), _('Compact and Try Again')])
        self.assertEqual(self.chat.call_count, 5)
        self.chat.side_effect = script(answer(SAID), answer('At last.'))
        self.click(notice.compact)
        self.replied(tab, 'At last.')
        self.settled(tab)
        self.assertEqual((self.chat.call_count, len(self.tasks(tab))), (7, 7))
        self.assertIn(SAID, self.given()[0]['content'])
        self.assertEqual(self.given()[-1]['content'], 'And next?')
        # Of three quarters of what was refused a quarter is kept, less than a long turn: the refused one alone.
        pump_until(lambda: [name for name, _row in self.marked(tab)] == ['And next?'], timeout=WAIT)

    def test_the_marker_stands_after_the_last_turn_the_summary_tells_of(self):
        """Not above a turn asked again that failed before its host was asked, which is drawn and in no summary."""
        _window, tab = self.talk(3)
        row_id = self.shown(tab, tl.ASSISTANT)[-1]
        tab.timeline.show_row(row_id)
        pump_until(lambda: tab.timeline.row_widget(row_id) is not None, timeout=WAIT)
        self.unasked(tab, lambda: self.click(tab.timeline.row_widget(row_id).bubble.run_again_button))
        for number in range(4, 7):
            self.chat.side_effect = answer(f'Answer {number}: {FILLED}')
            self.send(tab, f'Question {number}: {FILLED}')
            pump_until(lambda: len(self.tasks(tab)) == number + 1, timeout=WAIT)
            self.settled(tab)
        self.chat.side_effect = answer(SAID)
        self.ask(tab)
        self.compacted(tab, 8)
        self.assertEqual(len(self.shown(tab, tl.USER)), 6)  # the failed one is drawn
        pump_until(lambda: self.marked(tab) != [], timeout=WAIT)
        self.assertEqual([name for name, _row in self.marked(tab)], ['Question 6'])

    def test_a_turn_refused_keeps_its_button_after_one_that_never_reached_its_host(self):
        _window, tab = self.talk()
        self.refused(tab)
        self.unasked(tab, lambda: self.send(tab, 'Never asked.'))
        notice = self.notice(tab)
        pump_until(notice.compact.get_sensitive, timeout=WAIT)
        self.chat.side_effect = script(answer(SAID), answer('At last.'))
        self.click(notice.compact)
        self.replied(tab, 'At last.')
        self.settled(tab)
        self.assertEqual(self.given()[-1]['content'], 'And next?')

    def compacted_while_a_picture_is_read(self, tab):
        """The refused turn's compact written while the composer still reads a picture: what the host was asked."""
        notice = self.refused(tab)
        held = Held(answer(SAID))
        self.chat.side_effect = held
        self.click(notice.compact)
        self.assertTrue(held.reached.wait(WAIT))
        tab.chat_input.pending_imports += 1
        tab.chat_input.emit('attachments-pending')
        self.chat.side_effect = answer('At last.')
        held.release.set()
        self.compacted(tab, 6)
        self.pump(0.3)
        self.assertEqual((self.chat.call_count, len(self.tasks(tab))), (6, 6))

    def test_the_refused_turn_is_asked_again_once_a_picture_is_read_into_the_composer(self):
        _window, tab = self.talk()
        self.compacted_while_a_picture_is_read(tab)
        self.read(tab)
        self.replied(tab, 'At last.')
        self.settled(tab)
        self.assertEqual((self.chat.call_count, len(self.tasks(tab))), (7, 7))
        self.assertEqual(self.given()[-1]['content'], 'And next?')

    def test_the_refused_turn_waiting_to_be_asked_again_is_dropped_by_a_stop_and_by_the_tab_closing(self):
        _window, tab = self.talk()
        self.compacted_while_a_picture_is_read(tab)
        self.assertIsNotNone(tab._again)
        tab.stop()
        self.read(tab)
        self.pump(0.3)
        self.assertEqual((self.chat.call_count, len(self.tasks(tab))), (6, 6))
        tab._again = tab._turn
        self.close_tab(tab)
        self.assertIsNone(tab._again)
        self.assertEqual(self.chat.call_count, 6)

    def test_a_turn_refused_again_once_compacted_shows_its_notice_and_nothing_more_is_sent(self):
        window, tab = self.talk()
        notice = self.refused(tab)
        self.chat.side_effect = script(answer(SAID), refusing)
        self.click(notice.compact)
        pump_until(lambda: len(self.tasks(tab)) == 7, timeout=WAIT)
        self.settled(tab)
        self.assertIn(SAID, self.given()[0]['content'])
        notice = self.notice(tab)
        self.pump(0.3)
        self.assertEqual(self.chat.call_count, 7)
        said = self.toasts(window)
        self.click(notice.compact)  # nothing is left to win
        pump_until(lambda: said == [_('There is too little in the earlier messages to compact.')], timeout=WAIT)
        self.settled(tab)
        self.assertEqual((self.chat.call_count, len(self.tasks(tab))), (7, 7))

    def test_with_too_little_to_win_the_refused_turn_is_not_sent(self):
        window, tab = self.window()
        notice = self.refused(tab, 'Hello.')
        said = self.toasts(window)
        self.click(notice.compact)
        pump_until(lambda: said == [_('There is too little in the earlier messages to compact.')], timeout=WAIT)
        self.settled(tab)
        self.assertEqual((self.chat.call_count, len(self.tasks(tab))), (1, 1))

    def test_a_compact_that_fails_sends_nothing(self):
        _window, tab = self.talk()
        notice = self.refused(tab)
        self.chat.side_effect = answer('')
        self.click(notice.compact)
        self.compacted(tab, 6)
        self.pump(0.3)
        self.assertEqual((self.chat.call_count, len(self.tasks(tab))), (6, 6))
        self.assertTrue(self.notice(tab).compact.get_visible())  # and may be tried again


if __name__ == '__main__':
    unittest.main()
