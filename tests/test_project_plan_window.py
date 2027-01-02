"""The window of a project's plan (step 25, WP-469), from a real main window over a real engine, with no session open but where one is said: its versions, who wrote each, two compared, one restored; what stands
approved and what is newest, an approval and its taking back, here and by another window, with the diagrams as they are drawn; its links, to a heading, to another plan and to one that is gone; its
menu: another name, finished and opened again, a deletion and one refused; when it closes, and that it stays as a tab does not; a name with markup, a long document, a narrow window and right to
left. Needs a display."""
import unittest
from contextlib import contextmanager
from gettext import gettext as _, ngettext
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch

from gi.repository import Adw, Gdk, GLib, Gtk

from src import named_diagrams, run_words
from src.engine import names
from src.project_plan_store import AGENT
from src.widgets import project_windows
from src.widgets import timeline as tl
from src.widgets.plan_window import LEAST, PlanWindow
from src.widgets.project_dialogs import RunsDialog
from src.widgets.project_plan_window import ProjectPlanWindow, since_words
from test_chat_view import answer
from test_plan_page import words
from test_plan_window import PlanWindowCase
from test_session_projects import MARKUP, WAIT
from test_ui import pump_until
from test_works_on import TEXT, WorksOnCase

FLOW = 'flowchart TD\n  A[Read] --> B[Sort]'
SHOWS = '# Plan\n\nIt goes so.\n\n```diagram\nflow\n```\n\nAnd then.\n'


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class ProjectPlanWindowCase(WorksOnCase):
    def setUp(self):
        super().setUp()
        self.main, self.first = self.opens()
        self.addCleanup(self.main.project_windows.close)
        asking = patch.object(project_windows, 'ask', lambda action, *given: self.main.project_windows.asked(action, GLib.Variant(project_windows.GIVEN[action], given)))
        asking.start()
        self.addCleanup(asking.stop)

    def tab(self, **fields):
        """An agent's tab of the project in the one main window, its Plan panel in view and read."""
        self.main.new_in_project('agent', self.project)
        tab = self.taken(self.main, 'agent')
        self.show_panel(tab, 'plan')
        self.still(tab)
        return tab

    def shows(self, plan_id, version=None, against=None, met=lambda _window: True):
        """The window of a plan, once it has drawn a version, None for what it has with no document."""
        windows = self.main.project_windows.plans

        def there():
            window = windows.get(plan_id)
            return window is not None and window.get_mapped() and window.plan is not None and window.still() and window.drawn == (version, against) and met(window)
        try:
            pump_until(there, timeout=WAIT)
        except AssertionError:
            window = windows.get(plan_id)
            self.fail(f'not shown: {window and (window.drawn, window.shown, window.still(), window.failure.get_text(), window.newest_words.get_text(), window.approved_words.get_text())}')
        return windows[plan_id]

    def open(self, plan_id, version=None, **more):
        self.main.show_plan(plan_id, **more)
        return self.shows(plan_id, version)

    def reads(self, plan_id):
        return self.engine.get_project_plan({'id': plan_id})

    def writes(self, plan_id, text):
        """A version of the person's, from another window."""
        newest = self.reads(plan_id)['newest']
        return self.engine.write_plan_version({'id': plan_id, 'text': text, 'from': newest and newest['version']})['version']['version']

    def agent_writes(self, plan_id, text, session=None, seen=False):
        db = self.storage.db
        db.project_plans.write(plan_id, lambda _newest: text, AGENT, session, None, seen)
        self.engine._plans_changed(self.project, [plan_id])

    def draws(self, name, source, title='The flow'):
        """A diagram of the project drawn by the session's run (`worked`)."""
        session, run = self.worked()
        self.storage.db.project_diagrams.write(self.project, name, lambda _newest: (title, source), session, run)
        self.engine._diagrams_changed(self.project, [name])

    def worked(self):
        """A session of an agent of the project that has ended a run, and the run; its tab stays."""
        if not hasattr(self, 'agent'):
            self.agent = self.tab()
            self.runs(self.agent, 'Look.')
        session = self.agent.strategy.chat_id
        return session, self.engine.list_tasks({'contextId': session})['tasks'][0]['id']

    def choose(self, choice, number):
        pump_until(lambda: number in [each for each, _words in choice.listed], timeout=WAIT)
        choice.set_selected([each for each, _words in choice.listed].index(number))

    def labels(self, window):
        return [words(row) for box in (window.linked_lists['linksTo'][1], window.linked_lists['linkedFrom'][1]) for row in rows(box)]

    def act(self, window, name):
        pump_until(window.acts[name].get_enabled, timeout=WAIT)
        window.acts[name].activate(None)

    def asked(self, window, kind=Adw.AlertDialog):
        pump_until(lambda: isinstance(window.question, kind) and window.question.get_mapped(), timeout=WAIT)
        return window.question

    @staticmethod
    def answers(dialog, response):
        dialog.set_close_response(response)
        dialog.force_close()

    def held(self, tab, plan_id):
        """A run of the tab at work that holds the plan's first task; its session's title, which has markup."""
        self.chat.side_effect = answer('Looked.')
        self.runs(tab, 'Look.')
        session = tab.strategy.chat_id
        self.engine.update_session({'contextId': session, 'title': MARKUP, 'planId': plan_id, 'planWork': {'for': 'task', 'task': 1}})
        chat = self.hold()
        self.release = chat.release
        self.chat.side_effect = chat
        self.still(tab, lambda: tab.works_on.revision() == self.reads(plan_id)['tasks'][0]['revision'])
        self.write(tab, 'Do it.')
        self.click(tab.run_button)
        pump_until(lambda: chat.entered.is_set() and self.reads(plan_id)['tasks'][0]['holder'] is not None, timeout=WAIT)
        return MARKUP

    @contextmanager
    def toasts(self, window):
        said = []
        with patch.object(window.toast_overlay, 'add_toast', side_effect=lambda toast: said.append(toast.get_title())):
            yield said


def rows(box):
    found, row = [], box.get_first_child()
    while row is not None:
        found.append(row)
        row = row.get_next_sibling()
    return found


