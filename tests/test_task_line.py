"""What an agent's tab says over its composer of the task its next run is for, and a tab opened on a plan, on a task of it or for the review of one (step 25, WP-472), from a real window over a real engine, the host's
answers scripted: the message as it is written out; a task that another agent has, that is done, taken out or reworded between the opening and Run; a run stopped in the queue; a task taken off; what a review says that it
may do, and does. Needs a display."""
import os
import tempfile
import unittest
import uuid
from gettext import gettext as _
from types import SimpleNamespace
from unittest.mock import patch

from gi.repository import Gdk, Gtk

from src import daemon, plan_messages
from src.agent import project_note
from src.agent.request import send_params
from src.drafts import read_draft
from src.engine import records as rec
from src.engine.engine import MAX_RUNNING
from src.engine.errors import EngineError, ProjectPlanRefusedError
from src.engine.connection import ConnectionClosed
from src.task_states import DO_TASK, REVIEW
from src.tools import contain
from src.widgets import task_line, works_on
from src.widgets.project_parts import holds_focus
from src.widgets.works_on import ALL_OF_IT
from test_chat_view import answer
from test_session_projects import WAIT
from test_ui import pump_until
from test_works_on import STORE, WorksOnCase

LOST = ConnectionClosed('The connection was lost')
NAME, WORDS = '<b>One</b> & “more”', 'First <i>&amp;\n- of two lines'


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class TaskLineCase(WorksOnCase):
    def setUp(self):
        super().setUp()
        self.one = self.plan(NAME)
        self.tasks(self.one, WORDS, 'Second')
        self.shown, _first = self.opens()

    def found(self, plan_id=None):
        return self.engine.get_project_plan({'id': plan_id or self.one})

    def task(self, number, plan_id=None):
        found = self.found(plan_id)
        return next(task for task in [*found['tasks'], *found['tasksOut']] if task['number'] == number)

    def opens_on(self, number=1, purpose=DO_TASK, text=None, same=False):
        """The tab Start Agent… opens on that task, read."""
        plan, task = self.found(), self.task(number)
        written = plan_messages.to_do(plan, task) if purpose == DO_TASK else plan_messages.to_review(plan, task)
        tab = self.shown.new_agent_on_plan(plan, {'for': purpose, 'task': number}, text or written, task)
        if not same:
            self.assertIs(self.taken(self.shown, 'agent'), tab)
            tab.switches.files_switch.set_active(False)
            tab.agent_switches.switch.set_active(False)
        self.read(tab)
        return tab

    def read(self, tab, met=lambda: True):
        head = tab.works_on
        try:
            pump_until(lambda: head.still() and self.context.services.idle and head.plans is not None and met(), timeout=WAIT)
        except AssertionError:
            self.fail(f'{head.line.drawn} {head.next} {head.still()} {head._wants} {head.busy} {head._past} error={tab.error!r} {self.newest_run(tab)}')

    def says(self, tab):
        return tab.works_on.line.drawn

    def closes(self, tab):
        """The tab of a draft is closed; the draft's id, once that is kept."""
        tab.draft.flush()
        pump_until(lambda: read_draft(self.engine, tab.draft.id) is not None and tab.draft.idle, timeout=WAIT)
        draft_id, section = tab.draft.id, self.shown.section_of(tab)
        section.tab_view.close_page(section.tab_view.get_page(tab))
        pump_until(lambda: tab not in self.shown.tabs() and draft_id in self.shown.sections['agents'].history.draft_rows, timeout=WAIT)
        return draft_id

    def opens_again(self, draft_id):
        self.shown.open_draft(draft_id)
        return self.taken(self.shown, 'agent')

    def fills_the_queue(self):
        """As many runs at work as may be, so that the next waits; what lets them end."""
        held, done, others = self.hold(), answer('Done.'), []

        def chat(**given):
            return held(**given) if any('Keep busy.' in str(each['content']) for each in given['messages']) else done(**given)
        self.chat.side_effect = chat
        host = self.storage.get_all_hosts()[0]
        for _each in range(MAX_RUNNING):
            session = str(uuid.uuid4())
            self.storage.db.runs.create_session(session, 'agent', 'Busy')
            others.append(self.engine.send(send_params('Keep busy.', rec.target(host['id'], 'test', host['name']), context_id=session, tools=[]))['id'])
        pump_until(lambda: all(self.engine.get_task({'id': each})['status']['state'] == rec.WORKING for each in others), timeout=WAIT)

        def let_go():
            held.release.set()
            pump_until(lambda: self.engine.idle, timeout=WAIT)
        return let_go

    def press_run(self, tab):
        pump_until(tab.run_button.get_sensitive, timeout=WAIT)
        self.click(tab.run_button)

    def ran(self, tab, before=0):
        pump_until(lambda: tab.strategy.chat_id is not None and self.newest_run(tab)[0] > before and tab.sending is None and self.engine.idle and self.context.services.idle, timeout=WAIT)
        self.settled(tab)

    def refused(self, tab):
        """Run, for which no run is made: the message stays, and the tab says why over the composer alone."""
        before, text = self.newest_run(tab), tab.chat_input.entry.read_draft()
        self.press_run(tab)
        pump_until(lambda: tab.sending is None and self.says(tab).trouble or self.says(tab).changed, timeout=WAIT)
        self.read(tab)
        self.assertEqual((self.newest_run(tab), tab.chat_input.entry.read_draft(), tab.error), (before, text, ''))


