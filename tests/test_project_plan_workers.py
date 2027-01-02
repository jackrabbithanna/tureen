"""Who is at work on a project's plan and by which version, as `projectPlans/get` says it (step 25, WP-469), in both forms of the engine (`engine_modes`): each session with its state, what
it is there for and the version its run goes by; how the run that held a task in progress last ended; which tasks changed since the approval; how much room a note has, with no host asked; and
what the windows are told, once each and no more. One test has two agents with a scripted model. No host and no display; every wait has a deadline."""
import threading
import unittest
import uuid
from unittest.mock import patch

import engine_modes
from engine_kind import WAIT, Deaf, Gate, returns, until
from src import plan_work_store
from src.agent import context as contexts
from src.agent.request import send_params
from src.context import HOST
from src.engine import engine as engine_module
from src.engine import events as ev
from src.engine import own
from src.engine import records as rec
from src.engine.errors import ProjectPlanRefusedError
from src.engine.project_plans import LEARNED_MODELS
from src.engine.run import Fail
from src.plan_work_store import PlanWorkDatabase
from src.project_plan_store import ProjectPlanDatabase
from src.project_task_store import AGENT, DONE, IN_PROGRESS, PENDING
from src.services import ModelCatalog
from src.settings_registry import DEFAULT_MODEL, MAX_RESULT, RESULT_SHARE
from src.tools.types import PLAN_GIVEN, PROJECT_PLANS
from test_agent_stuck import gated
from test_agent_summary import reading, summary
from test_chat_run import call, done, piece
from test_engine import asking, finishing
from test_project_calls import CHAT
from test_project_defaults import built_in, document
from test_project_note_sent import NoteCase
from test_project_plan_changes import END, TEXT as RELEASE, see, write
from test_task_holds import HoldCase

WHOLE = '# Plan\n\n## Store\n\nTables.\n\n## Calls\n\nCalls. See [the other](plan:2).\n'


def read(plan_id, *versions):
    """A call for each of these versions that says it gave it."""
    def action(context):
        parent = context.new_id()
        context.emit(ev.text_message_start(parent))
        context.emit(ev.text_message_content(parent, 'Reading.'))
        context.emit(ev.text_message_end(parent))
        for version in versions:
            given = {'plan': plan_id, 'project': 'p', 'version': version}
            context.tool_result(context.tool_call(PROJECT_PLANS, {}, parent=parent), 'The store.', metadata=ev.tureen_metadata(facts={PLAN_GIVEN: given}))
    return action


def note(plan_id, version, name=ev.PROJECT_NOTE):
    """The note of a plan, as an agent is given it before its first request, or the news of it (`ev.PROJECT_NEWS`) before a later one."""
    def action(context):
        context.emit(ev.custom(name, {'planId': plan_id, 'content': 'The plan.', PLAN_GIVEN: {'plan': plan_id, 'project': 'p', 'version': version}}))
    return action


def reply(limit):
    """A reply whose host said that its model is loaded with so much."""
    def action(context):
        parent = context.new_id()
        context.emit(ev.text_message_start(parent))
        context.emit(ev.text_message_content(parent, 'Done.'))
        context.emit(ev.text_message_end(parent, metadata=ev.tureen_metadata(context={'limit': limit, 'source': HOST})))
    return action


class WorkerCase(HoldCase):
    def setUp(self):
        super().setUp()
        self.two = self.plan(self.project, 'Two')

    def workers(self, plan_id=None):
        return self.get(plan_id or self.one)['workers']

    def worker(self, context_id, plan_id=None):
        return next((each for each in self.workers(plan_id) if each['contextId'] == context_id), None)

    def version(self, context_id, plan_id=None):
        return self.worker(context_id, plan_id)['version']

    def at_gate(self, context_id, *actions, then=finishing):
        """A run at work in the session that has made these and waits; what lets it end as `then` has it."""
        gate = Gate()
        run = self.begin_in(context_id, [*actions, gate, then], [finishing])
        gate.wait_reached()
        return run, gate

    def telling(self, notices):
        """The plans each notice named that was told until now and that this has not given yet."""
        self.engine.write(lambda: None)  # what a run's change of state tells is told on the writer, after it can be read
        fence = {'method': own.SETTINGS_CHANGED, 'params': {'keys': [f'test.fence.{uuid.uuid4()}']}}
        self.engine._changed(fence['method'], fence['params'])
        until(lambda: fence in notices, WAIT)
        at = notices.index(fence)
        told = self.told(notices[:at])
        del notices[:at + 1]
        self.assertEqual({each['projectId'] for each in told} - {self.project}, set())
        return [each['planIds'] for each in told]


