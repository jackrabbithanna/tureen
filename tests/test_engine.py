"""The engine: runs started, written, followed, steered, answered, stopped and closed, through the real store and
runtime, with the scripted kind for tests. No host and no display; every wait has a deadline."""
import contextlib
import itertools
import json
import os
import random
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from gi.repository import Gio, GLib

import engine_kind as kit
import engine_modes
import walkthroughs as walks
from engine_kind import (WAIT, Deaf, Emit, EmitWithImage, Gate, Reader, normal, raises, returns, safe_point,
                         until)
from src.artifact_ids import artifact_url
from src.engine import engine as engine_module
from src.engine.engine import Engine
from src.engine.run import Streamed, Stopped
from src.engine import events as ev
from src.engine import names
from src.engine import reader as rd
from src.engine import records as rec
from src.engine.errors import (ContentTypeNotSupportedError, EngineError, InvalidParamsError, TaskGenerationMismatchError,
                               TaskNotCancelableError, TaskNotFoundError, UnsupportedOperationError, from_error)
from src.engine.feed import MainLoopReader, key_of
from src.engine.ordering import OrderViolation, StreamOrder
from src import run_store as run_store_module
from src.run_derived import derive_run
from src.run_store import RunFinished, replay
from src.runtime import Runtime
import store_reads

ROOT = Path(__file__).resolve().parents[1]
HOSTS = (('a41d', 'Local'), ('b52e', 'OpenRouter'))
TOOL = {'kind': 'tool', 'name': 'echo'}


def user(text='Go', context_id=None, message_id=None, parts=None):
    return rec.message(message_id or str(uuid.uuid4()), rec.ROLE_USER, parts or [rec.text_part(text)],
                       context_id=context_id)


def engine_threads(before=()):
    """The engine's threads alive now that were not alive at `before` (other tests' runtimes may leave theirs)."""
    return [thread.name for thread in threading.enumerate()
            if thread.name.startswith('TureenEngine') and thread not in before]


class EngineCase(unittest.TestCase):
    """A runtime over a temporary folder, with the scripted kind under every name, and the means to drive it."""

    leave_out: tuple = ()

    def setUp(self):
        self.before = set(threading.enumerate())
        temp = tempfile.TemporaryDirectory(prefix='tureen-engine-')
        self.addCleanup(temp.cleanup)
        self.folder = temp.name
        self.kinds = {kind.name: kind for kind in kit.kinds(self.leave_out)}
        self.runtime = self.open()

    def open(self):
        runtime = Runtime(self.folder, kinds=self.kinds.values()).start()
        self.addCleanup(runtime.stop)
        self.engine = runtime.engine
        self.db = runtime.context.storage.db
        for host_id, name in HOSTS:
            if self.db.hosts.get_host(host_id) is None:
                self.db.hosts.add_host(host_id, name, 'http://127.0.0.1:9', False)
        return runtime

    def restart(self):
        self.runtime.stop()
        self.runtime = self.open()
        return self.runtime

    def start(self, stretches, record=None, text='Go', context_id=None, kind=None, parts=None):
        """Start a run of the scripted kind in a new session; returns the task."""
        context_id = context_id or str(uuid.uuid4())
        record = record or TOOL
        self.kinds[kind or record['kind']].script(context_id, stretches)
        return self.engine.send(rec.send_params(user(text, context_id, parts=parts), record))

    def task(self, task_id):
        return self.engine.get_task({'id': task_id})

    def state(self, task_id):
        return self.task(task_id)['status']['state']

    def reach(self, task_id, *states):
        return until(lambda: self.state(task_id) in states and self.task(task_id),
                     message=f'The run did not reach {states}; it is {self.state(task_id)}')

    def stored(self, task_id):
        return [(row['sequence'], row['event']) for row in self.db.runs.read_events(task_id)]

    def types(self, task_id):
        return [event['type'] for _s, event in self.stored(task_id)]

    def changes(self, task_id):
        return [item for _g, _a, item in self.db.runs.read_changes(task_id)]

    def assertWellFormed(self, task_id):
        """The log passes the schema and the writer's rules from its first event, and ends a stretch."""
        row = self.db.runs.get_run(task_id)
        stretches, messages = self.db.runs.used_ids(row['session_id'], except_run=task_id)
        order = StreamOrder(row['session_id'], stretches, messages)
        events = [event for _s, event in self.stored(task_id)]
        order.check_all(events)
        if events:
            self.assertIn(events[-1]['type'], (ev.RUN_FINISHED, ev.RUN_ERROR))
        numbers = [sequence for sequence, _e in self.stored(task_id)]
        self.assertEqual(numbers, list(range(1, len(numbers) + 1)))
        return events


def play(case, walk, gates=None, between_sends=None):
    """Play a walk through the engine: start it, answer it as the walk does, follow it from the start.

    Returns the task id and a reader that joined before the kind wrote anything.
    """
    swap: dict = {}
    script = kit.script_from(walk, gates={**(gates or {}), (0, 0): (first := Gate())}, swap=swap)
    if walk.name.startswith('4.'):
        for actions in script:
            for index, action in enumerate(actions):
                if isinstance(action, Emit) and 'tureen:artifact/' in json.dumps(action.event):
                    actions[index] = EmitWithImage(action.event, swap)
    start = walk.sent[0]
    case.kinds[walk.request['kind']].script(walk.thread_id, script)
    task = case.engine.send(start)
    first.wait_reached()
    reader = Reader(case.engine, task['id'])
    first.open()
    for index, params in enumerate(kit.sends(walk, task['id'])):
        # Walk 7's second answer is the notification's, sent against the generation the window's moved past.
        refused = index > 0 and walk.name.startswith('7.')
        if refused:
            # Refused for its generation while the last stretch still works, and for the task's state once it
            # has finished: which one depends on how fast the stretch was, and both are the right refusal.
            with case.assertRaises((TaskGenerationMismatchError, UnsupportedOperationError)):
                case.engine.send(params)
            continue
        case.reach(task['id'], *rec.WAITING)
        if between_sends:
            between_sends(index, task['id'])
        case.engine.send(answering(case, task['id'], params))
    case.reach(task['id'], *rec.TERMINAL)
    reader.wait()
    return task['id'], reader


def answering(case, task_id, params):
    """An answer as a client sends it: naming the interrupts the run asked, which the walk names as it wrote them."""
    asked = case.stored(task_id)[-1][1]['outcome'].get('interrupts', [])
    for part in params['message']['parts']:
        if part.get('mediaType') == rec.RESUME:
            for entry, item in zip(part['data'], asked):
                entry['interruptId'] = item['id']
    return params


class WalkThroughTests(EngineCase):
    """Every walk-through's sequence, played through the engine, is the walk's: events, log, replay, rows, changes."""

    def check_walk(self, walk, task_id, reader):
        self.assertEqual(normal(reader.events()), normal(walk.events), walk.name)
        events = self.assertWellFormed(task_id)
        for event in events:
            self.assertNotIn(None, event.values())
        self.assertEqual(normal(self.stored(task_id)), normal(walk.stored_events()))
        rows = self.db.runs.read_events(task_id)
        replayed = replay(rows)
        self.assertEqual(normal([e for s, e in replayed if s is not None]),
                         normal([e for s, e in walk.events if s is not None]))
        self.assertEqual(normal(kit.texts_of(replayed)), normal(kit.texts_of(walk.events)))
        self.assertEqual(normal(self.changes(task_id)), normal(walk.changes))
        self.assertEqual(normal(reader.texts), normal(kit.texts_of(walk.events)))
        # The derived rows are what the walk's own log derives.
        texts = kit.texts_of(walk.events)
        joined = []
        for sequence, event in walk.stored_events():
            content = None
            if event['type'] in ev.CONTENT:
                content = texts.get((event['type'], key_of(event)))
            joined.append((event['type'], event, content))
        derived = derive_run(walk.task_id, walk.request, joined, 0, [])
        expected = [(m.role, m.name, m.content, m.tool_calls, m.tool_call_id) for m in derived.messages]
        found = [(m['role'], m['name'], m['content'], m['tool_calls'], m['tool_call_id'])
                 for m in self.db.runs.context_messages(walk.thread_id)]
        self.assertEqual(normal(found), normal(expected), walk.name)

    def test_every_walk_played_through_the_engine_is_the_walk(self):
        pause_gate = Gate()

        def pause_when_asked(walk):
            return {(0, 1): pause_gate} if walk.name.startswith('6.') else None

        for walk in walks.all_walks(artifact_url):
            if walk.name.startswith(('8.', '9.')):
                continue
            with self.subTest(walk=walk.name):
                walk = kit.fresh(walk)
                if walk.name.startswith('6.'):
                    pause_gate = Gate()
                    threading.Thread(target=self._pause_at, args=(pause_gate, walk), daemon=True).start()
                task_id, reader = play(self, walk, gates=pause_when_asked(walk))
                self.check_walk(walk, task_id, reader)

    def _pause_at(self, gate, walk):
        gate.wait_reached()
        task = self.engine.list_tasks({'contextId': walk.thread_id})['tasks'][0]
        self.engine.pause({'taskId': task['id']})
        gate.open()


class LateJoinerTests(EngineCase):
    """Walk-through 8: readers from the start, mid-message, after the end, and one dropped that rejoins by number."""

    def test_every_reader_ends_with_the_same_events_and_text(self):
        whole = kit.fresh(walks.chat_turn())
        late = walks.late_joiner()
        midway = Gate()
        # The walk's reply is three pieces; the gate holds it after the first two.
        script = kit.script_from(whole)
        pieces = [i for i, a in enumerate(script[0]) if isinstance(a, Emit) and a.event['type'] == ev.TEXT_MESSAGE_CONTENT]
        script[0].insert(pieces[2], midway)
        script[0].insert(0, first := Gate())
        self.kinds['chat'].script(whole.thread_id, script)
        task = self.engine.send(whole.sent[0])
        first.wait_reached()
        from_start = Reader(self.engine, task['id'])
        first.open()
        midway.wait_reached()
        joined = Reader(self.engine, task['id'])
        held = Gate()
        self.engine.queue_limit = 2
        dropped = Reader(self.engine, task['id'], block=held)
        self.engine.queue_limit = engine_module.QUEUE_LIMIT
        held.wait_reached()
        midway.open()
        self.reach(task['id'], rec.COMPLETED)
        held.open()
        dropped.wait('slow')
        self.assertLess(len(dropped.stored), len(whole.stored_events()))
        dropped.rejoin().wait()
        after_end = Reader(self.engine, task['id']).wait()
        for reader in (from_start, joined):
            reader.wait()
        self.assertEqual(normal(from_start.events()), normal(whole.events))
        # The late joiner: the stored events up to the message's start, the text so far once, then live.
        upto = [item for item in joined.events()][:len(late.events)]
        self.assertEqual(normal(upto), normal(late.events))
        stored = self.stored(task['id'])
        for reader in (from_start, joined, dropped, after_end):
            self.assertEqual(reader.stored, stored)
            self.assertEqual(reader.texts, kit.texts_of(whole.events))
        for reader in (from_start, joined, after_end):
            self.assertEqual(kit.between(reader.events()), kit.between(whole.events))
        # Joined after the message's start: the same two lines after it.
        start = next(s for s, e in stored if e['type'] == ev.TEXT_MESSAGE_START)
        again = Reader(self.engine, task['id'], after=start).wait()
        message_id = stored[start - 1][1]['messageId']
        self.assertEqual(again.events(), [(None, ev.text_message_content(message_id, 'Sunlight is scattered by the air.'))]
                         + [(s, e) for s, e in stored if s > start])



def asking(*interrupts):
    """An action that ends the stretch with interrupts made by the context: (reason, message[, call]) each."""
    return returns(lambda context: context.ask([context.interrupt(*item) for item in interrupts]))


def finishing(context):
    return context.finish()


def answer(task_id, entries, generation=None, message_id=None):
    return rec.send_params(rec.resume_message(message_id or str(uuid.uuid4()), task_id, entries),
                           if_generation_match=generation)


CRASH = """
import sys, threading, uuid
sys.path[:0] = [sys.argv[1], sys.argv[1] + '/tests']
import engine_kind as kit
from src.engine import events as ev
from src.engine import records as rec
from src.runtime import Runtime

kind = kit.ScriptedKind('tool')

def write(context):
    context.emit(ev.text_message_start('m-crash'))
    context.emit(ev.text_message_content('m-crash', 'Half a'))
    context.emit(ev.tool_call_start('c-crash', 'echo', 'm-crash'))
    print('working', flush=True)

import runner_home
runner_home.skills_of_a_child()
runtime = Runtime(sys.argv[2], kinds=[kind]).start()
context_id = str(uuid.uuid4())
kind.script(context_id, [[write, kit.Gate()]])
message = rec.message(str(uuid.uuid4()), rec.ROLE_USER, [rec.text_part('Go')], context_id=context_id)
task = runtime.engine.send(rec.send_params(message, {'kind': 'tool', 'name': 'echo'}))
print(task['id'], flush=True)
threading.Event().wait(60)
"""


class RestartTests(EngineCase):
    """Walk-through 9: the daemon restarts while a run waits, and when one was working."""

    def test_a_run_waiting_when_the_daemon_stops_is_answered_after_it_starts_again(self):
        walk = kit.fresh(walks.restart_while_waiting())
        self.kinds['agent'].script(walk.thread_id, kit.script_from(walk))
        task_id = self.engine.send(walk.sent[0])['id']
        self.reach(task_id, rec.AUTH_REQUIRED)
        early = Reader(self.engine, task_id)
        until(lambda: len(early.stored) == 7)
        self.restart()
        early.wait('stopped')
        seen = self.task(task_id)
        for key in ('createdAt', 'updatedAt'):
            del seen[key]
        self.assertEqual(normal(seen), normal(walk.task_seen))
        reader = Reader(self.engine, task_id, after=7)
        time.sleep(0.05)
        self.assertEqual(reader.items, [])  # nothing yet; the stream is open
        self.assertFalse(reader.closed.is_set())
        self.engine.send(answering(self, task_id, kit.sends(walk, task_id)[0]))
        self.reach(task_id, rec.COMPLETED)
        reader.wait()
        self.assertEqual(normal(reader.events()), normal(walk.after(7)))
        self.assertEqual(normal(self.changes(task_id)), normal(walk.changes))
        self.assertEqual(normal(self.stored(task_id)), normal(walk.stored_events()))
        self.assertWellFormed(task_id)

    def test_an_interrupt_expires_after_a_restart_too(self):
        self.db.settings.set('approval.wait_seconds', 1)
        resumed = []
        task_id = self.start([[asking((ev.QUESTION, 'Which one?'))],
                              [lambda context: resumed.append(context.resume), finishing]])['id']
        self.reach(task_id, rec.INPUT_REQUIRED)
        asked = self.stored(task_id)[-1][1]['outcome']['interrupts'][0]
        self.assertIn('expiresAt', asked)
        self.restart()
        self.reach(task_id, rec.COMPLETED)
        self.assertEqual(resumed, [[ev.resume_entry(asked['id'], ev.CANCELLED)]])
        self.assertWellFormed(task_id)

    def test_a_run_working_when_the_daemon_dies_is_closed_as_failed_by_the_restart(self):
        temp = tempfile.TemporaryDirectory(prefix='tureen-crash-')
        self.addCleanup(temp.cleanup)
        errors = open(Path(temp.name) / 'errors.txt', 'w+')
        self.addCleanup(errors.close)
        process = subprocess.Popen([sys.executable, '-c', CRASH, str(ROOT), temp.name], cwd=ROOT,
                                   stdout=subprocess.PIPE, stderr=errors, text=True)
        guard = threading.Timer(60, process.kill)
        guard.start()
        try:
            said = set()
            for line in process.stdout:  # the migration says what it does on the way
                said.add(line.strip())
                if 'working' in said and any(kit.UUID.fullmatch(item) for item in said):
                    break
            errors.seek(0)
            self.assertIn('working', said, errors.read())
            task_id = next(item for item in said if kit.UUID.fullmatch(item))
        finally:
            process.kill()
            process.wait(10)
            guard.cancel()
            process.stdout.close()
        runtime = Runtime(temp.name, kinds=[kit.ScriptedKind('tool')]).start()
        self.addCleanup(runtime.stop)
        db = runtime.context.storage.db
        task = runtime.engine.get_task({'id': task_id})
        self.assertEqual(task['status']['state'], rec.FAILED)
        events = [row['event'] for row in db.runs.read_events(task_id)]
        StreamOrder(task['contextId']).check_all(events)
        self.assertEqual([e['type'] for e in events], [ev.RUN_STARTED, ev.TEXT_MESSAGE_START, ev.TOOL_CALL_START,
                                                       ev.TOOL_CALL_END, ev.TOOL_CALL_RESULT, ev.RUN_ERROR])
        self.assertEqual(events[-1]['code'], 'interrupted')


class StartTests(EngineCase):
    def raw_params(self, record, message=None):
        return {'message': message or user(), 'configuration': {'returnImmediately': True},
                'metadata': {rec.EXT: record}}

    def runs(self):
        return self.db.runs.list_runs()[1]

    def test_a_malformed_record_is_refused_and_no_task_is_made(self):
        for record in ({'kind': 'tool'}, {'kind': 'tool', 'name': 'echo', 'colour': 'blue'},
                       {'kind': 'tool', 'name': 'echo', 'settings': {}}, {'kind': 'nothing'}):
            with self.subTest(record=record), self.assertRaises(InvalidParamsError):
                self.engine.send(self.raw_params(record))
        with self.assertRaises(InvalidParamsError):
            self.engine.send({'message': user()})
        self.assertEqual(self.runs(), 0)

    def test_a_message_id_already_used_is_refused(self):
        message_id = str(uuid.uuid4())
        self.kinds['tool'].script(context := str(uuid.uuid4()), [[finishing]])
        task = self.engine.send(rec.send_params(user(context_id=context, message_id=message_id), TOOL))
        self.reach(task['id'], rec.COMPLETED)
        with self.assertRaises(InvalidParamsError):
            self.engine.send(rec.send_params(user(message_id=message_id), TOOL))
        self.assertEqual(self.runs(), 1)

    def test_a_busy_session_is_refused_and_no_task_is_made(self):
        gate = Gate()
        context = str(uuid.uuid4())
        first = self.start([[gate]], context_id=context)
        gate.wait_reached()
        with self.assertRaises(UnsupportedOperationError) as raised:
            self.engine.send(rec.send_params(user(context_id=context), TOOL))
        self.assertEqual(raised.exception.code, -32004)
        self.assertEqual(self.engine.list_tasks({'contextId': context})['totalSize'], 1)
        gate.open()
        self.reach(first['id'], rec.COMPLETED)

    def test_a_request_that_is_well_formed_but_not_allowed_makes_a_rejected_task(self):
        notices = []
        self.engine.listen(notices.append)
        for record, said in ((rec.request_record('chat', target=rec.target('nowhere', 'm')), 'This model is not allowed.'),
                             ({**TOOL, 'overrides': {'approval.wait_seconds': 5}}, None)):
            with self.subTest(record=record):
                task = self.engine.send(rec.send_params(user(), record))
                self.assertEqual(task['status']['state'], rec.REJECTED)
                self.assertEqual(task['generation'], '3')
                message = task['status']['message']['parts'][0]['text']
                if said:
                    self.assertEqual(message, said)
                self.assertEqual(self.stored(task['id']), [])
                self.assertEqual(self.reach(task['id'], rec.REJECTED)['id'], task['id'])
        until(lambda: len(notices) == 4)
        self.assertEqual(set(notices[0]), {'contextId', 'taskId'})

    def test_settings_are_resolved_into_the_record_and_kept_when_they_change(self):
        seen = []
        task_id = self.start([[lambda c: seen.append(dict(c.settings)), asking((ev.QUESTION, 'More?'))],
                              [lambda c: seen.append(dict(c.settings)), finishing]])['id']
        self.reach(task_id, rec.INPUT_REQUIRED)
        self.db.settings.set('limits.max_turns', 7)
        asked = self.stored(task_id)[-1][1]['outcome']['interrupts']
        self.engine.send(answer(task_id, [ev.resume_entry(asked[0]['id'])]))
        self.reach(task_id, rec.COMPLETED)
        self.assertEqual([values['limits.max_turns'] for values in seen], [None, None])  # no limit, the default (WP-410)
        kept = self.db.runs.get_run(task_id)['request']['settings']
        self.assertEqual(kept['limits.max_turns'], {'value': None, 'layer': 'default'})
        _task, echoed = ev.read_forwarded(self.stored(task_id)[0][1]['input'])
        self.assertEqual(echoed['settings'], kept)
        self.assertEqual(self.db.settings.resolve('limits.max_turns', 'tab').value, 7)

    def test_raw_parts_are_stored_as_artifacts_and_echoed_as_urls(self):
        picture = b'\x89PNG\r\n\x1a\n' + b'a picture'
        parts = [rec.text_part('What is this?'), rec.raw_part(picture, 'image/png', 'photo.png')]
        task_id = self.start([[finishing]], parts=parts)['id']
        self.reach(task_id, rec.COMPLETED)
        taken = next(item['messageUpdate']['message'] for item in self.changes(task_id) if 'messageUpdate' in item)
        url = taken['parts'][1]['url']
        self.assertEqual({k: v for k, v in taken['parts'][1].items() if k != 'url'},
                         {'mediaType': 'image/png', 'filename': 'photo.png'})
        artifact_id = url.removeprefix('tureen:artifact/')
        self.assertEqual(self.db.artifacts.get(artifact_id)['run_id'], task_id)
        self.assertEqual(self.db.artifacts.read(artifact_id), picture)
        given = self.stored(task_id)[0][1]['input']['messages'][0]['content']
        self.assertEqual(given[1]['source'], {'type': 'url', 'value': url, 'mimeType': 'image/png'})
        everything = json.dumps([self.stored(task_id), self.changes(task_id)])
        self.assertNotIn('"raw"', everything)

    def test_a_message_may_name_an_artifact_it_attached_and_the_run_takes_it(self):
        picture = b'\x89PNG\r\n\x1a\n' + b'attached first'
        # Stored before the message, by no run: as a draft's image is.
        artifact_id = self.db.artifacts.store(picture, 'image/png')['id']
        url = 'tureen:artifact/' + artifact_id
        task = self.start([[finishing]], parts=[rec.text_part('See this.'), rec.url_part(url, 'image/png')])
        self.reach(task['id'], rec.COMPLETED)
        row = self.db.artifacts.get(artifact_id)
        self.assertEqual((row['run_id'], row['session_id']), (task['id'], task['contextId']))
        given = self.stored(task['id'])[0][1]['input']['messages'][0]['content']
        self.assertEqual(given[1]['source'], {'type': 'url', 'value': url, 'mimeType': 'image/png'})
        # The session's next run may name it again, and it stays the first run's.
        again = self.start([[finishing]], context_id=task['contextId'], parts=[rec.url_part(url, 'image/png')])
        self.reach(again['id'], rec.COMPLETED)
        self.assertEqual(self.db.artifacts.get(artifact_id)['run_id'], task['id'])
        # Another session's artifact, or one there is none of, is refused, and no run is made.
        runs = self.db.runs.list_runs()[1]
        for named in (url, 'tureen:artifact/' + str(uuid.uuid4())):
            with self.subTest(named=named), self.assertRaises(InvalidParamsError):
                self.engine.send(rec.send_params(user(parts=[rec.url_part(named, 'image/png')]), TOOL))
        self.assertEqual(self.db.runs.list_runs()[1], runs)


