"""The socket's server half: listens on a Unix socket, reads each connection's lines, dispatches its calls by a
table, and writes back what they give, never waiting for a reader.

Threads. One listens. Each connection has a reader, which takes `initialize` and cancels itself and starts a
thread for every other request (at most `MOST_CALLS` at once on a connection), and a writer, which empties
the connection's outgoing queue onto the socket. Nothing else writes to a socket: whatever produces a message
(a call's thread, the thread the engine gives each stream's reader) puts its line in that queue. The queue
holds `queue_limit` bytes; a producer waits for room at most `stall_seconds`, and a socket that takes
nothing for as long closes the connection too. The engine itself never waits: it puts into its own queue for
each reader (`feed.Outbox`), whose thread is the one that may wait here, and closes a reader whose queue
piles up. So a reader that falls behind is disconnected, never waited for, and joins again by number; a
reader that reads gets a long replay at the socket's pace.

What is served is a `Service`: its table of `Method`s, which says of every call whether it writes, and its
`initialize`. A connection whose peer descends from this process is marked, and its calls that write are
refused for its whole life (`ClientNotPermittedError`). The run such a peer works for is looked up as it connects
(`Caller.run`), where the server was given who knows it (`run_of`).

A connection whose first line is the bridge's opening (`names.BRIDGE`, from `tureen mcp`) is the service's to take
or refuse (`Service.bridge`), and is answered with one line of the opening's own. Once taken it carries MCP's lines:
none of the engine's calls and none of its notices. Each line on it, read whole, goes to the service's MCP side, made
for the connection's caller (`Service.mcp`, an `McpSide`), which parses and answers it; the side is closed as the
connection ends. A line over the limit is answered as MCP has it, with no id.
"""
import errno
import itertools
import json
import logging
import os
import select
import socket
import stat
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Any, Callable, NamedTuple, Optional, Protocol

from . import peer as peers
from . import wire
from .errors import (ClientNotPermittedError, EngineError, InvalidRequestError, MethodNotFoundError,
                     UnsupportedOperationError)
from .names import ACCEPTED, BRIDGE, BRIDGE_MCP, MARKED, REFUSED

log = logging.getLogger(__name__)

READ, WRITE, WINDOW = 'read', 'write', 'window'
# Who may call: anyone; a connection that is not marked; one that is not marked and says it is the window.
ACCESS = (READ, WRITE, WINDOW)

INITIALIZE = 'initialize'
CANCELLED = 'notifications/cancelled'
# Sent once a stream's request is taken, before or among its items: a client learns its subscription is open, as
# a refusal comes as the response. A stream that has ended by then sends its response instead. Beside `requestId`
# it carries what the method put in `Stream.opened` (the engine's streams: `replayed`, how many items come first
# from the log).
OPENED = 'notifications/stream/opened'
# The longest path of a Unix socket, in bytes, with the NUL the kernel adds.
PATH_LIMIT = 108

QUEUE_LIMIT = 8 * 1024 * 1024
STALL_SECONDS = 10.0
# How long a connection may take to send `initialize`.
INITIALIZE_SECONDS = 10.0
MOST_CALLS = 32
MOST_STREAMS = 256
# Connections open at once; one more is closed as soon as it is taken.
MOST_CONNECTIONS = 128
# How long the reader waits for a call's slot before it looks again at whether the connection has gone.
SLOT_SECONDS = 0.1
# What the listener waits after `accept` fails (file descriptors used up, a connection aborted), doubling to the
# most, before it tries again.
RETRY_SECONDS, MOST_RETRY_SECONDS = 0.05, 1.0
STOP_SECONDS = 5.0
# The most a stop waits, within its deadline, for each connection to write what it has queued (a stream's last
# answer among it) before it is cut: a client that reads nothing holds the stop no longer.
DRAIN_SECONDS = 2.0
READ_SIZE = 65536
# How often the listener of a socket handed to this process looks whether the server is stopping.
PASSED_POLL_SECONDS = 0.2
# The longest first line read as the bridge's opening: a longer one is read as JSON-RPC.
OPENING_LIMIT = 4096