class WorkersTests(WorkerCase):
    def test_each_session_says_its_state_and_what_it_is_there_for_those_at_work_first(self):
        idle, chat = self.on(3, 'review'), str(uuid.uuid4())
        self.db.runs.create_session(chat, 'chat', '<b>A & b</b>')
        self.update(chat, projectId=self.project, planId=self.one)
        works, asks, pauses, whole = self.on(1), self.on(2, 'review'), self.on(2), self.on()
        runs = {works: self.at_gate(works)[0], whole: self.at_gate(whole)[0]}
        for context_id, reason in ((asks, 'question'), (pauses, ev.PAUSED)):
            runs[context_id] = self.begin_in(context_id, [asking((reason, 'Which?'))])
            self.reach(runs[context_id], rec.INPUT_REQUIRED)
        found = self.get(self.one)
        self.assertEqual({each['contextId']: each for each in found['workers']}, {
            context_id: {'contextId': context_id, 'title': '<b>A & b</b>' if context_id == chat else 'A', 'state': state, 'for': purpose, 'task': task, 'taskId': runs.get(context_id),
                         'version': None, 'takesMessage': state == 'working'}
            for context_id, state, purpose, task in ((works, 'working', 'task', 1), (whole, 'working', 'plan', None), (asks, 'waiting', 'review', 2), (pauses, 'paused', 'task', 2),
                                                     (idle, None, 'review', 3), (chat, None, 'plan', None))})
        self.assertEqual(([each['contextId'] in runs for each in found['workers']], found['workersMore'], found['sessions']), ([True] * 4 + [False] * 2, 0, 6))
        self.assertEqual([{'workers', 'workersMore', 'noteShare'} & set(each) for each in self.call('list_project_plans', {'projectId': self.project})['plans']], [set(), set()])
        self.assertEqual((self.workers(self.two), self.get(self.two)['workersMore']), ([], 0))

    def test_one_in_the_queue_and_the_last_changed_of_those_not_at_work_first(self):
        first, second = self.on(2), self.on(3)
        run, context_id, go = self.queued()
        self.assertEqual(self.worker(context_id), {'contextId': context_id, 'title': 'A', 'state': 'queued', 'for': 'task', 'task': 1, 'taskId': run, 'version': None,
                                                   'takesMessage': False})
        self.assertEqual([each['contextId'] for each in self.workers()], [context_id, second, first])
        go()
        self.reach(run, rec.COMPLETED)
        self.update(first, title='B')
        self.assertEqual({each['contextId']: (each['state'], each['taskId']) for each in self.workers()}, {context_id: ('finished', None), second: (None, None), first: (None, None)})

    def test_a_session_set_to_another_plan_is_of_both_while_its_run_holds_a_task_of_this_one(self):
        context_id = self.on(1)
        run, gate = self.at_gate(context_id, read(self.one, 1))
        self.update(context_id, planId=self.two)
        self.assertEqual(self.worker(context_id), {'contextId': context_id, 'title': 'A', 'state': 'working', 'for': 'task', 'task': 1, 'taskId': run, 'version': 1, 'takesMessage': True})
        self.assertEqual(self.worker(context_id, self.two), {'contextId': context_id, 'title': 'A', 'state': 'working', 'for': 'plan', 'task': None, 'taskId': None, 'version': None,
                                                             'takesMessage': False})
        gate.open()
        self.reach(run, rec.COMPLETED)
        self.assertEqual((self.workers(), self.worker(context_id, self.two)['state']), ([], 'finished'))

    def test_a_run_on_another_plan_that_took_a_task_of_this_one_is_there_for_that_task(self):
        self.call('change_plan_tasks', {'id': self.two, 'changes': [{'text': 'Other'}, {'text': 'More'}]})
        context_id = self.on(1)
        run, gate = self.at_gate(context_id, read(self.one, 1), read(self.two, 4))
        self.assertEqual(self.workers(self.two), [])
        self.engine.write(lambda: self.db.project_tasks.change(self.two, [{'number': 2, 'status': IN_PROGRESS}], AGENT, context_id, run))
        self.assertEqual([self.worker(context_id, plan_id) for plan_id in (self.one, self.two)], [
            {'contextId': context_id, 'title': 'A', 'state': 'working', 'for': 'task', 'task': task, 'taskId': run, 'version': version, 'takesMessage': True}
            for task, version in ((1, 1), (2, 4))])
        gate.open()

    def test_fifty_are_given_and_how_many_more_there_are_and_all_that_are_at_work(self):
        busy = [self.on(1), self.on()]
        gates = [self.at_gate(context_id)[1] for context_id in busy]
        for _each in range(53):
            self.on()
        found = self.get(self.one)
        self.assertEqual(({each['contextId'] for each in found['workers'][:2]}, len(found['workers']), found['workersMore'], found['sessions']), (set(busy), 50, 5, 55))
        with patch.object(plan_work_store, 'MOST_WORKERS', 1):
            found = self.get(self.one)
        self.assertEqual(({each['contextId'] for each in found['workers']}, found['workersMore']), (set(busy), 53))
        for gate in gates:
            gate.open()

    def test_several_plans_are_read_in_one_reading_of_the_logs_and_with_nobody_at_work_none_is(self):
        context_id, other = self.on(1), self.on(plan=False)
        self.update(other, planId=self.two)
        gates = [self.at_gate(context_id, read(self.one, 1))[1], self.at_gate(other, read(self.two, 3))[1]]
        asked = []
        with self.db._get_conn() as conn:
            conn.set_trace_callback(lambda said: asked.append(said) if 'run_events e' in said and 'GROUP BY' in said else None)
            try:
                found = self.db.plan_work.workers([self.one, self.two])
                self.assertEqual((len(asked), {plan_id: [(each['session_id'], each['version']) for each in rows] for plan_id, (rows, _more) in found.items()}),
                                 (1, {self.one: [(context_id, 1)], self.two: [(other, 3)]}))
                for gate in gates:
                    gate.open()
                until(lambda: not any(each['run_id'] for rows, _more in self.db.plan_work.workers([self.one, self.two]).values() for each in rows), WAIT)
                asked.clear()
                self.assertEqual([len(rows) for rows, _more in self.db.plan_work.workers([self.one, self.two]).values()], [1, 1])
            finally:
                conn.set_trace_callback(None)
        self.assertEqual((asked, self.db.plan_work.workers([])), ([], {}))


