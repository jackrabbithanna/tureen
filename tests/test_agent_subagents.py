"""Sub-agents in an agent's run (step 10, WP-257 and WP-258): the five tools through the engine with a scripted host,
each agent's requests told apart by their task. Two children waited for, one that fails, one stopped alone, a pause and
a new engine while one works, the number at once, the contexts each model is sent, a child that has nobody to ask, its
model by role and by name, its tools narrowed, the count of calls, `tureen history show`; a message to a working child,
one that interrupts its reply or its round, one to an ended child in the same stretch and a later one, a close of a
working one and an ended one, `list_agents`, the parent told once and the requests that tell it, the run that waits for
its agents through an early answer, a stop, a pause, a message and the turn limit; every log well formed, and every
thread a test starts ended at a deadline."""
import json
import threading
import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import patch

import engine_modes
import test_engine
from engine_kind import WAIT
from src.agent import subagents
from src.agent import loop
from src.agent.loop import replies, send_params, state
from src import tool_run
from src.cli import history
from src.chat_run import INTERRUPTED
from src.engine import events as ev
from src.engine import reader as rd
from src.engine import records as rec
from src.tools import registry as tool_registry
from src.tools.executor import LIMIT_RAISE, Executor
from src.tools.types import PAID, READ, WAITING, Risk, only_waited
from test_agent_loop import TARGET, AgentCase, serialised
from test_agent_stuck import gated
from test_chat_run import answering, broken, call, done, piece, waiting

ON = ['kit_read', 'kit_write', *subagents.NAMES]


def spawn(task, **fields):
    return {'function': {'name': subagents.SPAWN, 'arguments': {'task': task, **fields}}}


def wait(*agents, **fields):
    return {'function': {'name': subagents.WAIT, 'arguments': {**({'agents': list(agents)} if agents else {}),
                                                                 **fields}}}


def send(agent, message, **fields):
    return {'function': {'name': subagents.SEND, 'arguments': {'agent': agent, 'message': message, **fields}}}


def close(agent):
    return {'function': {'name': subagents.CLOSE, 'arguments': {'agent': agent}}}