class DraftAndArtifactTests(EngineCase):
    """A send names the draft it was written in, and the artifacts it attaches; the engine checks both."""

    def draft(self, draft_id='draft', revision=2, files=((b'\x89PNG\r\n\x1a\n drafted', 'image/png'),), session=None):
        store_reads.keep_draft(self.db.runs, dict(id=draft_id, mode='decision', session_id=session, text='Written', settings={},
                                     targets=[], revision=revision), list(files))
        return store_reads.draft_with_files(self.db.runs, draft_id)

    def send(self, parts, draft=None, context_id=None, stretches=((finishing,),)):
        context_id = context_id or str(uuid.uuid4())
        self.kinds['tool'].script(context_id, [list(s) for s in stretches])
        message = rec.message(str(uuid.uuid4()), rec.ROLE_USER, parts, context_id=context_id,
                              metadata=rec.draft_metadata(*draft) if draft else None)
        return self.engine.send(rec.send_params(message, TOOL))

    def test_the_run_consumes_its_draft_and_takes_its_artifacts_and_the_log_keeps_no_draft(self):
        held, = self.draft()['files']
        url = 'tureen:artifact/' + held['id']
        task = self.send([rec.text_part('See.'), rec.url_part(url, 'image/png')], draft=('draft', 2))
        self.reach(task['id'], rec.COMPLETED)
        self.assertIsNone(store_reads.draft_with_files(self.db.runs, 'draft'))
        self.assertEqual(self.db.artifacts.get(held['id'])['run_id'], task['id'])
        stored = json.dumps([self.stored(task['id']), self.changes(task['id'])])
        self.assertNotIn('"draft"', stored)  # the draft is consumed, not recorded
        # A draft id there is none of is ignored.
        again = self.send([rec.text_part('Again.')], draft=('no-such-draft', 1))
        self.assertEqual(self.reach(again['id'], rec.COMPLETED)['status']['state'], rec.COMPLETED)
        # A malformed one is refused, and nothing is made.
        runs = self.db.runs.list_runs()[1]
        for broken in ({'id': 'd'}, {'id': '', 'revision': 1}, {'id': 'd', 'revision': -1}, {'id': 'd', 'revision': True},
                       'draft'):
            message = rec.message(str(uuid.uuid4()), rec.ROLE_USER, [rec.text_part('x')],
                                  metadata={rec.EXT: {'draft': broken}})
            with self.subTest(broken=broken), self.assertRaises(InvalidParamsError):
                self.engine.send(rec.send_params(message, TOOL))
        self.assertEqual(self.db.runs.list_runs()[1], runs)

    def test_a_draft_saved_again_while_its_send_was_on_the_way_stays_without_what_the_run_took(self):
        held, kept = self.draft(files=((b'one', 'image/png'), (b'two', 'image/png')))['files']
        self.draft(revision=3, files=((b'one', 'image/png'), (b'two', 'image/png')))  # edits saved since
        task = self.send([rec.url_part('tureen:artifact/' + held['id'], 'image/png')], draft=('draft', 2))
        self.reach(task['id'], rec.COMPLETED)
        draft = store_reads.draft_with_files(self.db.runs, 'draft')
        self.assertEqual((draft['revision'], [f['id'] for f in draft['files']]), (3, [kept['id']]))
        self.assertEqual(self.db.artifacts.get(held['id'])['run_id'], task['id'])

    def test_artifacts_another_session_or_another_draft_holds_are_refused_and_no_bytes_are_left(self):
        session = str(uuid.uuid4())
        self.db.runs.create_session(session, 'tool', 'Theirs', at=1.0)
        theirs = self.db.artifacts.store(b'theirs', 'image/png', session_id=session)['id']
        drafted, = self.draft('other')['files']
        picture = rec.raw_part(b'\x89PNG\r\n\x1a\n' + b'would be written', 'image/png', 'photo.png')
        folder = Path(self.folder) / 'artifacts'
        before = sorted(path.name for path in folder.rglob('*') if path.is_file())
        for named, draft in ((theirs, None), (drafted['id'], None), (drafted['id'], ('draft', 1))):
            with self.subTest(named=named, draft=draft), self.assertRaises(InvalidParamsError):
                self.send([picture, rec.url_part('tureen:artifact/' + named, 'image/png')], draft=draft)
        self.assertEqual(sorted(path.name for path in folder.rglob('*') if path.is_file()), before)
        # Named in its own draft's send, it is taken.
        task = self.send([rec.url_part('tureen:artifact/' + drafted['id'], 'image/png')], draft=('other', 2))
        self.reach(task['id'], rec.COMPLETED)
        self.assertEqual(self.db.artifacts.get(drafted['id'])['run_id'], task['id'])

    def test_a_kind_reads_what_its_run_was_given_and_nothing_else(self):
        picture = b'\x89PNG\r\n\x1a\n read by the kind'
        given = self.db.artifacts.store(picture, 'image/png')['id']
        other = self.db.artifacts.store(b'not given', 'image/png')['id']
        read = []
        def reading(context):
            read.append(context.read_artifact(given))
            try:
                context.read_artifact(other)
            except KeyError:
                read.append('refused')
        task = self.send([rec.url_part('tureen:artifact/' + given, 'image/png')], stretches=[[reading, finishing]])
        self.reach(task['id'], rec.COMPLETED)
        self.assertEqual(read, [(picture, 'image/png'), 'refused'])

    def test_a_kind_reads_what_an_earlier_run_of_its_session_was_given_or_made(self):
        """WP-34: a chat sends an earlier turn's images again; a run reads its own session's artifacts only."""
        picture = b'\x89PNG\r\n\x1a\n given to the first'
        given = self.db.artifacts.store(picture, 'image/png')['id']
        first = self.send([rec.url_part('tureen:artifact/' + given, 'image/png')])
        self.reach(first['id'], rec.COMPLETED)
        made = self.db.artifacts.store(b'\x89PNG\r\n\x1a\n in another session', 'image/png')['id']
        other = self.send([rec.url_part('tureen:artifact/' + made, 'image/png')])
        self.reach(other['id'], rec.COMPLETED)
        read = []
        def reading(context):
            read.append(context.read_artifact(given))
            for refused in (made, str(uuid.uuid4())):
                try:
                    context.read_artifact(refused)
                except KeyError:
                    read.append('refused')
        later = self.send([rec.text_part('Again')], context_id=first['contextId'], stretches=[[reading, finishing]])
        self.reach(later['id'], rec.COMPLETED)
        self.assertEqual(read, [(picture, 'image/png'), 'refused', 'refused'])

    def test_a_kind_learns_the_handle_each_artifact_it_stored_was_given(self):
        handles = []
        def making(kinds):
            def make(context):
                files = [context.write_artifact(b'\x89PNG\r\n\x1a\n' + str(n).encode(), 'image/png', kind)
                         for n, kind in enumerate(kinds)]
                call = context.tool_call('make', {})
                context.emit(ev.tool_call_result(context.new_id(), call, [
                    ev.media_part('image', context.artifact_url(file), 'image/png') for file in files]), files)
                handles.append([context.handle(file.id) for file in files])
                try:
                    context.handle(self.db.artifacts.store(b'not the run\'s', 'image/png')['id'])
                except KeyError:
                    handles.append('refused')
            return make
        task = self.send([rec.text_part('Make two')], stretches=[[making(['image', None, 'image']), finishing]])
        self.reach(task['id'], rec.COMPLETED)
        # Numbered in the session: the next run's go on from the first's.
        again = self.send([rec.text_part('One more')], context_id=task['contextId'],
                          stretches=[[making(['image']), finishing]])
        self.reach(again['id'], rec.COMPLETED)
        self.assertEqual(handles, [['image#1', None, 'image#2'], 'refused', ['image#3'], 'refused'])

    def test_a_kind_titles_the_session_it_starts_and_the_engine_titles_it_otherwise(self):
        kind = self.kinds['tool']
        with patch.object(kind, 'title', lambda record, message: 'Named by the kind', create=True):
            task = self.send([rec.text_part('First line\nsecond')])
        self.assertEqual(self.db.runs.get_session(task['contextId'])['title'], 'Named by the kind')
        task = self.send([rec.text_part('First line\nsecond')])
        self.assertEqual(self.db.runs.get_session(task['contextId'])['title'], 'First line')
        def broken(record, message):
            raise RuntimeError('The kind cannot title it (a test)')
        with patch.object(kind, 'title', broken, create=True), self.assertLogs(engine_module.log, 'ERROR'):
            task = self.send([rec.text_part('Fallback')])
        self.assertEqual(self.db.runs.get_session(task['contextId'])['title'], 'Fallback')

    def test_the_stored_reads_go_through_the_engine(self):
        task = self.send([rec.text_part('Read me')])
        self.reach(task['id'], rec.COMPLETED)
        session = self.engine.get_session({'contextId': task['contextId']})
        self.assertEqual((session['contextId'], session['title']), (task['contextId'], 'Read me'))
        self.assertIsNone(self.engine.get_session({'contextId': str(uuid.uuid4())}))
        read = self.engine.read_session({'contextId': task['contextId'], 'limit': 5})
        self.assertEqual(read, dict(zip(('runs', 'before'), self.db.runs.read_session(task['contextId'], 5))))
        self.assertEqual(self.engine.read_events({'taskId': task['id'], 'after': 1}),
                         self.db.runs.read_events(task['id'], 1))
        self.assertEqual(self.engine.get_run({'taskId': task['id']})['ordinal'], 1)
        with self.assertRaises(InvalidParamsError):
            self.engine.read_session({'contextId': task['contextId'], 'limit': 'many'})


class DeleteSessionTests(EngineCase):
    """`sessions/delete`: the session's runs are stopped, then it goes with everything under it."""

    def follow(self, task_id):
        reasons = []
        self.engine.subscribe_events({'taskId': task_id}, lambda item: None,
                                     lambda record: reasons.append(record['reason']))
        return reasons

    def gone(self, session, task_id):
        self.assertIsNone(self.db.runs.get_session(session))
        self.assertIsNone(self.db.runs.get_run(task_id))
        self.assertEqual(self.db.runs.context_messages(session), [])
        with self.assertRaises(TaskNotFoundError):
            self.engine.get_task({'id': task_id})

    def test_a_working_run_is_cancelled_its_streams_end_and_listeners_are_told(self):
        gate = Gate()
        stopped = []
        gate_hook = gate.__call__
        def held(context):
            gate_hook(context)
            stopped.append(context.stopping)
        task = self.start([[held, finishing]])
        gate.wait_reached()
        picture = self.db.artifacts.store(b'kept by a draft', 'image/png', session_id=task['contextId'])['id']
        told = []
        self.engine.listen(told.append)
        reasons = self.follow(task['id'])
        with self.assertNoLogs(engine_module.log, 'WARNING'):
            self.assertEqual(self.engine.delete_session({'contextId': task['contextId']}), {'deleted': True})
            until(lambda: reasons and stopped and self.engine.idle)
        # Cancelled first, its stream ends as a finished run's does.
        self.assertEqual((reasons, stopped), (['finished'], [True]))
        self.gone(task['contextId'], task['id'])
        self.assertIsNone(self.db.artifacts.get(picture))
        until(lambda: {'contextId': task['contextId'], 'taskId': task['id']} in [
            {k: v for k, v in item.items() if k in ('contextId', 'taskId')} for item in told])
        # No run starts in it again, and a second delete finds nothing.
        with self.assertRaises(UnsupportedOperationError):
            self.start([[finishing]], context_id=task['contextId'])
        self.assertEqual(self.engine.delete_session({'contextId': task['contextId']}), {'deleted': False})

    def test_a_waiting_run_is_cancelled_and_deleted(self):
        task = self.start([[asking((ev.QUESTION, 'Which?'))], [finishing]])
        self.reach(task['id'], rec.INPUT_REQUIRED)
        reasons = self.follow(task['id'])
        self.assertEqual(self.engine.delete_session({'contextId': task['contextId']}), {'deleted': True})
        until(lambda: reasons)
        self.assertEqual(reasons, ['finished'])
        self.gone(task['contextId'], task['id'])

    def test_a_kind_that_takes_no_notice_writes_nothing_after_and_nothing_is_logged(self):
        deaf, wrote = Deaf(), []
        def late(context):
            try:
                context.emit(ev.text_message_start(str(uuid.uuid4())))
            except kit_stopped():
                wrote.append('dropped')
                raise
        task = self.start([[deaf, late, finishing]])
        deaf.wait_reached()
        # A run the delete could not stop: its writes come after its rows are gone.
        with patch.object(engine_module._Run, 'halt', lambda run: None), \
                patch.object(engine_module._Run, 'cancel', lambda run, *args, **kwargs: 'cancelled'):
            self.engine.delete_session({'contextId': task['contextId']}, deadline=0.5)
        with self.assertNoLogs(engine_module.log, 'WARNING'):
            deaf.open()
            until(lambda: wrote and self.engine.idle)
        self.assertEqual(wrote, ['dropped'])
        self.gone(task['contextId'], task['id'])
        # One not stopped in time is halted, and dropped the same way.
        deaf = Deaf()
        task = self.start([[deaf, late, finishing]])
        deaf.wait_reached()
        with patch.object(engine_module._Run, 'cancel', lambda run, *args, **kwargs: 'late'), \
                self.assertLogs(engine_module.log, 'WARNING'):
            self.engine.delete_session({'contextId': task['contextId']}, deadline=0.1)
        with self.assertNoLogs(engine_module.log, 'WARNING'):
            deaf.open()
            until(lambda: len(wrote) == 2 and self.engine.idle)
        self.gone(task['contextId'], task['id'])

    def test_a_delete_asked_for_as_the_engine_stops_is_not_lost(self):
        done = self.start([[finishing]])
        self.reach(done['id'], rec.COMPLETED)
        waiting = self.start([[asking((ev.QUESTION, 'Which?'))], [finishing]])
        self.reach(waiting['id'], rec.INPUT_REQUIRED)
        self.engine.stop()
        for task in (done, waiting):
            self.assertEqual(self.engine.delete_session({'contextId': task['contextId']}), {'deleted': True})
            self.assertIsNone(self.db.runs.get_session(task['contextId']))
            self.assertIsNone(self.db.runs.get_run(task['id']))

    def test_a_finished_session_is_deleted_with_its_drafts(self):
        task = self.start([[finishing]])
        self.reach(task['id'], rec.COMPLETED)
        store_reads.keep_draft(self.db.runs, dict(id='next', mode='tool', session_id=task['contextId'], text='Next', settings={},
                                     targets=[], revision=1), [(b'drafted', 'image/png')])
        held, = store_reads.draft_with_files(self.db.runs, 'next')['files']
        self.assertEqual(self.engine.delete_session({'contextId': task['contextId']}), {'deleted': True})
        self.gone(task['contextId'], task['id'])
        self.assertIsNone(store_reads.draft_with_files(self.db.runs, 'next'))
        self.assertIsNone(self.db.artifacts.get(held['id']))


    def test_a_session_that_could_not_be_deleted_takes_the_next_message(self):
        def run(sql):
            with self.db._get_conn() as conn:
                conn.execute(sql)
                conn.commit()

        def one(context):
            with self.assertRaises((EngineError, sqlite3.Error)):
                self.engine.delete_session({'contextId': context})

        def every(_context):
            with self.assertLogs('src.engine.sessions', 'ERROR'):
                self.assertEqual(self.engine.delete_all_sessions(), {'deleted': 0})
        for deletes in (one, every):
            with self.subTest(deletes=deletes.__name__):
                gate, context = Gate(), str(uuid.uuid4())
                self.addCleanup(gate.open)
                self.db.runs.create_session(context, 'agent', 'One of the history')
                task = self.start([[gate, finishing]], context_id=context)
                gate.wait_reached()
                run("CREATE TRIGGER full BEFORE DELETE ON sessions BEGIN SELECT RAISE(ABORT, 'The disk is full (a test)'); END")
                deletes(context)
                run('DROP TRIGGER full')
                self.reach(task['id'], rec.CANCELED)
                self.reach(self.start([[finishing]], context_id=context)['id'], rec.COMPLETED)
                self.assertTrue(self.engine.delete_session({'contextId': context})['deleted'])
                with self.assertRaises(UnsupportedOperationError):
                    self.start([[finishing]], context_id=context)  # gone for good, now that it is


class UnregisteredKindTests(EngineCase):
    leave_out = ('recipe',)

    def test_a_kind_nobody_registered_is_refused_and_no_task_is_made(self):
        with self.assertRaises(InvalidParamsError):
            self.engine.send(rec.send_params(user(), rec.request_record('recipe', recipe_name='weekly')))
        self.assertEqual(self.db.runs.list_runs()[1], 0)
        with self.assertRaises(ValueError):
            self.engine.register(kit.ScriptedKind('nothing'))


class SteerTests(EngineCase):
    def steer(self, task_id, text='And one more thing', generation=None, message_id=None, parts=None):
        message = rec.message(message_id or str(uuid.uuid4()), rec.ROLE_USER, parts or [rec.text_part(text)],
                              task_id=task_id)
        return self.engine.send(rec.send_params(message, if_generation_match=generation)), message

    def test_a_message_raises_the_generation_on_arrival_and_is_logged_where_it_is_taken(self):
        gate = Gate()
        taken = []
        task_id = self.start([[gate, lambda c: taken.extend(c.steering()), finishing]])['id']
        gate.wait_reached()
        before = int(self.task(task_id)['generation'])
        task, message = self.steer(task_id, generation=before)
        self.assertEqual(int(task['generation']), before + 1)
        self.assertEqual(self.changes(task_id)[before]['messageUpdate']['message'], message)
        self.assertEqual(self.types(task_id), [ev.RUN_STARTED])
        gate.open()
        self.reach(task_id, rec.COMPLETED)
        self.assertEqual(taken, [message])
        events = self.assertWellFormed(task_id)
        self.assertEqual([e['type'] for e in events],
                         [ev.RUN_STARTED, ev.TEXT_MESSAGE_START, ev.TEXT_MESSAGE_END, ev.RUN_FINISHED])
        self.assertEqual((events[1]['messageId'], events[1]['role']), (message['messageId'], 'user'))
        row = self.db.runs.read_events(task_id)[1]
        self.assertEqual(row['content'], 'And one more thing')
        users = [m for m in self.db.runs.context_messages(self.task(task_id)['contextId']) if m['role'] == 'user']
        self.assertEqual(users[-1]['content'], 'And one more thing')

    def test_a_message_never_taken_up_stays_on_the_outside_view_only(self):
        gate = Gate()
        task_id = self.start([[gate, finishing]])['id']
        gate.wait_reached()
        _task, message = self.steer(task_id)
        gate.open()
        self.reach(task_id, rec.COMPLETED)
        self.assertEqual(self.types(task_id), [ev.RUN_STARTED, ev.RUN_FINISHED])
        self.assertIn(message, [item['messageUpdate']['message'] for item in self.changes(task_id)
                                if 'messageUpdate' in item])

    def test_refusals_change_nothing(self):
        gate = Gate()
        task_id = self.start([[gate, asking((ev.QUESTION, 'Which?'))], [finishing]])['id']
        gate.wait_reached()
        generation = self.task(task_id)['generation']
        with self.assertRaises(ContentTypeNotSupportedError):
            self.steer(task_id, parts=[rec.data_part({'a': 1})])
        with self.assertRaises(TaskGenerationMismatchError):
            self.steer(task_id, generation=int(generation) - 1)
        with self.assertRaises(TaskNotFoundError):
            self.steer(str(uuid.uuid4()))
        self.assertEqual(self.task(task_id)['generation'], generation)
        gate.open()
        self.reach(task_id, rec.INPUT_REQUIRED)
        with self.assertRaises(InvalidParamsError):
            self.steer(task_id)
        self.engine.cancel_task({'id': task_id})
        with self.assertRaises(UnsupportedOperationError):
            self.steer(task_id)


