"""The engine's client: the in-process engine's interface over the socket. Its members against the engine's, its
refusals, the order and threads of its subscriptions, its deadlines, a lost connection, the tables of tests that
cannot apply over the socket, and a real daemon in a second process followed as a view follows a run. The engine's
own tests run against the client too (`engine_modes`); these are what only a client has. No host, no model; every
wait has a deadline, and the daemon a test starts is ended by its own id if it is still there.
"""
import ast
import inspect
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

import engine_modes
import socket_daemon
import test_chat_run
import test_comparison_run
import test_decision_run
import test_engine
import test_generate_run
import test_image_run
import test_model_conversation_run
import test_reader
from engine_kind import WAIT, Reader, normal, until
from src.diagrams import renderer
from src.engine import client as client_module
from src.engine import engine as engine_module
from src.engine import names
from src.engine import hosts, library, models
from src.engine import events as ev
from src.engine import records as rec
from src.engine.calls import EngineService
from src.engine.client import CallTimedOut, EngineClient, attached
from src.engine.connection import CALL_SECONDS, Connection, ConnectionClosed, hello
from src.engine.engine import Engine
from src.engine.errors import EngineError
from src.engine.reader import Follower, find_all, MESSAGE
from src.engine.run import Finish
from src.engine.server import Server
from src.mcp import sign_in
from src.tools import os_write
from src.runtime import Runtime
from test_daemon import CHILD, cmdline, gone, signal_exactly

ROOT = Path(__file__).resolve().parents[1]
TOOL = {'kind': 'tool', 'name': 'echo'}
# The gate each session of the `opens` script waits on before it writes anything of its own.
GATES: dict = {}


def opens(context):
    """Waits for its gate, then writes twenty pieces: what a subscriber is sent after it joined is live."""
    stopped = threading.Event()
    context.on_cancel(stopped.set)
    gate = GATES[context.context_id]
    while not gate.wait(0.05):
        if stopped.is_set():
            return None
    with context.text() as message:
        for number in range(20):
            message.write(f'{number} ')
    return Finish()


STEPS = 600  # stored events: twice this


def many(context):
    """Writes `STEPS` steps, each two stored events, then waits for its gate and finishes."""
    stopped = threading.Event()
    context.on_cancel(stopped.set)
    for number in range(STEPS):
        context.emit(ev.step_started(f'step {number}'))
        context.emit(ev.step_finished(f'step {number}'))
    gate = GATES[context.context_id]
    while not gate.wait(0.05):
        if stopped.is_set():
            return None
    return Finish()


def asks(context):
    """Ends its stretch with a question: the run waits, as a stopping engine leaves it."""
    return context.ask([context.interrupt(ev.QUESTION, 'Which?')])


socket_daemon.SCRIPTS.update(opens=opens, asks=asks, many=many)


def started(script, context_id=None):
    message = rec.message(str(uuid.uuid4()), rec.ROLE_USER, [rec.text_part('Go')],
                          context_id=context_id or f'{script}:{uuid.uuid4()}')
    return rec.send_params(message, TOOL)


def public(cls):
    """The public members of a class: its attributes, and those its `__init__` sets on `self`."""
    found = {name for name in dir(cls) if not name.startswith('_')}
    for node in ast.walk(ast.parse(inspect.getsource(cls.__init__).strip())):
        if (isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Store) and isinstance(node.value, ast.Name)
                and node.value.id == 'self' and not node.attr.startswith('_')):
            found.add(node.attr)
    return found


