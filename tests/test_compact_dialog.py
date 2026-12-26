"""Compact, asked for from an agent's tab (step 15, WP-337), in a real window over a real engine, the host's chat
scripted: where the menu's item can be pressed, the dialog's figures and its bound, a compact between runs followed,
stopped, failed and drawn with its figures and its cost, one a run at work is asked, its waiting and what its log says;
and that the tab's status, its run and the Activity window's are the agent's last run's, never the compact's. Needs a
display."""
from gettext import gettext as _
import re
import threading
import unittest
from unittest.mock import patch

from gi.repository import Gdk

from src.activity_window import summary
from src.engine import events as ev
from src.engine import records as rec
from src.engine.errors import UnsupportedOperationError
from src.engine.records import KEEP_WORDS
from src.run_words import cost_words, trimmed_words
from src.widgets import agent_view
from src.widgets import timeline as tl
from src.widgets.answering import compacting
from src.widgets.compact_dialog import ACTION, CompactDialog, size_words
from provider_fixture import provider_patch
from test_agent_view import WAIT, AgentCase, made
from test_chat_view import answer, done, script, texts
from test_trimming import Big
from test_ui import pump_until

SAID = 'Goal: read a to c.\nFacts found: <b>a</b>, b.'


def reading(key):
    def chat(**kwargs):
        yield dict(message={'content': f'Read {key}: ' + 'lorem ipsum ' * 400,
                            'tool_calls': [made('kit_read', key=key)]}, done=False)
        yield done(eval_count=2)
    return chat


def calling(name, **arguments):
    def chat(**kwargs):
        yield dict(message={'content': '', 'tool_calls': [made(name, **arguments)]}, done=False)
        yield done(eval_count=2)
    return chat


