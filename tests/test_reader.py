"""The reader: a run's events as the items a view draws, the same whether read live, joined late, dropped and
rejoined, or replayed from the store. Walks, scripted runs through a real engine, the reader's rules, the
changes it reports, the follower, AG-UI's conformance streams when a checkout is there, and a measurement."""
import copy
import json
import logging
import os
import sys
import threading
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from gi.repository import GLib

import engine_kind as kit
import engine_modes
import walkthroughs as walks
from engine_kind import WAIT, Gate, Reader, safe_point, until
from src.artifact_ids import artifact_url
from src.engine import events as ev
from src.engine import records as rec
from src.engine import reader as reader_module
from src.engine import schema
from src.engine.errors import InvalidParamsError
from src.engine.feed import ENDS, PIECES, Feed, key_of, replay_after
from src.engine.reader import Changed, Follower, RunReader, SessionReader, apply_changes
from src.engine import engine as engine_module
from test_engine import EngineCase, Hold, answer, engine_threads, finishing, play
from test_engine import noting as note

CONFORMANCE = Path.home() / 'repos/ag-ui/spec/1.0/conformance/streams'
PNG = b'\x89PNG\r\n\x1a\n' + b'a lighthouse'
# AG-UI's streams this reader does not give the verdict of, and why. Each is reported, not bent to.
DISAGREES = {name: 'A _CHUNK event, which Tureen never emits, is dropped with a warning as the reader rule '
                   'says; the stream is then well formed, where AG-UI expects its chunk checks to refuse it'
             for name in ('chunk-conflicting-role-fatal', 'chunk-conflicting-tool-name-fatal',
                          'custom-closes-chunk-stream-fatal', 'first-chunk-missing-id-fatal',
                          'first-tool-chunk-missing-name-fatal')}


def quiet():
    """The reader's warnings are expected in these tests; keep them out of the output."""
    return patch.object(reader_module.log, 'warning', lambda *args, **kwargs: None)


# A run as a store would hold it at a point of its live stream.

