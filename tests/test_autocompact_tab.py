"""A chat's Autocompact (step 15, WP-339), in a real window over a real engine, the host's chat scripted. On: one press of
Send compacts the chat and then sends the message as the composer held it; what stops, fails or has too little to win; and
each of what drops the message that waits to be sent. Off: the line above Compact… at the share, not below it and not where
there is too little to win, and how often the engine is asked. Needs a display."""
from contextlib import ExitStack
from gettext import gettext as _
import threading
import unittest
from unittest.mock import PropertyMock, patch

from src import chat_run
from src.engine import records as rec
from src.engine.connection import ConnectionClosed
from src.providers import ProviderError
from src.settings_registry import CHAT_AUTOCOMPACT
from src.widgets import timeline as tl
from src.widgets.answering import compacting
import test_chat_view
from test_chat_view import GIF, WAIT, answer, script, silent
from test_compact_dialog import Held
from test_compact_tab import FILLED, SAID, ChatCompactCase
from test_ui import pump_until

# A context that four long turns fill past the share, 80 %, and three do not.
SIZE = 4600


class AutoCase(ChatCompactCase):
    ON = True

    def setUp(self):
        super().setUp()
        self.engine = self.runtime.engine
        self.runtime.engine.set_setting({'key': CHAT_AUTOCOMPACT, 'value': self.ON})
        self.sized = {'hostId': self.storage.get_all_hosts()[0]['id'], 'model': 'test'}
        self.size(SIZE)
        # The calls of `sessions/compact` made, in order.
        self.asked: list = []
        real = self.engine.compact_session

        def compact_session(params, *args, **kwargs):
            self.asked.append(params)
            return real(params, *args, **kwargs)
        self.stack.enter_context(patch.object(self.engine, 'compact_session', compact_session))

    def size(self, size):
        self.engine.set_model_settings(dict(self.sized, contextSize=size))
        self.context.directory.model_settings_changed(self.sized['hostId'], 'test')

    def talk(self, count=4, images=()):
        window, tab = super().talk(count, images)
        pump_until(lambda: tab._autocompact is self.ON, timeout=WAIT)
        self.asked.clear()
        return window, tab


class HeldCase(AutoCase):
    def started(self, tab, reply, prompt='And next?', images=()):
        """`prompt` sent, whose compact is asked of the host and held: the `Held` it waits for."""
        held = Held(reply)
        self.chat.side_effect = held
        tab.chat_input.restore_images(list(images))
        self.send(tab, prompt)
        self.assertTrue(held.reached.wait(WAIT))
        pump_until(lambda: compacting(tab.timeline) is not None and tab.sending is None, timeout=WAIT)
        return held