def listing():
    return {'function': {'name': subagents.LIST, 'arguments': {}}}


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

    def start(self, *replies, tools=ON, prompt='Do it.', profile='tab'):
        self.script += [answering(*chunks) for chunks in replies]
        return self.sent(send_params(prompt, TARGET, tools=tools), profile)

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

    def told(self, task_id):
        """The parent's messages that told it a child ended: (the child's id, the words), in order."""
        return [(item['fields']['metadata'][ev.TUREEN][subagents.TOLD], item['fields']['text'])
                for item in rd.find_all(self.tree(task_id), rd.MESSAGE)
                if item['fields']['role'] == 'user' and item['fields'].get('owner') is None
                and subagents.TOLD in ((item['fields'].get('metadata') or {}).get(ev.TUREEN) or {})]

    def assertToldOnce(self, task_id):
        """Each ending of a child is told the parent at most once, and never once a wait gave it or after a close:
        read from the log in order. The children told of, in order."""
        starts = {event['toolCallId']: event['toolCallName'] for event in self.stored_of(task_id, ev.TOOL_CALL_START)}
        pending: dict = {}
        told = []
        for _s, event in self.stored(task_id):
            kind, owner = event['type'], event.get('subagentRunId')
            if kind == ev.SUBAGENT_STARTED:
                pending[owner] = False
            elif kind in (ev.SUBAGENT_FINISHED, ev.SUBAGENT_ERROR):
                pending[owner] = (event.get('outcome') or {}).get('type') != 'suspended' and event.get('code') != 'closed'
            elif kind == ev.TOOL_CALL_RESULT and owner is None and starts.get(event['toolCallId']) in (
                    subagents.WAIT, subagents.CLOSE) and event['content'].startswith('{'):
                found = json.loads(event['content'])
                for one in found.get('agents', [found]):
                    if one.get('state') != 'working':
                        pending[one['agent']] = False
            elif kind == ev.TEXT_MESSAGE_START and owner is None and event.get('role') == 'user':
                child = self.ours(event).get(subagents.TOLD)
                if child is not None:
                    self.assertTrue(pending.get(child), f'{child} was told of an ending given or told already')
                    pending[child] = False
                    told.append(child)
        return told

    def log_of(self, task_id):
        return SimpleNamespace(history=lambda: self.stored(task_id))

    def replied(self, task_id, count):
        """Wait until the parent has given `count` replies, each ended."""
        test_engine.until(lambda: len([ours for _id, ours in replies(self.log_of(task_id)) if ours.get('status')])
                          >= count)

    def steer(self, task_id, text):
        message = rec.message(str(uuid.uuid4()), rec.ROLE_USER, [rec.text_part(text)], task_id=task_id)
        return self.engine.send(rec.send_params(message))

    def carry_on(self, task_id):
        """Answer the run's pause."""
        item, = self.closing(task_id)['outcome']['interrupts']
        self.assertEqual(item['reason'], ev.PAUSED)
        self.engine.send(test_engine.answer(task_id, [ev.resume_entry(item['id'], ev.RESOLVED)],
                                            int(self.task(task_id)['generation'])))
        return self.reach(task_id, *rec.TERMINAL, *rec.WAITING)

    def ended_words(self, task_id, child_id, name):
        finished = [event for event in self.ended_of(task_id, child_id) if event['type'] == ev.SUBAGENT_FINISHED]
        return subagents.ENDED_WORDS.format(name=name, handle=finished[-1]['result']['handle'])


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
        # A child may end before the parent's next request, which then tells it so (WP-258) before a wait gives it.
        told = [words for _id, words in self.told(task_id)]
        self.assertIn([message['role'] for message in self.calls[-1]['messages'] if message['content'] not in told],
                      [['system', 'user', 'assistant', 'tool', 'tool', 'assistant', 'tool', 'assistant', 'tool']])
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
        # Each ending was told at most once, or given by its wait first; the parent is asked no more for either.
        self.assertLessEqual(set(self.assertToldOnce(task_id)), {ids['a'], ids['b']})
        self.assertEqual(len(self.calls), 4)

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
        entered, go = threading.Event(), threading.Event()
        self.child('Task A.', gated(entered, go, piece('A.'), done()))
        task = self.start([piece(calls=[spawn('Task A.', name='a')]), done()],
                          [piece(calls=[spawn('Task B.', name='b')]), done()], [piece(calls=[wait('a')]), done()],
                          [piece('Done.'), done()])
        self.assertTrue(entered.wait(WAIT))
        test_engine.until(lambda: len(self.results_of(task['id'], subagents.SPAWN)) == 2)
        go.set()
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
                          *[[piece(calls=[wait('a', seconds=1)]), done()]] * 4, [piece(calls=[close('a')]), done()],
                          [piece('Gave up.'), done()])
        self.assertTrue(entered.wait(WAIT))
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertNotIn('stuck', self.ours(self.closing(task['id'])))  # four same calls, with one result, are no loop
        self.assertEqual(self.answer_text(task['id']), [rec.text_part('Gave up.')])
        waits = self.waits(task['id'])
        self.assertEqual([only_waited(ours) for ours in waits], [True] * 4)
        self.assertEqual([ours['facts'] for ours in waits], [{WAITING: True}] * 4)
        self.assertEqual(self.made(task['id']), 2)  # the spawn and the close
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
        # The two spawns ran at once: the children in the order each was started.
        self.assertEqual(sorted((one['name'], one['state'], one.get('answer')) for one in second['agents']),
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

    def test_a_stop_while_the_run_s_answer_at_a_limit_waits_on_a_child_mid_call(self):
        # The run completes at the turn limit with nobody to ask while a child is in a call that takes no notice of its
        # stop: the run's answer is kept under its hold as the child is stopped, and a stop of the run comes then.
        self.db.settings.set('limits.max_turns', 2)
        stubborn = self.kit['kit_stubborn']
        self.child('Task A.', answering(piece(calls=[{'function': {'name': 'kit_stubborn', 'arguments': {}}}]), done()))
        entered, go = threading.Event(), threading.Event()
        self.script += [answering(piece(calls=[spawn('Task A.', name='a')]), done()),
                        gated(entered, go, piece('Read.', calls=[call('kit_read', key='x')]), done())]
        task = self.sent(send_params('Do it.', TARGET, tools=[*ON, 'kit_stubborn']), 'cli')
        self.assertTrue(stubborn.reached.wait(WAIT))
        self.assertTrue(entered.wait(WAIT))
        go.set()
        hub = self.hubs[-1]
        child_id = self.child_id(task['id'], 'a')
        test_engine.until(lambda: hub.children[child_id].context.stopped)  # the run's answer is being settled
        errors: list = []

        def stop():
            try:
                self.engine.cancel_task({'id': task['id']})
            except Exception as exc:  # the run may have finished first
                errors.append(exc)
        stopping = threading.Thread(target=stop, name='TestStop')
        stopping.start()
        test_engine.until(lambda: hub.context.stopping or self.state(task['id']) in rec.TERMINAL)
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
        for name in subagents.NAMES:
            self.assertNotIn(name, names)
        task = self.engine.send(tool_run.send_params(subagents.SPAWN, {'task': 'x'}))
        task = self.reach(task['id'], *rec.TERMINAL)
        self.assertIn(subagents.placeholder(subagents.SPAWN), json.dumps(self.stored(task['id'])))
        self.assertWellFormed(task['id'])


class SendTests(SubagentCase):
    def test_a_message_to_a_working_child_is_taken_at_its_next_step(self):
        entered, go = threading.Event(), threading.Event()
        self.child('Task A.', gated(entered, go, piece(calls=[call('kit_read', key='x')]), done()),
                   answering(piece('A did both.'), done()))
        task = self.start([piece(calls=[spawn('Task A.', name='a')]), done()],
                          [piece(calls=[send('a', 'Also read y.')]), done()],
                          [piece(calls=[wait('a', seconds=30)]), done()], [piece('Done.'), done()])
        self.assertTrue(entered.wait(WAIT))
        test_engine.until(lambda: self.results_of(task['id'], subagents.SEND))
        go.set()
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        child_id = self.child_id(task['id'], 'a')
        self.assertEqual(self.results_of(task['id'], subagents.SEND),
                         [{'agent': child_id, 'name': 'a', 'state': 'working'}])
        _first, second = self.asked['Task A.']
        self.assertEqual([message['role'] for message in second['messages']],
                         ['system', 'user', 'assistant', 'tool', 'user'])
        self.assertEqual(second['messages'][-1]['content'], 'Also read y.')
        # Written as the child's own between its turns, after its round's result: never inside a turn.
        events = self.assertWellFormed(task['id'])
        own = [(event['type'], event.get('role') or event.get('stepName')) for event in events
               if event.get('subagentRunId') == child_id and event['type'] in (
                   ev.TEXT_MESSAGE_START, ev.STEP_STARTED, ev.STEP_FINISHED, ev.TOOL_CALL_RESULT)]
        self.assertEqual(own, [(ev.TEXT_MESSAGE_START, 'user'), (ev.STEP_STARTED, 'turn 1'),
                               (ev.TEXT_MESSAGE_START, 'assistant'), (ev.TOOL_CALL_RESULT, None),
                               (ev.STEP_FINISHED, 'turn 1'), (ev.TEXT_MESSAGE_START, 'user'),
                               (ev.STEP_STARTED, 'turn 2'), (ev.TEXT_MESSAGE_START, 'assistant'),
                               (ev.STEP_FINISHED, 'turn 2')])
        waited, = self.results_of(task['id'], subagents.WAIT)
        self.assertEqual(waited['agents'][0]['answer'], 'A did both.')

    def test_an_interrupt_cuts_the_child_s_reply_which_is_kept_and_never_sent_and_the_child_goes_on(self):
        entered, asking, go = threading.Event(), threading.Event(), threading.Event()
        self.child('Task A.', waiting(entered, before=[piece('Half an answ')]),
                   answering(piece('B instead.'), done()))
        self.script += [answering(piece(calls=[spawn('Task A.', name='a')]), done()),
                        gated(asking, go, piece(calls=[send('a', 'Do b instead.', interrupt=True)]), done()),
                        answering(piece(calls=[wait('a', seconds=30)]), done()), answering(piece('Done.'), done())]
        task = self.sent(send_params('Do it.', TARGET, tools=ON))
        self.assertTrue(entered.wait(WAIT))
        self.assertTrue(asking.wait(WAIT))
        go.set()
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        child_id = self.child_id(task['id'], 'a')
        _first, second = self.asked['Task A.']
        self.assertNotIn('Half an answ', json.dumps(second['messages']))
        self.assertNotIn('assistant', [message['role'] for message in second['messages']])
        self.assertEqual(second['messages'][-1]['content'], 'Do b instead.')
        # The cut reply is kept, closed stopped and marked; it is no failed request, and is not sent back.
        cut = [self.ours(event) for event in self.stored_of(task['id'], ev.TEXT_MESSAGE_END)
               if event.get('subagentRunId') == child_id and self.ours(event).get(INTERRUPTED)]
        self.assertEqual([(ours['status'], ours[INTERRUPTED]) for ours in cut], [('stopped', True)])
        failed, again, dropped = state(self.log_of(task['id']), owner=child_id)
        self.assertEqual((failed, again, len(dropped)), (0, None, 1))
        # The same sub-agent, under the same id, never ended by the interrupt.
        self.assertEqual(len([event for event in self.started(task['id']) if event['subagentRunId'] == child_id]), 1)
        self.assertEqual([event['type'] for event in self.ended_of(task['id'], child_id)], [ev.SUBAGENT_FINISHED])
        waited, = self.results_of(task['id'], subagents.WAIT)
        self.assertEqual(waited['agents'][0]['answer'], 'B instead.')
        # The cut reply is closed before the child's next message is written.
        events = [event for _s, event in self.stored(task['id']) if event.get('subagentRunId') == child_id]
        cut_at = next(index for index, event in enumerate(events) if event['type'] == ev.TEXT_MESSAGE_END
                      and self.ours(event).get(INTERRUPTED))
        users = [index for index, event in enumerate(events)
                 if event['type'] == ev.TEXT_MESSAGE_START and event.get('role') == 'user']
        self.assertLess(cut_at, users[1])
        self.assertWellFormed(task['id'])

    def test_an_interrupt_as_the_child_reasons_leaves_its_reasoning_with_no_later_reply(self):
        entered, asking, go = threading.Event(), threading.Event(), threading.Event()
        self.child('Task A.', waiting(entered, before=[piece(thinking='A secret plan.')]),
                   answering(piece(thinking='Thinking of b.'), piece(calls=[call('kit_read', key='x')]), done()),
                   answering(piece('B instead.'), done()))
        self.script += [answering(piece(calls=[spawn('Task A.', name='a')]), done()),
                        gated(asking, go, piece(calls=[send('a', 'Do b instead.', interrupt=True)]), done()),
                        answering(piece(calls=[wait('a', seconds=30)]), done()), answering(piece('Done.'), done())]
        task = self.sent(send_params('Do it.', TARGET, tools=ON))
        self.assertTrue(entered.wait(WAIT))
        self.assertTrue(asking.wait(WAIT))
        go.set()
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        child_id = self.child_id(task['id'], 'a')
        _first, second, third = self.asked['Task A.']
        for request in (second, third):
            self.assertNotIn('A secret plan.', json.dumps(request['messages']))
        roles = [message['role'] for message in third['messages']]
        self.assertEqual((roles[-2:], roles.count('assistant')), (['assistant', 'tool'], 1))
        self.assertIn('Thinking of b.', json.dumps(third['messages'][-2]))  # its own reasoning goes with it
        # An empty reply, closed stopped and marked, holds the reasoning that was cut; nothing it carried is written.
        events = [event for _s, event in self.stored(task['id']) if event.get('subagentRunId') == child_id]
        cut = [event for event in events if event['type'] == ev.TEXT_MESSAGE_END and self.ours(event).get(INTERRUPTED)]
        self.assertEqual([self.ours(event)['status'] for event in cut], ['stopped'])
        kinds = [event['type'] for event in events]
        self.assertLess(kinds.index(ev.REASONING_MESSAGE_START), events.index(cut[0]))
        self.assertNotIn(ev.REASONING_ENCRYPTED_VALUE, kinds)
        failed, again, dropped = state(self.log_of(task['id']), owner=child_id)
        self.assertEqual((failed, again, dropped), (0, None, {cut[0]['messageId']}))
        self.assertWellFormed(task['id'])

    def test_an_interrupt_stops_the_child_s_round_its_open_call_given_a_stopped_result(self):
        held = self.kit['kit_wait']
        asking, go = threading.Event(), threading.Event()
        self.child('Task A.', answering(piece('Waiting.', calls=[{'function': {'name': 'kit_wait', 'arguments': {}}}]),
                                        done(4, 1)),
                   answering(piece('B instead.'), done(6, 1)))
        self.script += [answering(piece(calls=[spawn('Task A.', name='a')]), done(10, 2)),
                        gated(asking, go, piece(calls=[send('a', 'Do b instead.', interrupt=True)]), done(11, 2)),
                        answering(piece(calls=[wait('a', seconds=30)]), done(12, 2)),
                        answering(piece('Done.'), done(13, 2))]
        task = self.sent(send_params('Do it.', TARGET, tools=[*ON, 'kit_wait']))
        self.assertTrue(held.reached.wait(WAIT))
        self.assertTrue(asking.wait(WAIT))
        go.set()
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        child_id = self.child_id(task['id'], 'a')
        starts = {event['toolCallId']: event for event in self.stored_of(task['id'], ev.TOOL_CALL_START)}
        result, = [event for event in self.stored_of(task['id'], ev.TOOL_CALL_RESULT)
                   if starts[event['toolCallId']]['toolCallName'] == 'kit_wait']
        self.assertEqual((result.get('subagentRunId'), self.ours(result)['ending']), (child_id, ev.ENDED_CANCELLED))
        _first, second = self.asked['Task A.']
        self.assertEqual([message['role'] for message in second['messages']],
                         ['system', 'user', 'assistant', 'tool', 'user'])
        self.assertEqual(second['messages'][3]['content'], 'Stopped')  # its result, not the words for none
        self.assertEqual(second['messages'][-1]['content'], 'Do b instead.')
        self.assertEqual([event['type'] for event in self.ended_of(task['id'], child_id)], [ev.SUBAGENT_FINISHED])
        # The call's result is written before the child's next message.
        events = [event for _s, event in self.stored(task['id']) if event.get('subagentRunId') == child_id]
        result_at = next(index for index, event in enumerate(events) if event['type'] == ev.TOOL_CALL_RESULT)
        users = [index for index, event in enumerate(events)
                 if event['type'] == ev.TEXT_MESSAGE_START and event.get('role') == 'user']
        self.assertLess(result_at, users[1])
        # What the child spent before the interrupt is the stretch's, with what it spent after.
        usage, = self.closing(task['id'])['usage']
        self.assertEqual((usage['inputTokens'], usage['outputTokens']), (10 + 11 + 12 + 13 + 4 + 6, 8 + 2))
        self.assertWellFormed(task['id'])

    def test_a_child_that_answers_while_a_message_waits_takes_it_and_has_another_turn(self):
        entered, go = threading.Event(), threading.Event()
        self.child('Task A.', gated(entered, go, piece('A found 1.'), done()), answering(piece('A found 2.'), done()))
        task = self.start([piece(calls=[spawn('Task A.', name='a')]), done()],
                          [piece(calls=[send('a', 'And the next one?')]), done()],
                          [piece(calls=[wait('a', seconds=30)]), done()], [piece('Done.'), done()])
        self.assertTrue(entered.wait(WAIT))
        test_engine.until(lambda: self.results_of(task['id'], subagents.SEND))
        go.set()
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        child_id = self.child_id(task['id'], 'a')
        _first, second = self.asked['Task A.']
        self.assertEqual(second['messages'][1:], [{'role': 'user', 'content': 'Task A.'},
                                                  {'role': 'assistant', 'content': 'A found 1.'},
                                                  {'role': 'user', 'content': 'And the next one?'}])
        self.assertEqual([event['type'] for event in self.ended_of(task['id'], child_id)], [ev.SUBAGENT_FINISHED])
        waited, = self.results_of(task['id'], subagents.WAIT)
        self.assertEqual((waited['agents'][0]['answer'], waited['agents'][0]['turns']), ('A found 2.', 2))
        self.assertWellFormed(task['id'])

    def test_a_message_to_an_ended_child_starts_it_again_on_its_history_under_its_id_in_the_same_stretch(self):
        self.child('Task A.', answering(piece('A found 1.'), done(4, 1)), answering(piece('A found 2.'), done(6, 1)))
        task = self.go([piece(calls=[spawn('Task A.', name='a')]), done(10, 1)],
                       [piece(calls=[wait('a', seconds=30)]), done(11, 1)],
                       [piece(calls=[send('a', 'And the next one?')]), done(12, 1)],
                       [piece(calls=[wait('a', seconds=30)]), done(13, 1)], [piece('Done.'), done(14, 1)])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        child_id = self.child_id(task['id'], 'a')
        # What the child spent before it was started again is the stretch's, with what it spent after.
        usage, = self.closing(task['id'])['usage']
        self.assertEqual((usage['inputTokens'], usage['outputTokens']), (10 + 11 + 12 + 13 + 14 + 4 + 6, 7))
        started = [event for event in self.started(task['id']) if event['subagentRunId'] == child_id]
        self.assertEqual(len(started), 2)
        self.assertEqual(len({event['parentToolCallId'] for event in started}), 1)
        self.assertEqual(len(self.stored_of(task['id'], ev.RUN_STARTED)), 1)
        self.assertEqual([event['type'] for event in self.ended_of(task['id'], child_id)],
                         [ev.SUBAGENT_FINISHED, ev.SUBAGENT_FINISHED])
        self.assertEqual(self.results_of(task['id'], subagents.SEND),
                         [{'agent': child_id, 'name': 'a', 'state': 'working'}])
        _first, second = self.asked['Task A.']
        self.assertEqual(second['messages'][1:], [{'role': 'user', 'content': 'Task A.'},
                                                  {'role': 'assistant', 'content': 'A found 1.'},
                                                  {'role': 'user', 'content': 'And the next one?'}])
        self.assertEqual([found['agents'][0]['answer'] for found in self.results_of(task['id'], subagents.WAIT)],
                         ['A found 1.', 'A found 2.'])
        # The reader: a further item under the spawn's call.
        items = rd.find_all(self.tree(task['id']), rd.SUBAGENT)
        self.assertEqual([item['fields']['subagentRunId'] for item in items], [child_id, child_id])
        self.assertEqual(len({item['id'] for item in items}), 2)
        self.assertToldOnce(task['id'])  # told only where it ended before the wait that gave it
        self.assertWellFormed(task['id'])

    def test_a_message_to_a_child_that_ended_in_a_stretch_before_starts_it_again_in_this_one(self):
        self.child('Task A.', answering(piece('A found 1.'), done()), answering(piece('A found 2.'), done()))
        task = self.go([piece(calls=[spawn('Task A.', name='a')]), done()],
                       [piece(calls=[wait('a', seconds=30)]), done()],
                       [piece(calls=[call('kit_write', key='k', lines=['x'])]), done()])
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        self.restart()
        self.script += [answering(piece(calls=[send('a', 'And the next one?')]), done()),
                        answering(piece(calls=[wait('a', seconds=30)]), done()), answering(piece('Done.'), done())]
        task = self.respond(task['id'], 'allow_once')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        child_id = self.child_id(task['id'], 'a')
        stretches = [index for index, (_s, event) in enumerate(self.stored(task['id']))
                     if event['type'] == ev.RUN_STARTED]
        announced = [index for index, (_s, event) in enumerate(self.stored(task['id']))
                     if event['type'] == ev.SUBAGENT_STARTED and event['subagentRunId'] == child_id]
        self.assertEqual(len(announced), 2)
        self.assertLess(announced[0], stretches[1])
        self.assertGreater(announced[1], stretches[1])
        _first, second = self.asked['Task A.']
        self.assertEqual([message['content'] for message in second['messages'][1:]],
                         ['Task A.', 'A found 1.', 'And the next one?'])
        waited = self.results_of(task['id'], subagents.WAIT)
        self.assertEqual(waited[-1]['agents'][0]['answer'], 'A found 2.')
        self.assertWellFormed(task['id'])


class CloseTests(SubagentCase):
    def test_a_working_child_and_an_ended_one_are_closed_and_nothing_more_is_sent_to_either(self):
        entered = threading.Event()
        self.child('Task A.', waiting(entered))
        self.child('Task B.', answering(piece('B.'), done()))
        task = self.start([piece(calls=[spawn('Task A.', name='a'), spawn('Task B.', name='b')]), done()],
                          [piece(calls=[wait('b', seconds=30)]), done()], [piece(calls=[close('a')]), done()],
                          [piece(calls=[close('b')]), done()], [piece(calls=[send('b', 'More.')]), done()],
                          [piece(calls=[listing()]), done()], [piece(calls=[close('a')]), done()],
                          [piece('Done.'), done()])
        self.assertTrue(entered.wait(WAIT))
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        a, b = self.child_id(task['id'], 'a'), self.child_id(task['id'], 'b')
        closed, = self.ended_of(task['id'], a)
        self.assertEqual((closed['type'], closed.get('code')), (ev.SUBAGENT_ERROR, 'closed'))
        self.assertEqual(self.results_of(task['id'], subagents.CLOSE),
                         [{'agent': a, 'name': 'a', 'state': 'closed'}, {'agent': b, 'name': 'b', 'state': 'closed'},
                          {'agent': a, 'name': 'a', 'state': 'closed'}])
        self.assertEqual(self.results_of(task['id'], subagents.SEND),
                         ['Sub-agent b is closed: nothing more can be sent to it.'])
        listed, = self.results_of(task['id'], subagents.LIST)
        self.assertEqual(sorted(listed['agents'], key=lambda one: one['name']),
                         [{'agent': a, 'name': 'a', 'state': 'closed', 'turns': 1},
                          {'agent': b, 'name': 'b', 'state': 'closed', 'turns': 1}])
        # The one closed is never told; the other only if it ended before the wait that gave it.
        self.assertNotIn(a, self.assertToldOnce(task['id']))
        self.assertEqual(len(self.calls), 8)
        self.assertEqual(self.answer_text(task['id']), [rec.text_part('Done.')])
        self.assertWellFormed(task['id'])

    def test_closed_stays_closed_after_a_question_and_a_new_engine(self):
        entered, asking, go = threading.Event(), threading.Event(), threading.Event()
        self.child('Task A.', waiting(entered))
        self.script += [answering(piece(calls=[spawn('Task A.', name='a')]), done()),
                        gated(asking, go, piece(calls=[close('a')]), done()),
                        answering(piece(calls=[call('kit_write', key='k', lines=['x'])]), done())]
        task = self.sent(send_params('Do it.', TARGET, tools=ON))
        self.assertTrue(entered.wait(WAIT))  # closed as it works
        self.assertTrue(asking.wait(WAIT))
        go.set()
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        self.restart()
        self.script += [answering(piece(calls=[listing()]), done()),
                        answering(piece(calls=[send('a', 'More.')]), done()), answering(piece('Done.'), done())]
        task = self.respond(task['id'], 'allow_once')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        listed, = self.results_of(task['id'], subagents.LIST)
        self.assertEqual([(one['name'], one['state']) for one in listed['agents']], [('a', 'closed')])
        self.assertEqual(self.results_of(task['id'], subagents.SEND),
                         ['Sub-agent a is closed: nothing more can be sent to it.'])
        self.assertEqual(len(self.started(task['id'])), 1)
        self.assertWellFormed(task['id'])


class ToldTests(SubagentCase):
    def told_scene(self):
        """A child that ends while the parent works on: its third request is the first after the ending. The
        task and the child's id."""
        ended, finish = threading.Event(), threading.Event()
        asking, go = threading.Event(), threading.Event()
        self.child('Task A.', gated(ended, finish, piece('A found 1.'), done()))
        self.script += [answering(piece(calls=[spawn('Task A.', name='a')]), done()),
                        gated(asking, go, piece('Reading.', calls=[call('kit_read', key='p')]), done())]
        task = self.sent(send_params('Do it.', TARGET, tools=ON))
        self.assertTrue(asking.wait(WAIT))  # the parent's second request is made: the child has not ended
        self.assertTrue(ended.wait(WAIT))
        finish.set()
        child_id = self.child_id(task['id'], 'a')
        test_engine.until(lambda: self.ended_of(task['id'], child_id))
        return task, child_id, go

    def test_the_parent_is_told_once_before_its_next_request_byte_for_byte_the_one_before_and_what_is_new(self):
        task, child_id, go = self.told_scene()
        self.script += [answering(piece(calls=[call('kit_read', key='q')]), done()),
                        answering(piece('A found 1, and I read p and q.'), done())]
        go.set()
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        words = self.ended_words(task['id'], child_id, 'a')
        self.assertRegex(words, r'^Sub-agent a has ended\. Its answer is kept as (text#\d+): use wait_agent to read it, '
                                r'or pass \{\{\1\}\} on\.$')
        self.assertEqual(self.told(task['id']), [(child_id, words)])
        self.assertEqual(self.assertToldOnce(task['id']), [child_id])
        self.assertEqual(len(self.calls), 4)
        self.assertNotIn(words, json.dumps(self.calls[1]['messages']))
        self.assertEqual(self.calls[2]['messages'][-1], {'role': 'user', 'content': words})
        self.assertEqual(json.dumps(self.calls[3]['messages']).count('Sub-agent a has ended.'), 1)
        # The request after the ending is the one before, the same bytes, then the reply, its result and the message.
        for before, after in ((self.calls[1], self.calls[2]), (self.calls[2], self.calls[3])):
            tools, system, messages = serialised(before)
            later_tools, later_system, later = serialised(after)
            self.assertEqual((later_tools, later_system), (tools, system))
            self.assertEqual(later[:len(messages)], messages)
        self.assertEqual([message['role'] for message in self.calls[2]['messages'][len(self.calls[1]['messages']):]],
                         ['assistant', 'tool', 'user'])
        self.assertEqual(self.answer_text(task['id']), [rec.text_part('A found 1, and I read p and q.')])
        self.assertWellFormed(task['id'])

    def test_told_once_across_a_pause_and_a_new_engine(self):
        task, child_id, go = self.told_scene()
        asking, carry = threading.Event(), threading.Event()
        self.script.append(gated(asking, carry, piece(calls=[call('kit_read', key='q')]), done()))
        go.set()
        self.assertTrue(asking.wait(WAIT))  # the third request, which told it
        self.assertEqual(self.engine.pause({'taskId': task['id']}), {})
        carry.set()
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        self.assertEqual(len(self.told(task['id'])), 1)
        self.restart()
        self.script.append(answering(piece('Done.'), done()))
        task = self.carry_on(task['id'])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.assertToldOnce(task['id']), [child_id])
        self.assertEqual(json.dumps(self.calls[-1]['messages']).count('Sub-agent a has ended.'), 1)
        self.assertWellFormed(task['id'])

    def test_a_failure_and_a_stop_are_told_in_their_words(self):
        entered = threading.Event()
        self.child('Task B.', waiting(entered))
        task = self.start([piece(calls=[spawn('Task A.', name='a', model={'host': 'a41d', 'name': 'gone'}),
                                        spawn('Task B.', name='b')]), done()], [piece('Waiting.'), done()],
                          [piece('Still waiting.'), done()], [piece('Both over.'), done()])
        self.assertTrue(entered.wait(WAIT))
        a, b = self.child_id(task['id'], 'a'), self.child_id(task['id'], 'b')
        test_engine.until(lambda: self.told(task['id']))
        self.assertEqual(self.engine.stop_subagent({'taskId': task['id'], 'subagentRunId': b}), {})
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        # Each told once, in its words; the run ends on the parent's first reply with no call after both were told.
        self.assertEqual(self.told(task['id']),
                         [(a, 'Sub-agent a failed: Selected model is no longer available.'),
                          (b, 'Sub-agent b was stopped.')])
        self.assertEqual(self.assertToldOnce(task['id']), [a, b])
        self.assertIn(self.answer_text(task['id']), ([rec.text_part('Still waiting.')], [rec.text_part('Both over.')]))
        self.assertWellFormed(task['id'])