@dataclass(frozen=True)
class Method:
    """One call of the table. `call(caller, params)` gives the result; a stream's `call(caller, params, stream)`
    gives a function that ends it. `access` is one of `ACCESS`: a method cannot be added without saying."""
    name: str
    access: str
    call: Callable
    stream: bool = False

    def __post_init__(self):
        if self.access not in ACCESS:
            raise ValueError(f'{self.name}: access is one of {ACCESS}, not {self.access!r}')


def access_refusal(access: str, caller: 'Caller') -> Optional[ClientNotPermittedError]:
    """Why `caller` may not make a call of this access, or None when it may."""
    if access != READ and caller.marked:
        return ClientNotPermittedError('This connection comes from a process Tureen started; it may only read', {'reason': MARKED})
    if access == WINDOW and caller.kind != 'window':
        return ClientNotPermittedError('Only the window may make this call')
    return None


class Methods:
    """The table a server dispatches by. Later calls are added to it, not to the transport."""

    def __init__(self, methods=()):
        self._methods: dict = {}
        for method in methods:
            self.add(method)

    def add(self, method: Method):
        if not isinstance(method, Method):
            raise TypeError('A method is a Method')
        if method.name in self._methods or method.name == INITIALIZE:
            raise ValueError(f'{method.name} is already in the table')
        self._methods[method.name] = method

    def get(self, name: str) -> Optional[Method]:
        return self._methods.get(name)

    def __iter__(self):
        return iter(list(self._methods.values()))


class Caller(NamedTuple):
    """Who a connection says it is, and what this process found: `marked` when its peer descends from us, and `run`, the
    run whose command it is or was started by, None where there is none and where it cannot be told, with `given_plans`, whether
    the agent of it that asked for the command is given the plans of its project (`peer.ForRun`). The server alone sets those two
    (`_Connection._found`): nothing a connection says of itself counts."""
    kind: str
    profile: str
    marked: bool
    pid: int
    name: str = ''
    version: str = ''
    run: Optional[str] = None
    given_plans: bool = False


class McpSide(Protocol):
    """What serves a bridged connection (`Service.mcp`): `take` each line it sends, whole and without its newline, on
    the connection's reader, never waiting long; `close` once, when the connection has ended."""

    def take(self, line: bytes) -> None: ...

    def close(self) -> None: ...


class Service:
    """What a server serves: a table, and the opening of a connection. See `calls.EngineService`."""

    methods: Methods

    def initialize(self, params: Any, marked: bool, pid: int) -> tuple:
        """(Caller, result) for `initialize`'s params, or raise the EngineError that refuses it."""
        raise NotImplementedError

    def attached(self, caller: Caller, notify: Callable[[str, Any], bool],
                 close: Callable[[str], None]) -> Optional[Callable[[], None]]:
        """A connection is open: start what it is sent unasked (`notify`), and `close(reason)` the connection if
        that cannot go on. Returns what ends it, or None."""
        return None

    def bridge(self, opening: dict, marked: bool, pid: int) -> tuple:
        """(Caller, result, what ends it or None) for the bridge's opening line, `opening`; or raise the EngineError
        that refuses it. A bridged connection has no calls and is told nothing."""
        raise UnsupportedOperationError('This service takes no bridge')

    def mcp(self, caller: Caller, send: Callable[[dict], bool]) -> McpSide:
        """The MCP side of a bridged connection whose caller is `caller`, answering with `send` (`mcp.server`); or
        raise, and the bridge is refused."""
        raise UnsupportedOperationError('This service serves no MCP')


