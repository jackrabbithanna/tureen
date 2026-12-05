"""MCP over HTTP in the daemon (step 5's WP-139): the listener of `src.mcp.http` on 127.0.0.1, on a port the test
chose (0, the system's pick, or a free one found first; never 7750), with a token the test gives.

The exchanges `test_mcp_server` holds for a line run again here over HTTP, in both forms, by the same cases with an
HTTP client (`mcp_client.HttpMcpClient`, `Http`): every message the server writes is checked against its revision's
schema as it is read. Beside them: each check refused with its own status, the two forms' headers, streams (progress,
a call cancelled by closing its request, the first form's question and its answer by POST), sessions and DELETE, the
listener's close, and its life in the daemon (`Door`, and a real daemon: open while a client is attached, never with no
token, off with its port in use). The token (WP-140): made as HTTP is switched on, kept in a keyring kept in memory
(`host_kit.MemoryKeys`; no test reaches the desktop's), the window's alone to see or renew, a new one refusing the old
on the next request, none with the keyring locked or absent, and in no log line nor command line. No request leaves
the machine: every connection is to 127.0.0.1."""
import http.client
import json
import logging
import socket
import time
import unittest
from unittest.mock import patch

import mcp_schema
import test_daemon
from host_kit import MemoryKeys
import test_mcp_server as lines
from engine_kind import WAIT, until
from src.credentials import CredentialError
from mcp_client import FIRST, SECOND, HttpMcpClient, header_value
from src.engine import attach as attaching
from src.engine import own
from src.engine.errors import EngineError
from src.engine import records as rec
from src.mcp import http as mcp_http, jsonrpc
from src.mcp.http_token import HttpToken
from src.settings_registry import DEFAULT_HTTP_PORT, MCP_HTTP, MCP_HTTP_PORT
from test_tool_run import NETWORK_CALL

TOKEN = 'a-token-of-the-tests-own'
ACCEPT = 'application/json, text/event-stream'


def tearDownModule():
    test_daemon.tearDownModule()  # the daemons this module started, and their folders


def free_port() -> int:
    """A port of 127.0.0.1 nobody listens on now."""
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        return probe.getsockname()[1]


def refused_at_connect(port: int) -> bool:
    try:
        socket.create_connection(('127.0.0.1', port), timeout=WAIT).close()
    except ConnectionRefusedError:
        return True
    except ConnectionResetError:
        return False  # the listener is closing as we connect: look again
    return False


class Http:
    """A case of `test_mcp_server` over HTTP: the same engine and service served by a `Listener` on a port the
    system picks, its clients HTTP ones. An HTTP request is never marked (its peer is not looked at)."""

    def setUp(self):
        super().setUp()
        self.listener = mcp_http.Listener(self.service, lambda: TOKEN, 0).start()
        self.addCleanup(self.listener.stop)

    def client(self, marked=False, initialize=True, name='scripted') -> HttpMcpClient:
        if marked:
            self.skipTest('An HTTP request is never marked: its peer is not looked at')
        made = HttpMcpClient(self.listener.port, TOKEN, self.FORM, name=name)
        self.addCleanup(made.close)
        if initialize and not self.modern:
            made.initialize(name=name)
        return made


# The exchanges of a line, over HTTP: each class of `test_mcp_server` that both forms share, and the second form's own.
class HttpListTests(Http, lines.ListTests): pass  # noqa: E701
class HttpCallTests(Http, lines.CallTests): pass  # noqa: E701
class HttpEndingTests(Http, lines.EndingTests): pass  # noqa: E701
class HttpCardTests(Http, lines.CardTests): pass  # noqa: E701
class HttpElicitationTests(Http, lines.ElicitationTests): pass  # noqa: E701
class HttpFirstFormElicitationTests(Http, lines.FirstFormElicitationTests): pass  # noqa: E701
class HttpCancelTests(Http, lines.CancelTests): pass  # noqa: E701
class HttpProgressTests(Http, lines.ProgressTests): pass  # noqa: E701
class HttpTogetherTests(Http, lines.TogetherTests): pass  # noqa: E701
class HttpSessionTests(Http, lines.SessionTests): pass  # noqa: E701
class HttpLimitTests(Http, lines.LimitTests): pass  # noqa: E701
class HttpImageTests(Http, lines.ImageTests): pass  # noqa: E701
class HttpResourceTests(Http, lines.ResourceTests): pass  # noqa: E701
class HttpFirstFormResourceTests(Http, lines.FirstFormResourceTests): pass  # noqa: E701
class HttpSecondFormListTests(Http, lines.SecondFormListTests): pass  # noqa: E701
class HttpSecondFormCallTests(Http, lines.SecondFormCallTests): pass  # noqa: E701
class HttpSecondFormEndingTests(Http, lines.SecondFormEndingTests): pass  # noqa: E701
class HttpSecondFormCardTests(Http, lines.SecondFormCardTests): pass  # noqa: E701
class HttpSecondFormElicitationTests(Http, lines.SecondFormElicitationTests): pass  # noqa: E701
class HttpSecondFormStateTests(Http, lines.SecondFormStateTests): pass  # noqa: E701
class HttpSecondFormCancelTests(Http, lines.SecondFormCancelTests): pass  # noqa: E701
class HttpSecondFormProgressTests(Http, lines.SecondFormProgressTests): pass  # noqa: E701


class HttpSecondFormTogetherTests(Http, lines.SecondFormTogetherTests):
    def test_an_id_in_use_by_a_call_running_is_refused(self):
        self.skipTest('In the second form over HTTP an id is its own request\'s: no two requests share a connection')


class HttpSecondFormSessionTests(Http, lines.SecondFormSessionTests): pass  # noqa: E701
class HttpSecondFormLimitTests(Http, lines.SecondFormLimitTests): pass  # noqa: E701
class HttpSecondFormImageTests(Http, lines.SecondFormImageTests): pass  # noqa: E701
class HttpSecondFormResourceTests(Http, lines.SecondFormResourceTests): pass  # noqa: E701
class HttpNamedSessionTests(Http, lines.NamedSessionTests): pass  # noqa: E701


class HttpCase(Http, lines.McpCase):
    """Requests made by hand, to see what the HTTP side answers: its status, its headers and its body."""

    def headers(self, **given) -> dict:
        """A request's headers, those of a first-form request after `initialize` with no session; `given` replaces
        or (None) leaves out each."""
        made = {'Host': f'127.0.0.1:{self.listener.port}', 'Content-Type': 'application/json', 'Accept': ACCEPT,
                'Authorization': f'Bearer {TOKEN}'}
        for name, value in given.items():
            name = name.replace('_', '-')
            if value is None:
                made.pop(name, None)
            else:
                made[name] = value
        return made

    def exchange(self, method='POST', body=b'', headers=None, path=mcp_http.PATH) -> tuple:
        """(status, headers, the body read whole) of one request on a connection of its own."""
        connection = http.client.HTTPConnection('127.0.0.1', self.listener.port, timeout=WAIT)
        try:
            connection.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
            for name, value in (self.headers() if headers is None else headers).items():
                connection.putheader(name, value)
            connection.putheader('Content-Length', str(len(body)))
            connection.endheaders(body)
            response = connection.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            connection.close()

    def initialize(self, version=FIRST, capabilities=None) -> str:
        """A first-form session opened by hand: its id."""
        body = json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {
            'protocolVersion': version, 'capabilities': capabilities or {},
            'clientInfo': {'name': 'by hand', 'version': '1'}}}).encode()
        status, headers, answered = self.exchange(body=body)
        self.assertEqual(status, 200)
        mcp_schema.check_answer(json.loads(answered), 'initialize')
        return headers['Mcp-Session-Id']

    def error_of(self, answered: bytes, revision=FIRST) -> dict:
        found = json.loads(answered)
        mcp_schema.check_answer(found, None, revision)
        return found


