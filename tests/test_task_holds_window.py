"""The two questions about a task of a project's plan that changed (step 25, WP-465), in the Agents tab: as a run begins that waited in the queue, drawn as a run's questions
are, and over the answer to a waiting call, after the hosts' where both are due. The words are an outside party's and shown as they are. Scripted answers only. Needs a display."""
from gettext import gettext as _
import unittest
from unittest.mock import patch

from gi.repository import Gdk

from src import task_words
from src.engine import records as rec
from src.widgets import task_line, timeline as tl
from src.widgets.task_question import DO_NOT_RUN, RUN
from test_agent_view import made
from test_changed_host_window import ChangedCase
from test_chat_view import answer, calls
from test_project_asking import FAR
from test_sent_for_window import TWO_WAYS
from test_session_projects import WAIT
from test_ui import pump_until

NEW = '<b>A & b</b> %s {0}'
WRITES = (calls(made('kit_write', key='k', lines=['x'])), answer('Written.'))


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class TaskQuestionTests(ChangedCase):
    def setUp(self):
        super().setUp()
        # A press of Run counts as soon as the tab says what was changed between two runs, which these tests do just before (`test_task_line` has the time it takes).
        self.stack.enter_context(patch.object(task_line, 'READ_SECONDS', 0.0))

    def on_task(self, window):
        """An agent's tab whose session is to do a task of a plan, one message sent before."""
        tab = self.alone(window, 'agent')
        self.begin(tab, 'Look.', answer('Looked.'), tools=('kit_write',))
        self.reach(tab, rec.COMPLETED)
        self.idle(tab)
        project = self.engine.put_project({'name': 'Heron'})['project']['id']
        self.plan = self.engine.put_project_plan({'projectId': project, 'name': 'One'})['plan']['id']
        self.engine.change_plan_tasks({'id': self.plan, 'changes': [{'text': 'First'}]})
        self.engine.update_session({'contextId': tab.strategy.chat_id, 'projectId': project, 'planId': self.plan, 'planWork': {'for': 'task', 'task': 1}})
        self.first = self.newest_task(tab)
        self.chat.reset_mock()
        return tab

    def task(self):
        return self.engine.get_project_plan({'id': self.plan})['tasks'][0]

    def reword(self, text):
        self.engine.change_plan_tasks({'id': self.plan, 'changes': [{'number': 1, 'revision': self.task()['revision'], 'text': text}]})

    def run_waits(self, tab, *replies):
        # As the person sees it: the tab has read what somebody reworded just before, or the message is not sent (`test_task_line`).
        self.show_panel(tab, 'plan')
        pump_until(lambda: tab.works_on.get_mapped() and tab.works_on.still() and tab.works_on.revision() == self.task()['revision'], timeout=WAIT)
        self.begin(tab, 'Do it.', *replies, tools=('kit_write',))
        pump_until(lambda: self.newest_task(tab) != self.first, timeout=WAIT)
        task_id = self.newest_task(tab)
        pump_until(lambda: self.state(task_id) in rec.WAITING, timeout=WAIT)
        return task_id

    def over(self, tab, response):
        """The question over the answer, answered; its heading and its body."""
        asked = tab.answers.tasks
        pump_until(lambda: asked.dialog is not None and asked.dialog.get_mapped(), timeout=WAIT)
        dialog = asked.dialog
        self.assertEqual((dialog.get_default_response(), dialog.get_close_response(), dialog.get_body_use_markup(), dialog.get_heading_use_markup()),
                         (DO_NOT_RUN, 'close', False, False))
        self.assertEqual([dialog.get_response_label(each) for each in (DO_NOT_RUN, RUN)], [_('Do Not Run'), _('Run It All the Same')])
        return self.ended(dialog, response)

    def ends(self, tab, task_id, state=rec.COMPLETED):
        pump_until(lambda: self.state(task_id) == state, timeout=WAIT)
        self.settled(tab)

    def allow(self, tab):
        self.press(self.question(tab).large, _('Allow Once'))

    def test_the_answer_is_asked_about_with_both_texts_and_the_call_is_run_or_not(self):
        window, _tab = self.opens()
        tab = self.on_task(window)
        for response, writes in ((DO_NOT_RUN, 0), (RUN, 1)):
            with self.subTest(response=response):
                self.kit['kit_write'].calls.clear()
                task_id = self.run_waits(tab, *WRITES)
                old, new = self.task()['text'], f'{NEW} {response}'
                self.reword(new)
                self.allow(tab)
                heading, body = self.over(tab, 'close')
                self.assertEqual(heading, _('Run It All the Same?'))
                self.assertEqual(body.split('\n\n')[0], '\n'.join((
                    _('Task {number} of the plan was reworded.').format(number=1), _('It was: {text}').format(text=old), _('It is now: {text}').format(text=new))))
                pump_until(lambda: not tab.answers.answering, timeout=WAIT)
                self.assertIn(self.state(task_id), rec.WAITING)
                self.assertEqual((self.kit['kit_write'].calls, tab.error), ([], ''))
                self.allow(tab)
                self.over(tab, response)
                self.ends(tab, task_id)
                self.assertEqual(len(self.kit['kit_write'].calls), writes)
                self.first = task_id  # the next message goes by the words both answers were given for

    def test_the_hosts_are_asked_about_first_and_the_task_after_them_once_each(self):
        window, _tab = self.opens()
        tab = self.on_task(window)
        self.kit['kit_write'].calls.clear()
        task_id = self.run_waits(tab, *WRITES)
        self.reword(NEW)
        self.host_is(window, url=FAR)
        self.allow(tab)
        self.asked(tab, 'yes', TWO_WAYS)
        self.over(tab, RUN)
        self.ends(tab, task_id)
        self.assertIsNone(tab.project.giving.question)
        self.assertEqual((self.reached(), len(self.kit['kit_write'].calls)), ([self.near, FAR], 1))

    def test_changed_again_while_it_is_asked_it_asks_again_and_goes_with_the_tab(self):
        window, _tab = self.opens()
        tab = self.on_task(window)
        task_id = self.run_waits(tab, *WRITES)
        self.reword('Second')
        self.allow(tab)
        asked = tab.answers.tasks
        pump_until(lambda: asked.dialog is not None and asked.dialog.get_mapped(), timeout=WAIT)
        first = asked.dialog
        self.reword('Third')
        self.ended(first, RUN)
        pump_until(lambda: asked.dialog is not None and asked.dialog is not first and asked.dialog.get_mapped(), timeout=WAIT)
        self.assertIn(_('It is now: {text}').format(text='Third'), asked.dialog.get_body())
        tab.answers.close()
        self.assertIsNone(asked.dialog)
        self.assertEqual(self.kit['kit_write'].calls, [])
        self.assertIn(self.state(task_id), rec.WAITING)

    def test_a_run_that_has_not_begun_asks_on_a_card_and_is_stopped_or_goes_on(self):
        window, _tab = self.opens()
        tab = self.on_task(window)
        store = self.runtime.engine.inner.plan_work_store
        begin = store.begin
        for words, state, label in ((NEW, rec.FAILED, _('Stop')), (NEW + ' 2', rec.COMPLETED, _('Go On with the New Words'))):
            with self.subTest(state=state):
                old, changed, self.revision = self.task()['text'], [], self.task()['revision']

                def meanwhile(*args, words=words, changed=changed, **named):
                    if not changed:
                        changed.append(True)  # on the engine's worker, so in its store
                        self.storage.db.project_tasks.change(self.plan, [{'number': 1, 'revision': self.revision, 'text': words}], 'person')
                    return begin(*args, **named)
                self.chat.reset_mock()
                with patch.object(store, 'begin', meanwhile):
                    task_id = self.run_waits(tab, answer('Done.'))
                pump_until(lambda: self.rows(tab, tl.INTERRUPT) and self.question(tab).buttons, timeout=WAIT)
                row = self.question(tab)
                self.assertEqual([button.get_label() for button in row.buttons], [_('Go On with the New Words'), _('Stop')])
                self.assertFalse(row.message.get_use_markup())
                self.assertEqual(row.message.get_text().split('\n')[:3], [task_words.what({'number': 1, 'out': False, 'done': False, 'was': {'text': old}, 'now': {'text': words}}),
                                                                          _('It was: {text}').format(text=old), _('It is now: {text}').format(text=words)])
                self.assertEqual(self.chat.call_count, 0)
                pump_until(lambda: self.question(tab).buttons[0].get_sensitive(), timeout=WAIT)
                self.click(next(button for button in self.question(tab).buttons if button.get_label() == label))
                self.ends(tab, task_id, state)
                self.assertEqual(self.chat.call_count, int(state == rec.COMPLETED))
                self.first = task_id
                if state == rec.FAILED:
                    self.reword(old)


del ChangedCase

if __name__ == '__main__':
    unittest.main()