class OverviewTests(WorkerCase):
    """`projectPlans/list` with `overview`, what the project's page shows of each plan that is not finished."""

    def overview(self, project=None):
        return self.call('list_project_plans', {'projectId': project or self.project, 'overview': True})['plans']

    def brief(self, task):
        return {name: task[name] for name in ('number', 'text', 'status', 'contextId', 'marked', 'holder', 'last') if name in task}

    def test_no_plan_one_of_each_half_alone_twenty_and_the_list_without_it_as_it_was(self):
        other = self.engine.put_project({'name': 'Wren'})['project']['id']
        self.assertEqual(self.overview(other), [])
        document, tasks = self.plan(other, 'Document'), self.plan(other, 'Tasks')
        self.write(document, WHOLE, None)
        self.call('change_plan_tasks', {'id': tasks, 'changes': [{'text': '<b>A & b</b>'}]})
        plain = self.call('list_project_plans', {'projectId': other})
        self.assertEqual(plain, self.call('list_project_plans', {'projectId': other, 'overview': False}))
        nothing = {'workers': [], 'next': [], 'tasksMore': 0}
        self.assertEqual(self.overview(other), [{**plain['plans'][0], **nothing}, {**plain['plans'][1], **nothing, 'next': [self.brief(self.get(tasks)['tasks'][0])]}])
        more = [self.plan(other, f'Plan {number}') for number in range(18)]
        self.call('put_project_plan', {'id': more[0], 'finished': True})
        found = self.overview(other)
        self.assertEqual((len(found), [each['id'] for each in found if 'next' not in each]), (20, [more[0]]))

    def test_the_next_tasks_are_those_a_run_holds_then_those_in_progress_then_the_free_ones(self):
        self.call('change_plan_tasks', {'id': self.one, 'changes': [{'text': f'Task {number}'} for number in range(4, 10)]})
        asks, works, idle = self.on(5), self.on(3), self.on(7, 'review')
        waiting = self.begin_in(asks, [asking(('question', 'Which?'))])
        self.reach(waiting, rec.INPUT_REQUIRED)
        run, gate = self.at_gate(works, read(self.one, 1))
        self.change(2, status=IN_PROGRESS)  # by the person: no run holds it
        self.change(1, status=DONE)
        self.change(4, out=True)
        plan = self.get(self.one)
        found, other = self.overview()
        self.assertEqual(([each['number'] for each in found['next']], found['tasksMore'], found['taskCounts']), ([3, 5, 2, 6, 7], 2, {'count': 8, 'done': 1}))
        self.assertEqual(found['next'], [self.brief(self.of(number)) for number in (3, 5, 2, 6, 7)])
        self.assertEqual(([each['holder'] and each['holder']['state'] for each in found['next']], 'last' in found['next'][2]), (['working', 'waiting', None, None, None], True))
        self.assertEqual(found['workers'], [each for each in plan['workers'] if each['taskId'] is not None])
        self.assertEqual({each['contextId']: each['version'] for each in found['workers']}, {asks: None, works: 1})
        self.assertIn(idle, [each['contextId'] for each in plan['workers']])
        self.assertEqual((other['id'], other['workers'], other['next'], other['tasksMore']), (self.two, [], [], 0))
        gate.open()
        self.reach(run, rec.COMPLETED)
        found = self.overview()[0]
        self.assertEqual([each['number'] for each in found['next']], [5, 2, 3, 6, 7])  # its run ended and did not mark it
        self.assertEqual((found['next'][2]['contextId'], found['next'][2]['last']), (works, {'taskId': run, 'state': 'finished'}))

    def test_no_document_is_read_for_it_nor_a_log_with_nobody_at_work(self):
        self.on(1)
        engine, asked = getattr(self.engine, 'inner', self.engine), []  # the engine itself, which asks the store on the thread it is called on
        with self.db._get_conn() as conn:
            conn.set_trace_callback(asked.append)
            try:
                made = engine.list_project_plans({'projectId': self.project, 'overview': True})['plans']
            finally:
                conn.set_trace_callback(None)
        self.assertEqual([len(each['workers']) for each in made], [0, 0])
        self.assertEqual(([said for said in asked if 'GROUP BY' in said], [said for said in asked if 'text FROM project_plan_versions' in said], asked.count('BEGIN')), ([], [], 1))


