"""MCP over Streamable HTTP: the daemon's second door for outside clients (step 5, WP-139), beside `tureen mcp`'s
line on the socket, served by the same server (`mcp.server`) to a caller of kind and profile `mcp` the daemon makes
itself. No widgets, and only the standard library: `http.server`'s threads, one for each TCP connection, as the
socket's own server has one for each connection (`engine.server`).

**Where.** One endpoint, `PATH`, on `ADDRESS` (127.0.0.1) alone, at the port it is given (`mcp_server.http_port`).

**The checks,** before anything is read of a request's body, each a refusal of its own: a `Host` that is not a
loopback name with this port (`127.0.0.1`, `localhost`, `[::1]`) is 421, a request meant for another server, which is
what a page reaching it by DNS rebinding sends (the specification names no status for it); an `Origin`, when sent, that
is not a loopback origin is 403, as the specification says; no bearer token, or another than the one the daemon holds
(`token()`, compared in constant time), is 401; a body over `BODY_MOST` (4 MiB) is 413. A refusal has a JSON-RPC error
with no id for its body and closes the connection. No cross-origin header is ever sent. Each kind of refusal is logged
once for each thing refused (a Host, an Origin, a token missing or wrong), never the token itself. A request's line and
headers come whole within `HEAD_SECONDS` and `HEAD_MOST` bytes (else the connection is cut, or 431), before anything is
checked; `Expect: 100-continue` is answered 100 only once the checks have passed.

**One message for each POST,** which takes `application/json` and must accept both `application/json` and
`text/event-stream` (else 415 and 406); a batch is refused as JSON-RPC's invalid request (400). A request answered at
once is answered as one JSON object; one answered later (a call) as an SSE stream of the messages about it, its response
last. A notification or a response is 202 Accepted. GET, and every other method but DELETE, is 405: Tureen sends
nothing a client did not ask for, so it offers no stream of its own, as the first form lets a server do and the second
requires.

**The form** is read from the `MCP-Protocol-Version` header. `jsonrpc.MODERN` (2026-07-28): no session, each request
served on a `server.Connection` of its own, which ends with its answer, its calls kept in the session of its client's
name (`server.Sessions`, the daemon's, shared with every `tureen mcp` connection). Its headers must say what the body
does (`Mcp-Method`, `Mcp-Name` for a call, a read or a task, the revision of `_meta`), else 400 with `HeaderMismatchError`; a
request whose `_meta` lacks a field the revision requires is 400 too, and a method the server does not have 404, as that
revision says, `initialize` among them (a method it removed), and one that needs a capability its client did not say it
has 400. Closing a request's stream cancels it, as that revision has it (basic/patterns/cancellation); a client
sends no `notifications/cancelled` and no response there. A revision of the first form (`jsonrpc.FIRST_FORM`), or none (the
revision `initialize` agreed): `initialize` opens a protocol session, one `server.Connection` and one Tureen session,
whose id (`Mcp-Session-Id`, unguessable) the response carries and every later request must give back (none: 400; one
not known, or ended: 404); DELETE ends it, and its calls with it. The server's own request of a call (elicitation) goes
on that call's stream, and the client's response comes as a POST. A stream the client closes there is not read as a
cancel, as revision 2025-11-25 says: `notifications/cancelled` cancels, and ends the call's stream with no response;
the stream cannot be resumed, so what the call says once its stream is closed is lost. At most `MOST_SESSIONS` are
kept: one more ends the one used least recently of those with nothing in progress (no stream open, no call waiting or
running, no agent's run it started under way), and is 503 when every one is busy. A later request's header, when it gives one, must be the revision
`initialize` agreed (else 400). Any other revision in the header is 400, naming those served (`jsonrpc.SUPPORTED`).

**An agent's run** a client starts (`mcp.agent_runs`) is under a lease in both forms, since a client may go and no
connection say so: with nobody asking after it for `agent_runs.LEASE_SECONDS` it is stopped, but one that is a task.

**Its life** is the daemon's to decide (`Door`): the listener is open while a client is attached to the daemon, HTTP is
switched on (`mcp_server.http`) and the daemon holds a token (`http_token`: none while the keyring is locked or absent),
and closed otherwise, every request it was answering
ended as a connection's end ends a line's (its calls stopped). An HTTP request does not keep the daemon alive.
"""
import base64
import binascii
import collections
import errno
import hashlib
import hmac
import http.server
import io
import logging
import secrets
import select
import socket
import socketserver
import threading
import time
from typing import Callable, Optional
from urllib.parse import urlsplit

from ..engine import wire
from ..engine.errors import EngineError, InvalidParamsError, InvalidRequestError
from ..engine.names import MCP
from ..engine.server import Caller
from ..settings_registry import DEFAULT_HTTP_PORT, MCP_HTTP, MCP_HTTP_PORT
from . import agent_runs, jsonrpc, server

log = logging.getLogger(__name__)

