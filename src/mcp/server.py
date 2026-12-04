"""Tureen's MCP server, in both its forms: one for each connection the door gives the `mcp` profile
(`EngineService.mcp`), speaking to the engine in process. No widgets.

Each request is served in the form its own shape says, so both may come on one connection, as the specification
lets a server that speaks both (2026-07-28, basic/versioning, "Backward Compatibility"). A request whose `_meta`
carries the second form's fields (`jsonrpc.META_VERSION`, `META_CAPABILITIES`, `META_CLIENT`), and `server/discover`
always, is in the second form (revision 2026-07-28, `MODERN`); `initialize`, and any other request, is in the first
(revisions 2024-11-05 to 2025-11-25, `SERVED`).

**The first form** opens with `initialize`, which agrees a revision: the client's when it is served, else the latest.
It keeps the client's name and capabilities and offers tools, and resources to read back. `ping` is answered at any
time; the rest once `initialize` has been answered. `notifications/initialized` is taken and asks nothing of the
server, which sends no request of its own. The connection is one Tureen session (its `Lane`), of origin `mcp`, made by
its first call's run and titled by the client's name (`session_title`), which stays in the record when the
connection ends; `resources/read` gives back an artifact of that session only, any other being not found (-32002).

**The second form** has no opening and nothing is kept of a request for the next: each carries its revision and
capabilities in `_meta`, and a request without them is invalid params (-32602), one of a revision not served
`jsonrpc.UnsupportedProtocolVersionError` (-32022). `server/discover` is answered at once from what the server knows.
Every result says `resultType` `complete` and names the server in `_meta`; those the specification makes cacheable
carry `ttlMs` and `cacheScope` (`CACHE`). A client's calls are grouped by its name (`META_CLIENT`, cleaned as a title
is; none is `UNNAMED`): one Tureen session for each name, for as long as the daemon runs (`Sessions`, which the
engine's service holds and gives every connection), whichever connection a call comes on. `resources/read` gives
back an artifact of any `mcp` session, and no other, which is invalid params. An error code of JSON-RPC's server range
that this revision does not define, such as the engine's own, is sent as an internal error (`modern_error`).

In both, each call is a run in its session, so the `mcp` profile's limits of tool calls and cost count across the
session's calls (`executor.SESSION_LIMITS`), and a handle a call's result names (`text#1`) can be given to a later
call of the same session and of no other. A session holds one unfinished run, so its calls run one after another in
the order they came, on a thread of the session's own; each is answered as it ends, on its own connection, and
`MOST_CALLS` may wait behind the one running.

`tools/list` is the engine's own call (`engine.tools`): every registered tool in MCP's shape, the same for every
connection, but for those the user switched off for outside clients (`mcp_server.tools`, read at each request, so a
switch reaches the next list and call with no restart). A tool switched off is not listed, and a call to it is
refused as one of a tool not registered is; the executor refuses it too, for a run of the `mcp` profile however it
was started (`executor.outside_off`). `tools/call` is one run of kind `tool` (`tool_run.send_params`) with the `mcp` profile, followed by its
events; its answer goes once the run has ended. The run's result becomes `content` (the text a model reads, the
tool's own text parts, each stored image inline up to `INLINE_MOST` bytes and while the answer's line stays under
`LINE_MOST`, a `resource_link` to it otherwise), `structuredContent` where the tool gave an object, and `isError`. As
the specification has it, only a call that cannot be made is a protocol error: one malformed, of a tool not
registered, or from a marked connection (a process Tureen started may list the tools and call none:
`MarkedConnectionError`). A tool's failure, a refusal, a limit, arguments that do not fit the tool's schema, and a run
that ended any other way are results with `isError` and the words a model reads, which are English
(`tools.executor`). A resource's URI is Tureen's artifact URL (`tureen:artifact/<id>`). `resources/list` and
`resources/templates/list` are answered empty, since a client asks them of a server that declares resources: the
links come only in results.

`notifications/cancelled` stops a call of its own connection (`CancelTask`) and its answer is never sent; a call
cancelled while it waits is never started; a cancel of an id unknown or answered is ignored. The next call of a session
starts only once the run before it has ended. A call's `task` (MCP's task-augmented execution) is ignored, as a server
that does not declare that capability must: the call runs as any. A call whose request carried a progress token is
sent `notifications/progress` as its run's events come: a count, and a few words for the step it reached. The
connection's end stops its own calls, and so does a stream of its run's events that ends before the run.

A call that would ask (WP-136) waits for Tureen's card when a person at a window can be asked (`executor.can_ask`),
and is refused at once otherwise: its run waits for a window's answer until `approval.wait_seconds`, and holds its
session's queue meanwhile. A call with a progress token is told it waits as the question is asked, and again every
`WAITING_SECONDS` while it does, so that a client that counts its time from the last progress keeps waiting; nothing
is shortened, and a client that gives up cancels the call, which stops the run and closes the question.
"""
import base64
import collections
import logging
import threading
import uuid
from gettext import gettext as _
from typing import Callable, Optional