class VersionTests(WorkerCase):
    def test_it_is_the_highest_the_run_was_given_and_the_windows_are_told_of_a_newer_one_alone(self):
        context_id, gates = self.on(), [Gate() for _each in range(7)]
        notices = engine_modes.heard(self.engine, WAIT)
        run = self.begin_in(context_id, [gates[0], note(self.one, 2), gates[1], read(self.one, 2, 2, 1), read(self.two, 7), gates[2], read(self.one, 4, 4), gates[3], read(self.one, 3), gates[4], note(self.one, 5, ev.PROJECT_NEWS), gates[5],
                                         asking(('question', 'Which?'))], [gates[6], finishing])
        mine = [self.one]
        # Made and begun; the note; pages and an older version, and a plan it does not work on; a newer one, and a page of that; an older one again; the news.
        for gate, version, told in zip(gates, (None, 2, 2, 4, 4, 5), ([mine, mine], [mine], [], [mine], [], [mine])):
            gate.wait_reached()
            self.assertEqual((self.version(context_id), self.telling(notices)), (version, told))
            gate.open()
        self.reach(run, rec.INPUT_REQUIRED)
        self.assertEqual(self.telling(notices), [mine])
        self.answered(run, 'x')
        gates[6].wait_reached()
        self.assertEqual((self.version(context_id), self.telling(notices)), (5, [mine]))
        gates[6].open()
        self.reach(run, rec.COMPLETED)
        self.assertEqual((self.version(context_id), self.telling(notices)), (None, [mine]))
        # The next run begins anew.
        run, gate = self.at_gate(context_id, read(self.one, 2))
        self.assertEqual((self.version(context_id), self.telling(notices)), (2, [mine] * 3))
        gate.open()

    def test_it_stands_after_a_restart_while_the_run_waits_and_what_it_had_is_no_news(self):
        context_id = self.on(1)
        run = self.begin_in(context_id, [read(self.one, 3), asking(('question', 'Which?'))])
        self.reach(run, rec.INPUT_REQUIRED)
        self.restart()
        self.assertEqual((self.version(context_id), self.worker(context_id)['state'], self.worker(context_id)['taskId']), (3, 'waiting', run))
        gates = [Gate(), Gate()]
        self.kinds['agent'].script(context_id, [[], [gates[0], read(self.one, 3), gates[1], finishing]])
        notices = engine_modes.heard(self.engine, WAIT)
        self.answered(run, 'x')
        gates[0].wait_reached()
        self.assertEqual(self.telling(notices), [[self.one]])
        gates[0].open()
        gates[1].wait_reached()
        self.assertEqual((self.version(context_id), self.telling(notices)), (3, []))
        gates[1].open()

    def test_a_fault_as_the_windows_are_told_ends_no_run(self):
        context_id = self.on(1)
        with patch.object(PlanWorkDatabase, 'newly_given', side_effect=RuntimeError('newly')) as newly, patch.object(PlanWorkDatabase, 'plans_of_run', side_effect=RuntimeError('plans')), \
                self.assertLogs('src.engine.engine', 'ERROR') as logged:
            run = self.begin_in(context_id, [read(self.one, 1), finishing])
            self.reach(run, rec.COMPLETED)
            self.engine.write(lambda: None)
        newly.assert_called()
        self.assertEqual({record.exc_info[1].args[0] for record in logged.records}, {'newly', 'plans'})


