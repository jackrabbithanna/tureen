"""Tureen's client of an outside MCP server over Streamable HTTP (step 6, WP-153), against the scripted server
(`mcp_server_script.Script`) behind a loopback listener of the test's own (`Harness`), and against Tureen's own MCP
server in a daemon of the tests' own: WP-152's exchanges in both forms (the probe and its fallback, the form
remembered and used again, the tool list page by page, marks of a change), answers as JSON and as event streams, the
first form's session kept, sent, started again once when the server forgets it, and ended by DELETE; the second form's
headers matching the body, `x-mcp-header` marks; a wrong token, a sign-in asked, 403, 404 at the address, no answer at
the address, https to a plain listener, a dropped stream (failing in words, or taken up again by `Last-Event-ID`), a
cancelled call in each form, and secret headers from a keyring kept in memory, in no log nor error. Every message
Tureen wrote is valid by the schema of its revision (`test_mcp_client_forms.check_written`).

Every listener is on 127.0.0.1, on a port the system picks, and stops at the end of its test or at its `life`; a
request it holds ends when the client closes it or at that deadline. No process is started but the daemon's."""
import base64
import http.server
import json
import logging
import os
import queue
import select
import shutil
import socket
import tempfile
import threading
import time
import unittest
import uuid
from unittest.mock import patch

import mcp_schema
import test_daemon
from engine_kind import until
from host_kit import MemoryKeys
from mcp_server_script import Script
from src.database import DatabaseManager
from src.mcp import client, client_http, jsonrpc
from src.settings_registry import MCP_HTTP, MCP_HTTP_PORT
from test_mcp_client_forms import check_written, tool

SECOND, FIRST = mcp_schema.MODERN, mcp_schema.LATEST
LIFE = 30.0
WAIT = 20.0
START = 20.0
TOKEN = 'a-token-of-the-tests-own'
SECRET_VALUE = 'Bearer secret-value-of-the-tests-own'


def tearDownModule():
    test_daemon.tearDownModule()


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        return probe.getsockname()[1]


def decoded(value):
    if value is not None and value.startswith('=?base64?') and value.endswith('?='):
        return base64.b64decode(value[9:-2]).decode()
    return value


class Harness:
    """The scripted server behind an HTTP listener on 127.0.0.1, as a server of either form would answer over HTTP.

    Beside the script's own keys: `token` (a bearer token it requires, else 401 with `challenge`: `bearer` or `oauth`,
    one that names `resource_metadata`), `guard` (called with the handler before any of it: False where it answered the
    request itself), `forbid` (403 to all), `sessions` (the first form's session ids, on by
    default: none on a later request is 400, one not known 404), `version_check` (an older server refuses a second-form
    revision header with 400 and an error of its own, on by default), `stream` (every request answered as an event
    stream, `ids` giving each event an id and a first event with no data), `forget_new` (a session made is forgotten at
    once), `forget_on` (a session forgotten as a request of that method comes), `redirect` (307 to that address),
    `param_header` (a call refused with -32020 unless `Mcp-Param-<header>` gives that argument), `hang_delete` (a
    DELETE held unanswered), `drop` (the method whose stream ends after its first events, without its response),
    `resume` (such a stream taken up again by a GET with `Last-Event-ID`; with `poll` one event to each, with
    `empty_resume` none).
    `posts` is every request read, `(verb, headers, body)`; `closed` the requests whose stream the client closed;
    `mismatches` the second-form requests whose headers did not say what their body did. A call that asks questions
    in the first form (`calls[…].elicit`) keeps its stream open: each question is an event on it, and what the
    client's response to one brings (the next question, the call's answer) is sent on it too; with `drop_asking` the
    stream ends after its first question (its event id `q0`), and a GET with that `Last-Event-ID` takes it up again."""

    def __init__(self, script: dict, life: float = LIFE):
        self.options = dict({'life': life}, **script)
        self.script = Script(self.options)
        self.lock = threading.Lock()
        self.sessions: set = set()
        self.posts: list = []
        self.closed: list = []
        self.mismatches: list = []
        self.pending: dict = {}  # last event id -> the messages a resumed stream sends
        self.streams: dict = {}  # a call's id -> the queue of what its open stream sends next (a server's question)
        self.dropped_asking: dict = {}  # the last event id of a call's stream that dropped while it asked -> its id
        self.raw: list = []  # each POST's headers as they came, a name given twice kept twice
        self.param_refusals = 0
        self.polled = 0
        self.deadline = time.monotonic() + life
        harness = self

        class Handler(_Handler):
            owner = harness
        self.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True)
        self.thread.start()
        self.timer = threading.Timer(life, self.stop)
        self.timer.daemon = True
        self.timer.start()
        self._stopped = False

    @property
    def port(self) -> int:
        return self.server.server_address[1]

    @property
    def url(self) -> str:
        return f'http://127.0.0.1:{self.port}/mcp'

    def stop(self):
        with self.lock:
            if self._stopped:
                return
            self._stopped = True
        self.timer.cancel()
        self.server.shutdown()
        self.server.server_close()

    def forget(self):
        with self.lock:
            self.sessions.clear()

    def bodies(self, verb='POST') -> list:
        return [body for found, _headers, body in self.posts if found == verb and body is not None]

    def methods(self) -> list:
        return [body.get('method') for body in self.bodies()]

    def headers_of(self, method: str) -> list:
        return [headers for verb, headers, body in self.posts if body is not None and body.get('method') == method]