class Held:
    """A host's reply held until `release`; `reached` once it is asked."""

    def __init__(self, reply):
        self.reply, self.reached, self.release = reply, threading.Event(), threading.Event()

    def __call__(self, **kwargs):
        self.reached.set()
        self.release.wait(WAIT * 2)
        yield from self.reply(**kwargs)


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class DialogTests(unittest.TestCase):
    """The dialog alone."""
    FIGURES = {'tokens': 12345, 'older': 9000, 'least': 200, 'limit': 65536}

    def test_what_it_says_and_the_bound_of_the_words(self):
        given = []
        dialog = CompactDialog('ready', self.FIGURES, given.append)
        self.assertEqual(dialog.size.get_text(), _('The next request would hold about {0} tokens, {1}% of the model’s '
                                                   'context.').format('12,345', 19))
        self.assertEqual((dialog.get_response_enabled(ACTION), dialog.line.get_visible()), (True, False))
        self.assertEqual(dialog.count.get_text(), _('{0} of {1} characters').format('0', '2,000'))
        buffer = dialog.field.get_buffer()
        buffer.set_text('x' * KEEP_WORDS)
        self.assertTrue(dialog.get_response_enabled(ACTION))
        buffer.set_text('x' * (KEEP_WORDS + 1))
        self.assertFalse(dialog.get_response_enabled(ACTION))
        self.assertTrue(dialog.count.has_css_class('error'))
        buffer.set_text(' The keys. ')
        dialog.emit('response', 'cancel')
        self.assertEqual(given, [])
        dialog.emit('response', ACTION)
        self.assertEqual(given, ['The keys.'])

    def test_too_little_to_win_and_a_run_under_way(self):
        dialog = CompactDialog('nothing', self.FIGURES, lambda words: None)
        self.assertFalse(dialog.get_response_enabled(ACTION))
        dialog.field.get_buffer().set_text('The keys.')
        self.assertFalse(dialog.get_response_enabled(ACTION))
        self.assertEqual(dialog.line.get_text(), _('There is too little earlier work to compact.'))
        dialog = CompactDialog('waits', self.FIGURES, lambda words: None)
        self.assertTrue(dialog.get_response_enabled(ACTION))
        self.assertEqual(dialog.line.get_text(),
                         _('A run is under way: the compact is made before its next request.'))
        self.assertEqual(size_words({'tokens': 1200}),
                         _('The next request would hold about {0} tokens.').format('1,200'))


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class CompactTabTests(AgentCase):
    def worked(self):
        """A tab whose session has a finished run of three readings, a context of 65,536 tokens; (window, tab)."""
        self.storage.db.settings.set('agent.max_output_tokens', 100)
        details = {'capabilities': ['completion', 'thinking', 'tools'], 'context_length': 131072,
                   'parameters': 'num_ctx                        65536'}
        self.enterContext(provider_patch('show_model', return_value=details))
        window, _first = self.window()
        tab = self.conductor(window)
        self.assertFalse(tab.compact_button.get_sensitive())  # no session yet
        self.begin(tab, 'Read them.', reading('a'), reading('b'), reading('c'), answer('All read.'), tools=('kit_read',))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        return window, tab

    def dialog(self, tab):
        """Compact… pressed: the dialog, once the engine has said what it would do."""
        pump_until(lambda: tab.compact_button.get_sensitive(), timeout=WAIT)
        self.click(tab.compact_button)
        pump_until(lambda: isinstance(tab.save_dialog, CompactDialog), timeout=WAIT)
        return tab.save_dialog

    def ask(self, tab, words=''):
        dialog = self.dialog(tab)
        dialog.field.get_buffer().set_text(words)
        dialog.emit('response', ACTION)
        dialog.force_close()
        pump_until(lambda: tab.save_dialog is None, timeout=WAIT)

    def toasts(self, window):
        said = []
        patcher = patch.object(window.toast_overlay, 'add_toast', side_effect=lambda toast: said.append(toast.get_title()))
        patcher.start()
        self.addCleanup(patcher.stop)
        return said

    def notes(self, tab, name):
        return [self.widget(tab, row) for row in self.rows(tab, tl.NOTE) if row.fields.get('name') == name]

    def test_between_runs_it_is_followed_and_drawn_and_the_tab_is_the_last_run_s(self):
        window, tab = self.worked()
        last, calls = tab._newest(), self.chat.call_count
        dialog = self.dialog(tab)
        self.assertRegex(dialog.size.get_text(), r'[\d,]+.*\d+%')
        self.assertTrue(dialog.get_response_enabled(ACTION))
        self.assertEqual(self.chat.call_count, calls)  # a look asks no model
        dialog.force_close()
        pump_until(lambda: tab.save_dialog is None, timeout=WAIT)
        held = Held(answer(SAID))
        self.chat.side_effect = held
        said = self.toasts(window)
        self.ask(tab, 'The keys.')
        self.assertTrue(held.reached.wait(WAIT))
        pump_until(lambda: tab.progress.get_text() == _('Compacting…'), timeout=WAIT)
        # At work it is the tab's, with Stop, and nothing that is an agent's run's.
        self.assertIsNotNone(compacting(tab.timeline))
        self.assertEqual((tab.stop_button.get_visible(), tab.controls.get_visible(), tab.steer_box.get_visible(),
                          tab.compact_button.get_sensitive()), (True, False, False, False))
        self.assertEqual(tab.working_runs(), [compacting(tab.timeline).task_id])
        self.assertIs(tab._newest(), last)
        held.release.set()
        pump_until(lambda: compacting(tab.timeline) is None and tab.progress.get_text() == _('Complete'), timeout=WAIT)
        self.settled(tab)
        self.assertIs(tab._newest(), last)
        self.assertFalse(tab.stop_button.get_visible())
        self.assertIn('The keys.', self.chat.call_args.kwargs['messages'][0]['content'])
        self.assertEqual(said, [])  # the timeline's line says it was done
        note, = self.notes(tab, ev.SUMMARY)
        self.assertEqual(note.title.get_text(), _('Earlier work compacted'))
        words = _('Earlier work was compacted, as you asked: about {0} tokens became about {1}. The next request holds '
                  'about {2}, where it held {3}.')
        self.assertRegex(note.content.get_text(), '^' + re.sub(r'\\{\d\\}', r'\\d+', re.escape(words)) + '$')
        self.assertEqual(note.summary.get_text(), SAID)
        steps = self.rows(tab, tl.STEP)
        self.assertEqual(tab.rows.labels(steps[-1])['heading'], _('Compacting earlier work'))
        self.assertIsNone(tab.rows.labels(steps[-1])['note'])  # a host of one's own: no cost to say
        with patch.object(agent_view, 'spending', return_value=(0.002, False)):
            self.assertEqual(tab.rows.labels(steps[-1])['note'], cost_words(0.002, False))
            self.assertIsNone(tab.rows.labels(steps[0])['note'])  # a run's turn never says it
        # Opened again it is drawn the same, and the next run is sent the summary.
        session, live = tab.strategy.chat_id, self.dump(tab)
        self.close_agent(tab)
        again = self.reopen(window, session)
        self.settled(again)
        self.assertEqual(self.dump(again), live)
        self.assertEqual(again.progress.get_text(), _('Complete'))
        self.begin(again, 'Go on.', answer('Next.'))
        pump_until(lambda: again._newest() is not None and len(self.runs(session)) == 3, timeout=WAIT)
        self.reach(again, rec.COMPLETED)
        self.settled(again)
        self.assertIn(SAID, self.chat.call_args.kwargs['messages'][1]['content'])

    def runs(self, session):
        return self.runtime.engine.read_session({'contextId': session})['runs']

    def test_one_stopped_and_one_failed_are_said_and_the_activity_s_ending_is_the_run_s(self):
        window, tab = self.worked()
        session = tab.strategy.chat_id
        held = Held(answer(SAID))
        self.chat.side_effect = held
        self.ask(tab)
        self.assertTrue(held.reached.wait(WAIT))
        pump_until(lambda: compacting(tab.timeline) is not None and tab.stop_button.get_sensitive(), timeout=WAIT)
        tab.stop()
        # Stopping is said at once; the host's call has the stop once it has come over the socket.
        pump_until(self.chat.call_args.kwargs['cancellable'].is_cancelled, timeout=WAIT)
        held.release.set()
        pump_until(lambda: compacting(tab.timeline) is None and tab.progress.get_text() == _('Complete'), timeout=WAIT)
        self.settled(tab)
        self.assertEqual(self.runs(session)[-1]['state'], rec.CANCELED)
        self.chat.side_effect = answer('')
        self.ask(tab)
        pump_until(lambda: len(self.runs(session)) == 3 and self.runs(session)[-1]['state'] == rec.FAILED, timeout=WAIT)
        self.settled(tab)
        pump_until(lambda: len(self.rows(tab, tl.ENDING)) >= 2, timeout=WAIT)
        failed = self.widget(tab, self.rows(tab, tl.ENDING)[-1])
        self.assertTrue(any('could not be compacted' in text for text in texts(failed)), texts(failed))
        self.assertEqual(tab.progress.get_text(), _('Complete'))
        found = summary(self.runtime.engine, self.runtime.engine.get_session({'contextId': session}))
        self.assertEqual((found.fields['taskId'], found.ending), (tab._newest().task_id, _('completed')))

    def test_a_run_at_work_is_asked_and_the_tab_says_it_waits(self):
        window, tab = self.worked()
        held = Held(reading('d'))
        summarising = Held(answer(SAID))
        self.chat.side_effect = script(held, summarising, answer('End.'))
        self.unfold(tab)
        tab.chat_input.entry.restore_draft('Go on.')
        tab.draft.changed()
        pump_until(lambda: tab.run_button.get_sensitive(), timeout=WAIT)
        self.click(tab.run_button)
        self.assertTrue(held.reached.wait(WAIT))
        self.status(tab, 'running')
        said = self.toasts(window)
        dialog = self.dialog(tab)
        self.assertEqual(dialog.line.get_text(), _('A run is under way: the compact is made before its next request.'))
        dialog.force_close()
        pump_until(lambda: tab.save_dialog is None, timeout=WAIT)
        self.ask(tab)
        pump_until(lambda: said == [_('Compact waits for the run’s next request.')], timeout=WAIT)
        pump_until(lambda: _('Compact waits for the next request…') in tab.progress.get_text(), timeout=WAIT)
        held.release.set()
        self.assertTrue(summarising.reached.wait(WAIT))
        summarising.release.set()
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.assertEqual(tab.progress.get_text(), _('Complete'))
        self.assertEqual(len(self.notes(tab, ev.SUMMARY)), 1)
        self.assertEqual(len(self.runs(tab.strategy.chat_id)), 2)

    def test_old_results_trimmed_are_a_line_and_the_timeline_keeps_them_whole(self):
        """WP-341: how many and how much, plain, with no summary to show; the results themselves are as they were."""
        self.kit['kit_big'] = Big()
        self.runtime.context.tools.register('big', [self.kit['kit_big']])
        self.context.directory.apply_tools(self.runtime.engine.list_tools())
        self.storage.db.settings.set('agent.max_output_tokens', 100)
        self.enterContext(provider_patch('show_model', return_value={
            'capabilities': ['completion', 'thinking', 'tools'], 'context_length': 131072, 'parameters': 'num_ctx 16000'}))
        window, _first = self.window()
        tab = self.conductor(window)
        self.begin(tab, 'Read them.', *[calling('kit_big', key=f'k{number}') for number in range(10)], answer('All read.'),
                   tools=('kit_big',))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.assertEqual(self.notes(tab, ev.SUMMARY), [])
        pump_until(lambda: self.notes(tab, ev.TRIMMED), timeout=WAIT)
        note = self.notes(tab, ev.TRIMMED)[0]
        tokens = note.row.fields['value']['tokens']
        self.assertEqual((note.title.get_text(), note.content.get_text(), note.expander.get_visible()),
                         (_('Old tool results trimmed'), trimmed_words(note.row.fields), False))
        self.assertIn(str(tokens['after']), note.content.get_text())
        shown = [str(row.fields.get('result')) for row in self.rows(tab, tl.TOOL) if row.fields.get('name') == 'kit_big']
        self.assertEqual(len(shown), 10)
        self.assertTrue(all('line 129' in text and 'left out here' not in text for text in shown))

    def test_one_left_undone_is_a_line_and_a_refusal_a_toast(self):
        window, tab = self.worked()
        held = Held(answer('End.'))
        self.chat.side_effect = held
        tab.chat_input.entry.restore_draft('Go on.')
        tab.draft.changed()
        self.unfold(tab)
        pump_until(lambda: tab.run_button.get_sensitive(), timeout=WAIT)
        self.click(tab.run_button)
        self.assertTrue(held.reached.wait(WAIT))
        self.status(tab, 'running')
        self.ask(tab)
        pump_until(lambda: _('Compact waits for the next request…') in tab.progress.get_text(), timeout=WAIT)
        held.release.set()
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        note, = self.notes(tab, ev.COMPACT)
        self.assertEqual((note.title.get_text(), note.content.get_text(), note.expander.get_visible()),
                         (_('Compact'), _('Compact was not made: the run stopped or ended before its next request.'), False))
        self.assertEqual(tab.progress.get_text(), _('Complete'))
        said = self.toasts(window)
        with patch.object(self.runtime.engine, 'compact_session', side_effect=UnsupportedOperationError('No.')):
            pump_until(lambda: tab.compact_button.get_sensitive(), timeout=WAIT)
            self.click(tab.compact_button)
            pump_until(lambda: said == [_('The session was not compacted: {0}').format('No.')], timeout=WAIT)
        self.assertIsNone(tab.save_dialog)

    def test_a_run_that_waits_cannot_be_compacted_and_the_item_says_why(self):
        window, tab = self.worked()
        held = Held(reading('d'))
        self.chat.side_effect = script(held, answer('End.'))
        self.unfold(tab)
        tab.chat_input.entry.restore_draft('Go on.')
        tab.draft.changed()
        pump_until(lambda: tab.run_button.get_sensitive(), timeout=WAIT)
        self.click(tab.run_button)
        self.assertTrue(held.reached.wait(WAIT))
        self.status(tab, 'running')
        engine = tab.engine.current  # the switch passes a call on to it
        asked, pause = threading.Event(), engine.pause

        def paused(params):
            try:
                return pause(params)
            finally:
                asked.set()
        with patch.object(engine, 'pause', paused):
            tab.pause()
            # The pause goes to the engine on another thread: the reply is let go only once the engine has it, or
            # a run on a slow machine ends before it is asked to pause.
            pump_until(asked.is_set, timeout=WAIT)
        held.release.set()
        self.status(tab, 'paused')
        pump_until(lambda: not tab.compact_button.get_sensitive() and tab.compact_button.get_tooltip_text() == _(
            'A run of this session waits for an answer. Answer it or stop it first, then compact.'), timeout=WAIT)
        self.click(tab.stop_button)
        self.reach(tab, rec.CANCELED)
        pump_until(lambda: tab.compact_button.get_sensitive(), timeout=WAIT)
        self.assertIsNone(tab.compact_button.get_tooltip_text())


if __name__ == '__main__':
    unittest.main()
