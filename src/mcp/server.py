"""Tureen's MCP server, in its first form (revisions 2024-11-05 to 2025-11-25): one for each connection the door
gives the `mcp` profile (`EngineService.mcp`), speaking to the engine in process. No widgets.

It opens with `initialize`, which agrees a revision: the client's when it is served (`SERVED`), else the latest.
It keeps the client's name and capabilities and offers tools, and resources to read back. `ping` is answered at any
time; the rest once `initialize` has been answered. `notifications/initialized` is taken and asks nothing of the
server, which sends no request of its own.

A connection is one Tureen session, of origin `mcp`, made by its first call's run and titled by the client's name
(`session_title`); each call is a run in it. So the `mcp` profile's limits of tool calls and cost count across the
connection's calls (`executor.SESSION_LIMITS`), a handle a call's result names (`text#1`) can be given to a later
call of the same connection and of no other, and the session stays in the record when the connection ends. A session
holds one unfinished run, so the connection's calls run one after another in the order they came, on a thread of
the connection's own; each is answered as it ends, and `MOST_CALLS` may wait behind the one running.

`tools/list` is the engine's own call (`engine.tools`): every registered tool in MCP's shape. `tools/call` is one
run of kind `tool` (`tool_run.send_params`) with the `mcp` profile, followed by its events; its answer goes once the
run has ended. The run's result becomes `content` (the text a model reads, the tool's own text parts, each stored
image inline up to `INLINE_MOST` bytes and while the answer's line stays under `LINE_MOST`, a `resource_link` to it
otherwise), `structuredContent` where the tool gave an object, and `isError`. As the specification has it, only a
call that cannot be made is a protocol error: one malformed, of a tool not registered, or from a marked connection (a
process Tureen started may list the tools and call none). A tool's failure, a refusal, a limit, arguments that do not
fit the tool's schema, and a run that ended any other way are results with `isError` and the words a model reads,
which are English (`tools.executor`).

`resources/read` gives back an artifact of the connection's own session by its `tureen:artifact/<id>` URL, the form
the engine names stored bytes by; any other, and one of another session, is not found. `resources/list` and
`resources/templates/list` are answered empty, since a client asks them of a server that declares resources: the
links come only in results.

`notifications/cancelled` stops a call's run (`CancelTask`) and its answer is never sent; a call cancelled while it
waits is never started; a cancel of an id unknown or answered is ignored. The next call starts only once the run
before it has ended. A call's `task` (MCP's task-augmented execution) is ignored, as a server that does not declare
that capability must: the call runs as any. A call whose request carried a progress token is sent
`notifications/progress` as its run's events come: a count, and a few words for the step it reached. The connection's
end stops every call, and so does a stream of its run's events that ends before the run.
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
from ..engine.errors import (ArtifactNotFoundError, ClientNotPermittedError, EngineError, InvalidParamsError,
                             InvalidRequestError, MethodNotFoundError, TaskNotCancelableError)
from ..engine.names import MARKED
from . import jsonrpc

log = logging.getLogger(__name__)

# The revisions of the first form this server speaks, latest first: a client's is agreed when it is one of them.
SERVED = ('2025-11-25', '2025-06-18', '2025-03-26', '2024-11-05')
LATEST = SERVED[0]
NAME, TITLE = 'tureen', 'Tureen'
INITIALIZE, PING, LIST, CALL = 'initialize', 'ping', 'tools/list', 'tools/call'
READ, RESOURCES, TEMPLATES = 'resources/read', 'resources/list', 'resources/templates/list'
METHODS = (PING, INITIALIZE, LIST, CALL, READ, RESOURCES, TEMPLATES)
INITIALIZED = 'notifications/initialized'
CAPABILITIES = {'tools': {'listChanged': False}, 'resources': {}}
# Calls of one connection waiting behind the one running; one more is answered as a limit.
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

# What the client's model reads: protocol text, not translated.
MARKED_WORDS = ('This connection comes from a process Tureen started, such as a command its agent ran; it may list '
                'Tureen’s tools but not call them')
TOO_MANY = 'Too many calls of this connection are waiting ({0}); wait for one to end and call again.'
STOPPED = 'The call was stopped before it ended.'


def session_title(name: str) -> str:
    """The title of a connection's session, from the client's name as `initialize` gave it: its control characters
    and direction marks shown as U+FFFD (`cli.output.clean`), its spaces and line breaks run together. The engine
    cuts it to a session title's length."""
    # Translators: the title of the session an outside MCP client's calls are kept in; {0} is the client's name.
    return _('MCP: {0}').format(' '.join(clean(name).split())).strip()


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
    return None


