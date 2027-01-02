"""The socket: its framing, opening a connection, streams, errors and who may connect, through the server and
client halves, with a daemon in a second process. The scripted kinds are `socket_daemon`'s; no host, no model.
Every wait has a deadline, and every process a test starts is reaped, or killed by its own id at its deadline.
"""
import errno
import inspect
import json
import os
import queue
import select
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid
from collections import deque
from pathlib import Path
from unittest import mock

import socket_daemon
from engine_kind import WAIT, normal, until
from src.engine import calls, own, peer, server, wire
from src.engine import events as ev
from src.engine import records as rec
from src.engine.calls import (A2A_VERSION, BINDING, EVENT_NOTICE, LIST_CHANGED, PROTOCOL_VERSION, SLOW,
                              TASK_NOTICE, EngineService)
from src.engine.connection import Connection, ConnectionClosed, Interrupted, Truncated, hello
from src.engine.engine import Engine
from src.engine.errors import ERRORS, EngineError, ParseError
from src.engine.feed import ENDS, PIECES, key_of
from src.engine.feed import SLOW as FEED_SLOW
from src.engine.run import Finish
from src.engine.schema import validate_event
from src.engine.server import ACCESS, OPENED, READ, Caller, Method, Methods, Server
from src.runtime import Runtime

ROOT = Path(__file__).resolve().parents[1]
TOOL = {'kind': 'tool', 'name': 'echo'}
# Every call of the in-process engine, by the method the socket serves it as. A call added to the engine fails
# `test_every_call_of_the_engine_is_served` until it is served, or named here as no call.
CALLS = {'send': 'SendMessage', 'get_task': 'GetTask', 'list_tasks': 'ListTasks', 'cancel_task': 'CancelTask',
         'subscribe_task': 'SubscribeToTask', 'subscribe_events': 'events/subscribe', 'pause': 'runs/pause',
         'stop_subagent': 'runs/stopSubagent', 'get_run': 'runs/get', 'read_events': 'events/read',
         'get_session': 'sessions/get', 'read_session': 'sessions/read', 'delete_session': 'sessions/delete',
         'listen': LIST_CHANGED, 'unsubscribe': 'notifications/cancelled',
         # Tureen's own calls on sessions, drafts and artifacts (WP-53).
         **{name: method for method, name in own.CALLS.items()}, 'listen_sessions': own.SESSIONS_CHANGED,
         # And on hosts, models, jobs and settings (WP-54): their notices, each one a listener has.
         'listen_changes': own.HOSTS_CHANGED}
NOT_CALLS = {'register', 'kind', 'start', 'stop', 'idle', 'stopped', 'write', 'submit', 'published', 'ended',
             'later', 'arm', 'deleted', 'on_host', 'start_job', 'find_job', 'delete_unkept', 'kept', 'holder',
             'let_go', 'unkept_ended', 'start_sweeping', 'sweep_activity', 'starter_here', 'may_answer',
             'reachable', 'held_by_questions', 'artifact_held', 'window_reachable', 'answer_as_client',
             'server_moved', 'keep_server_tools', 'look_at_made', 'install_made', 'compact', 'tell_person',
             'plan_work_changed', 'plan_version_given', 'message_read', 'mode_decided'}
WRITES = {'hosts/status', 'hosts/signIn', 'hosts/finishSignIn',
                'hosts/giveUpSignIn', 'hosts/signOut', 'hosts/reviewUsage', 'hosts/planUse', 'plans/ending',
                'plans/prepare', 'plans/answer',
          'SendMessage', 'CancelTask', 'runs/pause', 'runs/stopSubagent', 'sessions/delete', 'SendStreamingMessage',
          'CreateTaskPushNotificationConfig', 'DeleteTaskPushNotificationConfig', 'sessions/update',
          'sessions/clearPlanDocument', 'sessions/restorePlanDocument', 'sessions/compact', 'sessions/undoCompact',
          'sessions/countTokens', 'sessions/deleteAll', 'drafts/save', 'drafts/delete', 'artifacts/write', 'sessions/export',
          'hosts/address', 'hosts/add', 'hosts/update', 'hosts/delete', 'models/unload', 'models/load', 'models/pull', 'models/delete',
          'jobs/cancel', 'settings/set', 'settings/clear', 'rules/delete', 'rules/addNever', 'collections/create', 'collections/update',
          'collections/build', 'collections/remove', 'collections/delete', 'documents/update', 'documents/delete',
          'documents/extract', 'documents/fetch', 'documents/discard', 'documents/import', 'documents/saveWeb',
          'indexes/create', 'indexes/build', 'indexes/delete', 'notices/get', 'notices/settle', 'notices/answer', 'storage/retry',
          'roles/set', 'roles/clear', 'allowedModels/set', 'recipes/put', 'recipes/delete', 'recipes/import',
          'servers/add', 'servers/update', 'servers/remove', 'servers/test', 'servers/accept', 'servers/setTool',
          'servers/trustTool', 'servers/log', 'servers/resources', 'servers/readResource', 'servers/prompts',
          'servers/getPrompt', 'servers/completePrompt', 'servers/signIn', 'servers/giveUpSignIn',
          'servers/signOut',
          'folders/add', 'folders/update', 'folders/remove', 'folders/workers', 'changes/revert', 'modelSettings/set',
          'notes/list', 'notes/add', 'notes/change', 'notes/forget', 'notes/forgetAll',
          'workspace/files', 'workspace/export', 'settings/import', 'settings/imports', 'settings/confirmImport',
          'sessions/seen', 'sessions/attention', 'sessions/moveEffects', 'runs/instructions', 'runs/instructionsPreview',
          'projects/put', 'projects/delete', 'projects/usedFolders', 'projects/fromFolders', 'projects/repository',
          'projectPlans/list', 'projectPlans/get', 'projectPlans/put', 'projectPlans/delete', 'projectPlans/version', 'projectPlans/write',
          'projectPlans/restore', 'projectPlans/approve', 'projectPlans/takeBack', 'projectPlans/changeTasks', 'projectPlans/copySession',
          'projectPlans/text', 'projectPlans/keepText', 'projectPlans/changeComments', 'projectPlans/sendComments',
          'projectDiagrams/list', 'projectDiagrams/get', 'projectDiagrams/remove',
          'agents/put', 'agents/delete', 'agents/import', 'agents/forClients', 'skills/update', 'skills/remove', 'skills/unpack', 'skills/fetch', 'skills/check', 'skills/preview', 'skills/install',
          'skills/discard', 'skillsmp/setToken', 'skillsmp/search'}
REFUSED = {'SendMessage', 'SendMessage#steer', 'SendMessage#answer', 'CancelTask', 'runs/pause',
           'runs/stopSubagent', 'sessions/delete'}


def message(script, text='Go', context_id=None):
    return rec.message(str(uuid.uuid4()), rec.ROLE_USER, [rec.text_part(text)],
                       context_id=context_id or f'{script}:{uuid.uuid4()}')


def started(script):
    return rec.send_params(message(script), TOOL)


def socket_threads(before=()):
    return [thread.name for thread in threading.enumerate()
            if thread.name.startswith(('TureenSocket', 'TureenClient')) and thread not in before]


class Checker:
    """Checks every message the client sends and takes: the JSON-RPC envelope, and the payloads against A2A's
    records and AG-UI's schema. Faults are gathered, for the test to assert there are none."""

    REQUESTS = {'SendMessage': 'SendMessageRequest', 'GetTask': 'GetTaskRequest', 'ListTasks': 'ListTasksRequest',
                'CancelTask': 'CancelTaskRequest', 'SubscribeToTask': 'SubscribeToTaskRequest'}
    RESULTS = {'SendMessage': 'SendMessageResponse', 'GetTask': 'Task', 'CancelTask': 'Task',
               'ListTasks': 'ListTasksResponse'}
    # A2A's records allow more than the engine takes; a request is checked against both.
    # `test_the_engine_refuses_what_a2a_allows_and_it_does_not_take` holds this to the engine.
    TAKES = {'GetTask': {'id', 'historyLength'},
             'ListTasks': {'contextId', 'status', 'pageSize', 'pageToken', 'historyLength'},
             'CancelTask': {'id', 'metadata'}, 'SubscribeToTask': {'id', 'lastSeenGeneration', 'metadata'}}

    def __init__(self):
        self.faults: list = []
        self.seen: dict = {}
        self._lock = threading.Lock()

    def __call__(self, direction, sent, method):
        try:
            self.check(direction, sent, method)
        except Exception as error:
            with self._lock:
                self.faults.append(f'{direction} {method}: {error!r} in {json.dumps(sent)[:300]}')

    def check(self, direction, sent, method):
        read = wire.parse(wire.encode(sent)[:-1])  # the envelope, as the other side reads it
        with self._lock:
            self.seen[(direction, read.kind, method)] = self.seen.get((direction, read.kind, method), 0) + 1
        params = read.params
        if read.kind == wire.REQUEST:
            assert direction == 'out', 'the daemon sends no request'
            if method in self.REQUESTS:
                rec.check(self.REQUESTS[method], params if params is not None else {})
                assert set(params or {}) <= self.TAKES.get(method, set(params or {})), 'a field the engine refuses'
            elif method == 'events/subscribe':
                assert set(params) <= {'taskId', 'lastSeenSequence'} and isinstance(params['taskId'], str)
            elif method == 'initialize':
                assert set(params) == {'protocolVersion', 'clientInfo', 'serviceParameters', 'agUiProtocolVersion'}
            elif method in own.CALLS or method == 'events/read':
                own.params(method, params)  # Tureen's own calls, against their schema
        elif read.kind == wire.NOTIFICATION:
            if method == EVENT_NOTICE:
                envelope = ev.parse_envelope(params)
                validate_event(envelope.event)
            elif method == TASK_NOTICE:
                assert set(params) == {'requestId', 'update'}
                rec.check('StreamResponse', params['update'])
            elif method == LIST_CHANGED:
                assert set(params) == {'contextId', 'taskId'} and all(isinstance(v, str) for v in params.values())
            elif method in (own.SESSIONS_CHANGED, own.PLAN_ASK, own.PLAN_USE) or method in own.CHANGES:
                assert own.violation(method, params) is None, own.violation(method, params)
            elif method == 'notifications/cancelled':
                assert set(params) == {'requestId'}
            elif method == OPENED:
                assert set(params) == {'requestId', 'replayed'} and isinstance(params['replayed'], int)
                assert params['replayed'] >= 0
            else:
                raise AssertionError(f'an unknown notification {method}')
        else:
            assert direction == 'in', 'the client answers nothing it was not asked'
            if read.error is not None:
                assert isinstance(read.error['code'], int) and isinstance(read.error['message'], str)
            elif method in self.RESULTS:
                rec.check(self.RESULTS[method], read.result)
            elif method in ('events/subscribe', 'SubscribeToTask'):
                assert set(read.result) == {'reason'} and isinstance(read.result['reason'], str)
            elif method in own.CALLS:
                own.result(method, read.result)
            elif method == 'initialize':
                result = read.result
                assert set(result) == {'protocolVersion', 'serverInfo', 'serviceParameters', 'agUiProtocolVersion',
                                       'agentCard'}
                rec.check('AgentCard', result['agentCard'])

    def assertClean(self, test):
        test.assertEqual(self.faults, [])


