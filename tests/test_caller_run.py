"""The run a marked connection works for (step 25, WP-473): told by the process it descends from, which the daemon started
for that run, and told for none wherever that is not certain. The commands are run through `tools.runner`, by `socket_daemon`
in a process of its own; every process ends by itself, or is ended by its own number at its deadline. And what such a connection
is told of a project's plans by it, beside a window and the person's own command.
"""
import ast
import os
import shutil
import signal
import sys
import tempfile
import types
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

import test_agent_subagents
import test_os_shell
import test_socket
from engine_kind import WAIT, Gate, until
from src import project_words
from src.agent import presets, subagents
from src.agent.request import send_params as agent_params
from src.engine import names, own, peer, reaper
from src.engine import records as rec
from src.engine.calls import EngineService
from src.engine.client import EngineClient
from src.engine.connection import Connection, hello
from src.engine.errors import ClientNotPermittedError, EngineError, ProjectPlanNotFoundError
from src.engine.server import Server
from src.tools import runner
from test_agent_subagents import TARGET, recipe_doc, spawn, spawn_recipe, wait
from test_chat_run import answering, done, piece
from test_engine import EngineCase, finishing, user
from test_os_shell import shell

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'src'
# Ends by itself: a child for the tests that only look at one.
SLEEPS = [sys.executable, '-c', 'import signal, time; signal.alarm(60); time.sleep(50)']


class CommandTests(unittest.TestCase):
    """A command, and what it starts, asks the daemon that started it."""

    def setUp(self):
        self.daemon = test_socket.Daemon(self)
        self.client = Connection.open(self.daemon.path, hello('test', '0', 'window'))
        self.addCleanup(self.client.close)
        self.pid = self.client.call('test/state', {}, WAIT)['pid']

    def who(self, command='PROBE', run=('r1', True), mode='who'):
        return self.client.call('test/run', {'command': command, 'run': run, 'mode': mode}, WAIT * 3)

    def test_a_command_and_all_it_started_lead_to_its_run_and_what_it_says_of_itself_to_nothing(self):
        for command, parent in (('exec PROBE', True), ('PROBE; true', False), ("sh -c 'sh -c \"PROBE; true\"; true'; true", False),
                                ('TUREEN_RUN=r2 TUREEN_TASK=r2 PROBE; true', False)):
            with self.subTest(command=command):
                found = self.who(command)
                self.assertEqual((found['marked'], found['run'], found['given_plans']), (True, 'r1', True))
                self.assertEqual(found['ppid'] == self.pid, parent)
        # The daemon's own word alone: a connection that names a run is no connection.
        with self.assertRaises(EngineError):
            Connection.open(self.daemon.path, {**hello('test', '0', 'command'), 'run': 'r1'})
        self.assertEqual([self.client.call('test/who', {}, WAIT)[name] for name in ('run', 'given_plans')], [None, False])

    def test_two_commands_at_once_of_one_run_keep_each_what_it_was_started_for(self):
        gates = [os.path.join(self.daemon.folder, name) for name in ('one', 'two')]

        def both(number):  # its probe asks while the other's command runs, and it stays until the other has asked
            mine, other = gates[number], gates[1 - number]
            waits = 'i=0; until [ -e {0} ] || [ $i -gt 200 ]; do sleep 0.1; i=$((i+1)); done; '
            return self.who(f'touch {mine}; {waits.format(other)}PROBE; touch {mine}.done; {waits.format(other + ".done")}true', ('r1', not number))
        with ThreadPoolExecutor(2) as pool:
            found = list(pool.map(both, (0, 1)))
        self.assertEqual([(each['marked'], each['run'], each['given_plans']) for each in found], [(True, 'r1', True), (True, 'r1', False)])

    def test_one_that_left_its_parents_and_one_started_for_no_run_are_marked_and_lead_to_none(self):
        alone = self.who('PROBE; sleep 1', mode='who-alone')
        self.assertEqual((alone['ppid'], alone['marked'], alone['run'], alone['given_plans']), (self.pid, True, None, False))
        none = self.who(run=None)
        self.assertEqual((none['marked'], none['run'], none['given_plans']), (True, None, False))


