"""The second half of a project's page (step 23, WP-441, `widgets.project_parts`), from a real window over a real engine, in folders the
test made: the sessions' plans with a step left, each opened at its plan; the repository, a real one once and else answers the test holds back,
read as the page comes into view and by Refresh and at nothing else, its rows where they were; what the project cost; each part away
with nothing in it, at 360 pixels too; and the keyboard's focus handed on before its row goes. Needs a display."""
import os
import subprocess
import threading
import time
import unittest
from unittest.mock import patch

from gi.repository import Adw, Gtk

import test_projects_view
from src.widgets.project_parts import Part
from test_os_git import GIT, NO_GIT
from test_project_overview import OverviewCase, steps
from test_projects_view import MARKUP, WAIT
from test_ui import pump_until

READING, NOT_READ = 'Reading the repository…', 'The repository was not read'


class PartsCase(test_projects_view.ProjectsViewCase):
    def setUp(self):
        super().setUp()
        self.db = self.storage.db
        self.asked: list = []  # each look asked for: its params, what it waits for, what it answers

    def ran(self, session=None, **fields):
        return OverviewCase.ran(self, session, **fields)

    def told(self, session):
        """The page told of the session, as a run of it that ends tells it."""
        self.runtime.engine._sessions_changed([session])

    def slow_look(self):
        """The call that looks at a repository, held back until the test answers (`answered`)."""
        def look(params):
            held = {'params': params, 'go': threading.Event(), 'found': {}}
            self.asked.append(held)
            held['go'].wait(WAIT * 2)
            return held['found']
        swap = patch.object(self.context.engine, 'project_repository', side_effect=look)
        swap.start()
        self.addCleanup(swap.stop)
        self.addCleanup(lambda: [held['go'].set() for held in self.asked])

    def answered(self, page, number, **found):
        self.asked[number]['found'] = found
        self.asked[number]['go'].set()
        pump_until(lambda: not page.repository.reading, timeout=WAIT)

    def repository(self, name='work', granted=True):
        path = self.folder(name, granted=granted)
        os.makedirs(os.path.join(path, '.git'))
        return path

    def said(self, page):
        return page.repository.row.get_title(), page.repository.row.get_subtitle()

    def settle(self, view):
        """Until what the page asked for is on it, but for a look at a repository."""
        pump_until(lambda: view.page.still() and not view.directory._projects_reading, timeout=WAIT)


