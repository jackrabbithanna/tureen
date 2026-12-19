"""Whose a run's events are (WP-256), without widgets and with no model: a log written by hand through the engine,
on a temporary store, that holds the run's own agent's events and two sub-agents' in turn. Every reader the loop asks
gives each agent its own and the run's first agent what it read before; the executor counts over all three, keeps each
call's owner and takes up one agent's calls alone; and the writer marks what an agent writes, and with no owner
writes what the run's context writes."""
import json
import unittest
import uuid

import test_engine
from src.agent import blocks
from src.agent import context as contexts
from src.agent import loop
from src.agent import owner as owners
from src.agent import stuck
from src.agent import summary as summaries
from src.chat_run import context_of, message_order
from src.engine import events as ev
from src.engine import records as rec
from src.tools.executor import ASKER, LIMIT_RAISE, Executor
from src.tools.policy import EDIT_NO_MATCH, EDIT_TOOL

PARENT, FIRST, SECOND = None, 'agent-a', 'agent-b'
OWNERS = (PARENT, FIRST, SECOND)
NAMES = {PARENT: 'P', FIRST: 'A', SECOND: 'B'}


def finishing(context):
    return context.finish()


class Hand:
    """Writes one agent's part of the log through its writer, its ids made from the session's `prefix` and the
    agent's letter, so that the same part written in another session reads the same once the prefix is set aside."""

    def __init__(self, context, owner, prefix):
        self.writer = owners.Owned(context, owner)
        self.owner, self.letter, self.prefix = owner, NAMES[owner], prefix
        self.calls: list = []
        self.replies: list = []

    def id(self, what):
        return f'{self.prefix}-{self.letter}-{what}'

    def task(self, text):
        message = self.writer.text('user', message_id=self.id('task'))
        message.write(text)
        message.end()

    def turn(self, number, text, calls=(), **ours):
        """A turn's step: a reply of `text` whose end carries `ours`, and its `calls`, each (name, arguments,
        result, ending, Tureen's metadata on its start and its result)."""
        key = self.id(f'reply{number}')
        self.replies.append(key)
        with self.writer.step(f'{loop.TURN} {number}'):
            message = self.writer.text(message_id=key)
            if text:
                message.write(text)
            message.end(metadata=ev.tureen_metadata(**ours))
            for index, (name, arguments, result, ending, started, ended) in enumerate(calls):
                call_id = self.id(f'call{number}.{index}')
                self.writer.tool_call(name, arguments, parent=key, call_id=call_id, metadata=ev.tureen_metadata(
                    call={'id': f'model-{call_id}', 'type': 'function',
                          'function': {'name': name, 'arguments': arguments}}, round=self.id(f'round{number}'),
                    **started))
                self.writer.tool_result(call_id, result, message_id=self.id(f'result{number}.{index}'),
                                        metadata=ev.tureen_metadata(ending=ending, **ended))
                self.calls.append(call_id)
        return key


def read(name, path='same'):
    return (name, {'path': path}, f'{name} of {path}', ev.ENDED_OK, {}, {'allowedBy': 'rule', 'cost': ev.cost(0.01)})


def counted(estimate, count, tokens=None, limit=None):
    figures = {'estimate': estimate, 'tokens': tokens or estimate, 'output': 0}
    if limit is not None:
        figures['limit'] = limit
    return {loop.CONTEXT: figures, 'metrics': {'prompt_eval_count': count}}