class KindHookTests(EngineCase):
    """What a kind may say of itself to the engine: that it takes no message while it works, how a message the
    engine closes ends, and that its pieces are gathered; and that results the engine writes say they are its."""

    def pieces(self, reader):
        return [(event['delta'], event.get('metadata')) for _s, event in reader.events()
                if event['type'] == ev.TEXT_MESSAGE_CONTENT]

    def test_a_kind_that_takes_no_message_while_it_works_refuses_one(self):
        self.kinds['tool'].steerable = False
        self.addCleanup(lambda: vars(self.kinds['tool']).pop('steerable'))
        gate = Gate()
        task_id = self.start([[gate, finishing]])['id']
        gate.wait_reached()
        generation = self.task(task_id)['generation']
        with self.assertRaises(UnsupportedOperationError):
            self.engine.send(rec.send_params(rec.message(str(uuid.uuid4()), rec.ROLE_USER, [rec.text_part('More')],
                                                         task_id=task_id)))
        self.assertEqual(self.task(task_id)['generation'], generation)
        gate.open()
        self.reach(task_id, rec.COMPLETED)
        self.assertEqual(self.types(task_id), [ev.RUN_STARTED, ev.RUN_FINISHED])

    def test_a_message_the_engine_closes_ends_as_its_kind_said_it_would(self):
        said = ev.tureen_metadata(status='stopped')
        def broken():
            raise ValueError('no figures')
        for closing, expected in ((said, said), (lambda: said, said), (broken, None), (None, None)):
            with self.subTest(closing=closing):
                deaf = Deaf()
                def write(context):
                    message = context.text()
                    message.write('Half')
                    if closing is not None:
                        message.closing({'first': True})  # each call replaces the one before
                        message.closing(closing)
                    deaf(context)
                task_id = self.start([[write]])['id']
                deaf.wait_reached()
                self.engine.cancel_task({'id': task_id})
                deaf.open()
                events = self.assertWellFormed(task_id)
                ended, = [event for event in events if event['type'] == ev.TEXT_MESSAGE_END]
                self.assertEqual(ended.get('metadata'), expected)
                self.assertEqual(self.db.runs.read_events(task_id)[1]['content'], 'Half')

    def follow(self, script):
        """Start a run of `script` (actions after a gate), joined by a reader before it writes; returns both."""
        gate = Gate()
        task_id = self.start([[gate, *script]])['id']
        gate.wait_reached()
        reader = Reader(self.engine, task_id)
        gate.open()
        return task_id, reader

    def after_end(self, reader):
        """The passing pieces a reader was sent after their message ended."""
        ended, late = set(), []
        for _s, event in reader.events():
            if event['type'] == ev.TEXT_MESSAGE_END:
                ended.add(event['messageId'])
            elif event['type'] == ev.TEXT_MESSAGE_CONTENT and event['messageId'] in ended:
                late.append(event)
        return late

    def test_gathered_pieces_go_together_and_before_the_end_or_the_engine_s_close(self):
        first, rest = [{'token': 'A', 'logprob': -0.1}], [{'token': 'b', 'logprob': -0.2}]
        for ending in ('end', 'stop'):
            with self.subTest(ending=ending):
                deaf = Deaf()
                def write(context):
                    message = context.text(batch=5)
                    message.write('A', first)
                    message.write('', rest)  # log probabilities with no text wait for some
                    message.write('b')
                    message.write('c')
                    if ending == 'end':
                        message.end()
                        return context.finish()
                    deaf(context)
                task_id, reader = self.follow([write])
                if ending == 'stop':
                    deaf.wait_reached()
                    self.engine.cancel_task({'id': task_id})
                    deaf.open()
                reader.wait()
                self.assertEqual(self.pieces(reader), [('A', ev.tureen_metadata(logprobs=first)),
                                                       ('bc', ev.tureen_metadata(logprobs=rest))])
                self.assertEqual(self.db.runs.read_events(task_id)[1]['content'], 'Abc')
                self.assertEqual(self.after_end(reader), [])
                self.assertWellFormed(task_id)
        # Unbatched, each piece goes as it is written.
        def plain(context):
            message = context.text()
            message.write('A')
            message.write('b')
            message.end()
        _task_id, reader = self.follow([plain, finishing])
        reader.wait()
        self.assertEqual(self.pieces(reader), [('A', None), ('b', None)])

    def test_a_gathered_piece_goes_by_its_deadline_though_nothing_more_is_written(self):
        gate, ended = Gate(), threading.Event()
        def write(context):
            message = context.text(batch=0.3)
            message.write('A')
            message.write('b')  # gathered: no write follows it until the gate opens
            gate(context)
            message.write('c')
            message.end()
            ended.set()
        task_id, reader = self.follow([write, finishing])
        gate.wait_reached()
        began = time.monotonic()
        until(lambda: [delta for delta, _m in self.pieces(reader)] == ['A', 'b'],
              message='The gathered piece was not sent by its deadline')
        self.assertLess(time.monotonic() - began, 0.3 + 2.0)
        gate.open()
        reader.wait()
        self.assertEqual(''.join(delta for delta, _m in self.pieces(reader)), 'Abc')
        time.sleep(0.5)  # longer than the batch: a timer left behind would have sent by now
        self.assertEqual(self.after_end(reader), [])
        self.assertEqual(self.db.runs.read_events(task_id)[1]['content'], 'Abc')

    def test_no_piece_comes_after_a_stop_and_a_stopping_engine_leaves_no_timer(self):
        deaf = Deaf()
        def write(context):
            message = context.text(batch=0.3)
            message.write('A')
            message.write('b')
            deaf(context)
            with contextlib.suppress(Stopped):
                message.write('late')  # after the stop: never sent
        task_id, reader = self.follow([write])
        deaf.wait_reached()
        self.engine.cancel_task({'id': task_id})
        deaf.open()
        reader.wait()
        time.sleep(0.5)
        self.assertEqual(''.join(delta for delta, _m in self.pieces(reader)), 'Ab')
        self.assertEqual(self.after_end(reader), [])
        self.assertEqual(self.db.runs.read_events(task_id)[1]['content'], 'Ab')
        # A timer due after the engine stops is never called, and the timer thread ends with it.
        gate = Gate()  # opened by the engine's stop
        def gathered(context):
            message = context.text(batch=0.5)
            message.write('A')
            message.write('b')
            gate(context)
        self.start([[gathered]])
        gate.wait_reached()
        self.assertEqual(self.engine.stop(), [])
        until(lambda: engine_threads(self.before) == [], message='An engine thread outlived the stop')

    def test_a_piece_taken_as_a_stop_comes_is_kept_with_the_text_and_its_probabilities(self):
        """The kind takes what it gathered; a stop comes before it is sent: the close waits for the send."""
        deaf, holds = Deaf(), []
        first, rest = [{'token': 'A', 'logprob': -0.1}], [{'token': 'b', 'logprob': -0.2}]
        taking = Streamed.take_piece

        def take_piece(streamed, close=False):
            event = taking(streamed, close)
            if event is not None and not close and event['delta'] == 'b':
                # The piece is taken: a stop is asked now and waits for the run's lock.
                stopping = threading.Thread(target=self.engine.cancel_task, args=({'id': self.task_id},))
                holds.append(stopping)
                stopping.start()
                until(lambda: self.run_of(self.task_id).stop.is_set(), message='The stop was not asked')
            return event

        def write(context):
            message = context.text(batch=60)
            message.closing(lambda: ev.tureen_metadata(logprobs=first + rest))
            message.write('A', first)
            message.write('b', rest)
            message.flush()
            deaf(context)
        gate = Gate()
        self.task_id = self.start([[gate, write]])['id']
        gate.wait_reached()
        reader = Reader(self.engine, self.task_id)
        with patch.object(Streamed, 'take_piece', take_piece):
            gate.open()
            deaf.wait_reached()
            for stopping in holds:
                stopping.join(WAIT)
        deaf.open()
        reader.wait()
        self.assertEqual(self.state(self.task_id), rec.CANCELED)
        self.assertEqual(self.pieces(reader), [('A', ev.tureen_metadata(logprobs=first)),
                                               ('b', ev.tureen_metadata(logprobs=rest))])
        self.assertEqual(self.db.runs.read_events(self.task_id)[1]['content'], 'Ab')
        ended, = [event for _s, event in self.stored(self.task_id) if event['type'] == ev.TEXT_MESSAGE_END]
        self.assertEqual(ended['metadata'], ev.tureen_metadata(logprobs=first + rest))

    def run_of(self, task_id):
        return self.engine._runs[task_id]

    def test_a_kind_with_no_safe_point_refuses_a_pause(self):
        self.kinds['tool'].pausable = False
        self.addCleanup(lambda: vars(self.kinds['tool']).pop('pausable'))
        gate = Gate()
        task_id = self.start([[gate, finishing]])['id']
        gate.wait_reached()
        with self.assertRaises(UnsupportedOperationError):
            self.engine.pause({'taskId': task_id})
        gate.open()
        self.reach(task_id, rec.COMPLETED)
        self.assertEqual(self.types(task_id), [ev.RUN_STARTED, ev.RUN_FINISHED])

    def test_results_the_engine_writes_say_they_are_its_own(self):
        def call(context):
            context.emit(ev.tool_call_start('c1', 'shell'))
            context.emit(ev.tool_call_end('c1'))
            return context.pending(['c1'])
        task_id = self.start([[call], [finishing]])['id']
        self.reach(task_id, rec.INPUT_REQUIRED)
        self.engine.cancel_task({'id': task_id})
        result, = [event for event in self.assertWellFormed(task_id) if event['type'] == ev.TOOL_CALL_RESULT]
        self.assertEqual((result['content'], result['metadata']), ('Stopped', ev.tureen_metadata(origin=ev.ENGINE, ending=ev.ENDED_CANCELLED)))


class AnswerTests(EngineCase):
    def waiting(self, *interrupts, then=(finishing,)):
        task_id = self.start([[asking(*interrupts)], list(then)])['id']
        task = self.reach(task_id, *rec.WAITING)
        return task_id, task, self.stored(task_id)[-1][1]['outcome']['interrupts']

    def test_a_stale_generation_is_refused_and_nothing_changes(self):
        task_id, task, asked = self.waiting((ev.QUESTION, 'Which?'))
        events, changes = self.stored(task_id), self.changes(task_id)
        with self.assertRaises(TaskGenerationMismatchError) as raised:
            self.engine.send(answer(task_id, [ev.resume_entry(asked[0]['id'])], int(task['generation']) - 1))
        self.assertEqual(raised.exception.code, -32010)
        self.assertEqual((self.stored(task_id), self.changes(task_id)), (events, changes))
        self.assertEqual(self.task(task_id), task)

    def test_two_answers_racing_exactly_one_wins(self):
        for matched in (True, False):
            with self.subTest(matched=matched):
                task_id, task, asked = self.waiting((ev.QUESTION, 'Which?'))
                generation = int(task['generation']) if matched else None
                barrier, outcomes = threading.Barrier(2), []

                def send(option):
                    barrier.wait(WAIT)
                    try:
                        self.engine.send(answer(task_id, [ev.resume_entry(asked[0]['id'], payload=option)], generation))
                        outcomes.append('won')
                    except (TaskGenerationMismatchError, UnsupportedOperationError) as error:
                        outcomes.append(type(error).__name__)
                threads = [threading.Thread(target=send, args=(option,)) for option in ('yes', 'no')]
                for thread in threads:
                    thread.start()
                for thread in threads:
                    thread.join(WAIT)
                self.reach(task_id, rec.COMPLETED)
                self.assertEqual(sorted(outcomes)[-1], 'won')
                self.assertEqual(outcomes.count('won'), 1, outcomes)
                self.assertEqual(self.types(task_id).count(ev.RUN_STARTED), 2)

    def test_every_open_interrupt_must_be_answered_once_and_as_its_schema_says(self):
        options = [ev.permission_option('allow_once', 'Allow once', ev.ALLOW_ONCE)]
        task_id, task, asked = self.waiting((ev.QUESTION, 'Which?'), (ev.QUESTION, 'And?'))
        generation = int(task['generation'])
        for entries in ([ev.resume_entry(asked[0]['id'])],
                        [ev.resume_entry(asked[0]['id']), ev.resume_entry('elsewhere')],
                        [ev.resume_entry(asked[0]['id']), ev.resume_entry(asked[0]['id'])]):
            with self.subTest(entries=entries), self.assertRaises(InvalidParamsError):
                self.engine.send(answer(task_id, entries, generation))
        with self.assertRaises(InvalidParamsError):
            self.engine.send(rec.send_params(rec.tool_results_message(str(uuid.uuid4()), task_id, [
                ev.tool_message(str(uuid.uuid4()), 'c1', 'Done')])))
        self.assertEqual(self.task(task_id)['generation'], str(generation))
        self.engine.cancel_task({'id': task_id})
        approve = [[lambda c: (c.tool_call('shell', {'command': 'ls'}, call_id='c1'), None)[1],
                    returns(lambda c: c.ask([c.interrupt(ev.APPROVAL, 'Run ls?', 'c1', ev.approval_schema(options),
                                                         options)]))], [finishing]]
        task_id = self.start(approve)['id']
        task = self.reach(task_id, rec.AUTH_REQUIRED)
        asked = self.stored(task_id)[-1][1]['outcome']['interrupts']
        self.assertEqual(task['status']['message']['parts'][0]['text'], 'Run ls?')
        with self.assertRaises(InvalidParamsError):
            self.engine.send(answer(task_id, [ev.resume_entry(asked[0]['id'], payload={'optionId': 'maybe'})]))
        self.engine.send(answer(task_id, [ev.resume_entry(asked[0]['id'], payload={'optionId': 'allow_once'})]))
        self.reach(task_id, rec.COMPLETED)

    def test_tool_calls_the_user_answers_by_hand(self):
        def call(context):
            message = context.text()
            message.end()
            context.tool_call('get_weather', {'city': 'Leeds'}, parent=message.id, call_id='c1')
            return context.pending(['c1'])
        given = []
        task_id = self.start([[call], [lambda c: given.append(c.tool_results), finishing]])['id']
        self.reach(task_id, rec.INPUT_REQUIRED)
        self.assertEqual(self.stored(task_id)[-1][1]['outcome'], ev.success(['c1']))
        for params in (rec.send_params(rec.tool_results_message(str(uuid.uuid4()), task_id, [
                ev.tool_message(str(uuid.uuid4()), 'c2', 'No')])), answer(task_id, [ev.resume_entry('x')])):
            with self.subTest(params=params), self.assertRaises(InvalidParamsError):
                self.engine.send(params)
        result = ev.tool_message(str(uuid.uuid4()), 'c1', '14°C, rain')
        self.engine.send(rec.send_params(rec.tool_results_message(str(uuid.uuid4()), task_id, [result])))
        self.reach(task_id, rec.COMPLETED)
        self.assertEqual(given, [[result]])
        events = self.assertWellFormed(task_id)
        restated = events[events.index(next(e for e in events[1:] if e['type'] == ev.RUN_STARTED)) + 1]
        self.assertEqual(restated, ev.tool_call_result(result['id'], 'c1', '14°C, rain'))

    def test_an_interrupt_nobody_answers_is_abandoned_when_it_expires(self):
        self.db.settings.set('approval.wait_seconds', 1)
        resumed = []

        def refuse(context):
            resumed.append(context.resume)
            for entry in context.resume:
                if entry['status'] == ev.CANCELLED:
                    context.tool_result('c1', 'Nobody answered, so the command was not run.')
            return context.finish()
        approve = [[lambda c: (c.tool_call('shell', {'command': 'ls'}, call_id='c1'), None)[1],
                    asking((ev.APPROVAL, 'Run ls?', 'c1'))], [refuse]]
        started = time.monotonic()
        task_id = self.start(approve)['id']
        self.reach(task_id, rec.AUTH_REQUIRED)
        self.reach(task_id, rec.COMPLETED)
        self.assertGreater(time.monotonic() - started, 0.9)
        self.assertEqual([entry['status'] for entry in resumed[0]], [ev.CANCELLED])
        events = self.assertWellFormed(task_id)
        self.assertEqual(events[-3]['resume'] if 'resume' in events[-3] else events[-3]['input']['resume'], resumed[0])
        self.assertEqual(events[-2]['content'], 'Nobody answered, so the command was not run.')


class StopTests(EngineCase):
    """Cancel, pause, and stopping the engine."""

    def test_cancel_mid_message_takes_effect_at_once_through_the_hook(self):
        for hook in ('function', 'cancellable'):
            with self.subTest(hook=hook):
                cancellable, written = Gio.Cancellable(), threading.Event()

                def write(context):
                    message = context.text()
                    message.write('Half a')
                    if hook == 'cancellable':
                        context.on_cancel(cancellable)
                        written.set()  # the piece is passed and the hook is in place: now the test cancels
                        until(cancellable.is_cancelled, message='The cancellable was not cancelled')
                    else:
                        written.set()  # a hook added after the cancel is called at once
                        Gate()(context)
                    message.write(' sentence')
                gate = Gate()
                task_id = self.start([[gate, write, finishing]])['id']
                gate.open()
                self.assertTrue(written.wait(WAIT))
                began = time.monotonic()
                task = self.engine.cancel_task({'id': task_id})
                self.assertLess(time.monotonic() - began, 10.0)  # at once, not when the kind gets round to it
                self.assertEqual(task['status']['state'], rec.CANCELED)
                events = self.assertWellFormed(task_id)
                self.assertEqual([e['type'] for e in events],
                                 [ev.RUN_STARTED, ev.TEXT_MESSAGE_START, ev.TEXT_MESSAGE_END, ev.RUN_FINISHED])
                self.assertEqual(events[-1]['outcome'], ev.cancelled())
                self.assertEqual(self.db.runs.read_events(task_id)[1]['content'], 'Half a')
                until(lambda: self.engine.idle)
                self.assertEqual(len(self.stored(task_id)), 4)
                with self.assertRaises(TaskNotCancelableError):
                    self.engine.cancel_task({'id': task_id})

    def test_cancel_mid_tool_call_closes_the_call_with_a_result(self):
        gate = Gate()

        def call(context):
            context.emit(ev.tool_call_start('c1', 'shell'))
            context.emit(ev.tool_call_args('c1', '{"command": '))
            gate(context)
        task_id = self.start([[call, finishing]])['id']
        gate.wait_reached()
        self.engine.cancel_task({'id': task_id})
        events = self.assertWellFormed(task_id)
        self.assertEqual([e['type'] for e in events], [ev.RUN_STARTED, ev.TOOL_CALL_START, ev.TOOL_CALL_END,
                                                       ev.TOOL_CALL_RESULT, ev.RUN_FINISHED])
        self.assertEqual(events[3]['content'], 'Stopped')
        self.assertEqual(self.db.runs.read_events(task_id)[1]['content'], '{"command": ')

    def test_a_kind_that_ignores_its_stop_is_closed_anyway_and_what_it_writes_after_is_dropped(self):
        deaf, wrote = Deaf(), []

        def late(context):
            try:
                context.emit(ev.text_message_start(str(uuid.uuid4())))
            except kit_stopped() as stopped:
                wrote.append(stopped)
                raise
        task_id = self.start([[deaf, late, finishing]])['id']
        deaf.wait_reached()
        self.engine.cancel_task({'id': task_id})
        self.assertEqual(self.types(task_id), [ev.RUN_STARTED, ev.RUN_FINISHED])
        deaf.open()
        until(lambda: wrote and self.engine.idle)
        self.assertEqual(self.types(task_id), [ev.RUN_STARTED, ev.RUN_FINISHED])
        self.assertEqual(self.state(task_id), rec.CANCELED)

    def test_cancel_a_waiting_run(self):
        task_id = self.start([[asking((ev.QUESTION, 'Which?'))], [finishing]])['id']
        self.reach(task_id, rec.INPUT_REQUIRED)
        self.engine.cancel_task({'id': task_id})
        events = self.assertWellFormed(task_id)
        self.assertEqual([e['type'] for e in events][-2:], [ev.RUN_STARTED, ev.RUN_FINISHED])
        self.assertEqual([entry['status'] for entry in events[-2]['input']['resume']], [ev.CANCELLED])
        self.assertEqual(self.state(task_id), rec.CANCELED)
        with self.assertRaises(TaskNotFoundError):
            self.engine.cancel_task({'id': str(uuid.uuid4())})

    def test_pause_at_a_safe_point_and_carry_on(self):
        gate = Gate()

        def turn(number):
            def action(context):
                with context.step(f'turn-{number}'):
                    with context.text(name='A') as message:
                        message.write(f'Turn {number}.')
            return action
        task_id = self.start([[turn(1), gate, turn(2), safe_point, turn(3), safe_point, finishing],
                              [turn(4), finishing]])['id']
        gate.wait_reached()
        self.assertEqual(self.engine.pause({'taskId': task_id}), {})
        gate.open()
        task = self.reach(task_id, rec.INPUT_REQUIRED)
        self.assertEqual(task['status']['message']['parts'][0]['text'], 'Paused')
        asked = self.stored(task_id)[-1][1]['outcome']['interrupts']
        self.assertEqual([item['reason'] for item in asked], [ev.PAUSED])
        self.assertEqual([e['stepName'] for _s, e in self.stored(task_id) if e['type'] == ev.STEP_STARTED],
                         ['turn-1', 'turn-2'])
        with self.assertRaises(UnsupportedOperationError):
            self.engine.pause({'taskId': task_id})
        self.engine.send(answer(task_id, [ev.resume_entry(asked[0]['id'])], int(task['generation'])))
        self.reach(task_id, rec.COMPLETED)
        self.assertEqual([e['stepName'] for _s, e in self.stored(task_id) if e['type'] == ev.STEP_STARTED],
                         ['turn-1', 'turn-2', 'turn-4'])
        self.assertWellFormed(task_id)

    def test_stop_with_runs_working_and_waiting_ends_everything_and_a_second_start_is_clean(self):
        working, gate = None, Gate()
        working = self.start([[gate, finishing]])['id']
        waiting = self.start([[asking((ev.QUESTION, 'Which?'))], [finishing]])['id']
        gate.wait_reached()
        self.reach(waiting, rec.INPUT_REQUIRED)
        readers = [Reader(self.engine, working), Reader(self.engine, waiting)]
        began = time.monotonic()
        self.runtime.stop()
        self.assertLess(time.monotonic() - began, engine_module.STOP_SECONDS)
        self.assertEqual(engine_threads(self.before), [])
        self.assertEqual(readers[0].wait().reasons, ['finished'])
        self.assertEqual(readers[1].wait('stopped').reasons, ['stopped'])
        runtime = self.open()
        self.assertEqual(self.state(working), rec.CANCELED)
        self.assertWellFormed(working)
        self.assertEqual(self.state(waiting), rec.INPUT_REQUIRED)
        asked = self.stored(waiting)[-1][1]['outcome']['interrupts']
        self.engine.send(answer(waiting, [ev.resume_entry(asked[0]['id'])]))
        self.reach(waiting, rec.COMPLETED)
        runtime.stop()
        self.assertEqual(engine_threads(self.before), [])

    def test_stop_is_bounded_when_a_kind_ignores_it(self):
        deaf = Deaf()
        task_id = self.start([[deaf, finishing]])['id']
        deaf.wait_reached()
        with patch.object(engine_module, 'STOP_SECONDS', 0.2):
            began = time.monotonic()
            self.runtime.stop()
            self.assertLess(time.monotonic() - began, 2.0)
        deaf.open()
        until(lambda: engine_threads(self.before) == [])
        self.open()
        self.assertEqual(self.state(task_id), rec.CANCELED)