class MemberTests(unittest.TestCase):
    """Every public member of `Engine` is the client's, or listed with why not; and the calls take the same."""

    def test_every_member_of_the_engine_is_mirrored_or_listed(self):
        engine, client = public(Engine), public(EngineClient)
        mirrored, listed = set(client_module.MIRRORED), set(client_module.NOT_MIRRORED)
        self.assertFalse(mirrored & listed)
        self.assertEqual(engine - mirrored - listed, set(), 'A member of the engine the client neither has nor lists')
        self.assertEqual((mirrored | listed) - engine, set(), 'Listed, and no member of the engine')
        self.assertLessEqual(mirrored, client)
        self.assertEqual(listed & client, set(), 'Listed as not mirrored, and the client has it')

    def test_each_call_takes_the_engine_s_parameters_and_a_deadline(self):
        for name in engine_modes.CALLS:
            with self.subTest(call=name):
                theirs = [p for p in inspect.signature(getattr(Engine, name)).parameters if p != 'self']
                ours = [p for p in inspect.signature(getattr(EngineClient, name)).parameters if p != 'self']
                left = [p for p in theirs if (name, p) not in client_module.NOT_TAKEN]
                self.assertEqual(ours, left + (['timeout'] if name not in ('unsubscribe', 'listen', 'listen_sessions',
                                                                          'listen_changes') else []))
        for name, parameter in client_module.NOT_TAKEN:
            self.assertIn(parameter, inspect.signature(getattr(Engine, name)).parameters)

    def test_the_deadlines_outlast_the_engine_s_waits(self):
        self.assertEqual(client_module.HOLD_SECONDS, engine_module.HOLD_SECONDS)
        self.assertEqual(client_module.STOP_SECONDS, engine_module.STOP_SECONDS)
        self.assertEqual(client_module.QUEUE_LIMIT, engine_module.QUEUE_LIMIT)
        # A call that asks a host is answered by the engine at its own time, which the client's outlasts.
        self.assertEqual((client_module.HOST_SECONDS, client_module.WRITE_SECONDS, client_module.EMBEDDING_SECONDS),
                         (hosts.HOST_SECONDS, models.WRITE_SECONDS, models.EMBEDDING_SECONDS))
        # Its time in the host's lane, then its own.
        for method in ('plans/answer', 'hosts/test', 'hosts/account', 'models/get', 'models/running', 'sessions/countTokens',
                       'runs/instructionsPreview'):
            self.assertGreater(client_module.TIMEOUTS[method], 2 * hosts.HOST_SECONDS)
        self.assertGreater(client_module.TIMEOUTS['models/list'], models.EMBEDDING_SECONDS)
        # A search, or a check of indexes' models, waits for the host's lane, then takes the library's time.
        self.assertEqual(client_module.SEARCH_SECONDS, library.SEARCH_SECONDS)
        for method in ('collections/search', 'indexes/check'):
            self.assertGreater(client_module.TIMEOUTS[method],
                               hosts.HOST_SECONDS + max(library.SEARCH_SECONDS, library.CHECK_SECONDS))
        for method in ('models/unload', 'models/delete'):
            self.assertGreater(client_module.TIMEOUTS[method], hosts.HOST_SECONDS + models.WRITE_SECONDS)
        self.assertEqual(client_module.KEEP_SECONDS, os_write.KEEP_SECONDS)
        self.assertGreater(client_module.TIMEOUTS['changes/revert'], 2 * os_write.KEEP_SECONDS)


class ClientCase(unittest.TestCase):
    """The socket daemon's scripted kinds in a runtime of this process, served on a socket, and a client of it."""

    def setUp(self):
        self.before = set(threading.enumerate())
        self.folder = tempfile.mkdtemp(prefix='tl')
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.runtime = Runtime(os.path.join(self.folder, 'data'), kinds=socket_daemon.kinds()).start()
        self.addCleanup(self.runtime.stop)
        self.engine = self.runtime.engine
        self.path = os.path.join(self.folder, 'run', 's')
        self.server = Server(self.path, EngineService(self.engine, f'unix:{self.path}', '0.0-test'),
                             marks=lambda _sock: False).start()
        self.addCleanup(self.server.stop)
        self.client = self.connect()

    def connect(self):
        made = EngineClient(Connection.open(self.path, hello('test', '0', 'window')))
        self.addCleanup(made.close)
        return made

    def finished(self, script='reply'):
        task = self.client.send(started(script))
        until(lambda: self.client.get_task({'id': task['id']})['status']['state'] == rec.COMPLETED)
        return task

    def follow(self, subscribe, params, deliver=None):
        """Subscribe on `subscribe`; returns the subscription and what was seen, in order: ('item', item) as
        `deliver` is entered and ('closed', record)."""
        seen: list = []

        def taking(item):
            seen.append(('item', item))
            if deliver is not None:
                deliver(item)
        subscription = subscribe(params, taking, lambda record: seen.append(('closed', record)))
        return subscription, seen