def write_log(context, prefix, which=OWNERS):
    """The run's log by hand: each agent of `which` in turn, a turn at a time (see `HandTests`); the hands, by owner."""
    hands = {owner: Hand(context, owner, prefix) for owner in which}
    for owner in which:
        if owner is not None:
            context.subagent(NAMES[owner], subagent_run_id=owner)
            hands[owner].task(f'{NAMES[owner]} task')
    edit = (EDIT_TOOL, {'path': '/p', 'old_text': 'x', 'new_text': 'y'}, 'No match', ev.ENDED_ERROR, {},
            {'code': EDIT_NO_MATCH, 'allowedBy': 'rule'})
    bad = ('kit_read', {'path': 'bad'}, 'Not found', ev.ENDED_ERROR, {}, {'code': 'missing', 'allowedBy': 'rule'})
    script = {
        PARENT: [lambda hand: hand.turn(1, 'P one', [read('kit_read', 'p1')], status='complete', **counted(100, 120)),
                 lambda hand: hand.turn(2, 'P two', [edit], status='complete', cost=ev.cost(0.5),
                                        **counted(200, 260)),
                 lambda hand: hand.turn(3, '', status='complete', again=loop.EMPTY)],
        FIRST: [*(lambda hand, number=number: hand.turn(number, f'A {number}', [read('kit_read')], status='complete',
                                                         **counted(50 * number, 60 * number)) for number in (1, 2, 3, 4)),
                lambda hand: hand.turn(5, 'A five', status='failed', error='Broken')],
        SECOND: [*(lambda hand, number=number: hand.turn(number, f'B {number}', [
                    (EDIT_TOOL, {'path': '/b', 'old_text': 'x', 'new_text': 'y'}, 'No match', ev.ENDED_ERROR,
                     {'block': number}, {'code': EDIT_NO_MATCH, 'allowedBy': 'rule'})], status='complete')
                   for number in (1, 2)),
                 *(lambda hand, number=number: hand.turn(number, f'B {number}', [bad], status='complete',
                                                          **counted(300, 330, 950 if number == 5 else 300, 1000))
                   for number in (3, 4, 5))]}
    for index in range(max(len(script[owner]) for owner in which)):
        for owner in which:
            if index < len(script[owner]):
                script[owner][index](hands[owner])
    if FIRST in which:
        # The first sub-agent's summary of its first two turns, after its last turn began; and its suggestion.
        hand = hands[FIRST]
        sequences = {event['messageId']: sequence for sequence, event in context.history()
                     if event['type'] == ev.TEXT_MESSAGE_START and event.get('subagentRunId') == FIRST}
        with hand.writer.step(summaries.STEP):
            hand.writer.emit(ev.custom(ev.SUMMARY, {
                'text': 'A summary', 'truncated': False, 'reason': summaries.FULL, 'runs': [],
                'taskId': context.task_id, 'from': sequences[hand.id('task')] + 1,
                'through': sequences[hand.id('reply3')] - 1, 'cost': ev.cost(0.25)}))
        hand.writer.emit(ev.custom(ev.EDIT_FORMAT, {'text': 'Try blocks.'}))
    return hands


class OwnerCase(test_engine.EngineCase):
    def written(self, which=OWNERS, read=None):
        """A run whose one stretch writes the log (`write_log`) and then calls `read(context, hands)`; the task."""
        prefix = uuid.uuid4().hex[:8]
        found: dict = {}

        def write(context):
            found['hands'] = write_log(context, prefix, which)
            found['prefix'] = prefix
            if read is not None:
                found['read'] = read(context, found['hands'])
            # The sub-agents are left open: the stretch's close suspends them.
        task = self.start([[write, finishing]])
        self.reach(task['id'], rec.COMPLETED)
        self.assertWellFormed(task['id'])
        return task, found