PING = json.dumps({'jsonrpc': '2.0', 'id': 5, 'method': 'ping'}).encode()


class CheckTests(HttpCase):
    """Each check refuses with a status of its own before anything is taken, and says why in a JSON-RPC error with no
    id; no response ever carries a cross-origin header."""

    def assertRefused(self, found: tuple, status: int, words: str):
        got, headers, answered = found
        self.assertEqual(got, status, answered)
        self.assertFalse([name for name in headers if name.lower().startswith('access-control-')])
        error = self.error_of(answered)
        self.assertNotIn('id', error)
        self.assertIn(words, error['error']['message'])
        return headers

    def test_no_token_and_a_wrong_one_are_401(self):
        session = self.initialize()
        for authorization in (None, 'Bearer', f'Bearer {TOKEN}x', f'Bearer {TOKEN[:-1]}', f'Basic {TOKEN}', TOKEN,
                              f'Bearer {TOKEN.upper()}'):
            with self.subTest(authorization=authorization):
                headers = self.assertRefused(
                    self.exchange(body=PING, headers=self.headers(Authorization=authorization, Mcp_Session_Id=session)),
                    401, 'Unauthorized')
                self.assertEqual(headers['WWW-Authenticate'], 'Bearer')
        # The scheme is read whatever its case.
        status, _headers, answered = self.exchange(body=PING, headers=self.headers(
            Authorization=f'bearer {TOKEN}', Mcp_Session_Id=session))
        self.assertEqual((status, json.loads(answered)['result']), (200, {}))

    def test_a_wrong_token_and_one_a_character_short_are_refused_alike(self):
        session = self.initialize()
        found = []
        for given in (TOKEN[:-1], TOKEN[:-1] + chr(ord(TOKEN[-1]) + 1), 'z' * len(TOKEN), TOKEN + TOKEN):
            status, headers, answered = self.exchange(body=PING, headers=self.headers(
                Authorization=f'Bearer {given}', Mcp_Session_Id=session))
            headers.pop('Date', None)
            found.append((status, headers, answered))
        self.assertEqual(found[0][0], 401)
        for other in found[1:]:
            self.assertEqual(other, found[0])

    def test_with_no_token_held_nothing_passes(self):
        with patch.object(self.listener, 'token', lambda: None):
            self.assertRefused(self.exchange(body=PING), 401, 'Unauthorized')
            self.assertRefused(self.exchange(body=PING, headers=self.headers(Authorization='Bearer ')), 401,
                               'Unauthorized')

    def test_a_host_that_is_not_a_loopback_name_with_this_port_is_421(self):
        port = self.listener.port
        for host in ('evil.example', f'evil.example:{port}', f'127.0.0.1:{port + 1}', '127.0.0.1', f'0.0.0.0:{port}',
                     f'127.0.0.2:{port}', f'localhost.evil.example:{port}', f'[::2]:{port}', None):
            with self.subTest(host=host):
                self.assertRefused(self.exchange(body=PING, headers=self.headers(Host=host)), 421, 'Misdirected')
        session = self.initialize()
        for host in (f'127.0.0.1:{port}', f'localhost:{port}', f'LocalHost:{port}', f'[::1]:{port}'):
            with self.subTest(host=host):
                status, _headers, answered = self.exchange(body=PING, headers=self.headers(
                    Host=host, Mcp_Session_Id=session))
                self.assertEqual((status, json.loads(answered)['result']), (200, {}))

    def test_an_origin_that_is_not_of_this_computer_is_403(self):
        session = self.initialize()
        for origin in ('http://evil.example', 'https://evil.example:443', 'null', 'http://127.0.0.1.evil.example',
                       'file://', 'http://user@localhost', 'chrome-extension://abc', 'http://localhost:notaport', ''):
            with self.subTest(origin=origin):
                self.assertRefused(self.exchange(body=PING, headers=self.headers(Origin=origin,
                                                                                  Mcp_Session_Id=session)),
                                   403, 'Forbidden')
        for origin in ('http://localhost:3000', 'http://127.0.0.1', 'https://[::1]:8443', 'http://LOCALHOST'):
            with self.subTest(origin=origin):
                status, headers, answered = self.exchange(body=PING, headers=self.headers(
                    Origin=origin, Mcp_Session_Id=session))
                self.assertEqual((status, json.loads(answered)['result']), (200, {}))
                self.assertFalse([name for name in headers if name.lower().startswith('access-control-')])

    def test_a_body_over_4_mib_is_413_and_one_of_4_mib_is_taken(self):
        self.assertEqual(mcp_http.BODY_MOST, 4 * 1024 * 1024)
        connection = http.client.HTTPConnection('127.0.0.1', self.listener.port, timeout=WAIT)
        self.addCleanup(connection.close)
        connection.putrequest('POST', mcp_http.PATH, skip_host=True, skip_accept_encoding=True)
        for name, value in self.headers().items():
            connection.putheader(name, value)
        connection.putheader('Content-Length', str(mcp_http.BODY_MOST + 1))
        connection.endheaders()  # nothing of the body is sent: the refusal comes first
        response = connection.getresponse()
        self.assertRefused((response.status, dict(response.getheaders()), response.read()), 413, 'too large')
        whole = json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {
            'protocolVersion': FIRST, 'capabilities': {}, 'clientInfo': {'name': 'big', 'version': '1'}}}).encode()
        whole += b' ' * (mcp_http.BODY_MOST - len(whole))
        status, headers, answered = self.exchange(body=whole)
        self.assertEqual((status, json.loads(answered)['result']['protocolVersion']), (200, FIRST))
        self.assertIn('Mcp-Session-Id', headers)

    def test_a_session_unknown_or_missing_and_a_revision_not_served(self):
        session = self.initialize()
        status, _headers, answered = self.exchange(body=PING, headers=self.headers(Mcp_Session_Id='not-one'))
        self.assertEqual(status, 404)
        self.assertEqual(self.error_of(answered)['id'], 5)  # a request's own id, when it could be read
        status, _headers, answered = self.exchange(body=PING)
        self.assertEqual(status, 400)
        self.assertIn('Mcp-Session-Id', self.error_of(answered)['error']['message'])
        for version in ('1900-01-01', 'latest', ''):
            with self.subTest(version=version):
                status, _headers, answered = self.exchange(body=PING, headers=self.headers(
                    Mcp_Session_Id=session, MCP_Protocol_Version=version))
                self.assertEqual(status, 400)
                error = self.error_of(answered, SECOND)  # the modern error, by its definition
                self.assertEqual(error['error']['code'], -32022)
                self.assertEqual(error['error']['data'], {'supported': [SECOND, *jsonrpc.FIRST_FORM],
                                                          'requested': version})
        # The revision `initialize` agreed passes, and none at all; another served revision is not this session's.
        for version, status in ((FIRST, 200), (None, 200), *((other, 400) for other in jsonrpc.FIRST_FORM[1:])):
            with self.subTest(version=version):
                got, _headers, answered = self.exchange(body=PING, headers=self.headers(
                    Mcp_Session_Id=session, MCP_Protocol_Version=version))
                self.assertEqual(got, status)
                if status == 200:
                    self.assertEqual(json.loads(answered)['result'], {})
                else:
                    self.assertIn(f'this session agreed {FIRST}', self.error_of(answered)['error']['message'])

    def test_what_is_not_one_message_or_not_json_is_refused(self):
        self.initialize()
        batch = b'[{"jsonrpc": "2.0", "id": 1, "method": "ping"}]'
        for body, status, code in ((batch, 400, -32600), (b'{"not": json', 400, -32700),
                                   (b'{"jsonrpc": "2.0", "id": null, "method": "ping"}', 400, -32600)):
            with self.subTest(body=body):
                got, _headers, answered = self.exchange(body=body)
                self.assertEqual(got, status)
                self.assertEqual(self.error_of(answered)['error']['code'], code)
        self.assertRefused(self.exchange(body=PING, headers=self.headers(Content_Type='text/plain')), 415,
                           'Unsupported media type')
        for accept in (None, 'application/json', 'text/event-stream', 'text/html'):
            with self.subTest(accept=accept):
                self.assertRefused(self.exchange(body=PING, headers=self.headers(Accept=accept)), 406,
                                   'Not acceptable')
        status, _headers, _answered = self.exchange(body=PING, headers=self.headers(Accept='*/*'))
        self.assertEqual(status, 400)  # accepted, and then refused for want of a session

    def test_get_and_other_methods_are_405_and_another_path_404(self):
        for method in ('GET', 'PUT', 'PATCH', 'OPTIONS'):
            with self.subTest(method=method):
                headers = self.assertRefused(self.exchange(method), 405, 'Method not allowed')
                self.assertEqual(headers['Allow'], 'POST, DELETE')
        self.assertRefused(self.exchange(body=PING, path='/'), 404, 'Not found')
        self.assertRefused(self.exchange(body=PING, path='/mcp/x'), 404, 'Not found')
        # The checks come first: with no token, a wrong path, a GET and a DELETE are unauthorized.
        self.assertRefused(self.exchange(path='/', headers=self.headers(Authorization=None)), 401, 'Unauthorized')
        self.assertRefused(self.exchange('GET', headers=self.headers(Authorization=None)), 401, 'Unauthorized')
        self.assertRefused(self.exchange('DELETE', headers=self.headers(Authorization=None, Mcp_Session_Id='none')),
                           401, 'Unauthorized')
        self.assertRefused(self.exchange('DELETE', headers=self.headers(Host='evil.example')), 421, 'Misdirected')

    def raw(self) -> socket.socket:
        sock = socket.create_connection(('127.0.0.1', self.listener.port), timeout=WAIT)
        self.addCleanup(sock.close)
        return sock

    def head(self, token=TOKEN, session=None, length=len(PING), expect=False) -> bytes:
        lines = ['POST /mcp HTTP/1.1', f'Host: 127.0.0.1:{self.listener.port}', 'Content-Type: application/json',
                 f'Accept: {ACCEPT}', f'Authorization: Bearer {token}', f'Content-Length: {length}']
        if session is not None:
            lines.append(f'Mcp-Session-Id: {session}')
        if expect:
            lines.append('Expect: 100-continue')
        return ('\r\n'.join(lines) + '\r\n\r\n').encode()

    @staticmethod
    def response(reader) -> tuple:
        """(status, its body) of the next response a socket's reader gives; (None, b'') when it was closed."""
        line = reader.readline()
        if not line:
            return None, b''
        status = int(line.split()[1])
        length = 0
        while (header := reader.readline()) not in (b'\r\n', b''):
            name, _colon, value = header.decode().partition(':')
            if name.strip().lower() == 'content-length':
                length = int(value)
        return status, reader.read(length)

    def test_no_100_continue_is_sent_before_the_checks_pass(self):
        session = self.initialize()
        refused = self.raw()
        refused.sendall(self.head(token='wrong', session=session, expect=True))
        status, body = self.response(refused.makefile('rb'))
        self.assertEqual(status, 401)  # at once, and no 100 before it
        self.assertIn('Unauthorized', json.loads(body)['error']['message'])
        taken = self.raw()
        reader = taken.makefile('rb')
        taken.sendall(self.head(session=session, expect=True))
        self.assertEqual(self.response(reader), (100, b''))
        taken.sendall(PING)
        status, body = self.response(reader)
        self.assertEqual((status, json.loads(body)['result']), (200, {}))

    def test_a_head_that_trickles_is_cut_off_and_one_too_large_is_431(self):
        with patch.object(mcp_http, 'HEAD_SECONDS', 0.5), self.assertLogs('src.mcp.http', logging.WARNING) as logged:
            slow = self.raw()
            started = time.monotonic()
            slow.sendall(b'POST /mcp HTTP/1.1\r\n')
            cut = False
            while not cut and time.monotonic() - started < WAIT:
                try:
                    slow.sendall(b'X-Slow: a\r\n')  # a line at a time, each well within any idle timeout
                    slow.settimeout(0.1)
                    cut = slow.recv(1) == b''
                except socket.timeout:
                    continue
                except OSError:
                    cut = True
            self.assertTrue(cut)
            self.assertLess(time.monotonic() - started, mcp_http.IDLE_SECONDS)
            until(lambda: any('took over' in record.getMessage() for record in logged.records), WAIT,
                  'the slow head was not logged')
        # One more byte than a head may hold, and nothing after it, so that the server has read all it was sent.
        large = self.raw()
        start = b'POST /mcp HTTP/1.1\r\nX-Large: '
        large.sendall(start + b'a' * (mcp_http.HEAD_MOST + 1 - len(start)))
        status, body = self.response(large.makefile('rb'))
        self.assertEqual(status, 431)
        self.assertIn('too large', json.loads(body)['error']['message'])

    def test_connections_over_the_most_are_closed_at_once(self):
        with patch.object(mcp_http, 'MOST_CONNECTIONS', 2):
            held = [self.raw(), self.raw()]
            until(lambda: len(self.listener._server._open) == 2, WAIT, 'the two connections were not taken')
            third = self.raw()
            self.assertEqual(third.recv(1), b'')
            for sock in held:
                sock.close()
            until(lambda: not self.listener._server._open, WAIT, 'the connections were not let go')
            self.initialize()

    def test_an_answer_too_large_to_write_is_an_internal_error(self):
        session = self.initialize()
        body = json.dumps({'jsonrpc': '2.0', 'id': 8, 'method': 'tools/list'}).encode()
        with patch.object(mcp_http.wire, 'ANSWER_LIMIT', 300), self.assertLogs('src.mcp.http', logging.ERROR):
            status, _headers, answered = self.exchange(body=body, headers=self.headers(Mcp_Session_Id=session))
        self.assertEqual(status, 200)
        self.assertEqual(self.error_of(answered), {'jsonrpc': '2.0', 'id': 8,
                                                   'error': {'code': -32603, 'message': 'Internal error'}})

    def test_each_kind_of_refusal_is_logged_once_and_the_token_never(self):
        with self.assertLogs('src.mcp.http', logging.DEBUG) as logged:
            for _ in range(3):
                self.exchange(body=PING, headers=self.headers(Host='evil.example'))
                self.exchange(body=PING, headers=self.headers(Origin='http://evil.example'))
                self.exchange(body=PING, headers=self.headers(Authorization=f'Bearer {TOKEN}x'))
                self.exchange(body=PING, headers=self.headers(Authorization=None))
            self.exchange(body=PING, headers=self.headers(Host='other.example'))
        warned = [record.getMessage() for record in logged.records if record.levelno >= logging.WARNING]
        self.assertEqual(len(warned), 5, warned)
        self.assertEqual(sum('evil.example' in line for line in warned), 2)
        self.assertFalse([record for record in logged.records if TOKEN in record.getMessage()])


