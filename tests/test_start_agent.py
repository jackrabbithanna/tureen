"""**Start Agent…** (step 25, WP-472) from the window of a project's plan, from an opened task and beside the free tasks on the project's page: what is offered as a task is free, begun, held, done and taken out, in a
plan that is finished and in an archived project; the tab it opens, one for two presses, with nothing sent; and where the keyboard's focus goes as what had it goes. What that tab says and does is `test_task_line`'s.
Needs a display."""
import os
import tempfile
import unittest
from gettext import gettext as _, ngettext

from gi.repository import Gdk

from src import plan_messages
from src.engine import records as rec
from src.project_task_store import AGENT
from src.task_states import DO_TASK, REVIEW
from src.widgets.project_parts import holds_focus
from src.widgets.works_on import ALL_OF_IT
from test_chat_view import answer
from test_plans_part import PagePlansCase
from test_project_asking import FAR, AskingCase
from test_session_projects import MARKUP, WAIT
from test_ui import pump_until
from test_works_on import STORE


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class StartCase(PagePlansCase):
    def setUp(self):
        super().setUp()
        self.one = self.plan(MARKUP)
        self.tasks(self.one, 'First', 'Second <b>&', 'Third')

    def agents_tabs(self):
        return self.main.sections['agents'].tabs()

    def started(self, press):
        """The one tab that two presses open, with its message not sent."""
        before, asked = len(self.agents_tabs()), self.chat.call_count
        press()
        pump_until(lambda: len(self.agents_tabs()) > before, timeout=WAIT)
        press()
        pump_until(lambda: self.context.services.idle, timeout=WAIT)
        self.assertEqual(len(self.agents_tabs()), before + 1)
        tab = self.taken(self.main, 'agent')
        self.assertIs(tab, self.agents_tabs()[-1])
        pump_until(lambda: tab.works_on.still() and tab.works_on.plans is not None or not tab.works_on.line.get_visible(), timeout=WAIT)
        self.assertEqual((tab.project.project_id, tab.sending, tab.strategy.chat_id, self.chat.call_count), (self.project, None, None, asked))
        return tab

    def task_of(self, number):
        found = self.reads(self.one)
        return next(task for task in [*found['tasks'], *found['tasksOut']] if task['number'] == number)

    def has(self, window, met):
        try:
            pump_until(lambda: window.still() and met(), timeout=WAIT)
        except AssertionError:
            self.fail(f'{[(row.get_title(), row.get_subtitle()) for (what, _n), row in window.tasks.list.rows.items() if what == "task"]} {window.failure.get_text()!r} {window.still()}')

    def unfolded(self, window, number):
        row = window.tasks.row(number)
        row.set_expanded(True)
        self.has(window, lambda: row.details is not None)
        return row.details

    def by_agent(self, number, status):
        """A task marked by an agent whose run has ended; its session."""
        session, run = self.worked()
        found = self.task_of(number)
        self.db.project_tasks.change(self.one, [{'number': number, 'revision': found['revision'], 'state': found['state'], 'status': status}], AGENT, session, run)
        self.moved(self.one)
        return session