class VersionTests(ProjectPlanWindowCase):
    def test_it_opens_with_no_session_once_for_each_plan_and_stays_as_the_tab_it_was_opened_from_closes(self):
        one, two = self.plan(), self.plan('Two')
        tab = self.tab()
        self.assertFalse(tab.works_on.open.get_visible())
        self.pick(tab, one)
        pump_until(tab.works_on.open.get_mapped, timeout=WAIT)
        self.click(tab.works_on.open)
        window = self.shows(one, 1)
        self.assertEqual((window.get_title(), window.get_transient_for(), window.headings[0].words), ('One', None, 'Release'))
        self.assertTrue(window.comment.get_visible() and window.listed.get_visible())
        self.click(tab.works_on.open)
        self.assertIs(self.open(one, 1), window)
        other = self.open(two, 1)
        self.assertEqual([each for each in Gtk.Window.list_toplevels() if isinstance(each, PlanWindow) and not each.closed and each is not window], [other])
        self.main.close_tab(tab)
        pump_until(lambda: tab.get_root() is None, timeout=WAIT)
        self.assertEqual((window.closed, other.closed), (False, False))
        self.writes(one, TEXT + 'More.\n')
        pump_until(window.banner.get_revealed, timeout=WAIT)
        other.close()
        self.assertEqual(self.main.project_windows.plans, {one: window})

    def test_each_version_says_who_wrote_it_and_one_no_card_showed(self):
        session, _run = self.worked()
        self.engine.update_session({'contextId': session, 'title': MARKUP})
        plan = self.plan(text=None)
        self.agent_writes(plan, 'One.', session)
        self.agent_writes(plan, 'Two.', session, seen=True)
        self.writes(plan, 'Three.')
        self.agent_writes(plan, 'Four.')
        window = self.open(plan, 4)
        says = _('Version {n} ({words})')
        self.assertEqual(window.choice.listed, [
            (4, says.format(n=4, words=', '.join([_('newest'), _('by an agent')]))), (3, says.format(n=3, words=_('by you'))),
            (2, says.format(n=2, words=_('by an agent'))), (1, says.format(n=1, words=_('by an agent')))])
        unseen = _('This version was not shown to you before it was kept.')
        for version, who, shown, unshown in ((4, _('Written by an agent, in a session that was deleted.'), False, unseen), (3, _('Written by you.'), False, ''),
                                             (2, _('Written by an agent in “{session}”.').format(session=MARKUP), True, ''),
                                             (1, _('Written by an agent in “{session}”.').format(session=MARKUP), True, unseen)):
            with self.subTest(version=version):
                self.choose(window.choice, version)
                self.shows(plan, version, met=lambda window, who=who: window.author.get_first_child().get_text() == who)
                line = window.author.get_first_child()
                self.assertEqual((line.show_button.get_visible(), window.unseen.get_text(), window.unseen.get_visible()), (shown, unshown, bool(unshown)))
                self.assertFalse(line.label.get_use_markup())
        # Show opens the session; one deleted since is said as it is looked at again.
        self.main.close_tab(self.agent)
        self.click(window.author.get_first_child().show_button)
        pump_until(lambda: any(getattr(tab.strategy, 'chat_id', None) == session for tab in self.main.tabs()), timeout=WAIT)
        self.main.close_tab(next(tab for tab in self.main.tabs() if getattr(tab.strategy, 'chat_id', None) == session))
        pump_until(lambda: self.engine.idle, timeout=WAIT)
        self.engine.delete_session({'contextId': session})
        self.writes(plan, 'Five.')  # the plan is read again, with no session at the versions
        pump_until(window.banner.get_revealed, timeout=WAIT)
        pump_until(lambda: window.author.get_first_child().get_text() == _('Written by an agent, in a session that was deleted.'), timeout=WAIT)
        self.assertFalse(window.author.get_first_child().show_button.get_visible())

    def test_a_version_written_while_it_is_open_is_offered_and_two_are_compared_and_one_restored(self):
        plan = self.plan(text='# Plan\n\nThe first.\n')
        window = self.open(plan, 1)
        self.agent_writes(plan, '# Plan\n\nThe second.\n')
        pump_until(window.banner.get_revealed, timeout=WAIT)
        self.assertEqual((window.drawn, window.banner.get_title()), ((1, None), _('Version {n} has been written.').format(n=2)))
        pump_until(lambda: window.stands.get_text() == _('Version {shown} shown · newest: {newest} · none approved').format(shown=1, newest=2), timeout=WAIT)
        window.banner.emit('button-clicked')
        self.shows(plan, 2)
        self.choose(window.compared, 1)
        self.shows(plan, 2, 1)
        self.assertEqual([change.mark for change in window.changes], [_('Changed')])
        self.choose(window.compared, None)
        self.choose(window.choice, 1)
        self.shows(plan, 1)
        self.assertEqual((window.restore.get_sensitive(), window.restore.get_tooltip_text()), (True, None))
        # Restored it is the newest, the person's own; in a finished plan too.
        self.engine.put_project_plan({'id': plan, 'finished': True})
        pump_until(window.finished.get_visible, timeout=WAIT)
        stood = window.stands.get_text()
        with patch.object(window, '_was_read', lambda *_args: setattr(window, '_under_way', False)):
            self.click(window.restore)
            self.shows(plan, 3)
            self.assertEqual(window.stands.get_text(), stood)  # never a newest one older than the one shown
        window._read()
        self.shows(plan, 3, met=lambda window: window.newest() == 3)
        self.assertEqual(window.stands.get_text(), _('Version {shown} shown · newest: {newest} · none approved').format(shown=3, newest=3))
        self.assertEqual(self.reads(plan)['versions'][0]['author'], 'person')
        self.assertIn('The first.', words(window.view))
        self.assertEqual(window.author.get_first_child().get_text(), _('Written by you.'))

    def test_it_is_copied_as_it_was_written_and_saved_with_its_diagrams_in_it(self):
        self.draws('flow', FLOW)
        window = self.open(self.plan(text=SHOWS), 1)
        self.assertEqual(window.text(), SHOWS)
        with patch('src.widgets.plan_window.choose_save') as save:
            window.save_as()
        parent, submit, _title, name, data, _done = save.call_args.args
        self.assertEqual((parent, submit, name, data.decode()), (window, self.main.project_windows.submit, 'Plan.md', SHOWS.replace('```diagram\nflow\n```', f'```mermaid\n{FLOW}\n```')))

    def test_a_diagram_drawn_again_while_its_names_are_first_read_is_shown_as_it_is_now(self):
        self.draws('flow', FLOW)
        plan = self.plan()
        window = self.open(plan, 1)
        with patch.object(self.engine, '_plans_changed'):  # no other notice has its names read again
            self.agent_writes(plan, SHOWS)
        was_read, go, heard, reads = Event(), Event(), [], named_diagrams.read_project
        self.addCleanup(go.set)

        def late(*given):
            found = reads(*given)
            if not was_read.is_set():
                was_read.set()
                go.wait(WAIT)
            return found
        with patch.object(named_diagrams, 'read_project', late):
            self.main.show_plan(plan, 2)
            pump_until(was_read.is_set, timeout=WAIT)
            self.addCleanup(window.directory.connect('project-diagrams', heard.append))
            self.draws('flow', FLOW + '\n  B --> C[Keep]')
            pump_until(lambda: bool(heard), timeout=WAIT)
            go.set()
            self.shows(plan, 2, met=lambda window: blocks(window.view)[0].shown.version == 2)

    def test_a_plan_with_no_document_shows_its_tasks_and_the_first_one_written_and_a_cleared_one(self):
        plan = self.plan(text=None)
        window = self.open(plan)
        self.assertEqual((window.nothing.get_visible(), window.tasks.none.get_text(), window.tasks.get_parent()), (False, _('It has no tasks yet.'), window.tasks_page))
        self.assertFalse(any(each.get_visible() for each in (window.tools, window.bar, window.stands, window.author, window.toggle)))
        self.tasks(plan, 'First', 'Second')
        self.shows(plan, met=lambda window: window.tasks.listed() == [1, 2] and not window.tasks.none.get_visible())
        self.agent_writes(plan, '# Plan\n')
        self.shows(plan, 1)
        self.assertTrue(window.tools.get_visible() and window.bar.get_visible() and not window.nothing.get_visible())
        self.assertFalse(window.banner.get_revealed())
        self.writes(plan, '')
        pump_until(window.banner.get_revealed, timeout=WAIT)
        window.banner.emit('button-clicked')
        self.shows(plan, 2)
        self.assertEqual((window.nothing.get_text(), window.approve.get_visible(), window.newest_words.get_text()),
                         (_('The plan was cleared here.'), False, _('The plan was cleared in version {n}, the newest.').format(n=2)))
        self.writes(plan, 'Again.')
        pump_until(window.banner.get_revealed, timeout=WAIT)
        window.banner.emit('button-clicked')
        self.assertEqual(words(self.shows(plan, 3).view).strip(), 'Again.')