class _Call:
    """One `tools/call` being answered: its request, its run once started, what it has seen of the run's events."""

    def __init__(self, request_id, name: str, arguments: dict, token):
        self.request_id, self.name, self.arguments, self.token = request_id, name, arguments, token
        self.lock = threading.Lock()
        self.task_id: Optional[str] = None
        self.cancelled = False
        self.over = threading.Event()  # the stream of its run's events has ended
        self.reason: Optional[str] = None  # why (`FINISHED` once the run has ended)
        self.count = 0  # the progress notifications sent
        self.result: Optional[dict] = None  # `RUN_FINISHED.result`
        self.error: Optional[str] = None  # `RUN_ERROR.message`


class Connection:
    """The server for one connection whose caller is `caller` (kind and profile `mcp`), answering with `send`: each
    line read is given to `take`, and `close` is called once the connection has ended."""

    def __init__(self, engine, caller, send: Callable[[dict], bool], version: str):
        self.engine, self.caller, self._send, self.version = engine, caller, send, version
        self.agreed: Optional[str] = None  # the revision agreed by `initialize`
        self.client: Optional[dict] = None  # its `clientInfo`, as it gave it
        self.client_capabilities: Optional[dict] = None
        self.initialized = False  # `notifications/initialized` came
        self.calls = jsonrpc.Incoming()
        self.context_id: Optional[str] = None  # the connection's session, from its first call
        self._closed = threading.Event()
        self._lock = threading.Lock()
        self._waiting: collections.deque = collections.deque()  # the calls not yet started, in order
        self._working = False  # a thread is serving the calls
        # The engine's holder of an unmarked connection: the starter of the runs it starts, let go as it closes.
        self.holder = None if caller.marked else engine.holder(caller.kind)

    def send(self, message: dict) -> bool:
        return self._send(message)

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
            try:
                result = self._answer(message)
            except EngineError as error:
                self.send(jsonrpc.error_response(message.id, error))
            except Exception:
                log.exception('An MCP request could not be answered')
                self.send(jsonrpc.error_response(message.id, EngineError('Internal error')))
            else:
                if result is not None:
                    self.send(jsonrpc.response(message.id, result))

    def _answer(self, message) -> Optional[dict]:
        """The result of a request answered at once; None for a call, answered when its run ends."""
        method = message.method
        if method not in METHODS:
            raise MethodNotFoundError(f'No method {method}')
        params = jsonrpc.params_of(message)
        if method == PING:
            return {}
        if method == INITIALIZE:
            return self._initialize(params)
        if self.agreed is None:
            raise InvalidRequestError('initialize comes first')
        if method == LIST:
            return {'tools': self.engine.list_tools({})['tools']}
        if method == RESOURCES:
            return {'resources': []}
        if method == TEMPLATES:
            return {'resourceTemplates': []}
        if method == READ:
            return self._read(params)
        return self._call(message.id, params)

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
        log.info('MCP client %s %s, revision %s%s', info['name'], info['version'], self.agreed,
                 f' (it asked for {asked})' if asked != self.agreed else '')
        return {'protocolVersion': self.agreed, 'capabilities': CAPABILITIES,
                'serverInfo': {'name': NAME, 'title': TITLE, 'version': self.version}}

    # A resource.

    def _read(self, params: dict) -> dict:
        """`resources/read`: an artifact of the connection's own session, whole; any other is not found."""
        uri = params.get('uri')
        if not isinstance(uri, str) or not uri:
            raise InvalidParamsError('uri is a string')
        try:
            artifact_id = parse_artifact_url(uri)
        except ValueError:
            raise jsonrpc.ResourceNotFoundError(uri) from None
        held = self.engine.artifact_held(artifact_id)
        if held is None or self.context_id is None or held['sessionId'] != self.context_id:
            raise jsonrpc.ResourceNotFoundError(uri)
        try:
            data, media_type = read_whole(self.engine, artifact_id)
        except ArtifactNotFoundError:
            raise jsonrpc.ResourceNotFoundError(uri) from None
        except EngineError as error:
            raise EngineError(f'The resource could not be read: {error.message}', {'uri': uri}) from None
        if media_type.startswith(TEXT_TYPES):
            try:
                return {'contents': [{'uri': uri, 'mimeType': media_type, 'text': data.decode('utf-8')}]}
            except UnicodeDecodeError:
                pass
        return {'contents': [{'uri': uri, 'mimeType': media_type, 'blob': base64.b64encode(data).decode('ascii')}]}

    # A call.

    def _call(self, request_id, params: dict) -> Optional[dict]:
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
            raise ClientNotPermittedError(MARKED_WORDS, {'reason': MARKED})
        registry = self.engine.context.tools if self.engine.context is not None else None
        if registry is None or name not in registry.names():
            raise InvalidParamsError(f'Unknown tool: {name}')
        _arguments, misfit = registry.tool_set([name]).check_arguments(name, arguments)
        if misfit is not None:
            return failed(f'The arguments do not fit {name}: {misfit}')
        call = _Call(request_id, name, arguments, token)
        with self._lock:
            if len(self._waiting) >= MOST_CALLS:
                return failed(TOO_MANY.format(MOST_CALLS))
            if not self.calls.begin(request_id, lambda: self._stop(call)):
                raise InvalidRequestError('The id is already in use on this connection')
            self._waiting.append(call)
            starting, self._working = not self._working, True
        if starting:
            try:
                threading.Thread(target=self._work, name='TureenMcpCalls', daemon=True).start()
            except RuntimeError:
                with self._lock:
                    self._waiting.remove(call)
                    self._working = False
                self.calls.end(request_id)
                raise
        return None

    def _work(self):
        """On the connection's thread for its calls: each call waiting, in order, until none waits or the connection
        has ended."""
        while True:
            with self._lock:
                if self._closed.is_set() or not self._waiting:
                    self._working = False
                    return
                call = self._waiting.popleft()
            try:
                self._serve(call)
            except Exception:
                log.exception('A tools/call could not be answered')
                self._finish(call, error=EngineError('Internal error'))

    def _serve(self, call: _Call):
        """Start the call's run in the connection's session and follow it to its end; the session is made by the
        first. Returns once the run has ended, whatever the call was answered."""
        with call.lock:
            if call.cancelled:
                return  # cancelled while it waited: never started
        if self.context_id is None:
            self.context_id = str(uuid.uuid4())
        params = tool_run.send_params(call.name, call.arguments, context_id=self.context_id)
        try:
            task = self.engine.send(params, self.caller.profile, self.holder,
                                    title=session_title((self.client or {}).get('name', '')))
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
        call.over.wait()
        if call.reason != FINISHED:
            # A stream that ended before its run did (`slow`, `error`, `stopped`, `deleted`, `unclosed`,
            # `unsubscribed`) leaves a run nobody follows: it is stopped first, so that a client told the call failed
            # does not have it run on, and spend, after all, and the next call does not start beside it.
            self._cancel_run(task['id'])
            self._finish(call, error=EngineError(f'The call could not be followed to its end ({call.reason})'))
        elif call.result is not None:
            self._finish(call, self._result(call.request_id, call.result))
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
        elif call.token is not None:
            words = _status(event, call.name)
            if words is not None:
                with call.lock:
                    if call.cancelled:
                        return
                    call.count += 1
                    count = call.count
                self.send(jsonrpc.progress(call.token, count, words))

    def _ended(self, call: _Call, record: dict):
        """The run's stream has ended, after its last event: the call's thread answers it (`_serve`)."""
        call.reason = record.get('reason')
        call.over.set()

    def _finish(self, call: _Call, result: Optional[dict] = None, error: Optional[EngineError] = None):
        """Send the call's answer, unless it was cancelled or the connection has ended."""
        if not self.calls.end(call.request_id) or self._closed.is_set():
            return
        self.send(jsonrpc.error_response(call.request_id, error) if error is not None
                  else jsonrpc.response(call.request_id, result))

    def _result(self, request_id, found: dict) -> dict:
        """The `tools/call` result of a run that completed, from its result (`tool_run.result_of`), answering
        `request_id`."""
        content = [_text(found['text'])] if found.get('text') else []
        content += [_text(part['text']) for part in found.get('content') or ()
                    if isinstance(part, dict) and part.get('type') == 'text' and isinstance(part.get('text'), str)]
        made: dict = {'content': content, 'isError': False}
        if isinstance(found.get('structured'), dict):
            made['structuredContent'] = found['structured']
        self._images(found, made, len(_line(jsonrpc.response(request_id, made))))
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
        with self._lock:
            if call in self._waiting:
                self._waiting.remove(call)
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
        """The connection has ended: every call still running is stopped, and the holder let go."""
        self._closed.set()
        self.calls.cancel_all()
        if self.holder is not None:
            self.engine.let_go(self.holder)