class SecondFormHeaderTests(HttpCase):
    """Revision 2026-07-28's headers: what they say must be what the body does (`HeaderMismatchError`, 400); a request
    lacking what the revision requires in `_meta` is 400; a method the server does not have 404; no session."""

    def modern(self, method, params=None, request_id=9, **headers) -> tuple:
        message = {'jsonrpc': '2.0', 'id': request_id, 'method': method,
                   'params': {**(params or {}), '_meta': {jsonrpc.META_VERSION: SECOND,
                                                          jsonrpc.META_CAPABILITIES: {}}}}
        given = {'MCP_Protocol_Version': SECOND, 'Mcp_Method': method, **headers}
        return self.exchange(body=json.dumps(message).encode(), headers=self.headers(**given))

    def assertMismatch(self, found: tuple, words: str):
        status, _headers, answered = found
        self.assertEqual(status, 400, answered)
        error = self.error_of(answered, SECOND)
        self.assertEqual((error['id'], error['error']['code']), (9, -32020))
        self.assertIn(words, error['error']['message'])

    def test_a_second_form_request_is_answered_with_no_session(self):
        status, headers, answered = self.modern('tools/list')
        self.assertEqual((status, headers['Content-Type']), (200, 'application/json'))
        self.assertNotIn('Mcp-Session-Id', headers)
        found = json.loads(answered)
        mcp_schema.check_answer(found, 'tools/list', SECOND)
        self.assertEqual(found['result']['resultType'], 'complete')
        # A session id is ignored, as that revision says.
        status, headers, _answered = self.modern('server/discover', Mcp_Session_Id='whatever')
        self.assertEqual(status, 200)
        self.assertNotIn('Mcp-Session-Id', headers)

    def test_headers_that_do_not_say_what_the_body_does_are_400_header_mismatch(self):
        self.assertMismatch(self.modern('tools/list', Mcp_Method=None), 'Mcp-Method')
        self.assertMismatch(self.modern('tools/list', Mcp_Method='tools/call'), 'Mcp-Method')
        call = {'name': 'kit_read', 'arguments': {'key': 'a'}}
        self.assertMismatch(self.modern('tools/call', call), 'Mcp-Name')
        self.assertMismatch(self.modern('tools/call', call, Mcp_Name='kit_write'), 'Mcp-Name')
        self.assertMismatch(self.modern('resources/read', {'uri': 'tureen:artifact/x'}, Mcp_Name='tureen:x'),
                            'Mcp-Name')
        message = {'jsonrpc': '2.0', 'id': 9, 'method': 'tools/list',
                   'params': {'_meta': {jsonrpc.META_VERSION: '2025-11-25', jsonrpc.META_CAPABILITIES: {}}}}
        self.assertMismatch(self.exchange(body=json.dumps(message).encode(), headers=self.headers(
            MCP_Protocol_Version=SECOND, Mcp_Method='tools/list')), 'revision')
        # A name in base64 between the marks is read as its value.
        status, _headers, answered = self.modern('tools/call', call, Mcp_Name='=?base64?a2l0X3JlYWQ=?=')
        self.assertEqual(status, 200, answered)
        # `initialize` under the second form's header is a method that revision removed: 404, -32601, no session.
        opening = {'jsonrpc': '2.0', 'id': 9, 'method': 'initialize', 'params': {
            'protocolVersion': FIRST, 'capabilities': {}, 'clientInfo': {'name': 'x', 'version': '1'},
            '_meta': {jsonrpc.META_VERSION: SECOND, jsonrpc.META_CAPABILITIES: {}}}}
        status, headers, answered = self.exchange(body=json.dumps(opening).encode(), headers=self.headers(
            MCP_Protocol_Version=SECOND, Mcp_Method='initialize'))
        self.assertEqual(status, 404, answered)
        self.assertNotIn('Mcp-Session-Id', headers)
        self.assertEqual(self.error_of(answered, SECOND), {'jsonrpc': '2.0', 'id': 9, 'error': {
            'code': -32601, 'message': 'No method initialize'}})
        # A second-form body under a first form's header, or none.
        for version in (FIRST, None):
            with self.subTest(version=version):
                message = {'jsonrpc': '2.0', 'id': 9, 'method': 'tools/list', 'params': {
                    '_meta': {jsonrpc.META_VERSION: SECOND, jsonrpc.META_CAPABILITIES: {}}}}
                status, _headers, answered = self.exchange(body=json.dumps(message).encode(),
                                                           headers=self.headers(MCP_Protocol_Version=version))
                self.assertEqual(status, 400)
                self.assertEqual(self.error_of(answered, SECOND)['error']['code'], -32020)

    def test_what_the_revision_requires_missing_is_400_and_a_method_it_has_not_404(self):
        message = {'jsonrpc': '2.0', 'id': 9, 'method': 'tools/list', 'params': {}}
        status, _headers, answered = self.exchange(body=json.dumps(message).encode(), headers=self.headers(
            MCP_Protocol_Version=SECOND, Mcp_Method='tools/list'))
        self.assertEqual(status, 400)
        self.assertEqual(self.error_of(answered, SECOND)['error']['code'], -32602)
        bad = {'jsonrpc': '2.0', 'id': 9, 'method': 'tools/list',
               'params': {'_meta': {jsonrpc.META_VERSION: SECOND}}}
        status, _headers, answered = self.exchange(body=json.dumps(bad).encode(), headers=self.headers(
            MCP_Protocol_Version=SECOND, Mcp_Method='tools/list'))
        self.assertEqual((status, self.error_of(answered, SECOND)['error']['code']), (400, -32602))
        status, _headers, answered = self.modern('ping')
        self.assertEqual(status, 404)
        self.assertEqual(self.error_of(answered, SECOND)['error'], {'code': -32601, 'message': 'No method ping'})
        # Another error of a request is answered as such, 200.
        status, _headers, answered = self.modern('tools/call', {'name': 'nothing_here'}, Mcp_Name='nothing_here')
        self.assertEqual((status, self.error_of(answered, SECOND)['error']['code']), (200, -32602))

    def test_a_notification_is_202_and_a_response_400(self):
        note = {'jsonrpc': '2.0', 'method': 'notifications/cancelled', 'params': {'requestId': 1}}
        status, _headers, answered = self.exchange(body=json.dumps(note).encode(), headers=self.headers(
            MCP_Protocol_Version=SECOND))
        self.assertEqual((status, answered), (202, b''))
        response = {'jsonrpc': '2.0', 'id': 1, 'result': {}}
        status, _headers, answered = self.exchange(body=json.dumps(response).encode(), headers=self.headers(
            MCP_Protocol_Version=SECOND))
        self.assertEqual(status, 400)
        self.assertEqual(self.error_of(answered, SECOND)['error']['code'], -32600)


