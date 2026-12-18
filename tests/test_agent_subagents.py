"""A sub-agent in an agent's run (step 10, WP-257): `spawn_agent` and `wait_agent` through the engine with a scripted
host, each agent's requests told apart by their task. Two children waited for, one that fails, one stopped alone, a
pause and a new engine while one works, the number at once, the contexts each model is sent, a child that has nobody
to ask, its model by role and by name, its tools narrowed, the count of calls, `tureen history show`; every log well
formed, and every thread a test starts ended at a deadline."""
import json
import threading
import unittest
from unittest.mock import patch

import engine_modes
import test_engine
from engine_kind import WAIT
from src.agent import subagents
from src.agent.loop import send_params
from src import tool_run
from src.cli import history
from src.engine import events as ev
from src.engine import records as rec
from src.tools import registry as tool_registry
from src.tools.executor import LIMIT_RAISE, Executor
from src.tools.types import WAITING, only_waited
from test_agent_loop import TARGET, AgentCase
from test_agent_stuck import gated
from test_chat_run import answering, call, done, piece, waiting

ON = ['kit_read', 'kit_write', subagents.SPAWN, subagents.WAIT]


def spawn(task, **fields):
    return {'function': {'name': subagents.SPAWN, 'arguments': {'task': task, **fields}}}


def wait(*agents, **fields):
    return {'function': {'name': subagents.WAIT, 'arguments': {**({'agents': list(agents)} if agents else {}),
                                                                 **fields}}}


def first_user(messages):
    return next((message.get('content') for message in messages or () if message.get('role') == 'user'), None)


class SubagentCase(AgentCase):
    """The agent's run with the tools of sub-agents on; a request whose first user message is a task in `tasks` takes
    that task's next reply, and is kept in `asked[task]`; any other is the parent's (`script`, `calls`)."""

    def setUp(self):
        self.tasks: dict = {}
        self.asked: dict = {}
        self.order: list = []  # ('chat', task) for a child's request, ('running', thread) for each ask of what is loaded
        self.lock = threading.Lock()
        # Every hub made, for a test to see where its stretch is.
        self.hubs: list = []
        made = subagents.Agents.__init__

        def keep(hub, *args, **kwargs):
            made(hub, *args, **kwargs)
            self.hubs.append(hub)
        kept = patch.object(subagents.Agents, '__init__', keep)
        kept.start()
        self.addCleanup(kept.stop)
        super().setUp()
        self.running.side_effect = lambda *args, **kwargs: (
            self.order.append(('running', threading.current_thread().name)), [])[1]
        self.addCleanup(self.no_child_left)

    def no_child_left(self):
        alive = [thread for thread in threading.enumerate() if thread.name == 'TureenSubagent']
        for thread in alive:
            thread.join(WAIT)
        self.assertFalse([thread for thread in alive if thread.is_alive()], 'A sub-agent\'s thread never ended')

    def answer(self, host=None, **kwargs):
        task = first_user(kwargs.get('messages'))
        with self.lock:
            replies = self.tasks.get(task)
            if replies is not None:
                self.asked.setdefault(task, []).append(json.loads(json.dumps(
                    {key: value for key, value in kwargs.items() if key != 'cancellable'})))
                self.order.append(('chat', task))
                reply = replies.pop(0) if replies else answering(piece('Nothing more.'), done())
        if replies is not None:
            return reply(kwargs)
        return super().answer(host, **kwargs)

    def child(self, task, *replies):
        self.tasks[task] = list(replies)

    def start(self, *replies, tools=ON, prompt='Do it.'):
        self.script += [answering(*chunks) for chunks in replies]
        return self.sent(send_params(prompt, TARGET, tools=tools))

    def go(self, *replies, tools=ON):
        task = self.start(*replies, tools=tools)
        return self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)

    def started(self, task_id):
        return [event for _s, event in self.stored(task_id) if event['type'] == ev.SUBAGENT_STARTED]

    def child_id(self, task_id, name):
        test_engine.until(lambda: any(event['name'] == name for event in self.started(task_id)))
        return next(event['subagentRunId'] for event in self.started(task_id) if event['name'] == name)

    def ended_of(self, task_id, child_id):
        return [event for _s, event in self.stored(task_id)
                if event['type'] in (ev.SUBAGENT_FINISHED, ev.SUBAGENT_ERROR) and event['subagentRunId'] == child_id]

    def results_of(self, task_id, name):
        """The structured results of the parent's calls of `name`, in order."""
        starts = {event['toolCallId']: event for event in self.stored_of(task_id, ev.TOOL_CALL_START)}
        return [json.loads(event['content']) if event['content'].startswith('{') else event['content']
                for event in self.stored_of(task_id, ev.TOOL_CALL_RESULT)
                if starts[event['toolCallId']]['toolCallName'] == name and not event.get('subagentRunId')]

    def waits(self, task_id):
        """Each of the parent's wait results' metadata under Tureen's key, in order."""
        starts = {event['toolCallId']: event for event in self.stored_of(task_id, ev.TOOL_CALL_START)}
        return [self.ours(event) for event in self.stored_of(task_id, ev.TOOL_CALL_RESULT)
                if starts[event['toolCallId']]['toolCallName'] == subagents.WAIT and not event.get('subagentRunId')]

    def made(self, task_id):
        """The calls the run's log counts toward Maximum tool calls."""
        return Executor._fold(self.db.runs.read_events(task_id)).made

    def offered(self, request):
        return sorted(tool['function']['name'] for tool in request.get('tools') or ())


