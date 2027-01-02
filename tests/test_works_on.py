"""Works On and Is Sent at the head of an agent's tab's Plan panel (step 25, WP-467), from a real window over a real engine, the host's answers scripted:
a plan chosen before the first run, kept with the draft and sent as Is Sent says with the tokens the tab named; changed between two runs with Run pressed at
once, and in another window; a plan renamed, finished and deleted while it is chosen; a tab moved to another project; the switch off; a task done, reworded
and taken out between two runs, and taken off; what is said of the room; many plans, a name with markup, right to left and narrow; and the plan's part in What
Is Sent. Needs a display."""
import unittest
from gettext import gettext as _
from unittest.mock import Mock, patch

from gi.repository import Gdk, Gtk

from src.agent import presets
from src.agent.saved import SMALL_ID
from src.drafts import read_draft
from src.settings_policy import PROJECT_PLANS_ASKING
from src.tools.project_plan_changes import UPDATE_PROJECT_TASKS
from src.widgets import task_line
from src.widgets.project_parts import holds_focus
from src.widgets.what_is_sent import PARTS, PLAN, plan_lines, unquoted
from src.widgets.works_on import ALL_OF_IT, NEW, NewPlanDialog
from provider_fixture import provider_patch
from test_agent_view import made
from test_chat_view import answer, calls
from test_session_projects import GOES_ON, KEEPS, MARKUP, NO_PLANS, PLANS, STAYS, WAIT, ProjectWindowCase
from test_ui import pump_until

STORE, CONTEXT = 'The store', 65536
TEXT = f'# Release\n\nWhat is released.\n\n## {STORE}\n\nKeep it small.\n\n## Testing\n\nEach change has a test.\n'
ROOM = {'context': 4096, 'instructions': 900, 'tools': 1500, 'conversation': 0, 'notes': 0, 'ownPlan': None, 'message': 0, 'output': 1024, 'result': 256}


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class WorksOnCase(ProjectWindowCase):
    def setUp(self):
        super().setUp()
        # The host says how much the model's context holds without having loaded it.
        self.stack.enter_context(provider_patch('show_model', return_value={
            'capabilities': ['completion', 'thinking', 'tools'], 'context_length': 131072, 'parameters': f'num_ctx                        {CONTEXT}'}))
        self.stack.enter_context(patch.object(task_line, 'READ_SECONDS', 0.0))  # what changed is to be read before Run counts, which `test_task_line` looks at
        self.project = self.put(MARKUP)

    def plan(self, name='One', project=None, text=TEXT):
        plan_id = self.engine.put_project_plan({'projectId': project or self.project, 'name': name})['plan']['id']
        if text:
            self.engine.write_plan_version({'id': plan_id, 'text': text, 'from': None})
        return plan_id

    def tasks(self, plan_id, *words):
        self.engine.change_plan_tasks({'id': plan_id, 'changes': [{'text': each} for each in words]})

    def change(self, plan_id, number, **fields):
        found = self.engine.get_project_plan({'id': plan_id})
        task = next(task for task in [*found['tasks'], *found['tasksOut']] if task['number'] == number)
        state = {'state': task['state']} if 'status' in fields else {}
        self.engine.change_plan_tasks({'id': plan_id, 'changes': [{'number': number, 'revision': task['revision'], **state, **fields}]})

    def tab(self, **fields):
        """An agent's tab of the project, its Plan panel in view and read."""
        self.shown, _first = self.opens()
        self.shown.new_in_project('agent', self.project)
        tab = self.taken(self.shown, 'agent')
        self.show_panel(tab, 'plan')
        self.still(tab)
        return tab

    def still(self, tab, met=lambda: True):
        head = tab.works_on
        try:
            self._still(tab, head, met)
        except AssertionError:
            self.fail(f'{(head.figure or {}).get("plan")} {head.works} {head.next} {head.notice.get_label()} {head.still()} {head._wants} {head.busy} {head.get_mapped()} {self.names(tab)}')

    def _still(self, tab, head, met):
        pump_until(lambda: head.still() and self.context.services.idle and head.plans is not None and head.sent_row.get_subtitle() != _('Loading…')
                   and not (head.stands() is not None and head.figure is None and tab.plans_on() and not head.busy) and met(), timeout=WAIT)

    def names(self, tab):
        model = tab.works_on.plan_row.get_model()
        return [model.get_string(at) for at in range(model.get_n_items())]

    def pick(self, tab, plan_id, settle=True):
        row = tab.works_on.plan_row
        row.set_selected(tab.works_on._entries.index(plan_id))
        if settle:
            self.still(tab)

    def chosen(self, tab):
        return tab.works_on._entries[tab.works_on.plan_row.get_selected()]

    def send(self, tab, sent, settle=True):
        tab.works_on.sent_row.set_selected(('automatic', 'whole', 'sections').index(sent))
        if settle:
            self.still(tab)

    def runs(self, tab, words='Go on.'):
        """Run pressed, and its run ended; what it was told of the plan."""
        before = self.newest_run(tab)[0]
        self.write(tab, words)
        self.click(tab.run_button)
        pump_until(lambda: tab.strategy.chat_id is not None and self.newest_run(tab)[0] > before and tab.sending is None and self.engine.idle
                   and self.context.services.idle, timeout=WAIT)
        self.settled(tab)
        return self.told(tab)

    def hold(self):
        import threading
        entered, release = threading.Event(), threading.Event()
        done = answer('Done.')

        def chat(**kwargs):
            entered.set()
            release.wait(WAIT)
            return done(**kwargs)
        chat.entered, chat.release = entered, release
        self.addCleanup(release.set)
        return chat

    def told(self, tab):
        return self.engine.run_instructions({'contextId': tab.strategy.chat_id}).get('plan')

    def session(self, tab):
        found = self.engine.get_session({'contextId': tab.strategy.chat_id})
        return found['planId'], found['planSent'], found['planWork']