ADDRESS = '127.0.0.1'
PATH = '/mcp'
# The largest body a request may have (the SDKs' own bound).
BODY_MOST = 4 * 1024 * 1024
# The names a request may give its server by, each with the listener's port.
LOOPBACK_NAMES = ('127.0.0.1', 'localhost', '[::1]')
# The hosts an `Origin` may name, with any port, over http or https.
LOOPBACK_HOSTS = ('127.0.0.1', 'localhost', '::1')
SESSION, VERSION, METHOD, NAME = 'Mcp-Session-Id', 'MCP-Protocol-Version', 'Mcp-Method', 'Mcp-Name'
JSON, EVENTS = 'application/json', 'text/event-stream'
# TCP connections served at once; one more is closed as soon as it is taken.
MOST_CONNECTIONS = 64
# First-form sessions kept; one more ends the one used least recently.
MOST_SESSIONS = 64
# How long a connection may say nothing before it is closed, and a write may wait.
IDLE_SECONDS = 30.0
# How long a request's line and headers may take to come whole, from when they are awaited (a connection's accept, or
# the end of its last request), and how many bytes they may hold: a client that trickles them, or sends more, cannot
# hold one of the `MOST_CONNECTIONS` long nor much memory before its Host and token are looked at.
HEAD_SECONDS = 10.0
HEAD_MOST = 16 * 1024
# How often a stream with nothing to send looks whether its client has gone.
LOOK_SECONDS = 0.2
# How often the listener's loop looks whether it is to stop.
POLL_SECONDS = 0.1
# The most kinds of refusal (and what was refused) the log names while the listener is open: a flood is not logged.
MOST_LOGGED = 256
# A base64 header value, as revision 2026-07-28 carries a name a header cannot hold.
SENTINEL = ('=?base64?', '?=')

# Why `Listener.keep` kept no session.
STOPPED, FULL = 'stopped', 'full'

# The listener's state, as the daemon keeps it readable (`Door.state`, the daemon's `daemon/http`): with the keyring
# locked or absent there is no token, and the listener is not opened (WP-140).
OFF, UNUSED, NO_TOKEN, OPEN, PORT_IN_USE, FAILED = 'off', 'unused', 'noToken', 'open', 'portInUse', 'failed'
KEYRING_LOCKED, NO_KEYRING = 'keyringLocked', 'noKeyring'
STATES = (OFF, UNUSED, NO_TOKEN, KEYRING_LOCKED, NO_KEYRING, OPEN, PORT_IN_USE, FAILED)
# What `Door`'s `load` says of the keyring (`credentials.LOCKED`, `ABSENT`), as a state.
KEYRING_STATES = {'locked': KEYRING_LOCKED, 'absent': NO_KEYRING}


def caller() -> Caller:
    """Who an HTTP request is, which the daemon says and no client can: of kind and profile `mcp`, as `tureen mcp`'s
    connection is (`EngineService.bridge`). Never marked: the peer of a TCP connection is not looked at."""
    return Caller(MCP, MCP, False, 0, 'MCP over HTTP', '')


def loopback_host(value: Optional[str], port: int) -> bool:
    """Whether a `Host` header names this server: a loopback name with the listener's port."""
    return value is not None and value.strip().lower() in {f'{name}:{port}' for name in LOOPBACK_NAMES}


def loopback_origin(value: str) -> bool:
    """Whether an `Origin` header is a page of this computer's: http or https on a loopback host, any port."""
    try:
        found = urlsplit(value.strip())
        found.port  # a port that is not a number raises
    except ValueError:
        return False
    return (found.scheme in ('http', 'https') and found.hostname in LOOPBACK_HOSTS and not found.username
            and found.path in ('', '/') and not found.query and not found.fragment)


def bearer(value: Optional[str]) -> Optional[str]:
    """The token an `Authorization` header gives as `Bearer <token>`, or None."""
    scheme, _space, token = (value or '').strip().partition(' ')
    return token.strip() or None if scheme.lower() == 'bearer' else None


def same_token(given: Optional[str], held: Optional[str]) -> bool:
    """Whether the token given is the one held, compared in constant time; never with none held."""
    if not given or not held:
        return False
    # Digests of one length, so that the comparison says nothing of the token's length either.
    return hmac.compare_digest(hashlib.sha256(given.encode('utf-8', 'replace')).digest(),
                               hashlib.sha256(held.encode('utf-8', 'replace')).digest())


def header_value(value: str) -> Optional[str]:
    """A header's value as revision 2026-07-28 carries a name: as it is, or base64 between `SENTINEL`'s marks; None
    for one that cannot be read."""
    if value.startswith(SENTINEL[0]) and value.endswith(SENTINEL[1]) and len(value) >= sum(map(len, SENTINEL)):
        try:
            return base64.b64decode(value[len(SENTINEL[0]):-len(SENTINEL[1])], validate=True).decode('utf-8')
        except (binascii.Error, UnicodeDecodeError):
            return None
    return value