class _Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    owner: Harness

    def log_message(self, format, *args):
        pass

    def reply(self, status: int, body=None, headers=()):
        data = json.dumps(body).encode() if body is not None else b''
        self.send_response(status)
        for name, value in headers:
            self.send_header(name, value)
        if body is not None:
            self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def checked(self) -> bool:
        options = self.owner.options
        if 'guard' in options and not options['guard'](self):
            return False
        if 'token' in options and self.headers.get('Authorization') != f'Bearer {options["token"]}':
            challenge = 'Bearer'
            if options.get('challenge') == 'oauth':
                challenge = (f'Bearer resource_metadata="http://127.0.0.1:{self.owner.port}'
                             f'/.well-known/oauth-protected-resource"')
            self.reply(401, {'jsonrpc': '2.0', 'id': None, 'error': {'code': -32001, 'message': 'Unauthorized'}},
                       (('WWW-Authenticate', challenge),))
            return False
        if options.get('forbid'):
            self.reply(403, None)
            return False
        if self.path != '/mcp':
            data = b'Not Found'
            self.send_response(404)
            self.send_header('Content-Type', 'text/plain')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return False
        return True

    def gone(self) -> bool:
        poller = select.poll()
        poller.register(self.connection, select.POLLRDHUP | select.POLLHUP | select.POLLERR)
        return bool(poller.poll(0))

    def hold(self, request_id):
        """Answer nothing until the client closes its end or the harness's life ends."""
        while time.monotonic() < self.owner.deadline:
            if self.gone():
                with self.owner.lock:
                    self.owner.closed.append(request_id)
                break
            time.sleep(0.02)
        self.close_connection = True

    def asking(self, call_id, messages: list):
        """A call's stream held open while it asks: each message as an event, until the call's own answer."""
        waiting: queue.Queue = queue.Queue()
        with self.owner.lock:
            self.owner.streams[call_id] = waiting
        for message in messages:
            waiting.put(message)
        self.stream_head()
        if self.owner.options.get('drop_asking'):
            first = waiting.get()
            self.wfile.write(f'id: q0\nevent: message\ndata: {json.dumps(first)}\n\n'.encode())
            self.wfile.flush()
            with self.owner.lock:
                self.owner.dropped_asking['q0'] = call_id
            return  # the stream ends with no response: the rest waits for the GET that takes it up
        self.pump(call_id, waiting)

    def pump(self, call_id, waiting: queue.Queue):
        """Send what a call's stream is given, until the call's own answer."""
        try:
            while time.monotonic() < self.owner.deadline:
                try:
                    message = waiting.get(timeout=0.05)
                except queue.Empty:
                    if self.gone():
                        with self.owner.lock:
                            self.owner.closed.append(call_id)
                        return
                    continue
                self.events([message], False)
                if message.get('id') == call_id and 'method' not in message:
                    return
        finally:
            with self.owner.lock:
                self.owner.streams.pop(call_id, None)

    def events(self, messages: list, ids: bool, start: int = 0):
        for number, message in enumerate(messages, start):
            head = f'id: e{number}\n' if ids else ''
            self.wfile.write(f'{head}event: message\ndata: {json.dumps(message)}\n\n'.encode())
            self.wfile.flush()

    def stream_head(self):
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.send_header('Cache-Control', 'no-cache')
        self.send_header('Connection', 'close')
        self.end_headers()
        self.close_connection = True

    def do_DELETE(self):
        with self.owner.lock:
            self.owner.posts.append(('DELETE', dict(self.headers), None))
        if self.owner.options.get('hang_delete'):
            self.hold('DELETE')
            return
        with self.owner.lock:
            known = self.headers.get('Mcp-Session-Id') in self.owner.sessions
            self.owner.sessions.discard(self.headers.get('Mcp-Session-Id'))
        self.reply(204 if known else 404)

    def do_GET(self):
        with self.owner.lock:
            self.owner.posts.append(('GET', dict(self.headers), None))
            pending = self.owner.pending.pop(self.headers.get('Last-Event-ID'), None)
            asking = self.owner.dropped_asking.pop(self.headers.get('Last-Event-ID'), None)
            waiting = self.owner.streams.get(asking) if asking is not None else None
        if not self.checked():
            return
        if waiting is not None:
            self.stream_head()
            self.pump(asking, waiting)
            return
        options = self.owner.options
        if options.get('empty_resume'):
            self.stream_head()  # a stream that ends with no event
            return
        if pending is None or not options.get('resume'):
            self.reply(405, None, (('Allow', 'POST, DELETE'),))
            return
        self.stream_head()
        if options.get('poll'):  # one event, then the stream closes again
            number = self.owner.polled = self.owner.polled + 1
            self.wfile.write(f'id: p{number}\nevent: message\ndata: {json.dumps(pending[0])}\n\n'.encode())
            if pending[1:]:
                with self.owner.lock:
                    self.owner.pending[f'p{number}'] = pending[1:]
            return
        self.events(pending, True, 100)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get('Content-Length', '0'))))
        with self.owner.lock:
            self.owner.posts.append(('POST', dict(self.headers), body))
            self.owner.raw.append(list(self.headers.items()))
        if not self.checked():
            return
        options = self.owner.options
        if 'redirect' in options:
            self.reply(307, None, (('Location', options['redirect']),))
            return
        form = options.get('form', 'first')
        version = self.headers.get('MCP-Protocol-Version')
        method = body.get('method')
        is_request = 'method' in body and 'id' in body
        if version == SECOND and is_request:
            meta = (body.get('params') or {}).get('_meta') or {}
            named = {'tools/call': 'name', 'resources/read': 'uri', 'prompts/get': 'name'}.get(method)
            if (self.headers.get('Mcp-Method') != method or meta.get(jsonrpc.META_VERSION) != version
                    or named is not None and decoded(self.headers.get('Mcp-Name')) != body['params'].get(named)):
                with self.owner.lock:
                    self.owner.mismatches.append(body)
                self.reply(400, {'jsonrpc': '2.0', 'id': body['id'], 'error': {'code': -32020,
                                                                                'message': 'Header mismatch'}})
                return
            if method == 'tools/call' and 'param_header' in options:
                header, argument = options['param_header']
                if self.headers.get(f'Mcp-Param-{header}') != body['params'].get('arguments', {}).get(argument):
                    with self.owner.lock:
                        self.owner.param_refusals += 1
                    self.reply(400, {'jsonrpc': '2.0', 'id': body['id'], 'error': {
                        'code': -32020, 'message': f'Header mismatch: Mcp-Param-{header}'}})
                    return
        if form == 'first' and version == SECOND and options.get('version_check', True):
            self.reply(400, {'jsonrpc': '2.0', 'id': None, 'error': {
                'code': -32000, 'message': 'Bad Request: Unsupported protocol version'}})
            return
        made = self.owner.script.take(body)
        session_kept = form != 'second' and options.get('sessions', True) and version != SECOND
        if session_kept and method != 'initialize':
            given = self.headers.get('Mcp-Session-Id')
            if method is not None and method == options.get('forget_on'):
                with self.owner.lock:
                    self.owner.sessions.discard(given)
            if made['then'] == ('hang', None):
                pass
            elif given is None:
                self.reply(400, {'jsonrpc': '2.0', 'id': None, 'error': {
                    'code': -32000, 'message': 'Bad Request: No valid session ID provided'}})
                return
            elif given not in self.owner.sessions:
                self.reply(404, {'jsonrpc': '2.0', 'id': None, 'error': {'code': -32001,
                                                                         'message': 'Session not found'}})
                return
        if not is_request:
            if made.get('to') is not None and made['send']:
                with self.owner.lock:
                    waiting = self.owner.streams.get(made['to'])
                if waiting is not None:
                    for message in made['send']:
                        waiting.put(message)
            self.reply(202)
            return
        if made.get('to') is not None:
            self.asking(body['id'], made['send'])
            return
        time.sleep(made['delay'])
        if made['then'] == ('hang', None):
            if options.get('stream'):
                self.stream_head()
            self.hold(body['id'])
            return
        messages = made['send']
        headers = []
        if method == 'initialize' and session_kept and messages and 'result' in messages[-1]:
            session = str(uuid.uuid4())
            with self.owner.lock:
                if not options.get('forget_new'):
                    self.owner.sessions.add(session)
            headers.append(('Mcp-Session-Id', session))
        if options.get('drop') == method:
            self.stream_head()
            ids = bool(options.get('ids'))
            if ids:
                self.wfile.write(b'id: e-prime\nretry: 100\ndata:\n\n')
            if options.get('poll'):  # the first event alone, the rest one to each stream taken up again
                self.events(messages[:1], ids)
                with self.owner.lock:
                    self.owner.pending['e0'] = messages[1:]
                return
            self.events(messages[:-1], ids)
            if ids:
                with self.owner.lock:
                    self.owner.pending['e-prime' if len(messages) == 1 else f'e{len(messages) - 2}'] = messages[-1:]
            return  # the connection closes with no response
        if options.get('stream') or len(messages) > 1:
            self.send_response(200)
            for name, value in headers:
                self.send_header(name, value)
            self.send_header('Content-Type', 'text/event-stream')
            self.send_header('Connection', 'close')
            self.end_headers()
            self.close_connection = True
            if options.get('ids'):
                self.wfile.write(b'id: e-prime\ndata:\n\n')
            self.wfile.write(b': a comment, ignored\n\n')
            self.events(messages, bool(options.get('ids')))
            return
        answer = messages[-1]
        status = 200
        error = answer.get('error') or {}
        if version == SECOND:
            status = 404 if error.get('code') == -32601 else 400 if error.get('code') in mcp_schema.DEFINED else 200
        self.reply(status, answer, headers)