class ApprovalTests(ProjectPlanWindowCase):
    def bar(self, window):
        return window.newest_words.get_text(), window.approve.get_visible(), window.approved_words.get_text(), window.take_back.get_visible()

    def says(self, plan, version, *bar):
        try:
            return self.shows(plan, version, met=lambda window: self.bar(window) == bar)
        except AssertionError:
            self.assertEqual(self.bar(self.main.project_windows.plans[plan]), bar)
            raise

    def test_what_is_approved_and_what_is_newest_are_always_said_and_the_tasks_changed_since(self):
        plan = self.plan()
        self.tasks(plan, 'First', 'Second', 'Third')
        none, here = _('No version is approved.'), _('Version {n}, the newest, is not approved.')
        self.open(plan, 1)
        window = self.says(plan, 1, here.format(n=1), True, none, False)
        self.click(window.approve)
        self.says(plan, 1, '', False, _('Version {n}, the newest, is approved.').format(n=1), True)
        self.assertEqual(self.reads(plan)['approved']['version'], 1)
        self.tasks(plan, 'Fourth', 'Fifth')
        self.change(plan, 1, text='First of all')
        self.agent_writes(plan, TEXT + 'More.')
        since = _('Since then: {changes}.').format(changes=', '.join([ngettext('{n} task added', '{n} tasks added', 2).format(n=2), ngettext('{n} reworded', '{n} reworded', 1).format(n=1)]))
        approved = f'{_("Version {n} is approved.").format(n=1)} {since}'
        self.says(plan, 1, _('The newest is version {n}, which is not approved.').format(n=2), False, approved, True)
        self.choose(window.choice, 2)
        self.says(plan, 2, here.format(n=2), True, approved, True)
        self.assertEqual(window.stands.get_text(), _('Version {shown} shown · newest: {newest} · approved: {approved}').format(shown=2, newest=2, approved=1))
        # Another window approves the newest meanwhile; taken back here.
        self.engine.approve_plan_version({'id': plan, 'version': 2})
        self.says(plan, 2, '', False, _('Version {n}, the newest, is approved.').format(n=2), True)
        self.choose(window.choice, 1)
        self.says(plan, 1, _('Version {n} is not approved. The newest is version {newest}.').format(n=1, newest=2), True,
                  _('Version {n}, the newest, is approved.').format(n=2), True)
        window.take_back.grab_focus()
        self.click(window.take_back)
        self.says(plan, 1, _('Version {n} is not approved. The newest is version {newest}.').format(n=1, newest=2), True, none, False)
        self.assertIs(window.get_focus(), window.scrolled)
        self.assertIsNone(self.reads(plan)['approved'])

    def test_the_approval_taken_back_is_the_one_shown_and_of_another_version_approved_before_the_press_nothing_is(self):
        plan = self.plan()
        self.writes(plan, TEXT + 'More.')
        self.engine.approve_plan_version({'id': plan, 'version': 1})
        self.open(plan, 2)
        newest = _('Version {n}, the newest, is approved.').format(n=2)
        window = self.says(plan, 2, _('Version {n}, the newest, is not approved.').format(n=2), True, _('Version {n} is approved.').format(n=1), True)
        with patch.object(self.engine, '_plans_changed'):  # the notice is late
            self.engine.approve_plan_version({'id': plan, 'version': 2})
        self.click(window.take_back)
        refused = _('Version {version} of this plan was approved since, so no approval was taken back.').format(version=2)
        self.says(plan, 2, '', False, newest, True)
        self.shows(plan, 2, met=lambda window: window.failure.get_text() == refused)
        self.assertEqual(self.reads(plan)['approved']['version'], 2)
        self.click(window.take_back)
        self.says(plan, 2, _('Version {n}, the newest, is not approved.').format(n=2), True, _('No version is approved.'), False)
        self.assertEqual((self.reads(plan)['approved'], window.failure.get_visible()), (None, False))

    def test_a_version_opened_before_the_versions_are_read_again_is_not_approved_by_the_words_on_the_one_before(self):
        plan = self.plan()
        none, here = _('No version is approved.'), _('Version {n}, the newest, is not approved.')
        self.open(plan, 1)
        window = self.says(plan, 1, here.format(n=1), True, none, False)
        pump_until(window.approve.get_mapped, timeout=WAIT)
        window.approve.grab_focus()
        with patch.object(window, '_read'):  # the plan is read again late, whatever notice comes
            self.agent_writes(plan, TEXT + 'More.')
            self.main.show_plan(plan, 2)  # as Open on the timeline's line of it does
            self.says(plan, 2, here.format(n=1), False, none, False)
            self.assertIs(window.get_focus(), window.scrolled)
        with patch('src.widgets.project_plan_window.describe') as told:
            window._read()
            self.says(plan, 2, here.format(n=2), True, none, False)
        self.assertEqual([call.args[1] for call in told.call_args_list if call.args[0] is window.approve][-1], here.format(n=2))
        self.click(window.approve)
        self.says(plan, 2, '', False, _('Version {n}, the newest, is approved.').format(n=2), True)

    def test_no_version_is_approved_while_another_is_still_drawn(self):
        plan = self.plan()
        self.writes(plan, TEXT + 'More.')
        self.writes(plan, TEXT + 'And more.')
        none, other = _('No version is approved.'), _('Version {n} is not approved. The newest is version {newest}.').format(n=2, newest=3)
        window = self.open(plan, 3)
        window.compare_with(1)
        self.shows(plan, 3, 1)
        self.assertTrue(window.approve.get_visible())
        held = []
        with patch.object(window, 'call', lambda *each: held.append(each)):
            window.show_version(2)
            for _waited_for in ('its text', 'the two compared'):
                self.assertEqual((window.drawn, self.bar(window)), ((3, 1), (other, False, none, False)))
                work, then = held.pop(0)
                then(work(), None)
        self.assertEqual((window.drawn, self.bar(window), held), ((2, 1), (other, True, none, False), []))

    def test_it_names_the_diagrams_as_they_are_drawn_and_one_drawn_again_before_the_press_is_shown_and_nothing_approved(self):
        self.draws('flow', FLOW)
        plan = self.plan(text=SHOWS)
        window = self.open(plan, 1)
        block, = blocks(window.view)
        self.assertEqual((block.name, block.shown.version, block.shown.of_project), ('flow', 1, True))
        with patch.object(self.engine, '_diagrams_changed'):  # the notice is late
            self.draws('flow', FLOW + '\n  B --> C[Keep]')
        self.click(window.approve)
        refused = _('A diagram that this plan shows was drawn again or removed since you looked at it, so nothing was approved. Look at it again.')
        self.shows(plan, 1, met=lambda window: window.failure.get_text() == refused and block.shown.version == 2)
        self.assertIsNone(self.reads(plan)['approved'])
        self.click(window.approve)
        self.says(plan, 1, '', False, _('Version {n}, the newest, is approved.').format(n=1), True)
        self.assertEqual((self.reads(plan)['approved']['diagrams'], window.failure.get_visible()), ({'flow': 2}, False))
        # Drawn again after it: as it was approved, with the newer one named and how it is approved; removed, the approved one stays.
        self.draws('flow', FLOW + '\n  B --> D[Send]')
        self.shows(plan, 1, met=lambda _window: block.said.get_visible())
        self.assertEqual((block.shown.version, block.said.get_text()),
                         (2, _('As approved: version {0}. Version {1} is newer.').format(2, 3) + ' ' + _('To approve the plan with the newer one, take the approval back first.')))
        self.click(window.take_back)
        self.says(plan, 1, _('Version {n}, the newest, is not approved.').format(n=1), True, _('No version is approved.'), False)
        self.shows(plan, 1, met=lambda _window: block.shown.version == 3)
        self.click(window.approve)
        self.shows(plan, 1, met=lambda window: window.approved == 1 and window.take_back.get_visible())
        self.assertEqual(self.reads(plan)['approved']['diagrams'], {'flow': 3})
        self.engine.remove_project_diagram({'id': self.engine.list_project_diagrams({'projectId': self.project})['diagrams'][0]['id']})
        self.shows(plan, 1, met=lambda _window: not block.said.get_visible())
        self.assertEqual(block.shown.version, 3)
        self.writes(plan, SHOWS + 'More.\n')
        pump_until(window.banner.get_revealed, timeout=WAIT)
        window.banner.emit('button-clicked')
        self.shows(plan, 2)
        found, = blocks(window.view)
        self.assertEqual((found.shown, found.said.get_text()), (None, _('This project has no diagram named {0}.').format('flow')))

    def test_the_counts_in_words(self):
        none = {'added': 0, 'takenOut': 0, 'reworded': 0, 'otherSection': 0}
        for changed, said in (({}, ''), ({'reworded': 1}, 'Since then: 1 task reworded.'), ({'added': 2, 'reworded': 1}, 'Since then: 2 tasks added, 1 reworded.'),
                              ({'takenOut': 1, 'otherSection': 3}, 'Since then: 1 task taken out, 3 given another section.')):
            with self.subTest(changed=changed):
                self.assertEqual(since_words({**none, **changed}), said)