R1, R2 = peer.ForRun('r1', True), peer.ForRun('r2')


class ChildTests(unittest.TestCase):
    """`reaper.run_of`: of one process, and while it lives."""

    def child(self, for_run, args=SLEEPS):
        made = reaper.spawn(args, for_run, stdin=reaper.DEVNULL, stdout=reaper.DEVNULL, stderr=reaper.DEVNULL)
        self.addCleanup(reaper.end, made, (0.0, 2.0), 2.0)
        return made

    def test_a_child_has_its_run_while_it_lives_and_no_other_process_has_one(self):
        one, two, none = self.child(R1), self.child(R2), self.child(None)
        self.assertEqual([reaper.run_of(each.pid) for each in (one, two, none)], [R1, R2, None])
        self.assertEqual([reaper.run_of(pid) for pid in (os.getpid(), os.getppid(), 1, 0, -1)], [None] * 5)
        os.kill(one.pid, signal.SIGTERM)
        until(lambda: reaper.run_of(one.pid) is None)  # before anyone waited for it: its number is its own still
        self.assertIn(one.pid, reaper._owned)
        self.assertEqual(reaper.wait(one, WAIT), -signal.SIGTERM)
        self.assertNotIn(one.pid, reaper._owned)
        self.assertEqual(reaper.run_of(two.pid), R2)

    def test_a_number_used_again_leads_to_no_run_and_a_child_let_go_late_takes_nothing_from_the_next(self):
        ended = self.child(R1, [sys.executable, '-c', 'pass'])
        ended.wait(WAIT)  # waited for, and not let go yet: what another thread may find between the two
        self.assertIn(ended.pid, reaper._owned)
        self.assertIsNone(reaper.run_of(ended.pid))
        # The number of a child that runs, held by the one before it, which is let go now.
        later = self.child(R2)
        reaper.disown(types.SimpleNamespace(pid=later.pid))
        self.assertEqual(reaper.run_of(later.pid), R2)
        # As an orphan that took the number would be found: the note is the ended child's, and the number another's.
        with mock.patch.dict(reaper._owned, {later.pid: reaper._owned[ended.pid]}):
            self.assertIsNone(reaper.run_of(later.pid))

    def test_a_child_no_pidfd_can_be_had_of_is_started_for_none(self):
        with mock.patch.object(reaper.os, 'pidfd_open', side_effect=OSError('none left')):
            made = self.child(R1)
        self.assertIsNone(reaper.run_of(made.pid))

    def test_one_that_takes_the_number_of_another_not_let_go_yet_closes_what_was_held_of_that(self):
        made = self.child(R1)
        before = reaper._owned[made.pid].pidfd
        reaper.own(made, R2)
        with self.assertRaises(OSError):
            os.fstat(before)
        self.assertEqual(reaper.run_of(made.pid), R2)
        reaper.own(made)  # for none now
        self.assertEqual((reaper.run_of(made.pid), reaper._owned[made.pid].pidfd), (None, None))

    def test_a_command_kept_running_keeps_what_it_was_started_with(self):
        work = tempfile.mkdtemp(prefix='tr')
        self.addCleanup(shutil.rmtree, work, True)
        kept: list = []
        ran = runner.run('i=0; while [ $i -lt 300 ]; do sleep 0.1; i=$((i+1)); done', work, seconds=0.3, life=WAIT,
                         keep=lambda running: kept.append(running) or 'c1', for_run=R1)
        running, = kept
        self.addCleanup(running.done.wait, WAIT)
        self.addCleanup(running.ask_stop)
        self.assertEqual((ran.running, reaper.run_of(running.child.pid)), (True, R1))  # its call has returned
        running.ask_stop()
        self.assertTrue(running.done.wait(WAIT))
        self.assertIsNone(reaper.run_of(running.child.pid))