class RefusalTests(ClientCase):
    """A refusal over the socket is the engine's: the same class, code, message and data."""

    def test_each_refusal_is_the_engine_s(self):
        done = self.finished()
        waiting = self.client.send(started('waits'))
        until(lambda: self.client.read_events({'taskId': waiting['id']}))
        none = str(uuid.uuid4())
        cases = [('get_task', {'id': none}), ('get_task', {'taskId': 'x'}), ('get_task', []),
                 ('cancel_task', {'id': done['id']}), ('send', {'message': {}}),
                 ('list_tasks', {'pageSize': 1000}), ('list_tasks', {'status': 'DONE'}),
                 ('pause', {'taskId': done['id']}), ('stop_subagent', {'taskId': waiting['id'], 'subagentRunId': 'x'}),
                 ('read_events', {'taskId': ''}), ('read_session', {'contextId': 'x', 'limit': -1}),
                 ('get_session', {}), ('delete_session', {'contextId': 3}),
                 ('subscribe_events', {'taskId': none}), ('subscribe_events', {'taskId': done['id'], 'lastSeenSequence': 99}),
                 ('subscribe_task', {'id': done['id'], 'lastSeenGeneration': 99}), ('subscribe_task', {'id': none})]
        for name, params in cases:
            with self.subTest(call=name, params=params):
                here, there = self.refusal(self.engine, name, params), self.refusal(self.client, name, params)
                self.assertIs(type(there), type(here))
                self.assertEqual((there.code, there.message, there.data), (here.code, here.message, here.data))
        self.client.cancel_task({'id': waiting['id']})
        self.assertEqual(self.engine._subscriptions, {})

    def refusal(self, engine, name, params):
        call = getattr(engine, name)
        try:
            if name.startswith('subscribe'):
                call(params, lambda item: None, lambda record: None)
            else:
                call(params)
        except EngineError as error:
            return error
        raise AssertionError(f'{name} was not refused')

    def test_the_results_are_the_engine_s(self):
        task = self.finished()
        for name, params in (('get_task', {'id': task['id']}), ('list_tasks', {'contextId': task['contextId']}),
                             ('get_run', {'taskId': task['id']}), ('read_events', {'taskId': task['id']}),
                             ('get_session', {'contextId': task['contextId']}),
                             ('read_session', {'contextId': task['contextId']}), ('list_tasks', None)):
            with self.subTest(call=name):
                self.assertEqual(getattr(self.client, name)(params), getattr(self.engine, name)(params))
        self.assertEqual(self.client.delete_session({'contextId': task['contextId']}), {'deleted': True})
        self.assertEqual(self.client.delete_session({'contextId': task['contextId']}), {'deleted': False})


