"""The derived rows written an event at a time (step 14, WP-322c): the fold fed event by event and the whole
derivation, both against a frozen copy of the derivation as it was before the fold (`frozen_derive`); the rows of whole
runs through the engine against a rebuild of a copy after every write; each case that is derived whole; and a run's log
read once in a stretch, for its history and for the executor."""
import copy
import dataclasses
import sqlite3
import threading
import unittest
import uuid
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

from src.database import DatabaseManager
from src.engine import events as ev
from src.engine import records as rec
from src.engine.run import RunContext
from src.providers.transport import ProviderError
from src.run_derived import READ, Fold, derive_run
from src.run_store import MOST_HELD, KeptDetails, RunChange, RunDatabase
from src.run_words import TOLD
from src.settings_policy import MAX_TOOL_CALLS
from src.tools.executor import Executor
import frozen_derive
from test_agent_subagents import ON, SubagentCase, spawn, wait
from test_chat_run import LoopCase, WEATHER, answering, broken, call, done, piece, turn_of, waiting
from test_comparison_run import ComparisonCase
from test_decision_run import DecisionCase
from test_engine import until
from test_image_run import ImageCase
from test_run_derived import COMPLETED, PNG, WORKING, Run, ShapesCase, image, status, user

CLOSES = ('RUN_ERROR', 'SUBAGENT_ERROR')


def start(uid, **fields):
    return {'type': ev.TEXT_MESSAGE_START, 'messageId': uid, 'role': 'assistant', **fields}


def end(uid, **fields):
    return {'type': ev.TEXT_MESSAGE_END, 'messageId': uid, **fields}


def called(call_id, parent=None, **fields):
    return {'type': ev.TOOL_CALL_START, 'toolCallId': call_id, 'toolCallName': 'look',
            **({'parentMessageId': parent} if parent else {}), **fields}


def call_end(call_id):
    return {'type': ev.TOOL_CALL_END, 'toolCallId': call_id}


def result(uid, call_id, content):
    return {'type': ev.TOOL_CALL_RESULT, 'messageId': uid, 'toolCallId': call_id, 'content': content}


def begins(*messages):
    return {'type': ev.RUN_STARTED, 'runId': 's', 'input': {'messages': list(messages)}}


FINISHED = {'type': ev.RUN_FINISHED}
FAILED = {'type': ev.RUN_ERROR, 'message': 'No.'}
ART = str(uuid.uuid4())

# name -> (the last position before the run, what it replaces, its log as (event, the start's whole text)).
LOGS = {
    'a message reopened, and again with nothing said': (0, [], [
        (begins(user('u', 'Hi')), None), (start('m'), 'One'), (end('m'), None), (start('m'), ' two'), (end('m'), None),
        (start('m'), ''), (end('m'), None), (start('m'), None), (end('m'), None), (FINISHED, None)]),
    'calls with no message named, with one open, one ended, and one not the assistant\'s': (3, [], [
        (begins(user('u', 'Hi')), None), (called('c1'), '{}'), (call_end('c1'), None), (start('m', name='A'), 'Looking.'),
        (called('c2', 'm'), '{"a":1}'), (call_end('c2'), None), (end('m'), None), (called('c3', 'm'), None),
        (call_end('c3'), None), (called('c4', 'u'), '{}'), (call_end('c4'), None), (called('c5', 'new'), '{}'),
        (call_end('c5'), None), (call_end('never'), None), (result('t1', 'c1', 'x'), None),
        (result('t1', 'c1', 'said twice'), None), (start('w', role='user'), 'Wait'), (called('c6', 'w'), '{}'),
        (call_end('c6'), None), (end('w'), None), (FINISHED, None)]),
    'parts with artifacts, and results given as parts': (0, [], [
        (begins(user('u', {'type': 'text', 'text': 'See '}, image(ART), {'type': 'text', 'text': 'this'})), None),
        (called('c1'), '{}'), (call_end('c1'), None),
        (result('t1', 'c1', [{'type': 'text', 'text': 'Made.'}, image(ART), 'odd', {'type': 'image', 'source': {
            'type': 'url', 'value': 'tureen:artifact/none'}}]), None),
        (result('t2', 'c1', []), None), (result('t3', 'c1', 7), None), (FINISHED, None),
        (begins({'id': 't4', 'role': 'tool'}, user('u', 'Given again'), user('u2', 'More')), None)]),
    'a sub-agent\'s start, its error, and the message that tells of its end': (0, [], [
        (begins(user('u', 'Hi')), None), ({'type': ev.SUBAGENT_STARTED, 'subagentRunId': 'a', 'name': 'Finder'}, None),
        (start('p'), 'The parent'), (start('m', subagentRunId='a'), 'Half'), (start('e', subagentRunId='a'), ''),
        (called('c', subagentRunId='a'), '{}'), (call_end('c'), None),
        ({'type': ev.SUBAGENT_ERROR, 'subagentRunId': 'a', 'message': 'No.'}, None), (end('m'), None), (end('p'), None),
        (start('told', role='user', metadata={ev.TUREEN: {TOLD: 'a'}}), 'Finder ended.'), (end('told'), None),
        (FINISHED, None)]),
    'a run\'s error with messages open': (0, [], [
        (begins(user('u', 'Hi')), None), (start('one'), 'So far'), (start('two'), 'and so'), (start('none'), None),
        (called('c', 'one'), '{"ha'), (FAILED, None), (end('one'), None), (begins(), None), (start('three'), 'Again'),
        (end('three'), None)]),
    'an error before anything': (4, [(4, 'x')], [(begins(), None), (FAILED, None)]),
    'messages left open as a stretch ends': (0, [], [
        (begins(user('u', 'Hi')), None), (start('m'), 'Lost'), (called('c'), '{}'), (FINISHED, None), (begins(), None),
        (end('m'), None), (call_end('c'), None)]),
    'a run that replaces earlier messages with more and out of order': (6, [(5, 'y'), (2, 'x')], [
        (begins(), None), (start('m1'), 'One'), (end('m1'), None), (start('m2'), 'Two'), (end('m2'), None),
        (called('c', 'm2'), '{}'), (call_end('c'), None), (result('t', 'c', 'x'), None), (FINISHED, None)]),
}