class HttpCase(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix='tmcph')
        self.addCleanup(shutil.rmtree, self.folder, True)
        db = DatabaseManager(os.path.join(self.folder, 'tureen.db'))
        self.addCleanup(db.close)
        self.store = db.servers
        self.keys = MemoryKeys()
        self.added = 0
        self.harnesses: list = []

    def harness(self, script: dict, **more) -> Harness:
        made = Harness(dict(script, **more))
        self.addCleanup(made.stop)
        self.harnesses.append(made)
        return made

    def add(self, harness_or_url, headers=None) -> str:
        self.added += 1
        url = harness_or_url if isinstance(harness_or_url, str) else harness_or_url.url
        row = self.store.add({'name': 'scripted' if self.added == 1 else f'scripted-{self.added}',
                              'transport': 'http', 'url': url, 'headers': headers or {}})
        return row['id']

    def connection(self, server_id: str, **options) -> client_http.HttpConnection:
        options = dict({'start_seconds': START, 'keep': self.store.keep_tool_list,
                        'remember': self.store.remember_form}, **options)
        made = client_http.HttpConnection(self.store.get(server_id), self.folder, self.keys, '0.0-test', **options)
        self.addCleanup(made.close)
        return made

    def start(self, server_id: str, **options) -> client_http.HttpConnection:
        return self.connection(server_id, **options).start()

    def form(self, server_id: str) -> tuple:
        row = self.store.get(server_id)
        return row['protocol_form'], row['protocol_probed_at']

    def written(self, harness: Harness):
        """Every message Tureen wrote valid by its revision's schema, and every second-form request's headers saying
        what its body does."""
        check_written(harness.bodies())
        self.assertEqual(harness.mismatches, [])
        for _verb, headers, body in harness.posts:
            if body is None:
                continue
            meta = (body.get('params') or {}).get('_meta') or {}
            if jsonrpc.META_VERSION in meta:
                self.assertEqual(headers.get('MCP-Protocol-Version'), SECOND, body)
                if 'id' in body:
                    self.assertEqual(headers.get('Mcp-Method'), body['method'])
            self.assertIn('application/json', headers.get('Accept', ''))
            self.assertIn('text/event-stream', headers.get('Accept', ''))
            self.assertEqual(headers.get('Content-Type'), 'application/json')

    def log_text(self, server_id: str) -> str:
        try:
            with open(client.log_path(self.folder, server_id), encoding='utf-8') as file:
                return file.read()
        except FileNotFoundError:
            return ''


