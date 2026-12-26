"""A scripted MCP client for the tests: it reaches a daemon's socket as `tureen mcp` does (the bridge's opening, then
MCP's lines), sends lines of its own making and reads what comes back, checking every message the server writes
against the specification's schema (`mcp_schema.check_answer`) before a test sees it. Every read has a deadline.

It speaks either form, by its `revision`: the first (`mcp_schema.LATEST`, which opens with `initialize`) or the second
(`mcp_schema.MODERN`), in which each request it sends carries its revision, capabilities and client name (`name`,
none when None) in `_meta`, and each result's fields of that form (`resultType`, the server in `_meta`, the caching
hints) are checked and set aside in `envelopes`, so that a test reads the same result in both forms. A request may be
sent in the other form (`form=`), or as it is given (`raw=True`). A request of the server's (the first form's
`elicitation/create`) is kept in `asked` as it is read, and answered with `respond`.

`HttpMcpClient` is the same client over HTTP (`src.mcp.http`), so that the same exchanges run over both doors.
"""
import base64
import http.client
import json
import queue
import socket
import threading
import time

import mcp_schema
from src.cli import bridge
from src.mcp import jsonrpc, server as mcp_server

WAIT = 10.0
FIRST, SECOND = mcp_schema.LATEST, mcp_schema.MODERN
# What a second-form result carries beside the result itself.
ENVELOPE = ('resultType', '_meta', 'ttlMs', 'cacheScope')