def accepts(value: Optional[str], media_type: str) -> bool:
    """Whether an `Accept` header takes `media_type`, by name or by a wildcard."""
    kind = media_type.split('/')[0]
    for part in (value or '').split(','):
        name = part.split(';')[0].strip().lower()
        if name in (media_type, f'{kind}/*', '*/*'):
            return True
    return False


def _is_response(message: dict) -> bool:
    return 'method' not in message


def _error(error: EngineError, request_id=None) -> dict:
    return jsonrpc.error_response(request_id, error)


class _Exchange:
    """One POST's answer while it is made: the messages about its request, in order, the last its response; `end`
    takes no more (its client went, or the listener closed)."""

    def __init__(self) -> None:
        self._cond = threading.Condition()
        self._messages: collections.deque = collections.deque()
        self.answered = False
        self.ended = False

    def put(self, message: dict) -> bool:
        """Take a message to send: False once the response was taken, or the exchange ended."""
        with self._cond:
            if self.answered or self.ended:
                return False
            self._messages.append(message)
            self.answered = _is_response(message)
            self._cond.notify_all()
            return True

    def end(self):
        with self._cond:
            self.ended = True
            self._cond.notify_all()

    def take(self, wait: float) -> tuple:
        """(the messages waiting, waiting up to `wait` seconds for one, and whether nothing more will come)."""
        with self._cond:
            if not self._messages and not self.answered and not self.ended and wait > 0:
                self._cond.wait(wait)
            messages = list(self._messages)
            self._messages.clear()
            return messages, self.answered or self.ended


class _Routed(server.Connection):
    """The server of a first-form session: each message goes on the stream of the request it is about, a response on
    its own request's, the rest by `about` (`server.Connection.send`); one about a request whose stream has gone is
    dropped."""

    def __init__(self, session: '_Session', *args):
        super().__init__(*args, leased=True)
        self.session = session

    def send(self, message: dict, about=None) -> bool:
        if _is_response(message):
            return self.session.answer(message)
        return self.session.tell(message, about)


class _Session:
    """A first-form protocol session: its id, its server (`_Routed`), and the stream open for each request of it
    being answered."""

    def __init__(self, listener: 'Listener'):
        self.id = secrets.token_urlsafe(32)
        self.used = time.monotonic()
        self._lock = threading.Lock()
        self._exchanges: dict = {}  # request id -> _Exchange
        self.connection = _Routed(self, listener.engine, listener.caller, lambda _message: False, listener.version,
                                  listener.sessions)

    def begin(self, request_id) -> Optional[_Exchange]:
        """The stream of a request, from before it is taken; None when one of its id is open."""
        with self._lock:
            if request_id in self._exchanges:
                return None
            made = self._exchanges[request_id] = _Exchange()
            return made

    def answer(self, message: dict) -> bool:
        with self._lock:
            exchange = self._exchanges.pop(message.get('id'), None) if jsonrpc.is_id(message.get('id')) else None
        return exchange is not None and exchange.put(message)

    def tell(self, message: dict, about) -> bool:
        with self._lock:
            exchange = self._exchanges.get(about) if jsonrpc.is_id(about) else None
        return exchange is not None and exchange.put(message)

    def forget(self, request_id, exchange: _Exchange):
        """The stream of `request_id` has ended or gone: what is said of its request from here on is dropped."""
        with self._lock:
            if self._exchanges.get(request_id) is exchange:
                del self._exchanges[request_id]
        exchange.end()

    def cancelled(self, params):
        """The client cancelled a request of the session: its stream ends with no response."""
        request_id = params.get('requestId') if isinstance(params, dict) else None
        with self._lock:
            exchange = self._exchanges.pop(request_id, None) if jsonrpc.is_id(request_id) else None
        if exchange is not None:
            exchange.end()

    def busy(self) -> bool:
        """Whether a request of the session is being answered or a call of it waits or runs (asked about, too), or an
        agent's run it started is under way: such
        a session is never ended to make room."""
        with self._lock:
            if self._exchanges:
                return True
        return len(self.connection.calls) > 0 or self.connection.agents.working()

    def close(self):
        """The session ends: its calls stop, as a line's connection's do, and its open streams end."""
        self.connection.close()
        with self._lock:
            exchanges = list(self._exchanges.values())
            self._exchanges.clear()
        for exchange in exchanges:
            exchange.end()


class _Server(http.server.ThreadingHTTPServer):
    """`http.server`'s threaded server, knowing its `Listener` and the connections it serves, so that a close ends them
    all; it looks up no name (`server_bind`)."""
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, listener: 'Listener', port: int):
        self.listener = listener
        self._lock = threading.Lock()
        self._open: set = set()
        super().__init__((ADDRESS, port), _Handler)

    def server_bind(self):
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = ADDRESS, self.server_address[1]

    def verify_request(self, request, client_address) -> bool:
        with self._lock:
            if len(self._open) >= MOST_CONNECTIONS:
                self.listener.refused('connections', '', f'{MOST_CONNECTIONS} are open')
                return False
            self._open.add(request)
            return True

    def process_request(self, request, client_address):
        thread = threading.Thread(target=self.process_request_thread, args=(request, client_address),
                                  name='TureenMcpHttpRequest', daemon=True)
        try:
            thread.start()
        except RuntimeError:
            log.exception('An HTTP connection could not be served')
            self.shutdown_request(request)

    def shutdown_request(self, request):
        with self._lock:
            self._open.discard(request)
        super().shutdown_request(request)

    def handle_error(self, request, client_address):
        log.info('An HTTP connection failed', exc_info=True)

    def close_all(self):
        with self._lock:
            found = list(self._open)
        for request in found:
            try:
                request.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


