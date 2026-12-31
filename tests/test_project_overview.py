"""The second half of a project's page as the engine has it (step 23, WP-441), with no host and no display. In both forms of the engine:
`projects/overview`, the plans with a step left of the agents' sessions last active, in as many statements however many sessions there
are, and what the runs that began in the project cost, for thirty days and in all. In process, over a repository the test made in a folder
of its own, pinned as `test_uncommitted` pins it: `projects/repository`, its branch, a head on none, its files, what the git tool refuses, a
project with nothing to look at, for which no program starts, and one look for all who ask at once, ended as the last goes, at its deadline
and never waited for. Over the socket: who may ask, and that a connection that closes ends its look."""
import os
import tempfile
import threading
import time
import unittest
import uuid
from unittest.mock import patch

import engine_modes
from engine_kind import WAIT, until
from src.engine import events as ev
from src.engine import own
from src.engine import project_repository
from src.engine import records as rec
from src.engine.errors import ClientNotPermittedError, KnowledgeRefusedError, ProjectNotFoundError
from src.run_store import RunChange
from src.run_words import spending_words
from src.settings_registry import COMMAND_SECONDS
from src.tools import git as git_tool
from test_mcp_door import DoorCase
from test_project_calls import ProjectCase
from test_uncommitted import UncommittedCase

DAY = 86400.0


def steps(done, count):
    return {'steps': [{'step': f'Step {number}', 'status': 'completed' if number < done else 'pending'} for number in range(count)]}


class OverviewCase(ProjectCase):
    def ran(self, session=None, project=None, plan=None, kind='agent', child=None, cost=None, state=rec.COMPLETED, at=None, origin='window',
            title='Tidy <b>up</b>'):
        """A run of a session, made with it in the project where there is none, that holds a message, and wrote this plan, and its
        sub-agent this; its session."""
        session, run = session or str(uuid.uuid4()), str(uuid.uuid4())
        runs = self.db.runs
        new = {'kind': kind, 'title': title, 'settings': None, 'origin': origin, 'project_id': project}
        runs.start_run(session, run, kind, {'kind': kind}, {}, at=at, session=new if runs.get_session(session) is None else None)
        runs.record_change(run, RunChange({}, rec.WORKING), at=at)
        answer = str(uuid.uuid4())
        figures = {'cost': ev.cost(cost)} if cost is not None else {}
        events = [ev.run_started(session, run, ev.run_input(session, run, run, {})), ev.text_message_start(answer),
                  ev.text_message_end(answer, None, ev.tureen_metadata(metrics={'eval_count': 1}, **figures))]
        if plan is not None:
            events.append(ev.activity_snapshot(str(uuid.uuid4()), 'plan', plan))
        if child is not None:
            events += [ev.subagent_started('child-' + run, 'a'), ev.activity_snapshot(str(uuid.uuid4()), 'plan', child, subagent_run_id='child-' + run),
                       ev.subagent_finished('child-' + run)]
        for event in events:
            runs.append_event(run, run, event, at=at)
        if state is not None:
            runs.append_event(run, run, ev.run_finished(session, run, ev.success()), at=at, change=RunChange({}, state))
        return session

    def overview(self, project):
        return self.call('project_overview', {'id': project})