class WalkTests(unittest.TestCase):
    """`peer.run_of_peer`, its parents made up: 500 connected, and 7 is the daemon."""

    def walk(self, *walks, named=True, pidfd=True, pid=500):
        """The run found where the first walk finds the first of `walks` and the next the second, each a process's parents."""
        given, asked = list(walks), []

        class Sock:
            def getsockopt(self, _level, _option, _size):
                if not pidfd:
                    raise OSError(92, 'Protocol not available')
                return os.open(os.devnull, os.O_RDONLY).to_bytes(4, sys.byteorder)

        def parent(number):
            if number == pid:
                asked.append(given.pop(0) if len(given) > 1 else given[0])
            found = asked[-1][number]
            if found is None:
                raise OSError('unreadable')
            return found
        with mock.patch.object(peer, 'peer_of', return_value=peer.Peer(pid, os.getuid(), os.getgid())), \
                mock.patch.object(peer, '_pidfd_names', return_value=named), mock.patch.object(peer, '_parent', side_effect=parent):
            return peer.run_of_peer(Sock(), {400: R1, 401: R2}.get, ancestor=7)

    def test_the_child_its_parents_lead_through_says_the_run(self):
        self.assertEqual(self.walk({500: 450, 450: 400, 400: 7}), R1)
        self.assertEqual(self.walk({500: 401, 401: 7}), R2)
        self.assertEqual(self.walk({400: 7}, pid=400), R1)  # the command itself

    def test_every_doubt_leads_to_none(self):
        chain = {500: 400, 400: 7}
        for name, given in (('an orphan', dict(walks=[{500: 7}])), ('another child of ours', dict(walks=[{500: 402, 402: 7}])),
                            ('a run further down, of another parent', dict(walks=[{500: 400, 400: 402, 402: 7}])),
                            ('no descendant', dict(walks=[{500: 400, 400: 1}])), ('ourselves', dict(walks=[{}], pid=7)),
                            ('outside our namespace', dict(walks=[{}], pid=0)),
                            ('a status that cannot be read', dict(walks=[{500: 400, 400: None}])),
                            ('the peer\'s own', dict(walks=[{500: None}])),
                            ('other parents the second time', dict(walks=[chain, {500: 401, 401: 7}])),
                            ('none the second time', dict(walks=[chain, {500: 7}])),
                            ('unreadable the second time', dict(walks=[chain, {500: None}])),
                            ('a peer that ended', dict(walks=[chain], named=False)),
                            ('a kernel that gives no pidfd of it', dict(walks=[chain], pidfd=False))):
            with self.subTest(name):
                self.assertIsNone(self.walk(*given.pop('walks'), **given))
        with mock.patch.object(peer, 'MOST_PARENTS', 2):
            self.assertIsNone(self.walk({500: 450, 450: 400, 400: 7}))


class NamedTests(unittest.TestCase):
    def test_the_shell_tool_alone_starts_a_child_for_a_run(self):
        """An outside server, which serves every run, the git tool, a check and the diagrams' helper name none."""
        named = []
        for path in SRC.rglob('*.py'):
            for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name) \
                        and (node.func.value.id, node.func.attr) in (('reaper', 'spawn'), ('runner', 'run')):
                    given = len(node.args) > (1 if node.func.attr == 'spawn' else 2) or any(each.arg == 'for_run' for each in node.keywords)
                    named.append((path.relative_to(SRC).as_posix(), given))
        self.assertEqual({path for path, given in named if given}, {'tools/runner.py', 'tools/os_shell.py'})
        self.assertLessEqual({'mcp/client.py', 'tools/git.py', 'diagrams/renderer.py'}, {path for path, given in named if not given})