class PlanTests(PartsCase):
    def test_a_plan_with_a_step_left_is_listed_and_opens_its_session_at_the_plan(self):
        project = self.put(name='Heron')
        window, view = self.section()
        part = view.page.plans
        self.assertFalse(part.in_sessions.get_visible() or view.page.spending.get_visible() or view.page.repository.get_visible())
        session = self.ran(project=project, plan=steps(2, 5), title=MARKUP)
        self.ran(project=project, plan=steps(1, 1))
        self.told(session)
        pump_until(part.in_sessions.get_mapped, timeout=WAIT)
        self.assertEqual((part.in_sessions.get_label(), part.session_rows.rows), ('In Sessions (1)', {}))
        part.in_sessions.set_expanded(True)
        row = part.session_rows.rows[session]
        self.assertEqual(list(part.session_rows.rows), [session])
        self.assertEqual((row.get_title(), row.get_subtitle(), row.get_use_markup()), (MARKUP, '2 of 5 steps done', False))
        order, child = [], view.page.get_first_child()
        while child is not None:
            order.append(child)
            child = child.get_next_sibling()
        self.assertLess(order.index(part), order.index(view.page.sessions))
        self.assertLess(order.index(view.page.sessions), order.index(view.page.knowledge))
        self.assertIs(order[-1], view.page.spending)
        row.activate()

        def opened():
            return [tab for tab in window.tabs() if getattr(tab.strategy, 'chat_id', None) == session]
        pump_until(opened, timeout=WAIT)
        tab, = opened()
        self.tabs.append(tab)
        pump_until(tab.get_mapped, timeout=WAIT)
        self.assertEqual((window.section_stack.get_visible_child_name(), tab.side.chosen, tab.side.open), ('agents', 'plan', True))
        tab.side.show_panel('changes')  # opened again, the tab there is: at the plan again
        window.section_stack.set_visible_child_name('projects')
        self.settle(view)
        part.session_rows.rows[session].activate()
        pump_until(lambda: tab.side.chosen == 'plan', timeout=WAIT)

    def test_the_focus_is_handed_on_before_its_row_goes(self):
        project = self.put(name='Heron')
        now = time.time()
        first, second = (self.ran(project=project, plan=steps(0, 3), at=now - back) for back in (10, 20))
        window, view = self.section()
        part = view.page.sessions
        self.assertEqual(list(part.rows), [first, second])
        with patch.object(view, 'moved'):  # what is drawn is the test's
            def show(*rows):
                made = [(key, (key, 'T', done, 3)) for key, done in rows]
                before = window.get_focus()
                part.show(made, lambda data: Adw.ActionRow(title=data[1], activatable=True))
                return before
            old = part.rows[first]
            self.assertTrue(old.grab_focus())
            show((first, 1), (second, 0))  # the row drawn again
            self.assertIsNone(old.get_root())
            self.assertIs(window.get_focus(), part.rows[first])
            show((second, 0), (first, 1))  # the row moved: the same, with the focus
            self.assertIs(window.get_focus(), part.rows[first])
            self.assertEqual([part.list.get_row_at_index(n) for n in range(2)], [part.rows[second], part.rows[first]])
            show((second, 0))  # gone: the row that has its place
            self.assertIs(window.get_focus(), part.rows[second])
            show()  # none left: what stays on the page
            self.assertIs(window.get_focus(), view.page.edit_button)
            self.assertFalse(part.get_visible())

    def test_rows_are_in_their_order_whichever_had_the_focus(self):
        """Each order of three rows after each other, with the focus in each, a row drawn anew and one new among them."""
        window = self.window()[0]
        part = Part('T')
        holder = Adw.Window(content=part, transient_for=window)
        self.addCleanup(holder.destroy)
        holder.present()
        orders = ['abc', 'cab', 'bca', 'acd', 'dB', 'Ba', 'cAb', 'x', 'yx', 'abc']
        for focused in range(3):
            part.show([], None)
            for order in orders:
                rows = [(key.lower(), key) for key in order]
                part.show(rows, lambda data: Adw.ActionRow(title=data))
                pump_until(part.get_mapped, timeout=WAIT)
                self.assertEqual([part.list.get_row_at_index(n).get_title() for n in range(len(order))], list(order))
                self.assertIsNone(part.list.get_row_at_index(len(order)))
                self.assertEqual(list(part.rows), [key for key, _data in rows])
                row = part.list.get_row_at_index(min(focused, len(order) - 1))
                self.assertTrue(row.grab_focus())
                self.assertIs(holder.get_focus(), row)
        holder.set_focus(None)