class ToldTests(WorkerCase):
    def test_a_run_for_a_task_and_a_review_are_told_as_they_are_made_begin_wait_go_on_and_end(self):
        for context_id, marks in ((self.on(1), 1), (self.on(2, 'review'), 0)):
            with self.subTest(marks=marks):
                notices, gates = engine_modes.heard(self.engine, WAIT), [Gate(), Gate()]
                run = self.begin_in(context_id, [gates[0], asking(('question', 'Which?'))], [gates[1], finishing])
                gates[0].wait_reached()
                told = [self.telling(notices)]  # made and begun, and its task marked in progress
                gates[0].open()
                self.reach(run, rec.INPUT_REQUIRED)
                told.append(self.telling(notices))
                self.answered(run, 'x')
                gates[1].wait_reached()
                told.append(self.telling(notices))
                gates[1].open()
                self.reach(run, rec.COMPLETED)
                told.append(self.telling(notices))
                self.assertEqual(told, [[[self.one]] * (2 + marks)] + [[[self.one]]] * 3)

    def test_a_run_stopped_in_the_queue_and_one_on_no_plan(self):
        run, _context_id, go = self.queued()
        notices = engine_modes.heard(self.engine, WAIT)
        self.engine.cancel_task({'id': run})
        self.reach(run, rec.CANCELED)
        self.assertEqual(self.telling(notices), [[self.one]])
        go()
        alone = self.begin_in(self.on(plan=False), [read(self.one, 1), finishing])
        self.reach(alone, rec.COMPLETED)
        self.assertEqual(self.telling(notices), [])

    def test_a_session_set_to_another_plan_or_task_or_none_moved_and_deleted(self):
        context_id, other = self.on(1), self.put(name='Wren')['id']
        notices = engine_modes.heard(self.engine, WAIT)
        for fields, told in (({'planWork': {'for': 'review', 'task': 1}}, [[self.one]]), ({'planWork': {'for': 'review', 'task': 1, 'mayChangeFiles': True}}, []),
                             ({'title': 'B', 'planSent': 'whole'}, []), ({'planId': self.two}, [[self.one], [self.two]]), ({'planId': None}, [[self.two]]),
                             ({'planId': self.one}, [[self.one]]), ({'projectId': other}, [[self.one]]), ({'projectId': self.project}, [])):
            with self.subTest(fields=fields):
                self.update(context_id, **fields)
                self.assertEqual(self.telling(notices), told)
        self.assertTrue(self.engine.delete_session({'contextId': context_id})['deleted'])
        self.assertEqual(self.telling(notices), [])  # it worked on none
        works, took = self.on(), self.on(2)
        self.reach(self.begin_in(took, [finishing]), rec.COMPLETED)
        self.update(took, planId=None)
        self.telling(notices)
        for context_id, task in ((works, None), (took, 2)):  # the second by the task it took last, which says so no more
            self.assertTrue(self.engine.delete_session({'contextId': context_id})['deleted'])
            self.assertEqual(self.telling(notices), [[self.one]])
        self.assertEqual((self.of(2)['contextId'], self.of(2)['last'], self.workers()), (None, None, []))

    def test_a_run_that_could_not_be_stopped_goes_with_its_session_and_its_plan_is_told(self):
        context_id, deaf = self.on(), Deaf()
        self.begin_in(context_id, [deaf, finishing])
        deaf.wait_reached()
        self.addCleanup(deaf.open)
        self.update(context_id, planId=self.two)
        notices = engine_modes.heard(self.engine, WAIT)
        with patch.object(engine_module._Run, 'cancel', return_value='late'), self.assertLogs('src.engine.engine', 'WARNING'):
            self.assertTrue(self.engine.delete_session({'contextId': context_id})['deleted'])
        self.assertEqual((self.telling(notices), self.workers(), self.workers(self.two)), ([[self.one], [self.two]], [], []))

    def test_what_is_to_be_told_beside_a_change_fails_none(self):
        context_id, other, notices = self.on(), self.on(), engine_modes.heard(self.engine, WAIT)
        fault = RuntimeError('No.')
        with patch.object(PlanWorkDatabase, 'plans_of_sessions', side_effect=fault), patch.object(ProjectPlanDatabase, 'links_changed', side_effect=fault), \
                patch.object(ProjectPlanDatabase, 'linked', side_effect=fault), self.assertLogs('src.engine.project_plans', 'ERROR') as logged:
            self.assertTrue(self.engine.delete_session({'contextId': context_id})['deleted'])
            self.assertEqual(self.telling(notices), [])
            self.assertEqual(self.call('delete_all_sessions', {})['deleted'], 1)
            self.assertEqual(self.telling(notices), [])
            self.assertTrue(self.write(self.one, WHOLE, 1)['written'])
            self.call('put_project_plan', {'id': self.one, 'name': 'Store'})
            self.assertEqual(self.telling(notices), [[self.one]] * 2)
            self.assertTrue(self.call('delete_project_plan', {'id': self.two})['deleted'])
            self.assertEqual(self.telling(notices), [[self.two]])
        self.assertEqual(([record.exc_info[1] for record in logged.records], self.session(context_id), self.session(other)), ([fault] * 5, None, None))
        self.assertEqual((self.get(self.one)['name'], self.get(self.one)['newest']['version']), ('Store', 2))

    def test_sessions_deleted_together_are_one_notice_for_each_plan(self):
        for plan_id in (self.one, self.one, self.two):
            self.update(self.on(plan=False), planId=plan_id)
        notices = engine_modes.heard(self.engine, WAIT)
        self.assertEqual(self.call('delete_all_sessions', {})['deleted'], 3)
        self.assertEqual((self.telling(notices), self.workers(), self.workers(self.two)), ([[self.one], [self.two]], [], []))


class LastTests(WorkerCase):
    def test_how_the_run_that_held_a_task_in_progress_last_ended(self):
        def stop(run):
            self.engine.cancel_task({'id': run})
        context_id, seen = self.on(1), []
        self.assertNotIn('last', self.of(1))
        for then, state, end in ((returns(Fail('No.')), 'failed', None), (finishing, 'stopped', stop), (finishing, 'finished', None)):
            run, gate = self.at_gate(context_id, then=then)  # the next message takes it back
            self.assertEqual((self.of(1)['holder']['taskId'], 'last' in self.of(1)), (run, False))
            if end is not None:
                end(run)
            gate.open()
            self.reach(run, *rec.TERMINAL)
            self.assertEqual(self.of(1)['last'], {'taskId': run, 'state': state})
            seen.append(run)
        self.assertEqual(len({*seen}), 3)
        self.assertEqual([('last' in self.of(number), self.of(number)['status']) for number in (2, 3)], [(False, PENDING)] * 2)
        # A refusal gives the task by the same row.
        refused = self.refusal(ProjectPlanRefusedError, 'change_plan_tasks', {'id': self.one, 'changes': [{'number': 1, 'revision': 1, 'state': 1, 'status': DONE}]})
        self.assertEqual(refused.data['task']['last'], {'taskId': seen[-1], 'state': 'finished'})
        self.change(2, status=IN_PROGRESS)  # the person's own mark: no run held it
        self.assertIsNone(self.of(2)['last'])
        self.assertTrue(self.engine.delete_session({'contextId': context_id})['deleted'])
        self.assertEqual((self.of(1)['status'], self.of(1)['last']), (IN_PROGRESS, None))
        self.change(1, status=DONE)
        self.assertNotIn('last', self.of(1))