class ReadingTests(EngineCase):
    """Who is told what of which plans. That a connection is marked, and its run, are given here as the tests above show them found."""

    def setUp(self):
        super().setUp()
        folder = tempfile.mkdtemp(prefix='td')
        self.addCleanup(shutil.rmtree, folder, True)
        self.path = os.path.join(folder, 's')
        self.as_found = (False, None)  # whether the next connection is marked, and its run
        patcher = mock.patch.object(peer, 'run_of_peer', side_effect=lambda _sock, _run_of: self.as_found[1])
        patcher.start()
        self.addCleanup(patcher.stop)
        server = Server(self.path, EngineService(self.engine, f'unix:{self.path}', '0.0-test'), marks=lambda _sock: self.as_found[0],
                        run_of=reaper.run_of).start()
        self.addCleanup(server.stop)
        self.heron, self.other = (self.engine.put_project({'name': name})['project']['id'] for name in ('Heron', 'Other'))
        self.plan, self.others = (self.make(project, name) for project, name in ((self.heron, 'Mine'), (self.other, 'Secret stork')))

    def make(self, project_id, name):
        plan_id = self.engine.put_project_plan({'projectId': project_id, 'name': name})['plan']['id']
        self.engine.write_plan_version({'id': plan_id, 'text': f'# {name}\n\nThe words of it.\n', 'from': None})
        self.engine.change_plan_tasks({'id': plan_id, 'changes': [{'text': 'One'}]})
        return plan_id

    def client(self, kind='command', run=None, marked=None, given=True):
        """A connection of this kind; of a program Tureen started for `run` where that is given, or `marked` alone is. `given`: whether the agent of the run that had
        it started is given plans."""
        self.as_found = (run is not None if marked is None else marked, peer.ForRun(run, given) if run is not None else None)
        made = EngineClient(Connection.open(self.path, hello('test', '0', kind)), profile=names.CLIENT_KINDS[kind])
        self.addCleanup(made.close)
        self.as_found = (False, None)
        return made

    def ran(self, project_id):
        """A run of the scripted kind that began in the project and has ended, by its id."""
        context_id = str(uuid.uuid4())
        self.kinds['agent'].script(context_id, [[finishing]])
        message = {**user('Go', context_id), **({'metadata': rec.start_metadata(project_id=project_id)} if project_id is not None else {})}
        task = self.engine.send(rec.send_params(message, {'kind': 'agent', 'target': rec.target('a41d', 'one'), 'tools': ['shell', 'project_plans']}))
        self.reach(task['id'], rec.COMPLETED)
        return task['id']

    def reads(self, client, project_id, plan_id):
        """Each of the three calls, by the client."""
        return (lambda: client.list_project_plans({'projectId': project_id, 'overview': True}), lambda: client.get_project_plan({'id': plan_id}),
                lambda: client.project_plan_version({'id': plan_id}))

    def refused(self, call, reason):
        with self.assertRaises(ClientNotPermittedError) as caught:
            call()
        self.assertEqual(caught.exception.data, {'reason': reason})
        for words in (self.plan, self.others, 'Mine', 'Secret', 'plan:', '1'):
            self.assertNotIn(words, caught.exception.message)
        return caught.exception.message

    def test_a_person_reads_every_project_s_and_an_agent_s_command_those_its_run_began_in(self):
        run = self.ran(self.heron)
        for name, client, mine, others in (('window', self.client('window'), True, True), ('terminal', self.client(), True, True),
                                           ('command of a run', self.client(run=run), True, False), ('one that says it is a window', self.client('window', run), True, False)):
            with self.subTest(name):
                listed, plan, version = (call() for call in self.reads(client, self.heron, self.plan)) if mine else ()
                self.assertEqual(([each['name'] for each in listed['plans']], plan['name'], version['text']), (['Mine'], 'Mine', '# Mine\n\nThe words of it.\n'))
                for call in self.reads(client, self.other, self.others):
                    if others:
                        call()
                    else:
                        self.assertEqual(self.refused(call, names.PLANS_ELSEWHERE),
                                         'This command was started by an agent of another project, and may read the plans of its own project alone.')
        # Its own project's list is the only place where a plan of another is asked for and told to be none.
        marked = self.client(run=run)
        self.assertIsNone(marked.list_project_plans({'projectId': self.heron, 'task': {'planId': self.others, 'number': 1}})['task'])
        for call in self.reads(marked, self.heron, 'gone')[1:]:
            with self.assertRaises(ProjectPlanNotFoundError):
                call()
        self.refused(lambda: marked.list_project_plans({'projectId': 'gone'}), names.PLANS_ELSEWHERE)  # of no project but its own

    def test_a_command_of_no_run_known_or_of_one_that_is_given_no_plans_is_told_of_none(self):
        deleted = self.ran(self.heron)
        self.engine.delete_session({'contextId': self.db.runs.get_run(deleted)['session_id']})
        gone = self.engine.put_project({'name': 'Gone'})['project']['id']
        # Each: the run, whether its agent is given plans, and why it may read none.
        cases = {'none is known': (None, False, names.PLANS_UNTOLD), 'a run that is not there': ('r1', True, names.PLANS_UNTOLD), 'one deleted since': (deleted, True, names.PLANS_UNTOLD),
                 'in no project': (self.ran(None), True, names.PLANS_NOT_GIVEN), 'its agent is given none': (self.ran(self.heron), False, names.PLANS_NOT_GIVEN),
                 'its project deleted since': (self.ran(gone), True, names.PLANS_NOT_GIVEN)}
        self.assertEqual(self.engine.delete_project({'id': gone}), {'deleted': True})
        words = {names.PLANS_UNTOLD: 'This command was started by Tureen, and it cannot be told for which agent, so it may read no plans.',
                 names.PLANS_NOT_GIVEN: 'This command was started by an agent that is not given the plans of a project, so it may read none.'}
        for name, (run, given, reason) in cases.items():
            client = self.client(run=run, marked=True, given=given)
            with self.subTest(name):
                # The same of every plan and project, of one there is not as well.
                for project, plan in ((self.heron, self.plan), (self.other, self.others), (gone, 'gone')):
                    self.assertEqual({self.refused(call, reason) for call in self.reads(client, project, plan)}, {words[reason]})

    def test_a_session_moved_while_its_command_runs_leaves_the_command_its_run_s_project(self):
        run = self.ran(self.heron)
        before = self.client(run=run)
        self.engine.update_session({'contextId': self.db.runs.get_run(run)['session_id'], 'projectId': self.other})
        for client in (before, self.client(run=run)):
            self.assertEqual([call()['name'] for call in self.reads(client, self.heron, self.plan)[1:2]], ['Mine'])
            for call in self.reads(client, self.other, self.others):
                self.refused(call, names.PLANS_ELSEWHERE)

    def test_a_command_s_plan_has_none_of_what_is_a_person_s_and_nothing_is_written_as_it_is_read(self):
        engine, run = self.engine, self.ran(self.heron)
        comments = engine.change_plan_comments({'id': self.plan, 'add': [{'version': 1, 'quote': 'words', 'heading': '', 'text': 'Why?', 'diagram': False, 'named': False}]})
        self.assertEqual(len(comments['comments']), 1)
        engine.keep_plan_text({'id': self.plan, 'text': 'A text of mine', 'from': 1, 'revision': None})
        marked, person = self.client(run=run), self.client()
        with mock.patch.object(engine, 'write', side_effect=AssertionError('written')), \
                mock.patch.object(engine.project_comment_store, 'all', side_effect=AssertionError('looked at')), \
                mock.patch.object(engine.project_text_store, 'about', side_effect=AssertionError('looked at')), \
                mock.patch.object(engine.plan_work_store, 'workers', side_effect=AssertionError('looked at')), \
                mock.patch.object(engine, '_note_share', side_effect=AssertionError('looked at')):
            listed, plan, _version = (call() for call in self.reads(marked, self.heron, self.plan))
        whole = person.get_project_plan({'id': self.plan})
        self.assertEqual(set(whole) - set(plan), set(own.PLAN_FOR_A_PERSON))
        self.assertEqual(plan, {name: value for name, value in whole.items() if name in plan})
        self.assertEqual((len(whole['comments']), whole['unsaved']['from']), (1, 1))
        row, = person.list_project_plans({'projectId': self.heron, 'overview': True})['plans']
        self.assertEqual(listed['plans'], [{name: value for name, value in row.items() if name != 'workers'}])
        for client in (marked, person):
            own.result('projectPlans/get', client.get_project_plan({'id': self.plan}))

    def test_a_task_says_whose_it_is_to_a_command_as_to_a_person(self):
        context_id, gate = str(uuid.uuid4()), Gate()
        self.kinds['agent'].script(context_id, [[gate, finishing]])
        message = {**user('Go', context_id), 'metadata': rec.start_metadata(project_id=self.heron)}
        task = self.engine.send(rec.send_params(message, {'kind': 'agent', 'target': rec.target('a41d', 'one'), 'tools': ['shell', 'project_plans']}))
        gate.wait_reached()
        self.addCleanup(gate.open)
        self.db.project_tasks.change(self.plan, [{'number': 1, 'status': 'in_progress'}], 'agent', context_id, task['id'])
        marked, person = self.client(run=task['id']), self.client()
        found, = marked.get_project_plan({'id': self.plan})['tasks']
        self.assertEqual((found['holder']['taskId'], found['holder']['contextId'], found['holder']['state'], found['contextId'], found['marked']['by'], found['marked']['contextId']),
                         (task['id'], context_id, 'working', context_id, 'agent', context_id))
        self.assertEqual([found], person.get_project_plan({'id': self.plan})['tasks'])
        following, = marked.list_project_plans({'projectId': self.heron, 'overview': True})['plans'][0]['next']
        self.assertEqual(following['holder'], found['holder'])
        gate.open()
        self.reach(task['id'], rec.COMPLETED)