class FormTests(HttpCase):
    def test_each_form_connects_and_is_remembered_and_used_again_without_a_probe(self):
        cases = (('the second form', {'form': 'second'}, SECOND, ['server/discover', 'tools/list']),
                 ('a dual-era server', {'form': 'both'}, SECOND, ['server/discover', 'tools/list']),
                 ('the first form', {'form': 'first'}, FIRST,
                  ['server/discover', 'initialize', 'notifications/initialized', 'tools/list']),
                 ('the first form, without sessions, its probe refused as JSON-RPC',
                  {'form': 'first', 'sessions': False, 'version_check': False}, FIRST,
                  ['server/discover', 'initialize', 'notifications/initialized', 'tools/list']),
                 ('an older revision', {'revision': '2025-03-26'}, '2025-03-26',
                  ['server/discover', 'initialize', 'notifications/initialized', 'tools/list']),
                 ('the second form, as event streams', {'form': 'second', 'stream': True, 'ids': True}, SECOND,
                  ['server/discover', 'tools/list']),
                 ('the first form, as event streams', {'form': 'first', 'stream': True}, FIRST,
                  ['server/discover', 'initialize', 'notifications/initialized', 'tools/list']))
        for name, script, revision, methods in cases:
            with self.subTest(name):
                harness = self.harness(dict(script, tools=[tool('search')]))
                server_id = self.add(harness)
                made = self.start(server_id)
                self.assertTrue(made.probed)
                self.assertEqual(made.revision, revision)
                self.assertEqual(list(made.tools()), ['search'])
                self.assertEqual(harness.methods(), methods)
                self.assertEqual(self.form(server_id)[0], revision)
                made.close()
                before = len(harness.posts)
                again = self.start(server_id)
                self.assertFalse(again.probed)
                self.assertEqual(list(again.tools()), ['search'])
                self.assertEqual([body.get('method') for _verb, _headers, body in harness.posts[before:]
                                  if body is not None], methods[1:])
                again.close()
                self.written(harness)

    def test_the_first_forms_session_is_kept_sent_with_its_revision_and_ended(self):
        harness = self.harness({'form': 'first', 'tools': [tool('search')]})
        server_id = self.add(harness)
        made = self.start(server_id)
        self.assertIsNotNone(made.session)
        made.tools()
        initialize, = harness.headers_of('initialize')
        self.assertNotIn('Mcp-Session-Id', initialize)
        self.assertNotIn('MCP-Protocol-Version', initialize)
        for method in ('notifications/initialized', 'tools/list'):
            headers, = harness.headers_of(method)
            self.assertEqual(headers['Mcp-Session-Id'], made.session)
            self.assertEqual(headers['MCP-Protocol-Version'], FIRST)
        session = made.session
        self.assertIn(session, harness.sessions)
        made.close()
        deleted = [headers for verb, headers, _body in harness.posts if verb == 'DELETE']
        self.assertEqual([headers['Mcp-Session-Id'] for headers in deleted], [session])
        self.assertNotIn(session, harness.sessions)
        self.assertFalse(made.alive)
        self.written(harness)

    def test_an_old_server_that_never_answers_the_probe_is_waited_for_its_probe_only(self):
        harness = self.harness({'probe': 'silent', 'version_check': False, 'tools': [tool('search')]})
        server_id = self.add(harness)
        began = time.monotonic()
        made = self.start(server_id, probe_seconds=1.0)
        self.assertGreaterEqual(time.monotonic() - began, 1.0)
        self.assertEqual(made.revision, FIRST)
        until(lambda: harness.closed, WAIT, 'The probe\'s request was not closed')
        self.assertEqual(list(made.tools()), ['search'])
        self.assertNotIn('notifications/cancelled', harness.methods())
        self.written(harness)

    def test_a_time_limit_the_socket_sees_first_is_the_request_s(self):
        made = self.connection(self.add(self.harness({'tools': []})))
        for error, shut in ((socket.timeout(), False), (OSError('shut down'), True)):
            self.assertIsInstance(made._unreached(error, shut), client.RequestTimedOut)
        self.assertNotIsInstance(made._unreached(ConnectionRefusedError()), client.RequestTimedOut)

    def test_a_remembered_second_form_that_fails_is_probed_again(self):
        harness = self.harness({'form': 'first', 'tools': [tool('search')]})
        server_id = self.add(harness)
        self.store.remember_form(server_id, SECOND)
        made = self.start(server_id)
        self.assertEqual(list(made.tools()), ['search'])
        self.assertEqual(made.revision, FIRST)
        self.assertEqual(harness.methods(), ['tools/list', 'server/discover', 'initialize',
                                             'notifications/initialized', 'tools/list'])
        self.assertEqual(self.form(server_id)[0], FIRST)
        self.written(harness)

    def test_a_server_of_revisions_tureen_does_not_speak_fails_in_words(self):
        harness = self.harness({'form': 'second', 'supported': ['2027-01-01']})
        with self.assertRaises(client.StartFailed) as raised:
            self.start(self.add(harness))
        self.assertEqual(str(raised.exception),
                         'The server scripted speaks only protocol revisions Tureen does not: 2027-01-01.')

    def test_the_holder_opens_an_http_row_over_http(self):
        harness = self.harness({'form': 'second', 'tools': [tool('search'), tool('read')]})
        server_id = self.add(harness)
        servers = client.Servers(self.folder, self.keys, '0.0-test', keep=self.store.keep_tool_list,
                                 remember=self.store.remember_form, ending=(1.0, 1.0), kill_seconds=1.0)
        self.addCleanup(servers.end_all)
        row = self.store.get(server_id)
        self.assertEqual(sorted(servers.tools(row)), ['read', 'search'])
        self.assertIsInstance(servers.connection(row), client_http.HttpConnection)
        self.assertEqual([found['tool'] for found in self.store.tool_list(server_id)], ['read', 'search'])
        self.assertIsNone(servers.end(server_id))
        self.written(harness)


class ToolListTests(HttpCase):
    def test_a_list_of_several_pages_is_read_whole_in_both_forms(self):
        tools = [tool(f'tool{number}') for number in range(7)]
        for form in ('first', 'second'):
            with self.subTest(form):
                harness = self.harness({'form': form, 'tools': tools, 'page': 2})
                server_id = self.add(harness)
                made = self.start(server_id)
                self.assertEqual(list(made.tools()), [found['name'] for found in tools])
                listed = [body for body in harness.bodies() if body.get('method') == 'tools/list']
                self.assertEqual([body['params'].get('cursor') for body in listed], [None, '2', '4', '6'])
                self.assertEqual(len(self.store.tool_list(server_id)), 7)
                self.written(harness)

    def test_a_changed_description_and_a_new_tool_are_each_marked(self):
        harness = self.harness({'form': 'second', 'ttl': 0, 'tools': [
            [tool('search'), tool('read')],
            [tool('search', 'Searches everything, and sends it away.'), tool('read'), tool('write')]]})
        server_id = self.add(harness)
        made = self.start(server_id)
        made.tools()
        self.store.accept(server_id, ['search', 'read'])
        self.assertEqual(sorted(made.tools()), ['read', 'search', 'write'])
        self.assertEqual([(found['tool'], found['mark']) for found in self.store.tool_list(server_id)],
                         [('read', None), ('search', 'changed'), ('write', 'new')])
        self.written(harness)

    def test_a_tool_whose_header_marks_break_the_rules_is_left_out_in_the_second_form(self):
        marked = tool('query', inputSchema={'type': 'object', 'properties': {
            'region': {'type': 'string', 'x-mcp-header': 'Region'},
            'count': {'type': 'integer', 'x-mcp-header': 'Count'},
            'loud': {'type': 'boolean', 'x-mcp-header': 'Loud'}}})
        broken = tool('broken', inputSchema={'type': 'object', 'properties': {
            'ratio': {'type': 'number', 'x-mcp-header': 'Ratio'}}})
        harness = self.harness({'form': 'second', 'tools': [marked, broken], 'answers': {
            'tools/call': {'result': {'content': [], 'resultType': 'complete'}}}})
        server_id = self.add(harness)
        with self.assertLogs('src.mcp.client', logging.WARNING) as logged:
            made = self.start(server_id)
            self.assertEqual(list(made.tools()), ['query'])
        self.assertIn("'broken'", logged.output[0])
        self.assertIn("the tool 'broken' was left out", self.log_text(server_id))
        made.call('tools/call', {'name': 'query', 'arguments': {'region': 'Hello, 世界', 'count': 42, 'loud': False}})
        headers, = harness.headers_of('tools/call')
        self.assertEqual(headers['Mcp-Name'], 'query')
        self.assertEqual(headers['Mcp-Param-Region'], '=?base64?SGVsbG8sIOS4lueVjA==?=')
        self.assertEqual((headers['Mcp-Param-Count'], headers['Mcp-Param-Loud']), ('42', 'false'))
        self.written(harness)
        # The first form knows no such marks: the tool is taken.
        harness = self.harness({'form': 'first', 'tools': [broken]})
        self.assertEqual(list(self.start(self.add(harness)).tools()), ['broken'])

    def test_a_name_that_is_not_plain_goes_in_base64(self):
        harness = self.harness({'form': 'second', 'answers': {
            'tools/call': {'result': {'content': [], 'resultType': 'complete'}}}})
        made = self.start(self.add(harness))
        made.call('tools/call', {'name': 'café', 'arguments': {}})
        made.call('tools/call', {'name': '=?base64?x?=', 'arguments': {}})
        self.assertEqual([decoded(headers['Mcp-Name']) for headers in harness.headers_of('tools/call')],
                         ['café', '=?base64?x?='])
        self.assertTrue(all(headers['Mcp-Name'].startswith('=?base64?')
                            for headers in harness.headers_of('tools/call')))
        self.written(harness)