class SubscriptionTests(ClientCase):
    """A subscription's items and its closing record are the engine's, in order, one at a time, on a thread of
    its own; `closed` comes once, after the last."""

    def test_items_and_the_close_are_the_engine_s_in_order_and_one_at_a_time(self):
        task = self.finished()
        busy, overlapped, threads = threading.Lock(), [], set()

        def slow(item):
            if not busy.acquire(blocking=False):
                overlapped.append(item)
                return
            try:
                threads.add(threading.current_thread().name)
                time.sleep(0.002)
            finally:
                busy.release()
        for which, params in (('subscribe_events', {'taskId': task['id']}), ('subscribe_task', {'id': task['id']})):
            with self.subTest(which=which):
                theirs, seen_there = self.follow(getattr(self.engine, which), params)
                ours, seen_here = self.follow(getattr(self.client, which), params, slow)
                until(lambda: seen_here and seen_here[-1][0] == 'closed' and seen_there
                      and seen_there[-1][0] == 'closed')
                self.assertEqual([kind for kind, _v in seen_here].count('closed'), 1)
                self.assertEqual(seen_here[-1], ('closed', {'requestId': ours, 'taskId': task['id'],
                                                            'reason': 'finished'}))
                self.assertTrue(all(item['requestId'] == ours for kind, item in seen_here[:-1]))
                strip = [(kind, {key: value for key, value in item.items() if key != 'requestId'})
                         for kind, item in seen_there]
                self.assertEqual(normal([(kind, {key: value for key, value in item.items() if key != 'requestId'})
                                         for kind, item in seen_here]), normal(strip))
                self.assertGreater(len(seen_here), 3 if which == 'subscribe_events' else 1)
        self.assertEqual(overlapped, [])
        self.assertTrue(all(name.startswith('TureenClientSubscription') for name in threads), threads)

    def test_unsubscribe_closes_it_and_nothing_starts_after(self):
        task = self.client.send(started('trickles'))
        entered, release = threading.Event(), threading.Event()
        after: list = []

        def held(item):
            if unsubscribed.is_set():
                after.append(item)
            entered.set()
            release.wait(WAIT)
        unsubscribed = threading.Event()
        subscription, seen = self.follow(self.client.subscribe_events, {'taskId': task['id']}, held)
        self.assertTrue(entered.wait(WAIT))
        self.client.unsubscribe(subscription)
        unsubscribed.set()
        release.set()
        until(lambda: seen and seen[-1][0] == 'closed')
        self.assertEqual(seen[-1][1], {'requestId': subscription, 'taskId': task['id'], 'reason': 'unsubscribed'})
        self.assertEqual(after, [])
        until(lambda: self.engine._subscriptions == {}, message='The daemon still follows the run')
        self.client.unsubscribe(subscription)  # again: nothing
        self.client.unsubscribe(12345)

    def test_a_deliver_that_falls_behind_is_closed_slow_and_its_stream_ended(self):
        params = started('opens')
        gate = GATES[params['message']['contextId']] = threading.Event()
        task = self.client.send(params)
        until(lambda: self.client.read_events({'taskId': task['id']}))  # RUN_STARTED, and no more till the gate
        self.client.queue_limit = 1
        entered, release = threading.Event(), threading.Event()

        def held(item):
            entered.set()
            release.wait(WAIT)
        subscription, seen = self.follow(self.client.subscribe_events, {'taskId': task['id']}, held)
        self.assertTrue(entered.wait(WAIT))
        outbox, _stream = self.client._subscriptions[subscription]
        gate.set()
        until(lambda: outbox.ended, message='The subscription was not dropped')  # its deliver is still held
        self.assertEqual(len(seen), 1)
        release.set()
        until(lambda: seen and seen[-1][0] == 'closed')
        self.assertEqual(seen[-1][1], {'requestId': subscription, 'taskId': task['id'], 'reason': 'slow'})
        until(lambda: subscription not in self.server_streams(), message='The daemon still sends the stream')
        self.assertFalse(self.client.stopped)
        self.client.queue_limit = client_module.QUEUE_LIMIT
        follower = Follower(self.client, task['id']).start()
        self.assertEqual(follower.wait(WAIT), Follower.FINISHED)
        self.assertEqual(find_all(follower.reader.tree(), MESSAGE)[-1]['fields']['text'],
                         ''.join(f'{number} ' for number in range(20)))

    def server_streams(self):
        return [request for connection in list(self.server._connections) for request in connection.streams]

    def test_a_late_joiner_s_replay_does_not_count_against_the_bound(self):
        # A replay ten times the bound, delivered slower than it comes: as in the engine, none of it is dropped.
        params = started('many')
        gate = GATES[params['message']['contextId']] = threading.Event()
        task = self.client.send(params)
        until(lambda: len(self.client.read_events({'taskId': task['id']})) >= 2 * STEPS + 1, timeout=30)
        self.client.queue_limit = STEPS // 10
        subscription, seen = self.follow(self.client.subscribe_events, {'taskId': task['id']},
                                         lambda item: time.sleep(0.001))
        found = self.client._subscriptions.get(subscription)
        self.assertIsNotNone(found, f'Dropped during its replay: {seen[-1:]}')
        outbox, _stream = found
        until(lambda: len(outbox._items) > self.client.queue_limit, message='The replay never piled up')
        gate.set()
        until(lambda: seen and seen[-1][0] == 'closed', timeout=30)
        self.assertEqual(seen[-1][1]['reason'], 'finished')
        stored = [(row['sequence'], row['event']) for row in self.client.read_events({'taskId': task['id']})]
        self.assertEqual([(item['sequence'], item['event']) for _kind, item in seen[:-1]], stored)

    def test_a_deliver_that_raises_is_closed_error_and_its_stream_ended(self):
        task = self.client.send(started('trickles'))

        def raising(item):
            raise RuntimeError('A reader that fails (a test)')
        with self.assertLogs('src.engine.feed', 'ERROR'):
            _subscription, seen = self.follow(self.client.subscribe_events, {'taskId': task['id']}, raising)
            until(lambda: seen and seen[-1][0] == 'closed')
        self.assertEqual(seen[-1][1]['reason'], 'error')
        until(lambda: self.engine._subscriptions == {}, message='The daemon still follows the run')

    def test_a_listener_hears_of_each_change_and_closes_unsubscribed(self):
        heard, closed = [], []
        listener = self.client.listen(heard.append, closed.append)
        task = self.finished()
        until(lambda: {'contextId': task['contextId'], 'taskId': task['id']} in heard)
        self.client.unsubscribe(listener)
        until(lambda: closed)
        self.assertEqual(closed, [{'requestId': listener, 'reason': 'unsubscribed'}])

    def test_a_stream_the_engine_ends_closes_with_its_reason(self):
        for end in ('delete', 'stop'):
            with self.subTest(end=end):
                task = self.client.send(started('waits' if end == 'delete' else 'asks'))
                state = rec.WORKING if end == 'delete' else rec.INPUT_REQUIRED
                until(lambda: self.client.get_task({'id': task['id']})['status']['state'] == state
                      and self.client.read_events({'taskId': task['id']}))
                _theirs, there = self.follow(self.engine.subscribe_events, {'taskId': task['id']})
                _ours, here = self.follow(self.client.subscribe_events, {'taskId': task['id']})
                if end == 'delete':
                    self.client.delete_session({'contextId': task['contextId']})
                else:
                    self.engine.stop()
                until(lambda: here and here[-1][0] == 'closed' and there and there[-1][0] == 'closed')
                self.assertEqual(here[-1][1]['reason'], there[-1][1]['reason'])
        self.assertEqual(here[-1][1]['reason'], 'stopped')