class RepositoryTests(PartsCase):
    @unittest.skipUnless(GIT, NO_GIT)
    def test_a_real_repository_with_files_of_any_name(self):
        path = self.folder('work', granted=True)

        def git(*argv):
            subprocess.run([GIT, '-C', path, *argv], check=True, capture_output=True, timeout=WAIT, env={
                'PATH': os.environ['PATH'], 'HOME': self.home, 'GIT_CONFIG_GLOBAL': '/dev/null', 'GIT_CONFIG_NOSYSTEM': '1'})
        git('init', '-q', '-b', 'main')
        self.runtime.engine.update_folder({'id': str(self.storage.db.folders.folders()[0]['id']), 'repositories': 'rescan'})
        self.put(name='Heron', folder=path)
        _window, view = self.section()
        page = view.page
        pump_until(lambda: not page.repository.reading, timeout=WAIT)
        self.assertEqual(self.said(page), ('On branch main', 'Nothing to commit'))
        self.assertFalse(page.repository.row.get_enable_expansion())
        for name in ('a b.txt', '<b>&amp; c'):
            with open(os.path.join(path, name), 'w', encoding='utf-8') as stream:
                stream.write('x')
        self.click(page.repository.refresh_button)
        pump_until(lambda: self.said(page) == ('On branch main', '2 files not committed'), timeout=WAIT)
        self.assertEqual(sorted(page.repository.names.get_text().splitlines()), ['<b>&amp; c', 'a b.txt'])
        self.assertFalse(page.repository.names.get_use_markup() or page.repository.others.get_visible())
        self.assertFalse(page.repository.row.get_expanded())

    def settled(self, widget):
        """Its height once it has one and has kept it for a moment: a part just mapped is laid out a frame or more later,
        and on CI's screen later than here."""
        seen = []

        def kept():
            now, height = time.monotonic(), widget.get_height()
            if not seen or seen[-1][1] != height:
                seen.append((now, height))
            return height > 0 and now - seen[-1][0] > 0.3
        pump_until(kept, timeout=WAIT)
        return seen[-1][1]

    def test_a_slow_look_says_so_moves_no_row_and_is_one(self):
        self.slow_look()
        path = self.repository()
        project = self.put(name='Heron', folder=path)
        _window, view = self.section()
        page, part = view.page, view.page.repository
        pump_until(lambda: self.asked and part.get_mapped(), timeout=WAIT)
        self.assertEqual(self.said(page), (READING, path))
        # The path has one line, however long: on a screen where it took two, the row was lower once it was read.
        self.assertEqual(part.row.get_subtitle_lines(), 1)
        height = self.settled(part)
        self.click(part.refresh_button)
        # Used meanwhile: a session is told of, the page reads and draws it.
        self.told(self.ran(project=project, cost=1.0))
        pump_until(page.sessions.get_mapped, timeout=WAIT)
        self.assertEqual((len(self.asked), self.said(page)), (1, (READING, path)))
        names = [f'f{number}' for number in range(50)]
        self.answered(page, 0, branch='main', head='main', files=62, names=names)
        self.assertEqual((self.said(page), part.others.get_text()), (('On branch main', '62 files not committed'), 'and 12 more'))
        self.assertEqual(self.settled(part), height)
        part.row.set_expanded(True)
        self.click(part.refresh_button)
        pump_until(lambda: len(self.asked) == 2, timeout=WAIT)
        self.assertEqual(self.said(page), (READING, '62 files not committed'))  # and the names stay
        self.assertEqual(part.names.get_text().splitlines(), names)
        self.answered(page, 1, branch=None, head='HEAD (no branch)', files=1, names=['one'])
        self.assertEqual((self.said(page), part.others.get_visible()), (('HEAD (no branch)', '1 file not committed'), False))
        self.assertTrue(part.row.get_expanded())
        self.click(part.refresh_button)
        pump_until(lambda: len(self.asked) == 3, timeout=WAIT)
        self.answered(page, 2, refused='The key <b> is not taken.')
        self.assertEqual((self.said(page), part.row.get_enable_expansion()), ((NOT_READ, 'The key <b> is not taken.'), False))
        self.assertFalse(part.row.get_use_markup())

    def test_it_is_read_as_the_page_opens_and_not_at_a_notice_and_given_up_as_the_page_goes(self):
        self.slow_look()
        path = self.repository()
        project, other = self.put(name='Heron', folder=path), self.put(name='Auk')
        window, view = self.section()
        view.open_project(project)
        pump_until(lambda: self.asked, timeout=WAIT)
        self.answered(view.page, len(self.asked) - 1, branch='main', head='main', files=0, names=[])
        count = len(self.asked)
        # A run that ends, and the project itself told of: the rest is read again.
        self.told(self.ran(project=project, plan=steps(0, 1), cost=1.0))
        pump_until(view.page.plans.in_sessions.get_mapped, timeout=WAIT)
        self.put(id=project, description='Grey')
        pump_until(lambda: view.page.description.get_text() == 'Grey', timeout=WAIT)
        self.settle(view)
        self.assertEqual(len(self.asked), count)
        # Come back to: read again; left as it is read: given up by its name.
        cancelled = []
        with patch.object(self.context.engine, 'cancel_search', side_effect=lambda params: cancelled.append(params['searchId'])):
            window.section_stack.set_visible_child_name('chats')
            pump_until(lambda: not view.get_mapped(), timeout=WAIT)
            window.section_stack.set_visible_child_name('projects')
            pump_until(lambda: len(self.asked) == count + 1, timeout=WAIT)
            view.open_project(other)
            pump_until(lambda: cancelled, timeout=WAIT)
        self.assertEqual(cancelled, [self.asked[-1]['params']['searchId']])
        self.assertFalse(view.page.repository.reading)
        self.asked[-1]['go'].set()
        self.settle(view)
        self.assertFalse(view.page.repository.get_visible())  # what came late is another project's

    def test_a_folder_not_granted_is_refused_in_the_tool_s_words_and_read_again_once_granted(self):
        path = self.repository(granted=False)
        self.slow_look()
        self.put(name='Heron', folder=path)
        _window, view = self.section()
        page = view.page
        pump_until(lambda: self.asked, timeout=WAIT)
        self.answered(page, 0, refused='It is not a granted folder.')
        self.assertEqual(self.said(page), (NOT_READ, 'It is not a granted folder.'))
        self.click(page.lines[path].button)
        pump_until(lambda: page.granting.question is not None, timeout=WAIT)
        self.answer(page.granting.question, 'grant')
        pump_until(lambda: len(self.asked) == 2, timeout=WAIT)

        def gone():
            # None there any more, however often it is asked: the page, told of the grant, may read its project again after
            # the answer and ask once more, which on CI left the part reading for good.
            for held in self.asked[1:]:
                held['go'].set()
            return not page.repository.reading and not page.repository.get_visible()
        pump_until(gone, timeout=WAIT)

    def test_a_folder_with_no_repository_and_no_folder_ask_for_nothing(self):
        self.slow_look()
        plain = self.folder('plain', granted=True)
        project = self.put(name='Heron', folder=plain)
        _window, view = self.section()
        self.assertFalse(view.page.repository.get_visible())
        self.put(id=project, folder=None)
        self.settle(view)
        self.assertEqual(self.asked, [])