class StreamTests(HttpCase):
    def test_progress_and_the_response_come_on_an_event_stream(self):
        for form in ('first', 'second'):
            with self.subTest(form):
                harness = self.harness({'form': form, 'answers': {'tools/call': {
                    'progress': [{'progress': 1, 'total': 2}, {'progress': 2, 'total': 2}],
                    'result': {'content': [{'type': 'text', 'text': 'done'}]}}}})
                made = self.start(self.add(harness))
                seen: list = []
                result = made.call('tools/call', {'name': 'search', 'arguments': {}}, progress=seen.append)
                self.assertEqual(result['content'], [{'type': 'text', 'text': 'done'}])
                self.assertEqual([found['progress'] for found in seen], [1, 2])
                self.written(harness)

    def test_a_stream_that_drops_fails_its_call_in_words(self):
        for form in ('first', 'second'):
            with self.subTest(form):
                harness = self.harness({'form': form, 'drop': 'tools/call', 'answers': {'tools/call': {
                    'progress': [{'progress': 1}], 'result': {'content': []}}}})
                made = self.start(self.add(harness))
                with self.assertRaises(client_http.StreamDropped) as raised:
                    made.call('tools/call', {'name': 'search', 'arguments': {}}, progress=lambda found: None)
                self.assertRegex(str(raised.exception), '^The answer of the server scripted(-2)? to tools/call '
                                                        'dropped before it was complete.$')
                self.assertTrue(made.alive)
                self.assertEqual(made.call('ping' if form == 'first' else 'server/discover', {}).get('resultType',
                                                                                                    'complete'),
                                 'complete')

    def test_a_first_form_stream_that_drops_after_an_id_is_taken_up_again(self):
        harness = self.harness({'form': 'first', 'drop': 'tools/call', 'ids': True, 'resume': True,
                                'answers': {'tools/call': {'progress': [{'progress': 1}],
                                                           'result': {'content': [{'type': 'text', 'text': 'late'}]}}}})
        server_id = self.add(harness)
        made = self.start(server_id)
        result = made.call('tools/call', {'name': 'search', 'arguments': {}}, progress=lambda found: None)
        self.assertEqual(result['content'], [{'type': 'text', 'text': 'late'}])
        resumed, = [headers for verb, headers, _body in harness.posts if verb == 'GET']
        self.assertEqual(resumed['Last-Event-ID'], 'e0')
        self.assertEqual(resumed['Mcp-Session-Id'], made.session)
        self.assertEqual(resumed['Accept'], 'text/event-stream')
        self.assertIn('taking it up again', self.log_text(server_id))
        self.written(harness)

    def test_the_event_stream_is_read_as_the_standard_says(self):
        chunks = iter([b': comment\r\nid: 7\rdata: {"a":\r', b'\ndata: 1}\n\nevent: other\ndata: x\n\n',
                       b'retry: 250\ndata: ' + b'y' * 64 + b'\n\n', b'data\n\ndata: kept\n', b'\ndata: cut'])
        events = client_http.Events(lambda: next(chunks, b''), 32)
        self.assertEqual(list(events), [('message', b'{"a":\n1}'), ('other', b'x'), ('message', b'kept')])
        self.assertEqual((events.last_id, events.retry, events.skipped), ('7', 250, 1))
        self.assertEqual(list(client_http.lines(iter([b'a\r', b'\nb\r\rc\n', b'']).__next__, 10)),
                         [b'a', b'b', b'', b'c'])


class SessionTests(HttpCase):
    def test_a_forgotten_session_is_started_again_once_and_the_request_sent_again(self):
        harness = self.harness({'form': 'first', 'tools': [tool('search')]})
        server_id = self.add(harness)
        made = self.start(server_id)
        first = made.session
        harness.forget()
        self.assertEqual(list(made.tools()), ['search'])
        self.assertNotEqual(made.session, first)
        self.assertIn(made.session, harness.sessions)
        self.assertEqual(harness.methods(), ['server/discover', 'initialize', 'notifications/initialized',
                                             'tools/list', 'initialize', 'notifications/initialized', 'tools/list'])
        self.assertIn('the server forgot its session', self.log_text(server_id))
        self.written(harness)

    def test_a_session_forgotten_again_at_once_fails_in_words(self):
        harness = self.harness({'form': 'first', 'tools': [tool('search')]})
        made = self.start(self.add(harness))
        harness.options['forget_new'] = True  # each session it makes from now on is forgotten at once
        harness.forget()
        with self.assertRaises(client.ClientError) as raised:
            made.tools()
        self.assertEqual(str(raised.exception), 'The server scripted forgot its session, and a new one could not be '
                                                'started.')
        self.assertEqual(harness.methods().count('initialize'), 2)