class Listener:
    """The HTTP endpoint on `port` of 127.0.0.1, serving MCP for `service` (`engine.calls.EngineService`: its engine,
    version and second-form sessions) to requests that give `token()`. `start` binds (OSError when it cannot); `stop`
    closes it, ending every session and every request in progress."""

    def __init__(self, service, token: Callable[[], Optional[str]], port: int):
        self.engine, self.version, self.sessions = service.engine, service.version, service.mcp_sessions
        self.token = token
        self.caller = caller()
        self._lock = threading.Lock()
        self._sessions: dict = {}  # session id -> _Session
        self._passing: set = set()  # the second form's connections, one for each request being answered
        self._logged: set = set()
        self._stopped = False
        self._server = _Server(self, port)
        self.port = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever, kwargs={'poll_interval': POLL_SECONDS},
                                        name='TureenMcpHttp', daemon=True)

    def start(self) -> 'Listener':
        self._thread.start()
        log.info('MCP over HTTP listens on http://%s:%s%s', ADDRESS, self.port, PATH)
        return self

    @property
    def url(self) -> str:
        return f'http://{ADDRESS}:{self.port}{PATH}'

    def stop(self):
        """Take no more connections, then end every session (its calls stopped) and every request being answered."""
        with self._lock:
            if self._stopped:
                return
            self._stopped = True
            sessions, passing = list(self._sessions.values()), list(self._passing)
            self._sessions.clear()
            self._passing.clear()
        if self._thread.is_alive():
            self._server.shutdown()
        self._server.server_close()
        for session in sessions:
            session.close()
        for connection in passing:
            connection.close()
        self._server.close_all()
        log.info('MCP over HTTP no longer listens on %s:%s', ADDRESS, self.port)

    def refused(self, kind: str, what: str, why: str):
        """Log a refusal once for each kind and thing refused while the listener is open, never what a token was."""
        with self._lock:
            key = (kind, what)
            if key in self._logged or len(self._logged) >= MOST_LOGGED:
                return
            self._logged.add(key)
            last = len(self._logged) == MOST_LOGGED
        log.warning('MCP over HTTP refused a request: %s%s', why,
                    '; further refusals are not logged' if last else '')

    # First-form sessions.

    def keep(self, session: _Session) -> Optional[str]:
        """Keep a session `initialize` opened: None once kept, else why not (`STOPPED`, the listener has stopped;
        `FULL`, `MOST_SESSIONS` are kept and every one is busy). When as many are kept, the least used of those not
        busy goes; a busy one never does."""
        with self._lock:
            if self._stopped:
                return STOPPED
            gone = None
            if len(self._sessions) >= MOST_SESSIONS:
                idle = [found for found in self._sessions.values() if not found.busy()]
                if not idle:
                    return FULL
                gone = min(idle, key=lambda found: found.used)
                del self._sessions[gone.id]
            self._sessions[session.id] = session
        if gone is not None:
            log.info('An MCP session over HTTP was ended: %s are kept at most', MOST_SESSIONS)
            gone.close()
        return None

    def session(self, session_id: str) -> Optional[_Session]:
        with self._lock:
            found = self._sessions.get(session_id)
            if found is not None:
                found.used = time.monotonic()
            return found

    def end(self, session_id: str) -> bool:
        with self._lock:
            found = self._sessions.pop(session_id, None)
        if found is not None:
            found.close()
        return found is not None

    # The second form's connections, one for each request.

    def passing(self, connection: server.Connection) -> bool:
        with self._lock:
            if self._stopped:
                return False
            self._passing.add(connection)
            return True

    def passed(self, connection: server.Connection):
        with self._lock:
            self._passing.discard(connection)
        connection.close()


class _Refusal(Exception):
    def __init__(self, status: int, error: EngineError, request_id=None, headers=()):
        super().__init__(error.message)
        self.status, self.error, self.request_id, self.headers = status, error, request_id, headers