class ChoiceTests(WorksOnCase):
    def test_chosen_before_the_first_run_it_is_kept_with_the_draft_and_sent_as_the_tab_said(self):
        one, two = self.plan(), self.plan('Two')
        tab = self.tab()
        head = tab.works_on
        self.assertEqual(self.names(tab), [_('None'), '1. One', '2. Two', _('New Plan…')])
        self.assertEqual((self.chosen(tab), head.sent_row.get_visible(), head.task_row.get_visible()), (None, False, False))
        self.pick(tab, two)
        self.assertTrue(head.sent_row.get_visible())
        for sent in ('sections', 'whole'):
            self.send(tab, sent)
            self.assertEqual(tab.draft.plan, {'planId': two, 'planSent': sent, 'planWork': ALL_OF_IT})
        self.write(tab, 'Look at the plan.')
        self.still(tab)
        pump_until(lambda: (read_draft(self.engine, tab.draft.id) or {}).get('plan') == tab.draft.plan, timeout=WAIT)
        figure = head.figure['plan']
        self.assertEqual(head.sent_row.get_subtitle(), _('About {n} tokens').format(n=f'{figure["tokens"]:,}'))
        told = self.runs(tab, 'Look at the plan.')
        self.assertEqual((told['planId'], told['sent'], told['tokens'], told['text']), (two, 'whole', figure['tokens'], figure['text']))
        self.assertEqual(self.session(tab), (two, 'whole', ALL_OF_IT))
        # The tab goes on from the session: what the next would be sent is only what is new.
        self.still(tab, lambda: head.figure['plan']['goesOn'])
        self.assertIn(_('Only what is new: the rest was given before.'), head.notes.get_label())
        self.assertEqual(self.chosen(tab), two)
        self.assertNotEqual(one, two)

    def test_a_draft_opened_again_has_its_plan_and_one_with_no_text_is_no_saved_work(self):
        from src.records import has_saved_work
        one = self.plan()
        tab = self.tab()
        self.pick(tab, one)
        self.assertFalse(has_saved_work(tab.draft.snapshot()))
        self.write(tab, 'Later.')
        tab.draft.flush()
        pump_until(lambda: (read_draft(self.engine, tab.draft.id) or {}).get('plan') is not None, timeout=WAIT)
        draft_id = tab.draft.id
        section = self.shown.section_of(tab)
        section.tab_view.close_page(section.tab_view.get_page(tab))
        pump_until(lambda: tab not in self.shown.tabs() and draft_id in self.shown.sections['agents'].history.draft_rows, timeout=WAIT)
        self.shown.open_draft(draft_id)
        again = self.taken(self.shown, 'agent')
        self.show_panel(again, 'plan')
        self.still(again)
        self.assertEqual((again.project.project_id, self.chosen(again)), (self.project, one))

    def test_changed_between_two_runs_with_run_pressed_at_once(self):
        one, two = self.plan(), self.plan('Two')
        tab = self.tab()
        self.pick(tab, one)
        self.assertEqual(self.runs(tab, 'Begin.')['planId'], one)
        self.still(tab)
        self.write(tab, 'Now the other.')
        pump_until(lambda: tab.run_button.get_sensitive(), timeout=WAIT)
        before = self.newest_run(tab)[0]
        self.pick(tab, two, settle=False)
        self.send(tab, 'sections', settle=False)
        tab.run_button.emit('clicked')  # both are still to be written
        self.assertIsNone(tab.sending)
        pump_until(lambda: self.newest_run(tab)[0] > before and self.engine.idle and not tab.works_on.busy, timeout=WAIT)
        told = self.told(tab)
        self.assertEqual((told['planId'], told['sent']), (two, 'sections'))
        self.assertEqual(self.session(tab), (two, 'sections', ALL_OF_IT))

    def test_a_choice_refused_is_said_and_the_one_that_stands_is_shown(self):
        one, two = self.plan(), self.plan('Two')
        tab = self.tab()
        self.pick(tab, one)
        self.runs(tab, 'Begin.')
        self.still(tab)
        before = self.newest_run(tab)[0]
        self.write(tab, 'Now the other.')
        pump_until(lambda: tab.run_button.get_sensitive(), timeout=WAIT)
        self.engine.delete_project_plan({'id': two})
        self.pick(tab, two, settle=False)
        tab.run_button.emit('clicked')
        self.still(tab, lambda: self.chosen(tab) == one)
        self.assertEqual(tab.works_on.notice.get_label(), _('There is no such plan.'))
        self.assertEqual((self.newest_run(tab)[0], tab.chat_input.entry.read_draft()), (before, 'Now the other.'))

    def test_new_plan_asks_for_a_name_and_chooses_it(self):
        self.plan()
        tab = self.tab()
        self.pick(tab, NEW, settle=False)
        self.assertIsNone(self.chosen(tab))
        dialog = tab.save_dialog
        self.assertIsInstance(dialog, NewPlanDialog)
        pump_until(dialog.get_mapped, timeout=WAIT)
        self.assertFalse(dialog.create_button.get_sensitive())
        dialog.name_row.set_text('One')
        dialog.act()
        pump_until(lambda: dialog.notice.get_visible(), timeout=WAIT)  # the name is taken
        self.assertFalse(dialog.closed)
        dialog.name_row.set_text('<i>Three</i> & more')
        dialog.act()
        pump_until(lambda: dialog.closed, timeout=WAIT)
        self.still(tab, lambda: self.chosen(tab) is not None)
        made = next(row for row in self.engine.list_project_plans({'projectId': self.project})['plans'] if row['number'] == 2)
        self.assertEqual((made['name'], self.chosen(tab), tab.works_on.plan_row.get_subtitle()), ('<i>Three</i> & more', made['id'], '2. <i>Three</i> & more'))

    def test_neither_is_to_be_used_while_a_run_is_at_work(self):
        one = self.plan()
        tab = self.tab()
        self.pick(tab, one)
        held = self.hold()
        self.chat.side_effect = held
        self.write(tab, 'Begin.')
        self.click(tab.run_button)
        pump_until(lambda: held.entered.is_set() and tab._newest() is not None, timeout=WAIT)
        self.show_panel(tab, 'plan')
        self.assertFalse(tab.works_on.list.get_sensitive())
        self.assertFalse(holds_focus(tab.works_on))
        held.release.set()
        pump_until(lambda: self.engine.idle and tab.works_on.list.get_sensitive(), timeout=WAIT)

    def test_plans_that_could_not_be_read_are_read_as_the_panel_comes_into_view_again(self):
        self.plan()
        self.shown, _first = self.opens()
        self.shown.new_in_project('agent', self.project)
        tab = self.taken(self.shown, 'agent')
        head, engine = tab.works_on, tab.works_on.engine
        head.engine = Mock(wraps=engine, list_project_plans=Mock(side_effect=ConnectionError('Away.')))
        self.show_panel(tab, 'plan')
        pump_until(lambda: head.still() and head.notice.get_label() == 'Away.', timeout=WAIT)
        self.assertEqual((self.names(tab), head.list.get_sensitive()), ([_('Loading…')], False))
        head.engine = engine
        self.show_panel(tab, 'tools')
        self.show_panel(tab, 'plan')
        self.still(tab)
        self.assertEqual((self.names(tab), head.list.get_sensitive(), head.notice.get_visible()), ([_('None'), '1. One', _('New Plan…')], True, False))

    def test_a_window_that_an_agent_s_command_started_says_so_and_not_that_the_session_works_on_none(self):
        one = self.plan()
        tab = self.tab()
        self.pick(tab, one)
        self.runs(tab)
        head, engine = tab.works_on, tab.works_on.engine
        # What such a window is given of a session (`calls._unplanned`).
        head.engine = Mock(wraps=engine, get_session=Mock(side_effect=lambda params: {name: value for name, value in engine.get_session(params).items() if not name.startswith('plan')}))
        head._wanted('plans')
        pump_until(lambda: head.still() and head.notice.get_label() == _('This window was started by an agent’s command, and is not told all of a plan.'), timeout=WAIT)
        self.assertEqual(self.chosen(tab), one)  # as it was known before
        head.engine = engine
        head._wanted('plans')
        self.still(tab, lambda: not head.notice.get_visible())

    def test_an_archived_project_offers_no_new_plan(self):
        self.plan()
        tab = self.tab()
        self.engine.put_project({'id': self.project, 'archived': True})
        pump_until(lambda: self.names(tab) == [_('None'), '1. One'], timeout=WAIT)