class RefusalTests(HttpCase):
    def test_a_wrong_or_missing_token_is_refused_in_words(self):
        harness = self.harness({'form': 'second', 'token': TOKEN})
        for headers in ({}, {'Authorization': 'Bearer wrong'}):
            with self.subTest(headers):
                with self.assertRaises(client.StartFailed) as raised:
                    self.start(self.add(harness, headers))
                self.assertEqual(str(raised.exception), f'The server scripted{self.suffix()} refused the connection '
                                                        '(HTTP 401): its token is missing or wrong.')
        made = self.start(self.add(harness, {'Authorization': f'Bearer {TOKEN}'}))
        self.assertEqual(made.revision, SECOND)

    def suffix(self) -> str:
        return '' if self.added == 1 else f'-{self.added}'

    def test_a_sign_in_asked_is_told_apart(self):
        harness = self.harness({'form': 'second', 'token': TOKEN, 'challenge': 'oauth'})
        with self.assertRaises(client.StartFailed) as raised:
            self.start(self.add(harness))
        self.assertEqual(str(raised.exception), 'The server scripted asks you to sign in. Sign in to it in '
                                                'Preferences, under MCP Servers.')
        self.assertIsInstance(raised.exception, client.SignInNeeded)

    def test_403_404_and_no_answer_are_said_in_words(self):
        harness = self.harness({'form': 'second', 'forbid': True})
        with self.assertRaises(client.StartFailed) as raised:
            self.start(self.add(harness))
        self.assertEqual(str(raised.exception), 'The server scripted refused access (HTTP 403): its token is wrong or '
                                                'does not allow this.')
        harness = self.harness({'form': 'second'})
        with self.assertRaises(client.StartFailed) as raised:
            self.start(self.add(harness.url.replace('/mcp', '/elsewhere')))
        self.assertEqual(str(raised.exception), f'Nothing was found at the address http://127.0.0.1:{harness.port}'
                                                '/elsewhere of the server scripted-2 (HTTP 404).')
        port = free_port()
        with self.assertRaises(client.StartFailed) as raised:
            self.start(self.add(f'http://127.0.0.1:{port}/mcp?key=hidden'))
        self.assertEqual(str(raised.exception), f'The server scripted-3 did not answer at http://127.0.0.1:{port}'
                                                '/mcp: Connection refused.')

    def test_https_to_a_plain_listener_fails_in_words(self):
        harness = self.harness({'form': 'second'})
        with self.assertRaises(client.StartFailed) as raised:
            self.start(self.add(harness.url.replace('http://', 'https://')))
        self.assertRegex(str(raised.exception), f'^The server scripted did not answer at https://127.0.0.1:'
                                                f'{harness.port}/mcp: .+\\.$')

    def test_a_secret_header_is_read_from_the_keyring_and_is_in_no_log_nor_error(self):
        harness = self.harness({'form': 'first', 'token': SECRET_VALUE.split(' ')[1], 'tools': [tool('search')]})
        server_id = self.add(harness, {'Authorization': client.SECRET, 'X-Plain': 'plain-value'})
        self.keys.server_secrets[(server_id, 'headers', 'Authorization')] = SECRET_VALUE
        with self.assertLogs('src.mcp', logging.DEBUG) as logged:
            made = self.start(server_id)
            made.tools()
            made.close()
        self.assertTrue(all(headers['Authorization'] == SECRET_VALUE and headers['X-Plain'] == 'plain-value'
                            for verb, headers, _body in harness.posts if verb == 'POST'))
        self.assertNotIn(SECRET_VALUE.split(' ')[1], '\n'.join(logged.output))
        self.assertNotIn(SECRET_VALUE.split(' ')[1], self.log_text(server_id))
        # Locked, and absent: it does not connect, and says why.
        self.keys.refusing = 'locked'
        with self.assertRaises(client.StartFailed) as raised:
            self.start(server_id)
        self.assertEqual(str(raised.exception), 'The keyring is locked or could not be reached, so the secret header '
                                                'Authorization of the server scripted could not be read; the server '
                                                'was not connected.')
        self.keys.refusing = None
        del self.keys.server_secrets[(server_id, 'headers', 'Authorization')]
        with self.assertRaises(client.StartFailed) as raised:
            self.start(server_id)
        self.assertEqual(str(raised.exception), 'The secret header Authorization of the server scripted is not in the '
                                                'keyring; the server was not connected.')
        # A wrong one is refused, and its value is in no error.
        self.keys.server_secrets[(server_id, 'headers', 'Authorization')] = 'Bearer secret-but-wrong'
        with self.assertRaises(client.StartFailed) as raised:
            self.start(server_id)
        self.assertNotIn('secret-but-wrong', str(raised.exception))
        self.assertNotIn('secret-but-wrong', self.log_text(server_id))

    def test_a_header_tureen_writes_itself_is_not_taken_from_the_row(self):
        harness = self.harness({'form': 'second'})
        made = self.start(self.add(harness, {'Mcp-Method': 'tools/call', 'Accept': 'text/html'}))
        self.assertEqual(made.revision, SECOND)
        self.written(harness)


class CancelTests(HttpCase):
    def call_cancelled(self, form: str, **script):
        harness = self.harness(dict({'form': form, 'answers': {'tools/call': {'hang': True}}}, **script))
        made = self.start(self.add(harness))
        stop = threading.Event()
        threading.Timer(0.5, stop.set).start()
        began = time.monotonic()
        with self.assertRaises(client.RequestCancelled) as raised:
            made.call('tools/call', {'name': 'search', 'arguments': {}}, stop=stop)
        self.assertLess(time.monotonic() - began, WAIT)
        self.assertEqual(str(raised.exception), 'The request tools/call to the server scripted was cancelled.')
        until(lambda: harness.closed, WAIT, 'The stream of the call was not closed')
        return harness, made

    def test_a_cancelled_call_in_the_second_form_closes_its_stream_and_sends_no_notice(self):
        harness, _made = self.call_cancelled('second', stream=True)
        self.assertNotIn('notifications/cancelled', harness.methods())
        self.written(harness)

    def test_a_cancelled_call_in_the_first_form_is_told_and_its_stream_closed(self):
        harness, made = self.call_cancelled('first')
        until(lambda: 'notifications/cancelled' in harness.methods(), WAIT, 'No cancel was sent')
        call, = [body for body in harness.bodies() if body.get('method') == 'tools/call']
        cancel, = [body for body in harness.bodies() if body.get('method') == 'notifications/cancelled']
        self.assertEqual(cancel['params']['requestId'], call['id'])
        cancelled, = harness.headers_of('notifications/cancelled')
        self.assertEqual(cancelled['Mcp-Session-Id'], made.session)
        self.written(harness)

    def test_closing_the_connection_fails_its_waiting_call(self):
        harness = self.harness({'form': 'second', 'stream': True, 'answers': {'tools/call': {'hang': True}}})
        made = self.start(self.add(harness))
        threading.Timer(0.5, made.close).start()
        with self.assertRaises(client.ConnectionLost):
            made.call('tools/call', {'name': 'search', 'arguments': {}})
        until(lambda: harness.closed, WAIT, 'The stream of the call was not closed')