class TwoChildrenTests(SubagentCase):
    def test_a_parent_starts_two_children_and_waits_for_both(self):
        self.child('Task A.', answering(piece('A found 1.'), done(4, 1)))
        self.child('Task B.', answering(piece('B found 2.'), done(5, 1)))
        task = self.go([piece('Starting.', calls=[spawn('Task A.', name='a'), spawn('Task B.', name='b')]), done(10, 2)],
                       [piece(calls=[wait('a', seconds=30)]), done(11, 2)],
                       [piece(calls=[wait('b', seconds=30)]), done(12, 2)],
                       [piece('Both: 1 and 2.'), done(13, 2)])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        task_id = task['id']
        self.assertWellFormed(task_id)
        started = self.started(task_id)
        self.assertEqual(sorted(event['name'] for event in started), ['a', 'b'])  # the two spawns ran at once
        starts = {event['toolCallId']: event for event in self.stored_of(task_id, ev.TOOL_CALL_START)}
        for event in started:
            self.assertEqual(starts[event['parentToolCallId']]['toolCallName'], subagents.SPAWN)
            ours = event['metadata'][ev.TUREEN][subagents.KEY]
            self.assertEqual(ours['target']['model'], 'one')
            self.assertEqual(ours['tools'], ['kit_read', 'kit_write'])
        ids = {event['name']: event['subagentRunId'] for event in started}
        spawned = self.results_of(task_id, subagents.SPAWN)
        self.assertEqual(sorted(spawned, key=lambda found: found['name']),
                         [{'agent': ids['a'], 'name': 'a'}, {'agent': ids['b'], 'name': 'b'}])
        # Each child ends with its answer stored as a text of the run, named in its result.
        for name, said in (('a', 'A found 1.'), ('b', 'B found 2.')):
            finished, = self.ended_of(task_id, ids[name])
            self.assertEqual(finished['type'], ev.SUBAGENT_FINISHED)
            self.assertEqual(finished['outcome'], {'type': 'success'})
            handle = finished['result']['handle']
            self.assertRegex(handle, r'^text#\d+$')
        waited = self.results_of(task_id, subagents.WAIT)
        self.assertEqual([[(one['name'], one['state'], one['turns'], one['answer']) for one in found['agents']]
                          for found in waited], [[('a', 'ended', 1, 'A found 1.')], [('b', 'ended', 1, 'B found 2.')]])
        self.assertTrue(all(found['agents'][0]['handle'].startswith('text#') for found in waited))
        # The parent's context holds the spawns' and the waits' results and nothing else of a child.
        parent = json.dumps(self.calls[-1]['messages'])
        for words in ('Task A.', 'A found 1.', 'B found 2.'):
            self.assertIn(words, parent)  # in the calls' arguments and the waits' results
        self.assertEqual([message['role'] for message in self.calls[-1]['messages']],
                         ['system', 'user', 'assistant', 'tool', 'tool', 'assistant', 'tool', 'assistant', 'tool'])
        self.assertIn(subagents.PARENT, self.calls[0]['messages'][0]['content'])
        self.assertNotIn(subagents.CHILD, self.calls[0]['messages'][0]['content'])
        # A child's context is its task and its own turns; its prompt the child's words; no tools of this part.
        for name in ('Task A.', 'Task B.'):
            request, = self.asked[name]
            self.assertEqual(request['messages'][1:], [{'role': 'user', 'content': name}])
            self.assertIn(subagents.CHILD, request['messages'][0]['content'])
            self.assertNotIn(subagents.PARENT, request['messages'][0]['content'])
            self.assertEqual(self.offered(request), ['kit_read', 'kit_write'])
        # The child's turns are its own steps; what it spent is the run's.
        steps = [(event['stepName'], event.get('subagentRunId')) for _s, event in self.stored(task_id)
                 if event['type'] == ev.STEP_STARTED]
        self.assertEqual(sorted(steps, key=str), sorted([('turn 1', None), ('turn 2', None), ('turn 3', None),
                                                         ('turn 4', None), ('turn 1', ids['a']),
                                                         ('turn 1', ids['b'])], key=str))
        usage, = self.closing(task_id)['usage']
        self.assertEqual((usage['inputTokens'], usage['outputTokens']), (10 + 11 + 12 + 13 + 4 + 5, 8 + 2))

    def test_tureen_history_show_puts_each_child_s_work_under_its_call(self):
        self.child('Task A.', answering(piece('A found 1.'), done()))
        self.child('Task B.', answering(piece('B found 2.'), done()))
        task = self.go([piece(calls=[spawn('Task A.', name='a')]), done()],
                       [piece(calls=[spawn('Task B.', name='b')]), done()],
                       [piece(calls=[wait('a', seconds=30)]), done()], [piece(calls=[wait('b', seconds=30)]), done()],
                       [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        row = self.db.runs.get_run(task['id'])
        lines = history.Shown({'kind': 'agent'}, lambda artifact: artifact).lines([(row, self.tree(task['id']))])

        def under(index):
            lead = len(lines[index]) - len(lines[index].lstrip())
            found = []
            for line in lines[index + 1:]:
                if len(line) - len(line.lstrip()) <= lead:
                    break
                found.append(line.strip())
            return found
        spawned = [index for index, line in enumerate(lines) if 'Tool call spawn_agent' in line]
        self.assertEqual(len(spawned), 2)
        first, second = under(spawned[0]), under(spawned[1])
        self.assertIn('Subagent a', first)
        self.assertIn('Subagent b', second)
        self.assertTrue(any(line.endswith('A found 1.') and 'Result' not in line for line in first), first)
        self.assertTrue(any(line.endswith('B found 2.') and 'Result' not in line for line in second), second)
        self.assertFalse(any('B found 2.' in line for line in first), first)
        self.assertFalse(any('A found 1.' in line for line in second), second)
        self.assertNotIn('Subagent b', first)


class EndingTests(SubagentCase):
    def test_one_child_fails_and_the_run_goes_on(self):
        task = self.go([piece(calls=[spawn('Task A.', name='a', model={'host': 'a41d', 'name': 'gone'})]), done()],
                       [piece(calls=[wait('a', seconds=30)]), done()], [piece('It failed.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        child_id = self.child_id(task['id'], 'a')
        failed, = self.ended_of(task['id'], child_id)
        self.assertEqual(failed['type'], ev.SUBAGENT_ERROR)
        self.assertEqual(failed['message'], 'Selected model is no longer available.')
        waited, = self.results_of(task['id'], subagents.WAIT)
        self.assertEqual([(one['state'], one['error']) for one in waited['agents']],
                         [('failed', 'Selected model is no longer available.')])
        self.assertWellFormed(task['id'])

    def test_one_child_is_stopped_alone_and_the_parent_goes_on(self):
        entered = threading.Event()
        self.child('Task A.', waiting(entered))
        task = self.start([piece(calls=[spawn('Task A.', name='a')]), done()],
                          [piece(calls=[wait('a', seconds=60)]), done()], [piece('Stopped it.'), done()])
        self.assertTrue(entered.wait(WAIT))
        child_id = self.child_id(task['id'], 'a')
        self.assertEqual(self.engine.stop_subagent({'taskId': task['id'], 'subagentRunId': child_id}), {})
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        stopped, = self.ended_of(task['id'], child_id)
        self.assertEqual((stopped['type'], stopped.get('code')), (ev.SUBAGENT_ERROR, 'cancelled'))
        waited, = self.results_of(task['id'], subagents.WAIT)
        self.assertEqual([one['state'] for one in waited['agents']], ['stopped'])
        self.assertEqual(self.answer_text(task['id']), [rec.text_part('Stopped it.')])
        self.assertWellFormed(task['id'])

    def test_the_parent_s_answer_while_a_child_works_stops_it(self):
        entered = threading.Event()
        self.child('Task A.', waiting(entered))
        self.script.append(answering(piece(calls=[spawn('Task A.', name='a')]), done()))
        go = threading.Event()
        self.script.append(gated(threading.Event(), go, piece('Done without it.'), done()))
        task = self.sent(send_params('Do it.', TARGET, tools=ON))
        self.assertTrue(entered.wait(WAIT))
        go.set()
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        stopped, = self.ended_of(task['id'], self.child_id(task['id'], 'a'))
        self.assertEqual((stopped['type'], stopped.get('code')), (ev.SUBAGENT_ERROR, 'cancelled'))
        self.assertWellFormed(task['id'])

    def test_a_stop_of_the_run_stops_every_child(self):
        entered = threading.Event()
        self.child('Task A.', waiting(entered))
        task = self.start([piece(calls=[spawn('Task A.', name='a')]), done()],
                          [piece(calls=[wait('a', seconds=60)]), done()])
        self.assertTrue(entered.wait(WAIT))
        self.engine.cancel_task({'id': task['id']})
        task = self.reach(task['id'], *rec.TERMINAL)
        self.assertEqual(task['status']['state'], rec.CANCELED)
        stopped, = self.ended_of(task['id'], self.child_id(task['id'], 'a'))
        self.assertEqual((stopped['type'], stopped.get('code')), (ev.SUBAGENT_ERROR, 'cancelled'))
        self.assertWellFormed(task['id'])


class PauseTests(SubagentCase):
    def paused(self):
        entered, go = threading.Event(), threading.Event()
        self.child('Task A.', gated(entered, go, piece(calls=[call('kit_read', key='x')]), done()),
                   answering(piece('A found 1.'), done()))
        task = self.start([piece(calls=[spawn('Task A.', name='a')]), done()],
                          [piece(calls=[wait('a', seconds=60)]), done()])
        self.assertTrue(entered.wait(WAIT))
        self.assertEqual(self.engine.pause({'taskId': task['id']}), {})
        go.set()
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        child_id = self.child_id(task['id'], 'a')
        suspended, = self.ended_of(task['id'], child_id)
        self.assertEqual((suspended['type'], suspended['outcome']['type']), (ev.SUBAGENT_FINISHED, 'suspended'))
        waited, = self.results_of(task['id'], subagents.WAIT)
        self.assertEqual([one['state'] for one in waited['agents']], ['working'])
        self.assertWellFormed(task['id'])
        return task, child_id

    def carry_on(self, task):
        self.script += [answering(piece(calls=[wait('a', seconds=60)]), done()), answering(piece('Done.'), done())]
        item, = self.closing(task['id'])['outcome']['interrupts']
        self.assertEqual(item['reason'], ev.PAUSED)
        self.engine.send(test_engine.answer(task['id'], [ev.resume_entry(item['id'], ev.RESOLVED)],
                                            int(self.task(task['id'])['generation'])))
        return self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)

    def check_went_on(self, task, child_id):
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        # Announced again, first in the stretch, under its id and its call; then ended with its answer.
        stretches = [index for index, (_s, event) in enumerate(self.stored(task['id']))
                     if event['type'] == ev.RUN_STARTED]
        after = [event for _s, event in self.stored(task['id'])[stretches[-1] + 1:]]
        self.assertEqual((after[0]['type'], after[0]['subagentRunId']), (ev.SUBAGENT_STARTED, child_id))
        self.assertEqual([event['type'] for event in self.ended_of(task['id'], child_id)],
                         [ev.SUBAGENT_FINISHED, ev.SUBAGENT_FINISHED])
        waited = self.results_of(task['id'], subagents.WAIT)
        self.assertEqual([(one['state'], one.get('answer'), one['turns']) for one in waited[-1]['agents']],
                         [('ended', 'A found 1.', 2)])
        # The child's second request is its task, its first turn and its call's result.
        first, second = self.asked['Task A.']
        self.assertEqual([message['role'] for message in second['messages']], ['system', 'user', 'assistant', 'tool'])
        self.assertEqual(self.kit['kit_read'].calls, [{'key': 'x'}])
        self.assertWellFormed(task['id'])

    def test_a_pause_while_a_child_works_and_its_going_on_from_the_log(self):
        task, child_id = self.paused()
        self.check_went_on(self.carry_on(task), child_id)

    def test_a_new_engine_on_the_same_store_goes_on(self):
        task, child_id = self.paused()
        self.restart()
        self.check_went_on(self.carry_on(task), child_id)


class SpawnTests(SubagentCase):
    def test_a_child_is_offered_no_spawn_agent_and_a_call_of_it_is_unknown(self):
        self.child('Task A.', answering(piece(calls=[spawn('Deeper.')]), done()), answering(piece('A.'), done()))
        task = self.go([piece(calls=[spawn('Task A.', name='a')]), done()],
                       [piece(calls=[wait('a', seconds=30)]), done()], [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        first, second = self.asked['Task A.']
        self.assertNotIn(subagents.SPAWN, self.offered(first))
        self.assertNotIn(subagents.WAIT, self.offered(first))
        self.assertEqual(len(self.calls), 3)  # the parent's requests alone: no child of a child was asked
        self.assertEqual(len(self.started(task['id'])), 1)
        self.assertIn('spawn_agent', second['messages'][-1]['content'])
        self.assertWellFormed(task['id'])

    def test_one_spawn_over_the_number_at_once_is_told_to_wait(self):
        self.db.settings.set('limits.agents_at_once', 1)
        entered = threading.Event()
        self.child('Task A.', waiting(entered))
        task = self.start([piece(calls=[spawn('Task A.', name='a')]), done()],
                          [piece(calls=[spawn('Task B.', name='b')]), done()], [piece('Done.'), done()])
        self.assertTrue(entered.wait(WAIT))
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual([event['name'] for event in self.started(task['id'])], ['a'])
        refused = self.results_of(task['id'], subagents.SPAWN)[1]
        self.assertEqual(refused, '1 sub-agent is working, the most this run allows at once. Wait for one to end '
                                  'with wait_agent, then start another.')
        self.assertWellFormed(task['id'])

    def test_a_child_s_call_that_would_ask_is_refused_in_words(self):
        self.child('Task A.', answering(piece(calls=[call('kit_write', key='k', lines=['x'])]), done()),
                   answering(piece('Could not write.'), done()))
        task = self.go([piece(calls=[spawn('Task A.', name='a')]), done()],
                       [piece(calls=[wait('a', seconds=30)]), done()], [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.kit['kit_write'].calls, [])
        second = self.asked['Task A.'][1]
        self.assertEqual(second['messages'][-1]['content'],
                         'The call to kit_write needs approval, and nobody is there to approve it.')
        self.assertNotIn('interrupts', self.closing(task['id'])['outcome'])  # nobody was asked
        waited, = self.results_of(task['id'], subagents.WAIT)
        self.assertEqual(waited['agents'][0]['answer'], 'Could not write.')
        self.assertWellFormed(task['id'])

    def test_a_child_s_model_by_role_and_by_an_allowed_model_and_one_not_allowed_refused(self):
        self.db.settings.bind_role('writer', 'b52e', 'two')
        self.child('Task A.', answering(piece('A.'), done()))
        self.child('Task B.', answering(piece('B.'), done()))
        task = self.go([piece(calls=[spawn('Task A.', name='a', role='writer'),
                                     spawn('Task B.', name='b', model={'host': 'b52e', 'name': 'two'})]), done()],
                       [piece(calls=[wait('a', seconds=30)]), done()], [piece(calls=[wait('b', seconds=30)]), done()],
                       [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual([self.asked[name][0]['model'] for name in ('Task A.', 'Task B.')], ['two', 'two'])
        targets = {event['name']: event['metadata'][ev.TUREEN][subagents.KEY]['target']
                   for event in self.started(task['id'])}
        self.assertEqual({name: (found['hostId'], found['model']) for name, found in targets.items()},
                         {'a': ('b52e', 'two'), 'b': ('b52e', 'two')})
        self.assertWellFormed(task['id'])
        # A model the run may not use is refused on the parent's call, and no child starts.
        self.db.settings.remove_allowed_model('agent')
        self.db.settings.add_allowed_model('agent', 'a41d')
        task = self.go([piece(calls=[spawn('Task C.', model={'host': 'b52e', 'name': 'two'})]), done()],
                       [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.ended(task['id']), [(subagents.SPAWN, 'refused', 'model')])
        self.assertEqual(self.started(task['id']), [])
        self.assertWellFormed(task['id'])

    def test_tools_narrowed_and_a_name_the_parent_lacks_refused(self):
        self.child('Task A.', answering(piece('A.'), done()))
        task = self.go([piece(calls=[spawn('Task A.', name='a', tools=['kit_read'])]), done()],
                       [piece(calls=[spawn('Task B.', name='b', tools=['kit_execute'])]), done()],
                       [piece(calls=[wait('a', seconds=30)]), done()], [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.offered(self.asked['Task A.'][0]), ['kit_read'])
        refused = self.results_of(task['id'], subagents.SPAWN)[1]
        self.assertEqual(refused, 'kit_execute is not among your tools, so a sub-agent cannot have it. Yours are: '
                                  'kit_read, kit_write.')
        self.assertEqual([event['name'] for event in self.started(task['id'])], ['a'])
        self.assertWellFormed(task['id'])

    def test_a_spawn_is_counted_against_maximum_tool_calls(self):
        self.db.settings.set('limits.max_tool_calls', 1)
        self.child('Task A.', answering(piece('A.'), done()))
        task = self.go([piece(calls=[spawn('Task A.', name='a')]), done()],
                       [piece(calls=[wait('a', seconds=30)]), done()])
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        item, = self.closing(task['id'])['outcome']['interrupts']
        self.assertEqual(item['reason'], ev.LIMIT)
        self.assertIn('limits.max_tool_calls', json.dumps(item))
        self.assertWellFormed(task['id'])
        self.engine.cancel_task({'id': task['id']})
        self.reach(task['id'], *rec.TERMINAL)
        self.assertWellFormed(task['id'])


class WaitTests(SubagentCase):
    def test_waits_that_came_back_with_nothing_are_no_moves_and_are_not_counted(self):
        entered = threading.Event()
        self.child('Task A.', waiting(entered))
        task = self.start([piece(calls=[spawn('Task A.', name='a')]), done()],
                          *[[piece(calls=[wait('a', seconds=1)]), done()]] * 4, [piece('Gave up.'), done()])
        self.assertTrue(entered.wait(WAIT))
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertNotIn('stuck', self.ours(self.closing(task['id'])))  # four same calls, with one result, are no loop
        self.assertEqual(self.answer_text(task['id']), [rec.text_part('Gave up.')])
        waits = self.waits(task['id'])
        self.assertEqual([only_waited(ours) for ours in waits], [True] * 4)
        self.assertEqual([ours['facts'] for ours in waits], [{WAITING: True}] * 4)
        self.assertEqual(self.made(task['id']), 1)  # the spawn alone
        self.assertEqual([[one['state'] for one in found['agents']] for found in self.results_of(task['id'],
                                                                                                  subagents.WAIT)],
                         [['working']] * 4)
        self.assertWellFormed(task['id'])

    def test_a_wait_with_no_agents_after_one_ended_waits_for_the_other(self):
        entered, go = threading.Event(), threading.Event()
        self.child('Task A.', answering(piece('A.'), done()))
        self.child('Task B.', gated(entered, go, piece('B.'), done()))
        task = self.start([piece(calls=[spawn('Task A.', name='a'), spawn('Task B.', name='b')]), done()],
                          [piece(calls=[wait('a', seconds=30)]), done()], [piece(calls=[wait(seconds=30)]), done()],
                          [piece('Both.'), done()])
        self.assertTrue(entered.wait(WAIT))
        test_engine.until(lambda: len([event for event in self.stored_of(task['id'], ev.TOOL_CALL_START)
                                       if event['toolCallName'] == subagents.WAIT]) == 2)
        threading.Event().wait(0.5)  # the second wait has begun, with a ended and b working
        go.set()
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        first, second = self.results_of(task['id'], subagents.WAIT)
        self.assertEqual([(one['name'], one['state']) for one in first['agents']], [('a', 'ended')])
        self.assertEqual([(one['name'], one['state'], one.get('answer')) for one in second['agents']],
                         [('a', 'ended', 'A.'), ('b', 'ended', 'B.')])
        # A wait that gave an ending is a call as any: the two spawns and the two waits.
        self.assertEqual([only_waited(ours) for ours in self.waits(task['id'])], [False, False])
        self.assertEqual(self.made(task['id']), 4)
        self.assertWellFormed(task['id'])

    def test_a_wait_for_a_name_that_is_none_is_refused_in_words(self):
        self.child('Task A.', answering(piece('A.'), done()))
        task = self.go([piece(calls=[spawn('Task A.', name='a')]), done()],
                       [piece(calls=[wait('zed', seconds=30)]), done()], [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.results_of(task['id'], subagents.WAIT),
                         ['No sub-agent of this run is named zed. Its sub-agents are: a.'])
        self.assertWellFormed(task['id'])

    def test_the_default_name_is_the_next_free_one(self):
        for task_text in ('Task A.', 'Task B.', 'Task C.'):
            self.child(task_text, answering(piece('Done.'), done()))
        task = self.go([piece(calls=[spawn('Task A.', name='agent-2')]), done()],
                       [piece(calls=[spawn('Task B.')]), done()], [piece(calls=[spawn('Task C.', name='agent-2')]), done()],
                       [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        # The second is the run's second: agent-2 is taken, so agent-3; the third asks for a name taken: agent-4.
        self.assertEqual([event['name'] for event in self.started(task['id'])], ['agent-2', 'agent-3', 'agent-4'])
        self.assertEqual([found['name'] for found in self.results_of(task['id'], subagents.SPAWN)],
                         ['agent-2', 'agent-3', 'agent-4'])
        self.assertWellFormed(task['id'])


class StretchTests(SubagentCase):
    def test_a_question_of_the_parent_s_while_a_child_works_suspends_it_and_both_go_on_after_the_answer(self):
        held = self.kit['kit_wait']
        self.child('Task A.', answering(piece(calls=[{'function': {'name': 'kit_wait', 'arguments': {}}}]), done()),
                   answering(piece('A done.'), done()))
        task = self.start([piece(calls=[spawn('Task A.', name='a')]), done()],
                          [piece(calls=[call('kit_write', key='k', lines=['x'])]), done()], tools=[*ON, 'kit_wait'])
        self.assertTrue(held.reached.wait(WAIT))
        test_engine.until(lambda: self.hubs and self.hubs[-1].suspending)
        held.release()
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        child_id = self.child_id(task['id'], 'a')
        suspended, = self.ended_of(task['id'], child_id)
        self.assertEqual(suspended['outcome']['type'], 'suspended')
        self.assertWellFormed(task['id'])
        self.script += [answering(piece(calls=[wait('a', seconds=30)]), done()), answering(piece('Done.'), done())]
        task = self.respond(task['id'], 'allow_once')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.kit['kit_write'].calls, [{'key': 'k', 'lines': ['x']}])
        waited, = self.results_of(task['id'], subagents.WAIT)
        self.assertEqual([(one['state'], one.get('answer')) for one in waited['agents']], [('ended', 'A done.')])
        self.assertEqual(len(self.asked['Task A.']), 2)
        self.assertWellFormed(task['id'])

    def test_a_child_ended_at_maximum_tool_calls_says_so_to_the_parent_and_the_run_goes_on(self):
        self.db.settings.set('limits.max_tool_calls', 3)
        self.child('Task A.', answering(piece(calls=[call('kit_read', key=key) for key in 'abc']), done()))
        entered, go = threading.Event(), threading.Event()
        self.script += [answering(piece(calls=[spawn('Task A.', name='a')]), done()),
                        gated(entered, go, piece(calls=[wait('a', seconds=30)]), done())]
        task = self.sent(send_params('Do it.', TARGET, tools=ON))
        self.assertTrue(entered.wait(WAIT))
        child_id = self.child_id(task['id'], 'a')
        test_engine.until(lambda: self.ended_of(task['id'], child_id))
        finished, = self.ended_of(task['id'], child_id)
        self.assertEqual(finished['metadata'][ev.TUREEN]['limit'], {'key': 'limits.max_tool_calls', 'value': 3})
        go.set()
        # The parent's wait is over the limit too: it is asked about, raised, and the wait gives the child's end.
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        self.script.append(answering(piece('Done.'), done()))
        task = self.respond(task['id'], LIMIT_RAISE)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        waited, = self.results_of(task['id'], subagents.WAIT)
        one, = waited['agents']
        self.assertEqual(one['state'], 'ended')
        self.assertEqual(one['note'], 'It stopped at the limit limits.max_tool_calls (3), which nobody raised; its '
                                      'answer is the last thing it said.')
        self.assertWellFormed(task['id'])

    def test_a_child_s_calls_are_nothing_of_the_parent_s_requests(self):
        self.child('Task A.', answering(piece(calls=[call('kit_read', key='childkey')]), done()),
                   answering(piece('A.'), done()))
        task = self.go([piece(calls=[spawn('Task A.', name='a')]), done()],
                       [piece(calls=[wait('a', seconds=30)]), done()], [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.kit['kit_read'].calls, [{'key': 'childkey'}])
        for request in self.calls:
            self.assertNotIn('childkey', json.dumps(request['messages']))
        self.assertIn('childkey', json.dumps(self.asked['Task A.'][1]['messages']))
        self.assertWellFormed(task['id'])

    def test_an_answer_ended_before_a_pause_is_read_back_after_it_and_the_pause_holds_the_child_s_usage(self):
        self.child('Task A.', answering(piece('A found 1.'), done(4, 1)))
        entered, go = threading.Event(), threading.Event()
        self.script += [answering(piece(calls=[spawn('Task A.', name='a')]), done(10, 2)),
                        gated(entered, go, piece(calls=[call('kit_read', key='x')]), done(10, 2))]
        task = self.sent(send_params('Do it.', TARGET, tools=ON))
        self.assertTrue(entered.wait(WAIT))
        child_id = self.child_id(task['id'], 'a')
        test_engine.until(lambda: self.ended_of(task['id'], child_id))
        self.engine.pause({'taskId': task['id']})
        go.set()
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        usage, = self.closing(task['id'])['usage']
        self.assertEqual((usage['inputTokens'], usage['outputTokens']), (10 + 10 + 4, 2 + 2 + 1))
        self.script += [answering(piece(calls=[wait('a', seconds=30)]), done()), answering(piece('Done.'), done())]
        item, = self.closing(task['id'])['outcome']['interrupts']
        self.engine.send(test_engine.answer(task['id'], [ev.resume_entry(item['id'], ev.RESOLVED)],
                                            int(self.task(task['id'])['generation'])))
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        waited, = self.results_of(task['id'], subagents.WAIT)
        self.assertEqual([(one['state'], one['answer']) for one in waited['agents']], [('ended', 'A found 1.')])
        self.assertIsNot(self.hubs[-1], self.hubs[0])  # read back by the second stretch's hub, from the artifact
        self.assertEqual(len(self.asked['Task A.']), 1)
        self.assertWellFormed(task['id'])

    def test_a_stop_while_the_parent_s_answer_waits_on_a_child_mid_call(self):
        stubborn = self.kit['kit_stubborn']
        self.child('Task A.', answering(piece(calls=[{'function': {'name': 'kit_stubborn', 'arguments': {}}}]), done()))
        entered, go = threading.Event(), threading.Event()
        self.script += [answering(piece(calls=[spawn('Task A.', name='a')]), done()),
                        gated(entered, go, piece('Done without it.'), done())]
        task = self.sent(send_params('Do it.', TARGET, tools=[*ON, 'kit_stubborn']))
        self.assertTrue(stubborn.reached.wait(WAIT))
        self.assertTrue(entered.wait(WAIT))
        go.set()
        hub = self.hubs[-1]
        child_id = self.child_id(task['id'], 'a')
        test_engine.until(lambda: hub.children[child_id].context.stopped)  # the parent's answer is being settled
        errors: list = []

        def stop():
            try:
                self.engine.cancel_task({'id': task['id']})
            except Exception as exc:  # the run may have finished first
                errors.append(exc)
        stopping = threading.Thread(target=stop, name='TestStop')
        stopping.start()
        test_engine.until(lambda: hub.context.stopping)
        stubborn.release()
        stopping.join(WAIT)
        self.assertFalse(stopping.is_alive())
        task = self.reach(task['id'], *rec.TERMINAL)
        events = self.assertWellFormed(task['id'])
        ended, = self.ended_of(task['id'], child_id)
        self.assertEqual((ended['type'], ended.get('code')), (ev.SUBAGENT_ERROR, 'cancelled'))
        self.assertFalse([event for event in events if event['type'] == ev.SUBAGENT_FINISHED
                          and (event.get('outcome') or {}).get('type') == 'suspended'])
        self.assertIn(task['status']['state'], (rec.COMPLETED, rec.CANCELED))

    def test_a_child_asks_what_is_loaded_after_its_own_first_request(self):
        self.child('Task A.', answering(piece(calls=[call('kit_read', key='a')]), done()),
                   answering(piece('A.'), done()))
        task = self.go([piece(calls=[spawn('Task A.', name='a')]), done()],
                       [piece(calls=[wait('a', seconds=30)]), done()], [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        child = [entry for entry in self.order if entry in (('chat', 'Task A.'), ('running', 'TureenSubagent'))]
        self.assertEqual(child, [('chat', 'Task A.'), ('running', 'TureenSubagent'), ('chat', 'Task A.')])
        self.assertWellFormed(task['id'])

    def test_the_placeholders_are_in_no_list_and_a_tool_run_of_one_ends_in_words(self):
        names = [tool['name'] for tool in self.engine.list_tools({})['tools']]
        names += [tool['name'] for tool in self.engine.list_tools({'preset': 'conductor'})['tools']]
        task = self.go([piece('Done.'), done()])  # an agent's session with them switched on
        names += [tool['name'] for tool in self.engine.list_tools({'contextId': task['contextId']})['tools']]
        self.assertIn('kit_read', names)
        self.assertNotIn(subagents.SPAWN, names)
        self.assertNotIn(subagents.WAIT, names)
        task = self.engine.send(tool_run.send_params(subagents.SPAWN, {'task': 'x'}))
        task = self.reach(task['id'], *rec.TERMINAL)
        self.assertIn(subagents.placeholder(subagents.SPAWN), json.dumps(self.stored(task['id'])))
        self.assertWellFormed(task['id'])


class PlaceholderTests(unittest.TestCase):
    def test_the_placeholders_are_named_only_and_refuse_in_words(self):
        self.assertIn(tool_registry.AGENTS, tool_registry.NAMED_ONLY)
        registry = tool_registry.ToolRegistry()
        registry.register(tool_registry.AGENTS, subagents.agent_tools())
        self.assertEqual(registry.listed(), [])
        self.assertEqual(registry.listed((tool_registry.AGENTS,)), [subagents.SPAWN, subagents.WAIT])
        from src.tools.types import ToolContext, ToolError
        for tool in subagents.agent_tools():
            with self.subTest(tool=tool.name), self.assertRaises(ToolError) as raised:
                tool.risk({'task': 'x'}, ToolContext())
            self.assertEqual(str(raised.exception), subagents.placeholder(tool.name))

    def test_each_answer_is_cut_then_cut_evenly_to_fit(self):
        long = 'x' * 20000
        shown = subagents.Agents._shown([{'name': 'a', 'answer': long, 'handle': 'text#1'},
                                         {'name': 'b', 'answer': 'short', 'handle': 'text#2'}])
        self.assertTrue(shown[0]['answer'].startswith('x' * subagents.SHOWN))
        self.assertIn('text#1', shown[0]['answer'])
        self.assertEqual(shown[1]['answer'], 'short')
        many = subagents.Agents._shown([{'name': str(n), 'answer': long, 'handle': f'text#{n}'} for n in range(8)])
        size = len(json.dumps({'agents': many}, ensure_ascii=False, separators=(',', ':')).encode('utf-8'))
        self.assertLessEqual(size, subagents.CONTENT_BYTES)
        self.assertEqual(len({len(found['answer']) for found in many}), 1)


EXCLUDED: dict = {}
engine_modes.over_socket(globals(), test_engine.EngineCase, EXCLUDED)


if __name__ == '__main__':
    unittest.main()