def opening_of(line: bytes) -> Optional[dict]:
    """The bridge's opening, when `line` is one: a short JSON object with `names.BRIDGE` and no `jsonrpc`."""
    if len(line) > OPENING_LIMIT or b'"jsonrpc"' in line:
        return None
    try:
        value = json.loads(line)
    except (ValueError, RecursionError):
        return None
    return value if isinstance(value, dict) and BRIDGE in value and 'jsonrpc' not in value else None


def check_path(path: str) -> str:
    """The socket's path, refused with a clear ValueError when the kernel cannot hold it."""
    if len(os.fsencode(path)) >= PATH_LIMIT:
        raise ValueError(f'The socket path is {len(os.fsencode(path))} bytes; a Unix socket takes at most '
                         f'{PATH_LIMIT - 1}: {path}')
    return path


def own_folder(path: str):
    """The socket's folder: made for the user alone, or refused when it exists and others may enter it."""
    folder = os.path.dirname(os.path.abspath(path))
    try:
        os.mkdir(folder, 0o700)
        os.chmod(folder, 0o700)  # mkdir's mode is narrowed by the umask, never widened; make it exact
    except FileExistsError:
        pass
    found = os.lstat(folder)
    if not stat.S_ISDIR(found.st_mode) or found.st_uid != os.geteuid() or found.st_mode & 0o077:
        raise PermissionError(f'The socket folder must be a folder of this user that only it may enter: {folder}')


class _Outgoing:
    """A connection's lines waiting for the socket, bounded in bytes. `put` waits for room at most its patience."""

    def __init__(self, limit: int):
        self._limit = limit
        self._lines: deque = deque()
        self._size = 0
        self._cond = threading.Condition()
        self.closed = False
        self.finishing = False  # what is queued is written, and nothing more is taken

    def put(self, line: bytes, patience: float) -> bool:
        """Queue a line, waiting at most `patience` seconds for room; False when closed, or still full then.
        One line is always taken into an empty queue."""
        end = time.monotonic() + patience
        with self._cond:
            while self._lines and self._size + len(line) > self._limit and not self.closed and not self.finishing:
                left = end - time.monotonic()
                if left <= 0:
                    return False
                self._cond.wait(left)
            if self.closed or self.finishing:
                return False
            self._lines.append(line)
            self._size += len(line)
            self._cond.notify()
            return True

    def take(self) -> Optional[bytes]:
        """The next line, waiting for one; None once closed."""
        with self._cond:
            while not self._lines and not self.closed and not self.finishing:
                self._cond.wait()
            if self.closed or not self._lines:
                return None
            line = self._lines.popleft()
            self._size -= len(line)
            self._cond.notify_all()
            return line

    def finish(self):
        with self._cond:
            self.finishing = True
            self._cond.notify_all()

    def close(self):
        with self._cond:
            self.closed = True
            self._lines.clear()
            self._size = 0
            self._cond.notify_all()


class Stream:
    """A request that stays open: its items go as notifications, its end as the response. See `Method`."""

    def __init__(self, connection: '_Connection', request_id):
        self.request_id = request_id
        self._connection = connection
        self._lock = threading.Lock()
        self.ended = False
        self.cancel: Optional[Callable[[], None]] = None
        self.cancel_asked = False
        self.opened: dict = {}  # what the opened notice carries beside `requestId`

    def notify(self, method: str, params: Any) -> bool:
        """Send an item. A connection that cannot take it is closed as slow; False then, or after the end."""
        with self._lock:
            if self.ended:
                return False
        return self._connection.send(wire.notification(method, params))

    def end(self, result: Any):
        """The stream has ended: its response is sent, once."""
        with self._lock:
            if self.ended:
                return
            self.ended = True
        self._connection.forget(self.request_id, self)
        self._connection.send(wire.response(self.request_id, result))

    def drop(self, reason: str):
        """The stream cannot go on and has no end to send: the connection is closed."""
        with self._lock:
            self.ended = True
        self._connection.close(reason)


