"""WebSockets through libsoup, kept open between requests, beside `transport.Transport`.

libsoup delivers messages, answers the server's pings and sends its own only while a main loop runs. One thread runs it
for every connection of a `Sockets`, from the first that opens to the last that ends; a caller hands its work over to
that thread and waits, and libsoup never calls back on the caller's."""
import json
import threading
import time
from collections import deque
from gettext import gettext as _
from typing import Any

from .transport import (CONNECTION, PROTOCOL, STATUS, TIMEOUT, ProviderError, RequestCancelled, error_code,
                        error_detail, error_text, validate_url)

from gi.repository import Gio, GLib, GObject, Soup  # of the version `transport` asks for

THREAD = 'TureenSockets'
MESSAGE_BYTES = 32 * 1024 * 1024  # the largest message taken; libsoup's own bound is 128 KiB
# What came and is not read yet: past either, the connection fails.
UNREAD_BYTES = 64 * 1024 * 1024
UNREAD_MESSAGES = 100_000
REFUSAL_BYTES = 64 * 1024  # the most read of the answer that refuses an opening
KEEPALIVE_SECONDS = 30  # between the pings of this side
HAND_SECONDS = 10  # for the thread to take a message to send
CLOSE_SECONDS = 3  # for the server to answer a close, before the stream is ended all the same
PIECE = 12  # so many characters of a secret in a close's words, and none of the words is kept


def socket_url(url):
    """`url` as `validate_url` checks an HTTP address, for ws:// and wss://."""
    scheme, colon, rest = url.partition(':') if isinstance(url, str) else ('', '', '')
    secure = {'ws': '', 'wss': 's'}.get(scheme.lower())
    checked = validate_url('' if secure is None else f'http{secure}:{rest}')
    return 'ws' + checked[4:]


def cut(value, secret):
    """`value`, a text or what holds texts, without `secret`."""
    if not secret:
        return value
    if isinstance(value, str):
        return value.replace(secret, '[redacted]')
    if isinstance(value, dict):
        return {cut(name, secret): cut(item, secret) for name, item in value.items()}
    if isinstance(value, (list, tuple)):
        return type(value)(cut(item, secret) for item in value)
    return value


def cut_error(error, secret):
    """`error`, a `ProviderError`, with `secret` out of all it says."""
    error.args = (cut(str(error), secret),)
    error.code, error.diagnostics = cut(error.code, secret), cut(error.diagnostics, secret)
    return error


def _stopped():
    return RequestCancelled(_('Request stopped'))


def _silent(seconds):
    return ProviderError(_('The host did not answer within {0} seconds.').format(f'{seconds:g}'), kind=TIMEOUT)


def _too_much():
    return ProviderError(_('The server sent more than Tureen takes at once.'), kind=PROTOCOL)


def _lost(error):
    """The failure a `GLib.Error` of libsoup's is."""
    if error.matches(Gio.io_error_quark(), Gio.IOErrorEnum.CANCELLED):
        return _stopped()
    if error.matches(Gio.io_error_quark(), Gio.IOErrorEnum.TIMED_OUT):
        return ProviderError(error.message, kind=TIMEOUT)
    if error.domain == GLib.quark_to_string(Soup.WebsocketError.quark()):
        return (_too_much() if error.code == Soup.WebsocketCloseCode.TOO_BIG
                else ProviderError(error.message, kind=PROTOCOL))
    return ProviderError(error.message, kind=CONNECTION)


class _Loop:
    """The thread, and the main context it runs, for as long as a connection needs it."""

    def __init__(self):
        self._context = GLib.MainContext()
        self._lock = threading.Lock()
        self._ending = False
        self._thread = threading.Thread(target=self._run, name=THREAD, daemon=True)
        self._thread.start()

    def _run(self):
        self._context.push_thread_default()
        try:
            while not self._ending:
                self._context.iteration(True)
            for _turn in range(1000):  # what was handed over before the end
                if not self._context.iteration(False):
                    break
        finally:
            self._context.pop_thread_default()

    def post(self, work, priority=GLib.PRIORITY_DEFAULT, seconds=None):
        """Have the thread call `work()`, after `seconds` if given. Its source, or None where the thread has ended."""
        def called(*_args):  # PyGObject before 3.52 hands a source's callback its user data
            work()
            return False
        source = GLib.idle_source_new() if seconds is None else GLib.timeout_source_new(int(seconds * 1000))
        source.set_priority(priority)
        source.set_callback(called)
        with self._lock:
            if self._ending:
                return None
            source.attach(self._context)
        return source

    def end(self):
        with self._lock:
            self._ending = True
        self._context.wakeup()

    def join(self, seconds):
        self._thread.join(seconds)


