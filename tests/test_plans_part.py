"""**Plans** and **Diagrams** on a project's page (step 25, WP-470), from the Projects section of a real main window over a real engine, whose plans open in windows of their own: where each plan's document
stands, how far it is and who works on it, closed and open, as tasks change their state; two agents at work of which one waits; the order and the keyboard's focus as a plan is changed; finished, opened again
and deleted; the sessions' own plans; an archived project; and a project's diagrams, shown and removed. Runs are made in the store where no agent is said to work. How a session's plan is made the project's
is `test_make_project_plan`'s. Needs a display."""
import unittest
import uuid
from gettext import gettext as _, ngettext

from gi.repository import Adw, Gtk

from src.engine import events as ev
from src.engine import records as rec
from src.project_task_store import AGENT
from src.run_store import RunChange
from src.tools.types import PLAN_GIVEN
from src.widgets.project_parts import holds_focus
from src.widgets.works_on import NewPlanDialog
from test_agent_view import made
from test_chat_view import answer, calls
from test_project_overview import OverviewCase, steps
from test_project_plan_window import FLOW, SHOWS, ProjectPlanWindowCase
from test_session_projects import MARKUP, WAIT
from test_ui import pump_until


class PagePlansCase(ProjectPlanWindowCase):
    def setUp(self):
        super().setUp()
        settings = Gtk.Settings.get_default()
        settings.set_property('gtk-enable-animations', False)
        self.addCleanup(settings.reset_property, 'gtk-enable-animations')
        self.db = self.storage.db

    # The page.

    def section(self, project=None):
        """The Projects section in view, at a project's page; the page."""
        self.named(self.main)
        self.main.section_stack.set_visible_child_name('projects')
        view = self.main.projects_view
        pump_until(view.get_mapped, timeout=WAIT)
        view.open_project(project or self.project)
        self.settles(lambda page: page.project_id == (project or self.project) and page.plans.get_visible())
        return view.page

    def settles(self, met=lambda _page: True):
        """Until the page has what the engine has, and what is said of it holds."""
        page = self.main.projects_view.page
        try:
            pump_until(lambda: page.still() and not self.context.directory._projects_reading and self.context.services.idle and met(page), timeout=WAIT)
        except AssertionError:
            self.fail(f'{self.lines(page)} {page.still()} {page.project_id}')
        return page

    def lines(self, page):
        """Each plan that is not finished, in the order it is seen in: its name and what is under it."""
        return [(row.get_title(), row.get_subtitle()) for row in self.seen(page.plans.plans)]

    def opens_to(self, page, plan_id):
        """What an open plan's row lists: each row's title, what is under it, and whether it has Show."""
        row = page.plans.plans.rows[plan_id]
        return None if row.opened is None or not row.get_expanded() else [
            (each.get_title(), each.get_subtitle(), hasattr(each, 'show_button') and each.show_button.get_visible()) for each in self.seen(row.opened.list)]

    @staticmethod
    def seen(listed):
        found, at = [], 0
        while (row := listed.get_row_at_index(at)) is not None:
            found.append(row)
            at += 1
        return found

    # What is there.

    def moved(self, *plans):
        self.engine._plans_changed(self.project, list(plans))

    def at_work(self, plan_id, title, task=None, purpose='task', state=rec.WORKING, version=None):
        """A session with a run that is at work on the plan, in the store alone, or that waits; (the session, the run)."""
        session, run = str(uuid.uuid4()), str(uuid.uuid4())
        self.db.runs.create_session(session, 'agent', title)
        self.addCleanup(self.db.runs.delete_session, session)  # no engine ends its run
        self.engine.update_session({'contextId': session, 'projectId': self.project, 'planId': plan_id, **({'planWork': {'for': purpose, 'task': task}} if task else {})})
        runs = self.db.runs
        runs.start_run(session, run, 'agent', {'kind': 'agent'}, {})
        runs.append_event(run, run, ev.run_started(session, run, ev.run_input(session, run, run, {})))
        if version is not None:
            runs.append_event(run, run, ev.custom(ev.PROJECT_NOTE, {'planId': plan_id, 'content': 'It.', PLAN_GIVEN: {'plan': plan_id, 'project': self.project, 'version': version}}))
        if state != rec.SUBMITTED:
            self.becomes(session, run, state)
        self.moved(plan_id)
        return session, run

    def ran(self, **fields):
        """A session that ran in the project, in the store alone."""
        session = OverviewCase.ran(self, **{'project': self.project, **fields})
        self.addCleanup(self.db.runs.delete_session, session)
        return session

    def run_of(self, session):
        with self.db._get_conn() as conn:
            return conn.execute('SELECT id FROM runs WHERE session_id=?', (session,)).fetchone()[0]

    def becomes(self, session, run, state):
        """The run in another state, as its own events say it."""
        runs = self.db.runs
        if state == rec.WORKING:
            runs.record_change(run, RunChange({}, state))
        elif state == rec.INPUT_REQUIRED:
            runs.append_event(run, run, ev.run_finished(session, run, ev.interrupted([ev.interrupt(str(uuid.uuid4()), 'question', 'Which?')])), change=RunChange({}, state))
        else:
            runs.append_event(run, run, ev.run_finished(session, run, ev.success()), change=RunChange({}, state))


