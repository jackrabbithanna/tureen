"""Sub-agents in an agent's run (step 10, WP-257 and WP-258): the five tools through the engine with a scripted host,
each agent's requests told apart by their task. Two children waited for, one that fails, one stopped alone, a pause and
a new engine while one works, the number at once, the contexts each model is sent, a child that has nobody to ask, its
model by role and by name, its tools narrowed, the count of calls, `tureen history show`; a message to a working child,
one that interrupts its reply or its round, one to an ended child in the same stretch and a later one, a close of a
working one and an ended one, `list_agents`, the parent told once and the requests that tell it, the run that waits for
its agents through an early answer, a stop, a pause, a message and the turn limit; agents in one folder of an agent's
run with a working folder (WP-260), two children writing one file one after the other or refused in words, Revert of a
child's change and of all the run's, and the words of the prompts; every log well formed, and every thread a test
starts ended at a deadline."""
import json
import os
import tempfile
import threading
import time
import unittest
import uuid
from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch

import engine_modes
import test_engine
import test_tool_run
from engine_kind import WAIT
from host_kit import MemoryKeys
from src.agent import owner as owners
from src.agent import instructions, own_plan, presets, subagents
from src.agent import plan as plans
from src.agent import summary as summaries
from src.settings_registry import MAX_OUTPUT
from src.agent import loop
from src.agent.loop import replies, send_params, state
from src import tool_run
from src.cli import history
from src.chat_run import INTERRUPTED, NO_RESULT
from src.engine import events as ev
from src.engine import reader as rd
from src.engine import records as rec
from src.tools import registry as tool_registry
from src.providers import LOCAL_SERVER, OllamaProvider
from src.tools import os_write, policy, questions, runner, running
from src.tools import tureen as subagents_tureen
from src.providers.transport import ProviderError
from src.tools import executor as executors
from src.tools.executor import LIMIT_FINISH, LIMIT_RAISE, Executor
from src.tools.types import (PAID, PLAN_GIVEN, READ, RESULT_BYTES, WAITING, WRITE as WRITE_CLASS, Risk, ToolError, ToolResult,
                             only_waited)
from test_agent_loop import TARGET, AgentCase, serialised
from test_agent_stuck import gated
from test_agent_summary import OUT, TOO_LONG
from test_new_agent import BY_RULE
from test_chat_run import LISTED as CHAT_LISTED, answering, bare, broken, call, done, piece, waiting
from provider_fixture import provider_patch
from tool_kit import Keep, KitTool, Roled, Waiting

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


class Planted:
    """A command kept running for an agent (`tools.running`), as the runner's are asked to end: why it first was."""

    def __init__(self):
        from src.tools import runner
        self.done = threading.Event()
        self.stopped = ''
        self.output = runner._Output()

    def ask_stop(self, why=''):
        self.stopped = self.stopped or why
        self.done.set()

    def then(self, hook):
        pass


def plant(task_id, owner):
    """A command kept for the agent `owner` (None for the run's first) of the run (WP-266)."""
    one = Planted()
    running.commands(task_id, owner, lambda: 0).keep(one, command='x', folder='/', where='here', risk=None,
                                                      report=lambda made: made)
    return one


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
        self.script += [chunks if callable(chunks) else answering(*chunks) for chunks in replies]
        return self.sent(send_params(prompt, TARGET, tools=tools), profile)

    @staticmethod
    def after(event, *chunks):
        """A reply of the parent's that is given only once `event` is set: a child starts on a thread of its own, and
        the parent's next call is not ordered against the child's first request unless the reply that makes it waits
        for the child to be inside it."""
        return gated(threading.Event(), event, *chunks)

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
        # A run without a working folder: neither is told of agents in one folder (WP-260).
        self.assertNotIn(subagents.PARENT_FOLDERS, self.calls[0]['messages'][0]['content'])
        # A child's context is its task and its own turns; its prompt the child's words; no tools of this part.
        for name in ('Task A.', 'Task B.'):
            request, = self.asked[name]
            self.assertEqual(request['messages'][1:], [{'role': 'user', 'content': name}])
            self.assertIn(subagents.CHILD, request['messages'][0]['content'])
            self.assertNotIn(subagents.PARENT, request['messages'][0]['content'])
            self.assertNotIn(subagents.CHILD_FOLDERS, request['messages'][0]['content'])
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
        # Each headed by its name, its state and its turns (WP-262).
        self.assertIn('Sub-agent a: Ended · 1 turn', first)
        self.assertIn('Sub-agent b: Ended · 1 turn', second)
        self.assertTrue(any(line.endswith('A found 1.') and 'Result' not in line for line in first), first)
        self.assertTrue(any(line.endswith('B found 2.') and 'Result' not in line for line in second), second)
        self.assertFalse(any('B found 2.' in line for line in first), first)
        self.assertFalse(any('A found 1.' in line for line in second), second)
        self.assertNotIn('Sub-agent b: Ended · 1 turn', first)