class DeadlineTests(ClientCase):
    """Every call has a deadline; one past it raises `CallTimedOut`, and its late answer changes nothing."""

    def test_a_call_past_its_deadline_raises_and_its_late_answer_is_dropped(self):
        task = self.finished()
        let_go = threading.Event()
        get_task = self.engine.get_task

        def slow(params):
            let_go.wait(WAIT)
            return get_task(params)
        with patch.object(self.engine, 'get_task', slow):
            began = time.monotonic()
            with self.assertRaises(CallTimedOut) as raised:
                self.client.get_task({'id': task['id']}, timeout=0.3)
            self.assertLess(time.monotonic() - began, 2.0)
            let_go.set()
            self.assertIsInstance(raised.exception, TimeoutError)
            self.assertEqual(raised.exception.data, {'method': 'GetTask', 'seconds': 0.3})
        self.assertEqual(self.client.get_task({'id': task['id']})['id'], task['id'])
        self.assertEqual(self.client.list_tasks({})['totalSize'], 1)

    def test_a_subscription_past_its_deadline_raises_and_its_stream_is_ended(self):
        task = self.finished()
        let_go = threading.Event()
        published = self.engine._published

        def slow(*args, **kwargs):  # inside the engine's `subscribe_events`
            let_go.wait(WAIT)
            return published(*args, **kwargs)
        seen: list = []
        with patch.object(self.engine, '_published', slow):
            with self.assertRaises(CallTimedOut):
                self.client.subscribe_events({'taskId': task['id']}, seen.append, seen.append, timeout=0.3)
            let_go.set()
        until(lambda: self.engine._subscriptions == {} and not self.server_streams())
        self.assertEqual(seen, [])

    def server_streams(self):
        return [request for connection in list(self.server._connections) for request in connection.streams]

    def test_each_call_s_default_deadline(self):
        said: list = []

        def call(method, params, timeout):
            said.append((method, timeout))
            return {'task': {}}
        with patch.object(self.client.connection, 'call', call):
            for name in engine_modes.CALLS - {'subscribe_events', 'subscribe_task', 'listen', 'listen_sessions',
                                              'listen_changes', 'unsubscribe'}:
                getattr(self.client, name)({})
        found = dict(said)
        self.assertEqual(found.pop('CancelTask'), engine_module.HOLD_SECONDS + CALL_SECONDS)
        self.assertEqual(found.pop('sessions/delete'), engine_module.STOP_SECONDS + CALL_SECONDS)
        self.assertEqual(found.pop('sessions/deleteAll'), names.DELETE_ALL_SECONDS)
        # A call that asks a host outlasts the engine's own deadline on it; a host's write, the keyring's prompt.
        for method in ('plans/answer', 'hosts/test', 'hosts/account', 'models/get', 'models/running', 'sessions/countTokens',
                       'runs/instructionsPreview'):
            self.assertEqual(found.pop(method), 2 * hosts.HOST_SECONDS + 10.0)
        self.assertEqual(found.pop('models/list'), models.EMBEDDING_SECONDS + CALL_SECONDS)
        # What a server offers is asked within the server's own times, and given up by whoever waits.
        for method in ('servers/resources', 'servers/readResource', 'servers/prompts', 'servers/getPrompt',
                       'servers/completePrompt'):
            self.assertEqual(found.pop(method), client_module.SERVER_READ_SECONDS)
        for method in ('models/unload', 'models/delete'):
            self.assertEqual(found.pop(method), hosts.HOST_SECONDS + models.WRITE_SECONDS + CALL_SECONDS)
        for method in ('hosts/add', 'hosts/update', 'hosts/delete', 'servers/add', 'servers/update', 'servers/remove'):
            self.assertEqual(found.pop(method), client_module.KEYRING_SECONDS)
        # A sign-in's start finds everything within its time, after the keyring's prompt; a sign-out asks for less.
        self.assertEqual(client_module.SIGN_IN_SECONDS, client_module.KEYRING_SECONDS + sign_in.FIND_SECONDS)
        for method in ('servers/signIn', 'servers/signOut'):
            self.assertEqual(found.pop(method), client_module.SIGN_IN_SECONDS)
        # A confirmation of an import: the keyring's prompt once, and many small writes.
        self.assertEqual(found.pop('settings/confirmImport'), client_module.KEYRING_SECONDS + 600.0)
        # The library's: a search and a check of models in a host's lane, and its writes behind the storage writer.
        for method in ('collections/search', 'indexes/check'):
            self.assertEqual(found.pop(method), library.SEARCH_SECONDS + hosts.HOST_SECONDS + 10.0)
        for method in ('collections/update', 'collections/remove', 'collections/delete', 'documents/update',
                       'documents/delete', 'indexes/delete', 'documents/extract'):
            self.assertEqual(found.pop(method), models.WRITE_SECONDS + CALL_SECONDS)
        # A revert puts files back each as a file tool keeps one, several of them: a few times its bound.
        self.assertEqual(found.pop('changes/revert'), 4 * os_write.KEEP_SECONDS + CALL_SECONDS)
        # A diagram waits for those before it, then is drawn within its own time.
        self.assertEqual(found.pop('diagrams/draw'), renderer.TURN_SECONDS + renderer.DRAW_SECONDS + CALL_SECONDS)
        # An export of the Flatpak's workspace copies up to half a gigabyte into a folder of the document portal.
        self.assertEqual(found.pop('workspace/export'), client_module.EXPORT_SECONDS)
        # A skill's removal walks the library, then waits for the desktop's trash.
        self.assertEqual(found.pop('skills/remove'), client_module.REMOVE_SKILL_SECONDS)
        # An archive of skills is unpacked in a minute at most, and as many skills as it offers may be installed at once.
        for method in ('skills/unpack', 'skills/install'):
            self.assertEqual(found.pop(method), 120.0)
        # SkillsMP's token goes to the keyring, and a search there has half a minute.
        self.assertEqual(found.pop('skillsmp/setToken'), client_module.KEYRING_SECONDS)
        self.assertEqual(found.pop('skillsmp/search'), 45.0)
        # A model's settings: a fallback model new to them is looked for on the model's host.
        self.assertEqual(found.pop('modelSettings/set'), client_module.HOST_CALL_SECONDS)
        self.assertEqual(found.pop('hosts/status'), client_module.KEYRING_SECONDS)
        for method in ('hosts/signIn', 'hosts/signOut'):
            self.assertEqual(found.pop(method), client_module.SIGN_IN_SECONDS)
        self.assertEqual(found.pop('hosts/finishSignIn'), 600 + client_module.KEYRING_SECONDS)
        for method in ('plans/prepare', 'plans/ending', 'hosts/giveUpSignIn', 'hosts/reviewUsage', 'hosts/planUse'):
            self.assertEqual(found.pop(method), CALL_SECONDS)
        self.assertEqual(found.pop('projects/repository'), client_module.REPOSITORY_SECONDS)  # as long as a command may take
        self.assertEqual(set(found.values()), {CALL_SECONDS})
        self.assertEqual(len(found), 149)  # the diagrams of a project (`projectDiagrams/`, 3, WP-468) and its plans (`projectPlans/`, 15, WP-465 and WP-471), what instructions a run was sent (`runs/instructions`, WP-444), a project's plans and costs (`projects/overview`, WP-441), a project's Never (`rules/addNever`, WP-439), what a move to a project changes (`sessions/moveEffects`, WP-434), what the person saw and what asks for a look (`sessions/seen`, `sessions/attention`, WP-435), the folders used and the projects made of them (WP-433), who works in a folder (`folders/workers`, WP-440), the projects' 4 (WP-432), a version of the plan restored (`sessions/restorePlanDocument`, WP-418), what a run came to (`runs/outline`, WP-402), the session's diagrams and one of them (`sessions/diagrams`, `sessions/diagram`, WP-401), with the notes' 5 (WP-375), hosts/address, models/load (a job: the call returns at once), the library's 20 others, the store's 3, an agent's message answered (WP-372), the rules' 2,
        # tools/list, models/resolve, the roles' 3, the allowed models' 2, the recipes' 6, the saved agents' 6, the
        # skills' 3 beside their removal, a fetch of one from GitHub and a check for updates (jobs), a preview of an import and its letting go,
        # the servers' 2 reads, and their test (a job: the call returns at once), accept, setTool, trustTool, log and giveUpSignIn, the granted folders' 4, the workspace's
        # list, and the file changes' 2 reads, and a model's own settings' 2, and the settings file's export, its import and
        # the list of imports that wait, and the session's plan and its document (`sessions/plan`, `sessions/planDocument`) and the document's clearing, an agent's session's compact and its undo, and SkillsMP's status