class PlanTests(OverviewCase):
    def test_the_sessions_with_a_step_left_are_listed_the_one_last_active_first(self):
        project = self.put(name='Heron')['id']
        self.assertEqual(self.overview(project), {})
        now = time.time()
        left = self.ran(project=project, plan=steps(2, 5), at=now - 50)
        self.ran(project=project, plan=steps(3, 3), at=now - 40)  # all done
        cleared = self.ran(project=project, plan=steps(0, 2), at=now - 30)
        self.ran(session=cleared, plan={'steps': []}, at=now - 29)
        self.ran(project=project, plan=steps(2, 2), child=steps(0, 4), at=now - 20)  # what is left is its sub-agent's
        self.ran(project=project, child=steps(0, 4), at=now - 19)
        self.ran(project=project, kind='chat', at=now - 10)
        self.ran(project=project, plan=steps(0, 1), origin='cli', at=now - 9)  # Unfinished Plans lists no command's
        self.ran(plan=steps(0, 1), at=now - 8)  # in no project
        last = self.ran(project=project, plan=steps(0, 1), at=now - 7)
        self.ran(session=last, at=now - 6)  # a later run that wrote none
        self.assertEqual(self.overview(project)['plans'], [
            {'contextId': last, 'title': 'Tidy <b>up</b>', 'done': 0, 'steps': 1},
            {'contextId': left, 'title': 'Tidy <b>up</b>', 'done': 2, 'steps': 5}])
        self.assertEqual(self.call('session_plan', {'contextId': left})['done'], 2)  # as the session's own panel counts
        with self.assertRaises(ProjectNotFoundError):
            self.overview('gone')

    def test_the_newest_twenty_are_looked_at_in_as_many_statements_as_one(self):
        project = self.put(name='Heron')['id']
        now = time.time()

        def statements():
            said: list = []
            with self.db._get_conn() as conn:
                conn.set_trace_callback(said.append)
                try:
                    store = self.db.projects
                    store.newest_plans(project, own.PROJECT_PLANS)
                    store.spending(project, (now, None))
                finally:
                    conn.set_trace_callback(None)
            return len([each for each in said if each.lstrip().startswith(('SELECT', 'WITH'))])
        first = self.ran(project=project, plan=steps(0, 1), at=now - 1000)
        few = statements()
        made = [self.ran(project=project, plan=steps(0, 1), at=now - 900 + number) for number in range(own.PROJECT_PLANS + 4)]
        found = [each['contextId'] for each in self.overview(project)['plans']]
        self.assertEqual(found, list(reversed(made))[:own.PROJECT_PLANS])
        self.assertNotIn(first, found)
        self.assertEqual((few, statements()), (3, 3))


class SpendingTests(OverviewCase):
    def spent(self, project, part='all'):
        return self.overview(project)['spending'][part]

    def test_what_the_runs_that_began_in_a_project_cost_for_thirty_days_and_in_all(self):
        one, two = (self.put(name=name)['id'] for name in ('One', 'Two'))
        now = time.time()
        self.ran(project=one, cost=1.0, at=now - 31 * DAY)
        self.assertEqual(self.overview(one), {'spending': {
            'days30': {'cost': 0, 'currency': 'USD', 'runs': 0, 'known': 0, 'unknown': 0, 'onPlan': 0},
            'all': {'cost': 1.0, 'currency': 'USD', 'runs': 1, 'known': 1, 'unknown': 0, 'onPlan': 0}}})
        session = self.ran(project=one, cost=0.5, at=now - 29 * DAY)
        self.ran(project=one, at=now - DAY)  # a host that gave no cost
        self.assertEqual(self.spent(one, 'days30'), {'cost': 0.5, 'currency': 'USD', 'runs': 2, 'known': 1, 'unknown': 1, 'onPlan': 0})
        self.assertEqual(self.spent(one), {'cost': 1.5, 'currency': 'USD', 'runs': 3, 'known': 2, 'unknown': 1, 'onPlan': 0})
        # Moved, the session leaves what it cost behind, and costs the other project from then on.
        self.move(session, two)
        self.assertEqual(self.overview(two), {})
        self.ran(session=session, cost=0.25)
        self.assertEqual((self.spent(one)['cost'], self.spent(two)['cost']), (1.5, 0.25))
        # Deleted, it takes its cost with it in both; a command's, removed from the activity, too.
        self.ran(project=two, kind='chat', origin='cli', cost=4.0, at=now - 5 * DAY)
        self.assertEqual(self.spent(two)['cost'], 4.25)
        self.engine.delete_session({'contextId': session})
        self.assertEqual((self.spent(one)['cost'], self.spent(two)['cost']), (1.0, 4.0))
        self.assertEqual(self.runtime.engine.sweep_activity(now + 1000 * DAY), 1)
        self.assertEqual(self.overview(two), {})