class OpenedTests(TaskLineCase):
    def test_a_tab_on_a_task_has_the_message_and_names_the_task_and_runs_for_it(self):
        self.change(self.one, 1, section={'version': 1, 'name': next(each['name'] for each in self.engine.project_plan_version({'id': self.one, 'version': 1})['sections'] if each['words'] == STORE)})
        tab = self.opens_on(1)
        text, entry = tab.chat_input.entry.read_draft(), tab.chat_input.entry
        self.assertEqual(text, '\n\n'.join([_('Do task {number} of the project plan “{name}”:').format(number=1, name=NAME) + '\n' + WORDS, _('Its section in the document: “{section}”').format(section=STORE)]))
        self.assertTrue(project_note._stands_in(WORDS, text))
        buffer = entry.view.get_buffer()
        self.assertEqual((buffer.get_property('cursor-position'), holds_focus(entry), tab.project.project_id, tab.sending), (len(text), True, self.project, None))
        line, said = tab.works_on.line, self.says(tab)
        self.assertTrue(line.get_mapped())
        self.assertEqual((said.title, line.title.get_text(), line.title.get_use_markup()), (_('Task {number} of “{plan}”').format(number=1, plan=NAME), said.title, False))
        self.assertEqual((line.task.get_text(), line.task.get_use_markup(), line.task.get_lines()), ('First <i>&amp; - of two lines', False, 2))
        self.assertEqual((said.had, said.trouble, said.changed, said.notes, line.review.get_visible(), line.instead.get_visible()), (None, None, (), '', False, False))
        # The same pressed again shows that tab, as long as it is as it was opened.
        self.assertIs(self.opens_on(1, same=True), tab)
        self.press_run(tab)
        self.ran(tab)
        self.assertEqual(self.session(tab), (self.one, 'automatic', {'for': DO_TASK, 'task': 1}))
        self.assertEqual(self.task(1)['contextId'], tab.strategy.chat_id)
        self.assertIn('Task 1 is the one in the message.', self.told(tab)['text'])

    def test_a_message_that_was_changed_is_another_tab_s_and_one_for_the_plan_names_no_task(self):
        tab = self.opens_on(1)
        tab.chat_input.entry.restore_draft('Do it otherwise.')
        other = self.opens_on(1)
        self.assertIsNot(other, tab)
        plan = self.found()
        whole = self.shown.new_agent_on_plan(plan, ALL_OF_IT, plan_messages.on_plan(plan))
        self.assertIs(self.taken(self.shown, 'agent'), whole)
        self.assertEqual((whole.chat_input.entry.read_draft(), whole.draft.plan, whole.works_on.line.get_visible()),
                         (_('Work on the project plan “{name}”.').format(name=NAME), {'planId': self.one, 'planSent': 'automatic', 'planWork': ALL_OF_IT}, False))

    def test_it_is_there_again_after_the_tab_was_closed_with_what_changed_meanwhile(self):
        tab = self.opens_on(2)
        text, opened = tab.chat_input.entry.read_draft(), self.task(2)['revision']
        draft_id = self.closes(tab)
        self.change(self.one, 2, text='Second, in short')
        for _time in range(2):  # shown, closed and opened once more, it is said again, until a run was made
            again = self.opens_again(draft_id)
            self.read(again, lambda: self.says(again).changed)
            self.assertEqual(self.says(again).changed[1:], (_('It was: {text}').format(text='Second'), _('It is now: {text}').format(text='Second, in short')))
            self.assertEqual((again.chat_input.entry.read_draft(), again.project.project_id), (text, self.project))
            self.assertEqual(again.draft.plan['planWork'], {'for': DO_TASK, 'task': 2, 'revision': opened})
            if not _time:
                again.draft.changed()
                self.assertEqual(self.closes(again), draft_id)
        self.assertEqual(again.works_on.revision(), self.task(2)['revision'])  # the run is for it as it is shown
        self.press_run(again)
        self.ran(again)
        self.assertEqual((again.error, self.task(2)['contextId']), ('', again.strategy.chat_id))


    def test_reworded_as_run_was_pressed_in_a_tab_that_is_hidden_then_it_is_said_once_that_is_opened_again(self):
        tab = self.opens_on(2)
        pump_until(tab.run_button.get_sensitive, timeout=WAIT)
        with patch.object(tab.works_on, '_noticed'):
            self.change(self.one, 2, text='Another')
            self.click(tab.run_button)
            self.opens_on(1)
            self.assertFalse(tab.get_mapped())
            pump_until(lambda: tab.sending is None and self.context.services.idle, timeout=WAIT)
        self.assertEqual((tab.strategy.chat_id, tab.error), (None, ''))
        again = self.opens_again(self.closes(tab))
        self.read(again, lambda: self.says(again).changed)
        self.assertEqual(self.says(again).changed[1:], (_('It was: {text}').format(text='Second'), _('It is now: {text}').format(text='Another')))