class McpClient:
    """A connection to the socket at `path`, opened with the bridge's opening line; `accepted` is the daemon's
    answer to it. `request` sends a request and gives its id, `notify` a notification; `answer(id)` reads until that
    request's response, keeping the notifications and other responses met on the way (`notices`, `answers`)."""

    def __init__(self, path: str, revision: str = FIRST, version: str = '0.0-test', name='scripted'):
        self._common(revision, name)
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(WAIT)
        self.sock.connect(path)
        self.sock.sendall(bridge.opening_line(version))
        self.reader = self.sock.makefile('rb')
        self.accepted = json.loads(self.reader.readline())
        threading.Thread(target=self._read, daemon=True).start()

    def _common(self, revision: str, name):
        self.revision, self.name = revision, name
        self.capabilities: dict = {}  # the second form's, sent with each request
        self.revisions: dict = {}  # id -> the revision of the request sent with it
        self.envelopes: dict = {}  # id -> the second form's fields set aside from its result
        self.methods: dict = {}  # id -> the method of the request sent with it
        self.library: set = set()  # the ids of the reads of a collection or a document
        self.ids = 0
        self.lock = threading.Lock()
        self.incoming: queue.Queue = queue.Queue()
        self.notices: list = []
        self.asked: list = []  # the server's requests, as read
        self.answers: dict = {}  # id -> a response read while waiting for another

    def _read(self):
        try:
            for line in self.reader:
                self.incoming.put(json.loads(line))
        except (OSError, ValueError) as error:
            self.incoming.put(error)
        self.incoming.put(None)

    def close(self):
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.reader.close()
        self.sock.close()

    # Writing.

    def send_line(self, line: bytes):
        self.sock.sendall(line if line.endswith(b'\n') else line + b'\n')

    def send(self, message: dict):
        self.send_line(json.dumps(message, ensure_ascii=False).encode())

    @property
    def modern(self) -> bool:
        return self.revision == SECOND

    def meta(self) -> dict:
        """The second form's fields of a request's `_meta`."""
        made: dict = {jsonrpc.META_VERSION: SECOND, jsonrpc.META_CAPABILITIES: self.capabilities}
        if self.name is not None:
            made[jsonrpc.META_CLIENT] = {'name': self.name, 'version': '1.0'}
        return made

    def request(self, method: str, params=None, request_id=None, form=None, raw=False):
        """Send a request, in the client's form unless `form` names the other, as given when `raw`; its id, the next
        number unless one is given."""
        form = form or self.revision
        if form == SECOND and not raw:
            params = dict(params or {})
            params['_meta'] = {**self.meta(), **params.get('_meta', {})}
        with self.lock:
            if request_id is None:
                self.ids += 1
                request_id = self.ids
            self.methods[request_id] = method
            if isinstance(params, dict) and str(params.get('uri')).startswith(('tureen:collection/', 'tureen:document/')):
                self.library.add(request_id)
            self.revisions[request_id] = form
        message = {'jsonrpc': '2.0', 'id': request_id, 'method': method}
        if params is not None:
            message['params'] = params
        self.send(message)
        return request_id

    def notify(self, method: str, params=None):
        message = {'jsonrpc': '2.0', 'method': method}
        if params is not None:
            message['params'] = params
        self.send(message)

    # Reading.

    def read(self, wait: float = WAIT) -> dict:
        """The next message the server wrote, checked against the schema; AssertionError when none comes in time or
        the connection has ended."""
        try:
            message = self.incoming.get(timeout=wait)
        except queue.Empty:
            raise AssertionError(f'Nothing came from the server in {wait} s') from None
        if message is None or isinstance(message, Exception):
            self.incoming.put(None)
            raise AssertionError(f'The connection ended: {message!r}')
        request_id = message.get('id')
        method, revision = self.methods.get(request_id), self.revisions.get(request_id, self.revision)
        mcp_schema.check_answer(message, method, revision)
        if 'method' in message and 'id' in message:
            self.asked.append(message)
        elif revision == SECOND and 'result' in message:
            result = message['result']
            assert result['resultType'] == 'complete' or (
                method == 'tools/call' and result['resultType'] in (mcp_schema.INPUT_REQUIRED, mcp_schema.TASK)) or (
                request_id in self.library and result['resultType'] == mcp_schema.INPUT_REQUIRED), result
            info = result['_meta'][jsonrpc.META_SERVER]
            assert (info['name'], info['title']) == (mcp_server.NAME, mcp_server.TITLE), result
            # A task's `ttlMs` is its own, no caching hint.
            of_task = 'taskId' in result
            hints = (None if of_task else result.get('ttlMs'), result.get('cacheScope'))
            due = mcp_server.LIBRARY_CACHE if request_id in self.library else mcp_server.CACHE.get(method, (None, None))
            assert hints == ((None, None) if result['resultType'] == mcp_schema.INPUT_REQUIRED else due), (method, hints)
            self.envelopes[request_id] = {key: result.pop(key) for key in ENVELOPE
                                          if key in result and not (of_task and key == 'ttlMs')}
        return message

    def quiet(self, wait: float = 0.3):
        """Assert that the server writes nothing for `wait` seconds."""
        try:
            message = self.incoming.get(timeout=wait)
        except queue.Empty:
            return
        raise AssertionError(f'The server wrote {message!r}')

    def answer(self, request_id, wait: float = WAIT) -> dict:
        """The response to `request_id`: one read before, or the next that answers it."""
        if request_id in self.answers:
            return self.answers.pop(request_id)
        end = time.monotonic() + wait
        while True:
            message = self.read(max(0.0, end - time.monotonic()))
            if 'method' in message and 'id' in message:
                pass  # kept in `asked`
            elif 'method' in message:
                self.notices.append(message)
            elif message.get('id') == request_id:
                return message
            else:
                self.answers[message.get('id')] = message

    def question(self, wait: float = WAIT) -> dict:
        """The next request of the server's: one read before and not yet taken, or the next read."""
        end = time.monotonic() + wait
        while not self.asked:
            message = self.read(max(0.0, end - time.monotonic()))
            if 'method' in message and 'id' in message:
                continue
            if 'method' in message:
                self.notices.append(message)
            else:
                self.answers[message.get('id')] = message
        return self.asked.pop(0)

    def respond(self, request_id, result=None, error=None):
        """Answer the server's request `request_id` with `result`, or with `error` (a JSON-RPC error object)."""
        message: dict = {'jsonrpc': '2.0', 'id': request_id}
        if error is not None:
            message['error'] = error
        else:
            message['result'] = result
        self.send(message)

    def call(self, method: str, params=None, **how) -> dict:
        """Send a request and read its response."""
        return self.answer(self.request(method, params, **how))

    def result(self, method: str, params=None, **how) -> dict:
        """The result of a request, which must not be refused."""
        answered = self.call(method, params, **how)
        assert 'result' in answered, answered
        return answered['result']

    def barrier(self):
        """A request answered at once, in the client's form: once it is, every line sent before it has been taken."""
        self.result('ping' if not self.modern else 'server/discover')

    def initialize(self, version: str = FIRST, capabilities=None, name: str = 'scripted') -> dict:
        """Open as the lifecycle says: `initialize`, then `notifications/initialized`. The result."""
        result = self.result('initialize', {'protocolVersion': version, 'capabilities': capabilities or {},
                                            'clientInfo': {'name': name, 'version': '1.0'}}, form=FIRST)
        self.notify('notifications/initialized')
        return result

    def tool(self, name: str, arguments=None, **params) -> dict:
        """`tools/call` of `name`: its whole response."""
        return self.call('tools/call', {'name': name, **({} if arguments is None else {'arguments': arguments}),
                                        **params})

    def progress(self, token) -> list:
        """The progress notifications read so far for `token`, in order."""
        return [notice['params'] for notice in self.notices
                if notice['method'] == 'notifications/progress' and notice['params']['progressToken'] == token]