class WordsTests(unittest.TestCase):
    def test_what_is_known_what_is_not_and_what_has_no_price_are_told_apart(self):
        for figures, said in (
                ((0, 0, 0, 0), '$0.00'), ((0, 3, 0, 0), '$0.00'), ((1.23, 2, 0, 0), '$1.23'), ((1, 1, 0, 0), '$1.00'),
                ((0.1 + 0.2, 2, 0, 0), '$0.30'), ((12345.67, 9, 0, 0), '$12345.67'), ((0.0004, 1, 0, 0), '$0.0004'),
                ((1.23, 2, 4, 0), '$1.23, and 4 runs whose cost is not known'), ((0, 1, 1, 0), '$0.00, and 1 run whose cost is not known'),
                ((0, 0, 4, 0), 'Not known: its 4 runs gave no cost'), ((0, 0, 1, 0), 'Not known: its 1 run gave no cost'),
                ((0, 0, 0, 7), '7 runs on a ChatGPT plan, which have no price'),
                ((1.23, 1, 0, 1), '$1.23\n1 run on a ChatGPT plan, which has no price'),
                ((0, 0, 4, 7), 'Not known: its 4 runs gave no cost\n7 runs on a ChatGPT plan, which have no price')):
            with self.subTest(figures=figures):
                self.assertEqual(spending_words(dict(zip(('cost', 'known', 'unknown', 'onPlan'), figures))), said)


class RepositoryCase(UncommittedCase):
    def setUp(self):
        super().setUp()
        self.project = self.engine.put_project({'name': 'Heron', 'folder': self.work})['project']['id']

    def look(self, **more):
        return own.result('projects/repository', self.engine.project_repository({'id': self.project, **more}))

    def slow_git(self):
        """A program in git's place that answers nothing for as long as a test may take; the file it writes its process to."""
        pid, program = os.path.join(self.elsewhere, 'pid'), os.path.join(self.elsewhere, 'git')
        with open(program, 'w', encoding='utf-8') as stream:
            stream.write(f'#!/bin/sh\necho $$ >> {pid}\nexec sleep 60\n')
        os.chmod(program, 0o755)
        swap = patch.object(git_tool, 'program', return_value=program)
        swap.start()
        self.addCleanup(swap.stop)
        return pid

    def processes(self, pid):
        try:
            with open(pid, encoding='utf-8') as stream:
                return [int(line) for line in stream.read().split()]
        except FileNotFoundError:
            return []

    def assertEnded(self, process):
        def gone():
            try:
                with open(f'/proc/{process}/stat', encoding='utf-8') as stream:
                    return stream.read().rpartition(')')[2].split()[0] == 'Z'
            except OSError:
                return True
        until(gone, message='git goes on')

    def asked(self, **more):
        """The look asked for on a thread of its own; what it came to, once it has."""
        found: list = []

        def ask():
            try:
                found.append(self.look(**more))
            except Exception as error:
                found.append(error)
        threading.Thread(target=ask, daemon=True).start()
        return found