from .. import tool_run
from ..artifact_ids import artifact_url, parse_artifact_url
from ..cli.output import clean
from ..engine import events as ev
from ..engine import records as rec
from ..engine import wire
from ..engine.artifacts import read_whole
from ..engine.errors import (ArtifactNotFoundError, EngineError, InvalidParamsError, InvalidRequestError,
                             MethodNotFoundError, TaskNotCancelableError)
from ..engine.names import MARKED
from ..settings_registry import MCP_TOOLS
from . import jsonrpc

log = logging.getLogger(__name__)

# The revisions of the first form this server speaks, latest first: a client's is agreed when it is one of them.
SERVED = ('2025-11-25', '2025-06-18', '2025-03-26', '2024-11-05')
LATEST = SERVED[0]
# The revisions of the second form, served request by request.
MODERN = ('2026-07-28',)
NAME, TITLE = 'tureen', 'Tureen'
INITIALIZE, PING, LIST, CALL = 'initialize', 'ping', 'tools/list', 'tools/call'
READ, RESOURCES, TEMPLATES = 'resources/read', 'resources/list', 'resources/templates/list'
DISCOVER = 'server/discover'
METHODS = (PING, INITIALIZE, LIST, CALL, READ, RESOURCES, TEMPLATES)
MODERN_METHODS = (DISCOVER, LIST, CALL, READ, RESOURCES, TEMPLATES)
INITIALIZED = 'notifications/initialized'
CAPABILITIES = {'tools': {'listChanged': False}, 'resources': {}}
COMPLETE = 'complete'
# The second form's caching hints (2026-07-28, server/utilities/caching), as (ttlMs, cacheScope), for each result
# that must carry them. What the server is and offers does not change while the daemon runs: an hour, as the
# specification's own example of `server/discover` has it. The tools are the same for every client, but a switch in
# Preferences may take one away (WP-135): a minute. An artifact's bytes never change, but are the user's own: a day,
# and kept to the client that asked.
CACHE = {DISCOVER: (3_600_000, 'public'), LIST: (60_000, 'public'), RESOURCES: (3_600_000, 'public'),
         TEMPLATES: (3_600_000, 'public'), READ: (86_400_000, 'private')}
# Calls of one session waiting behind the one running; one more is answered as a limit.
MOST_CALLS = 32
# The most bytes of an image a result carries inline (C14); a larger one is a link the client reads back.
INLINE_MOST = 1024 * 1024
# The longest answer's line a result is made to fit: an image that would take it past is linked, not inlined.
LINE_MOST = wire.ANSWER_LIMIT
# What an image linked is said to be, for the client's model.
LINKED = 'An image the tool stored; read it with resources/read.'
# The media types a resource is read back as text, when its bytes are UTF-8.
TEXT_TYPES = ('text/', 'application/json')
# Why the engine ended a stream once its run had ended and its last event was sent (`feed.FINISHED`; feed is not
# imported, as `engine.calls` does not).
FINISHED = 'finished'
# The name a second-form client's calls are grouped by when it gives none (or one that cleans to nothing).
UNNAMED = ''
# The origin of the sessions MCP clients' calls are kept in (`engine.PROFILE_ORIGIN`): the only ones a second-form
# client may read back.
ORIGIN = 'mcp'