class Sockets:
    """Opens connections and holds each until it ends, so one application can end all of its own."""

    def __init__(self):
        self._lock = threading.Lock()
        self._opening = []  # the cancellable of each opening under way
        self._held = set()
        self._loop = None
        self._stopping = False

    def open(self, url, timeout=10, cancellable=None, prepare=None, failure=None):
        """A `Socket` to `url`, whose handshake the server has accepted within `timeout` seconds.

        `cancellable` is the connection's for as long as it stands: cancelled later, it closes it.
        `prepare(message, cancellable)`, called on the caller's thread and outside the time limit, may add headers and
        returns a secret to cut from errors. `failure(status, decoded)` makes the error of an opening the server
        refused; `decoded` is its answer's JSON, or None.
        """
        cancellable = cancellable if cancellable is not None else Gio.Cancellable()
        url = socket_url(url)
        with self._lock:
            if self._stopping or cancellable.is_cancelled():
                raise _stopped()
            self._opening.append(cancellable)
        secret = None
        try:
            message = Soup.Message.new('GET', url)
            if message is None:  # an address libsoup reads otherwise than `validate_url`
                validate_url('')
            message.add_flags(Soup.MessageFlags.NO_REDIRECT)
            if prepare is not None:
                secret = prepare(message, cancellable)
            with self._lock:
                if self._stopping or cancellable.is_cancelled():
                    raise _stopped()
                if self._loop is None:
                    self._loop = _Loop()
                socket = Socket(self, self._loop, message, secret)
                self._held.add(socket)
            socket._open(cancellable, timeout, failure)
            return socket
        except ProviderError as error:
            raise cut_error(error, secret)
        except GLib.Error as error:
            raise cut_error(_lost(error), secret) from None
        finally:
            with self._lock:
                self._opening.remove(cancellable)

    def _ended(self, socket):
        """`socket` is over: the last one ends the thread. Called on it."""
        with self._lock:
            self._held.discard(socket)
            if self._held or self._loop is None:
                return
            loop, self._loop = self._loop, None
        loop.end()

    def shut_down(self, answer=None):
        """Cancel and close every connection, prevent new ones, and wait for the thread to end. Each server has `answer`
        seconds to answer the close, `CLOSE_SECONDS` where none are given."""
        with self._lock:
            self._stopping = True
            opening, held, loop = list(self._opening), list(self._held), self._loop
        for cancellable in opening:
            cancellable.cancel()
        for socket in held:
            socket._stop()
            if answer is not None:
                socket._loop.post(socket._drop, seconds=answer)
        if loop is not None:
            loop.join(2 * CLOSE_SECONDS)