class AgentTests(test_agent_subagents.RecipeFolderCase):
    """Whether the agent that asked for a command is given the plans, which is told of it beside its run: as that agent itself is told of them."""

    @staticmethod
    def echo(name):
        return {'function': {'name': 'shell', 'arguments': {'command': f'echo {name}'}}}

    def setUp(self):
        super().setUp()
        self.db.rules.add('command', prefix=['echo'])
        self.project = self.engine.put_project({'name': 'Heron'})['project']['id']
        self.engine.put_project_plan({'projectId': self.project, 'name': 'Mine'})
        self.ran_for: dict = {}  # each command's run, by its line
        real = runner.run

        def run(command, *given, **more):
            if more.get('argv') is None:
                self.ran_for[command] = more.get('for_run')
            return real(command, *given, **more)
        self.enterContext(mock.patch.object(runner, 'run', side_effect=run))

    def run_in(self, project, *replies, tools):
        """A run of these replies, ended, and whether its first request was told of the plan."""
        self.script += [answering(*chunks) for chunks in replies]
        before = len(self.calls)
        task = self.sent(agent_params('Do it.', TARGET, tools=tools, folder=self.work, agent_recipes=self.chosen or None, project_id=project))
        self.assertEqual(self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)['status']['state'], rec.COMPLETED)
        return task['id'], self.told(self.calls[before])

    @staticmethod
    def told(request):
        return project_words.PLANS_WORDS in request['messages'][0]['content']

    def test_by_the_run_it_is_the_first_agent_of(self):
        on = ['shell', 'project_plans']
        for name, project, tools, given in (('on', self.project, on, True), ('off', self.project, ['shell'], False), ('no project', None, on, False)):
            with self.subTest(name):
                run, told = self.run_in(project, [piece(calls=[self.echo(name.split()[0])]), done()], [piece('Done.'), done()], tools=tools)
                self.assertEqual((self.ran_for[f'echo {name.split()[0]}'], told), (peer.ForRun(run, given), given))
        record = {'kind': 'agent', 'tools': on}
        self.assertTrue(presets.given_plans(on, record, 'tab'))
        for names_on, other, profile in ((['shell'], record, 'tab'), (on, {**record, 'kind': 'recipe'}, 'tab'), (on, {**record, 'kind': 'chat'}, 'tab'), (on, record, 'mcp'),
                                         (on, {**record, 'startedFor': {'client': 'a', 'agent': 'b'}}, 'tab')):
            with self.subTest(names=names_on, record=other, profile=profile):
                self.assertFalse(presets.given_plans(names_on, other, profile))

    def test_a_sub_agent_s_and_a_recipe_s_as_one_go_by_their_own_tools_beside_their_agent_s(self):
        for name, more in (('Narrow', {'tools': ['shell']}), ('Wide', {})):
            self.chosen.append(self.keep(recipe_doc(name, prompt=f'{name} it.', preset='agent', variables=[], **more))['id'])
        children = {'a': spawn('Without.', tools=['shell'], name='a'), 'b': spawn('With.', name='b'), 'r': spawn_recipe('Narrow', name='r'), 's': spawn_recipe('Wide', name='s')}
        tasks = {'a': 'Without.', 'b': 'With.', 'r': 'Narrow it.', 's': 'Wide it.'}
        for name, task in tasks.items():
            self.child(task, answering(piece(calls=[self.echo(name)]), done()), answering(piece('Done.'), done()))
        last = children.pop('s')  # as many as may work at once, beside their agent, and then one more
        replies = ([*children.values()], [self.echo('main')], [wait(*children, seconds=30)], [last], [wait('s', seconds=30)])
        run, told = self.run_in(self.project, *([piece(calls=calls), done()] for calls in replies), [piece('Done.'), done()], tools=['shell', 'project_plans', *subagents.NAMES])
        given = {'main': True, 'a': False, 'b': True, 'r': False, 's': False}  # a recipe is given none, whatever it leaves to its agent
        self.assertEqual(self.ran_for, {f'echo {name}': peer.ForRun(run, plans) for name, plans in given.items()})
        self.assertEqual({'main': told, **{name: self.told(self.asked[task][0]) for name, task in tasks.items()}}, given)
        for task in tasks.values():  # none has the tools to start one of its own
            self.assertFalse(set(subagents.NAMES) & set(self.offered(self.asked[task][0])))

    def test_what_an_agent_is_told_and_what_is_said_of_its_commands_are_one_answer(self):
        for answer in (True, False):
            with mock.patch.object(presets, 'given_plans', return_value=answer), self.subTest(answer=answer):
                run, told = self.run_in(self.project, [piece(calls=[self.echo('one')]), done()], [piece('Done.'), done()], tools=['shell', 'project_plans'])
                self.assertEqual((self.ran_for['echo one'], told), (peer.ForRun(run, answer), answer))