class KeepingTests(EngineCase):
    """A hold (`RunContext.keeping`): what a kind already has is kept, though a stop is asked meanwhile."""

    def keeping(self, gate, then=None):
        """An action: take the hold, wait at `gate`, write a message and a result's figures, and finish inside it."""
        def action(context):
            with context.keeping():
                gate(context)
                if then is not None:
                    then(context)
                with context.text() as message:
                    message.write('Kept')
                return context.finish(metadata=ev.figures(cost=ev.cost(0.04)))
        return action

    def test_a_stop_during_a_hold_waits_for_it_and_finds_the_run_finished(self):
        deaf = Deaf()
        task_id = self.start([[self.keeping(deaf)]])['id']
        deaf.wait_reached()
        thread, outcome = in_thread(self.engine.cancel_task, {'id': task_id})
        until(lambda: self.engine._runs[task_id].stop.is_set())
        time.sleep(0.2)
        self.assertTrue(thread.is_alive())  # the cancel waits for the hold
        self.assertEqual(self.types(task_id), [ev.RUN_STARTED])
        deaf.open()
        self.assertIsInstance(joined(thread, outcome), TaskNotCancelableError)
        events = self.assertWellFormed(task_id)
        self.assertEqual([e['type'] for e in events], [ev.RUN_STARTED, ev.TEXT_MESSAGE_START, ev.TEXT_MESSAGE_END,
                                                       ev.RUN_FINISHED])
        self.assertEqual(events[-1]['outcome'], ev.success())
        self.assertEqual(events[-1]['metadata'], ev.figures(cost=ev.cost(0.04)))
        self.assertEqual(self.state(task_id), rec.COMPLETED)

    def test_a_hold_asked_after_the_stop_is_refused_and_the_run_is_cancelled(self):
        gate, refused = Gate(), []

        def late(context):
            try:
                with context.keeping():
                    context.emit(ev.text_message_start(str(uuid.uuid4())))
            except kit_stopped():
                refused.append('refused')
                raise
        task_id = self.start([[gate, late, finishing]])['id']
        gate.wait_reached()
        self.engine.cancel_task({'id': task_id})
        until(lambda: refused and self.engine.idle)
        self.assertEqual(self.types(task_id), [ev.RUN_STARTED, ev.RUN_FINISHED])
        self.assertEqual(self.state(task_id), rec.CANCELED)

    def test_an_exception_inside_a_hold_ends_it(self):
        def broken(context):
            raise RuntimeError('Broken in the hold (a test)')
        with self.subTest('with a stop waiting: the stop closes the run'):
            deaf = Deaf()
            task_id = self.start([[self.keeping(deaf, broken)]])['id']
            deaf.wait_reached()
            thread, outcome = in_thread(self.engine.cancel_task, {'id': task_id})
            until(lambda: self.engine._runs[task_id].stop.is_set())
            with self.assertLogs(engine_module.log, 'ERROR'):
                deaf.open()
                task = joined(thread, outcome)
            self.assertEqual(task['status']['state'], rec.CANCELED)
            self.assertEqual([e['type'] for e in self.assertWellFormed(task_id)], [ev.RUN_STARTED, ev.RUN_FINISHED])
        with self.subTest('with none: the run fails as for any exception'):
            task_id = self.start([[self.keeping(lambda context: None, broken)]])['id']
            with self.assertLogs(engine_module.log, 'ERROR'):
                self.reach(task_id, rec.FAILED)
            events = self.assertWellFormed(task_id)
            self.assertEqual([e['type'] for e in events], [ev.RUN_STARTED, ev.RUN_ERROR])
            self.assertEqual(events[-1]['message'], 'Broken in the hold (a test)')

    def test_an_engine_stop_during_a_hold_is_bounded(self):
        deaf = Deaf()
        task_id = self.start([[self.keeping(deaf)]])['id']
        deaf.wait_reached()
        with patch.object(engine_module, 'STOP_SECONDS', 0.3), self.assertLogs(engine_module.log, 'WARNING'):
            began = time.monotonic()
            self.runtime.stop()
            self.assertLess(time.monotonic() - began, 0.3 + engine_module.JOIN_GRACE_SECONDS + 1.0)
        deaf.open()  # what it writes now is dropped, and the restart rule closes the run
        until(lambda: engine_threads(self.before) == [])
        self.open()
        self.assertEqual(self.state(task_id), rec.FAILED)
        self.assertEqual(self.types(task_id), [ev.RUN_STARTED, ev.RUN_ERROR])
        self.assertWellFormed(task_id)

    def test_a_stop_with_no_deadline_waits_no_longer_than_its_bound(self):
        deaf, dropped = Deaf(), []

        def after(context):
            try:
                context.emit(ev.text_message_start(str(uuid.uuid4())))
            except kit_stopped():
                dropped.append('dropped')
                raise
        task_id = self.start([[self.keeping(deaf, after)]])['id']
        deaf.wait_reached()
        with patch.object(engine_module, 'HOLD_SECONDS', 0.3), self.assertLogs(engine_module.log, 'WARNING'):
            task = self.engine.cancel_task({'id': task_id})
        self.assertEqual(task['status']['state'], rec.CANCELED)
        deaf.open()
        until(lambda: dropped and self.engine.idle)
        self.assertEqual(self.types(task_id), [ev.RUN_STARTED, ev.RUN_FINISHED])


def kit_stopped():
    from src.engine.run import Stopped
    return Stopped


class FailureTests(EngineCase):
    def test_a_kind_that_raises_fails_cleanly_and_the_engine_goes_on(self):
        def broken(context):
            context.emit(ev.tool_call_start('c1', 'shell'))
            with context.text() as message:
                message.write('Partly')
                raise RuntimeError('The host went away')
        task_id = self.start([[broken]])['id']
        task = self.reach(task_id, rec.FAILED)
        self.assertEqual(task['status']['message']['parts'][0]['text'], 'The host went away')
        events = self.assertWellFormed(task_id)
        self.assertEqual([e['type'] for e in events], [ev.RUN_STARTED, ev.TOOL_CALL_START, ev.TEXT_MESSAGE_START,
                                                       ev.TOOL_CALL_END, ev.TOOL_CALL_RESULT, ev.RUN_ERROR])
        self.assertEqual(events[-1]['message'], 'The host went away')
        self.assertEqual(self.db.runs.read_events(task_id)[2]['content'], 'Partly')
        self.assertIsNone(self.runtime.context.storage.writer.error)
        after = self.start([[finishing]])['id']
        self.reach(after, rec.COMPLETED)

    def test_a_kind_that_writes_out_of_order_or_invalid_events_fails_the_run(self):
        for event in ({'type': ev.TEXT_MESSAGE_END, 'messageId': 'never-opened'}, {'type': ev.TEXT_MESSAGE_START},
                      {'type': 'STATE_SNAPSHOT', 'snapshot': {}}):
            for caught in (False, True):
                with self.subTest(event=event, caught=caught):
                    def write(context, event=event, caught=caught):
                        try:
                            context.emit(event)
                        except ValueError:
                            if not caught:
                                raise
                        return context.finish()
                    task_id = self.start([[write]])['id']
                    task = self.reach(task_id, rec.FAILED)
                    self.assertEqual(task['status']['message']['parts'][0]['text'], 'Error occurred.')
                    events = self.assertWellFormed(task_id)
                    self.assertEqual(events[-1]['type'], ev.RUN_ERROR)
        self.assertIsNone(self.runtime.context.storage.writer.error)
        self.reach(self.start([[finishing]])['id'], rec.COMPLETED)

    def test_an_outcome_that_breaks_the_rules_fails_the_run(self):
        def unanswered(context):
            context.tool_call('shell', {'command': 'ls'}, call_id='c1')
            return context.finish()  # the call has no result and is not left to the user
        task_id = self.start([[unanswered]])['id']
        self.reach(task_id, rec.FAILED)
        events = self.assertWellFormed(task_id)
        self.assertEqual([e['type'] for e in events][-2:], [ev.TOOL_CALL_RESULT, ev.RUN_ERROR])


class FollowTests(EngineCase):
    """Readers: the hand-over from the log to the live feed, slow readers, failing readers, the end of a stream."""

    def burst(self, messages=20, pieces=15, gate=None):
        def write(context):
            for number in range(messages):
                if number % 5 == 0:
                    context.emit(ev.step_started(f'step-{number}'))
                with context.text() as message:
                    for piece in range(pieces):
                        message.write(f'{number}.{piece} ')
                if number % 5 == 4:
                    context.emit(ev.step_finished(f'step-{number - 4}'))
        return [[gate, write, finishing] if gate else [write, finishing]]

    def whole(self, task_id):
        rows = self.db.runs.read_events(task_id)
        texts = {(row['type'], key_of(row['event'])): row['content'] for row in rows
                 if row['type'] in ev.CONTENT and row['content']}
        return [(row['sequence'], row['event']) for row in rows], texts

    def test_no_gap_and_no_repeat_across_the_hand_over_under_load(self):
        chance = random.Random(22)
        started = time.monotonic()
        for iteration in range(6):
            gate = Gate()
            task_id = self.start(self.burst(gate=gate))['id']
            gate.wait_reached()
            first = Reader(self.engine, task_id)
            readers = [first]
            gate.open()
            while self.state(task_id) == rec.WORKING and len(readers) < 30:
                time.sleep(chance.random() * 0.004)
                seen = list(first.stored)
                after = chance.choice([None, 0] + [s for s, _e in seen[-5:]])
                readers.append(Reader(self.engine, task_id, after=after))
            self.reach(task_id, rec.COMPLETED)
            stored, texts = self.whole(task_id)
            for reader in readers:
                reader.wait()
                skipped = reader.stored[0][0] - 1 if reader.stored else len(stored)
                self.assertEqual(reader.stored, stored[skipped:], f'iteration {iteration}')
                for key, text in reader.texts.items():
                    self.assertEqual(text, texts[key])
            self.assertEqual(first.texts, texts)
            self.assertGreater(len(readers), 3)
        self.assertLess(time.monotonic() - started, 60)

    def test_a_slow_reader_is_dropped_and_the_run_is_not_held_up(self):
        timings = {}
        for name in ('alone', 'slow'):
            gate, held = Gate(), Gate()
            task_id = self.start(self.burst(messages=10, pieces=60, gate=gate))['id']
            gate.wait_reached()
            if name == 'slow':
                self.engine.queue_limit = 50
                slow = Reader(self.engine, task_id, block=held)
                self.engine.queue_limit = engine_module.QUEUE_LIMIT
            began = time.monotonic()
            gate.open()
            self.reach(task_id, rec.COMPLETED)
            timings[name] = time.monotonic() - began
        self.assertFalse(held.opened.is_set())  # the run finished while the reader was still held
        held.open()
        slow.wait('slow')
        slow.rejoin().wait()
        stored, texts = self.whole(task_id)
        self.assertEqual(slow.stored, stored)
        self.assertEqual(slow.texts, texts)
        # What it means, not how long it took: shown, not asserted.
        sys.stderr.write(f"\nslow reader: run took {timings['slow']:.3f} s with it, {timings['alone']:.3f} s alone\n")

    def test_a_reader_that_raises_is_closed_and_nothing_else_is_touched(self):
        gate = Gate()
        task_id = self.start(self.burst(messages=3, gate=gate))['id']
        gate.wait_reached()
        failing, good = Reader(self.engine, task_id, raises_at=2), Reader(self.engine, task_id)
        gate.open()
        self.reach(task_id, rec.COMPLETED)
        failing.wait('error')
        good.wait()
        self.assertEqual(good.stored, self.whole(task_id)[0])

    def test_unsubscribe_ends_the_stream_and_nothing_more_comes(self):
        gate, later = Gate(), Gate()
        task_id = self.start([[gate, lambda c: (c.emit(ev.step_started('one')), None)[1], later,
                               lambda c: (c.emit(ev.step_finished('one')), None)[1], finishing]])['id']
        gate.wait_reached()
        reader = Reader(self.engine, task_id)
        gate.open()
        later.wait_reached()
        until(lambda: len(reader.stored) == 2)
        self.engine.unsubscribe(reader.subscription)
        reader.wait('unsubscribed')
        later.open()
        self.reach(task_id, rec.COMPLETED)
        self.assertEqual(len(reader.stored), 2)

    def test_the_stream_stays_open_across_a_wait_and_ends_after_the_last_event(self):
        task_id = self.start([[asking((ev.QUESTION, 'Which?'))], [finishing]])['id']
        reader = Reader(self.engine, task_id)
        self.reach(task_id, rec.INPUT_REQUIRED)
        until(lambda: reader.stored and reader.stored[-1][1]['type'] == ev.RUN_FINISHED)
        self.assertFalse(reader.closed.wait(0.05))
        asked = self.stored(task_id)[-1][1]['outcome']['interrupts']
        self.engine.send(answer(task_id, [ev.resume_entry(asked[0]['id'])]))
        reader.wait()
        self.assertEqual(reader.stored, self.stored(task_id))
        self.assertEqual(reader.items[-1]['event']['type'], ev.RUN_FINISHED)
        with self.assertRaises(InvalidParamsError):
            self.engine.subscribe_events({'taskId': task_id, 'lastSeenSequence': 99}, print)
        with self.assertRaises(TaskNotFoundError):
            self.engine.subscribe_events({'taskId': str(uuid.uuid4())}, print)

    def test_subscribe_to_task_by_generation(self):
        gate = Gate()
        task_id = self.start([[gate, asking((ev.QUESTION, 'Which?'))], [finishing]])['id']
        gate.wait_reached()
        items, closed = [], threading.Event()
        whole, after = [], []
        self.engine.subscribe_task({'id': task_id}, whole.append, lambda record: closed.set())
        self.engine.subscribe_task({'id': task_id, 'lastSeenGeneration': '1'}, after.append)
        until(lambda: whole)
        self.assertEqual(whole[0]['update']['task']['status']['state'], rec.WORKING)
        self.assertEqual(whole[0]['update']['task']['generation'], '3')
        gate.open()
        task = self.reach(task_id, rec.INPUT_REQUIRED)
        asked = self.stored(task_id)[-1][1]['outcome']['interrupts']
        self.assertFalse(closed.wait(0.05))  # a waiting state does not end it
        self.engine.send(answer(task_id, [ev.resume_entry(asked[0]['id'])], int(task['generation'])))
        self.reach(task_id, rec.COMPLETED)
        self.assertTrue(closed.wait(WAIT))
        changes = self.changes(task_id)
        until(lambda: len(after) == len(changes) - 1)
        self.assertEqual([item['update'] for item in after], changes[1:])
        self.assertEqual([item['update'] for item in whole[1:]], changes[3:])
        items = []
        self.engine.subscribe_task({'id': task_id}, items.append)
        until(lambda: items)
        self.assertEqual(items[0]['update']['task'], self.task(task_id))

    def test_a_number_stored_and_not_yet_published_is_waited_for_and_one_beyond_the_run_is_refused_at_once(self):
        # An event or change is committed, then handed to the run's feed. A client that read the log or the task
        # in between knows a number the feed does not have yet: the subscription waits for it.
        from src.engine.feed import Feed
        for stream in ('events', 'task'):
            with self.subTest(stream=stream):
                gate = Gate()
                task_id = self.start([[gate, lambda c: (c.emit(ev.step_started('one')), None)[1],
                                       lambda c: (c.emit(ev.step_finished('one')), None)[1], finishing]])['id']
                gate.wait_reached()
                if stream == 'events':
                    hold = Hold(lambda _feed, _sequence, event: event['type'] == ev.STEP_FINISHED)
                    held = patch.object(Feed, 'stored', hold.wrap(Feed.stored))
                else:
                    hold = Hold(lambda _feed, _generation, item: item.get('statusUpdate', {}).get('status', {})
                                .get('state') == rec.COMPLETED)
                    held = patch.object(Feed, 'change', hold.wrap(Feed.change))
                waiting, items, closed = threading.Event(), [], threading.Event()
                with held, patch.object(Feed, 'wait_published', noting(Feed.wait_published, waiting)):
                    gate.open()
                    hold.wait()  # committed, and not yet in the feed
                    row = self.db.runs.get_run(task_id)
                    if stream == 'events':
                        call = in_thread(self.engine.subscribe_events,
                                         {'taskId': task_id, 'lastSeenSequence': row['last_sequence']},
                                         items.append, lambda record: closed.set())
                    else:
                        call = in_thread(self.engine.subscribe_task,
                                         {'id': task_id, 'lastSeenGeneration': str(row['generation'])},
                                         items.append, lambda record: closed.set())
                    self.assertTrue(waiting.wait(WAIT))
                    self.assertTrue(call[0].is_alive())  # waiting, not refused
                    self.refused_at_once(task_id)        # the run working
                    hold.release()
                    self.assertIsInstance(joined(*call), int)
                self.reach(task_id, rec.COMPLETED)
                self.assertTrue(closed.wait(WAIT))
                if stream == 'events':
                    self.assertEqual([item['event']['type'] for item in items], [ev.RUN_FINISHED])
                else:
                    self.assertEqual(len(items), len(self.changes(task_id)) - row['generation'])
                self.refused_at_once(task_id)            # and finished

    def refused_at_once(self, task_id):
        """A number beyond what the store holds is refused, without waiting."""
        for params, call in (({'taskId': task_id, 'lastSeenSequence': 99}, self.engine.subscribe_events),
                             ({'id': task_id, 'lastSeenGeneration': '99'}, self.engine.subscribe_task)):
            began = time.monotonic()
            with self.assertRaises(InvalidParamsError):
                call(params, print)
            self.assertLess(time.monotonic() - began, engine_module.PUBLISH_SECONDS / 2)

    def test_a_notice_when_a_run_is_added_or_its_state_changes(self):
        notices = []
        self.engine.listen(notices.append)
        task = self.start([[finishing]])
        self.reach(task['id'], rec.COMPLETED)
        expected = {'contextId': task['contextId'], 'taskId': task['id']}
        until(lambda: len(notices) == 3)  # added (submitted), working, completed
        self.assertEqual(notices, [expected] * 3)

    def test_the_main_loop_reader_delivers_on_the_main_loop_in_order(self):
        task_id = self.start(self.burst(messages=4))['id']
        self.reach(task_id, rec.COMPLETED)
        got, threads, ended = [], set(), []

        def deliver(item):
            got.append(item)
            threads.add(threading.current_thread())
        reader = MainLoopReader(deliver, ended.append)
        self.engine.subscribe_events({'taskId': task_id}, reader.deliver, reader.closed)
        context = GLib.MainContext.default()
        until(lambda: (context.iteration(False), ended)[1])
        self.assertEqual(threads, {threading.main_thread()})
        self.assertEqual([(item['sequence'], item['event']) for item in got if 'sequence' in item],
                         self.whole(task_id)[0])
        self.assertEqual(ended[0]['reason'], 'finished')