class HandTests(OwnerCase):
    """The readers of the loop, each asked for every agent of the run."""

    def test_each_reader_gives_each_agent_its_own(self):
        def read(context, hands):
            history = context.history()
            return {owner: dict(
                turns=loop.turns(context, owner=owner),
                replies=[key for key, _ours in loop.replies(context, owner=owner)],
                state=loop.state(context, owner=owner),
                said=loop._said_last(context, owner=owner),
                counted=loop._counted(context, owner=owner),
                near=loop._near_before(context, owner=owner),
                summarised=loop.summarised(context, owner=owner),
                again=loop._summarised_in(context, 5, owner=owner),
                stuck=stuck.stuck(history, owner=owner),
                warning=stuck.warning_due(history, owner=owner),
                tool=blocks.failures(history, blocks.TOOL, owner=owner),
                block=blocks.failures(history, blocks.BLOCK, owner=owner),
                suggested=blocks.suggested(history, owner=owner),
                fullness=loop.fullness(context, [{'role': 'user', 'content': 'x' * 400}], None, 100000,
                                       owner=owner).used) for owner in OWNERS}
        _task, found = self.written(read=read)
        got, hands = found['read'], found['hands']
        parent, first, second = (got[owner] for owner in OWNERS)
        self.assertEqual([got[owner]['turns'] for owner in OWNERS], [3, 5, 5])
        for owner in OWNERS:
            self.assertEqual(got[owner]['replies'], hands[owner].replies)
        self.assertEqual(parent['state'], (0, loop.EMPTY, set()))
        self.assertEqual(first['state'], (1, None, {hands[FIRST].replies[-1]}))
        self.assertEqual(second['state'], (0, None, set()))
        self.assertEqual([got[owner]['said'] for owner in OWNERS], ['P two', 'A 4', 'B 5'])
        # What the host counted: the parent's latest; none since the first sub-agent's summary, which then scales
        # by its latest before; the second's latest.
        self.assertEqual(parent['counted'], ((200, 260), 1.0))
        self.assertEqual(first['counted'], (None, 240 / 200))
        self.assertEqual(second['counted'], ((300, 330), 1.0))
        message = [{'role': 'user', 'content': 'x' * 400}]
        self.assertEqual(parent['fullness'], contexts.measure(message, None, 100000, 0, (200, 260)).used)
        self.assertEqual(first['fullness'], contexts.measure(message, None, 100000, 0, None, None, 240 / 200).used)
        self.assertEqual([got[owner]['near'] for owner in OWNERS], [False, False, True])
        self.assertEqual([got[owner]['summarised'] for owner in OWNERS], [None, summaries.FULL, None])
        self.assertEqual([got[owner]['again'] for owner in OWNERS], [False, True, False])
        self.assertEqual([got[owner]['stuck'] for owner in OWNERS], [None, stuck.REPEATED_CALL, None])
        self.assertEqual([got[owner]['warning'] for owner in OWNERS], [None, None, hands[SECOND].calls[-1]])
        self.assertEqual([(got[owner]['tool'], got[owner]['block']) for owner in OWNERS], [(1, 0), (0, 0), (0, 2)])
        self.assertEqual([got[owner]['suggested'] for owner in OWNERS], [False, True, False])

    def test_the_run_s_own_agent_reads_what_it_read_with_no_other_agent_in_the_log(self):
        """The readers of the run's own agent (owner None, as before) over the log with the sub-agents and over the
        same log without them give the same."""
        def read(context, hands):
            history = context.history()
            return dict(turns=loop.turns(context), replies=loop.replies(context), state=loop.state(context),
                        said=loop._said_last(context), counted=loop._counted(context),
                        near=loop._near_before(context), summarised=loop.summarised(context),
                        stuck=stuck.stuck(history), warning=stuck.warning_due(history),
                        failures=blocks.failures(history, blocks.TOOL), suggested=blocks.suggested(history))
        _task, shared = self.written(read=read)
        _task, alone = self.written((PARENT,), read=read)

        def plain(found):
            return json.loads(json.dumps(found['read'], default=sorted).replace(found['prefix'], 'X'))
        self.assertEqual(plain(shared), plain(alone))