class ElsewhereTests(WorksOnCase):
    def test_changed_in_another_window_and_a_plan_renamed_finished_and_deleted(self):
        one, two = self.plan(), self.plan('Two')
        tab = self.tab()
        self.pick(tab, one)
        self.runs(tab, 'Begin.')
        self.still(tab)
        self.engine.update_session({'contextId': tab.strategy.chat_id, 'planId': two, 'planSent': 'whole'})
        self.still(tab, lambda: self.chosen(tab) == two)
        self.assertEqual(tab.works_on.sent_row.get_selected(), 1)
        self.engine.put_project_plan({'id': two, 'name': 'Second'})
        self.still(tab, lambda: '2. Second' in self.names(tab))
        self.assertEqual(self.chosen(tab), two)
        for plan_id in (one, two):
            self.engine.put_project_plan({'id': plan_id, 'finished': True})
        finished = _('{plan} (finished)').format(plan='2. Second')
        self.still(tab, lambda: self.names(tab) == [_('None'), finished, _('New Plan…')])
        self.assertEqual(self.chosen(tab), two)
        tab.works_on.sent_row.grab_focus()
        self.engine.delete_project_plan({'id': two})
        self.still(tab, lambda: self.chosen(tab) is None)
        self.assertFalse(tab.works_on.sent_row.get_visible())
        self.assertTrue(holds_focus(tab.works_on.plan_row))
        self.assertIsNone(self.runs(tab))

    def test_what_was_read_of_the_session_before_a_choice_does_not_undo_it(self):
        one, two = self.plan(), self.plan('Two')
        tab = self.tab()
        self.pick(tab, one)
        self.runs(tab, 'Begin.')
        self.still(tab)
        head, session = tab.works_on, tab.strategy.chat_id
        before, mark = self.engine.get_session({'contextId': session}), head.mark()
        self.pick(tab, two, settle=False)
        head.take(before)  # as it is written, whenever that was read
        self.assertEqual(head.stands()['planId'], two)
        self.still(tab)
        head.take(before, mark)
        self.assertEqual((head.stands()['planId'], self.session(tab)[0]), (two, two))
        head.take(self.engine.get_session({'contextId': session}), head.mark())
        self.assertEqual(self.chosen(tab), two)

    def test_a_plan_deleted_while_a_draft_has_it(self):
        one, two = self.plan(), self.plan('Two')
        tab = self.tab()
        for plan_id in (one, two):
            self.pick(tab, plan_id)
            self.write(tab, 'Later.')
            tab.draft.flush()
            self.still(tab)
            if plan_id == two:
                self.show_panel(tab, 'tools')  # not in view: the next save finds it
            self.engine.delete_project_plan({'id': plan_id})
            if plan_id == two:
                self.write(tab, 'Later still.')
                tab.draft.flush()
            pump_until(lambda: tab.draft.plan is None and self.context.services.idle, timeout=WAIT)
            self.show_panel(tab, 'plan')
            self.still(tab, lambda: self.chosen(tab) is None)
            self.assertEqual(tab.works_on.notice.get_label(), _('The plan was deleted. This tab works on none now.'))
            self.assertEqual(tab.project.project_id, self.project)
        pump_until(lambda: self.engine.get_draft({'id': tab.draft.id})['text'] == 'Later still.', timeout=WAIT)

    def test_a_tab_moved_to_another_project_works_on_none(self):
        other = self.put('Other')
        mine, theirs = self.plan(), self.plan('Theirs', other)
        for words in ('', 'Later.'):
            with self.subTest(words=words):
                tab = self.tab()
                self.pick(tab, mine)
                if words:
                    self.write(tab, words)
                tab.works_on.sent_row.grab_focus()
                tab.project.put(other)
                self.still(tab, lambda: self.names(tab) == [_('None'), '1. Theirs', _('New Plan…')])
                self.assertIsNone(tab.draft.plan)
                self.pick(tab, theirs)
                tab.project.put(None)
                self.assertFalse(tab.works_on.get_visible())
                self.assertIsNone(tab.draft.plan)
                tab.project.put(self.project)
                self.still(tab)
                self.assertIsNone(self.chosen(tab))

    def test_a_session_moved_works_on_none(self):
        other = self.put('Other')
        mine = self.plan()
        tab = self.tab()
        self.pick(tab, mine)
        self.runs(tab, 'Begin.')
        self.still(tab)
        self.engine.update_session({'contextId': tab.strategy.chat_id, 'projectId': other})
        self.still(tab, lambda: self.names(tab) == [_('None'), _('New Plan…')])
        self.assertIsNone(tab.works_on.stands())

    def asked(self, tab, project):
        """What the question before a move of the tab says, which is then not answered with one."""
        self.shown.moves.move(self.shown.moves.of_tab(tab), project)
        said = self.answer(self.shown, 'cancel')[1]
        pump_until(lambda: not self.shown.moves.dialogs, timeout=WAIT)
        return said

    def test_the_question_before_a_move_says_what_is_sent_no_more_by_the_tab_s_switch(self):
        other = self.put('Other')
        mine, later, _theirs = self.plan(MARKUP), self.plan('Later'), self.plan('Theirs', other)
        tab, names = self.tab(), [PLANS.format('Other'), NO_PLANS.format(MARKUP)]
        works, gone = f'It works on the project plan {MARKUP} now, and will work on none.', f'The plan “{MARKUP}” is no longer sent. {STAYS}'
        self.pick(tab, mine)
        self.write(tab, 'Begin.')
        self.assertEqual(self.asked(tab, other), [KEEPS, *names, works])  # nothing was sent yet
        self.runs(tab, 'Begin.')
        self.assertEqual(self.asked(tab, other), [KEEPS, *names, gone])
        self.assertEqual(self.asked(tab, None), [KEEPS, names[1], gone])
        self.show_panel(tab, 'plan')
        self.pick(tab, later)  # no run was given this one
        self.assertEqual(self.asked(tab, other), [KEEPS, *names, 'It works on the project plan Later now, and will work on none.'])
        self.pick(tab, mine)
        tab.plan_page.plans_switch.set_active(False)
        self.assertEqual(self.asked(tab, other), [KEEPS, works])
        tab.plan_page.plans_switch.set_active(True)
        held = self.hold()
        self.chat.side_effect = held
        before = self.newest_run(tab)[0]
        self.write(tab, 'Go on.')
        self.click(tab.run_button)
        pump_until(lambda: held.entered.is_set() and self.newest_run(tab)[0] > before and tab.sending is None, timeout=WAIT)
        self.assertEqual(self.asked(tab, other), [KEEPS, *names, f'From its next run on, the plan “{MARKUP}” is no longer sent. {STAYS}', GOES_ON])
        held.release.set()
        pump_until(lambda: self.engine.idle and self.context.services.idle, timeout=WAIT)
        self.assertEqual(self.session(tab)[0], mine)

    def test_with_the_switch_off_the_rows_stay_and_say_so(self):
        one = self.plan()
        tab = self.tab()
        self.pick(tab, one)
        off = _('Project Plans is switched off in this tab, so this agent is not told of the plan.')
        tab.plan_page.plans_switch.set_active(False)
        self.assertEqual((tab.works_on.notes.get_label(), tab.works_on.sent_row.get_subtitle(), tab.works_on.sent_row.get_visible()), (off, '', True))
        self.assertIsNone(self.runs(tab, 'Begin.'))
        tab.plan_page.plans_switch.set_active(True)
        self.still(tab, lambda: tab.works_on.notes.get_label() != off)
        self.assertEqual(self.runs(tab)['planId'], one)
        small = self.opened(self.shown.new_agent_tab(SMALL_ID, project_id=self.project))
        pump_until(lambda: small._agent_now is not None and not small.tools_unread() and not small._agents_reading, timeout=WAIT)
        self.show_panel(small, 'plan')
        self.still(small)
        self.pick(small, one)
        self.assertNotIn(presets.PROJECT_PLANS, small.tool_names())
        self.assertEqual(small.works_on.notes.get_label(), off)