class PoolTests(EngineCase):
    def test_the_next_run_waits_submitted_for_a_worker(self):
        gates = [Gate() for _n in range(engine_module.MAX_RUNNING + 1)]
        tasks = [self.start([[gate, finishing]])['id'] for gate in gates]
        for gate in gates[:-1]:
            gate.wait_reached()
        self.assertFalse(gates[-1].reached.wait(0.1))
        self.assertEqual(self.state(tasks[-1]), rec.SUBMITTED)
        self.assertEqual(self.types(tasks[-1]), [])
        gates[0].open()
        gates[-1].wait_reached()
        self.assertEqual(self.state(tasks[-1]), rec.WORKING)
        for gate in gates:
            gate.open()
        for task_id in tasks:
            self.reach(task_id, rec.COMPLETED)

    def test_a_run_cancelled_while_it_waits_for_a_worker(self):
        gates = [Gate() for _n in range(engine_module.MAX_RUNNING)]
        tasks = [self.start([[gate, finishing]])['id'] for gate in gates]
        for gate in gates:
            gate.wait_reached()
        queued = self.start([[finishing]], text='Later')['id']
        self.engine.cancel_task({'id': queued})
        events = self.assertWellFormed(queued)
        self.assertEqual([e['type'] for e in events], [ev.RUN_STARTED, ev.RUN_FINISHED])
        self.assertEqual(events[0]['input']['messages'][0]['content'], [ev.text_part('Later')])
        for gate in gates:
            gate.open()
        for task_id in tasks:
            self.reach(task_id, rec.COMPLETED)
        until(lambda: self.engine.idle)
        self.assertEqual(self.state(queued), rec.CANCELED)


class InterfaceTests(EngineCase):
    """The calls carry plain records only: every argument, result and item survives JSON, as on the socket."""

    def test_walk_through_seven_round_trips_through_json(self):
        self.engine.round_trip = True
        walk = kit.fresh(walks.approval())
        task_id, reader = play(self, walk)
        WalkThroughTests.check_walk(self, walk, task_id, reader)
        task = self.engine.get_task({'id': task_id})
        self.assertEqual(json.loads(json.dumps(task)), task)
        listed = self.engine.list_tasks({'contextId': walk.thread_id})
        self.assertEqual(listed['tasks'], [task])
        try:
            self.engine.send(json.loads(json.dumps(kit.sends(walk, task_id)[-1])))
        except UnsupportedOperationError as error:
            wired = json.loads(json.dumps(error.to_error()))
            again = from_error(wired)
            self.assertIs(type(again), UnsupportedOperationError)
            self.assertEqual((again.code, again.message), (-32004, error.message))
        else:
            self.fail('A finished run took a message')

    def test_listing_tasks_by_session_and_state_in_pages(self):
        context = str(uuid.uuid4())
        done = []
        for number in range(3):
            task = self.start([[finishing]], context_id=context, text=f'Turn {number}')
            self.reach(task['id'], rec.COMPLETED)
            done.append(task['id'])
        waiting = self.start([[asking((ev.QUESTION, 'Which?'))], [finishing]])['id']
        self.reach(waiting, rec.INPUT_REQUIRED)
        first = self.engine.list_tasks({'contextId': context, 'pageSize': 2})
        self.assertEqual([t['id'] for t in first['tasks']], done[::-1][:2])
        self.assertEqual(first['totalSize'], 3)
        rest = self.engine.list_tasks({'contextId': context, 'pageSize': 2, 'pageToken': first['nextPageToken']})
        self.assertEqual([t['id'] for t in rest['tasks']], done[:1])
        self.assertEqual(rest['nextPageToken'], '')
        self.assertEqual([t['id'] for t in self.engine.list_tasks({'status': rec.INPUT_REQUIRED})['tasks']], [waiting])
        for params in ({'status': 'DONE'}, {'pageSize': 1000}, {'colour': 'blue'}, {'pageToken': 'x'}):
            with self.subTest(params=params), self.assertRaises(InvalidParamsError):
                self.engine.list_tasks(params)
        with self.assertRaises(TaskNotFoundError) as raised:
            self.engine.get_task({'id': str(uuid.uuid4())})
        self.assertEqual(raised.exception.to_error()['code'], -32001)



# Faults the storage makes, and hooks that force one order of two threads.

def refusing(store, name, when, times=1):
    """Patch `store.name` to raise, `times` times, for the calls `when` picks; the rest go through."""
    original = getattr(store, name)
    left = [times]

    def wrapper(*args, **kwargs):
        if left[0] and when(*args, **kwargs):
            left[0] -= 1
            raise OSError('The disk is full (a test)')
        return original(*args, **kwargs)
    return patch.object(store, name, wrapper)


def event_is(kind):
    return lambda _run_id, _stretch, event, *args, **kwargs: event['type'] == kind


class Hold:
    """A hook that stops a thread at one point until the test lets it go: `reached`, then `release`."""

    def __init__(self, when=lambda *args, **kwargs: True):
        self.reached, self.released, self.when = threading.Event(), threading.Event(), when

    def wrap(self, function):
        def held(*args, **kwargs):
            if self.when(*args, **kwargs) and not self.released.is_set():
                self.reached.set()
                if not self.released.wait(WAIT):
                    raise AssertionError('The hold was never released')
            return function(*args, **kwargs)
        return held

    def wait(self):
        if not self.reached.wait(WAIT):
            raise AssertionError('The hold was not reached')

    def release(self):
        self.released.set()


def in_thread(function, *args, name='TestCaller'):
    """Run `function` on a thread of its own; returns the thread and a list that gets its result or exception."""
    outcome: list = []

    def run():
        try:
            outcome.append(function(*args))
        except BaseException as exc:
            outcome.append(exc)
    thread = threading.Thread(target=run, name=name)
    thread.start()
    return thread, outcome


def joined(thread, outcome):
    thread.join(WAIT)
    if thread.is_alive():
        raise AssertionError('The call did not return')
    return outcome[0]


def noting(function, event, thread=None):
    """`function`, setting `event` as it is called (on the thread named `thread`, when given)."""
    def noted(*args, **kwargs):
        if thread is None or threading.current_thread().name == thread:
            event.set()
        return function(*args, **kwargs)
    return noted


def artifact_files(db):
    found = []
    for folder, _dirs, files in os.walk(db.artifacts.folder):
        found += [os.path.join(folder, name) for name in files]
    return sorted(found)


class Fatal(BaseException):
    """Not an Exception: what a kind that calls sys.exit, say, raises."""


class ClosingTests(EngineCase):
    """A stretch's last event and the run's state are committed together, or not at all."""

    def test_an_artifact_change_that_fails_leaves_no_finished_event_behind(self):
        def done(context):
            return context.finish([context.artifact([rec.text_part('The answer')])])
        runs = self.db.runs
        with refusing(runs, '_change', lambda _conn, _run, change, _at: 'artifactUpdate' in change.record):
            task_id = self.start([[done]])['id']
            self.reach(task_id, rec.FAILED)
        events = self.assertWellFormed(task_id)
        self.assertEqual([e['type'] for e in events], [ev.RUN_STARTED, ev.RUN_ERROR])
        self.assertEqual(self.task(task_id).get('artifacts', []), [])
        self.assertFalse(any('artifactUpdate' in item for item in self.changes(task_id)))

    def test_every_closing_path_commits_its_last_event_and_its_state_together(self):
        runs = self.db.runs
        alone, together = [], []
        record_change, append_event = runs.record_change, runs.append_event

        def spy_change(run_id, change, *args, **kwargs):
            alone.append((run_id, change.state))
            return record_change(run_id, change, *args, **kwargs)

        def spy_event(run_id, stretch, event, *args, changes=(), **kwargs):
            together.append((run_id, event['type'], [change.state for change in changes]))
            return append_event(run_id, stretch, event, *args, changes=changes, **kwargs)
        with patch.object(runs, 'record_change', spy_change), patch.object(runs, 'append_event', spy_event):
            finished = self.start([[returns(lambda c: c.finish([c.artifact([rec.text_part('A')])]))]])['id']
            failed = self.start([[returns(lambda c: c.fail('No'))]])['id']
            raised = self.start([[raises(RuntimeError('Broken'))]])['id']
            asked = self.start([[asking((ev.QUESTION, 'Which?'))], [finishing]])['id']
            pending = self.start([[lambda c: (c.tool_call('f', {}, call_id='c1'), None)[1],
                                   returns(lambda c: c.pending(['c1']))]])['id']
            gate = Gate()
            cancelled = self.start([[gate, finishing]])['id']
            for task_id, state in ((finished, rec.COMPLETED), (failed, rec.FAILED), (raised, rec.FAILED),
                                   (asked, rec.INPUT_REQUIRED), (pending, rec.INPUT_REQUIRED)):
                self.reach(task_id, state)
            gate.wait_reached()
            self.engine.cancel_task({'id': cancelled})
            self.engine.cancel_task({'id': asked})
            until(lambda: self.engine.idle)
        self.assertLessEqual({state for _run, state in alone}, {None})  # a change alone never moves the state
        for task_id in (finished, failed, raised, asked, pending, cancelled):
            last = [entry for entry in together if entry[0] == task_id][-1]
            with self.subTest(task=task_id):
                self.assertIn(last[1], (ev.RUN_FINISHED, ev.RUN_ERROR))
                self.assertEqual(last[2][-1], self.state(task_id))
        self.assertEqual([entry[2] for entry in together if entry[0] == finished][-1], [None, rec.COMPLETED])


class ClosingWatcherTests(EngineCase):
    def test_a_watcher_sees_each_change_of_a_closing_event_with_its_generation_in_order(self):
        gate = Gate()

        def done(context):
            return context.finish([context.artifact([rec.text_part('One')]), context.artifact([rec.text_part('Two')])])
        task_id = self.start([[gate, done]])['id']
        gate.wait_reached()
        seen = int(self.task(task_id)['generation'])
        watched, ended = [], threading.Event()
        self.engine.subscribe_task({'id': task_id, 'lastSeenGeneration': str(seen)}, watched.append,
                                   lambda record: ended.set())
        gate.open()
        self.reach(task_id, rec.COMPLETED)
        self.assertTrue(ended.wait(WAIT))
        stored = [(generation, item) for generation, _at, item in self.db.runs.read_changes(task_id) if generation > seen]
        self.assertEqual([(rec.item_generation(item['update']), item['update']) for item in watched], stored)
        self.assertEqual([next(iter(item)) for _g, item in stored], ['artifactUpdate', 'artifactUpdate', 'statusUpdate'])
        self.assertEqual([g for g, _i in stored], list(range(seen + 1, seen + 4)))


class StorageFaultTests(EngineCase):
    """A write the storage refuses leaves the order as the log has it, and the run closed or still usable."""

    def test_a_write_refused_mid_message_then_a_cancel_leaves_a_well_formed_log(self):
        gate, refused = Gate(), []

        def write(context):
            message = context.text()
            message.write('Half a')
            try:
                context.emit(ev.tool_call_start('c1', 'shell'))
            except EngineError as error:
                refused.append(error)
            gate(context)
        with refusing(self.db.runs, 'append_event', event_is(ev.TOOL_CALL_START)):
            task_id = self.start([[write, finishing]])['id']
            gate.wait_reached()
        self.assertEqual(refused[0].code, -32603)
        self.engine.cancel_task({'id': task_id})
        events = self.assertWellFormed(task_id)
        self.assertEqual([e['type'] for e in events],
                         [ev.RUN_STARTED, ev.TEXT_MESSAGE_START, ev.TEXT_MESSAGE_END, ev.RUN_FINISHED])
        self.assertEqual(self.state(task_id), rec.CANCELED)

    def test_an_answer_whose_stretch_cannot_be_stored_changes_nothing_and_can_be_sent_again(self):
        task_id = self.start([[asking((ev.QUESTION, 'Which?'))], [finishing]])['id']
        task = self.reach(task_id, rec.INPUT_REQUIRED)
        asked = self.stored(task_id)[-1][1]['outcome']['interrupts']
        before = (self.stored(task_id), self.changes(task_id))
        params = answer(task_id, [ev.resume_entry(asked[0]['id'])], int(task['generation']))
        with refusing(self.db.runs, 'append_event', event_is(ev.RUN_STARTED)):
            with self.assertRaises(EngineError) as raised:
                self.engine.send(params)
        self.assertEqual(raised.exception.code, -32603)
        self.assertEqual((self.stored(task_id), self.changes(task_id)), before)
        self.assertEqual(self.task(task_id), task)
        self.engine.send(params)
        self.reach(task_id, rec.COMPLETED)
        self.assertWellFormed(task_id)

    def test_a_cancel_that_cannot_be_written_closes_the_run_as_failed(self):
        gate = Gate()
        task_id = self.start([[gate, finishing]])['id']
        gate.wait_reached()
        reader = Reader(self.engine, task_id)
        with refusing(self.db.runs, 'append_event', event_is(ev.RUN_FINISHED)):
            with self.assertRaises(EngineError):
                self.engine.cancel_task({'id': task_id})
        self.assertEqual(self.state(task_id), rec.FAILED)
        reader.wait()
        self.assertEqual(self.assertWellFormed(task_id)[-1]['type'], ev.RUN_ERROR)
        until(lambda: self.engine.idle)
        self.assertEqual(self.state(task_id), rec.FAILED)

    def test_a_stalled_writer_is_refused_at_once_stop_is_bounded_and_nothing_half_made_appears(self):
        gate = Gate()
        task_id = self.start([[gate, finishing]])['id']
        gate.wait_reached()
        reader = Reader(self.engine, task_id)
        until(lambda: reader.stored)
        writer = self.runtime.context.storage.writer
        tries = []

        def foreign():  # another store's job that fails once, as a full disk would
            tries.append(1)
            if len(tries) == 1:
                raise OSError('The disk is full (a test)')
        writer.submit(foreign)
        until(lambda: writer.error is not None)
        runs_before = self.db.runs.list_runs()[1]
        picture = rec.raw_part(b'\x89PNG\r\n\x1a\n' + b'a picture', 'image/png', 'photo.png')
        for call, params in ((self.engine.send, rec.send_params(user(parts=[rec.text_part('Hi'), picture]), TOOL)),
                             (self.engine.cancel_task, {'id': task_id})):
            began = time.monotonic()
            with self.subTest(call=call.__name__), self.assertRaises(EngineError) as raised:
                call(params)
            self.assertLess(time.monotonic() - began, 10.0)  # refused at once, not after a long wait
            self.assertEqual(raised.exception.code, -32603)
        reader.wait('unclosed')
        began = time.monotonic()
        self.assertEqual(self.engine.stop(), [])
        self.assertLess(time.monotonic() - began, engine_module.STOP_SECONDS + 10.0)
        self.assertEqual(engine_threads(self.before), [])
        writer.retry()
        until(lambda: writer.idle)
        self.assertEqual(len(tries), 2)
        self.assertEqual(self.db.runs.list_runs()[1], runs_before)  # the refused start never committed
        self.assertEqual(self.db.runs.get_run(task_id)['state'], rec.WORKING)  # left to the restart rule
        self.restart()
        self.assertEqual(self.state(task_id), rec.FAILED)
        self.assertEqual(self.assertWellFormed(task_id)[-1]['code'], 'interrupted')

    def test_a_start_queued_behind_a_job_that_fails_is_abandoned_and_never_runs(self):
        writer = self.runtime.context.storage.writer
        started, fail, tries = threading.Event(), threading.Event(), []

        def foreign():  # another store's long job, which then fails once
            tries.append(1)
            if len(tries) == 1:
                started.set()
                fail.wait(WAIT)
                raise OSError('The disk is full (a test)')
        writer.submit(foreign)
        self.assertTrue(started.wait(WAIT))
        files_before, runs_before = artifact_files(self.db), self.db.runs.list_runs()[1]
        picture = rec.raw_part(b'\x89PNG\r\n\x1a\n' + b'a picture', 'image/png', 'photo.png')
        sending = in_thread(self.engine.send, rec.send_params(user(parts=[rec.text_part('Hi'), picture]), TOOL))
        until(lambda: len(writer._jobs) >= 2)  # the start's job is queued behind the foreign one
        self.assertEqual(len(artifact_files(self.db)), len(files_before) + 1)  # its file is written
        fail.set()
        refused = joined(*sending)
        self.assertIsInstance(refused, EngineError)
        self.assertEqual(refused.code, -32603)
        self.assertEqual(artifact_files(self.db), files_before)  # the file is gone again
        writer.retry()
        until(lambda: writer.idle)
        self.assertEqual(len(tries), 2)
        self.assertEqual(self.db.runs.list_runs()[1], runs_before)  # the abandoned job did nothing
        self.assertEqual(artifact_files(self.db), files_before)