class ContextTests(OwnerCase):
    """`context_of`, the summary's readers and the messages a request sends, by owner."""

    def details(self, which=OWNERS):
        task, found = self.written(which, read=lambda context, hands: context.context_details())
        return task, found

    @staticmethod
    def said(messages):
        return [message.get('content') for message in messages]

    def test_each_agent_s_context_holds_its_own_messages_calls_and_results(self):
        _task, found = self.details()
        details, hands = found['read'], found['hands']
        for owner in OWNERS:
            with self.subTest(owner=owner):
                messages = context_of(details, owner=owner)[0]
                letter = NAMES[owner]
                others = [NAMES[other] for other in OWNERS if other != owner]
                text = json.dumps(messages)
                for other in others:
                    self.assertNotIn(f'-{other}-', text)
                    self.assertNotIn(f'"{other} ', text)
                calls = [call['id'] for message in messages for call in message.get('tool_calls') or ()]
                # A block's call is not sent as a call: its result is the user's words.
                sent = [call_id for call_id in hands[owner].calls
                        if not (owner == SECOND and call_id.endswith(('call1.0', 'call2.0')))]
                self.assertEqual(calls, [f'model-{call_id}' for call_id in sent])
                results = [message for message in messages if message['role'] == 'tool']
                self.assertEqual(len(results), len(sent))
                replies = [message['content'] for message in messages if message['role'] == 'assistant']
                self.assertTrue(replies and all(content.startswith(letter) for content in replies), replies)
        # A sub-agent begins with its task alone.
        self.assertEqual(context_of(details, owner=FIRST)[0][0], {'role': 'user', 'content': 'A task'})
        self.assertEqual(context_of(details, owner=PARENT)[0][0], {'role': 'user', 'content': 'Go'})

    def test_the_run_s_own_context_is_what_it_is_with_no_other_agent_in_the_log(self):
        _task, shared = self.details()
        _task, alone = self.details((PARENT,))

        def plain(found, notes=None):
            messages = context_of(found['read'], notes=notes)[0]
            return json.loads(json.dumps(messages).replace(found['prefix'], 'X'))
        self.assertEqual(plain(shared), plain(alone))
        self.assertEqual(plain(shared, loop.told()), plain(alone, loop.told()))
        self.assertIn(loop.NUDGE, json.dumps(plain(shared, loop.told())))
        # The sub-agents' rows are in the details all the same: they are left out of the parent's context.
        self.assertGreater(len(message_order(shared['read'])), len(message_order(alone['read'])))

    def test_a_summary_and_its_cut_are_one_agent_s(self):
        task, found = self.details()
        details = found['read']
        self.assertIsNone(summaries.latest(details))
        self.assertIsNone(summaries.latest(details, owner=SECOND))
        latest = summaries.latest(details, owner=FIRST)
        self.assertEqual((latest.task_id, latest.text), (task['id'], 'A summary'))
        after = context_of(summaries.without(details, latest, owner=FIRST), task['id'], owner=FIRST)[0]
        said = self.said(after)
        self.assertNotIn('A 1', said)
        self.assertNotIn('A 2', said)
        self.assertIn('A 3', said)
        self.assertEqual(said[0], 'A task')
        # The parent's is untouched by another agent's summary.
        self.assertEqual(context_of(summaries.without(details, summaries.latest(details)), task['id'])[0],
                         context_of(details, task['id'])[0])
        for owner in OWNERS:
            with self.subTest(owner=owner):
                sent = [item.message for item in summaries.sent(details, task['id'], owner=owner)]
                self.assertEqual(sent, context_of(details, task['id'], owner=owner)[0])
                # Room for the agent's task alone: all else of its own is older, but its last reply and after.
                made = summaries.cut(details, None, task['id'], summaries._size(sent[0], 1.0) + 1, owner=owner)
                self.assertEqual(made.kept[0].message, sent[0])
                self.assertEqual([item.message for item in [made.kept[0], *made.older, *made.kept[1:]]], sent)
                self.assertTrue(made.older)