def plain(derived):
    """What a derivation gave, whichever module's: each message's every field, and whether it is searched, in order; and
    what it makes not current."""
    return ([{**dataclasses.asdict(message), 'searched': message.searched} for message in derived.messages],
            derived.superseded)


class FoldTests(ShapesCase):
    """The fold, and `derive_run` over the log so far, against the frozen derivation after each event."""

    def walk(self, run_id, last, replaced, log):
        """Feed `log`; each start's text is short of its whole until something may read it."""
        fold, texts, events, changes = Fold(run_id, last, replaced), {}, [], 0
        for number, (event, text) in enumerate(log):
            kind = event['type']
            key = event.get('messageId') or event.get('toolCallId')
            for at, (earlier, whole) in enumerate(log[:number]):
                ended = (earlier.get('messageId') or earlier.get('toolCallId')) == key or kind in CLOSES
                if at in texts and fold.waits_for(at):
                    texts[at] = whole if ended or whole is None else whole[:len(whole) // 2]
            if kind in (ev.TEXT_MESSAGE_START, ev.TOOL_CALL_START):
                texts[number] = None
            events.append((kind, event, number))
            before = {message.uid: copy.deepcopy(message) for message in fold.derived().messages}
            changed = fold.feed(kind, copy.deepcopy(event), number, texts.get)
            after = fold.derived()
            so_far = [(kind, event, texts.get(at)) for kind, event, at in events]
            expected = derive_run(run_id, {}, so_far, last, replaced)
            frozen = plain(frozen_derive.derive_run(run_id, {}, copy.deepcopy(so_far), last, replaced))
            self.assertEqual(plain(expected), frozen, (number, kind))
            self.assertEqual(plain(after), frozen, (number, kind))
            self.assertEqual(changed.messages, [message for message in expected.messages
                                                if before.get(message.uid) != message], (number, kind))
            self.assertEqual(changed.superseded, expected.superseded if not before else (), (number, kind))
            changes += len(changed.messages)
        return fold, changes

    def test_the_logs_written_for_it(self):
        for name, (last, replaced, log) in LOGS.items():
            with self.subTest(name):
                _fold, changes = self.walk('r', last, replaced, log)
                self.assertEqual(changes > 0, name != 'an error before anything')

    def test_the_logs_of_every_shape(self):
        runs = 0
        for session in self.every_shape():
            for run in self.runs.read_session(session)[0]:
                with self.subTest(kind=run['kind'], state=run['state']):
                    replaced = [(place, uid) for place, uid in enumerate((run['request'].get('supersedes') or ()), 4)]
                    self.walk(run['id'], 3, replaced, [(row['event'], row['content']) for row in run['events']])
                    runs += 1
        self.assertEqual(runs, 12)

    def test_a_start_s_text_is_read_as_what_it_opened_ends_and_waited_for_until_then(self):
        fold, texts = Fold('r', 0, []), {1: 'So', 2: '{"a'}
        fold.feed(ev.TEXT_MESSAGE_START, start('m'), 1, texts.get)
        fold.feed(ev.TOOL_CALL_START, called('c', 'm'), 2, texts.get)
        self.assertEqual((fold.waits_for(1), fold.waits_for(2), fold.waits_for(3)), (True, True, False))
        texts.update({1: 'So it is', 2: '{"a":1}'})
        fold.feed(ev.TOOL_CALL_END, call_end('c'), 3, texts.get)
        fold.feed(ev.TEXT_MESSAGE_END, end('m'), 4, texts.get)
        self.assertEqual((fold.waits_for(1), fold.waits_for(2)), (False, False))
        message, = fold.derived().messages
        self.assertEqual((message.content, message.tool_calls[0]['function']['arguments']), ('So it is', '{"a":1}'))


class _Copy:
    """A connection provider over one connection: a copy of a database in memory."""

    def __init__(self, conn):
        self.conn = sqlite3.connect(':memory:')
        conn.backup(self.conn)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute('PRAGMA foreign_keys = ON')

    @contextmanager
    def connection(self):
        yield self.conn


def rows(conn):
    """Every derived row, all columns, the search entries among them."""
    return [[tuple(row) for row in conn.execute(query)] for query in (
        'SELECT uid, session_id, run_id, position, is_current, role, name, content, tool_calls, tool_call_id '
        'FROM messages ORDER BY uid', 'SELECT message_uid, position, artifact_id FROM message_artifacts ORDER BY 1, 2',
        'SELECT session_id, message_uid, content FROM message_search ORDER BY 1, 2, 3')]


class Watched:
    """After every write of a run's events or text, the three tables against those a rebuild makes from the log in a
    copy of the database in memory, so that the store under test, and the fold it holds, are never touched. As the test
    ends, each run's log against the frozen derivation, which the rebuild is not: the fold and `derive_run` alike."""

    def setUp(self):
        self.wrong, self.checked, self.chain, self.longest, self.wholes = [], 0, 0, 0, 0
        self.whole = self.wrote = False
        self.around = {}  # a run's id: the last position and what it replaces, as the store last gave its fold
        for name in ('append_event', 'set_content', 'close_interrupted'):
            self.wrap(name, self.compared)
        self.wrap('_derive', self.counted)
        self.wrap('_write_message', self.writing)
        follow = RunDatabase._follow

        def followed(store, conn, run, kind, text):
            self.wrote = False
            follow(store, conn, run, kind, text)
            self.chain += self.wrote
            self.longest = max(self.longest, self.chain)
            if run.get('fold') is not None:
                self.around[run['id']] = run['fold'].before
        patcher = patch.object(RunDatabase, '_follow', followed)
        patcher.start()
        self.addCleanup(patcher.stop)
        super().setUp()
        self.addCleanup(lambda: self.assertEqual(self.wrong, []))
        self.addCleanup(self.against_the_frozen)

    def against_the_frozen(self):
        """The fold fed step by step and `derive_run`, after every event they read of every run written, against the
        frozen derivation."""
        prefixes = 0
        for run_id, (last, replaced) in self.around.items():
            log = [(row['type'], row['event'], row['content']) for row in self.db.runs.read_events(run_id)
                   if row['type'] in READ]
            fold = Fold(run_id, last, replaced)
            for number, (kind, event, _text) in enumerate(log):
                fold.feed(kind, event, number, lambda at: log[at][2])
                frozen = plain(frozen_derive.derive_run(run_id, {}, log[:number + 1], last, replaced))
                self.assertEqual(plain(fold.derived()), frozen, (number, kind))
                self.assertEqual(plain(derive_run(run_id, {}, log[:number + 1], last, replaced)), frozen, (number, kind))
                prefixes += 1
        with self.db._get_conn() as conn:
            written = {row[0] for row in conn.execute(
                'SELECT r.id FROM runs r JOIN run_events e ON e.session_id=r.session_id AND e.ordinal=r.ordinal')}
        self.assertLessEqual(written, set(self.around))  # no run was passed over

    def wrap(self, name, around):
        real = getattr(RunDatabase, name)
        patcher = patch.object(RunDatabase, name, lambda store, *args, **kwargs: around(
            store, name, lambda: real(store, *args, **kwargs)))
        patcher.start()
        self.addCleanup(patcher.stop)

    def compared(self, store, name, write):
        with store._get_conn() as conn:
            if conn.in_transaction:
                return write()  # its caller's, compared as that ends
        given = write()
        with store._get_conn() as conn:
            made = _Copy(conn)
            try:
                RunDatabase(made, None, None).rebuild_all()
                if rows(conn) != rows(made.conn):
                    self.wrong.append((name, conn.execute('SELECT type FROM run_events ORDER BY at DESC, sequence DESC '
                                                          'LIMIT 1').fetchone()[0]))
            finally:
                made.conn.close()
        self.checked += 1
        return given

    def counted(self, store, _name, derive):
        if isinstance(store.connections, _Copy):
            return derive()
        self.wholes += 1
        self.chain, self.whole = 0, True
        try:
            return derive()
        finally:
            self.whole = False

    def writing(self, store, _name, write):
        if not self.whole and not isinstance(store.connections, _Copy):
            self.wrote = True  # a message the fold said the event changed
        return write()

    def assertStepped(self, least):
        """At least `least` events in a row each went through the fold held and wrote the messages it said they
        changed, with no whole derivation among them, and every write left the rebuild's rows."""
        self.assertEqual(self.wrong, [])
        self.assertGreaterEqual(self.longest, least)


class AgentRunTests(Watched, SubagentCase):
    def test_a_run_of_thirty_two_turns_with_tools(self):
        self.db.settings.set(MAX_TOOL_CALLS, None)
        replies = [[piece(f'Turn {turn}.' if turn % 3 else '', calls=[call('kit_read', key=f'{turn}-{number}')
                                                                    for number in range(3 + turn % 3)]), done()]
                   for turn in range(31)]
        task = self.go(*replies, [piece('All read.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.calls), 32)
        self.assertStepped(250)

    def test_a_run_with_two_sub_agents(self):
        self.child('Task A.', answering(piece('Reading.', calls=[call('kit_read', key=key) for key in 'abcdefg']), done()),
                   answering(piece('A found 1.'), done()))
        self.child('Task B.', broken(piece('Half')), broken(piece('Half again')))
        task = self.go([piece('Starting.', calls=[spawn('Task A.', name='a'), spawn('Task B.', name='b')]), done()],
                       [piece(calls=[wait('a', seconds=30)]), done()], [piece(calls=[wait('b', seconds=30)]), done()],
                       [piece('One of two.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual({event['type'] for _s, event in self.stored(task['id'])
                          if event['type'] in (ev.SUBAGENT_FINISHED, ev.SUBAGENT_ERROR)},
                         {ev.SUBAGENT_FINISHED, ev.SUBAGENT_ERROR})
        self.assertStepped(30)

    def test_a_run_stopped_in_a_reply(self):
        entered = threading.Event()
        self.script += [answering(piece('Reading.', calls=[call('kit_read', key='a'), call('kit_read', key='b')]), done()),
                        waiting(entered, [piece('Half a')])]
        task = self.start()
        self.assertTrue(entered.wait(10))
        until(lambda: any(event['type'] == ev.TEXT_MESSAGE_START and self.role(event) == 'assistant'
                          for _s, event in self.stored(task['id'])[-2:]))
        self.engine.cancel_task({'id': task['id']})
        self.assertEqual(self.reach(task['id'], *rec.TERMINAL)['status']['state'], rec.CANCELED)
        self.assertStepped(5)

    @staticmethod
    def role(event):
        return event.get('role', 'assistant')

    def test_a_run_that_errs(self):
        self.script += [answering(piece('Reading.', calls=[call('kit_read', key='a')]), done()),
                        broken(piece('Half')), broken(piece('Half again'))]
        task = self.start()
        self.assertEqual(self.reach(task['id'], *rec.TERMINAL)['status']['state'], rec.FAILED)
        self.assertStepped(5)

    def test_a_run_whose_transaction_is_rolled_back_in_the_middle(self):
        follow, seen = RunDatabase._follow, []

        def failing(store, conn, run, kind, text):
            follow(store, conn, run, kind, text)
            seen.append(kind)
            if seen.count(ev.TOOL_CALL_RESULT) == 2 and kind == ev.TOOL_CALL_RESULT:
                raise sqlite3.OperationalError('disk I/O error')
        with patch.object(RunDatabase, '_follow', failing):
            self.script += [answering(piece('Reading.', calls=[call('kit_read', key=key)]), done()) for key in 'abc']
            task = self.start()
            self.assertEqual(self.reach(task['id'], *rec.TERMINAL)['status']['state'], rec.FAILED)
        self.assertEqual(self.wrong, [])
        self.assertGreaterEqual(self.wholes, 2)  # one as the run began, one after what was rolled back
        self.assertEqual(self.stored(task['id'])[-1][1]['type'], ev.RUN_ERROR)


class ChatRunTests(Watched, LoopCase):
    def test_a_regeneration_that_replaces_the_last_two_turns(self):
        self.script += [answering(piece('A0'), done()), answering(piece('A1'), done()), answering(piece('A2'), done()),
                        answering(piece('Again.', calls=[call()]), done()), answering(piece('Rain.'), done())]
        session = self.made('Q0')['contextId']
        uids = [uid for task in (self.made('Q1', session), self.made('Q2', session))
                for uid in turn_of(self.tree(task['id']))[2]]
        task = self.made('Q1 again', session, self.settings(tools=[WEATHER]), supersedes=uids)
        self.results(task, 'Wet')
        self.reach(task['id'], rec.COMPLETED)
        with self.db._get_conn() as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM messages WHERE NOT is_current').fetchone()[0], 4)
        self.assertStepped(3)


class ComparisonRunTests(Watched, ComparisonCase):
    def test_a_comparison_one_of_whose_models_fails(self):
        self.answers['two'] = broken(piece('Half'))
        self.made(models=('one', 'two', 'three'))
        self.assertStepped(3)


class DecisionRunTests(Watched, DecisionCase):
    def test_a_decision(self):
        self.assertEqual(self.decided()['status']['state'], rec.COMPLETED)
        self.assertGreater(self.checked, 3)


class ImageRunTests(Watched, ImageCase):
    def test_an_image_and_one_that_fails(self):
        task = self.made()
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        with self.db._get_conn() as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM message_artifacts').fetchone()[0], 1)
        self.generate_image.side_effect = ProviderError('No.')
        self.assertEqual(self.made(context_id=task['contextId'])['status']['state'], rec.FAILED)
        self.assertGreater(self.checked, 6)


class WholeTests(Watched, ShapesCase):
    """Each case where what is held does not match, and the rows are derived whole."""

    def begun(self, **kwargs):
        run = Run(self, self.session(), **kwargs)
        run.start(user('u', 'Hi'))
        self.assertEqual(self.wholes, 1)  # nothing is held of a run that begins
        run.text('m1', 'One')
        self.assertEqual((self.wholes, self.held(run).sequence), (1, 3))
        return run

    def held(self, run):
        return self.runs._folds.get(run.id)

    def texts(self, session):
        return [(uid, position, content) for uid, position, _c, _r, _n, content, *_ in self.rows(session)]

    def test_every_shape_is_written_as_the_rebuild_writes_it(self):
        self.every_shape()
        self.assertGreater(self.checked, 90)
        self.assertEqual(self.runs._folds, {})  # let go as each run ended

    def test_nothing_held(self):
        run = self.begun()
        self.runs._folds.clear()
        run.emit(start('m2'))
        self.assertEqual((self.wholes, self.held(run)), (1, None))  # a start implies no row
        run.end('m2')
        self.assertEqual((self.wholes, self.held(run).sequence), (2, 5))

    def test_another_store_on_the_same_file(self):
        run = self.begun()
        other = DatabaseManager(self.db.db_path)
        self.addCleanup(other.close)
        # What it holds is behind the log that another wrote to.
        other.runs.append_event(run.id, run.stretch, start('m2'))
        other.runs.set_content(run.id, 4, 'Two')
        other.runs.append_event(run.id, run.stretch, end('m2'))
        wholes = self.wholes
        run.text('m3', 'Three')
        self.assertEqual(self.wholes, wholes + 1)
        self.assertEqual(self.texts(run.session), [('u', 1, 'Hi'), ('m1', 2, 'One'), ('m2', 3, 'Two'), ('m3', 4, 'Three')])
        # And one at the log's end, but of a text another has set since: no event says so.
        self.assertEqual(self.held(run).sequence, 7)
        other.runs.set_content(run.id, 2, 'One, set late')
        wholes = self.wholes
        run.call('c1', 'look', '{}', parent='m1')
        self.assertEqual(self.wholes, wholes + 1)
        self.assertEqual(self.texts(run.session)[1], ('m1', 2, 'One, set late'))

    def test_a_transaction_rolled_back_leaves_nothing_held(self):
        for after in ('a start', 'an end'):
            with self.subTest(after):
                self.wholes = 0
                run = self.begun() if after == 'a start' else self.renamed()
                key = 'm2' + run.id
                run.emit(start(key))
                run.stream(key, 'Two')
                with patch.object(RunDatabase, '_change', side_effect=sqlite3.OperationalError('disk I/O error')):
                    with self.assertRaises(sqlite3.OperationalError):
                        self.runs.append_event(run.id, run.stretch, end(key), change=RunChange(status(WORKING)))
                self.assertIsNone(self.held(run))
                self.assertEqual(self.runs.get_run(run.id)['last_sequence'], 4)
                if after == 'a start':
                    # An event of another kind takes the number of the one rolled back.
                    run.emit(start('m3' + run.id))
                    self.assertEqual(self.wholes, 1)
                run.end(key)
                self.assertEqual(self.wholes, 2)
                self.assertEqual([text for _uid, _p, text in self.texts(run.session)], ['Hi', 'One', 'Two'])

    def renamed(self):
        """A run as `begun`'s in another session, its ids its own."""
        run = Run(self, self.session())
        run.start(user('u' + run.id, 'Hi'))
        run.text('m1' + run.id, 'One')
        return run

    def test_a_fold_ahead_of_the_log_is_not_used(self):
        run = self.begun()
        ahead = copy.copy(self.held(run))
        ahead.sequence, ahead.fold = 5, Fold(run.id, 0, [])
        run.emit(start('m2'))
        self.runs._folds[run.id] = ahead
        run.end('m2')
        self.assertEqual(self.wholes, 2)
        self.assertEqual(self.texts(run.session), [('u', 1, 'Hi'), ('m1', 2, 'One'), ('m2', 3, '')])

    def test_a_message_of_another_run_that_comes_between_moves_the_run_s(self):
        first = self.begun()
        first.finish()
        run = Run(self, first.session)
        run.start(user('v', 'And?'))
        run.text('n1', 'Yes')
        self.assertEqual((self.wholes, self.texts(run.session)[2:]), (2, [('v', 3, 'And?'), ('n1', 4, 'Yes')]))
        with self.db._get_conn() as conn:
            conn.execute("INSERT INTO messages(uid, session_id, run_id, position, role) VALUES ('x', ?, ?, 9, 'tool')",
                         (run.session, first.id))
            conn.commit()
        self.runs.append_event(run.id, run.stretch, result('t', 'c', 'x'))
        self.assertEqual(self.wholes, 3)
        self.assertEqual(self.texts(run.session)[2:], [('x', 9, ''), ('v', 10, 'And?'), ('n1', 11, 'Yes'), ('t', 12, 'x')])
        self.wrong.clear()  # the rebuild has no log of the row made here by hand

    def test_what_the_run_replaces_changing_between_two_events(self):
        first = self.begun()
        first.finish()
        run = Run(self, first.session, request={'kind': 'chat', 'supersedes': ['m1']})
        run.start()
        run.text('n1', 'Again')
        self.assertEqual(self.texts(run.session), [('u', 1, 'Hi'), ('n1', 2, 'Again'), ('m1', 2, 'One')])
        run.text('n2', 'More')
        wholes = self.wholes  # the first message made `m1` not current, which the next event found
        run.text('n3', 'And more')
        self.assertEqual((self.wholes, self.held(run).before), (wholes, (1, [(2, 'm1')])))
        self.assertEqual(self.texts(run.session)[-1], ('n3', 4, 'And more'))

    def test_text_set_late_is_derived_whole_and_text_of_a_message_open_is_not(self):
        run = self.begun()
        run.emit(start('m2'))
        run.stream('m2', 'Tw', 'o')  # `m1` ended after neither of them
        run.emit(called('c1', 'm2'))
        run.emit(start('m3'))
        run.stream('m3', 'Thr')
        run.end('m2')
        run.stream('m3', 'Three')
        run.stream('c1', '{"a":1}')
        self.assertEqual(self.wholes, 1)
        run.stream('m2', 'Two, set late')
        self.assertEqual((self.wholes, self.held(run).sequence), (2, 7))
        self.assertEqual(self.texts(run.session)[2], ('m2', 3, 'Two, set late'))
        run.end('m3')
        run.emit(call_end('c1'))
        self.assertEqual(self.wholes, 2)
        self.assertEqual(self.search('late'), [(run.session, 'm2')])

    def test_reasoning_s_text_derives_nothing(self):
        run = self.begun()
        run.emit({'type': 'REASONING_START', 'messageId': 'r'})
        run.emit({'type': 'REASONING_MESSAGE_START', 'messageId': 'r', 'role': 'reasoning'})
        run.text('m2', 'Two')
        run.stream('r', 'Thinking')
        self.assertEqual(self.wholes, 1)

    def test_an_artifact_removed_and_one_that_comes_after_its_message(self):
        run = self.begun()
        made = [self.db.artifacts.write(PNG, 'image/png') for _ in range(3)]
        run.result('t1', 'c1', [image(made[0].id), image(made[1].id)], artifacts=made[:2])
        self.assertTrue(self.db.artifacts.remove(made[0].id))
        run.result('t2', 'c2', [image(made[2].id)])
        run.text('m2', 'Two')
        self.assertEqual(self.wholes, 1)
        with self.db._get_conn() as conn:
            self.assertEqual(rows(conn)[1], [('t1', 1, made[1].id)])
        self.assertEqual(self.held(run).lacking, {made[2].id})
        self.db.artifacts.add(made[2], run_id=run.id)
        run.result('t3', 'c3', 'x')
        self.assertEqual((self.wholes, self.held(run).lacking), (2, {made[0].id}))
        with self.db._get_conn() as conn:
            self.assertEqual(rows(conn)[1], [('t1', 1, made[1].id), ('t2', 0, made[2].id)])

    def test_the_event_is_taken_as_the_log_has_it(self):
        run = self.begun()
        event = start('m2', name='A')
        run.emit(event)
        event['name'] = 'changed since'
        run.end('m2')
        run.emit({**result('t', 'c', ({'type': 'text', 'text': 'Parts.'},))})  # a tuple, which JSON keeps as a list
        self.assertEqual([(row[0], row[4], row[5]) for row in self.rows(run.session)[2:]],
                         [('m2', 'A', ''), ('t', None, 'Parts.')])
        self.assertEqual(self.wholes, 1)

    def test_what_is_held_is_let_go(self):
        run = self.begun()
        self.assertTrue(self.runs.rebuild_session(run.session))
        self.assertIsNone(self.held(run))
        run.text('m2', 'Two')
        self.assertIsNotNone(self.held(run))
        self.runs.rebuild_all()
        self.assertIsNone(self.held(run))
        run.text('m3', 'Three')
        self.runs.record_change(run.id, RunChange(status(WORKING)))
        self.assertIsNotNone(self.held(run))
        self.runs.record_change(run.id, RunChange(status(COMPLETED), COMPLETED))
        self.assertIsNone(self.held(run))
        others = [self.renamed() for _ in range(MOST_HELD + 1)]
        self.assertEqual(list(self.runs._folds), [one.id for one in others[1:]])
        others[1].emit(start('last'))  # the least lately written is now the next
        others[0].text('m2' + others[0].id, 'Two')
        self.assertEqual(list(self.runs._folds), [one.id for one in (*others[3:], others[1], others[0])])
        self.runs.delete_session(others[0].session)
        self.assertIsNone(self.held(others[0]))


class HistoryTests(SubagentCase):
    """`RunContext.history()`, which reads each event once."""

    def test_it_is_the_log_after_every_event_of_a_run_and_nothing_that_reads_it_changes_what_it_keeps(self):
        emit, wrong, contexts, compared = RunContext.emit, [], {}, []

        def emitting(context, event, artifacts=()):
            given = emit(context, event, artifacts)
            contexts[context.stretch_id] = context
            fresh = [(row['sequence'], row['event']) for row in context._run.read_events()]
            kept = context.history()
            # Another agent's event may come between the two reads.
            if kept[:len(fresh)] != fresh:
                wrong.append(event['type'])
            compared.append(len(fresh))
            return given
        with patch.object(RunContext, 'emit', emitting):
            self.child('Task A.', answering(piece('Reading.', calls=[call('kit_read', key='a')]), done()),
                       answering(piece('A found 1.'), done()))
            task = self.go([piece('Go.', calls=[spawn('Task A.', name='a'), call('kit_read', key='b')]), done()],
                           [piece(calls=[wait('a', seconds=30)]), done()], [piece('Done.'), done()])
        self.assertEqual((task['status']['state'], wrong), (rec.COMPLETED, []))
        self.assertGreater(len(compared), 25)
        context, = contexts.values()
        self.assertEqual(context.history(), self.stored(task['id']))

    def reading(self, run, **given):
        """A context over the store's log of `run`, with what it asked for: (the context, the `after` of each read)."""
        asked = []

        def read_events(after=0):
            asked.append(after)
            return self.db.runs.read_events(run.id, after)
        return RunContext(SimpleNamespace(
            task_id=run.id, context_id=run.session, stretch_id='s', kind_name='agent', request={}, message=None,
            input={'messages': []}, first_stretch=True, last_asked=[], read_events=read_events, **given)), asked

    # What `test_run_derived.Run` asks of its test.
    events = ()

    def tick(self):
        return None

    def check(self, session):
        pass

    @property
    def runs(self):
        return self.db.runs

    def written(self):
        self.events = []
        session = str(uuid.uuid4())
        self.db.runs.create_session(session, 'agent', 'A session')
        run = Run(self, session)
        run.start(user('u', 'Hi'))
        run.text('m1', 'One')
        return run

    def test_each_call_reads_what_is_after_the_last_it_holds(self):
        run = self.written()
        context, asked = self.reading(run)
        self.assertEqual(context.history(), self.stored(run.id))
        run.text('m2', 'Two')
        self.assertEqual([sequence for sequence, _event in context.history()], [1, 2, 3, 4, 5])
        self.assertEqual(context.history(), self.stored(run.id))
        self.assertEqual(asked, [0, 2, 4])
        # A run deleted since has no log, as a read of the store says.
        self.db.runs.delete_session(run.session)
        self.assertEqual(context.history(), [])

    def test_a_caller_that_changes_what_it_was_given_changes_nobody_else_s(self):
        run = self.written()
        context, _asked = self.reading(run)
        given = context.history()
        given[1][1]['messageId'] = 'another'
        given[2][1].clear()
        del given[0]
        given.append('odd')
        self.assertEqual(context.history(), self.stored(run.id))

    def test_threads_that_read_as_the_log_grows(self):
        run = self.written()
        context, _asked = self.reading(run)
        stop, wrong = threading.Event(), []

        def read():
            last = 0
            while not stop.wait(0.001):
                found = [sequence for sequence, _event in context.history()]
                if found != list(range(1, len(found) + 1)) or len(found) < last:
                    wrong.append(found)
                last = len(found)
        threads = [threading.Thread(target=read, daemon=True) for _ in range(4)]
        for thread in threads:
            thread.start()
        try:
            for number in range(40):
                run.text(f'n{number}', 'More')
        finally:
            stop.set()
            for thread in threads:
                thread.join(10)
        self.assertEqual(wrong, [])
        self.assertEqual(context.history(), self.stored(run.id))

    def test_a_start_s_text_is_read_again_until_what_it_opened_has_ended(self):
        run = self.written()
        context, asked = self.reading(run)

        def read():
            self.assertEqual(context.log_rows(), self.db.runs.read_events(run.id))
            return [row['content'] for row in context.log_rows() if row['type'] in ev.CONTENT]
        run.emit(start('m2'))
        run.stream('m2', 'Tw')
        run.emit(called('c1'))
        run.stream('c1', '{"a"')
        self.assertEqual(read(), ['One', 'Tw', '{"a"'])
        run.text('m3', 'Three')
        run.stream('m2', 'Two')
        run.stream('c1', '{"a":1}')
        self.assertEqual(read(), ['One', 'Two', '{"a":1}', 'Three'])
        self.assertEqual(asked[-1], 2)  # from the last event before `m2`, which is open
        run.end('m2')
        self.assertEqual(read(), ['One', 'Two', '{"a":1}', 'Three'])
        run.stream('c1', '{"a":12}')
        self.assertEqual(read(), ['One', 'Two', '{"a":12}', 'Three'])
        run.emit(call_end('c1'))
        read()
        asked.clear()
        read()
        self.assertEqual(set(asked), {self.db.runs.get_run(run.id)['last_sequence'] - 1})
        # A run's error closes what it leaves open.
        run.emit(start('m4'))
        run.stream('m4', 'Fo')
        run.error()
        self.assertEqual(read(), ['One', 'Two', '{"a":12}', 'Three', 'Fo'])
        asked.clear()
        read()
        self.assertEqual(set(asked), {self.db.runs.get_run(run.id)['last_sequence'] - 1})


class KeptReadTests(SubagentCase):
    """What the executor and a request read of the log through the stretch's context, at every read of whole runs,
    against a read of the whole log in the same snapshot of the store."""

    def setUp(self):
        self.wrong, self.logs, self.details, self.most = [], 0, 0, 0
        super().setUp()
        executor_read, details = Executor._read, RunDatabase.context_details

        def reading(executor, context):
            def both():
                kept = executor_read(executor, context)
                # A context that keeps nothing: the whole log, from the store.
                fresh = executor_read(executor, SimpleNamespace(task_id=context.task_id, context_id=context.context_id,
                                                                profile=context.profile))
                if kept != fresh:
                    self.wrong.append('log')
                return kept
            self.logs += 1
            self.most = max(self.most, len(executor.runs.read_events(context.task_id)))
            return self.snapshot(executor.runs, both)

        def detailing(store, session, kept=None):
            def both():
                given, fresh = details(store, session, kept), details(store, session)
                if given != fresh or list(given['given']) != list(fresh['given']):
                    self.wrong.append('details')
                return given
            self.details += kept is not None
            return self.snapshot(store, both)
        for owner, name, function in ((Executor, '_read', reading), (RunDatabase, 'context_details', detailing)):
            patcher = patch.object(owner, name, function)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(lambda: self.assertEqual(self.wrong, []))

    @staticmethod
    def snapshot(store, read):
        with store._get_conn() as conn:
            began = not conn.in_transaction
            if began:
                conn.execute('BEGIN')
            try:
                return read()
            finally:
                if began:
                    conn.rollback()

    def assertRead(self, logs, details, most=0):
        self.assertEqual(self.wrong, [])
        self.assertGreaterEqual(self.logs, logs)
        self.assertGreaterEqual(self.details, details)
        self.assertGreaterEqual(self.most, most)

    def test_a_run_of_thirty_two_turns_with_tools(self):
        replies = [[piece(f'Turn {turn}.', thinking='Hmm.' if turn % 2 else '',
                          calls=[call('kit_read', key=f'{turn}-{number}') for number in range(1 + turn % 3)]), done()]
                   for turn in range(31)]
        task = self.go(*replies, [piece('All read.'), done()])
        self.assertEqual((task['status']['state'], len(self.calls)), (rec.COMPLETED, 32))
        self.assertRead(60, 32, 350)

    def test_a_run_with_a_sub_agent(self):
        self.child('Task A.', *(answering(piece('Reading.', thinking='So.', calls=[call('kit_read', key=key)]), done())
                                for key in 'abcd'), answering(piece('A found 1.'), done()))
        task = self.go([piece('Go.', calls=[spawn('Task A.', name='a'), call('kit_read', key='b')]), done()],
                       [piece(calls=[call('kit_read', key='c')]), done()],
                       [piece(calls=[wait('a', seconds=30)]), done()], [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertRead(12, 9)

    def test_a_run_taken_up_again_after_an_answer(self):
        task = self.go([piece('Reading.', calls=[call('kit_read', key='a')]), done()],
                       [piece('Fetching.', calls=[call('kit_network', url='https://example.org')]), done()],
                       tools=[*ON, 'kit_network'])
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        before = self.logs, self.details
        self.script += [answering(piece(calls=[call('kit_read', key='b')]), done()), answering(piece('Fetched.'), done())]
        self.assertEqual(self.respond(task['id'], 'allow_once')['status']['state'], rec.COMPLETED)
        self.assertRead(before[0] + 3, before[1] + 2)

    def test_a_run_stopped_as_it_thinks_and_the_session_s_next(self):
        entered = threading.Event()
        self.script += [answering(piece('Reading.', calls=[call('kit_read', key='a')]), done()),
                        waiting(entered, [piece(thinking='Half a')])]
        task = self.start()
        self.assertTrue(entered.wait(10))
        self.engine.cancel_task({'id': task['id']})
        self.assertEqual(self.reach(task['id'], *rec.TERMINAL)['status']['state'], rec.CANCELED)
        before = self.logs, self.details
        task = self.run_agent([piece('Reading.', calls=[call('kit_read', key='b')]), done()], [piece('Read.'), done()],
                              context_id=task['contextId'])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertRead(before[0] + 3, before[1] + 2)


class KeptDetailsTests(ShapesCase):
    """`RunDatabase.context_details` with what one caller keeps, against a read of the whole."""

    def read(self, session, kept):
        given, fresh = self.runs.context_details(session, kept), self.runs.context_details(session)
        self.assertEqual(given, fresh)
        self.assertEqual(list(given['given']), list(fresh['given']))
        return given

    def test_every_shape_read_after_every_event(self):
        kept, read, check = KeptDetails(), [], self.check

        def checking(session):
            nonlocal kept
            if read and read[-1] != session:
                kept = KeptDetails()
            read.append(session)
            self.read(session, kept)
            return check(session)
        with patch.object(self, 'check', checking):
            self.every_shape()
        self.assertGreater(len(read), 90)

    def test_a_reasoning_s_text_is_read_again_until_it_ends(self):
        session, kept = self.session(), KeptDetails()
        first = Run(self, session)
        first.start(user('u', 'Hi'))
        first.text('m1', 'One')
        self.read(session, kept)
        self.assertEqual((kept.at, kept.whole), ((1, 3), 2))
        first.emit({'type': 'REASONING_START', 'messageId': 'r'})
        first.emit({'type': 'REASONING_MESSAGE_START', 'messageId': 'r', 'role': 'reasoning'})
        first.stream('r', 'Hm')
        self.assertEqual(self.read(session, kept)['events'][-1]['content'], 'Hm')
        first.text('m2', 'Two')
        self.assertEqual((kept.at, kept.whole), ((1, 4), 2))
        first.stream('r', 'Hmm')
        self.assertEqual(self.read(session, kept)['events'][2]['content'], 'Hmm')
        first.emit({'type': 'REASONING_MESSAGE_END', 'messageId': 'r'})
        self.read(session, kept)
        self.assertEqual((kept.at, kept.whole), ((1, 8), 5))
        # The session's next run, once this one has ended.
        first.finish()
        second = Run(self, session)
        second.start(user('v', 'And?'))
        second.text('n1', 'Yes')
        self.read(session, kept)
        self.assertEqual((kept.at, kept.whole), ((2, 3), 8))
        # An earlier run with another event would be read again (a session has one run at a time, so none comes).
        runs = kept.runs
        self.assertTrue(kept.stands(runs))
        self.assertTrue(kept.stands([runs[0], (*runs[1][:2], 9)]))
        self.assertFalse(kept.stands([(*runs[0][:2], 99), runs[1]]))
        self.assertFalse(kept.stands(runs[1:]))

    def test_a_run_whose_messages_are_replaced_is_left_out(self):
        session, kept = self.session(), KeptDetails()
        first = Run(self, session)
        first.start(user('u', 'Hi'))
        first.text('m1', 'One')
        first.finish()
        self.assertEqual(list(self.read(session, kept)['given']), ['u'])
        run = Run(self, session, request={'kind': 'chat', 'supersedes': ['u', 'm1']})
        run.start(user('v', 'Hello'))
        given = self.read(session, kept)
        self.assertEqual((list(given['runs']), list(given['given'])), ([run.id], ['v']))

    def test_a_compact_between_runs_is_read_once_it_has_completed(self):
        def compact(ended):
            run = Run(self, session, 'compact')
            run.start()
            run.emit({'type': 'CUSTOM', 'name': ev.SUMMARY, 'value': {'text': run.id, 'runs': [first.id]}})
            if ended:
                run.finish()
            return run

        def change(statement):
            with self.runs._get_conn() as conn:
                conn.execute(statement, (run.id,))
                conn.commit()

        def summaries(found):
            return [event['ours']['text'] for event in found['events'] if event['name'] == ev.SUMMARY]
        session, kept, early = self.session(), KeptDetails(), KeptDetails()
        first = Run(self, session)
        first.start(user('u', 'Hi'))
        first.text('m1', 'One')
        first.finish()
        self.read(session, kept)
        self.read(session, early)
        # Under way it is not read, and what is kept stands; completed, it is read, and is still no run that holds a message.
        run = compact(False)
        self.assertEqual(summaries(self.read(session, kept)), [])
        run.finish()
        given = self.read(session, kept)
        self.assertEqual((summaries(given), list(given['runs'])), ([run.id], [first.id]))
        self.assertEqual([place[1] for place in kept.runs], [first.id, run.id])
        # Another, stopped, is never read.
        stopped = compact(False)
        self.runs.record_change(stopped.id, RunChange(status(rec.CANCELED), rec.CANCELED))
        self.assertEqual(summaries(self.read(session, kept)), [run.id])
        second = Run(self, session)
        second.start(user('v', 'And?'))
        second.text('n1', 'Yes')
        self.assertEqual(summaries(self.read(session, kept)), [run.id])
        second.finish()
        # What was kept from before the compact takes it in, in its place, with the run after it.
        self.assertEqual(summaries(self.read(session, early)), [run.id])
        # A kept read that holds the run after it, and not it, reads all again: it completed out of its order, or is gone.
        for wrong in ([kept.runs[0], kept.runs[2]], [kept.runs[0], (kept.runs[1][0], 'other', kept.runs[1][2]), kept.runs[2]]):
            self.assertFalse(kept.stands(wrong))
        change("UPDATE runs SET state='TASK_STATE_FAILED' WHERE id=?")
        self.assertEqual(summaries(self.read(session, kept)), [])
        change("UPDATE runs SET state='TASK_STATE_COMPLETED' WHERE id=?")
        self.assertEqual(summaries(self.read(session, kept)), [run.id])
        change('DELETE FROM runs WHERE id=?')
        self.assertEqual(summaries(self.read(session, kept)), [])

    def test_messages_given_after_a_reasoning_never_ended_go_with_their_run(self):
        session, kept = self.session(), KeptDetails()
        first = Run(self, session)
        first.start(user('u', 'Hi'))
        first.text('m1', 'One')
        first.emit({'type': 'REASONING_START', 'messageId': 'r'})
        first.emit({'type': 'REASONING_MESSAGE_START', 'messageId': 'r', 'role': 'reasoning'})
        # Ended with no event that says so, as the engine never ends a run.
        self.runs.record_change(first.id, RunChange(status(COMPLETED), COMPLETED))
        second = Run(self, session)
        second.start(user('v', 'And?'))
        second.text('n1', 'Yes')
        self.assertEqual(list(self.read(session, kept)['given']), ['u', 'v'])
        self.assertEqual((kept.at, kept.whole), ((1, 4), 2))  # inside the first run, though the second is read
        with self.db._get_conn() as conn:
            conn.execute('UPDATE messages SET is_current=0 WHERE run_id=?', (second.id,))
            conn.commit()
        self.assertEqual(list(self.read(session, kept)['given']), ['u'])

    def test_what_a_caller_does_with_an_answer_changes_nobody_else_s(self):
        session, kept = self.session(), KeptDetails()
        run = Run(self, session)
        run.start(user('u', 'Hi'))
        run.text('m1', 'One')
        given = self.runs.context_details(session, kept)
        given['events'][0].clear()
        del given['events'][1:]
        given['given'].clear()
        given['messages'].clear()
        self.assertEqual(len(self.read(session, kept)['events']), 2)


if __name__ == '__main__':
    unittest.main()
