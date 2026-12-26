"""JSON-RPC 2.0 as the Model Context Protocol speaks it, one message to a line: what Tureen's MCP server (`server`)
and step 6's client both need. No GLib: a command's process may load it.

The framing is the engine's (`engine.wire`: `encode`, `LineReader`), not a copy of it. `parse` reads a line as MCP
allows, which the engine's own protocol does not: members beside JSON-RPC's are ignored, and an error response may
come with no id; `params` is an object, never an array (`params_of`). An error answering a line whose id could not be read is
written with no id (`error_response`), since MCP's ids are never null.

The revisions of both forms Tureen speaks, as a server and as a client (`FIRST_FORM`, `MODERN`, `SUPPORTED`).
The second form's own (revision 2026-07-28): the keys a request's `_meta` carries its revision, capabilities and
client by, and a result's its server by (`META_*`); the error a revision not served is answered with, and over HTTP
the one a header that does not fit its body is.

Requests go both ways. `Incoming` keeps the requests of the other side being answered here, so that a duplicate id
is refused and a `notifications/cancelled` stops one and keeps its answer from being sent; `Requests` gives this
side's own requests their ids and hands each response to whoever waits for it.
"""
import itertools
import threading
from typing import Any, Callable, Optional

from ..engine import wire
from ..engine.errors import EngineError, InvalidParamsError

encode, LineReader, Message, is_id = wire.encode, wire.LineReader, wire.Message, wire.is_id
request, notification, response = wire.request, wire.notification, wire.response
REQUEST, NOTIFICATION, RESPONSE = wire.REQUEST, wire.NOTIFICATION, wire.RESPONSE

CANCELLED = 'notifications/cancelled'
PROGRESS = 'notifications/progress'
# The second form's fields of `_meta` (2026-07-28, basic/index, "_meta"): a request's revision and capabilities, each
# required, and its client's name and version; a result's server.
META_VERSION = 'io.modelcontextprotocol/protocolVersion'
META_CAPABILITIES = 'io.modelcontextprotocol/clientCapabilities'
META_CLIENT = 'io.modelcontextprotocol/clientInfo'
META_SERVER = 'io.modelcontextprotocol/serverInfo'
# The extension of the second form by which a call is answered with a task to ask about later, as its server and its
# client name it among their capabilities' `extensions`.
TASKS = 'io.modelcontextprotocol/tasks'
# The revisions Tureen speaks, as a server and as a client, in one place. The first form's, opened by `initialize`,
# latest first: a client's is agreed when it is one of them, and a server's answer taken.
FIRST_FORM = ('2025-11-25', '2025-06-18', '2025-03-26', '2024-11-05')
LATEST = FIRST_FORM[0]
# The second form's, carried by each request's `_meta`.
MODERN = ('2026-07-28',)
# Every revision, as `server/discover`'s `supportedVersions` and an unsupported revision's error (-32022) list them:
# 2026-07-28 has both say "protocol versions the server supports", a dual-era server's among them (basic/versioning's
# example lists 2026-07-28 and 2025-11-25).
SUPPORTED = MODERN + FIRST_FORM
# JSON-RPC's server range, which revision 2026-07-28 splits (basic/index, "Error Codes"): -32000 to -32019 is what
# implementations used before, which a new one should not use at all; -32020 to -32099 is that revision's own, of which
# it defines these alone.
SERVER_RANGE = range(-32099, -31999)
DEFINED = (-32020, -32021, -32022)


class ResourceNotFoundError(EngineError):
    """MCP up to 2025-11-25: no resource the receiver may give has the URI asked for (server/resources, "Error
    Handling"). Revision 2026-07-28 answers it as invalid params (-32602) and must not send this code."""
    code, name = -32002, 'ResourceNotFoundError'

    def __init__(self, uri: str):
        super().__init__('Resource not found', {'uri': uri})


class UnsupportedProtocolVersionError(EngineError):
    """MCP 2026-07-28: a request's revision is one the receiver does not serve; `supported` are those it does
    (basic/versioning, "Protocol Version Negotiation")."""
    code, name = -32022, 'UnsupportedProtocolVersionError'

    def __init__(self, requested: str, supported):
        super().__init__('Unsupported protocol version', {'supported': list(supported), 'requested': requested})


class HeaderMismatchError(EngineError):
    """MCP 2026-07-28 over HTTP: a request's headers do not say what its body does, or one it needs is missing or
    malformed (basic/transports/streamable-http, "Server Validation"); answered with 400."""
    code, name = -32020, 'HeaderMismatchError'


class MissingRequiredClientCapabilityError(EngineError):
    """MCP 2026-07-28: the request needs a capability its client did not say it has, `required` in the shape of a
    client's capabilities (basic/index, "Error Codes"); over HTTP answered with 400."""
    code, name = -32021, 'MissingRequiredClientCapabilityError'

    def __init__(self, required: dict):
        super().__init__('Missing required client capability', {'requiredCapabilities': required})


def parse(line: bytes) -> wire.Message:
    """One line as an MCP message, or raise the `EngineError` that answers it (`wire.parse`, not strict). Params that
    are not an object are left to the receiver (`params_of`), which can answer the request by its id."""
    return wire.parse(line, strict=False)


def params_of(message: wire.Message) -> dict:
    """A request's params as MCP has them, an object (none: the empty one); InvalidParamsError for any other."""
    if message.params is None:
        return {}
    if not isinstance(message.params, dict):
        raise InvalidParamsError('params is an object')
    return message.params