class LinkTests(ProjectPlanWindowCase):
    def press(self, window, address):
        """The link of this address pressed, as it is drawn."""
        pump_until(lambda: any(f"<a href='{address}'>" in (label.get_label() or '') for label in labels(window.view)), timeout=WAIT)
        label = next(label for label in labels(window.view) if f"<a href='{address}'>" in (label.get_label() or ''))
        self.assertTrue(label.emit('activate-link', address))

    def place(self, window, name):
        """The heading the window was sent to last."""
        pump_until(lambda: window.went and window.went[-1] == name, timeout=WAIT)

    def watched(self, window):
        """The window, which notes the headings it goes to: Broadway gives no sizes to tell it by."""
        window.went, goes = [], window.go_to
        window.go_to = lambda heading: (window.went.append(heading.words), goes(heading))
        return window

    def test_to_a_heading_to_another_plan_to_a_finished_a_renamed_and_a_deleted_one(self):
        two = self.plan('Two', text='# Two\n\n## The end\n\n[Back](plan:1#testing)\n')
        number = self.reads(two)['number']
        gone = self.plan('Gone')
        text = (f'# One\n\n> # Testing\n\nSee [below](#testing), [the other](plan:{number}#the-end), [one](plan:{self.reads(gone)["number"]}), [a file](docs/a.md) and '
                f'[nothing](#nowhere).\n\n| Where |\n| --- |\n| [Two](plan:{number}) |\n\n## Testing\n\nAll.\n')
        one = self.plan(text=text)
        window = self.watched(self.open(one, 1))
        line = next(label for label in labels(window.view) if 'See' in label.get_text())
        self.assertEqual(line.get_text().split('\n\n')[-1].strip(), 'See below, the other, one, a file and nothing.')
        self.press(window, '#testing')
        self.place(window, 'Testing')
        # Two headings of these words are drawn, and the one in the quotation is no section.
        places = [heading for heading in window.headings if heading.words == 'Testing']
        self.assertEqual(len(places), 2)
        with patch.object(window, 'go_to') as went:
            self.press(window, '#testing')
        self.assertEqual(went.call_args.args[0], places[1])
        with self.toasts(window) as said:
            self.press(window, '#nowhere')
        self.assertEqual(said, [_('This document has no heading “{name}”.').format(name='nowhere')])
        # The other plan, at its heading, from a line and from a table's cell; its window leads back.
        self.press(window, f'plan:{number}#the-end')
        other = self.shows(two, 1, met=lambda window: window._section is None)
        other = self.watched(other)
        self.main.project_windows.show_plan(two, None, 'the-end')
        self.place(other, 'The end')
        self.assertEqual(self.labels(other), [f'{self.reads(one)["number"]}. One'])
        other.close()
        self.press(window, f'plan:{number}')
        other = self.shows(two, 1)
        # Renamed and finished it is still opened; deleted, its links are words that say so.
        self.engine.put_project_plan({'id': two, 'name': MARKUP, 'finished': True})
        pump_until(lambda: other.get_title() == MARKUP and other.finished.get_visible(), timeout=WAIT)
        self.shows(one, 1, met=lambda window: self.labels(window)[:1] == [f'{number}. {MARKUP}'])
        other.close()
        self.press(window, f'plan:{number}#the-end')
        self.shows(two, 1).close()
        for plan_id in (two, gone):
            self.engine.delete_project_plan({'id': plan_id})
        deleted = _('(deleted plan)')
        pump_until(lambda: line.get_text().split('\n\n')[-1].strip() == f'See below, the other {deleted}, one {deleted}, a file and nothing.', timeout=WAIT)
        self.assertEqual(self.labels(window), [])
        pump_until(lambda: any(label.get_text() == f'Two {deleted}' for label in labels(window.view)), timeout=WAIT)

    def test_two_plans_that_link_to_each_other_are_listed_and_opened_and_the_same_text_in_a_reply_makes_no_link(self):
        one, two = self.plan(text='# One\n\n[Two](plan:2)\n'), self.plan('Two', text='# Two\n\n[One](plan:1)\n')
        window = self.open(one, 1)
        self.shows(one, 1, met=lambda window: self.labels(window) == ['2. Two', '2. Two'])
        self.assertTrue(window.linked.get_visible() and window.toggle.get_visible())
        window.linked_lists['linkedFrom'][1].emit('row-activated', rows(window.linked_lists['linkedFrom'][1])[0])
        self.assertEqual(self.labels(self.shows(two, 1)), ['1. One', '1. One'])
        # The row that had the keyboard goes: the focus is handed on first.
        rows(window.linked_lists['linkedFrom'][1])[0].grab_focus()
        self.writes(two, '# Two\n')
        self.writes(one, '# One\n')
        self.shows(one, 1, met=lambda window: self.labels(window) == [])
        self.assertFalse(window.linked.get_visible())
        from src.markdown_view import MarkdownView
        self.assertNotIn('<a ', MarkdownView('See [Two](plan:2), [below](#two).').get_first_child().get_label())

    def test_a_plan_is_not_said_to_be_deleted_before_the_plans_were_listed(self):
        first = self.plan('First')
        said, reads = [], ProjectPlanWindow._read_address
        deleted = ' ' + _('(deleted plan)')

        def told(window, address):
            said.append(reads(window, address))
            return said[-1]

        def line(window, words):
            return lambda: any(words in label.get_label() for label in labels(window.view))
        with patch.object(ProjectPlanWindow, '_read_address', told):
            # A link that is written in HTML is none of those a version is listed with.
            one = self.plan(text='# One\n\nSee <a href="plan:1">the first</a>.\n')
            window = self.open(one, 1)
            pump_until(line(window, "<a href='plan:1'>the first</a>"), timeout=WAIT)
            # The first version that links to a plan, drawn before it is read that there is one.
            three = self.plan('Three', text='# Three\n')
            other = self.open(three, 1)
            with patch.object(self.engine, '_plans_changed'):
                self.agent_writes(three, '# Three\n\nSee [the first](plan:1).\n')
            self.main.show_plan(three, 2)
            pump_until(line(other, "<a href='plan:1'>the first</a>"), timeout=WAIT)
            self.assertEqual((said[0], deleted in said), (None, False))
            self.engine.delete_project_plan({'id': first})
            for each in (window, other):
                pump_until(line(each, 'the first' + deleted), timeout=WAIT)

    def test_a_heading_gone_to_is_at_the_top_of_the_view_also_as_the_window_opens_at_it(self):
        table = '| Step | What it does |\n| --- | --- |\n' + ''.join(f'| {n} | {"A cell of many words. " * 12} |\n' for n in range(8))
        one = self.plan(text='# One\n\n[Down](#far)\n\n' + table + '\n' + 'Words of it. ' * 300 + '\n\n## Far\n\nThere.\n\n' + 'After it.\n\n' * 60)
        project_windows.open_plan(one, None, 'far')
        window = self.shows(one, 1)
        far = next(heading for heading in window.headings if heading.words == 'Far')
        adjustment = window.scrolled.get_vadjustment()
        pump_until(lambda: adjustment.get_value() > 0 and abs(PlanWindowCase.top(self, window, far)) <= 2, timeout=WAIT)
        adjustment.set_value(0)
        self.press(window, '#far')
        pump_until(lambda: adjustment.get_value() > 0 and abs(PlanWindowCase.top(self, window, far)) <= 2, timeout=WAIT)