def under(*parts):
    return ' · '.join(parts)


def done_of(done, count):
    return _('{done} of {count} done').format(done=done, count=count)


def draft(version):
    return _('v{n} Draft').format(n=version)


def approved(version):
    return _('v{n} Approved').format(n=version)


class RowTests(PagePlansCase):
    def test_a_row_says_where_its_document_stands_and_the_one_changed_last_is_first(self):
        newest, newer, none, without = self.plan(MARKUP), self.plan('Newer'), self.plan('None'), self.plan('Without', text=None)
        self.tasks(without, 'First', 'Second')
        self.change(without, 1, status='done')
        for plan in (newest, newer):
            self.engine.approve_plan_version({'id': plan, 'version': 1})
        self.writes(newer, '# Another\n')
        page = self.section()
        self.assertEqual(self.lines(page), [('Newer', under(draft(2), approved(1))), ('Without', done_of(1, 2)), ('None', draft(1)), (MARKUP, approved(1))])
        row = page.plans.plans.rows[newest]
        self.assertEqual((row.get_use_markup(), row.get_expanded(), row.opened, page.plans.about.get_visible()), (False, False, None, False))
        # The approval taken back in the plan's window, and another given.
        self.engine.take_back_plan_version({'id': newest, 'version': 1})
        self.engine.approve_plan_version({'id': newer, 'version': 2})
        self.settles(lambda page: dict(self.lines(page))[MARKUP] == draft(1) and dict(self.lines(page))['Newer'] == approved(2))
        # Cleared, it has no document.
        self.writes(none, '')
        self.settles(lambda page: self.lines(page)[0] == ('None', ''))
        self.click(page.plans.plans.rows[newest].button)
        self.shows(newest, 1)

    def test_an_open_row_says_who_does_what_by_which_version_and_who_waits_with_no_window_open(self):
        plan, other = self.plan('Release 1.0'), self.plan('Other')
        self.tasks(plan, 'Measure <b>it</b> & more', 'Write', *(f'Later {number}' for number in range(3, 9)))
        self.tasks(other, 'One')
        asking = self.tab()
        self.chat.side_effect = answer('Looked.')
        self.runs(asking, 'Look.')
        self.held(self.tab(), plan)  # which begins with version 1
        self.writes(plan, '# Another\n')
        tabs = asking.get_ancestor(Adw.TabView)
        tabs.set_selected_page(tabs.get_page(asking))
        pump_until(asking.get_mapped, timeout=WAIT)
        self.engine.update_session({'contextId': asking.strategy.chat_id, 'title': 'Pages', 'planId': plan, 'planWork': {'for': 'task', 'task': 2}})
        self.still(asking, lambda: asking.works_on.revision() == 1)
        self.chat.side_effect = calls(made('ask_user', questions=[{'question': 'Which one?', 'options': [{'label': each, 'description': each} for each in ('This', 'That')]}]))
        self.write(asking, 'Do it.')
        self.click(asking.run_button)
        page = self.section()
        say, using = '{n} agent working', _('Using v{n}')
        self.settles(lambda page: self.lines(page)[0] == ('Release 1.0', under(
            draft(2), done_of(0, 8), ngettext(say, '{n} agents working', 1).format(n=1), ngettext('{n} waiting for you', '{n} waiting for you', 1).format(n=1))))
        row = page.plans.plans.rows[plan]
        # The first plan with an agent at work is open to begin with, and no window of it is.
        self.assertEqual((row.get_expanded(), page.plans.plans.rows[other].get_expanded(), self.main.project_windows.plans), (True, False, {}))
        self.assertEqual(self.opens_to(page, plan), [
            ('1. Measure <b>it</b> & more', under(_('Working'), MARKUP, using.format(n=1)), True), ('2. Write', under(_('Waiting for you'), 'Pages', using.format(n=2)), True),
            ('3. Later 3', '', False), ('4. Later 4', '', False), ('5. Later 5', '', False), (_('and {n} more').format(n=3), '', False)])
        self.assertEqual((row.opened.bar.get_fraction(), row.opened.bar.get_visible(), row.opened.none.get_visible()), (0, True, False))
        rows = {each.get_title(): each for each in self.seen(row.opened.list)}
        self.assertFalse(any(each.get_use_markup() for each in rows.values()))
        # Show goes to the session, and the last line to the plan's window.
        self.click(rows['2. Write'].show_button)
        pump_until(asking.get_mapped, timeout=WAIT)
        self.section()
        rows[_('and {n} more').format(n=3)].activate()
        self.shows(plan, 2)

    def test_an_open_row_follows_its_tasks_and_a_closed_one_is_not_made(self):
        plan, other = self.plan('Release 1.0', text=None), self.plan('Small fixes', text=None)
        self.tasks(plan, 'First', 'Second', 'Third')
        page = self.section()
        row = page.plans.plans.rows[plan]
        row.set_expanded(True)
        states = {state: _(words) for state, words in (('queued', 'Queued'), ('working', 'Working'), ('waiting', 'Waiting for you'), ('interrupted', 'Interrupted'))}

        def says(*words, title='2. Second', show=True):
            self.settles(lambda page: (title, under(*words), show) == self.opens_to(page, plan)[0])
        session, run = self.at_work(plan, MARKUP, 2, state=rec.SUBMITTED)
        says(states['queued'], MARKUP)
        kept = row.opened.list.rows['task', 2]
        self.assertTrue(kept.show_button.grab_focus())
        self.db.project_tasks.change(plan, [{'number': 2, 'revision': 1, 'state': 1, 'status': 'in_progress'}], AGENT, session, run)
        for state, name in ((rec.WORKING, 'working'), (rec.INPUT_REQUIRED, 'waiting')):
            self.becomes(session, run, state)
            self.moved(plan)
            says(states[name], MARKUP)
        # Its run ended: the plan says no title of a session that is not at work, and it is asked for.
        self.db.runs.record_change(run, RunChange({}, rec.WORKING))
        self.becomes(session, run, rec.COMPLETED)
        self.moved(plan)
        says(states['interrupted'], _('Its run ended and did not mark it.'), MARKUP)
        self.assertIs(row.opened.list.rows['task', 2], kept)
        self.assertTrue(kept.show_button.has_focus())
        # The session deleted: the focus goes from Show to its own row.
        self.engine.delete_session({'contextId': session})
        says(states['interrupted'], show=False)
        self.assertTrue(kept.has_focus())
        # Marked done it goes, and the focus with it to the row after it; and with the last to the plan's.
        for number, rest in ((2, [1, 3]), (3, [1]), (1, [])):
            row.opened.list.rows['task', number].grab_focus()
            self.change(plan, number, status='done')
            self.settles(lambda page, rest=rest: [number for _what, number in row.opened.list.rows] == rest)
            self.assertTrue(holds_focus(row.opened.list.rows['task', rest[0]] if rest else row))
        self.assertEqual((row.opened.bar.get_fraction(), row.get_subtitle()), (1, done_of(3, 3)))
        # One that is closed is drawn alone, and one with no task says so once it is open.
        small = page.plans.plans.rows[other]
        self.assertIsNone(small.opened)
        small.set_expanded(True)
        self.assertEqual((small.opened.none.get_text(), small.opened.bar.get_visible(), self.opens_to(page, other)), (_('It has no tasks yet.'), False, []))

    def test_an_agent_at_work_with_none_of_the_tasks_shown_has_a_line_of_its_own(self):
        plan = self.plan()
        self.tasks(plan, *(f'Task {number}' for number in range(1, 8)))
        self.writes(plan, '# Another\n')
        self.at_work(plan, MARKUP, 7, 'review', version=1)
        self.at_work(plan, 'Whole', version=2)
        page = self.section()
        works, using = _('Working'), _('Using v{n}')
        self.assertEqual(sorted(self.opens_to(page, plan)[:2]), sorted([(MARKUP, under(works, _('reviews task {number}').format(number=7), using.format(n=1)), True),
                                                                        ('Whole', under(works, _('works on the plan'), using.format(n=2)), True)]))
        self.assertEqual([title for title, _under, _show in self.opens_to(page, plan)[2:]], [*(f'{number}. Task {number}' for number in range(1, 6)), _('and {n} more').format(n=2)])

    def test_what_is_open_is_kept_for_each_project_and_the_first_at_work_is_open_to_begin_with(self):
        first, second = self.plan('First', text=None), self.plan('Second', text=None)
        elsewhere = self.put('Auk')
        there = self.plan('There', elsewhere, text=None)
        for plan in (first, second, there):
            self.tasks(plan, 'One')

        def are_open(page):
            return {plan for plan, row in page.plans.plans.rows.items() if row.get_expanded()}
        self.at_work(second, 'A', 1)
        self.at_work(first, 'B', 1)  # which was changed after: it is first
        self.tasks(first, 'Two')
        page = self.section()
        self.assertEqual(([title for title, _under in self.lines(page)], are_open(page)), (['First', 'Second'], {first}))
        page.plans.plans.rows[first].set_expanded(False)
        page.plans.plans.rows[second].set_expanded(True)
        self.section(elsewhere)
        self.assertEqual((are_open(page), list(page.plans.plans.rows)), (set(), [there]))
        page.plans.plans.rows[there].set_expanded(True)
        self.section()
        self.assertEqual(are_open(page), {second})
        self.section(elsewhere)
        self.assertEqual(are_open(page), {there})

    def test_a_mark_moves_its_plan_up_and_the_focus_stays_with_its_row(self):
        plans = [self.plan(name, text=None) for name in ('First', 'Second', 'Third')]
        for plan in plans:
            self.tasks(plan, 'One')
        page = self.section()
        self.assertEqual([title for title, _under in self.lines(page)], ['Third', 'Second', 'First'])
        row = page.plans.plans.rows[plans[0]]
        self.assertTrue(row.button.grab_focus())
        session = self.ran()
        run = self.run_of(session)
        self.db.project_tasks.change(plans[0], [{'number': 1, 'revision': 1, 'state': 1, 'status': 'done', 'had': 'none'}], AGENT, session, run)
        self.moved(plans[0])
        self.settles(lambda page: self.lines(page)[0] == ('First', done_of(1, 1)))
        self.assertIs(page.plans.plans.rows[plans[0]], row)
        self.assertTrue(row.button.has_focus())
        # Another moves over it, and it stays with the focus.
        self.change(plans[1], 1, status='done')
        self.settles(lambda page: [title for title, _under in self.lines(page)] == ['Second', 'First', 'Third'])
        self.assertTrue(row.button.has_focus())

    def test_finished_opened_again_and_deleted_and_the_last_one_gone(self):
        first, second = self.plan('First'), self.plan(MARKUP)
        page = self.section()
        part = page.plans
        self.assertFalse(part.finished.get_visible())
        part.plans.rows[second].button.grab_focus()
        self.engine.put_project_plan({'id': second, 'finished': True})
        self.settles(lambda page: self.lines(page) == [('First', draft(1))])
        self.assertTrue(holds_focus(part.plans.rows[first]) and not part.plans.rows[first].button.has_focus())
        self.assertEqual((part.finished.get_label(), part.finished.get_expanded(), part.finished_rows.rows), (_('Finished ({n})').format(n=1), False, {}))
        part.finished.set_expanded(True)
        row = part.finished_rows.rows[second]
        self.assertEqual((row.get_title(), row.get_subtitle(), row.get_use_markup()), (MARKUP, draft(1), False))
        self.click(row.button)
        self.shows(second, 1)
        # Opened again, from under the line, which goes: the focus goes to what stays on the page.
        row.button.grab_focus()
        self.engine.put_project_plan({'id': second, 'finished': False})
        self.settles(lambda page: [title for title, _under in self.lines(page)] == [MARKUP, 'First'])
        self.assertEqual((part.finished.get_visible(), part.finished_rows.rows, holds_focus(page.edit_button)), (False, {}, True))
        part.plans.rows[second].grab_focus()
        for plan in (second, first):
            self.engine.delete_project_plan({'id': plan})
        self.settles(lambda page: page.plans.about.get_visible())
        self.assertEqual((self.lines(page), part.plans.get_visible(), holds_focus(page.edit_button)), ([], False, True))

    def test_with_no_plan_it_says_what_one_is_for_and_new_plan_makes_one(self):
        page = self.section()
        part, view = page.plans, self.main.projects_view
        self.assertEqual((part.about.get_visible(), part.new_button.get_visible(), part.plans.get_visible(), part.in_sessions.get_visible()), (True, True, False, False))
        self.assertLess(self.order(page).index(page.progress), self.order(page).index(part))
        self.assertEqual(self.order(page)[self.order(page).index(part):][1:3], [page.diagrams, page.sessions])
        self.click(part.new_button)
        pump_until(lambda: view.dialogs, timeout=WAIT)
        dialog, = view.dialogs
        self.assertIsInstance(dialog, NewPlanDialog)
        other = self.plan('<i>Second</i> & more', text=None)  # made in another window meanwhile
        dialog.name_row.set_text('<I>second</I> & more')
        self.click(dialog.create_button)
        pump_until(dialog.notice.get_visible, timeout=WAIT)
        self.assertEqual((dialog.name_row.get_text(), dialog.get_mapped(), self.main.project_windows.plans), ('<I>second</I> & more', True, {}))
        dialog.name_row.set_text('Third')
        self.assertFalse(dialog.notice.get_visible())
        self.click(dialog.create_button)
        self.settles(lambda page: [title for title, _under in self.lines(page)] == ['Third', '<i>Second</i> & more'])
        found = next(plan for plan in part.plans.rows if plan != other)
        self.assertEqual((self.shows(found).tasks.none.get_visible(), view.dialogs, part.about.get_visible()), (True, [], False))

    def test_an_archived_project_keeps_its_plans_and_takes_no_new_one(self):
        plan, empty = self.plan(), self.put('Auk')
        session = self.ran(plan=steps(0, 2), title=MARKUP)
        page = self.section()
        page.plans.in_sessions.set_expanded(True)
        row = page.plans.session_rows.rows[session]
        self.assertTrue(row.button.get_visible() and row.button.grab_focus())
        for project in (self.project, empty):
            self.engine.put_project({'id': project, 'archived': True})
        self.settles(lambda page: not page.plans.new_button.get_visible())
        self.assertEqual((list(page.plans.plans.rows), row.button.get_visible(), row.has_focus()), ([plan], False, True))
        self.main.projects_view.open_project(empty)
        self.settles(lambda page: page.project_id == empty and page.project['archivedAt'] is not None and 'defaults' in page.project)
        self.assertFalse(page.plans.get_visible())

    def order(self, page):
        found, child = [], page.get_first_child()
        while child is not None:
            found.append(child)
            child = child.get_next_sibling()
        return found

    def test_in_a_narrow_window_and_right_to_left_nothing_is_wider_than_it(self):
        plan = self.plan('<b>Release</b> & ' + 'a long name ' * 6 + '.')
        self.tasks(plan, 'A long task ' * 20, 'w' * 200)
        self.engine.approve_plan_version({'id': plan, 'version': 1})
        self.writes(plan, '# Another\n')
        self.at_work(plan, MARKUP * 6, 1, state=rec.INPUT_REQUIRED, version=1)
        self.at_work(plan, 'Another with a long title ' * 4, version=2)
        self.engine.put_project_plan({'id': self.plan('D' + 'w' * 90), 'finished': True})
        session = self.ran(plan=steps(1, 2), title='A long title ' * 8)
        self.draws('flow-' + 'w' * 50, FLOW, '<i>Title</i> ' * 12)
        self.addCleanup(Gtk.Widget.set_default_direction, Gtk.TextDirection.LTR)
        page = self.section()
        for line in (page.plans.finished, page.plans.in_sessions):
            line.set_expanded(True)
        for direction in (Gtk.TextDirection.LTR, Gtk.TextDirection.RTL):
            with self.subTest(direction=direction):
                Gtk.Widget.set_default_direction(direction)
                self.settles(lambda page: page.plans.session_rows.rows[session].get_mapped() and len(self.opens_to(page, plan)) == 3)
                self.assertLessEqual(page.measure(Gtk.Orientation.HORIZONTAL, -1)[0], 360)


