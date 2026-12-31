"""The states of sessions in the window (step 23, WP-435, `widgets.session_state`, `queued_run`), from a real window over a real
engine, the host's chat scripted (no model is called): the symbol and words at a row's end in the sidebars, also of a section
that was not shown as they came; what counts as read, a run that ends in the tab in view and one that ends in another; a project's row and
the parts of its page, and a session that moves between them; and the line of a tab whose run is queued. Needs a display."""
from gettext import gettext as _
import json
import threading
import time
import unittest
import uuid
from unittest.mock import patch

from gi.repository import Gdk, Gtk

import test_chat_view
from src import chat_run
from src.engine import events as ev
from src.engine import names
from src.engine import records as rec
from src.engine.errors import ProjectBusyError
from src.widgets import other_sessions
from src.widgets.project_dialogs import UnfinishedRuns
from src.widgets.session_state import ICONS, StateMark
from test_chat_view import answer, find
from test_engine import user
from test_os_steps import FolderCase
from test_ui import pump_until

WAIT = 15
WAITING, PAUSED, WORKING, QUEUED, FAILED, FINISHED = names.SESSION_STATES
RUNS = {WAITING: rec.INPUT_REQUIRED, PAUSED: rec.INPUT_REQUIRED, WORKING: rec.WORKING, QUEUED: rec.SUBMITTED,
        FAILED: rec.FAILED, FINISHED: rec.COMPLETED}