# What the client's model reads: protocol text, not translated.
MARKED_WORDS = ('This connection comes from a process Tureen started, such as a command its agent ran; it may list '
                'Tureen’s tools but not call them')
TOO_MANY = 'Too many calls of this connection are waiting ({0}); wait for one to end and call again.'
TOO_MANY_NAMED = 'Too many calls of this client are waiting ({0}); wait for one to end and call again.'
STOPPED = 'The call was stopped before it ended.'
WAITS_FOR_APPROVAL = 'Waiting for approval in Tureen'
WAITS_FOR_ANSWER = 'Waiting for an answer in Tureen'
# How often a call that waits for an answer in Tureen is told it still does, when it asked for progress.
WAITING_SECONDS = 15.0


class MarkedConnectionError(EngineError):
    """A marked connection's `tools/call`, in both forms. Its code is Tureen's own, outside JSON-RPC's reserved range
    (-32768 to -32000), where revision 2026-07-28 (basic/index, "Error Codes") asks new codes to be."""
    code, name = -31050, 'MarkedConnectionError'


def client_name(name: str) -> str:
    """A client's name as a session is known and titled by: its control characters and direction marks shown as
    U+FFFD (`cli.output.clean`), its spaces and line breaks run together."""
    return ' '.join(clean(name).split())


def session_title(name: str) -> str:
    """The title of a client's session, from its name as it gave it (`client_name`). The engine cuts it to a
    session title's length."""
    # Translators: the title of the session an outside MCP client's calls are kept in; {0} is the client's name.
    return _('MCP: {0}').format(client_name(name)).strip()


def unnamed_title() -> str:
    # Translators: the title of the session kept for the calls of outside MCP clients that give no name.
    return _('MCP: an unnamed client')


def modern_error(error: EngineError) -> EngineError:
    """`error` as the second form sends it: a code of JSON-RPC's server range that revision 2026-07-28 does not define
    (the engine's own, such as -32004 or -32051) as an internal error, the error as it was in its data."""
    if error.code in jsonrpc.SERVER_RANGE and error.code not in jsonrpc.DEFINED:
        return EngineError(error.message, {'engineError': error.to_error()})
    return error


def _text(words: str) -> dict:
    return {'type': 'text', 'text': words}


def failed(words: str) -> dict:
    """A `tools/call` result that says the call did not do its work, in `words` a model reads."""
    return {'content': [_text(words)], 'isError': True}


def _line(message: dict) -> bytes:
    """`message` as its line, however long, to measure it by."""
    return jsonrpc.encode(message, wire.ANSWER_LIMIT * 2)


def _said(task: dict) -> str:
    message = task.get('status', {}).get('message') or {}
    return ''.join(part.get('text', '') for part in message.get('parts', ()) if isinstance(part, dict))


def _status(event: dict, name: str) -> Optional[str]:
    """The few words a progress notification says of `event`, or None when it says nothing of it."""
    kind = event.get('type')
    if kind == ev.RUN_STARTED:
        return 'Started'
    if kind == ev.TOOL_CALL_START:
        return f'Calling {name}'
    if kind == ev.TOOL_CALL_RESULT:
        return f'{name} answered'
    return _waits(event)


def _waits(event: dict) -> Optional[str]:
    """What a run that has come to wait for an answer in Tureen is said to do: its stretch ended asking; None for
    any other event."""
    outcome = event.get('outcome') or {} if event.get('type') == ev.RUN_FINISHED else {}
    if outcome.get('type') != 'interrupt':
        return None
    asked = [item.get('reason') for item in outcome.get('interrupts') or () if isinstance(item, dict)]
    return WAITS_FOR_APPROVAL if asked and all(reason == ev.APPROVAL for reason in asked) else WAITS_FOR_ANSWER


def _is_modern(message) -> bool:
    """Whether a request is in the second form: `server/discover`, or any but `initialize` whose `_meta` holds one
    of that form's fields."""
    if message.method == DISCOVER:
        return True
    params = message.params
    meta = params.get('_meta') if isinstance(params, dict) else None
    return (message.method != INITIALIZE and isinstance(meta, dict)
            and any(key in meta for key in (jsonrpc.META_VERSION, jsonrpc.META_CAPABILITIES, jsonrpc.META_CLIENT)))


