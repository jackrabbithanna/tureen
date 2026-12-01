"""The socket's client half: connects, says `initialize`, makes calls from any thread, follows streams.

A call waits for its response, matched by id; any number may wait at once, from several threads. A stream's
items are the notifications that name its request. Its response says why it closed: it has ended when that
is a clean end (`finished`, `unsubscribed`, `deleted`), and was interrupted for any other reason (the daemon's
engine stopped, the reader failed, the run could not be closed); it is truncated when the connection goes
first. A reader must tell these apart (AG-UI). A stream is open once the daemon says so (`opened`) or answers
it; a refusal is its only answer. A connection that goes fails every call still waiting with
`ConnectionClosed`. One thread reads; a caller's own thread writes, under a lock and within a deadline: a
daemon that takes nothing for that long has lost the connection, since part of a line may be sent.
"""
import itertools
import logging
import select
import socket
import time
import threading
from collections import deque
from typing import Any, Callable, Optional

from . import calls, wire
from . import events as ev
from . import records as rec
from .errors import EngineError, MethodNotFoundError, from_error
from .server import CANCELLED, INITIALIZE, OPENED, check_path

log = logging.getLogger(__name__)

CONNECT_SECONDS = 5.0
CALL_SECONDS = 30.0
# How long a message without a call's deadline (a notification, a stream's request) may take to be sent.
SEND_SECONDS = CALL_SECONDS
# A client takes the longer lines the daemon writes: a session read whole may be large.
LINE_LIMIT = wire.ANSWER_LIMIT
READ_SIZE = 65536
# The reasons a stream closes cleanly; any other is an interruption.
CLEAN_ENDS = ('finished', 'unsubscribed', 'deleted')


class ConnectionClosed(EngineError):
    """The connection ended before the answer came."""


class Truncated(ConnectionClosed):
    """A stream whose connection ended before its response: truncated, not ended."""


class Interrupted(EngineError):
    """A stream that closed for a reason that is no clean end (`reason`): the daemon is up, the stream is not
    complete, and following it again by number may give the rest. Raised by the client; never on the wire."""
    name = 'StreamInterrupted'

    def __init__(self, message: str, reason: str):
        super().__init__(message, {'reason': reason})
        self.reason = reason


def hello(name: str, version: str, kind: str) -> dict:
    """`initialize`'s params for a client of this binding."""
    return {'protocolVersion': calls.PROTOCOL_VERSION,
            'clientInfo': {'name': name, 'version': version, 'kind': kind},
            'serviceParameters': {'A2A-Version': calls.A2A_VERSION, 'A2A-Extensions': rec.EXT},
            'agUiProtocolVersion': ev.PROTOCOL_VERSION}


class _Waiting:
    def __init__(self, method):
        self.method = method
        self.done = threading.Event()
        self.result: Any = None
        self.error: Optional[Exception] = None


class Stream:
    """An open stream: iterate it for its items; `result` once it has ended; `cancel` to end it.

    Given `on_item` and `on_end`, its items are handed to `on_item` on the connection's reader as they come, and
    kept nowhere, and `on_end(stream)` is called once, when it has closed in any way (`engine.client`'s use);
    `on_open(notice)` is given the opened notice's params on the reader, in order among the items.
    """

    def __init__(self, connection: 'Connection', request_id, method: str, on_item: Optional[Callable] = None,
                 on_end: Optional[Callable] = None, on_open: Optional[Callable] = None):
        self.request_id, self.method = request_id, method
        self._connection = connection
        self._on_item, self._on_end, self._on_open = on_item, on_end, on_open
        self.notice: Optional[dict] = None  # the opened notice's params
        self._items: deque = deque()
        self._cond = threading.Condition()
        self.opened = False  # the daemon took the request: it said so, or answered with no error
        self.ended = False  # closed cleanly
        self.interrupted = False  # closed by the daemon for another `reason`
        self.truncated = False  # the connection went first
        self.reason: Optional[str] = None
        self.result: Any = None
        self.error: Optional[EngineError] = None  # refused

    def _put(self, item):
        if self._on_item is not None:
            self._on_item(item)
            return
        with self._cond:
            self._items.append(item)
            self._cond.notify_all()

    def _open(self, params):
        if self._on_open is not None:
            self._on_open(params)
        with self._cond:
            self.opened = True
            self.notice = params
            self._cond.notify_all()

    @property
    def closed(self) -> bool:
        """Whether nothing more comes: ended, interrupted, refused or truncated."""
        return self.ended or self.interrupted or self.truncated or self.error is not None

    def _end(self, result=None, error=None, truncated=False):
        with self._cond:
            if self.closed:
                return
            self.result = result
            if truncated:
                self.truncated = True
            elif error is not None:
                self.error = error
            else:
                self.reason = result.get('reason') if isinstance(result, dict) else None
                if self.reason in CLEAN_ENDS:
                    self.ended = True
                else:
                    self.interrupted = True
                    self.error = Interrupted(f'{self.method} closed: {self.reason}', str(self.reason))
                self.opened = True
            self._cond.notify_all()
        if self._on_end is not None:
            self._on_end(self)

    def wait_opened(self, timeout: Optional[float] = CALL_SECONDS) -> bool:
        """Wait until the daemon has taken the stream, or it has closed: False when neither came in time."""
        with self._cond:
            return self._cond.wait_for(lambda: self.opened or self.closed, timeout)

    def next(self, timeout: Optional[float] = CALL_SECONDS):
        """The next item; StopIteration once the stream has ended and every item is taken; the stream's error if
        it was refused; `Interrupted` if it closed for another reason; `Truncated` if the connection went;
        TimeoutError if nothing came in time."""
        with self._cond:
            if not self._cond.wait_for(lambda: self._items or self.closed, timeout):
                raise TimeoutError(f'No item of {self.method} came in {timeout} s')
            if self._items:
                return self._items.popleft()
            if self.error is not None:
                raise self.error
            if self.truncated:
                raise Truncated(f'The connection closed while {self.method} was open')
            raise StopIteration

    def __iter__(self):
        while True:
            try:
                yield self.next()
            except StopIteration:
                return

    def wait(self, timeout: Optional[float] = CALL_SECONDS):
        """Take every item until the end; the items, with `result` set. Raises as `next` does."""
        items = []
        while True:
            try:
                items.append(self.next(timeout))
            except StopIteration:
                return items

    def cancel(self):
        """Ask for the stream to end (`notifications/cancelled`); its response follows, with `unsubscribed`."""
        self._connection.notify(CANCELLED, {'requestId': self.request_id})