class MenuTests(ProjectPlanWindowCase):
    def test_it_is_renamed_and_a_name_that_is_taken_is_refused_in_words(self):
        self.plan(MARKUP)
        one = self.plan()
        window = self.open(one, 1)
        self.assertEqual([window.menu_of_plan.get_item_attribute_value(at, 'label').get_string() for at in range(3)], [_('Rename…'), _('Mark as Finished'), _('Delete…')])
        self.act(window, 'rename')
        dialog = self.asked(window, Adw.Dialog)
        self.assertEqual(dialog.name_row.get_text(), 'One')
        dialog.name_row.set_text(MARKUP)
        self.click(dialog.create_button)
        pump_until(dialog.notice.get_visible, timeout=WAIT)
        self.assertEqual((dialog.notice.get_text(), dialog.notice.get_use_markup()), (_('Another plan of this project is named {name}.').format(name=MARKUP), False))
        dialog.name_row.set_text('<i>Three</i>')
        self.click(dialog.create_button)
        pump_until(lambda: window.get_title() == '<i>Three</i>' and window.question is None, timeout=WAIT)
        self.assertEqual(self.reads(one)['name'], '<i>Three</i>')

    def test_finished_at_once_or_after_the_question_who_holds_a_task_and_opened_again(self):
        one = self.plan()
        window = self.open(one, 1)
        self.act(window, 'finish')
        self.shows(one, 1, met=lambda window: window.finished.get_visible())
        self.assertEqual((window.question, window.finished.get_text(), window.menu_of_plan.get_item_attribute_value(1, 'label').get_string()),
                         (None, _('This plan is marked as finished.'), _('Reopen')))
        self.act(window, 'reopen')
        self.shows(one, 1, met=lambda window: not window.finished.get_visible())
        self.assertIsNone(self.reads(one)['finishedAt'])

    def test_who_is_at_work_and_who_waits_in_the_queue_are_told_apart(self):
        one = self.plan()
        window = self.open(one, 1)
        holders = [{'title': title, 'state': state, 'taskId': f'run-{title}'} for title, state in ((MARKUP, 'working'), ('Pages', 'queued'), ('Tests', 'waiting'))]
        # Beside them one at work and one in the queue that hold no task of it, and one that has no run.
        workers = [{'title': title, 'state': state, 'taskId': run, 'for': purpose, 'task': task} for title, state, run, purpose, task in (
            (MARKUP, 'working', f'run-{MARKUP}', 'task', 1), (MARKUP, 'working', 'run-4', 'review', 4), ('Pages', 'queued', 'run-Pages', 'task', 2), ('Tests', 'waiting', 'run-Tests', 'task', 3),
            ('Later', 'queued', 'run-5', 'plan', None), ('Reads', 'queued', 'run-6', 'review', 4), ('Idle', None, None, 'plan', None))]
        plan = {**window.plan, 'tasks': [*({'number': number, 'holder': holder} for number, holder in enumerate(holders, 1)), {'number': 4, 'holder': None}], 'workers': workers}
        named, other = _('“{session}”, task {number}'), _('“{session}”: {work}')
        with patch.object(window, '_fresh', lambda then: then(plan)):
            self.act(window, 'finish')
        question = self.asked(window)
        self.assertEqual(question.get_body().split('\n\n')[1:], [
            '\n'.join([_('At work, and they may still mark the tasks they hold:'), named.format(session=MARKUP, number=1), named.format(session='Tests', number=3)]),
            '\n'.join([_('At work, with no task of it:'), other.format(session=MARKUP, work=_('reviews task {number}').format(number=4))]),
            '\n'.join([_('In the queue, and they will not begin:'), named.format(session='Pages', number=2)]),
            '\n'.join([_('In the queue, and they still begin, but take no task, add none and write no version:'), other.format(session='Later', work=_('works on the plan')),
                       other.format(session='Reads', work=_('reviews task {number}').format(number=4))])])
        self.answers(question, 'cancel')
        self.assertIsNone(self.reads(one)['finishedAt'])

    def test_a_deletion_says_what_links_to_it_and_one_refused_names_the_sessions_and_offers_to_finish_it(self):
        one = self.plan()
        self.tasks(one, 'First')
        self.plan(MARKUP, text='[One](plan:1)')
        tab = self.tab()
        self.pick(tab, one)
        session = self.held(tab, one)
        window = self.open(one, 1)
        self.act(window, 'delete')
        dialog = self.asked(window)
        self.assertEqual((dialog.get_heading(), dialog.get_body().split('\n')[-1], dialog.get_body_use_markup(), dialog.get_heading_use_markup()),
                         (_('Delete “{plan}”?').format(plan='One'), f'2. {MARKUP}', False, False))
        self.answers(dialog, 'cancel')
        self.act(window, 'delete')
        self.answers(self.asked(window), 'delete')
        refused = self.asked(window, RunsDialog)
        (row, button), = refused.rows.values()
        self.assertEqual((row.get_title(), button.get_label(), row.get_use_markup()), (session, _('Show'), False))
        self.assertEqual(refused.get_response_label('finish'), _('Mark as Finished'))
        # In its place it is marked as finished, once the person read who holds a task of it.
        self.answers(refused, 'finish')
        question = self.asked(window)
        self.assertEqual(question.get_body().split('\n\n')[1].split('\n'),
                         [_('At work, and they may still mark the tasks they hold:'), _('“{session}”, task {number}').format(session=session, number=1)])
        self.answers(question, 'finish')
        self.shows(one, 1, met=lambda window: window.finished.get_visible())
        self.release.set()
        pump_until(lambda: self.engine.idle, timeout=WAIT)
        self.act(window, 'delete')
        self.answers(self.asked(window), 'delete')
        pump_until(lambda: window.closed, timeout=WAIT)
        self.assertEqual([each['name'] for each in self.engine.list_project_plans({'projectId': self.project})['plans']], [MARKUP])
        self.assertEqual(self.main.project_windows.plans, {})


