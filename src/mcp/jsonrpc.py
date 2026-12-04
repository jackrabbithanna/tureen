"""JSON-RPC 2.0 as the Model Context Protocol speaks it, one message to a line: what Tureen's MCP server (`server`)
and step 6's client both need. No GLib: a command's process may load it.

The framing is the engine's (`engine.wire`: `encode`, `LineReader`), not a copy of it. `parse` reads a line as MCP
allows, which the engine's own protocol does not: members beside JSON-RPC's are ignored, and an error response may
come with no id; `params` is an object, never an array (`params_of`). An error answering a line whose id could not be read is
written with no id (`error_response`), since MCP's ids are never null.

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


class ResourceNotFoundError(EngineError):
    """MCP: no resource the receiver may give has the URI asked for (server/resources, "Error Handling")."""
    code, name = -32002, 'ResourceNotFoundError'

    def __init__(self, uri: str):
        super().__init__('Resource not found', {'uri': uri})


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
    one and gives the notification that cancels it."""

    def __init__(self) -> None:
        self._ids = itertools.count(1)
        self._lock = threading.Lock()
        self._waiting: dict = {}  # id -> what takes its response

    def make(self, method: str, params: Any, answered: Callable[[wire.Message], None]) -> dict:
        with self._lock:
            request_id = next(self._ids)
            self._waiting[request_id] = answered
        return request(request_id, method, params)

    def answered(self, message: wire.Message) -> bool:
        with self._lock:
            taker = self._waiting.pop(message.id, None)
        if taker is None:
            return False
        taker(message)
        return True

    def cancel(self, request_id, reason: Optional[str] = None) -> Optional[dict]:
        with self._lock:
            if self._waiting.pop(request_id, None) is None:
                return None
        return cancelled(request_id, reason)