class EndingTests(SubagentCase):
    def test_one_child_fails_and_the_run_goes_on(self):
        task = self.go([piece(calls=[spawn('Task A.', name='a', model={'host': 'a41d', 'name': 'gone'})]), done()],
                       [piece(calls=[wait('a', seconds=30)]), done()], [piece('It failed.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        child_id = self.child_id(task['id'], 'a')
        failed, = self.ended_of(task['id'], child_id)
        self.assertEqual(failed['type'], ev.SUBAGENT_ERROR)
        self.assertEqual(failed['message'], 'Selected model is no longer available.')
        # The parent's model reads why in the tools' English (WP-276).
        waited, = self.results_of(task['id'], subagents.WAIT)
        self.assertEqual([(one['state'], one['error']) for one in waited['agents']],
                         [('failed', 'gone on Local is no longer listed by its host, so it cannot be asked.')])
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


class KeptCommandsTests(SubagentCase):
    """WP-266: an agent's commands kept running are ended as its end is written, however it ends, and another
    agent's live on (here the first agent's, ended with the run)."""

    def test_a_child_stopped_at_work_ends_its_commands_alone(self):
        entered = threading.Event()
        self.child('Task A.', waiting(entered))
        task = self.start([piece(calls=[spawn('Task A.', name='a')]), done()],
                          [piece(calls=[wait('a', seconds=60)]), done()], [piece('Stopped it.'), done()])
        self.assertTrue(entered.wait(WAIT))
        child_id = self.child_id(task['id'], 'a')
        its, parent = plant(task['id'], child_id), plant(task['id'], None)
        self.engine.stop_subagent({'taskId': task['id'], 'subagentRunId': child_id})
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        test_engine.until(lambda: parent.stopped)  # the run's commands end as it closes, after its state is told
        self.assertEqual((its.stopped, parent.stopped), ('its agent ended', 'its run ended'))

    def test_a_child_closed_at_work_ends_its_commands_alone(self):
        entered, in_parent, go_parent = threading.Event(), threading.Event(), threading.Event()
        self.child('Task A.', waiting(entered))
        self.script += [answering(piece(calls=[spawn('Task A.', name='a')]), done()),
                        gated(in_parent, go_parent, piece(calls=[close('a')]), done()),
                        answering(piece('Closed it.'), done())]
        task = self.sent(send_params('Do it.', TARGET, tools=ON))
        self.assertTrue(entered.wait(WAIT) and in_parent.wait(WAIT))
        child_id = self.child_id(task['id'], 'a')
        its, parent = plant(task['id'], child_id), plant(task['id'], None)
        go_parent.set()
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        closed, = self.ended_of(task['id'], child_id)
        self.assertEqual(closed.get('code'), 'closed')
        test_engine.until(lambda: parent.stopped)  # the run's commands end as it closes, after its state is told
        self.assertEqual((its.stopped, parent.stopped), ('its agent ended', 'its run ended'))

    def test_a_child_that_fails_ends_its_commands_alone(self):
        entered, go = threading.Event(), threading.Event()

        def failing(kwargs):
            entered.set()
            if not go.wait(WAIT):
                raise AssertionError('The reply was never let go')
            yield from ()
            raise ProviderError('The model stopped answering.')
        self.child('Task A.', failing, broken())  # its try again fails too: it has failed
        task = self.start([piece(calls=[spawn('Task A.', name='a')]), done()],
                          [piece(calls=[wait('a', seconds=60)]), done()], [piece('It failed.'), done()])
        self.assertTrue(entered.wait(WAIT))
        child_id = self.child_id(task['id'], 'a')
        its, parent = plant(task['id'], child_id), plant(task['id'], None)
        go.set()
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        failed, = self.ended_of(task['id'], child_id)
        self.assertEqual(failed['type'], ev.SUBAGENT_ERROR)
        test_engine.until(lambda: parent.stopped)  # the run's commands end as it closes, after its state is told
        self.assertEqual((its.stopped, parent.stopped), ('its agent ended', 'its run ended'))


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

    def test_in_an_unattended_run_a_child_s_call_that_would_ask_is_refused_in_words_and_the_run_goes_on(self):
        self.child('Task A.', answering(piece(calls=[call('kit_write', key='k', lines=['x'])]), done()),
                   answering(piece('Could not write.'), done()))
        task = self.start([piece(calls=[spawn('Task A.', name='a')]), done()],
                          [piece(calls=[wait('a', seconds=30)]), done()], [piece('Done.'), done()], profile='cli')
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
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

    def test_a_child_on_the_run_s_model_has_its_level_and_one_on_another_the_model_s_default(self):
        # The run's model named by its request, then by the role orchestrator alone.
        self.db.settings.bind_role('orchestrator', TARGET['hostId'], TARGET['model'])
        for target in (TARGET, None):
            with self.subTest(target=target):
                self.asked.clear()
                for task in ('Task A.', 'Task B.', 'Task C.'):
                    self.child(task, answering(piece(calls=[call('kit_read', key=task)]), done()),
                               answering(piece('Read.'), done()))
                self.script += [answering(piece(calls=[
                    spawn('Task A.', name='a'), spawn('Task B.', name='b', model={'host': 'b52e', 'name': 'two'}),
                    spawn('Task C.', name='c', model={'host': 'a41d', 'name': 'two'})]), done()),
                    *[answering(piece(calls=[wait(name, seconds=30)]), done()) for name in 'abc'],
                    answering(piece('Done.'), done())]
                task = self.sent(send_params('Do it.', target, tools=ON, thinking='high'))
                task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
                self.assertEqual(task['status']['state'], rec.COMPLETED)
                self.assertEqual({name: [request['thinking'] for request in asked] for name, asked in self.asked.items()},
                                 {'Task A.': ['high', 'high'], 'Task B.': [None, None], 'Task C.': [None, None]})
                self.assertEqual({request['thinking'] for request in self.calls}, {'high'})

    def test_a_child_s_model_named_near_is_the_one_its_host_lists_and_several_or_none_start_no_child(self):
        # WP-276: the parent names a model its host does not list.
        self.child('Task A.', answering(piece('A.'), done()))
        with provider_patch('list_models', return_value=[{'name': name} for name in CHAT_LISTED]):
            task = self.go([piece(calls=[spawn('Task A.', name='a', model={'host': 'b52e', 'name': 'TW'})]), done()],
                           [piece(calls=[spawn('Task B.', name='b', model={'host': 'b52e', 'name': 'o'})]), done()],
                           [piece(calls=[spawn('Task C.', name='c', model={'host': 'OpenRouter', 'name': 'zebra'})]),
                            done()],
                           [piece(calls=[wait('a', seconds=30)]), done()], [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.asked['Task A.'][0]['model'], 'two')
        started, = self.started(task['id'])
        found = started['metadata'][ev.TUREEN][subagents.KEY]['target']
        self.assertEqual((started['name'], found['hostId'], found['model']), ('a', 'b52e', 'two'))
        first, several, none = self.results_of(task['id'], subagents.SPAWN)[:3]
        self.assertTrue(first.startswith('Sub-agent a started on two on OpenRouter (you named TW).\n{'), first)
        self.assertEqual(several, 'OpenRouter lists no model named o. Its models with that word are one and two. '
                                  'Name one.')
        self.assertEqual(none, 'OpenRouter lists no model named zebra. list_models with host and query finds its '
                               'names.')
        self.assertNotIn('Task B.', self.asked)
        self.assertWellFormed(task['id'])

    def test_a_child_whose_model_has_gone_fails_and_its_parent_reads_why_in_english(self):
        self.child('Task A.', answering(piece('A.'), done()))
        with provider_patch('list_models', return_value=[{'name': name} for name in (*CHAT_LISTED, 'gone')]):
            task = self.go([piece(calls=[spawn('Task A.', name='a', model={'host': 'b52e', 'name': 'gone'})]), done()],
                           [piece(calls=[wait('a', seconds=30)]), done()], [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertNotIn('Task A.', self.asked)  # the child's first request was never sent
        failed, = [event for event in self.ended_of(task['id'], self.child_id(task['id'], 'a'))
                   if event['type'] == ev.SUBAGENT_ERROR]
        self.assertEqual(failed['message'], 'Selected model is no longer available.')  # a person's words, as before
        waited, = self.results_of(task['id'], subagents.WAIT)
        self.assertEqual(waited['agents'][0]['error'], 'gone on OpenRouter is no longer listed by its host, so it '
                                                       'cannot be asked.')
        self.assertWellFormed(task['id'])

    def test_a_child_s_model_gone_is_told_by_the_role_or_the_name_its_spawn_named_live_and_read_back(self):
        # WP-276: the role a spawn named, or the name it gave a model its host lists otherwise, is kept in the
        # child's record and told with why the child could not ask its model.
        self.db.settings.bind_role('writer', 'b52e', 'gone')
        self.child('Task A.', answering(piece('A.'), done()))
        self.child('Task B.', answering(piece('B.'), done()))
        with provider_patch('list_models', return_value=[{'name': name} for name in (*CHAT_LISTED, 'gone')]):
            task = self.go([piece(calls=[spawn('Task A.', name='a', role='writer'),
                                         spawn('Task B.', name='b', model={'host': 'b52e', 'name': 'GONE'})]), done()],
                           [piece(calls=[wait('a', seconds=30)]), done()], [piece(calls=[wait('b', seconds=30)]),
                                                                            done()], [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        words = {'a': 'The role writer is bound to gone on OpenRouter, which its host no longer lists. Name another '
                      'model, or tell the user.',
                 'b': 'gone on OpenRouter (you named GONE) is no longer listed by its host, so it cannot be asked.'}
        self.assertEqual([waited['agents'][0]['error'] for waited in self.results_of(task['id'], subagents.WAIT)],
                         [words['a'], words['b']])
        records = {event['name']: event['metadata'][ev.TUREEN][subagents.KEY] for event in self.started(task['id'])}
        self.assertEqual((records['a'].get('role'), records['a'].get('namedModel')), ('writer', None))
        self.assertEqual((records['b'].get('role'), records['b'].get('namedModel')), (None, 'GONE'))
        # Read back from the log, as a later stretch reads its children.
        for name in ('a', 'b'):
            failed, = [event for event in self.ended_of(task['id'], self.child_id(task['id'], name))
                       if event['type'] == ev.SUBAGENT_ERROR]
            self.assertEqual(subagents._failed_words(failed['message'], failed.get('metadata'), records[name]),
                             words[name])
        # A host not known is not named "None".
        self.assertEqual(subagents._failed_words('x', failed['metadata'], {'target': {'model': 'gone'}}),
                         'gone is no longer listed by its host, so it cannot be asked.')
        self.assertWellFormed(task['id'])

    def test_a_spawn_s_near_name_asks_its_host_once_across_its_question_and_answer(self):
        # The memory of what the host gave outlives the tool, which each stretch makes again.
        self.db.settings.set_paid('b52e', True)
        self.child('Task A.', answering(piece('A.'), done()))
        with provider_patch('list_models', return_value=[{'name': name} for name in CHAT_LISTED]) as listed:
            task = self.go([piece(calls=[spawn('Task A.', name='a', model={'host': 'b52e', 'name': 'TW'})]), done()],
                           [piece(calls=[wait('a', seconds=30)]), done()], [piece('Done.'), done()])
            self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
            item, = self.closing(task['id'])['outcome']['interrupts']
            asked = listed.call_count
            self.assertLessEqual(asked, 1)
            note = 'The call named the model “TW”. two is the only model of OpenRouter this run may use with that in ' \
                   'its name.'
            self.assertEqual(item['message'], f'Allow Start a Sub-agent to use two on OpenRouter? {note}')
            facts = item['metadata'][ev.TUREEN]
            self.assertEqual((facts['model'], facts['namedModel'], facts['notes']),
                             ('two', 'TW', [{'kind': 'named', 'text': note}]))
            self.catalog_dropped()
            task = self.respond(task['id'], 'allow_once')
            task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
            self.assertEqual(listed.call_count, asked)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.asked['Task A.'][0]['model'], 'two')
        self.assertWellFormed(task['id'])

    def catalog_dropped(self):
        """The catalogue forgets every list it holds: a check of a call that asks a host must not ask it again."""
        self.runtime.context.services.catalog.invalidate()

    def test_a_host_s_list_is_waited_on_with_the_agents_lock_free_and_the_run_s_stop_ends_the_wait(self):
        entered, release, free = threading.Event(), threading.Event(), []
        self.addCleanup(release.set)

        def listing(host=None, **_kw):
            hub = self.hubs[-1]
            took = hub.lock.acquire(blocking=False)  # the run's agents' lock is not held while the list is waited on
            if took:
                hub.lock.release()
            free.append(took)
            entered.set()
            release.wait(WAIT)
            return [{'name': name} for name in CHAT_LISTED]
        self.child('Task A.', answering(piece('A.'), done()))
        with provider_patch('list_models', side_effect=listing), patch.object(subagents_tureen, 'NAME_SECONDS', 60.0):
            task = self.start([piece(calls=[spawn('Task A.', name='a', model={'host': 'b52e', 'name': 'TW'})]),
                               done()], [piece('Done.'), done()])
            self.assertTrue(entered.wait(WAIT))
            self.assertTrue(self.hubs[-1].held is not None)
            began = time.monotonic()
            self.engine.cancel_task({'id': task['id']})
            task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
            self.assertLess(time.monotonic() - began, 5.0)
        self.assertEqual(free, [True])
        self.assertEqual(task['status']['state'], rec.CANCELED)
        self.assertEqual(self.started(task['id']), [])
        self.assertNotIn('Task A.', self.asked)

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
                          self.after(held.reached, piece(calls=[call('kit_write', key='k', lines=['x'])]), done()),
                          tools=[*ON, 'kit_wait'])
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

    def test_a_child_at_its_turns_ends_with_its_note_unasked_and_the_parent_s_raise_does_not_raise_it(self):
        self.db.settings.set('limits.max_turns', 3)
        self.child('Task A.', *(answering(piece(f'Step {key}.', calls=[call('kit_read', key=key)]), done())
                                for key in 'abc'))
        task = self.go([piece(calls=[spawn('Task A.', name='a')]), done()],
                       [piece(calls=[wait('a', seconds=30)]), done()],
                       [piece(calls=[call('kit_read', key='p')]), done()])
        # The parent's fourth request is over its own limit: the run's one question, the turns' alone.
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        item, = self.closing(task['id'])['outcome']['interrupts']
        self.assertEqual((item['reason'], self.ours(item)['limit']['key']), (ev.LIMIT, 'limits.max_turns'))
        self.assertNotIn('subagentRunId', item)
        child_id = self.child_id(task['id'], 'a')
        limit = {'key': 'limits.max_turns', 'value': 3}
        # Its three turns, then its end at the limit, never asked.
        finished, = self.ended_of(task['id'], child_id)
        self.assertEqual((finished['type'], finished['metadata'][ev.TUREEN]['limit']), (ev.SUBAGENT_FINISHED, limit))
        self.assertEqual(len(self.asked['Task A.']), 3)
        waited, = self.results_of(task['id'], subagents.WAIT)
        one, = waited['agents']
        self.assertEqual((one['state'], one['answer'], one['turns']), ('ended', 'Step c.', 3))
        self.assertEqual(one['note'], subagents.note({'limit': limit}))
        # Raised for the parent: started again, the child is at its limit still, and ends there at once.
        self.script += [answering(piece(calls=[send('a', 'Go on.')]), done()),
                        answering(piece(calls=[wait('a', seconds=30)]), done()), answering(piece('Done.'), done())]
        task = self.respond(task['id'], LIMIT_RAISE)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.asked['Task A.']), 3)
        ends = self.ended_of(task['id'], child_id)
        self.assertEqual([(event['type'], event['metadata'][ev.TUREEN]['limit']) for event in ends],
                         [(ev.SUBAGENT_FINISHED, limit)] * 2)
        self.assertEqual(self.results_of(task['id'], subagents.WAIT)[-1]['agents'][0]['note'],
                         subagents.note({'limit': limit}))
        self.assertWellFormed(task['id'])

    def test_a_child_with_no_limit_of_turns_goes_past_the_default_and_ends_with_its_run(self):
        # WP-325. The default is lowered here, so that a few turns pass it.
        low = replace(policy.DEFAULTS['limits.max_turns'], default=12)
        self.enterContext(patch.dict(policy.DEFAULTS, {'limits.max_turns': low}))
        self.db.settings.set('limits.max_turns', None)
        self.db.settings.set('limits.max_tool_calls', None)
        entered = threading.Event()
        self.child('Task A.', *(answering(piece(calls=[call('kit_read', key=str(number))]), done())
                                for number in range(14)), waiting(entered))
        task = self.start([piece(calls=[spawn('Task A.', name='a')]), done()],
                          [piece(calls=[wait('a', seconds=60)]), done()])
        self.assertTrue(entered.wait(WAIT))
        self.assertEqual(len(self.asked['Task A.']), 15)
        child_id = self.child_id(task['id'], 'a')
        self.assertEqual(self.ended_of(task['id'], child_id), [])
        self.engine.cancel_task({'id': task['id']})
        task = self.reach(task['id'], *rec.TERMINAL)
        stopped, = self.ended_of(task['id'], child_id)
        self.assertEqual((stopped['type'], stopped.get('code')), (ev.SUBAGENT_ERROR, 'cancelled'))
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
        names += [tool['name'] for tool in self.engine.list_tools({'preset': presets.AGENT})['tools']]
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
                          self.after(entered, piece(calls=[send('a', 'Also read y.')]), done()),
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
                          self.after(entered, piece(calls=[send('a', 'And the next one?')]), done()),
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
                         [(a, 'Sub-agent a failed: gone on Local is no longer listed by its host, so it cannot be '
                              'asked.'),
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
                          self.after(entered, piece(calls=[send('a', 'Also read y.')]), done()),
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
                          self.after(entered, piece(calls=[call('kit_read', key='p')]), done()))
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
        hub = SimpleNamespace(target_of=lambda one: {'a': ('paid', 'big'), 'b': ('free', 'small')}.get(one),
                              skills=lambda args: [])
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


WRITE = call('kit_write', key='k', lines=['x'])
KIT_ASKS = 'kit_asks'
ASK_CALL = {'function': {'name': KIT_ASKS, 'arguments': {}}}


class Asks(KitTool):
    """A call whose outside server asks a question as it runs (`questions.Question`): its result says the answer."""
    name, title = KIT_ASKS, 'Asks'
    description = 'Asks its server a question.'
    input_schema = {'type': 'object', 'properties': {}, 'additionalProperties': False}

    def run(self, args, ctx, cancel):
        self.calls.append(args)
        question = questions.Question('s1', 'notes', 'write', {'message': 'Which name?', 'requestedSchema': {
            'type': 'object', 'properties': {'name': {'type': 'string'}}, 'required': ['name']}})
        question.follow = lambda cancel: ToolResult(summary=json.dumps(question.wait(WAIT)))
        return question


class ThinkingTests(SubagentCase):
    """How much a sub-agent thinks, chosen as it is started (WP-381)."""
    LEVELS = [None, 'low', 'medium', 'high', 'max']

    def know(self, **levels):
        """What the hosts say of `one` and `two`: the thinking each takes, or None for a model nothing is known of."""
        def listing(connection, cancel=None, refresh=False):
            return [(name, None if levels.get(name, []) is None else
                     {'capabilities': ['completion', 'tools', 'thinking'],
                      **({'thinking_levels': levels[name]} if name in levels else {})}) for name in CHAT_LISTED]
        catalog = self.runtime.context.services.catalog
        catalog.models.side_effect = listing

    def begun(self, *replies, thinking='low'):
        self.script += [answering(*chunks) for chunks in replies]
        task = self.sent(send_params('Do it.', TARGET, tools=ON, thinking=thinking))
        return self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)

    def sent_thinking(self):
        return {name: [request['thinking'] for request in asked] for name, asked in self.asked.items()}

    def kept(self, task_id):
        return {event['name']: event['metadata'][ev.TUREEN][subagents.KEY]['thinking']
                for event in self.started(task_id)}

    def test_two_children_on_two_models_each_think_at_the_level_named_in_every_request(self):
        self.know(one=self.LEVELS, two=[False, True])
        for task in ('Task A.', 'Task B.'):
            self.child(task, answering(piece(calls=[call('kit_read', key=task)]), done()),
                       answering(piece('Read.'), done()))
        two = {'host': 'b52e', 'name': 'two'}
        task = self.begun([piece(calls=[spawn('Task A.', name='a', thinking='high'),
                                        spawn('Task B.', name='b', model=two, thinking='off')]), done()],
                          [piece(calls=[wait('a', seconds=30)]), done()], [piece(calls=[wait('b', seconds=30)]), done()],
                          [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        # Higher than the person chose for the agent, whose own requests keep theirs.
        self.assertEqual(self.sent_thinking(), {'Task A.': ['high', 'high'], 'Task B.': [False, False]})
        self.assertEqual([request['thinking'] for request in self.calls], ['low'] * 4)
        self.assertEqual(self.kept(task['id']), {'a': 'high', 'b': False})
        self.assertWellFormed(task['id'])

    def test_the_default_named_on_the_parent_s_model_is_sent_as_no_level(self):
        self.know(one=self.LEVELS, two=None)
        self.child('Task A.', answering(piece('A.'), done()))
        self.child('Task B.', answering(piece('B.'), done()))
        two = {'host': 'b52e', 'name': 'two'}
        with patch.object(self.runtime.context.services.catalog, 'details', return_value=None):
            task = self.begun([piece(calls=[spawn('Task A.', name='a', thinking='default'),
                                            spawn('Task B.', name='b', model=two, thinking='default'),
                                            spawn('Task C.', name='c', model=two, thinking='low')]), done()],
                              [piece(calls=[wait('a', seconds=30)]), done()],
                              [piece(calls=[wait('b', seconds=30)]), done()], [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        # A model nothing is known of takes its default alone.
        self.assertEqual(self.sent_thinking(), {'Task A.': [None], 'Task B.': [None]})
        self.assertEqual(self.kept(task['id']), {'a': 'default', 'b': 'default'})
        self.assertEqual(self.results_of(task['id'], subagents.SPAWN)[2],
                         'What thinking two on OpenRouter takes is not known, so low cannot be checked: leave thinking '
                         'out.')

    def test_a_level_the_model_lacks_is_refused_with_those_it_takes_and_nothing_is_asked_or_started(self):
        self.db.settings.set_paid('b52e', True)
        self.know(one=self.LEVELS, two=[False, True])
        # The second names its model near: what is checked is the model found.
        with provider_patch('list_models', return_value=[{'name': name} for name in CHAT_LISTED]):
            task = self.begun([piece(calls=[
                spawn('Task A.', model={'host': 'b52e', 'name': 'two'}, thinking='high'),
                spawn('Task B.', model={'host': 'b52e', 'name': 'TW'}, thinking='high'),
                spawn('Task C.', thinking='off')]), done()], [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.results_of(task['id'], subagents.SPAWN), [
            'two on OpenRouter does not take thinking high. It takes default, off and on.',
            'two on OpenRouter (you named TW) does not take thinking high. It takes default, off and on.',
            'one on Local does not take thinking off. It takes default, low, medium, high and max.'])
        self.assertEqual((self.started(task['id']), self.asked), ([], {}))
        self.assertWellFormed(task['id'])

    def test_the_question_of_a_start_on_a_paid_host_has_the_level_the_child_will_have(self):
        self.db.settings.set_paid('b52e', True)
        self.child('Task A.', answering(piece('A.'), done()))
        self.child('Task B.', answering(piece('B.'), done()))
        two = {'host': 'b52e', 'name': 'two'}
        task = self.begun([piece(calls=[spawn('Task A.', name='a', model=two, thinking='off'),
                                        spawn('Task B.', name='b', model=two)]), done()],
                          [piece(calls=[wait('a', seconds=30)]), done()], [piece(calls=[wait('b', seconds=30)]), done()],
                          [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        items = self.closing(task['id'])['outcome']['interrupts']
        self.assertEqual([(item['metadata'][ev.TUREEN]['model'], item['metadata'][ev.TUREEN]['thinking'])
                          for item in items], [('two', False), ('two', 'default')])
        entries = [ev.resume_entry(item['id'], payload={'optionId': 'allow_once'}) for item in items]
        self.engine.send(test_engine.answer(task['id'], entries, int(self.task(task['id'])['generation'])))
        task = self.reach(task['id'], *rec.TERMINAL)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.sent_thinking(), {'Task A.': [False], 'Task B.': [None]})

    def test_a_child_keeps_its_level_after_a_question_a_new_engine_and_more_sent(self):
        self.child('Task A.', answering(piece(calls=[WRITE]), done()), answering(piece('A wrote.'), done()),
                   answering(piece('More done.'), done()))
        task = self.begun([piece(calls=[spawn('Task A.', name='a', thinking='high')]), done()],
                          [piece(calls=[wait('a', seconds=30)]), done()])
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        self.restart()
        self.script += [answering(*chunks) for chunks in (
            [piece(calls=[wait('a', seconds=30)]), done()], [piece(calls=[send('a', 'And more.')]), done()],
            [piece(calls=[wait('a', seconds=30)]), done()], [piece('Done.'), done()])]
        task = self.respond(task['id'], 'allow_once')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.sent_thinking(), {'Task A.': ['high'] * 3})
        self.assertEqual({request['thinking'] for request in self.calls}, {'low'})
        # One started before its level was kept has what it had: its parent's on the run's own model, else the default.
        hub = self.hubs[-1]
        self.assertEqual([hub._record({'target': target})['thinking'] for target in (
            TARGET, {'hostId': 'b52e', 'model': 'two'})], ['low', 'default'])


class QuestionCase(SubagentCase):
    """The questions of a run's agents (WP-259): asked as the run's, naming who asks, the stretch ending for all."""

    def open(self):
        self.kit.setdefault(KIT_ASKS, Asks())
        return super().open()

    def interrupts(self, task_id):
        return self.closing(task_id)['outcome']['interrupts']

    def answer_all(self, task_id, *options):
        """Answer each of the run's questions with the option given for it, in order."""
        entries = [ev.resume_entry(item['id'], payload={'optionId': option})
                   for item, option in zip(self.interrupts(task_id), options, strict=True)]
        self.engine.send(test_engine.answer(task_id, entries, int(self.task(task_id)['generation'])))
        return self.reach(task_id, *rec.TERMINAL, *rec.WAITING)

    def suspended_of(self, task_id, child_id):
        """The outcomes of the child's ends written suspended, in order."""
        return [event['outcome'] for event in self.ended_of(task_id, child_id)
                if (event.get('outcome') or {}).get('type') == 'suspended']

    def assertNamed(self, item, child_id, name):
        self.assertEqual(item['subagentRunId'], child_id)
        self.assertEqual(self.ours(item)['agent'], {'id': child_id, 'name': name})
        self.assertTrue(item['message'].startswith(f'Sub-agent {name}: '), item['message'])


class ChildQuestionTests(QuestionCase):
    def asking_scene(self):
        """Child a asks to write while child b is in its request; the parent waits for them as a long wait."""
        entered, go = threading.Event(), threading.Event()

        def asks(kwargs):  # once b is in its request
            if not entered.wait(WAIT):
                raise AssertionError('Child b never made its request')
            yield from (piece(calls=[WRITE]), done())
        self.child('Task A.', asks, answering(piece('A wrote.'), done()))
        self.child('Task B.', gated(entered, go, piece(calls=[call('kit_read', key='b')]), done()),
                   answering(piece('B read.'), done()))
        task = self.start([piece(calls=[spawn('Task A.', name='a'), spawn('Task B.', name='b')]), done()],
                          [piece(calls=[wait(seconds=600)]), done()])
        self.assertTrue(entered.wait(WAIT))
        test_engine.until(lambda: self.hubs and self.hubs[-1].suspending)  # a asked: the parent's wait is woken
        go.set()  # b's request in flight ends, and its round; then it rests
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        ids = {name: self.child_id(task['id'], name) for name in 'ab'}
        item, = self.interrupts(task['id'])
        self.assertEqual(item['reason'], ev.APPROVAL)
        self.assertNamed(item, ids['a'], 'a')
        self.assertEqual(self.suspended_of(task['id'], ids['a']), [ev.subagent_suspended([item['id']])])
        self.assertEqual(self.suspended_of(task['id'], ids['b']), [ev.subagent_suspended()])
        self.assertEqual(self.kit['kit_read'].calls, [{'key': 'b'}])  # b's round ran before it rested
        waited, = self.waits(task['id'])
        self.assertTrue(only_waited(waited))  # woken by the question, not at its seconds
        self.assertEqual(len(self.asked['Task B.']), 1)  # no request begun once a asked
        self.assertWellFormed(task['id'])
        return task, ids

    def carry_on(self, task, ids):
        self.script += [answering(piece(calls=[wait('a', seconds=30)]), done()),
                        answering(piece(calls=[wait('b', seconds=30)]), done()), answering(piece('Done.'), done())]
        task = self.respond(task['id'], 'allow_once')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.kit['kit_write'].calls, [{'key': 'k', 'lines': ['x']}])
        self.assertEqual([len(self.asked[name]) for name in ('Task A.', 'Task B.')], [2, 2])
        # Each went on from the log: a with its call's result, b with its own round.
        self.assertEqual(self.asked['Task A.'][1]['messages'][-1]['role'], 'tool')
        stretches = [index for index, (_s, event) in enumerate(self.stored(task['id']))
                     if event['type'] == ev.RUN_STARTED]
        after = [event for _s, event in self.stored(task['id'])[stretches[-1] + 1:]]
        self.assertEqual(sorted(event['subagentRunId'] for event in after if event['type'] == ev.SUBAGENT_STARTED),
                         sorted(ids.values()))
        self.assertEqual({(name, one['state']) for found in self.results_of(task['id'], subagents.WAIT)[1:]
                          for one in found['agents'] for name in [one['name']]}, {('a', 'ended'), ('b', 'ended')})
        self.assertWellFormed(task['id'])

    def test_a_child_asks_while_another_works_the_waiting_parent_is_woken_and_each_goes_on_after_the_answer(self):
        self.carry_on(*self.asking_scene())

    def test_a_new_engine_on_the_same_store_with_a_child_s_question_open_takes_the_answer(self):
        task, ids = self.asking_scene()
        self.restart()
        self.carry_on(task, ids)

    def test_two_children_ask_at_once_one_stretch_end_both_answered_a_no_the_child_s_result(self):
        entered_a, entered_b, go = threading.Event(), threading.Event(), threading.Event()
        self.child('Task A.', gated(entered_a, go, piece(calls=[WRITE]), done()), answering(piece('A wrote.'), done()))
        self.child('Task B.', gated(entered_b, go, piece(calls=[call('kit_write', key='j', lines=['y'])]), done()),
                   answering(piece('B could not.'), done()))
        task = self.start([piece(calls=[spawn('Task A.', name='a'), spawn('Task B.', name='b')]), done()],
                          [piece(calls=[wait(seconds=600)]), done()])
        self.assertTrue(entered_a.wait(WAIT) and entered_b.wait(WAIT))
        go.set()
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        ids = {name: self.child_id(task['id'], name) for name in 'ab'}
        asked = self.interrupts(task['id'])
        self.assertEqual(len(asked), 2)
        by = {item['subagentRunId']: item for item in asked}
        self.assertEqual(set(by), set(ids.values()))
        for name, child_id in ids.items():
            self.assertNamed(by[child_id], child_id, name)
            self.assertEqual(self.suspended_of(task['id'], child_id), [ev.subagent_suspended([by[child_id]['id']])])
        self.assertEqual(len(self.stored_of(task['id'], ev.RUN_FINISHED)), 1)
        self.assertWellFormed(task['id'])
        self.script += [answering(piece(calls=[wait('a', seconds=30)]), done()),
                        answering(piece(calls=[wait('b', seconds=30)]), done()), answering(piece('Done.'), done())]
        options = ['allow_once' if item['subagentRunId'] == ids['a'] else 'reject_once' for item in asked]
        task = self.answer_all(task['id'], *options)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.kit['kit_write'].calls, [{'key': 'k', 'lines': ['x']}])
        # The no is b's call's result, which its model reads; b goes on.
        self.assertEqual(self.asked['Task B.'][1]['messages'][-1]['content'],
                         'The user did not allow the call to kit_write, so it was not run.')
        # The parent's two waits gave each child's own end.
        self.assertEqual([[(one['name'], one['state']) for one in found['agents']]
                          for found in self.results_of(task['id'], subagents.WAIT)[-2:]],
                         [[('a', 'ended')], [('b', 'ended')]])
        self.assertWellFormed(task['id'])

    def test_an_answer_for_the_run_covers_a_second_child_s_same_call_with_no_second_question(self):
        self.child('Task A.', answering(piece(calls=[WRITE]), done()), answering(piece('A wrote.'), done()))
        self.child('Task B.', answering(piece(calls=[WRITE]), done()), answering(piece('B wrote.'), done()))
        task = self.go([piece(calls=[spawn('Task A.', name='a')]), done()],
                       [piece(calls=[wait('a', seconds=600)]), done()])
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        self.script += [answering(piece(calls=[spawn('Task B.', name='b')]), done()),
                        answering(piece(calls=[wait('b', seconds=30)]), done()),
                        answering(piece(calls=[wait('a', seconds=30)]), done()), answering(piece('Done.'), done())]
        task = self.respond(task['id'], 'allow_run')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.kit['kit_write'].calls, [{'key': 'k', 'lines': ['x']}] * 2)
        self.assertEqual(len([event for event in self.stored_of(task['id'], ev.RUN_FINISHED)
                              if event['outcome']['type'] == 'interrupt']), 1)
        b_id = self.child_id(task['id'], 'b')
        written = [self.ours(event) for event in self.stored_of(task['id'], ev.TOOL_CALL_RESULT)
                   if event.get('subagentRunId') == b_id]
        self.assertEqual([(found['ending'], found['allowedBy']) for found in written], [('ok', 'answer')])
        self.assertWellFormed(task['id'])

    def test_the_person_s_message_to_the_run_reaches_the_parent_alone(self):
        entered, go = threading.Event(), threading.Event()
        child_in, child_go = threading.Event(), threading.Event()
        self.child('Task A.', gated(child_in, child_go, piece('A.'), done()))
        self.script += [answering(piece(calls=[spawn('Task A.', name='a')]), done()),
                        gated(entered, go, piece(calls=[wait('a', seconds=30)]), done()),
                        answering(piece('Done.'), done())]
        task = self.sent(send_params('Do it.', TARGET, tools=ON))
        self.assertTrue(entered.wait(WAIT) and child_in.wait(WAIT))
        self.steer(task['id'], 'Also note the date.')
        go.set()
        child_go.set()
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        said = [event for event in self.stored_of(task['id'], ev.TEXT_MESSAGE_START) if event.get('role') == 'user'
                and not event.get('metadata')]
        taken = [event for event in said if event.get('subagentRunId') is None]
        self.assertTrue(taken)
        self.assertIn('Also note the date.', json.dumps(self.calls[-1]['messages']))
        for request in self.asked['Task A.']:
            self.assertNotIn('Also note the date.', json.dumps(request['messages']))
        self.assertWellFormed(task['id'])


class PutInTests(QuestionCase):
    def open(self):
        self.kit.setdefault('kit_store', Keep())
        return super().open()

    def test_a_child_s_question_and_its_result_say_what_was_put_in(self):
        put = call('kit_write', key='{{text#1}}', lines=['x'])
        self.child('Task A.', answering(piece(calls=[call('kit_store', kind='text', text='a quick fox')]), done()),
                   answering(piece(calls=[put]), done()), answering(piece('A wrote.'), done()))
        task = self.go([piece(calls=[spawn('Task A.', name='a')]), done()],
                       [piece(calls=[wait('a', seconds=600)]), done()], tools=[*ON, 'kit_store'])
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        item, = self.interrupts(task['id'])
        entry, = self.ours(item)['putIn']
        self.assertEqual((entry['handle'], entry['characters'], entry['count']), ('text#1', 11, 1))
        self.script += [answering(piece(calls=[wait('a', seconds=30)]), done()), answering(piece('Done.'), done())]
        task = self.respond(task['id'], 'allow_once')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.kit['kit_write'].calls, [{'key': 'a quick fox', 'lines': ['x']}])
        self.assertEqual([self.ours(event)['putIn'] for event in self.stored_of(task['id'], ev.TOOL_CALL_RESULT)
                          if 'putIn' in self.ours(event)], [[entry]])
        self.assertWellFormed(task['id'])


class ServerQuestionTests(QuestionCase):
    def test_a_server_s_question_in_a_child_s_call_is_put_to_the_person_naming_the_child(self):
        engine = test_tool_run.in_process(self.engine)
        window = engine.holder('window')  # a person at a window to ask
        self.addCleanup(engine.let_go, window)
        self.child('Task A.', answering(piece(calls=[ASK_CALL]), done()), answering(piece('A asked.'), done()))
        task = self.go([piece(calls=[spawn('Task A.', name='a')]), done()],
                       [piece(calls=[wait('a', seconds=600)]), done()], tools=[*ON, KIT_ASKS])
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        child_id = self.child_id(task['id'], 'a')
        item, = self.interrupts(task['id'])
        self.assertEqual(item['reason'], ev.ELICITATION)
        self.assertNamed(item, child_id, 'a')
        self.assertEqual(self.suspended_of(task['id'], child_id), [ev.subagent_suspended([item['id']])])
        self.script += [answering(piece(calls=[wait('a', seconds=30)]), done()), answering(piece('Done.'), done())]
        entry = ev.resume_entry(item['id'], payload={'action': 'accept', 'content': {'name': 'Ada'}})
        self.engine.send(test_engine.answer(task['id'], [entry], int(self.task(task['id'])['generation'])))
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertIn('Ada', self.asked['Task A.'][1]['messages'][-1]['content'])
        self.assertWellFormed(task['id'])

    def test_one_put_to_nobody_is_recorded_under_the_child(self):
        nobody = patch.object(test_tool_run.in_process(self.engine), 'window_reachable', lambda: False)
        nobody.start()  # over the socket, the test's own connection would be a window to ask
        self.addCleanup(nobody.stop)
        self.child('Task A.', answering(piece(calls=[ASK_CALL]), done()), answering(piece('A asked.'), done()))
        task = self.start([piece(calls=[spawn('Task A.', name='a')]), done()],
                          [piece(calls=[wait('a', seconds=30)]), done()], [piece('Done.'), done()],
                          tools=[*ON, KIT_ASKS], profile='agent')
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        child_id = self.child_id(task['id'], 'a')
        record, = [event for event in self.started(task['id']) if event['subagentRunId'] != child_id]
        self.assertEqual((record['name'], record['parentSubagentRunId']), ('notes', child_id))
        self.assertEqual(self.asked['Task A.'][1]['messages'][-1]['content'], '{"action": "decline"}')
        self.assertWellFormed(task['id'])


HOLD = {'function': {'name': 'kit_wait', 'arguments': {}}}  # a read held open until released (`tool_kit.Waiting`)


class LimitTests(QuestionCase):
    def together(self):
        """Three agents settle their rounds side by side with two calls left of Maximum tool calls: the parent's and
        two children's, each two reads held open once they run (`HOLD`), their replies let go at once. Whichever
        settles first is allowed its two, held open while the others are checked: they count them, and wait on the
        one question."""
        self.db.settings.set('limits.max_tool_calls', 4)
        held = self.kit['kit_wait']
        gates = {name: threading.Event() for name in ('parent', 'a', 'b')}
        go = threading.Event()
        for name in 'ab':
            self.child(f'Task {name.upper()}.', gated(gates[name], go, piece(calls=[HOLD, HOLD]), done()),
                       answering(piece(f'{name} read.'), done()))
        self.script += [answering(piece(calls=[spawn('Task A.', name='a'), spawn('Task B.', name='b')]), done()),
                        gated(gates['parent'], go, piece(calls=[HOLD, HOLD]), done())]
        task = self.sent(send_params('Do it.', TARGET, tools=[*ON, 'kit_wait']))
        for gate in gates.values():
            self.assertTrue(gate.wait(WAIT))
        go.set()
        # The others were checked with the first one's two held open, and asked.
        test_engine.until(lambda: len(held.calls) >= 2 and self.hubs[-1].suspending)
        held.release()
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        # Never passed: the two spawns and two reads; the four others wait on the one question.
        self.assertEqual(len(held.calls), 2)
        self.assertEqual(self.made(task['id']), 4)
        item, = self.interrupts(task['id'])
        self.assertEqual((item['reason'], self.ours(item)['limit']['key']), (ev.LIMIT, 'limits.max_tool_calls'))
        self.assertNotIn('subagentRunId', item)
        self.assertNotIn('agent', self.ours(item))
        starts = self.starts(task['id'])
        waiting = self.ours(item)['calls']
        self.assertEqual(len(waiting), 4)
        owners_of = {starts[call_id].get('subagentRunId') for call_id in waiting}
        self.assertEqual(len(owners_of), 2)  # the two that settled after the first, both of their calls
        for child_id in [self.child_id(task['id'], name) for name in 'ab']:
            # One that waits on the question is written suspended with it; one allowed its reads rested after them.
            ids = [item['id']] if child_id in owners_of else []
            self.assertEqual(self.suspended_of(task['id'], child_id), [ev.subagent_suspended(ids)])
        self.assertWellFormed(task['id'])
        return task

    def test_three_agents_reach_maximum_tool_calls_together_one_question_and_a_raise_runs_every_waiting_call(self):
        task = self.together()
        # The parent's answer with no call waits for the children; told of each ending, it has nothing to add.
        self.script += [answering(piece('Done.'), done()) for _ in range(3)]
        task = self.respond(task['id'], LIMIT_RAISE)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.kit['kit_wait'].calls), 6)
        self.assertWellFormed(task['id'])

    def test_a_finish_ends_the_run_and_refuses_every_waiting_call(self):
        task = self.together()
        task = self.respond(task['id'], LIMIT_FINISH)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.ours(self.closing(task['id']))['limit']['key'], 'limits.max_tool_calls')
        self.assertEqual(len(self.kit['kit_wait'].calls), 2)
        holds = [found for found in self.ended(task['id']) if found[0] == 'kit_wait']
        self.assertEqual(sorted(holds), [('kit_wait', 'ok', None)] * 2 + [('kit_wait', 'refused', 'limit')] * 4)
        for name in 'ab':
            last = self.ended_of(task['id'], self.child_id(task['id'], name))[-1]
            self.assertEqual((last['type'], last.get('code')), (ev.SUBAGENT_ERROR, 'cancelled'))
        self.assertEqual(len(self.asked['Task A.']) + len(self.asked['Task B.']), 2)  # no child asked again
        self.assertWellFormed(task['id'])


class TimeLimitTests(QuestionCase):
    """The run's time limit over its agents (WP-263): the executor's clock moved ahead of the log's own times, with
    no sleep."""

    def setUp(self):
        super().setUp()
        self.db.settings.set('limits.max_minutes', 1)

    def ahead(self, seconds):
        self.context.executor.clock = lambda: time.time() + seconds

    def in_wait(self, task_id):
        """Wait until the parent has called `wait_agent`, and the call has no result yet."""
        test_engine.until(lambda: [event for event in self.stored_of(task_id, ev.TOOL_CALL_START)
                                   if not event.get('subagentRunId') and event['toolCallName'] == subagents.WAIT])
        self.assertEqual(self.waits(task_id), [])

    def test_a_parent_waiting_for_its_agents_is_woken_and_the_limit_is_asked_once_as_the_run_s(self):
        entered, go = threading.Event(), threading.Event()
        self.child('Task A.', gated(entered, go, piece(calls=[call('kit_read', key='c')]), done()),
                   answering(piece('A.'), done()))
        task = self.start([piece(calls=[spawn('Task A.', name='a')]), done()],
                          [piece(calls=[wait('a', seconds=600)]), done()])
        self.assertTrue(entered.wait(WAIT))
        self.in_wait(task['id'])
        self.ahead(3600)
        # The wait ends at the time, long before its 600 seconds, with the child still in its request.
        test_engine.until(lambda: self.waits(task['id']))
        self.assertTrue(only_waited(self.waits(task['id'])[0]))
        go.set()  # the child's request ends as its host lets it: nothing is cut
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        item, = self.interrupts(task['id'])
        self.assertEqual((item['reason'], self.ours(item)['limit']['key']), (ev.LIMIT, 'limits.max_minutes'))
        self.assertEqual(item['message'], 'This run has reached its time limit of 1 minute. Allow 1 more?')
        raised = self.ours(item)['limit']['raise']  # the setting's minute beyond the hour worked past it
        self.assertAlmostEqual(raised, 60, delta=1)
        self.assertNotIn('subagentRunId', item)
        self.assertNotIn('agent', self.ours(item))
        self.assertEqual(self.kit['kit_read'].calls, [{'key': 'c'}])
        self.assertEqual(len(self.asked['Task A.']), 1)  # no request of the child's after the time
        child_id = self.child_id(task['id'], 'a')
        self.assertEqual(self.ended_of(task['id'], child_id)[-1]['outcome']['type'], 'suspended')
        # Raised, the run goes on for every agent.
        self.ahead(0)
        self.script += [answering(piece(calls=[wait('a', seconds=30)]), done()), answering(piece('Done.'), done())]
        task = self.respond(task['id'], LIMIT_RAISE)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.asked['Task A.']), 2)
        self.assertEqual(Executor._fold(self.db.runs.read_events(task['id'])).raised_minutes, raised)
        self.assertWellFormed(task['id'])

    def test_unattended_the_run_fails_in_words_and_a_child_whose_request_hangs_is_stopped(self):
        entered = threading.Event()
        self.child('Task A.', waiting(entered))
        task = self.start([piece(calls=[spawn('Task A.', name='a')]), done()],
                          [piece(calls=[wait('a', seconds=600)]), done()], profile='cli')
        self.assertTrue(entered.wait(WAIT))
        self.in_wait(task['id'])
        self.ahead(3600)
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.FAILED)
        closing = self.closing(task['id'])
        self.assertEqual((closing['type'], closing['code'], closing['message']),
                         (ev.RUN_ERROR, 'limit', 'This run reached its time limit of 1 minute.'))
        last = self.ended_of(task['id'], self.child_id(task['id'], 'a'))[-1]
        self.assertEqual((last['type'], last.get('code')), (ev.SUBAGENT_ERROR, 'cancelled'))
        self.assertWellFormed(task['id'])

    def test_a_parent_that_answered_while_its_agent_works_is_woken_by_the_time_too(self):
        # The run waits for its agents with no request of its own (`wait_for_any`); unattended, it fails at the time.
        entered = threading.Event()
        self.child('Task A.', waiting(entered))
        task = self.start([piece(calls=[spawn('Task A.', name='a')]), done()], [piece('For now.'), done()],
                          profile='cli')
        self.assertTrue(entered.wait(WAIT))
        self.replied(task['id'], 2)
        self.ahead(3600)
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.FAILED)
        self.assertEqual(self.closing(task['id'])['message'], 'This run reached its time limit of 1 minute.')
        self.assertEqual(len(self.calls), 2)  # no request after the answer
        last = self.ended_of(task['id'], self.child_id(task['id'], 'a'))[-1]
        self.assertEqual((last['type'], last.get('code')), (ev.SUBAGENT_ERROR, 'cancelled'))
        self.assertWellFormed(task['id'])

    def test_a_recipe_run_as_a_sub_agent_brings_no_time_limit_of_its_own(self):
        hub = SimpleNamespace(context=SimpleNamespace(request={'settings': {'limits.max_minutes': {
            'value': 30, 'layer': 'global'}}}, profile='tab'), kind=SimpleNamespace(settings=self.db.settings))
        found = subagents.Agents._tightened(hub, {'settings': {'limits.max_minutes': 5, 'limits.max_turns': 3}})
        self.assertEqual(found['limits.max_minutes'], {'value': 30, 'layer': 'global'})  # the run's stands
        self.assertEqual(found['limits.max_turns'], {'value': 3, 'layer': 'recipe'})