class EndTests(ProjectPlanWindowCase):
    def test_it_closes_as_the_plan_or_its_project_is_deleted_elsewhere_and_one_gone_before_is_said(self):
        one, two = self.plan(), self.plan('Two')
        windows = [self.open(one, 1), self.open(two, 1)]
        self.engine.delete_project_plan({'id': one})
        pump_until(lambda: windows[0].closed, timeout=WAIT)
        self.assertFalse(windows[1].closed)
        self.engine.delete_project({'id': self.project})
        pump_until(lambda: windows[1].closed, timeout=WAIT)
        with patch.object(self.main, 'say') as said:
            window = self.main.show_plan(one)
            pump_until(lambda: window.closed, timeout=WAIT)
        said.assert_called_once_with(_('This plan was deleted.'))

    def test_one_that_an_agent_s_command_started_says_why_it_shows_nothing_and_asks_nothing_of_the_plan(self):
        one, real = self.plan(), self.engine.get_project_plan
        why = _('This window was started by an agent’s command, and is not told all of a plan.')
        # What such a window is given of a plan it may read (`test_caller_run`).
        with patch.object(self.engine, 'get_project_plan', side_effect=lambda params, **more: {name: value for name, value in real(params, **more).items() if name not in names.PLAN_PERSON}):
            window = self.main.show_plan(one)
            pump_until(lambda: window.failure.get_text() == _('The plan could not be read: {0}').format(why), timeout=WAIT)
            self.assertEqual((window.plan, window.drawn, window.closed), (None, None, False))
            window.ask_delete()
            pump_until(lambda: window._refused == why, timeout=WAIT)
            self.assertIsNone(window.question)
            window.close()

    def test_the_main_window_closes_it_with_a_question_open_as_it_ends(self):
        self.draws('flow', FLOW)
        one = self.plan(text=SHOWS)
        window = self.open(one, 1)
        block, = blocks(window.view)
        block._open()
        pump_until(lambda: bool(self.main.project_windows.diagrams), timeout=WAIT)
        self.act(window, 'delete')
        self.asked(window)
        with patch.object(self.context, 'shutdown'):
            self.main.request_shutdown()
            pump_until(lambda: self.main._allow_close, timeout=WAIT)
        self.assertEqual((window.closed, self.main.project_windows.plans, self.main.project_windows.diagrams), (True, {}, []))
        pump_until(lambda: not window.get_mapped(), timeout=WAIT)
        self.tabs.clear()
        self.agents.clear()

    def test_the_line_of_a_run_opens_the_plan_and_the_diagram_at_the_version_it_names(self):
        self.draws('flow', FLOW)
        one = self.plan()
        self.writes(one, TEXT + 'More.')
        diagram = self.engine.list_project_diagrams({'projectId': self.project})['diagrams'][0]['id']
        for fields, opened in (({'activityType': run_words.PROJECT_PLAN, 'content': {'plan': one, 'number': 1, 'name': 'One', 'version': 1, 'size': 9}}, one),
                               ({'activityType': run_words.PROJECT_DIAGRAM, 'content': {'diagram': diagram, 'name': 'flow', 'title': 'The flow', 'version': 1, 'size': 9}}, diagram),
                               ({'activityType': run_words.PROJECT_PLAN, 'content': {'plan': one, 'number': 1, 'name': 'One', 'version': None, 'size': 0}}, one),
                               ({'activityType': run_words.PROJECT_DIAGRAM, 'content': {'diagram': diagram, 'name': 'flow', 'title': 'The flow', 'version': 2, 'size': 0}}, None),
                               ({'activityType': run_words.PROJECT_TASKS, 'content': {'plan': one, 'number': 1, 'name': 'One', 'done': 1}}, one)):
            with self.subTest(fields=fields):
                line = tl.NoteRow(self.agent.timeline)
                line.row = SimpleNamespace(fields=fields, ui={})
                line.draw(fields)
                self.assertEqual(line.open.get_visible(), opened is not None)
                if opened is None:
                    continue
                line._open(line.open)
                if opened == diagram:
                    window = self.main.project_windows.diagrams[0]
                    pump_until(lambda window=window: window.named.drawn == (1, None) and window.get_mapped(), timeout=WAIT)
                    self.assertEqual((window.named.id, window.get_transient_for(), window.source), (diagram, None, FLOW))
                else:
                    self.shows(one, 1)