class WaitingRunTests(SubagentCase):
    def test_a_parent_that_answers_early_is_asked_again_with_what_came_in_and_its_last_reply_is_the_answer(self):
        entered, go = threading.Event(), threading.Event()
        self.child('Task A.', gated(entered, go, piece('A found 1.'), done()))
        task = self.start([piece(calls=[spawn('Task A.', name='a')]), done()], [piece('I will wait for a.'), done()],
                          [piece('a found 1.'), done()])
        self.assertTrue(entered.wait(WAIT))
        self.replied(task['id'], 2)
        self.assertEqual(self.state(task['id']), rec.WORKING)  # the run waits for its agent
        go.set()
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        child_id = self.child_id(task['id'], 'a')
        self.assertEqual(len(self.calls), 3)
        self.assertEqual(self.calls[2]['messages'][-2:],
                         [{'role': 'assistant', 'content': 'I will wait for a.'},
                          {'role': 'user', 'content': self.ended_words(task['id'], child_id, 'a')}])
        self.assertEqual(self.answer_text(task['id']), [rec.text_part('a found 1.')])
        self.assertWellFormed(task['id'])

    def test_a_parent_that_answers_when_no_child_works_ends_the_run_at_once(self):
        self.child('Task A.', answering(piece('A.'), done()))
        task = self.go([piece(calls=[spawn('Task A.', name='a')]), done()],
                       [piece(calls=[wait('a', seconds=30)]), done()], [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.calls), 3)
        self.assertToldOnce(task['id'])
        self.assertEqual(self.answer_text(task['id']), [rec.text_part('Done.')])

    def test_a_message_kept_at_a_pause_is_in_the_log_before_the_child_s_suspension_and_taken_after(self):
        entered, go = threading.Event(), threading.Event()
        self.child('Task A.', gated(entered, go, piece(calls=[call('kit_read', key='x')]), done()),
                   answering(piece('A did both.'), done()))
        task = self.start([piece(calls=[spawn('Task A.', name='a')]), done()],
                          [piece(calls=[send('a', 'Also read y.')]), done()],
                          [piece(calls=[wait('a', seconds=60)]), done()])
        self.assertTrue(entered.wait(WAIT))
        test_engine.until(lambda: len([event for event in self.stored_of(task['id'], ev.TOOL_CALL_START)
                                       if event['toolCallName'] == subagents.WAIT]) == 1)
        self.assertEqual(self.engine.pause({'taskId': task['id']}), {})
        go.set()
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        child_id = self.child_id(task['id'], 'a')
        events = [event for _s, event in self.stored(task['id'])]
        own = [(event['type'], event.get('role')) for event in events if event.get('subagentRunId') == child_id
               and event['type'] in (ev.TEXT_MESSAGE_START, ev.TOOL_CALL_RESULT, ev.SUBAGENT_FINISHED)]
        self.assertEqual(own, [(ev.TEXT_MESSAGE_START, 'user'), (ev.TEXT_MESSAGE_START, 'assistant'),
                               (ev.TOOL_CALL_RESULT, None), (ev.TEXT_MESSAGE_START, 'user'),
                               (ev.SUBAGENT_FINISHED, None)])
        self.assertEqual(self.ended_of(task['id'], child_id)[0]['outcome']['type'], 'suspended')
        self.assertEqual(len(self.asked['Task A.']), 1)
        self.script += [answering(piece(calls=[wait('a', seconds=60)]), done()), answering(piece('Done.'), done())]
        task = self.carry_on(task['id'])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        _first, second = self.asked['Task A.']
        self.assertEqual([message['role'] for message in second['messages']],
                         ['system', 'user', 'assistant', 'tool', 'user'])
        self.assertEqual(second['messages'][-1]['content'], 'Also read y.')
        self.assertWellFormed(task['id'])

    def test_a_stop_of_the_run_while_the_parent_waits_stops_the_child(self):
        entered = threading.Event()
        self.child('Task A.', waiting(entered))
        task = self.start([piece(calls=[spawn('Task A.', name='a')]), done()], [piece('Waiting for a.'), done()])
        self.assertTrue(entered.wait(WAIT))
        self.replied(task['id'], 2)
        self.engine.cancel_task({'id': task['id']})
        task = self.reach(task['id'], *rec.TERMINAL)
        self.assertEqual(task['status']['state'], rec.CANCELED)
        stopped, = self.ended_of(task['id'], self.child_id(task['id'], 'a'))
        self.assertEqual((stopped['type'], stopped.get('code')), (ev.SUBAGENT_ERROR, 'cancelled'))
        self.assertEqual(len(self.calls), 2)
        self.assertWellFormed(task['id'])

    def test_a_pause_while_the_parent_waits_and_the_next_stretch_waits_again_with_no_request(self):
        entered, go = threading.Event(), threading.Event()
        self.child('Task A.', gated(entered, go, piece(calls=[call('kit_read', key='x')]), done()),
                   answering(piece('A found 1.'), done()))
        task = self.start([piece(calls=[spawn('Task A.', name='a')]), done()], [piece('Waiting for a.'), done()])
        self.assertTrue(entered.wait(WAIT))
        self.replied(task['id'], 2)
        self.assertEqual(self.engine.pause({'taskId': task['id']}), {})
        test_engine.until(lambda: self.hubs[-1].suspending)
        go.set()
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        child_id = self.child_id(task['id'], 'a')
        self.assertEqual(self.ended_of(task['id'], child_id)[0]['outcome']['type'], 'suspended')
        self.assertEqual(len(self.calls), 2)
        self.script.append(answering(piece('A found 1, so done.'), done()))
        task = self.carry_on(task['id'])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.calls), 3)
        self.assertEqual(self.calls[2]['messages'][-2:],
                         [{'role': 'assistant', 'content': 'Waiting for a.'},
                          {'role': 'user', 'content': self.ended_words(task['id'], child_id, 'a')}])
        self.assertEqual(self.answer_text(task['id']), [rec.text_part('A found 1, so done.')])
        self.assertWellFormed(task['id'])

    def test_a_message_to_the_run_while_the_parent_waits_is_answered_without_waiting_for_the_child(self):
        entered = threading.Event()
        self.child('Task A.', waiting(entered))
        task = self.start([piece(calls=[spawn('Task A.', name='a')]), done()], [piece('Waiting for a.'), done()],
                          [piece(calls=[close('a')]), done()], [piece('Closed it.'), done()])
        self.assertTrue(entered.wait(WAIT))
        self.replied(task['id'], 2)
        self.steer(task['id'], 'Stop waiting.')
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.calls[2]['messages'][-2:], [{'role': 'assistant', 'content': 'Waiting for a.'},
                                                          {'role': 'user', 'content': 'Stop waiting.'}])
        closed, = self.ended_of(task['id'], self.child_id(task['id'], 'a'))
        self.assertEqual(closed.get('code'), 'closed')
        self.assertEqual(self.told(task['id']), [])
        self.assertEqual(self.answer_text(task['id']), [rec.text_part('Closed it.')])
        self.assertWellFormed(task['id'])

    def test_the_turn_limit_with_a_child_at_work_is_asked_about_and_both_go_on_after_a_raise(self):
        self.db.settings.set('limits.max_turns', 2)
        entered, go = threading.Event(), threading.Event()
        self.child('Task A.', gated(entered, go, piece(calls=[call('kit_read', key='x')]), done()),
                   answering(piece('A.'), done()))
        task = self.start([piece(calls=[spawn('Task A.', name='a')]), done()],
                          [piece(calls=[call('kit_read', key='p')]), done()])
        self.assertTrue(entered.wait(WAIT))
        test_engine.until(lambda: self.hubs[-1].suspending)  # the stretch ends to ask: the child comes to its safe point
        go.set()
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        item, = self.closing(task['id'])['outcome']['interrupts']
        self.assertEqual(item['reason'], ev.LIMIT)
        child_id = self.child_id(task['id'], 'a')
        self.assertEqual(self.ended_of(task['id'], child_id)[0]['outcome']['type'], 'suspended')
        self.script += [answering(piece(calls=[wait('a', seconds=30)]), done()), answering(piece('Done.'), done())]
        task = self.respond(task['id'], LIMIT_RAISE)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        waited, = self.results_of(task['id'], subagents.WAIT)
        self.assertEqual(waited['agents'][0]['answer'], 'A.')
        self.assertWellFormed(task['id'])

    def test_the_turn_limit_with_a_child_at_work_and_nobody_to_ask_completes_and_stops_the_child(self):
        self.db.settings.set('limits.max_turns', 2)
        entered = threading.Event()
        self.child('Task A.', waiting(entered))
        task = self.start([piece(calls=[spawn('Task A.', name='a')]), done()],
                          [piece('Reading.', calls=[call('kit_read', key='p')]), done()], profile='cli')
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.ours(self.closing(task['id']))['limit'], {'key': 'limits.max_turns', 'value': 2})
        stopped, = self.ended_of(task['id'], self.child_id(task['id'], 'a'))
        self.assertEqual((stopped['type'], stopped.get('code')), (ev.SUBAGENT_ERROR, 'cancelled'))
        self.assertEqual(self.answer_text(task['id']), [rec.text_part('Reading.')])
        self.assertWellFormed(task['id'])