class _Handler(http.server.BaseHTTPRequestHandler):
    """One TCP connection's requests, in turn."""
    protocol_version = 'HTTP/1.1'
    timeout = IDLE_SECONDS
    server: _Server

    _expecting = False  # the request said `Expect: 100-continue`, and no 100 was sent yet

    def version_string(self) -> str:
        return 'Tureen'

    def handle_one_request(self):
        """`http.server`'s, but for the request's line and headers, which are read whole first (`_head`) and only
        then parsed; no 100 Continue is sent until the checks have passed (`handle_expect_100`, `_body`)."""
        self._expecting = False
        # What `parse_request` would set, for a refusal sent before it runs.
        self.command, self.request_version, self.requestline, self.close_connection = None, 'HTTP/1.1', '', True
        head = self._head()
        if head is None:
            self.close_connection = True
            return
        reader, self.rfile = self.rfile, io.BytesIO(head)
        try:
            self.raw_requestline = self.rfile.readline(HEAD_MOST + 1)
            parsed = self.parse_request()
        finally:
            self.rfile = reader
        if not parsed:
            return
        method = getattr(self, f'do_{self.command}', None)
        if method is None:
            self.send_error(501, f'Not implemented: {self.command[:20]}')
            return
        try:
            method()
            self.wfile.flush()
        except TimeoutError:
            self.close_connection = True

    def _head(self) -> Optional[bytes]:
        """A request's line and headers, up to the empty line that ends them: within `HEAD_SECONDS` of awaiting them,
        else the connection is cut (a refusal when something had come), and at most `HEAD_MOST` bytes, else 431. None
        when there is no request to serve."""
        lock, state = threading.Lock(), {'done': False, 'cut': False}

        def too_slow():
            with lock:
                if state['done']:
                    return
                state['cut'] = True
            try:
                self.connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        timer = threading.Timer(HEAD_SECONDS, too_slow)
        timer.daemon = True
        timer.start()
        lines: list = []
        size = 0
        try:
            while True:
                line = self.rfile.readline(HEAD_MOST + 1 - size)
                if not line:
                    return None
                size += len(line)
                if size > HEAD_MOST:
                    with lock:
                        state['done'] = True
                    self.listener.refused('head', '', f'its request line and headers were over {HEAD_MOST} bytes')
                    self._reply(431, _error(InvalidRequestError(
                        f'Request header fields too large: at most {HEAD_MOST} bytes')), close=True)
                    return None
                lines.append(line)
                if line in (b'\r\n', b'\n') and len(lines) > 1:
                    return b''.join(lines)
        except OSError:
            return None
        finally:
            with lock:
                state['done'] = True
                cut = state['cut']
            timer.cancel()
            if cut and size:
                self.listener.refused('slow', '', f'its request line and headers took over {HEAD_SECONDS:g} s')

    def handle_expect_100(self) -> bool:
        """`Expect: 100-continue`: the 100 is sent once the request has passed its checks, before its body is read
        (`_body`), never before; a refusal comes instead of it."""
        self._expecting = True
        return True

    def log_message(self, format, *args):
        log.debug('HTTP: ' + format, *args)

    @property
    def listener(self) -> Listener:
        return self.server.listener

    def send_error(self, code, message=None, explain=None):
        """`http.server`'s own refusals (a request line or a header that cannot be read): no page, the connection
        closed."""
        self._reply(code, _error(InvalidRequestError(message or 'The request cannot be read')), close=True)

    # The methods.

    def do_POST(self):
        self._guarded(self._post)

    def do_DELETE(self):
        self._guarded(self._delete)

    def do_GET(self):
        self._guarded(self._not_allowed)

    do_HEAD = do_PUT = do_PATCH = do_OPTIONS = do_GET

    def _guarded(self, then: Callable[[], None]):
        try:
            self._check()
            then()
        except _Refusal as refusal:
            self._reply(refusal.status, _error(refusal.error, refusal.request_id), refusal.headers,
                        close=refusal.status != 200)
        except (BrokenPipeError, ConnectionResetError, socket.timeout):
            self.close_connection = True

    def _check(self):
        """The checks every request passes before its body is read: Host, Origin, token, path."""
        hosts = self.headers.get_all('Host') or []
        if len(hosts) != 1 or not loopback_host(hosts[0], self.listener.port):
            said = ', '.join(hosts)[:200]
            self.listener.refused('host', said, f'the Host {said!r} is not a loopback name with port '
                                                f'{self.listener.port}')
            raise _Refusal(421, InvalidRequestError('Misdirected request: the Host is not this server'))
        origin = self.headers.get('Origin')
        if origin is not None and not loopback_origin(origin):
            self.listener.refused('origin', origin[:200], f'the Origin {origin[:200]!r} is not of this computer')
            raise _Refusal(403, InvalidRequestError('Forbidden: the Origin is not of this computer'))
        given = bearer(self.headers.get('Authorization'))
        if not same_token(given, self.listener.token()):
            how = 'missing' if given is None else 'wrong'
            self.listener.refused('token', how, f'its bearer token was {how}')
            raise _Refusal(401, InvalidRequestError('Unauthorized: a bearer token is needed'),
                           headers=(('WWW-Authenticate', 'Bearer'),))
        if urlsplit(self.path).path != PATH:
            raise _Refusal(404, InvalidRequestError(f'Not found: the MCP endpoint is {PATH}'))

    def _not_allowed(self):
        raise _Refusal(405, InvalidRequestError('Method not allowed: this endpoint takes POST and DELETE'),
                       headers=(('Allow', 'POST, DELETE'),))

    # Writing.

    def _reply(self, status: int, body: Optional[dict] = None, headers=(), close=False):
        data = b'' if body is None else self._encoded(body)
        if close:
            self.close_connection = True
        self.send_response(status)
        for name, value in headers:
            self.send_header(name, value)
        if body is not None:
            self.send_header('Content-Type', JSON)
        self.send_header('Content-Length', str(len(data)))
        if close:
            self.send_header('Connection', 'close')
        self.end_headers()
        if data and self.command != 'HEAD':
            self.wfile.write(data)

    def _encoded(self, message: dict) -> bytes:
        """A message as one line; a result that cannot be written becomes an internal error."""
        try:
            return jsonrpc.encode(message, wire.ANSWER_LIMIT)
        except ValueError:
            log.exception('A message could not be written')
            if _is_response(message) and jsonrpc.is_id(message.get('id')):
                return jsonrpc.encode(_error(EngineError('Internal error'), message['id']))
            raise

    def _gone(self) -> bool:
        """Whether the client has closed its end of the connection."""
        poller = select.poll()
        poller.register(self.connection, select.POLLRDHUP | select.POLLHUP | select.POLLERR)
        return bool(poller.poll(0))

    def _answer(self, exchange: _Exchange, modern: bool):
        """Answer a request from its exchange: one JSON object when its response came at once and alone; else an SSE
        stream of what is said about it until its response, which ends it, or until it ends with none (cancelled, or
        the listener closed). A client that closes the stream ends the exchange; what that means is the caller's."""
        messages, done = exchange.take(0.0)
        if done and len(messages) == 1 and _is_response(messages[0]):
            error = messages[0].get('error') or {}
            statuses = {-32601: 404, jsonrpc.MissingRequiredClientCapabilityError.code: 400} if modern else {}
            self._reply(next((status for code, status in statuses.items() if code == error.get('code')), 200),
                        messages[0])
            return
        self.close_connection = True
        self.send_response(200)
        self.send_header('Content-Type', EVENTS)
        self.send_header('Cache-Control', 'no-cache')
        self.send_header('X-Accel-Buffering', 'no')
        self.send_header('Connection', 'close')
        self.end_headers()
        try:
            while True:
                for message in messages:
                    self.wfile.write(b'event: message\ndata: ' + self._encoded(message)[:-1] + b'\n\n')
                if done:
                    return
                if self._gone():
                    raise ConnectionResetError('The client closed the stream')
                messages, done = exchange.take(LOOK_SECONDS)
        except (OSError, ValueError):
            exchange.end()

    # POST.

    def _post(self):
        if not self._takes(JSON):
            raise _Refusal(415, InvalidRequestError(f'Unsupported media type: the body is {JSON}'))
        accept = self.headers.get('Accept')
        if not accepts(accept, JSON) or not accepts(accept, EVENTS):
            raise _Refusal(406, InvalidRequestError(f'Not acceptable: the client accepts {JSON} and {EVENTS}'))
        body = self._body()
        try:
            message = jsonrpc.parse(body)
        except EngineError as error:
            raise _Refusal(400, error) from None
        request_id = message.id if message.kind == jsonrpc.REQUEST else None
        version = self.headers.get(VERSION)
        if version is not None:
            version = version.strip()
        if version in jsonrpc.MODERN:
            self._modern(message, body, version, request_id)
        elif version is None or version in jsonrpc.FIRST_FORM:
            self._first(message, body, version, request_id)
        else:
            raise _Refusal(400, jsonrpc.UnsupportedProtocolVersionError(version, jsonrpc.SUPPORTED),
                           request_id)

    def _takes(self, media_type: str) -> bool:
        return (self.headers.get('Content-Type') or '').split(';')[0].strip().lower() == media_type

    def _body(self) -> bytes:
        if self.headers.get('Transfer-Encoding'):
            raise _Refusal(411, InvalidRequestError('Length required: a body is sent with its Content-Length'))
        try:
            length = int(self.headers.get('Content-Length', ''))
        except ValueError:
            raise _Refusal(411, InvalidRequestError('Length required: a body is sent with its Content-Length')) \
                from None
        if length < 0:
            raise _Refusal(400, InvalidRequestError('The Content-Length is not a length'))
        if length > BODY_MOST:
            self.listener.refused('size', '', f'a body of {length} bytes is over {BODY_MOST}')
            raise _Refusal(413, InvalidRequestError(f'Content too large: a body holds at most {BODY_MOST} bytes'))
        if self._expecting:  # only now, its checks passed, is the client asked for its body
            self._expecting = False
            self.send_response_only(100)
            self.end_headers()
        body = self.rfile.read(length)
        if len(body) < length:
            raise ConnectionResetError('The body was cut short')
        return body

    # The first form.

    def _first(self, message, body: bytes, version: Optional[str], request_id):
        if message.kind == jsonrpc.REQUEST and message.method == server.INITIALIZE:
            self._initialize(body, request_id)
            return
        if server.is_modern(message):
            raise _Refusal(400, jsonrpc.HeaderMismatchError(
                f'The request is of revision {jsonrpc.MODERN[0]}; its {VERSION} header says '
                f'{version or "nothing"}'), request_id)
        session = self._session(request_id)
        agreed = session.connection.agreed
        if version is not None and agreed is not None and version != agreed:
            raise _Refusal(400, InvalidRequestError(f'Bad request: {VERSION} is {version}; this session agreed '
                                                    f'{agreed}'), request_id)
        if message.kind != jsonrpc.REQUEST:
            session.connection.take(body)
            if message.kind == jsonrpc.NOTIFICATION and message.method == jsonrpc.CANCELLED:
                session.cancelled(message.params)
            self._reply(202)
            return
        exchange = session.begin(request_id)
        if exchange is None:
            raise _Refusal(200, InvalidRequestError('The id is already in use in this session'), request_id)
        try:
            session.connection.take(body)
            self._answer(exchange, False)  # a stream closed does not cancel its request in this form
        finally:
            session.forget(request_id, exchange)

    def _session(self, request_id) -> _Session:
        session_id = self.headers.get(SESSION)
        if session_id is None:
            raise _Refusal(400, InvalidRequestError(f'Bad request: {SESSION} is needed, from initialize'), request_id)
        found = self.listener.session(session_id.strip())
        if found is None:
            raise _Refusal(404, InvalidRequestError('Not found: no such session; initialize again'), request_id)
        return found

    def _initialize(self, body: bytes, request_id):
        session = _Session(self.listener)
        exchange = session.begin(request_id)
        assert exchange is not None
        session.connection.take(body)
        messages, _done = exchange.take(0.0)
        answered = messages[-1] if messages else _error(EngineError('Internal error'), request_id)
        if 'result' not in answered:
            session.close()
            self._reply(200, answered)
            return
        why = self.listener.keep(session)
        if why is not None:
            session.close()
            if why == FULL:
                self.listener.refused('sessions', '', f'{MOST_SESSIONS} sessions are kept and every one is busy')
                raise _Refusal(503, InvalidRequestError(
                    f'Service unavailable: {MOST_SESSIONS} sessions are open and busy; try again later'), request_id)
            raise _Refusal(503, InvalidRequestError('Service unavailable: the listener is closing'), request_id)
        self._reply(200, answered, ((SESSION, session.id),))

    def _delete(self):
        session_id = self.headers.get(SESSION)
        if session_id is None:
            raise _Refusal(400, InvalidRequestError(f'Bad request: {SESSION} names the session to end'))
        if not self.listener.end(session_id.strip()):
            raise _Refusal(404, InvalidRequestError('Not found: no such session'))
        self._reply(204)

    # The second form.

    def _modern(self, message, body: bytes, version: str, request_id):
        if message.kind == jsonrpc.RESPONSE:
            raise _Refusal(400, InvalidRequestError(f'A client sends no response in revision {version}'))
        if message.kind == jsonrpc.NOTIFICATION:
            self._reply(202)  # none is defined over HTTP in this revision: a request is cancelled by its stream
            return
        self._headers_fit(message, version, request_id)
        exchange = _Exchange()
        connection = server.Connection(self.listener.engine, self.listener.caller, exchange.put, self.listener.version,
                                       self.listener.sessions, leased=True, lasting=False)
        if not self.listener.passing(connection):
            connection.close()
            raise _Refusal(503, InvalidRequestError('Service unavailable: the listener is closing'), request_id)
        try:
            connection.take(body)
            self._answer(exchange, True)
        finally:
            self.listener.passed(connection)  # closed: a call still open, its stream closed by its client, is stopped

    def _headers_fit(self, message, version: str, request_id):
        """What a second-form request's headers say is what its body does, and its `_meta` holds what the revision
        requires: else 400, as the revision says."""
        def mismatch(words: str):
            return _Refusal(400, jsonrpc.HeaderMismatchError(f'Header mismatch: {words}'), request_id)
        said = self.headers.get(METHOD)
        if said is None or said.strip() != message.method:
            raise mismatch(f'{METHOD} is {said!r}, the body\'s method {message.method!r}')
        params = message.params if isinstance(message.params, dict) else None
        if params is None:
            raise _Refusal(400, InvalidParamsError('params is an object'), request_id)
        named = {server.CALL: 'name', server.READ: 'uri',
                 **dict.fromkeys(agent_runs.TASK_METHODS, 'taskId')}.get(message.method)
        if named is not None and isinstance(params.get(named), str):
            given = self.headers.get(NAME)
            if given is None or header_value(given.strip()) != params[named]:
                raise mismatch(f'{NAME} does not give the body\'s {named}')
        meta = params.get('_meta')
        found = meta.get(jsonrpc.META_VERSION) if isinstance(meta, dict) else None
        if isinstance(found, str) and found != version:
            raise mismatch(f'{VERSION} is {version}, the body\'s revision {found}')
        try:
            server.client_of(params)
        except EngineError as error:
            raise _Refusal(400, server.modern_error(error), request_id) from None