class ChangedTests(WorkerCase):
    def test_which_tasks_changed_since_the_approval_are_as_many_as_it_counts(self):
        self.call('change_plan_tasks', {'id': self.one, 'changes': [{'text': 'Fourth'}, {'text': 'Fifth'}]})
        self.assertIsNone(self.get(self.one)['approved'])
        self.call('approve_plan_version', {'id': self.one, 'version': 1})
        none = {'added': [], 'takenOut': [], 'reworded': [], 'otherSection': []}
        self.assertEqual(self.get(self.one)['approved']['changed'], none)
        self.call('change_plan_tasks', {'id': self.one, 'changes': [{'text': 'Sixth'}, {'text': 'Seventh'}]})
        self.change(7, out=True)  # added and taken out: neither
        self.change(1, text='First, reworded', section={'version': 1, 'name': 'calls'})  # both
        self.change(2, out=True)
        self.change(3, out=True)
        self.change(3, out=False)  # brought back: neither
        self.change(4, status=DONE)
        self.change(5, section={'version': 1, 'name': 'store'})
        approved = self.get(self.one)['approved']
        self.assertEqual(approved['changed'], {'added': [6], 'takenOut': [2], 'reworded': [1], 'otherSection': [1, 5]})
        self.assertEqual(approved['since'], {name: len(numbers) for name, numbers in approved['changed'].items()})
        listed = next(each for each in self.call('list_project_plans', {'projectId': self.project})['plans'] if each['id'] == self.one)
        self.assertEqual(listed['approved'], {name: value for name, value in approved.items() if name != 'changed'})
        # One kept before plans had tasks has no revisions: each there is was added.
        with self.db._get_conn() as conn:
            conn.execute("UPDATE project_plans SET approved_tasks='{}' WHERE id=?", (self.one,))
            conn.commit()
        self.assertEqual(self.get(self.one)['approved']['changed'], {**none, 'added': [1, 3, 4, 5, 6]})


class ShareTests(WorkerCase):
    def share(self):
        with patch.object(ModelCatalog, '_request', side_effect=AssertionError('A host was asked')):
            return self.get(self.two)['noteShare']

    def defaults(self, **agent):
        self.call('put_project', {'id': self.project, 'defaults': {'agent': built_in(**agent)} if agent else {}})

    def test_it_is_of_the_model_the_project_begins_with_where_its_context_is_known(self):
        settings = self.db.settings
        self.assertIsNone(self.share())  # no model is set
        self.db.hosts.set_default_host('a41d')
        settings.set(DEFAULT_MODEL.key, 'one')
        self.assertIsNone(self.share())  # its host never said, and the size a run assumes is a guess
        self.reach(self.begin_in(self.on(), [reply(40000), finishing]), rec.COMPLETED)
        self.assertEqual(self.share(), contexts.result_tokens(None, None, 40000))  # as a run learned it
        settings.set_model_setting('a41d', 'one', contexts.KEY, 20000)
        self.assertEqual(self.share(), contexts.result_tokens(None, None, 20000))  # as the person set it
        self.defaults(target={'hostId': 'b52e', 'model': 'two'})
        self.assertIsNone(self.share())
        settings.set_model_setting('b52e', 'two', contexts.KEY, 64000)
        self.assertEqual(self.share(), contexts.result_tokens(None, None, 64000))
        settings.set(RESULT_SHARE, 10)
        self.assertEqual(self.share(), 6400)
        # The default's own two settings go before the person's.
        self.defaults(target={'hostId': 'b52e', 'model': 'two'}, settings={RESULT_SHARE: 50, MAX_RESULT: 9000})
        self.assertEqual(self.share(), 9000)
        self.defaults(settings={RESULT_SHARE: 50})  # a default that names no model
        self.assertEqual(self.share(), 10000)
        agent = self.call('put_agent', {'document': document('Den', target={'hostId': 'b52e', 'model': 'two'}, settings={RESULT_SHARE: 25})})['agent']
        self.call('put_project', {'id': self.project, 'defaults': {'agent': {'agentId': agent['id'], 'preset': None, 'document': document('Den')}}})
        self.assertEqual(self.share(), 16000)  # a saved agent's, as it is now
        self.engine.delete_host({'id': 'b52e'})
        self.assertEqual(self.share(), 5000)  # its host is gone: the model any other tab begins with

    def test_the_logs_are_gone_through_once_until_an_agent_s_run_ends(self):
        self.db.hosts.set_default_host('a41d')
        self.db.settings.set(DEFAULT_MODEL.key, 'one')
        asked = []
        with self.db._get_conn() as conn:  # this thread's, and the engine is asked on it: a state's own look at the last event of a run that waits is no JOIN
            conn.set_trace_callback(lambda said: asked.append(said) if 'JOIN run_events' in said else None)
        self.addCleanup(conn.set_trace_callback, None)

        def share():
            asked.clear()
            return self.runtime.engine.get_project_plan({'id': self.one})['noteShare'], len(asked)
        self.assertEqual([share(), share()], [(None, 1), (None, 0)])
        chat = str(uuid.uuid4())
        self.db.runs.create_session(chat, 'chat', 'A')
        self.reach(self.begin([[finishing]], record=CHAT, context_id=chat)['id'], rec.COMPLETED)
        self.assertEqual(share(), (None, 0))  # no agent's
        for limit in (40000, 20000):
            self.reach(self.begin_in(self.on(plan=False), [reply(limit), finishing]), rec.COMPLETED)
            self.engine.write(lambda: None)
            self.assertEqual([share(), share()], [(contexts.result_tokens(None, None, limit), 1), (contexts.result_tokens(None, None, limit), 0)])

    def test_a_run_that_ends_as_the_logs_are_gone_through_is_not_missed_and_few_models_are_kept(self):
        engine = self.runtime.engine
        with patch.object(engine.run_store, 'learned_context', side_effect=lambda _host, _model: engine._agent_ended()) as learned:
            self.assertEqual([engine._learned_context('a41d', 'one') for _each in range(2)], [None, None])
        self.assertEqual((learned.call_count, engine._learned), (2, {}))
        with patch.object(engine.run_store, 'learned_context', side_effect=lambda _host, model: int(model)):
            self.assertEqual([engine._learned_context('a41d', str(number)) for number in range(LEARNED_MODELS + 2)], list(range(LEARNED_MODELS + 2)))
        self.assertEqual((len(engine._learned), ('a41d', '1') in engine._learned, engine._learned['a41d', '2']), (LEARNED_MODELS, False, 2))

    def test_what_the_list_of_models_holds_of_it_is_used_and_nothing_asked(self):
        self.db.hosts.add_host('c63f', 'Far', 'http://127.0.0.1:9', False, 'openai')
        self.defaults(target={'hostId': 'c63f', 'model': 'three'})
        self.assertIsNone(self.share())
        with patch.object(ModelCatalog, 'cached_details', lambda _self, _connection, name, aged=False: {'context_length': 100000} if (name, aged) == ('three', True) else None):
            self.assertEqual(self.share(), contexts.result_tokens(None, None, 100000))