class RepositoryTests(RepositoryCase):
    def test_a_branch_a_head_on_none_and_the_files_not_committed(self):
        self.repository()
        self.assertEqual(self.look(), {'branch': 'main', 'head': 'main', 'files': 0, 'names': []})
        names = ['a b.txt', '<b>bold & more.txt', 'é.txt']
        for name in names:
            self.write(name, 'new')
        self.write('notes.txt', 'changed')
        found = self.look()
        self.assertEqual((found['files'], sorted(found['names'])), (4, sorted(['notes.txt', *names])))
        self.git('checkout', '-q', '--detach')
        found = self.look()
        self.assertEqual((found['branch'], found['head'], found['files']), (None, 'HEAD (no branch)', 4))
        for number in range(own.PROJECT_FILES):
            self.write(f'z{number}', 'new')
        found = self.look()
        self.assertEqual((found['files'], len(found['names'])), (own.PROJECT_FILES + 4, own.PROJECT_FILES))

    def test_what_the_tool_refuses_is_said_in_its_words(self):
        self.git('init', '-q')
        self.started.clear()
        self.assertIn('has no record of the repositories in', self.look()['refused'])
        self.assertEqual(self.started, [])
        self.engine.update_folder({'id': str(self.folder_id), 'repositories': 'rescan'})
        self.git('config', 'filter.lfs.clean', '/bin/false')
        self.assertIn('filter.lfs.clean', self.look()['refused'])
        self.engine.remove_folder({'id': str(self.folder_id)})
        self.started.clear()
        self.assertEqual(self.look()['refused'], f'The working folder {self.work} is not a granted folder, so the git tool does not work in it.')
        self.assertEqual(self.started, [])

    def test_nothing_is_started_where_there_is_nothing_to_look_at(self):
        self.started.clear()
        self.assertEqual(self.look(), {})  # no repository
        self.engine.put_project({'id': self.project, 'folder': None})
        self.assertEqual(self.look(), {})  # no folder
        gone = self.place('gone')
        self.engine.put_project({'id': self.project, 'folder': gone})
        os.rmdir(gone)
        self.assertEqual(self.look(), {})
        self.assertEqual(self.started, [])
        with self.assertRaises(ProjectNotFoundError):
            self.engine.project_repository({'id': 'gone'})

    def test_all_who_ask_at_once_have_one_look_that_ends_as_the_last_goes(self):
        self.repository()
        pid = self.slow_git()
        first, second = self.asked(searchId='one'), self.asked(searchId='two')
        until(lambda: self.processes(pid), message='git was not started')
        until(lambda: len(self.engine._searches) == 2)
        look, = self.engine._looks._under_way.values()
        until(lambda: look.waiting == 2)
        process, = self.processes(pid)
        self.assertEqual(self.engine.cancel_search({'searchId': 'one'}), {'canceled': True})
        until(lambda: first)
        self.assertIsInstance(first[0], KnowledgeRefusedError)
        self.assertFalse(look.is_cancelled())
        self.assertEqual((second, self.processes(pid)), ([], [process]))
        self.engine.cancel_search({'searchId': 'two'})
        until(lambda: second)
        self.assertEnded(process)
        self.assertEqual((self.engine._looks._under_way, self.engine._searches), ({}, {}))
        # Given up before it began, it starts none.
        self.engine.cancel_search({'searchId': 'three'})
        with self.assertRaises(KnowledgeRefusedError):
            self.look(searchId='three')
        self.assertEqual(self.processes(pid), [process])

    def test_a_look_that_takes_long_is_ended_at_the_time_a_command_has(self):
        self.repository()
        pid = self.slow_git()
        self.db.settings.set(COMMAND_SECONDS, 1)
        began = time.monotonic()
        self.assertTrue(self.look()['refused'])
        self.assertLess(time.monotonic() - began, WAIT)
        self.assertEnded(self.processes(pid)[0])

    def test_the_time_is_for_the_whole_look(self):
        def slow(cancel):
            while not cancel.is_cancelled():
                time.sleep(0.01)
            raise git_tool.ToolError('It was stopped.')
        with self.assertRaisesRegex(git_tool.ToolError, 'git status had not answered after 0.2 seconds, so it was ended.'):
            project_repository.Looks().ask('/a', slow, 0.2, git_tool._Stop())


EXCLUDED: dict = {}
engine_modes.over_socket(globals(), ProjectCase, EXCLUDED)


class WhoMayTests(DoorCase):
    """Over the socket alone."""

    def test_an_agent_s_own_command_reads_the_overview_and_no_repository_and_a_closed_connection_ends_its_look(self):
        window = self.client('window')
        temp = tempfile.TemporaryDirectory(prefix='tureen-overview-')
        self.addCleanup(temp.cleanup)
        project = window.put_project({'name': 'Heron', 'folder': os.path.realpath(temp.name)})['project']['id']
        self.marked = True
        marked = self.client('command')
        self.marked = False
        self.assertEqual(marked.project_overview({'id': project}), {})
        with self.assertRaises(ClientNotPermittedError):
            marked.project_repository({'id': project})
        self.assertEqual(self.client('command').project_repository({'id': project}), {})  # the person's terminal
        stopped = threading.Event()

        def standing(_folders, _seconds, cancel):
            until(cancel.is_cancelled)
            stopped.set()
            raise git_tool.ToolError('It was stopped.')
        tool = self.runtime.context.tools.get('git')
        with patch.object(tool, 'repository_at', return_value=True), patch.object(tool, 'standing', side_effect=standing):
            asking = threading.Thread(target=lambda: self._quietly(window, project), daemon=True)
            asking.start()
            until(lambda: self.runtime.engine._looks._under_way)
            window.close()
            self.assertTrue(stopped.wait(WAIT))
            asking.join(WAIT)

    @staticmethod
    def _quietly(window, project):
        try:
            window.project_repository({'id': project, 'searchId': 'one'})
        except Exception:
            pass