class Door:
    """The listener as the daemon keeps it: open while `in_use()` (a client is attached to the daemon), HTTP is switched
    on (`mcp_server.http`) and `token()` gives a token, on the port the settings name (`mcp_server.http_port`); closed
    otherwise. `poke` asks it to look again, which it does on a thread of its own, so that no caller waits for a bind or
    a close: as a client attaches or leaves, and as either setting changes. `state` says how it is (`STATES`), for the
    daemon to show: a port in use or a bind that failed leaves HTTP off, said once in the log, until something changes.
    `load()`, when given, is asked before the token each time HTTP is on and in use, for the token to be read from the
    keyring or made (`http_token.HttpToken.load`): it says None, or why the keyring could not (`KEYRING_STATES`).
    `changed(state)` is called on the door's thread each time the state changes."""

    def __init__(self, service, token: Callable[[], Optional[str]], in_use: Callable[[], bool],
                 load: Optional[Callable[[], Optional[str]]] = None):
        self.service, self.token, self.in_use, self.load = service, token, in_use, load
        self.changed: Callable[[dict], None] = lambda state: None
        self._cond = threading.Condition()
        self._poked = False
        self._stopped = False
        self._listener: Optional[Listener] = None
        self._state: dict = {'state': OFF, 'port': None}
        self._thread = threading.Thread(target=self._run, name='TureenMcpHttpDoor', daemon=True)

    def start(self) -> 'Door':
        self._thread.start()
        self.poke()
        return self

    def poke(self):
        with self._cond:
            self._poked = True
            self._cond.notify_all()

    def state(self) -> dict:
        with self._cond:
            return dict(self._state)

    def stop(self, deadline: float = 5.0):
        """Close the listener and look no more; its requests end as it closes."""
        with self._cond:
            self._stopped = True
            self._cond.notify_all()
        if self._thread.is_alive() and self._thread is not threading.current_thread():
            self._thread.join(deadline)
        self._close()

    def _run(self):
        while True:
            with self._cond:
                while not self._poked and not self._stopped:
                    self._cond.wait()
                if self._stopped:
                    return
                self._poked = False
            try:
                self._settle()
            except Exception:
                log.exception('MCP over HTTP could not be opened or closed')

    def _wanted(self) -> tuple:
        """(on, port) as the settings say now; off when they cannot be read."""
        try:
            values = self.service.engine.get_settings({'keys': [MCP_HTTP, MCP_HTTP_PORT]})['values']
        except EngineError:
            return False, None
        port = values[MCP_HTTP_PORT]['value']
        return bool(values[MCP_HTTP]['value']), port if isinstance(port, int) else DEFAULT_HTTP_PORT

    def _settle(self):
        on, port = self._wanted()
        if not on:
            state = OFF
        elif not self.in_use():
            state = UNUSED
        elif self.load is not None and (why := self.load()) is not None:
            state = KEYRING_STATES.get(why, KEYRING_LOCKED)
        elif self.token() is None:
            state = NO_TOKEN
        else:
            state = OPEN
        listener = self._listener
        if listener is not None and (state != OPEN or listener.port != port):
            self._close()
        made: dict = {'state': state, 'port': port}
        if state == OPEN and self._listener is None:
            made = self._open(port)
        elif state == OPEN:
            made = {'state': OPEN, 'port': port}
        with self._cond:
            before, self._state = self._state, made
        if made != before:
            self._said(made)
            self.changed(dict(made))

    def _open(self, port: int) -> dict:
        try:
            listener = Listener(self.service, self.token, port)
        except OSError as error:
            if error.errno == errno.EADDRINUSE:
                return {'state': PORT_IN_USE, 'port': port}
            return {'state': FAILED, 'port': port, 'message': error.strerror or str(error)}
        with self._cond:
            if self._stopped:
                listener.stop()
                return {'state': OFF, 'port': port}
            self._listener = listener
        listener.start()
        return {'state': OPEN, 'port': port}

    def _close(self):
        with self._cond:
            listener, self._listener = self._listener, None
        if listener is not None:
            listener.stop()

    @staticmethod
    def _said(state: dict):
        found, port = state['state'], state['port']
        if found == PORT_IN_USE:
            log.warning('MCP over HTTP is off: port %s of %s is in use', port, ADDRESS)
        elif found == FAILED:
            log.warning('MCP over HTTP is off: port %s of %s could not be opened (%s)', port, ADDRESS,
                        state.get('message'))
        elif found == NO_TOKEN:
            log.info('MCP over HTTP stays closed: there is no token')
        elif found == KEYRING_LOCKED:
            log.warning('MCP over HTTP is off: the keyring is locked, so its token cannot be read')
        elif found == NO_KEYRING:
            log.warning('MCP over HTTP is off: no keyring could be reached to keep its token')
        elif found == UNUSED:
            log.info('MCP over HTTP is closed while no client is attached')
        elif found == OFF:
            log.info('MCP over HTTP is off')