class LinkTests(WorkerCase):
    def setUp(self):
        super().setUp()
        self.three = self.plan(self.project, 'Three')
        self.notices = engine_modes.heard(self.engine, WAIT)

    def told_by(self, name, params):
        self.call(name, params)
        told = self.telling(self.notices)
        self.assertEqual(len(told), 1)
        self.assertEqual(len({*told[0]}), len(told[0]))
        return told[0][0], {*told[0][1:]}

    def test_a_version_names_the_plans_its_links_came_to_and_went_from(self):
        for number, (text, others) in enumerate((('See [two](plan:2).', {self.two}), ('See [two](plan:2#x). More.', set()), ('See [three](plan:3), [me](plan:1) and [none](plan:9).', {self.two, self.three}),
                                                 ('', {self.three})), 1):
            with self.subTest(text=text):
                self.assertEqual(self.told_by('write_plan_version', {'id': self.one, 'text': text, 'from': number}), (self.one, others))
        self.assertEqual(self.told_by('restore_plan_version', {'id': self.one, 'version': 2}), (self.one, {self.two}))
        self.assertEqual([each['id'] for each in self.get(self.two)['linkedFrom']], [self.one])

    def test_a_plan_made_renamed_finished_opened_again_and_deleted_names_those_linked_to_it_and_from_it(self):
        self.call('write_plan_version', {'id': self.one, 'text': 'See [two](plan:2) and [four](plan:4).', 'from': 1})
        self.call('write_plan_version', {'id': self.two, 'text': 'See [three](plan:3).', 'from': None})
        self.telling(self.notices)
        for fields in ({'name': 'Store'}, {'finished': True}, {'finished': False}):
            self.assertEqual(self.told_by('put_project_plan', {'id': self.two, **fields}), (self.two, {self.one, self.three}))
        self.assertEqual(self.told_by('put_project_plan', {'id': self.three, 'name': 'Calls'}), (self.three, {self.two}))
        self.assertEqual(self.told_by('change_plan_tasks', {'id': self.two, 'changes': [{'text': 'x'}]}), (self.two, set()))
        four, others = self.told_by('put_project_plan', {'projectId': self.project, 'name': 'Four'})  # linked to by its number before it was there
        self.assertEqual((others, [each['id'] for each in self.get(self.one)['linksTo']]), ({self.one}, [self.two, four]))
        self.assertEqual(self.told_by('delete_project_plan', {'id': self.two}), (self.two, {self.one, self.three}))


class TakeBackTests(WorkerCase):
    def test_an_approval_is_taken_back_by_the_version_the_person_was_shown(self):
        self.write(self.one, WHOLE, 1)
        approve, back = ({'id': self.one, 'version': 2}, {'id': self.one, 'version': 1})
        self.call('approve_plan_version', approve)
        notices = engine_modes.heard(self.engine, WAIT)
        refused = self.refusal(ProjectPlanRefusedError, 'take_back_plan_version', back)
        self.assertEqual((refused.message, refused.data), ('Version 2 of this plan was approved since, so no approval was taken back.', {'reason': 'otherApproved', 'version': 2}))
        self.assertEqual((self.get(self.one)['approved']['version'], self.telling(notices)), (2, []))
        self.assertIsNone(self.call('take_back_plan_version', approve)['plan']['approved'])
        self.assertIsNone(self.call('take_back_plan_version', back)['plan']['approved'])  # none is approved: as without the version
        self.call('approve_plan_version', approve)
        self.assertIsNone(self.call('take_back_plan_version', {'id': self.one})['plan']['approved'])