class DiagramTests(PagePlansCase):
    def rows(self, page):
        return [(row.get_title(), row.get_subtitle()) for row in self.seen(page.diagrams.list)]

    def removes(self, page, row):
        """Remove… chosen in a diagram's menu; its question."""
        row.activate_action('diagram.remove', None)
        pump_until(lambda: self.main.projects_view.dialogs, timeout=WAIT)
        dialog, = self.main.projects_view.dialogs
        return dialog

    def test_drawn_shown_and_removed_with_an_approved_plan_that_shows_it(self):
        self.worked()  # the session that draws, in a tab of its own
        page = self.section()
        self.assertFalse(page.diagrams.get_visible())
        self.draws('flow', FLOW, MARKUP)
        name = 'flow'
        none = _('{name} · version {version}, shown in no plan')
        self.settles(lambda page: self.rows(page) == [(MARKUP, none.format(name=name, version=1))])
        in_plans = ('{name} · version {version}, shown in {n} plan', '{name} · version {version}, shown in {n} plans')
        approved_one, other = self.plan(MARKUP, text=SHOWS), self.plan('Other', text=SHOWS)
        self.engine.approve_plan_version({'id': approved_one, 'version': 1, 'diagrams': {'flow': 1}})
        self.draws('flow', FLOW + '\n  B --> C', MARKUP)
        self.draws('apart', FLOW, '')
        self.settles(lambda page: self.rows(page) == [('apart', none.format(name='apart', version=1)), (MARKUP, ngettext(*in_plans, 2).format(name=name, version=2, n=2))])
        row = self.seen(page.diagrams.list)[1]
        self.assertFalse(row.get_use_markup())
        self.click(row.button)
        windows = self.main.project_windows
        pump_until(lambda: windows.diagrams and windows.diagrams[0].get_mapped(), timeout=WAIT)
        # The question names both plans, and marks the one that was approved with it.
        dialog = self.removes(page, row)
        self.assertEqual((dialog.get_heading(), dialog.get_body_use_markup(), dialog.get_body().split('\n')), (_('Remove Diagram?'), False, [
            _('“{title}” is removed from this project.').format(title=MARKUP), '', _('These plans show it, and then say in its place that it is not there:'),
            _('{number}. {plan} (approved with it)').format(number=1, plan=MARKUP), '2. Other', '', _('The version you approved of a plan goes on showing it as it was.')]))
        self.answers(dialog, 'cancel')
        self.settles()
        self.assertEqual(len(self.rows(page)), 2)
        self.assertTrue(row.menu.grab_focus())
        self.answers(self.removes(page, row), 'remove')
        self.settles(lambda page: self.rows(page) == [('apart', none.format(name='apart', version=1))])
        self.assertTrue(holds_focus(self.seen(page.diagrams.list)[0]))
        found = self.engine.get_project_diagram({'projectId': self.project, 'name': 'flow'})
        self.assertIsNone(found['diagram'])
        self.assertEqual(self.reads(approved_one)['approved']['diagrams'], {'flow': 1})
        self.assertTrue(self.engine.get_project_diagram({'projectId': self.project, 'name': 'flow', 'version': 1})['diagram']['source'])
        # The last one, which no plan shows: the part goes, and the focus to what stays.
        last = self.seen(page.diagrams.list)[0]
        last.button.grab_focus()
        dialog = self.removes(page, last)
        self.assertEqual(dialog.get_body().split('\n'), [_('“{title}” is removed from this project.').format(title='apart'), '', _('No plan shows it.')])
        self.answers(dialog, 'remove')
        self.settles(lambda page: not page.diagrams.get_visible())
        self.assertTrue(holds_focus(page.edit_button))
        self.assertEqual(self.reads(other)['newest']['version'], 1)


if __name__ == '__main__':
    unittest.main()