class DiagramWindowTests(ProjectPlanWindowCase):
    def drawn(self, version, count=1):
        """The one window of the diagram, once it shows a version."""
        kept = self.main.project_windows.diagrams
        pump_until(lambda: len(self.main.project_windows.diagrams) == count and kept[-1].named.drawn == (version, None) and kept[-1].get_mapped(), timeout=WAIT)
        return self.main.project_windows.diagrams[0]

    def test_it_is_one_window_however_it_is_opened_and_stays_as_the_plan_s_closes(self):
        self.draws('flow', FLOW)
        one = self.plan(text=SHOWS)
        window = self.open(one, 1)
        block, = blocks(window.view)
        block._open()
        shown = self.drawn(1)
        self.assertEqual((shown.get_transient_for(), shown.source, shown.named.choice.listed), (None, FLOW, [(1, _('Version {n} ({words})').format(n=1, words=_('newest')))]))
        # Drawn again by another: offered in both windows, and the document's is drawn anew.
        self.draws('flow', FLOW + '\n  B --> C[Keep]', '<b>The</b> flow')
        pump_until(shown.named.banner.get_revealed, timeout=WAIT)
        self.shows(one, 1, met=lambda _window: block.shown.version == 2)
        block._open()
        self.assertIs(self.drawn(2), shown)
        self.assertEqual(shown.get_title(), '<b>The</b> flow')
        window.close()
        self.assertFalse(shown.closed)
        # By its id, as a run's line has it: the same window; and where that came first, the later one gives way to it.
        found = self.engine.get_project_diagram({'projectId': self.project, 'name': 'flow'})['id']
        project_windows.open_diagram({'id': found}, 'flow', 1)
        self.assertIs(self.drawn(1), shown)
        shown.close()
        self.assertEqual(self.main.project_windows.diagrams, [])
        project_windows.open_diagram({'id': found}, 'flow', 1)
        first = self.drawn(1)
        project_windows.open_diagram({'projectId': self.project}, 'flow', 2)
        pump_until(lambda: first.named.drawn == (2, None) and self.main.project_windows.diagrams == [first], timeout=WAIT)
        self.engine.delete_project({'id': self.project})
        pump_until(lambda: first.closed, timeout=WAIT)


