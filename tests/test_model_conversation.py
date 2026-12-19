"""The model-to-model conversation tab: its set-up, its turns on the timeline, and its controls, each clicked on
screen, over a real engine with the hosts' chat replaced. The run itself is tested in
test_model_conversation_run.py. Needs a display."""
import json
import threading
import time
import unittest
from unittest.mock import patch

from gi.repository import Gdk, Gtk

import test_ui
from engine_kind import until
from provider_fixture import provider_patch
from src.engine import records as rec
from src.engine.errors import UnsupportedOperationError
from src.model_conversation import ConversationKind, run_from_tree
from src.providers import ProviderError, RequestCancelled
from src.widgets import timeline as tl
from test_ui import pump_until
import store_reads
import window_modes
from src import chat_run
from test_chat_run import REPLAYED

WAIT = 15


def answer(text='answer'):
    return lambda **kwargs: iter([dict(message={'content': text}, done=True, eval_count=3)])


def stalled(entered, said='Half an'):
    """A chat that says `said`, tells `entered`, and waits to be stopped."""
    def chat(**kwargs):
        yield dict(message={'content': said}, done=False)
        entered.set()
        until(kwargs['cancellable'].is_cancelled, message='The turn was never stopped')
        raise RequestCancelled()
    return chat


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class ConversationUITests(unittest.TestCase):
    setUp = test_ui.UITests.setUp
    make_window = test_ui.UITests.make_window

    def tearDown(self):
        conversations = [tab for tab in self.tabs if getattr(tab, 'mode', None) == 'conversation']
        for tab in conversations:
            if tab.run and tab.run['status'] in ('running', 'paused'):
                try:
                    self.runtime.engine.cancel_task({'id': tab.run['id']})
                except Exception:
                    pass
        pump_until(lambda: self.runtime.engine.idle and all(tab.request is None for tab in conversations),
                   timeout=WAIT)
        for tab in conversations:
            if not tab.closing and not tab._shutting_down:
                tab.close_session(lambda: None)  # its timeline stops following
        test_ui.UITests.tearDown(self)

    def make_conversation(self, prompt='Discuss architecture', rounds=1):
        window, _tab = self.make_window()
        window.present()
        tab = window.new_model_conversation_tab()
        self.tabs.append(tab)
        pump_until(lambda: all(p.input.get_selected_model() and not p.input.capabilities_loading for p in tab.targets))
        tab.chat_input.entry.restore_draft(prompt)
        tab.rounds.set_value(rounds)
        return window, tab

    def reopen(self, window, tab):
        from src.widgets.model_conversation_view import ModelConversationTab
        reopened = ModelConversationTab(self.context, self.runtime.engine,
                                        saved=store_reads.conversation_page(self.storage, tab.strategy.chat_id))
        self.tabs.append(reopened)
        window.tab_view.set_selected_page(window.tab_view.append(reopened))
        return reopened

    def click(self, button):
        """A control as the person meets it: on screen and sensitive, then clicked."""
        pump_until(lambda: button.get_mapped() and button.get_sensitive(), timeout=WAIT)
        button.emit('clicked')

    def status(self, tab, *statuses):
        pump_until(lambda: tab.run is not None and tab.run['status'] in statuses, timeout=WAIT)
        return tab.run

    def turns(self, tab):
        """Every turn of the tab's conversation, as its runs' trees hold them: (attempt, status, text)."""
        made = []
        for task_id, reader in tab.timeline.session.runs.items():
            made += [(t['attempt'], t['status'], t['text']) for t in run_from_tree(reader.tree())['turns']]
        return made

    def runs_stored(self):
        return self.storage.db.runs.list_runs()[1]

    def stretches(self, task_id):
        return [row['type'] for row in self.storage.db.runs.read_events(task_id)].count('RUN_STARTED')

    def replies(self, tab):
        rows = [row_id for row_id, kind in tab.timeline.rows() if kind == tl.ASSISTANT]
        pump_until(lambda: all(tab.timeline.row_widget(row_id) is not None for row_id in rows), timeout=WAIT)
        return [tab.timeline.row_widget(row_id) for row_id in rows]

    def headings(self, tab):
        return [reply.header.get_text() for reply in self.replies(tab)]

    def card(self, tab):
        """The newest interrupt card, drawn."""
        row = next(row_id for row_id, kind in reversed(tab.timeline.rows()) if kind == tl.INTERRUPT)
        pump_until(lambda: tab.timeline.row_widget(row) is not None, timeout=WAIT)
        return tab.timeline.row_widget(row)

    def host(self):
        return self.storage.get_all_hosts()[0]['name']

    def test_setup_run_rows_reopen_and_run_again(self):
        window, tab = self.make_conversation()
        tab.targets[0].system_entry.restore_draft('A system\nline two')
        tab.targets[1].system_entry.restore_draft('B system')
        tab.targets[1].panel.stats_check.set_active(False)
        tab.draft.flush()
        pump_until(lambda: store_reads.settled(self.storage))
        draft = store_reads.get_draft(self.storage, tab.draft.id)
        self.assertEqual(draft['targets'][0]['panel']['fields']['system_prompt_entry'], 'A system\nline two')
        with provider_patch('chat', side_effect=answer()) as api:
            self.click(tab.chat_input.send_button)
            tab.start()  # a second start while the first is sent does nothing
            self.status(tab, 'complete')
            self.assertEqual(api.call_count, 2)
            self.assertEqual(api.call_args_list[0].kwargs['messages'][0], {'role': 'system', 'content': 'A system\nline two'})
        # The draft was consumed by the run, and the set-up gave way to the turns.
        self.assertIsNone(store_reads.get_draft(self.storage, draft['id']))
        self.assertFalse(tab.setup_scroll.get_visible())
        self.assertTrue(tab.timeline.get_mapped() and tab.summary.get_visible())
        # Each turn names its host, read once at load, and its model.
        titles = [f'Round 1 · Model {name} · Attempt 1 · {self.host()} / test' for name in 'AB']
        pump_until(lambda: self.headings(tab) == titles, timeout=WAIT)
        steps = [row_id for row_id, kind in tab.timeline.rows() if kind == tl.STEP]
        self.assertEqual([tab.timeline.row_widget(row_id).name.get_text() for row_id in steps], ['Round 1 of 1'] * 2)
        first, second = self.replies(tab)
        # Each row is drawn once a frame: waited for, then read.
        pump_until(lambda: 'Generated: 3 tokens' in first.footer.get_text() and first.more.get_visible()
                   and second.more.get_visible(), timeout=WAIT)
        # Model B's figures are hidden as its settings said; its context estimate is there for both.
        self.assertNotIn('Generated', second.footer.get_text())
        for reply in (first, second):
            self.assertEqual(reply.more.get_label(), 'Context estimate')
            self.assertIn('Estimated text tokens', reply.more_text.get_text())
        self.assertEqual(tab.progress.get_text(), 'Complete')
        self.assertFalse(tab.resume_button.get_visible())  # a finished conversation offers no Continue
        tab.summary.set_expanded(True)
        pump_until(lambda: tab.summary.get_child().get_mapped(), timeout=WAIT)
        said = []

        def texts(widget):
            child = widget.get_first_child()
            while child is not None:
                if hasattr(child, 'get_label') and isinstance(child, Gtk.Label):
                    said.append(child.get_label())
                texts(child)
                child = child.get_next_sibling()
        texts(tab.summary.get_child())
        self.assertIn(f'Model A · {self.host()} / test', said)
        self.assertIn('test · Generated: 6 tokens', said)
        pump_until(lambda: tab.strategy.chat_id in window.chat_rows)
        self.assertEqual(window.chat_rows[tab.strategy.chat_id].get_section(), window.recent_model_conversations_section)
        # Opened again from its session, the same rows, and no host asked.
        with provider_patch('chat') as api:
            reopened = self.reopen(window, tab)
            self.status(reopened, 'complete')
            pump_until(lambda: reopened.timeline.rows() == tab.timeline.rows(), timeout=WAIT)
            pump_until(lambda: self.headings(reopened) == titles, timeout=WAIT)
            api.assert_not_called()
        window.tab_view.set_selected_page(window.tab_view.get_page(tab))
        self.click(tab.again_button)
        clone = window.tab_view.get_selected_page().get_child()
        self.tabs.append(clone)
        self.assertEqual((clone.targets[1].system_entry.read_draft(), clone.rounds.get_value_as_int(),
                          clone.chat_input.entry.read_draft()), ('B system', 1, 'Discuss architecture'))

    def test_pause_resume_stop_and_steer_are_on_screen_while_they_apply(self):
        window, tab = self.make_conversation(rounds=2)
        entered, go, asked = threading.Event(), threading.Event(), []

        def chat(**kwargs):
            asked.append(kwargs['messages'])
            if len(asked) == 1:
                entered.set()
                go.wait(WAIT)
            yield dict(message={'content': f'turn {len(asked)}'}, done=True)
        with provider_patch('chat', side_effect=chat):
            self.click(tab.chat_input.send_button)
            self.assertTrue(entered.wait(WAIT))
            self.status(tab, 'running')
            self.assertEqual(tab.progress.get_text(), 'Round 1 of 2 · Model A responding')
            # Said to both while the first turn is answered: the second is sent it.
            tab.steer_entry.set_text('Mention costs.')
            self.click(tab.steer_button)
            # Taken by the engine: the task says so at once; the run gives it to the next turn.
            pump_until(lambda: 'Mention costs.' in json.dumps(self.storage.db.runs.read_changes(tab.run['id'])),
                       timeout=WAIT)
            self.click(tab.pause_button)
            self.assertEqual(tab.progress.get_text(), 'Pausing after this response…')
            self.assertFalse(tab.pause_button.get_sensitive())
            # The turn is let go only once the engine has taken the pause: it holds at the turn's end.
            pump_until(lambda: tab.pause_taken, timeout=WAIT)
            go.set()
            self.status(tab, 'paused')
            self.assertEqual(len(asked), 1)
            self.assertEqual(tab.resume_button.get_label(), 'Resume')
            self.assertEqual(tab.progress.get_text(), 'Paused')
            self.assertFalse(tab.steer_box.get_visible())
            self.click(tab.resume_button)
            self.status(tab, 'complete')
        self.assertEqual(asked[1][-1], {'role': 'user', 'content': 'Mention costs.'})
        self.assertEqual(len(asked), 4)
        # Stop, while a turn is answered: its text so far is kept, and the conversation may be continued.
        window, tab = self.make_conversation(prompt='Stop me')
        entered.clear()
        with provider_patch('chat', side_effect=stalled(entered)):
            self.click(tab.chat_input.send_button)
            self.assertTrue(entered.wait(WAIT))
            self.status(tab, 'running')
            self.click(tab.stop_button)
            self.status(tab, 'stopped')
        self.assertEqual(self.turns(tab), [(1, 'stopped', 'Half an')])
        self.assertTrue(tab.again_button.get_mapped())
        self.assertEqual(tab.progress.get_text(), 'Stopped')
        self.assertEqual(tab.resume_button.get_label(), 'Continue')
        with provider_patch('chat', side_effect=answer('Whole.')) as api:
            self.click(tab.resume_button)
            self.status(tab, 'complete')
            self.assertEqual(api.call_count, 2)
        self.assertEqual(self.turns(tab), [(1, 'stopped', 'Half an'), (2, 'complete', 'Whole.'), (1, 'complete', 'Whole.')])
        self.assertEqual(self.runs_stored(), 3)

    def test_a_refused_steer_is_put_back_and_a_control_whose_call_raises_is_not_left_waiting(self):
        window, tab = self.make_conversation(rounds=2)
        entered = threading.Event()
        send = self.runtime.engine.send

        def refusing(params):
            if params['message'].get('taskId') and 'Refuse me' in json.dumps(params['message']):
                raise UnsupportedOperationError('The run is not working')
            return send(params)
        with provider_patch('chat', side_effect=stalled(entered)), \
                patch.object(self.runtime.engine, 'send', side_effect=refusing):
            self.click(tab.chat_input.send_button)
            self.assertTrue(entered.wait(WAIT))
            self.status(tab, 'running')
            tab.steer_entry.set_text('Refuse me')
            self.click(tab.steer_button)
            pump_until(lambda: tab.notice.get_visible(), timeout=WAIT)
            self.assertEqual(tab.steer_entry.get_text(), 'Refuse me')
            self.assertEqual(tab.notice.get_text(), 'The run is not working')
            # A call that raises anything hands the control back.
            with patch.object(self.runtime.engine, 'pause', side_effect=RuntimeError('Broken')):
                self.click(tab.pause_button)
                pump_until(lambda: tab.pause_button.get_sensitive() and not tab.pause_taken, timeout=WAIT)
            self.assertEqual(tab.progress.get_text(), 'Round 1 of 2 · Model A responding')
            # The next call that works clears what the last said.
            tab.steer_entry.set_text('Fine now.')
            self.click(tab.steer_button)
            pump_until(lambda: not tab.notice.get_visible(), timeout=WAIT)
            self.click(tab.stop_button)
            self.status(tab, 'stopped')

    def test_a_failed_turn_is_retried_from_its_control_and_from_its_card_once_at_a_time(self):
        window, tab = self.make_conversation()
        outcomes = [ProviderError('Connection refused'), ProviderError('Still down'), 'Now B.', 'never']

        def chat(**kwargs):
            if len(kwargs['messages']) == 1 and kwargs['messages'][0]['content'] == 'answer':
                outcome = outcomes.pop(0)
                if isinstance(outcome, Exception):
                    raise outcome
                yield dict(message={'content': outcome}, done=True)
                return
            yield dict(message={'content': 'answer'}, done=True)
        send, answers = self.runtime.engine.send, []

        def sending(params):
            if params['message'].get('taskId'):
                answers.append(params['configuration'].get('ifGenerationMatch'))
            return send(params)
        with provider_patch('chat', side_effect=chat), patch.object(self.runtime.engine, 'send', side_effect=sending):
            self.click(tab.chat_input.send_button)
            run = self.status(tab, 'paused')
            self.assertTrue(run['retry'])
            # It failed: it is not paused.
            self.assertEqual(tab.resume_button.get_label(), 'Retry turn')
            self.assertEqual(tab.progress.get_text(), 'Failed: Connection refused')
            card = self.card(tab)
            self.assertEqual(card.title.get_text(), 'Failed')
            # Retried from the control and from the card at once: one answer is sent.
            retry = card.buttons[0]
            self.assertEqual(retry.get_label(), 'Retry turn')
            self.click(tab.resume_button)
            retry.emit('clicked')
            pump_until(lambda: tab.run['attempt'] == 3 and tab.run['status'] == 'paused', timeout=WAIT)
            self.assertEqual(self.stretches(tab.run['id']), 2)
            card = self.card(tab)
            self.assertEqual(card.title.get_text(), 'Failed')
            self.assertEqual(tab.progress.get_text(), 'Failed: Still down')
            self.click(card.buttons[0])
            self.status(tab, 'complete')
        self.assertEqual(self.stretches(tab.run['id']), 3)
        # Each answer was sent as the run then was: the generation it had moved to.
        self.assertEqual(len(answers), 2)
        self.assertTrue(all(isinstance(generation, str) and int(generation) > 0 for generation in answers))
        self.assertLess(int(answers[0]), int(answers[1]))
        self.assertEqual([(attempt, status) for attempt, status, _text in self.turns(tab)],
                         [(1, 'complete'), (1, 'failed'), (2, 'failed'), (3, 'complete')])
        pump_until(lambda: self.headings(tab)[-1] == f'Round 1 · Model B · Attempt 3 · {self.host()} / test',
                   timeout=WAIT)
        pump_until(lambda: self.replies(tab)[1].footer.get_text() == 'Failed: Connection refused', timeout=WAIT)

    def test_a_turn_cut_off_as_it_reasoned_fails_with_words_that_say_why(self):
        # WP-241: shown where any failed turn is, its words naming the cause; retried by hand.
        window, tab = self.make_conversation()
        outcomes = ['cut', 'Now B.']

        def chat(**kwargs):
            if len(kwargs['messages']) == 1 and kwargs['messages'][0]['content'] == 'answer':
                if outcomes.pop(0) == 'cut':
                    yield dict(message={'content': '', 'thinking': REPLAYED}, done=False)
                    yield dict(message={'content': ''}, done=True, done_reason='length', eval_count=4096)
                    return
                yield dict(message={'content': 'Now B.'}, done=True)
                return
            yield dict(message={'content': 'answer'}, done=True)
        words = chat_run.cut_reasoning_words(None, True)
        with provider_patch('chat', side_effect=chat):
            self.click(tab.chat_input.send_button)
            run = self.status(tab, 'paused')
            self.assertTrue(run['retry'])
            pump_until(lambda: tab.progress.get_text() == f'Failed: {words}', timeout=WAIT)
            pump_until(lambda: self.card(tab).title.get_text() == 'Failed', timeout=WAIT)
            # Its figures follow on the lines below.
            pump_until(lambda: self.replies(tab)[1].footer.get_text().split('\n')[0] == f'Failed: {words}',
                       timeout=WAIT)
            self.click(tab.resume_button)
            self.status(tab, 'complete')
        self.assertEqual([(attempt, status) for attempt, status, _text in self.turns(tab)],
                         [(1, 'complete'), (1, 'failed'), (2, 'complete')])

    def test_a_refusal_in_the_tab_or_by_the_engine_keeps_the_set_up(self):
        window, tab = self.make_conversation()
        with provider_patch('list_models', return_value=['other']), provider_patch('chat') as api:
            self.context.services.catalog.invalidate()
            tab.start()
            pump_until(lambda: tab.sending is None and tab.notice.get_visible(), timeout=WAIT)
            api.assert_not_called()
        self.assertEqual(tab.notice.get_text(), 'Selected model is no longer available.')
        self.assertEqual(self.runs_stored(), 0)
        self.assertTrue(tab.chat_input.entry.get_mapped() and tab.chat_input.send_button.get_sensitive())
        self.context.services.catalog.invalidate()
        with patch.object(ConversationKind, 'refuse', return_value='Not now.'), provider_patch('chat') as api:
            self.click(tab.chat_input.send_button)
            pump_until(lambda: tab.sending is None and tab.notice.get_text() == 'Not now.', timeout=WAIT)
            api.assert_not_called()
        self.assertEqual(self.runs_stored(), 1)
        self.assertEqual(tab.chat_input.entry.read_draft(), 'Discuss architecture')
        self.assertTrue(tab.setup_scroll.get_mapped() and tab.chat_input.send_button.get_sensitive())
        # The session's draft holds the form; a send that works next is the session's second run.
        with provider_patch('chat', side_effect=answer()):
            self.click(tab.chat_input.send_button)
            self.status(tab, 'complete')
        self.assertEqual(self.runs_stored(), 2)

    def test_a_prompt_sent_while_its_draft_is_still_being_saved_does_not_come_back_as_the_draft(self):
        window, tab = self.make_conversation()
        with patch.object(ConversationKind, 'refuse', return_value='Not now.'):
            self.click(tab.chat_input.send_button)
            pump_until(lambda: tab.sending is None and tab.notice.get_text() == 'Not now.', timeout=WAIT)
        session = tab.strategy.chat_id
        pump_until(lambda: store_reads.settled(self.storage) and store_reads.get_draft(self.storage, session) is not None, timeout=WAIT)
        release = threading.Event()
        self.addCleanup(release.set)
        self.storage.submit(release.wait, WAIT)  # the draft's save waits behind it
        tab.chat_input.entry.restore_draft('Sent at once')
        tab.draft.changed()
        with provider_patch('chat', side_effect=answer()):
            self.click(tab.chat_input.send_button)
            pump_until(lambda: tab.sending is not None, timeout=WAIT)
            held = time.monotonic() + 0.5
            pump_until(lambda: time.monotonic() > held, timeout=5)
            release.set()
            self.status(tab, 'complete')
        pump_until(lambda: store_reads.settled(self.storage) and self.runtime.engine.idle, timeout=WAIT)
        self.assertIsNone(store_reads.get_draft(self.storage, session))
        closed = []
        tab.close_session(lambda: closed.append(True))
        pump_until(lambda: bool(closed) and store_reads.settled(self.storage), timeout=WAIT)
        self.assertIsNone(store_reads.get_draft(self.storage, session))

    def test_keep_open_after_a_failed_save_leaves_the_conversation_working(self):
        window, tab = self.make_conversation(rounds=2)
        writer, tries, presented = self.storage.writer, [], []

        def failing():
            tries.append(1)
            if len(tries) == 1:
                raise OSError('The disk is full (a test)')
        with patch('src.window.Adw.AlertDialog.present', lambda dialog, parent: presented.append(dialog)):
            writer.submit(failing)
            pump_until(lambda: writer.error is not None, timeout=WAIT)
            window.request_shutdown()
            pump_until(lambda: any(d.get_heading() == 'Changes could not be saved' for d in presented), timeout=WAIT)
        next(d for d in presented if d.get_heading() == 'Changes could not be saved').emit('response', 'keep')
        writer.retry()
        pump_until(lambda: writer.idle and writer.error is None, timeout=WAIT)
        entered = threading.Event()
        with provider_patch('chat', side_effect=stalled(entered, 'Kept open')):
            self.click(tab.chat_input.send_button)
            self.assertTrue(entered.wait(WAIT))
            self.status(tab, 'running')
            self.assertIs(tab.request, tab.run)
            self.click(tab.stop_button)
            self.status(tab, 'stopped')
        self.assertEqual(self.turns(tab), [(1, 'stopped', 'Kept open')])
        with provider_patch('chat', side_effect=answer('Whole.')):
            self.click(tab.resume_button)
            self.status(tab, 'complete')

    def test_a_reopened_session_is_read_before_anything_can_be_sent_into_it(self):
        window, tab = self.make_conversation()
        with provider_patch('chat', side_effect=answer()):
            self.click(tab.chat_input.send_button)
            self.status(tab, 'complete')
        reopened = self.reopen(window, tab)
        # Until its timeline has read the session, the set-up is neither shown nor sent.
        self.assertTrue(reopened.loading)
        self.assertFalse(reopened.setup_scroll.get_visible() or reopened.setup.get_sensitive())
        self.assertFalse(reopened.chat_input.send_button.get_sensitive() or reopened.controls.get_visible())
        reopened.chat_input.entry.restore_draft('A second run')
        with provider_patch('chat') as api:
            reopened.start()
            self.assertIsNone(reopened.sending)
            self.status(reopened, 'complete')
            api.assert_not_called()
        self.assertFalse(reopened.loading)
        self.assertEqual(self.runs_stored(), 1)
        self.assertFalse(reopened.setup_scroll.get_visible())

    def test_close_saves_the_draft_and_close_while_working_stops_the_run_to_be_continued(self):
        from src.widgets.model_conversation_view import ModelConversationTab
        window, tab = self.make_conversation(prompt='seed')
        tab.targets[1].system_entry.restore_draft('second role')
        tab.targets[0].panel.temperature_entry.set_text('0.2')
        done = []
        tab.close_session(lambda: done.append(True))
        pump_until(lambda: bool(done))
        restored = ModelConversationTab(self.context, self.runtime.engine, draft=store_reads.get_draft(self.storage, tab.draft.id))
        self.tabs.append(restored)
        self.assertEqual(restored.targets[1].system_entry.read_draft(), 'second role')
        self.assertEqual(restored.targets[0].panel.temperature_entry.get_text(), '0.2')
        # A tab closed while a turn is answered stops the run at once, keeping its text.
        window, tab = self.make_conversation(rounds=2)
        entered = threading.Event()
        with provider_patch('chat', side_effect=stalled(entered, 'Cut sh')) as api:
            self.click(tab.chat_input.send_button)
            self.assertTrue(entered.wait(WAIT))
            self.status(tab, 'running')
            # Opened in a second tab meanwhile, it shows the run working.
            reopened = self.reopen(window, tab)
            self.status(reopened, 'running')
            pump_until(lambda: reopened.pause_button.get_mapped() and reopened.stop_button.get_mapped(), timeout=WAIT)
            self.assertEqual(reopened.progress.get_text(), 'Round 1 of 2 · Model A responding')
            closed = []
            tab.close_session(lambda: closed.append(True))
            pump_until(lambda: bool(closed), timeout=WAIT)
            task_id = tab.run['id']
            until(lambda: self.runtime.engine.get_task({'id': task_id})['status']['state'] == rec.CANCELED)
            self.assertEqual(api.call_count, 1)
        # The tab still open offers to go on from the cut turn.
        self.status(reopened, 'stopped')
        self.assertEqual(self.turns(reopened), [(1, 'stopped', 'Cut sh')])
        with provider_patch('chat', side_effect=answer('said')) as api:
            self.assertEqual(reopened.resume_button.get_label(), 'Continue')
            self.click(reopened.resume_button)
            self.status(reopened, 'complete')
            self.assertEqual(api.call_count, 4)
        self.assertEqual(reopened.progress.get_text(), 'Complete')

    def test_a_tab_closed_before_its_session_is_read_stops_a_run_working_in_it(self):
        window, tab = self.make_conversation(rounds=2)
        entered = threading.Event()
        with provider_patch('chat', side_effect=stalled(entered)):
            self.click(tab.chat_input.send_button)
            self.assertTrue(entered.wait(WAIT))
            self.status(tab, 'running')
            reopened = self.reopen(window, tab)
            self.assertTrue(reopened.loading)
            closed = []
            reopened.close_session(lambda: closed.append(True))
            pump_until(lambda: bool(closed), timeout=WAIT)
            task_id = tab.run['id']
            until(lambda: self.runtime.engine.get_task({'id': task_id})['status']['state'] == rec.CANCELED)
            self.status(tab, 'stopped')

    def test_a_tab_closed_while_its_run_is_sent_stops_the_run_once_it_exists(self):
        from src import model_conversation
        window, tab = self.make_conversation(rounds=2)
        checked, go, taken, sent = threading.Event(), threading.Event(), threading.Event(), []
        check = model_conversation.validate_participants

        def gated(*args):  # the run's own check: the run works, and asks no host yet
            checked.set()
            go.wait(WAIT)
            return check(*args)
        send = self.runtime.engine.send

        def sending(params):  # the engine has the run; the tab has not heard yet
            task = send(params)
            sent.append(task)
            taken.wait(WAIT)
            return task
        with patch.object(model_conversation, 'validate_participants', gated), \
                patch.object(self.runtime.engine, 'send', side_effect=sending), \
                provider_patch('chat', side_effect=answer()) as api:
            tab.start()
            pump_until(lambda: bool(sent) and checked.is_set(), timeout=WAIT)
            closed = []
            tab.close_session(lambda: closed.append(True))
            taken.set()
            pump_until(lambda: bool(closed), timeout=WAIT)
            task_id = sent[0]['id']
            until(lambda: self.runtime.engine.get_task({'id': task_id})['status']['state'] in rec.TERMINAL)
            go.set()
            self.assertEqual(self.runtime.engine.get_task({'id': task_id})['status']['state'], rec.CANCELED)
            api.assert_not_called()

    def test_quitting_with_a_turn_answered_closes_the_window_and_stops_the_run(self):
        window, tab = self.make_conversation(rounds=2)
        entered = threading.Event()
        with provider_patch('chat', side_effect=stalled(entered, 'Until quit')):
            self.click(tab.chat_input.send_button)
            self.assertTrue(entered.wait(WAIT))
            self.status(tab, 'running')
            task_id = tab.run['id']
            started = time.monotonic()
            with patch.object(self.context, 'shutdown'):  # the store stays open to be read here
                window.request_shutdown()
                pump_until(lambda: window._allow_close, timeout=WAIT)
            self.assertLess(time.monotonic() - started, 10)
            self.assertIsNone(tab.request)
        run = self.storage.db.runs.get_run(task_id)
        self.assertEqual(run['state'], rec.CANCELED)
        texts = [row['content'] for row in self.storage.db.runs.read_events(task_id) if row['type'] == 'TEXT_MESSAGE_START']
        self.assertEqual(texts[-1], 'Until quit')

    def test_a_search_hit_in_a_long_conversation_is_brought_into_view(self):
        from src.widgets.model_conversation_view import ModelConversationTab
        window, tab = self.make_conversation(prompt='seed', rounds=30)
        with provider_patch('chat', side_effect=answer()) as api:
            self.click(tab.chat_input.send_button)
            self.status(tab, 'complete')
            self.assertEqual(api.call_count, 60)
        first = run_from_tree(tab.timeline.session.runs[tab.run['id']].tree())['turns'][0]['message_id']
        saved = ModelConversationTab(self.context, self.runtime.engine,
                                     saved=store_reads.conversation_page(self.storage, tab.strategy.chat_id, first))
        self.tabs.append(saved)
        window.tab_view.set_selected_page(window.tab_view.append(saved))
        saved.show_message(first)
        row_id = f"{tab.run['id']}/message:{first}"
        pump_until(lambda: saved.timeline.row_widget(row_id) is not None and
                   saved.timeline.row_widget(row_id).get_mapped(), timeout=WAIT)
        self.assertFalse(saved.timeline.following)

    def test_layout_resizes_and_long_settings_stay_scrollable(self):
        from test_response_layout import ResponseLayoutTests
        window, tab = self.make_conversation(prompt='seed')

        def resize(width):
            return ResponseLayoutTests.resize(self, window, width)
        resize(1050)
        pump_until(lambda: tab._wide and tab.targets[0].get_width() > 300)
        self.assertAlmostEqual(tab.targets[0].get_width(), tab.targets[1].get_width(), delta=2)
        resize(360)
        pump_until(lambda: not tab._wide and tab.targets[1].system_entry.get_width() > 200)
        tab.targets[0].system_entry.restore_draft('Long instructions ' * 300)
        with provider_patch('chat', side_effect=answer('```python\nresult = compute(value)\n```')):
            tab.start()
            self.status(tab, 'complete')
        tab.summary.set_expanded(True)
        pump_until(lambda: tab.summary.get_child().get_mapped())
        self.assertLessEqual(tab.summary.get_child().get_height(), 310)
        self.assertLessEqual(window.get_width(), 360)
        resize(1050)
        horizontal = tab.timeline.scrolled.get_hadjustment()
        pump_until(lambda: tab.timeline.get_width() > 900)
        self.assertLessEqual(horizontal.get_upper(), horizontal.get_page_size() + 1)


# The tests run again with no database connection (`window_modes`): the window's calls over a socket, the store
# guarded. Those of history, drafts, artifacts and sessions; `test_window_modes` holds the tables to the tests.
NO_DATABASE = {'ConversationUITests': (
    'test_a_prompt_sent_while_its_draft_is_still_being_saved_does_not_come_back_as_the_draft',
    'test_close_saves_the_draft_and_close_while_working_stops_the_run_to_be_continued')}
NO_DATABASE_EXCLUDED: dict = {}
window_modes.no_database(globals(), NO_DATABASE, NO_DATABASE_EXCLUDED)


if __name__ == '__main__':
    unittest.main()