class MoreSendTests(SubagentCase):
    def test_a_send_to_a_child_whose_ending_was_not_told_names_its_answer_s_handle(self):
        entered, go = threading.Event(), threading.Event()
        asking, ask = threading.Event(), threading.Event()
        self.child('Task A.', gated(entered, go, piece('A found 1.'), done()), answering(piece('A found 2.'), done()))
        self.script += [answering(piece(calls=[spawn('Task A.', name='a')]), done()),
                        gated(asking, ask, piece(calls=[send('a', 'And the next one?')]), done()),
                        answering(piece(calls=[wait('a', seconds=30)]), done()), answering(piece('Done.'), done())]
        task = self.sent(send_params('Do it.', TARGET, tools=ON))
        self.assertTrue(entered.wait(WAIT))
        self.assertTrue(asking.wait(WAIT))  # the parent's request is made before the child ends: nothing told
        go.set()
        child_id = self.child_id(task['id'], 'a')
        test_engine.until(lambda: self.ended_of(task['id'], child_id))
        ask.set()
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        handle = self.ended_of(task['id'], child_id)[0]['result']['handle']
        self.assertEqual(self.results_of(task['id'], subagents.SEND),
                         [{'agent': child_id, 'name': 'a', 'state': 'working', 'handle': handle}])
        self.assertEqual(self.told(task['id']), [])
        self.assertWellFormed(task['id'])

    def test_a_send_to_an_ended_child_over_the_number_at_once_is_refused(self):
        self.db.settings.set('limits.agents_at_once', 1)
        entered = threading.Event()
        self.child('Task A.', answering(piece('A.'), done()))
        self.child('Task B.', waiting(entered))
        task = self.start([piece(calls=[spawn('Task A.', name='a')]), done()],
                          [piece(calls=[wait('a', seconds=30)]), done()],
                          [piece(calls=[spawn('Task B.', name='b')]), done()],
                          [piece(calls=[send('a', 'More.')]), done()], [piece(calls=[close('b')]), done()],
                          [piece('Done.'), done()])
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.results_of(task['id'], subagents.SEND),
                         ['1 sub-agent is working, the most this run allows at once. Wait for one to end with '
                          'wait_agent, then send to a again.'])
        self.assertEqual(len([event for event in self.started(task['id'])
                              if event['subagentRunId'] == self.child_id(task['id'], 'a')]), 1)
        self.assertWellFormed(task['id'])

    def test_a_failed_child_is_started_again_with_its_tries_again(self):
        self.child('Task A.', broken(), broken(), broken(), answering(piece('Recovered.'), done()))
        task = self.go([piece(calls=[spawn('Task A.', name='a')]), done()],
                       [piece(calls=[wait('a', seconds=30)]), done()],
                       [piece(calls=[send('a', 'Try again.')]), done()],
                       [piece(calls=[wait('a', seconds=30)]), done()], [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        child_id = self.child_id(task['id'], 'a')
        self.assertEqual([event['type'] for event in self.ended_of(task['id'], child_id)],
                         [ev.SUBAGENT_ERROR, ev.SUBAGENT_FINISHED])
        self.assertEqual(len(self.asked['Task A.']), 4)  # two that failed; then one that failed and its try again
        first, second = self.results_of(task['id'], subagents.WAIT)
        self.assertEqual((first['agents'][0]['state'], second['agents'][0]['answer']), ('failed', 'Recovered.'))
        self.assertWellFormed(task['id'])

    def test_a_stopped_child_is_started_again_and_stopped_alone_again_in_the_same_stretch(self):
        first, again = threading.Event(), threading.Event()
        asking, ask, later, go_on = threading.Event(), threading.Event(), threading.Event(), threading.Event()
        self.child('Task A.', waiting(first), waiting(again), answering(piece('Back.'), done()))
        self.script += [answering(piece(calls=[spawn('Task A.', name='a')]), done()),
                        gated(asking, ask, piece(calls=[send('a', 'Go on.')]), done()),
                        gated(later, go_on, piece(calls=[send('a', 'Go on again.')]), done()),
                        answering(piece(calls=[wait('a', seconds=30)]), done()), answering(piece('Done.'), done())]
        task = self.sent(send_params('Do it.', TARGET, tools=ON))
        self.assertTrue(first.wait(WAIT))
        child_id = self.child_id(task['id'], 'a')
        stop = {'taskId': task['id'], 'subagentRunId': child_id}
        self.assertEqual(self.engine.stop_subagent(stop), {})
        test_engine.until(lambda: len(self.ended_of(task['id'], child_id)) == 1)
        self.assertTrue(asking.wait(WAIT))
        ask.set()
        self.assertTrue(again.wait(WAIT))
        self.assertTrue(later.wait(WAIT))
        self.assertEqual(self.engine.stop_subagent(stop), {})
        test_engine.until(lambda: len(self.ended_of(task['id'], child_id)) == 2)
        go_on.set()
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        ended = self.ended_of(task['id'], child_id)
        self.assertEqual([(event['type'], event.get('code')) for event in ended],
                         [(ev.SUBAGENT_ERROR, 'cancelled')] * 2 + [(ev.SUBAGENT_FINISHED, None)])
        self.assertEqual(len([event for event in self.started(task['id']) if event['subagentRunId'] == child_id]), 3)
        waited, = self.results_of(task['id'], subagents.WAIT)
        self.assertEqual(waited['agents'][0]['answer'], 'Back.')
        self.assertWellFormed(task['id'])

    def test_list_agents_with_a_working_child_and_an_ended_one(self):
        entered = threading.Event()
        self.child('Task A.', answering(piece('A.'), done()))
        self.child('Task B.', waiting(entered))
        task = self.start([piece(calls=[spawn('Task A.', name='a'), spawn('Task B.', name='b')]), done()],
                          [piece(calls=[wait('a', seconds=30)]), done()], [piece(calls=[listing()]), done()],
                          [piece(calls=[close('b')]), done()], [piece('Done.'), done()])
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        a, b = self.child_id(task['id'], 'a'), self.child_id(task['id'], 'b')
        listed, = self.results_of(task['id'], subagents.LIST)
        self.assertEqual(sorted(listed['agents'], key=lambda one: one['name']),
                         [{'agent': a, 'name': 'a', 'state': 'ended', 'turns': 1},
                          {'agent': b, 'name': 'b', 'state': 'working', 'turns': 1}])
        self.assertWellFormed(task['id'])

    def test_send_input_is_of_the_class_a_spawn_on_the_same_host_and_model_is(self):
        # The policy asks about a call by its risk alone: the same risk is asked about the same way.
        settings = SimpleNamespace(is_paid=lambda host_id: host_id == 'paid')
        hub = SimpleNamespace(target_of=lambda one: {'a': ('paid', 'big'), 'b': ('free', 'small')}.get(one))
        for agent, host_id, model in (('a', 'paid', 'big'), ('b', 'free', 'small')):
            with self.subTest(agent=agent):
                ctx = SimpleNamespace(caller=SimpleNamespace(host_id=host_id, model=model))
                spawned = subagents.SpawnAgent(None, settings, hub).risk({'task': 'x'}, ctx)
                sent = subagents.SendInput(settings, hub).risk({'agent': agent, 'message': 'x'}, ctx)
                self.assertEqual(sent, spawned)
                self.assertEqual(sent, Risk(PAID if host_id == 'paid' else READ, host_id=host_id, model=model))
        self.assertEqual(subagents.SendInput(settings, hub).risk({'agent': 'c', 'message': 'x'}, None), READ)


class MoreToldTests(SubagentCase):
    def test_a_closed_child_that_had_ended_stays_closed_after_a_new_engine(self):
        self.child('Task A.', answering(piece('A.'), done()))
        task = self.go([piece(calls=[spawn('Task A.', name='a')]), done()],
                       [piece(calls=[wait('a', seconds=30)]), done()], [piece(calls=[close('a')]), done()],
                       [piece(calls=[call('kit_write', key='k', lines=['x'])]), done()])
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        self.restart()
        self.script += [answering(piece(calls=[listing()]), done()),
                        answering(piece(calls=[send('a', 'More.')]), done()), answering(piece('Done.'), done())]
        task = self.respond(task['id'], 'allow_once')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        listed, = self.results_of(task['id'], subagents.LIST)
        self.assertEqual([(one['name'], one['state']) for one in listed['agents']], [('a', 'closed')])
        self.assertEqual(self.results_of(task['id'], subagents.SEND),
                         ['Sub-agent a is closed: nothing more can be sent to it.'])
        self.assertEqual(self.told(task['id']), [])
        self.assertWellFormed(task['id'])

    def test_an_ending_a_wait_gave_is_not_told_after_a_pause_and_a_new_engine(self):
        asking, carry = threading.Event(), threading.Event()
        self.child('Task A.', answering(piece('A.'), done()))
        self.script += [answering(piece(calls=[spawn('Task A.', name='a')]), done()),
                        answering(piece(calls=[wait('a', seconds=30)]), done()),
                        gated(asking, carry, piece(calls=[call('kit_read', key='q')]), done())]
        task = self.sent(send_params('Do it.', TARGET, tools=ON))
        self.assertTrue(asking.wait(WAIT))
        self.assertEqual(self.engine.pause({'taskId': task['id']}), {})
        carry.set()
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        self.restart()
        self.script.append(answering(piece('Done.'), done()))
        task = self.carry_on(task['id'])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.told(task['id']), [])
        self.assertEqual(self.assertToldOnce(task['id']), [])
        self.assertNotIn('has ended', json.dumps(self.calls[-1]['messages']))
        self.assertWellFormed(task['id'])

    def test_the_note_of_a_child_ended_at_a_limit_is_in_the_telling(self):
        self.db.settings.set('limits.max_turns', 2)
        self.child('Task A.', answering(piece(calls=[call('kit_read', key='x')]), done()),
                   answering(piece('Half done.', calls=[call('kit_read', key='y')]), done()))
        task = self.go([piece(calls=[spawn('Task A.', name='a')]), done()], [piece('Waiting for a.'), done()])
        # The parent, told, is at its own turn limit: the run asks about it.
        self.assertIn(task['status']['state'], rec.WAITING)
        child_id = self.child_id(task['id'], 'a')
        finished, = self.ended_of(task['id'], child_id)
        self.assertEqual(finished['metadata'][ev.TUREEN]['limit'], {'key': 'limits.max_turns', 'value': 2})
        words = self.ended_words(task['id'], child_id, 'a') + ' ' + subagents.note(
            {'limit': {'key': 'limits.max_turns', 'value': 2}})
        self.assertEqual(self.told(task['id']), [(child_id, words)])
        self.assertWellFormed(task['id'])


class NothingToAddTests(SubagentCase):
    def test_an_empty_reply_to_a_telling_after_the_answer_is_nothing_to_add(self):
        entered, go = threading.Event(), threading.Event()
        self.child('Task A.', gated(entered, go, piece('A found 1.'), done()))
        task = self.start([piece(calls=[spawn('Task A.', name='a')]), done()], [piece('I will wait for a.'), done()],
                          [done()])
        self.assertTrue(entered.wait(WAIT))
        self.replied(task['id'], 2)
        go.set()
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.calls), 3)
        self.assertEqual(self.answer_text(task['id']), [rec.text_part('I will wait for a.')])
        last = replies(self.log_of(task['id']))[-1][1]
        self.assertEqual((last['status'], last.get(loop.AGAIN)), ('complete', None))
        self.assertNotIn(loop.NUDGE, json.dumps([request['messages'] for request in self.calls]))
        self.assertWellFormed(task['id'])

    def test_an_empty_reply_to_a_telling_while_another_child_works_waits_and_is_told_again(self):
        a_in, a_go, b_in, b_go = threading.Event(), threading.Event(), threading.Event(), threading.Event()
        self.child('Task A.', gated(a_in, a_go, piece('A found 1.'), done()))
        self.child('Task B.', gated(b_in, b_go, piece('B found 2.'), done()))
        task = self.start([piece(calls=[spawn('Task A.', name='a'), spawn('Task B.', name='b')]), done()],
                          [piece('Waiting.'), done()], [done()], [piece('Both: 1 and 2.'), done()])
        self.assertTrue(a_in.wait(WAIT) and b_in.wait(WAIT))
        self.replied(task['id'], 2)
        a_go.set()
        self.replied(task['id'], 3)
        self.assertEqual(self.state(task['id']), rec.WORKING)  # it waits for b
        b_go.set()
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.calls), 4)
        self.assertEqual([child for child, _words in self.told(task['id'])],
                         [self.child_id(task['id'], 'a'), self.child_id(task['id'], 'b')])
        self.assertEqual(self.answer_text(task['id']), [rec.text_part('Both: 1 and 2.')])
        self.assertNotIn(loop.NUDGE, json.dumps([request['messages'] for request in self.calls]))
        self.assertWellFormed(task['id'])