class HttpMcpClient(McpClient):
    """The same client over HTTP (`src.mcp.http`), to the listener on `port` of 127.0.0.1 with the bearer `token`:
    each message a POST of its own, on a connection of its own. A request's POST returns once the server has answered
    its headers, so that what is sent after it reaches the server after it, as on a line; what follows (one JSON object,
    or an SSE stream's events) is read on a thread of the request's and goes into the same queue as a line's messages,
    each checked against the schema as it is read. Each answer's HTTP status is kept in `statuses`, by request id.

    In the first form `initialize` gives the session (`session`) and the revision (`agreed`), which each later message
    carries in its headers, and `close` ends the session (DELETE). In the second form each request carries the headers
    of its revision, method and name, a `notifications/cancelled` closes the stream of the request it names instead of
    being sent, as that revision cancels, and `close` closes every stream still open."""

    def __init__(self, port: int, token: str, revision: str = FIRST, name='scripted'):
        self._common(revision, name)
        self.port, self.token = port, token
        self.accepted = {'tureen': 'accepted'}
        self.session = None  # Mcp-Session-Id, from initialize
        self.agreed = None  # the revision initialize agreed
        self.open: dict = {}  # request id -> the socket its answer comes on, while it does
        self.done: dict = {}  # request id -> set once its answer has been read to its end
        self.closed: set = set()  # the requests whose streams this client closed
        self.statuses: dict = {}  # request id -> its answer's HTTP status

    def headers(self, message: dict, form: str) -> dict:
        made = {'Host': f'127.0.0.1:{self.port}', 'Content-Type': 'application/json',
                'Accept': 'application/json, text/event-stream', 'Authorization': f'Bearer {self.token}'}
        if form == SECOND:
            made['MCP-Protocol-Version'] = SECOND
            if 'method' in message and 'id' in message:
                made['Mcp-Method'] = message['method']
                params = message.get('params') or {}
                named = {'tools/call': 'name', 'resources/read': 'uri',
                         **dict.fromkeys(mcp_schema.TASK_METHODS, 'taskId')}.get(message['method'])
                if named is not None and isinstance(params.get(named), str):
                    made['Mcp-Name'] = header_value(params[named])
        else:
            if self.agreed is not None:
                made['MCP-Protocol-Version'] = self.agreed
            if self.session is not None:
                made['Mcp-Session-Id'] = self.session
        return made

    def connection(self) -> http.client.HTTPConnection:
        return http.client.HTTPConnection('127.0.0.1', self.port, timeout=WAIT)

    def send(self, message: dict):
        request_id = message.get('id') if 'method' in message else None
        form = self.revisions.get(request_id, self.revision) if request_id is not None else self.revision
        if form == SECOND and message.get('method') == 'notifications/cancelled':
            params = message.get('params')
            if isinstance(params, dict) and params.get('requestId') in self.open:
                self.cancel(params['requestId'])
            return
        body = json.dumps(message, ensure_ascii=False).encode()
        if request_id is None:
            status, answered = self.post_now(body, self.headers(message, form))
            assert status == 202 and answered is None, (status, answered)
            return
        self.post(request_id, body, self.headers(message, form), message['method'] == 'initialize')

    def send_line(self, line: bytes):
        """A body as it is given, its answer (a JSON object) read with the rest."""
        status, answered = self.post_now(line, self.headers({}, self.revision))
        if answered is not None:
            self.incoming.put(answered)

    def post_now(self, body: bytes, headers: dict, method: str = 'POST') -> tuple:
        """(status, the JSON object answered or None) of a request read whole."""
        connection = self.connection()
        try:
            connection.request(method, '/mcp', body, headers)
            response = connection.getresponse()
            data = response.read()
            return response.status, json.loads(data) if data else None
        finally:
            connection.close()

    def post(self, request_id, body: bytes, headers: dict, initialize: bool):
        connection = self.connection()
        connection.connect()
        sock = connection.sock
        with self.lock:
            self.open[request_id] = sock
            self.done[request_id] = threading.Event()
        try:
            connection.request('POST', '/mcp', body, headers)
            response = connection.getresponse()
        except (OSError, http.client.HTTPException):
            self.ended(request_id, connection)
            if request_id not in self.closed:
                raise
            return
        self.statuses[request_id] = response.status
        if initialize and response.getheader('Mcp-Session-Id'):
            self.session = response.getheader('Mcp-Session-Id')
        threading.Thread(target=self.follow, args=(request_id, connection, response, initialize),
                         daemon=True).start()

    def follow(self, request_id, connection, response, initialize: bool):
        """Read a request's answer: its JSON object, or its stream's events, each put to be read."""
        try:
            kind = (response.getheader('Content-Type') or '').split(';')[0]
            if kind == 'text/event-stream':
                data: list = []
                while True:
                    line = response.readline()
                    if not line:
                        break
                    line = line.rstrip(b'\r\n')
                    if line.startswith(b'data:'):
                        data.append(line[5:].lstrip(b' '))
                    elif not line and data:
                        self.incoming.put(json.loads(b'\n'.join(data)))
                        data = []
            else:
                body = response.read()
                if body:
                    answered = json.loads(body)
                    if initialize and 'result' in answered:
                        self.agreed = answered['result'].get('protocolVersion')
                    self.incoming.put(answered)
        except (OSError, ValueError, http.client.HTTPException) as error:
            if request_id not in self.closed:
                self.incoming.put(error)
        finally:
            self.ended(request_id, connection)

    def ended(self, request_id, connection):
        with self.lock:
            self.open.pop(request_id, None)
            done = self.done.get(request_id)
        connection.close()
        if done is not None:
            done.set()

    def cancel(self, request_id):
        """Close the stream of `request_id`, which cancels it in the second form. Only this side's half is closed,
        and the server's end of it awaited: once the server closes its own, it has taken the close for what it is."""
        with self.lock:
            sock = self.open.get(request_id)
            self.closed.add(request_id)
            done = self.done.get(request_id)
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_WR)
            except OSError:
                pass
        if done is not None and not done.wait(WAIT):
            raise AssertionError(f'The server did not end the stream of {request_id!r} in {WAIT} s')

    def delete(self) -> int:
        """End the first form's session; the status answered."""
        headers = self.headers({}, FIRST)
        del headers['Content-Type']
        status, _answered = self.post_now(b'', headers, 'DELETE')
        return status

    def close(self):
        if self.session is not None and not self.modern:
            try:
                self.delete()
            except OSError:
                pass
            self.session = None
        with self.lock:
            found = list(self.open)
        for request_id in found:
            self.cancel(request_id)


def header_value(value: str) -> str:
    """A value as a header of revision 2026-07-28 carries it: as it is when it can be, else in base64 between its
    marks."""
    plain = value.isascii() and value.isprintable() and value == value.strip()
    if plain and not (value.startswith('=?base64?') and value.endswith('?=')):
        return value
    return '=?base64?' + base64.b64encode(value.encode()).decode('ascii') + '?='