class SearchPermitTests(QuestionCase):
    def setUp(self):
        super().setUp()
        self.db.settings.set('approval.host_search', 'always')  # the default asks nothing (WP-410)

    def test_the_search_s_permit_is_asked_by_a_child_once_for_the_run(self):
        able = replace(LOCAL_SERVER, web_search=True)

        def capabilities(provider, details):  # the children's model can search; the parent's cannot
            return able if threading.current_thread().name == 'TureenSubagent' else LOCAL_SERVER
        patched = patch.object(OllamaProvider, 'model_capabilities', capabilities)
        patched.start()
        self.addCleanup(patched.stop)
        self.child('Task A.', answering(piece('A.'), done()))
        self.child('Task B.', answering(piece('B.'), done()))
        task = self.go([piece(calls=[spawn('Task A.', name='a'), spawn('Task B.', name='b')]), done()],
                       [piece(calls=[wait(seconds=600)]), done()], tools=[*ON, 'web_search'])
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        item, = self.interrupts(task['id'])
        asker = item['subagentRunId']
        self.assertEqual(self.ours(item)['tool'], 'web_search')
        permits = [event for event in self.stored_of(task['id'], ev.TOOL_CALL_START) if self.ours(event).get('permit')]
        self.assertEqual([event['subagentRunId'] for event in permits], [asker])
        self.assertEqual(self.asked, {})  # no request was made once it was asked
        self.script += [answering(piece(calls=[wait('a', seconds=30)]), done()),
                        answering(piece(calls=[wait('b', seconds=30)]), done()), answering(piece('Done.'), done())]
        task = self.respond(task['id'], 'allow_run')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        permits = [event for event in self.stored_of(task['id'], ev.TOOL_CALL_START) if self.ours(event).get('permit')]
        self.assertEqual(len(permits), 1)
        for name in ('Task A.', 'Task B.'):
            request, = self.asked[name]
            self.assertTrue(any(tool.get('type') == 'web_search' for tool in request['tools']))
        for request in self.calls:
            self.assertFalse(any(tool.get('type') == 'web_search' for tool in request.get('tools') or ()))
        self.assertWellFormed(task['id'])


    def test_the_search_s_permit_refused_holds_for_every_agent_of_the_run(self):
        able = replace(LOCAL_SERVER, web_search=True)
        parent_able = threading.Event()

        def capabilities(provider, details):  # the children's model can search; the parent's from the answer on
            return able if threading.current_thread().name == 'TureenSubagent' or parent_able.is_set() \
                else LOCAL_SERVER
        patched = patch.object(OllamaProvider, 'model_capabilities', capabilities)
        patched.start()
        self.addCleanup(patched.stop)
        self.child('Task A.', answering(piece('A.'), done()))
        self.child('Task B.', answering(piece('B.'), done()))
        task = self.go([piece(calls=[spawn('Task A.', name='a'), spawn('Task B.', name='b')]), done()],
                       [piece(calls=[wait(seconds=600)]), done()], tools=[*ON, 'web_search'])
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        parent_able.set()
        self.script += [answering(piece(calls=[wait('a', seconds=30)]), done()),
                        answering(piece(calls=[wait('b', seconds=30)]), done()), answering(piece('Done.'), done())]
        task = self.respond(task['id'], 'reject_once')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        permits = [event for event in self.stored_of(task['id'], ev.TOOL_CALL_START) if self.ours(event).get('permit')]
        self.assertEqual(len(permits), 1)
        self.assertEqual(len(self.stored_of(task['id'], ev.RUN_STARTED)), 2)  # nobody was asked again
        for request in [*self.asked['Task A.'], *self.asked['Task B.'], *self.calls[2:]]:
            self.assertFalse(any(tool.get('type') == 'web_search' for tool in request.get('tools') or ()))
        self.assertWellFormed(task['id'])

    def settled_off_the_lock(self):
        """Every permit's settling looks first, from another thread, whether the lock of the run's agents is free, and
        fails the run where it is held: its tool's thread could never end, and the run, its stop and the engine's stop
        would wait for ever. The list of what was found, one for each permit settled."""
        found: list = []
        settle = Executor._settle

        def look(executor, context, tools, calls, *args, **kwargs):
            if any(one.written.permit for one in calls):
                lock = owners.held(context).lock

                def probe():
                    free = lock.acquire(timeout=5)
                    if free:
                        lock.release()
                    found.append(free)
                thread = threading.Thread(target=probe, daemon=True)
                thread.start()
                thread.join(WAIT)
                if found[-1:] != [True]:
                    raise AssertionError('The permit is settled with the lock of the run\'s agents held')
            return settle(executor, context, tools, calls, *args, **kwargs)
        patched = patch.object(Executor, '_settle', look)
        patched.start()
        self.addCleanup(patched.stop)
        return found

    def assertLet(self, task_id):
        """The run has one permit, let with nothing asked, its result written."""
        permit, = [event for event in self.stored_of(task_id, ev.TOOL_CALL_START) if self.ours(event).get('permit')]
        result, = [event for event in self.stored_of(task_id, ev.TOOL_CALL_RESULT)
                   if event['toolCallId'] == permit['toolCallId']]
        self.assertEqual(self.ours(result)['ending'], ev.ENDED_OK)
        self.assertEqual(len(self.stored_of(task_id, ev.RUN_STARTED)), 1)  # nobody was asked

    def test_the_search_s_permit_let_with_nothing_asked_holds_up_no_run_with_agents(self):
        """A run with the tools of sub-agents on and Web search by the host at never hung before its first request: the permit's
        round waited, with the lock of the run's agents held, for its tool's thread, which takes that lock to end."""
        self.db.settings.set('approval.host_search', 'never')
        patched = patch.object(OllamaProvider, 'model_capabilities',
                               lambda provider, details: replace(LOCAL_SERVER, web_search=True))
        patched.start()
        self.addCleanup(patched.stop)
        found = self.settled_off_the_lock()
        task = self.go([piece('Done.'), done()], tools=[*ON, 'web_search'])
        self.assertEqual((task['status']['state'], found), (rec.COMPLETED, [True]))
        self.assertLet(task['id'])
        request, = self.calls
        self.assertTrue(any(tool.get('type') == 'web_search' for tool in request['tools']))
        self.assertWellFormed(task['id'])

    def test_the_search_s_permit_let_with_nothing_asked_is_one_for_two_children(self):
        self.db.settings.set('approval.host_search', 'never')
        able = replace(LOCAL_SERVER, web_search=True)

        def capabilities(provider, details):  # the children's model can search; the parent's cannot
            return able if threading.current_thread().name == 'TureenSubagent' else LOCAL_SERVER
        patched = patch.object(OllamaProvider, 'model_capabilities', capabilities)
        patched.start()
        self.addCleanup(patched.stop)
        found = self.settled_off_the_lock()
        self.child('Task A.', answering(piece('A.'), done()))
        self.child('Task B.', answering(piece('B.'), done()))
        task = self.go([piece(calls=[spawn('Task A.', name='a'), spawn('Task B.', name='b')]), done()],
                       [piece(calls=[wait('a', seconds=30)]), done()], [piece(calls=[wait('b', seconds=30)]), done()],
                       [piece('Done.'), done()], tools=[*ON, 'web_search'])
        self.assertEqual((task['status']['state'], found), (rec.COMPLETED, [True]))
        self.assertLet(task['id'])
        for name in ('Task A.', 'Task B.'):
            request, = self.asked[name]
            self.assertTrue(any(tool.get('type') == 'web_search' for tool in request['tools']))
        self.assertWellFormed(task['id'])

    def test_a_permit_answered_before_an_agent_takes_the_lock_is_waited_for_by_nobody(self):
        """CI's fault in WP-259 (fixed in 5113a5c): another agent's permit was answered between this agent's look at
        the log and the lock; the wait loop then waited `PERMIT_WAIT` for a result already written. Called directly,
        the log holding an answered permit: it comes back at once with an empty round and writes nothing."""
        ending = threading.Event()
        holding = owners.Held(threading.Condition(), ending.is_set)
        context = SimpleNamespace(held=holding)
        executor = Executor.__new__(Executor)
        written: list = []
        found: list = []
        with patch.object(executors, 'PERMIT_WAIT', 600.0), \
                patch.object(Executor, '_permit_of', return_value=executors._PERMIT_ANSWERED), \
                patch.object(Executor, 'write_calls', side_effect=lambda *args, **kwargs: written.append(args)):
            thread = threading.Thread(target=lambda: found.append(executor.permit(context, None, 'web_search')),
                                      daemon=True)
            began = time.monotonic()
            thread.start()
            thread.join(5)
            waited = time.monotonic() - began
            ending.set()  # with the fault, the wait ends at the stretch's end: a deadline for the thread
            with holding.lock:
                holding.lock.notify_all()
            thread.join(WAIT)
        self.assertFalse(thread.is_alive())
        self.assertLess(waited, 5)
        self.assertEqual(found, [executors.Round()])
        self.assertEqual(written, [])


