"""The run store: a run's numbered log, its A2A changes, paging, replay, and closing what a restart left."""
import sqlite3
import tempfile
import unittest
import unittest.mock
import uuid
from pathlib import Path

from src.database import DatabaseManager
from src.engine.events import TUREEN
from src.engine.schema import validate_event
from src.run_store import (NotAStartEvent, RunChange, RunFinished, SessionBusy, SessionTaken, StaleGeneration,
                           replay)
import store_reads

WORKING, FAILED, COMPLETED = 'TASK_STATE_WORKING', 'TASK_STATE_FAILED', 'TASK_STATE_COMPLETED'


def status(state):
    return {'statusUpdate': {'status': {'state': state}}}


def started(session, stretch):
    return {'type': 'RUN_STARTED', 'threadId': session, 'runId': stretch, 'protocolVersion': '1.0'}


def check_stream(test, events):
    """The ordering rules of AG-UI a replayed log must keep, for the events this store writes or rebuilds."""
    stretch, opened = 'none', set()  # none yet, active, finished, failed
    for event in events:
        kind = event['type']
        if kind == 'RUN_STARTED':
            test.assertNotEqual(stretch, 'active', 'a stretch started inside another')
            stretch, opened = 'active', set()
            continue
        if kind == 'RUN_ERROR':
            # It may open a stream, end a stretch with anything still open, or follow RUN_FINISHED.
            test.assertNotEqual(stretch, 'failed', 'RUN_ERROR after RUN_ERROR')
            stretch = 'failed'
            continue
        test.assertEqual(stretch, 'active', f'{kind} outside a stretch')
        family, _sep, step = kind.rpartition('_')
        key = (family, event.get('toolCallId') or event.get('messageId'))
        if kind == 'RUN_FINISHED':
            test.assertEqual(opened, set(), 'a stretch finished with something open')
            stretch = 'finished'
        elif step == 'START':
            test.assertNotIn(key, opened, f'{kind} for {key}, which is open')
            opened.add(key)
        elif step in ('CONTENT', 'ARGS', 'END'):
            test.assertIn(key, opened, f'{kind} for {key}, which is not open')
            if step == 'END':
                opened.discard(key)
        elif kind == 'TOOL_CALL_RESULT':
            test.assertNotIn(('TOOL_CALL', event['toolCallId']), opened, 'a result for a call still open')


class RunStoreTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = DatabaseManager(str(Path(temp.name) / 'tureen.db'))
        self.addCleanup(self.db.close)
        self.runs = self.db.runs
        self.clock = 1000.0

    def tick(self):
        self.clock += 1
        return self.clock

    def session(self, kind='chat'):
        session = str(uuid.uuid4())
        self.runs.create_session(session, kind, 'A session', at=self.tick())
        return session

    def make_run(self, session, events=(), state=None):
        """A run started, given its events in one stretch, and moved to `state` when one is given."""
        run_id, stretch = str(uuid.uuid4()), str(uuid.uuid4())
        self.runs.start_run(session, run_id, 'chat', {'text': 'Why?'}, status('TASK_STATE_SUBMITTED'), at=self.tick())
        self.runs.append_event(run_id, stretch, started(session, stretch), at=self.tick(),
                               change=RunChange(status(WORKING), WORKING))
        for event in events:
            sequence, _generation = self.runs.append_event(run_id, stretch, event, at=self.tick())
            if event['type'] in ('TEXT_MESSAGE_START', 'TOOL_CALL_START', 'REASONING_MESSAGE_START'):
                self.runs.set_content(run_id, sequence, f'text of {sequence}')
        if state:
            closing = ({'type': 'RUN_FINISHED', 'threadId': session, 'runId': stretch, 'outcome': {'type': 'success'}}
                       if state == COMPLETED else
                       {'type': 'RUN_FINISHED', 'threadId': session, 'runId': stretch,
                        'outcome': {'type': 'interrupt', 'interrupts': [{'id': 'i-1', 'reason': 'tool_call'}]}})
            self.runs.append_event(run_id, stretch, closing, at=self.tick(), change=RunChange(status(state), state))
        return run_id, stretch

    def message(self, kind='TEXT_MESSAGE'):
        uid = str(uuid.uuid4())
        role = {'role': 'reasoning'} if kind == 'REASONING_MESSAGE' else {}
        return [{'type': f'{kind}_START', 'messageId': uid, **role}, {'type': f'{kind}_END', 'messageId': uid}]

    def reasoning(self):
        uid = str(uuid.uuid4())
        return [{'type': 'REASONING_START', 'messageId': uid}, *self.message('REASONING_MESSAGE'),
                {'type': 'REASONING_END', 'messageId': uid}]

    def changes(self, run_id):
        return [generation for generation, _at, _record in self.runs.read_changes(run_id)]

    def assertValidEvents(self, events):
        for event in events:
            validate_event(event)

    def test_events_are_numbered_from_one_in_order_for_each_run(self):
        first, second = self.session(), self.session()
        done, _stretch = self.make_run(first, self.message(), COMPLETED)
        a, stretch_a = self.make_run(first)
        b, stretch_b = self.make_run(second)
        for index in range(6):
            self.runs.append_event(a, stretch_a, {'type': 'STEP_STARTED', 'stepName': f'a{index}'}, at=self.tick())
            if index % 2:
                self.runs.append_event(b, stretch_b, {'type': 'STEP_STARTED', 'stepName': f'b{index}'}, at=self.tick())
        for run_id, steps in ((a, [f'a{i}' for i in range(6)]), (b, ['b1', 'b3', 'b5'])):
            events = self.runs.read_events(run_id)
            self.assertEqual([e['sequence'] for e in events], list(range(1, len(steps) + 2)))
            self.assertEqual([e['event'].get('stepName') for e in events[1:]], steps)
            self.assertEqual(self.runs.get_run(run_id)['last_sequence'], len(steps) + 1)
        self.assertEqual([e['type'] for e in self.runs.read_events(done)],
                         ['RUN_STARTED', 'TEXT_MESSAGE_START', 'TEXT_MESSAGE_END', 'RUN_FINISHED'])
        self.assertEqual([e['sequence'] for e in self.runs.read_events(a, after=4)], [5, 6, 7])
        self.assertEqual([r['ordinal'] for r in self.runs.read_session(first)[0]], [1, 2])
        self.assertEqual(self.runs.read_events(a)[1]['stretch_id'], stretch_a)

    def test_generation_rises_by_one_only_on_a_change_with_its_row(self):
        session = self.session()
        run_id = str(uuid.uuid4())
        run = self.runs.start_run(session, run_id, 'chat', {'text': 'Why?'}, status('TASK_STATE_SUBMITTED'), at=5.0)
        self.assertEqual((run['state'], run['generation'], run['ordinal'], run['last_sequence']),
                         ('TASK_STATE_SUBMITTED', 1, 1, 0))
        self.assertEqual(run['request'], {'text': 'Why?'})
        # The store writes into each change the generation it brings the run to, and the time where it has none.
        self.assertEqual(self.runs.read_changes(run_id), [(1, 5.0, {'statusUpdate': {
            'status': {'state': 'TASK_STATE_SUBMITTED'}, 'generation': '1', 'timestamp': '1970-01-01T00:00:05.000Z'}})])
        self.assertEqual(self.runs.record_change(run_id, RunChange({'messageUpdate': {}}), expected_generation=1), 2)
        stretch = 's-1'
        self.assertEqual(self.runs.append_event(run_id, stretch, started(session, stretch),
                                                change=RunChange(status(WORKING), WORKING)), (1, 3))
        self.assertEqual(self.runs.append_event(run_id, stretch, {'type': 'STEP_STARTED', 'stepName': 'x'}), (2, 3))
        self.assertEqual(self.runs.get_run(run_id)['generation'], 3)
        waiting = {'role': 'ROLE_AGENT', 'parts': [{'text': 'May I?'}]}
        self.assertEqual(self.runs.record_change(run_id, RunChange(status('TASK_STATE_AUTH_REQUIRED'),
                                                                   'TASK_STATE_AUTH_REQUIRED', waiting)), 4)
        self.assertEqual(self.runs.get_run(run_id)['status_message'], waiting)
        # An answer written against a generation the run has left is refused and changes nothing.
        with self.assertRaises(StaleGeneration):
            self.runs.record_change(run_id, RunChange(status(WORKING), WORKING), expected_generation=3)
        run = self.runs.get_run(run_id)
        self.assertEqual((run['generation'], run['state'], run['last_sequence']), (4, 'TASK_STATE_AUTH_REQUIRED', 2))
        self.assertEqual(self.changes(run_id), [1, 2, 3, 4])
        self.assertEqual(self.runs.record_change(run_id, RunChange(status(WORKING), WORKING), expected_generation=4), 5)
        self.assertIsNone(self.runs.get_run(run_id)['status_message'])
        usage = [{'provider': 'ollama', 'model': 'm', 'inputTokens': 3, 'outputTokens': 4}]
        self.assertEqual(self.runs.append_event(run_id, stretch, {'type': 'STEP_FINISHED', 'stepName': 'x'}), (3, 5))
        self.assertEqual(self.runs.append_event(run_id, stretch, {'type': 'RUN_FINISHED', 'threadId': session,
                                                                  'runId': stretch, 'outcome': {'type': 'success'}},
                                                at=9.0, change=RunChange(status(COMPLETED), COMPLETED, usage=usage)), (4, 6))
        run = self.runs.get_run(run_id)
        self.assertEqual((run['state'], run['generation'], run['usage'], run['finished_at']), (COMPLETED, 6, usage, 9.0))
        self.assertEqual(self.changes(run_id), [1, 2, 3, 4, 5, 6])
        self.assertEqual([g for g, _a, _r in self.runs.read_changes(run_id, after=4)], [5, 6])
        self.assertEqual([(g, next(iter(r.values()))['generation']) for g, _a, r in self.runs.read_changes(run_id)],
                         [(g, str(g)) for g in range(1, 7)])

    def test_an_event_and_its_change_are_one_transaction(self):
        session = self.session()
        run_id, stretch = self.make_run(session)
        before = self.runs.get_run(run_id)
        with self.db._get_conn() as conn:
            # A row already holding the next generation makes the change part fail.
            conn.execute("INSERT INTO run_changes VALUES (?, ?, 0, '{}')", (run_id, before['generation'] + 1))
            conn.commit()
        with self.assertRaises(sqlite3.IntegrityError):
            self.runs.append_event(run_id, stretch, {'type': 'STEP_STARTED', 'stepName': 'x'},
                                   change=RunChange(status(COMPLETED), COMPLETED))
        self.assertEqual(self.runs.get_run(run_id), before)
        self.assertEqual(len(self.runs.read_events(run_id)), before['last_sequence'])
        # A second unfinished run leaves neither its row nor its first change.
        second = str(uuid.uuid4())
        with self.assertRaises(SessionBusy):
            self.runs.start_run(session, second, 'chat', {}, status('TASK_STATE_SUBMITTED'))
        self.assertIsNone(self.runs.get_run(second))
        self.assertEqual(self.runs.read_changes(second), [])
        with self.assertRaises(ValueError):
            self.runs.append_event(run_id, stretch, {'type': 'STEP_STARTED', 'stepName': 'y'}, change=RunChange({}, 'DONE'))
        self.assertEqual(self.runs.get_run(run_id), before)

    def test_refusals(self):
        session = self.session()
        run_id, stretch = self.make_run(session, self.message(), COMPLETED)
        with self.assertRaises(RunFinished):
            self.runs.append_event(run_id, stretch, {'type': 'STEP_STARTED', 'stepName': 'x'})
        with self.assertRaises(RunFinished):
            self.runs.record_change(run_id, RunChange({}))
        with self.assertRaises(RunFinished):
            self.runs.set_content(run_id, 2, 'more')
        open_run, _stretch = self.make_run(session, self.message())
        with self.assertRaises(SessionBusy):
            self.runs.start_run(session, str(uuid.uuid4()), 'chat', {}, {})
        for sequence in (1, 3):  # RUN_STARTED, TEXT_MESSAGE_END
            with self.assertRaises(NotAStartEvent):
                self.runs.set_content(open_run, sequence, 'text')
        with self.assertRaises(KeyError):
            self.runs.set_content(open_run, 9, 'text')
        with self.assertRaises(KeyError):
            self.runs.start_run('no-such-session', str(uuid.uuid4()), 'chat', {}, {})
        # Settings for a session the request makes, found there already: refused, never written over its own.
        with self.assertRaises(SessionTaken):
            self.runs.start_run(session, str(uuid.uuid4()), 'chat', {}, {}, session={
                'kind': 'chat', 'title': 'T', 'settings': {'overrides': {'approval.read': 'always'}}})
        self.assertEqual(self.runs.get_session(session)['settings'], {})
        made = str(uuid.uuid4())
        self.runs.start_run(made, str(uuid.uuid4()), 'chat', {}, status('TASK_STATE_SUBMITTED'), session={
            'kind': 'chat', 'title': 'T', 'settings': {'overrides': {'approval.read': 'always'}}})
        self.assertEqual(self.runs.get_session(made)['settings'], {'overrides': {'approval.read': 'always'}})
        with self.assertRaises(KeyError):
            self.runs.append_event('no-such-run', 's', {'type': 'STEP_STARTED', 'stepName': 'x'})
        self.assertEqual(self.runs.read_events(open_run)[1]['content'], 'text of 2')

    def test_streamed_text_reads_the_same_whenever_a_reader_joins(self):
        session = self.session()
        run_id, stretch = self.make_run(session)
        uid = str(uuid.uuid4())
        start, _ = self.runs.append_event(run_id, stretch, {'type': 'TEXT_MESSAGE_START', 'messageId': uid, 'role': 'assistant'})
        pieces = ['Sunlight ', 'is scattered ', 'by the air', '.']
        live = []  # (number of pieces already stored, what a reader that joins then gets)
        for count in range(len(pieces) + 1):
            if count:
                self.runs.set_content(run_id, start, ''.join(pieces[:count]))
            live.append(replay(self.runs.read_events(run_id)))
        end, _ = self.runs.append_event(run_id, stretch, {'type': 'TEXT_MESSAGE_END', 'messageId': uid})
        self.runs.append_event(run_id, stretch, {'type': 'RUN_FINISHED', 'threadId': session, 'runId': stretch,
                                                 'outcome': {'type': 'success'}},
                               change=RunChange(status(COMPLETED), COMPLETED))

        def between(sent, later):
            """The text a reader appends between `start` and `end`: what replay gave, then the live pieces after it."""
            numbered = [sequence for sequence, _event in sent if sequence is not None]
            self.assertEqual(numbered, list(range(numbered[0], numbered[-1] + 1)))
            text = ''.join(event['delta'] for sequence, event in sent if sequence is None)
            if end not in numbered:
                text += ''.join(later)
            return text

        whole = ''.join(pieces)
        for count, sent in enumerate(live):
            with self.subTest(joined_after_pieces=count):
                self.assertEqual(between(sent, pieces[count:]), whole)
                passing = [event for sequence, event in sent if sequence is None]
                self.assertEqual(len(passing), int(count > 0))  # the text so far, once
        after = replay(self.runs.read_events(run_id))
        self.assertEqual([s for s, _e in after], [1, 2, None, 3, 4])
        self.assertEqual(after[2][1], {'type': 'TEXT_MESSAGE_CONTENT', 'messageId': uid, 'delta': whole})
        resumed = replay(self.runs.read_events(run_id, after=start - 1))
        self.assertEqual(resumed, after[1:])
        self.assertEqual(replay(self.runs.read_events(run_id, after=start)), after[3:])
        self.assertValidEvents([event for _s, event in after])

    def test_replay_rebuilds_each_kind_of_content_and_nothing_for_none(self):
        session = self.session()
        call, empty, reasoning = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
        run_id, stretch = self.make_run(session)
        rows = [{'type': 'REASONING_START', 'messageId': reasoning},
                {'type': 'REASONING_MESSAGE_START', 'messageId': reasoning, 'role': 'reasoning'},
                {'type': 'REASONING_MESSAGE_END', 'messageId': reasoning},
                {'type': 'REASONING_END', 'messageId': reasoning},
                {'type': 'TEXT_MESSAGE_START', 'messageId': empty},
                {'type': 'TEXT_MESSAGE_END', 'messageId': empty},
                {'type': 'TOOL_CALL_START', 'toolCallId': call, 'toolCallName': 'search', 'subagentRunId': 'sub-1'},
                {'type': 'TOOL_CALL_END', 'toolCallId': call},
                {'type': 'TOOL_CALL_RESULT', 'messageId': str(uuid.uuid4()), 'toolCallId': call, 'content': '3 found'}]
        numbers = [self.runs.append_event(run_id, stretch, row)[0] for row in rows]
        self.runs.set_content(run_id, numbers[1], 'The user asks')
        self.runs.set_content(run_id, numbers[4], '')
        self.runs.set_content(run_id, numbers[6], '{"q": 1}')
        sent = replay(self.runs.read_events(run_id))
        passing = [event for sequence, event in sent if sequence is None]
        self.assertEqual(passing, [
            {'type': 'REASONING_MESSAGE_CONTENT', 'messageId': reasoning, 'delta': 'The user asks'},
            {'type': 'TOOL_CALL_ARGS', 'toolCallId': call, 'delta': '{"q": 1}', 'subagentRunId': 'sub-1'}])
        self.assertEqual([s for s, _e in sent], [1, 2, 3, None, 4, 5, 6, 7, 8, None, 9, 10])
        self.assertValidEvents([event for _s, event in sent])

    def test_a_session_reads_in_pages_of_whole_runs_from_the_end(self):
        session, other = self.session(), self.session()
        expected = []
        for index in range(23):
            events = [event for _ in range(index % 3) for event in self.message()] + self.reasoning() * (index % 2)
            run_id, _stretch = self.make_run(session, events, COMPLETED if index < 22 else None)
            expected.append(run_id)
            self.make_run(other, self.message(), COMPLETED)
        pages, before = [], None
        while True:
            runs, cursor = self.runs.read_session(session, limit=5, before=before)
            self.assertLessEqual(len(runs), 5)
            pages.append(runs)
            if cursor is None:
                break
            self.assertEqual(cursor, runs[0]['ordinal'])
            before = cursor
        self.assertEqual([len(p) for p in pages], [5, 5, 5, 5, 3])
        joined = [run for page in reversed(pages) for run in page]
        self.assertEqual([run['id'] for run in joined], expected)
        self.assertEqual([run['ordinal'] for run in joined], list(range(1, 24)))
        whole, end = self.runs.read_session(session)
        self.assertIsNone(end)
        self.assertEqual(joined, whole)
        for run in joined:
            # Never a split run: each holds its whole log, in order, exactly once.
            self.assertEqual(run['events'], self.runs.read_events(run['id']))
            self.assertEqual([e['sequence'] for e in run['events']], list(range(1, run['last_sequence'] + 1)))
            self.assertEqual(run['session_id'], session)
        self.assertEqual(self.runs.read_session(session, limit=5, before=1), ([], None))
        self.assertEqual(self.runs.read_session('no-such-session'), ([], None))
        stream = [event for run in joined for _s, event in replay(run['events'])]
        self.assertValidEvents(stream)
        check_stream(self, stream)

    def test_a_restart_answers_a_call_an_earlier_stretch_left_waiting(self):
        session, call, uid = self.session(), str(uuid.uuid4()), str(uuid.uuid4())
        run, first = self.make_run(session, [
            {'type': 'TEXT_MESSAGE_START', 'messageId': uid}, {'type': 'TEXT_MESSAGE_END', 'messageId': uid},
            {'type': 'TOOL_CALL_START', 'toolCallId': call, 'toolCallName': 'fetch', 'parentMessageId': uid},
            {'type': 'TOOL_CALL_END', 'toolCallId': call}], 'TASK_STATE_AUTH_REQUIRED')
        second = str(uuid.uuid4())
        self.runs.append_event(run, second, started(session, second), at=self.tick(),
                               change=RunChange(status(WORKING), WORKING))
        self.runs.close_interrupted(at=5000.0)
        added = [(e['stretch_id'], e['event']) for e in self.runs.read_events(run)][-2:]
        self.assertEqual([(stretch, event['type'], event.get('toolCallId')) for stretch, event in added],
                         [(second, 'TOOL_CALL_RESULT', call), (second, 'RUN_ERROR', None)])
        self.assertEqual(added[0][1]['content'], 'Interrupted')
        self.assertEqual(self.runs.get_run(run)['state'], FAILED)
        sent = [event for _s, event in replay(self.runs.read_events(run))]
        check_stream(self, sent)

    def test_a_restart_closes_working_and_submitted_runs_and_leaves_waiting_ones(self):
        sessions = {name: self.session() for name in ('tool', 'text', 'submitted', 'input', 'auth', 'done', 'answered')}
        answered_call, ended_call, cut_call, uid = (str(uuid.uuid4()) for _ in range(4))
        tool, tool_stretch = self.make_run(sessions['tool'], [
            {'type': 'TEXT_MESSAGE_START', 'messageId': uid},
            {'type': 'TOOL_CALL_START', 'toolCallId': ended_call, 'toolCallName': 'search', 'parentMessageId': uid},
            {'type': 'TOOL_CALL_END', 'toolCallId': ended_call},
            {'type': 'TOOL_CALL_START', 'toolCallId': cut_call, 'toolCallName': 'read', 'parentMessageId': uid}])
        text, text_stretch = self.make_run(sessions['text'], self.message()[:1])
        answered, answered_stretch = self.make_run(sessions['answered'], [
            {'type': 'TOOL_CALL_START', 'toolCallId': answered_call, 'toolCallName': 'search'},
            {'type': 'TOOL_CALL_END', 'toolCallId': answered_call},
            {'type': 'TOOL_CALL_RESULT', 'messageId': str(uuid.uuid4()), 'toolCallId': answered_call, 'content': 'ok'}])
        submitted = str(uuid.uuid4())
        self.runs.start_run(sessions['submitted'], submitted, 'image', {}, status('TASK_STATE_SUBMITTED'), at=self.tick())
        waiting = {name: self.make_run(sessions[name], self.message(), state)[0]
                   for name, state in (('input', 'TASK_STATE_INPUT_REQUIRED'), ('auth', 'TASK_STATE_AUTH_REQUIRED'),
                                       ('done', COMPLETED))}
        before = {run_id: (self.runs.get_run(run_id), self.runs.read_events(run_id), self.runs.read_changes(run_id))
                  for run_id in (tool, text, answered, submitted, *waiting.values())}

        closed = self.runs.close_interrupted(at=5000.0)
        self.assertEqual({run['id'] for run in closed}, {tool, text, answered, submitted})
        for run in closed:
            old, events, changes = before[run['id']]
            with self.subTest(run=run['id']):
                self.assertEqual(run, self.runs.get_run(run['id']))
                self.assertEqual((run['state'], run['generation'], run['finished_at']), (FAILED, old['generation'] + 1, 5000.0))
                log = self.runs.read_events(run['id'])
                self.assertEqual(log[:len(events)], events)
                self.assertEqual(run['last_sequence'], len(log))
                error = log[-1]
                self.assertEqual(error['event'], {'type': 'RUN_ERROR', 'message': 'Interrupted', 'code': 'interrupted'})
                new_changes = self.runs.read_changes(run['id'])
                self.assertEqual(new_changes[:-1], changes)
                generation, at, record = new_changes[-1]
                update = record['statusUpdate']
                self.assertEqual((generation, at), (run['generation'], 5000.0))
                self.assertEqual((update['taskId'], update['contextId'], update['generation']),
                                 (run['id'], run['session_id'], str(run['generation'])))
                self.assertEqual(update['status']['state'], FAILED)
                self.assertEqual(update['status']['message'], run['status_message'])
                self.assertEqual(run['status_message']['parts'], [{'text': 'Interrupted'}])
                self.assertEqual(update['timestamp'], '1970-01-01T01:23:20.000Z')
                sent = [event for _s, event in replay(log)]
                self.assertValidEvents(sent)
                check_stream(self, sent)

        added = {run_id: [(e['stretch_id'], e['event']) for e in self.runs.read_events(run_id)[len(before[run_id][1]):]]
                 for run_id in (tool, text, answered, submitted)}
        results = [event for _stretch, event in added[tool] if event['type'] == 'TOOL_CALL_RESULT']
        self.assertEqual([(event['type'], event.get('toolCallId')) for _stretch, event in added[tool]],
                         [('TOOL_CALL_RESULT', ended_call), ('TOOL_CALL_END', cut_call),
                          ('TOOL_CALL_RESULT', cut_call), ('RUN_ERROR', None)])
        self.assertEqual({stretch for stretch, _event in added[tool]}, {tool_stretch})
        self.assertEqual([r['content'] for r in results], ['Interrupted', 'Interrupted'])
        # Results the store writes say they are the engine's, as the engine's own do.
        self.assertEqual([r['metadata'] for r in results], [{TUREEN: {'origin': 'engine', 'ending': 'error'}}] * 2)
        self.assertEqual(len({r['messageId'] for r in results}), 2)
        self.assertEqual([(s, e['type']) for s, e in added[text]], [(text_stretch, 'RUN_ERROR')])
        self.assertEqual([(s, e['type']) for s, e in added[answered]], [(answered_stretch, 'RUN_ERROR')])
        # A submitted run never began: RUN_ERROR is its only event, a stretch of its own.
        [(stretch, event)] = added[submitted]
        self.assertEqual(event['type'], 'RUN_ERROR')
        self.assertEqual(self.runs.read_events(submitted)[0]['sequence'], 1)
        self.assertNotIn(stretch, (tool_stretch, text_stretch, answered_stretch))
        for run_id in waiting.values():
            self.assertEqual((self.runs.get_run(run_id), self.runs.read_events(run_id), self.runs.read_changes(run_id)),
                             before[run_id])

        self.assertEqual(self.runs.close_interrupted(), [])
        for name in ('tool', 'text', 'submitted', 'answered'):
            run = self.runs.start_run(sessions[name], str(uuid.uuid4()), 'chat', {}, status('TASK_STATE_SUBMITTED'))
            self.assertEqual(run['ordinal'], 2)
        with self.assertRaises(SessionBusy):
            self.runs.start_run(sessions['input'], str(uuid.uuid4()), 'chat', {}, {})

    def test_the_context_s_details_are_read_for_the_runs_that_hold_its_messages_alone(self):
        session = self.session()
        reply, call, result = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
        ours = {'metadata': {TUREEN: {'call': {'function': {'name': 'look'}}}}}
        held, stretch = self.make_run(session, [
            *self.reasoning(),
            {'type': 'TEXT_MESSAGE_START', 'messageId': reply, 'role': 'assistant'},
            {'type': 'REASONING_ENCRYPTED_VALUE', 'subtype': 'message', 'entityId': reply, 'encryptedValue': 'opaque',
             'metadata': {TUREEN: {'provider': 'ollama', 'model': 'm'}}},
            {'type': 'TEXT_MESSAGE_END', 'messageId': reply,
             'metadata': {TUREEN: {'status': 'complete', 'logprobs': [{'token': 'x'}]}}},
            {'type': 'TOOL_CALL_START', 'toolCallId': call, 'toolCallName': 'look', 'parentMessageId': reply, **ours},
            {'type': 'TOOL_CALL_END', 'toolCallId': call},
            {'type': 'TOOL_CALL_RESULT', 'messageId': result, 'toolCallId': call, 'content': 'Found',
             'metadata': {TUREEN: {'origin': 'engine'}}}])
        self.runs.append_event(held, stretch, {'type': 'RUN_ERROR', 'message': 'no', 'code': 'cut',
                                               'metadata': {TUREEN: {'asked': False}}},
                               at=self.tick(), change=RunChange(status(FAILED), FAILED))
        empty, _stretch = self.make_run(session, [], COMPLETED)  # holds no message: not read
        details = self.runs.context_details(session)
        self.assertEqual(details['messages'], self.runs.context_messages(session))
        self.assertEqual(details['runs'], {held: FAILED})
        found = [(e['type'], e['message_id'] or e['call_id'], e['ours']) for e in details['events']]
        self.assertEqual([item[0] for item in found], ['REASONING_MESSAGE_START', 'TEXT_MESSAGE_START',
                                                       'REASONING_ENCRYPTED_VALUE', 'TEXT_MESSAGE_END',
                                                       'TOOL_CALL_START', 'TOOL_CALL_RESULT', 'RUN_ERROR'])
        self.assertNotIn(empty, {e['run_id'] for e in details['events']})
        # A part a reply carried: on its message, its value and who made it.
        self.assertEqual(found[2], ('REASONING_ENCRYPTED_VALUE', reply, {'provider': 'ollama', 'model': 'm'}))
        self.assertEqual(details['events'][2]['value'], 'opaque')
        # Of a message's end, only what the notes are made from (`END_KEYS`), those it has: no log probabilities.
        self.assertEqual(found[3], ('TEXT_MESSAGE_END', reply, {'status': 'complete'}))
        self.assertEqual(found[4], ('TOOL_CALL_START', call, ours['metadata'][TUREEN]))
        self.assertEqual(found[5], ('TOOL_CALL_RESULT', result, {'origin': 'engine'}))
        self.assertEqual(found[6][2], {'asked': False})
        self.assertEqual(details['events'][6]['code'], 'cut')
        self.assertIsNone(details['events'][1]['value'])
        # The text kept is read for reasoning alone, the one start whose text the rows do not hold.
        self.assertEqual(details['events'][0]['content'], f'text of {details["events"][0]["sequence"]}')
        self.assertIsNone(details['events'][1]['content'])
        self.assertEqual((details['events'][1]['role'], details['events'][4]['parent']), ('assistant', reply))
        self.assertEqual(self.runs.context_details(str(uuid.uuid4())), {'messages': [], 'runs': {}, 'events': [], 'given': {}})

    def test_deleting_a_session_removes_its_runs_events_and_changes(self):
        gone, kept = self.session(), self.session()
        for session in (gone, kept):
            self.make_run(session, self.message(), COMPLETED)
            self.make_run(session, self.message())
        self.assertEqual(self.runs.get_session(gone)['kind'], 'chat')
        self.assertTrue(self.runs.delete_session(gone))
        self.assertFalse(self.runs.delete_session(gone))
        self.assertIsNone(self.runs.get_session(gone))
        with self.db._get_conn() as conn:
            for table, column in (('runs', 'session_id'), ('run_events', 'session_id')):
                self.assertEqual(conn.execute(f'SELECT count(*) FROM {table} WHERE {column}=?', (gone,)).fetchone()[0], 0)
                self.assertGreater(conn.execute(f'SELECT count(*) FROM {table} WHERE {column}=?', (kept,)).fetchone()[0], 0)
            counts = conn.execute('SELECT count(*), count(DISTINCT c.run_id) FROM run_changes c JOIN runs r ON r.id=c.run_id').fetchone()
            self.assertEqual(conn.execute('SELECT count(*) FROM run_changes').fetchone()[0], counts[0])
            self.assertEqual(counts[1], 2)

    def test_sessions_keep_their_fields(self):
        session = str(uuid.uuid4())
        made = self.runs.create_session(session, 'decision', 'Choose', origin='cli', settings={'request': {'target': 'm'}}, at=3.0)
        self.assertEqual(made, dict(id=session, kind='decision', title='Choose', is_pinned=0, origin='cli',
                                    settings={'request': {'target': 'm'}}, created_at=3.0, updated_at=3.0, plan_approval=None,
                                    project_id=None, seen_at=None, plan_id=None, plan_sent='automatic', plan_purpose='plan', plan_task=None,
                                    plan_may_change=0))
        self.runs.start_run(session, str(uuid.uuid4()), 'decision', {}, {}, at=7.0)
        self.assertEqual(self.runs.get_session(session)['updated_at'], 7.0)

    def test_reads_use_the_keys_and_indexes(self):
        session = self.session()
        run_id, stretch = self.make_run(session, self.message())
        self.runs.record_change(run_id, RunChange({}))
        statements = []
        with self.db._get_conn() as conn:
            conn.set_trace_callback(statements.append)
            try:
                self.runs.read_events(run_id, after=1)
                self.runs.read_session(session)
                self.runs.read_session(session, limit=2, before=2)
                self.runs.read_changes(run_id, after=1)
                self.runs.runs_in_state(WORKING)
                self.runs.get_run(run_id)
                self.runs.context_details(session)
                sequence, _generation = self.runs.append_event(run_id, stretch, self.message()[0])
                self.runs.set_content(run_id, sequence, 'x')
                self.runs.append_event(run_id, stretch, {'type': 'RUN_ERROR', 'message': 'no'},
                                       change=RunChange({}, FAILED))
                self.runs.close_interrupted()
            finally:
                conn.set_trace_callback(None)
            reads = [s for s in statements if s.lstrip().upper().startswith(('SELECT', 'UPDATE'))]
            self.assertGreater(len(reads), 12)
            for statement in reads:
                with self.subTest(statement=statement):
                    plan = [row[3] for row in conn.execute('EXPLAIN QUERY PLAN ' + statement)]
                    scans = [step for step in plan if step.startswith('SCAN') and 'CONSTANT ROW' not in step]
                    self.assertEqual(scans, [], plan)
                    self.assertTrue(any('PRIMARY KEY' in step or 'INDEX' in step for step in plan), plan)


