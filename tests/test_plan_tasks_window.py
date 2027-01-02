"""The tasks of a project's plan in its window, and who works on it (step 25, WP-469), from real windows over a real engine, with no session open but where one is said: added, reworded, moved, ticked,
taken out and brought back; changed in two windows at once, and by an agent; changed while a run holds the task, and that run stopped; a task's section, its result and what it was done by; a plan with no
document; the sessions that work on it and the versions they use; what changed since the approval; and the sections for every agent. Needs a display."""
import unittest
from contextlib import contextmanager
from gettext import gettext as _, ngettext
from unittest.mock import patch

from gi.repository import Gdk, Gtk

from src.project_task_store import AGENT
from src.run_words import when
from src.widgets.plan_window import LEAST
from src.widgets.plan_task_dialogs import SectionDialog, SinceDialog
from src.widgets.project_parts import holds_focus
from test_project_plan_window import ProjectPlanWindowCase
from test_session_projects import MARKUP, WAIT
from test_ui import pump_until
from test_works_on import STORE, TEXT

NONE = Gdk.ModifierType(0)


class TasksCase(ProjectPlanWindowCase):
    def setUp(self):
        super().setUp()
        # A row that opens, and the column of a narrow window, move for a while where animations are on.
        settings = Gtk.Settings.get_default()
        settings.set_property('gtk-enable-animations', False)
        self.addCleanup(settings.reset_property, 'gtk-enable-animations')

    def has(self, window, met):
        """Wait until the window is still and what is said of it holds."""
        try:
            pump_until(lambda: window.still() and met(), timeout=WAIT)
        except AssertionError:
            self.fail(f'{self.listed(window)} {self.notes(window)} {window.failure.get_text()!r} {window.still()}')

    def listed(self, window):
        """Each row of the list, in the order it is seen in: its title, what is under it, and whether it is ticked."""
        return [(row.get_title(), row.get_subtitle(), row.check.get_active()) for row in self.seen(window.tasks.list) if hasattr(row, 'check')]

    def notes(self, window):
        """What stands under each row that has a note, by the task's number."""
        found = {}
        for (what, number), row in window.tasks.list.rows.items():
            if what == 'note':
                by = row.by.get_first_child()
                found[number] = [words for words in (row.refused.get_text(), row.now.get_text(), by and by.get_text(), row.told.get_text()) if words]
        return found

    @staticmethod
    def seen(listed):
        found, at = [], 0
        while (row := listed.get_row_at_index(at)) is not None:
            found.append(row)
            at += 1
        return found

    def unfolds(self, window, number):
        """A task's row, opened; what it opens to."""
        row = window.tasks.row(number)
        row.set_expanded(True)
        self.has(window, lambda: row.details is not None and window.newest_sections() is not None or not window.versions)
        return row.details

    def task(self, plan_id, number):
        found = self.reads(plan_id)
        return next(task for task in [*found['tasks'], *found['tasksOut']] if task['number'] == number)

    def presses(self, form, key, state=NONE):
        return form.keys.emit('key-pressed', key, 0, state)

    @staticmethod
    def key(widget, trigger):
        """A shortcut of a widget pressed; whether it was taken."""
        controllers, wanted = widget.observe_controllers(), Gtk.ShortcutTrigger.parse_string(trigger)
        shortcut = next(each.get_item(n) for each in (controllers.get_item(at) for at in range(controllers.get_n_items())) if isinstance(each, Gtk.ShortcutController)
                        for n in range(each.get_n_items()) if each.get_item(n).get_trigger().equal(wanted))
        return shortcut.get_action().activate(Gtk.ShortcutActionFlags(0), widget, None)

    def alt(self, row, key):
        """Alt+Up or Alt+Down on a row."""
        self.assertTrue(self.key(row, f'<Alt>{key}'))

    def numbers(self, window):
        return [int(title.split('.')[0]) for title, _under, _ticked in self.listed(window)]

    def types(self, form, text):
        form.view.get_buffer().set_text(text)

    def saves(self, form, text):
        """A text written and saved with Ctrl+Enter."""
        self.types(form, text)
        self.assertTrue(self.presses(form, Gdk.KEY_Return, Gdk.ModifierType.CONTROL_MASK))

    def by_agent(self, plan_id, number, run=None, told=True, **fields):
        """A change of a task by the agent of `worked`."""
        session, ended = self.worked()
        found = self.task(plan_id, number)
        self.storage.db.project_tasks.change(plan_id, [{'number': number, 'revision': found['revision'], 'state': found['state'], **fields}], AGENT, session, run or ended)
        if told:
            self.engine._plans_changed(self.project, [plan_id])
        return session

    @contextmanager
    def unread(self, window):
        """What is told meanwhile does not reach the window: a change made elsewhere at the same moment."""
        with patch.object(window, '_wanted'):
            yield