class _Connection:
    def __init__(self, server: 'Server', sock: socket.socket, number: int):
        self.server, self.sock, self.number = server, sock, number
        self.caller: Optional[Caller] = None
        self.pid, self.marked = 0, True  # until the peer is looked at: nothing it asks before then writes
        self.run: Optional[peers.ForRun] = None  # the run a marked peer works for, where it can be told
        self.outgoing = _Outgoing(server.queue_limit)
        self.lock = threading.Lock()
        self.streams: dict = {}  # request id -> Stream
        self.pending: set = set()  # ids of requests being answered
        self.calls: set = set()  # their threads
        self.slots = threading.BoundedSemaphore(MOST_CALLS)
        self.closed = threading.Event()
        self.reason = ''
        self.detach: Optional[Callable[[], None]] = None
        self.answered = threading.Event()  # `initialize` is answered: its notices may go
        self.bridged = False  # taken as the bridge's: MCP's lines from here on
        self.mcp: Optional[McpSide] = None  # what takes them (`Service.mcp`)
        self.reader = threading.Thread(target=self._read, name=f'TureenSocketReader{number}', daemon=True)
        self.writer = threading.Thread(target=self._write, name=f'TureenSocketWriter{number}', daemon=True)

    # Writing.

    def send(self, message: dict) -> bool:
        """Queue a message. One that cannot be written (not JSON, or over the limit) becomes an internal error
        when it is a result; anything else closes the connection, since a reader could never know what it
        missed (a stream's item, a notice)."""
        try:
            line = wire.encode(message, self.server.answer_limit)
        except ValueError:
            log.exception('A message could not be written')
            if 'id' not in message or 'error' in message:
                self.close('unwritable')
                return False
            line = wire.encode(wire.error_response(message['id'], EngineError('Internal error')))
        if self.outgoing.put(line, self.server.stall_seconds):
            return True
        if not self.outgoing.closed and not self.outgoing.finishing:
            log.warning('Connection %s fell behind and is closed', self.number)
            self.close('slow')
        return False

    def _write(self):
        flags = socket.MSG_DONTWAIT | socket.MSG_NOSIGNAL
        poller = select.poll()
        poller.register(self.sock.fileno(), select.POLLOUT)
        try:
            while True:
                line = self.outgoing.take()
                if line is None:
                    if self.outgoing.finishing and not self.outgoing.closed:
                        self._shutdown()  # what was owed is written: now the end
                    return
                view = memoryview(line)
                while view:
                    try:
                        view = view[self.sock.send(view, flags):]
                        continue
                    except BlockingIOError:
                        pass
                    if not poller.poll(self.server.stall_seconds * 1000) and not self.outgoing.closed:
                        log.warning('Connection %s took nothing for %s s and is closed', self.number,
                                    self.server.stall_seconds)
                        self.close('slow')
                        self.outgoing.close()
                        self._shutdown()
                        return
                    if self.outgoing.closed:
                        return
        except OSError:
            self.close('gone')
            self.outgoing.close()

    # Reading.

    def _read(self):
        try:
            self._admit()
            if not self.closed.is_set():
                self._lines()
        except Exception:
            log.exception('Connection %s failed', self.number)
        finally:
            self.close(self.reason or 'gone')
            self._finish()

    def _admit(self):
        found = peers.peer_of(self.sock)
        if found.uid != os.geteuid():
            log.warning('A process of user %s connected and was refused', found.uid)
            self.close('refused')
            return
        self.pid = found.pid
        self.marked = self.server.marks(self.sock)
        if self.marked and self.server.run_of is not None:
            self.run = peers.run_of_peer(self.sock, self.server.run_of)

    def _found(self, caller: Caller) -> Caller:
        """The service's caller, with the run this connection was found to work for."""
        return caller._replace(run=self.run.id, given_plans=self.run.given_plans) if self.run is not None else caller._replace(run=None, given_plans=False)

    def _lines(self):
        reader = wire.LineReader(self.server.line_limit)
        opened = time.monotonic()
        poller = select.poll()
        poller.register(self.sock.fileno(), select.POLLIN)
        while not self.closed.is_set():
            if self.caller is None:
                left = self.server.initialize_seconds - (time.monotonic() - opened)
                if left <= 0 or not poller.poll(left * 1000):
                    self.close('silent')
                    return
            try:
                data = self.sock.recv(READ_SIZE)
            except OSError:
                return
            if not data:
                if reader.partial:
                    log.info('Connection %s ended in the middle of a message', self.number)
                return
            for line in reader.feed(data):
                self._take(line)
                if self.closed.is_set():
                    return
            if reader.failed:
                self.send(wire.error_response(None, InvalidRequestError('A line is over the limit'),
                                              null_id=not self.bridged))
                self.close('too long', drain=True)
                return

    def _take(self, line: bytes):
        if self.bridged:
            self._mcp(line)
            return
        if self.caller is None:
            opening = opening_of(line)
            if opening is not None:
                self._bridge(opening)
                return
        try:
            message = wire.parse(line)
        except EngineError as error:
            self.send(wire.error_response(None, error))
            return
        if message.kind == wire.RESPONSE:
            log.info('Connection %s answered a request never sent; ignored', self.number)
        elif message.kind == wire.NOTIFICATION:
            if message.method == CANCELLED and self.caller is not None:
                self._cancel(message.params)
        elif message.method == INITIALIZE:
            self._initialize(message)
        elif self.caller is None:
            self.send(wire.error_response(message.id, InvalidRequestError('initialize comes first')))
        else:
            self._dispatch(message)

    def _initialize(self, message):
        if self.caller is not None:
            self.send(wire.error_response(message.id, InvalidRequestError('The connection is already initialized')))
            return
        try:
            caller, result = self.server.service.initialize(message.params, self.marked, self.pid)
        except EngineError as error:
            self.send(wire.error_response(message.id, error))
            return
        except Exception:
            log.exception('initialize failed')
            self.send(wire.error_response(message.id, EngineError('Internal error')))
            return
        caller = self.caller = self._found(caller)
        log.info('Connection %s is %s %s (%s)%s', self.number, caller.name, caller.version, caller.kind,
                 ', marked' if caller.marked else '')
        # Attached before it is answered, so that a client is told of every change made once it has its answer;
        # what it is told waits for the answer, which comes first.
        try:
            self.detach = self.server.service.attached(caller, self._notice, self.close)
        except Exception:
            log.exception('A connection could not be attached')
        finally:
            try:
                self.send(wire.response(message.id, result))
            finally:
                self.answered.set()

    def _bridge(self, opening: dict):
        """The bridge's opening: taken, and answered as such, or refused, and the connection closed once the refusal
        is written."""
        try:
            caller, result, ends = self.server.service.bridge(opening, self.marked, self.pid)
            caller = self._found(caller)
        except EngineError as error:
            reason = error.data.get('reason') if isinstance(error.data, dict) else None
            self.send({BRIDGE: REFUSED, 'reason': reason, 'message': error.message})
            self.close('refused', drain=True)
            return
        except Exception:
            log.exception('The bridge could not be taken')
            self.send({BRIDGE: REFUSED, 'reason': None, 'message': 'Internal error'})
            self.close('refused', drain=True)
            return
        try:
            self.mcp = self.server.service.mcp(caller, self.send)
        except Exception:
            log.exception('The bridge could not be served')
            if ends is not None:
                ends()
            self.send({BRIDGE: REFUSED, 'reason': None, 'message': 'Internal error'})
            self.close('refused', drain=True)
            return
        self.caller, self.bridged, self.detach = caller, True, ends
        log.info('Connection %s is a bridge (%s) of %s %s', self.number, BRIDGE_MCP, caller.name, caller.version)
        self.send({BRIDGE: ACCEPTED, **result})
        self.answered.set()

    def _mcp(self, line: bytes):
        assert self.mcp is not None
        try:
            self.mcp.take(line)
        except Exception:
            log.exception('An MCP line could not be taken')

    def _notice(self, method: str, params: Any) -> bool:
        self.answered.wait()
        return self.send(wire.notification(method, params))

    def _refusal(self, message) -> Optional[EngineError]:
        method = self.server.service.methods.get(message.method)
        caller = self.caller
        assert caller is not None
        if method is None:
            return MethodNotFoundError(f'No method {message.method}')
        refused = access_refusal(method.access, caller)
        if refused is not None:
            return refused
        with self.lock:
            if message.id in self.pending or message.id in self.streams:
                return InvalidRequestError('The id is already in use on this connection')
            if method.stream and len(self.streams) >= MOST_STREAMS:
                return UnsupportedOperationError('Too many streams are open on this connection')
        return None

    def _slot(self) -> bool:
        """Wait for a call's slot while the connection is open: False once it has closed, or its peer has gone.
        Nothing is read meanwhile, which holds back a client with `MOST_CALLS` calls in the engine."""
        poller = select.poll()
        poller.register(self.sock.fileno(), select.POLLRDHUP)
        while not self.slots.acquire(timeout=SLOT_SECONDS):
            if self.closed.is_set():
                return False
            if poller.poll(0):
                log.info('Connection %s ended while its calls were all busy', self.number)
                return False
        return True

    def _dispatch(self, message):
        refusal = self._refusal(message)
        if refusal is not None:
            self.send(wire.error_response(message.id, refusal))
            return
        method = self.server.service.methods.get(message.method)
        assert method is not None  # `_refusal` refuses a method not in the table
        if not self._slot():
            self.close(self.reason or 'gone')
            return
        # A stream is known from its request on: a cancel that follows at once finds it, and a close that comes
        # while the engine is still opening it ends it.
        stream = Stream(self, message.id) if method.stream else None
        with self.lock:
            if self.closed.is_set():
                self.slots.release()
                return
            self.pending.add(message.id)
            if stream is not None:
                self.streams[message.id] = stream
            thread = threading.Thread(target=self._call, args=(method, message, stream), daemon=True,
                                      name=f'TureenSocketCall{self.number}')
            self.calls.add(thread)
        try:
            thread.start()
        except RuntimeError:
            log.exception('A call could not be started')
            with self.lock:
                self.pending.discard(message.id)
                self.calls.discard(thread)
            if stream is not None:
                self.forget(message.id, stream)
            self.slots.release()
            self.send(wire.error_response(message.id, EngineError('Internal error')))

    def _call(self, method, message, stream):
        try:
            if stream is not None:
                ends = method.call(self.caller, message.params, stream)
                with stream._lock:
                    stream.cancel = ends
                    # Cancelled, ended or its connection closed while the engine opened it: what was opened ends.
                    end_now = stream.cancel_asked or stream.ended or self.closed.is_set()
                if end_now and ends is not None:
                    ends()
                elif not end_now:
                    stream.notify(OPENED, {**stream.opened, 'requestId': message.id})
            else:
                result = method.call(self.caller, message.params)
                self.send(wire.response(message.id, result))
        except EngineError as error:
            self._refused(message, stream, error)
        except Exception:
            log.exception('%s failed', method.name)
            self._refused(message, stream, EngineError('Internal error'))
        finally:
            with self.lock:
                self.pending.discard(message.id)
                self.calls.discard(threading.current_thread())
            self.slots.release()

    def _refused(self, message, stream, error):
        if stream is not None:
            with stream._lock:
                if stream.ended:
                    return
                stream.ended = True
            self.forget(message.id, stream)
        self.send(wire.error_response(message.id, error))

    def _cancel(self, params):
        if not isinstance(params, dict) or not wire.is_id(params.get('requestId')):
            return
        with self.lock:
            stream = self.streams.get(params['requestId'])
        if stream is None:
            return  # a request that has ended, or is no stream: nothing to cancel
        with stream._lock:
            ends = None if stream.ended else stream.cancel
            stream.cancel_asked = True
        if ends is not None:
            ends()

    def forget(self, request_id, stream):
        with self.lock:
            if self.streams.get(request_id) is stream:
                del self.streams[request_id]

    # Closing.

    def close(self, reason: str, drain=False):
        """Close from any thread: the reader and writer wake, and the reader tidies up. With `drain`, what is
        queued is written first (within the stall), as the answer to a line that ends the connection."""
        with self.lock:
            if self.closed.is_set():
                return
            self.reason = reason
            self.closed.set()
        if drain:
            self.outgoing.finish()
            return
        self.outgoing.close()
        self._shutdown()

    def _shutdown(self):
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def _finish(self):
        """On the reader, last: end the streams and notices, and let go of the socket."""
        with self.lock:
            streams = list(self.streams.values())
            self.streams.clear()
        for stream in streams:
            with stream._lock:
                stream.ended = True
                ends = stream.cancel
            if ends is not None:
                try:
                    ends()
                except Exception:
                    log.exception('A stream could not be ended')
        if self.mcp is not None:
            try:
                self.mcp.close()
            except Exception:
                log.exception('A bridged connection\'s MCP side could not be closed')
        if self.detach is not None:
            try:
                self.detach()
            except Exception:
                log.exception('A connection could not be detached')
        self.writer.join(STOP_SECONDS)
        if self.writer.is_alive():
            self.outgoing.close()
            self._shutdown()
            self.writer.join(STOP_SECONDS)
        self.sock.close()
        self.server.closed(self)
        log.info('Connection %s closed (%s)', self.number, self.reason)