class DraftTests(unittest.TestCase):
    """A draft in the run store: its row, the artifacts it holds before any run takes them, and its discard."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = DatabaseManager(str(Path(temp.name) / 'tureen.db'))
        self.addCleanup(self.db.close)
        self.runs, self.artifacts = self.db.runs, self.db.artifacts

    def draft(self, revision=1, **values):
        return dict(dict(id='draft', mode='decision', session_id=None, text='Unsent', settings={'a': 1},
                         targets=None, revision=revision), **values)

    def test_a_draft_holds_its_files_as_untaken_artifacts_and_its_discard_removes_them(self):
        self.assertTrue(store_reads.keep_draft(self.runs, self.draft(), [(b'one', 'image/png'), (b'two', 'image/gif')]))
        saved = store_reads.draft_with_files(self.runs, 'draft')
        self.assertEqual((saved['text'], saved['settings'], saved['revision']), ('Unsent', {'a': 1}, 1))
        one, two = saved['files']
        self.assertEqual([(f['data'], f['media_type']) for f in (one, two)], [(b'one', 'image/png'), (b'two', 'image/gif')])
        self.assertEqual({key: self.artifacts.get(one['id'])[key] for key in ('run_id', 'session_id')},
                         {'run_id': None, 'session_id': None})
        # The same bytes again are the same artifact; one left out is removed.
        self.assertTrue(store_reads.keep_draft(self.runs, self.draft(2), [(b'one', 'image/png')]))
        self.assertEqual([f['id'] for f in store_reads.draft_with_files(self.runs, 'draft')['files']], [one['id']])
        self.assertIsNone(self.artifacts.get(two['id']))
        # Attaching for a request reuses what the draft holds, and stores what it does not.
        attached = store_reads.adopt(self.runs, [(b'one', 'image/png'), (b'three', 'image/png')], draft_id='draft')
        self.assertEqual(attached[0], (one['id'], 'image/png'))
        self.assertIsNone(self.artifacts.get(attached[1][0])['run_id'])
        # An older revision neither replaces nor discards a newer one.
        self.assertFalse(store_reads.keep_draft(self.runs, self.draft(1, text='older')))
        self.assertFalse(store_reads.discard_draft(self.runs, 'draft', 1))
        self.assertEqual(store_reads.draft_with_files(self.runs, 'draft')['text'], 'Unsent')
        self.assertTrue(store_reads.discard_draft(self.runs, 'draft', 2))
        self.assertIsNone(store_reads.draft_with_files(self.runs, 'draft'))
        self.assertIsNone(self.artifacts.get(one['id']))
        self.assertFalse(store_reads.discard_draft(self.runs, 'draft'))

    def start(self, session, taken=(), draft=None, changes=()):
        run_id = str(uuid.uuid4())
        self.runs.start_run(session, run_id, 'decision', {'kind': 'decision'}, status('TASK_STATE_SUBMITTED'),
                            changes=changes, session={'kind': 'decision', 'title': 'T'}, taken=taken, draft=draft)
        return run_id

    def test_a_run_consumes_its_draft_in_its_own_transaction(self):
        store_reads.keep_draft(self.runs, self.draft(2), [(b'one', 'image/png'), (b'two', 'image/png')])
        one, two = store_reads.draft_with_files(self.runs, 'draft')['files']
        # A failure after the draft's step leaves the draft, its artifacts and the run as they were.
        with unittest.mock.patch.object(type(self.runs), '_change', side_effect=sqlite3.OperationalError('a test')):
            with self.assertRaises(sqlite3.OperationalError):
                self.start('session', [one['id']], ('draft', 2), changes=[RunChange({'messageUpdate': {}})])
        self.assertEqual([f['id'] for f in store_reads.draft_with_files(self.runs, 'draft')['files']], [one['id'], two['id']])
        self.assertIsNone(self.artifacts.get(one['id'])['run_id'])
        self.assertIsNone(self.runs.get_session('session'))
        # Sent at its revision: what the run takes is the run's, the rest goes with the draft.
        run_id = self.start('session', [one['id']], ('draft', 2))
        self.assertIsNone(store_reads.draft_with_files(self.runs, 'draft'))
        self.assertEqual(self.artifacts.get(one['id'])['run_id'], run_id)
        self.assertIsNone(self.artifacts.get(two['id']))

    def test_a_newer_draft_stays_without_what_the_run_took_and_an_unknown_one_is_ignored(self):
        store_reads.keep_draft(self.runs, self.draft(5), [(b'one', 'image/png'), (b'two', 'image/png')])
        one, two = store_reads.draft_with_files(self.runs, 'draft')['files']
        run_id = self.start('session', [one['id']], ('draft', 4))
        kept = store_reads.draft_with_files(self.runs, 'draft')
        self.assertEqual((kept['revision'], [f['id'] for f in kept['files']]), (5, [two['id']]))
        self.assertEqual(self.artifacts.get(one['id'])['run_id'], run_id)
        self.assertTrue(self.runs.get_run(self.start('other', (), ('no-such-draft', 1))))

    def test_a_drafts_artifact_is_named_again_only_while_untaken_or_taken_in_its_own_session(self):
        store_reads.keep_draft(self.runs, self.draft(1), [(b'one', 'image/png')])
        held, = store_reads.draft_with_files(self.runs, 'draft')['files']
        self.assertEqual(store_reads.adopt(self.runs, [(b'one', 'image/png')], draft_id='draft'), [(held['id'], 'image/png')])
        # Taken by a run of another session (a draft row left from before): it is not that session's to name.
        self.artifacts.take(held['id'], self.start('elsewhere'))
        made, = store_reads.adopt(self.runs, [(b'one', 'image/png')], 'session', draft_id='draft')
        self.assertNotEqual(made[0], held['id'])
        self.assertEqual(store_reads.adopt(self.runs, [(b'one', 'image/png')], 'elsewhere', draft_id='draft'),
                         [(held['id'], 'image/png')])

    def test_a_sessions_draft_goes_with_it_and_one_for_a_session_that_is_gone_is_not_saved(self):
        self.runs.create_session('session', 'decision', 'A session', at=1.0)
        self.assertTrue(store_reads.keep_draft(self.runs, self.draft(id='session', session_id='session'), [(b'kept', 'image/png')]))
        held, = store_reads.draft_with_files(self.runs, 'session')['files']
        self.runs.delete_session('session')
        self.assertIsNone(store_reads.draft_with_files(self.runs, 'session'))
        self.assertIsNone(self.artifacts.get(held['id']))
        self.assertFalse(store_reads.keep_draft(self.runs, self.draft(id='late', session_id='session')))
        self.assertIsNone(store_reads.draft_with_files(self.runs, 'late'))


if __name__ == '__main__':
    unittest.main()