class ChangeTests(TasksCase):
    def test_added_in_a_row_reworded_moved_by_the_keys_ticked_taken_out_and_brought_back(self):
        plan = self.plan()
        window = self.open(plan, 1)
        tasks = window.tasks
        self.assertEqual((tasks.get_parent(), tasks.none.get_text(), tasks.count.get_visible()), (window.tasks_side, _('It has no tasks yet.'), False))
        self.click(tasks.add)
        self.assertTrue(holds_focus(tasks.new.view))
        for number, text in enumerate(('First', MARKUP, 'Third\nof two lines'), 1):
            self.saves(tasks.new, text)
            self.has(window, lambda number=number: len(self.listed(window)) == number)
            self.assertEqual((tasks.new.text(), tasks.new.get_visible(), holds_focus(tasks.new.view)), ('', True, True))
        self.assertTrue(self.presses(tasks.new, Gdk.KEY_Escape))
        self.assertEqual((tasks.new.get_visible(), holds_focus(tasks.add)), (False, True))
        self.assertEqual(self.listed(window), [('1. First', '', False), (f'2. {MARKUP}', '', False), ('3. Third of two lines', '', False)])
        self.assertFalse(tasks.row(2).get_use_markup())
        self.assertEqual([task['text'] for task in self.reads(plan)['tasks']], ['First', MARKUP, 'Third\nof two lines'])

        # Reworded in its place.
        first = self.unfolds(window, 1)
        self.click(first.reword)
        self.assertEqual((first.text_form.text(), holds_focus(first.text_form.view), first.reword.get_visible()), ('First', True, False))
        self.types(first.text_form, 'First of all')
        self.click(first.text_form.save)
        self.has(window, lambda: self.listed(window)[0][0] == '1. First of all')
        self.assertEqual((first.text_form.get_visible(), holds_focus(first.reword)), (False, True))
        # Moved by the keys: the focus stays with the task, and a second press goes from where the first put it.
        row = tasks.row(1)
        row.set_expanded(False)
        self.assertTrue(row.grab_focus())
        self.alt(row, 'Down')
        self.alt(row, 'Down')
        self.has(window, lambda: self.numbers(window) == [2, 3, 1])
        self.assertEqual(([task['number'] for task in self.reads(plan)['tasks']], holds_focus(row), tasks.row(1) is row), ([2, 3, 1], True, True))
        self.alt(row, 'Down')
        self.alt(row, 'Up')
        self.has(window, lambda: self.numbers(window) == [2, 1, 3])
        # The same by its buttons, each there where it does something.
        for number, buttons in ((2, (False, True)), (1, (True, True)), (3, (True, False))):
            details = self.unfolds(window, number)
            self.assertEqual((details.up.get_visible(), details.down.get_visible()), buttons)
        self.click(self.unfolds(window, 3).up)
        self.has(window, lambda: self.numbers(window) == [2, 3, 1])
        # At the top its focus goes to the other of the two, and not to Take Out.
        third = self.unfolds(window, 3)
        third.up.grab_focus()
        self.click(third.up)
        self.has(window, lambda: self.numbers(window) == [3, 2, 1])
        self.assertTrue(third.down.has_focus() and not third.up.get_visible())
        self.click(third.down)
        self.has(window, lambda: self.numbers(window) == [2, 3, 1])
        self.assertEqual([task['number'] for task in self.reads(plan)['tasks']], [2, 3, 1])
        # Ticked, and opened again.
        done = _('{done} of {count} done')
        tasks.row(3).check.set_active(True)
        self.has(window, lambda: self.listed(window)[1][1:] == (_('Done'), True))
        self.assertEqual((self.task(plan, 3)['status'], tasks.count.get_text()), ('done', done.format(done=1, count=3)))
        tasks.row(3).check.set_active(False)
        self.has(window, lambda: self.listed(window)[1][1:] == ('', False))
        self.assertEqual((self.task(plan, 3)['status'], tasks.count.get_text()), ('pending', done.format(done=0, count=3)))
        # Ticked three times at once, it is as it was ticked last.
        for wanted in (True, False, True):
            tasks.row(3).check.set_active(wanted)
        self.has(window, lambda: self.listed(window)[1][1:] == (_('Done'), True))
        self.assertEqual(self.task(plan, 3)['status'], 'done')
        # Taken out from the middle, and put back there.
        third = self.unfolds(window, 3)
        third.out.grab_focus()
        self.click(third.out)
        self.has(window, lambda: self.numbers(window) == [2, 1])
        self.assertTrue(holds_focus(tasks.row(1)))
        self.assertEqual((tasks.taken.get_label(), tasks.count.get_text()), (_('Taken Out ({n})').format(n=1), done.format(done=0, count=2)))
        tasks.taken.set_expanded(True)
        pump_until(lambda: 3 in tasks.taken_rows.rows and tasks.taken_rows.get_mapped(), timeout=WAIT)
        out = tasks.taken_rows.rows[3]
        self.assertEqual(out.get_title(), '3. Third of two lines')
        out.back.grab_focus()
        self.click(out.back)
        self.has(window, lambda: self.numbers(window) == [2, 3, 1])
        self.assertEqual((tasks.taken.get_visible(), self.task(plan, 3)['outAt']), (False, None))
        # The last one there is has neither: the focus goes to its row.
        first.up.grab_focus()
        for number in (2, 3):
            self.change(plan, number, out=True)
        self.has(window, lambda: self.numbers(window) == [1])
        self.assertTrue(holds_focus(tasks.row(1)) and not holds_focus(first))
        # One brought back by the keyboard hands the focus to the next row, and not to its button.
        tasks.taken.set_expanded(True)
        self.has(window, lambda: list(tasks.taken_rows.rows) == [2, 3] and tasks.taken_rows.get_mapped())
        tasks.taken_rows.rows[2].back.grab_focus()
        self.click(tasks.taken_rows.rows[2].back)
        self.has(window, lambda: self.numbers(window) == [2, 1])
        self.assertIs(window.get_focus(), tasks.taken_rows.rows[3])

    def test_what_the_daemon_refuses_is_said_at_the_field_which_stays_and_a_finished_plan_takes_changes(self):
        plan = self.plan()
        self.tasks(plan, *(f'Task {number}' for number in range(1, 101)))
        self.engine.put_project_plan({'id': plan, 'finished': True})
        window = self.open(plan, 1)
        tasks = window.tasks
        self.assertEqual(self.numbers(window), list(range(1, 101)))
        self.click(tasks.add)
        for text, words in (('', _('A task must have a text.')),
                            ('x' * 501, _('This task has {size} characters, and a task may have at most {most}, so nothing was saved.').format(size=501, most=500)),
                            ('One more', _('A plan may have at most {most} tasks that are not taken out, so nothing was saved.').format(most=100))):
            with self.subTest(text=text[:9]):
                self.saves(tasks.new, text)
                self.has(window, lambda words=words: tasks.new.refused.get_text() == words)
                self.assertEqual((tasks.new.text(), tasks.new.view.get_editable()), (text, True))
        details = self.unfolds(window, 50)
        self.click(details.edit)
        self.saves(details.result_form, 'y' * 2001)
        self.has(window, lambda: bool(details.result_form.refused.get_text()))
        self.assertEqual(details.result_form.text(), 'y' * 2001)
        self.saves(details.result_form, 'It **went** so.')
        self.has(window, lambda: details.result.get_text() == 'It **went** so.')
        self.assertEqual((details.result.get_use_markup(), details.edit.get_label(), details.result_by.get_first_child().get_text()),
                         (False, _('Edit'), _('By you, {time}.').format(time=when(self.task(plan, 50)['result']['at']))))
        # What is asked for behind a text that is refused is done all the same.
        self.click(details.edit)
        self.types(details.result_form, 'z' * 2001)
        self.click(details.result_form.save)
        tasks.row(50).check.set_active(True)
        self.has(window, lambda: bool(details.result_form.refused.get_text()) and tasks.row(50).check.get_active() and not self.notes(window))
        self.assertEqual(self.task(plan, 50)['status'], 'done')
        # With the focus in either field the keys that move a task do nothing.
        self.click(details.reword)
        for form in (details.text_form, details.result_form):
            form.view.grab_focus()
            self.assertFalse(self.key(tasks.row(50), '<Alt>Up'))
        self.assertEqual(self.numbers(window), list(range(1, 101)))
        for form in (details.text_form, details.result_form):
            self.click(form.cancel)
        # An empty one takes it away.
        self.click(details.edit)
        self.saves(details.result_form, ' ')
        self.has(window, lambda: not details.result.get_visible())
        self.assertEqual((details.edit.get_label(), self.task(plan, 50)['result']), (_('Write a Result'), None))

    def test_a_text_being_written_stays_as_the_plan_is_read_anew(self):
        plan = self.plan()
        self.tasks(plan, 'First', 'Second')
        window = self.open(plan, 1)
        first = self.unfolds(window, 1)
        self.click(first.reword)
        self.types(first.text_form, 'Half a')
        row = window.tasks.row(1)
        self.tasks(plan, 'Third')
        self.change(plan, 2, text='Second, reworded', after=None)
        self.by_agent(plan, 2, status='in_progress')
        self.has(window, lambda: [title for title, _under, _ticked in self.listed(window)] == ['2. Second, reworded', '1. First', '3. Third'])
        self.assertEqual((window.tasks.row(1) is row, row.get_expanded(), first.text_form.text(), holds_focus(first.text_form.view)), (True, True, 'Half a', True))
        # Escape elsewhere in the window goes to the field, its row unfolded, and there it gives the text up.
        window.scrolled.grab_focus()
        row.set_expanded(False)
        window._escape()
        self.assertTrue(not window.closed and row.get_expanded() and holds_focus(first.text_form.view))
        self.assertTrue(self.presses(first.text_form, Gdk.KEY_Escape))
        self.assertEqual((first.text_form.get_visible(), self.task(plan, 1)['text']), (False, 'First'))
        window._escape()
        self.assertTrue(window.closed)