class TaskTests(WorksOnCase):
    def setUp(self):
        super().setUp()
        self.one = self.plan()
        self.tasks(self.one, 'First', 'Second <b>&', 'Third')

    def on(self, number, purpose='task'):
        """A tab whose session works on that task, one run behind it."""
        tab = self.tab()
        self.pick(tab, self.one)
        self.assertEqual(tab.works_on.task_row.get_title(), _('{done} of {count} done').format(done=0, count=3))
        self.runs(tab, 'Begin.')
        self.engine.update_session({'contextId': tab.strategy.chat_id, 'planWork': {'for': purpose, 'task': number}})
        self.still(tab, lambda: tab.works_on.take_off.get_visible())
        return tab

    def under(self, tab):
        return tab.works_on.task_row.get_subtitle().split('\n')

    def test_it_is_named_with_its_words_and_taken_off(self):
        for purpose, title in (('task', _('Task {number}')), ('review', _('Reviews task {number}'))):
            with self.subTest(purpose=purpose):
                tab = self.on(2, purpose)
                head = tab.works_on
                may = [task_line.can_words(False, tab.folders.containment)] if purpose == 'review' else []
                self.assertEqual((head.task_row.get_title(), self.under(tab), head.task_row.get_use_markup()),
                                 (title.format(number=2), ['Second <b>&', *may, _('{done} of {count} done').format(done=0, count=3)], False))
                self.assertTrue(head.take_off.grab_focus())
                head.take_off.emit('clicked')
                self.still(tab, lambda: not head.take_off.get_visible())
                self.assertEqual((self.session(tab), holds_focus(head.plan_row)), ((self.one, 'automatic', ALL_OF_IT), True))

    def test_reworded_between_two_runs_the_message_is_for_the_words_the_tab_shows(self):
        tab = self.on(1)
        self.assertIn('First', self.runs(tab)['text'])
        self.still(tab)
        self.change(self.one, 1, text='First, in short')
        self.still(tab, lambda: 'First, in short' in self.under(tab))
        self.assertIn('First, in short', self.runs(tab)['text'])

    def test_reworded_while_the_panel_is_out_of_view_it_is_said_over_the_composer_and_no_message_is_refused(self):
        tab = self.on(1)
        self.show_panel(tab, 'tools')
        self.change(self.one, 1, text='First, in short')
        self.unfold(tab)
        line = tab.works_on.line
        pump_until(lambda: line.changes.get_mapped() and tab.works_on.still(), timeout=WAIT)
        self.assertEqual(line.changed.get_text().split('\n')[1:], [_('It was: {text}').format(text='First'), _('It is now: {text}').format(text='First, in short')])
        self.assertIn('First, in short', self.runs(tab)['text'])
        self.assertEqual(tab.error, '')

    def test_reworded_during_the_run_the_next_message_is_not_refused(self):
        """By the agent, and by somebody else with the agent told of it; with another panel in view, where the tab reads nothing of it itself."""
        self.storage.db.settings.set(PROJECT_PLANS_ASKING, 'never')
        for number, words, asked, change in (
                (1, 'By the agent', made(UPDATE_PROJECT_TASKS, plan=1, changes=[{'task': 1, 'text': 'By the agent'}]), None),
                (2, 'By another', made('project_plans', plan=1), lambda: self.change(self.one, 2, text='By another'))):
            with self.subTest(words=words):
                tab = self.on(number)
                self.assertIsNotNone(tab.works_on.revision())
                self.show_panel(tab, 'tools')
                left = [calls(asked), answer('Done.'), answer('Done.')]

                def chat(change=change, left=left, **kwargs):
                    if change is not None and len(left) == 3:
                        change()
                    return left.pop(0)(**kwargs)
                self.chat.side_effect = chat
                self.runs(tab)
                task = next(task for task in self.engine.get_project_plan({'id': self.one})['tasks'] if task['number'] == number)
                self.assertEqual((task['text'], tab.works_on.revision() in (None, task['revision'])), (words, True))
                self.runs(tab)
                self.assertEqual((tab.error, left), ('', []))

    def test_done_between_two_runs_the_next_is_for_the_plan(self):
        tab = self.on(1)
        self.runs(tab)
        self.still(tab)
        self.change(self.one, 1, status='done')
        done = _('The task is done, so the next run works on the plan.')
        self.still(tab, lambda: done in self.under(tab))
        self.assertIn(_('{done} of {count} done').format(done=1, count=3), self.under(tab))
        self.assertIsNotNone(self.runs(tab))

    def test_taken_out_between_two_runs_it_says_why_none_would_begin_until_it_is_taken_off(self):
        tab = self.on(1)
        self.change(self.one, 1, out=True)
        why = _('A run would not begin now: {0}').format(_('Task {number} of the plan was taken out.').format(number=1))
        self.still(tab, lambda: tab.works_on.notice.get_label() == why)
        tab.plan_page.plans_switch.set_active(False)  # it is refused all the same
        off = _('Project Plans is switched off in this tab, so this agent is not told of the plan.')
        self.still(tab, lambda: (tab.works_on.notes.get_label(), tab.works_on.notice.get_label()) == (off, why))
        tab.plan_page.plans_switch.set_active(True)
        self.still(tab, lambda: (tab.works_on.notes.get_visible(), tab.works_on.notice.get_label()) == (False, why))
        tab.works_on.take_off.emit('clicked')
        self.still(tab, lambda: not tab.works_on.notice.get_visible())
        self.assertIsNotNone(self.runs(tab))