class LostTests(ClientCase):
    """A lost connection fails each call waiting, closes each subscription and listener `lost`, and leaves the
    client unusable; `close` ends them `stopped`."""

    def test_a_lost_connection_fails_calls_and_closes_subscriptions(self):
        waiting = self.client.send(started('waits'))
        until(lambda: self.client.read_events({'taskId': waiting['id']}))
        _subscription, seen = self.follow(self.client.subscribe_events, {'taskId': waiting['id']})
        heard: list = []
        self.client.listen(lambda item: None, heard.append)
        lost: list = []
        self.client.on_lost(lost.append)
        follower = Follower(self.client, waiting['id']).start()
        entered, let_go = threading.Event(), threading.Event()
        get_task = self.engine.get_task

        def held(params):
            entered.set()
            let_go.wait(WAIT)
            return get_task(params)
        outcome: list = []
        with patch.object(self.engine, 'get_task', held):
            calling = threading.Thread(target=lambda: outcome.append(self.attempt(self.client.get_task,
                                                                                  {'id': waiting['id']})))
            calling.start()
            self.assertTrue(entered.wait(WAIT))
            self.server.stop()
            calling.join(WAIT)
            let_go.set()
        self.assertIsInstance(outcome[0], ConnectionClosed)
        until(lambda: seen and seen[-1][0] == 'closed' and heard and lost)
        self.assertEqual(seen[-1][1]['reason'], 'lost')
        self.assertEqual(heard[0]['reason'], 'lost')
        self.assertEqual(len(lost), 1)
        self.assertTrue(self.client.stopped)
        self.assertEqual(follower.wait(WAIT), Follower.TRUNCATED)
        self.assertTrue(follower.reader.tree()['fields']['truncated'])
        for call in (lambda: self.client.get_task({'id': waiting['id']}), lambda: self.client.send(started('reply')),
                     lambda: self.client.subscribe_task({'id': waiting['id']}, print),
                     lambda: self.client.listen(print)):
            with self.assertRaises(ConnectionClosed):
                call()
        late: list = []
        self.client.on_lost(late.append)
        self.assertEqual(len(late), 1)

    @staticmethod
    def attempt(call, params):
        try:
            return call(params)
        except Exception as error:
            return error

    def test_close_ends_every_subscription_stopped(self):
        waiting = self.client.send(started('waits'))
        until(lambda: self.client.read_events({'taskId': waiting['id']}))
        _subscription, seen = self.follow(self.client.subscribe_events, {'taskId': waiting['id']})
        heard: list = []
        self.client.listen(lambda item: None, heard.append)
        self.client.close()
        until(lambda: seen and seen[-1][0] == 'closed' and heard)
        self.assertEqual((seen[-1][1]['reason'], heard[0]['reason']), ('stopped', 'stopped'))
        until(lambda: self.engine._subscriptions == {}, message='The daemon still follows the run')
        until(lambda: not [thread for thread in threading.enumerate()
                           if thread.name.startswith('TureenClient') and thread not in self.before])
        self.engine.cancel_task({'id': waiting['id']})