class RaceTests(EngineCase):
    """Two threads at one run. Each order is forced: the first holds the run's lock in a hook, the second is
    noted as called, then the first goes on. And each pair once more truly at the same time, many times."""

    def test_a_cancel_right_after_the_run_is_stored_finds_the_one_run(self):
        made = []
        construct = engine_module._Run.__init__

        def counting(run, engine, row, *args, **kwargs):
            construct(run, engine, row, *args, **kwargs)
            if not run.terminal:  # one made of a run already ended, to answer a late cancel, is not kept
                made.append(row['id'])
        enqueue = self.engine._enqueue

        def cancel_first(run):  # between the row's commit and the queue
            joined(*in_thread(self.engine.cancel_task, {'id': run.task_id}))
            return enqueue(run)
        with patch.object(engine_module._Run, '__init__', counting):
            with patch.object(self.engine, '_enqueue', cancel_first):
                for number in range(10):
                    task_id = self.start([[finishing]], text=f'Question {number}')['id']
                    with self.subTest(number=number):
                        self.assertEqual(self.reach(task_id, rec.CANCELED)['id'], task_id)
                        events = self.assertWellFormed(task_id)
                        self.assertEqual(events[0]['input']['messages'][0]['content'],
                                         [ev.text_part(f'Question {number}')])
            # The window the registration closes: the row is committed and the start still holds the run's lock.
            write = Engine.write
            for number in range(5):
                committed, cancelling = Hold(lambda *args, **kwargs: threading.current_thread().name == 'TestStarter'), threading.Event()

                def written(engine, *args, **kwargs):
                    value = write(engine, *args, **kwargs)
                    committed.wrap(lambda: None)()
                    return value
                context = str(uuid.uuid4())
                self.kinds['tool'].script(context, [[finishing]])
                with patch.object(Engine, 'write', written), \
                        patch.object(engine_module._Run, 'cancel', noting(engine_module._Run.cancel, cancelling)):
                    starting = in_thread(self.engine.send, rec.send_params(user(f'Held {number}', context), TOOL),
                                         name='TestStarter')
                    committed.wait()
                    row = self.db.runs.list_runs(context)[0][0]
                    stopping = in_thread(self.engine.cancel_task, {'id': row['id']}, name='TestCanceller')
                    self.assertTrue(cancelling.wait(WAIT))
                    committed.release()
                    self.assertEqual(joined(*starting)['id'], row['id'])
                    self.assertEqual(joined(*stopping)['status']['state'], rec.CANCELED)
                with self.subTest(held=number):
                    events = self.assertWellFormed(row['id'])
                    self.assertEqual(events[0]['input']['messages'][0]['content'], [ev.text_part(f'Held {number}')])
                    self.assertEqual(self.state(row['id']), rec.CANCELED)
            for number in range(20):  # and racing, with no hook: cancelled as soon as the row is there
                context = str(uuid.uuid4())
                self.kinds['tool'].script(context, [[finishing]])
                params = rec.send_params(user(f'Race {number}', context), TOOL)
                thread, outcome = in_thread(self.engine.send, params)
                row = until(lambda: self.db.runs.list_runs(context)[0])[0]
                try:
                    self.engine.cancel_task({'id': row['id']})
                except TaskNotCancelableError:
                    pass
                self.assertEqual(joined(thread, outcome)['id'], row['id'])
                with self.subTest(race=number):
                    self.assertIn(self.reach(row['id'], rec.CANCELED, rec.COMPLETED)['status']['state'],
                                  (rec.CANCELED, rec.COMPLETED))
                    events = self.assertWellFormed(row['id'])
                    self.assertEqual(events[0]['input']['messages'][0]['content'], [ev.text_part(f'Race {number}')])
        until(lambda: self.engine.idle)
        self.assertEqual(len(made), len(set(made)))  # one run in memory for each task

    def test_a_pause_asked_as_the_stretch_ends_does_not_reach_the_next_stretch(self):
        gate, ended, steps = Gate(), threading.Event(), []
        task_id = self.start([[gate, asking((ev.QUESTION, 'Which?'))],
                              [lambda c: steps.append('second'), safe_point, finishing]])['id']
        gate.wait_reached()
        end, ask_pause = engine_module._Run.end, engine_module._Run.ask_pause

        def ending(run, outcome):
            end(run, outcome)
            ended.set()

        def asking_late(run):  # the pause was looked at; the stretch ends before it is taken
            gate.open()
            ended.wait(WAIT)
            return ask_pause(run)
        with patch.object(engine_module._Run, 'end', ending), patch.object(engine_module._Run, 'ask_pause', asking_late):
            with self.assertRaises(UnsupportedOperationError):
                self.engine.pause({'taskId': task_id})
        task = self.reach(task_id, rec.INPUT_REQUIRED)
        asked = self.stored(task_id)[-1][1]['outcome']['interrupts']
        self.engine.send(answer(task_id, [ev.resume_entry(asked[0]['id'])], int(task['generation'])))
        self.reach(task_id, rec.COMPLETED)
        self.assertEqual(steps, ['second'])

    def one_closing(self, task_id):
        events = self.assertWellFormed(task_id)
        closing = [e for e in events if e['type'] in (ev.RUN_FINISHED, ev.RUN_ERROR)]
        self.assertEqual(len(closing), 1)
        return closing[0]

    def test_cancel_and_the_kind_finishing(self):
        for first in ('cancel', 'finish'):
            with self.subTest(first=first):
                cancelling = threading.Event()
                # cancel first: the kind has returned and not yet taken the lock; finish first: its ending holds it.
                hold, where = Hold(), 'end' if first == 'cancel' else '_end'
                with patch.object(engine_module._Run, where, hold.wrap(getattr(engine_module._Run, where))), \
                        patch.object(engine_module._Run, 'cancel', noting(engine_module._Run.cancel, cancelling)):
                    task_id = self.start([[finishing]])['id']
                    hold.wait()
                    thread, outcome = in_thread(self.engine.cancel_task, {'id': task_id})
                    if first == 'cancel':
                        self.assertEqual(joined(thread, outcome)['status']['state'], rec.CANCELED)
                        hold.release()
                    else:
                        self.assertTrue(cancelling.wait(WAIT))  # the cancel is under way while the ending holds the lock
                        hold.release()
                        self.assertIsInstance(joined(thread, outcome), TaskNotCancelableError)
                until(lambda: self.engine.idle)
                closing = self.one_closing(task_id)
                if first == 'cancel':
                    self.assertEqual((self.state(task_id), closing['outcome']), (rec.CANCELED, ev.cancelled()))
                else:
                    self.assertEqual((self.state(task_id), closing['outcome']), (rec.COMPLETED, ev.success()))

    def test_cancel_and_the_kind_finishing_at_the_same_time(self):
        seen = set()
        for number in range(20):
            barrier = threading.Barrier(2)

            def together(context, barrier=barrier):
                barrier.wait(WAIT)
                return context.finish()
            task_id = self.start([[together]])['id']
            barrier.wait(WAIT)
            try:
                self.engine.cancel_task({'id': task_id})
            except TaskNotCancelableError:
                pass
            state = self.reach(task_id, rec.CANCELED, rec.COMPLETED)['status']['state']
            seen.add(state)
            with self.subTest(number=number):
                self.one_closing(task_id)
        until(lambda: self.engine.idle)
        sys.stderr.write(f'\ncancel and finish at once: ended {sorted(seen)}\n')

    def answerable(self, then):
        task_id = self.start([[asking((ev.QUESTION, 'Which?'))], then])['id']
        task = self.reach(task_id, rec.INPUT_REQUIRED)
        asked = self.stored(task_id)[-1][1]['outcome']['interrupts']
        return task_id, answer(task_id, [ev.resume_entry(asked[0]['id'])], int(task['generation']))

    def test_cancel_and_an_answer(self):
        for first in ('answer', 'cancel'):
            with self.subTest(first=first):
                task_id, params = self.answerable([Gate(), finishing])
                called = threading.Event()
                if first == 'answer':  # the answer is checked, under the run's lock
                    hold = Hold()
                    with patch.object(Engine, '_check_answers', hold.wrap(Engine._check_answers)), \
                            patch.object(engine_module._Run, 'cancel', noting(engine_module._Run.cancel, called)):
                        answering_call = in_thread(self.engine.send, params)
                        hold.wait()
                        cancelling = in_thread(self.engine.cancel_task, {'id': task_id}, name='TestCanceller')
                        self.assertTrue(called.wait(WAIT))
                        hold.release()
                        self.assertEqual(joined(*answering_call)['id'], task_id)
                        joined(*cancelling)
                else:                  # the cancel closes the stretch, under the run's lock
                    hold = Hold(lambda run, mode, *args: mode == 'cancel')
                    with patch.object(engine_module._Run, '_close_open', hold.wrap(engine_module._Run._close_open)), \
                            patch.object(Engine, '_answer', noting(Engine._answer, called)):
                        cancelling = in_thread(self.engine.cancel_task, {'id': task_id}, name='TestCanceller')
                        hold.wait()
                        answering_call = in_thread(self.engine.send, params)
                        self.assertTrue(called.wait(WAIT))
                        hold.release()
                        joined(*cancelling)
                        # Refused: by the state when it read the row after the cancel, by the generation when before.
                        self.assertIsInstance(joined(*answering_call),
                                              (UnsupportedOperationError, TaskGenerationMismatchError))
                until(lambda: self.engine.idle)
                self.assertEqual(self.state(task_id), rec.CANCELED)
                events = self.assertWellFormed(task_id)
                started = [e for e in events if e['type'] == ev.RUN_STARTED]
                self.assertEqual(len(started), 2)
                status = ev.RESOLVED if first == 'answer' else ev.CANCELLED
                self.assertEqual([entry['status'] for entry in started[1]['input']['resume']], [status])

    def test_cancel_and_an_answer_at_the_same_time(self):
        for number in range(20):
            task_id, params = self.answerable([finishing])
            barrier = threading.Barrier(2)

            def at_once(call, argument):
                barrier.wait(WAIT)
                return call(argument)
            answering_call = in_thread(at_once, self.engine.send, params)
            cancelling = in_thread(at_once, self.engine.cancel_task, {'id': task_id}, name='TestCanceller')
            answered, cancelled = joined(*answering_call), joined(*cancelling)
            with self.subTest(number=number):
                state = self.reach(task_id, rec.CANCELED, rec.COMPLETED)['status']['state']
                if isinstance(answered, EngineError):  # the cancel came first: the generation, or the state, refuses it
                    self.assertIsInstance(answered, (TaskGenerationMismatchError, UnsupportedOperationError))
                    self.assertEqual(state, rec.CANCELED)
                if isinstance(cancelled, EngineError):  # the answered stretch finished first
                    self.assertIsInstance(cancelled, TaskNotCancelableError)
                    self.assertEqual(state, rec.COMPLETED)
                self.one_closing_or_waits(task_id)
        until(lambda: self.engine.idle)

    def one_closing_or_waits(self, task_id):
        events = self.assertWellFormed(task_id)
        last = [e for e in events if e['type'] in (ev.RUN_FINISHED, ev.RUN_ERROR)][-1]
        self.assertIn(last['outcome'], (ev.cancelled(), ev.success()))

    def test_an_interrupt_expiring_and_an_answer(self):
        # A long wait, and the expiry fired by hand: the order is the test's, not the clock's.
        for first in ('answer', 'expiry'):
            with self.subTest(first=first):
                resumed, refused = [], Gate()
                then = [lambda c: resumed.append(c.resume)] + ([refused] if first == 'expiry' else []) + [finishing]
                task_id, params = self.answerable(then)
                closing = self.stored(task_id)[-1][0]
                called = threading.Event()
                if first == 'answer':  # the answer holds the run's lock when the expiry comes
                    hold = Hold()
                    with patch.object(Engine, '_check_answers', hold.wrap(Engine._check_answers)):
                        answering_call = in_thread(self.engine.send, params)
                        hold.wait()
                        expiring = in_thread(noting(self.engine._expire, called), task_id, closing, name='TestExpiry')
                        self.assertTrue(called.wait(WAIT))
                        hold.release()
                        self.assertEqual(joined(*answering_call)['id'], task_id)
                        joined(*expiring)
                else:                  # the expiry opens the stretch, under the run's lock
                    hold = Hold(lambda *args, **kwargs: threading.current_thread().name == 'TestExpiry')
                    with patch.object(engine_module._Run, 'open_stretch', hold.wrap(engine_module._Run.open_stretch)), \
                            patch.object(Engine, '_answer', noting(Engine._answer, called)):
                        expiring = in_thread(self.engine._expire, task_id, closing, name='TestExpiry')
                        hold.wait()
                        answering_call = in_thread(self.engine.send, params)
                        self.assertTrue(called.wait(WAIT))
                        hold.release()
                        joined(*expiring)
                        # The expiry moved the task on: the answer, sent against the generation it saw, is refused.
                        self.assertIsInstance(joined(*answering_call), TaskGenerationMismatchError)
                    refused.open()  # the second stretch was held until the answer was refused
                self.reach(task_id, rec.COMPLETED)
                status = ev.RESOLVED if first == 'answer' else ev.CANCELLED
                self.assertEqual([[entry['status'] for entry in given] for given in resumed], [[status]])
                self.assertEqual(self.types(task_id).count(ev.RUN_STARTED), 2)
                self.assertWellFormed(task_id)


class StopRaceTests(EngineCase):
    def test_an_answer_racing_the_engine_stop_leaves_the_run_waiting(self):
        task_id = self.start([[asking((ev.QUESTION, 'Which?'))], [finishing]])['id']
        task = self.reach(task_id, rec.INPUT_REQUIRED)
        asked = self.stored(task_id)[-1][1]['outcome']['interrupts']
        params = answer(task_id, [ev.resume_entry(asked[0]['id'])], int(task['generation']))
        hold = Hold()
        with patch.object(Engine, '_check_answers', hold.wrap(Engine._check_answers)):
            answering_call = in_thread(self.engine.send, params)
            hold.wait()  # the answer has passed every check before this one, and holds the run's lock
            stopping = in_thread(self.engine.stop)
            until(lambda: self.engine.stopped)
            hold.release()
            self.assertIsInstance(joined(*answering_call), UnsupportedOperationError)
            self.assertEqual(joined(*stopping), [])
        self.assertEqual(self.state(task_id), rec.INPUT_REQUIRED)
        self.restart()
        self.assertEqual(self.state(task_id), rec.INPUT_REQUIRED)
        self.engine.send(params)
        self.reach(task_id, rec.COMPLETED)
        self.assertWellFormed(task_id)

    def test_reading_a_run_back_from_its_log_does_not_hold_up_the_storage(self):
        task_id = self.start([[asking((ev.QUESTION, 'Which?'))], [finishing]])['id']
        self.reach(task_id, rec.INPUT_REQUIRED)
        self.restart()  # the waiting run is no longer in memory: a cancel reads it back from the log
        hold = Hold(lambda *args: threading.current_thread().name == 'TestCaller')
        with patch.object(engine_module._Run, '_rebuild', hold.wrap(engine_module._Run._rebuild)):
            cancelling = in_thread(self.engine.cancel_task, {'id': task_id})
            hold.wait()
            other = self.start([[finishing]])['id']  # its writes tell the listeners, under the engine's lock
            self.reach(other, rec.COMPLETED)
            hold.release()
            self.assertEqual(joined(*cancelling)['status']['state'], rec.CANCELED)
        self.assertWellFormed(task_id)


class AcceptTests(EngineCase):
    """Accepting a request is one transaction: a failure at any step inside it leaves the database as it was."""

    TABLES = ('sessions', 'runs', 'run_changes', 'artifacts', 'title_search')

    def counts(self):
        with self.db.runs._get_conn() as conn:
            return {table: conn.execute(f'SELECT count(*) FROM {table}').fetchone()[0] for table in self.TABLES}

    def after(self, name, when=lambda *args, **kwargs: True):
        """Fail just after `name` has done its part, inside the transaction."""
        target = self.db.runs.artifacts if name == 'add' else self.db.runs
        original = getattr(target, name)

        def failing(*args, **kwargs):
            result = original(*args, **kwargs)
            if when(*args, **kwargs):
                raise OSError(f'The disk is full after {name} (a test)')
            return result
        return patch.object(target, name, failing)

    def before_first_change(self, context):
        """Fail as the first change of a run in `context` is stamped: the run's row is in, its change not yet.
        Only that stamp fails; any other, from any thread, goes through."""
        stamp = run_store_module.records.stamp

        def failing(change, generation, *args, **kwargs):
            if generation == 1 and change.get('task', {}).get('contextId') == context:
                raise OSError('The disk is full after the run (a test)')
            return stamp(change, generation, *args, **kwargs)
        return patch.object(run_store_module.records, 'stamp', failing)

    def steps(self, context, rejected=False):
        state = rec.REJECTED if rejected else None
        return {'session': self.after('_insert_session'),
                'run': self.before_first_change(context),
                'message change': self.after('_change', lambda _c, _r, change, _a: 'messageUpdate' in change.record),
                'last change': self.after('_change', lambda _c, _r, change, _a: change.state == state
                                          and 'messageUpdate' not in change.record),
                'artifact row': self.after('add')}

    def check_each_step(self, record, rejected):
        picture = rec.raw_part(b'\x89PNG\r\n\x1a\n' + b'a picture', 'image/png', 'photo.png')
        writer = self.runtime.context.storage.writer
        for existing in (False, True):
            for step in self.steps(None, rejected):
                if (step == 'session' and existing) or (step == 'last change' and not rejected):
                    continue
                with self.subTest(step=step, existing_session=existing):
                    until(lambda: self.engine.idle and writer.idle)  # nothing of the last subtest still to write
                    context = str(uuid.uuid4())
                    fault = self.steps(context, rejected)[step]
                    if existing:
                        self.db.runs.create_session(context, 'tool', 'Kept')
                    for name in ('tool', record['kind']):
                        self.kinds[name].script(context, [[finishing]])
                    before, files = self.counts(), artifact_files(self.db)
                    params = rec.send_params(user(context_id=context, parts=[rec.text_part('Hi'), picture]), record)
                    with fault, self.assertRaises(EngineError) as raised:
                        self.engine.send(params)
                    self.assertEqual(raised.exception.code, -32603)
                    self.assertEqual(self.counts(), before)
                    self.assertEqual(artifact_files(self.db), files)  # the attachment's file is gone
                    task = self.engine.send(rec.send_params(user(context_id=context), TOOL))
                    self.reach(task['id'], rec.COMPLETED)
                    self.assertWellFormed(task['id'])

    def test_a_failure_at_any_step_of_accepting_a_request_leaves_nothing(self):
        self.check_each_step(TOOL, rejected=False)

    def test_a_failure_at_any_step_of_rejecting_a_request_leaves_nothing(self):
        self.check_each_step(rec.request_record('chat', target=rec.target('nowhere', 'm')), rejected=True)

    def test_a_file_of_a_sent_draft_that_cannot_be_removed_ends_no_run(self):
        """The run is stored by then, and the file is a stray: it goes as the daemon starts again (`ArtifactStore.sweep`)."""
        store_reads.keep_draft(self.db.runs, dict(id='draft', mode='decision', session_id=None, text='Written', settings={}, targets=[], revision=2),
                               [(b'\x89PNG\r\n\x1a\n left out', 'image/png')])
        left, = store_reads.draft_with_files(self.db.runs, 'draft')['files']
        context, remove = str(uuid.uuid4()), os.unlink
        self.kinds['tool'].script(context, [[finishing]])
        picture = rec.raw_part(b'\x89PNG\r\n\x1a\n' + b'a picture', 'image/png', 'photo.png')
        message = rec.message(str(uuid.uuid4()), rec.ROLE_USER, [rec.text_part('Hi'), picture], context_id=context, metadata=rec.draft_metadata('draft', 2))

        def refused(path, *args, **kwargs):
            if left['id'] in str(path):
                raise PermissionError('Not allowed (a test)')
            return remove(path, *args, **kwargs)
        with patch('os.unlink', refused), self.assertLogs('src', 'ERROR'):
            task = self.engine.send(rec.send_params(message, TOOL))
        self.reach(task['id'], rec.COMPLETED)
        with self.db._get_conn() as conn:
            taken, = [row[0] for row in conn.execute('SELECT id FROM artifacts WHERE run_id=?', (task['id'],))]
        self.assertIn(b'a picture', self.db.artifacts.read(taken))
        with patch('os.unlink', refused), self.assertLogs('src', 'ERROR'):
            self.restart()  # which it stops no more than the run
        self.assertEqual(len(artifact_files(self.db)), 2)
        self.restart()
        self.assertEqual(len(artifact_files(self.db)), 1)  # the stray is gone

    def unread(self, then=lambda _task_id: None):
        """The first read of a task fails, as on a disk that answers no more; what it would have given."""
        read, asked = Engine._task, []

        def task(engine, task_id):
            if not asked:
                asked.append(read(engine, task_id))
                then(task_id)
                raise sqlite3.OperationalError('disk I/O error (a test)')
            return read(engine, task_id)
        patched = patch.object(Engine, '_task', task)
        patched.start()
        self.addCleanup(patched.stop)
        return asked

    def test_a_run_that_is_stored_is_begun_and_answered_also_where_it_cannot_be_read(self):
        for existing in (False, True):
            with self.subTest(existing_session=existing):
                context = str(uuid.uuid4())
                if existing:
                    self.db.runs.create_session(context, 'tool', 'Kept')
                gate = Gate()
                self.addCleanup(gate.open)
                self.kinds['tool'].script(context, [[gate, finishing]])
                asked = self.unread()
                with self.assertLogs('src.engine.engine', 'ERROR'):
                    task = self.engine.send(rec.send_params(user(context_id=context), TOOL))
                self.assertEqual((task, task['status']['state']), (asked[0], rec.SUBMITTED))
                gate.wait_reached()
                with self.assertRaises(UnsupportedOperationError) as busy:
                    self.engine.send(rec.send_params(user(context_id=context), TOOL))
                self.assertEqual(busy.exception.data, {'reason': names.SESSION_BUSY})
                gate.open()
                self.reach(task['id'], rec.COMPLETED)
                self.assertWellFormed(task['id'])
                self.reach(self.engine.send(rec.send_params(user(context_id=context), TOOL))['id'], rec.COMPLETED)

    def test_one_that_was_stopped_or_deleted_before_it_could_be_read_is_over(self):
        for deleted in (False, True):
            with self.subTest(deleted=deleted):
                context, engine = str(uuid.uuid4()), getattr(self.engine, 'inner', self.engine)
                self.kinds['tool'].script(context, [[finishing]])
                asked = self.unread(lambda task_id, context=context, deleted=deleted: engine.delete_session({'contextId': context}) if deleted
                                    else engine._runs[task_id].cancel())
                with self.assertLogs('src.engine.engine', 'ERROR'):
                    self.assertEqual(self.engine.send(rec.send_params(user(context_id=context), TOOL)), asked[0])
                if deleted:
                    self.assertIsNone(self.db.runs.get_session(context))
                else:
                    self.reach(asked[0]['id'], rec.CANCELED)
                until(lambda engine=engine: engine.idle)
                self.assertEqual((engine._runs, engine._feeds, self.kinds['tool'].contexts), ({}, {}, []))

    def test_a_rejected_request_that_cannot_be_read_is_answered_with_why_and_is_over_as_any(self):
        asked, engine = self.unread(), getattr(self.engine, 'inner', self.engine)
        with self.assertLogs('src.engine.engine', 'ERROR'):
            task = self.engine.send(rec.send_params(user(), rec.request_record('chat', target=rec.target('nowhere', 'm'))))
        self.assertEqual((task, task['status']['state'], engine._feeds), (asked[0], rec.REJECTED, {}))
        self.assertTrue(task['status']['message']['parts'][0]['text'])

    def test_a_rejected_request_is_stored_whole_in_one_transaction(self):
        before = self.counts()
        task = self.engine.send(rec.send_params(user(), rec.request_record('chat', target=rec.target('nowhere', 'm'))))
        self.assertEqual(task['status']['state'], rec.REJECTED)
        after = self.counts()
        self.assertEqual({table: after[table] - before[table] for table in self.TABLES},
                         {'sessions': 1, 'runs': 1, 'run_changes': 3, 'artifacts': 0, 'title_search': 1})


def after_call(function, hold):
    """`function`, then the hold (when its `when` says so)."""
    def called(*args, **kwargs):
        value = function(*args, **kwargs)
        hold.wrap(lambda: None)()
        return value
    return called


def on_thread(name):
    return lambda *args, **kwargs: threading.current_thread().name == name


class PieceTests(EngineCase):
    def test_every_piece_a_reader_was_sent_is_in_the_text_kept_when_a_cancel_closes_the_message(self):
        for number in range(20):
            started = threading.Event()

            def write(context):
                message = context.text()
                for piece in itertools.count():
                    message.write(f'{piece} ')
                    if piece == 3:
                        started.set()
            gate = Gate()
            task_id = self.start([[gate, write]])['id']
            gate.wait_reached()
            reader = Reader(self.engine, task_id)
            gate.open()
            self.assertTrue(started.wait(WAIT))
            self.engine.cancel_task({'id': task_id})
            reader.wait()
            rows = self.db.runs.read_events(task_id)
            start = next(row for row in rows if row['type'] == ev.TEXT_MESSAGE_START)
            with self.subTest(number=number):
                self.assertEqual(reader.texts[(ev.TEXT_MESSAGE_START, start['event']['messageId'])], start['content'])
                self.assertWellFormed(task_id)