class SaidTests(WorksOnCase):
    """What is said of each answer, whatever made it."""
    def told_of(self, **fields):
        return {'planId': 'p', 'number': 1, 'version': 1, 'sent': 'automatic', 'sentAs': 'automatic', 'text': 'x', 'tokens': 1400, 'short': False, 'none': False,
                'goesOn': False, 'compacts': False, 'everyAgent': {'given': [], 'named': [], 'more': 0}, 'room': ROOM, **fields}

    def test_the_lines(self):
        room = _('What takes the room, of {context} tokens: {parts}').format(context='4,096', parts=' · '.join((
            f'{_("Tools")}: 1,500', f'{_("Kept for the reply")}: 1,024', f'{_("Instructions")}: 900', f'{_("Kept for a tool’s result")}: 256')))
        every = {'given': ['Testing'], 'named': ['<b>Data</b>\n', 'Docs'], 'more': 2}
        for fields, lines in (
                ({}, []),
                ({'short': True}, [_('Little room: the plan is given in short.'), room]),
                ({'compacts': True}, [_('The conversation is compacted first, to make room for the plan.')]),
                ({'compacts': True, 'short': True}, [_('The conversation is compacted first, to make room for the plan.'), _('Little room: the plan is given in short.'), room]),
                ({'sent': 'whole', 'sentAs': 'whole'}, []),
                ({'sent': 'whole', 'sentAs': 'sections'}, [_('There is no room for the whole plan, so it is sent as Automatic would.')]),
                ({'short': True, 'none': True, 'sent': 'whole', 'goesOn': True},
                 [_('No room: a run would not begin, since its model’s context does not hold what the agent has to be told of the plan.'), room,
                  _('What would help: fewer tools, the agent Small Model, or a model with a larger context.')]),
                ({'goesOn': True}, [_('Only what is new: the rest was given before.')]),
                ({'everyAgent': every}, [_('For every agent, given: {names}').format(names='“Testing”'),
                                         _('For every agent, only named: {names}').format(names='“<b>Data</b>⟨U+000A⟩”, “Docs”'),
                                         _('For every agent, not named: {n} more').format(n=2)])):
            with self.subTest(fields=fields):
                self.assertEqual(plan_lines(self.told_of(**fields)), lines)
        self.assertEqual(plan_lines(self.told_of(short=True, sent='whole', room={**ROOM, 'context': None})),
                         [_('It is not known yet how much the model’s context holds, so the plan is given in short.')])

    def test_little_room_and_none_in_the_panel(self):
        tab = self.tab()
        self.pick(tab, self.chosen_plan())
        head = tab.works_on
        real = tab._next_run
        for fields, tokens in (({'short': True}, _('About {n} tokens').format(n='1,400')), ({'none': True, 'short': True, 'tokens': 0, 'text': ''}, '')):
            told = self.told_of(**fields)
            tab._next_run = lambda told=told: ((told['none'],), lambda _ask: {'phase': 'working', 'model': 'm', 'host': 'h', 'parts': [], 'plan': told})
            head.settings_moved()
            self.still(tab, lambda: head.figure['plan'] is told)
            self.assertEqual((head.sent_row.get_subtitle(), head.notes.get_label().split('\n')), (tokens, plan_lines(told)))
        tab._next_run = real

    def chosen_plan(self):
        made = self.plan()
        pump_until(lambda: made in [row['id'] for row in self.agents[-1].works_on.plans or ()], timeout=WAIT)
        return made

    def test_fifty_plans_a_name_with_markup_right_to_left_and_narrow(self):
        names = [f'Plan {at}' for at in range(49)] + [('<b>A & B</b> ' + 'of many words ' * 6)[:100].strip()]
        made = [self.plan(name, text='') for name in names]
        for direction in (Gtk.TextDirection.LTR, Gtk.TextDirection.RTL):
            Gtk.Widget.set_default_direction(direction)
            self.addCleanup(Gtk.Widget.set_default_direction, Gtk.TextDirection.LTR)
            with self.subTest(direction=direction):
                tab = self.tab()
                self.assertEqual(len(self.names(tab)), 52)
                self.pick(tab, made[-1])
                head = tab.works_on
                self.assertEqual(head.plan_row.get_subtitle(), f'50. {names[-1]}')
                self.assertFalse(head.plan_row.get_use_markup())
                least = head.measure(Gtk.Orientation.HORIZONTAL, -1).minimum
                self.assertLess(least, 300)

    def test_the_plan_s_part_in_what_is_sent(self):
        one = self.plan('<b>One</b> “&"')
        tab = self.tab()
        self.pick(tab, one)
        view = tab.what_is_sent
        self.assertNotIn(PLAN, PARTS)
        self.show_panel(tab, 'instructions')
        view.next.set_active(True)
        pump_until(lambda: view.still() and PLAN in view.rows, timeout=WAIT)
        self.assertEqual(list(view.rows)[-1], PLAN)
        row = view.rows[PLAN]
        before = row.part['text']
        self.assertIn(_('about {n} tokens').format(n=f'{row.part["tokens"]:,}'), row.get_subtitle())
        names = view.rows['plans']
        names.set_expanded(True)
        buffer = names.view.get_buffer()
        words = buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), False)
        self.assertIn('- plan 1: <b>One</b> “&"', words.split('\n'))
        self.runs(tab, 'Begin.')
        view.last.set_active(True)
        pump_until(lambda: view.still() and PLAN in view.rows and view.rows[PLAN].part['text'] == before, timeout=WAIT)
        row = view.rows[PLAN]
        row.set_expanded(True)
        row.lead.emit('clicked')
        pump_until(tab.plan_panel.get_mapped, timeout=WAIT)

    def test_the_preview_is_made_again_for_a_plan_of_its_project_alone(self):
        one, other = self.plan(), self.plan('Elsewhere', self.put('Another'))
        tab = self.tab()
        view = tab.what_is_sent
        self.show_panel(tab, 'instructions')
        view.next.set_active(True)
        pump_until(lambda: view.still() and 'plans' in view.rows, timeout=WAIT)
        with patch.object(view, 'again') as again:
            seen = []
            self.addCleanup(self.context.directory.connect('project-plans', lambda notice: seen.append(notice['planIds'])))
            self.tasks(other, 'First')
            pump_until(lambda: [other] in seen, timeout=WAIT)
            self.assertFalse(again.called)
            self.tasks(one, 'First')
            pump_until(lambda: again.called, timeout=WAIT)

    def test_a_name_is_shown_without_its_quotes_alone_where_it_stands(self):
        text = 'Plans:\n- plan 1: "One \\"two\\""\n- plan 12, approved: "⟨U+202E⟩x"\nSay "plan".\n- plan x: "y"'
        self.assertEqual(unquoted(text), 'Plans:\n- plan 1: One "two"\n- plan 12, approved: ⟨U+202E⟩x\nSay "plan".\n- plan x: "y"')


if __name__ == '__main__':
    unittest.main()
