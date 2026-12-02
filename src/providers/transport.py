"""Cancellable HTTP through libsoup, shared by every provider."""
import json
import threading
from contextlib import contextmanager
from gettext import gettext as _
from urllib.parse import urlsplit, urlunsplit

import gi

gi.require_version('Soup', '3.0')
from gi.repository import Gio, GLib, Soup


# What kind of failure a `ProviderError` from the transport was, when it knows (`ProviderError.kind`): the host
# could not be reached or the connection broke (`CONNECTION`), it did not answer in time (`TIMEOUT`), it answered with
# an HTTP error status (`STATUS`, with `status`), its answer said an error (`ANSWER`), or its answer could not be read
# (`PROTOCOL`). None for an error raised elsewhere (a check of the app's own, a provider's own words).
CONNECTION, TIMEOUT, STATUS, ANSWER, PROTOCOL = 'connection', 'timeout', 'status', 'answer', 'protocol'


class ProviderError(Exception):
    """A server, protocol, or connection error."""

    def __init__(self, message='', status=None, kind=None):
        super().__init__(message)
        self.status = status
        self.kind = kind


class RequestCancelled(ProviderError):
    """An operation was deliberately stopped."""


def validate_url(url):
    try:
        parts = urlsplit(url)
        valid = parts.scheme in ('http', 'https') and parts.hostname and not parts.query and not parts.fragment
        parts.port  # Validate the port as well.
    except (ValueError, AttributeError, TypeError):
        valid = False
    if not valid:
        raise ProviderError(_('Enter a valid http:// or https:// server URL.'))
    return url.rstrip('/')


def public_url(url):
    """`url` without a user or password in it: what may be shown of an address to anyone who asks."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return url
    if '@' not in parts.netloc:
        return url
    return urlunsplit(parts._replace(netloc=parts.netloc.rpartition('@')[2]))


def read_all(stream, cancellable):
    chunks: list = []
    while True:
        chunk = stream.read_bytes(8192, cancellable).get_data()
        if not chunk:
            return b''.join(chunks)
        chunks.append(chunk)


def error_text(detail):
    """The message of an error that may be an object, a string, or absent."""
    if isinstance(detail, dict):
        detail = detail.get('message') or json.dumps(detail)
    return str(detail) if detail else None


def error_detail(decoded):
    """What an error body says went wrong, wherever the server put it, or None.

    Servers answer `{"error": "text"}`, `{"error": {"message": …}}`, `{"message": …}`, or `{"detail": …}`.
    """
    if not isinstance(decoded, dict):
        return None
    return next((decoded[key] for key in ('error', 'message', 'detail') if decoded.get(key)), None)


def json_object(raw):
    try:
        result = json.loads(raw)
    except (ValueError, UnicodeError) as exc:
        raise ProviderError(_('Invalid JSON received from the server'), kind=PROTOCOL) from exc
    if not isinstance(result, dict):
        raise ProviderError(_('Expected a JSON object from the server'), kind=PROTOCOL)
    return result


class Transport:
    """Sends requests and tracks them, so one application can stop all of its own."""

    def __init__(self):
        self._active = set()
        self._lock = threading.Lock()
        self._stopping = False

    def cancel_all(self):
        """Cancel active operations and prevent queued operations from starting."""
        with self._lock:
            self._stopping = True
            active = list(self._active)
        for cancellable in active:
            cancellable.cancel()

    @contextmanager
    def response(self, url, data=None, method='POST', timeout=10, cancellable=None,
                 prepare=None, explain=None):
        """Yield (stream, cancellable) for a successful response.

        `url` and `data` may be callables, evaluated once the request is tracked.
        `prepare(message, cancellable)` may add headers and returns a secret to
        redact from errors. `explain(status, detail)` may replace an error detail.
        """
        cancellable = cancellable if cancellable is not None else Gio.Cancellable()
        with self._lock:
            if self._stopping or cancellable.is_cancelled():
                raise RequestCancelled(_('Request stopped'))
            self._active.add(cancellable)
        session = Soup.Session(timeout=timeout)
        stream = None
        secret = None
        try:
            message = Soup.Message.new(method, url() if callable(url) else url)
            if prepare is not None:
                secret = prepare(message, cancellable)
            if callable(data):
                data = data()
            if data is not None:
                body = json.dumps(data, allow_nan=False).encode('utf-8')
                message.set_request_body_from_bytes('application/json', GLib.Bytes.new(body))
            stream = session.send(message, cancellable)
            if not 200 <= message.get_status() < 300:
                body = read_all(stream, cancellable)
                detail = None
                try:
                    detail = error_detail(json.loads(body))
                except (ValueError, UnicodeError):
                    pass
                status = int(message.get_status())
                if explain is not None:
                    detail = explain(status, detail)
                raise ProviderError(str(detail or f'HTTP Error {int(status)}: {message.get_reason_phrase()}'), status,
                                    STATUS)
            yield stream, cancellable
        except RequestCancelled:
            raise
        except ProviderError as exc:
            if secret:
                raise ProviderError(str(exc).replace(secret, '[redacted]'), exc.status, exc.kind) from None
            raise
        except GLib.Error as exc:
            if exc.matches(Gio.io_error_quark(), Gio.IOErrorEnum.CANCELLED):
                raise RequestCancelled(_('Request stopped')) from exc
            kind = TIMEOUT if exc.matches(Gio.io_error_quark(), Gio.IOErrorEnum.TIMED_OUT) else CONNECTION
            raise ProviderError(str(exc).replace(secret, '[redacted]') if secret else str(exc), kind=kind) from None
        finally:
            if stream is not None:
                try:
                    stream.close(None)
                except GLib.Error:
                    pass
            session.abort()
            with self._lock:
                self._active.discard(cancellable)

    def request(self, url, data=None, method='GET', timeout=10, cancellable=None, **hooks):
        with self.response(url, data, method, timeout, cancellable, **hooks) as (stream, cancel):
            raw = read_all(stream, cancel)
            result = json_object(raw) if raw.strip() else {}
            if result.get('error'):
                raise ProviderError(error_text(result['error']), kind=ANSWER)
            return result

    def stream_lines(self, url, data, timeout=300, cancellable=None, decode=None, **hooks):
        """Yield the nonblank lines of a streamed response body, decoded if asked.

        Decoding happens inside the request, so its errors are redacted too.
        """
        decode = decode or (lambda line: line)
        with self.response(url, data, 'POST', timeout, cancellable, **hooks) as (stream, cancel):
            pending = b''
            while True:
                chunk = stream.read_bytes(8192, cancel).get_data()
                if not chunk:
                    if pending.strip():
                        yield decode(pending)
                    return
                pending += chunk
                while b'\n' in pending:
                    line, pending = pending.split(b'\n', 1)
                    if line.strip():
                        yield decode(line)

    def stream_json(self, url, data, timeout=300, cancellable=None, **hooks):
        """Yield the objects of a newline-delimited JSON response."""
        def decode(line):
            chunk = json_object(line)
            if 'error' in chunk:
                raise ProviderError(str(chunk['error']), kind=ANSWER)
            return chunk
        return self.stream_lines(url, data, timeout, cancellable, decode, **hooks)