class Socket:
    """One connection, given by `Sockets.open`. It is used by its caller's threads; what is marked as the thread's
    is called on the loop's alone."""

    def __init__(self, owner, loop, message, secret):
        self._owner, self._loop, self._message, self._secret = owner, loop, message, secret
        self._turn = threading.Condition()  # holds what follows, to `_over`
        self._came: deque = deque()
        self._bytes = 0
        self._usable = False
        self._reading = False
        self._cancelled = False
        self._failure: Any = None  # why it can no longer be used, where it was not cancelled
        self._refusal: Any = None  # the status, the phrase and the body of a refused opening
        self._began = self._ended = None
        self._sent = 0
        self._close_code, self._close_words = None, None
        self._over = False
        # The thread's alone.
        self._session: Any = None
        self._connection: Any = None
        self._timer: Any = None
        self._cancel = Gio.Cancellable()
        self._body: list = []
        self._signals: list = []
        self._watched: list = []
        self._shutting = False

    # What a caller reads of it.

    @property
    def open(self) -> bool:
        """Whether a message can still be sent, as far as is known."""
        with self._turn:
            return self._usable

    @property
    def age(self) -> float:
        """The seconds it has been open, those the computer slept included: from its opening to now, or to the moment it
        was over."""
        with self._turn:
            if self._began is None:
                return 0.0
            return (time.clock_gettime(time.CLOCK_BOOTTIME) if self._ended is None else self._ended) - self._began

    @property
    def sent(self) -> int:
        """How many messages were sent on it."""
        with self._turn:
            return self._sent

    @property
    def close_code(self):
        """The code the server closed it with, or answered this side's close with. None where it gave none."""
        with self._turn:
            return self._close_code

    @property
    def close_words(self):
        with self._turn:
            return self._close_words

    # What a caller does with it.

    def _open(self, cancellable, timeout, failure):
        self._watched.append((cancellable, self._watch(cancellable)))
        self._loop.post(self._begin)
        with self._turn:
            self._turn.wait_for(lambda: self._cancelled or self._over or self._began is not None, timeout)
            if self._cancelled:
                raise _stopped()
            if self._began is not None:
                return
            refusal = self._refusal
            if refusal is None:
                error = self._failure or _silent(timeout)
                self._fail(error)
        if refusal is None:
            self._loop.post(self._shut)
            raise error
        status, phrase, body = refusal
        try:
            decoded = json.loads(body)
        except ValueError:
            decoded = None
        if failure is not None:
            raise failure(status, decoded)
        detail = error_detail(decoded)
        raise ProviderError(error_text(detail) or f'HTTP Error {status}: {phrase}', status, STATUS, error_code(detail))

    def send(self, data):
        """Send `data` as one message of JSON. Where this raises, nothing of it was sent; that it returns does not
        say that the server took it."""
        text = json.dumps(data, allow_nan=False)
        taken: list = []
        dropped: list = []

        def give():
            with self._turn:
                if self._usable and not dropped and self._connection.get_state() == Soup.WebsocketState.OPEN:
                    self._connection.send_text(text)
                    self._sent += 1
                    taken.append(True)
                    self._turn.notify_all()
        # After what already came is dealt with, so that a close which waits to be read is seen first.
        self._loop.post(give, GLib.PRIORITY_DEFAULT_IDLE)
        with self._turn:
            self._turn.wait_for(lambda: taken or self._cancelled or not self._usable, HAND_SECONDS)
            if taken:
                return
            dropped.append(True)
            if self._cancelled:
                raise _stopped()
            if self._failure is not None:
                raise cut_error(ProviderError(str(self._failure), kind=CONNECTION), self._secret)
            raise _silent(HAND_SECONDS)

    def events(self, timeout=300, cancellable=None, decode=None):
        """Yield the messages as they come, as bytes or as `decode` makes them, until the caller stops reading.

        Each may take `timeout` seconds. A time limit or a cancel closes the connection, since the rest of the reply
        would be read as the next one's; an error `decode` raises does not. What came before a loss is read first.
        """
        with self._turn:
            if self._reading:
                raise RuntimeError('This connection is being read already')
            self._reading = True
        watch = None
        try:
            if cancellable is not None:
                watch = self._watch(cancellable)
            while True:
                raw = self._next(timeout)
                yield raw if decode is None else self._decoded(decode, raw)
        finally:
            if watch is not None:
                cancellable.handler_disconnect(watch)
            with self._turn:
                self._reading = False

    def _next(self, timeout):
        with self._turn:
            self._turn.wait_for(lambda: self._came or self._cancelled or self._failure, timeout)
            if self._cancelled:
                raise _stopped()
            if self._came:
                raw = self._came.popleft()
                self._bytes -= len(raw)
                return raw
            silent = self._failure is None
            if silent:
                self._fail(_silent(timeout))
            failure = self._failure
        if silent:
            self._loop.post(self._shut)
        raise cut_error(ProviderError(str(failure), kind=failure.kind), self._secret)

    def _decoded(self, decode, raw):
        try:
            return decode(raw)
        except ProviderError as error:
            raise cut_error(error, self._secret)
        except ValueError:
            raise ProviderError(_('Invalid JSON received from the server'), kind=PROTOCOL) from None

    def close(self):
        """Close it and wait until it is over, a few seconds at most. A read under way ends as cancelled."""
        with self._turn:
            if self._reading:
                self._cancelled = True
            self._fail(ProviderError(_('Request stopped'), kind=CONNECTION))
            self._came.clear()
            self._turn.notify_all()
        self._loop.post(self._shut)
        with self._turn:
            self._turn.wait_for(lambda: self._over, 2 * CLOSE_SECONDS)

    # From any thread.

    def _watch(self, cancellable):
        """Have a cancel of `cancellable` stop this. The signal, and not `Gio.Cancellable.connect`, whose disconnect
        waits for the handler."""
        found = GObject.Object.connect(cancellable, 'cancelled', lambda *_args: self._stop())
        if cancellable.is_cancelled():
            self._stop()
        return found

    def _stop(self):
        """Cancel it: whoever waits is told at once, and the thread closes it."""
        with self._turn:
            self._cancelled, self._usable = True, False
            self._came.clear()
            self._turn.notify_all()
        self._loop.post(self._shut)

    def _fail(self, error):
        """It can no longer be used, for the first reason given."""
        with self._turn:
            self._usable = False
            self._failure = self._failure or error
            self._turn.notify_all()

    # The thread's.

    def _begin(self):
        if self._over or self._shutting:
            return
        self._session = Soup.Session()
        # libsoup gives only the size of a refused handshake's body. Its logger, a public feature of a session, reads
        # the texts; it is asked for responses alone, so no header of the request reaches it.
        logger = Soup.Logger.new(Soup.LoggerLogLevel.NONE)
        logger.set_max_body_size(REFUSAL_BYTES)
        logger.set_response_filter(lambda *_args: Soup.LoggerLogLevel.BODY)
        logger.set_printer(self._logged)
        self._session.add_feature(logger)
        self._session.websocket_connect_async(self._message, None, [], GLib.PRIORITY_DEFAULT, self._cancel,
                                              self._connected)

    def _logged(self, _logger, level, _direction, text, *_args):
        if level == Soup.LoggerLogLevel.BODY:
            self._body.append(text)

    def _connected(self, session, result, *_args):
        try:
            connection = session.websocket_connect_finish(result)
        except GLib.Error as error:
            if self._over:
                return
            status = int(self._message.get_status())
            if status and status != Soup.Status.SWITCHING_PROTOCOLS and not self._shutting:
                self._refusal = status, self._message.get_reason_phrase(), '\n'.join(self._body)
            self._fail(_lost(error))
            self._finish()
            return
        if self._over:  # it came after all, past the time for it
            connection.get_io_stream().close_async(GLib.PRIORITY_DEFAULT, None, None)
            return
        self._connection = connection
        connection.set_max_incoming_payload_size(MESSAGE_BYTES)
        connection.set_keepalive_interval(KEEPALIVE_SECONDS)
        self._signals = [connection.connect('message', self._message_came), connection.connect('error', self._broke),
                         connection.connect('closing', self._closing), connection.connect('closed', self._closed)]
        with self._turn:
            wanted = not (self._cancelled or self._failure)
            if wanted:
                self._usable, self._began = True, time.clock_gettime(time.CLOCK_BOOTTIME)
                self._turn.notify_all()
        if not wanted:
            self._shutting = False  # it was the opening that was being ended
            self._shut()

    def _message_came(self, _connection, kind, data):
        if self._shutting:
            return
        error = None
        if kind != Soup.WebsocketDataType.TEXT:
            error = ProviderError(_('Invalid JSON received from the server'), kind=PROTOCOL)
        elif data.get_size() > MESSAGE_BYTES:  # libsoup's bound is on each piece of a message
            error = _too_much()
        else:
            raw = data.get_data() or b''
            with self._turn:
                if len(self._came) >= UNREAD_MESSAGES or self._bytes + len(raw) > UNREAD_BYTES:
                    error = _too_much()
                elif self._usable:
                    self._came.append(raw)
                    self._bytes += len(raw)
                    self._turn.notify_all()
        if error is not None:
            self._fail(error)
            self._shut()

    def _broke(self, _connection, error):
        """libsoup ends the connection after this by itself."""
        self._fail(_lost(error))
        self._wait_for_the_end()

    def _closing(self, connection):
        """Either side has begun to close it; libsoup answers the server's close."""
        self._note_close(connection)
        self._fail(self._closed_by_server())
        self._wait_for_the_end()

    def _closed(self, connection):
        self._note_close(connection)
        self._fail(self._closed_by_server())
        self._finish()

    @staticmethod
    def _closed_by_server():
        return ProviderError(_('The server closed the connection.'), kind=CONNECTION)

    def _note_close(self, connection):
        code, words = int(connection.get_close_code()) or None, connection.get_close_data() or None
        secret = self._secret or ''
        if words and secret:
            # A close holds 123 bytes at most, so a long secret may be there in part.
            pieces = (secret[at:at + PIECE] for at in range(max(1, len(secret) - PIECE + 1)))
            words = '[redacted]' if any(piece in words for piece in pieces) else words
        with self._turn:
            self._close_code, self._close_words = code, words

    def _shut(self):
        """Close it, whatever it was doing: the opening is cancelled, a connection closed as the protocol has it."""
        if self._over or self._shutting:
            return
        if self._session is None:
            self._finish()
            return
        self._wait_for_the_end()
        if self._connection is None:
            self._cancel.cancel()
        elif self._connection.get_state() == Soup.WebsocketState.OPEN:
            self._connection.close(Soup.WebsocketCloseCode.NORMAL, None)

    def _wait_for_the_end(self):
        self._shutting = True
        if self._timer is None and not self._over:
            self._timer = self._loop.post(self._drop, seconds=CLOSE_SECONDS)

    def _drop(self):
        """The server did not end it in time."""
        stream = self._connection.get_io_stream() if self._connection is not None else None
        if stream is not None:
            stream.close_async(GLib.PRIORITY_DEFAULT, None, None)
        self._finish()

    def _finish(self):
        """It is over: nothing of libsoup's is kept, and whoever waits is told."""
        if self._over:
            return
        with self._turn:
            self._over, self._usable = True, False
            self._ended = time.clock_gettime(time.CLOCK_BOOTTIME)
        if self._timer is not None:
            self._timer.destroy()
        for cancellable, watch in self._watched:
            cancellable.handler_disconnect(watch)
        for signal in self._signals:
            self._connection.disconnect(signal)
        if self._session is not None:
            self._session.abort()
        self._session = self._connection = self._timer = self._message = None
        self._watched, self._signals = [], []
        self._owner._ended(self)
        with self._turn:
            self._turn.notify_all()