class MergedTests(unittest.TestCase):
    def test_one_interrupt_for_each_limit_its_calls_every_agent_s(self):
        def limit(item_id, key, calls, path=None):
            found = {'key': key, **({'path': path} if path else {})}
            return ev.interrupt(item_id, ev.LIMIT, 'Over.', metadata={'asker': 'executor', 'limit': found,
                                                                       'calls': calls})
        approval = ev.interrupt('q1', ev.APPROVAL, 'Allow?', tool_call_id='c0', subagent_run_id='s1')
        made, ids = subagents.Agents._merged([
            limit('l1', 'limits.max_tool_calls', ['c1']), approval, limit('l2', 'limits.max_tool_calls', ['c2', 'c1']),
            limit('l3', 'limits.cost_budget', []), limit('l4', 'limits.edit_failures', [], 'a'),
            limit('l5', 'limits.edit_failures', [], 'b')])
        self.assertEqual([item['id'] for item in made], ['l1', 'q1', 'l3', 'l4', 'l5'])
        self.assertEqual(made[0]['metadata'][ev.TUREEN]['calls'], ['c1', 'c2'])
        self.assertEqual(ids, {'l1': 'l1', 'q1': 'q1', 'l2': 'l1', 'l3': 'l3', 'l4': 'l4', 'l5': 'l5'})


class SlowWrite(Waiting):
    """A write held open until released or stopped: asked about as writes are, then slow as it runs."""
    name, title, risk_class = 'kit_slow_write', 'Slow write', WRITE_CLASS


SLOW = {'function': {'name': 'kit_slow_write', 'arguments': {}}}


def after(*events, chunks):
    """A reply given once each of `events` is set."""
    def chat(kwargs):
        for event in events:
            if not event.wait(WAIT):
                raise AssertionError('The reply was never let go')
        yield from chunks
    return chat


class RestTests(QuestionCase):
    """A stretch's end as the agents come to rest (WP-259's fix round): a pause and a question, a child stopped or
    closed at rest, a round that said it would ask and did not, a message to a child at rest, the time to answer."""

    def open(self):
        self.kit.setdefault('kit_slow_write', SlowWrite())
        self.kit.setdefault('kit_roled', Roled())
        return super().open()

    def rested(self, task_id, name):
        """Wait until the child `name` rests on its question."""
        child_id = self.child_id(task_id, name)
        test_engine.until(lambda: self.hubs and isinstance(
            getattr(self.hubs[-1].children.get(child_id), 'rested', None), loop.Ask))
        if getattr(self, 'planting', None) is not None:  # commands kept for it and for the first agent (WP-266)
            self.planting = (plant(task_id, child_id), plant(task_id, None))
        return child_id

    def stretches(self, task_id):
        return len(self.stored_of(task_id, ev.RUN_STARTED))

    def result_of(self, task_id, call_id):
        found = [event for event in self.stored_of(task_id, ev.TOOL_CALL_RESULT) if event['toolCallId'] == call_id]
        return found[0] if found else None

    def calls_of(self, task_id, child_id, name):
        return [event['toolCallId'] for event in self.stored_of(task_id, ev.TOOL_CALL_START)
                if event.get('subagentRunId') == child_id and event['toolCallName'] == name]

    def test_a_pause_taken_as_a_child_asks_ends_with_the_question_alone(self):
        entered, go = threading.Event(), threading.Event()
        self.child('Task A.', gated(entered, go, piece(calls=[WRITE]), done()), answering(piece('A wrote.'), done()))
        task = self.start([piece(calls=[spawn('Task A.', name='a')]), done()],
                          [piece(calls=[wait('a', seconds=600)]), done()])
        self.assertTrue(entered.wait(WAIT))
        self.assertEqual(self.engine.pause({'taskId': task['id']}), {})
        test_engine.until(lambda: self.hubs[-1].suspending)  # the parent took the pause
        go.set()  # the child's turn in flight ends with a call asked about
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        item, = self.interrupts(task['id'])  # the approval alone: no pause beside it
        self.assertEqual(item['reason'], ev.APPROVAL)
        self.assertNamed(item, self.child_id(task['id'], 'a'), 'a')
        self.script += [answering(piece(calls=[wait('a', seconds=30)]), done()), answering(piece('Done.'), done())]
        task = self.respond(task['id'], 'allow_once')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.kit['kit_write'].calls, [{'key': 'k', 'lines': ['x']}])
        self.assertEqual(len(self.asked['Task A.']), 2)
        self.assertWellFormed(task['id'])

    def stopped_at_rest(self, closing):
        """Child a asks while b is in its request (and the parent in its second, which closes a, where `closing`);
        a is stopped or closed at rest; then b's turn ends."""
        in_b, go_b, in_parent, go_parent = (threading.Event() for _ in range(4))
        self.child('Task A.', after(in_b, *([in_parent] if closing else []),
                                    chunks=(piece(calls=[WRITE]), done())))
        self.child('Task B.', gated(in_b, go_b, piece(calls=[call('kit_read', key='b')]), done()),
                   answering(piece('B read.'), done()))
        second = gated(in_parent, go_parent, piece(calls=[close('a')]), done()) if closing else \
            answering(piece(calls=[wait(seconds=600)]), done())
        self.script += [answering(piece(calls=[spawn('Task A.', name='a'), spawn('Task B.', name='b')]), done()),
                        second, answering(piece(calls=[wait('b', seconds=30)]), done()),
                        *(answering(piece('Done.'), done()) for _ in range(3))]
        task = self.sent(send_params('Do it.', TARGET, tools=ON))
        child_id = self.rested(task['id'], 'a')
        if closing:
            go_parent.set()
            test_engine.until(lambda: self.results_of(task['id'], subagents.CLOSE))
        else:
            self.assertEqual(self.engine.stop_subagent({'taskId': task['id'], 'subagentRunId': child_id}), {})
        go_b.set()
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        # Nothing was asked and nobody paused: one stretch, the other child and the parent went on.
        self.assertEqual(self.stretches(task['id']), 1)
        last, = self.ended_of(task['id'], child_id)
        self.assertEqual((last['type'], last.get('code')), (ev.SUBAGENT_ERROR, 'closed' if closing else 'cancelled'))
        write, = self.calls_of(task['id'], child_id, 'kit_write')
        self.assertEqual(self.result_of(task['id'], write)['content'], 'Stopped')
        self.assertEqual(self.kit['kit_write'].calls, [])
        self.assertEqual(len(self.asked['Task B.']), 2)
        self.assertWellFormed(task['id'])
        return task, child_id

    def test_a_child_stopped_at_rest_after_it_asked_asks_nothing_and_the_others_go_on(self):
        task, child_id = self.stopped_at_rest(closing=False)
        self.assertIn(child_id, self.assertToldOnce(task['id']))  # told of as any ending

    def test_a_child_closed_at_rest_after_it_asked_asks_nothing_and_the_others_go_on(self):
        task, child_id = self.stopped_at_rest(closing=True)
        self.assertNotIn(child_id, self.assertToldOnce(task['id']))  # the parent closed it: not told

    def test_a_child_stopped_at_rest_ends_its_commands_alone(self):
        self.planting = ()
        self.stopped_at_rest(closing=False)
        its, parent = self.planting
        test_engine.until(lambda: parent.stopped)  # the run's commands end as it closes, after its state is told
        self.assertEqual((its.stopped, parent.stopped), ('its agent ended', 'its run ended'))

    def test_a_child_closed_at_rest_ends_its_commands_alone(self):
        self.planting = ()
        self.stopped_at_rest(closing=True)
        its, parent = self.planting
        test_engine.until(lambda: parent.stopped)  # the run's commands end as it closes, after its state is told
        self.assertEqual((its.stopped, parent.stopped), ('its agent ended', 'its run ended'))

    def test_a_round_that_would_ask_stopped_as_its_slow_call_runs_pauses_nobody(self):
        held = self.kit['kit_wait']
        in_b, go_b = threading.Event(), threading.Event()
        self.child('Task A.', after(in_b, chunks=(piece(calls=[HOLD, WRITE]), done())))
        self.child('Task B.', gated(in_b, go_b, piece(calls=[call('kit_read', key='b')]), done()),
                   answering(piece('B read.'), done()))
        task = self.start([piece(calls=[spawn('Task A.', name='a'), spawn('Task B.', name='b')]), done()],
                          [piece(calls=[wait(seconds=600)]), done()], [piece(calls=[wait('b', seconds=30)]), done()],
                          *([piece('Done.'), done()] for _ in range(3)), tools=[*ON, 'kit_wait'])
        self.assertTrue(held.reached.wait(WAIT))
        test_engine.until(lambda: self.hubs[-1].suspending)  # it said it will ask
        child_id = self.child_id(task['id'], 'a')
        self.assertEqual(self.engine.stop_subagent({'taskId': task['id'], 'subagentRunId': child_id}), {})
        self.assertTrue(held.stopped.wait(WAIT))
        go_b.set()
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.stretches(task['id']), 1)
        self.assertEqual([event['type'] for event in self.stored_of(task['id'], ev.RUN_FINISHED)], [ev.RUN_FINISHED])
        self.assertEqual(self.closing(task['id'])['outcome']['type'], 'success')
        last, = self.ended_of(task['id'], child_id)
        self.assertEqual((last['type'], last.get('code')), (ev.SUBAGENT_ERROR, 'cancelled'))
        self.assertEqual(self.kit['kit_write'].calls, [])
        self.assertEqual(len(self.asked['Task B.']), 2)
        self.assertWellFormed(task['id'])

    def over_the_limit(self, parent_call):
        """Maximum tool calls 2: a child's read and the spawn spend it; the parent's `parent_call` and the child's
        next read wait on the one question."""
        self.db.settings.set('limits.max_tool_calls', 2)
        in_child, go_child, in_parent, go_parent = (threading.Event() for _ in range(4))
        self.child('Task A.', answering(piece(calls=[call('kit_read', key='x')]), done()),
                   gated(in_child, go_child, piece(calls=[call('kit_read', key='y')]), done()),
                   answering(piece('A done.'), done()))
        self.script += [answering(piece(calls=[spawn('Task A.', name='a')]), done()),
                        gated(in_parent, go_parent, piece(calls=[parent_call]), done())]
        task = self.sent(send_params('Do it.', TARGET, tools=ON))
        self.assertTrue(in_child.wait(WAIT) and in_parent.wait(WAIT))
        test_engine.until(lambda: self.made(task['id']) == 2)
        go_parent.set()
        test_engine.until(lambda: self.hubs[-1].suspending)
        go_child.set()
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        item, = self.interrupts(task['id'])
        self.assertEqual(len(self.ours(item)['calls']), 2)
        self.script += [answering(piece('Done.'), done()) for _ in range(3)]
        task = self.respond(task['id'], LIMIT_RAISE)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertWellFormed(task['id'])
        return task, self.child_id(task['id'], 'a')

    def test_a_wait_taken_up_after_a_raise_waits_on_children_that_run(self):
        task, child_id = self.over_the_limit(wait('a', seconds=5))
        found, = self.results_of(task['id'], subagents.WAIT)
        self.assertEqual([(one['state'], one.get('answer')) for one in found['agents']], [('ended', 'A done.')])
        self.assertEqual(sorted(one['key'] for one in self.kit['kit_read'].calls), ['x', 'y'])

    def test_a_close_taken_up_after_a_raise_writes_the_child_closed_and_its_waiting_call_a_result(self):
        task, child_id = self.over_the_limit(close('a'))
        last = self.ended_of(task['id'], child_id)[-1]
        self.assertEqual((last['type'], last.get('code')), (ev.SUBAGENT_ERROR, 'closed'))
        for call_id in self.calls_of(task['id'], child_id, 'kit_read'):
            self.assertIsNotNone(self.result_of(task['id'], call_id))

    def test_each_question_s_time_to_answer_runs_from_the_stretch_s_end(self):
        self.db.settings.set('approval.wait_seconds', 100)
        in_b, go_b = threading.Event(), threading.Event()
        self.child('Task A.', after(in_b, chunks=(piece(calls=[WRITE]), done())))
        self.child('Task B.', gated(in_b, go_b, piece(calls=[call('kit_read', key='b')]), done()))
        task = self.start([piece(calls=[spawn('Task A.', name='a'), spawn('Task B.', name='b')]), done()],
                          [piece(calls=[wait(seconds=600)]), done()])
        self.rested(task['id'], 'a')
        threading.Event().wait(0.3)  # b's turn lasts past the moment a asked
        released = time.time()
        go_b.set()
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        item, = self.interrupts(task['id'])
        expires = datetime.fromisoformat(item['expiresAt'].replace('Z', '+00:00')).timestamp()
        self.assertGreaterEqual(expires, released + 100 - 0.002)

    def test_a_child_s_call_approved_then_stopped_as_it_runs_has_its_result(self):
        held = self.kit['kit_slow_write']
        self.child('Task A.', answering(piece(calls=[SLOW]), done()), answering(piece('A went on.'), done()))
        task = self.go([piece(calls=[spawn('Task A.', name='a')]), done()],
                       [piece(calls=[wait('a', seconds=600)]), done()], tools=[*ON, 'kit_slow_write'])
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        child_id = self.child_id(task['id'], 'a')
        in_parent, go_parent = threading.Event(), threading.Event()
        self.script += [gated(in_parent, go_parent, piece(calls=[wait('a', seconds=30)]), done()),
                        answering(piece(calls=[send('a', 'Go on.')]), done()),
                        answering(piece(calls=[wait('a', seconds=30)]), done()),
                        *(answering(piece('Done.'), done()) for _ in range(3))]
        item, = self.interrupts(task['id'])
        self.engine.send(test_engine.answer(task['id'], [ev.resume_entry(item['id'], payload={
            'optionId': 'allow_once'})], int(self.task(task['id'])['generation'])))
        self.assertTrue(held.reached.wait(WAIT))  # taken up in the next stretch, and running
        self.assertEqual(self.engine.stop_subagent({'taskId': task['id'], 'subagentRunId': child_id}), {})
        self.assertTrue(held.stopped.wait(WAIT))
        go_parent.set()
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        slow, = self.calls_of(task['id'], child_id, 'kit_slow_write')
        self.assertIsNotNone(self.result_of(task['id'], slow))
        going_on = self.asked['Task A.'][-1]['messages']
        given = [message for message in going_on if message.get('role') == 'tool']
        self.assertTrue(given)
        self.assertNotIn(NO_RESULT, json.dumps(going_on))
        self.assertWellFormed(task['id'])

    def test_a_message_sent_to_a_child_at_rest_is_kept_and_written_before_its_suspension(self):
        in_b, go_b, in_parent, go_parent = (threading.Event() for _ in range(4))
        self.child('Task A.', after(in_b, in_parent, chunks=(piece(calls=[WRITE]), done())),
                   answering(piece('A wrote.'), done()))
        self.child('Task B.', gated(in_b, go_b, piece(calls=[call('kit_read', key='b')]), done()),
                   answering(piece('B read.'), done()))
        self.script += [answering(piece(calls=[spawn('Task A.', name='a'), spawn('Task B.', name='b')]), done()),
                        gated(in_parent, go_parent, piece(calls=[send('a', 'Also this.')]), done())]
        task = self.sent(send_params('Do it.', TARGET, tools=ON))
        child_id = self.rested(task['id'], 'a')
        go_parent.set()
        test_engine.until(lambda: self.results_of(task['id'], subagents.SEND))
        go_b.set()
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        sent, = self.results_of(task['id'], subagents.SEND)
        self.assertEqual((sent['state'], sent['note']), ('working', subagents.RESTING_NOTE))
        events = [event for _s, event in self.stored(task['id']) if event.get('subagentRunId') == child_id]
        said = [index for index, event in enumerate(events)
                if event['type'] == ev.TEXT_MESSAGE_START and event.get('role') == 'user']
        suspended = next(index for index, event in enumerate(events) if event['type'] == ev.SUBAGENT_FINISHED)
        self.assertEqual(len(said), 2)  # its task, then the message
        self.assertLess(said[-1], suspended)
        self.script += [answering(piece(calls=[wait('a', seconds=30)]), done()),
                        answering(piece(calls=[wait('b', seconds=30)]), done()),
                        *(answering(piece('Done.'), done()) for _ in range(3))]
        task = self.respond(task['id'], 'allow_once')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertIn('Also this.', json.dumps(self.asked['Task A.'][-1]['messages']))
        self.assertWellFormed(task['id'])

    def test_a_child_waiting_on_its_question_when_the_parent_s_answer_ends_the_run_is_refused_run_ended(self):
        self.db.settings.set('limits.max_tool_calls', 3)
        in_child, go_child, in_parent, go_parent = (threading.Event() for _ in range(4))
        self.child('Task A.', gated(in_child, go_child, piece(calls=[WRITE]), done()))
        self.script += [answering(piece(calls=[spawn('Task A.', name='a')]), done()),
                        gated(in_parent, go_parent, piece(calls=[call('kit_read', key=key) for key in 'pq']), done())]
        task = self.sent(send_params('Do it.', TARGET, tools=ON))
        self.assertTrue(in_child.wait(WAIT) and in_parent.wait(WAIT))
        go_child.set()
        self.rested(task['id'], 'a')
        go_parent.set()  # p is the third call; q waits on the limit
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        child_id = self.child_id(task['id'], 'a')
        asked = {item['reason']: item for item in self.interrupts(task['id'])}
        self.assertEqual(set(asked), {ev.LIMIT, ev.APPROVAL})
        options = [LIMIT_FINISH if item['reason'] == ev.LIMIT else 'allow_once'
                   for item in self.interrupts(task['id'])]
        task = self.answer_all(task['id'], *options)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        write, = self.calls_of(task['id'], child_id, 'kit_write')
        self.assertEqual(self.ours(self.result_of(task['id'], write))['code'], 'run_ended')
        self.assertEqual(self.kit['kit_write'].calls, [])
        last = self.ended_of(task['id'], child_id)[-1]
        self.assertEqual((last['type'], last.get('code')), (ev.SUBAGENT_ERROR, 'cancelled'))
        self.assertWellFormed(task['id'])

    def test_the_cost_budget_reached_by_a_child_is_asked_once_as_the_run_s(self):
        self.db.settings.set('limits.cost_budget', 0.5)
        go = threading.Event()
        self.child('Task A.', gated(threading.Event(), go, piece(calls=[call('kit_priced', cost=1.0)]), done()),
                   answering(piece('A.'), done()))
        task = self.start([piece(calls=[spawn('Task A.', name='a')]), done()],
                          [piece(calls=[wait('a', seconds=600)]), done()], tools=[*ON, 'kit_priced'])
        # The child spends only once the parent waits, so that it is the child that meets the budget, at its next
        # request, and not the parent before its own (which is asked the same, with the child at rest and no asker).
        test_engine.until(lambda: self.calls_of(task['id'], None, subagents.WAIT))
        go.set()
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        item, = self.interrupts(task['id'])
        self.assertEqual((item['reason'], self.ours(item)['limit']['key']), (ev.LIMIT, 'limits.cost_budget'))
        self.assertNotIn('subagentRunId', item)
        self.assertNotIn('agent', self.ours(item))
        child_id = self.child_id(task['id'], 'a')
        self.assertEqual(self.suspended_of(task['id'], child_id), [ev.subagent_suspended([item['id']])])
        self.script += [answering(piece(calls=[wait('a', seconds=30)]), done()), answering(piece('Done.'), done())]
        task = self.respond(task['id'], LIMIT_RAISE)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.asked['Task A.']), 2)
        self.assertWellFormed(task['id'])

    def test_two_children_reaching_the_cost_budget_at_once_are_one_question(self):
        self.db.settings.set('limits.cost_budget', 0.5)
        go = threading.Event()
        for name in 'ab':
            self.child(f'Task {name.upper()}.', gated(threading.Event(), go, piece(calls=[
                call('kit_priced', cost=1.0)]), done()), answering(piece(f'{name}.'), done()))
        task = self.start([piece(calls=[spawn('Task A.', name='a'), spawn('Task B.', name='b')]), done()],
                          [piece(calls=[wait(seconds=600)]), done()], tools=[*ON, 'kit_priced'])
        test_engine.until(lambda: len(self.asked.get('Task A.', ())) + len(self.asked.get('Task B.', ())) == 2)
        go.set()
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        item, = self.interrupts(task['id'])
        self.assertEqual((item['reason'], self.ours(item)['limit']['key']), (ev.LIMIT, 'limits.cost_budget'))
        self.assertNotIn('subagentRunId', item)
        task = self.respond(task['id'], LIMIT_FINISH)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.ours(self.closing(task['id']))['limit']['key'], 'limits.cost_budget')
        self.assertWellFormed(task['id'])

    def test_the_parent_s_wait_beside_its_own_call_asked_about_comes_back_at_once(self):
        in_child, go_child = threading.Event(), threading.Event()
        self.child('Task A.', gated(in_child, go_child, piece('A.'), done()))
        # The parent's second reply waits for the child to be inside its first request: the question it asks ends the
        # stretch, and a child not yet at its request then would never make it.
        task = self.start([piece(calls=[spawn('Task A.', name='a')]), done()],
                          self.after(in_child, piece(calls=[WRITE, wait('a', seconds=600)]), done()))
        self.assertTrue(in_child.wait(WAIT))
        test_engine.until(lambda: self.results_of(task['id'], subagents.WAIT))  # back before the child ended
        go_child.set()
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        item, = self.interrupts(task['id'])
        self.assertEqual(item['reason'], ev.APPROVAL)
        self.assertNotIn('subagentRunId', item)
        self.assertTrue(only_waited(self.waits(task['id'])[0]))
        self.script += [answering(piece(calls=[wait('a', seconds=30)]), done()), answering(piece('Done.'), done())]
        task = self.respond(task['id'], 'allow_once')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.kit['kit_write'].calls, [{'key': 'k', 'lines': ['x']}])
        self.assertWellFormed(task['id'])

    def test_a_role_s_question_from_a_child_is_asked_and_names_it(self):
        roled = self.kit['kit_roled']
        self.child('Task A.', answering(piece(calls=[bare('kit_roled')]), done()), answering(piece('A.'), done()))
        task = self.go([piece(calls=[spawn('Task A.', name='a')]), done()],
                       [piece(calls=[wait('a', seconds=600)]), done()], tools=[*ON, 'kit_roled'])
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        item, = self.interrupts(task['id'])
        self.assertEqual((item['reason'], self.ours(item)['role']), (ev.QUESTION, 'writer'))
        self.assertNamed(item, self.child_id(task['id'], 'a'), 'a')
        self.script += [answering(piece(calls=[wait('a', seconds=30)]), done()), answering(piece('Done.'), done())]
        payload = {'hostId': 'b52e', 'model': 'two', 'remember': 'run'}
        self.engine.send(test_engine.answer(task['id'], [ev.resume_entry(item['id'], payload=payload)],
                                            int(self.task(task['id'])['generation'])))
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(roled.models, [('b52e', 'two')])
        self.assertWellFormed(task['id'])