def _client_of(params: dict) -> str:
    """The name a second-form request's client is known by (`UNNAMED` for none), once its `_meta` is found whole:
    InvalidParamsError for a field missing or of the wrong shape, `UnsupportedProtocolVersionError` for a revision
    not served. The revision is looked at before the rest, whose shape a later one may change."""
    meta = params.get('_meta')
    if not isinstance(meta, dict):
        raise InvalidParamsError('_meta is an object with the request\'s protocol version and client capabilities')
    version = meta.get(jsonrpc.META_VERSION)
    if not isinstance(version, str) or not version:
        raise InvalidParamsError(f'_meta["{jsonrpc.META_VERSION}"] is a string')
    if version not in MODERN:
        raise jsonrpc.UnsupportedProtocolVersionError(version, MODERN)
    if not isinstance(meta.get(jsonrpc.META_CAPABILITIES), dict):
        raise InvalidParamsError(f'_meta["{jsonrpc.META_CAPABILITIES}"] is an object')
    info = meta.get(jsonrpc.META_CLIENT)
    if info is None:
        return UNNAMED
    if not isinstance(info, dict) or not all(isinstance(info.get(key), str) for key in ('name', 'version')):
        raise InvalidParamsError(f'_meta["{jsonrpc.META_CLIENT}"] is an object with a name and a version')
    return client_name(info['name'])


class Lane:
    """One Tureen session and the calls waiting to run in it, one after another: a first-form connection's own, or
    a second-form client name's, which its connections share. `context_id` is picked at its first call, whose run
    makes the session titled `title`; `too_many` says, a model reading, that `MOST_CALLS` wait already."""

    def __init__(self, title: str, too_many: str):
        self.title, self.too_many = title, too_many
        self.context_id: Optional[str] = None
        self.lock = threading.Lock()
        self.waiting: collections.deque = collections.deque()  # the calls not yet started, in order
        self.working = False  # a thread is serving the calls

    def work(self):
        """On the session's thread for its calls: each call waiting, in order, each served by its own connection,
        until none waits."""
        while True:
            with self.lock:
                if not self.waiting:
                    self.working = False
                    return
                call = self.waiting.popleft()
            try:
                call.connection._serve(call)
            except Exception:
                log.exception('A tools/call could not be answered')
                call.connection._finish(call, error=EngineError('Internal error'))


class Sessions:
    """The second form's sessions, one for each client name, for as long as the daemon runs. The engine's service
    holds one (`EngineService.mcp_sessions`) and gives it to every MCP connection, so that a name's calls find its
    session whichever connection they come on; nothing of it is stored, and a restart starts new sessions."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._lanes: dict = {}  # a client's name -> its Lane

    def lane(self, name: str) -> Lane:
        with self._lock:
            found = self._lanes.get(name)
            if found is None:
                found = self._lanes[name] = Lane(session_title(name) if name != UNNAMED else unnamed_title(),
                                                 TOO_MANY_NAMED)
            return found


class _Call:
    """One `tools/call` being answered: its request, the connection it came on and the session it runs in, whether it
    is in the second form, its run once started, what it has seen of the run's events."""

    def __init__(self, request_id, name: str, arguments: dict, token, connection: 'Connection', lane: Lane,
                 modern: bool):
        self.request_id, self.name, self.arguments, self.token = request_id, name, arguments, token
        self.connection, self.lane, self.modern = connection, lane, modern
        self.lock = threading.Lock()
        self.task_id: Optional[str] = None
        self.cancelled = False
        self.over = threading.Event()  # the stream of its run's events has ended
        self.reason: Optional[str] = None  # why (`FINISHED` once the run has ended)
        self.count = 0  # the progress notifications sent
        self.waiting: Optional[str] = None  # what the run waits for in Tureen, said again while it does
        self.result: Optional[dict] = None  # `RUN_FINISHED.result`
        self.error: Optional[str] = None  # `RUN_ERROR.message`


