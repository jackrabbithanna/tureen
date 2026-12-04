"""A scripted MCP client for the tests: it reaches a daemon's socket as `tureen mcp` does (the bridge's opening, then
MCP's lines), sends lines of its own making and reads what comes back, checking every message the server writes
against the specification's schema (`mcp_schema.check_answer`) before a test sees it. Every read has a deadline.

It speaks either form, by its `revision`: the first (`mcp_schema.LATEST`, which opens with `initialize`) or the second
(`mcp_schema.MODERN`), in which each request it sends carries its revision, capabilities and client name (`name`,
none when None) in `_meta`, and each result's fields of that form (`resultType`, the server in `_meta`, the caching
hints) are checked and set aside in `envelopes`, so that a test reads the same result in both forms. A request may be
sent in the other form (`form=`), or as it is given (`raw=True`). A request of the server's (the first form's
`elicitation/create`) is kept in `asked` as it is read, and answered with `respond`.
"""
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
        self.revision, self.name = revision, name
        self.capabilities: dict = {}  # the second form's, sent with each request
        self.revisions: dict = {}  # id -> the revision of the request sent with it
        self.envelopes: dict = {}  # id -> the second form's fields set aside from its result
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(WAIT)
        self.sock.connect(path)
        self.sock.sendall(bridge.opening_line(version))
        self.reader = self.sock.makefile('rb')
        self.accepted = json.loads(self.reader.readline())
        self.methods: dict = {}  # id -> the method of the request sent with it
        self.ids = 0
        self.lock = threading.Lock()
        self.incoming: queue.Queue = queue.Queue()
        self.notices: list = []
        self.asked: list = []  # the server's requests, as read
        self.answers: dict = {}  # id -> a response read while waiting for another
        threading.Thread(target=self._read, daemon=True).start()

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
                method == 'tools/call' and result['resultType'] == mcp_schema.INPUT_REQUIRED), result
            info = result['_meta'][jsonrpc.META_SERVER]
            assert (info['name'], info['title']) == (mcp_server.NAME, mcp_server.TITLE), result
            hints = (result.get('ttlMs'), result.get('cacheScope'))
            assert hints == mcp_server.CACHE.get(method, (None, None)), (method, hints)
            self.envelopes[request_id] = {key: result.pop(key) for key in ENVELOPE if key in result}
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