class StreamTests(HttpCase):
    """An answer at once is one JSON object; a call's is an SSE stream of what is said about it, its response last."""

    def test_a_request_answered_at_once_is_json_and_a_call_a_stream_with_its_progress(self):
        for form in (FIRST, SECOND):
            with self.subTest(form=form):
                client = HttpMcpClient(self.listener.port, TOKEN, form)
                self.addCleanup(client.close)
                if form == FIRST:
                    client.initialize()
                listed = client.request('tools/list')
                client.answer(listed)
                self.assertEqual(client.statuses[listed], 200)
                waiting = self.kit['kit_wait']
                waiting.reached.clear()
                waiting.released.clear()
                asked = client.request('tools/call', {'name': 'kit_wait', 'arguments': {},
                                                      '_meta': {'progressToken': 'p'}})
                self.assertTrue(waiting.reached.wait(WAIT))
                self.assertEqual([client.read()['params']['message'] for _ in range(2)],
                                 ['Started', 'Calling kit_wait'])
                waiting.release()
                self.assertFalse(client.answer(asked)['result']['isError'])
                self.assertEqual([told['message'] for told in client.progress('p')], ['kit_wait answered'])
                self.assertEqual(client.statuses[asked], 200)
                client.quiet()

    def test_the_stream_s_shape_on_the_wire(self):
        session = self.initialize()
        body = json.dumps({'jsonrpc': '2.0', 'id': 'c', 'method': 'tools/call', 'params': {
            'name': 'kit_read', 'arguments': {'key': 'a'}, '_meta': {'progressToken': 1}}}).encode()
        status, headers, answered = self.exchange(body=body, headers=self.headers(Mcp_Session_Id=session))
        self.assertEqual((status, headers['Content-Type'], headers['Cache-Control'], headers['X-Accel-Buffering']),
                         (200, 'text/event-stream', 'no-cache', 'no'))
        events = [block for block in answered.decode().split('\n\n') if block]
        self.assertTrue(all(block.startswith('event: message\ndata: ') for block in events), events)
        messages = [json.loads(block.split('data: ', 1)[1]) for block in events]
        self.assertEqual([message.get('method') for message in messages],
                         ['notifications/progress'] * 3 + [None])
        self.assertEqual(messages[-1]['id'], 'c')

    def test_a_second_form_call_is_cancelled_by_closing_its_request(self):
        client = HttpMcpClient(self.listener.port, TOKEN, SECOND)
        self.addCleanup(client.close)
        waiting = self.kit['kit_wait']
        asked = client.request('tools/call', {'name': 'kit_wait', 'arguments': {}})
        self.assertTrue(waiting.reached.wait(WAIT))
        client.cancel(asked)  # the stream closed: the request is cancelled
        self.assertTrue(waiting.stopped.wait(WAIT))
        self.reach(self.newest()['id'], rec.CANCELED)
        client.quiet(0.5)

    def test_a_first_form_stream_closed_is_no_cancel_and_a_cancel_ends_its_stream(self):
        client = self.client()
        waiting = self.kit['kit_wait']
        asked = client.request('tools/call', {'name': 'kit_wait', 'arguments': {}})
        self.assertTrue(waiting.reached.wait(WAIT))
        # As revision 2025-11-25 says, a disconnection is no cancel. `cancel` returns once the server has closed its
        # own end, which it does as it takes the close (`_answer`): what it does of it is done by then.
        client.cancel(asked)
        self.assertFalse(waiting.stopped.is_set())
        self.assertEqual(self.state(self.newest()['id']), rec.WORKING)
        # The call's answer, once its stream is gone, goes nowhere; a cancel stops it.
        again = client.request('tools/call', {'name': 'kit_read', 'arguments': {'key': 'a'}}, request_id='later')
        client.notify('notifications/cancelled', {'requestId': asked})
        self.assertTrue(waiting.stopped.wait(WAIT))
        self.assertFalse(client.answer(again)['result']['isError'])
        # A cancel of a call still followed ends its stream with no response.
        waiting.stopped.clear()
        waiting.reached.clear()
        followed = client.request('tools/call', {'name': 'kit_wait', 'arguments': {}})
        self.assertTrue(waiting.reached.wait(WAIT))
        client.notify('notifications/cancelled', {'requestId': followed})
        self.assertTrue(waiting.stopped.wait(WAIT))
        until(lambda: followed not in client.open, WAIT, 'the cancelled call\'s stream did not end')
        client.quiet(0.5)
        self.assertNotIn(followed, client.answers)

    def test_the_first_form_s_question_comes_on_its_call_s_stream_and_its_answer_by_post(self):
        client = HttpMcpClient(self.listener.port, TOKEN, FIRST)
        self.addCleanup(client.close)
        client.initialize(capabilities={'elicitation': {}})
        sent = client.request('tools/call', {'name': 'kit_network', 'arguments': NETWORK_CALL})
        asked = client.question()
        self.assertEqual(asked['method'], 'elicitation/create')
        self.assertIn('kit_network', asked['params']['message'])
        client.respond(asked['id'], {'action': 'accept', 'content': {}})  # a POST, answered 202
        self.assertFalse(client.answer(sent)['result']['isError'])
        self.assertEqual(self.kit['kit_network'].calls, [NETWORK_CALL])