FOLDER_ON = ['read', 'write', 'edit', *subagents.NAMES]


def file_call(name, path, **arguments):
    return call(name, path=path, **arguments)


class FolderCase(SubagentCase):
    """An agent's run with sub-agents in a working folder the test made under a temporary folder, granted
    `trusted` so that its file tools run unasked (the folder store's home folder is the test's own; the keys in
    memory), its notes file written first (WP-260)."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='tureen-agents-folder-')
        self.addCleanup(temp.cleanup)
        root = os.path.realpath(temp.name)
        self.home, self.work = (os.path.join(root, name) for name in ('home', 'work'))
        for folder in (self.home, self.work):
            os.makedirs(folder)
        super().setUp()
        self.storage.credentials = MemoryKeys()
        self.db.folders.environ = {'HOME': self.home}
        self.db.folders.add(self.work, trust='trusted')
        self.put('notes.txt', 'one\ntwo\n')

    def put(self, name, text):
        with open(os.path.join(self.work, name), 'w', encoding='utf-8') as stream:
            stream.write(text)

    def held(self, name):
        path = os.path.join(self.work, name)
        if not os.path.exists(path):
            return None
        with open(path, encoding='utf-8') as stream:
            return stream.read()

    def start(self, *replies, tools=FOLDER_ON, prompt='Do it.', profile='tab'):
        self.script += [answering(*chunks) for chunks in replies]
        return self.sent(send_params(prompt, TARGET, tools=tools, folder=self.work), profile)

    def child_results(self, task_id, child_id):
        """A child's calls and what each ended with, in order: (name, ending, content)."""
        starts = {event['toolCallId']: event for event in self.stored_of(task_id, ev.TOOL_CALL_START)}
        return [(starts[event['toolCallId']]['toolCallName'], self.ours(event)['ending'], event['content'])
                for event in self.stored_of(task_id, ev.TOOL_CALL_RESULT) if event.get('subagentRunId') == child_id]


class FolderTests(FolderCase):
    """Agents in one folder (WP-260): two children write one file, one after the other or refused; Revert puts back
    a child's changes with the run's; the words of a run with a working folder."""

    def test_the_second_child_writes_and_edits_on_what_the_first_left(self):
        self.child('Task A.', answering(piece(calls=[file_call('write', 'notes.txt', content='A\n')]), done()),
                   answering(piece('A wrote.'), done()))
        self.child('Task B.', answering(piece(calls=[file_call('read', 'notes.txt')]), done()),
                   answering(piece(calls=[file_call('write', 'notes.txt', content='B\n')]), done()),
                   answering(piece(calls=[file_call('edit', 'notes.txt', old_text='B', new_text='C')]), done()),
                   answering(piece('B wrote.'), done()))
        task = self.go([piece(calls=[spawn('Task A.', name='a')]), done()],
                       [piece(calls=[wait('a', seconds=30)]), done()],
                       [piece(calls=[spawn('Task B.', name='b')]), done()],
                       [piece(calls=[wait('b', seconds=30)]), done()],
                       [piece('Done.'), done()], tools=FOLDER_ON)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        ids = {name: self.child_id(task['id'], name) for name in ('a', 'b')}
        self.assertEqual([(name, ending) for name, ending, _content in self.child_results(task['id'], ids['a'])],
                         [('write', 'ok')])
        # Its read came after the first child's write: its write and its edit go through.
        self.assertEqual([(name, ending) for name, ending, _content in self.child_results(task['id'], ids['b'])],
                         [('read', 'ok'), ('write', 'ok'), ('edit', 'ok')])
        self.assertEqual(self.held('notes.txt'), 'C\n')
        self.assertWellFormed(task['id'])

    def test_a_child_s_change_over_a_file_another_changed_since_it_read_it_is_refused_in_words(self):
        for name, arguments, words in (
                ('write', {'content': 'B\n'}, os_write.OTHERS_CHANGED.format(path=os.path.join(self.work, 'notes.txt'))),
                ('edit', {'old_text': 'two', 'new_text': 'TWO'}, 'old_text was not found in the file.')):
            with self.subTest(tool=name):
                self.put('notes.txt', 'one\ntwo\n')
                # The second child reads; the first writes once it has; the second changes the file once it has.
                read, wrote, free = threading.Event(), threading.Event(), threading.Event()
                free.set()
                self.tasks.clear()
                self.child('Task A.', gated(threading.Event(), read,
                                            piece(calls=[file_call('write', 'notes.txt', content='A\n')]), done()),
                           gated(wrote, free, piece('A wrote.'), done()))
                self.child('Task B.', answering(piece(calls=[file_call('read', 'notes.txt')]), done()),
                           gated(read, wrote, piece(calls=[file_call(name, 'notes.txt', **arguments)]), done()),
                           answering(piece('B is done.'), done()))
                task = self.go([piece(calls=[spawn('Task B.', name='b'), spawn('Task A.', name='a')]), done()],
                               [piece(calls=[wait('a', seconds=30)]), done()],
                               [piece(calls=[wait('b', seconds=30)]), done()],
                               [piece('Done.'), done()], tools=FOLDER_ON)
                self.assertEqual(task['status']['state'], rec.COMPLETED)
                child_b = self.child_id(task['id'], 'b')
                (_read, ok, _text), (_name, ending, content) = self.child_results(task['id'], child_b)
                self.assertEqual((ok, ending), ('ok', 'error'))
                self.assertIn(words, content)
                if name == 'edit':
                    self.assertIn('Read the file again', content)
                self.assertEqual(self.held('notes.txt'), 'A\n')  # what the first child wrote stands
                self.assertWellFormed(task['id'])

    def test_revert_all_puts_back_both_children_s_changes_and_one_of_a_child_s_alone(self):
        self.child('Task A.', answering(piece(calls=[file_call('write', 'made-a.txt', content='a\n'),
                                                     file_call('edit', 'notes.txt', old_text='one', new_text='ONE')]),
                                        done()),
                   answering(piece('A wrote.'), done()))
        self.child('Task B.', answering(piece(calls=[file_call('write', 'made-b.txt', content='b\n'),
                                                     file_call('edit', 'notes.txt', old_text='two', new_text='TWO')]),
                                        done()),
                   answering(piece('B wrote.'), done()))
        task = self.go([piece(calls=[spawn('Task A.', name='a'), spawn('Task B.', name='b')]), done()],
                       [piece(calls=[wait('a', seconds=30)]), done()],
                       [piece(calls=[wait('b', seconds=30)]), done()],
                       [piece(calls=[file_call('write', 'made-p.txt', content='p\n')]), done()],
                       [piece('Done.'), done()], tools=FOLDER_ON)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        task_id = task['id']
        ids = {name: self.child_id(task_id, name) for name in ('a', 'b')}
        self.assertEqual(self.held('notes.txt'), 'ONE\nTWO\n')
        # Each change is kept under the run, with its call, whose owner the log holds: whose it was is not kept again.
        owner_of = {event['toolCallId']: event.get('subagentRunId') for event in self.stored_of(task_id,
                                                                                             ev.TOOL_CALL_START)}
        rows = self.db.changes.changes(run_id=task_id)
        self.assertEqual(sorted((os.path.basename(row['path']), owner_of[row['tool_call_id']]) for row in rows),
                         sorted([('made-a.txt', ids['a']), ('notes.txt', ids['a']), ('made-b.txt', ids['b']),
                                 ('notes.txt', ids['b']), ('made-p.txt', None)]))
        listed = self.engine.list_changes({'runId': task_id})['changes']
        self.assertEqual(len(listed), 5)
        # One change of a child's, alone.
        made_b, = [one for one in listed if one['path'].endswith('made-b.txt')]
        self.assertEqual(self.engine.revert_changes({'id': made_b['id']}),
                         {'reverted': [made_b['id']], 'changedSince': [], 'refused': []})
        self.assertIsNone(self.held('made-b.txt'))
        # Then all of the run's, whoever made them, the last first.
        answer = self.engine.revert_changes({'runId': task_id})
        self.assertEqual(answer['reverted'], [one['id'] for one in reversed(listed) if one['id'] != made_b['id']])
        self.assertEqual((answer['changedSince'], answer['refused']), ([], []))
        self.assertEqual(self.held('notes.txt'), 'one\ntwo\n')
        for name in ('made-a.txt', 'made-b.txt', 'made-p.txt'):
            self.assertIsNone(self.held(name), name)

    def test_the_words_for_agents_in_one_folder_are_in_a_new_agent_s_prompts(self):
        self.child('Task A.', answering(piece('A found.'), done()))
        task = self.go([piece(calls=[spawn('Task A.', name='a')]), done()],
                       [piece(calls=[wait('a', seconds=30)]), done()], [piece('Done.'), done()], tools=FOLDER_ON)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        parent = self.calls[0]['messages'][0]['content']
        self.assertIn(f'{subagents.PARENT} {subagents.PARENT_FOLDERS}', parent)
        self.assertNotIn(subagents.CHILD_FOLDERS, parent)
        request, = self.asked['Task A.']
        child = request['messages'][0]['content']
        self.assertIn(f'{subagents.CHILD} {subagents.CHILD_FOLDERS}', child)
        self.assertNotIn(subagents.PARENT_FOLDERS, child)
        self.assertEqual(self.offered(request), ['edit', 'read', 'write'])


ROLES = {'orchestrator': {'hostId': TARGET['hostId'], 'model': TARGET['model']}}


def recipe_doc(name='Summarise', prompt='Sum up {{topic}}.', **more):
    """A saved prompt recipe, run by the orchestrator's model (the parent's own here)."""
    return {'format': 1, 'name': name, 'description': 'Sums a topic up.', 'prompt': prompt, 'roles': ROLES,
            'variables': [{'name': 'topic', 'type': 'text', 'label': 'What to sum up'}], **more}


def spawn_recipe(recipe, variables=None, **fields):
    arguments = {'recipe': recipe, **({'variables': variables} if variables is not None else {}), **fields}
    return {'function': {'name': subagents.SPAWN, 'arguments': arguments}}


class RecipeChildCase(SubagentCase):
    """A recipe as a sub-agent (WP-261): the recipes the run offers are the record's `agentRecipes`, `chosen`."""

    def setUp(self):
        super().setUp()
        self.chosen: list = []

    def keep(self, document, recipe_id=None):
        """Save `document` (in place of the recipe `recipe_id`); its row as the engine gives it."""
        return self.engine.put_recipe({'document': document, **({'id': recipe_id} if recipe_id else {})})['recipe']

    def start(self, *replies, tools=ON, prompt='Do it.', profile='tab'):
        self.script += [answering(*chunks) for chunks in replies]
        return self.sent(send_params(prompt, TARGET, tools=tools, agent_recipes=self.chosen or None), profile)

    def spawned(self, task_id):
        """The parent's spawn results, in order: structured where it started one, else its words."""
        return self.results_of(task_id, subagents.SPAWN)

    def ours_of(self, task_id, name):
        """What a sub-agent's announce keeps of it (`subagents.KEY`), at its first announce."""
        return next(event['metadata'][ev.TUREEN][subagents.KEY] for event in self.started(task_id)
                    if event['name'] == name)