class HeldTests(TaskLineCase):
    def test_of_two_tabs_for_one_task_one_has_a_run_and_the_other_s_message_stays(self):
        one = self.opens_on(1)
        held = self.hold()
        self.chat.side_effect = held
        two = self.opens_on(1, text='Do it my way.')
        line = two.works_on.line
        self.shown.select_tab(one)
        self.press_run(one)
        pump_until(lambda: held.entered.is_set() and one.strategy.chat_id is not None and not self.says(one).usable, timeout=WAIT)
        self.assertIsNone(self.says(one).trouble)
        self.shown.select_tab(two)
        self.refused(two)
        trouble = self.says(two).trouble
        self.assertEqual((trouble.held, line.why.get_visible(), line.instead.get_visible()), ((one.strategy.chat_id, one.title), False, False))
        who = line.by.get_first_child()
        pump_until(who.show_button.get_visible, timeout=WAIT)
        self.assertEqual(who.get_text(), _('Another agent is at work on task {number}, in {title}.').format(number=1, title=one.title))
        # Folded, it is there still, since Run is in the folded line.
        two.fold()
        pump_until(lambda: line.why.get_mapped() or who.get_mapped(), timeout=WAIT)
        self.assertIn(self.says(two).title, two.line_label.get_text())
        two.fold(False)
        self.assertTrue(who.show_button.grab_focus())
        # It goes as it is no longer so, and the keyboard's focus goes to the message. Nobody's Run is pressed again.
        held.release.set()
        self.read(two, lambda: self.says(two).trouble is None)
        self.assertEqual((holds_focus(two.chat_input.entry), two.strategy.chat_id, two.sending), (True, None, None))
        self.assertEqual(self.says(two).had, (one.strategy.chat_id, _('Its run ended and did not mark it.')))
        pump_until(lambda: line.had.get_first_child().show_button.get_visible(), timeout=WAIT)
        self.assertEqual(line.had.get_first_child().get_text(), f"{_('“{session}” had it last.').format(session=one.title)} {_('Its run ended and did not mark it.')}")
        self.press_run(two)
        self.ran(two)
        self.assertEqual(self.task(1)['contextId'], two.strategy.chat_id)

    def test_reworded_just_as_run_is_pressed_it_is_refused_once_and_both_texts_are_shown(self):
        sections = {each['words']: each['name'] for each in self.engine.project_plan_version({'id': self.one, 'version': 1})['sections']}
        tab = self.opens_on(1)
        revision = tab.draft.plan['planWork']['revision']
        pump_until(tab.run_button.get_sensitive, timeout=WAIT)
        with patch.object(tab.works_on, '_noticed'):  # before it has heard of it
            self.change(self.one, 1, text='<b>Another</b>', section={'version': 1, 'name': sections[STORE]})
            self.refused(tab)
        said = self.says(tab)
        self.assertEqual(said.changed[1:], (_('It was: {text}').format(text=WORDS), _('It is now: {text}').format(text='<b>Another</b>'),
                                            _('Its section was: {section}').format(section=_('None')), _('Its section is now: {section}').format(section=f'Release > {STORE}')))
        self.assertEqual((said.trouble, tab.works_on.line.changed.get_use_markup()), (None, False))
        self.assertEqual((tab.draft.plan['planWork']['revision'], tab.works_on.revision()), (revision, self.task(1)['revision']))
        self.press_run(tab)
        self.ran(tab)
        self.assertEqual((tab.error, self.says(tab).changed, self.task(1)['contextId']), ('', (), tab.strategy.chat_id))

    def test_what_changed_is_to_be_read_before_run_counts(self):
        tab = self.opens_on(2)
        with patch.object(task_line, 'READ_SECONDS', 60.0):
            self.change(self.one, 2, text='Otherwise')
            self.read(tab, lambda: self.says(tab).changed)
            self.press_run(tab)
            tab.start()  # by Ctrl+Enter
            self.assertEqual((tab.sending, tab.error), (None, ''))
        self.press_run(tab)
        self.ran(tab)
        self.assertEqual(self.task(2)['contextId'], tab.strategy.chat_id)

    def test_changed_and_changed_back_nothing_is_said_and_a_run_is_made(self):
        tab = self.opens_on(2)
        self.change(self.one, 2, text='Otherwise')
        self.read(tab, lambda: self.says(tab).changed)
        self.change(self.one, 2, text='Second')
        self.read(tab, lambda: not self.says(tab).changed)
        self.press_run(tab)
        self.ran(tab)
        self.assertEqual(tab.error, '')

    def test_marked_done_meanwhile_it_says_by_whom_and_can_be_reviewed_instead(self):
        tab = self.opens_on(2)
        text = tab.chat_input.entry.read_draft()
        pump_until(tab.run_button.get_sensitive, timeout=WAIT)
        with patch.object(tab.works_on, '_noticed'):
            self.change(self.one, 2, status='done')
            self.refused(tab)
        line = tab.works_on.line
        self.assertEqual(line.why.get_text(), _('Task {number} is marked done.').format(number=2))
        self.assertIn(_('By you, {time}.').split('{')[0], line.by.get_first_child().get_text())
        self.assertTrue(line.instead.grab_focus())
        line.instead.emit('clicked')
        self.read(tab)
        said = self.says(tab)
        self.assertEqual((said.title, said.may_change, said.trouble, holds_focus(tab.chat_input.entry)), (_('Reviews task {number} of “{plan}”').format(number=2, plan=NAME), False, None, True))
        self.assertEqual(tab.chat_input.entry.read_draft(), text)
        self.press_run(tab)
        self.ran(tab)
        self.assertEqual(self.session(tab)[2], {'for': REVIEW, 'task': 2})

    def test_taken_out_of_a_finished_plan_or_gone_it_is_taken_off(self):
        task, gone = _('Task {number} of the plan was taken out.').format(number=1), _('This plan has no task {number}.').format(number=7)
        finished = _('The plan {name} is marked as finished, so no agent takes a task of it.').format(name=NAME)
        for happens, why in ((lambda: self.change(self.one, 1, out=True), task), (lambda: self.engine.put_project_plan({'id': self.one, 'finished': True}), finished)):
            with self.subTest(why=why):
                tab = self.opens_on(1, text=why)
                pump_until(tab.run_button.get_sensitive, timeout=WAIT)
                with patch.object(tab.works_on, '_noticed'):
                    happens()
                    self.refused(tab)
                line = tab.works_on.line
                self.assertEqual((line.why.get_text(), line.take_off.get_visible(), line.instead.get_visible()), (why, True, False))
                line.take_off.emit('clicked')
                self.read(tab)
                self.assertEqual((self.says(tab), tab.draft.plan['planWork'], line.get_visible()), (task_line.Said(), ALL_OF_IT, False))
                self.press_run(tab)
                self.ran(tab)
                self.assertEqual((tab.error, self.session(tab)[2]), ('', ALL_OF_IT))
                self.engine.put_project_plan({'id': self.one, 'finished': False})
                if self.task(1)['outAt'] is not None:
                    self.change(self.one, 1, out=False)
        # One the plan never had, as a draft kept by hand could say: the draft stays with the plan, and the tab says what went.
        tab = self.opens_on(1, text='Once more.')
        tab.draft.plan = {**tab.draft.plan, 'planWork': {'for': DO_TASK, 'task': 7}}
        tab.draft.changed()
        tab.draft.flush()
        self.read(tab, lambda: self.says(tab).notes)
        self.assertEqual((self.says(tab).title, self.says(tab).notes), ('', f"{gone} {_('This tab works on the plan as a whole now.')}"))
        kept = read_draft(self.engine, tab.draft.id)
        self.assertEqual((kept['plan']['planId'], kept['plan']['planWork'], kept['text']), (self.one, ALL_OF_IT, 'Once more.'))

    def test_two_agents_on_two_tasks_in_one_folder_are_told_of_each_other(self):
        with tempfile.TemporaryDirectory(prefix='tureen-task-line-') as root:
            work = os.path.join(os.path.realpath(root), 'work')
            os.makedirs(work)
            self.storage.db.folders.environ = {'HOME': os.path.realpath(root)}
            self.engine.add_folder({'path': work})
            held, tabs = self.hold(), []
            self.chat.side_effect = held
            for number in (1, 2):
                tab = self.opens_on(number)
                tab.switches.files_switch.set_active(True)
                pump_until(lambda tab=tab: tab.folders.paths(), timeout=WAIT)
                tab.folders.set_values(work, [])
                tab.folders.emit('changed')
                tabs.append(tab)
                if number == 1:
                    self.press_run(tab)
                    pump_until(lambda: held.entered.is_set() and tabs[0].strategy.chat_id is not None, timeout=WAIT)
            one, two = tabs
            pump_until(lambda: two.workers.get_mapped() and two.workers.sessions, timeout=WAIT)
            self.assertEqual(two.workers.label.get_text(), _('“{session}” has an unfinished run in this folder.').format(session=one.title))
            self.assertEqual((self.says(two).trouble, two.run_button.get_sensitive()), (None, True))
            held.release.set()
            self.settled(one)

    def test_long_names_and_texts_narrow_and_right_to_left(self):
        long = ('of many words ' * 35).strip()
        self.engine.put_project_plan({'id': self.one, 'name': ('<b>A & B</b> ' + 'of many words ' * 6)[:100].strip()})
        self.change(self.one, 2, text='unbroken' * 60)
        for direction in (Gtk.TextDirection.LTR, Gtk.TextDirection.RTL):
            Gtk.Widget.set_default_direction(direction)
            self.addCleanup(Gtk.Widget.set_default_direction, Gtk.TextDirection.LTR)
            for purpose, text in ((DO_TASK, long), (REVIEW, 'unbroken' * 60)):
                with self.subTest(direction=direction, purpose=purpose):
                    tab = self.opens_on(2, purpose, text=f'{direction} {purpose}')
                    line = tab.works_on.line
                    if purpose == DO_TASK:
                        self.change(self.one, 2, text=text)
                        self.read(tab, lambda tab=tab: self.says(tab).changed)
                        self.change(self.one, 2, text='unbroken' * 60)
                    else:
                        line.draw(line.drawn._replace(servers=task_line.servers_words([f'server {at}' for at in range(60)])))
                    wide = line.measure(Gtk.Orientation.HORIZONTAL, -1).minimum
                    high = line.measure(Gtk.Orientation.VERTICAL, 336)
                    self.assertLess(wide, 336)
                    self.assertLess(high.minimum, 320)
                    self.assertLess(high.natural, 460)
                    self.assertEqual(line.task.get_use_markup(), False)


    def test_what_changed_has_height_to_be_read_in_folded_and_in_a_low_lower_part_too(self):
        lines = '\n'.join(f'Line {number} of the task, as it was written first.' for number in range(1, 9))
        self.tasks(self.one, lines)
        tab = self.opens_on(3)
        line = tab.works_on.line
        self.change(self.one, 3, text='Short')
        self.read(tab, lambda: self.says(tab).changed)
        self.change(self.one, 3, text=lines.replace('first', 'later'))
        self.read(tab, lambda: 'later' in line.changed.get_text())

        def low():
            tab.fold(False)
            pump_until(tab.chat_input.get_mapped, timeout=WAIT)
            tab.split.set_position(tab.split.get_height())
        for name, stands in (('open', lambda: self.shown.set_default_size(1100, 760)), ('the least window', lambda: self.shown.set_default_size(500, 100)), ('folded', tab.fold), ('low', low)):
            with self.subTest(name=name):
                stands()
                pump_until(lambda: line.changes.get_mapped() and line.changes.get_height() >= task_line.CHANGED_LEAST, timeout=WAIT)
                self.assertGreater(line.changed.get_height(), line.changes.get_height())  # the rest by scrolling
        self.change(self.one, 3, text=lines)  # as it was
        self.read(tab, lambda: not self.says(tab).changed)
        self.assertFalse(line.changes.get_visible())