class ShellTests(test_os_shell.ShellCase):
    """All of it at once: a command of the shell tool's, run without the sandbox, asks the daemon's socket for the plans of two projects."""
    ASK = """import sys
sys.path[:0] = [{root!r}]
from src.engine.connection import Connection, hello
from src.engine.errors import EngineError
connection = Connection.open(sys.argv[1], hello('asks', '0', 'command'))
for project in sys.argv[2:]:
    try:
        print([plan['name'] for plan in connection.call('projectPlans/list', {{'projectId': project}}, 10)['plans']])
    except EngineError as error:
        print(error.data['reason'])
connection.close()
"""

    def tools(self):
        return self.runtime.context.tools.tool_set(['shell', 'project_plans'])

    def test_an_agent_s_command_reads_its_project_s_plans_also_once_its_session_was_moved(self):
        self.mode(test_os_shell.BY_RULE)
        path = os.path.join(self.place('runtime'), 's')
        os.chmod(os.path.dirname(path), 0o700)
        server = Server(path, EngineService(self.engine, f'unix:{path}', '0.0-test'), run_of=reaper.run_of).start()
        self.addCleanup(server.stop)
        projects = [self.engine.put_project({'name': name})['project']['id'] for name in ('Heron', 'Stork')]
        for project, name in zip(projects, ('Mine', 'Theirs')):
            self.engine.put_project_plan({'projectId': project, 'name': name})
        ask = f'{sys.executable} {self.write("ask.py", self.ASK.format(root=str(ROOT)))} {path} {" ".join(projects)}'
        self.write('ask.sh', f'{ask}\ntouch begun\ni=0\nuntil [ -e moved ] || [ $i -gt 100 ]; do sleep 0.1; i=$((i+1)); done\n{ask}\n')
        self.db.rules.add('command', prefix=['sh', 'ask.sh'])
        context_id = str(uuid.uuid4())
        self.kinds['agent'].script(context_id, [[self.calling([shell('sh ask.sh')])]])
        message = {**user('Go', context_id), 'metadata': rec.start_metadata(project_id=projects[0])}
        task = self.engine.send(rec.send_params(message, {**self.record(), 'tools': ['shell', 'project_plans']}))
        until(lambda: os.path.exists(os.path.join(self.work, 'begun')), WAIT)
        self.engine.update_session({'contextId': context_id, 'projectId': projects[1]})
        self.write('moved', '')
        self.reach(task['id'], rec.COMPLETED)
        found, = self.settled[-1]
        self.assertEqual(found.content.splitlines()[2:6], ["['Mine']", names.PLANS_ELSEWHERE] * 2, found.content)


if __name__ == '__main__':
    unittest.main()