class WindowTests(StartCase):
    def test_from_the_plan_with_a_document_and_with_none_and_not_from_one_that_is_finished_or_of_an_archived_project(self):
        bare = self.plan('Bare', text=None)
        for plan_id, button in ((self.one, 'start_button'), (bare, 'start_here')):
            with self.subTest(button=button):
                window = self.open(plan_id, None if plan_id == bare else 1)
                start, other = getattr(window, button), window.start_here if button == 'start_button' else window.start_button
                pump_until(start.get_mapped, timeout=WAIT)
                self.assertFalse(other.get_mapped())
                tab = self.started(lambda start=start: start.emit('clicked'))
                plan = self.reads(plan_id)
                self.assertEqual((tab.chat_input.entry.read_draft(), tab.draft.plan['planWork'], tab.works_on.line.get_visible()), (plan_messages.on_plan(plan), ALL_OF_IT, False))
                self.assertTrue(start.grab_focus())
                self.engine.put_project_plan({'id': plan_id, 'finished': True})
                self.has(window, lambda start=start: not start.get_visible())
                self.assertEqual([name for name in ('start_button', 'start_here', 'write_button', 'edit_button') if holds_focus(getattr(window, name))], [])
                self.engine.put_project_plan({'id': plan_id, 'finished': False})
                self.has(window, start.get_visible)
        self.engine.put_project({'id': self.project, 'archived': True})
        self.has(window, lambda: not window.start_here.get_visible())

    def test_an_opened_task_offers_what_goes_with_how_it_stands(self):
        window = self.open(self.one, 1)
        details = self.unfolded(window, 2)

        def offered():
            return details.start.get_visible(), details.review.get_visible()
        self.assertEqual(offered(), (True, False))
        tab = self.started(lambda: details.start.emit('clicked'))
        self.assertEqual((tab.draft.plan['planWork'], tab.chat_input.entry.read_draft()),
                         ({'for': DO_TASK, 'task': 2, 'revision': self.task_of(2)['revision']}, plan_messages.to_do(self.reads(self.one), self.task_of(2))))
        # An agent has it: that is shown, or what it does is reviewed, and the keyboard's focus is at neither.
        window.present()
        self.assertTrue(details.start.grab_focus())
        session, run = self.at_work(self.one, 'At work', 2)
        self.has(window, lambda: offered() == (False, True))
        self.assertFalse(holds_focus(details.review) or holds_focus(details.session))
        pump_until(lambda: details.session.get_first_child().show_button.get_visible(), timeout=WAIT)
        tab = self.started(lambda: details.review.emit('clicked'))
        self.assertEqual((tab.draft.plan['planWork']['for'], tab.chat_input.entry.read_draft()), (REVIEW, plan_messages.to_review(self.reads(self.one), self.task_of(2))))
        # Its run ended without marking it: free again, with who had it.
        self.assertTrue(details.review.grab_focus())
        self.by_agent(3, 'in_progress')
        interrupted = self.unfolded(window, 3)
        self.has(window, lambda: interrupted.start.get_visible() and not interrupted.review.get_visible())
        self.change(self.one, 3, status='done')
        self.has(window, lambda: (interrupted.start.get_visible(), interrupted.review.get_visible()) == (False, True))
        # A finished plan offers the review alone, and an archived project nothing.
        first = self.unfolded(window, 1)
        self.assertTrue(first.start.get_visible())
        self.engine.put_project_plan({'id': self.one, 'finished': True})
        self.has(window, lambda: not first.start.get_visible())
        self.assertEqual((first.review.get_visible(), interrupted.review.get_visible()), (False, True))
        tab = self.started(lambda: interrupted.review.emit('clicked'))
        self.assertIsNone(tab.works_on.line.drawn.trouble)
        self.engine.put_project({'id': self.project, 'archived': True})
        self.has(window, lambda: not interrupted.review.get_visible())