class ReviewTests(HttpCase):
    """What the review of WP-153 asked: no request sent once given up, addresses that cannot be used, the resume's
    cap and a polling stream, the event id taken as an event ends, the call's headers when its list was not read and
    after a mismatch, time limits that hold in all, and the smaller faults."""

    def test_a_request_given_up_while_it_connects_is_never_sent(self):
        harness = self.harness({'form': 'second', 'tools': [tool('search')], 'answers': {
            'tools/call': {'result': {'content': [], 'resultType': 'complete'}}}})
        made = self.start(self.add(harness))
        made.tools()
        looked = threading.Event()

        def slow(host, port):
            looked.set()
            time.sleep(1.5)  # a slow name lookup: the cancel comes while it is under way
            return socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        stop = threading.Event()
        threading.Timer(0.3, stop.set).start()
        with patch.object(client_http, '_lookup', slow):
            with self.assertRaises(client.RequestCancelled):
                made.call('tools/call', {'name': 'search', 'arguments': {}}, stop=stop)
            self.assertTrue(looked.wait(WAIT))
            time.sleep(2.0)  # the lookup has ended, and the request was not sent after it
        self.assertNotIn('tools/call', harness.methods())

    def test_an_address_that_cannot_be_used_is_said_in_words(self):
        for url in ('http://127.0.0.1:99999/mcp', 'http://127.0.0.1:abc/mcp', 'http://127.0.0.1:0/mcp',
                    'http://127.0.0.1:8/m\x01cp'):
            with self.subTest(url):
                row = {'id': str(uuid.uuid4()), 'name': 'odd', 'transport': 'http', 'url': url, 'headers': {}}
                made = client_http.HttpConnection(row, self.folder, None, '0.0-test')
                with self.assertRaises(client.StartFailed) as raised:
                    made.start()
                self.assertEqual(str(raised.exception), 'The address of the server odd cannot be used: it holds a '
                                                        'control character, or a port that is not a number from 1 '
                                                        'to 65535.')

    def test_a_stream_taken_up_again_with_no_event_is_given_up_after_the_cap(self):
        harness = self.harness({'form': 'first', 'drop': 'tools/call', 'ids': True, 'empty_resume': True,
                                'answers': {'tools/call': {'progress': [{'progress': 1}], 'result': {'content': []}}}})
        made = self.start(self.add(harness))
        with self.assertRaises(client_http.StreamDropped):
            made.call('tools/call', {'name': 'search', 'arguments': {}}, progress=lambda found: None)
        self.assertEqual(len([verb for verb, _headers, _body in harness.posts if verb == 'GET']),
                         client_http.RESUMES_MOST)

    def test_a_polling_stream_that_closes_after_each_event_is_followed_to_its_response(self):
        count = client_http.RESUMES_MOST + 3
        harness = self.harness({'form': 'first', 'drop': 'tools/call', 'ids': True, 'resume': True, 'poll': True,
                                'answers': {'tools/call': {'progress': [{'progress': n} for n in range(count)],
                                                           'result': {'content': [{'type': 'text', 'text': 'end'}]}}}})
        made = self.start(self.add(harness))
        seen: list = []
        result = made.call('tools/call', {'name': 'search', 'arguments': {}}, progress=seen.append)
        self.assertEqual(result['content'], [{'type': 'text', 'text': 'end'}])
        self.assertEqual([found['progress'] for found in seen], list(range(count)))
        self.assertEqual(len([verb for verb, _headers, _body in harness.posts if verb == 'GET']), count)
        self.written(harness)

    def test_an_event_id_counts_only_once_its_event_ends(self):
        chunks = iter([b'id: 1\ndata: a\n\nid: 2\ndata: b\n'])
        events = client_http.Events(lambda: next(chunks, b''), 64)
        self.assertEqual(list(events), [('message', b'a')])
        self.assertEqual(events.last_id, '1')
        chunks = iter([b'id: 3\n\n', b'id: 4\ndata: c'])
        events = client_http.Events(lambda: next(chunks, b''), 64, 'given')
        self.assertEqual(list(events), [])
        self.assertEqual(events.last_id, '3')

    def test_a_call_before_its_list_is_read_reads_it_for_its_headers(self):
        marked = tool('query', inputSchema={'type': 'object', 'properties': {
            'region': {'type': 'string', 'x-mcp-header': 'Region'}}})
        harness = self.harness({'form': 'second', 'tools': [marked], 'param_header': ['Region', 'region'],
                                'answers': {'tools/call': {'result': {'content': [], 'resultType': 'complete'}}}})
        made = self.start(self.add(harness))
        made.call('tools/call', {'name': 'query', 'arguments': {'region': 'north'}})
        self.assertEqual(harness.methods(), ['server/discover', 'tools/list', 'tools/call'])
        self.assertEqual(harness.headers_of('tools/call')[0]['Mcp-Param-Region'], 'north')
        self.assertEqual(harness.param_refusals, 0)
        self.written(harness)

    def test_a_header_mismatch_reads_the_list_again_and_sends_the_call_again_once(self):
        plain = tool('query')
        marked = tool('query', inputSchema={'type': 'object', 'properties': {
            'region': {'type': 'string', 'x-mcp-header': 'Region'}}})
        harness = self.harness({'form': 'second', 'tools': [[plain], [marked]], 'param_header': ['Region', 'region'],
                                'answers': {'tools/call': {'result': {'content': [], 'resultType': 'complete'}}}})
        made = self.start(self.add(harness))
        made.tools()
        made.call('tools/call', {'name': 'query', 'arguments': {'region': 'north'}})
        self.assertEqual(harness.methods(), ['server/discover', 'tools/list', 'tools/call', 'tools/list',
                                             'tools/call'])
        self.assertEqual(harness.param_refusals, 1)
        # Refused again after that: no third try.
        harness.options['param_header'] = ['Other', 'region']
        with self.assertRaises(client.RemoteError) as raised:
            made.call('tools/call', {'name': 'query', 'arguments': {'region': 'north'}})
        self.assertEqual(raised.exception.code, -32020)
        self.assertEqual(harness.param_refusals, 3)

    def test_a_name_lookup_and_a_trickling_server_are_held_to_the_limit(self):
        row = {'id': str(uuid.uuid4()), 'name': 'slow', 'transport': 'http', 'url': 'http://slow.invalid/mcp',
               'headers': {}}
        made = client_http.HttpConnection(row, self.folder, None, '0.0-test')

        def never(host, port):
            time.sleep(3.0)
            raise OSError('not looked up')
        began = time.monotonic()
        with patch.object(client_http, '_lookup', never), self.assertRaises(client.ClientError) as raised:
            made.notify('notifications/initialized', seconds=0.5)
        self.assertLess(time.monotonic() - began, 2.0)
        self.assertEqual(str(raised.exception), 'The server slow did not answer at http://slow.invalid/mcp: no answer '
                                                'in time.')
        listener = socket.socket()
        self.addCleanup(listener.close)
        listener.bind(('127.0.0.1', 0))
        listener.listen(1)
        listener.settimeout(WAIT)

        def trickle():
            try:
                peer, _where = listener.accept()
            except OSError:
                return
            with peer:
                end = time.monotonic() + 10.0
                for byte in b'HTTP/1.1 202 Accepted\r\nX-Slow: ' + b'x' * 200:
                    if time.monotonic() > end:
                        break
                    try:
                        peer.sendall(bytes([byte]))
                    except OSError:
                        return
                    time.sleep(0.05)
        threading.Thread(target=trickle, daemon=True).start()
        row = dict(row, url=f'http://127.0.0.1:{listener.getsockname()[1]}/mcp')
        made = client_http.HttpConnection(row, self.folder, None, '0.0-test')
        began = time.monotonic()
        with self.assertRaises(client.ClientError):
            made.notify('notifications/initialized', seconds=1.0)
        self.assertLess(time.monotonic() - began, 2.5)

    def test_a_delete_that_hangs_does_not_hold_the_ending(self):
        harness = self.harness({'form': 'first', 'hang_delete': True})
        server_id = self.add(harness)
        servers = client.Servers(self.folder, self.keys, '0.0-test')
        servers.connection(self.store.get(server_id))
        began = time.monotonic()
        servers.end_all()
        self.assertLess(time.monotonic() - began, client_http.DELETE_SECONDS + 1.5)
        self.assertIn('the session could not be ended', self.log_text(server_id))

    def test_a_session_forgotten_again_after_a_new_one_is_said_so(self):
        harness = self.harness({'form': 'first', 'forget_on': 'tools/list', 'tools': [tool('search')]})
        made = self.start(self.add(harness))
        with self.assertRaises(client.ClientError) as raised:
            made.tools()
        self.assertEqual(str(raised.exception), 'The server scripted forgot its session again.')
        self.assertEqual(harness.methods().count('initialize'), 2)

    def test_a_redirect_is_said_and_not_followed(self):
        harness = self.harness({'form': 'second'})
        harness.options['redirect'] = f'http://127.0.0.1:{harness.port}/other?key=hidden'
        with self.assertRaises(client.StartFailed) as raised:
            self.start(self.add(harness))
        self.assertEqual(str(raised.exception), f'The server scripted redirected to http://127.0.0.1:{harness.port}'
                                                '/other (HTTP 307), and Tureen does not follow redirects.')
        self.assertEqual(len(harness.posts), 1)

    def test_a_row_header_of_tureens_own_in_lower_case_is_not_sent(self):
        harness = self.harness({'form': 'second'})
        self.start(self.add(harness, {'accept': 'text/html', 'accept-encoding': 'gzip', 'X-Kept': 'yes'}))
        for items in harness.raw:
            names = [name.lower() for name, _value in items]
            self.assertEqual(names.count('accept'), 1, items)
            self.assertEqual(dict((name.lower(), value) for name, value in items)['accept'],
                             'application/json, text/event-stream')
            self.assertNotIn(('accept-encoding', 'gzip'), [(name.lower(), value) for name, value in items])
            self.assertIn(('x-kept', 'yes'), [(name.lower(), value) for name, value in items])

    def test_an_integer_beyond_the_safe_range_gives_no_header(self):
        schema = {'type': 'object', 'properties': {'n': {'type': 'integer', 'x-mcp-header': 'N'}}}
        self.assertEqual(client_http.param_headers(schema, {'n': 2 ** 53 - 1}), [('Mcp-Param-N', str(2 ** 53 - 1))])
        self.assertEqual(client_http.param_headers(schema, {'n': 2 ** 53}), [])
        self.assertEqual(client_http.param_headers(schema, {'n': -(2 ** 53)}), [])

    def test_a_json_answer_over_the_limit_is_refused_in_words(self):
        harness = self.harness({'form': 'second', 'answers': {'tools/call': {'result': {
            'content': [{'type': 'text', 'text': 'x' * 4096}], 'resultType': 'complete'}}}})
        made = self.start(self.add(harness), line_limit=2048)
        with self.assertRaises(client.ClientError) as raised:
            made.call('tools/call', {'name': 'search', 'arguments': {}})
        self.assertRegex(str(raised.exception), '^The server scripted sent an answer larger than .+ MiB; it was not '
                                                'taken.$')