class TwoWindowsTests(TasksCase):
    """Changed elsewhere at the same moment: by another window on the same engine, and by an agent."""

    def elsewhere(self, by='person', session=None, at=None):
        if by == 'person':
            return _('By you in another window, {time}.').format(time=when(at))
        return _('By an agent in “{session}”, {time}.').format(session=session, time=when(at))

    def test_ticked_here_and_by_an_agent_at_once_and_ticked_here_as_it_is_opened_again_elsewhere(self):
        plan = self.plan()
        self.tasks(plan, 'First', 'Second')
        self.worked()
        window = self.open(plan, 1)
        row = window.tasks.row(1)
        with self.unread(window):
            self.by_agent(plan, 1, status='done', had='all')
            row.check.set_active(True)
            pump_until(lambda: not window.tasks.busy, timeout=WAIT)
        self.has(window, lambda: self.listed(window)[0][2])  # both say the same: no conflict
        self.assertEqual((self.notes(window), self.task(plan, 1)['marked']['by']), ({}, 'agent'))
        with self.unread(window):
            self.change(plan, 2, status='done')
            self.change(plan, 2, status='pending')
            window.tasks.row(2).check.set_active(True)
            pump_until(lambda: not window.tasks.busy, timeout=WAIT)
        marked = self.task(plan, 2)['marked']
        self.has(window, lambda: 2 in self.notes(window))
        self.assertEqual(self.notes(window)[2], [_('Task {number} was marked or given a result since, so nothing was saved.').format(number=2), _('It reads: {text}').format(text='Second'),
                                                 self.elsewhere(at=marked['at'])])
        self.assertEqual((self.listed(window)[1][2], self.task(plan, 2)['status']), (False, 'pending'))
        # It goes as the task is another once more, since it says what is there "now".
        self.change(plan, 2, text='Second, reworded')
        self.has(window, lambda: self.listed(window)[1][0] == '2. Second, reworded')
        self.assertEqual(self.notes(window), {})
        # Pressed again, it is from what the person has read now.
        window.tasks.row(2).check.set_active(True)
        self.has(window, lambda: self.listed(window)[1][2] and not self.notes(window))
        self.assertEqual(self.task(plan, 2)['status'], 'done')

    def test_a_mark_refused_names_the_agent_that_made_the_first(self):
        plan = self.plan()
        self.tasks(plan, 'First')
        session, _run = self.worked()
        self.engine.update_session({'contextId': session, 'title': MARKUP})
        window = self.open(plan, 1)
        row = window.tasks.row(1)
        row.check.set_active(True)
        self.has(window, lambda: self.listed(window)[0][2])
        with self.unread(window):
            self.by_agent(plan, 1, status='in_progress')
            row.check.set_active(False)
            pump_until(lambda: not window.tasks.busy, timeout=WAIT)
        marked = self.task(plan, 1)['marked']
        self.has(window, lambda: self.notes(window).get(1, [])[1:] == [_('It is marked in progress now.'), self.elsewhere('agent', MARKUP, marked['at'])])
        self.assertEqual(self.listed(window), [('1. First', f"{_('Interrupted')} · {_('Its run ended and did not mark it.')}", False)])
        self.click(window.tasks.list.rows['note', 1].dismiss)
        self.assertEqual(self.notes(window), {})

    def test_reworded_in_both_each_text_is_shown_and_the_second_saved_all_the_same(self):
        plan = self.plan()
        self.tasks(plan, 'First')
        window = self.open(plan, 1)
        other, _tab = self.opens()
        self.addCleanup(other.project_windows.close)
        there = other.show_plan(plan)
        self.has(there, lambda: there.get_mapped() and there.plan is not None and len(self.listed(there)) == 1)
        mine, theirs = self.unfolds(window, 1), self.unfolds(there, 1)
        for details, text in ((mine, f'Mine {MARKUP}'), (theirs, f'Theirs {MARKUP}')):
            self.click(details.reword)
            self.types(details.text_form, text)
        self.click(theirs.text_form.save)
        self.has(there, lambda: self.listed(there)[0][0] == f'1. Theirs {MARKUP}')
        self.has(window, lambda: self.listed(window)[0][0] == f'1. Theirs {MARKUP}')
        self.click(mine.text_form.save)
        changed = self.task(plan, 1)['changed']
        form = mine.text_form
        self.has(window, form.anyway.get_visible)
        self.assertEqual((form.refused.get_text(), form.now.get_text(), form.by.get_first_child().get_text(), form.text()), (
            _('Task {number} was changed since, so nothing was saved.').format(number=1),
            '\n'.join([_('It was: {text}').format(text='First'), _('It is now: {text}').format(text=f'Theirs {MARKUP}')]), self.elsewhere(at=changed['at']), f'Mine {MARKUP}'))
        self.assertEqual((form.now.get_use_markup(), self.notes(window), form.save.get_visible(), holds_focus(form.view)), (False, {}, False, True))
        self.assertTrue(self.presses(form, Gdk.KEY_Return, Gdk.ModifierType.CONTROL_MASK))  # by the button alone, once the other text was there to be read
        self.assertFalse(form.busy)
        self.click(form.anyway)
        self.has(window, lambda: not form.get_visible())
        self.has(there, lambda: self.listed(there)[0][0] == f'1. Mine {MARKUP}')

    def test_taken_out_while_its_text_is_written_it_stays_and_is_saved_all_the_same_or_given_up(self):
        plan = self.plan()
        self.tasks(plan, 'First', 'Second', 'Third')
        session = self.worked()[0]
        window = self.open(plan, 1)
        second = self.unfolds(window, 2)
        self.click(second.reword)
        self.types(second.text_form, 'Mine')
        self.by_agent(plan, 2, out=True)
        self.has(window, lambda: self.listed(window)[1] == ('2. Second', _('Taken Out'), False))
        self.assertEqual((second.text_form.text(), window.tasks.count.get_text()), ('Mine', _('{done} of {count} done').format(done=0, count=2)))
        self.click(second.text_form.save)
        title = self.engine.get_session({'contextId': session})['title']
        self.has(window, lambda: second.text_form.refused.get_text() == _('Task {number} was taken out, so nothing was saved.').format(number=2)
                 and second.text_form.by.get_first_child().get_text() == self.elsewhere('agent', title, self.task(plan, 2)['changed']['at']))
        self.click(second.text_form.anyway)
        self.has(window, lambda: self.listed(window)[1] == ('2. Mine', '', False))
        self.assertIsNone(self.task(plan, 2)['outAt'])
        self.click(second.reword)
        self.types(second.text_form, 'Once more')
        self.by_agent(plan, 2, out=True)
        self.has(window, lambda: self.listed(window)[1][1] == _('Taken Out'))
        self.click(second.text_form.cancel)
        self.has(window, lambda: [row[0] for row in self.listed(window)] == ['1. First', '3. Third'])
        self.assertEqual(self.task(plan, 2)['text'], 'Mine')

    def test_what_is_changed_here_while_a_text_is_written_is_no_change_by_another(self):
        plan = self.plan()
        self.tasks(plan, 'First')
        window = self.open(plan, 1)
        first = self.unfolds(window, 1)
        self.click(first.reword)
        self.types(first.text_form, 'Mine')
        self.click(first.edit)
        self.types(first.result_form, 'Done so.')
        self.choose(first.choice, 'the-store')
        window.tasks.row(1).check.set_active(True)
        self.click(first.text_form.save)
        self.click(first.result_form.save)
        self.has(window, lambda: not (first.text_form.get_visible() or first.result_form.get_visible()))
        task = self.task(plan, 1)
        self.assertEqual((task['text'], task['section']['name'], task['status'], task['result']['text'], self.notes(window)), ('Mine', 'the-store', 'done', 'Done so.', {}))