class ExclusionTests(unittest.TestCase):
    """Each module's table of tests that cannot apply over the socket names tests there are, each still holding
    the mark its reason rests on; every case class has its twin over the socket, which skips exactly those."""

    def test_the_tables_are_exact(self):
        for module in (test_engine, test_reader, test_chat_run, test_comparison_run, test_decision_run,
                       test_generate_run, test_image_run, test_model_conversation_run):
            cases = engine_modes.cases(vars(module), test_engine.EngineCase)
            self.assertTrue(cases)
            for key, (mark, why) in module.EXCLUDED.items():
                with self.subTest(module=module.__name__, test=key):
                    name, test = key.split('.')
                    self.assertIn(name, cases, 'Excluded, and no case class')
                    self.assertTrue(hasattr(cases[name], test), 'Excluded, and no test')
                    self.assertIn(mark, inspect.getsource(getattr(cases[name], test)),
                                  'The test no longer rests on its mark: take it out of EXCLUDED')
                    self.assertTrue(why)
            marks = {mark for mark, _why in module.EXCLUDED.values()}
            for name, case in cases.items():
                twin = getattr(module, name + engine_modes.SUFFIX)
                self.assertTrue(issubclass(twin, engine_modes.OverSocket) and issubclass(twin, case))
                for test in unittest.defaultTestLoader.getTestCaseNames(case):
                    key = f'{name}.{test}'
                    skipped = getattr(getattr(twin, test), '__unittest_skip__', False)
                    self.assertEqual(skipped, key in module.EXCLUDED, key)
                    source = inspect.getsource(getattr(case, test))
                    if key not in module.EXCLUDED:
                        self.assertFalse([mark for mark in marks if mark in source],
                                         f'{key} rests on a mark of the excluded tests, and is run over the socket')

    def test_a_twin_drives_the_engine_through_the_client(self):
        case = test_engine.StartTestsOverSocket('run')
        case.setUp()
        try:
            self.assertIsInstance(case.engine, engine_modes.SocketEngine)
            self.assertIs(case.engine.send.__self__, case.engine.client)
            self.assertIs(case.engine.idle, case.runtime.engine.idle)
            case.engine.queue_limit = 7
            self.assertEqual((case.engine.client.queue_limit, case.runtime.engine.queue_limit), (7, 2000))
        finally:
            case.doCleanups()