class HttpSessionIdTests(HttpCase):
    """A first-form session: its id given at `initialize`, one Tureen session, ended by DELETE."""

    def test_initialize_gives_an_unguessable_session_id_and_a_failed_one_none(self):
        ids = {self.initialize() for _ in range(3)}
        self.assertEqual(len(ids), 3)
        for found in ids:
            self.assertGreaterEqual(len(found), 40)
            self.assertTrue(all(0x21 <= ord(character) <= 0x7e for character in found))
        status, headers, answered = self.exchange(body=json.dumps({
            'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {}}).encode())
        self.assertEqual((status, self.error_of(answered)['error']['code']), (200, -32602))
        self.assertNotIn('Mcp-Session-Id', headers)

    def test_two_sessions_are_two_tureen_sessions(self):
        one, two = self.client(name='one'), self.client(name='two')
        for client in (one, two):
            self.assertFalse(client.tool('kit_read', {'key': 'a'})['result']['isError'])
        sessions = {run['session_id'] for run in self.db.runs.list_runs()[0]}
        self.assertEqual(len(sessions), 2)

    def test_delete_ends_the_session_and_its_calls(self):
        client = self.client()
        waiting = self.kit['kit_wait']
        client.request('tools/call', {'name': 'kit_wait', 'arguments': {}})
        self.assertTrue(waiting.reached.wait(WAIT))
        self.assertEqual(client.delete(), 204)
        self.assertTrue(waiting.stopped.wait(WAIT))
        self.reach(self.newest()['id'], rec.CANCELED)
        status, _headers, answered = self.exchange(body=PING, headers=self.headers(Mcp_Session_Id=client.session))
        self.assertEqual(status, 404)
        self.assertEqual(client.delete(), 404)
        headers = self.headers()
        status, _headers, _answered = self.exchange('DELETE', headers=headers)
        self.assertEqual(status, 400)

    def test_the_least_used_session_goes_when_too_many_are_kept(self):
        with patch.object(mcp_http, 'MOST_SESSIONS', 2):
            first, second = self.initialize(), self.initialize()
            ping = self.headers(Mcp_Session_Id=first)
            self.assertEqual(self.exchange(body=PING, headers=ping)[0], 200)  # used: the second is the least
            self.initialize()
            self.assertEqual(self.exchange(body=PING, headers=self.headers(Mcp_Session_Id=second))[0], 404)
            self.assertEqual(self.exchange(body=PING, headers=ping)[0], 200)

    def test_a_busy_session_is_never_ended_to_make_room_and_initialize_is_then_503(self):
        with patch.object(mcp_http, 'MOST_SESSIONS', 1):
            client = self.client()
            waiting = self.kit['kit_wait']
            asked = client.request('tools/call', {'name': 'kit_wait', 'arguments': {}})
            self.assertTrue(waiting.reached.wait(WAIT))
            opening = json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {
                'protocolVersion': FIRST, 'capabilities': {}, 'clientInfo': {'name': 'more', 'version': '1'}}}).encode()
            status, headers, answered = self.exchange(body=opening)
            self.assertEqual(status, 503)
            self.assertNotIn('Mcp-Session-Id', headers)
            self.assertEqual(self.error_of(answered)['id'], 1)
            self.assertFalse(waiting.stopped.is_set())
            waiting.release()
            self.assertFalse(client.answer(asked)['result']['isError'])
            # Once its call is answered and its stream closed, it is no longer busy: it goes for the next.
            until(lambda: self.exchange(body=opening)[0] == 200, WAIT, 'the idle session was not ended for another')
            status, _headers, _answered = self.exchange(body=PING, headers=self.headers(Mcp_Session_Id=client.session))
            self.assertEqual(status, 404)

    def test_a_request_id_in_use_in_the_session_is_refused(self):
        client = self.client()
        waiting = self.kit['kit_wait']
        client.request('tools/call', {'name': 'kit_wait', 'arguments': {}}, request_id='same')
        self.assertTrue(waiting.reached.wait(WAIT))
        status, _headers, answered = self.exchange(body=json.dumps({
            'jsonrpc': '2.0', 'id': 'same', 'method': 'ping'}).encode(),
            headers=self.headers(Mcp_Session_Id=client.session, MCP_Protocol_Version=client.agreed))
        self.assertEqual(status, 200)
        self.assertEqual(self.error_of(answered)['error']['code'], -32600)
        waiting.release()


class CloseTests(HttpCase):
    """The listener's close: nothing more is taken, and what it was answering ends as a closed line's does."""

    def test_a_close_stops_the_calls_of_both_forms_and_a_request_is_then_refused_at_connect(self):
        first = self.client()
        second = HttpMcpClient(self.listener.port, TOKEN, SECOND, name='later')
        self.addCleanup(second.close)
        waiting = self.kit['kit_wait']
        first.request('tools/call', {'name': 'kit_wait', 'arguments': {}})
        second.request('tools/call', {'name': 'kit_wait', 'arguments': {}})
        until(lambda: len(waiting.calls) == 2, WAIT, 'the two calls did not both start')
        port = self.listener.port
        self.listener.stop()
        runs, total = self.db.runs.list_runs()
        self.assertEqual(total, 2)
        for run in runs:
            self.reach(run['id'], rec.CANCELED)
        self.assertTrue(refused_at_connect(port))
        self.listener.stop()  # once is enough


class DoorTests(lines.McpCase):
    """`Door`: the listener open while a client is attached, HTTP on and a token held, on the port set; closed, and
    said why, otherwise. Its state is what the daemon shows."""

    def setUp(self):
        super().setUp()
        self.attached, self.token = False, TOKEN
        self.door = mcp_http.Door(self.service, lambda: self.token, lambda: self.attached).start()
        self.addCleanup(self.door.stop)
        self.port = free_port()
        self.db.settings.set(MCP_HTTP_PORT, self.port)

    def settled(self, state, port=None) -> dict:
        self.door.poke()
        port = self.port if port is None else port
        return until(lambda: (found := self.door.state())['state'] == state and found['port'] == port and found,
                     WAIT, f'the door did not come to {state}: {self.door.state()}')

    def test_it_is_off_until_switched_on_and_open_only_while_in_use_with_a_token(self):
        self.assertEqual(DEFAULT_HTTP_PORT, 7750)
        self.settled(mcp_http.OFF)
        self.db.settings.set(MCP_HTTP, True)
        self.settled(mcp_http.UNUSED)
        self.assertTrue(refused_at_connect(self.port))
        self.attached, self.token = True, None
        self.settled(mcp_http.NO_TOKEN)
        self.assertTrue(refused_at_connect(self.port))
        self.token = TOKEN
        self.settled(mcp_http.OPEN)
        client = HttpMcpClient(self.port, TOKEN, FIRST)
        self.addCleanup(client.close)
        client.initialize()
        self.assertIn('tools', client.result('tools/list'))
        self.attached = False
        self.settled(mcp_http.UNUSED)
        self.assertTrue(refused_at_connect(self.port))
        self.attached = True
        self.settled(mcp_http.OPEN)
        self.db.settings.set(MCP_HTTP, False)
        self.settled(mcp_http.OFF)
        self.assertTrue(refused_at_connect(self.port))

    def test_a_port_changed_reopens_it_there_and_a_port_in_use_leaves_it_off_said_once(self):
        self.db.settings.set(MCP_HTTP, True)
        self.attached = True
        self.settled(mcp_http.OPEN)
        moved = free_port()
        self.db.settings.set(MCP_HTTP_PORT, moved)
        self.settled(mcp_http.OPEN, moved)
        self.assertTrue(refused_at_connect(self.port))
        moving = HttpMcpClient(moved, TOKEN, SECOND)
        self.addCleanup(moving.close)
        moving.result('server/discover')
        taken = socket.socket()
        self.addCleanup(taken.close)
        taken.bind(('127.0.0.1', 0))
        taken.listen(1)
        busy = taken.getsockname()[1]
        with self.assertLogs('src.mcp.http', logging.INFO) as logged:
            self.db.settings.set(MCP_HTTP_PORT, busy)
            self.settled(mcp_http.PORT_IN_USE, busy)
            self.door.poke()
            self.door.poke()
            # The door takes its pokes in order: once a later change is seen, those before it have been looked at.
            self.db.settings.set(MCP_HTTP, False)
            self.settled(mcp_http.OFF, busy)
        said = [record.getMessage() for record in logged.records if 'in use' in record.getMessage()]
        self.assertEqual(said, [f'MCP over HTTP is off: port {busy} of 127.0.0.1 is in use'])
        taken.close()
        self.db.settings.set(MCP_HTTP, True)
        self.settled(mcp_http.OPEN, busy)

    def test_the_keyring_s_token_is_made_once_none_while_it_is_locked_and_a_new_one_refuses_the_old(self):
        self.door.stop()
        keys = MemoryKeys()
        keys.refusing = 'locked'
        told: list = []
        token = HttpToken(keys, lambda: self.door.poke())
        self.door = mcp_http.Door(self.service, token.value, lambda: self.attached, token.load)
        self.door.changed = told.append
        self.door.start()
        self.addCleanup(self.door.stop)
        self.attached = True
        self.settled(mcp_http.OFF)
        self.assertEqual(keys.token_reads, 0)  # off: the keyring is not read
        with self.assertLogs('src.mcp', logging.INFO) as logged:
            self.db.settings.set(MCP_HTTP, True)
            self.settled(mcp_http.KEYRING_LOCKED)
            self.assertTrue(refused_at_connect(self.port))
            self.door.poke()
            self.door.poke()
            keys.refusing = 'absent'
            self.settled(mcp_http.NO_KEYRING)
            keys.refusing = None
            self.settled(mcp_http.OPEN)
        lines = [record.getMessage() for record in logged.records]
        self.assertEqual(sum('the keyring is locked' in line for line in lines), 1, lines)
        self.assertEqual(sum('no keyring could be reached' in line for line in lines), 1, lines)
        self.assertEqual([state['state'] for state in told],
                         [mcp_http.OFF, mcp_http.KEYRING_LOCKED, mcp_http.NO_KEYRING, mcp_http.OPEN])
        made = keys.token
        self.assertEqual((token.value(), len(made)), (made, 43))
        self.assertFalse([line for line in lines if made in line])
        client = HttpMcpClient(self.port, made, FIRST)
        self.addCleanup(client.close)
        client.initialize()
        self.assertEqual(client.result('ping'), {})
        # Switched off and on again: the same token; the keyring is not read again. The listener closed, and its
        # sessions with it.
        reads = keys.token_reads
        self.db.settings.set(MCP_HTTP, False)
        self.settled(mcp_http.OFF)
        self.db.settings.set(MCP_HTTP, True)
        self.settled(mcp_http.OPEN)
        self.assertEqual((keys.token, keys.token_reads), (made, reads))
        client = HttpMcpClient(self.port, made, FIRST)
        self.addCleanup(client.close)
        client.initialize()
        # A new one: the old is refused at the next request, on the session it opened.
        with self.assertLogs('src.mcp', logging.INFO) as logged:
            renewed = token.renew()
        self.assertFalse([record for record in logged.records if renewed in record.getMessage()
                          or made in record.getMessage()])
        self.assertNotEqual(renewed, made)
        ping = {'jsonrpc': '2.0', 'id': 40, 'method': 'ping'}
        status, answered = client.post_now(json.dumps(ping).encode(), client.headers(ping, FIRST))
        self.assertEqual((status, answered['error']['message']), (401, 'Unauthorized: a bearer token is needed'))
        client.token = renewed
        self.assertEqual(client.result('ping'), {})
        # The keyring locked: a new one cannot be kept, and the one held still passes.
        keys.refusing = 'locked'
        with self.assertRaises(CredentialError):
            token.renew()
        self.assertEqual((token.value(), keys.token, token.keyring), (renewed, renewed, 'locked'))
        self.assertEqual(client.result('ping'), {})

    def test_stopping_closes_it(self):
        self.db.settings.set(MCP_HTTP, True)
        self.attached = True
        self.settled(mcp_http.OPEN)
        self.door.stop()
        self.assertTrue(refused_at_connect(self.port))
        self.assertEqual(sorted(mcp_http.STATES),
                         sorted(own.DEFS['daemon/http#result']['properties']['state']['enum']))


class DaemonHttpTests(test_daemon.DaemonCase):
    """A real daemon (`daemon_child`) with a token of the test's: MCP over HTTP opens while a client is attached and
    closes when the last goes, follows its settings, and says how it is in `daemon/http`."""

    def http(self, client) -> dict:
        found = client.call(attaching.HTTP, {}, WAIT)
        own.result(attaching.HTTP, found)
        return found

    def state_of(self, client, state) -> dict:
        return until(lambda: (found := self.http(client))['state'] == state and found, WAIT,
                     f'MCP over HTTP did not come to {state}')

    def switched_on(self, client, port) -> dict:
        client.call('test/setting', {'key': MCP_HTTP_PORT, 'value': port}, WAIT)
        client.call('test/setting', {'key': MCP_HTTP, 'value': True}, WAIT)
        return self.state_of(client, mcp_http.OPEN)

    def test_it_opens_while_a_client_is_attached_and_closes_when_the_last_goes(self):
        client = self.attach(grace=8.0, extra=('--http-token', TOKEN))
        pid = self.state(client)['pid']
        self.assertEqual(self.http(client), {'state': mcp_http.OFF, 'port': DEFAULT_HTTP_PORT})
        port = free_port()
        self.assertEqual(self.switched_on(client, port), {'state': mcp_http.OPEN, 'port': port})
        over = HttpMcpClient(port, TOKEN, FIRST)
        self.addCleanup(over.close)
        over.initialize()
        self.assertEqual(over.result('ping'), {})
        modern = HttpMcpClient(port, TOKEN, SECOND)
        self.addCleanup(modern.close)
        self.assertEqual(modern.result('server/discover')['supportedVersions'], [SECOND, *jsonrpc.FIRST_FORM])
        # A port changed moves it there.
        moved = free_port()
        client.call('test/setting', {'key': MCP_HTTP_PORT, 'value': moved}, WAIT)
        until(lambda: self.http(client) == {'state': mcp_http.OPEN, 'port': moved}, WAIT, 'it did not move')
        self.assertTrue(refused_at_connect(port))
        port = moved
        there = HttpMcpClient(port, TOKEN, SECOND)
        self.addCleanup(there.close)
        self.assertEqual(there.result('server/discover')['supportedVersions'], [SECOND, *jsonrpc.FIRST_FORM])
        client.close()  # the last client: the listener closes, and the daemon stays for its grace
        until(lambda: refused_at_connect(port), WAIT, 'the listener did not close')
        self.assertAlive(pid)
        again = self.attach(grace=8.0, extra=('--http-token', TOKEN))
        self.assertEqual(self.state(again)['pid'], pid)
        self.state_of(again, mcp_http.OPEN)
        self.assertEqual(there.result('server/discover')['supportedVersions'], [SECOND, *jsonrpc.FIRST_FORM])
        again.call('test/setting', {'key': MCP_HTTP, 'value': False}, WAIT)
        self.state_of(again, mcp_http.OFF)
        self.assertTrue(refused_at_connect(port))

    def test_an_http_session_does_not_keep_the_daemon(self):
        client = self.attach(grace=0.5, extra=('--http-token', TOKEN))
        pid = self.state(client)['pid']
        port = free_port()
        self.switched_on(client, port)
        over = HttpMcpClient(port, TOKEN, FIRST)
        self.addCleanup(over.close)
        over.initialize()
        client.close()
        self.ends(pid, WAIT)
        self.assertTrue(refused_at_connect(port))

    def test_with_the_keyring_locked_or_absent_it_is_never_opened_and_says_why_once(self):
        port = free_port()  # one for both daemons, which keep the settings of the one data folder
        for found, state in (('locked', mcp_http.KEYRING_LOCKED), ('absent', mcp_http.NO_KEYRING)):
            with self.subTest(keyring=found):
                client = self.attach(grace=0.3, extra=('--keyring', found), kind='window')
                pid = self.state(client)['pid']
                client.call('test/setting', {'key': MCP_HTTP_PORT, 'value': port}, WAIT)
                client.call('test/setting', {'key': MCP_HTTP, 'value': True}, WAIT)
                self.assertEqual(self.state_of(client, state), {'state': state, 'port': port})
                self.assertTrue(refused_at_connect(port))
                self.assertEqual(client.call(attaching.HTTP_TOKEN, {}, WAIT), {'token': None, 'keyring': found})
                reads = client.call('test/keyring', {}, WAIT)['reads']
                other = self.attach(grace=0.3, extra=('--keyring', found))  # a poke: the keyring is read again
                until(lambda: client.call('test/keyring', {}, WAIT)['reads'] > reads, WAIT, 'it was not read again')
                self.assertEqual(self.http(client)['state'], state)
                with self.assertRaises(EngineError) as refused:
                    client.call(attaching.NEW_HTTP_TOKEN, {}, WAIT)
                self.assertEqual(refused.exception.code, -32060)
                with open(self.state(client)['log'], encoding='utf-8') as file:
                    logged = file.read()
                said = {'locked': 'MCP over HTTP is off: the keyring is locked',
                        'absent': 'MCP over HTTP is off: no keyring could be reached'}[found]
                self.assertEqual(logged.count(said), 1, logged)
                other.close()
                client.close()
                self.ends(pid, WAIT)

    def test_a_keyring_that_answers_again_is_read_at_the_next_poke_and_the_token_made(self):
        window = self.attach(grace=0.5, extra=('--keyring', 'locked'), kind='window')
        port = free_port()
        window.call('test/setting', {'key': MCP_HTTP_PORT, 'value': port}, WAIT)
        window.call('test/setting', {'key': MCP_HTTP, 'value': True}, WAIT)
        self.state_of(window, mcp_http.KEYRING_LOCKED)
        told = []
        window.on(attaching.HTTP_CHANGED, told.append)
        self.assertEqual(window.call('test/keyring', {'state': 'available'}, WAIT)['kept'], False)
        self.assertEqual(self.http(window)['state'], mcp_http.KEYRING_LOCKED)  # nothing watches the keyring
        self.attach(grace=0.5)  # the next poke
        self.state_of(window, mcp_http.OPEN)
        until(lambda: told and told[-1] == {'state': mcp_http.OPEN, 'port': port}, WAIT, 'the change was not told')
        own.result(attaching.HTTP, told[-1])
        token = window.call(attaching.HTTP_TOKEN, {}, WAIT)
        self.assertEqual((token['keyring'], len(token['token'])), ('available', 43))
        over = HttpMcpClient(port, token['token'], SECOND)
        self.addCleanup(over.close)
        self.assertEqual(over.result('server/discover')['supportedVersions'], [SECOND, *jsonrpc.FIRST_FORM])

    def test_the_token_is_made_as_http_is_switched_on_and_is_the_window_s_alone_to_see_and_renew(self):
        window = self.attach(grace=0.5, kind='window')
        found = self.state(window)
        command = self.attach(grace=0.5)
        self.assertEqual(window.call(attaching.HTTP_TOKEN, {}, WAIT), {'token': None, 'keyring': 'available'})
        port = free_port()
        window.call('test/setting', {'key': MCP_HTTP_PORT, 'value': port}, WAIT)
        window.call('test/setting', {'key': MCP_HTTP, 'value': True}, WAIT)
        self.state_of(window, mcp_http.OPEN)
        made = window.call(attaching.HTTP_TOKEN, {}, WAIT)
        own.result(attaching.HTTP_TOKEN, made)
        made = made['token']
        self.assertEqual(len(made), 43)
        # A command, which `tureen settings` is, may neither read it nor have a new one made.
        for method in (attaching.HTTP_TOKEN, attaching.NEW_HTTP_TOKEN):
            with self.subTest(method=method), self.assertRaises(EngineError) as refused:
                command.call(method, {}, WAIT)
            self.assertEqual(refused.exception.code, -32050)
        over = HttpMcpClient(port, made, FIRST)
        self.addCleanup(over.close)
        over.initialize()
        self.assertEqual(over.result('ping'), {})
        # Off and on again: the same.
        window.call('test/setting', {'key': MCP_HTTP, 'value': False}, WAIT)
        self.state_of(window, mcp_http.OFF)
        window.call('test/setting', {'key': MCP_HTTP, 'value': True}, WAIT)
        self.state_of(window, mcp_http.OPEN)
        self.assertEqual(window.call(attaching.HTTP_TOKEN, {}, WAIT)['token'], made)
        over = HttpMcpClient(port, made, FIRST)  # the listener closed, and its sessions with it
        self.addCleanup(over.close)
        over.initialize()
        # A new one refuses the old on the next request, on the session it opened.
        renewed = window.call(attaching.NEW_HTTP_TOKEN, {}, WAIT)
        own.result(attaching.NEW_HTTP_TOKEN, renewed)
        renewed = renewed['token']
        self.assertNotEqual(renewed, made)
        self.assertEqual(window.call(attaching.HTTP_TOKEN, {}, WAIT)['token'], renewed)
        ping = {'jsonrpc': '2.0', 'id': 40, 'method': 'ping'}
        status, answered = over.post_now(json.dumps(ping).encode(), over.headers(ping, FIRST))
        self.assertEqual(status, 401, answered)
        over.token = renewed
        self.assertEqual(over.result('ping'), {})
        # In no log line, and on no command line of a process started.
        with open(found['log'], encoding='utf-8') as file:
            logged = file.read()
        self.assertIn('A token for MCP over HTTP was made and kept in the keyring', logged)
        for token in (made, renewed):
            self.assertNotIn(token, logged)
            self.assertNotIn(token, test_daemon.cmdline(found['pid']))

    def test_a_port_in_use_leaves_it_off_and_says_so(self):
        taken = socket.socket()
        self.addCleanup(taken.close)
        taken.bind(('127.0.0.1', 0))
        taken.listen(1)
        busy = taken.getsockname()[1]
        client = self.attach(grace=0.5, extra=('--http-token', TOKEN))
        found = self.state(client)
        client.call('test/setting', {'key': MCP_HTTP_PORT, 'value': busy}, WAIT)
        client.call('test/setting', {'key': MCP_HTTP, 'value': True}, WAIT)
        self.assertEqual(self.state_of(client, mcp_http.PORT_IN_USE), {'state': mcp_http.PORT_IN_USE, 'port': busy})
        with open(found['log'], encoding='utf-8') as file:
            logged = file.read()
        self.assertEqual(logged.count(f'MCP over HTTP is off: port {busy} of 127.0.0.1 is in use'), 1)
        self.assertNotIn(TOKEN, logged)
        taken.close()
        client.call('test/setting', {'key': MCP_HTTP_PORT, 'value': free_port()}, WAIT)
        self.state_of(client, mcp_http.OPEN)


class UnitTests(unittest.TestCase):
    def test_the_checks_by_themselves(self):
        self.assertTrue(mcp_http.loopback_host('localhost:7', 7))
        self.assertFalse(mcp_http.loopback_host('localhost:7', 8))
        self.assertFalse(mcp_http.loopback_host(None, 7))
        self.assertEqual(mcp_http.bearer('Bearer  abc '), 'abc')
        self.assertIsNone(mcp_http.bearer('Token abc'))
        self.assertTrue(mcp_http.same_token('abc', 'abc'))
        self.assertFalse(mcp_http.same_token('abc', None))
        self.assertFalse(mcp_http.same_token('', ''))
        self.assertEqual(mcp_http.header_value('=?base64?aMOp?='), 'hé')
        self.assertIsNone(mcp_http.header_value('=?base64?***?='))
        self.assertEqual(header_value('hé'), '=?base64?aMOp?=')
        self.assertTrue(mcp_http.accepts('application/*;q=0.5', 'application/json'))
        self.assertFalse(mcp_http.accepts('text/html', 'application/json'))
        caller = mcp_http.caller()
        self.assertEqual((caller.kind, caller.profile, caller.marked), ('mcp', 'mcp', False))
        self.assertEqual((mcp_http.ADDRESS, mcp_http.PATH), ('127.0.0.1', '/mcp'))


if __name__ == '__main__':
    unittest.main()