class SendTests(HeldCase):
    def test_one_press_compacts_and_sends_the_message_and_send_is_stop_meanwhile(self):
        _window, tab = self.talk()
        held = self.started(tab, answer(SAID), images=(GIF,))
        given, = self.asked
        self.assertEqual((given['turn']['target'], given['turn']['limit']), (self.sized, SIZE))
        self.assertEqual((tab.chat_input.entry.read_draft(), len(tab.chat_input.get_images())), ('And next?', 1))
        self.assertTrue(tab._send_blocked())
        self.enter(tab)
        self.assertEqual((self.chat.call_count, len(self.asked)), (5, 1))
        self.assertTrue(tab.chat_input.send_button.get_sensitive())
        self.chat.side_effect = answer('At last.')
        held.release.set()
        self.replied(tab, 'At last.')
        self.settled(tab)
        self.assertEqual((self.chat.call_count, len(self.tasks(tab)), len(self.asked)), (6, 6, 1))
        self.assertIn(SAID, self.given()[0]['content'])
        self.assertEqual((self.given()[-1]['content'], len(self.given()[-1]['images'])), ('And next?', 1))
        self.assertEqual((tab.chat_input.entry.read_draft(), tab.chat_input.get_images()), ('', []))
        pump_until(lambda: tab._marked is not None, timeout=WAIT)
        marked = next(row_id for row_id in self.shown(tab, tl.USER) if row_id.startswith(tab._marked[0]))

        def said():
            # Looked for each time and brought into view: only rows near what is on screen have a widget.
            row = tab.timeline.row_widget(marked)
            if row is None or row.marker is None or not row.marker.get_visible():
                tab.timeline.show_row(marked)
                return False
            return _('It was made by Autocompact, before the model’s context was full.') in row.marker_words.get_text()
        pump_until(said, timeout=WAIT)
        # The next message is far from the share.
        self.chat.side_effect = answer('Again.')
        self.send(tab, 'And then?')
        self.replied(tab, 'Again.')
        self.settled(tab)
        self.assertEqual((self.chat.call_count, len(self.tasks(tab))), (7, 7))

    def test_what_was_typed_meanwhile_stays_and_what_was_there_at_send_is_sent(self):
        _window, tab = self.talk()
        held = self.started(tab, answer(SAID))
        self.type(tab, 'Another thought')
        self.chat.side_effect = answer('At last.')
        held.release.set()
        self.replied(tab, 'At last.')
        self.settled(tab)
        self.assertEqual(self.given()[-1]['content'], 'And next?')
        self.assertEqual(tab.chat_input.entry.read_draft(), 'Another thought')

    def test_a_stop_sends_nothing_and_leaves_the_text_and_the_attachments(self):
        _window, tab = self.talk()
        self.chat.side_effect = silent(threading.Event())
        tab.chat_input.restore_images([GIF])
        self.type(tab, 'And next?')
        before = tab.read_draft()
        self.click(tab.chat_input.send_button)
        pump_until(lambda: compacting(tab.timeline) is not None and tab.sending is None and self.chat.call_count == 5,
                   timeout=WAIT)
        self.click(tab.chat_input.send_button)  # Stop
        self.compacted(tab, 5)
        self.pump(0.3)
        self.assertEqual((self.tasks(tab)[0]['status']['state'], self.chat.call_count), (rec.CANCELED, 5))
        after = tab.read_draft()
        self.assertEqual((after['text'], after['images']), (before['text'], before['images']))
        self.assertEqual(tab.error, '')
        # Pressed again, it is sent as it is: a compact stopped is not tried again at once.
        self.chat.side_effect = answer('Fine.')
        self.click(tab.chat_input.send_button)
        self.replied(tab, 'Fine.')
        self.settled(tab)
        self.assertEqual((self.chat.call_count, len(self.tasks(tab))), (6, 6))

    def test_a_stop_before_the_engine_has_answered_starts_nothing(self):
        _window, tab = self.talk()
        self.type(tab, 'And next?')
        calls = []
        tab._call = lambda call, then=None: calls.append((call, then))
        self.click(tab.chat_input.send_button)
        tab.stop()
        del tab._call
        (call, then), = calls
        self.chat.side_effect = silent(threading.Event())
        result = call()
        self.assertEqual(result['state'], 'started')
        then(result, None)
        pump_until(lambda: self.tasks(tab)[0]['status']['state'] == rec.CANCELED, timeout=WAIT)
        self.settled(tab)
        self.assertEqual((len(self.tasks(tab)), tab.chat_input.entry.read_draft()), (5, 'And next?'))

    def test_a_compact_that_fails_sends_the_message_as_it_is(self):
        _window, tab = self.talk()

        def broken(**kwargs):
            raise ProviderError('Broken', 500, 'status')
            yield
        self.chat.side_effect = script(broken, broken, answer('Fine.'))
        self.send(tab, 'And next?')
        self.replied(tab, 'Fine.')
        self.settled(tab)
        self.assertEqual([task['status']['state'] for task in self.tasks(tab)[:2]], [rec.COMPLETED, rec.FAILED])
        self.assertTrue(self.given()[0]['content'].startswith('Question 1'))
        self.assertIsNone(tab._marked)

    def test_below_the_share_with_too_little_to_win_or_with_the_engine_not_asked_the_message_is_sent_at_once(self):
        _window, tab = self.talk(1)
        self.chat.side_effect = answer('Two.')
        self.send(tab, 'Two')  # below it
        self.replied(tab, 'Two.')
        self.settled(tab)
        self.size(1100)
        pump_until(lambda: tab._size == 1100, timeout=WAIT)
        self.assertEqual(len(self.asked), 1)
        self.chat.side_effect = answer('Three.')
        with patch.object(self.engine, 'compact_session', side_effect=ValueError('No.')):
            self.send(tab, 'Three')
            self.replied(tab, 'Three.')
            self.settled(tab)
        self.assertEqual((len(self.tasks(tab)), tab.error), (3, ''))
        self.size(None)
        pump_until(lambda: tab._size is None, timeout=WAIT)

    def test_run_again_and_an_edit_compact_nothing(self):
        _window, tab = self.talk()
        self.chat.side_effect = answer('Once more.')
        tab.run_again(tab._turn)
        self.replied(tab, 'Once more.')
        self.settled(tab)
        tab.edit_message(tab._turn)
        self.chat.side_effect = answer('Edited.')
        tab.chat_input.entry.restore_draft('Another fourth.')
        self.click(tab.chat_input.send_button)
        self.replied(tab, 'Edited.')
        self.settled(tab)
        self.assertEqual(self.asked, [])