class Connection:
    """A connection to a daemon's socket. `open` connects and initializes; `close` ends it.

    `tap(direction, message, method)` is told of every message, `out` or `in`, with the method a response
    answers: for tests that check what crosses.
    """

    def __init__(self, path: str, line_limit: int = LINE_LIMIT, tap: Optional[Callable] = None):
        self.path = check_path(path)
        self.line_limit = line_limit
        self.tap = tap
        self.server: Optional[dict] = None
        self._sock: Optional[socket.socket] = None
        self._send_lock = threading.Lock()
        self._lock = threading.Lock()
        self._ids = itertools.count(1)
        self._waiting: dict = {}
        self._streams: dict = {}
        self._handlers: dict = {}
        self._on_close: list = []
        self._reader: Optional[threading.Thread] = None
        self.closed = threading.Event()
        self.reason = ''

    @classmethod
    def open(cls, path: str, params: dict, timeout: float = CONNECT_SECONDS, **options) -> 'Connection':
        """Connect, and `initialize` with `params` (see `hello`); its result is `server`. A refusal is raised."""
        connection = cls(path, **options)
        connection.connect(timeout)
        try:
            connection.server = connection.call(INITIALIZE, params, timeout)
        except BaseException:
            connection.close()
            raise
        return connection

    def connect(self, timeout: float = CONNECT_SECONDS):
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        try:
            sock.connect(self.path)
        except BaseException:
            sock.close()
            raise
        sock.settimeout(None)
        self._sock = sock
        self._reader = threading.Thread(target=self._read, name='TureenClientReader', daemon=True)
        self._reader.start()

    def on(self, method: str, handler: Callable[[Any], Any]):
        """Call `handler(params)` on the reader's thread for each notification `method` that is no stream's."""
        self._handlers[method] = handler

    def on_close(self, handler: Callable[[str], Any]):
        """Call `handler(reason)` once the connection has closed, lost or closed by the client; at once if it has."""
        with self._lock:
            if not self.closed.is_set():
                self._on_close.append(handler)
                return
        handler(self.reason)

    def new_id(self):
        """A request id no message of this connection uses."""
        return next(self._ids)

    # Sending.

    def _send(self, message: dict, method: Optional[str] = None, timeout: Optional[float] = None):
        """Write a message within `timeout` (`SEND_SECONDS` when None). A daemon that does not take it in time
        loses the connection: part of the line may have gone."""
        sock = self._sock
        if sock is None:
            raise ConnectionClosed('The connection is not open')
        line = wire.encode(message)
        if self.tap is not None:
            self.tap('out', message, method or message.get('method'))
        seconds = SEND_SECONDS if timeout is None else timeout
        end = time.monotonic() + seconds
        with self._send_lock:
            if self.closed.is_set():
                raise ConnectionClosed(f'The connection is closed ({self.reason})')
            view = memoryview(line)
            poller = select.poll()
            poller.register(sock.fileno(), select.POLLOUT)
            try:
                while view:
                    try:
                        view = view[sock.send(view, socket.MSG_DONTWAIT | socket.MSG_NOSIGNAL):]
                        continue
                    except BlockingIOError:
                        pass
                    left = end - time.monotonic()
                    if left <= 0 or not poller.poll(left * 1000):
                        self._lost(f'the daemon took nothing for {seconds} s')
                        raise ConnectionClosed(f'The connection is closed ({self.reason})')
            except OSError as error:
                self._lost(f'sending failed: {error}')
                raise ConnectionClosed(f'The connection is closed ({self.reason})') from None

    def call(self, method: str, params: Any = None, timeout: Optional[float] = CALL_SECONDS) -> Any:
        """The result of `method`; its refusal raised as the EngineError its code names."""
        request_id = next(self._ids)
        waiting = _Waiting(method)
        with self._lock:
            if self.closed.is_set():
                raise ConnectionClosed(f'The connection is closed ({self.reason})')
            self._waiting[request_id] = waiting
        end = None if timeout is None else time.monotonic() + timeout
        try:
            self._send(wire.request(request_id, method, params), method, timeout)
            if not waiting.done.wait(None if end is None else max(0.0, end - time.monotonic())):
                raise TimeoutError(f'{method} was not answered in {timeout} s')
        finally:
            with self._lock:
                self._waiting.pop(request_id, None)
        if waiting.error is not None:
            raise waiting.error
        return waiting.result

    def notify(self, method: str, params: Any = None):
        self._send(wire.notification(method, params))

    def stream(self, method: str, params: Any = None, on_item: Optional[Callable] = None,
               on_end: Optional[Callable] = None, request_id=None, on_open: Optional[Callable] = None) -> Stream:
        """Open a stream; its items, its end and its refusal arrive on the `Stream` (see there for `on_item`,
        `on_end` and `on_open`). `request_id`, from `new_id`, when the caller must know it first."""
        request_id = next(self._ids) if request_id is None else request_id
        stream = Stream(self, request_id, method, on_item, on_end, on_open)
        with self._lock:
            if self.closed.is_set():
                raise ConnectionClosed(f'The connection is closed ({self.reason})')
            self._streams[request_id] = stream
        try:
            self._send(wire.request(request_id, method, params), method)
        except BaseException:
            with self._lock:
                self._streams.pop(request_id, None)
            raise
        return stream

    # Reading.

    def _read(self):
        reader = wire.LineReader(self.line_limit)
        sock = self._sock
        assert sock is not None
        why = 'closed by the daemon'
        try:
            while True:
                data = sock.recv(READ_SIZE)
                if not data:
                    break
                for line in reader.feed(data):
                    self._take(line)
                if reader.failed:
                    why = 'the daemon sent a line over the limit'
                    break
        except OSError as error:
            why = f'reading failed: {error}'
        except EngineError as error:
            why = f'the daemon sent what is not JSON-RPC: {error.message}'
        except Exception:
            log.exception('A message from the daemon could not be taken')
            why = 'a message could not be taken'
        self._lost(why)

    def _take(self, line: bytes):
        message = wire.parse(line, bounded=False)
        if message.kind == wire.RESPONSE:
            with self._lock:
                waiting = self._waiting.get(message.id)
                stream = self._streams.pop(message.id, None)
            if self.tap is not None:
                self.tap('in', _raw(message), waiting.method if waiting else stream.method if stream else None)
            error = from_error(message.error) if message.error is not None else None
            if waiting is not None:
                waiting.result, waiting.error = message.result, error
                waiting.done.set()
            elif stream is not None:
                stream._end(message.result, error)
            return
        if self.tap is not None:
            self.tap('in', _raw(message), message.method)
        if message.kind == wire.REQUEST:
            self._send(wire.error_response(message.id, MethodNotFoundError(f'No method {message.method}')))
            return
        params = message.params
        request_id = params.get('requestId') if isinstance(params, dict) else None
        with self._lock:
            stream = self._streams.get(request_id) if request_id is not None else None
        if stream is not None:
            if message.method == OPENED:
                stream._open(params)
            else:
                stream._put(params)
            return
        handler = self._handlers.get(message.method)
        if handler is not None:
            try:
                handler(params)
            except Exception:
                log.exception('A handler of %s raised', message.method)

    def _lost(self, why: str):
        with self._lock:
            if self.closed.is_set():
                return
            self.reason = why
            self.closed.set()
            waiting = list(self._waiting.values())
            streams = list(self._streams.values())
            self._streams.clear()
            handlers, self._on_close = self._on_close, []
        for each in waiting:
            each.error = ConnectionClosed(f'The connection closed before {each.method} was answered ({why})')
            each.done.set()
        for stream in streams:
            stream._end(truncated=True)
        for handler in handlers:
            try:
                handler(why)
            except Exception:
                log.exception('A handler of the connection\'s close raised')
        if self._sock is not None:
            try:
                self._sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def close(self, timeout: float = CONNECT_SECONDS):
        """Close the connection: calls still waiting fail, open streams are truncated."""
        self._lost('closed by the client')
        if self._reader is not None and self._reader is not threading.current_thread():
            self._reader.join(timeout)
        if self._sock is not None:
            self._sock.close()


def _raw(message: wire.Message) -> dict:
    """A message read, as the dict it was on the wire."""
    made: dict = {'jsonrpc': wire.VERSION}
    if message.kind != wire.NOTIFICATION:
        made['id'] = message.id
    if message.kind == wire.RESPONSE:
        if message.error is not None:
            made['error'] = message.error
        else:
            made['result'] = message.result
    else:
        made['method'] = message.method
        if message.params is not None:
            made['params'] = message.params
    return made
