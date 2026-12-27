"""The rows derived from the log: messages, the current mark, their artifacts and search, written and rebuilt."""
import json
import sqlite3
import tempfile
import unittest
import uuid
from pathlib import Path

from src.artifact_ids import artifact_url
from src.chat_run import message_order
from src.database import DatabaseManager
from src.run_store import RunChange
from src.engine.schema import validate_event
from test_run_store import check_stream, status

EXT = 'io.github.jackrabbithanna.Tureen'
SUBMITTED, WORKING, COMPLETED = 'TASK_STATE_SUBMITTED', 'TASK_STATE_WORKING', 'TASK_STATE_COMPLETED'
FAILED, INPUT_REQUIRED = 'TASK_STATE_FAILED', 'TASK_STATE_INPUT_REQUIRED'
STARTS = ('TEXT_MESSAGE_START', 'REASONING_MESSAGE_START', 'TOOL_CALL_START')
PNG = b'\x89PNG\r\n\x1a\n' + b'0' * 16


def user(uid, *content):
    """A user message as RUN_STARTED.input.messages gives it: text, or parts."""
    return {'id': uid, 'role': 'user', 'content': content[0] if len(content) == 1 else list(content)}


def image(artifact_id):
    return {'type': 'image', 'source': {'type': 'url', 'value': artifact_url(artifact_id), 'mimeType': 'image/png'}}


class Run:
    """Writes one run's events as the engine would: stored events, and the text of each start set as it streams.

    With `check` on, every write is followed by a rebuild of the session that must change nothing.
    """

    def __init__(self, test, session, kind='chat', request=None):
        self.test, self.session, self.id = test, session, str(uuid.uuid4())
        self.request = request or {'kind': kind}
        self.stretch = None
        self.starts = {}
        test.runs.start_run(session, self.id, kind, self.request, status(SUBMITTED), at=test.tick())

    def emit(self, event, change=None, artifacts=()):
        self.test.events.append(event)
        sequence, _generation = self.test.runs.append_event(self.id, self.stretch, event, at=self.test.tick(),
                                                            change=change, artifacts=artifacts)
        if event['type'] in STARTS:
            self.starts[event.get('toolCallId') or event['messageId']] = sequence
        self.test.check(self.session)
        return sequence

    def stream(self, key, *pieces):
        """The text so far, kept about once a second and at the end: one call for each piece."""
        text = ''
        for piece in pieces:
            text += piece
            self.test.runs.set_content(self.id, self.starts[key], text)
            self.test.check(self.session)

    def start(self, *messages, **fields):
        self.stretch = str(uuid.uuid4())
        given = {'threadId': self.session, 'runId': self.stretch, 'messages': list(messages),
                 'forwardedProps': {EXT: {'taskId': self.id, 'request': self.request}}, **fields}
        self.emit({'type': 'RUN_STARTED', 'threadId': self.session, 'runId': self.stretch, 'protocolVersion': '1.0',
                   'input': given}, change=RunChange(status(WORKING), WORKING))

    def text(self, uid, *pieces, end=True, **fields):
        self.emit({'type': 'TEXT_MESSAGE_START', 'messageId': uid, **fields})
        self.stream(uid, *pieces)
        if end:
            self.end(uid, **fields)

    def end(self, uid, **fields):
        owner = {'subagentRunId': fields['subagentRunId']} if 'subagentRunId' in fields else {}
        self.emit({'type': 'TEXT_MESSAGE_END', 'messageId': uid, **owner})

    def reasoning(self, uid, text):
        self.emit({'type': 'REASONING_START', 'messageId': uid})
        self.emit({'type': 'REASONING_MESSAGE_START', 'messageId': uid, 'role': 'reasoning'})
        self.stream(uid, text)
        self.emit({'type': 'REASONING_MESSAGE_END', 'messageId': uid})
        self.emit({'type': 'REASONING_END', 'messageId': uid})

    def call(self, call_id, name, arguments, parent=None, end=True):
        self.emit({'type': 'TOOL_CALL_START', 'toolCallId': call_id, 'toolCallName': name,
                   **({'parentMessageId': parent} if parent else {})})
        self.stream(call_id, arguments)
        if end:
            self.emit({'type': 'TOOL_CALL_END', 'toolCallId': call_id})

    def result(self, uid, call_id, content, artifacts=()):
        self.emit({'type': 'TOOL_CALL_RESULT', 'messageId': uid, 'toolCallId': call_id, 'content': content,
                   'role': 'tool'}, artifacts=artifacts)

    def finish(self, state=COMPLETED, outcome=None):
        self.emit({'type': 'RUN_FINISHED', 'threadId': self.session, 'runId': self.stretch,
                   'outcome': outcome or {'type': 'success'}}, change=RunChange(status(state), state))

    def error(self, message='Connection refused'):
        self.emit({'type': 'RUN_ERROR', 'message': message}, change=RunChange(status(FAILED), FAILED))