def error_response(request_id, error: EngineError) -> dict:
    """The error answering `request_id`; with no id when it is None (the request could not be read)."""
    return wire.error_response(request_id, error, null_id=False)


def cancelled(request_id, reason: Optional[str] = None) -> dict:
    """The notification that cancels the request `request_id` this side sent."""
    params: dict = {'requestId': request_id}
    if reason:
        params['reason'] = reason
    return notification(CANCELLED, params)


def progress(token, count, message: Optional[str] = None, total=None) -> dict:
    """A progress notification for the request that gave `token`; `count` grows with each one."""
    params: dict = {'progressToken': token, 'progress': count}
    if total is not None:
        params['total'] = total
    if message:
        params['message'] = message
    return notification(PROGRESS, params)


def progress_token(params: Any) -> Any:
    """The progress token a request's params carry in `_meta`, or None; ValueError for one that is not an id."""
    meta = params.get('_meta') if isinstance(params, dict) else None
    if meta is None:
        return None
    if not isinstance(meta, dict):
        raise ValueError('_meta is an object')
    if 'progressToken' in meta and not is_id(meta['progressToken']):
        raise ValueError('_meta.progressToken is a string or a whole number')
    return meta.get('progressToken')


class Incoming:
    """The other side's requests being answered: each id once at a time, with what stops it.

    `begin(id, stop)` takes a request (False: its id is in use); `end(id)` says whether its answer may go, which is
    not so once it was cancelled; `cancel(params)` takes a `notifications/cancelled`, calling the request's stop
    once, and ignores one for an id unknown or ended, or that is malformed, as MCP says; `cancel_all` stops every
    one, as the connection ends."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._open: dict = {}  # id -> its stop

    def begin(self, request_id, stop: Callable[[], None]) -> bool:
        with self._lock:
            if request_id in self._open:
                return False
            self._open[request_id] = stop
            return True

    def end(self, request_id) -> bool:
        with self._lock:
            return self._open.pop(request_id, None) is not None

    def cancel(self, params: Any) -> bool:
        """Whether a request was stopped."""
        request_id = params.get('requestId') if isinstance(params, dict) else None
        if not is_id(request_id):
            return False
        with self._lock:
            stop = self._open.pop(request_id, None)
        if stop is None:
            return False
        stop()
        return True

    def cancel_all(self):
        with self._lock:
            stops = list(self._open.values())
            self._open.clear()
        for stop in stops:
            stop()

    def __len__(self):
        with self._lock:
            return len(self._open)

    def __contains__(self, request_id) -> bool:
        with self._lock:
            return request_id in self._open


class Requests:
    """This side's requests waiting for their responses. `make` gives a request a fresh id and keeps who waits for
    it; `answered` hands a response to that one, once (False for a response to no request of ours); `cancel` forgets
    one and gives the notification that cancels it.

    For a client (step 6): a request made with `progress` carries its id as its progress token, and `progressed`
    hands each `notifications/progress` for it to that function; `fail_all` takes every waiting request away as the
    connection drops, handing each its `failed` the one error that says so, and refuses with that error every request
    made after it; `fail` fails one, as an HTTP refusal does."""

    def __init__(self) -> None:
        self._ids = itertools.count(1)
        self._lock = threading.Lock()
        self._waiting: dict = {}  # id -> (what takes its response, what takes its failure, what takes its progress)
        self._failed: Optional[BaseException] = None

    def make(self, method: str, params: Any, answered: Callable[[wire.Message], None],
             failed: Optional[Callable[[BaseException], None]] = None,
             progress: Optional[Callable[[dict], None]] = None) -> dict:
        with self._lock:
            if self._failed is not None:
                raise self._failed
            request_id = next(self._ids)
            self._waiting[request_id] = (answered, failed, progress)
        if progress is not None:
            params = dict(params or {})
            params['_meta'] = dict(params.get('_meta') or {}, progressToken=request_id)
        return request(request_id, method, params)

    def answered(self, message: wire.Message) -> bool:
        with self._lock:
            taker = self._waiting.pop(message.id, None)
        if taker is None:
            return False
        taker[0](message)
        return True

    def progressed(self, params: Any) -> bool:
        """Hand a progress notification to the request whose token it names; False for none waiting."""
        token = params.get('progressToken') if isinstance(params, dict) else None
        with self._lock:
            taker = self._waiting.get(token) if is_id(token) else None
        if taker is None or taker[2] is None:
            return False
        taker[2](params)
        return True

    def cancel(self, request_id, reason: Optional[str] = None) -> Optional[dict]:
        with self._lock:
            if self._waiting.pop(request_id, None) is None:
                return None
        return cancelled(request_id, reason)

    def fail(self, request_id, error: BaseException) -> bool:
        """Fail one waiting request with `error` (over HTTP, a refusal of its own); False for none waiting."""
        with self._lock:
            taker = self._waiting.pop(request_id, None)
        if taker is None:
            return False
        if taker[1] is not None:
            taker[1](error)
        return True

    def waits(self, request_id) -> bool:
        with self._lock:
            return request_id in self._waiting

    def fail_all(self, error: BaseException) -> int:
        """Fail every waiting request with `error`, and every one made from now on; how many were waiting."""
        with self._lock:
            if self._failed is None:
                self._failed = error
            waiting = list(self._waiting.values())
            self._waiting.clear()
        for _answered, failed, _progress in waiting:
            if failed is not None:
                failed(error)
        return len(waiting)

    def __len__(self):
        with self._lock:
            return len(self._waiting)