class DaemonTests(unittest.TestCase):
    """A real daemon in a process of its own, attached and followed through the client as a view follows a run."""

    def setUp(self):
        self.base = tempfile.mkdtemp(prefix='tcd')
        self.addCleanup(shutil.rmtree, self.base, True)
        self.runtime, self.data = os.path.join(self.base, 'r'), os.path.join(self.base, 'd')
        self.pids: list = []
        self.addCleanup(self.cleanup)

    def cleanup(self):
        for pid in self.pids:
            signal_exactly(pid, self.base)
        for pid in self.pids:
            until(lambda: gone(pid), WAIT, f'Daemon {pid} did not end')

    def test_a_run_followed_to_its_end_through_a_daemon(self):
        client = attached('0', self.runtime, self.data, [sys.executable, str(CHILD), '--grace', '0.5'],
                          name='test')
        self.addCleanup(client.close)
        pid = client.connection.call('test/state', {}, WAIT)['pid']
        self.assertIn(self.base, cmdline(pid))
        self.pids.append(pid)
        task = client.send(started('reply'))
        follower = Follower(client, task['id']).start()
        self.assertEqual(follower.wait(WAIT), Follower.FINISHED)
        tree = follower.reader.tree()
        self.assertEqual(find_all(tree, MESSAGE)[-1]['fields']['text'], 'The sky is blue.')
        self.assertEqual(tree['fields']['taskState'], rec.COMPLETED)
        reader = Reader(client, task['id']).wait()
        self.assertEqual(reader.stored, [(row['sequence'], row['event'])
                                         for row in client.read_events({'taskId': task['id']})])
        self.assertEqual([event['type'] for _s, event in reader.stored][-1], ev.RUN_FINISHED)
        client.close()
        until(lambda: gone(pid), WAIT, 'The daemon did not exit after its last client')


if __name__ == '__main__':
    unittest.main()
