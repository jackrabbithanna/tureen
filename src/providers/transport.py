"""Cancellable HTTP through libsoup, shared by every provider."""
import json
import re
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

    def __init__(self, message='', status=None, kind=None, code=None, diagnostics=None):
        super().__init__(message)
        self.status = status
        self.kind = kind
        # The error's code where the host gave one beside its words (OpenAI's `context_length_exceeded`).
        self.code = code
        self.diagnostics = diagnostics  # Only provider-approved, non-secret fields.


class RequestCancelled(ProviderError):
    """An operation was deliberately stopped."""


# The failure code of a request the model declined to answer (`Declined`), whatever the host's type.
REFUSAL = 'refusal'


class Declined(ProviderError):
    """The model declined to answer: the request fails with the code `REFUSAL`, in the provider's words. Not asked
    again."""


def failure_code(error):
    """The code a run fails with for a provider's error `error`: `REFUSAL` for a request the model declined, else
    None."""
    return REFUSAL if isinstance(error, Declined) else None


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


def error_code(detail):
    """The code an error object gives beside its message (`{"error": {"message": …, "code": …}}`), or None."""
    code = detail.get('code') if isinstance(detail, dict) else None
    return code if isinstance(code, str) and code else None


def error_detail(decoded):
    """What an error body says went wrong, wherever the server put it, or None.

    Servers answer `{"error": "text"}`, `{"error": {"message": …}}`, `{"message": …}`, or `{"detail": …}`; Google's
    API, for a key it does not take, one of these alone in a list (`[{"error": …}]`).
    """
    if isinstance(decoded, list) and len(decoded) == 1:
        decoded = decoded[0]
    if not isinstance(decoded, dict):
        return None
    return next((decoded[key] for key in ('error', 'message', 'detail') if decoded.get(key)), None)


# What a host says when it refuses a request as too long for the model's context, as each kind of host words it
# (`too_long`). Only clear wordings, each about the context or the prompt's length: a rate limit counted in tokens
# ("tokens per minute") or a body too large for a proxy is no such refusal. The OpenAI-compatible wordings are every
# kind's, since a relay (OpenRouter, Vercel) passes on the words of the server behind it, and a plain
# OpenAI-compatible host or Inference Manager may be vLLM or llama.cpp. The limit some of them name is read by
# `too_long.named_limit`, whose wordings follow these.
# model-updates: too-long-wordings
_TOO_LONG_COMMON = (
    r'maximum context length is \d+',                  # OpenAI's chat completions, vLLM, OpenRouter
    r'context_length_exceeded',                         # OpenAI's code, where a relay keeps it in the words
    r'exceeds? the context window',                     # OpenAI's responses
    r'exceeds? the available context size',            # llama.cpp's server
    r'prompt is too long',                              # Anthropic's, through a relay
    r'exceeds? (the )?context (length|limit|window|size)',  # Anthropic's "input length ... exceed context limit"
    r'input token count (.* )?exceeds the maximum number of tokens',  # Gemini's, its own and through a relay
    r'too large for model with \d+ maximum context length',  # Mistral's
)
# The error codes such a refusal comes with, where the host keeps a code beside its words.
_TOO_LONG_CODES = ('context_length_exceeded',)
_TOO_LONG = {
    'ollama': (r'input length exceeds (the )?(maximum )?context length',
               r'prompt too long; exceeded (max )?context length'),  # "… by N tokens"
    'ollama_cloud': (r'input length exceeds (the )?(maximum )?context length',
                     r'prompt too long; exceeded (max )?context length'),
    'lmstudio': (r'context length of only \d+',                 # "loaded with context length of only N tokens"
                 r'context (the )?overflows',                    # "when context the overflows"
                 r'context size has been exceeded',
                 r'tokens to keep from the initial prompt is greater than the context length'),
}
# The HTTP statuses such a refusal comes with, where the host gave one.
_TOO_LONG_STATUSES = (400, 413, 422)
# The statuses that are such a refusal whatever their words, by kind: Anthropic's 413 (`request_too_large`).
_TOO_LONG_ALWAYS = {'anthropic': (413,)}


def too_long(error, kind=None) -> bool:
    """Whether `error`, a `ProviderError` from a chat request to a host of `kind` (`Provider.kind`), says the host
    refused the request as too long for the model's context. Conservative: only the wordings, codes and statuses above,
    with no status or one a refusal comes with, from an error status (`STATUS`) or an error the host said in its answer
    (`ANSWER`, or none given); never a broken connection (`CONNECTION`), a timeout (`TIMEOUT`) or a body that could
    not be read (`PROTOCOL`)."""
    if not isinstance(error, ProviderError) or isinstance(error, RequestCancelled):
        return False
    if kind == 'chatgpt':
        return False  # A stream may have started. Never let the agent re-submit it.
    if error.kind in (CONNECTION, TIMEOUT, PROTOCOL):
        return False
    if error.status is not None and error.status not in _TOO_LONG_STATUSES:
        return False
    if getattr(error, 'code', None) in _TOO_LONG_CODES:
        return True
    if error.kind == STATUS and error.status in _TOO_LONG_ALWAYS.get(kind or '', ()):
        return True
    text = str(error).lower()
    return any(re.search(pattern, text) for pattern in (*_TOO_LONG_COMMON, *_TOO_LONG.get(kind or '', ())))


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
                 prepare=None, explain=None, failure=None):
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
                decoded = None
                try:
                    decoded = json.loads(body)
                except (ValueError, UnicodeError):
                    pass
                status = int(message.get_status())
                if failure is not None:
                    raise failure(status, decoded)
                detail = error_detail(decoded)
                code = error_code(detail)
                if explain is not None:
                    detail = explain(status, detail)
                raise ProviderError(str(detail or f'HTTP Error {int(status)}: {message.get_reason_phrase()}'), status,
                                    STATUS, code)
            yield stream, cancellable
        except RequestCancelled:
            raise
        except ProviderError as exc:
            if secret:
                code = exc.code.replace(secret, '[redacted]') if isinstance(exc.code, str) else exc.code
                raise ProviderError(str(exc).replace(secret, '[redacted]'), exc.status, exc.kind,
                                    code, exc.diagnostics) from None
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

    def request(self, url, data=None, method='GET', timeout=10, cancellable=None, inspect_answer=None, **hooks):
        with self.response(url, data, method, timeout, cancellable, **hooks) as (stream, cancel):
            raw = read_all(stream, cancel)
            result = json_object(raw) if raw.strip() else {}
            if inspect_answer:
                inspect_answer(result)
            if result.get('error'):
                raise ProviderError(error_text(result['error']), kind=ANSWER, code=error_code(result['error']))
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