class RecipeChildTests(RecipeChildCase):
    def test_a_recipe_runs_as_a_child_with_its_variables_and_the_parent_reads_its_answer(self):
        document = recipe_doc(system='One line about {{topic}}.')
        row = self.keep(document)
        self.chosen = [row['id']]
        self.child('Sum up tides.', answering(piece('Tides rise twice a day.'), done()))
        task = self.go([piece(calls=[spawn_recipe('Summarise', {'topic': 'tides'}, name='s')]), done()],
                       [piece(calls=[wait('s', seconds=30)]), done()], [piece(calls=[listing()]), done()],
                       [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        task_id = task['id']
        waited, = self.results_of(task_id, subagents.WAIT)
        self.assertEqual([(one['name'], one['recipe'], one['state'], one['answer']) for one in waited['agents']],
                         [('s', 'Summarise', 'ended', 'Tides rise twice a day.')])
        listed, = self.results_of(task_id, subagents.LIST)
        self.assertEqual([(one['name'], one['recipe']) for one in listed['agents']], [('s', 'Summarise')])
        # Its record: the recipe's id, name and version, its document as it was, and the values.
        ours = self.ours_of(task_id, 's')
        self.assertEqual(ours['recipe']['id'], row['id'])
        self.assertEqual(ours['recipe']['name'], 'Summarise')
        self.assertEqual((ours['values'], ours['document']), ({'topic': 'tides'}, document))
        self.assertEqual(ours['target']['model'], TARGET['model'])
        self.assertEqual(ours['tools'], ['kit_read', 'kit_write'])
        # Its first message is the prompt filled; its system prompt the child's words, then the recipe's system.
        request, = self.asked['Sum up tides.']
        self.assertEqual(request['messages'][1:], [{'role': 'user', 'content': 'Sum up tides.'}])
        system = request['messages'][0]['content']
        self.assertIn(subagents.CHILD, system)
        self.assertTrue(system.endswith('\n\nOne line about tides.'), system[-100:])
        self.assertNotIn(subagents.RECIPES, system)
        # It is offered none of the five tools.
        self.assertEqual(self.offered(request), ['kit_read', 'kit_write'])
        # The parent is told of the recipes it may start, after its words.
        parent = self.calls[0]['messages'][0]['content']
        self.assertIn(f'{subagents.PARENT}\n\n{subagents.RECIPES}\n- Summarise: Sums a topic up.\n'
                      '  - topic (text; required): What to sum up', parent)
        self.assertWellFormed(task_id)

    def test_a_recipe_has_the_host_s_search_of_the_run_only_where_it_names_it(self):
        """WP-379: on by default for an agent and for no recipe, so one that names no tools has the run's but that."""
        self.chosen = [self.keep(recipe_doc())['id'],
                       self.keep(recipe_doc('Searching', 'Look up {{topic}}.', tools=['kit_read', 'web_search']))['id']]
        self.child('Sum up tides.', answering(piece('Tides rise twice a day.'), done()))
        self.child('Look up tides.', answering(piece('Tides rise.'), done()))
        task = self.go([piece(calls=[spawn_recipe('Summarise', {'topic': 'tides'}, name='s'),
                                     spawn_recipe('Searching', {'topic': 'tides'}, name='l')]), done()],
                       [piece(calls=[wait('s', 'l', seconds=30)]), done()], [piece('Done.'), done()],
                       tools=[*ON, 'web_search'])
        self.assertEqual(self.ours_of(task['id'], 's')['tools'], ['kit_read', 'kit_write'])
        self.assertEqual(self.ours_of(task['id'], 'l')['tools'], ['kit_read', 'web_search'])

    def test_a_recipe_s_sub_agent_does_not_think_whatever_the_run_s_level(self):
        self.chosen = [self.keep(recipe_doc())['id']]
        self.child('Sum up tides.', answering(piece('Tides rise twice a day.'), done()))
        self.script += [answering(piece(calls=[spawn_recipe('Summarise', {'topic': 'tides'}, name='s')]), done()),
                        answering(piece(calls=[wait('s', seconds=30)]), done()), answering(piece('Done.'), done())]
        task = self.sent(send_params('Do it.', TARGET, tools=ON, agent_recipes=self.chosen, thinking='high'), 'tab')
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual([request['thinking'] for request in self.asked['Sum up tides.']], [False])
        self.assertEqual({request['thinking'] for request in self.calls}, {'high'})

    def test_the_recipes_are_named_in_the_record_s_order_the_same_in_every_request_and_none_that_cannot_run(self):
        second = self.keep(recipe_doc('Second', variables=[{'name': 'topic', 'type': 'choice', 'choices': ['a', 'b'],
                                                            'default': 'a'}]))
        first = self.keep(recipe_doc('First'))
        lacking = self.keep(recipe_doc('Writes', tools=['kit_write']))
        agent = self.keep(recipe_doc('Folder', preset='agent'))
        files = self.keep(recipe_doc('Files', tools=['kit_read', 'read']))
        self.chosen = [second['id'], lacking['id'], first['id'], agent['id'], files['id']]
        task = self.go([piece(calls=[call('kit_read', key='x')]), done()], [piece('Done.'), done()],
                       tools=['kit_read', *subagents.NAMES])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        one, two = (request['messages'][0]['content'] for request in self.calls)
        self.assertEqual(one, two)
        self.assertIn(f'{subagents.PARENT}\n\n{subagents.RECIPES}\n- Second: Sums a topic up.\n'
                      '  - topic (choice of a, b; optional)\n- First: Sums a topic up.\n'
                      '  - topic (text; required): What to sum up\n\nRoles:', one)
        for name in ('Writes', 'Folder', 'Files'):
            self.assertNotIn(f'- {name}', one)
        # None may be started: each in words that say why; a recipe not chosen in words that name those that are.
        self.tasks.clear()
        task = self.go([piece(calls=[spawn_recipe('Writes', {'topic': 'x'}), spawn_recipe('Folder', {'topic': 'x'}),
                                     spawn_recipe('Files', {'topic': 'x'}), spawn_recipe('Absent')]), done()],
                       [piece('Done.'), done()], tools=['kit_read', *subagents.NAMES])
        self.assertEqual(self.spawned(task['id']), [
            'The recipe Writes needs the tool kit_write, which you do not have.',
            'The recipe Folder works in a folder, and this run has none.',
            'The recipe Files works in a folder, and this run has none.',
            'No recipe named Absent is offered to this run. Those that are: Second, First.'])
        self.assertEqual(self.started(task['id']), [])

    def test_a_task_and_a_recipe_together_neither_and_what_a_recipe_says_itself_are_the_call_s_error(self):
        row = self.keep(recipe_doc())
        self.chosen = [row['id']]
        task = self.go([piece(calls=[spawn_recipe('Summarise', {'topic': 'x'}, task='Also this.'),
                                     {'function': {'name': subagents.SPAWN, 'arguments': {'name': 'n'}}},
                                     spawn_recipe('Summarise', {'topic': 'x'}, tools=['kit_read']),
                                     spawn_recipe('Summarise', {'topic': 'x'}, role='orchestrator'),
                                     spawn_recipe('Summarise', {'topic': 'x'}, thinking='default'),
                                     spawn_recipe('Summarise', {'topic': 3}),
                                     spawn_recipe('Summarise'),
                                     spawn('A task.', variables={'topic': 'x'})]), done()],
                       [piece('Done.'), done()])
        self.assertEqual(self.spawned(task['id']), [
            'Give spawn_agent a task or a recipe, not both.', 'Give spawn_agent a task, or a recipe by its name.',
            'tools is not given with a recipe: the recipe says its own.',
            'role is not given with a recipe: the recipe says its own.',
            'thinking is not given with a recipe: its run has thinking off.',
            'variables.topic: this does not fit the type text.', 'variables.topic: this variable needs a value.',
            'variables go with a recipe, not with a task.'])
        self.assertEqual(self.started(task['id']), [])

    def test_its_answer_fits_its_schema_and_is_given_as_json_and_one_that_does_not_fit_fails_it(self):
        schema = {'type': 'object', 'properties': {'count': {'type': 'integer'}}, 'required': ['count']}
        row = self.keep(recipe_doc(result=schema))
        self.chosen = [row['id']]
        self.child('Sum up tides.', answering(piece('{"count": 2}'), done()))
        self.child('Sum up waves.', answering(piece('Two.'), done()))
        task = self.go([piece(calls=[spawn_recipe('Summarise', {'topic': 'tides'}, name='t'),
                                     spawn_recipe('Summarise', {'topic': 'waves'}, name='w')]), done()],
                       [piece(calls=[wait('t', seconds=30)]), done()], [piece(calls=[wait('w', seconds=30)]), done()],
                       [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        found = {one['name']: one for result in self.results_of(task['id'], subagents.WAIT)
                 for one in result['agents']}
        self.assertEqual((found['t']['state'], found['t']['answer']), ('ended', {'count': 2}))
        finished, = self.ended_of(task['id'], found['t']['agent'])
        self.assertIs(finished['metadata'][ev.TUREEN]['resultChecked'], True)
        self.assertEqual(found['w']['state'], 'failed')
        self.assertTrue(found['w']['error'].startswith('The answer does not fit the recipe’s result'), found['w'])
        failed, = self.ended_of(task['id'], found['w']['agent'])
        self.assertEqual((failed['type'], failed['code']), (ev.SUBAGENT_ERROR, 'result'))
        self.assertWellFormed(task['id'])

    def test_a_file_variable_takes_a_handle_this_session_keeps_and_no_path_for_a_recipe_in_no_folder(self):
        row = self.keep(recipe_doc('Read', prompt='Read {{source}}.',
                                   variables=[{'name': 'source', 'type': 'file', 'label': 'The text'}]))
        self.chosen = [row['id']]
        self.child('Read text#1.', answering(piece('Read it.'), done()), answering(piece('Read it too.'), done()))
        task = self.go([piece(calls=[call('kit_store', kind='text', text='blue')]), done()],
                       [piece(calls=[spawn_recipe('Read', {'source': 'text#1'}, name='r'),
                                     spawn_recipe('Read', {'source': 'text#9'}),
                                     spawn_recipe('Read', {'source': {'ref': 'text#1'}}, name='q'),
                                     spawn_recipe('Read', {'source': 'notes.txt'})]), done()],
                       [piece(calls=[wait('r', 'q', seconds=30)]), done()],
                       [piece(calls=[wait('r', 'q', seconds=30)]), done()], [piece('Done.'), done()],
                       tools=['kit_store', *ON])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        started, refused, again, path = self.spawned(task['id'])
        self.assertEqual((started['name'], again['name']), ('r', 'q'))
        self.assertEqual(refused, 'variables.source: text#9 names nothing kept in this session.')
        self.assertEqual(path, 'variables.source: the recipe Read works in no folder, so a file is given to it as a '
                               'handle, such as text#1.')
        self.assertEqual(self.ours_of(task['id'], 'r')['values'], {'source': 'text#1'})
        self.assertEqual(self.ours_of(task['id'], 'q')['values'], {'source': 'text#1'})
        self.assertEqual(len(self.asked['Read text#1.']), 2)

    def test_a_pause_and_a_new_engine_go_on_with_the_recipe_as_it_was_at_the_spawn(self):
        document = recipe_doc(system='Old words.')
        row = self.keep(document)
        self.chosen = [row['id']]
        entered, go = threading.Event(), threading.Event()
        self.child('Sum up tides.', gated(entered, go, piece(calls=[call('kit_read', key='x')]), done()),
                   answering(piece('Tides.'), done()))
        task = self.start([piece(calls=[spawn_recipe('Summarise', {'topic': 'tides'}, name='s')]), done()],
                          [piece(calls=[wait('s', seconds=60)]), done()])
        self.assertTrue(entered.wait(WAIT))
        self.assertEqual(self.engine.pause({'taskId': task['id']}), {})
        go.set()
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        self.keep(recipe_doc(prompt='Now {{topic}}.', system='New words.', tools=['kit_read']), row['id'])
        self.restart()
        self.script += [answering(piece(calls=[wait('s', seconds=60)]), done()), answering(piece('Done.'), done())]
        task = self.carry_on(task['id'])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        first, second = self.asked['Sum up tides.']
        for request in (first, second):
            self.assertTrue(request['messages'][0]['content'].endswith('\n\nOld words.'))
            self.assertEqual(self.offered(request), ['kit_read', 'kit_write'])
        self.assertEqual([message['role'] for message in second['messages']], ['system', 'user', 'assistant', 'tool'])
        announced = [event for event in self.started(task['id']) if event['name'] == 's']
        self.assertEqual(len(announced), 2)
        self.assertEqual({json.dumps(event['metadata'][ev.TUREEN][subagents.KEY]['document'], sort_keys=True)
                          for event in announced}, {json.dumps(document, sort_keys=True)})
        waited = self.results_of(task['id'], subagents.WAIT)
        self.assertEqual([(one['recipe'], one['state'], one.get('answer')) for one in waited[-1]['agents']],
                         [('Summarise', 'ended', 'Tides.')])
        self.assertWellFormed(task['id'])

    def test_send_input_gives_a_recipe_child_more_to_do_on_its_history(self):
        row = self.keep(recipe_doc())
        self.chosen = [row['id']]
        self.child('Sum up tides.', answering(piece('Tides.'), done()), answering(piece('Tides, and the moon.'), done()))
        task = self.go([piece(calls=[spawn_recipe('Summarise', {'topic': 'tides'}, name='s')]), done()],
                       [piece(calls=[wait('s', seconds=30)]), done()],
                       [piece(calls=[send('s', 'And the moon?')]), done()],
                       [piece(calls=[wait('s', seconds=30)]), done()], [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        waited = self.results_of(task['id'], subagents.WAIT)
        self.assertEqual([one['answer'] for found in waited for one in found['agents']],
                         ['Tides.', 'Tides, and the moon.'])
        _first, again = self.asked['Sum up tides.']
        self.assertEqual([message['content'] for message in again['messages'][1:]],
                         ['Sum up tides.', 'Tides.', 'And the moon?'])
        self.assertTrue(again['messages'][0]['content'].startswith(loop.RULES))
        self.assertWellFormed(task['id'])

    def test_its_settings_tighten_the_run_s_and_never_loosen_them(self):
        row = self.keep(recipe_doc(settings={'limits.max_turns': 1}))
        self.chosen = [row['id']]
        self.child('Sum up tides.', answering(piece(calls=[call('kit_read', key='x')]), done()),
                   answering(piece('Never.'), done()))
        task = self.go([piece(calls=[spawn_recipe('Summarise', {'topic': 'tides'}, name='s')]), done()],
                       [piece(calls=[wait('s', seconds=30)]), done()], [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        waited, = self.results_of(task['id'], subagents.WAIT)
        one, = waited['agents']
        self.assertEqual((one['state'], one['turns']), ('ended', 1))
        self.assertIn('limits.max_turns (1)', one['note'])
        self.assertEqual(len(self.asked['Sum up tides.']), 1)
        hub = self.hubs[-1]
        looser = hub._tightened({'settings': {'limits.max_turns': 10 ** 6, 'limits.max_tool_calls': 1,
                                              'limits.cost_budget': 0, 'limits.max_minutes': 1,
                                              subagents.AGENTS_AT_ONCE: 1}})
        run = self.db.runs.get_run(task['id'])['request']['settings']
        for key in ('limits.max_turns', *subagents.RUN_LIMITS):
            self.assertEqual(looser[key], run[key], key)  # looser, or a limit of the run's
        self.assertEqual(set(subagents.RUN_LIMITS), {'limits.max_tool_calls', 'limits.cost_budget',
                                                     'limits.max_minutes', subagents.AGENTS_AT_ONCE})
        # A run's record that lacks a key (one recorded before the setting was) is compared with its default.
        older = SimpleNamespace(context=SimpleNamespace(request={'settings': {}}, profile='cli'), kind=hub.kind)
        self.assertNotIn('limits.max_turns', subagents.Agents._tightened(older, {'settings': {'limits.max_turns': 99}}))
        self.assertEqual(subagents.Agents._tightened(older, {'settings': {'limits.max_turns': 3}})['limits.max_turns'],
                         {'value': 3, 'layer': 'recipe'})

    def test_a_recipe_s_lower_maximum_tool_calls_is_not_its_own_the_run_s_stands(self):
        row = self.keep(recipe_doc(settings={'limits.max_tool_calls': 1}))
        self.chosen = [row['id']]
        self.child('Sum up tides.', answering(piece(calls=[call('kit_read', key='x'), call('kit_read', key='y')]),
                                              done()), answering(piece('Tides.'), done()))
        task = self.go([piece(calls=[call('kit_read', key='a'), call('kit_read', key='b')]), done()],
                       [piece(calls=[spawn_recipe('Summarise', {'topic': 'tides'}, name='s')]), done()],
                       [piece(calls=[wait('s', seconds=30)]), done()], [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)  # nothing asked, no limit reached
        waited, = self.results_of(task['id'], subagents.WAIT)
        self.assertEqual([(one['state'], one['answer']) for one in waited['agents']], [('ended', 'Tides.')])
        child_id = self.child_id(task['id'], 's')
        found = FolderCase.child_results(self, task['id'], child_id)
        self.assertEqual([(name, ending) for name, ending, _content in found], [('kit_read', 'ok'), ('kit_read', 'ok')])

    def test_the_exact_name_first_and_one_without_case_only_where_it_is_the_only_one(self):
        """Two saved recipes are never named alike but for case (the store's index on the folded name), so a name
        without case finds the one; the exact name is taken first all the same (`Agents.recipe`)."""
        row = self.keep(recipe_doc())
        with self.assertRaises(Exception) as raised:
            self.keep(recipe_doc('summarise'))
        self.assertIn('another recipe is named', str(raised.exception))
        self.chosen = [row['id']]
        self.child('Sum up tides.', answering(piece('Tides.'), done()))
        task = self.go([piece(calls=[spawn_recipe('SUMMARISE', {'topic': 'tides'}, name='s')]), done()],
                       [piece(calls=[wait('s', seconds=30)]), done()], [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.ours_of(task['id'], 's')['recipe']['id'], row['id'])
        alike = [{'name': 'Summarise'}, {'name': 'summarise'}]
        stub = SimpleNamespace(_chosen=lambda: alike, _runs=lambda found: True,
                               _shaped=lambda found: (_ for _ in ()).throw(LookupError(found['name'])))
        for wanted, taken in (('summarise', 'summarise'), ('Summarise', 'Summarise')):
            with self.subTest(wanted=wanted), self.assertRaises(LookupError) as raised:
                subagents.Agents.recipe(stub, {'recipe': wanted}, None)
            self.assertEqual(str(raised.exception), taken)
        with self.assertRaises(subagents.ToolError) as refused:
            subagents.Agents.recipe(stub, {'recipe': 'SUMMARISE'}, None)
        self.assertEqual(str(refused.exception), 'No recipe named SUMMARISE is offered to this run. '
                                                 'Those that are: Summarise, summarise.')


class RecipeChoiceTests(RecipeChildCase):
    def test_an_id_that_is_no_saved_prompt_recipe_is_refused_as_the_run_starts(self):
        steps = self.keep({'format': 1, 'name': 'Steps', 'steps': [{'tool': 'kit_read', 'args': {'key': 'x'}}]})
        for recipe_id in ('no-such-id', steps['id']):
            with self.subTest(recipe_id=recipe_id):
                self.chosen = [recipe_id]
                task = self.go()
                self.assertEqual(task['status']['state'], rec.REJECTED)
                self.assertEqual(task['status']['message']['parts'][0]['text'],
                                 f'{recipe_id} is not the id of a saved prompt recipe, so this run cannot offer it to '
                                 'its sub-agents.')
        with self.assertRaises(rec.InvalidRequest):
            self.kinds_agent().check({'kind': 'agent', 'agentRecipes': ['a', 'a']})

    def test_the_session_s_recipes_deleted_or_made_steps_since_are_left_out_and_the_run_starts(self):
        first = self.go()
        context_id = first['contextId']
        kept, gone, stepped = (self.keep(recipe_doc(name)) for name in ('Kept', 'Gone', 'Stepped'))
        self.engine.update_session({'contextId': context_id, 'settings': {'request': {
            'kind': 'agent', 'agentRecipes': [gone['id'], kept['id'], stepped['id']]}}})
        self.engine.delete_recipe({'id': gone['id']})
        self.keep({'format': 1, 'name': 'Stepped', 'steps': [{'tool': 'kit_read', 'args': {'key': 'x'}}]},
                  stepped['id'])
        self.script += [answering(piece('Done.'), done())]
        task = self.sent(send_params('Again.', TARGET, tools=ON, context_id=context_id))
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.db.runs.get_run(task['id'])['request']['agentRecipes'], [kept['id']])
        self.assertIn('- Kept: Sums a topic up.', self.calls[-1]['messages'][0]['content'])

    def kinds_agent(self):
        return loop.AgentKind(self.runtime.context)

    def test_the_request_s_else_the_session_s_else_none(self):
        one, two = self.keep(recipe_doc('One')), self.keep(recipe_doc('Two'))
        self.assertEqual(presets.requested({'request': {'agentRecipes': [one['id'], one['id'], two['id']]}}),
                         {'agentRecipes': [one['id'], two['id']]})
        self.assertNotIn('agentRecipes', presets.requested({'request': {'agentRecipes': 'x'}}))
        kind = self.kinds_agent()
        session = {'kind': 'agent', 'settings': {'request': {'agentRecipes': [two['id']]}}}
        self.assertEqual(kind.fill({'kind': 'agent'}, session)['agentRecipes'], [two['id']])
        self.assertEqual(kind.fill({'kind': 'agent', 'agentRecipes': [one['id']]}, session)['agentRecipes'],
                         [one['id']])
        self.assertNotIn('agentRecipes', kind.fill({'kind': 'agent'}, None))
        # An old client's preset is no other kind of session's: the session's are taken, and the preset is not kept.
        filled = kind.fill({'kind': 'agent', 'preset': presets.AGENT}, session)
        self.assertEqual((filled['agentRecipes'], 'preset' in filled), ([two['id']], False))


RECIPE_ON = ['read', 'write', 'edit', 'shell', *subagents.NAMES]


class RecipeFolderCase(FolderCase, RecipeChildCase):
    """An agent's run with sub-agents in a working folder that run recipes that work in one (WP-261), commands asked by
    rule."""

    def setUp(self):
        super().setUp()
        self.runtime.engine.containment = BY_RULE

    def go(self, *replies, tools=RECIPE_ON):
        return super().go(*replies, tools=tools)

    def start(self, *replies, tools=RECIPE_ON, prompt='Do it.', profile='tab'):
        self.script += [answering(*chunks) for chunks in replies]
        return self.sent(send_params(prompt, TARGET, tools=tools, folder=self.work,
                                     agent_recipes=self.chosen or None), profile)


def tidy(**more):
    return recipe_doc('Tidy', prompt='Tidy {{file}}.', preset='agent',
                      variables=[{'name': 'file', 'type': 'file', 'label': 'The file'}], **more)


class RecipeFolderTests(RecipeFolderCase):
    def test_a_file_inside_the_folders_is_read_as_read_would_and_its_full_path_given(self):
        self.chosen = [self.keep(tidy())['id']]
        path = os.path.join(self.work, 'notes.txt')
        self.child(f'Tidy {path}.', answering(piece('Tidied.'), done()))
        task = self.go([piece(calls=[spawn_recipe('Tidy', {'file': 'notes.txt'}, name='t')]), done()],
                       [piece(calls=[wait('t', seconds=30)]), done()], [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.ours_of(task['id'], 't')['values'], {'file': path})
        request, = self.asked[f'Tidy {path}.']
        self.assertIn(f'Your working folder is {self.work};', request['messages'][0]['content'])
        self.assertIn(f'{subagents.CHILD} {subagents.CHILD_FOLDERS}', request['messages'][0]['content'])
        self.assertEqual(self.offered(request), ['edit', 'read', 'shell', 'write'])

    def test_a_file_outside_the_folders_or_that_may_hold_keys_is_asked_about_and_a_no_starts_nothing(self):
        self.chosen = [self.keep(tidy())['id']]
        outside = os.path.join(self.home, 'notes.txt')
        with open(outside, 'w', encoding='utf-8') as stream:
            stream.write('far\n')
        self.put('.env', 'KEY=1\n')
        for given, path in ((outside, outside), ('.env', os.path.join(self.work, '.env'))):
            with self.subTest(given=given):
                self.tasks.clear()
                task = self.go([piece(calls=[spawn_recipe('Tidy', {'file': given}, name='t')]), done()])
                self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
                item, = self.closing(task['id'])['outcome']['interrupts']
                self.assertEqual(self.ours(item)['tool'], subagents.SPAWN)
                self.assertIn(path, json.dumps(item))
                self.script += [answering(piece('Not then.'), done())]
                task = self.respond(task['id'], 'reject_once')
                self.assertEqual(task['status']['state'], rec.COMPLETED)
                self.assertEqual(self.started(task['id']), [])
                self.assertEqual(self.asked, {})

    def test_a_check_that_fails_once_is_given_back_to_the_child_which_fixes_the_work(self):
        self.put('check.sh', 'echo checking\ntest -f done.txt\n')
        self.db.rules.add('command', prefix=['sh', 'check.sh'])
        self.chosen = [self.keep(tidy(check={'command': 'sh check.sh'}))['id']]
        path = os.path.join(self.work, 'notes.txt')
        self.child(f'Tidy {path}.', answering(piece('Done.'), done()),
                   answering(piece(calls=[file_call('write', 'done.txt', content='ok\n')]), done()),
                   answering(piece('Fixed.'), done()))
        with patch.object(runner, 'run', wraps=runner.run) as ran:
            task = self.go([piece(calls=[spawn_recipe('Tidy', {'file': 'notes.txt'}, name='t')]), done()],
                           [piece(calls=[wait('t', seconds=30)]), done()], [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        # A sub-agent's command is started for the run, as its agent's is; a look at the repositories for none.
        self.assertEqual({call.kwargs['for_run'].id for call in ran.call_args_list if 'for_run' in call.kwargs}, {task['id']})
        child_id = self.child_id(task['id'], 't')
        self.assertEqual([(name, ending) for name, ending, _content in self.child_results(task['id'], child_id)],
                         [('shell', 'error'), ('write', 'ok'), ('shell', 'ok')])
        _first, fixing, _last = self.asked[f'Tidy {path}.']
        self.assertEqual(fixing['messages'][-1]['role'], 'user')
        self.assertIn('Fix the work so that the check passes', fixing['messages'][-1]['content'])
        waited, = self.results_of(task['id'], subagents.WAIT)
        self.assertEqual([(one['state'], one['answer']) for one in waited['agents']], [('ended', 'Fixed.')])
        checks = [event for event in self.stored_of(task['id'], ev.TOOL_CALL_START) if self.ours(event).get('check')]
        self.assertEqual({event.get('subagentRunId') for event in checks}, {child_id})
        self.assertWellFormed(task['id'])

    def test_a_recipe_in_no_folder_under_a_run_with_one_has_no_folder_and_no_os_tools(self):
        self.chosen = [self.keep(recipe_doc())['id']]
        self.child('Sum up tides.', answering(piece('Tides.'), done()))
        task = self.go([piece(calls=[spawn_recipe('Summarise', {'topic': 'tides'}, name='s')]), done()],
                       [piece(calls=[wait('s', seconds=30)]), done()], [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        request, = self.asked['Sum up tides.']
        self.assertNotIn('Your working folder', request['messages'][0]['content'])
        self.assertNotIn(subagents.CHILD_FOLDERS, request['messages'][0]['content'])
        self.assertEqual(self.offered(request), [])
        self.assertEqual(self.ours_of(task['id'], 's')['tools'], [])


class InstructionsChildTests(RecipeFolderCase):
    """A project's instructions file (WP-264): a sub-agent's requests, and those of a recipe run as one, carry the block
    the run kept before its first request, read from the log: the file changed on disk meanwhile changes nothing."""

    def test_a_child_and_a_recipe_child_send_the_block_the_run_kept(self):
        folder_id = self.db.folders.folders()[0]['id']
        self.engine.update_folder({'id': str(folder_id), 'instructions': 'yes'})
        self.put('AGENTS.md', 'Use tabs.\n')
        self.chosen = [self.keep(tidy())['id']]
        path = os.path.join(self.work, 'notes.txt')
        self.child('Plain task.', answering(piece('Did it.'), done()))
        self.child(f'Tidy {path}.', answering(piece('Tidied.'), done()))

        def changing(kwargs):
            self.put('AGENTS.md', 'Changed since.\n')  # after the run read it, before any child asks
            return answering(piece(calls=[spawn('Plain task.', name='p')]), done())(kwargs)
        self.script.append(changing)
        task = self.go([piece(calls=[wait('p', seconds=30)]), done()],
                       [piece(calls=[spawn_recipe('Tidy', {'file': 'notes.txt'}, name='t')]), done()],
                       [piece(calls=[wait('t', seconds=30)]), done()], [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        block = instructions.block({'content': 'Use tabs.\n', 'cut': False})
        self.assertIn(block, self.calls[0]['messages'][0]['content'])
        self.assertIn(block, self.calls[-1]['messages'][0]['content'])
        for task_words in ('Plain task.', f'Tidy {path}.'):
            with self.subTest(child=task_words):
                system = self.asked[task_words][0]['messages'][0]['content']
                self.assertIn(block, system)
                self.assertNotIn('Changed since', system)
                self.assertIn(subagents.CHILD, system)
        kept = [event for _s, event in self.stored(task['id'])
                if event['type'] == ev.CUSTOM and event['name'] == ev.INSTRUCTIONS]
        self.assertEqual([event.get('subagentRunId') for event in kept], [None])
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
        self.assertLessEqual(size, RESULT_BYTES)
        self.assertEqual(len({len(found['answer']) for found in many}), 1)


def planning(*pairs):
    """A call of `update_plan` with the steps `pairs`, each (text, status); none clears the plan."""
    return {'function': {'name': plans.NAME, 'arguments': {
        'plan': [{'step': text, 'status': status} for text, status in pairs]}}}


def pending(*texts):
    """A plan as written whose steps are `texts`, each pending."""
    return {'plan': [{'step': text, 'status': plans.PENDING} for text in texts]}


def given_task(task, *texts):
    """A child's first message as its requests send it: its task, then the words of the plan it was given (WP-284)."""
    return f'{task}\n\n{plans.STARTED}\n{plans.compact(pending(*texts))}'


ON_PLAN = [*ON, plans.NAME]


class ChildPlanTests(SubagentCase):
    """A sub-agent's plan (step 12, WP-284): `spawn_agent`'s `plan`, written as the child's first, read with its task,
    kept and changed by the child; what `wait_agent` and `list_agents` give of it; the telling of an ending with steps
    not completed; and a plan refused with no child started."""

    def plans_of(self, task_id, owner):
        """The contents of the plans the agent `owner` wrote, in order."""
        return [event['content'] for _s, event in self.stored(task_id) if plans.is_plan(event, owner)]

    def test_a_child_reads_its_plan_with_its_task_keeps_it_and_is_read_back_by_its_parent(self):
        first = given_task('Task A.', 'Look', 'Count', 'Tell')
        entered, go = threading.Event(), threading.Event()
        rewritten = (('Look', 'completed'), ('Count', 'completed'), ('Tell', 'pending'), ('Check', 'pending'))
        self.child(first, answering(piece(calls=[planning(('Look', 'completed'), ('Count', 'in_progress'),
                                                          ('Tell', 'pending'))]), done()),
                   gated(entered, go, piece(calls=[planning(*rewritten)]), done()),
                   answering(piece('A counted 3.'), done()))
        waited, carry = threading.Event(), threading.Event()
        listed_, list_go = threading.Event(), threading.Event()
        task = self.start([piece(calls=[spawn('Task A.', name='a', plan=['Look', 'Count', 'Tell'])]), done()],
                          tools=ON_PLAN)
        self.script += [gated(listed_, list_go, piece(calls=[listing()]), done()),
                        answering(piece(calls=[wait('a', seconds=1)]), done()),
                        gated(waited, carry, piece('Waiting for a.'), done()),
                        answering(piece('Done.'), done())]
        task_id = task['id']
        a = self.child_id(task_id, 'a')
        # The plan is in the log at once, under the child's id, every step pending, before its first request: written
        # as the spawn's, with no explanation; and the words it reads with its task, kept as its own.
        test_engine.until(lambda: self.plans_of(task_id, a))
        self.assertTrue(listed_.wait(WAIT))
        self.assertTrue(entered.wait(WAIT))  # the child's second request: its first plan was marked
        events = [event for _s, event in self.stored(task_id)]
        spawned, = [event for event in events if event['type'] == ev.TOOL_CALL_START
                    and event['toolCallName'] == subagents.SPAWN]
        plan_at = next(index for index, event in enumerate(events) if plans.is_plan(event, a))
        self.assertEqual(events[plan_at]['content'], {'steps': pending('Look', 'Count', 'Tell')['plan'],
                                                      'callId': spawned['toolCallId']})
        self.assertEqual(events[plan_at]['messageId'], plans.activity_id(a))
        given = events[plan_at + 1]
        self.assertTrue(plans.is_given(given, a))
        self.assertEqual(given['value'], {'plan': pending('Look', 'Count', 'Tell'), 'done': 0, 'count': 3,
                                          PLAN_GIVEN: [own_plan.whole_steps(pending('Look', 'Count', 'Tell')['plan'])],
                                          'content': first.split('\n\n', 1)[1]})
        self.assertFalse(plans.is_given(given))  # never the run's first agent's
        self.assertLess(plan_at, next(index for index, event in enumerate(events) if event['type'] == ev.STEP_STARTED
                                      and event.get('subagentRunId') == a))
        self.assertEqual((events[plan_at - 1]['type'], events[plan_at - 1].get('subagentRunId')),
                         (ev.TEXT_MESSAGE_END, a))  # right after its task
        list_go.set()
        self.assertTrue(waited.wait(WAIT))
        go.set()
        carry.set()
        task = self.reach(task_id, *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        # Its spawn's result is as with no plan.
        self.assertEqual(self.results_of(task_id, subagents.SPAWN), [{'agent': a, 'name': 'a'}])
        # It read the plan with its task, joined to it, the same bytes in each request; it marked and rewrote it.
        requests = self.asked[first]
        self.assertEqual(len(requests), 3)
        self.assertEqual(requests[0]['messages'][1:], [{'role': 'user', 'content': first}])
        self.assertIn(plans.NAME, self.offered(requests[0]))
        for before, after in zip(requests, requests[1:]):
            tools, system, messages = serialised(before)
            later_tools, later_system, later = serialised(after)
            self.assertEqual((later_tools, later_system), (tools, system))
            self.assertEqual(later[:len(messages)], messages)
        self.assertEqual([[step['status'] for step in content['steps']] for content in self.plans_of(task_id, a)],
                         [['pending'] * 3, ['completed', 'in_progress', 'pending'],
                          ['completed', 'completed', 'pending', 'pending']])
        # `list_agents` and the wait that timed out give the count and the step in progress.
        listed, = self.results_of(task_id, subagents.LIST)
        self.assertEqual(listed['agents'], [{'agent': a, 'name': 'a', 'state': 'working', 'turns': 2,
                                             'plan': {'done': 1, 'steps': 3, 'inProgress': 'Count'}}])
        timed, = self.results_of(task_id, subagents.WAIT)
        self.assertEqual(timed['agents'], [{'agent': a, 'name': 'a', 'state': 'working', 'turns': 2,
                                            'plan': {'done': 1, 'steps': 3, 'inProgress': 'Count'}}])
        self.assertTrue(only_waited(self.waits(task_id)[0]))
        # It ended with two steps not completed: the telling gives its whole plan as it stood, once.
        words = self.ended_words(task_id, a, 'a')
        whole = {'plan': [{'step': text, 'status': status} for text, status in rewritten]}
        self.assertEqual(self.told(task_id), [(a, f'{words} Its plan, with steps not completed (2 of 4):\n'
                                                  f'{plans.compact(whole)}')])
        self.assertEqual(self.calls[-1]['messages'][-1]['content'], self.told(task_id)[0][1])
        # The session's plan gives it among the newest run's sub-agents', with no change to the call.
        found = self.engine.session_plan({'contextId': task['contextId']})
        self.assertEqual(found['agents'], [{'id': a, 'name': 'a', 'state': 'ended',
                                            'plan': {'steps': whole['plan']}, 'done': 2, 'count': 4}])
        self.assertIsNone(found['plan'])
        self.assertWellFormed(task_id)

    def test_list_agents_gives_no_plan_for_a_child_with_none_and_no_step_in_progress_where_none_is(self):
        entered_a, entered_b = threading.Event(), threading.Event()
        asking, go = threading.Event(), threading.Event()
        self.child(given_task('Task A.', 'Look', 'Tell'), waiting(entered_a))
        self.child('Task B.', waiting(entered_b))
        task = self.start([piece(calls=[spawn('Task A.', name='a', plan=['Look', 'Tell']),
                                        spawn('Task B.', name='b')]), done()], tools=ON_PLAN)
        self.script += [gated(asking, go, piece(calls=[listing()]), done()),
                        answering(piece(calls=[close('a'), close('b')]), done()), answering(piece('Done.'), done())]
        self.assertTrue(entered_a.wait(WAIT) and entered_b.wait(WAIT))
        go.set()
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        a, b = self.child_id(task['id'], 'a'), self.child_id(task['id'], 'b')
        listed, = self.results_of(task['id'], subagents.LIST)
        self.assertEqual(sorted(listed['agents'], key=lambda one: one['name']),
                         [{'agent': a, 'name': 'a', 'state': 'working', 'turns': 1, 'plan': {'done': 0, 'steps': 2}},
                          {'agent': b, 'name': 'b', 'state': 'working', 'turns': 1}])
        # A child with no plan reads its task alone, as before.
        request, = self.asked['Task B.']
        self.assertEqual(request['messages'][1:], [{'role': 'user', 'content': 'Task B.'}])
        self.assertWellFormed(task['id'])

    def test_an_ending_tells_the_plan_only_where_steps_are_not_completed(self):
        # One that completed every step, one with no plan, one that cleared it: none is told of a plan.
        self.child(given_task('Task A.', 'Look'), answering(piece(calls=[planning(('Look', 'completed'))]), done()),
                   answering(piece('A.'), done()))
        self.child('Task B.', answering(piece('B.'), done()))
        self.child(given_task('Task C.', 'Look'), answering(piece(calls=[planning()]), done()),
                   answering(piece('C.'), done()))
        task = self.start([piece(calls=[spawn('Task A.', name='a', plan=['Look']), spawn('Task B.', name='b'),
                                        spawn('Task C.', name='c', plan=['Look'])]), done()],
                          [piece('Waiting.'), done()], [piece('Still waiting.'), done()], [piece('Over.'), done()],
                          [piece('Over again.'), done()], tools=ON_PLAN)
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        told = dict(self.told(task['id']))
        self.assertEqual(len(told), 3)
        for name in ('a', 'b', 'c'):
            child_id = self.child_id(task['id'], name)
            self.assertEqual(told[child_id], self.ended_words(task['id'], child_id, name))
        self.assertEqual(self.plans_of(task['id'], self.child_id(task['id'], 'c'))[-1]['steps'], [])
        self.assertWellFormed(task['id'])

    def test_a_failed_and_a_stopped_child_with_steps_left_are_told_with_their_plan_and_one_completed_without(self):
        entered_b, entered_c = threading.Event(), threading.Event()
        self.child(given_task('Task B.', 'Look', 'Tell'), waiting(entered_b))
        self.child(given_task('Task C.', 'Look'), answering(piece(calls=[planning(('Look', 'completed'))]), done()),
                   waiting(entered_c))
        task = self.start([piece(calls=[spawn('Task A.', name='a', plan=['Look', 'Tell'],
                                              model={'host': 'a41d', 'name': 'gone'}),
                                        spawn('Task B.', name='b', plan=['Look', 'Tell']),
                                        spawn('Task C.', name='c', plan=['Look'])]), done()],
                          [piece('Waiting.'), done()], [piece('Still waiting.'), done()], [piece('Over.'), done()],
                          [piece('Over again.'), done()], tools=ON_PLAN)
        self.assertTrue(entered_b.wait(WAIT) and entered_c.wait(WAIT))
        a, b, c = (self.child_id(task['id'], name) for name in ('a', 'b', 'c'))
        test_engine.until(lambda: self.told(task['id']))
        for child_id in (b, c):
            self.assertEqual(self.engine.stop_subagent({'taskId': task['id'], 'subagentRunId': child_id}), {})
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        left = f'Its plan, with steps not completed (2 of 2):\n{plans.compact(pending("Look", "Tell"))}'
        self.assertEqual(dict(self.told(task['id'])), {
            a: f'Sub-agent a failed: gone on Local is no longer listed by its host, so it cannot be asked. {left}',
            b: f'Sub-agent b was stopped. {left}',
            c: 'Sub-agent c was stopped.'})
        self.assertWellFormed(task['id'])

    def test_a_child_started_again_reads_its_plan_where_it_did_with_the_same_bytes(self):
        first = given_task('Task A.', 'Look', 'Tell')
        self.child(first, answering(piece('A looked.'), done()), answering(piece('A told.'), done()))
        task = self.go([piece(calls=[spawn('Task A.', name='a', plan=['Look', 'Tell'])]), done()],
                       [piece(calls=[wait('a', seconds=30)]), done()],
                       [piece(calls=[send('a', 'Now tell.')]), done()],
                       [piece(calls=[wait('a', seconds=30)]), done()], [piece('Done.'), done()], tools=ON_PLAN)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        before, after = self.asked[first]
        tools, system, messages = serialised(before)
        later_tools, later_system, later = serialised(after)
        self.assertEqual((later_tools, later_system), (tools, system))
        self.assertEqual(later[:len(messages)], messages)
        self.assertEqual(json.dumps(after['messages']).count(json.dumps(plans.STARTED)[1:-1]), 1)
        a = self.child_id(task['id'], 'a')
        self.assertEqual(len([1 for _s, event in self.stored(task['id']) if plans.is_given(event, a)]), 1)
        self.assertWellFormed(task['id'])

    def test_a_plan_that_does_not_fit_with_a_recipe_or_with_the_plan_off_starts_no_child(self):
        too_many = [f'Step {number}' for number in range(plans.MOST_STEPS + 1)]
        cases = [
            (ON_PLAN, spawn('Task A.', plan=too_many),
             f'The plan has {plans.MOST_STEPS + 1} steps; it may have at most {plans.MOST_STEPS}.'),
            (ON_PLAN, spawn('Task A.', plan=['Look', 'x' * (plans.STEP_CHARS + 1)]),
             f'Step 2 is {plans.STEP_CHARS + 1} characters long; a step may have at most {plans.STEP_CHARS}.'),
            (ON_PLAN, spawn('Task A.', plan=['Look', ' ']), 'Step 2 has no text.'),
            (ON_PLAN, spawn_recipe('Summarise', {'topic': 'x'}, plan=['Look']), subagents.PLAN_RECIPE),
            (ON, spawn('Task A.', plan=['Look']), subagents.PLAN_OFF)]
        self.child('Task A.')
        self.child('Task B.')
        for tools, made, error in cases:
            with self.subTest(error=error):
                self.calls.clear()
                task = self.go([piece(calls=[made]), done()],
                               [piece(calls=[spawn('Task B.')]), done()], [piece(calls=[wait(seconds=30)]), done()],
                               [piece('Done.'), done()], tools=tools)
                self.assertEqual(task['status']['state'], rec.COMPLETED)
                refused, spawned = self.results_of(task['id'], subagents.SPAWN)
                self.assertEqual(refused, error)
                # No child of the refused call: the next is the run's first, its name agent-1.
                self.assertEqual([event['name'] for event in self.started(task['id'])], ['agent-1'])
                self.assertEqual(spawned['name'], 'agent-1')
                self.assertFalse([event for _s, event in self.stored(task['id'])
                                  if event['type'] == ev.ACTIVITY_SNAPSHOT or plans.is_given(event, spawned['agent'])])
                self.assertWellFormed(task['id'])
        # An empty list is no plan.
        task = self.go([piece(calls=[spawn('Task A.', plan=[])]), done()], [piece(calls=[wait(seconds=30)]), done()],
                       [piece('Done.'), done()], tools=ON)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.asked['Task A.'][-1]['messages'][1:], [{'role': 'user', 'content': 'Task A.'}])

    def test_a_plan_too_long_for_the_parent_s_figure_is_told_by_its_steps_not_completed_first(self):
        steps = [{'step': f'{number:03d}' + 'x' * (plans.STEP_CHARS - 3),
                  'status': plans.COMPLETED if number % 2 else plans.PENDING} for number in range(plans.MOST_STEPS)]
        plan = {'plan': steps, 'explanation': 'Why.'}
        words = 'Sub-agent a was stopped.'
        whole = subagents._left(words, plan, 10**6)
        self.assertEqual(whole, f'{words} Its plan, with steps not completed (25 of 50):\n{plans.compact(plan)}')
        most = 4096
        cut = subagents._left(words, plan, most)
        self.assertLessEqual(len(cut.encode('utf-8')), most)
        head, given = cut.split('\n')
        shown = json.loads(given)['plan']
        self.assertEqual(shown, [step for step in steps if step['status'] == plans.PENDING][:len(shown)])
        self.assertGreater(len(shown), 0)
        self.assertEqual(head, f'{words} Its plan, with steps not completed (25 of 50), is too long to give whole: its '
                               f'first {len(shown)} steps not completed, in order; {50 - len(shown)} of its steps are '
                               'left out.')
        # Every step completed, or a plan cleared: the words alone.
        self.assertEqual(subagents._left(words, {'plan': [{'step': 'a', 'status': plans.COMPLETED}]}, most), words)
        self.assertEqual(subagents._left(words, {'plan': []}, most), words)

    def test_a_deny_rule_on_update_plan_refuses_a_plan_as_the_plan_off_does(self):
        def hub(denied, tools=(plans.NAME,)):
            return SimpleNamespace(parent_tools=list(tools), context=None,
                                   kind=SimpleNamespace(plan_denied=lambda context: denied))
        self.assertEqual(subagents.Agents.planned(hub(False), {'task': 'x', 'plan': ['Look']}),
                         {'steps': pending('Look')['plan']})
        self.assertIsNone(subagents.Agents.planned(hub(True), {'task': 'x'}))
        for refused in (hub(True), hub(False, ())):
            with self.assertRaises(ToolError) as raised:
                subagents.Agents.planned(refused, {'task': 'x', 'plan': ['Look']})
            self.assertEqual(str(raised.exception), subagents.PLAN_OFF)
        self.assertEqual(subagents.SPAWN_INPUT['properties']['plan']['items'], {'type': 'string'})
        self.assertEqual(subagents.SPAWN_INPUT['properties']['plan_document']['type'], 'boolean')

    def test_wait_agent_gives_the_whole_plan_of_an_ending_with_steps_left_and_list_agents_the_count_alone(self):
        left = (('Look', 'completed'), ('Tell', 'pending'))
        self.child(given_task('Task A.', 'Look', 'Tell'), answering(piece(calls=[planning(*left)]), done()),
                   answering(piece('A looked.'), done()))
        self.child(given_task('Task B.', 'Look'), answering(piece(calls=[planning(('Look', 'completed'))]), done()),
                   answering(piece('B.'), done()))
        self.child('Task C.', answering(piece('C.'), done()))
        task = self.go([piece(calls=[spawn('Task A.', name='a', plan=['Look', 'Tell']),
                                     spawn('Task B.', name='b', plan=['Look']), spawn('Task C.', name='c')]), done()],
                       [piece(calls=[wait('a', seconds=30)]), done()], [piece(calls=[wait('b', seconds=30)]), done()],
                       [piece(calls=[wait('c', seconds=30)]), done()], [piece(calls=[listing()]), done()],
                       [piece('Done.'), done()], tools=ON_PLAN)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        a, b, c = (self.child_id(task['id'], name) for name in ('a', 'b', 'c'))
        given = {one['agent']: one for found in self.results_of(task['id'], subagents.WAIT) for one in found['agents']}
        self.assertEqual(given[a]['plan'], {'done': 1, 'steps': 2, 'list': [
            {'step': text, 'status': status} for text, status in left]})
        self.assertEqual(given[b]['plan'], {'done': 1, 'steps': 1})
        self.assertNotIn('plan', given[c])
        listed, = self.results_of(task['id'], subagents.LIST)
        self.assertEqual({one['agent']: one.get('plan') for one in listed['agents']},
                         {a: {'done': 1, 'steps': 2}, b: {'done': 1, 'steps': 1}, c: None})
        self.assertWellFormed(task['id'])

    def test_wait_agent_gives_the_whole_plan_of_a_failed_and_a_stopped_child_and_none_of_a_cleared_one(self):
        entered = threading.Event()
        self.child(given_task('Task B.', 'Look', 'Tell'), waiting(entered))
        self.child(given_task('Task C.', 'Look'), answering(piece(calls=[planning()]), done()),
                   answering(piece('C.'), done()))
        task = self.start([piece(calls=[spawn('Task A.', name='a', plan=['Look', 'Tell'],
                                              model={'host': 'a41d', 'name': 'gone'}),
                                        spawn('Task B.', name='b', plan=['Look', 'Tell']),
                                        spawn('Task C.', name='c', plan=['Look'])]), done()],
                          [piece(calls=[wait('a', seconds=30)]), done()], [piece(calls=[wait('c', seconds=30)]), done()],
                          [piece(calls=[wait('b', seconds=30)]), done()], [piece(calls=[listing()]), done()],
                          [piece('Done.'), done()], tools=ON_PLAN)
        self.assertTrue(entered.wait(WAIT))
        b = self.child_id(task['id'], 'b')
        test_engine.until(lambda: len(self.results_of(task['id'], subagents.WAIT)) >= 2)
        self.assertEqual(self.engine.stop_subagent({'taskId': task['id'], 'subagentRunId': b}), {})
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        a, c = self.child_id(task['id'], 'a'), self.child_id(task['id'], 'c')
        given = {one['agent']: one for found in self.results_of(task['id'], subagents.WAIT) for one in found['agents']}
        whole = {'done': 0, 'steps': 2, 'list': pending('Look', 'Tell')['plan']}
        self.assertEqual((given[a]['state'], given[a]['plan']), ('failed', whole))
        self.assertEqual((given[b]['state'], given[b]['plan']), ('stopped', whole))
        self.assertNotIn('plan', given[c])
        listed, = self.results_of(task['id'], subagents.LIST)
        self.assertEqual({one['agent']: one.get('plan') for one in listed['agents']},
                         {a: {'done': 0, 'steps': 2}, b: {'done': 0, 'steps': 2}, c: None})
        self.assertWellFormed(task['id'])

    def test_the_parent_s_words_name_plan_only_where_it_has_update_plan(self):
        before = ('Sub-agents: spawn_agent starts another agent on a task of its own and answers at once, and the '
                  'sub-agent works while you go on. wait_agent waits for one to end and gives you its answer. '
                  'send_input sends a sub-agent more to do, close_agent ends one, and list_agents lists them. You are '
                  'told when one ends, and the run does not end while one works. Delegate sparingly: start a sub-agent '
                  'only for a part of the work that stands by itself and that its task describes whole, since it sees '
                  'nothing of this conversation. Do the rest yourself. A sub-agent cannot start others.')
        self.assertEqual(subagents.PARENT, before)  # the words of before this package
        self.assertEqual(subagents.words(False, False), before)
        for tools, said in ((ON, before), (ON_PLAN, f'{before} {subagents.PARENT_PLAN}')):
            with self.subTest(plan=plans.NAME in tools):
                self.calls.clear()
                self.asked.clear()
                task_text = f'Task {len(tools)}.'
                self.child(task_text, answering(piece('Found.'), done()))
                task = self.go([piece(calls=[spawn(task_text)]), done()], [piece(calls=[wait(seconds=30)]), done()],
                               [piece('Done.'), done()], tools=tools)
                self.assertEqual(task['status']['state'], rec.COMPLETED)
                systems = {request['messages'][0]['content'] for request in self.calls}
                self.assertEqual(len(systems), 1)  # the same bytes in every request of the run
                system, = systems
                self.assertIn(said, system)
                if plans.NAME not in tools:
                    self.assertNotIn(subagents.PARENT_PLAN, system)
                    self.assertEqual(system.count(before), 1)
                request, = self.asked[task_text]
                self.assertNotIn(subagents.PARENT_PLAN, request['messages'][0]['content'])
                self.assertNotIn(before, request['messages'][0]['content'])


class ChildSummaryTests(SubagentCase):
    """A child started with a plan whose history is summarised (WP-284): the host refuses its request as too long.
    The summary's request and the child's are told apart by their words, not their task, which a summary takes in."""

    def setUp(self):
        self.child_due: list = []
        self.child_asked: list = []
        self.summary_due: list = []
        super().setUp()
        self.db.settings.set(MAX_OUTPUT, OUT)  # a summary's cap small enough for two readings to be worth it

    def answer(self, host=None, **kwargs):
        messages = kwargs.get('messages') or []
        system = str(messages[0].get('content')) if messages and messages[0].get('role') == 'system' else ''
        with self.lock:
            if (first_user(messages) or '').startswith(summaries.ASK):
                due = self.summary_due
            elif subagents.CHILD in system:
                due = self.child_due
                self.child_asked.append(json.loads(json.dumps(
                    {key: value for key, value in kwargs.items() if key != 'cancellable'})))
            else:
                due = None
            reply = (due.pop(0) if due else answering(piece('Nothing more.'), done())) if due is not None else None
        if reply is not None:
            return reply(kwargs)
        return super(SubagentCase, self).answer(host, **kwargs)

    def summarised(self, *first):
        """A child started with the plan Look, Tell, which gives `first` and two reading turns, is refused as too long,
        is summarised and goes on: (the run, the child's id, the child's requests, the summary's value)."""
        self.child_due += [*first, answering(piece('Reading 1. ' + 'lorem ' * 300, calls=[call('kit_read', key='k1')]),
                                             done()),
                           answering(piece('Reading 2. ' + 'lorem ' * 300, calls=[call('kit_read', key='k2')]),
                                     done()),
                           broken(message=TOO_LONG),
                           answering(piece('Next.', calls=[call('kit_read', key='k3')]), done()),
                           answering(piece('A done.'), done())]
        self.summary_due.append(answering(piece('Goal: read keys.'), done()))
        task = self.go([piece(calls=[spawn('Task A.', name='a', plan=['Look', 'Tell'])]), done()],
                       [piece(calls=[wait('a', seconds=60)]), done()], [piece('Done.'), done()], tools=ON_PLAN)
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.closing(task['id']))
        a = self.child_id(task['id'], 'a')
        made = [event['value'] for _s, event in self.stored(task['id'])
                if event['type'] == ev.CUSTOM and event['name'] == ev.SUMMARY and event.get('subagentRunId') == a]
        self.assertEqual(len(made), 1)
        return task, a, self.child_asked, made[0]

    def assert_after(self, requests, plan):
        """From the summary on: its note keeps `plan`, the plan-given words are not sent again, and each request
        begins with the one before it."""
        given = json.dumps(plans.STARTED)[1:-1]
        self.assertIn(given, json.dumps(requests[0]['messages']))
        after = [request for request in requests if summaries.PLAN in json.dumps(request['messages'])]
        self.assertEqual(len(after), 2)  # the refused turn tried again, then the last
        note = summaries.note('Goal: read keys.', plan=plan)
        for request in after:
            self.assertNotIn(given, json.dumps(request['messages']))
            self.assertEqual(request['messages'][1]['content'][:len(note['content'])], note['content'])
        self.assertEqual(after[1]['messages'][:len(after[0]['messages'])], after[0]['messages'])

    def test_a_summary_keeps_the_given_plan_where_the_child_wrote_none(self):
        task, _a, requests, value = self.summarised()
        self.assertEqual(value['plan'], pending('Look', 'Tell'))
        self.assert_after(requests, pending('Look', 'Tell'))
        self.assertWellFormed(task['id'])

    def test_a_summary_keeps_the_child_s_own_newest_plan(self):
        own = (('Look', 'completed'), ('Tell', 'in_progress'))
        task, _a, requests, value = self.summarised(answering(piece(calls=[planning(*own)]), done()))
        kept = {'plan': [{'step': text, 'status': status} for text, status in own]}
        self.assertEqual(value['plan'], kept)
        self.assert_after(requests, kept)
        self.assertWellFormed(task['id'])


EXCLUDED: dict = {}
engine_modes.over_socket(globals(), test_engine.EngineCase, EXCLUDED)


if __name__ == '__main__':
    unittest.main()