class SeenTests(TasksCase):
    """What an agent did in between is not taken for seen, also where a change made here is answered with it."""

    def between(self, other, **agent):
        """A result being written, and then what an agent does of the task before the window hears of it, and `other(window)`, a change here that says nothing of it; then the result saved: refused."""
        plan = self.plan()
        self.tasks(plan, 'First', 'Second')
        session, _run = self.worked()
        self.engine.update_session({'contextId': session, 'title': MARKUP})
        window = self.open(plan, 1)
        second = self.unfolds(window, 2)
        self.click(second.edit)
        self.types(second.result_form, 'Mine')
        with self.unread(window):
            self.by_agent(plan, 2, told=False, **agent)
            other(window)
            pump_until(lambda: not window.tasks.busy, timeout=WAIT)
        self.has(window, lambda: self.listed(window)[self.numbers(window).index(2)][2])
        form = second.result_form
        self.click(form.save)
        self.has(window, form.anyway.get_visible)
        task = self.task(plan, 2)
        self.assertEqual((task['result']['text'], form.text(), form.now.get_text().split('\n')), (
            'Theirs', 'Mine', [_('It is marked done now.'), _('Its result is now: {text}').format(text='Theirs')]))
        says = _('By an agent in “{session}”, {time}.').format(session=MARKUP, time=when(task['marked']['at']))
        self.has(window, lambda: form.by.get_first_child().get_text() == says)
        self.click(form.anyway)
        self.has(window, lambda: not form.get_visible())
        self.assertEqual(self.task(plan, 2)['result']['text'], 'Mine')

    def test_a_result_before_a_tick_that_asks_for_what_is_there(self):
        self.between(lambda window: window.tasks.row(2).check.set_active(True), status='done', had='all', result='Theirs')

    def test_a_result_before_the_task_is_moved(self):
        self.between(lambda window: self.click(window.tasks.row(2).details.up), status='done', had='all', result='Theirs')

    def test_a_result_before_it_is_given_another_section(self):
        self.between(lambda window: self.choose(window.tasks.row(2).details.choice, 'the-store'), status='done', had='all', result='Theirs')

    def test_another_wording_before_a_tick_that_asks_for_what_is_there(self):
        plan = self.plan()
        self.tasks(plan, 'First')
        self.worked()
        window = self.open(plan, 1)
        first = self.unfolds(window, 1)
        self.click(first.reword)
        self.types(first.text_form, 'Mine')
        with self.unread(window):
            self.by_agent(plan, 1, told=False, status='done', had='all', text='Theirs')
            window.tasks.row(1).check.set_active(True)
            # Asked for before that was answered, it is of a task the person had not seen either.
            first.out.emit('clicked')
            pump_until(lambda: not window.tasks.busy, timeout=WAIT)
        self.has(window, lambda: self.listed(window)[0] == ('1. Theirs', _('Done'), True))
        self.assertEqual(self.notes(window)[1][0], _('Task {number} was changed since, so nothing was saved.').format(number=1))
        self.click(first.text_form.save)
        self.has(window, first.text_form.anyway.get_visible)
        self.assertEqual((first.text_form.now.get_text().split('\n')[:2], self.task(plan, 1)['text'], self.task(plan, 1)['outAt']),
                         ([_('It was: {text}').format(text='First'), _('It is now: {text}').format(text='Theirs')], 'Theirs', None))

    def test_a_press_that_began_before_the_other_text_came_does_not_save_over_it(self):
        plan = self.plan()
        self.tasks(plan, 'First')
        window = self.open(plan, 1)
        first = self.unfolds(window, 1)
        self.click(first.reword)
        form = first.text_form
        self.types(form, 'Mine')
        with self.unread(window):
            self.change(plan, 1, text='Theirs')
            form.save.grab_focus()
            self.click(form.save)
            form.save.emit('activate')  # Enter once more: GTK clicks the button a moment later
            clicked = []
            form.save.connect('clicked', lambda _button: clicked.append(True))
            pump_until(lambda: form.anyway.get_visible() and bool(clicked), timeout=WAIT)
        self.assertTrue(holds_focus(form.view))
        form.presses.begins(10_000)
        form.presses.begins(10_200)  # the second press of a double click
        form.anyway.emit('clicked')
        self.assertEqual((form.busy, self.task(plan, 1)['text']), (False, 'Theirs'))
        form.presses.begins(20_000)
        form.anyway.emit('clicked')
        self.has(window, lambda: self.listed(window)[0][0] == '1. Mine')