class Raw:
    """A client that speaks bytes, for what a well-behaved client never sends."""

    def __init__(self, path, timeout=WAIT):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(timeout)
        self.sock.connect(path)
        self.reader = wire.LineReader(1 << 30)
        self.lines: deque = deque()

    def send(self, value):
        self.sock.sendall(value if isinstance(value, bytes) else wire.encode(value))

    def request(self, request_id, method, params=None):
        self.send(wire.request(request_id, method, params))
        return self.answer()

    def initialize(self, **changes):
        params = hello('raw', '0', 'window')
        params.update(changes)
        return self.request('init', 'initialize', {key: value for key, value in params.items() if value is not None})

    def answer(self):
        while not self.lines:
            data = self.sock.recv(65536)
            if not data:
                raise EOFError('The daemon closed the connection')
            self.lines.extend(self.reader.feed(data))
        return json.loads(self.lines.popleft())

    def gone(self):
        """Read to the end; the lines read. Fails when the daemon does not close in time."""
        while True:
            try:
                data = self.sock.recv(65536)
            except ConnectionResetError:
                data = b''
            if not data:
                return [json.loads(line) for line in self.lines]
            self.lines.extend(self.reader.feed(data))

    def close(self):
        self.sock.close()


def fold(joins):
    """What a reader holds after each join's items in turn: stored events by number, each thing's text. On each
    join it drops the text of what was still open, as the specification's reader does."""
    stored: dict = {}
    texts: dict = {}
    opened: set = set()
    for items in joins:
        for key in opened:
            texts.pop(key, None)
        for item in items:
            event = item['event']
            if 'sequence' in item:
                stored[item['sequence']] = event
                if event['type'] in ev.CONTENT:
                    opened.add((event['type'], key_of(event)))
                elif event['type'] in ENDS:
                    opened.discard((ENDS[event['type']], key_of(event)))
            else:
                key = (PIECES[event['type']], key_of(event))
                texts[key] = texts.get(key, '') + event['delta']
    return stored, texts


class WireTests(unittest.TestCase):
    def test_a_line_is_read_to_a_depth_of_its_own_whatever_the_stack_would_hold(self):
        sure, limit = wire.DEPTH_SURE, wire.DEPTH_LIMIT
        deep = lambda levels: b'{"a":' * levels + b'1' + b'}' * levels  # noqa: E731
        for before in (0, 1, 63, 64, 65, 200):  # wherever the nest falls among the stretches counted
            flat = b'[' + b'[],' * before
            self.assertFalse(wire.too_deep(flat + b'[' * (sure - 1) + b']' * (sure - 1) + b',{}' * 300 + b']'), before)
            self.assertTrue(wire.too_deep(flat + b'[' * (limit + 1) + b']' * (limit + 1) + b',{}' * 300 + b']'), before)
        self.assertFalse(wire.too_deep(deep(sure)))
        self.assertTrue(wire.too_deep(deep(limit + 1)))
        self.assertTrue(wire.too_deep(b'[' * 100000))
        # Brackets inside strings are text, however the quotes and backslashes around them are escaped.
        text = '[{' * 5000 + '"[[' + '\\' + '\\"{{{' * 400
        line = json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'm', 'params': {'text': text, 'k\\': [[1]] * 300}})
        self.assertFalse(wire.too_deep(line.encode()))
        self.assertEqual(wire.parse(line.encode()).params['text'], text)
        with self.assertRaises(ParseError):
            wire.parse(b'{"jsonrpc":"2.0","id":1,"method":"m","params":' + deep(limit + 1) + b'}')
        answer = b'{"jsonrpc":"2.0","id":1,"result":' + deep(limit + 1) + b'}'
        self.assertEqual(wire.parse(answer, bounded=False).kind, wire.RESPONSE)

    def test_a_message_holding_newlines_and_line_separators_is_one_line(self):
        text = 'one\ntwo\r\nthree four five\x85six\x0bseven\x0ceight\x1cnine'
        line = wire.encode(wire.notification('x', {'text': text}))
        self.assertEqual(line.count(b'\n'), 1)
        self.assertTrue(line.endswith(b'\n'))
        self.assertEqual(len(line.decode('utf-8').splitlines()), 1)
        for separator in (' ', ' ', '\x85', '\r', '\x0b'):
            self.assertNotIn(separator, line.decode('utf-8'))
        self.assertEqual(wire.parse(line[:-1]).params, {'text': text})
        self.assertIn('é'.encode('utf-8'), wire.encode({'t': 'é'}))  # UTF-8, not escaped

    def test_lines_are_read_whole_from_any_reads(self):
        lines = [wire.encode(wire.request(n, 'm', {'text': 'ünï ' * n})) for n in range(1, 4)]
        data = b''.join(lines)
        reader = wire.LineReader()
        got = []
        for index in range(len(data)):
            got += reader.feed(data[index:index + 1])
        self.assertEqual(got, [line[:-1] for line in lines])
        reader = wire.LineReader()
        self.assertEqual(reader.feed(data + lines[0][:5]), [line[:-1] for line in lines])
        self.assertTrue(reader.partial)
        self.assertEqual(reader.feed(lines[0][5:]), [lines[0][:-1]])
        self.assertFalse(reader.partial)

    def test_a_line_over_the_limit_fails_the_reader_and_keeps_the_lines_before(self):
        reader = wire.LineReader(limit=32)
        self.assertEqual(reader.feed(b'{"a":1}\n' + b'x' * 40), [b'{"a":1}'])
        self.assertTrue(reader.failed)
        self.assertEqual(reader.feed(b'\n{"b":2}\n'), [])
        reader = wire.LineReader(limit=32)
        self.assertEqual(reader.feed(b'y' * 20), [])
        self.assertEqual(reader.feed(b'y' * 20 + b'\n'), [])
        self.assertTrue(reader.failed)
        self.assertEqual(wire.LineReader(limit=8).feed(b'1234567\n'), [b'1234567'])  # the limit holds the newline

    def test_what_is_not_a_message_is_refused_with_the_code_json_rpc_gives(self):
        cases = {b'not json': -32700, b'\xff\xfe{}': -32700, b'[]': -32600, b'[{"jsonrpc":"2.0","method":"x"}]': -32600,
                 b'3': -32600, b'"text"': -32600, b'{"method":"x","id":1}': -32600,
                 b'{"jsonrpc":"2.0","method":"x","id":null}': -32600, b'{"jsonrpc":"2.0","method":"x","id":true}': -32600,
                 b'{"jsonrpc":"2.0","method":"x","id":1.5}': -32600, b'{"jsonrpc":"2.0","method":"x","params":"p"}': -32600,
                 b'{"jsonrpc":"2.0","id":1}': -32600, b'{"jsonrpc":"2.0","id":1,"result":1,"error":{}}': -32600,
                 b'{"jsonrpc":"2.0","method":7}': -32600}
        for line, code in cases.items():
            with self.subTest(line=line):
                with self.assertRaises(EngineError) as caught:
                    wire.parse(line)
                self.assertEqual(caught.exception.code, code)

    def test_ids_of_each_kind_are_read_exactly(self):
        for request_id in (7, 0, -3, 2 ** 53 + 1, 'seven', '', 'ünï'):
            with self.subTest(request_id=request_id):
                read = wire.parse(wire.encode(wire.request(request_id, 'm'))[:-1])
                self.assertEqual((read.kind, read.id, type(read.id)), (wire.REQUEST, request_id, type(request_id)))
        self.assertEqual(wire.parse(b'{"jsonrpc":"2.0","method":"m"}').kind, wire.NOTIFICATION)
        self.assertEqual(wire.parse(b'{"jsonrpc":"2.0","id":"a","result":null}').kind, wire.RESPONSE)

    def test_what_json_cannot_hold_or_the_limit_cannot_take_is_not_written(self):
        with self.assertRaises(ValueError):
            wire.encode({'n': float('nan')})
        with self.assertRaises(ValueError):
            wire.encode({'s': {1, 2}})
        with self.assertRaises(ValueError):
            wire.encode({'t': 'x' * 100}, limit=50)

    def test_the_engine_s_reason_for_a_slow_reader_is_the_one_the_calls_know(self):
        self.assertEqual(SLOW, FEED_SLOW)