class ExecutorTests(OwnerCase):
    """The executor's reading: the run's counts over every agent, each call's owner, and one agent's calls taken up."""

    def test_the_fold_counts_the_run_and_keeps_each_call_s_owner(self):
        task, found = self.written()
        hands = found['hands']
        folded = Executor._fold(self.db.runs.read_events(task['id']))
        calls = {call_id: owner for owner in OWNERS for call_id in hands[owner].calls}
        self.assertEqual({call_id: written.owner for call_id, written in folded.starts.items()}, calls)
        self.assertEqual(folded.made, len(calls))
        # The parent's read and reply, the first sub-agent's four reads and its summary.
        self.assertAlmostEqual(folded.spent, 0.01 + 0.5 + 4 * 0.01 + 0.25)

    def test_resume_takes_up_one_agent_s_calls_alone(self):
        option = ev.permission_option(ev.REJECT_ONCE, 'No', ev.REJECT_ONCE)
        raising = ev.permission_option(LIMIT_RAISE, 'Raise', ev.ALLOW_ONCE)
        waiting: dict = {}
        rounds: dict = {}

        def ask_round(context):
            # Each agent's reply makes two calls: the first has its result, the second waits on an approval.
            prefix = uuid.uuid4().hex[:8]
            items = []
            for owner in OWNERS:
                if owner is not None:
                    context.subagent(NAMES[owner], subagent_run_id=owner)
                hand = Hand(context, owner, prefix)
                key = hand.turn(1, f'{NAMES[owner]} one', [read('kit_read')], status='complete')
                late = hand.id('late')
                hand.writer.tool_call('kit_read', {'path': 'later'}, parent=key, call_id=late,
                                      metadata=ev.tureen_metadata(round=hand.id('round1')))
                waiting[owner] = (hand.calls[0], late)
                items.append(hand.writer.interrupt(
                    ev.APPROVAL, 'May it?', late, ev.approval_schema([option]), [option],
                    metadata={'asker': ASKER, 'tool': 'kit_read'}))
            items.append(context.interrupt(ev.LIMIT, 'More?', None, ev.approval_schema([raising]), [raising],
                                           metadata={'asker': ASKER, 'calls': [], 'limit': {
                                               'key': 'limits.max_tool_calls', 'value': 3, 'raise': 3}}))
            return context.ask(items)

        def take_up(context):
            executor = self.runtime.context.executor
            tools = self.runtime.context.tools.tool_set([])
            for owner in (FIRST, PARENT, SECOND):
                made = executor.resume(owners.Owned(context, owner), tools, owner=owner)
                rounds[owner] = [settled.call_id for settled in made.settled]
            return None
        task = self.start([[ask_round], [take_up, finishing]])
        asked = self.reach(task['id'], *rec.WAITING)
        items = self.stored(task['id'])[-1][1]['outcome']['interrupts']
        self.assertEqual([item.get('subagentRunId') for item in items], [None, FIRST, SECOND, None])
        entries = [ev.resume_entry(item['id'], payload={'optionId': LIMIT_RAISE if item['reason'] == ev.LIMIT
                                                         else ev.REJECT_ONCE}) for item in items]
        self.engine.send(test_engine.answer(task['id'], entries, int(asked['generation'])))
        self.reach(task['id'], rec.COMPLETED)
        self.assertWellFormed(task['id'])
        for owner in OWNERS:
            self.assertEqual(rounds[owner], list(waiting[owner]))
        results = {event['toolCallId']: event.get('subagentRunId') for _s, event in self.stored(task['id'])
                   if event['type'] == ev.TOOL_CALL_RESULT}
        self.assertEqual({call_id: results[call_id] for owner in OWNERS for call_id in waiting[owner]},
                         {call_id: owner for owner in OWNERS for call_id in waiting[owner]})
        folded = Executor._fold(self.db.runs.read_events(task['id']))
        # The answers given and the limit raised are the run's: one answer for each agent's call, and the raise.
        self.assertEqual(len(folded.answers), 3)
        self.assertEqual(folded.raised_calls, 3)