class DropTests(HeldCase):
    """What drops the message that waits, once its compact is written, for a picture still read into the composer; and what
    drops a refused turn that waits so (WP-338)."""

    def waits(self, tab):
        held = self.started(tab, answer(SAID))
        tab.chat_input.pending_imports += 1
        tab.chat_input.emit('attachments-pending')
        self.chat.side_effect = answer('At last.')
        held.release.set()
        self.compacted(tab, 5)
        self.pump(0.3)
        self.assertEqual((self.chat.call_count, len(self.tasks(tab))), (5, 5))
        self.assertIsNotNone(tab._again)

    def nothing_sent(self, tab, tasks=5, calls=5):
        self.pump(0.4)
        self.settled(tab)
        self.assertEqual((self.chat.call_count, len(self.tasks(tab)), tab._again), (calls, tasks, None))

    def test_it_is_sent_once_the_picture_is_read(self):
        _window, tab = self.talk()
        self.waits(tab)
        self.read(tab)
        self.replied(tab, 'At last.')
        self.settled(tab)
        self.assertEqual((self.chat.call_count, len(self.tasks(tab))), (6, 6))

    def test_a_stop(self):
        _window, tab = self.talk()
        self.waits(tab)
        tab.stop()
        self.read(tab)
        self.nothing_sent(tab)
        self.assertEqual(tab.chat_input.entry.read_draft(), 'And next?')

    def test_discard_draft(self):
        _window, tab = self.talk()
        self.waits(tab)
        tab.discard_draft()
        self.read(tab)
        self.nothing_sent(tab)

    def test_an_edit(self):
        for refused in (False, True):
            with self.subTest(refused=refused):
                _window, tab = self.talk()
                self.waits(tab) if not refused else setattr(tab, '_again', tab._turn)
                tasks, calls = len(self.tasks(tab)), self.chat.call_count
                with patch.object(tab, '_send_again'):
                    tab.chat_input.pending_imports = 0
                    self.assertIsNotNone(tab._again)
                    tab.edit_message(tab._turn)
                    pump_until(lambda: tab._edit is not None and tab._edit.ready, timeout=WAIT)
                self.assertIsNone(tab._again)
                tab.cancel_edit()
                self.nothing_sent(tab, tasks, calls)
                self.close_tab(tab)
                self.size(SIZE)
                self.chat.reset_mock()

    def test_another_turn_sent(self):
        for refused in (False, True):
            with self.subTest(refused=refused):
                _window, tab = self.talk()
                self.waits(tab) if not refused else setattr(tab, '_again', tab._turn)
                tasks = len(self.tasks(tab))
                self.chat.side_effect = answer('Another it is.')
                self.size(100_000)  # another, sent at once
                pump_until(lambda: tab._size == 100_000, timeout=WAIT)
                with patch.object(tab, '_send_again'):
                    tab.chat_input.pending_imports = 0
                    self.type(tab, 'Another.')
                    self.assertIsNotNone(tab._again)
                    tab.send()
                    self.assertIsNone(tab._again)
                self.replied(tab, 'Another it is.')
                self.nothing_sent(tab, tasks + 1, self.chat.call_count)
                self.assertEqual(self.given()[-1]['content'], 'Another.')
                self.close_tab(tab)
                self.size(SIZE)
                self.chat.reset_mock()

    def test_the_tab_closing(self):
        _window, tab = self.talk()
        self.waits(tab)
        tab.chat_input.pending_imports = 0
        self.close_tab(tab)
        self.assertIsNone(tab._again)
        self.assertEqual(self.chat.call_count, 5)

    def test_the_tab_closing_while_the_compact_works(self):
        _window, tab = self.talk()
        self.chat.side_effect = silent(threading.Event())
        self.send(tab, 'And next?')
        pump_until(lambda: compacting(tab.timeline) is not None and tab.sending is None, timeout=WAIT)
        self.close_tab(tab)
        pump_until(lambda: self.tasks(tab)[0]['status']['state'] == rec.CANCELED, timeout=WAIT)
        self.assertEqual(len(self.tasks(tab)), 5)

    def lost(self, window):
        """The connection gone, as the client says of a socket gone, attaching again held; for the block."""
        stack = ExitStack()
        stack.enter_context(patch.object(type(self.engine), 'stopped', new_callable=PropertyMock, return_value=True))
        stack.enter_context(patch.object(window.link, '_attempt'))
        return stack

    def kept(self, tab):
        self.assertEqual((tab.chat_input.entry.read_draft(), len(tab.chat_input.get_images())), ('And next?', 1))

    def test_the_connection_lost_while_the_compact_works(self):
        window, tab = self.talk()
        held = self.started(tab, answer(SAID), images=(GIF,))
        task_id = tab.task_id
        with self.lost(window):
            test_chat_view.ToolCase.lose(self, tab, task_id)
            window.link._lost('lost')
            pump_until(lambda: tab.request is None and tab._again_after is None, timeout=WAIT)
            self.assertIsNone(tab._again)
            self.kept(tab)
            # What the person is told: the window's banner. The tab itself says nothing.
            self.assertTrue(window.link.banner.get_revealed())
            self.assertEqual(window.link.banner.get_title(),
                             _('The connection to Tureen’s background service was lost. Reconnecting…'))
            self.assertEqual(tab.error, '')
        # Attached again, the compact, which went on without the tab, is followed to its end, and nothing is sent.
        window.link._attached()
        self.assertFalse(window.link.banner.get_revealed())
        pump_until(lambda: tab.task_id == task_id and compacting(tab.timeline) is not None, timeout=WAIT)
        self.chat.side_effect = answer('At last.')
        held.release.set()
        self.compacted(tab, 5)
        self.nothing_sent(tab)
        self.kept(tab)
        self.assertEqual(self.tasks(tab)[0]['status']['state'], rec.COMPLETED)
        # Send is Send again, and sends it once, after the summary.
        self.click(tab.chat_input.send_button)
        self.replied(tab, 'At last.')
        self.settled(tab)
        self.assertEqual((self.chat.call_count, len(self.tasks(tab))), (6, 6))
        self.assertIn(SAID, self.given()[0]['content'])
        self.assertEqual((self.given()[-1]['content'], len(self.given()[-1]['images'])), ('And next?', 1))

    def test_the_connection_lost_as_the_engine_is_asked(self):
        _window, tab = self.talk()
        tab.chat_input.restore_images([GIF])
        gone = ConnectionClosed('The daemon went.')
        with patch.object(self.engine, 'compact_session', side_effect=gone), \
                patch.object(self.engine, 'get_session', side_effect=gone), \
                patch.object(self.engine, 'send', side_effect=gone) as send:
            self.send(tab, 'And next?')
            pump_until(lambda: tab.error == 'The daemon went.' and tab.sending is None, timeout=WAIT)
            send.assert_not_called()
        self.nothing_sent(tab, 4, 4)
        self.kept(tab)
        self.assertEqual(tab.notice.get_text(), 'The daemon went.')
        self.assertTrue(tab.chat_input.send_button.get_sensitive())
        self.assertFalse(tab._send_blocked())

    def test_another_window_going_on(self):
        _window, tab = self.talk()
        self.waits(tab)
        self.chat.side_effect = answer('Elsewhere it is.')
        task = self.engine.send(chat_run.send_params(tab._again.settings, 'Elsewhere.', [], tab.session_id))
        pump_until(lambda: self.engine.get_task({'id': task['id']})['status']['state'] == rec.COMPLETED, timeout=WAIT)
        tab.timeline.follow(task['id'])
        pump_until(lambda: tab._turn == task['id'], timeout=WAIT)
        self.read(tab)
        self.nothing_sent(tab, 6, 6)
        self.assertEqual(tab.chat_input.entry.read_draft(), 'And next?')