class ServerCase(unittest.TestCase):
    """A runtime with the socket's scripted kinds, served on a socket in a short temporary folder, in this
    process; nothing is marked (this process is every client's ancestor here)."""

    options: dict = {}

    def setUp(self):
        self.before = set(threading.enumerate())
        self.folder = tempfile.mkdtemp(prefix='ts')
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.runtime = Runtime(os.path.join(self.folder, 'data'), kinds=socket_daemon.kinds()).start()
        self.addCleanup(self.runtime.stop)
        self.engine = self.runtime.engine
        self.path = os.path.join(self.folder, 'run', 's')
        self.service = EngineService(self.engine, f'unix:{self.path}', '0.0-test')
        self.server = Server(self.path, self.service, marks=lambda _sock: False,
                             **{'initialize_seconds': 2.0, **self.options}).start()
        self.addCleanup(self.server.stop)
        self.checker = Checker()

    def client(self, kind='window', **options):
        made = Connection.open(self.path, hello('test', '0', kind), tap=self.checker, **options)
        self.addCleanup(made.close)
        return made

    def raw(self):
        made = Raw(self.path)
        self.addCleanup(made.close)
        return made

    def start(self, client, script):
        return client.call('SendMessage', started(script), WAIT)['task']

    def state(self, client, task_id):
        return client.call('GetTask', {'id': task_id}, WAIT)['status']['state']

    def _healthy(self, left=None):
        """A new client is served, and then only `left` connections are open (those open before, by default)."""
        left = self.server.connections if left is None else left
        client = self.client()
        self.assertIn('tasks', client.call('ListTasks', {}, WAIT))
        client.close()
        until(lambda: self.server.connections <= left, message='A connection was not let go')
        return True