class ReviewTests(TaskLineCase):
    def may(self, tab):
        """What the newest run of the tab's session was stored as, for its plan."""
        with self.storage.db._get_conn() as conn:
            return tuple(conn.execute('SELECT plan_purpose, plan_task, plan_may_change FROM runs WHERE session_id=? ORDER BY ordinal DESC LIMIT 1', (tab.strategy.chat_id,)).fetchone())

    def test_it_says_what_it_may_do_and_the_switch_holds_before_the_first_run_and_between_two(self):
        tab = self.opens_on(2, REVIEW)
        line, text = tab.works_on.line, tab.chat_input.entry.read_draft()
        self.assertEqual(text, '\n\n'.join([_('Review task {number} of the project plan “{name}”:').format(number=2, name=NAME) + '\nSecond', _(
            'Look at what was done for it, by its section and its result, and say what is missing. Change nothing of it yourself.')]))
        self.assertEqual((self.says(tab).title, line.switch.get_mapped(), line.switch.get_active()), (_('Reviews task {number} of “{plan}”').format(number=2, plan=NAME), True, False))
        held, asks = _('Can read the project’s folders. Changes no file.'), _('Changes no file, unless you allow a command that does.')
        for mode, words in (('contained', held), ('no_shell', held), ('ask_by_rule', asks)):
            tab.folders.containment = {'mode': mode}
            tab._changed()
            self.assertEqual(line.can.get_text(), words)
            self.assertIn(words, tab.works_on.task_row.get_subtitle())
        for on, words in ((True, _('Can change files, as its tools and your rules allow. Its git tool commits nothing.')), (False, asks), (True, None)):
            line.switch.set_active(on)
            self.read(tab)
            self.assertIn(words or line.can.get_text(), line.can.get_text())
        self.assertEqual(tab.draft.plan['planWork'], {'for': REVIEW, 'task': 2, 'revision': self.task(2)['revision'], 'mayChangeFiles': True})
        self.press_run(tab)
        self.ran(tab)
        self.assertEqual((self.may(tab), self.task(2)['contextId']), ((REVIEW, 2, 1), None))
        self.unfold(tab)
        self.read(tab, lambda: line.switch.get_sensitive())
        line.switch.set_active(False)
        self.write(tab, 'Look again.')
        self.press_run(tab)  # which waits for that to be written
        self.ran(tab, 1)
        self.assertEqual(self.may(tab), (REVIEW, 2, 0))
        # Taken off, it is said once what that means.
        self.unfold(tab)
        self.read(tab, lambda: line.take_off.get_sensitive())
        self.assertTrue(line.take_off.grab_focus())
        line.take_off.emit('clicked')
        self.read(tab)
        self.assertEqual((self.says(tab), self.session(tab)[2]), (task_line.Said(notes=task_line.reviewer_no_more(True)), ALL_OF_IT))
        self.assertTrue(holds_focus(tab.chat_input.entry))
        self.write(tab, 'Finish it.')
        self.press_run(tab)
        self.ran(tab, 2)
        self.assertEqual((self.may(tab), self.says(tab)), (('plan', None, 0), task_line.Said()))

    def test_whatever_ends_it_what_the_tab_may_do_from_then_on_is_said(self):
        on_plan, on_none = (task_line.Said(notes=task_line.reviewer_no_more(where)) for where in (True, False))
        gone = task_line.Said(notes=f"{_('The plan was deleted. This tab works on none now.')} {task_line.reviewer_no_more(False)}")
        other, away = self.plan('Two'), self.put('Away')

        def deletes(tab):
            self.engine.delete_project_plan({'id': tab.draft.plan['planId']})
        for name, happens, said in (('another plan', lambda tab: self.pick(tab, other, settle=False), on_plan), ('none', lambda tab: self.pick(tab, None, settle=False), on_none),
                                    ('moved', lambda tab: tab.project.put(away), on_none), ('deleted', deletes, gone)):
            with self.subTest(name=name):
                plan = self.plan(f'To be {name}')
                self.tasks(plan, 'Look')
                found = self.found(plan)
                tab = self.shown.new_agent_on_plan(found, {'for': REVIEW, 'task': 1}, 'Review it.', found['tasks'][0])
                self.assertIs(self.taken(self.shown, 'agent'), tab)
                self.read(tab)
                happens(tab)
                pump_until(lambda: self.says(tab) == said and self.context.services.idle, timeout=WAIT)
        # Deleted while the tab was closed.
        plan = self.plan('Not for long')
        self.tasks(plan, 'Look')
        found = self.found(plan)
        tab = self.shown.new_agent_on_plan(found, {'for': REVIEW, 'task': 1}, 'Review it.', found['tasks'][0])
        self.assertIs(self.taken(self.shown, 'agent'), tab)
        self.read(tab)
        draft_id = self.closes(tab)
        self.engine.delete_project_plan({'id': plan})
        again = self.opens_again(draft_id)
        pump_until(lambda: self.says(again) == on_none, timeout=WAIT)
        again.draft.changed()
        again = self.opens_again(self.closes(again))
        pump_until(lambda: again.chat_input.entry.read_draft() == 'Review it.' and self.context.services.idle, timeout=WAIT)
        self.assertEqual(self.says(again), task_line.Said())  # said once

    def test_a_switch_that_was_not_written_says_what_stands_and_one_that_may_change_files_is_not_opened_again_for_one_that_may_not(self):
        tab = self.opens_on(2, REVIEW)
        line, may, none = tab.works_on.line, _('Can change files, as its tools and your rules allow. Its git tool commits nothing.'), _('Changes no file, unless you allow a command that does.')
        line.switch.set_active(True)
        self.read(tab)
        other = self.opens_on(2, REVIEW)
        self.assertIsNot(other, tab)
        self.assertEqual((other.works_on.line.switch.get_active(), line.switch.get_active()), (False, True))
        self.shown.select_tab(tab)
        self.press_run(tab)
        self.ran(tab)
        self.unfold(tab)
        self.read(tab, lambda: line.switch.get_sensitive())
        update, wanted = self.engine.update_session, patch.object(tab.works_on, '_go')  # before it is read again
        for error, done, turned, said in ((EngineError('Not now.'), False, False, may), (LOST, False, False, may), (LOST, True, False, may)):
            with self.subTest(error=str(error), done=done), wanted, patch.object(self.engine, 'update_session', side_effect=lambda params, *more: (done and update(params), self.fail_with(error))):
                line.switch.set_active(turned)
                self.assertEqual(line.can.get_text(), none)
                pump_until(lambda: not tab.works_on.writing and self.context.services.idle, timeout=WAIT)
                self.assertEqual((line.can.get_text(), line.switch.get_active()), (said, True))
            tab.works_on._wanted(works_on.PLANS)
            self.read(tab)
            self.assertEqual(line.switch.get_active(), not done)
        # Let change files, and the answer lost: it may have been written.
        for done in (False, True):
            with self.subTest(done=done), wanted, patch.object(self.engine, 'update_session', side_effect=lambda params, *more: (done and update(params), self.fail_with(LOST))):
                line.switch.set_active(True)
                pump_until(lambda: not tab.works_on.writing and self.context.services.idle, timeout=WAIT)
                self.assertEqual(line.can.get_text(), may)
            tab.works_on._wanted(works_on.PLANS)
            self.read(tab)
            self.assertEqual((line.switch.get_active(), line.can.get_text()), (done, may if done else none))

    def fail_with(self, error):
        raise error

    def test_where_commands_run_is_said_as_the_person_switches_it(self):
        held, asks = _('Can read the project’s folders. Changes no file.'), _('Changes no file, unless you allow a command that does.')
        inner = self.runtime.engine.inner
        commands = daemon.Daemon('/nonexistent-runtime', '/nonexistent-data', '1', 1.0, (), 1.0)
        commands.runtime = SimpleNamespace(engine=inner)
        self.addCleanup(inner.unsubscribe, inner.listen_changes(commands._settings_changed))
        tab = self.opens_on(2, REVIEW)
        can = tab.works_on.line.can
        self.assertEqual(can.get_text(), asks)
        with patch.object(daemon.contain, 'decide', lambda enabled, **_given: contain.Check(contain.CONTAINED) if enabled else contain.Check(contain.ASK_BY_RULE, contain.SWITCHED_OFF, 'Off.')):
            commands._contain()  # as the daemon starts
            pump_until(lambda: can.get_text() == held, timeout=WAIT)
            for whether, words in ((False, asks), (True, held)):
                self.engine.set_setting({'key': 'agent.contain', 'value': whether})
                pump_until(lambda: can.get_text() == words, timeout=WAIT)

    def test_the_outside_servers_it_may_use_are_named_and_what_is_sent_has_the_folder_read_only(self):
        with tempfile.TemporaryDirectory(prefix='tureen-task-line-') as root:
            work = os.path.join(os.path.realpath(root), 'work')
            os.makedirs(work)
            self.storage.db.folders.environ = {'HOME': os.path.realpath(root)}
            self.engine.add_folder({'path': work})
            tab = self.opens_on(1, REVIEW)
            line = tab.works_on.line
            self.assertFalse(line.servers.get_visible())
            directory = self.context.directory
            directory.tools = [*directory.tools, *({'name': f's{at}__find', 'title': 'Find', 'description': '', 'outside': {'serverId': f'id-{at}', 'server': name, 'tool': 'find', 'readOnly': True, 'chat': 'marked'}}
                                                   for at, name in enumerate(('<b>docs</b>', 'mail', 'not used')))]
            tab._show_tools()
            for name in ('s1__find', 's0__find'):
                tab.switches.switches[name].set_active(True)
            self.assertEqual((line.servers.get_text(), line.servers.get_use_markup()),
                             (_('This agent may also use these outside servers, which are not held by this: {servers}').format(servers='<b>docs</b>, mail'), False))
            for name in ('s1__find', 's0__find'):
                tab.switches.switches[name].set_active(False)
            self.assertFalse(line.servers.get_visible())
            # What the run would begin with, of a tab that was never sent.
            tab.switches.files_switch.set_active(True)
            pump_until(lambda: tab.folders.paths(), timeout=WAIT)
            tab.folders.set_values(work, [])
            tab.folders.emit('changed')
            self.read(tab)
            held = 'It is read-only: its files can be read, not changed.'
            for may in (False, True):
                line.switch.set_active(may)
                self.read(tab)
                found = tab._next_run()[1](False)
                self.assertEqual(any(held in part['text'] for part in found['parts']), not may, found)