def snapshot(events, upto):
    """The stored rows and the live text of what is open, after the first `upto` items of a live stream.

    A row's `content` is the text of its start; the store keeps that of an open one only now and then, so here
    it holds half of it, and `open_text` (the engine's feed) the whole."""
    rows, current = [], {}
    for sequence, event in events[:upto]:
        kind = event['type']
        if sequence is None:
            current[(PIECES[kind], key_of(event))]['content'] += event['delta']
            continue
        row = {'sequence': sequence, 'type': kind, 'event': event, 'content': None}
        rows.append(row)
        if kind in ev.CONTENT:
            row['content'] = ''
            current[(kind, key_of(event))] = row
        elif kind in ENDS:
            current.pop((ENDS[kind], key_of(event)), None)
        elif kind == ev.RUN_ERROR:
            current.clear()
    open_text = {row['sequence']: row['content'] for row in current.values()}
    for row in current.values():
        row['content'] = row['content'][:len(row['content']) // 2]
    for row in rows:
        row['content'] = row['content'] or None
    return rows, open_text


def fed(reader, pairs):
    changes = []
    for sequence, event in pairs:
        changes += reader.feed(sequence, event)
    return changes


def boundaries(events):
    """The points of a stream worth joining or dropping at: its first and last, after each start and end of
    something written in pieces (and each stretch's start and end), and after each piece, inside a message."""
    marks = (*ev.CONTENT, *ENDS, ev.RUN_STARTED, ev.RUN_FINISHED, ev.RUN_ERROR)
    return sorted({0, len(events)} | {i for i in range(1, len(events) + 1)
                                       if events[i - 1][0] is None or events[i - 1][1]['type'] in marks})


def every_way(scope, events, points=None):
    """Each way a reader may come to a run: (how, reader, the changes it reported, from its first).

    It joins late and is dropped at each of `points`, every point of the stream when None."""
    points = range(len(events) + 1) if points is None else points
    reader = RunReader(scope)
    yield 'live', reader, reader.take() + fed(reader, events)
    rows, _open = snapshot(events, len(events))
    reader = RunReader(scope)
    yield 'stored', reader, reader.take() + reader.feed_rows(rows)
    for joined in points:
        rows, open_text = snapshot(events, joined)
        reader = RunReader(scope)
        changes = reader.take() + fed(reader, replay_after(rows, 0, open_text)) + fed(reader, events[joined:])
        yield f'joined at {joined}', reader, changes
    for dropped in points:
        for back in (point for point in points if point >= dropped):
            reader = RunReader(scope)
            changes = reader.take() + fed(reader, events[:dropped])
            after = reader.rejoin()
            rows, open_text = snapshot(events, back)
            changes += reader.take() + fed(reader, replay_after(rows, after, open_text)) + fed(reader, events[back:])
            yield f'dropped at {dropped}, back at {back}', reader, changes


def remembered():
    """The schema's check, remembering each verdict: the readers of one run check the same events many times
    over, and the schema gives one event one verdict. Every event is still checked, the first time for real."""
    verdicts: dict = {}
    validate = schema.validate

    def check(value, definition, *args, **kwargs):
        key = (definition, json.dumps(value, sort_keys=True))
        if key not in verdicts:
            try:
                validate(value, definition, *args, **kwargs)
                verdicts[key] = None
            except schema.SchemaViolation as fault:
                verdicts[key] = fault
        if verdicts[key] is not None:
            raise verdicts[key]
        return value
    return patch.object(reader_module.schema, 'validate', check)


class Checks:
    def assertSameEveryWay(self, scope, events, name='', points=None):
        """Every reader of the run has one tree, and its changes applied to nothing give that tree."""
        with remembered():
            return self._same_every_way(scope, events, name, points)

    def _same_every_way(self, scope, events, name, points):
        expected = None
        ways = 0
        for how, reader, changes in every_way(scope, events, points):
            ways += 1
            tree = reader.tree()
            self.assertIsNone(reader.fault, f'{name}, {how}')
            if expected is None:
                expected = tree
            self.assertEqual(tree, expected, f'{name}, {how}')
            self.assertEqual(apply_changes([], changes), [tree], f'{name}, {how}: the changes')
        self.assertGreater(ways, len(events) if points is None else len(points))
        return expected


def items_of(tree, kind=None):
    found = [] if kind is not None and tree['kind'] != kind else [tree]
    for child in tree['children']:
        found += items_of(child, kind)
    return found


def text_of(tree, kind=reader_module.MESSAGE):
    return [item['fields']['text'] for item in items_of(tree, kind)]


class WalkTests(Checks, unittest.TestCase):
    """The nine walk-throughs, fed as written: live, stored, joined at every point, dropped at every point."""

    def test_every_walk_reads_the_same_every_way(self):
        for walk in walks.all_walks(artifact_url):
            with self.subTest(walk=walk.name):
                tree = self.assertSameEveryWay(walk.task_id, walk.events, walk.name)
                self.assertEqual(tree['fields']['state'], reader_module.WORKING if walk.name.startswith('8.') else
                                 reader_module.FAILED if 'every model fails' in walk.name else
                                 reader_module.FINISHED_STATE)

    def test_what_each_walk_shows(self):
        chat = RunReader(walks.TASK)
        fed(chat, walks.chat_turn().events)
        tree = chat.tree()
        stretch = tree['children'][0]
        self.assertEqual([child['kind'] for child in stretch['children']],
                         [reader_module.MESSAGE, reader_module.REASONING, reader_module.MESSAGE])
        user, thinking, reply = stretch['children']
        self.assertEqual((user['fields']['role'], user['fields']['text']), ('user', 'Why is the sky blue?'))
        self.assertEqual(thinking['fields']['text'], 'The user asks why the sky is blue.')
        self.assertEqual(reply['fields']['text'], 'Sunlight is scattered by the air.')
        self.assertEqual(reply['id'], f"{walks.TASK}/message:{walks.ident('m1')}")
        self.assertEqual(stretch['fields']['request'], walks.chat_turn().request)
        self.assertEqual(tree['fields']['usage'][0]['inputTokens'], 412)
        self.assertEqual(tree['fields']['figures'], {'firstTokenSeconds': 0.41, 'elapsedSeconds': 3.2, 'doneReason': 'stop'})
        # 2: the call left to the user is pending, then answered in the next stretch, against the same call.
        tools = RunReader(walks.TASK)
        events = walks.answered_tool_call().events
        cut = next(i for i, (_s, e) in enumerate(events) if e['type'] == ev.RUN_STARTED and i > 0)
        fed(tools, events[:cut])
        call = tools.item(f'{walks.TASK}/tool_call:c1')
        self.assertEqual((call.fields['state'], tools.root.fields['state']), ('pending', reader_module.PENDING))
        fed(tools, events[cut:])
        self.assertEqual((call.fields['state'], call.fields['result']), ('answered', '14°C, rain'))
        self.assertEqual(call.fields['arguments'], '{"city": "Leeds"}')
        # 4: the image is an artifact the result names.
        image = RunReader(walks.TASK)
        fed(image, walks.image_generation(artifact_url).events)
        self.assertEqual(image.root.fields['artifacts'], [walks.IMAGE_ARTIFACT])
        image_call = image.item(f'{walks.TASK}/tool_call:{walks.ident("c1")}')
        self.assertEqual(image_call.fields['artifacts'], [walks.IMAGE_ARTIFACT])
        self.assertEqual(image.root.fields['figures'], {'cost': {'amount': 0.04, 'currency': 'USD'}})
        # The result's metadata is the call's: what the host answered beside the image.
        self.assertEqual(image_call.fields['metadata'],
                         ev.tureen_metadata(extra={'usage': {'cost': 0.04}}))
        # 7: the approval is asked, then answered by the next stretch's resume entry.
        approval = RunReader(walks.TASK)
        events = walks.approval().events
        cut = next(i for i, (_s, e) in enumerate(events) if e['type'] == ev.RUN_STARTED and i > 0)
        fed(approval, events[:cut])
        asked = approval.item(f"{walks.TASK}/interrupt:{walks.ident('S1')}:i1")
        self.assertEqual((asked.fields['reason'], asked.fields['state'], asked.fields['risk']),
                         (ev.APPROVAL, 'open', 'network'))
        self.assertEqual([option['optionId'] for option in asked.fields['options']],
                         ['allow_once', 'allow_run', 'allow_prefix', 'reject_once'])
        self.assertEqual(approval.item(f'{walks.TASK}/tool_call:c4').fields['state'], 'approval')
        self.assertEqual(approval.root.fields['state'], reader_module.WAITING)
        fed(approval, events[cut:])
        self.assertEqual((asked.fields['state'], asked.fields['payload'], asked.fields['answeredIn']),
                         (ev.RESOLVED, {'optionId': 'allow_once'}, walks.ident('S2')))
        self.assertEqual(approval.item(f'{walks.TASK}/tool_call:c4').fields['state'], 'answered')
        activity = approval.item(f"{walks.TASK}/activity:{walks.ident('plan')}")
        self.assertEqual(activity.fields['content'], {'steps': ['Check the branch', 'Push it']})
        # 6: each turn is a step holding its message; the pause is an interrupt the next stretch resolves.
        talk = RunReader(walks.TASK)
        fed(talk, walks.conversation().events)
        first = talk.tree()['children'][0]
        steps = items_of(first, reader_module.STEP)
        self.assertEqual([(step['fields']['name'], step['fields']['open']) for step in steps],
                         [('turn-1', False), ('turn-2', False)])
        self.assertEqual([child['fields']['name'] for step in steps for child in step['children']], ['A', 'B'])
        self.assertEqual(items_of(first, reader_module.INTERRUPT)[0]['fields']['state'], ev.RESOLVED)


class SubagentTests(unittest.TestCase):
    def test_subagent_events_nest_under_their_subagent_and_ids_come_from_the_events(self):
        for walk in (walks.comparison(), walks.comparison(every_model_fails=True)):
            with self.subTest(walk=walk.name):
                live, stored = RunReader(walk.task_id), RunReader(walk.task_id)
                fed(live, walk.events)
                stored.feed_rows(snapshot(walk.events, len(walk.events))[0])
                self.assertEqual(live.tree(), stored.tree())
                stretch = live.tree()['children'][0]
                subagents = stretch['children'][1:]
                self.assertEqual([item['kind'] for item in subagents], [reader_module.SUBAGENT] * 2)
                self.assertEqual([item['id'] for item in subagents],
                                 [f"{walk.task_id}/subagent:{walks.ident('S1')}:{walks.ident(name)}" for name in 'ab'])
                a, b = subagents
                self.assertEqual([child['id'] for child in a['children']], [f"{walk.task_id}/message:{walks.ident('ma')}"])
                self.assertEqual([child['fields']['text'] for child in b['children']], ['Cornflower.'])
                self.assertEqual((a['fields']['state'], a['fields']['error']), ('failed', 'Connection refused'))
                for subagent in subagents:
                    for item in items_of(subagent)[1:]:
                        self.assertEqual(item['fields']['owner'], subagent['fields']['subagentRunId'])
                for item in items_of(stretch)[1:]:
                    if item['kind'] != reader_module.SUBAGENT and item['fields'].get('owner') is not None:
                        self.assertIn(item, items_of(a) + items_of(b))

    def test_a_subagent_never_announced_is_made_from_its_events(self):
        thread, run = 't', 'r'
        reader = RunReader('x')
        fed(reader, [(1, ev.run_started(thread, run, ev.run_input(thread, run, 'x', {'kind': 'tool', 'name': 'e'}))),
                     (2, ev.text_message_start('m', subagent_run_id='s')),
                     (None, ev.text_message_content('m', 'delegated ', 's')),
                     (None, {'type': ev.TEXT_MESSAGE_CONTENT, 'messageId': 'm', 'delta': 'answer'}),
                     (3, ev.text_message_end('m', 's')), (4, ev.run_finished(thread, run, ev.success()))])
        self.assertIsNone(reader.fault)
        subagent = reader.item('x/subagent:r:s')
        self.assertEqual(subagent.fields['state'], reader_module.UNANNOUNCED)
        self.assertEqual([child.fields['text'] for child in subagent.children], ['delegated answer'])

    def test_a_subagent_goes_under_the_call_that_started_it_in_its_stretch_and_a_later_one(self):
        # WP-257: a sub-agent whose `parentToolCallId` names a call the reader holds is under that call, announced
        # again in a later stretch too; one whose parent call the reader does not hold goes where it went before.
        thread, first, second = 't', 'r1', 'r2'
        record = {'kind': 'agent'}
        reader = RunReader('x')
        fed(reader, stream(
            ev.run_started(thread, first, ev.run_input(thread, first, 'x', record)),
            ev.tool_call_start('c1', 'spawn_agent'), ev.tool_call_end('c1'),
            ev.subagent_started('s1', 'a', parent_tool_call_id='c1'),
            ev.tool_call_result('r', 'c1', '{}'),
            ev.subagent_started('s2', 'b', parent_tool_call_id='elsewhere'),
            ev.text_message_start('m1', subagent_run_id='s1'), ev.text_message_content('m1', 'Working.', 's1'),
            ev.text_message_end('m1', 's1'),
            ev.subagent_finished('s1', ev.subagent_suspended()), ev.subagent_finished('s2'),
            ev.run_finished(thread, first, ev.success()),
            ev.run_started(thread, second, ev.run_input(thread, second, 'x', record)),
            ev.subagent_started('s1', 'a', parent_tool_call_id='c1'),
            ev.text_message_start('m2', subagent_run_id='s1'), ev.text_message_content('m2', 'Done.', 's1'),
            ev.text_message_end('m2', 's1'), ev.subagent_finished('s1'),
            ev.run_finished(thread, second, ev.success())))
        self.assertIsNone(reader.fault)
        tree = reader.tree()
        one, two = tree['children']
        call = one['children'][0]
        self.assertEqual(call['kind'], reader_module.TOOL_CALL)
        under = [child for child in call['children'] if child['kind'] == reader_module.SUBAGENT]
        self.assertEqual([(child['id'], child['fields']['state']) for child in under],
                         [('x/subagent:r1:s1', reader_module.SUSPENDED), ('x/subagent:r2:s1', reader_module.DONE)])
        self.assertEqual([[item['fields']['text'] for item in child['children']] for child in under],
                         [['Working.'], ['Done.']])
        # No call of that id: in its stretch, as before; and nothing of the second stretch's sub-agent there.
        self.assertEqual([item['id'] for item in one['children'] if item['kind'] == reader_module.SUBAGENT],
                         ['x/subagent:r1:s2'])
        self.assertEqual([item['kind'] for item in two['children']], [])

    def test_a_subagent_that_ended_is_announced_again_in_its_stretch_as_a_further_item_and_one_active_is_refused(self):
        # WP-258: a sub-agent sent more to do after it ended goes on under the same id, announced again in the same
        # stretch: a further item under the same call. One announced while it is active is still refused.
        thread, first = 't', 'r1'
        record = {'kind': 'agent'}
        reader = RunReader('x')
        fed(reader, stream(
            ev.run_started(thread, first, ev.run_input(thread, first, 'x', record)),
            ev.tool_call_start('c1', 'spawn_agent'), ev.tool_call_end('c1'),
            ev.subagent_started('s1', 'a', parent_tool_call_id='c1'),
            ev.tool_call_result('r', 'c1', '{}'),
            ev.text_message_start('m1', subagent_run_id='s1'), ev.text_message_content('m1', 'One.', 's1'),
            ev.text_message_end('m1', 's1'), ev.subagent_finished('s1'),
            ev.subagent_started('s1', 'a', parent_tool_call_id='c1'),
            ev.text_message_start('m2', subagent_run_id='s1'), ev.text_message_content('m2', 'Two.', 's1'),
            ev.text_message_end('m2', 's1'), ev.subagent_finished('s1'),
            ev.run_finished(thread, first, ev.success())))
        self.assertIsNone(reader.fault)
        call = reader.tree()['children'][0]['children'][0]
        under = [child for child in call['children'] if child['kind'] == reader_module.SUBAGENT]
        self.assertEqual([(child['id'], child['fields']['state']) for child in under],
                         [('x/subagent:r1:s1', reader_module.DONE), ('x/subagent:r1:s1:2', reader_module.DONE)])
        self.assertEqual([[item['fields']['text'] for item in child['children']] for child in under],
                         [['One.'], ['Two.']])
        refused = RunReader('y')
        fed(refused, stream(
            ev.run_started(thread, first, ev.run_input(thread, first, 'y', record)),
            ev.subagent_started('s1', 'a'), ev.subagent_started('s1', 'a')))
        self.assertIsNotNone(refused.fault)
        self.assertIn('announced already', refused.fault)


def stream(*events):
    """A bare stream, numbered as the store numbers it: a passing event has no number."""
    numbered, number = [], 0
    for event in events:
        if event['type'] in ev.PASSING:
            numbered.append((None, event))
        else:
            number += 1
            numbered.append((number, event))
    return numbered


THREAD, RUN = 'thread-r', 'stretch-r'
REQUEST = {'kind': 'tool', 'name': 'echo'}


def opened():
    return ev.run_started(THREAD, RUN, ev.run_input(THREAD, RUN, 'task-r', REQUEST))


class ReplacedTests(unittest.TestCase):
    """Which runs of a session another took the place of (`supersedes`), read from the log alone (WP-225)."""

    def turn(self, session, task_id, user_id, reply_id=None, supersedes=()):
        """A chat run added to `session`: its question `user_id`, its reply `reply_id` (None: it failed first)."""
        request = {'kind': 'chat', **({'supersedes': list(supersedes)} if supersedes else {})}
        stretch = f'stretch-{task_id}'
        events = [ev.run_started(THREAD, stretch, ev.run_input(THREAD, stretch, task_id, request,
                                                               [ev.user_message(user_id, 'Which way?')]))]
        if reply_id is None:
            events.append(ev.run_error('The host did not answer.'))
        else:
            events += [ev.text_message_start(reply_id), ev.text_message_content(reply_id, 'This way.'),
                       ev.text_message_end(reply_id), ev.run_finished(THREAD, stretch, ev.success())]
        reader, _changes = session.add_run(task_id)
        fed(reader, stream(*events))
        return reader

    def test_a_turn_replaced_twice_names_the_run_that_replaced_it_and_the_last_stands_for_both(self):
        session = SessionReader(THREAD)
        self.turn(session, 'one', 'q1', 'a1')
        self.turn(session, 'two', 'q2', None, supersedes=['q1', 'a1'])  # asked again, and it failed
        self.turn(session, 'three', 'q3', 'a3', supersedes=['q2'])
        self.turn(session, 'four', 'q4', 'a4')
        self.assertEqual(session.replaced(), {'one': 'two', 'two': 'three'})
        self.assertEqual([session.replaced_by(task) for task in ('one', 'two', 'three', 'four')],
                         ['two', 'three', None, None])
        self.assertEqual(session.earlier('three'), ['two', 'one'])  # newest first
        self.assertEqual((session.earlier('four'), session.earlier('one')), ([], []))
        # Nothing is taken away: every run is read whole still.
        self.assertEqual([child.fields['taskId'] for child in session.root.children], ['one', 'two', 'three', 'four'])
        self.assertEqual(len(reader_module.find_all(session.tree(), reader_module.MESSAGE)), 7)

    def test_a_run_that_names_what_was_replaced_already_or_never_began_replaces_nothing(self):
        # The store's rule: a message is replaced once, by the first run that names it and writes a message.
        session = SessionReader(THREAD)
        self.turn(session, 'one', 'q1', 'a1')
        self.turn(session, 'two', 'q2', 'a2', supersedes=['q1'])
        refused, _changes = session.add_run('refused')
        refused.know_task(rec.REJECTED, {'kind': 'chat', 'supersedes': ['q2']})
        self.turn(session, 'late', 'q3', 'a3', supersedes=['q1', 'missing'])
        self.assertEqual(session.replaced(), {'one': 'two'})
        self.assertEqual(session.earlier('two'), ['one'])
        self.assertEqual(session.earlier('late'), [])


class PlanDocumentTests(Checks, unittest.TestCase):
    """What the one item of a run's versions of the session's plan document keeps of a version that took the place of one its agent had not been given whole (WP-477)."""

    def read(self, *contents, kind='planDocument', message='planDocument'):
        """The fields of that item at the end of a run that wrote `contents` one after another, which is the same live, stored, joined late and dropped."""
        tree = self.assertSameEveryWay('task-r', stream(opened(), *(ev.activity_snapshot(message, kind, content) for content in contents), ev.run_finished(THREAD, RUN, ev.success())))
        found, = items_of(tree, reader_module.ACTIVITY)
        return found['fields']

    def version(self, number, **more):
        return {'version': number, 'size': 9, 'title': 'Tidy', 'callId': 'c', **more}

    def test_a_version_after_it_takes_its_place_and_what_it_replaced_stays_said(self):
        last = self.version(5)
        self.assertEqual(self.read(self.version(4, replaces=3), last), {'activityType': 'planDocument', 'content': last, 'owner': None, 'replaces': 3})
        # So it is where the first version of the run was of what its agent had read.
        self.assertEqual(self.read(self.version(3), self.version(4, replaces=3), last)['replaces'], 3)

    def test_of_two_such_the_last_is_said(self):
        self.assertEqual(self.read(self.version(4, replaces=3), self.version(5), self.version(6, replaces=5), self.version(7))['replaces'], 5)

    def test_where_none_did_and_in_another_activity_there_is_no_such_field(self):
        for fields in (self.read(self.version(1), self.version(2)),  # a log of before WP-477 reads so
                       self.read({'steps': [], 'replaces': 12}, {'steps': []}, kind='plan', message='plan')):
            self.assertEqual(set(fields), {'activityType', 'content', 'owner'})


class RuleTests(unittest.TestCase):
    """Each of the reader's rules on its own."""

    def chat(self, *middle):
        return stream(opened(), ev.text_message_start('m'), ev.text_message_content('m', 'Hello'), *middle,
                      ev.text_message_content('m', ' there.'), ev.text_message_end('m'),
                      ev.run_finished(THREAD, RUN, ev.success()))

    def read(self, events):
        reader = RunReader('task-r')
        with quiet():
            changes = reader.take() + fed(reader, events)
        return reader, changes

    def test_a_message_s_log_probabilities_come_with_its_pieces_and_its_end_says_them_all(self):
        """WP-34: a piece's own log probabilities are added to its message as they come; its end's whole list then
        takes their place, so a reader that joined late, given the text so far in one piece, ends the same."""
        first, second = [{'token': 'Hello', 'logprob': -0.1}], [{'token': ' there.', 'logprob': -0.2}]
        whole = [*first, *second, {'token': '', 'logprob': -0.3}]
        events = stream(opened(), ev.text_message_start('m'),
                        ev.text_message_content('m', 'Hello', metadata=ev.tureen_metadata(logprobs=first)),
                        ev.text_message_content('m', ' there.', metadata=ev.tureen_metadata(logprobs=second)),
                        ev.text_message_end('m', metadata=ev.tureen_metadata(logprobs=whole)),
                        ev.run_finished(THREAD, RUN, ev.success()))
        reader, _changes = self.read(events[:3])
        message, = items_of(reader.tree(), reader_module.MESSAGE)
        self.assertEqual(message['fields']['logprobs'], first)
        fed(reader, events[3:4])
        self.assertEqual(reader.item(message['id']).fields['logprobs'], [*first, *second])
        fed(reader, events[4:])
        self.assertEqual(reader.item(message['id']).fields['logprobs'], whole)
        late, _changes = self.read([*events[:2], (None, ev.text_message_content('m', 'Hello there.')), *events[4:]])
        self.assertEqual(late.tree(), reader.tree())
        # A message whose pieces and end carry none has no such field; text alone is what the store keeps.
        plain, _changes = self.read(self.chat())
        self.assertNotIn('logprobs', items_of(plain.tree(), reader_module.MESSAGE)[0]['fields'])

    def test_a_run_s_usage_and_cost_are_its_stretches_added_up(self):
        """Each stretch's closing event says what it used; the run's item says what the run did, whatever ended
        each stretch, and a stretch that used nothing (a stop of a waiting run) wipes nothing."""
        one = [ev.token_usage('ollama', 'one', 9, 3)]
        two = [ev.token_usage('ollama', 'one', 1, 1), ev.token_usage('ollama', 'two', 2, 2, cached_input_tokens=1)]
        asked = ev.interrupt('i1', ev.PAUSED)

        def stretch(run_id, ending):
            return [ev.run_started(THREAD, run_id, ev.run_input(THREAD, run_id, 'task-r', REQUEST,
                                                                 resume=[ev.resume_entry('i1')] if run_id != 'r1' else None)),
                    ending]
        reader = reader_module.RunReader('task-r')
        fed(reader, stream(*stretch('r1', ev.run_finished(THREAD, 'r1', ev.interrupted([asked]), usage=one,
                                                           metadata=ev.figures(cost=ev.cost(0.25)))),
                           *stretch('r2', ev.run_finished(THREAD, 'r2', ev.interrupted([asked]), usage=two,
                                                           metadata=ev.figures(cost=ev.cost(0.5))))))
        added = [ev.token_usage('ollama', 'one', 10, 4), ev.token_usage('ollama', 'two', 2, 2, cached_input_tokens=1)]
        self.assertEqual(reader.root.fields['usage'], added)
        self.assertEqual(reader.root.fields['figures']['cost'], ev.cost(0.75))
        # A stretch begun again holds nothing yet, and the run still what it used.
        fed(reader, [(5, stretch('r3', None)[0])])
        self.assertEqual((reader.root.fields['state'], reader.root.fields['usage']), (reader_module.WORKING, added))
        fed(reader, [(6, ev.run_finished(THREAD, 'r3', ev.cancelled()))])
        self.assertEqual((reader.root.fields['state'], reader.root.fields['usage']), (reader_module.CANCELLED, added))
        self.assertEqual(reader.root.fields['figures']['cost'], ev.cost(0.75))
        stretches = [item for item in reader.root.children]
        self.assertEqual([item.fields['usage'] for item in stretches], [one, two, None])

    def test_an_unknown_type_is_dropped_with_one_warning_and_the_stream_goes_on(self):
        plain, _changes = self.read(self.chat())
        future = {'type': 'FUTURE_EVENT', 'detail': 1}
        reader, changes = self.read(self.chat(future, future, {'type': 'FUTURE_EVENT', 'detail': 2}, future))
        self.assertIsNone(reader.fault)
        self.assertEqual(len(reader.warnings), 1)
        self.assertIn('FUTURE_EVENT', reader.warnings[0])
        # Its numbers are still taken: what follows is not a gap.
        self.assertEqual(reader.last, plain.last + 4)
        self.assertEqual(reader.tree(), plain.tree())
        self.assertEqual(text_of(reader.tree()), ['Hello there.'])
        # Events AG-UI knows that Tureen never emits are dropped the same way.
        for kind in ('STATE_SNAPSHOT', 'TEXT_MESSAGE_CHUNK', 'MESSAGES_SNAPSHOT', 'RAW'):
            with self.subTest(kind=kind):
                other, _changes = self.read(self.chat({'type': kind}))
                self.assertEqual((other.fault, other.tree()), (None, plain.tree()))
                self.assertEqual(len(other.warnings), 1)

    def test_an_unknown_field_is_ignored_with_one_warning_and_the_stream_goes_on(self):
        plain, _changes = self.read(self.chat())
        extra = [{**piece, 'futureProp': 1} for piece in (ev.text_message_content('m', ' oh'),) * 50]
        reader, _changes = self.read(self.chat(*extra, {**ev.step_started('s'), 'futureProp': 2},
                                               ev.step_finished('s')))
        self.assertIsNone(reader.fault)
        self.assertEqual(len(reader.warnings), 2)
        self.assertTrue(all('/futureProp' in warning for warning in reader.warnings))
        self.assertEqual(text_of(reader.tree()), ['Hello' + ' oh' * 50 + ' there.'])
        # An outcome AG-UI does not describe is left out from its optional place; the run ends as with none.
        events = self.chat()
        events[-1] = (events[-1][0], {**events[-1][1], 'outcome': {'type': 'paused'}})
        stripped, _changes = self.read(events)
        self.assertIsNone(stripped.fault)
        self.assertEqual(stripped.root.fields['state'], reader_module.FINISHED_STATE)
        self.assertIn('/outcome', stripped.warnings[0])

    def test_warnings_are_bounded(self):
        many = [{**ev.text_message_content('m', '.'), f'field{n}': n} for n in range(200)]
        many += [{'type': f'FUTURE_{n}'} for n in range(200)]
        reader, _changes = self.read(self.chat(*many))
        self.assertIsNone(reader.fault)
        self.assertEqual(len(reader.warnings), reader_module.WARNINGS)
        self.assertEqual(text_of(reader.tree()), ['Hello' + '.' * 200 + ' there.'])

    def test_a_known_field_with_a_bad_value_is_fatal_and_nothing_more_is_taken(self):
        cases = {'delta': {'type': ev.TEXT_MESSAGE_CONTENT, 'messageId': 'm', 'delta': 42},
                 'role': {'type': ev.TEXT_MESSAGE_START, 'messageId': 'n', 'role': 'narrator'},
                 'timestamp': {**ev.step_started('s'), 'timestamp': 'yesterday'},
                 'content': {'type': ev.TOOL_CALL_RESULT, 'messageId': 'r', 'toolCallId': 'c', 'content': 7},
                 'messageId': {'type': ev.TEXT_MESSAGE_END}}
        for field, bad in cases.items():
            with self.subTest(field=field):
                reader, _changes = self.read(self.chat(bad))
                self.assertIsNotNone(reader.fault)
                self.assertIn(field, reader.fault)
                self.assertEqual(reader.root.fields['fault'], reader.fault)
                tree = reader.tree()
                self.assertEqual(text_of(tree), ['Hello'])  # what came before stays; nothing after is taken
                self.assertEqual(reader.feed(None, ev.text_message_content('m', 'more')), [])
                self.assertEqual(reader.tree(), tree)
        # The order of a stream is the reader's to check too.
        for name, events in (('content without its start', [(None, opened()), (None, ev.text_message_content('x', 'a'))]),
                             ('finished with a message open', stream(opened(), ev.text_message_start('m'),
                                                                     ev.run_finished(THREAD, RUN, ev.success()))),
                             ('an event after the end', stream(opened(), ev.run_finished(THREAD, RUN, ev.success()),
                                                               ev.step_started('late'))),
                             ('a first event that is not a start', stream(ev.text_message_start('m'))),
                             ('a step that was not started', stream(opened(), ev.step_finished('s'))),
                             ('another owner', stream(opened(), ev.tool_call_start('c', 'echo', subagent_run_id='a'),
                                                      ev.tool_call_end('c', 'b')))):
            with self.subTest(order=name):
                reader, _changes = self.read(events)
                self.assertIsNotNone(reader.fault)

    def test_a_stream_that_stops_is_truncated_and_no_end_is_invented(self):
        walk = walks.chat_turn()
        events = walk.events
        middle = next(i for i, (_s, e) in enumerate(events) if e['type'] == ev.TEXT_MESSAGE_CONTENT) + 2
        reader = RunReader(walk.task_id)
        fed(reader, events[:middle])
        self.assertTrue(reader.stretch_open)
        before = reader.tree()
        self.assertEqual(before['fields']['state'], reader_module.WORKING)
        changes = reader.truncate(rec.FAILED)
        tree = reader.tree()
        self.assertEqual((tree['fields']['truncated'], tree['fields']['taskState']), (True, rec.FAILED))
        self.assertEqual(tree['fields']['state'], reader_module.WORKING)
        self.assertTrue(tree['children'][0]['fields']['truncated'])
        reply = items_of(tree, reader_module.MESSAGE)[-1]
        self.assertEqual((reply['fields']['text'], reply['fields']['open']), ('Sunlight is scattered by', True))
        self.assertEqual(apply_changes([before], changes), [tree])
        # After a stretch's end a stop is no truncation: the run waits, or is over.
        whole = RunReader(walk.task_id)
        fed(whole, events)
        self.assertEqual(whole.truncate(rec.COMPLETED), [])
        self.assertFalse(whole.root.fields['truncated'])

    def test_a_repeated_or_older_number_is_ignored_with_its_pieces(self):
        events = walks.chat_turn().events
        reader = RunReader(walks.TASK)
        fed(reader, events)
        tree = reader.tree()
        rows, _open = snapshot(events, len(events))
        self.assertEqual(reader.feed_rows(rows), [])  # the whole log again, sent twice across a rejoin
        self.assertEqual(fed(reader, events[3:9]), [])
        self.assertEqual(reader.tree(), tree)
        self.assertGreater(reader.repeats, len(rows))
        self.assertIsNone(reader.gap)

    def test_a_gap_is_reported_and_nothing_after_it_is_taken_until_the_reader_joins_again(self):
        events = walks.answered_tool_call().events
        whole = RunReader(walks.TASK)
        fed(whole, events)
        rows, open_text = snapshot(events, len(events))
        # The end of the reply is missing (the next number shows it); then the start of a call (its piece does).
        for lost, gap in ((3, (2, 4)), (4, (3, None))):
            with self.subTest(lost=lost), quiet():
                missing = next(i for i, (s, _e) in enumerate(events) if s == lost)
                reader = RunReader(walks.TASK)
                fed(reader, events[:missing])
                self.assertEqual(fed(reader, events[missing + 1:]), [])
                self.assertEqual(reader.gap, gap)
                self.assertIsNone(reader.fault)
                after = reader.rejoin()
                self.assertEqual((after, reader.gap), (lost - 1, None))
                fed(reader, replay_after(rows, after, open_text))
                self.assertEqual(reader.tree(), whole.tree())

    def test_joining_again_drops_the_open_text_so_it_is_not_doubled(self):
        events = walks.chat_turn().events
        whole = RunReader(walks.TASK)
        fed(whole, events)
        middle = next(i for i, (_s, e) in enumerate(events) if e['type'] == ev.TEXT_MESSAGE_CONTENT) + 2
        rows, open_text = snapshot(events, middle)
        sent = replay_after(rows, max(s for s, _e in events[:middle] if s), open_text)
        self.assertEqual([e['delta'] for _s, e in sent], ['Sunlight is scattered by'])
        # The fault the engine's review named: a reader that only appends holds the text twice.
        appending = RunReader(walks.TASK)
        fed(appending, events[:middle] + sent + events[middle:])
        self.assertEqual(text_of(appending.tree())[-1], 'Sunlight is scattered bySunlight is scattered by the air.')
        reader = RunReader(walks.TASK)
        fed(reader, events[:middle])
        after = reader.rejoin()
        self.assertEqual(reader.take(), [Changed(f"{walks.TASK}/message:{walks.ident('m1')}", {'text': ''})])
        fed(reader, replay_after(rows, after, open_text) + events[middle:])
        self.assertEqual(reader.tree(), whole.tree())
        self.assertEqual(text_of(reader.tree())[-1], 'Sunlight is scattered by the air.')

    def test_a_message_opened_again_keeps_its_first_text_when_the_reader_joins_again(self):
        events = stream(opened(), ev.text_message_start('m'), ev.text_message_content('m', 'First half.'),
                        ev.text_message_end('m'), ev.text_message_start('m'), ev.text_message_content('m', ' Second'),
                        ev.text_message_content('m', ' half.'), ev.text_message_end('m'),
                        ev.run_finished(THREAD, RUN, ev.success()))
        for how, reader, _changes in every_way('task-r', events):
            with self.subTest(how=how):
                self.assertEqual(text_of(reader.tree()), ['First half. Second half.'])

    def test_arrival_order_is_the_order_and_a_timestamp_is_information_only(self):
        early = {**ev.step_started('one'), 'timestamp': 2000}
        late = {**ev.step_finished('one'), 'timestamp': 1000}
        reader = RunReader('task-r')
        fed(reader, stream(opened(), early, late, {**ev.step_started('two'), 'timestamp': 1}, ev.step_finished('two'),
                           ev.run_finished(THREAD, RUN, ev.success())))
        self.assertIsNone(reader.fault)
        self.assertEqual([step['fields']['name'] for step in items_of(reader.tree(), reader_module.STEP)],
                         ['one', 'two'])

    def test_an_envelope_and_a_stored_row_go_through_the_same_feed(self):
        walk = walks.chat_turn()
        envelopes = [ev.envelope(9, walk.task_id, event, sequence) for sequence, event in walk.events]
        by_envelope, by_pair = RunReader(walk.task_id), RunReader(walk.task_id)
        for envelope in envelopes:
            by_envelope.feed_item(envelope)
        fed(by_pair, walk.events)
        self.assertEqual(by_envelope.tree(), by_pair.tree())
        other = RunReader(walk.task_id)
        with quiet():
            other.feed_item({**envelopes[0], 'taskId': 'another'})
        self.assertIn('another', other.fault)
        malformed = RunReader(walk.task_id)
        with quiet():
            malformed.feed_item({**envelopes[1], 'sequence': None})
        self.assertIsNotNone(malformed.fault)

    def test_a_result_s_metadata_joins_its_call_s_and_tureen_s_block_by_its_own_keys(self):
        reader, _changes = self.read(stream(
            opened(), ev.tool_call_start('c', 'shell', origin=ev.ENGINE, metadata={'other': 1}),
            ev.tool_call_end('c'),
            ev.tool_call_result('r', 'c', 'done', metadata={**ev.tureen_metadata(extra={'cost': 1}), 'more': 2}),
            ev.run_error('Failed', usage=[ev.token_usage('ollama', 'm', 3, 4)],
                         metadata=ev.figures(cost=ev.cost(0.5)))))
        call = reader.tree()['children'][0]['children'][0]
        self.assertEqual(call['fields']['metadata'], {'other': 1, 'more': 2, ev.TUREEN: {
            **ev.tool_call_start('c', 'shell', origin=ev.ENGINE)['metadata'][ev.TUREEN], 'extra': {'cost': 1}}})
        # What a failed stretch cost is read as a finished one's is.
        root = reader.tree()['fields']
        self.assertEqual((root['figures'], root['usage']), (ev.figures(cost=ev.cost(0.5))[ev.TUREEN],
                                                            [ev.token_usage('ollama', 'm', 3, 4)]))

    def test_the_quick_checks_give_the_schema_s_verdicts(self):
        samples = [event for walk in walks.all_walks(artifact_url) for event in walk.stream()]
        samples += [ev.reasoning_encrypted_value('message', 'r1', 'b3Bh'), ev.custom(ev.TUREEN + '.x', [1]),
                    ev.subagent_started('a', 'A', parent_tool_call_id='c'), ev.subagent_error('a', 'No', 'gone')]
        values = [42, 1.5, 2.0, -1, 'text', '', None, [], {}, True, False, 'assistant', 'reasoning', 'tool-call',
                  2 ** 60]
        compared = 0
        for event in samples:
            rule = reader_module.RULES[event['type']]
            if rule.tests is None:
                continue
            for field in sorted(rule.known - {'type'}):
                for value in values:
                    changed = {**event, field: value}
                    with self.subTest(type=event['type'], field=field, value=value):
                        try:
                            RunReader()._check(changed, None)
                            taken = True
                        except reader_module.Fatal:
                            taken = False
                        self.assertEqual(taken, schema.validator(rule.definition).is_valid(changed))
                        compared += 1
            for field in rule.required:
                missing = {key: value for key, value in event.items() if key != field}
                with self.subTest(type=event['type'], missing=field), self.assertRaises(reader_module.Fatal):
                    RunReader()._check(missing, None)
        self.assertGreater(compared, 1000)


def replayed(task_id, rows):
    reader = RunReader(task_id)
    changes = reader.take() + reader.feed_rows(rows)
    return reader, changes


def delivering():
    """Whether this thread is the one a subscription delivers on: the engine's, or a client's of it."""
    return threading.current_thread().name.startswith(('TureenEngineReader', 'TureenClientSubscription'))


def subscribed(engine, task_id, after=0):
    """What a subscription after `after` delivers, to its end."""
    items, reasons, closed = [], [], threading.Event()
    engine.subscribe_events({'taskId': task_id, **({'lastSeenSequence': after} if after else {})}, items.append,
                            lambda record: (reasons.append(record['reason']), closed.set()))
    if not closed.wait(WAIT):
        raise AssertionError('The stream did not end')
    assert reasons == ['finished'], reasons
    return items


PNG_PART = 'image/png'
OPTIONS = walks.OPTIONS


def thinking_and_tools(context):
    with context.step('look'):
        with context.reasoning() as thought:
            thought.write('Think')
            thought.write('ing.')
        with context.text() as message:
            message.write('Here ')
            message.write('it is.')
        call = context.tool_call('shell', {'command': 'ls'}, parent=message.id)
        context.tool_result(call, 'a b')
    file = context.write_artifact(PNG, PNG_PART, 'image')
    url = context.artifact_url(file)
    call = context.tool_call('generate_image', {'prompt': 'A lighthouse'}, origin=ev.ENGINE)
    context.emit(ev.tool_call_result(context.new_id(), call, [ev.text_part('Here.'), ev.media_part('image', url, PNG_PART)]),
                 [file])
    return context.finish([context.artifact([rec.url_part(url, PNG_PART)], 'image#1')],
                          [ev.token_usage('ollama', 'qwen3.5:0.8b', 10, 4)], ev.figures(elapsed_seconds=1.5))


def two_models(context):
    a, b = context.subagent('Local / qwen'), context.subagent('Remote / gemma')
    ma, mb = context.text(subagent=a.id), context.text(subagent=b.id)
    mb.write('Corn')
    ma.write('The')
    mb.write('flower.')
    mb.end()
    b.finish()
    with context.step('think', subagent=a.id):
        ma.write(' sky.')
        context.tool_call('search', {'q': 'sky'}, subagent=a.id)
    ma.end()
    a.fail('Connection refused')


def call_for_approval(context):
    context.tool_call('shell', {'command': 'git push'}, call_id='c1')
    return context.ask([context.interrupt(ev.APPROVAL, 'Run git push?', 'c1', ev.approval_schema(OPTIONS), OPTIONS,
                                          'network')])


def answered(context):
    for entry in context.resume:
        context.tool_result('c1', 'Pushed.' if entry['status'] == ev.RESOLVED else 'Nobody answered.')
    with context.text() as message:
        message.write('Done.')


def turn(number):
    def action(context):
        with context.step(f'turn-{number}'):
            with context.text(name='A') as message:
                message.write(f'Turn {number}.')
    return action


def half_message(gate):
    def action(context):
        message = context.text()
        message.write('Half a')
        message.write(' sen')
        context.emit(ev.tool_call_start('c1', 'shell', message.id))
        context.emit(ev.tool_call_args('c1', '{"command": '))
        gate(context)
        message.write('tence')
    return action


def broken(context):
    message = context.text()
    message.write('About to')
    context.emit(ev.tool_call_start('c1', 'shell'))
    context.emit(ev.tool_call_args('c1', '{}'))
    context.emit(ev.tool_call_end('c1'))
    raise RuntimeError('The kind broke (a test)')


class EngineReaderTests(Checks, EngineCase):
    """Runs through a real engine: the reader fed live from the first event, from the stored log, joined late at
    every point, dropped at every point and joined again from the engine itself, all reach one tree."""

    def live(self, stretches, during=None, record=None):
        first = Gate()
        task_id = self.start([[first, *stretches[0]], *stretches[1:]], record)['id']
        first.wait_reached()
        reader = Reader(self.engine, task_id)
        first.open()
        if during is not None:
            during(task_id)
        self.reach(task_id, *rec.TERMINAL)
        reader.wait()
        return task_id, reader.items

    def assertSameFromTheEngine(self, task_id, items, name):
        pairs = [(item.get('sequence'), item['event']) for item in items]
        points = boundaries(pairs)  # every point is for the walks fed directly; here the points that differ
        tree = self.assertSameEveryWay(task_id, pairs, name, points)
        stored, changes = replayed(task_id, self.db.runs.read_events(task_id))
        self.assertEqual(stored.tree(), tree, f'{name}: the stored log')
        self.assertEqual(apply_changes([], changes), [tree])
        enveloped = RunReader(task_id)
        for item in items:
            enveloped.feed_item(item)
        self.assertEqual(enveloped.tree(), tree, f'{name}: the envelopes')
        with remembered():
            for dropped in points:
                reader = RunReader(task_id)
                changes = reader.take() + fed(reader, pairs[:dropped])
                after = reader.rejoin()
                changes += reader.take()
                for item in subscribed(self.engine, task_id, after):
                    changes += reader.feed_item(item)
                self.assertEqual(reader.tree(), tree, f'{name}: dropped at {dropped}, joined the engine again')
                self.assertEqual(apply_changes([], changes), [tree])
        follower = Follower(self.engine, task_id).start()
        self.assertEqual(follower.wait(WAIT), Follower.FINISHED)
        # The follower adds what the task says, and nothing else.
        status = self.engine.get_task({'id': task_id})['status']
        known = copy.deepcopy(tree)
        known['fields'].update(taskState=status['state'], statusMessage=reader_module._said_text(status.get('message')))
        self.assertEqual(follower.reader.tree(), known, f'{name}: the follower')
        return tree

    def test_the_walks_played_through_the_engine(self):
        for walk in walks.all_walks(artifact_url):
            if walk.name.startswith(('8.', '9.')):
                continue
            with self.subTest(walk=walk.name):
                walk = kit.fresh(walk)
                gates = None
                if walk.name.startswith('6.'):
                    pause = Gate()
                    gates = {(0, 1): pause}
                    threading.Thread(target=self._pause_at, args=(pause, walk), daemon=True).start()
                task_id, reader = play(self, walk, gates=gates)
                tree = self.assertSameFromTheEngine(task_id, reader.items, walk.name)
                self.assertEqual(tree['fields']['state'], reader_module.FAILED if 'every model fails' in walk.name
                                 else reader_module.FINISHED_STATE)

    def _pause_at(self, gate, walk):
        gate.wait_reached()
        task = self.engine.list_tasks({'contextId': walk.thread_id})['tasks'][0]
        self.engine.pause({'taskId': task['id']})
        gate.open()

    def answer_when_asked(self, payload=None):
        def during(task_id):
            self.reach(task_id, *rec.WAITING)
            asked = self.stored(task_id)[-1][1]['outcome']['interrupts']
            self.engine.send(answer(task_id, [ev.resume_entry(asked[0]['id'], payload=payload)]))
        return during

    def test_scripted_runs_through_the_engine(self):
        steering, pausing, cancelling = Gate(), Gate(), Gate()

        def steer(task_id):
            steering.wait_reached()
            message = rec.message(str(uuid.uuid4()), rec.ROLE_USER, [rec.text_part('And one more thing')], task_id=task_id)
            self.engine.send(rec.send_params(message))
            steering.open()

        def pause(task_id):
            pausing.wait_reached()
            self.engine.pause({'taskId': task_id})
            pausing.open()
            self.answer_when_asked()(task_id)

        def cancel(task_id):
            cancelling.wait_reached()
            self.engine.cancel_task({'id': task_id})

        cases = {
            'text, reasoning, tool calls with results, a step and artifacts': ([[thinking_and_tools]], None),
            'a subagent each, one failing': ([[two_models, finishing]], None),
            'an ask answered': ([[call_for_approval], [answered, finishing]], self.answer_when_asked({'optionId': 'allow_once'})),
            'a steer': ([[steering, lambda c: (c.steering(), None)[1], turn(1), finishing]], steer),
            'a pause': ([[turn(1), pausing, turn(2), safe_point, turn(3), finishing], [turn(4), finishing]], pause),
            'a cancel mid-message': ([[half_message(cancelling), finishing]], cancel),
            'a failure': ([[broken]], None),
        }
        for name, (stretches, during) in cases.items():
            with self.subTest(run=name):
                task_id, items = self.live(stretches, during)
                tree = self.assertSameFromTheEngine(task_id, items, name)
                state = self.state(task_id)
                expected = {rec.COMPLETED: reader_module.FINISHED_STATE, rec.CANCELED: reader_module.CANCELLED,
                            rec.FAILED: reader_module.FAILED}[state]
                self.assertEqual(tree['fields']['state'], expected, name)
                if name.startswith('text'):
                    self.assertEqual(len(tree['fields']['artifacts']), 1)
                    self.assertEqual(tree['fields']['figures'], {'elapsedSeconds': 1.5})
                    calls = items_of(tree, reader_module.TOOL_CALL)
                    self.assertEqual([call['fields']['origin'] for call in calls], [None, ev.ENGINE])
                    self.assertEqual(calls[1]['fields']['artifacts'], tree['fields']['artifacts'])
                if name == 'a steer':
                    self.assertEqual(items_of(tree, reader_module.MESSAGE)[1]['fields']['text'], 'And one more thing')
                if name == 'a cancel mid-message':
                    self.assertEqual(text_of(tree)[-1], 'Half a sen')
                    self.assertEqual(items_of(tree, reader_module.TOOL_CALL)[0]['fields']['result'], 'Stopped')
                if name == 'a failure':
                    self.assertEqual(tree['fields']['error'], 'The kind broke (a test)')
        # An ask nobody answers expires; the next stretch says so (waits about a second).
        self.db.settings.set('approval.wait_seconds', 1)
        task_id, items = self.live([[call_for_approval], [answered, finishing]])
        tree = self.assertSameFromTheEngine(task_id, items, 'an ask expired')
        asked = items_of(tree, reader_module.INTERRUPT)[0]
        self.assertEqual(asked['fields']['state'], ev.CANCELLED)
        self.assertEqual(items_of(tree, reader_module.TOOL_CALL)[0]['fields']['result'], 'Nobody answered.')


def burst(messages=6, pieces=40, gate=None):
    def write(context):
        for number in range(messages):
            with context.step(f'step-{number}'):
                with context.text() as message:
                    for piece in range(pieces):
                        message.write(f'{number}.{piece} ')
    return [[gate, write, finishing] if gate else [write, finishing]]


class TaskStateTests(EngineCase):
    """What the task says of a run that its events do not: a refusal, or a close before the run began."""

    def refused(self):
        kind = self.kinds['tool']
        with patch.object(kind, 'refuse', lambda record, settings: 'Not this one (a test).'):
            task = self.start([[finishing]])
        return task

    def test_a_refused_run_is_drawn_refused_read_back_and_followed(self):
        task = self.refused()
        self.assertEqual(task['status']['state'], rec.REJECTED)
        runs, _before = self.db.runs.read_session(task['contextId'])
        reader, = SessionReader.fold(runs)
        fields = reader.tree()['fields']
        self.assertEqual((fields['state'], fields['taskState'], fields['error'], fields['statusMessage']),
                         (reader_module.REJECTED, rec.REJECTED, 'Not this one (a test).', 'Not this one (a test).'))
        self.assertEqual(fields['request']['kind'], 'tool')  # no RUN_STARTED gave it: the row does
        self.assertIsNone(reader_module.find(reader.tree(), reader_module.STRETCH))  # it never began
        followed = Follower(self.engine, task['id']).start()
        self.assertEqual(followed.wait(WAIT), Follower.FINISHED)
        self.assertEqual(followed.reader.tree()['fields']['state'], reader_module.REJECTED)
        self.assertEqual(followed.reader.tree()['fields']['error'], 'Not this one (a test).')

    def test_a_run_closed_before_it_began_is_failed_with_its_request(self):
        reader = RunReader('t', announce=False)
        reader.feed_rows([{'sequence': 1, 'event': ev.run_error('Interrupted', 'interrupted')}])
        reader.know_task(rec.FAILED, {'kind': 'decision'}, rec.message('m', rec.ROLE_AGENT, [rec.text_part('Gone')]))
        fields = reader.tree()['fields']
        self.assertEqual((fields['state'], fields['error'], fields['request'], fields['statusMessage']),
                         (reader_module.FAILED, 'Interrupted', {'kind': 'decision'}, 'Gone'))
        # One that has not ended stays as its events leave it, and a request its events gave is kept.
        working = RunReader('w', announce=False)
        working.know_task(rec.WORKING, {'kind': 'chat'})
        self.assertEqual(working.tree()['fields']['state'], reader_module.NEW)
        working.know_task(rec.WORKING, {'kind': 'other'})
        self.assertEqual(working.tree()['fields']['request'], {'kind': 'chat'})

    def test_items_are_found_in_a_tree_by_kind_and_fields(self):
        def look(at):
            return lambda c: c.tool_result(c.tool_call('look', {'at': at}), 'seen') and None
        task = self.start([[look(1), look(2), finishing]])
        self.reach(task['id'], rec.COMPLETED)
        tree = replayed(task['id'], self.db.runs.read_events(task['id']))[0].tree()
        calls = reader_module.find_all(tree, reader_module.TOOL_CALL, name='look')
        self.assertEqual([json.loads(call['fields']['arguments']) for call in calls], [{'at': 1}, {'at': 2}])
        self.assertIs(reader_module.find(tree, reader_module.TOOL_CALL), calls[0])
        self.assertEqual(reader_module.find(tree, reader_module.MESSAGE, role='user')['fields']['text'], 'Go')
        self.assertIsNone(reader_module.find(tree, reader_module.TOOL_CALL, name='nothing'))
        self.assertIsNone(reader_module.find(None, reader_module.RUN))
        self.assertEqual(reader_module.find_all(tree, reader_module.RUN), [tree])


class FollowerTests(EngineCase):
    def whole(self, task_id):
        """The run read from its log, with what its task says: what a follower that saw it end holds."""
        reader = replayed(task_id, self.db.runs.read_events(task_id))[0]
        status = self.engine.get_task({'id': task_id})['status']
        reader.know_task(status['state'], None, status.get('message'))
        return reader.tree()

    def test_it_follows_a_run_to_its_end_and_its_changes_give_its_tree(self):
        gate = Gate()
        task_id = self.start(burst(gate=gate))['id']
        gate.wait_reached()
        changes, ended = [], []
        follower = Follower(self.engine, task_id, observer=changes.extend, ended=ended.append).start()
        gate.open()
        self.assertEqual(follower.wait(WAIT), Follower.FINISHED)
        self.assertEqual(ended, [Follower.FINISHED])
        self.assertEqual(follower.reader.tree(), self.whole(task_id))
        self.assertEqual(apply_changes([], changes), [follower.reader.tree()])
        self.assertEqual(follower.joins, 1)

    def test_a_reader_holding_a_message_open_is_followed_with_its_whole_text_though_it_ended_first(self):
        # A page read mid-message holds the message open with no text (its text is kept at its end); the run
        # then ends before the follower starts. The stored rows after the page would end it empty.
        gate, middle = Gate(), Gate()

        def write(context):
            message = context.text()
            message.write('Before ')
            middle(context)
            message.write('after')
            message.end()
        task_id = self.start([[gate, write, finishing]])['id']
        gate.open()
        middle.wait_reached()
        reader = RunReader(task_id)
        reader.feed_rows(self.db.runs.read_events(task_id))
        self.assertTrue(reader.holds_open())
        middle.open()
        self.reach(task_id, rec.COMPLETED)
        follower = Follower(self.engine, task_id, reader=reader).start()
        self.assertEqual(follower.wait(WAIT), Follower.FINISHED)
        self.assertEqual(follower.reader.tree(), self.whole(task_id))
        said = reader_module.find_all(follower.reader.tree(), reader_module.MESSAGE)[-1]
        self.assertEqual(said['fields']['text'], 'Before after')
        self.assertFalse(follower.reader.holds_open())

    def test_dropped_as_slow_it_joins_again_by_itself_and_ends_the_same(self):
        gate, held = Gate(), Gate()
        task_id = self.start(burst(messages=8, pieces=60, gate=gate))['id']
        gate.wait_reached()
        changes: list = []

        def slow_view(found):
            changes.extend(found)
            if held.reached.is_set() or not delivering():
                return
            held.reached.set()
            if not held.opened.wait(WAIT):
                raise AssertionError('The view was never let go')
        self.engine.queue_limit = 5
        follower = Follower(self.engine, task_id, observer=slow_view).start()
        self.engine.queue_limit = 2000
        gate.open()
        self.reach(task_id, rec.COMPLETED)  # the run ended while the view was held
        held.open()
        self.assertEqual(follower.wait(WAIT), Follower.FINISHED)
        self.assertGreaterEqual(follower.joins, 2)
        self.assertEqual(follower.reader.tree(), self.whole(task_id))
        self.assertEqual(apply_changes([], changes), [follower.reader.tree()])

    def test_dropped_mid_message_it_joins_again_and_the_text_is_whole_once(self):
        gate, middle, held = Gate(), Gate(), Gate()

        def write(context):
            message = context.text()
            for piece in range(30):
                message.write(f'{piece} ')
            middle(context)
            for piece in range(30, 60):
                message.write(f'{piece} ')
            message.end()
        task_id = self.start([[gate, write, finishing]])['id']
        gate.wait_reached()
        changes: list = []

        def slow_view(found):
            changes.extend(found)
            if (middle.reached.is_set() and not held.reached.is_set()
                    and delivering()):
                held.reached.set()
                held.opened.wait(WAIT)
        self.engine.queue_limit = 5
        follower = Follower(self.engine, task_id, observer=slow_view).start()
        self.engine.queue_limit = 2000
        gate.open()
        middle.wait_reached()
        middle.open()
        held.wait_reached()  # the view holds the reader inside the message; the next pieces overflow its queue
        self.reach(task_id, rec.COMPLETED)
        held.open()
        self.assertEqual(follower.wait(WAIT), Follower.FINISHED)
        self.assertGreaterEqual(follower.joins, 2)
        self.assertEqual(text_of(follower.reader.tree())[-1], ''.join(f'{n} ' for n in range(60)))
        self.assertEqual(follower.reader.tree(), self.whole(task_id))
        self.assertEqual(apply_changes([], changes), [follower.reader.tree()])

    def test_an_engine_stopped_under_it_leaves_the_run_truncated(self):
        for how in ('stopped', 'unclosed'):
            with self.subTest(how=how):
                if how == 'unclosed':
                    self.restart()
                writer = self.runtime.context.storage.writer
                gate = Gate()
                task_id = self.start([[half_message(gate), finishing]])['id']
                gate.wait_reached()
                follower = Follower(self.engine, task_id).start()
                until(lambda: follower.reader.last >= 3)
                tries: list = []

                def foreign():  # another store's job that fails once, as a full disk would
                    tries.append(1)
                    if len(tries) == 1:
                        raise OSError('The disk is full (a test)')
                writer.submit(foreign)
                until(lambda: writer.error is not None)
                self.addCleanup(lambda writer=writer: (writer.retry(), until(lambda: writer.idle)))
                if how == 'stopped':
                    self.engine.stop()
                else:
                    with self.assertRaises(Exception):
                        self.engine.cancel_task({'id': task_id})
                self.assertEqual(follower.wait(WAIT), Follower.TRUNCATED)
                tree = follower.reader.tree()
                self.assertTrue(tree['fields']['truncated'])
                self.assertEqual(tree['fields']['taskState'], rec.WORKING)
                self.assertEqual(tree['fields']['state'], reader_module.WORKING)
                self.assertEqual(text_of(tree), ['Go', 'Half a sen'])
                self.assertTrue(items_of(tree, reader_module.MESSAGE)[-1]['fields']['open'])
                writer.retry()
                until(lambda: writer.idle)

    def test_close_leaves_no_thread_and_no_subscription(self):
        before = set(threading.enumerate())
        gate, later = Gate(), Gate()
        task_id = self.start([[gate, lambda c: (c.emit(ev.step_started('one')), None)[1], later,
                               lambda c: (c.emit(ev.step_finished('one')), None)[1], finishing]])['id']
        gate.wait_reached()
        follower = Follower(self.engine, task_id).start()
        gate.open()
        later.wait_reached()
        until(lambda: follower.reader.last == 2)
        self.assertEqual(len(self.engine._subscriptions), 1)
        follower.close()
        self.assertEqual(follower.state, Follower.CLOSED)
        until(lambda: not [name for name in engine_threads(before) if name.startswith('TureenEngineReader')],
              message='A reader thread is still running')
        self.assertEqual(self.engine._subscriptions, {})
        tree = follower.reader.tree()
        later.open()
        self.reach(task_id, rec.COMPLETED)
        until(lambda: self.engine.idle)
        self.assertEqual(follower.reader.tree(), tree)
        self.assertEqual(follower.reader.last, 2)

    def test_on_a_main_loop_the_reader_is_fed_there(self):
        gate, middle = Gate(), Gate()

        def write(context):
            with context.text() as message:
                message.write('Before ')
                middle(context)
                message.write('after.')
        task_id = self.start([[gate, write, finishing]])['id']
        gate.wait_reached()
        calls, ended = [], []
        started = threading.Event()

        def noted(name, function):
            def call(*args, **kwargs):
                if started.is_set():
                    calls.append((name, threading.get_ident()))
                return function(*args, **kwargs)
            return call
        follower = Follower(self.engine, task_id, observer=lambda _c: calls.append(('observer', threading.get_ident()))
                            if started.is_set() else None, ended=ended.append, main_loop=True)
        reader = follower.reader
        for name in ('feed', 'feed_item', 'feed_rows', 'rejoin', 'truncate', 'fail', 'take'):
            setattr(reader, name, noted(name, getattr(reader, name)))
        follower.start()
        started.set()
        gate.open()
        middle.wait_reached()
        middle.open()
        context = GLib.MainContext.default()
        until(lambda: (context.iteration(False), ended)[1])
        self.assertEqual(ended, [Follower.FINISHED])
        self.assertIn('feed_item', [name for name, _thread in calls])
        self.assertIn('observer', [name for name, _thread in calls])
        self.assertEqual({thread for _name, thread in calls}, {threading.main_thread().ident})
        self.assertEqual(follower.reader.tree(), self.whole(task_id))

    def test_a_log_read_before_the_engine_has_published_its_last_event(self):
        # The engine commits an event, then hands it to its feed. A follower that reads the log in between knows
        # a number the feed does not have yet: the engine waits for it, and the follower is not refused.
        gate = Gate()
        task_id = self.start([[gate, lambda c: (c.emit(ev.step_started('one')), None)[1],
                               lambda c: (c.emit(ev.step_finished('one')), None)[1], finishing]])['id']
        gate.wait_reached()
        hold = Hold(lambda _feed, _sequence, event: event['type'] == ev.STEP_FINISHED)
        waiting, refused = threading.Event(), []
        subscribe = self.engine.subscribe_events

        def noting(*args, **kwargs):
            try:
                return subscribe(*args, **kwargs)
            except InvalidParamsError as error:
                refused.append(error)
                raise
        with patch.object(Feed, 'stored', hold.wrap(Feed.stored)), \
                patch.object(Feed, 'wait_published', note(Feed.wait_published, waiting)), \
                patch.object(self.engine, 'subscribe_events', noting):
            gate.open()
            hold.wait()  # STEP_FINISHED is committed and not yet in the feed
            follower = Follower(self.engine, task_id)
            starting = threading.Thread(target=follower.start)
            starting.start()
            self.assertTrue(waiting.wait(WAIT))
            self.assertTrue(starting.is_alive())  # the engine waits for the number
            hold.release()
            starting.join(WAIT)
        self.assertEqual(refused, [])
        self.assertEqual(follower.wait(WAIT), Follower.FINISHED)
        self.assertEqual(follower.reader.tree(), self.whole(task_id))

    def test_a_reader_ahead_of_the_run_is_refused_at_once(self):
        task_id = self.start([[finishing]])['id']
        self.reach(task_id, rec.COMPLETED)
        reader = RunReader(task_id)
        reader.last = 99  # a reader that holds more than the run has: of another run, or a fault
        began = time.monotonic()
        with self.assertRaises(InvalidParamsError):
            Follower(self.engine, task_id, reader=reader).start()
        self.assertLess(time.monotonic() - began, engine_module.PUBLISH_SECONDS / 2)


class SessionTests(EngineCase):
    def test_a_session_filled_backwards_a_page_at_a_time_then_a_run_followed_live(self):
        context_id = str(uuid.uuid4())
        tasks = []
        for number in range(5):
            self.kinds['tool'].script(context_id, [[turn(number), finishing]])
            task = self.engine.send(rec.send_params(rec.message(str(uuid.uuid4()), rec.ROLE_USER,
                                                                [rec.text_part(f'Go {number}')], context_id=context_id),
                                                    {'kind': 'tool', 'name': 'echo'}))
            self.reach(task['id'], rec.COMPLETED)
            tasks.append(task['id'])
        session = SessionReader(context_id)
        changes: list = []
        before = None
        pages = 0
        while True:
            runs, before = self.db.runs.read_session(context_id, limit=2, before=before)
            changes += session.add_page(runs, before)
            pages += 1
            if before is None:
                break
        self.assertEqual(pages, 3)
        self.assertEqual([child['fields']['taskId'] for child in session.tree()['children']], tasks)
        self.assertTrue(session.root.fields['complete'])
        whole = SessionReader(context_id)
        whole.add_page(*self.db.runs.read_session(context_id))
        self.assertEqual(session.tree(), whole.tree())
        # A new run is added at the end and followed live; its changes apply to the same tree.
        gate = Gate()
        self.kinds['tool'].script(context_id, [[gate, turn(9), finishing]])
        task = self.engine.send(rec.send_params(rec.message(str(uuid.uuid4()), rec.ROLE_USER, [rec.text_part('Last')],
                                                            context_id=context_id), {'kind': 'tool', 'name': 'echo'}))
        run, added = session.add_run(task['id'], changes.extend)
        changes += added
        follower = Follower(self.engine, task['id'], reader=run).start()
        gate.open()
        self.assertEqual(follower.wait(WAIT), Follower.FINISHED)
        self.assertEqual(apply_changes([], changes), [session.tree()])
        final = SessionReader(context_id)
        final.add_page(*self.db.runs.read_session(context_id))
        self.assertEqual(session.tree(), final.tree())
        self.assertEqual(len(session.tree()['children']), 6)


class ConformanceTests(unittest.TestCase):
    """AG-UI's own conformance streams, from a checkout beside the repository; skipped when there is none."""

    def test_agui_conformance_streams(self):
        if not CONFORMANCE.exists():
            self.skipTest(f'No AG-UI checkout at {CONFORMANCE}')
        listed = [line for line in (CONFORMANCE / 'MANIFEST.txt').read_text().splitlines()
                  if line and not line.startswith('#')]
        self.assertEqual(sorted(listed), sorted(path.name for path in CONFORMANCE.glob('*.json')))
        verdicts = {'agree': 0, 'valid taken': 0, 'invalid refused': 0}
        disagree = {}
        for name in listed:
            fixture = json.loads((CONFORMANCE / name).read_text())
            reader = RunReader()
            with quiet():
                for event in fixture['stream']:
                    reader.feed(None, event)
            got = 'failed' if reader.fault else 'completed'
            expected = fixture['expect']['outcome']
            if got == expected:
                verdicts['agree'] += 1
                verdicts['valid taken' if got == 'completed' else 'invalid refused'] += 1
            else:
                disagree[name[:-5]] = (expected, got, reader.fault or '; '.join(reader.warnings))
        sys.stderr.write(f'\nAG-UI conformance: {len(listed)} streams, {verdicts}, {len(disagree)} disagree\n')
        for name, (expected, got, why) in sorted(disagree.items()):
            sys.stderr.write(f'  {name}: AG-UI expects {expected}, the reader {got}: {why}\n')
        self.assertEqual(sorted(disagree), sorted(DISAGREES))


class MeasureTests(unittest.TestCase):
    """Printed, not asserted: how long replaying a long run and a long session takes."""

    def test_replay_a_long_run_and_a_long_session(self):
        if os.environ.get('TUREEN_MEASURE') != '1':
            sys.stderr.write('\nThe measurement of the reader runs with TUREEN_MEASURE=1; not now.\n')
            return
        thread, request = str(uuid.uuid4()), {'kind': 'tool', 'name': 'echo'}

        def run_rows(stretch, size, calls_every=0, words=60):
            rows = []

            def row(event, content=None):
                rows.append({'sequence': len(rows) + 1, 'type': event['type'], 'event': event, 'content': content})
            row(ev.run_started(thread, stretch, ev.run_input(thread, stretch, 'task', request,
                                                             [ev.user_message(str(uuid.uuid4()), 'Go')])))
            made = 0
            while len(rows) < size - 1:
                message = str(uuid.uuid4())
                row(ev.text_message_start(message), 'word ' * words)
                row(ev.text_message_end(message))
                made += 1
                if calls_every and made % calls_every == 0 and len(rows) < size - 4:
                    call = str(uuid.uuid4())
                    row(ev.tool_call_start(call, 'shell', message), '{"command": "ls"}')
                    row(ev.tool_call_end(call))
                    row(ev.tool_call_result(str(uuid.uuid4()), call, 'a b c'))
            row(ev.run_finished(thread, stretch, ev.success(), [ev.token_usage('ollama', 'm', 10, 5)]))
            return rows
        rows = run_rows(str(uuid.uuid4()), 20000, calls_every=30)
        calls = sum(1 for row in rows if row['type'] == ev.TOOL_CALL_START)
        began = time.perf_counter()
        reader = RunReader('task')
        changes = reader.take() + reader.feed_rows(rows)
        took = time.perf_counter() - began
        self.assertIsNone(reader.fault)
        checked = time.perf_counter()
        for row in rows:
            schema.validate_event(row['event'])
        schema_took = time.perf_counter() - checked
        # The same run live: each message's text in 20 pieces.
        live = []
        for row in rows:
            live.append((row['sequence'], row['event']))
            if row['content']:
                kind, key = ev.CONTENT[row['type']]
                piece = row['content'][:len(row['content']) // 20 or 1]
                live += [(None, {'type': kind, key: row['event'][key], 'delta': piece})] * 20
        began = time.perf_counter()
        streamed = RunReader('task')
        fed(streamed, live)
        live_took = time.perf_counter() - began
        sessions = [{'id': str(uuid.uuid4()), 'state': rec.COMPLETED, 'events': run_rows(str(uuid.uuid4()), 4, words=40)}
                    for _n in range(2000)]
        began = time.perf_counter()
        session = SessionReader(thread)
        session.add_page(sessions, None)
        session_took = time.perf_counter() - began
        began = time.perf_counter()
        SessionReader(thread).add_page(sessions[-30:], 1)
        page_took = time.perf_counter() - began
        sys.stderr.write(
            f'\nreplay of a stored run: {len(rows)} events ({calls} tool calls), {took:.3f} s, '
            f'{len(reader.items)} items, {len(changes)} changes; the schema check of every event alone: '
            f'{schema_took:.3f} s'
            f'\nthe same run live, {len(live)} events (the text in pieces): {live_took:.3f} s'
            f'\na session of {len(sessions)} runs of 4 events: {session_took:.3f} s, '
            f'{sum(len(r.items) for r in session.runs.values())} items; its newest 30 runs: {page_took:.3f} s\n')


# The tests that cannot apply over the socket: the mark in each one's source, and why (see `engine_modes`).
EXCLUDED: dict = {}
engine_modes.over_socket(globals(), EngineCase, EXCLUDED)


if __name__ == '__main__':
    logging.basicConfig()
    unittest.main()