class LongTests(ProjectPlanWindowCase):
    PARTS = 700

    def text(self, word, end=''):
        """A document of just under 256 KiB, each of its parts of its own words."""
        return '# Long\n\n[The last](#part-699)\n\n' + ''.join(f'## Part {n}\n\n' + f'What part {n} does {word}, and why. ' * 9 + '\n\n' for n in range(self.PARTS)) + end

    def setUp(self):
        super().setUp()
        # The rest of a document is drawn as the main loop has time, which `pump_until` gives it all at once: here as the test says (`goes_on`).
        self.rests = PlanWindow._draw_rest

        def waits(window):
            window._resting = 0
            return GLib.SOURCE_REMOVE
        waiting = patch.object(PlanWindow, '_draw_rest', waits)
        waiting.start()
        self.addCleanup(waiting.stop)

    def goes_on(self, window):
        self.assertFalse(window.whole)
        window._resting = GLib.idle_add(lambda: self.rests(window))

    def test_what_is_in_sight_is_drawn_first_and_a_newer_choice_drops_the_rest(self):
        one = self.plan(text=self.text('now'))
        self.assertGreater(self.reads(one)['newest']['size'], 200 * 1024)
        self.writes(one, self.text('then', 'The end.\n'))
        window = self.main.show_plan(one, 1)
        pump_until(lambda: window.drawn == (1, None), timeout=WAIT)
        # What needs the whole of it waits; the column is there from the first part on, with the headings so far.
        self.assertFalse(window.whole)
        self.assertTrue(window.toggle.get_visible() and 0 < len(window.headings) < 40)
        self.assertIn('What part 0 does now', words(window.view))
        self.assertNotIn('What part 400', words(window.view))
        with patch.object(window, 'bring', wraps=window.bring) as brought:
            labels(window.view)[0].emit('activate-link', '#part-699')
            brought.assert_not_called()
            # A newer version is chosen meanwhile.
            window.show_version(2)
            pump_until(lambda: window.drawn == (2, None), timeout=WAIT)
            self.assertNotIn(' now,', words(window.view))
            labels(window.view)[0].emit('activate-link', '#part-699')
            self.goes_on(window)
            self.shows(one, 2)
            self.assertEqual([call.args[0].words for call in brought.call_args_list], ['Part 699'])
        self.assertEqual(len(window.headings), 500)
        drawn = words(window.view)
        self.assertEqual((drawn.count('What part 699 does then'), ' now,' in drawn, drawn.rstrip().endswith('The end.')), (9, False, True))
        # One that is near what is drawn is drawn over it at once.
        self.writes(one, self.text('then', 'The very end.\n'))
        pump_until(window.banner.get_revealed, timeout=WAIT)
        window.show_version(3)
        pump_until(lambda: window.drawn == (3, None), timeout=WAIT)
        self.assertTrue(window.whole)
        self.assertTrue(words(window.view).rstrip().endswith('The very end.'))

    def test_a_heading_wanted_before_another_version_was_chosen_is_not_gone_to_later(self):
        one = self.plan(text=self.text('now')[:40000])
        self.writes(one, '# Short\n\n## The end\n')
        window = self.main.show_plan(one, 1)
        pump_until(lambda: window.drawn == (1, None), timeout=WAIT)
        with patch.object(window, 'bring') as brought:
            labels(window.view)[0].emit('activate-link', '#part-50')
            window.show_version(2)
            self.shows(one, 2)
            window.show_version(1)
            pump_until(lambda: window.drawn == (1, None), timeout=WAIT)
            self.goes_on(window)
            self.shows(one, 1)
            brought.assert_not_called()
            # One of the newest version, which is chosen for it, is gone to.
            self.main.show_plan(one, None, 'the-end')
            self.shows(one, 2)
            self.assertEqual([call.args[0].words for call in brought.call_args_list], ['The end'])

    def test_where_a_step_fails_what_is_drawn_stays_and_counts_as_the_whole(self):
        one = self.plan(text=self.text('now')[:40000])
        window = self.main.show_plan(one, 1)
        pump_until(lambda: window.drawn == (1, None), timeout=WAIT)

        def fails():
            raise ValueError('a step')
            yield
        window._parts = fails()
        with self.assertLogs('src.widgets.plan_window', 'ERROR'):
            self.goes_on(window)
            self.shows(one, 1)
        self.assertEqual(window._resting, 0)
        self.assertIn('What part 0 does now', words(window.view))
        self.writes(one, 'Short.')
        window.show_version(2)
        self.assertEqual(words(self.shows(one, 2).view).strip(), 'Short.')

    def test_two_compared_are_drawn_in_parts_and_the_changes_are_gone_through_once_all_are_there(self):
        text = self.text('now')
        one = self.plan(text=text)
        self.writes(one, text.replace('What part 3 does now', 'What part 3 does').replace('What part 650 does now', 'What part 650 does'))
        window = self.main.show_plan(one, 2)
        pump_until(lambda: window.drawn == (2, None), timeout=WAIT)
        window.compare_with(1)
        pump_until(lambda: window.drawn == (2, 1), timeout=WAIT)
        self.assertEqual((window.next.get_visible(), window.next.get_sensitive()), (True, False))
        self.goes_on(window)
        self.shows(one, 2, 1)
        self.assertEqual(([change.mark for change in window.changes], window.next.get_sensitive()), ([_('Changed')] * 2, True))
        self.click(window.next)
        self.assertEqual(window.place.get_text(), _('Change {n} of {count}: {mark}').format(n=1, count=2, mark=_('Changed')))
        # Closed while the rest is drawn, nothing more is.
        window.compare_with(None)
        pump_until(lambda: window.drawn == (2, None), timeout=WAIT)
        self.goes_on(window)
        window.close()
        self.assertEqual((window._resting, window.whole), (0, True))


class ShapeTests(ProjectPlanWindowCase):
    def test_narrow_and_right_to_left_with_markup_in_every_name_nothing_is_cut_off(self):
        name = ('<b>A & B</b> ' + 'of many words ' * 6)[:100].strip()
        session, _run = self.worked()
        self.engine.update_session({'contextId': session, 'title': name})
        one = self.plan(name, text=None)
        self.plan('Two', text=f'[One](plan:{self.reads(one)["number"]})')
        self.agent_writes(one, TEXT + '[Two](plan:2)', session)
        self.tasks(one, 'First')
        self.engine.approve_plan_version({'id': one, 'version': 1})
        self.change(one, 1, text=name)
        self.agent_writes(one, TEXT + '[Two](plan:2), [gone](plan:9)', session)
        self.addCleanup(Gtk.Widget.set_default_direction, Gtk.TextDirection.LTR)
        for direction in (Gtk.TextDirection.LTR, Gtk.TextDirection.RTL):
            Gtk.Widget.set_default_direction(direction)
            with self.subTest(direction=direction):
                window = self.open(one, 2)
                least = LEAST[0]
                window.set_default_size(least, 700)
                pump_until(lambda window=window: window.split.get_collapsed() and 0 < window.get_width() <= least, timeout=WAIT)
                self.assertLessEqual(window.toast_overlay.measure(Gtk.Orientation.HORIZONTAL, -1).minimum, least)

                def inside(widget, window=window):
                    found, bounds = widget.compute_bounds(window)
                    return found and bounds.get_width() > 0 and bounds.get_x() >= 0 and bounds.get_x() + bounds.get_width() <= window.get_width()
                shown = (window.menu_button, window.toggle, window.choice, window.stands, window.author, window.unseen, window.approve, window.take_back,
                         window.newest_words, window.approved_words)
                pump_until(lambda shown=shown, inside=inside: all(each.get_mapped() and inside(each) for each in shown), timeout=WAIT)
                self.assertGreater(window.scrolled.get_height(), 100)
                self.assertEqual(window.get_title(), name)
                window.close()


def labels(view):
    """Every label a view draws text in, those of a table's cells too."""
    from src.markdown_view import MathLabel
    found = []
    for child in rows(view):
        found += [child] if isinstance(child, MathLabel) else labels(child)
    return found


def blocks(view):
    """The diagrams a view draws."""
    from src.diagram_block import DiagramBlock
    return [child for child in rows(view) if isinstance(child, DiagramBlock)]


if __name__ == '__main__':
    unittest.main()