class BoundTests(TaskLineCase):
    """A run is made for what the tab says it is for, or none is."""

    def not_made(self, tab, words=None):
        """Run, for which no run is made, since what the tab works on was changed meanwhile: the message stays, and that is said under it."""
        before, text = self.newest_run(tab), tab.chat_input.entry.read_draft()
        self.press_run(tab)
        pump_until(lambda: tab.sending is None and tab.error, timeout=WAIT)
        self.read(tab, lambda: not self.says(tab).title)
        self.assertEqual((self.newest_run(tab), tab.chat_input.entry.read_draft(), tab.error),
                         (before, text, words or _('What this tab works on was changed meanwhile, so nothing was sent.')))

    def test_of_a_draft_whose_plan_was_deleted_none_is_made_whether_the_store_or_the_send_finds_it(self):
        gone = f"{_('The plan was deleted. This tab works on none now.')} {task_line.reviewer_no_more(False)}"
        for typed in (False, True):
            with self.subTest(typed=typed):
                plan = self.plan('Two')
                self.tasks(plan, 'Look')
                found = self.found(plan)
                tab = self.shown.new_agent_on_plan(found, {'for': REVIEW, 'task': 1}, 'Review it.', found['tasks'][0])
                self.assertIs(self.taken(self.shown, 'agent'), tab)
                tab.switches.files_switch.set_active(False)
                tab.agent_switches.switch.set_active(False)
                self.read(tab)
                tab.draft.flush()
                pump_until(lambda: tab.draft.idle and tab.run_button.get_sensitive(), timeout=WAIT)
                with patch.object(tab.works_on, '_noticed'):
                    self.engine.delete_project_plan({'id': plan})
                    if typed:
                        tab.chat_input.entry.restore_draft('Review it well.')
                        tab.draft.changed()
                    self.not_made(tab)
                self.assertEqual((tab.strategy.chat_id, tab.draft.plan, self.says(tab).notes), (None, None, gone))
                # Said once; and the next press is for what the tab says now.
                self.press_run(tab)
                self.ran(tab)
                self.assertEqual(self.session(tab), (None, 'automatic', None))
                self.assertEqual(self.says(tab), task_line.Said())

    def test_of_a_session_that_another_window_took_off_its_review_none_is_made(self):
        tab = self.opens_on(2, REVIEW)
        self.press_run(tab)
        self.ran(tab)
        self.unfold(tab)
        self.read(tab, lambda: self.says(tab).usable)
        self.write(tab, 'Look again.')
        with patch.object(tab.works_on, '_noticed'):
            self.engine.update_session({'contextId': tab.strategy.chat_id, 'planWork': ALL_OF_IT})
            self.not_made(tab)
        self.assertEqual(self.says(tab), task_line.Said(notes=task_line.reviewer_no_more(True)))
        self.press_run(tab)
        self.ran(tab, 1)
        self.assertEqual(self.session(tab)[2], ALL_OF_IT)

    def test_pressed_before_the_session_is_read_after_a_run_the_run_waits_for_that(self):
        tab = self.opens_on(2)
        self.press_run(tab)
        self.ran(tab)
        self.unfold(tab)
        self.read(tab, lambda: self.says(tab).usable)
        self.write(tab, 'Go on.')
        head = tab.works_on
        head._past = True  # a run ended, and nothing was read since
        self.press_run(tab)
        self.assertIsNone(tab.sending)
        self.ran(tab, 1)
        self.unfold(tab)
        self.read(tab, lambda: self.says(tab).usable)
        # What is read stands against it: that is shown, and nobody presses Run again for the person.
        self.write(tab, 'And on.')
        before = self.newest_run(tab)
        with patch.object(head, '_noticed'):
            self.change(self.one, 2, text='Otherwise')
            head._past = True
            self.press_run(tab)
            self.read(tab, lambda: self.says(tab).changed)
        self.assertEqual((self.newest_run(tab), tab.sending, tab.error), (before, None, ''))
        with patch.object(head, '_noticed'):
            self.engine.update_session({'contextId': tab.strategy.chat_id, 'planWork': ALL_OF_IT})
            head._past = True
            self.not_made(tab)
        # One that cannot be read is not waited for.
        self.engine.update_session({'contextId': tab.strategy.chat_id, 'planWork': {'for': DO_TASK, 'task': 2}})
        self.read(tab, lambda: self.says(tab).title)
        tab.error = ''
        with patch.object(self.engine, 'list_project_plans', side_effect=EngineError('Not now.')), self.assertLogs('src.widgets.works_on', 'WARNING'):
            head._past = True
            self.press_run(tab)
            pump_until(lambda: tab.error == 'Not now.', timeout=WAIT)
        self.assertEqual((self.newest_run(tab), tab.sending), (before, None))

    def test_a_refusal_that_is_so_no_more_as_the_tab_reads_it_is_said_in_its_own_words(self):
        tab = self.opens_on(2)
        self.press_run(tab)
        self.ran(tab)
        self.unfold(tab)
        self.read(tab, lambda: self.says(tab).usable)
        self.write(tab, 'Go on.')
        held = ProjectPlanRefusedError('Another agent had it.', {'reason': 'taskHeld', 'task': self.task(2)})
        with patch.object(self.engine, 'send', side_effect=held):
            self.press_run(tab)
            pump_until(lambda: tab.sending is None and tab.error, timeout=WAIT)
        self.read(tab)
        self.assertEqual((tab.error, self.says(tab).trouble, self.says(tab).changed), ('Another agent had it.', None, ()))