class AgentTests(NoteCase):
    """Two agents on one plan, each with a scripted model."""

    def test_one_read_says_which_is_at_work_and_which_waits_what_for_and_by_which_version(self):
        self.fresh(RELEASE)
        waits, works, idle = self.on(), self.on('task', 1), self.on('review', 2)
        asked = self.run_on(waits, [piece(calls=[call('kit_write', key='k', lines=['x'])]), done()])
        self.assertEqual(asked['status']['state'], rec.AUTH_REQUIRED)
        self.engine.write(lambda: self.put_text(self.one, RELEASE + '\nMore.\n'))
        self.engine.update_session({'contextId': waits, 'title': '<b>One</b>'})
        steps = [(threading.Event(), threading.Event()) for _each in range(3)]
        notices = engine_modes.heard(self.engine, WAIT)
        self.script += [gated(*steps[0], *see()), gated(*steps[1], *see()), gated(*steps[2], *END)]
        run = self.sent(send_params('Do it.', rec.target('a41d', 'small'), tools=[PROJECT_PLANS], context_id=works))['id']

        def told():
            return sum(each['method'] == own.PROJECT_PLANS_CHANGED and each['params'] == {'projectId': self.project, 'planIds': [self.one]} for each in list(notices))

        def at(step, version):
            self.assertTrue(steps[step][0].wait(WAIT))
            found = self.engine.get_project_plan({'id': self.one})
            self.assertEqual([(each['contextId'], each['title'], each['state'], each['for'], each['task'], each['taskId'], each['version']) for each in found['workers']], [
                (works, 'A', 'working', 'task', 1, run, version), (waits, '<b>One</b>', 'waiting', 'plan', None, asked['id'], 1), (idle, 'A', None, 'review', 2, None, None)])
            return found['newest']['version']
        self.assertEqual(at(0, 2), 2)  # by its note
        until(lambda: told() == 4, WAIT)  # made, begun, its task marked, the note given
        self.engine.write(lambda: self.put_text(self.one, RELEASE + '\nMore again.\n'))
        self.assertEqual(at(0, 2), 3)
        steps[0][1].set()
        self.assertEqual(at(1, 3), 3)  # it read the newest since
        until(lambda: told() == 5, WAIT)
        steps[1][1].set()
        self.assertEqual(at(2, 3), 3)  # and once more
        steps[2][1].set()
        self.reach(run, rec.COMPLETED)
        until(lambda: told() == 6, WAIT)

    def test_a_session_that_is_compacted_is_at_work_on_what_it_is_there_for(self):
        self.fresh(RELEASE)
        context_id, entered, go = self.on('review', 2), threading.Event(), threading.Event()
        self.kept(16384)
        self.is_done(self.run_on(context_id, *(reading(number, size=8000) for number in range(3)), END))
        notices = engine_modes.heard(self.engine, WAIT)
        self.script.append(gated(entered, go, *summary()))
        made = self.engine.compact_session({'contextId': context_id})
        self.assertEqual((made['state'], entered.wait(WAIT)), ('started', True))
        found, = self.engine.get_project_plan({'id': self.one})['workers']
        self.assertEqual((found['state'], found['for'], found['task'], found['taskId'], found['version'], found['takesMessage']), ('working', 'review', 2, made['taskId'], None, False))
        go.set()
        self.reach(made['taskId'], rec.COMPLETED)
        until(lambda: sum(each['method'] == own.PROJECT_PLANS_CHANGED for each in list(notices)) == 3, WAIT)  # made, begun, ended
        found, = self.engine.get_project_plan({'id': self.one})['workers']
        self.assertEqual((found['for'], found['task'], found['taskId']), ('review', 2, None))

    def test_what_an_agent_writes_names_the_plans_its_links_came_to_and_went_from(self):
        self.fresh(RELEASE)
        two, three = self.plan(self.project, 'Two'), self.plan(self.project, 'Three', 'See [the fourth](plan:4).')
        notices = engine_modes.heard(self.engine, WAIT)
        self.finished(self.go_on(see(), write(plan=1, old_text='Tables.', new_text='Tables, as in [two](plan:2).'), write(plan=1, old_text='(plan:2)', new_text='(plan:3)'),
                                 write(new_plan='Four', content='One.'), END))

        def told():
            return [each['params']['planIds'] for each in list(notices) if each['method'] == own.PROJECT_PLANS_CHANGED]
        until(lambda: len(told()) >= 3, WAIT)
        four = self.db.project_plans.at(self.project, 4)
        self.assertEqual(told(), [[self.one, two], [self.one, two, three], [four, three]])
        with patch.object(ProjectPlanDatabase, 'links_changed', side_effect=RuntimeError('No.')), self.assertLogs('src.engine.project_plans', 'ERROR'):
            self.finished(self.go_on(see(), write(plan=1, old_text='(plan:3)', new_text='(plan:2)'), END))
        until(lambda: len(told()) == 4, WAIT)
        self.assertEqual(told()[-1], [self.one])  # its own is told all the same


del HoldCase, NoteCase
engine_modes.over_socket(globals(), WorkerCase, {})

if __name__ == '__main__':
    unittest.main()