class PageTests(StartCase):
    def rows_of(self, page):
        """By the task's number, whether its row has Show and whether it has Start Agent…."""
        return {key[1]: (row.show_button.get_visible(), row.start_button.get_visible()) for key, row in page.plans.plans.rows[self.one].opened.list.rows.items() if key[0] == 'task'}

    def test_beside_each_free_task_and_none_where_an_agent_has_or_had_it_or_the_project_is_archived(self):
        self.change(self.one, 1, section={'version': 1, 'name': next(each['name'] for each in self.engine.project_plan_version({'id': self.one, 'version': 1})['sections'] if each['words'] == STORE)})
        page = self.section()
        page.plans.plans.rows[self.one].set_expanded(True)
        self.assertEqual(self.rows_of(page), {1: (False, True), 2: (False, True), 3: (False, True)})
        row = page.plans.plans.rows[self.one].opened.list.rows[('task', 1)]
        tab = self.started(lambda: row.start_button.emit('clicked'))
        text = tab.chat_input.entry.read_draft()
        self.assertEqual(text, plan_messages.to_do(self.reads(self.one), self.task_of(1)))
        self.assertTrue(text.endswith(_('Its section in the document: “{section}”').format(section=STORE)))
        self.assertEqual(tab.draft.plan['planWork'], {'for': DO_TASK, 'task': 1, 'revision': self.task_of(1)['revision']})
        page = self.section()
        self.assertTrue(row.start_button.grab_focus())
        self.at_work(self.one, 'At work', 1)
        self.by_agent(2, 'in_progress')
        page = self.section()
        self.settles(lambda page: self.rows_of(page) == {1: (True, False), 2: (True, False), 3: (False, True)})
        # Of a task that goes from the list, the focus goes to no button that starts another.
        rows = page.plans.plans.rows[self.one].opened.list.rows
        self.assertTrue(rows[('task', 3)].start_button.grab_focus())
        self.tasks(self.one, 'Fourth')
        self.settles(lambda page: ('task', 4) in rows or ('task', 4) in page.plans.plans.rows[self.one].opened.list.rows)
        self.change(self.one, 3, out=True)
        self.settles(lambda page: 3 not in self.rows_of(page))
        self.assertFalse(any(holds_focus(each.start_button) for key, each in page.plans.plans.rows[self.one].opened.list.rows.items() if key[0] == 'task'))
        self.engine.put_project({'id': self.project, 'archived': True})
        self.settles(lambda page: self.rows_of(page) == {1: (True, False), 2: (True, False), 4: (False, False)})

    def test_the_project_s_defaults_are_taken_and_a_folder_that_is_not_granted_is_said(self):
        with tempfile.TemporaryDirectory(prefix='tureen-start-') as root:
            work = os.path.join(os.path.realpath(root), 'work')
            os.makedirs(work)
            self.db.folders.environ = {'HOME': os.path.realpath(root)}
            self.engine.put_project({'id': self.project, 'folder': work, 'defaults': {'instructions': 'Be brief.'}})
            page = self.section()
            page.plans.plans.rows[self.one].set_expanded(True)
            row = page.plans.plans.rows[self.one].opened.list.rows[('task', 1)]
            tab = self.started(lambda: row.start_button.emit('clicked'))
            pump_until(lambda: not tab.project.giving.taking and tab._folder == work, timeout=WAIT)
            self.assertEqual((tab._project_given['text'], tab.draft.plan['planWork']['task'], tab.works_on.line.get_visible()), ('Be brief.', 1, True))
            pump_until(lambda: tab.grant_button.get_visible(), timeout=WAIT)
            self.assertFalse(tab.run_button.get_sensitive())


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class AskedTests(AskingCase):
    def test_a_default_that_leads_elsewhere_is_asked_about_and_the_task_and_its_message_stay(self):
        window, _tab = self.opens()
        project = self.put('Garden', defaults={'agent': self.agent(target=self.model(), tools=['kit_read'])})
        plan = self.engine.put_project_plan({'projectId': project, 'name': MARKUP})['plan']['id']
        self.engine.change_plan_tasks({'id': plan, 'changes': [{'text': 'First'}]})
        self.host_is(window, url=FAR)
        found = self.engine.get_project_plan({'id': plan})
        text = plan_messages.to_do(found, found['tasks'][0])
        tab = window.new_agent_on_plan(found, {'for': DO_TASK, 'task': 1}, text, found['tasks'][0])
        self.settles(tab)
        self.assertEqual(tab.chat_input.entry.read_draft(), text)
        self.begin(tab, text, answer('Done.'))
        heading, _parts = self.asked(tab, 'cancel')
        self.assertEqual(heading, ngettext('Use This Model?', 'Use These Models?', 1))
        self.idle(tab)
        self.assertEqual((tab.strategy.chat_id, tab.chat_input.entry.read_draft(), tab.draft.plan['planWork']['task'], tab.works_on.line.drawn.task), (None, text, 1, 'First'))
        self.click(tab.run_button)
        self.asked(tab, 'yes')
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        works = self.engine.get_session({'contextId': tab.strategy.chat_id})
        self.assertEqual((works['planId'], works['planWork']['for'], works['planWork']['task']), (plan, DO_TASK, 1))


if __name__ == '__main__':
    unittest.main()