class Server:
    """Serves `service` on a Unix socket at `path` until `stop`. The folder is made the user's alone (mode 700)
    and the socket mode 600; the path must be free. `marks(sock)` says whether a peer is marked: descent from
    this process by default. `run_of(pid)` gives the run a child of this process was started for (`reaper.run_of`, which
    the commands, that load this module, do not); without it no caller has a run.

    With `listening`, a socket already bound and listening that was handed to this process (systemd's socket
    activation) is served instead, at its own path: it is not this server's to shut down or remove, so `stop`
    only lets go of this process's descriptor and the socket goes on taking connections for its owner."""

    def __init__(self, path: str, service: Service, marks: Optional[Callable[[socket.socket], bool]] = None,
                 queue_limit: int = QUEUE_LIMIT, stall_seconds: float = STALL_SECONDS,
                 line_limit: int = wire.LINE_LIMIT, initialize_seconds: float = INITIALIZE_SECONDS,
                 answer_limit: int = wire.ANSWER_LIMIT, most_connections: int = MOST_CONNECTIONS,
                 listening: Optional[socket.socket] = None, run_of: Optional[Callable[[int], Optional[peers.ForRun]]] = None):
        self.path = check_path(path)
        self._passed = listening
        self.service = service
        self.marks, self.run_of = marks or peers.descends, run_of
        self.queue_limit, self.stall_seconds, self.line_limit = queue_limit, stall_seconds, line_limit
        self.initialize_seconds = initialize_seconds
        self.answer_limit, self.most_connections = answer_limit, most_connections
        self._lock = threading.Lock()
        self._stopped = threading.Event()
        self._connections: set = set()
        self._ids = itertools.count(1)
        self._socket: Optional[socket.socket] = None
        self._inode: Optional[int] = None
        self._listener: Optional[threading.Thread] = None
        self._stopping = False

    def start(self):
        if self._passed is not None:
            self._socket = self._passed
            self._listener = threading.Thread(target=self._accept, name='TureenSocketListener', daemon=True)
            self._listener.start()
            return self
        own_folder(self.path)
        listening = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            listening.bind(self.path)
            os.chmod(self.path, 0o600)
            self._inode = os.stat(self.path).st_ino
            listening.listen(64)
        except BaseException:
            listening.close()
            raise
        self._socket = listening
        self._listener = threading.Thread(target=self._accept, name='TureenSocketListener', daemon=True)
        self._listener.start()
        return self

    @property
    def connections(self) -> int:
        with self._lock:
            return len(self._connections)

    def _take(self) -> socket.socket:
        assert self._socket is not None
        if self._passed is not None:
            # A socket shared with its owner is never shut down to wake `accept`: it is watched instead.
            poller = select.poll()
            poller.register(self._socket.fileno(), select.POLLIN)
            while not poller.poll(PASSED_POLL_SECONDS * 1000):
                if self._stopped.is_set():
                    raise OSError(errno.ECANCELED, 'The server is stopping')
        return self._socket.accept()[0]

    def _accept(self):
        delay = RETRY_SECONDS
        while True:
            try:
                sock = self._take()
            except OSError as error:
                with self._lock:
                    if self._stopping:
                        return
                if error.errno in (errno.EBADF, errno.EINVAL, errno.ENOTSOCK):
                    log.exception('The socket stopped taking connections')
                    return
                log.warning('A connection could not be taken (%s); trying again in %s s', error, delay)
                if self._stopped.wait(delay):
                    return
                delay = min(delay * 2, MOST_RETRY_SECONDS)
                continue
            delay = RETRY_SECONDS
            self._open(sock)

    def _open(self, sock: socket.socket):
        with self._lock:
            if self._stopping or len(self._connections) >= self.most_connections:
                if not self._stopping:
                    log.warning('A connection was refused: %s are open', len(self._connections))
                sock.close()
                return
            connection = _Connection(self, sock, next(self._ids))
            self._connections.add(connection)
        try:
            connection.writer.start()
        except RuntimeError:
            log.exception('A connection could not be started')
            with self._lock:
                self._connections.discard(connection)
            sock.close()
            return
        try:
            connection.reader.start()
        except RuntimeError:
            log.exception('A connection could not be started')
            connection.close('unstarted')
            connection.writer.join(STOP_SECONDS)
            with self._lock:
                self._connections.discard(connection)
            sock.close()

    def closed(self, connection: _Connection):
        with self._lock:
            self._connections.discard(connection)

    def stop(self, deadline: float = STOP_SECONDS) -> list:
        """Take no more connections, close every one, its streams ended, and remove the socket file.

        Each connection first writes what it has queued: a stream the engine ended as it stopped has its last answer
        there, and a close that cleared the queue would cut it off. One whose socket has not taken it all within
        `DRAIN_SECONDS` (or the deadline) is cut then.

        Returns the names of this server's threads still alive at the deadline (a call still in the engine).
        """
        end = time.monotonic() + deadline
        with self._lock:
            if self._stopping:
                return []
            self._stopping = True
            connections = list(self._connections)
        self._stopped.set()
        if self._socket is not None and self._passed is None:
            try:
                self._socket.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            self._socket.close()
            try:
                if os.stat(self.path).st_ino == self._inode:
                    os.unlink(self.path)
            except OSError as error:
                if not isinstance(error, FileNotFoundError):
                    log.warning('The socket file could not be removed: %s', error)
        for connection in connections:
            connection.close('stopped', drain=True)
        drained = min(end, time.monotonic() + DRAIN_SECONDS)
        for connection in connections:
            connection.writer.join(max(0.0, drained - time.monotonic()))
            if connection.writer.is_alive():
                connection.outgoing.close()
                connection._shutdown()
        threads = [self._listener] if self._listener is not None else []
        for connection in connections:
            with connection.lock:
                threads += [connection.reader, connection.writer, *connection.calls]
        for thread in threads:
            if thread.is_alive() and thread is not threading.current_thread():
                thread.join(max(0.0, end - time.monotonic()))
        if self._passed is not None and not (self._listener is not None and self._listener.is_alive()):
            self._passed.close()
        left = [thread.name for thread in threads if thread.is_alive()]
        if left:
            log.warning('Socket threads still running after stop: %s', ', '.join(left))
        return left