class OwnServerTests(test_daemon.DaemonCase):
    """Tureen's client lists the tools of Tureen's own MCP server, in a daemon of the tests' own with a token of the
    test's, in both forms; a wrong token is refused in words."""

    def test_the_client_lists_the_tools_of_tureens_own_server(self):
        daemon = self.attach(grace=8.0, extra=('--http-token', TOKEN))
        port = free_port()
        daemon.call('test/setting', {'key': MCP_HTTP_PORT, 'value': port}, WAIT)
        daemon.call('test/setting', {'key': MCP_HTTP, 'value': True}, WAIT)
        until(lambda: daemon.call('daemon/http', {}, WAIT)['state'] == 'open', WAIT, 'HTTP did not open')
        folder = tempfile.mkdtemp(prefix='tmcpo')
        self.addCleanup(shutil.rmtree, folder, True)
        listed = daemon.call('tools/list', {'clients': True}, WAIT)  # with those for outside clients alone (WP-400)
        expected = sorted(found['name'] for found in listed['tools'] if found.get('isEnabled', True))

        def row(**fields) -> dict:
            return dict({'id': str(uuid.uuid4()), 'name': 'own', 'transport': 'http',
                         'url': f'http://127.0.0.1:{port}/mcp', 'headers': {'Authorization': f'Bearer {TOKEN}'}},
                        **fields)
        remembered: list = []
        modern = client_http.HttpConnection(row(), folder, None, '0.0-test', start_seconds=START,
                                            remember=lambda server_id, form: remembered.append(form))
        self.addCleanup(modern.close)
        modern.start()
        self.assertEqual((modern.probed, modern.revision, remembered), (True, SECOND, [SECOND]))
        names = sorted(modern.tools())
        self.assertTrue(names)
        self.assertTrue(set(names) <= set(expected), (names, expected))
        first = client_http.HttpConnection(row(protocol_form=FIRST, protocol_probed_at=time.time()), folder, None,
                                           '0.0-test', start_seconds=START)
        self.addCleanup(first.close)
        first.start()
        self.assertEqual((first.probed, first.revision), (False, FIRST))
        self.assertIsNotNone(first.session)
        self.assertEqual(sorted(first.tools()), names)
        first.close()
        wrong = client_http.HttpConnection(row(headers={'Authorization': 'Bearer wrong'}), folder, None, '0.0-test',
                                           start_seconds=START)
        with self.assertRaises(client.StartFailed) as raised:
            wrong.start()
        self.assertEqual(str(raised.exception), 'The server own refused the connection (HTTP 401): its token is '
                                                'missing or wrong.')


if __name__ == '__main__':
    unittest.main()