class ToolsFailureTests(EngineCase):
    """A kind that cannot say what tools it offers: the run fails cleanly, or its closing stretch does without."""

    def broken(self, thread=None):
        def tools(record):
            if thread is None or threading.current_thread().name.startswith(thread):
                raise RuntimeError('The kind cannot say what tools it has')
            return None
        return patch.object(self.kinds['tool'], 'tools', tools)

    def waiting(self):
        task_id = self.start([[asking((ev.QUESTION, 'Which?'))], [finishing]])['id']
        task = self.reach(task_id, rec.INPUT_REQUIRED)
        asked = self.stored(task_id)[-1][1]['outcome']['interrupts']
        return task_id, answer(task_id, [ev.resume_entry(asked[0]['id'])], int(task['generation']))

    def test_the_run_it_was_to_start_fails(self):
        with self.broken():
            task_id = self.start([[finishing]])['id']
            self.reach(task_id, rec.FAILED)
        self.assertEqual(self.types(task_id), [ev.RUN_ERROR])
        self.assertWellFormed(task_id)

    def test_a_stretch_an_answer_opened_fails_on_the_worker(self):
        task_id, params = self.waiting()
        with self.broken(thread='TureenEngineRun'):
            self.engine.send(params)
            self.reach(task_id, rec.FAILED)
        self.assertEqual(self.types(task_id)[-2:], [ev.RUN_STARTED, ev.RUN_ERROR])
        self.assertWellFormed(task_id)

    def test_an_answer_fails_the_run_cleanly(self):
        task_id, params = self.waiting()
        with self.broken():
            self.assertEqual(self.engine.send(params)['status']['state'], rec.FAILED)
        self.assertEqual(self.types(task_id)[-1], ev.RUN_ERROR)
        self.assertWellFormed(task_id)

    def test_an_expiry_fails_the_run_cleanly(self):
        task_id, _params = self.waiting()
        with self.broken():
            self.engine._expire(task_id, self.stored(task_id)[-1][0])
        self.assertEqual(self.state(task_id), rec.FAILED)
        self.assertWellFormed(task_id)

    def test_a_cancel_closes_the_run_without_them(self):
        task_id, _params = self.waiting()
        with self.broken():
            self.assertEqual(self.engine.cancel_task({'id': task_id})['status']['state'], rec.CANCELED)
        self.assertEqual(self.types(task_id)[-2:], [ev.RUN_STARTED, ev.RUN_FINISHED])
        self.assertWellFormed(task_id)


class ExpiryRetryTests(EngineCase):
    def waiting(self, resumed):
        task_id = self.start([[asking((ev.QUESTION, 'Which?'))], [lambda c: resumed.append(c.resume), finishing]])['id']
        task = self.reach(task_id, rec.INPUT_REQUIRED)
        asked = self.stored(task_id)[-1][1]['outcome']['interrupts']
        params = answer(task_id, [ev.resume_entry(asked[0]['id'])], int(task['generation']))
        return task_id, params, self.stored(task_id)[-1][0]

    def test_an_expiry_that_cannot_be_written_leaves_the_run_answerable(self):
        resumed = []
        task_id, params, closing = self.waiting(resumed)
        with patch.object(engine_module, 'EXPIRY_RETRY_SECONDS', 60), \
                refusing(self.db.runs, 'append_event', event_is(ev.RUN_STARTED)):
            self.engine._expire(task_id, closing)
        self.assertIsNone(self.engine._runs[task_id].fault)
        self.assertEqual(self.state(task_id), rec.INPUT_REQUIRED)
        self.engine.send(params)
        self.reach(task_id, rec.COMPLETED)
        self.assertEqual([[entry['status'] for entry in given] for given in resumed], [[ev.RESOLVED]])
        self.assertWellFormed(task_id)

    def test_an_expiry_that_cannot_be_written_is_tried_again(self):
        resumed = []
        task_id, _params, closing = self.waiting(resumed)
        with patch.object(engine_module, 'EXPIRY_RETRY_SECONDS', 0.05), \
                refusing(self.db.runs, 'append_event', event_is(ev.RUN_STARTED)):
            self.engine._expire(task_id, closing)
            self.assertEqual(self.state(task_id), rec.INPUT_REQUIRED)
            self.reach(task_id, rec.COMPLETED)
        self.assertEqual([[entry['status'] for entry in given] for given in resumed], [[ev.CANCELLED]])
        self.assertWellFormed(task_id)


class BusyWriterTests(EngineCase):
    """A writer that is healthy and busy with another store's long job: writes wait, a stop does not."""

    def hold_writer(self):
        started, release = threading.Event(), threading.Event()

        def long_job():  # a rebuild, a sweep
            started.set()
            release.wait(WAIT * 3)
        self.runtime.context.storage.writer.submit(long_job)
        self.assertTrue(started.wait(WAIT))
        self.addCleanup(release.set)
        return release

    def test_an_ordinary_write_waits_for_as_long_as_the_writer_is_busy(self):
        gate = Gate()
        task_id = self.start([[gate, finishing]])['id']
        gate.wait_reached()
        release = self.hold_writer()
        thread, outcome = in_thread(self.engine.cancel_task, {'id': task_id})
        thread.join(0.5)
        self.assertTrue(thread.is_alive())  # waiting, not refused
        release.set()
        self.assertEqual(joined(thread, outcome)['status']['state'], rec.CANCELED)
        self.assertWellFormed(task_id)

    def test_stop_with_a_busy_writer_is_bounded_and_a_restart_closes_the_runs(self):
        gate = Gate()
        task_id = self.start([[gate, finishing]])['id']
        gate.wait_reached()
        reader = Reader(self.engine, task_id)
        until(lambda: reader.stored)
        release = self.hold_writer()
        with patch.object(engine_module, 'STOP_SECONDS', 1.0):
            began = time.monotonic()
            self.assertEqual(self.engine.stop(), [])
            self.assertLess(time.monotonic() - began, 1.0 + engine_module.JOIN_GRACE_SECONDS + 8.0)
        reader.wait('unclosed')
        release.set()
        writer = self.runtime.context.storage.writer
        until(lambda: writer.idle)
        self.assertEqual(self.db.runs.get_run(task_id)['state'], rec.WORKING)  # the abandoned close never ran
        self.restart()
        self.assertEqual(self.state(task_id), rec.FAILED)
        self.assertEqual(self.assertWellFormed(task_id)[-1]['code'], 'interrupted')


class StoppingStreamTests(EngineCase):
    """A stream asked for just as the engine stops is closed, not left open."""

    def held_after_the_check(self):
        hold = Hold(on_thread('TestCaller'))
        return hold, patch.object(Engine, '_check_open', after_call(Engine._check_open, hold))

    def test_a_subscription(self):
        task_id = self.start([[asking((ev.QUESTION, 'Which?'))], [finishing]])['id']
        self.reach(task_id, rec.INPUT_REQUIRED)
        hold, held = self.held_after_the_check()
        closed = []
        with held:
            subscribing = in_thread(self.engine.subscribe_events, {'taskId': task_id}, lambda item: None, closed.append)
            hold.wait()
            self.engine.stop()
            hold.release()
            joined(*subscribing)
        until(lambda: closed)
        self.assertEqual(closed[0]['reason'], 'stopped')
        until(lambda: engine_threads(self.before) == [])

    def test_a_listener(self):
        hold, held = self.held_after_the_check()
        with held:
            listening = in_thread(self.engine.listen, lambda item: None)
            hold.wait()
            self.engine.stop()
            hold.release()
            joined(*listening)
        until(lambda: engine_threads(self.before) == [])


class StaleReadTests(EngineCase):
    """A run read back from its log while another thread's run ends it is not kept, and its reader is not stranded."""

    def waiting(self):
        task_id = self.start([[asking((ev.QUESTION, 'Which?'))], [finishing]])['id']
        task = self.reach(task_id, rec.INPUT_REQUIRED)
        asked = self.stored(task_id)[-1][1]['outcome']['interrupts']
        return task_id, answer(task_id, [ev.resume_entry(asked[0]['id'])], int(task['generation']))

    def test_a_feed_made_from_a_row_the_run_has_moved_past(self):
        task_id, _params = self.waiting()
        self.restart()  # the waiting run is no longer in memory
        hold = Hold(on_thread('TestCaller'))
        with patch.object(engine_module, 'Feed', hold.wrap(engine_module.Feed)):
            joining = in_thread(Reader, self.engine, task_id)
            hold.wait()  # the subscriber has read the row, waiting, and not yet kept its feed
            self.engine.cancel_task({'id': task_id})  # another thread's run ends it, and its feed is dropped
            hold.release()
            reader = joined(*joining)
        reader.wait()
        self.assertEqual(reader.stored, self.stored(task_id))
        self.assertNotIn(task_id, self.engine._feeds)

    def test_a_run_made_from_a_row_the_run_has_moved_past(self):
        task_id, params = self.waiting()
        self.restart()
        hold = Hold(on_thread('TestCaller'))
        with patch.object(engine_module._Run, '__init__', after_call(engine_module._Run.__init__, hold)):
            cancelling = in_thread(self.engine.cancel_task, {'id': task_id})
            hold.wait()  # the cancel has made its run from the log, not yet kept it
            self.engine.send(params)  # another run, made on this thread, answers; the run finishes
            self.reach(task_id, rec.COMPLETED)
            until(lambda: self.engine.idle)
            hold.release()
            self.assertIsInstance(joined(*cancelling), TaskNotCancelableError)
        self.assertNotIn(task_id, self.engine._runs)
        self.assertEqual(self.assertWellFormed(task_id)[-1]['outcome'], ev.success())

    def test_a_run_the_store_says_is_finished_is_marked_so_and_forgotten(self):
        task_id, _params = self.waiting()
        live = self.engine._runs[task_id]
        row = self.db.runs.get_run(task_id)
        stale = engine_module._Run(self.engine, row, self.kinds['tool'], live.feed)
        with self.engine._lock:
            self.engine._runs[task_id] = stale
        self.assertEqual(live.cancel(), 'cancelled')  # the store has it finished; the stale run does not know
        with self.assertRaises(RunFinished):
            stale.cancel()
        self.assertTrue(stale.terminal)
        self.assertNotIn(task_id, self.engine._runs)


class HygieneTests(EngineCase):
    def test_following_finished_runs_keeps_nothing(self):
        done = []
        for _number in range(3):
            task_id = self.start([[finishing]])['id']
            self.reach(task_id, rec.COMPLETED)
            done.append(task_id)
        until(lambda: self.engine.idle)
        kept = len(self.engine._feeds)
        for _round in range(20):
            for task_id in done:
                Reader(self.engine, task_id).wait()
                ended = threading.Event()
                self.engine.subscribe_task({'id': task_id}, lambda item: None, lambda record: ended.set())
                self.assertTrue(ended.wait(WAIT))
        self.assertEqual(len(self.engine._feeds), kept)
        self.assertEqual(kept, 0)

    def test_a_kind_that_raises_what_is_not_an_exception_fails_and_the_workers_go_on(self):
        tasks = [self.start([[raises(Fatal('Gone'))]])['id'] for _n in range(engine_module.MAX_RUNNING + 1)]
        for task_id in tasks:
            self.assertEqual(self.reach(task_id, rec.FAILED)['status']['message']['parts'][0]['text'], 'Gone')
            self.assertWellFormed(task_id)
        workers = [name for name in engine_threads(self.before) if name.startswith('TureenEngineRun')]
        self.assertEqual(len(workers), engine_module.MAX_RUNNING)
        self.reach(self.start([[finishing]])['id'], rec.COMPLETED)

    def test_a_queued_run_counts_as_busy(self):
        gates = [Gate() for _n in range(engine_module.MAX_RUNNING)]
        tasks = [self.start([[gate, finishing]])['id'] for gate in gates]
        for gate in gates:
            gate.wait_reached()
        queued = self.start([[finishing]])['id']
        self.assertEqual(self.engine._busy, engine_module.MAX_RUNNING + 1)  # the queued one counts already
        self.assertFalse(self.engine.idle)
        for gate in gates:
            gate.open()
        for task_id in tasks + [queued]:
            self.reach(task_id, rec.COMPLETED)
        until(lambda: self.engine.idle)


class SpentTests(EngineCase):
    """What a kind says it has used so far is written on the event that closes the stretch when its own outcome
    says nothing: a stop's, a failure's, a fault's and a plain finish's."""

    USAGE = [ev.token_usage('ollama', 'one', 9, 3)]
    FIGURES = ev.figures(cost=ev.cost(0.5))

    def spend(self, context):
        context.spent(self.USAGE, self.FIGURES)

    def test_a_stop_keeps_what_was_spent(self):
        gate = Gate()
        task = self.start([[self.spend, gate, finishing]])
        gate.wait_reached()
        self.engine.cancel_task({'id': task['id']})
        self.reach(task['id'], rec.CANCELED)
        closing = self.stored(task['id'])[-1][1]
        self.assertEqual((closing['outcome'], closing['usage'], closing['metadata']),
                         (ev.cancelled(), self.USAGE, self.FIGURES))
        self.assertWellFormed(task['id'])

    def test_figures_given_as_a_function_are_had_as_the_stretch_closes(self):
        gate = Gate()
        asked = []

        def later():
            asked.append(True)
            return ev.figures(elapsed_seconds=float(len(asked)))
        task = self.start([[lambda context: context.spent(self.USAGE, later), gate, finishing]])
        gate.wait_reached()
        self.assertEqual(asked, [])  # not had until the stretch closes
        self.engine.cancel_task({'id': task['id']})
        self.reach(task['id'], rec.CANCELED)
        closing = self.stored(task['id'])[-1][1]
        self.assertEqual((closing['usage'], closing['metadata']), (self.USAGE, ev.figures(elapsed_seconds=1.0)))
        # One that raises leaves the figures out, and the stretch closes as it would.
        def broken():
            raise RuntimeError('No figures')
        task = self.start([[lambda context: context.spent(self.USAGE, broken), finishing]])
        self.reach(task['id'], rec.COMPLETED)
        closing = self.stored(task['id'])[-1][1]
        self.assertEqual(closing['usage'], self.USAGE)
        self.assertNotIn('metadata', closing)
        self.assertWellFormed(task['id'])

    def test_a_failure_a_fault_and_a_finish_keep_what_was_spent_unless_they_say_otherwise(self):
        own = [ev.token_usage('ollama', 'two', 1, 1)]
        endings = {
            'failed': (returns(lambda context: context.fail('No.')), rec.FAILED, self.USAGE),
            'raised': (raises(RuntimeError('Broken')), rec.FAILED, self.USAGE),
            'finished': (finishing, rec.COMPLETED, self.USAGE),
            'its own': (returns(lambda context: context.finish(usage=own)), rec.COMPLETED, own),
        }
        for name, (ending, state, usage) in endings.items():
            with self.subTest(ending=name):
                task = self.start([[self.spend, ending]])
                self.reach(task['id'], state)
                self.assertEqual(self.stored(task['id'])[-1][1]['usage'], usage)
        # Each stretch starts with nothing spent.
        task = self.start([[finishing]])
        self.reach(task['id'], rec.COMPLETED)
        self.assertNotIn('usage', self.stored(task['id'])[-1][1])

    def test_a_pause_an_ask_and_calls_left_to_the_user_keep_what_was_spent(self):
        endings = {
            'paused': ([self.spend, safe_point, finishing], lambda task_id: self.engine.pause({'taskId': task_id})),
            'asked': ([self.spend, asking((ev.QUESTION, 'Which?'))], None),
            'pending': ([self.spend, returns(lambda context: context.pending(
                [context.tool_call('get_weather', {'city': 'Leeds'}, call_id='c1')]))], None),
        }
        for name, (stretch, before) in endings.items():
            with self.subTest(ending=name):
                gate = Gate()
                task = self.start([[gate, *stretch]])
                gate.wait_reached()
                if before:
                    before(task['id'])
                gate.open()
                self.reach(task['id'], rec.INPUT_REQUIRED)
                closing = self.stored(task['id'])[-1][1]
                self.assertEqual((closing['type'], closing['usage'], closing['metadata']),
                                 (ev.RUN_FINISHED, self.USAGE, self.FIGURES))
                self.assertWellFormed(task['id'])

    def test_a_kind_reads_the_run_so_far_with_its_text(self):
        seen = []

        def said(context):
            with context.step('turn-1'):
                with context.text(name='A', metadata=ev.tureen_metadata(turn=0)) as message:
                    message.write('Blue ')
                    message.write('bells.')

        def read(context):
            seen.append(context.tree())
        task = self.start([[said, asking((ev.QUESTION, 'On?'))], [read, finishing]])
        asked = self.reach(task['id'], rec.INPUT_REQUIRED)
        interrupt = self.stored(task['id'])[-1][1]['outcome']['interrupts'][0]
        self.engine.send(answer(task['id'], [ev.resume_entry(interrupt['id'], payload={'answer': 'yes'})],
                                int(asked['generation'])))
        self.reach(task['id'], rec.COMPLETED)
        tree, = seen
        message = rd.find(tree, rd.MESSAGE, role='assistant')
        self.assertEqual((message['fields']['name'], message['fields']['text'], message['fields']['open'],
                          message['fields']['metadata']), ('A', 'Blue bells.', False, ev.tureen_metadata(turn=0)))
        self.assertEqual(rd.find(tree, rd.STEP)['fields']['name'], 'turn-1')
        # The stretch reading it is there too, as begun.
        self.assertEqual([s['fields']['state'] for s in rd.find_all(tree, rd.STRETCH)], [rd.WAITING, rd.WORKING])

    def test_the_last_said_counts_and_it_may_be_said_from_any_thread(self):
        def spend_twice(context):
            thread = threading.Thread(target=lambda: context.spent([ev.token_usage('ollama', 'one', 1, 1)]))
            thread.start()
            thread.join(WAIT)
            context.spent(self.USAGE)
        task = self.start([[spend_twice, finishing]])
        self.reach(task['id'], rec.COMPLETED)
        self.assertEqual(self.stored(task['id'])[-1][1]['usage'], self.USAGE)

    def test_each_stretch_says_its_own_and_the_run_holds_them_added_up(self):
        """Usage on a closing event is its stretch's; the run's row, and the task's reader, hold the run's: what
        each stretch said, added up, whatever ended it. A stop of a waiting run adds nothing and wipes nothing."""
        two = [ev.token_usage('ollama', 'one', 1, 2), ev.token_usage('ollama', 'two', 4, 4)]
        added = [ev.token_usage('ollama', 'one', 10, 5), ev.token_usage('ollama', 'two', 4, 4)]

        def spend(usage):
            return lambda context: context.spent(usage)
        task = self.start([[spend(self.USAGE), asking((ev.QUESTION, 'On?'))], [spend(two), finishing]])
        asked = self.reach(task['id'], rec.INPUT_REQUIRED)
        self.assertEqual(self.db.runs.get_run(task['id'])['usage'], self.USAGE)
        interrupt = self.stored(task['id'])[-1][1]['outcome']['interrupts'][0]
        self.engine.send(answer(task['id'], [ev.resume_entry(interrupt['id'], payload={'answer': 'yes'})],
                                int(asked['generation'])))
        self.reach(task['id'], rec.COMPLETED)
        closings = [event['usage'] for _s, event in self.stored(task['id']) if event['type'] == ev.RUN_FINISHED]
        self.assertEqual(closings, [self.USAGE, two])
        self.assertEqual(self.db.runs.get_run(task['id'])['usage'], added)
        reader, = rd.SessionReader.fold([self.db.runs.get_run(task['id']) | {'events': self.db.runs.read_events(task['id'])}])
        self.assertEqual(reader.root.fields['usage'], added)
        # Read back after a restart, the run goes on adding to what it had.
        task = self.start([[spend(self.USAGE), asking((ev.QUESTION, 'On?'))], [spend(self.USAGE), finishing]])
        asked = self.reach(task['id'], rec.INPUT_REQUIRED)
        self.restart()
        interrupt = self.stored(task['id'])[-1][1]['outcome']['interrupts'][0]
        self.engine.send(answer(task['id'], [ev.resume_entry(interrupt['id'], payload={'answer': 'yes'})],
                                int(asked['generation'])))
        self.reach(task['id'], rec.COMPLETED)
        self.assertEqual(self.db.runs.get_run(task['id'])['usage'], [ev.token_usage('ollama', 'one', 18, 6)])
        # A waiting run stopped: its stop's stretch used nothing, and the run keeps what it used.
        task = self.start([[spend(self.USAGE), asking((ev.QUESTION, 'On?'))]])
        self.reach(task['id'], rec.INPUT_REQUIRED)
        self.engine.cancel_task({'id': task['id']})
        self.reach(task['id'], rec.CANCELED)
        self.assertNotIn('usage', self.stored(task['id'])[-1][1])
        self.assertEqual(self.db.runs.get_run(task['id'])['usage'], self.USAGE)
        reader, = rd.SessionReader.fold([self.db.runs.get_run(task['id']) | {'events': self.db.runs.read_events(task['id'])}])
        self.assertEqual((reader.root.fields['state'], reader.root.fields['usage']), (rd.CANCELLED, self.USAGE))


class ReferencedTests(EngineCase):
    """A run reads another run of its own session, and no other."""

    def test_a_run_reads_an_earlier_run_of_its_session_and_is_refused_any_other(self):
        def said(context):
            with context.text(name='A') as message:
                message.write('Earlier words.')
        first = self.start([[said, finishing]])
        self.reach(first['id'], rec.COMPLETED)
        elsewhere = self.reach(self.start([[finishing]])['id'], rec.COMPLETED)
        found, refused = [], []

        def read(context):
            found.append(context.referenced(context.references()[0]))
            for task_id in (elsewhere['id'], context.task_id, 'nothing'):
                try:
                    context.referenced(task_id)
                except KeyError:
                    refused.append(task_id)
        self.kinds[TOOL['kind']].script(first['contextId'], [[read, finishing]])
        message = rec.message(str(uuid.uuid4()), rec.ROLE_USER, [rec.text_part('Again')], context_id=first['contextId'],
                              reference_task_ids=[first['id']])
        task = self.engine.send(rec.send_params(message, TOOL))
        self.reach(task['id'], rec.COMPLETED)
        earlier, = found
        self.assertEqual((earlier['taskId'], earlier['kind'], earlier['state']), (first['id'], 'tool', rec.COMPLETED))
        self.assertEqual(earlier['message']['parts'], [rec.text_part('Go')])
        self.assertEqual(rd.find(earlier['tree'], rd.MESSAGE, role='assistant')['fields']['text'], 'Earlier words.')
        self.assertEqual(refused, [elsewhere['id'], task['id'], 'nothing'])