class WriterTests(OwnerCase):
    """What an agent writes through `owner.Owned`."""

    @staticmethod
    def write(target, context, prefix):
        """Every kind of thing a kind writes, through `target`; the interrupt it would ask with."""
        with target.step('turn 1'):
            message = target.text('user', message_id=f'{prefix}-user')
            message.write('Hello')
            message.end()
            thought = target.reasoning(message_id=f'{prefix}-thought')
            thought.write('Hmm.')
            thought.end()
            reply = target.text(message_id=f'{prefix}-reply', metadata=ev.tureen_metadata(turn=1))
            reply.write('Hi')
            reply.end(metadata=ev.tureen_metadata(status='complete'))
            target.emit(ev.reasoning_encrypted_value('message', f'{prefix}-reply', 'sealed'))
            call_id = target.tool_call('kit_read', {'path': 'a'}, parent=f'{prefix}-reply', call_id=f'{prefix}-call',
                                       metadata=ev.tureen_metadata(round='r'))
            target.emit(ev.activity_snapshot(f'{prefix}-call-progress', 'progress', {'done': 1}))
            target.tool_result(call_id, 'read', message_id=f'{prefix}-result',
                               metadata=ev.tureen_metadata(ending=ev.ENDED_OK))
            target.emit(ev.custom(ev.SUMMARY, {'text': 'S'}))
        made = target.interrupt(ev.APPROVAL, 'May it?', None, interrupt_id=f'{prefix}-asked')
        made.pop('expiresAt', None)
        return made

    def logged(self, make):
        prefix = uuid.uuid4().hex[:8]
        found: dict = {}

        def write(context):
            target, owner = make(context)
            if owner is not None:
                context.subagent('A', subagent_run_id=owner)
            found['interrupt'] = self.write(target, context, prefix)
            return context.finish()
        task = self.start([[write]])
        self.reach(task['id'], rec.COMPLETED)
        self.assertWellFormed(task['id'])
        rows = [(row['type'], row['event'], row['content']) for row in self.db.runs.read_events(task['id'])
                if row['type'] not in (ev.RUN_STARTED, ev.RUN_FINISHED)]
        return json.loads(json.dumps((rows, found['interrupt'])).replace(prefix, 'X'))

    def test_with_no_owner_it_writes_what_the_run_s_context_writes(self):
        self.assertEqual(self.logged(lambda context: (owners.Owned(context), None)),
                         self.logged(lambda context: (context, None)))

    def test_with_an_owner_everything_it_writes_carries_it(self):
        rows, interrupt = self.logged(lambda context: (owners.Owned(context, FIRST), FIRST))
        plain, _interrupt = self.logged(lambda context: (context, None))
        written = [(kind, event, content) for kind, event, content in rows if kind not in ev.SUBAGENT_EVENTS]
        self.assertEqual(len(written), len(plain))
        for (kind, event, content), (_kind, before, before_content) in zip(written, plain):
            with self.subTest(kind=kind):
                self.assertEqual(event.get('subagentRunId'), FIRST)
                self.assertEqual({key: value for key, value in event.items() if key != 'subagentRunId'}, before)
                self.assertEqual(content, before_content)
        self.assertEqual(interrupt['subagentRunId'], FIRST)
        self.assertEqual(owners.of(owners.Owned(None, FIRST)), FIRST)
        self.assertIsNone(owners.of(object()))

    def test_one_test_of_whose_an_event_is(self):
        self.assertTrue(owners.mine({'type': ev.CUSTOM}))
        self.assertTrue(owners.mine({'subagentRunId': FIRST}, FIRST))
        self.assertFalse(owners.mine({'subagentRunId': FIRST}))
        self.assertTrue(owners.mine({'owner': None}))
        self.assertTrue(owners.mine({'owner': SECOND}, SECOND))
        self.assertFalse(owners.mine({'owner': SECOND}, FIRST))


if __name__ == '__main__':
    unittest.main()