class OfferTests(AutoCase):
    """Autocompact off, as it is by default."""
    ON = False

    def offered(self, tab):
        return tab.offer_label.get_text() if tab.offer_label.get_visible() else None

    def still(self, tab, shown):
        """What the line says once the draft was judged."""
        pump_until(lambda: not tab._offer_source, timeout=WAIT)
        self.settled(tab)
        self.pump(0.1)
        self.assertEqual(self.offered(tab) is not None, shown)

    def test_at_the_share_and_not_below_it_and_compact_is_the_dialog_s(self):
        _window, tab = self.talk(3)
        self.still(tab, False)
        self.assertEqual(self.asked, [])  # below the share the engine is asked nothing
        self.assertFalse(tab.context_expander.get_expanded())
        self.type(tab, FILLED * 2)
        self.still(tab, True)
        self.assertRegex(self.offered(tab), '8[0-9]%')
        self.assertEqual(self.asked, [{'contextId': tab.session_id, 'dryRun': True}])
        with patch.object(self.engine, 'session_context', side_effect=AssertionError('Read again')):
            for more in (' and', ' more'):
                self.type(tab, FILLED * 2 + more)
                self.still(tab, True)
        self.assertEqual(len(self.asked), 1)  # nor again as it is written
        self.type(tab, 'Short')
        self.still(tab, False)
        self.type(tab, FILLED * 2)
        self.still(tab, True)
        self.assertEqual(len(self.asked), 1)
        self.chat.side_effect = answer(SAID)
        self.ask(tab)
        self.compacted(tab, 4)
        self.still(tab, False)
        self.assertEqual(tab.chat_input.entry.read_draft(), FILLED * 2)

    def test_a_message_sent_there_is_sent_at_once(self):
        _window, tab = self.talk()
        self.still(tab, True)
        self.asked.clear()
        self.chat.side_effect = silent(threading.Event())
        self.send(tab, 'And next?')
        self.assertIsNone(self.offered(tab))
        pump_until(lambda: self.chat.call_count == 5, timeout=WAIT)
        self.assertEqual(self.asked, [])

    def test_not_with_too_little_to_win_nor_while_a_message_is_edited_nor_once_autocompact_is_on(self):
        _window, tab = self.talk(1)
        self.size(1100)
        pump_until(lambda: tab._size == 1100, timeout=WAIT)
        self.still(tab, False)
        self.assertEqual(len(self.asked), 1)
        self.type(tab, 'More')
        self.still(tab, False)
        self.assertEqual(len(self.asked), 1)
        self.size(SIZE)
        for number in (2, 3, 4):
            self.chat.side_effect = answer(f'Answer {number}: {FILLED}')
            self.send(tab, f'Question {number}: {FILLED}')
            self.replied(tab, f'Answer {number}: {FILLED}')
            self.settled(tab)
        self.still(tab, True)
        tab.edit_message(tab._turn)
        self.assertIsNone(self.offered(tab))
        tab.cancel_edit()
        self.still(tab, True)
        self.engine.set_setting({'key': CHAT_AUTOCOMPACT, 'value': True})
        pump_until(lambda: self.offered(tab) is None, timeout=WAIT)

    def test_the_draft_s_estimate_says_what_autocompact_does_where_it_is_on(self):
        _window, tab = self.talk(1)
        tab.context_expander.set_expanded(True)
        warned = _('Estimated input and output allowance reach {percent} of this context.').format(percent='80%')
        words = _('At {percent} of this context the earlier messages are compacted before the next message is sent, '
                  'where there is enough to compact.').format(percent='80%')
        pump_until(lambda: self.tokens(tab), timeout=WAIT)
        self.assertNotIn(words, tab.editor.context_label.get_text())
        self.type(tab, 'word ' * 4000)
        pump_until(lambda: warned in tab.editor.context_label.get_text(), timeout=WAIT)
        self.engine.set_setting({'key': CHAT_AUTOCOMPACT, 'value': True})
        pump_until(lambda: words in tab.editor.context_label.get_text(), timeout=WAIT)
        self.assertNotIn(warned, tab.editor.context_label.get_text())  # in the warning's place
        self.type(tab, 'Short')
        pump_until(lambda: words not in tab.editor.context_label.get_text(), timeout=WAIT)

    def test_a_chat_s_own_setting_is_the_one_it_goes_by(self):
        window, tab = self.talk(1)
        session = tab.session_id
        self.engine.update_session({'contextId': session, 'settingsChange': {'overrides': {CHAT_AUTOCOMPACT: True}}})
        self.close_tab(tab)
        again = self.reopen(window, session)
        pump_until(lambda: again._autocompact is True, timeout=WAIT)


if __name__ == '__main__':
    unittest.main()