class SessionTests(TaskLineCase):
    def test_reworded_after_a_run_was_stopped_it_is_said_also_where_the_tab_was_closed_or_had_read_nothing(self):
        sections = {each['words']: each['name'] for each in self.engine.project_plan_version({'id': self.one, 'version': 1})['sections']}
        tab = self.opens_on(2)
        gates = self.fills_the_queue()
        self.press_run(tab)
        pump_until(lambda: tab.strategy.chat_id is not None and tab.sending is None and self.newest_run(tab)[1] == 'TASK_STATE_SUBMITTED', timeout=WAIT)
        session = tab.strategy.chat_id
        with patch.object(tab.works_on, '_go'):  # nothing is read meanwhile
            self.click(tab.stop_button)
            pump_until(lambda: self.newest_run(tab)[1] == 'TASK_STATE_CANCELED', timeout=WAIT)
            self.change(self.one, 2, section={'version': 1, 'name': sections[STORE]})
        gates()
        self.settled(tab)
        self.unfold(tab)
        tab.works_on._wanted(works_on.PLANS)
        self.read(tab, lambda: self.says(tab).changed)
        section = (_('Its section was: {section}').format(section=_('None')), _('Its section is now: {section}').format(section=f'Release > {STORE}'))
        self.assertEqual(self.says(tab).changed[1:], section)
        # Closed, and reworded too.
        tabs = self.shown.section_of(tab)
        tabs.tab_view.close_page(tabs.tab_view.get_page(tab))
        pump_until(lambda: tab not in self.shown.tabs(), timeout=WAIT)
        self.change(self.one, 2, text='Otherwise')
        self.shown.open_session(session)
        again = self.taken(self.shown, 'agent')
        self.read(again, lambda: self.says(again).changed)
        self.assertEqual(self.says(again).changed[1:], (_('It was: {text}').format(text='Second'), _('It is now: {text}').format(text='Otherwise'), *section))
        again.switches.files_switch.set_active(False)
        self.write(again, 'Now.')
        self.press_run(again)
        self.ran(again, 1)
        self.assertEqual((again.error, self.newest_run(again)[1], self.says(again).changed), ('', 'TASK_STATE_COMPLETED', ()))

    def test_in_a_session_s_tab_it_stands_as_in_a_new_one_with_the_plans_switched_off_too(self):
        tab = self.opens_on(1)
        self.press_run(tab)
        self.ran(tab)
        self.unfold(tab)
        line = tab.works_on.line
        self.read(tab, lambda: line.take_off.get_mapped() and line.take_off.get_sensitive())
        self.assertEqual(self.says(tab), task_line.Said(_('Task {number} of “{plan}”').format(number=1, plan=NAME), 'First <i>&amp; - of two lines'))
        self.assertNotEqual(self.task(1)['status'], 'pending')  # which its own run began: nobody else had it last
        tab.plan_page.plans_switch.set_active(False)
        self.assertEqual(line.notes.get_text(), task_line.plans_off())
        tab.plan_page.plans_switch.set_active(True)
        self.assertFalse(line.notes.get_visible())
        # Open shows the plan's window, at the task.
        line.open.emit('clicked')
        window = self.shown.project_windows.plans[self.one]
        self.addCleanup(window.close)
        pump_until(lambda: window.plan is not None and window.tasks.row(1) is not None and window.tasks.row(1).get_expanded(), timeout=WAIT)
        self.change(self.one, 1, text='Otherwise')
        self.read(tab, lambda: self.says(tab).changed)
        self.write(tab, 'Go on.')
        self.press_run(tab)
        self.ran(tab, 1)
        self.unfold(tab)
        self.read(tab, lambda: self.says(tab).task == 'Otherwise')
        self.assertEqual((tab.error, self.says(tab).changed), ('', ()))
        line.take_off.emit('clicked')
        self.read(tab)
        self.assertEqual((self.says(tab), self.session(tab)[2]), (task_line.Said(), ALL_OF_IT))

    def test_changed_in_the_queue_the_question_is_asked_in_the_tab_and_the_line_says_nothing_beside_it(self):
        tab = self.opens_on(2)
        store = self.runtime.engine.inner.plan_work_store
        begin, changed = store.begin, []

        def meanwhile(*args, **named):
            if not changed:
                changed.append(1)
                self.storage.db.project_tasks.change(self.one, [{'number': 2, 'revision': self.task(2)['revision'], 'text': 'In the queue'}])
            return begin(*args, **named)
        with patch.object(store, 'begin', meanwhile):
            self.press_run(tab)
            pump_until(lambda: self.newest_run(tab)[1] in ('TASK_STATE_INPUT_REQUIRED', 'TASK_STATE_AUTH_REQUIRED') and not self.says(tab).usable, timeout=WAIT)
        self.read(tab)
        self.assertEqual((self.says(tab).trouble, self.says(tab).changed), (None, ()))
        self.click(tab.stop_button)
        pump_until(lambda: self.newest_run(tab)[1] in ('TASK_STATE_CANCELED', 'TASK_STATE_FAILED') and self.engine.idle, timeout=WAIT)
        self.settled(tab)
        self.unfold(tab)
        self.read(tab, lambda: self.says(tab).usable and self.says(tab).task == 'In the queue')
        self.assertEqual((self.says(tab).trouble, self.says(tab).changed[1:]), (None, (_('It was: {text}').format(text='Second'), _('It is now: {text}').format(text='In the queue'))))
        self.write(tab, 'Now.')
        self.press_run(tab)
        self.ran(tab, 1)
        self.assertEqual((tab.error, self.task(2)['contextId'], self.newest_run(tab)[1]), ('', tab.strategy.chat_id, 'TASK_STATE_COMPLETED'))