class ShapesCase(unittest.TestCase):
    """A store of its own, and the shapes of runs written into it as the engine would."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = DatabaseManager(str(Path(temp.name) / 'tureen.db'))
        self.addCleanup(self.db.close)
        self.runs = self.db.runs
        self.clock = 1000.0
        self.events = []
        self.checking = False

    def tick(self):
        self.clock += 1
        return self.clock

    def session(self, title='A session', kind='chat'):
        session = str(uuid.uuid4())
        self.runs.create_session(session, kind, title, at=self.tick())
        return session

    def snapshot(self, session=None):
        """Every derived row, of one session or of all: all columns of messages and their artifacts, and both FTS tables."""
        where, args = ('WHERE session_id=?', (session,)) if session else ('', ())
        with self.db._get_conn() as conn:
            messages = [tuple(row) for row in conn.execute(
                'SELECT uid, session_id, run_id, position, is_current, role, name, content, tool_calls, tool_call_id '
                f'FROM messages {where} ORDER BY session_id, position, uid', args)]
            artifacts = [tuple(row) for row in conn.execute(
                'SELECT a.message_uid, a.position, a.artifact_id FROM message_artifacts a JOIN messages m ON m.uid=a.message_uid '
                f'{where.replace("session_id", "m.session_id")} ORDER BY 1, 2', args)]
            found = [tuple(row) for row in conn.execute(
                f'SELECT session_id, message_uid, content FROM message_search {where} ORDER BY 1, 2', args)]
            titles = [tuple(row) for row in conn.execute(f'SELECT session_id, title FROM title_search {where} ORDER BY 1', args)]
        return messages, artifacts, found, titles

    def check(self, session):
        if self.checking:
            before = self.snapshot(session)
            self.assertTrue(self.runs.rebuild_session(session))
            self.assertEqual(self.snapshot(session), before)

    def rows(self, session, current_only=False):
        """(uid, position, is_current, role, name, content, tool_calls, tool_call_id) of a session, by position."""
        with self.db._get_conn() as conn:
            return [(row[0], row[1], row[2], row[3], row[4], row[5], json.loads(row[6]) if row[6] else None, row[7])
                    for row in conn.execute(
                        'SELECT uid, position, is_current, role, name, content, tool_calls, tool_call_id FROM messages '
                        f'WHERE session_id=? {"AND is_current" if current_only else ""} ORDER BY position, is_current DESC, uid',
                        (session,))]

    def search(self, words):
        with self.db._get_conn() as conn:
            return sorted(tuple(row) for row in conn.execute(
                'SELECT session_id, message_uid FROM message_search WHERE message_search MATCH ?', (words,)))

    def titles(self, words):
        with self.db._get_conn() as conn:
            return [row[0] for row in conn.execute('SELECT session_id FROM title_search WHERE title_search MATCH ?', (words,))]

    def validate(self):
        for event in self.events:
            validate_event(event)

    # The shapes, from the walk-throughs of the specification.

    def chat_with_thinking(self, session, tag=''):
        run = Run(self, session)
        run.start(user('u1' + tag, 'Why is the sky blue?'))
        run.reasoning('r1' + tag, 'The user asks about thinking-only words like rayleighzzz.')
        run.text('m1' + tag, 'Sunlight is', ' scattered by', ' the air.', role='assistant')
        run.finish()
        return run

    def tool_turn(self, session):
        run = Run(self, session, request={'kind': 'chat', 'tools': [{'name': 'get_weather'}]})
        run.start(user('u2', 'Weather in Leeds?'), tools=[{'name': 'get_weather', 'description': 'Weather',
                                                           'parameters': {'type': 'object'}}])
        run.text('m2', 'Let me look.')
        run.call('c1', 'get_weather', '{"city":"Leeds"}', parent='m2')
        run.finish(INPUT_REQUIRED, {'type': 'success', 'pendingToolCallIds': ['c1']})
        self.runs.record_change(run.id, RunChange(status(WORKING), WORKING))
        run.start({'id': 't1', 'role': 'tool', 'toolCallId': 'c1', 'content': '14°C, drizzlezzz'})
        run.result('t1', 'c1', '14°C, drizzlezzz')
        run.text('m3', 'It is 14°C with drizzle.')
        run.finish()
        return run

    def steered(self, session):
        run = Run(self, session)
        run.start(user('u3', 'Summarise the report'))
        run.text('m4', 'Working on it')
        # A message sent to the working run, where the engine took it into account.
        run.text('u4', 'Also mention the costs', role='user')
        run.text('m5', 'Here is the summary, costs included.')
        run.finish()

    def comparison(self, session):
        run = Run(self, session, kind='comparison')
        run.start(user('u5', 'Write a haiku'))
        run.emit({'type': 'SUBAGENT_STARTED', 'subagentRunId': 'a', 'name': 'Local / qwen3.5'})
        run.emit({'type': 'SUBAGENT_STARTED', 'subagentRunId': 'b', 'name': 'OpenRouter / gemma'})
        run.text('ma', end=False, subagentRunId='a')
        run.text('mb', end=False, subagentRunId='b')
        run.stream('mb', 'Autumn ', 'moonlight')
        run.stream('ma', 'Old pond')
        run.end('mb', subagentRunId='b')
        run.emit({'type': 'SUBAGENT_FINISHED', 'subagentRunId': 'b', 'outcome': {'type': 'success'}})
        run.emit({'type': 'SUBAGENT_ERROR', 'subagentRunId': 'a', 'message': 'Connection refused'})
        run.finish()

    def conversation(self, session, request=None, turns=(('n1', 'A', 'Hello from A'), ('n2', 'B', 'Hello from B'))):
        run = Run(self, session, kind='conversation', request=request or {'kind': 'conversation'})
        run.start(*([user('u6', 'Discuss tides')] if request is None else []))
        for number, (uid, name, text) in enumerate(turns, 1):
            run.emit({'type': 'STEP_STARTED', 'stepName': f'turn-{number}'})
            run.text(uid, text, name=name)
            run.emit({'type': 'STEP_FINISHED', 'stepName': f'turn-{number}'})
        return run

    def images(self, session):
        attached = [self.db.artifacts.store(PNG, 'image/png', session_id=session)['id'] for _ in range(2)]
        run = Run(self, session, kind='image')
        for artifact_id in attached:
            self.db.artifacts.take(artifact_id, run.id)
        run.start(user('u7', {'type': 'text', 'text': 'A lighthouse like '}, image(attached[0]),
                       {'type': 'text', 'text': 'these'}, image(attached[1])))
        run.call('c2', 'generate_image', '{"prompt":"lighthouse"}')
        made = self.db.artifacts.write(PNG, 'image/png', kind='image')
        run.result('t2', 'c2', [{'type': 'text', 'text': 'Here is the lighthouse.'}, image(made.id)], artifacts=[made])
        run.finish()
        return attached, made.id

    def interrupted(self, session):
        run = Run(self, session)
        run.start(user('u8', 'Plan my trip'))
        run.text('m8', 'Half a', end=False)
        run.call('c3', 'search', '{"ci', parent='m8', end=False)
        self.runs.close_interrupted(at=self.tick())
        self.check(session)
        self.events += [row['event'] for row in self.runs.read_events(run.id)[-3:]]
        return run

    def failed(self, session):
        run = Run(self, session)
        run.start(user('u9', 'Hello?'))
        run.error()

    def every_shape(self):
        sessions = [self.session(f'Session {n}') for n in range(7)]
        self.chat_with_thinking(sessions[0])
        self.tool_turn(sessions[0])
        self.chat_with_thinking_again(sessions[0])
        self.steered(sessions[1])
        self.comparison(sessions[2])
        self.images(sessions[3])
        self.superseding(sessions[4])
        self.interrupted(sessions[5])
        self.failed(sessions[6])
        submitted = Run(self, sessions[6])  # never started: the restart rule gives it RUN_ERROR alone
        self.runs.close_interrupted(at=self.tick())
        self.events.append(self.runs.read_events(submitted.id)[-1]['event'])
        return sessions

    def chat_with_thinking_again(self, session):
        run = Run(self, session)
        run.start(user('u10', 'And at sunset?'))
        run.text('m10', 'The light travels further.')
        run.finish()

    def superseding(self, session):
        first = self.conversation(session)
        first.emit({'type': 'STEP_STARTED', 'stepName': 'turn-3'})
        first.text('n3', 'A cut', end=False, name='A')
        first.error()
        # The retry names the failed turn; then another names that retry and, redundantly, the first again.
        second = self.conversation(session, {'kind': 'conversation', 'supersedes': ['n3']},
                                   (('n3b', 'A', 'A retried'),))
        second.finish()
        third = self.conversation(session, {'kind': 'conversation', 'supersedes': ['n3', 'n3b', 'missing']},
                                  (('n3c', 'A', 'A again'), ('n4', 'B', 'B answers')))
        third.finish()


class DerivedRowsTests(ShapesCase):
    # The done test.

    def test_rows_written_as_events_arrive_equal_the_rows_rebuilt_from_the_log(self):
        self.checking = True  # after every write, a rebuild of its session changes nothing
        sessions = self.every_shape()
        self.checking = False
        written = self.snapshot()
        self.assertGreater(len(written[0]), 25)
        self.assertEqual(len(written[1]), 3)
        self.assertGreater(len(written[2]), 15)
        self.assertEqual(len(written[3]), len(sessions))
        self.assertEqual(self.runs.rebuild_all(), len(sessions))
        self.assertEqual(self.snapshot(), written)
        self.assertEqual(self.runs.rebuild_all(), len(sessions))
        self.assertEqual(self.snapshot(), written)
        for session in sessions:
            self.assertTrue(self.runs.rebuild_session(session))
        self.assertEqual(self.snapshot(), written)
        self.validate()
        check_stream(self, [event for run in self.runs.read_session(sessions[0])[0] for event in
                            (e['event'] for e in run['events'])])

    def test_a_rebuild_repairs_damaged_rows_and_drops_entries_of_deleted_sessions(self):
        sessions = self.every_shape()
        written = self.snapshot()
        with self.db._get_conn() as conn:
            conn.execute("UPDATE messages SET content='damaged', is_current=0 WHERE uid='m1'")
            conn.execute("DELETE FROM messages WHERE uid='u5'")
            conn.execute("INSERT INTO message_search(session_id,message_uid,content) VALUES ('gone','x','stray')")
            conn.execute("INSERT INTO title_search(session_id,title) VALUES ('gone','stray')")
            conn.commit()
        self.assertTrue(self.runs.rebuild_session(sessions[0]))
        self.assertNotEqual(self.snapshot(), written)
        self.runs.rebuild_all()
        self.assertEqual(self.snapshot(), written)
        self.assertFalse(self.runs.rebuild_session('nobody'))

    # Each shape's rows.

    def test_a_chat_turn_with_thinking_is_the_question_and_the_reply_without_the_thinking(self):
        session = self.session()
        run = self.chat_with_thinking(session)
        self.assertEqual(self.rows(session), [
            ('u1', 1, 1, 'user', None, 'Why is the sky blue?', None, None),
            ('m1', 2, 1, 'assistant', None, 'Sunlight is scattered by the air.', None, None)])
        with self.db._get_conn() as conn:
            self.assertEqual({row[0] for row in conn.execute('SELECT run_id FROM messages')}, {run.id})

    def test_a_tool_call_goes_on_its_reply_and_its_result_is_a_tool_row(self):
        session = self.session()
        self.tool_turn(session)
        call = {'id': 'c1', 'type': 'function', 'function': {'name': 'get_weather', 'arguments': '{"city":"Leeds"}'}}
        self.assertEqual(self.rows(session), [
            ('u2', 1, 1, 'user', None, 'Weather in Leeds?', None, None),
            ('m2', 2, 1, 'assistant', None, 'Let me look.', [call], None),
            ('t1', 3, 1, 'tool', None, '14°C, drizzlezzz', None, 'c1'),
            ('m3', 4, 1, 'assistant', None, 'It is 14°C with drizzle.', None, None)])

    def test_turns_over_several_runs_follow_each_other(self):
        session = self.session()
        self.chat_with_thinking(session)
        self.tool_turn(session)
        self.chat_with_thinking_again(session)
        self.assertEqual([(uid, position) for uid, position, *_rest in self.rows(session)],
                         [('u1', 1), ('m1', 2), ('u2', 3), ('m2', 4), ('t1', 5), ('m3', 6), ('u10', 7), ('m10', 8)])

    def test_a_message_sent_to_a_working_run_is_a_user_row_where_it_was_taken(self):
        session = self.session()
        self.steered(session)
        self.assertEqual([(uid, role, content) for uid, _p, _c, role, _n, content, *_rest in self.rows(session)], [
            ('u3', 'user', 'Summarise the report'), ('m4', 'assistant', 'Working on it'),
            ('u4', 'user', 'Also mention the costs'), ('m5', 'assistant', 'Here is the summary, costs included.')])
        self.assertEqual(self.search('costs'), sorted([(session, 'u4'), (session, 'm5')]))

    def test_each_model_of_a_comparison_has_its_rows_named_for_it(self):
        session = self.session()
        self.comparison(session)
        # SUBAGENT_ERROR ended `ma`, which keeps what it had written.
        self.assertEqual([(uid, position, name, content) for uid, position, _c, _r, name, content, *_ in self.rows(session)], [
            ('u5', 1, None, 'Write a haiku'), ('mb', 2, 'OpenRouter / gemma', 'Autumn moonlight'),
            ('ma', 3, 'Local / qwen3.5', 'Old pond')])

    def test_a_conversation_names_each_participant(self):
        session = self.session()
        self.conversation(session).finish()
        self.assertEqual([(uid, name) for uid, _p, _c, _r, name, *_ in self.rows(session)],
                         [('u6', None), ('n1', 'A'), ('n2', 'B')])

    def test_images_on_the_question_and_on_a_result_are_the_messages_artifacts_in_order(self):
        session = self.session()
        attached, made = self.images(session)
        rows = self.rows(session)
        self.assertEqual(rows[0][:6], ('u7', 1, 1, 'user', None, 'A lighthouse like these'))
        uid = rows[1][0]
        self.assertTrue(uid.endswith('/c2'))
        self.assertEqual(rows[1][3:], ('assistant', None, '', [{'id': 'c2', 'type': 'function', 'function': {
            'name': 'generate_image', 'arguments': '{"prompt":"lighthouse"}'}}], None))
        self.assertEqual(rows[2][:6], ('t2', 3, 1, 'tool', None, 'Here is the lighthouse.'))
        context = self.runs.context_messages(session)
        self.assertEqual([[a['id'] for a in message['artifacts']] for message in context], [attached, [], [made]])
        self.assertEqual({a['media_type'] for m in context for a in m['artifacts']}, {'image/png'})

    def test_a_run_that_supersedes_takes_the_places_of_what_it_replaces(self):
        session = self.session()
        self.superseding(session)
        rows = [(uid, position, current, name, content) for uid, position, current, _r, name, content, *_ in self.rows(session)]
        self.assertEqual(rows, [
            ('u6', 1, 1, None, 'Discuss tides'), ('n1', 2, 1, 'A', 'Hello from A'), ('n2', 3, 1, 'B', 'Hello from B'),
            ('n3c', 4, 1, 'A', 'A again'), ('n3', 4, 0, 'A', 'A cut'), ('n3b', 4, 0, 'A', 'A retried'),
            ('n4', 5, 1, 'B', 'B answers')])
        self.assertEqual([m['uid'] for m in self.runs.context_messages(session)], ['u6', 'n1', 'n2', 'n3c', 'n4'])
        # The log keeps all three attempts.
        texts = [e['content'] for r in self.runs.read_session(session)[0] for e in r['events']
                 if e['type'] == 'TEXT_MESSAGE_START']
        self.assertEqual(texts, ['Hello from A', 'Hello from B', 'A cut', 'A retried', 'A again', 'B answers'])

    def test_a_middle_turn_replaced_by_more_messages_reads_back_where_it_stood_before_the_later_turn(self):
        # The store's rule for any run that names messages, whatever its kind asks of a request (a chat's asks for a
        # whole tail of its turns, `chat_run.whole_tail`): the replacement's messages take the places of those it
        # replaces, then the places after the last; a context reads each run's messages together where its first
        # stands (`message_order`), so the longer replacement comes whole before the turn after it.
        session = self.session()
        for question, answer in (('q1', 'a1'), ('q2', 'a2')):
            run = Run(self, session)
            run.start(user(question, question.upper()))
            run.text(answer, answer.upper(), role='assistant')
            run.finish()
        again = Run(self, session, request={'kind': 'chat', 'supersedes': ['q1', 'a1']})
        again.start(user('q1b', 'Q1 again'))
        again.text('b1', 'Again.', role='assistant')
        again.text('b2', 'And more.', role='assistant')
        again.finish()
        self.assertEqual([(uid, position, current) for uid, position, current, *_ in self.rows(session)], [
            ('q1b', 1, 1), ('q1', 1, 0), ('b1', 2, 1), ('a1', 2, 0), ('q2', 3, 1), ('a2', 4, 1), ('b2', 5, 1)])
        self.assertEqual([row['uid'] for row in message_order(self.runs.context_details(session))],
                         ['q1b', 'b1', 'b2', 'q2', 'a2'])

    def test_a_superseding_run_that_writes_nothing_replaces_nothing(self):
        session = self.session()
        self.chat_with_thinking(session)
        run = Run(self, session, request={'kind': 'chat', 'supersedes': ['m1']})
        run.start()
        run.error()
        self.assertEqual([(uid, current) for uid, _p, current, *_ in self.rows(session)], [('u1', 1), ('m1', 1)])

    def test_the_restart_rule_keeps_the_text_cut_off_and_answers_the_call(self):
        session = self.session()
        self.interrupted(session)
        rows = self.rows(session)
        self.assertEqual(rows[:2], [
            ('u8', 1, 1, 'user', None, 'Plan my trip', None, None),
            ('m8', 2, 1, 'assistant', None, 'Half a',
             [{'id': 'c3', 'type': 'function', 'function': {'name': 'search', 'arguments': '{"ci'}}], None)])
        self.assertEqual((rows[2][1:4], rows[2][5:]), ((3, 1, 'tool'), ('Interrupted', None, 'c3')))
        self.assertEqual(len(rows), 3)

    def test_a_run_that_fails_before_any_reply_keeps_the_question(self):
        session = self.session()
        self.failed(session)
        self.assertEqual(self.rows(session), [('u9', 1, 1, 'user', None, 'Hello?', None, None)])

    def test_streamed_text_is_one_row_with_the_final_text(self):
        session = self.session()
        run = Run(self, session)
        run.start(user('u1', 'Count'))
        run.text('m1', 'one', ' two', ' three')
        self.assertEqual(self.rows(session)[1][5], 'one two three')
        # Text kept after the end, which the engine does not do, still reaches the row and its entry.
        run.stream('m1', 'one two three four')
        self.assertEqual(self.rows(session)[1][5], 'one two three four')
        self.assertEqual(self.search('four'), [(session, 'm1')])
        with self.db._get_conn() as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM message_search WHERE message_uid='m1'").fetchone()[0], 1)

    # One transaction.

    def test_when_the_derived_write_fails_the_event_is_not_left_behind(self):
        session = self.session()
        run = Run(self, session)
        run.start(user('u1', 'Hi'))
        run.emit({'type': 'TEXT_MESSAGE_START', 'messageId': 'm1'})
        run.stream('m1', 'Hello')
        before, snapshot = self.runs.get_run(run.id), self.snapshot()
        made = self.db.artifacts.write(PNG, 'image/png', kind='image')
        # Not inside a connection of the test's own: a nested use would keep the failed transaction open.
        with self.db._get_conn() as conn:
            conn.execute("CREATE TEMP TRIGGER refuse BEFORE INSERT ON messages BEGIN SELECT RAISE(ABORT, 'forced'); END")
            conn.commit()
        try:
            with self.assertRaises(sqlite3.DatabaseError):
                self.runs.append_event(run.id, run.stretch, {'type': 'TEXT_MESSAGE_END', 'messageId': 'm1'},
                                       change=RunChange(status(WORKING)), artifacts=[made])
        finally:
            with self.db._get_conn() as conn:
                conn.execute('DROP TRIGGER refuse')
                conn.commit()
        self.assertEqual(self.runs.get_run(run.id), before)
        self.assertEqual(len(self.runs.read_events(run.id)), before['last_sequence'])
        self.assertEqual(self.snapshot(), snapshot)
        self.assertIsNone(self.db.artifacts.get(made.id))
        run.end('m1')
        self.assertEqual(self.rows(session)[1][5], 'Hello')

    # Search.

    def test_search_finds_what_the_user_and_the_model_wrote_in_current_messages_only(self):
        session = self.session()
        self.chat_with_thinking(session)
        self.tool_turn(session)
        self.superseding(session)
        self.assertEqual(self.search('blue'), [(session, 'u1')])
        self.assertEqual(self.search('scattered'), [(session, 'm1')])
        self.assertEqual(self.search('drizzle'), [(session, 'm3')])
        self.assertEqual(self.search('drizzlezzz'), [])  # the tool result, a string
        self.assertEqual(self.search('rayleighzzz'), [])  # the thinking
        self.assertEqual(self.search('cut'), [])  # superseded
        self.assertEqual(self.search('retried'), [])  # superseded in turn
        self.assertEqual(self.search('again'), [(session, 'n3c')])

    def test_a_tool_result_given_as_parts_is_searched_by_its_text_and_one_given_as_a_string_is_not(self):
        self.checking = True  # the rebuild writes the same entries
        session = self.session()
        self.tool_turn(session)
        self.images(session)
        self.assertEqual(self.search('lighthouse'), [(session, 't2'), (session, 'u7')])
        self.assertEqual(self.search('drizzlezzz'), [])
        written = self.snapshot(session)
        self.runs.rebuild_all()
        self.assertEqual(self.snapshot(session), written)
        self.assertEqual(self.search('here'), [(session, 't2')])

    def test_the_title_entry_follows_create_rename_and_delete(self):
        session, other = self.session('Tidal pools'), self.session('Mountain huts')
        self.assertEqual(self.titles('tidal'), [session])
        self.assertTrue(self.runs.rename_session(session, 'Coral reefs'))
        self.assertEqual(self.runs.get_session(session)['title'], 'Coral reefs')
        self.assertEqual(self.titles('tidal'), [])
        self.assertEqual(self.titles('coral'), [session])
        self.assertFalse(self.runs.rename_session('nobody', 'x'))
        self.assertTrue(self.runs.delete_session(session))
        self.assertEqual(self.titles('coral'), [])
        self.assertEqual(self.titles('huts'), [other])

    def test_deleting_a_session_leaves_no_entry_for_it_and_keeps_the_others(self):
        gone, kept = self.session('Gone fishing'), self.session('Kept fishing')
        self.chat_with_thinking(gone)
        self.chat_with_thinking(kept, 'b')
        self.assertEqual(len(self.search('blue')), 2)
        self.assertTrue(self.runs.delete_session(gone))
        with self.db._get_conn() as conn:
            for table in ('message_search', 'title_search', 'messages'):
                self.assertEqual(conn.execute(f'SELECT count(*) FROM {table} WHERE session_id=?', (gone,)).fetchone()[0], 0)
                self.assertGreater(conn.execute(f'SELECT count(*) FROM {table} WHERE session_id=?', (kept,)).fetchone()[0], 0)
        self.assertEqual(self.search('blue'), [(kept, 'u1b')])
        self.assertEqual(self.titles('fishing'), [kept])

    # The context read.

    def test_the_context_is_the_current_messages_in_order_with_their_artifacts(self):
        session = self.session()
        self.superseding(session)
        attached, made = self.images(session)
        context = self.runs.context_messages(session)
        self.assertEqual([m['position'] for m in context], list(range(1, len(context) + 1)))
        self.assertEqual([m['uid'] for m in context][:5], ['u6', 'n1', 'n2', 'n3c', 'n4'])
        self.assertEqual([[a['id'] for a in m['artifacts']] for m in context][5:], [attached, [], [made]])
        self.assertEqual(context[6]['tool_calls'][0]['function']['name'], 'generate_image')
        self.assertEqual(set(context[0]), {'uid', 'run_id', 'position', 'role', 'name', 'content', 'tool_calls',
                                           'tool_call_id', 'artifacts'})
        self.assertEqual(self.runs.context_messages('nobody'), [])

    def test_reads_and_writes_of_the_derived_rows_use_the_indexes(self):
        session = self.session()
        self.superseding(session)
        self.images(session)
        statements = []
        with self.db._get_conn() as conn:
            conn.set_trace_callback(statements.append)
            try:
                self.runs.context_messages(session)
                self.tool_turn(session)
                self.conversation(session, {'kind': 'conversation', 'supersedes': ['t1', 'm3']},
                                  (('x1', 'A', 'Again'),)).finish()
            finally:
                conn.set_trace_callback(None)
            reads = [s for s in statements if s.lstrip().upper().startswith(('SELECT', 'UPDATE'))
                     and 'messages' in s]
            self.assertGreater(len(reads), 10)
            for statement in reads:
                with self.subTest(statement=statement):
                    plan = [row[3] for row in conn.execute('EXPLAIN QUERY PLAN ' + statement)]
                    scans = [step for step in plan if step.startswith('SCAN') and 'CONSTANT ROW' not in step]
                    self.assertEqual(scans, [], plan)
                    self.assertTrue(any('PRIMARY KEY' in step or 'INDEX' in step for step in plan), plan)
            plan = ' '.join(row[3] for row in conn.execute('EXPLAIN QUERY PLAN ' + next(
                s for s in statements if 'LEFT JOIN message_artifacts' in s)))
            self.assertIn('messages_current', plan)


if __name__ == '__main__':
    unittest.main()