class StopSubagentTests(EngineCase):
    """`runs/stopSubagent`: the subagent's hooks are called, and those of every subagent that descends from it,
    and the run goes on; one the kind gave no hook, or one not working, is refused."""

    ONE = '0b6a8f3e-0000-4000-8000-000000000001'

    def announce(self, context):
        context.sub = context.subagent('one', subagent_run_id=self.ONE)
        context.child = context.subagent('child', parent_subagent_run_id=context.sub.id)
        context.grandchild = context.subagent('grandchild', parent_subagent_run_id=context.child.id)
        context.other = context.subagent('two')
        context.hookless = context.subagent('three')
        context.calls = {name: [] for name in ('one', 'child', 'grandchild', 'two')}
        context.stopped = threading.Event()
        for name, subagent in (('one', context.sub), ('child', context.child), ('grandchild', context.grandchild),
                               ('two', context.other)):
            context.on_cancel(lambda name=name: (context.calls[name].append(1), name == 'grandchild'
                                                 and context.stopped.set()), subagent=subagent.id)

    def stop(self, task_id, subagent):
        return self.engine.stop_subagent({'taskId': task_id, 'subagentRunId': subagent})

    def subagents(self, task_id):
        return {event['name']: event['subagentRunId'] for _s, event in self.stored(task_id)
                if event['type'] == ev.SUBAGENT_STARTED}

    def test_a_subagent_is_stopped_with_its_descendants_and_the_run_goes_on(self):
        gate, asked = Gate(), threading.Event()
        def wait_for_stop(context):
            gate.reached.set()
            if not context.stopped.wait(WAIT) or not asked.wait(WAIT):
                raise AssertionError('The subagent was not stopped')
            # Each hook once, though it was asked twice; none of the others, and not the run's.
            self.assertEqual({name: len(calls) for name, calls in context.calls.items()},
                             dict(one=1, child=1, grandchild=1, two=0))
            self.assertFalse(context.stopping)
            for subagent in (context.grandchild, context.child, context.sub):
                subagent.fail('Stopped', 'cancelled')
            context.other.finish()
            context.hookless.finish()
            # A hook added for it after it was stopped is called at once.
            late = threading.Event()
            context.on_cancel(late.set, subagent=context.child.id)
            self.assertTrue(late.is_set())
        task = self.start([[self.announce, wait_for_stop, finishing]])
        gate.wait_reached()
        self.assertEqual(self.stop(task['id'], self.ONE), {})
        self.assertEqual(self.stop(task['id'], self.ONE), {})  # asked again before it ends: nothing more is done
        asked.set()
        self.reach(task['id'], rec.COMPLETED)
        self.assertEqual(self.types(task['id'])[-6:], [ev.SUBAGENT_ERROR] * 3 + [ev.SUBAGENT_FINISHED] * 2
                         + [ev.RUN_FINISHED])
        self.assertWellFormed(task['id'])
        # Once the run has ended, none can be stopped.
        for params in ({'taskId': task['id'], 'subagentRunId': self.ONE}, {'taskId': task['id']}):
            with self.subTest(params=params), self.assertRaises((UnsupportedOperationError, InvalidParamsError)):
                self.engine.stop_subagent(params)

    def test_one_with_no_hook_unknown_not_started_or_ended_is_refused(self):
        before, gate = Gate(), Gate()
        def end_two(context):
            context.other.finish()
        task = self.start([[before, self.announce, end_two, gate, finishing]])
        before.wait_reached()
        # Not announced yet.
        with self.assertRaisesRegex(UnsupportedOperationError, 'Only a working subagent'):
            self.stop(task['id'], self.ONE)
        before.open()
        gate.wait_reached()
        context = self.kinds['tool'].contexts[-1]
        named = self.subagents(task['id'])
        cases = [(named['three'], 'cannot be stopped alone'), (str(uuid.uuid4()), 'Only a working subagent'),
                 (named['two'], 'Only a working subagent')]  # unknown; ended while the run goes on
        for subagent, said in cases:
            with self.subTest(said=said), self.assertRaisesRegex(UnsupportedOperationError, said):
                self.stop(task['id'], subagent)
        self.assertEqual({name: len(calls) for name, calls in context.calls.items()},
                         dict(one=0, child=0, grandchild=0, two=0))
        self.engine.cancel_task({'id': task['id']})
        self.reach(task['id'], rec.CANCELED)
        # A stop of the run calls every hook, one whose subagent ended too, and the engine ends what is left as
        # stopped.
        self.assertEqual({name: len(calls) for name, calls in context.calls.items()},
                         dict(one=1, child=1, grandchild=1, two=1))
        self.assertEqual(self.types(task['id'])[-5:], [ev.SUBAGENT_ERROR] * 4 + [ev.RUN_FINISHED])
        self.assertWellFormed(task['id'])

    def test_none_is_stopped_while_the_run_is_being_stopped(self):
        deaf = Deaf()
        def held(context):
            with context.keeping():
                deaf(context)
                for subagent in (context.grandchild, context.child, context.sub, context.other, context.hookless):
                    subagent.finish()
                return context.finish()
        task_id = self.start([[self.announce, held]])['id']
        deaf.wait_reached()
        thread, outcome = in_thread(self.engine.cancel_task, {'id': task_id})
        until(lambda: self.engine._runs[task_id].stop.is_set())
        with self.assertRaisesRegex(UnsupportedOperationError, 'Only a working subagent'):
            self.stop(task_id, self.ONE)
        deaf.open()
        self.assertIsInstance(joined(thread, outcome), TaskNotCancelableError)
        self.assertEqual(self.state(task_id), rec.COMPLETED)


class HoldingTests(EngineCase):
    """A short hold (`RunContext.holding`): a stop waits for it, and closes the run as it is left."""

    def holding(self, gate, text='Kept'):
        def action(context):
            with context.holding():
                gate(context)
                with context.text() as message:
                    message.write(text)
        return action

    def test_a_stop_waits_for_every_short_hold_and_keeps_what_was_written(self):
        first, second, after = Deaf(), Deaf(), Gate()
        def both(context):
            thread = threading.Thread(target=self.holding(second, 'Also kept'), args=(context,))
            thread.start()
            second.wait_reached()
            self.holding(first)(context)
            thread.join(WAIT)
        task_id = self.start([[both, after, finishing]])['id']
        first.wait_reached()
        thread, outcome = in_thread(self.engine.cancel_task, {'id': task_id})
        until(lambda: self.engine._runs[task_id].stop.is_set())
        time.sleep(0.2)
        self.assertTrue(thread.is_alive())  # the cancel waits for the holds
        first.open()
        until(lambda: ev.TEXT_MESSAGE_END in self.types(task_id))
        time.sleep(0.2)
        self.assertTrue(thread.is_alive())  # and for the one still held
        second.open()
        self.assertEqual(joined(thread, outcome)['status']['state'], rec.CANCELED)
        events = self.assertWellFormed(task_id)
        self.assertEqual([e['type'] for e in events], [ev.RUN_STARTED] + [ev.TEXT_MESSAGE_START, ev.TEXT_MESSAGE_END] * 2
                         + [ev.RUN_FINISHED])
        self.assertEqual(events[-1]['outcome'], ev.cancelled())
        self.assertEqual(sorted(row['content'] for row in self.db.runs.read_events(task_id) if row['content']),
                         ['Also kept', 'Kept'])

    def test_a_short_hold_asked_after_the_stop_is_refused(self):
        gate, refused = Gate(), []
        def late(context):
            try:
                with context.holding():
                    context.emit(ev.text_message_start(str(uuid.uuid4())))
            except kit_stopped():
                refused.append('refused')
                raise
        task_id = self.start([[gate, late, finishing]])['id']
        gate.wait_reached()
        self.engine.cancel_task({'id': task_id})
        until(lambda: refused and self.engine.idle)
        self.assertEqual(self.types(task_id), [ev.RUN_STARTED, ev.RUN_FINISHED])

    def test_a_stop_waits_no_longer_than_its_bound_and_drops_what_comes_after(self):
        deaf = Deaf()
        task_id = self.start([[self.holding(deaf), finishing]])['id']
        deaf.wait_reached()
        with patch.object(engine_module, 'HOLD_SECONDS', 0.3), self.assertLogs(engine_module.log, 'WARNING'):
            task = self.engine.cancel_task({'id': task_id})
        self.assertEqual(task['status']['state'], rec.CANCELED)
        deaf.open()
        until(lambda: self.engine.idle)
        self.assertEqual(self.types(task_id), [ev.RUN_STARTED, ev.RUN_FINISHED])


class CancelOutcomeTests(EngineCase):
    """A kind that ends its run as stopped (`RunContext.cancelled`) ends it as a stop would: what is open is
    closed, the text so far kept, and the run cancelled with what it used."""

    def test_the_run_ends_cancelled_with_what_is_open_closed(self):
        usage = [ev.token_usage('ollama', 'one', 9, 3)]
        def stopped_by_pieces(context):
            context.subagent('one')
            message = context.text()
            message.write('So far')
            context.spent(usage)
            return context.cancelled()
        task = self.start([[stopped_by_pieces]])
        self.reach(task['id'], rec.CANCELED)
        events = self.assertWellFormed(task['id'])
        self.assertEqual([e['type'] for e in events], [ev.RUN_STARTED, ev.SUBAGENT_STARTED, ev.TEXT_MESSAGE_START,
                                                       ev.TEXT_MESSAGE_END, ev.SUBAGENT_ERROR, ev.RUN_FINISHED])
        self.assertEqual((events[4]['code'], events[-1]['outcome'], events[-1]['usage']),
                         ('cancelled', ev.cancelled(), usage))
        self.assertEqual([row['content'] for row in self.db.runs.read_events(task['id']) if row['content']], ['So far'])
        self.assertEqual(self.task(task['id'])['status']['state'], rec.CANCELED)
        own = [ev.token_usage('ollama', 'two', 1, 1)]
        task = self.start([[returns(lambda context: context.cancelled(usage=own))]])
        self.reach(task['id'], rec.CANCELED)
        self.assertEqual(self.stored(task['id'])[-1][1]['usage'], own)


class CloseOwnedTests(EngineCase):
    """`RunContext.close_owned` ends what one subagent left open as a stop ends it, and nothing of another's; and
    `RunContext.pause_asked` says that a pause waits without taking it (WP-257)."""

    ONE, TWO = '0b6a8f3e-0000-4000-8000-0000000000a1', '0b6a8f3e-0000-4000-8000-0000000000a2'

    def test_a_subagent_s_open_step_message_reasoning_and_calls_are_closed_and_each_call_stopped(self):
        made = {}
        def leave_open(context):
            context.subagent('one', subagent_run_id=self.ONE)
            context.subagent('two', subagent_run_id=self.TWO)
            context.emit(ev.step_started('turn 1', self.ONE))
            context.reasoning(subagent=self.ONE).write('Hmm.')
            made['ended'] = context.tool_call('kit_read', {'key': 'a'}, subagent=self.ONE)
            context.emit(ev.tool_call_start('open-call', 'kit_read', None, self.ONE))
            context.text(subagent=self.ONE).write('Half')
            other = context.text(subagent=self.TWO)
            other.write('Other')
            context.close_owned(self.ONE)
            context.emit(ev.subagent_error(self.ONE, 'Stopped', 'cancelled'))
            other.end()
            context.emit(ev.subagent_finished(self.TWO))
        task = self.start([[leave_open, finishing]])
        self.reach(task['id'], rec.COMPLETED)
        events = self.assertWellFormed(task['id'])
        start = next(index for index, event in enumerate(events) if event.get('toolCallId') == 'open-call')
        closed = events[start + 1:]
        closed = closed[:next(index for index, event in enumerate(closed) if event['type'] == ev.SUBAGENT_ERROR)]
        self.assertEqual([(event['type'], event.get('subagentRunId')) for event in closed
                          if event['type'] != ev.TEXT_MESSAGE_CONTENT],
                         [(ev.TEXT_MESSAGE_START, self.ONE), (ev.TEXT_MESSAGE_START, self.TWO),
                          (ev.TOOL_CALL_END, self.ONE), (ev.TEXT_MESSAGE_END, self.ONE),
                          (ev.REASONING_MESSAGE_END, self.ONE), (ev.REASONING_END, self.ONE),
                          (ev.STEP_FINISHED, self.ONE), (ev.TOOL_CALL_RESULT, self.ONE),
                          (ev.TOOL_CALL_RESULT, self.ONE)])
        results = [event for event in closed if event['type'] == ev.TOOL_CALL_RESULT]
        self.assertEqual(sorted(event['toolCallId'] for event in results), sorted([made['ended'], 'open-call']))
        for event in results:
            self.assertEqual((event['content'], event['metadata'][ev.TUREEN]['ending']), ('Stopped', ev.ENDED_CANCELLED))
        # The other subagent's message was left open, and its own end written by the kind.
        self.assertEqual([event['type'] for event in events if event.get('subagentRunId') == self.TWO][-2:],
                         [ev.TEXT_MESSAGE_END, ev.SUBAGENT_FINISHED])

    def test_a_call_started_in_an_earlier_stretch_and_taken_up_is_stopped_too(self):
        made, seen = {}, []
        def ask(context):
            context.subagent('one', subagent_run_id=self.ONE)
            made['call'] = context.tool_call('kit_read', {'key': 'a'}, subagent=self.ONE)
            item = context.interrupt(ev.QUESTION, 'Which?', made['call'], subagent=self.ONE)
            context.emit(ev.subagent_finished(self.ONE, ev.subagent_suspended([item['id']])))
            return context.ask([item])
        def take_up(context):
            context.subagent('one', subagent_run_id=self.ONE)
            context.close_owned(self.ONE)
            context.close_owned(self.TWO)  # another owner's: nothing
            context.emit(ev.subagent_error(self.ONE, 'Stopped', 'cancelled'))
            seen.append(True)
        task = self.start([[ask], [take_up, finishing]])
        task = self.reach(task['id'], *rec.WAITING)
        item, = self.stored(task['id'])[-1][1]['outcome']['interrupts']
        self.engine.send(answer(task['id'], [ev.resume_entry(item['id'], payload={'choice': 'a'})],
                                int(task['generation'])))
        self.reach(task['id'], rec.COMPLETED)
        events = self.assertWellFormed(task['id'])
        result, = [event for event in events if event['type'] == ev.TOOL_CALL_RESULT]
        self.assertEqual((result['toolCallId'], result['subagentRunId'], result['content']),
                         (made['call'], self.ONE, 'Stopped'))
        self.assertEqual(result['metadata'][ev.TUREEN]['ending'], ev.ENDED_CANCELLED)
        self.assertEqual(seen, [True])

    def test_close_owned_raises_stopped_once_the_run_is_stopped(self):
        gate, raised = Gate(), []
        def after_stop(context):
            try:
                context.close_owned(self.ONE)
            except Stopped:
                raised.append(True)
        def announce(context):
            context.subagent('one', subagent_run_id=self.ONE)
        task = self.start([[announce, gate, after_stop, finishing]])
        gate.wait_reached()
        self.engine.cancel_task({'id': task['id']})
        self.reach(task['id'], rec.CANCELED)
        until(lambda: raised == [True])
        self.assertWellFormed(task['id'])

    def test_pause_asked_says_a_pause_waits_and_does_not_take_it(self):
        gate, seen = Gate(), []
        def look(context):
            seen.append(context.pause_asked())
        task = self.start([[look, gate, look, look, safe_point, finishing], [finishing]])
        gate.wait_reached()
        self.engine.pause({'taskId': task['id']})
        gate.open()
        task = self.reach(task['id'], rec.INPUT_REQUIRED)
        self.assertEqual(seen, [False, True, True])
        item, = self.stored(task['id'])[-1][1]['outcome']['interrupts']
        self.assertEqual(item['reason'], ev.PAUSED)
        self.assertWellFormed(task['id'])


class AnnouncedAgainTests(EngineCase):
    """A subagent that has ended in a stretch may be announced again under its id to go on, and one still active may
    not (WP-258)."""

    ONE = '0b6a8f3e-0000-4000-8000-0000000000b1'

    def test_one_that_ended_is_announced_again_in_its_stretch(self):
        def again(context):
            context.subagent('one', subagent_run_id=self.ONE)
            context.emit(ev.subagent_finished(self.ONE))
            context.subagent('one', subagent_run_id=self.ONE)
            message = context.text(subagent=self.ONE)
            message.write('Again.')
            message.end()
            context.emit(ev.subagent_finished(self.ONE))
        task = self.start([[again, finishing]])
        self.reach(task['id'], rec.COMPLETED)
        events = self.assertWellFormed(task['id'])
        self.assertEqual([event['type'] for event in events if event.get('subagentRunId') == self.ONE
                          and event['type'] in ev.SUBAGENT_EVENTS],
                         [ev.SUBAGENT_STARTED, ev.SUBAGENT_FINISHED, ev.SUBAGENT_STARTED, ev.SUBAGENT_FINISHED])

    def test_one_still_active_is_refused(self):
        refused = []

        def twice(context):
            context.subagent('one', subagent_run_id=self.ONE)
            try:
                context.subagent('one', subagent_run_id=self.ONE)
            except OrderViolation as exc:
                refused.append(str(exc))
                raise
        task = self.start([[twice, finishing]])
        self.reach(task['id'], rec.FAILED)
        self.assertEqual(len(refused), 1)
        self.assertIn('announced twice while active', refused[0])

    def test_one_stopped_alone_and_announced_again_is_stopped_alone_again_by_the_hooks_it_gives_then(self):
        stopped, again, ready, later = threading.Event(), threading.Event(), threading.Event(), threading.Event()
        earlier: list = []
        seen: dict = {}

        def twice(context):
            context.subagent('one', subagent_run_id=self.ONE)
            context.on_cancel(lambda: (earlier.append(1), stopped.set()), subagent=self.ONE)
            ready.set()
            if not stopped.wait(WAIT):
                raise AssertionError('The subagent was not stopped')
            context.emit(ev.subagent_error(self.ONE, 'Stopped', 'cancelled'))
            context.subagent('one', subagent_run_id=self.ONE)
            context.on_cancel(again.set, subagent=self.ONE)
            seen['at once'] = again.is_set()  # the stop before is forgotten: not called as it is given
            later.set()
            seen['again'] = again.wait(WAIT)
            seen['earlier'] = len(earlier)  # the hooks given before are dropped
            context.emit(ev.subagent_error(self.ONE, 'Stopped', 'cancelled'))
        task = self.start([[twice, finishing]])
        self.assertTrue(ready.wait(WAIT))
        self.assertEqual(self.engine.stop_subagent({'taskId': task['id'], 'subagentRunId': self.ONE}), {})
        self.assertTrue(later.wait(WAIT))
        self.assertEqual(self.engine.stop_subagent({'taskId': task['id'], 'subagentRunId': self.ONE}), {})
        self.reach(task['id'], rec.COMPLETED)
        self.assertEqual(seen, {'at once': False, 'again': True, 'earlier': 1})
        self.assertWellFormed(task['id'])

    def test_one_announced_again_names_the_same_parent(self):
        refused = []
        two = '0b6a8f3e-0000-4000-8000-0000000000b2'

        def elsewhere(context):
            context.subagent('two', subagent_run_id=two)
            context.subagent('one', subagent_run_id=self.ONE)
            context.emit(ev.subagent_finished(self.ONE))
            try:
                context.subagent('one', subagent_run_id=self.ONE, parent_subagent_run_id=two)
            except OrderViolation as exc:
                refused.append(str(exc))
                raise
        task = self.start([[elsewhere, finishing]])
        self.reach(task['id'], rec.FAILED)
        self.assertEqual(len(refused), 1)
        self.assertIn('announced again with another parent', refused[0])


# The tests that cannot apply over the socket: the mark in each one's source, and why (see `engine_modes`).
CALLER_THREAD = ('Holds the engine on the thread the test calls from, to force one order of two calls; over the '
                 'socket every call runs on a thread of the server, so the hold is never reached.')
EXCLUDED = {
    'DeleteSessionTests.test_a_kind_that_takes_no_notice_writes_nothing_after_and_nothing_is_logged': (
        'deadline=', "Gives `delete_session` the engine's own deadline, which is no parameter of `sessions/delete`."),
    'RaceTests.test_a_cancel_right_after_the_run_is_stored_finds_the_one_run': ("'TestStarter'", CALLER_THREAD),
    'StaleReadTests.test_a_feed_made_from_a_row_the_run_has_moved_past': ("on_thread('TestCaller')", CALLER_THREAD),
    'StaleReadTests.test_a_run_made_from_a_row_the_run_has_moved_past': ("on_thread('TestCaller')", CALLER_THREAD),
    'StopRaceTests.test_reading_a_run_back_from_its_log_does_not_hold_up_the_storage': (
        "== 'TestCaller'", CALLER_THREAD),
    'StoppingStreamTests.test_a_subscription': ('held_after_the_check', CALLER_THREAD),
    'StoppingStreamTests.test_a_listener': ('held_after_the_check', CALLER_THREAD),
}
engine_modes.over_socket(globals(), EngineCase, EXCLUDED)


if __name__ == '__main__':
    unittest.main()