class Connection:
    """The server for one connection whose caller is `caller` (kind and profile `mcp`), answering with `send`: each
    line read is given to `take`, and `close` is called once the connection has ended. `sessions` are the second
    form's, shared by every connection of the daemon (a fresh set when none is given)."""

    def __init__(self, engine, caller, send: Callable[[dict], bool], version: str,
                 sessions: Optional[Sessions] = None):
        self.engine, self.caller, self._send, self.version = engine, caller, send, version
        self.sessions = sessions if sessions is not None else Sessions()
        self.agreed: Optional[str] = None  # the revision agreed by `initialize`
        self.client: Optional[dict] = None  # its `clientInfo`, as it gave it
        self.client_capabilities: Optional[dict] = None
        self.initialized = False  # `notifications/initialized` came
        self.own: Optional[Lane] = None  # the first form's session, from `initialize`
        self.calls = jsonrpc.Incoming()
        self._closed = threading.Event()
        # The engine's holder of an unmarked connection: the starter of the runs it starts, let go as it closes.
        self.holder = None if caller.marked else engine.holder(caller.kind)

    @property
    def context_id(self) -> Optional[str]:
        """The first form's session, from the connection's first call."""
        return self.own.context_id if self.own is not None else None

    def send(self, message: dict) -> bool:
        return self._send(message)

    def server_info(self) -> dict:
        return {'name': NAME, 'title': TITLE, 'version': self.version}

    def take(self, line: bytes):
        """A line the client sent: parsed, and answered when it is a request."""
        try:
            message = jsonrpc.parse(line)
        except EngineError as error:
            self.send(jsonrpc.error_response(None, error))
            return
        if message.kind == jsonrpc.RESPONSE:
            log.info('An MCP client answered a request never sent; ignored')
        elif message.kind == jsonrpc.NOTIFICATION:
            if message.method == INITIALIZED:
                self.initialized = True
            elif message.method == jsonrpc.CANCELLED:
                self.calls.cancel(message.params)
        else:
            modern = _is_modern(message)
            try:
                result = self._modern(message) if modern else self._answer(message)
            except EngineError as error:
                self.send(jsonrpc.error_response(message.id, modern_error(error) if modern else error))
            except Exception:
                log.exception('An MCP request could not be answered')
                self.send(jsonrpc.error_response(message.id, EngineError('Internal error')))
            else:
                if result is not None:
                    self.send(jsonrpc.response(message.id, result))

    def _answer(self, message) -> Optional[dict]:
        """The result of a first-form request answered at once; None for a call, answered when its run ends."""
        method = message.method
        if method not in METHODS:
            raise MethodNotFoundError(f'No method {method}')
        params = jsonrpc.params_of(message)
        if method == PING:
            return {}
        if method == INITIALIZE:
            return self._initialize(params)
        if self.agreed is None or self.own is None:
            raise InvalidRequestError('initialize comes first')
        if method == LIST:
            return {'tools': self._tools()}
        if method == RESOURCES:
            return {'resources': []}
        if method == TEMPLATES:
            return {'resourceTemplates': []}
        if method == READ:
            return self._read(params, False)
        return self._call(message.id, params, self.own, False)

    def _initialize(self, params: dict) -> dict:
        if self.agreed is not None:
            raise InvalidRequestError('The connection is already initialized')
        asked, capabilities, info = params.get('protocolVersion'), params.get('capabilities'), params.get('clientInfo')
        if not isinstance(asked, str) or not asked:
            raise InvalidParamsError('protocolVersion is a string')
        if not isinstance(capabilities, dict):
            raise InvalidParamsError('capabilities is an object')
        if not isinstance(info, dict) or not all(isinstance(info.get(key), str) for key in ('name', 'version')):
            raise InvalidParamsError('clientInfo is an object with a name and a version')
        self.agreed = asked if asked in SERVED else LATEST
        self.client, self.client_capabilities = dict(info), dict(capabilities)
        self.own = Lane(session_title(info['name']), TOO_MANY)
        log.info('MCP client %s %s, revision %s%s', info['name'], info['version'], self.agreed,
                 f' (it asked for {asked})' if asked != self.agreed else '')
        return {'protocolVersion': self.agreed, 'capabilities': CAPABILITIES, 'serverInfo': self.server_info()}

    def _modern(self, message) -> Optional[dict]:
        """The result of a second-form request answered at once, with the fields that form requires; None for a
        call, answered when its run ends."""
        method = message.method
        params = jsonrpc.params_of(message)
        name = _client_of(params)
        if method not in MODERN_METHODS:
            raise MethodNotFoundError(f'No method {method}')
        if method == DISCOVER:
            result: Optional[dict] = {'supportedVersions': list(MODERN), 'capabilities': CAPABILITIES}
        elif method == LIST:
            result = {'tools': self._tools()}
        elif method == RESOURCES:
            result = {'resources': []}
        elif method == TEMPLATES:
            result = {'resourceTemplates': []}
        elif method == READ:
            result = self._read(params, True)
        else:
            result = self._call(message.id, params, self.sessions.lane(name), True)
        return None if result is None else self._complete(method, result)

    def _switched_off(self) -> list:
        """The tools the user switched off for outside clients, as stored now."""
        return self.engine.get_settings({'keys': [MCP_TOOLS]})['values'][MCP_TOOLS]['value'] or []

    def _tools(self) -> list:
        """The tools offered: every registered tool but those switched off."""
        off = self._switched_off()
        return [tool for tool in self.engine.list_tools({})['tools'] if tool['name'] not in off]

    def _complete(self, method: str, result: dict) -> dict:
        """A second-form result: `resultType`, the server named in `_meta`, and the caching hints where they are
        required."""
        made = {**result, 'resultType': COMPLETE, '_meta': {jsonrpc.META_SERVER: self.server_info()}}
        if method in CACHE:
            made['ttlMs'], made['cacheScope'] = CACHE[method]
        return made

    # A resource.

    def _readable(self, held: dict, modern: bool) -> bool:
        """Whether an artifact may be read back: in the first form one of the connection's own session, in the
        second one of any session of origin `mcp`."""
        if modern:
            return held['sessionId'] is not None and held.get('origin') == ORIGIN
        return self.context_id is not None and held['sessionId'] == self.context_id

    def _read(self, params: dict, modern: bool) -> dict:
        """`resources/read`: an artifact the form lets the client read (`_readable`), whole. Any other is not found,
        as each form says it (`_not_found`)."""
        uri = params.get('uri')
        if not isinstance(uri, str) or not uri:
            raise InvalidParamsError('uri is a string')
        try:
            artifact_id = parse_artifact_url(uri)
        except ValueError:
            raise self._not_found(uri, modern) from None
        held = self.engine.artifact_held(artifact_id)
        if held is None or not self._readable(held, modern):
            raise self._not_found(uri, modern)
        try:
            data, media_type = read_whole(self.engine, artifact_id)
        except ArtifactNotFoundError:
            raise self._not_found(uri, modern) from None
        except EngineError as error:
            raise EngineError(f'The resource could not be read: {error.message}', {'uri': uri}) from None
        if media_type.startswith(TEXT_TYPES):
            try:
                return {'contents': [{'uri': uri, 'mimeType': media_type, 'text': data.decode('utf-8')}]}
            except UnicodeDecodeError:
                pass
        return {'contents': [{'uri': uri, 'mimeType': media_type, 'blob': base64.b64encode(data).decode('ascii')}]}

    @staticmethod
    def _not_found(uri: str, modern: bool) -> EngineError:
        """Not found, as each form says it (2026-07-28, server/resources, "Error Handling": -32602)."""
        return InvalidParamsError('Resource not found', {'uri': uri}) if modern else jsonrpc.ResourceNotFoundError(uri)

    # A call.

    def _call(self, request_id, params: dict, lane: Lane, modern: bool) -> Optional[dict]:
        if request_id in self.calls:
            raise InvalidRequestError('The id is already in use on this connection')
        if not isinstance(params.get('name'), str) or not params['name']:
            raise InvalidParamsError('tools/call names its tool: name is a string')
        name, arguments = params['name'], params.get('arguments', {})
        if not isinstance(arguments, dict):
            raise InvalidParamsError('arguments is an object')
        try:
            token = jsonrpc.progress_token(params)
        except ValueError as malformed:
            raise InvalidParamsError(str(malformed)) from None
        if self.caller.marked:
            raise MarkedConnectionError(MARKED_WORDS, {'reason': MARKED})
        registry = self.engine.context.tools if self.engine.context is not None else None
        if registry is None or name not in registry.names() or name in self._switched_off():
            raise InvalidParamsError(f'Unknown tool: {name}')
        _arguments, misfit = registry.tool_set([name]).check_arguments(name, arguments)
        if misfit is not None:
            return failed(f'The arguments do not fit {name}: {misfit}')
        call = _Call(request_id, name, arguments, token, self, lane, modern)
        with lane.lock:
            if len(lane.waiting) >= MOST_CALLS:
                return failed(lane.too_many.format(MOST_CALLS))
            if not self.calls.begin(request_id, lambda: self._stop(call)):
                raise InvalidRequestError('The id is already in use on this connection')
            lane.waiting.append(call)
            starting, lane.working = not lane.working, True
        if starting:
            try:
                threading.Thread(target=lane.work, name='TureenMcpCalls', daemon=True).start()
            except RuntimeError:
                with lane.lock:
                    lane.waiting.remove(call)
                    lane.working = False
                self.calls.end(request_id)
                raise
        return None

    def _serve(self, call: _Call):
        """Start the call's run in its session and follow it to its end; the session is made by its first. Returns
        once the run has ended, whatever the call was answered."""
        with call.lock:
            if call.cancelled:
                return  # cancelled while it waited: never started
        lane = call.lane
        if lane.context_id is None:
            lane.context_id = str(uuid.uuid4())
        params = tool_run.send_params(call.name, call.arguments, context_id=lane.context_id)
        try:
            task = self.engine.send(params, self.caller.profile, self.holder, title=lane.title)
        except EngineError as error:
            self._finish(call, error=error)  # the engine's own error, its code and data kept
            return
        with call.lock:
            call.task_id = task['id']
            cancelled = call.cancelled
        if cancelled:
            self._cancel_run(task['id'])
            return
        if task['status']['state'] == rec.REJECTED:
            self._finish(call, failed(_said(task) or 'The call was refused.'))
            return
        try:
            self.engine.subscribe_events({'taskId': task['id']}, lambda item: self._event(call, item),
                                         lambda record: self._ended(call, record))
        except EngineError as error:
            self._cancel_run(task['id'])  # nothing follows it: it is not left to run unseen
            self._finish(call, error=error)
            return
        while not call.over.wait(WAITING_SECONDS):
            self._still_waits(call)
        if call.reason != FINISHED:
            # A stream that ended before its run did (`slow`, `error`, `stopped`, `deleted`, `unclosed`,
            # `unsubscribed`) leaves a run nobody follows: it is stopped first, so that a client told the call failed
            # does not have it run on, and spend, after all, and the next call does not start beside it.
            self._cancel_run(task['id'])
            self._finish(call, error=EngineError(f'The call could not be followed to its end ({call.reason})'))
        elif call.result is not None:
            self._finish(call, self._result(call, call.result))
        elif call.error is not None:
            self._finish(call, failed(call.error))
        else:
            self._finish(call, failed(STOPPED))

    def _event(self, call: _Call, item: dict):
        """A run's event, on the engine's thread for this stream, in order: kept when it ends the run, told as
        progress when it says how far it got."""
        event = item.get('event') or {}
        kind = event.get('type')
        if kind == ev.RUN_FINISHED and 'result' in event:
            call.result = event['result']
        elif kind == ev.RUN_ERROR:
            call.error = event.get('message') or ''
        else:
            with call.lock:
                call.waiting = _waits(event)
            words = _status(event, call.name)
            if words is not None:
                self._progress(call, words)

    def _progress(self, call: _Call, words: Optional[str]):
        """Tell a call that asked for progress how far its run got (`words`; None: what it waits for in Tureen, if it
        still does), the count one more than the last told, in order."""
        if call.token is None:
            return
        with call.lock:
            words = call.waiting if words is None else words
            if words is None or call.cancelled or call.over.is_set():
                return
            call.count += 1
            self.send(jsonrpc.progress(call.token, call.count, words))

    def _still_waits(self, call: _Call):
        """Every `WAITING_SECONDS` of a call's wait: one that waits for an answer in Tureen is told it still does."""
        self._progress(call, None)

    def _ended(self, call: _Call, record: dict):
        """The run's stream has ended, after its last event: the call's thread answers it (`_serve`)."""
        call.reason = record.get('reason')
        call.over.set()

    def _finish(self, call: _Call, result: Optional[dict] = None, error: Optional[EngineError] = None):
        """Send the call's answer in its form, unless it was cancelled or the connection has ended."""
        if not self.calls.end(call.request_id) or self._closed.is_set():
            return
        if error is not None:
            self.send(jsonrpc.error_response(call.request_id, modern_error(error) if call.modern else error))
        else:
            assert result is not None
            self.send(jsonrpc.response(call.request_id, self._complete(CALL, result) if call.modern else result))

    def _result(self, call: _Call, found: dict) -> dict:
        """The `tools/call` result of a run that completed, from its result (`tool_run.result_of`), answering
        `call`."""
        content = [_text(found['text'])] if found.get('text') else []
        content += [_text(part['text']) for part in found.get('content') or ()
                    if isinstance(part, dict) and part.get('type') == 'text' and isinstance(part.get('text'), str)]
        made: dict = {'content': content, 'isError': False}
        if isinstance(found.get('structured'), dict):
            made['structuredContent'] = found['structured']
        answered = self._complete(CALL, made) if call.modern else made
        self._images(found, made, len(_line(jsonrpc.response(call.request_id, answered))))
        return made

    def _images(self, found: dict, made: dict, size: int):
        """Each image the tool stored, put in `made`'s content: inline when it holds at most `INLINE_MOST` bytes and
        the answer's line, `size` bytes so far, stays within `LINE_MOST`; otherwise a link to read it back by."""
        urls = found.get('artifactUrls') or ([found['artifactUrl']] if found.get('artifactUrl') else [])
        for url in urls:
            try:
                artifact_id = parse_artifact_url(url)
            except ValueError:
                log.warning('A tool stored something that is not an artifact: %s', url)
                continue
            held = self.engine.artifact_held(artifact_id)
            if held is None or not held['mediaType'].startswith('image/'):
                continue
            image = {'type': 'image', 'data': '', 'mimeType': held['mediaType']}
            more = len(_line(image)) + 4 * -(-held['size'] // 3)  # a comma and the newline counted with the data
            if held['size'] <= INLINE_MOST and size + more <= LINE_MOST:
                try:
                    data, _media_type = read_whole(self.engine, artifact_id)
                except EngineError:
                    log.warning('An image a tool stored could not be read: %s', url, exc_info=True)
                    continue
                image['data'] = base64.b64encode(data).decode('ascii')
            else:
                image = {'type': 'resource_link', 'uri': artifact_url(artifact_id), 'name': held['name'] or artifact_id,
                         'description': LINKED, 'mimeType': held['mediaType'], 'size': held['size']}
                more = len(_line(image))
            made['content'].append(image)
            size += more

    # Stopping.

    def _stop(self, call: _Call):
        """A cancel of the call (or the connection's end): one waiting is never started; the run of one started is
        stopped, on a thread of its own, since the engine's cancel waits for the run to stop."""
        with call.lane.lock:
            if call in call.lane.waiting:
                call.lane.waiting.remove(call)
        with call.lock:
            call.cancelled = True
            task_id = call.task_id
        if task_id is not None:
            threading.Thread(target=self._cancel_run, args=(task_id,), name='TureenMcpCancel', daemon=True).start()

    def _cancel_run(self, task_id: str):
        try:
            self.engine.cancel_task({'id': task_id})
        except TaskNotCancelableError:
            pass  # it ended meanwhile
        except EngineError as error:
            log.info('A cancelled call\'s run could not be stopped: %s', error.message)

    def close(self):
        """The connection has ended: every call of its own still waiting or running is stopped, and the holder let
        go. Another connection's calls in a session it shared go on."""
        self._closed.set()
        self.calls.cancel_all()
        if self.holder is not None:
            self.engine.let_go(self.holder)