class OpeningTests(ServerCase):
    def test_the_folder_is_the_users_alone_and_the_socket_is_600(self):
        self.assertEqual(stat.S_IMODE(os.stat(os.path.dirname(self.path)).st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)
        self.assertTrue(stat.S_ISSOCK(os.stat(self.path).st_mode))
        loose = os.path.join(self.folder, 'loose')
        os.mkdir(loose, 0o755)
        os.chmod(loose, 0o755)
        with self.assertRaises(PermissionError):
            Server(os.path.join(loose, 's'), self.service).start()
        self.assertFalse(os.path.exists(os.path.join(loose, 's')))

    def test_a_path_too_long_for_a_unix_socket_is_refused_clearly(self):
        long_path = os.path.join(self.folder, 'x' * 120, 's')
        for make in (lambda: Server(long_path, self.service), lambda: Connection(long_path)):
            with self.assertRaises(ValueError) as caught:
                make()
            self.assertIn('at most 107', str(caught.exception))
        fits = os.path.join(self.folder, 'f' * (107 - len(self.folder) - 3), 's')
        self.assertEqual(len(os.fsencode(fits)), 107)
        Server(fits, self.service).start().stop()

    def test_initialize_comes_first_and_once(self):
        raw = self.raw()
        refused = raw.request(1, 'GetTask', {'id': 'x'})
        self.assertEqual((refused['id'], refused['error']['code']), (1, -32600))
        raw.send(wire.notification('notifications/cancelled', {'requestId': 1}))  # ignored before initialize
        opened = raw.initialize()
        self.assertEqual(opened['id'], 'init')
        result = opened['result']
        self.assertEqual((result['protocolVersion'], result['agUiProtocolVersion']), (PROTOCOL_VERSION, '1.0'))
        self.assertEqual(result['serviceParameters'], {'A2A-Version': A2A_VERSION, 'A2A-Extensions': rec.EXT})
        card = rec.check('AgentCard', result['agentCard'])
        self.assertEqual(card['supportedInterfaces'], [{'url': f'unix:{self.path}', 'protocolBinding': BINDING,
                                                        'protocolVersion': A2A_VERSION}])
        self.assertTrue(card['capabilities']['streaming'])
        self.assertEqual(card['capabilities']['extensions'][0]['uri'], rec.EXT)
        self.assertTrue(card['capabilities']['extensions'][0]['required'])
        self.assertEqual([skill['id'] for skill in card['skills']], [name for name in rec.KINDS if name != rec.COMPACT])
        again = raw.initialize()
        self.assertEqual(again['error']['code'], -32600)
        self.assertEqual(raw.request(2, 'GetTask', {'id': 'x'})['error']['code'], -32001)

    def test_another_major_version_is_refused_and_a_newer_minor_served(self):
        a2a = {'A2A-Version': A2A_VERSION, 'A2A-Extensions': rec.EXT}
        refusals = [({'protocolVersion': '2'}, -32009, {'protocolVersion': PROTOCOL_VERSION}),
                    ({'serviceParameters': {**a2a, 'A2A-Version': '2.0'}}, -32009, {'A2A-Version': A2A_VERSION}),
                    ({'serviceParameters': {**a2a, 'A2A-Version': '0.3'}}, -32009, {'A2A-Version': A2A_VERSION}),
                    ({'serviceParameters': {'A2A-Extensions': rec.EXT}}, -32009, {'A2A-Version': A2A_VERSION}),
                    ({'agUiProtocolVersion': '2.0'}, -32009, {'agUiProtocolVersion': '1.0'}),
                    ({'serviceParameters': {'A2A-Version': A2A_VERSION}}, -32008, {'uri': rec.EXT}),
                    ({'serviceParameters': {**a2a, 'A2A-Version': 'one'}}, -32009, {'A2A-Version': A2A_VERSION}),
                    ({'agUiProtocolVersion': 'next'}, -32009, {'agUiProtocolVersion': '1.0'}),
                    ({'serviceParameters': 'A2A'}, -32602, None),
                    ({'clientInfo': {'name': 'x', 'version': '1', 'kind': 'god'}}, -32602, None),
                    ({'clientInfo': None}, -32602, None)]
        raw = self.raw()
        for changes, code, data in refusals:
            with self.subTest(changes=changes):
                error = raw.initialize(**changes)['error']
                self.assertEqual(error['code'], code)
                if data is not None:
                    self.assertEqual(error['data'], data)
        # A different version is refused before anything else is looked at, with the daemon's in its data.
        for changes in ({'protocolVersion': '2', 'clientInfo': None}, {'protocolVersion': '2', 'extra': 1},
                        {'protocolVersion': '2', 'serviceParameters': 'A2A'}):
            with self.subTest(changes=changes):
                error = raw.initialize(**changes)['error']
                self.assertEqual((error['code'], error['data']), (-32009, {'protocolVersion': PROTOCOL_VERSION}))
        error = raw.initialize(extra=1, agUiProtocolVersion='7.0')['error']
        self.assertEqual((error['code'], error['data']), (-32009, {'agUiProtocolVersion': '1.0'}))
        self.assertEqual(raw.initialize(extra=1)['error']['code'], -32602)
        for changes in ({'serviceParameters': {**a2a, 'A2A-Version': '1.7'}}, {'agUiProtocolVersion': '1.9'},
                        {'agUiProtocolVersion': None},
                        {'serviceParameters': {**a2a, 'A2A-Version': '1.0',
                                               'A2A-Extensions': f'https://example.org/x, {rec.EXT}'}}):
            with self.subTest(changes=changes):
                other = self.raw()
                self.assertEqual(other.initialize(**changes)['result']['protocolVersion'], PROTOCOL_VERSION)
        self.assertIn('result', raw.initialize())  # refusals left the connection open, and unopened

    def test_errors_carry_json_rpc_s_codes_and_ids_come_back_exactly(self):
        raw = self.raw()
        raw.initialize()
        self.assertEqual(raw.request(1, 'tasks/teleport', {})['error']['code'], -32601)
        bad = raw.request(2, 'GetTask', {'taskId': 'x'})['error']
        self.assertEqual((bad['code'], bad['data']), (-32602, {'path': ['taskId']}))
        self.assertEqual(raw.request(3, 'GetTask', [1])['error']['code'], -32602)
        raw.send(wire.notification('tasks/teleport', {}))  # an unknown notification: no answer
        raw.send(b'{"jsonrpc":"2.0","id":99,"result":{"unasked":true}}\n')  # an answer never asked for
        for request_id in (2 ** 53 + 1, 0, -7, 'str', 'ünï  ', ''):
            with self.subTest(request_id=request_id):
                answer = raw.request(request_id, 'ListTasks', {})
                self.assertEqual((answer['id'], type(answer['id'])), (request_id, type(request_id)))
                self.assertIn('result', answer)
        for method, code in (('SendStreamingMessage', -32004), ('CreateTaskPushNotificationConfig', -32003),
                             ('GetTaskPushNotificationConfig', -32003), ('ListTaskPushNotificationConfigs', -32003),
                             ('DeleteTaskPushNotificationConfig', -32003), ('GetExtendedAgentCard', -32007)):
            self.assertEqual(raw.request(method, method, {})['error']['code'], code)

    def test_an_unexpected_failure_is_an_internal_error_with_no_trace_and_no_path(self):
        def fails(_caller, _params):
            raise RuntimeError(f'Traceback in {self.folder}/secret.py')
        self.service.methods.add(Method('test/fails', READ, fails))
        raw = self.raw()
        raw.initialize()
        with self.assertLogs('src.engine.server', 'ERROR') as logged:
            raw.send(wire.request(1, 'test/fails'))
            answer = raw.answer()
        self.assertEqual(answer['error'], {'code': -32603, 'message': 'Internal error'})
        self.assertIn('secret.py', '\n'.join(logged.output))

    def test_the_table_says_of_every_method_whether_it_writes(self):
        with self.assertRaises(TypeError):
            Method('test/silent', call=lambda caller, params: None)  # type: ignore[call-arg]
        for access in (None, '', 'writes', True):
            with self.assertRaises(ValueError):
                Method('test/unsaid', access, lambda caller, params: None)  # type: ignore[arg-type]
        table = Methods([Method('a', READ, print)])
        for name in ('a', 'initialize'):
            with self.assertRaises(ValueError):
                table.add(Method(name, READ, print))
        for method in self.service.methods:
            self.assertIn(method.access, ACCESS)
        self.assertEqual({method.name for method in self.service.methods if method.access != READ}, WRITES)

    def test_every_call_of_the_engine_is_served(self):
        public = {name for name, _value in inspect.getmembers(Engine) if not name.startswith('_')}
        self.assertEqual(public - NOT_CALLS, set(CALLS))
        served = {method.name for method in self.service.methods} | {LIST_CHANGED, own.SESSIONS_CHANGED,
                                                                    'notifications/cancelled', *own.CHANGES}
        self.assertLessEqual(set(CALLS.values()), served)


class StreamTests(ServerCase):
    def test_a_run_is_followed_to_its_end_and_the_end_is_a_response(self):
        client = self.client()
        task = self.start(client, 'reply')
        stream = client.stream('events/subscribe', {'taskId': task['id']})
        items = stream.wait(WAIT)
        self.assertTrue(stream.ended)
        self.assertFalse(stream.truncated)
        self.assertEqual(stream.result, {'reason': 'finished'})
        self.assertEqual(items[-1]['event']['type'], ev.RUN_FINISHED)
        self.assertTrue(all(item['requestId'] == stream.request_id for item in items))
        stored, texts = fold([items])
        self.assertEqual(list(stored), list(range(1, len(stored) + 1)))
        self.assertEqual(list(texts.values()), ['The sky is blue.'])
        task_stream = client.stream('SubscribeToTask', {'id': task['id']})
        whole = task_stream.wait(WAIT)
        self.assertEqual(whole[0]['update']['task']['status']['state'], rec.COMPLETED)
        self.assertEqual(task_stream.result, {'reason': 'finished'})
        self.checker.assertClean(self)

    def test_a_cancelled_stream_ends_with_its_response_and_the_run_goes_on(self):
        client = self.client()
        task = self.start(client, 'waits')
        stream = client.stream('events/subscribe', {'taskId': task['id']})
        self.assertEqual(stream.next(WAIT)['event']['type'], ev.RUN_STARTED)
        stream.cancel()
        stream.wait(WAIT)
        self.assertEqual(stream.result, {'reason': 'unsubscribed'})
        self.assertEqual(self.state(client, task['id']), rec.WORKING)
        stopped = client.call('CancelTask', {'id': task['id']}, WAIT)
        self.assertEqual(stopped['status']['state'], rec.CANCELED)
        client.notify('notifications/cancelled', {'requestId': 12345})  # nothing open by that id: nothing happens
        self.assertEqual(self.state(client, task['id']), rec.CANCELED)
        self.checker.assertClean(self)

    def test_a_refused_stream_answers_with_its_error(self):
        client = self.client()
        stream = client.stream('events/subscribe', {'taskId': 'none'})
        with self.assertRaises(EngineError) as caught:
            stream.next(WAIT)
        self.assertEqual(caught.exception.code, -32001)
        self.assertEqual((stream.ended, stream.interrupted, stream.truncated, stream.closed), (False, False, False, True))

    def test_a_connection_that_goes_truncates_its_streams_and_fails_its_calls(self):
        entered, release = threading.Event(), threading.Event()

        def hangs(_caller, _params):
            entered.set()
            release.wait(WAIT)
            return {}
        self.service.methods.add(Method('test/hangs', READ, hangs))
        self.addCleanup(release.set)
        client = self.client()
        task = self.start(client, 'waits')
        stream = client.stream('events/subscribe', {'taskId': task['id']})
        stream.next(WAIT)
        failed: list = []
        caller = threading.Thread(target=lambda: failed.append(self._fails(client)))
        caller.start()
        self.assertTrue(entered.wait(WAIT))
        self.server.stop(deadline=0.5)
        caller.join(WAIT)
        self.assertEqual(failed, [ConnectionClosed])
        with self.assertRaises(Truncated):
            stream.wait(WAIT)
        self.assertTrue(stream.truncated)
        self.assertFalse(stream.ended)
        with self.assertRaises(ConnectionClosed):
            client.call('GetTask', {'id': task['id']}, WAIT)

    @staticmethod
    def _fails(client):
        try:
            client.call('test/hangs', {}, WAIT)
        except ConnectionClosed as error:
            return type(error)
        return None

    def test_a_connection_is_told_every_change_made_once_it_is_answered_and_its_answer_comes_first(self):
        attach = EngineService.attached

        def slow(service, *args):  # the reader's thread, put aside as it attaches; a change is told meanwhile
            time.sleep(0.3)
            made = attach(service, *args)
            self.engine._changed(own.HOSTS_CHANGED, {'hostIds': ['during']})
            return made
        told: list = []
        with mock.patch.object(EngineService, 'attached', slow):
            client = self.client()
            raw = self.raw()
            self.assertIn('result', raw.initialize())
        client.on(own.HOSTS_CHANGED, told.append)
        self.engine._changed(own.HOSTS_CHANGED, {'hostIds': ['after']})
        until(lambda: {'hostIds': ['after']} in told)
        self.assertEqual(raw.answer(), wire.notification(own.HOSTS_CHANGED, {'hostIds': ['during']}))
        self.checker.assertClean(self)

    def test_every_connection_is_told_when_a_run_is_added_or_changes(self):
        told: list = [[], []]
        clients = [self.client(), self.client('command')]
        for index, client in enumerate(clients):
            client.on(LIST_CHANGED, told[index].append)
        task = self.start(clients[1], 'reply')
        until(lambda: all(any(item['taskId'] == task['id'] for item in each) for each in told))
        self.assertTrue(all(item == {'contextId': task['contextId'], 'taskId': task['id']}
                            for each in told for item in each))
        self.checker.assertClean(self)


class LoadTests(ServerCase):
    def test_fifty_connections_at_once(self):
        results: list = []

        def one():
            try:
                with_client = Connection.open(self.path, hello('many', '0', 'command'), tap=self.checker)
                try:
                    results.append(with_client.call('ListTasks', {'pageSize': 5}, WAIT)['pageSize'])
                    barrier.wait(WAIT)
                finally:
                    with_client.close()
            except Exception as error:
                results.append(error)
        barrier = threading.Barrier(50)
        threads = [threading.Thread(target=one) for _n in range(50)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(WAIT * 3)
        self.assertEqual(results, [5] * 50)
        until(lambda: self.server.connections == 0, message='The connections were not let go')
        self.checker.assertClean(self)

    def test_calls_from_several_threads_on_one_connection_are_each_answered(self):
        client = self.client()
        tasks = [self.start(client, 'reply')['id'] for _n in range(3)]
        found: list = []

        def asks(index):
            for _n in range(20):
                task_id = tasks[index % 3]
                found.append(client.call('GetTask', {'id': task_id}, WAIT)['id'] == task_id)
        threads = [threading.Thread(target=asks, args=(index,)) for index in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(WAIT * 3)
        self.assertEqual(found, [True] * 160)
        self.checker.assertClean(self)


class RobustnessTests(ServerCase):
    def test_a_client_that_sends_nothing_is_closed_after_a_while(self):
        raw = self.raw()
        opened = time.monotonic()
        self.assertEqual(raw.gone(), [])
        self.assertGreaterEqual(time.monotonic() - opened, 1.5)
        self.assertTrue(self._healthy(0))

    def test_half_a_line_then_gone(self):
        raw = self.raw()
        raw.initialize()
        raw.send(b'{"jsonrpc":"2.0","id":1,"method":"GetT')
        raw.close()
        self.assertTrue(self._healthy(0))

    def test_garbage_and_bytes_that_are_not_utf_8_are_answered_and_the_connection_goes_on(self):
        raw = self.raw()
        for garbage in (b'\x00\x01\x02 garbage }{\n', b'\xc3\x28\xa0\xa1\n', b'{"jsonrpc":"2.0","id":1,"method":"x\xff"}\n'):
            raw.send(garbage)
            answer = raw.answer()
            self.assertEqual((answer['id'], answer['error']['code']), (None, -32700))
        raw.send(b'[{"jsonrpc":"2.0","id":1,"method":"ListTasks"}]\n')
        self.assertEqual(raw.answer()['error']['code'], -32600)
        raw.send(b'\n')
        self.assertEqual(raw.answer()['error']['code'], -32700)
        self.assertIn('result', raw.initialize())
        self.assertTrue(self._healthy())

    def test_a_line_over_the_limit_is_answered_and_the_connection_closed(self):
        raw = self.raw()
        raw.initialize()
        chunk = b'x' * (1024 * 1024)
        try:
            for _n in range(wire.LINE_LIMIT // len(chunk) + 1):
                raw.send(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass
        lines = raw.gone()
        self.assertEqual([(line['id'], line['error']['code']) for line in lines], [(None, -32600)])
        self.assertTrue(self._healthy(0))

    def test_a_client_killed_mid_stream_leaves_the_daemon_whole_and_the_run_running(self):
        client = self.client()
        task = self.start(client, 'trickles')
        follower = subprocess.Popen([sys.executable, str(ROOT / 'tests' / 'socket_probe.py'), self.path, 'follow',
                                     '-', task['id']], cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE)
        self.addCleanup(self._reap, follower)
        ready, _w, _x = select.select([follower.stdout], [], [], WAIT)
        self.assertTrue(ready, 'The follower did not start following')
        self.assertEqual(follower.stdout.readline().strip(), b'following')
        self.assertEqual(self.server.connections, 2)
        os.kill(follower.pid, signal.SIGKILL)
        follower.wait(WAIT)
        until(lambda: self.server.connections == 1, message='The killed client\'s connection was not let go')
        self.assertEqual(self.state(client, task['id']), rec.WORKING)
        stream = client.stream('events/subscribe', {'taskId': task['id']})
        items = stream.wait(WAIT)
        self.assertEqual((stream.result, items[-1]['event']['type']), ({'reason': 'finished'}, ev.RUN_FINISHED))
        self.assertEqual(self.state(client, task['id']), rec.COMPLETED)

    @staticmethod
    def _reap(process):
        if process.poll() is None:
            process.kill()
        process.wait(WAIT)
        process.stdout.close()


class SlowReaderTests(ServerCase):
    options = {'queue_limit': 512 * 1024, 'stall_seconds': 2.0}

    def follow_flood(self, client):
        """Start a flood and follow it to its end: the run, the items, and how long it took."""
        task = self.start(client, 'floods')
        began = time.monotonic()
        stream = client.stream('events/subscribe', {'taskId': task['id']})
        items = stream.wait(WAIT * 3)
        return task, items, time.monotonic() - began

    def test_a_reader_that_falls_behind_is_closed_never_waited_for_and_joins_again_by_number(self):
        readers = [thread for thread in threading.enumerate() if thread.name.startswith('TureenEngineReader')]
        follower = Connection.open(self.path, hello('follower', '0', 'window'))  # no checks: it keeps up
        self.addCleanup(follower.close)
        _task, alone, usual = self.follow_flood(follower)
        self.assertEqual(len(''.join(fold([alone])[1].values())), socket_daemon.PIECES * socket_daemon.PIECE)
        # Now one more reader, that reads the stream's first two events and then nothing.
        slow = self.raw()
        slow.initialize()
        task = self.start(follower, 'floods')
        slow.send(wire.request('slow', 'events/subscribe', {'taskId': task['id']}))
        got = []
        while len([line for line in got if line.get('method') == EVENT_NOTICE]) < 2:
            got.append(slow.answer())
        began = time.monotonic()
        stream = follower.stream('events/subscribe', {'taskId': task['id']})
        other = self.client()
        self.assertIn('tasks', other.call('ListTasks', {}, WAIT))
        items = stream.wait(WAIT * 3)
        took = time.monotonic() - began
        self.assertEqual(stream.result, {'reason': 'finished'})
        self.assertEqual(self.state(other, task['id']), rec.COMPLETED)
        self.assertLess(took, usual * 3 + 2.0, f'The run took {took:.2f} s with a slow reader, {usual:.2f} s alone')
        until(lambda: self.server.connections == 2, message='The slow reader was not closed')
        got += slow.gone()
        self.assertFalse([line for line in got if 'id' in line], 'The slow reader was sent an end: it was cut off')
        sent = [line['params'] for line in got if line.get('method') == EVENT_NOTICE]
        stored, texts = fold([items])
        self.assertLess(len(''.join(fold([sent])[1].values())), len(''.join(texts.values())))
        # It joins again from the last number it has, and then holds what the follower holds.
        last = max(item['sequence'] for item in sent if 'sequence' in item)
        again = self.client()
        rejoined = again.stream('events/subscribe', {'taskId': task['id'], 'lastSeenSequence': last}).wait(WAIT)
        self.assertEqual(fold([sent, rejoined]), (stored, texts))
        self.assertEqual(len(''.join(texts.values())), socket_daemon.PIECES * socket_daemon.PIECE)
        until(lambda: len([thread for thread in threading.enumerate()
                           if thread.name.startswith('TureenEngineReader')]) <= len(readers),
              message="The engine's reader of the slow connection was left")
        print(f'\n  flood alone {usual:.2f} s, with a slow reader {took:.2f} s; the slow one was sent '
              f'{len(sent)} events before it was closed', end=' ')

    def test_a_socket_that_takes_nothing_for_the_stall_is_closed(self):
        self.server.stop()
        self.server = Server(self.path, self.service, marks=lambda _sock: False, stall_seconds=0.5).start()
        self.addCleanup(self.server.stop)
        task = self.engine.send(started('floods'))
        until(lambda: self.engine.get_task({'id': task['id']})['status']['state'] == rec.COMPLETED, WAIT * 3)
        slow = self.raw()
        slow.initialize()
        slow.send(wire.request('big', 'events/read', {'taskId': task['id']}))  # a large answer, never read
        until(lambda: self.server.connections == 0, timeout=WAIT, message='The stalled connection was not closed')
        self.assertTrue(self._healthy(0))


class ShutdownTests(ServerCase):
    def test_the_server_stops_with_connections_and_streams_open_and_leaves_nothing(self):
        clients = [self.client() for _n in range(3)]
        streams = []
        for client in clients:
            task = self.start(client, 'waits')
            streams.append(client.stream('events/subscribe', {'taskId': task['id']}))
            streams[-1].next(WAIT)
        idle = Raw(self.path)
        self.addCleanup(idle.close)
        self.assertEqual(self.server.stop(), [])
        self.assertFalse(os.path.exists(self.path))
        for client, stream in zip(clients, streams):
            with self.assertRaises(Truncated):
                stream.wait(WAIT)
            self.assertTrue(client.closed.wait(WAIT))
        self.assertEqual(idle.gone(), [])
        for client in clients:
            client.close()
        until(lambda: not socket_threads(self.before), message=f'Threads were left: {socket_threads(self.before)}')
        with self.assertRaises(OSError):
            Raw(self.path)

    def test_a_stream_ended_before_the_stop_has_its_end_written_before_its_connection_closes(self):
        """The daemon's order: the engine ends every stream, then the server stops. A last answer still queued when
        the server stops is written first. Here the writer is held with the answer queued, as a writer not yet given
        the processor is (seen once in CI: the stream was cut, with no reason), until the stop has closed."""
        held, release, armed = threading.Event(), threading.Event(), threading.Event()
        self.addCleanup(release.set)

        class Held(server._Outgoing):
            def take(self):
                with self._cond:
                    while not self._lines and not self.closed and not self.finishing:
                        self._cond.wait()
                if armed.is_set() and self._lines:
                    held.set()
                    release.wait(WAIT)
                return super().take()
        opened: list = []
        self.service.methods.add(Method('test/opens', READ, lambda _caller, _params, stream: opened.append(stream),
                                        stream=True))
        with mock.patch.object(server, '_Outgoing', Held):
            client = self.client()
        stream = client.stream('test/opens', {})
        self.assertTrue(stream.wait_opened(WAIT))
        (connection,) = self.server._connections
        armed.set()
        opened[0].end({'reason': 'finished'})
        self.assertTrue(held.wait(WAIT))
        left: list = []
        stopping = threading.Thread(target=lambda: left.append(self.server.stop()))
        stopping.start()
        until(lambda: connection.closed.is_set(), message='The stop did not close the connection')
        until(lambda: connection.outgoing.closed or connection.outgoing.finishing)
        release.set()
        stopping.join(WAIT)
        self.assertEqual(left, [[]])
        until(lambda: stream.closed, message='The stream did not close')
        self.assertEqual((stream.reason, stream.truncated), ('finished', False))

    def test_a_client_that_reads_nothing_holds_the_stop_no_longer_than_the_drain(self):
        task = self.engine.send(started('floods'))
        until(lambda: self.engine.get_task({'id': task['id']})['status']['state'] == rec.COMPLETED, WAIT * 3)
        slow = self.raw()
        slow.initialize()
        (connection,) = self.server._connections
        # Two large answers, never read: the writer is stuck on the first while the second waits in the queue.
        for number in (1, 2):
            slow.send(wire.request(f'big{number}', 'events/read', {'taskId': task['id']}))
        until(lambda: connection.outgoing._lines, WAIT, 'The second answer was not queued')
        began = time.monotonic()
        self.assertEqual(self.server.stop(), [])
        self.assertLess(time.monotonic() - began, server.DRAIN_SECONDS + 1.5)
        self.assertFalse(connection.writer.is_alive())


class Daemon:
    """`socket_daemon` in a process of its own, over its own folder; stopped by closing its input."""

    def __init__(self, test, **options):
        self.folder = tempfile.mkdtemp(prefix='td')
        test.addCleanup(shutil.rmtree, self.folder, True)
        self.path = os.path.join(self.folder, 'run', 's')
        self.errors = open(os.path.join(self.folder, 'errors'), 'w+')
        test.addCleanup(self.errors.close)
        args = [str(option) for option in options.values()]
        self.process = subprocess.Popen([sys.executable, str(ROOT / 'tests' / 'socket_daemon.py'),
                                         os.path.join(self.folder, 'data'), self.path, *args],
                                        cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.errors)
        test.addCleanup(self.kill)
        self._lines: queue.Queue = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()
        if self.line('ready', 30.0) != 'ready':
            raise AssertionError(f'The daemon did not start: {self.said()}')

    def line(self, start, timeout=WAIT):
        """The first line it prints that begins with `start` (the stores print their migrations), or None."""
        end = time.monotonic() + timeout
        while True:
            try:
                line = self._lines.get(timeout=max(0.0, end - time.monotonic()))
            except queue.Empty:
                return None
            if line is None or line.startswith(start):
                return None if line is None else line.strip()

    def _read(self):
        for line in iter(self.process.stdout.readline, b''):
            self._lines.put(line.decode())
        self._lines.put(None)

    def said(self):
        self.errors.seek(0)
        return self.errors.read()[-4000:]

    def stop(self):
        """Close its input; what it said as it stopped, and its exit code."""
        self.process.stdin.close()
        said = self.line('stopped', WAIT * 2)
        return said, self.process.wait(WAIT)

    def kill(self):
        if self.process.poll() is None:
            self.process.kill()
        self.process.wait(WAIT)
        for pipe in (self.process.stdin, self.process.stdout):
            if not pipe.closed:
                pipe.close()


class DaemonTests(unittest.TestCase):
    """The done test: a daemon in a second process, and clients in this one and in processes of their own."""

    def setUp(self):
        self.daemon = Daemon(self)
        self.checker = Checker()

    def client(self, kind='window'):
        made = Connection.open(self.daemon.path, hello('test', '0', kind), tap=self.checker)
        self.addCleanup(made.close)
        return made

    def test_two_processes_talk_and_every_message_passes_the_schemas(self):
        client = self.client()
        noticed: list = []
        client.on(LIST_CHANGED, noticed.append)
        card = client.server['agentCard']
        self.assertEqual([skill['id'] for skill in card['skills']], [name for name in rec.KINDS if name != rec.COMPACT])
        task = client.call('SendMessage', started('reply'), WAIT)['task']
        stream = client.stream('events/subscribe', {'taskId': task['id']})
        events = stream.wait(WAIT)
        self.assertEqual(stream.result, {'reason': 'finished'})
        self.assertEqual([item['event']['type'] for item in events if 'sequence' in item],
                         ['RUN_STARTED', 'TEXT_MESSAGE_START', 'TEXT_MESSAGE_END', 'RUN_FINISHED'])
        self.assertEqual(list(fold([events])[1].values()), ['The sky is blue.'])
        done = client.call('GetTask', {'id': task['id']}, WAIT)
        self.assertEqual(done['status']['state'], rec.COMPLETED)
        self.assertEqual(done['artifacts'][0]['parts'], [{'text': 'The sky is blue.'}])
        listed = client.call('ListTasks', {'contextId': task['contextId']}, WAIT)
        self.assertEqual([each['id'] for each in listed['tasks']], [task['id']])
        other = client.call('SendMessage', started('waits'), WAIT)['task']
        watched = client.stream('SubscribeToTask', {'id': other['id']})
        self.assertIn('task', watched.next(WAIT)['update'])
        until(lambda: client.call('events/read', {'taskId': other['id']}, WAIT))
        cancelled = client.call('CancelTask', {'id': other['id']}, WAIT)
        self.assertEqual(cancelled['status']['state'], rec.CANCELED)
        updates = watched.wait(WAIT)
        self.assertEqual(updates[-1]['update']['statusUpdate']['status']['state'], rec.CANCELED)
        self.assertEqual(watched.result, {'reason': 'finished'})
        until(lambda: {item['taskId'] for item in noticed} >= {task['id'], other['id']})
        with self.assertRaises(EngineError) as caught:
            client.call('GetTask', {'id': 'none'}, WAIT)
        self.assertEqual(caught.exception.code, -32001)
        self.checker.assertClean(self)
        kinds = {key[1:] for key in self.checker.seen}
        for seen in [('request', 'initialize'), ('response', 'initialize'), ('request', 'SendMessage'),
                     ('response', 'SendMessage'), ('notification', EVENT_NOTICE), ('notification', TASK_NOTICE),
                     ('notification', LIST_CHANGED), ('notification', OPENED), ('response', 'GetTask'), ('response', 'ListTasks'),
                     ('response', 'CancelTask'), ('response', 'events/subscribe'), ('response', 'SubscribeToTask')]:
            self.assertIn(seen, kinds)
        said, code = self.daemon.stop()
        self.assertEqual((said, code), ('stopped []', 0), self.daemon.said())
        self.assertFalse(os.path.exists(self.daemon.path))
        self.assertTrue(client.closed.wait(WAIT))

    def finished_task(self, client):
        task = client.call('SendMessage', started('reply'), WAIT)['task']
        client.stream('events/subscribe', {'taskId': task['id']}).wait(WAIT)
        return task

    def test_a_child_of_the_daemon_may_only_read_whatever_it_says(self):
        client = self.client()
        self.assertTrue(client.call('test/state', {}, WAIT)['adopts'])
        task = self.finished_task(client)
        found = client.call('test/spawn', {'mode': 'child', 'taskId': task['id']}, WAIT * 3)
        state = client.call('test/state', {}, WAIT)
        self.assertEqual(found['ppid'], state['pid'])
        self._only_reads(found)

    def test_an_orphan_the_daemon_adopted_is_marked_too(self):
        client = self.client()
        task = self.finished_task(client)
        found = client.call('test/spawn', {'mode': 'grandchild', 'taskId': task['id']}, WAIT * 3)
        state = client.call('test/state', {}, WAIT)
        self.assertEqual(found['ppid'], state['pid'], 'The orphan was not adopted by the daemon')
        self._only_reads(found)

    def _only_reads(self, found):
        answers = found['answers']
        self.assertEqual({name for name, answer in answers.items() if answer == -32050}, REFUSED, answers)
        for name, answer in answers.items():
            if name not in REFUSED:
                self.assertIn(answer, ('ok', 'finished', -32001, -32004), name)
        self.assertEqual(answers['events/subscribe'], 'finished')
        self.assertEqual(answers['GetTask'], 'ok')

    def test_an_unrelated_process_may_write(self):
        client = self.client()
        task = self.finished_task(client)
        out = os.path.join(self.daemon.folder, 'unrelated.json')
        probe = subprocess.Popen([sys.executable, str(ROOT / 'tests' / 'socket_probe.py'), self.daemon.path,
                                  'child', out, task['id']], cwd=ROOT, stdin=subprocess.DEVNULL)
        try:
            self.assertEqual(probe.wait(WAIT * 3), 0)
        finally:
            if probe.poll() is None:
                probe.kill()
                probe.wait(WAIT)
        answers = json.loads(Path(out).read_text())['answers']
        self.assertNotIn(-32050, answers.values(), answers)
        self.assertEqual(answers['SendMessage'], 'ok')
        self.assertEqual(answers['CancelTask'], -32002)  # refused by the engine: the run had finished

    def test_the_daemon_stops_with_a_stream_open_and_the_client_sees_it_cut(self):
        client = self.client()
        task = client.call('SendMessage', started('waits'), WAIT)['task']
        stream = client.stream('events/subscribe', {'taskId': task['id']})
        stream.next(WAIT)
        said, code = self.daemon.stop()
        self.assertEqual((said, code), ('stopped []', 0), self.daemon.said())
        with self.assertRaises(Truncated):
            stream.wait(WAIT)
        self.assertFalse(os.path.exists(self.daemon.path))


class SameBehaviourTests(unittest.TestCase):
    """One script of calls, against the in-process engine and over the socket, gives the same results and events
    once ids, times and the request ids of stream items are set aside, `SendMessage`'s task is taken out of `{task}`
    and each run of passing pieces is joined (`_joined`); a stream's end is its closing record in process and its
    response over the socket."""

    def test_a_reader_that_joins_in_the_middle_of_a_message_holds_what_one_that_joined_first_holds(self):
        """Why pieces are joined: the two differ in pieces, by when they joined, and not in what they hold."""
        folder = tempfile.mkdtemp(prefix='tp')
        self.addCleanup(shutil.rmtree, folder, True)
        begin, middle = threading.Event(), threading.Event()
        self.addCleanup(begin.set)
        self.addCleanup(middle.set)

        def gated(context):
            begin.wait(WAIT)
            with context.text() as message:
                message.write('The ')
                message.write('sky ')
                middle.wait(WAIT)
                message.write('is blue.')
            return Finish()
        with mock.patch.dict(socket_daemon.SCRIPTS, {'gated': gated}):
            runtime = Runtime(folder, kinds=socket_daemon.kinds()).start()
            self.addCleanup(runtime.stop)
            task = runtime.engine.send(started('gated'))
            readers = []
            for _reader in range(2):
                items: list = []
                ended = threading.Event()
                runtime.engine.subscribe_events({'taskId': task['id']}, items.append, lambda _record, e=ended: e.set())
                readers.append((items, ended))
                if not begin.is_set():  # the first joined before the message began; the second after two pieces
                    begin.set()
                    until(lambda: [item['event']['type'] for item in items].count(ev.TEXT_MESSAGE_CONTENT) == 2)
            middle.set()
            self.assertTrue(all(ended.wait(WAIT) for _items, ended in readers))
        first, second = ([_without_request(item) for item in items] for items, _ended in readers)
        self.assertNotEqual(normal(first), normal(second))
        self.assertEqual(normal(_joined(first)), normal(_joined(second)))
        self.assertEqual(len(_joined(first)), len(first) - 2)  # 'The ', 'sky ', 'is blue.' as one

    def test_the_in_process_engine_and_the_socket_behave_the_same(self):
        folder = tempfile.mkdtemp(prefix='tp')
        self.addCleanup(shutil.rmtree, folder, True)
        runtime = Runtime(folder, kinds=socket_daemon.kinds()).start()
        self.addCleanup(runtime.stop)
        here = self.script(InProcess(runtime.engine))
        daemon = Daemon(self)
        connection = Connection.open(daemon.path, hello('test', '0', 'window'))
        self.addCleanup(connection.close)
        there = self.script(OverSocket(connection))
        self.assertEqual(normal(here), normal(there))
        self.assertGreater(len(json.dumps(here)), 2000)

    @staticmethod
    def script(api):
        record = []
        task = api.send(started('reply'))
        # The answer shows the run as it was when it was read, which a worker may have taken by then: its state
        # and the generation that counts its changes are whichever came first, on either side.
        assert task['status']['state'] in (rec.SUBMITTED, rec.WORKING), task
        record.append(('send', {key: value for key, value in task.items() if key not in ('status', 'generation')}))
        record.append(('events', api.follow('events', {'taskId': task['id']})))
        record.append(('get', api.call('get_task', {'id': task['id']})))
        record.append(('list', api.call('list_tasks', {'contextId': task['contextId']})))
        record.append(('read', api.call('read_session', {'contextId': task['contextId']})))
        record.append(('watch', api.follow('task', {'id': task['id']})))
        waiting = api.send(started('waits'))
        # Cancelled once it has written its text, so what it leaves is the same on both sides: its message is open
        # when the second event is stored, and the piece is written straight after (it is stored only as the
        # message closes, so it cannot be waited for itself).
        until(lambda: len(api.call('read_events', {'taskId': waiting['id']})) >= 2)
        time.sleep(0.2)
        record.append(('cancel', api.call('cancel_task', {'id': waiting['id']})))
        record.append(('cancelled', api.follow('events', {'taskId': waiting['id']})))
        record.append(('again', api.follow('events', {'taskId': task['id'], 'lastSeenSequence': 2})))
        for call, params in (('get_task', {'id': 'none'}), ('get_task', {'taskId': 'x'}),
                             ('cancel_task', {'id': task['id']}), ('send', {'message': {}})):
            record.append(('refused', call, api.refusal(call, params)))
        return [_timeless(entry) for entry in record]


def _timeless(value):
    """Rows' times as numbers (seconds) set aside, as `normal` sets aside times as text."""
    if isinstance(value, dict):
        return {key: _timeless(item) for key, item in value.items()
                if key not in ('created_at', 'updated_at', 'finished_at', 'at')}
    if isinstance(value, (list, tuple)):
        return [_timeless(item) for item in value]
    return value


class InProcess:
    def __init__(self, engine):
        self.engine = engine

    def send(self, params):
        return self.engine.send(params)

    def call(self, name, params):
        return getattr(self.engine, name)(params)

    def follow(self, which, params):
        items, closed = [], threading.Event()
        ends: list = []
        subscribe = self.engine.subscribe_events if which == 'events' else self.engine.subscribe_task
        subscribe(params, items.append, lambda record: (ends.append(record['reason']), closed.set()))
        if not closed.wait(WAIT):
            raise AssertionError('The stream did not end')
        return _joined([_without_request(item) for item in items]), ends[0]

    def refusal(self, name, params):
        try:
            getattr(self.engine, 'send' if name == 'send' else name)(params)
        except EngineError as error:
            return error.to_error()
        raise AssertionError(f'{name} was not refused')


class OverSocket:
    METHODS = {'get_task': 'GetTask', 'list_tasks': 'ListTasks', 'cancel_task': 'CancelTask',
               'read_session': 'sessions/read', 'read_events': 'events/read', 'send': 'SendMessage'}

    def __init__(self, connection):
        self.connection = connection

    def send(self, params):
        return self.connection.call('SendMessage', params, WAIT)['task']

    def call(self, name, params):
        return self.connection.call(self.METHODS[name], params, WAIT)

    def follow(self, which, params):
        stream = self.connection.stream('events/subscribe' if which == 'events' else 'SubscribeToTask', params)
        items = stream.wait(WAIT)
        return _joined([_without_request(item) for item in items]), stream.result['reason']

    def refusal(self, name, params):
        try:
            self.call(name, params)
        except EngineError as error:
            return error.to_error()
        raise AssertionError(f'{name} was not refused')


def _without_request(item):
    return {key: value for key, value in item.items() if key != 'requestId'}


def _joined(items):
    """Each run of passing pieces of one thing as one piece. The protocol promises the same text between the same two
    numbered events, not the same pieces: a reader that joins while a message is open, or after it closed, is sent its
    text so far as one piece, so how many pieces a side holds depends on when it subscribed."""
    joined: list = []
    for item in items:
        event, last = item.get('event'), joined[-1] if joined else None
        if (event is not None and 'sequence' not in item and event['type'] in PIECES and last is not None
                and 'sequence' not in last and last['event']['type'] == event['type']
                and key_of(last['event']) == key_of(event)):
            joined[-1] = {**last, 'event': {**last['event'], 'delta': last['event']['delta'] + event['delta']}}
        else:
            joined.append(item)
    return joined


class StreamRaceTests(ServerCase):
    """A stream is known from its request on: a cancel or a close that comes while the engine is still opening
    it ends what the engine opens."""

    def setUp(self):
        super().setUp()
        self.entered, self.release = threading.Event(), threading.Event()
        self.addCleanup(self.release.set)

        def slow_subscribe(params, deliver, closed, request_id=None, replayed=None):
            self.entered.set()
            self.release.wait(WAIT)
            return self.engine.subscribe_events(params, deliver, closed, request_id=request_id, replayed=replayed)
        self.service.methods.add(Method('test/slowSubscribe', READ,
                                        calls._stream(self.engine, slow_subscribe, EVENT_NOTICE), stream=True))

    @staticmethod
    def readers():
        # Threads, not names: each test's engine numbers its readers from 1 again.
        return {thread for thread in threading.enumerate() if thread.name.startswith('TureenEngineReader')}

    def test_a_stream_cancelled_at_once_ends(self):
        client = self.client()
        task = self.start(client, 'waits')
        stream = client.stream('test/slowSubscribe', {'taskId': task['id']})
        self.assertTrue(self.entered.wait(WAIT))
        stream.cancel()
        self.assertTrue(client.call('GetTask', {'id': task['id']}, WAIT))  # read after the cancel: it was read
        self.release.set()
        stream.wait(WAIT)
        self.assertEqual((stream.ended, stream.result), (True, {'reason': 'unsubscribed'}))
        quick = client.stream('events/subscribe', {'taskId': task['id']})
        quick.cancel()
        quick.wait(WAIT)
        self.assertEqual(quick.result, {'reason': 'unsubscribed'})

    def test_a_connection_closed_while_its_stream_opens_leaves_no_reader_in_the_engine(self):
        before = self.readers()
        client = self.client()
        task = self.start(client, 'waits')
        client.stream('test/slowSubscribe', {'taskId': task['id']})
        self.assertTrue(self.entered.wait(WAIT))
        client.close()
        until(lambda: self.server.connections == 0, message='The connection was not let go')
        self.release.set()
        until(lambda: not [name for name in socket_threads(self.before) if name.startswith('TureenSocketCall')],
              message='The call did not end')  # the engine has opened the stream, and the call has ended it
        until(lambda: self.readers() <= before, message=f'A reader was left: {self.readers() - before}')
        self.assertNotIn(self.engine.get_task({'id': task['id']})['status']['state'], rec.TERMINAL)


class StreamEndTests(ServerCase):
    """A stream's response says why it closed; a client tells a clean end from an interrupted one, and both
    from a truncated one."""

    def test_each_reason_is_an_end_or_an_interruption(self):
        def ends(_caller, params, stream):
            stream.end({'reason': params['reason']})
        self.service.methods.add(Method('test/ends', READ, ends, stream=True))
        client = Connection.open(self.path, hello('test', '0', 'window'))
        self.addCleanup(client.close)
        for reason in ('finished', 'unsubscribed', 'deleted'):
            with self.subTest(reason=reason):
                stream = client.stream('test/ends', {'reason': reason})
                self.assertEqual(stream.wait(WAIT), [])
                self.assertEqual((stream.ended, stream.interrupted, stream.truncated, stream.reason),
                                 (True, False, False, reason))
        for reason in ('stopped', 'error', 'unclosed', 'a reason not known yet'):
            with self.subTest(reason=reason):
                stream = client.stream('test/ends', {'reason': reason})
                with self.assertRaises(Interrupted) as caught:
                    stream.wait(WAIT)
                self.assertNotIsInstance(caught.exception, ConnectionClosed)
                self.assertEqual(caught.exception.reason, reason)
                self.assertEqual((stream.ended, stream.interrupted, stream.truncated, stream.reason),
                                 (False, True, False, reason))

    def test_a_deleted_session_ends_its_streams_cleanly(self):
        client = self.client()
        task = self.start(client, 'waits')
        stream = client.stream('events/subscribe', {'taskId': task['id']})
        stream.next(WAIT)
        client.call('sessions/delete', {'contextId': task['contextId']}, WAIT)
        stream.wait(WAIT)
        # The delete cancels the run first, whose stream then finishes; either is a clean end.
        self.assertTrue(stream.ended)
        self.assertIn(stream.reason, ('finished', 'deleted'))
        self.checker.assertClean(self)


class UnwritableTests(ServerCase):
    def test_an_item_that_cannot_be_written_cuts_the_connection(self):
        def bad(_caller, _params, stream):
            stream.notify(EVENT_NOTICE, {'requestId': stream.request_id, 'n': float('nan')})
            stream.notify(EVENT_NOTICE, {'requestId': stream.request_id, 'n': 1})
        self.service.methods.add(Method('test/bad', READ, bad, stream=True))
        client = Connection.open(self.path, hello('test', '0', 'window'))
        self.addCleanup(client.close)
        with self.assertLogs('src.engine.server', 'ERROR'), self.assertRaises(Truncated):
            client.stream('test/bad', {}).wait(WAIT)
        self.assertTrue(self._healthy(0))

    def test_an_answer_longer_than_the_daemon_reads_is_written(self):
        size = wire.LINE_LIMIT + 1024
        self.service.methods.add(Method('test/big', READ, lambda _caller, _params: {'text': 'x' * size}))
        client = Connection.open(self.path, hello('test', '0', 'window'))
        self.addCleanup(client.close)
        self.assertEqual(len(client.call('test/big', {}, WAIT * 3)['text']), size)
        self.assertEqual(Connection(self.path).line_limit, wire.ANSWER_LIMIT)


class ListenerTests(ServerCase):
    def test_a_listener_the_engine_drops_as_slow_closes_its_connection(self):
        release, closed = threading.Event(), []
        self.addCleanup(release.set)
        caller = Caller('window', 'tab', False, os.getpid())
        detach = self.service.attached(caller, lambda _method, _params: release.wait(WAIT), closed.append)
        self.addCleanup(detach)
        for number in range(self.engine.queue_limit + 2):
            self.engine._notice('c', f't{number}')
        release.set()  # the first notice is let go only now: the rest piled up behind it
        until(lambda: closed, message='The dropped listener did not close its connection')
        self.assertEqual(closed, [SLOW])


class SendDeadlineTests(unittest.TestCase):
    def test_a_daemon_that_takes_nothing_fails_the_call_in_its_time(self):
        folder = tempfile.mkdtemp(prefix='tn')
        self.addCleanup(shutil.rmtree, folder, True)
        path = os.path.join(folder, 's')
        listening = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(listening.close)
        listening.bind(path)
        listening.listen(1)
        client = Connection(path)
        client.connect(WAIT)
        self.addCleanup(client.close)
        held, _address = listening.accept()  # and never read
        self.addCleanup(held.close)
        outcome: list = []

        def calls_once():
            began = time.monotonic()
            try:
                client.call('x', {'text': 'x' * (8 * 1024 * 1024)}, 1.0)
            except Exception as error:
                outcome.append((type(error), time.monotonic() - began))
        thread = threading.Thread(target=calls_once, daemon=True)
        thread.start()
        thread.join(WAIT)
        self.assertFalse(thread.is_alive(), 'The send waited past its deadline')
        self.assertEqual(outcome[0][0], ConnectionClosed)
        self.assertLess(outcome[0][1], 3.0)
        self.assertTrue(client.closed.is_set())


class ListenerFailureTests(ServerCase):
    def test_connections_over_the_cap_are_closed_at_once(self):
        path = os.path.join(self.folder, 'capped', 's')
        capped = Server(path, self.service, marks=lambda _sock: False, most_connections=3,
                        initialize_seconds=WAIT).start()
        self.addCleanup(capped.stop)
        held = [Raw(path) for _n in range(3)]
        for each in held:
            self.addCleanup(each.close)
        until(lambda: capped.connections == 3)
        began = time.monotonic()
        with self.assertLogs('src.engine.server', 'WARNING'):
            over = Raw(path)
            self.addCleanup(over.close)
            self.assertEqual(over.gone(), [])
        self.assertLess(time.monotonic() - began, 2.0)
        self.assertEqual(capped.connections, 3)
        held[0].close()
        until(lambda: capped.connections == 2)
        client = Connection.open(path, hello('test', '0', 'window'))
        self.addCleanup(client.close)
        self.assertIn('tasks', client.call('ListTasks', {}, WAIT))

    def test_the_listener_takes_connections_again_after_accept_fails(self):
        class Flaky(Server):
            failures = 3

            def _take(self):
                if self.failures:
                    self.failures -= 1
                    raise OSError(errno.EMFILE, 'Too many open files')
                return super()._take()
        path = os.path.join(self.folder, 'flaky', 's')
        flaky = Flaky(path, self.service, marks=lambda _sock: False)
        self.addCleanup(flaky.stop)
        with self.assertLogs('src.engine.server', 'WARNING'):
            flaky.start()
            client = Connection.open(path, hello('test', '0', 'window'))
        self.addCleanup(client.close)
        self.assertIn('tasks', client.call('ListTasks', {}, WAIT))
        self.assertEqual(flaky.stop(), [])


class SlotTests(ServerCase):
    def test_a_reader_waiting_for_a_slot_sees_its_close(self):
        release = threading.Event()
        self.addCleanup(release.set)
        self.service.methods.add(Method('test/holds', READ, lambda _caller, _params: release.wait(WAIT * 3)))

        def named(start):
            return [name for name in socket_threads(self.before) if name.startswith(start)]
        raws = [self.raw(), self.raw()]
        for raw in raws:
            raw.initialize()
            for number in range(server.MOST_CALLS + 1):
                raw.send(wire.request(number, 'test/holds'))
        until(lambda: len(named('TureenSocketCall')) == 2 * server.MOST_CALLS, message='The calls were not held')
        self.assertEqual(len(named('TureenSocketReader')), 2)
        raws[0].close()  # its reader waits for a slot: it sees the close, though no call has ended
        until(lambda: len(named('TureenSocketReader')) == 1, message='The reader waited on')
        began = time.monotonic()
        left = self.server.stop(deadline=1.0)
        self.assertLess(time.monotonic() - began, 3.0)
        self.assertTrue(left and all(name.startswith('TureenSocketCall') for name in left), left)
        release.set()
        until(lambda: not socket_threads(self.before), message=f'Threads were left: {socket_threads(self.before)}')


class SmallFaultTests(ServerCase):
    def test_a_cancel_naming_no_id_and_a_line_nested_too_deep_are_let_be(self):
        raw = self.raw()
        raw.initialize()
        for params in ({'requestId': [1]}, {'requestId': {'a': 1}}, {'requestId': None}, {'requestId': True}, [1]):
            raw.send(wire.notification('notifications/cancelled', params))
        self.assertIn('result', raw.request(1, 'ListTasks', {}))
        raw.send(b'[' * 100000 + b'\n')
        self.assertEqual(raw.answer()['error']['code'], -32700)
        raw.send(b'{"a":' * 100000 + b'1' + b'}' * 100000 + b'\n')
        self.assertEqual(raw.answer()['error']['code'], -32700)
        self.assertIn('result', raw.request(2, 'ListTasks', {}))

    def test_stop_closes_every_connection_when_the_socket_file_cannot_be_looked_at(self):
        client = self.client()
        folder = os.path.dirname(self.path)
        os.chmod(folder, 0)
        try:
            with self.assertLogs('src.engine.server', 'WARNING'):
                self.assertEqual(self.server.stop(), [])
        finally:
            os.chmod(folder, 0o700)
        self.assertTrue(client.closed.wait(WAIT))

    def test_the_engine_refuses_what_a2a_allows_and_it_does_not_take(self):
        records = {'GetTask': 'GetTaskRequest', 'ListTasks': 'ListTasksRequest', 'CancelTask': 'CancelTaskRequest',
                   'SubscribeToTask': 'SubscribeToTaskRequest'}
        client = self.client()
        for method, name in records.items():
            for field in sorted(set(rec.RECORDS[name][0]) - Checker.TAKES[method]):
                with self.subTest(method=method, field=field):
                    params = {'id': 'none', field: 1} if 'id' in rec.RECORDS[name][0] else {field: 1}
                    with self.assertRaises(EngineError) as caught:
                        if method == 'SubscribeToTask':
                            client.stream(method, params).wait(WAIT)
                        else:
                            client.call(method, params, WAIT)
                    self.assertEqual((caught.exception.code, caught.exception.data), (-32602, {'path': [field]}))
        self.assertEqual(ERRORS[-32006].name, 'InvalidAgentResponseError')


class PeerTests(unittest.TestCase):
    class Refusing:
        def __init__(self, code):
            self.code = code

        def getsockopt(self, *_args):
            raise OSError(self.code, os.strerror(self.code))

    def test_a_pidfd_is_opened_by_number_only_when_the_kernel_lacks_the_option(self):
        for code, opens in ((errno.ENOPROTOOPT, True), (errno.EINVAL, True), (errno.ESRCH, False),
                            (errno.EBADF, False), (errno.ENOTCONN, False)):
            with self.subTest(code=errno.errorcode[code]):
                with mock.patch.object(peer.os, 'pidfd_open', return_value=99) as opened:
                    got = peer._pidfd(self.Refusing(code), 4242)
                self.assertEqual((got, opened.called), (99, True) if opens else (None, False))

    def test_a_walk_that_finds_other_parents_the_second_time_marks(self):
        chains = {'first': {500: 400, 400: 1}, 'second': {500: 401, 401: 1}}
        walks: list = []

        def parent(pid):
            if pid == 500:
                walks.append(pid)
            return chains['first' if len(walks) <= 1 else 'second'][pid]

        def walked(held=True):
            fd = os.open(os.devnull, os.O_RDONLY) if held else None  # descends closes it
            with mock.patch.object(peer, 'peer_of', return_value=peer.Peer(500, os.getuid(), os.getgid())), \
                    mock.patch.object(peer, '_pidfd', return_value=fd), \
                    mock.patch.object(peer, '_pidfd_names', return_value=True), \
                    mock.patch.object(peer, '_parent', side_effect=parent):
                return peer.descends(None, ancestor=7)
        self.assertTrue(walked())
        self.assertEqual(walks, [500, 500])
        walks.clear()
        chains['second'] = chains['first']
        self.assertFalse(walked())
        self.assertEqual(walks, [500, 500])
        walks.clear()
        self.assertTrue(walked(held=False))  # no pidfd to hold the peer: marked


class ReapGuardTests(unittest.TestCase):
    def test_the_daemon_never_reaps_or_kills_a_number_that_names_a_group_or_every_process(self):
        # Run against the guarded code only: unguarded, these numbers would reach waitpid and kill.
        for pid in (-1, 0, 1, True, False, '5', 5.0, None):
            with self.subTest(pid=pid):
                with mock.patch.object(socket_daemon.os, 'waitpid') as waited, \
                        mock.patch.object(socket_daemon.os, 'kill') as killed:
                    with self.assertRaises(ValueError):
                        socket_daemon._reap(pid, time.monotonic() - 1)
                self.assertFalse(waited.called or killed.called)