class CloseTests(TasksCase):
    def written(self, name='One'):
        """A plan's window, a task of it being reworded."""
        plan = self.plan(name)
        self.tasks(plan, 'First')
        window = self.open(plan, 1)
        first = self.unfolds(window, 1)
        self.click(first.reword)
        return plan, window, first.text_form

    def test_it_is_asked_first_where_a_text_would_go_and_not_where_a_field_is_as_it_began(self):
        _plan, window, form = self.written()
        self.types(form, 'First, half')
        ways = (lambda: self.assertTrue(window.emit('close-request')), lambda: self.key(window, '<Control>w'))
        for way in ways:
            way()
            question = self.asked(window)
            self.assertEqual((question.get_heading(), question.get_default_response(), question.get_close_response()), (_('Close Without Saving?'), 'cancel', 'cancel'))
            if way is ways[1]:
                way()  # asked once
                self.assertIs(window.question, question)
            self.answers(question, 'cancel')
            self.assertEqual((window.closed, window.get_mapped(), form.text()), (False, True, 'First, half'))
        self.types(form, 'First')
        self.assertFalse(window.tasks.unsaved)
        self.click(window.tasks.add)
        self.types(window.tasks.new, 'Half a')
        self.key(window, '<Control>w')
        self.answers(self.asked(window), 'leave')
        pump_until(lambda: window.closed and window not in Gtk.Window.list_toplevels(), timeout=WAIT)
        _plan, window, form = self.written('Two')
        self.key(window, '<Control>w')
        self.assertEqual((window.closed, window.question), (True, None))

    def test_a_plan_deleted_elsewhere_takes_the_text_and_says_so_and_nothing_is_asked_as_tureen_quits(self):
        plan, window, form = self.written()
        self.types(form, 'First, half')
        with patch.object(self.main, 'say') as said:
            self.engine.delete_project_plan({'id': plan})
            pump_until(lambda: window.closed, timeout=WAIT)
            said.assert_called_once_with(_('This plan was deleted.'))
        _plan, window, form = self.written()
        self.types(form, 'First, half')
        self.main.project_windows.close()
        self.assertEqual((window.closed, window.question, self.main.project_windows.plans), (True, None, {}))