class SinceAnswerTests(unittest.TestCase):
    """What follows the parent's last answer, on a log made by hand (WP-258)."""

    @staticmethod
    def since(*events):
        base = [ev.text_message_start('task', 'user'), ev.text_message_end('task'), ev.text_message_start('answer'),
                ev.text_message_end('answer', metadata=ev.tureen_metadata(status='complete'))]
        return loop._since_answer(SimpleNamespace(history=lambda: list(enumerate([*base, *events]))))

    def test_the_host_s_searches_after_an_answer_are_no_calls_of_the_model_s(self):
        hosted = [ev.tool_call_start(f'search{mark}', 'web_search', 'answer', metadata=ev.tureen_metadata(**{mark: True}))
                  for mark in ('permit', 'hosted')]
        self.assertEqual(self.since(*hosted), loop.NOTHING)
        self.assertIsNone(self.since(*hosted, ev.tool_call_start('call', 'kit_read', 'answer')))

    def test_tellings_after_an_answer_and_a_message_of_the_person_s(self):
        told = ev.text_message_start('told', 'user', metadata=ev.tureen_metadata(**{subagents.TOLD: 'child'}))
        self.assertEqual(self.since(), loop.NOTHING)
        self.assertEqual(self.since(told, ev.text_message_end('told')), loop.TELLINGS)
        self.assertIsNone(self.since(told, ev.text_message_end('told'), ev.text_message_start('person', 'user')))
        self.assertIsNone(self.since(ev.text_message_start('again'), ev.text_message_end(
            'again', metadata=ev.tureen_metadata(status='complete', again='empty'))))


class PlaceholderTests(unittest.TestCase):
    def test_the_placeholders_are_named_only_and_refuse_in_words(self):
        self.assertIn(tool_registry.AGENTS, tool_registry.NAMED_ONLY)
        registry = tool_registry.ToolRegistry()
        registry.register(tool_registry.AGENTS, subagents.agent_tools())
        self.assertEqual(registry.listed(), [])
        self.assertEqual(registry.listed((tool_registry.AGENTS,)), [subagents.SPAWN, subagents.WAIT, subagents.SEND,
                                                                     subagents.CLOSE, subagents.LIST])
        self.assertEqual(subagents.NAMES, (subagents.SPAWN, subagents.WAIT, subagents.SEND, subagents.CLOSE,
                                           subagents.LIST))
        from src.tools.types import ToolContext, ToolError
        for tool in subagents.agent_tools():
            with self.subTest(tool=tool.name), self.assertRaises(ToolError) as raised:
                tool.risk({'task': 'x'}, ToolContext())
            self.assertEqual(str(raised.exception), subagents.placeholder(tool.name))
            self.assertEqual(tool.run({}, ToolContext(), None).error, subagents.placeholder(tool.name))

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