class SpendingTests(PartsCase):
    def test_what_the_project_cost_is_last_and_follows_a_run_that_ends(self):
        project = self.put(name='Heron')
        now = time.time()
        self.ran(project=project, cost=1.0, at=now - 31 * 86400)
        _window, view = self.section()
        part = view.page.spending
        self.assertEqual([(row.get_title(), row.get_subtitle()) for row in part.rows.values()],
                         [('Last 30 days', '$0.00'), ('In all', '$1.00')])
        about = part.get_last_child()
        self.assertTrue(about.get_mapped())
        self.assertEqual(about.get_text(), 'Counted by the project each run began in, for the runs still kept: a session deleted or removed '
                                           'from the activity takes its cost with it.')
        self.told(self.ran(project=project))
        pump_until(lambda: part.rows['all'].get_subtitle() == '$1.00, and 1 run whose cost is not known', timeout=WAIT)
        self.assertEqual(part.rows['days30'].get_subtitle(), 'Not known: its 1 run gave no cost')

    def test_the_page_with_all_of_it_fits_360_pixels(self):
        self.slow_look()
        path = self.repository('w' * 60)
        project = self.put(name='Heron', folder=path)
        self.ran(project=project, plan=steps(1, 2), title='A long title ' * 8)
        window, view = self.section((360, 600))
        view.open_project(project)
        page = view.page
        pump_until(lambda: self.asked and page.spending.get_mapped(), timeout=WAIT)
        self.answered(page, len(self.asked) - 1, branch='b' * 80, head='b', files=60, names=['n' * 90] * 50)
        page.repository.row.set_expanded(True)
        least = page.measure(Gtk.Orientation.HORIZONTAL, -1)[0]
        self.assertLessEqual(least, 360)
        self.assertLessEqual(page.get_width(), 360)