class RunTests(TasksCase):
    def test_changed_while_a_run_holds_it_the_agent_is_told_and_stopped_and_which_version_it_uses(self):
        plan = self.plan()
        self.tasks(plan, 'First', 'Second')
        tab = self.tab()
        self.pick(tab, plan)
        title = self.held(tab, plan)
        window = self.open(plan, 1)
        working = _('Working')
        self.has(window, lambda: self.listed(window)[0][1] == f'{working} · {title}')
        self.assertEqual((window.at_work.get_text(), self.sessions(window)), (
            ngettext('{n} agent working', '{n} agents working', 1).format(n=1), [(title, f"{working} · {_('does task {number}').format(number=1)}")]))
        # A newer version: each at work says which it uses.
        self.writes(plan, TEXT + 'More.\n')
        using = _('Using v{n}').format(n=1)
        self.has(window, lambda: self.listed(window)[0][1] == f'{working} · {title} · {using}')
        self.assertEqual(self.sessions(window), [(title, f"{working} · {_('does task {number}').format(number=1)} · {using}")])
        told = _('The agent at work on it is told with its next request.')
        row = window.tasks.row(1)
        # Nothing is asked. What another task is given is told to nobody.
        self.assertEqual((self.notes(window), window.question), ({}, None))
        window.tasks.row(2).check.set_active(True)
        row.check.set_active(True)
        self.has(window, lambda: self.notes(window) == {1: [told]})
        self.assertEqual(self.listed(window)[0][1:], (_('Done'), True))
        row.check.set_active(False)  # opened again is told too
        self.has(window, lambda: self.notes(window) == {1: [told]} and not self.listed(window)[0][2])
        first = self.unfolds(window, 1)
        self.click(first.reword)
        self.saves(first.text_form, 'First, reworded')
        self.has(window, lambda: self.notes(window) == {1: [told]})
        self.assertEqual(first.session.get_first_child().get_text(), _('Session: {session}').format(session=title))
        # Taken out by the keyboard: its note stays and does not get the focus, since its button stops the agent.
        first.out.grab_focus()
        self.click(first.out)
        out = f"{_('Task {number} of the plan was taken out.').format(number=1)} {told}"
        self.has(window, lambda: self.notes(window) == {1: [out]} and len(self.listed(window)) == 1)
        self.assertTrue(holds_focus(window.tasks.row(2)))
        window.tasks.taken.set_expanded(True)
        self.has(window, lambda: 1 in window.tasks.taken_rows.rows)
        self.click(window.tasks.taken_rows.rows[1].back)
        self.has(window, lambda: self.notes(window) == {1: [told]} and len(self.listed(window)) == 2)
        # What its own agent marked already is no news to it.
        window.tasks._told.clear()
        window.tasks.redraw()
        holder = self.task(plan, 1)['holder']
        with self.unread(window):
            found = self.task(plan, 1)
            self.storage.db.project_tasks.change(plan, [{'number': 1, 'revision': found['revision'], 'state': found['state'], 'status': 'done', 'had': 'all'}], AGENT, holder['contextId'],
                                                 holder['taskId'])
            window.tasks.row(1).check.set_active(True)
            pump_until(lambda: not window.tasks.busy, timeout=WAIT)
        self.has(window, lambda: self.listed(window)[0][2])
        self.assertEqual(self.notes(window), {})
        window.tasks.row(1).check.set_active(False)
        self.has(window, lambda: self.notes(window) == {1: [told]})
        stop = window.tasks.list.rows['note', 1].stop
        self.assertEqual(stop.get_label(), _('Stop Agent'))
        stop.grab_focus()
        self.click(stop)
        self.release.set()
        self.has(window, lambda: self.notes(window) == {} and not window.at_work.get_visible())
        self.assertIsNone(self.task(plan, 1)['holder'])
        self.by_agent(plan, 1, self.engine.list_tasks({'contextId': tab.strategy.chat_id})['tasks'][0]['id'], status='in_progress')
        self.has(window, lambda: self.listed(window)[0][1].startswith(f"{_('Interrupted')} · {_('Its run was stopped.')}"))

    def sessions(self, window):
        return [(row.get_title(), row.get_subtitle()) for row in self.seen(window.workers.at_work)]

    def test_each_state_is_told_in_words_and_who_works_by_name(self):
        plan = self.plan()
        self.tasks(plan, *'ABCDEF')
        window = self.open(plan, 1)
        given = window.plan
        states = ('queued', 'working', 'waiting', 'paused')
        holders = [{'taskId': f'run-{state}', 'contextId': f'session-{state}', 'title': f'{state} {MARKUP}', 'state': state} for state in states]
        workers = [{**holder, 'for': 'task', 'task': number, 'version': 1 if holder['state'] == 'working' else 2} for number, holder in enumerate(holders, 1)]
        workers += [{'taskId': 'run-review', 'contextId': 'session-review', 'title': 'Review', 'state': 'working', 'for': 'review', 'task': 5, 'version': None},
                    {'taskId': None, 'contextId': 'session-idle', 'title': 'Idle', 'state': 'failed', 'for': 'plan', 'task': None, 'version': None}]
        tasks = [*({**task, 'holder': holder} for task, holder in zip(given['tasks'], holders)), {**given['tasks'][4], 'status': 'in_progress', 'last': None},
                 {**given['tasks'][5], 'status': 'done'}]
        drawn = {**given, 'newest': {**given['newest'], 'version': 2}, 'tasks': tasks, 'workers': workers, 'workersMore': 3}
        window.tasks.draw(drawn)
        window.workers.draw(drawn)
        names, two, one = [f'{state} {MARKUP}' for state in states], _('Using v{n}').format(n=2), _('Using v{n}').format(n=1)
        says = [_('Queued'), _('Working'), _('Waiting for you'), _('Paused')]
        self.assertEqual([under for _title, under, _ticked in self.listed(window)], [
            f'{says[0]} · {names[0]} · {two}', f'{says[1]} · {names[1]} · {one}', f'{says[2]} · {names[2]} · {two}', f'{says[3]} · {names[3]} · {two}', _('Interrupted'), _('Done')])
        does = _('does task {number}')
        self.assertEqual(self.sessions(window), [*((name, f'{say} · {does.format(number=number)} · {version}') for number, name, say, version in zip((1, 2, 3, 4), names, says, (two, one, two, two))),
                                                 ('Review', f"{says[1]} · {_('reviews task {number}').format(number=5)}")])
        # What a run in the queue is told of a change it is to find before it begins.
        window.tasks._told[1] = tasks[0]['holder']['taskId']
        window.tasks.redraw()
        self.assertEqual(self.notes(window), {1: [_('Its run is in the queue, and looks at the task again before it begins.')]})
        others = window.workers
        self.assertEqual((others.others.get_label(), others.others.get_expanded()), (ngettext('{n} not at work', '{n} not at work', 4).format(n=4), False))
        others.others.set_expanded(True)
        self.assertEqual(([(row.get_title(), row.get_subtitle()) for row in self.seen(others.other_rows)], others.more.get_text()),
                         ([('Idle', f"{_('Failed')} · {_('works on the plan')}")], _('and {n} more').format(n=3)))

    def test_a_session_renamed_is_named_anew_and_shown(self):
        plan = self.plan()
        session, _run = self.worked()
        self.engine.update_session({'contextId': session, 'planId': plan})
        window = self.open(plan, 1)
        self.has(window, lambda: window.workers.others.get_visible())
        self.engine.update_session({'contextId': session, 'title': MARKUP})
        rows = window.workers.other_rows
        window.workers.others.set_expanded(True)
        self.has(window, lambda: [row.get_title() for row in self.seen(rows)] == [MARKUP])
        self.assertFalse(window.at_work.get_visible())
        with patch.object(self.other_sessions(), 'open_session') as opened:
            self.click(rows.rows[session].show_button)
            opened.assert_called_once_with(session)

    @staticmethod
    def other_sessions():
        from src.widgets import other_sessions
        return other_sessions