class Held:
    """Rows written as they stand, and runs at work until the test lets them go."""

    def row(self, state, kind='chat', project=None, session=None, updated=5.0, pinned=False, ordinal=1):
        """A session, new or `session`, whose newest run has made it `state`; nothing is told. Its id."""
        now, run = time.time(), str(uuid.uuid4())
        made = session is None
        session = session or f'{state}-{uuid.uuid4()}'
        with self.storage.db._get_conn() as conn:
            if made:
                conn.execute('INSERT INTO sessions(id,kind,title,created_at,updated_at,is_pinned,project_id) VALUES (?,?,?,1,?,?,?)',
                             (session, kind, session, updated, pinned, project))
            conn.execute("INSERT INTO runs(id,session_id,ordinal,kind,state,request,created_at,updated_at,finished_at,last_sequence) "
                         "VALUES (?,?,?,?,?,'{}',?,?,?,1)", (run, session, ordinal, kind, RUNS[state], now, now,
                                                             now if state in names.UNREAD_STATES else None))
            if state == PAUSED:
                event = {'type': ev.RUN_FINISHED, 'outcome': {'type': 'interrupt', 'interrupts': [
                    {'id': 'i', 'reason': ev.PAUSED}]}}
                conn.execute('INSERT INTO run_events(session_id,ordinal,sequence,stretch_id,type,at,event) VALUES (?,?,1,?,?,?,?)',
                             (session, ordinal, run, ev.RUN_FINISHED, now, json.dumps(event)))
            conn.commit()
        return session

    def chat_params(self, project=None):
        host = self.storage.get_all_hosts()[0]
        message = {**user('Go', str(uuid.uuid4())),
                   **({'metadata': rec.start_metadata(project_id=project)} if project is not None else {})}
        return rec.send_params(message, rec.request_record('chat', target=rec.target(host['id'], 'test')))

    def holding(self, reply=None):
        """The host holds each reply from now on until the event returned is set."""
        go = threading.Event()
        self.addCleanup(go.set)
        reply = reply or answer('Done.')

        def held(**kwargs):
            if not go.wait(WAIT * 4):
                raise RuntimeError('the run was never let go')
            return reply(**kwargs)
        self.chat.side_effect = held
        return go

    def fill(self, project=None, count=4):
        """That many runs of other sessions at work, and what lets them end."""
        go, before = self.holding(), self.chat.call_count
        tasks = [self.runtime.engine.send(self.chat_params(project)) for _number in range(count)]
        pump_until(lambda: self.chat.call_count == before + count, timeout=WAIT)
        return tasks, go

    def state_of(self, session):
        return self.runtime.engine.get_session({'contextId': session})['state']

    def mark(self, window, session, state, section='chats'):
        """Wait until the session's row in the section's sidebar shows the state; its item."""
        rows = window.sections[section].history.chat_rows
        pump_until(lambda: session in rows and rows[session].mark.state == state, timeout=WAIT)
        self.assertEqual(rows[session].mark.get_visible(), state is not None)
        return rows[session]


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class StateTests(Held, test_chat_view.ViewCase):
    def put(self, **fields):
        return self.runtime.engine.put_project(fields)['project']['id']

    def told(self):
        """The engine says that sessions changed, after rows were written behind it."""
        self.runtime.engine._sessions_changed(['none'])

    def described(self, widget):
        """The row that holds the widget is described to a reader of the screen (GTK gives Python no reader of the words)."""
        pump_until(widget.get_mapped, timeout=WAIT)
        row = widget.get_ancestor(Gtk.ListBoxRow)
        self.assertIsNotNone(row)
        self.assertTrue(Gtk.test_accessible_has_property(row, Gtk.AccessibleProperty.DESCRIPTION))

    def test_each_state_has_its_symbol_and_its_words_in_the_sidebar(self):
        sessions = {state: self.row(state, pinned=state == FAILED, updated=10.0 - at)
                    for at, state in enumerate(names.SESSION_STATES)}
        quiet = self.row(FINISHED, updated=20.0)
        self.runtime.engine.session_seen({'contextId': quiet})
        window, _tab = self.window()
        window.sections['chats'].history.toggle('chat')
        words = {WAITING: _('Waiting for you'), PAUSED: _('Paused'), WORKING: _('Working'), QUEUED: _('Queued'),
                 FAILED: _('Failed, not read yet'), FINISHED: _('Finished, not read yet')}
        self.assertEqual(len(set(ICONS.values())), 6)
        for state, session in sessions.items():
            with self.subTest(state=state):
                item = self.mark(window, session, state)
                self.assertEqual((item.mark.get_icon_name(), item.mark.get_tooltip_text(), item.words.words),
                                 (ICONS[state], words[state], words[state]))
                self.assertTrue(Gtk.IconTheme.get_for_display(Gdk.Display.get_default()).has_icon(ICONS[state]))
                self.assertTrue(Gtk.test_accessible_has_property(item.mark, Gtk.AccessibleProperty.LABEL))
                self.described(item.mark)
        # A row that is given another place has its symbol and its menu there.
        item = self.mark(window, sessions[PAUSED], PAUSED)
        item.mark.get_ancestor(Gtk.ListBoxRow).grab_focus()
        for pinned in (True, False):
            self.runtime.engine.update_session({'contextId': sessions[PAUSED], 'isPinned': pinned})
            group = window.sections['chats'].history.sections['pinned' if pinned else 'chat']
            pump_until(lambda: item.get_section() is group and item.mark.get_mapped() and item.actions_button.get_mapped(), timeout=WAIT)
            self.described(item.mark)
            self.assertIs(window.get_focus(), item.mark.get_ancestor(Gtk.ListBoxRow))  # and keeps the keyboard's focus
        self.assertIs(self.mark(window, sessions[FAILED], FAILED).get_section(), window.sections['chats'].history.sections['pinned'])
        self.assertEqual(self.mark(window, quiet, None).words.words, '')

    def test_a_run_that_ends_in_the_tab_in_view_is_read_and_one_that_ends_in_another_is_not_until_it_is_shown(self):
        shown = []
        real = StateMark.show_state
        with patch.object(StateMark, 'show_state', lambda mark, state: (shown.append(state), real(mark, state))[1]):
            window, tab = self.window()
            go = self.holding()
            self.send(tab, 'One')
            pump_until(lambda: tab.session_id is not None, timeout=WAIT)
            session = tab.session_id
            self.mark(window, session, WORKING)
            go.set()
            self.mark(window, session, None)
            self.settled(tab)
            pump_until(lambda: self.state_of(session) is None, timeout=WAIT)
            self.assertNotIn(FINISHED, shown)
            go = self.holding()
            self.send(tab, 'Two')
            self.mark(window, session, WORKING)
            page = window.tab_view.get_page(tab)
            window.new_chat_tab()
            self.tabs.append(window.tab_view.get_selected_page().get_child())
            self.assertFalse(page.get_selected())
            go.set()
            item = self.mark(window, session, FINISHED)
            pump_until(lambda: item.mark.get_mapped() and item.actions_button.get_mapped(), timeout=WAIT)
            window.section_stack.set_visible_child_name('agents')
            window.tab_view.set_selected_page(page)  # chosen, but its section is not shown
            self.settled(tab)
            self.assertEqual(self.state_of(session), FINISHED)
            window.section_stack.set_visible_child_name('chats')
            self.mark(window, session, None)
            pump_until(lambda: self.state_of(session) is None, timeout=WAIT)

    def test_a_section_that_is_not_shown_has_its_states_as_it_is_and_a_new_window_has_them_again(self):
        window, _tab = self.window()
        self.assertEqual(window.section_stack.get_visible_child_name(), 'chats')
        waits, failed = self.row(WAITING, 'agent'), self.row(FAILED, 'agent')
        agents = window.sections['agents'].history
        self.told()
        pump_until(lambda: agents.due, timeout=WAIT)
        self.assertEqual(agents.chat_rows, {})  # nothing is read or drawn of a sidebar nobody sees
        window.section_stack.set_visible_child_name('agents')
        self.mark(window, waits, WAITING, 'agents')
        self.mark(window, failed, FAILED, 'agents')
        self.assertFalse(agents.due)
        again, _tab = self.window()
        self.mark(again, waits, WAITING, 'agents')
        self.mark(again, failed, FAILED, 'agents')

    def test_a_first_message_refused_in_the_tab_in_view_is_read(self):
        window, tab = self.window()
        with patch.object(chat_run.ChatKind, 'refuse', return_value='Not this.'):
            self.send(tab, 'Refuse me')
            pump_until(lambda: tab.sending is None and tab.notice.get_text() == 'Not this.', timeout=WAIT)
        self.settled(tab)
        session = tab.session_id
        self.assertEqual(self.task(tab)['status']['state'], rec.REJECTED)
        pump_until(lambda: self.state_of(session) is None, timeout=WAIT)
        self.assertEqual(self.runtime.engine.sessions_attention()['sessions'], [])
        window.new_chat_tab()
        self.tabs.append(window.tab_view.get_selected_page().get_child())
        self.told()
        self.mark(window, session, None)

    # Projects.

    def projects(self, project=None):
        self.context.directory.load()
        window, _tab = self.window()
        opening = patch.object(other_sessions, 'open_session', window.open_session)
        opening.start()
        self.addCleanup(opening.stop)
        window.section_stack.set_visible_child_name('projects')
        view = window.projects_view
        pump_until(view.get_mapped, timeout=WAIT)
        if project is not None:
            pump_until(lambda: view.directory.project(project) is not None, timeout=WAIT)
            view.open_project(project)
        return window, view

    def count(self, view, project, words):
        pump_until(lambda: project in view.items and view.items[project].count.get_text() == words, timeout=WAIT)
        item = view.items[project]
        self.assertEqual((item.count.get_visible(), item.words.words), (bool(words), words))
        return item

    def test_a_project_says_what_waits_or_else_what_works_though_it_was_used_longest_ago(self):
        projects = [self.put(name=f'Project {number}') for number in range(6)]
        for at, project in enumerate(projects):
            self.row(WAITING if at == 0 else FINISHED, project=project, updated=1e9 + at)
        self.row(WORKING, project=projects[0], updated=1.0)
        for state in (WORKING, QUEUED):
            self.row(state, project=projects[3], updated=1.0)
        self.row(PAUSED, project=projects[4], updated=1.0)
        _window, view = self.projects()
        first = self.count(view, projects[0], '1 waits')
        self.assertIs(view.active.get_item(5), first)
        self.described(first.count)
        self.count(view, projects[3], '2 work')
        self.count(view, projects[4], '')
        self.row(WAITING, project=projects[0], updated=1.0)
        self.told()
        self.count(view, projects[0], '2 wait')

    def test_a_projects_page_has_each_session_in_one_part_and_it_moves_as_its_run_does(self):
        project = self.put(name='Heron')
        sessions = {state: self.row(state, project=project, updated=10.0 + at) for at, state in enumerate(names.SESSION_STATES)}
        pinned = self.row(FINISHED, project=project, updated=1.0, pinned=True)
        window, view = self.projects(project)
        page = view.page

        def parts():
            return [list(part.rows) for part in (page.attention, page.progress, page.sessions)]
        pump_until(lambda: parts() == [[sessions[WAITING], sessions[FAILED]],
                                       [sessions[WORKING], sessions[QUEUED], sessions[PAUSED]],
                                       [pinned, sessions[FINISHED]]], timeout=WAIT)
        self.assertTrue(all(part.get_visible() for part in (page.attention, page.progress, page.sessions)))
        mark, = [each for each in find(page.progress.rows[sessions[QUEUED]], StateMark)]
        self.assertEqual((mark.state, mark.get_tooltip_text()), (QUEUED, _('Queued')))
        self.assertTrue(Gtk.test_accessible_has_property(page.progress.rows[sessions[QUEUED]],
                                                         Gtk.AccessibleProperty.DESCRIPTION))
        with self.storage.db._get_conn() as conn:
            conn.execute("UPDATE runs SET state=?, finished_at=? WHERE session_id=?", (rec.COMPLETED, time.time(), sessions[WORKING]))
            conn.commit()
        self.told()
        pump_until(lambda: sessions[WORKING] in page.sessions.rows and sessions[WORKING] not in page.progress.rows, timeout=WAIT)
        for session in (sessions[QUEUED], sessions[PAUSED]):
            with self.storage.db._get_conn() as conn:
                conn.execute('UPDATE runs SET state=?, finished_at=1 WHERE session_id=?', (rec.CANCELED, session))
                conn.commit()
        self.told()
        pump_until(lambda: not page.progress.get_visible(), timeout=WAIT)
        opened, = [each for each in find(page.attention.rows[sessions[FAILED]], Gtk.Button) if each.get_label() == _('Open')]
        self.click(opened)
        pump_until(lambda: window.session_in_view() == sessions[FAILED], timeout=WAIT)
        self.tabs.append(window.tab_view.get_selected_page().get_child())
        pump_until(lambda: self.state_of(sessions[FAILED]) is None, timeout=WAIT)
        window.section_stack.set_visible_child_name('projects')
        pump_until(lambda: list(page.attention.rows) == [sessions[WAITING]], timeout=WAIT)

    def test_a_session_opened_from_a_project_leaves_the_one_chosen_before_in_its_section_unread(self):
        project = self.put(name='Heron')
        before, opened = self.row(FINISHED, project=project), self.row(FAILED, project=project)
        window, view = self.projects(project)
        window.open_session(before)
        pump_until(lambda: window.session_in_view() == before and self.state_of(before) is None, timeout=WAIT)
        self.tabs.append(window.tab_view.get_selected_page().get_child())
        window.section_stack.set_visible_child_name('projects')
        self.row(FAILED, session=before, ordinal=2)
        self.told()
        page = view.page
        pump_until(lambda: set(page.attention.rows) == {before, opened}, timeout=WAIT)
        self.click(next(each for each in find(page.attention.rows[opened], Gtk.Button) if each.get_label() == _('Open')))
        pump_until(lambda: window.session_in_view() == opened, timeout=WAIT)
        self.tabs.append(window.tab_view.get_selected_page().get_child())
        # The calls are made one after the other: what was asked before this one has been done too.
        pump_until(lambda: self.state_of(opened) is None and self.context.services.idle, timeout=WAIT)
        self.assertEqual(self.state_of(before), FAILED)
        # The same with a tab that is open already.
        window.section_stack.set_visible_child_name('projects')
        window.open_session(before)
        pump_until(lambda: self.state_of(before) is None, timeout=WAIT)
        window.section_stack.set_visible_child_name('projects')
        for session in (before, opened):
            self.row(FAILED, session=session, ordinal=3)
        window.open_session(opened)
        pump_until(lambda: self.state_of(opened) is None and self.context.services.idle, timeout=WAIT)
        self.assertEqual(self.state_of(before), FAILED)

    def test_a_projects_page_shows_twenty_that_need_attention_those_that_wait_first_and_more_when_asked(self):
        project = self.put(name='Heron')
        failed = {self.row(FAILED, project=project, updated=100.0 + at) for at in range(25)}
        waits = {self.row(WAITING, project=project, updated=1.0 + at) for at in range(3)}
        works = {self.row(WORKING, project=project) for _at in range(3)}
        asked = []
        real = self.runtime.engine.list_sessions

        def listing(params):
            found = real(params)
            asked.append(len(found['sessions']))
            return found
        with patch.object(self.runtime.engine, 'list_sessions', side_effect=listing):
            _window, view = self.projects(project)
            page = view.page
            pump_until(lambda: len(page.attention.rows) == 20 and page.still(), timeout=WAIT)
            self.assertEqual(set(list(page.attention.rows)[:3]), waits)
            self.assertEqual(set(page.progress.rows), works)
            self.assertLessEqual(max(asked), 20)
            self.assertTrue(page.attention.more.get_mapped())
            self.assertFalse(page.progress.more.get_visible() or page.sessions.more.get_visible())
            self.click(page.attention.more)
            pump_until(lambda: len(page.attention.rows) == 28 and not page.attention.more.get_visible(), timeout=WAIT)
        self.assertEqual((set(list(page.attention.rows)[:3]), set(list(page.attention.rows)[3:])), (waits, failed))

    def test_a_project_that_is_not_deleted_says_which_of_its_runs_is_paused(self):
        project = self.put(name='Heron')
        sessions = {state: self.row(state, project=project) for state in (WAITING, PAUSED)}
        with self.storage.db._get_conn() as conn:
            conn.execute('UPDATE runs SET project_id=?', (project,))
            conn.commit()
        with self.assertRaises(ProjectBusyError) as raised:
            self.runtime.engine.delete_project({'id': project})
        runs = raised.exception.data['runs']
        dialog = UnfinishedRuns('Heron', runs, None)
        self.assertEqual({run['contextId']: dialog.rows[run['taskId']][0].get_subtitle() for run in runs},
                         {sessions[WAITING]: _('Waiting'), sessions[PAUSED]: _('Paused')})

    def test_a_run_of_an_archived_project_is_on_its_page(self):
        project = self.put(name='Heron')
        (task,), go = self.fill(project, 1)
        _window, view = self.projects(project)
        self.runtime.engine.put_project({'id': project, 'archived': True})
        pump_until(lambda: view.archived.get_items().get_n_items() == 1, timeout=WAIT)
        item = self.count(view, project, '1 works')
        pump_until(item.count.get_mapped, timeout=WAIT)  # the row it is given in Archived has it too
        pump_until(lambda: list(view.page.progress.rows) == [task['contextId']], timeout=WAIT)
        go.set()
        pump_until(lambda: list(view.page.sessions.rows) == [task['contextId']] and not view.page.progress.get_visible(),
                   timeout=WAIT)
        self.count(view, project, '')

    # Queued.

    def test_a_chat_whose_run_is_queued_says_how_many_begin_before_it(self):
        window, tab = self.window()
        tasks, go = self.fill()
        first = self.runtime.engine.send(self.chat_params())
        self.send(tab, 'One')
        pump_until(tab.queued.get_mapped, timeout=WAIT)
        self.assertEqual(tab.queued.get_text(), 'Queued: 1 run begins before this one.')
        self.mark(window, tab.session_id, QUEUED)
        self.runtime.engine.cancel_task({'id': first['id']})
        pump_until(lambda: tab.queued.get_text() == _('Queued: this run begins as soon as one at work ends.'), timeout=WAIT)
        go.set()
        pump_until(lambda: not tab.queued.get_visible(), timeout=WAIT)
        self.settled(tab)
        self.assertEqual(tab.queued.now(), '')


    def test_each_other_tab_of_a_run_that_is_queued_says_how_many_begin_before_it(self):
        window, _tab = self.window()
        tasks, go = self.fill()
        target, other = (rec.target(self.storage.get_all_hosts()[0]['id'], model) for model in ('test', 'other'))
        records = {'comparison': {'targets': [target, other]},
                   'conversation': {'participants': [{'target': target, 'name': name} for name in 'AB'], 'rounds': 1},
                   'decision': {'target': target, 'questions': {'polite': {'type': 'noul', 'instructions': 'Is it?'}},
                                'state_mode': 'text'},
                   'image': {'target': target, 'options': {}}}
        queued = []
        for ahead, (kind, fields) in enumerate(records.items()):
            with self.subTest(kind=kind):
                task = self.runtime.engine.send(rec.send_params(user('Go', str(uuid.uuid4())), rec.request_record(kind, **fields)))
                queued.append(task)
                self.assertEqual(self.state_of(task['contextId']), QUEUED)
                window.open_session(task['contextId'])
                pump_until(lambda: window.session_in_view() == task['contextId'], timeout=WAIT)
                tab = window.visible_section().tab_view.get_selected_page().get_child()
                self.tabs.append(tab)
                line = tab.progress if kind == 'conversation' else tab.queued
                words = {0: _('Queued: this run begins as soon as one at work ends.'),
                         1: 'Queued: 1 run begins before this one.'}.get(ahead, f'Queued: {ahead} runs begin before this one.')
                pump_until(lambda: line.get_text() == words and line.get_mapped(), timeout=WAIT)
        for task in reversed(queued):
            self.runtime.engine.cancel_task({'id': task['id']})
        for tab in self.tabs[1:]:
            pump_until(lambda: not (tab.progress if tab.mode == 'conversation' else tab.queued).get_text().startswith('Queued'),
                       timeout=WAIT)

    def test_a_conversation_that_is_stopped_or_paused_says_that_and_not_that_it_is_queued(self):
        """The queued words are put in its way: a run of a conversation that has not begun has no Stop and no Pause yet."""
        window, _tab = self.window()
        go = self.holding()
        target = rec.target(self.storage.get_all_hosts()[0]['id'], 'test')
        task = self.runtime.engine.send(rec.send_params(user('Go', str(uuid.uuid4())), rec.request_record(
            'conversation', participants=[{'target': target, 'name': 'A'}, {'target': target, 'name': 'B'}], rounds=1)))
        window.open_session(task['contextId'])
        pump_until(lambda: window.session_in_view() == task['contextId'], timeout=WAIT)
        tab = window.visible_section().tab_view.get_selected_page().get_child()
        self.tabs.append(tab)
        pump_until(tab.stop_button.get_mapped, timeout=WAIT)
        with patch.object(tab.queued, 'now', return_value='Queued'):
            for attribute, said in ((None, 'Queued'), ('_pausing', _('Pausing after this response…')), ('_stopping', _('Stopping…'))):
                with patch.object(tab, attribute or '_pausing', attribute is not None):
                    tab._changed()
                    self.assertEqual(tab.progress.get_text(), said)
        self.runtime.engine.cancel_task({'id': task['id']})
        go.set()
        pump_until(lambda: tab.progress.get_text() == _('Stopped'), timeout=WAIT)


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class QueuedAgentTests(Held, FolderCase):
    def test_an_agent_s_line_says_its_run_is_queued_until_it_begins(self):
        window, _tab = self.window()
        _tasks, go = self.fill()
        for _number in range(2):
            self.runtime.engine.send(self.chat_params())
        tab = self.start(window, answer('Done.'))
        pump_until(lambda: tab.progress.get_text() == 'Queued: 2 runs begin before this one.', timeout=WAIT)
        self.assertTrue(tab.progress.get_mapped())
        go.set()
        self.ended(tab)
        self.assertEqual(tab.progress.get_text(), _('Complete'))


if __name__ == '__main__':
    unittest.main()
