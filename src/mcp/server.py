"""Tureen's MCP server, in its first form (revisions 2024-11-05 to 2025-11-25): one for each connection the door
gives the `mcp` profile (`EngineService.mcp`), speaking to the engine in process. No widgets.

It opens with `initialize`, which agrees a revision: the client's when it is served (`SERVED`), else the latest.
It keeps the client's name and capabilities and offers tools and nothing else. `ping` is answered at any time;
`tools/list` and `tools/call` once `initialize` has been answered. `notifications/initialized` is taken and asks
nothing of the server, which sends no request of its own.

`tools/list` is the engine's own call (`engine.tools`): every registered tool in MCP's shape. `tools/call` is one
run of kind `tool` (`tool_run.send_params`) with the `mcp` profile, started on a thread of its own and followed by
its events; its answer goes once the run has ended, so calls made together are answered each as it ends. The run's
result becomes `content` (the text a model reads, the tool's own text parts, each stored image inline),
`structuredContent` where the tool gave an object, and `isError`. As the specification has it, only a call that
cannot be made is a protocol error: one malformed, of a tool not registered, or from a marked connection (a process
Tureen started may list the tools and call none). A tool's failure, a refusal, a limit, arguments that do not fit the
tool's schema, and a run that ended any other way are results with `isError` and the words a model reads, which are
English (`tools.executor`).

`notifications/cancelled` stops a call's run (`CancelTask`) and its answer is never sent; a cancel of an id unknown
or answered is ignored. A call's `task` (MCP's task-augmented execution) is ignored, as a server that does not
declare that capability must: the call runs as any. A call whose request carried a progress token is sent
`notifications/progress` as its run's events come: a count, and a few words for the step it reached. The connection's
end stops every call still running, and so does a stream of its run's events that ends before the run.
"""
import base64
import logging
import threading
from typing import Callable, Optional

from .. import tool_run
from ..artifact_ids import parse_artifact_url
from ..engine import events as ev
from ..engine import records as rec
from ..engine.artifacts import read_whole
from ..engine.errors import (ClientNotPermittedError, EngineError, InvalidParamsError, InvalidRequestError,
                             MethodNotFoundError, TaskNotCancelableError)
from ..engine.names import MARKED
from . import jsonrpc

log = logging.getLogger(__name__)

# The revisions of the first form this server speaks, latest first: a client's is agreed when it is one of them.
SERVED = ('2025-11-25', '2025-06-18', '2025-03-26', '2024-11-05')
LATEST = SERVED[0]
NAME, TITLE = 'tureen', 'Tureen'
INITIALIZE, PING, LIST, CALL = 'initialize', 'ping', 'tools/list', 'tools/call'
INITIALIZED = 'notifications/initialized'
# Calls of one connection running at once; one more is answered as a limit.
MOST_CALLS = 32
# Why the engine ended a stream once its run had ended and its last event was sent (`feed.FINISHED`; feed is not
# imported, as `engine.calls` does not).
FINISHED = 'finished'

# What the client's model reads: protocol text, not translated.
MARKED_WORDS = ('This connection comes from a process Tureen started, such as a command its agent ran; it may list '
                'Tureen’s tools but not call them')
TOO_MANY = f'Too many calls of this connection are running ({MOST_CALLS}); wait for one to end and call again.'
STOPPED = 'The call was stopped before it ended.'


def _text(words: str) -> dict:
    return {'type': 'text', 'text': words}


def failed(words: str) -> dict:
    """A `tools/call` result that says the call did not do its work, in `words` a model reads."""
    return {'content': [_text(words)], 'isError': True}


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
        self._closed = threading.Event()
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
        if method not in (PING, INITIALIZE, LIST, CALL):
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
        return {'protocolVersion': self.agreed, 'capabilities': {'tools': {'listChanged': False}},
                'serverInfo': {'name': NAME, 'title': TITLE, 'version': self.version}}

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
        if len(self.calls) >= MOST_CALLS:
            return failed(TOO_MANY)
        call = _Call(request_id, name, arguments, token)
        if not self.calls.begin(request_id, lambda: self._stop(call)):
            raise InvalidRequestError('The id is already in use on this connection')
        thread = threading.Thread(target=self._start, args=(call,), name='TureenMcpCall', daemon=True)
        try:
            thread.start()
        except RuntimeError:
            self.calls.end(request_id)
            raise
        return None

    def _start(self, call: _Call):
        """On the call's own thread: start its run and follow it."""
        try:
            task = self.engine.send(tool_run.send_params(call.name, call.arguments), self.caller.profile, self.holder)
        except EngineError as error:
            self._finish(call, error=error)  # the engine's own error, its code and data kept
            return
        except Exception:
            log.exception('A tools/call could not be started')
            self._finish(call, error=EngineError('Internal error'))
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
        """The run's stream has ended: the call is answered as its run ended. A stream that ended before its run did
        (`slow`, `error`, `stopped`, `deleted`, `unclosed`, `unsubscribed`) leaves a run nobody follows: it is stopped
        first, so that a client told the call failed does not have it run on, and spend, after all."""
        if record.get('reason') != FINISHED:
            if call.task_id is not None:
                threading.Thread(target=self._cancel_run, args=(call.task_id,), name='TureenMcpCancel',
                                 daemon=True).start()
            self._finish(call, error=EngineError(f'The call could not be followed to its end ({record.get("reason")})'))
        elif call.result is not None:
            self._finish(call, self._result(call.result))
        elif call.error is not None:
            self._finish(call, failed(call.error))
        else:
            self._finish(call, failed(STOPPED))

    def _finish(self, call: _Call, result: Optional[dict] = None, error: Optional[EngineError] = None):
        """Send the call's answer, unless it was cancelled or the connection has ended."""
        if not self.calls.end(call.request_id) or self._closed.is_set():
            return
        self.send(jsonrpc.error_response(call.request_id, error) if error is not None
                  else jsonrpc.response(call.request_id, result))

    def _result(self, found: dict) -> dict:
        """The `tools/call` result of a run that completed, from its result (`tool_run.result_of`)."""
        content = [_text(found['text'])] if found.get('text') else []
        content += [_text(part['text']) for part in found.get('content') or ()
                    if isinstance(part, dict) and part.get('type') == 'text' and isinstance(part.get('text'), str)]
        content += self._images(found)
        made: dict = {'content': content, 'isError': False}
        if isinstance(found.get('structured'), dict):
            made['structuredContent'] = found['structured']
        return made

    def _images(self, found: dict) -> list:
        """Each image the tool stored, inline."""
        urls = found.get('artifactUrls') or ([found['artifactUrl']] if found.get('artifactUrl') else [])
        images = []
        for url in urls:
            try:
                artifact_id = parse_artifact_url(url)
                if not self.engine.read_artifact({'artifactId': artifact_id, 'length': 0})['mediaType'].startswith(
                        'image/'):
                    continue
                data, media_type = read_whole(self.engine, artifact_id)
            except (EngineError, ValueError):
                log.warning('An image a tool stored could not be read: %s', url, exc_info=True)
                continue
            images.append({'type': 'image', 'data': base64.b64encode(data).decode('ascii'), 'mimeType': media_type})
        return images

    # Stopping.

    def _stop(self, call: _Call):
        """A cancel of the call (or the connection's end): its run is stopped, on a thread of its own, since the
        engine's cancel waits for the run to stop."""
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