class SectionTests(TasksCase):
    def test_a_section_chosen_gone_to_gone_from_the_newest_and_named_twice(self):
        text = '# Release\n\n## Goal\n\n### Tests\n\nOne.\n\n## Store\n\n### Tests\n\nTwo.\n\n## Same\n\nA.\n\n## Same\n\nB.\n'
        plan = self.plan(text=text)
        self.tasks(plan, 'First')
        window = self.open(plan, 1)
        first = self.unfolds(window, 1)
        self.assertEqual([words for _name, words in first.choice.listed], [
            _('None'), 'Release', 'Goal', 'Release › Goal › Tests', 'Store', 'Release › Store › Tests', 'Release › Same (1)', 'Release › Same (2)'])
        self.assertFalse(first.go.get_visible())
        self.choose(first.choice, 'tests-1')
        self.has(window, lambda: first.go.get_visible())
        self.assertEqual(self.task(plan, 1)['section']['section']['above'], ['Release', 'Store'])
        with patch.object(window, 'bring') as brought:
            self.click(first.go)
            self.assertEqual([window.headings.index(each.args[0]) for each in brought.call_args_list], [4])
        self.writes(plan, text.replace('### Tests\n\nTwo.', 'Two.'))
        note = _('The newest version has no section “{section}”. Choose another one.').format(section='Tests')
        self.has(window, lambda: first.section_note.get_text() == note and len(first.choice.listed) == 8)
        self.assertEqual((first.choice.get_selected(), first.choice.listed[1][1], first.go.get_visible()), (1, 'Tests', False))
        self.choose(first.choice, 'same-1')
        self.has(window, lambda: not first.section_note.get_visible() and first.go.get_visible())
        self.writes(plan, text.replace('\nB.\n', '\nC.\n'))
        self.has(window, lambda: first.section_note.get_text() == _('The section “{section}” can no longer be told apart from another one. Choose it again.').format(section='Same'))
        self.choose(first.choice, None)
        self.has(window, lambda: self.task(plan, 1)['section'] is None and not first.section_note.get_visible())

    def test_what_it_was_done_by_its_section_then_and_now_and_a_result_of_an_agent(self):
        plan = self.plan()
        self.tasks(plan, 'First', 'Second', 'Third')
        for number in (1, 2, 3):
            self.change(plan, number, section={'version': 1, 'name': 'the-store'})
        session, _run = self.worked()
        self.engine.update_session({'contextId': session, 'title': MARKUP})
        self.by_agent(plan, 1, status='done', had='part', result='**Done** <b>so</b>')
        self.by_agent(plan, 2, status='done', had='none')
        self.change(plan, 3, status='done')
        window = self.open(plan, 1)
        by = _('By an agent in “{session}”, {time}.')
        first = self.unfolds(window, 1)
        self.has(window, lambda: first.result_by.get_first_child().get_text() == by.format(session=MARKUP, time=when(self.task(plan, 1)['result']['at'])))
        self.assertEqual((first.result.get_text(), first.result.get_use_markup(), first.done.get_text(), first.had.get_text(), first.compare.get_visible()), (
            '**Done** <b>so</b>', False, _('Done by version {n}.').format(n=1), _('The agent was given only a part of its section.'), False))
        self.engine.update_session({'contextId': session, 'title': 'Renamed'})
        self.has(window, lambda: first.result_by.get_first_child().get_text() == by.format(session='Renamed', time=when(self.task(plan, 1)['result']['at'])))
        second, third = self.unfolds(window, 2), self.unfolds(window, 3)
        self.assertEqual((second.had.get_text(), third.had.get_visible()), (_('The agent was not given its section.'), False))
        self.has(window, lambda: third.session.get_first_child().get_text() == _('By you, {time}.').format(time=when(self.task(plan, 3)['marked']['at'])))
        self.writes(plan, TEXT.replace('Keep it small.', 'Keep it **very** small.'))
        words = f"{_('Done by version {n}.').format(n=1)} {_('Its section has changed since.')}"
        self.has(window, lambda: first.done.get_text() == words and first.compare.get_visible())
        window._refused = 'Of before.'
        window._draw_failure()
        self.click(first.compare)
        self.assertFalse(window.failure.get_visible())
        dialog = self.asked(window, SectionDialog)
        self.assertEqual(dialog.diff.text(), [f"--- {_('Version {n}').format(n=1)}", f"+++ {_('Version {n}').format(n=2)}", '@@ -1,3 +1,3 @@', f' ## {STORE}', ' ', '-Keep it small.',
                                              '+Keep it **very** small.'])
        dialog.force_close()
        # Opened again, its result is from before.
        window.tasks.row(1).check.set_active(False)
        before = _('From before the task was reworded or opened again.')
        self.has(window, lambda: first.result_before.get_text() == before and not first.done.get_visible())
        # Once that version is no longer kept the sentence stands alone.
        changed = TEXT.replace('Keep it small.', 'Keep it **very** small.')
        for number in range(51):
            self.writes(plan, f'{changed}{number}')
        self.has(window, lambda: window.newest() == 53 and not third.compare.get_visible())
        self.assertEqual((third.done.get_text(), any(row['version'] == 1 for row in window.versions)), (words, False))


class NoDocumentTests(TasksCase):
    def test_the_list_has_the_whole_window_until_the_first_version_which_takes_what_is_written_into_the_column(self):
        plan = self.plan(text=None)
        self.tasks(plan, 'First')
        window = self.open(plan)
        tasks = window.tasks
        self.assertEqual((tasks.get_parent(), tasks.get_mapped(), window.nothing.get_visible(), window.toggle.get_visible()), (window.tasks_page, True, False, False))
        first = self.unfolds(window, 1)
        self.assertFalse(first.section_line.get_visible())
        self.click(tasks.add)
        self.types(tasks.new, 'Half a')
        self.agent_writes(plan, TEXT)
        self.shows(plan, 1)
        self.has(window, lambda: tasks.get_parent() is window.tasks_side and tasks.get_mapped() and holds_focus(tasks.new.view))
        self.assertEqual((tasks.new.text(), window.tasks_page.get_visible(), window.view.get_visible(), tasks.row(1).get_expanded()), ('Half a', False, True, True))
        self.has(window, lambda: first.section_line.get_visible() and len(first.choice.listed) == 4)
        self.saves(tasks.new, 'Half a task')
        self.has(window, lambda: len(self.listed(window)) == 2)

    def test_in_a_narrow_window_the_column_is_opened_for_what_is_being_written(self):
        plan = self.plan(text=None)
        window = self.open(plan)
        window.set_default_size(LEAST[0], 700)
        pump_until(lambda: window.split.get_collapsed() and 0 < window.get_width() <= LEAST[0], timeout=WAIT)
        self.click(window.tasks.add)
        self.types(window.tasks.new, 'Half a')
        self.agent_writes(plan, TEXT)
        self.shows(plan, 1)
        self.has(window, lambda: window.split.get_show_sidebar() and window.tasks.new.get_mapped() and holds_focus(window.tasks.new.view))
        self.assertEqual((window.tasks.new.text(), window.split.get_collapsed()), ('Half a', True))


class ApprovalTests(TasksCase):
    def test_see_names_the_tasks_changed_since_as_they_are_now(self):
        plan = self.plan()
        self.tasks(plan, 'First', 'Second', 'Third', 'Fourth')
        self.engine.approve_plan_version({'id': plan, 'version': 1})
        window = self.open(plan, 1)
        self.assertFalse(window.see.get_visible())
        self.tasks(plan, MARKUP)
        self.change(plan, 2, text='Second, reworded')
        self.change(plan, 3, out=True)
        self.change(plan, 4, section={'version': 1, 'name': 'the-store'})
        self.has(window, window.see.get_visible)
        self.click(window.see)
        dialog = self.asked(window, SinceDialog)
        self.assertEqual(dialog.groups, [(_('Added'), [f'5. {MARKUP}']), (_('Taken Out'), ['3. Third']), (_('Reworded'), ['2. Second, reworded']),
                                         (_('Given Another Section'), [f"4. Fourth\n{_('Its section is now: {section}').format(section=STORE)}"])])
        dialog.force_close()
        self.change(plan, 4, section=None)
        self.has(window, lambda: window.plan['tasks'][2]['section'] is None and window.question is None)
        self.click(window.see)
        dialog = self.asked(window, SinceDialog)
        self.assertEqual(dialog.groups[3], (_('Given Another Section'), [f"4. Fourth\n{_('Its section is now: {section}').format(section=_('None'))}"]))
        dialog.force_close()

    def test_a_heading_is_marked_for_every_agent_and_what_they_take_together_is_said(self):
        text = '# Release\n\nAll.\n\n## Rules\n\nA rule.\n\n### Small\n\nA small rule.\n\n## End\n\nThe end.\n\n> ## Quoted\n'
        plan = self.plan(text=text)
        window = self.open(plan, 1)
        # A heading in a quotation is no section, and has no menu.
        self.has(window, lambda: self.marks(window) == [*[(True, False)] * 4, (False, False)])
        self.assertFalse(window.every_agent.get_visible())
        for at in (1, 2):
            self.mark(window, at)
            self.has(window, lambda at=at: self.marks(window)[at] == (True, True))
        self.assertEqual([mark['section']['words'] for mark in self.reads(plan)['everyAgent']], ['Rules', 'Small'])
        row = window.contents.get_row_at_index(1)
        self.assertEqual((row.sign.get_text(), row.button.get_tooltip_text()), (_('For every agent'), _('More Actions')))
        tokens = next(each['tokens'] for each in window.sections[1] if each['name'] == 'rules')
        says = ngettext('For every agent: about {n} token', 'For every agent: about {n} tokens', tokens).format(n=tokens)
        self.assertEqual((window.every_agent.tokens.get_text(), window.every_agent.much.get_visible()), (says, False))
        for share, much in ((tokens * 4, False), (tokens * 4 - 1, True), (None, False)):
            window.every_agent.draw({**window.plan, 'noteShare': share}, window.sections[1])
            self.assertEqual(window.every_agent.much.get_visible(), much)
        # A newer version without the one; in the older one no menu is offered.
        self.writes(plan, text.replace('### Small', '### Other'))
        self.has(window, lambda: self.marks(window) == [(False, False)] * 5)
        window._show_newest()
        self.shows(plan, 2)
        self.has(window, lambda: self.marks(window) == [(True, False), (True, True), (True, False), (True, False), (False, False)])
        gone, = self.seen(window.every_agent.gone)
        self.assertEqual(gone.words.get_text(), _('For every agent, but not in the newest version: “{section}”').format(section='Small'))
        gone.button.grab_focus()
        self.click(gone.button)
        self.has(window, lambda: not window.every_agent.gone.get_visible())
        self.mark(window, 1)
        self.has(window, lambda: not window.every_agent.get_visible())
        self.assertEqual(self.reads(plan)['everyAgent'], [])

    def test_a_mark_that_is_gone_is_removed_by_the_keyboard_one_at_a_time(self):
        plan = self.plan(text='# Release\n\n## Rules\n\nA rule.\n\n## Tests\n\nA test.\n')
        self.engine.put_project_plan({'id': plan, 'addEveryAgent': {'version': 1, 'names': ['rules', 'tests']}})
        self.writes(plan, '# Release\n')
        window = self.open(plan, 2)
        self.has(window, lambda: len(self.seen(window.every_agent.gone)) == 2)
        first, second = self.seen(window.every_agent.gone)
        first.button.grab_focus()
        self.click(first.button)
        self.has(window, lambda: self.seen(window.every_agent.gone) == [second])
        self.assertIs(window.get_focus(), second)  # and not its Remove

    def test_marks_answered_for_a_version_not_read_here_yet_wait_for_the_read(self):
        plan = self.plan(text='# Release\n\n## Rules\n\nA rule.\n')
        window = self.open(plan, 1)
        self.has(window, lambda: self.marks(window) == [(True, False)] * 2)
        with self.unread(window), patch.object(window, '_read'):
            self.writes(plan, '# Release\n\n## Other\n\n## Rules\n\nA rule.\n')
            self.mark(window, 1)
            pump_until(lambda: self.reads(plan)['everyAgent'] and not window._busy, timeout=WAIT)
            self.assertEqual(window.plan['everyAgent'], [])
        window._read()
        self.has(window, lambda: [mark['name'] for mark in window.plan['everyAgent']] == ['rules'])

    def marks(self, window):
        """Of each heading under Contents, whether it has the menu, and whether it says that every agent is sent its section."""
        return [(row.button.get_visible(), row.sign.get_visible()) for row in self.seen(window.contents)]

    def mark(self, window, at):
        """For Every Agent pressed in the menu of a heading."""
        button = window.contents.get_row_at_index(at).button
        button.popup()
        pump_until(lambda: button.get_popover() is not None and button.get_popover().get_mapped(), timeout=WAIT)
        self.assertTrue(button.activate_action('heading.every-agent', None))
        button.popdown()


class NarrowTests(TasksCase):
    def test_narrow_and_right_to_left_nothing_of_the_column_is_wider_than_it(self):
        name = '<b>A & B</b> ' + 'of_many_words' * 20
        plan = self.plan(text=TEXT.replace(STORE, 'W' * 90))
        self.tasks(plan, name, 'Second')
        self.change(plan, 1, section={'version': 1, 'name': 'w' * 90})
        session, _run = self.worked()
        self.engine.update_session({'contextId': session, 'title': name[:200], 'planId': plan})
        self.by_agent(plan, 1, status='done', had='part', result=name)
        self.writes(plan, TEXT.replace(STORE, 'W' * 90) + 'More.')
        self.addCleanup(Gtk.Widget.set_default_direction, Gtk.TextDirection.LTR)
        for direction in (Gtk.TextDirection.LTR, Gtk.TextDirection.RTL):
            Gtk.Widget.set_default_direction(direction)
            with self.subTest(direction=direction):
                window = self.open(plan, 2)
                first = self.unfolds(window, 1)
                self.click(first.reword)
                window.workers.others.set_expanded(True)
                self.has(window, lambda window=window: window.workers.other_rows.get_mapped())
                column = window.split.get_sidebar()
                self.assertLessEqual(column.measure(Gtk.Orientation.HORIZONTAL, -1).minimum, window.split.get_max_sidebar_width())
                self.assertEqual(window.tasks.row(1).get_title(), f'1. {name}')
                window.close()


if __name__ == '__main__':
    unittest.main()
