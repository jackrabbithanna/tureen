"""The two requests a local ChatGPT session can make. Permission belongs to the caller of this connection.

A reply's request goes over HTTP, or, for a run that has a seat (`chatgpt_lines`), over the WebSocket kept for the run: the
same body as an event, answered by the same events. Every check of an HTTP request is made for each request there too."""
import hashlib
import json
import logging
import re
import time
import traceback
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field, replace
from gettext import gettext as _
from typing import Any

from gi.repository import Gio

from .. import chatgpt_reasons as reasons
from ..chatgpt_oauth import Failed
from ..structured import parse_json
from . import chatgpt_tools as functions
from . import openai_platform as platform
from .base import OPTION_LABELS, SEARCHES_LEFT, WEB_SEARCH, Capabilities, Provider, function_tools, host_search, supports
from .openai import find, table, text
from .sockets import MESSAGE_BYTES
from .transport import ANSWER, CONNECTION, STATUS, TIMEOUT, ProviderError, RequestCancelled, Soup

log = logging.getLogger(__name__)

USAGE = 'https://chatgpt.com/settings/usage'
LIMIT = 'subscription_sharing_usage_limit_exceeded'
RESTRICTED = ('subscription_sharing_user_not_eligible', 'chatpass_v2_scope_not_authorized')
IDENTITY = ('chatpass_v2_invalid_authorization_context', 'subscription_sharing_invalid_user')
TEMPORARY = ('subscription_sharing_usage_unavailable', 'subscription_sharing_user_unavailable')
UNSUPPORTED = ('subscription_sharing_unsupported_capability', 'subscription_sharing_route_not_supported')
CACHE_KEY = 'prompt_cache_key'
REPLIES = '/v1/responses'
SOCKET = 'wss' + platform.URL.removeprefix('https') + REPLIES
PAST_AGE = 'websocket_connection_limit_reached'  # a connection's 60 minutes are over: the request was not taken
OFFERED_SECONDS = 60  # as long as `services.ModelCatalog` keeps a list


def _limited():
    return _('ChatGPT plan limit reached. Manage usage at {0} before retrying.').format(USAGE)


def _restricted():
    return _('This account or workspace does not allow ChatGPT plan use.')


def _session():
    return _('Check your ChatGPT sign-in and permission to use the plan.')


def _refused(option):
    return ProviderError(_('This server does not accept: {0}.').format(option))


def _efforts(model):
    return platform.MODELS[model][0] if model in platform.MODELS else ()


def _searchable(model):
    return model in platform.MODELS and model not in platform.NO_SEARCH


def describe(model):
    """No guesses about an unrecognised slug, even if it looks like a known model."""
    known = ['completion']
    details: dict = {'capabilities': known, 'thinking_levels': platform.thinking_levels(_efforts(model))}
    if model in platform.MODELS:
        known.extend(('vision', 'documents', 'tools'))
        if _searchable(model):
            known.append(WEB_SEARCH)
        if model in platform.LIMITS:
            details['context_length'] = platform.LIMITS[model][0]
    if details['thinking_levels']:
        known.append('thinking')
    return details


def cache_key(items):
    """One key for every request of a conversation, by which the server finds what it read before: a digest of the
    input through the person's first message. A sub-agent's begins with its own task. No id of Tureen's is in it."""
    first = next((index for index, item in enumerate(items) if item.get('role') == 'user'), 0)
    return hashlib.sha256(json.dumps(items[:first + 1]).encode()).hexdigest()[:32]


def responses_body(model, messages, options=None, thinking=None, logprobs=False, top_logprobs=None,
                   images=None, format=None, keep_alive=None, tools=None, **extra):
    """Build only the preview's allowed fields. All history is supplied anew."""
    refused = [*list(options or {}), *extra]
    for name, used in (('logprobs', logprobs), ('top_logprobs', top_logprobs is not None),
                       ('format', format is not None), ('keep_alive', keep_alive is not None)):
        if used:
            refused.append(name)
    if refused:
        raise _refused(', '.join(refused))
    history = []
    for message in messages:
        role = message.get('role')
        if (role not in ('system', 'developer', 'user', 'assistant', 'tool')
                or not isinstance(message.get('content', ''), str)):
            raise _refused('input')
        if (message.get('tool_calls') or message.get('carried')) and role != 'assistant':
            raise _refused('tools')
        if (message.get('images') or message.get('documents')) and (role != 'user' or model not in platform.MODELS):
            raise _refused('input_image / input_file')
        history.append(dict(message, role='developer') if role == 'system' else message)
    if images and (model not in platform.MODELS or not history or history[-1]['role'] != 'user'):
        raise _refused('input_image')
    platform.check_documents(history)
    try:
        functions.check_history(history)
        if tools and not isinstance(tools, (list, tuple)):
            raise ValueError
        local, search = function_tools(tools), host_search(tools)
        group = functions.namespace(local) if local else None
        if search is not None:
            left = search.get(SEARCHES_LEFT)
            if (len(local) + 1 != len(tools) or set(search) != {'type', 'max_uses', SEARCHES_LEFT}
                    or type(search['max_uses']) is not int or search['max_uses'] < 1
                    or left is not None and (type(left) is not int or left < 1)):
                raise ValueError
    except (ValueError, TypeError, RecursionError):
        raise _refused('tools') from None
    if group and model not in platform.MODELS:
        raise _refused('tools')
    items = platform.input_items(history, images)
    for item in items:
        if item.get('type') == functions.CALL:
            item['namespace'] = functions.NAMESPACE
        if isinstance(item.get('content'), list):
            for part in item['content']:
                if part['type'] == 'input_image' and not re.fullmatch(
                        r'data:image/(?:jpeg|png|webp|gif);base64,[A-Za-z0-9+/]+=*', part['image_url']):
                    raise _refused('input_image')
                if part['type'] == 'input_file' and not re.fullmatch(
                        r'data:application/pdf;base64,[A-Za-z0-9+/]+=*', part['file_data']):
                    raise _refused('input_file')
    body: dict = {'model': model, 'input': items, 'stream': True, 'store': False, CACHE_KEY: cache_key(items)}
    if group:
        body['tools'] = [group]
    if search is not None:
        if not _searchable(model):
            raise functions.search_refused()
        body.setdefault('tools', []).append({'type': platform.SEARCH_TOOL})
        body['include'] = [platform.SEARCH_SOURCES]
    if thinking is not None:
        body['reasoning'] = {'effort': platform.effort(thinking, _efforts(model))}
    return body


class _Request:
    """Only the request being sent can add authorization. Never copy server prose into an error."""

    def __init__(self, connection, stack, model):
        self.connection, self.stack, self.model = connection, stack, model
        self.message = None
        self.secret = ''
        self.pending = ''
        self.search_index = None
        # Of a WebSocket's reply: how many events came, and whether the one that came was a refusal, which ends it.
        self.came = 0
        self.refused = False

    def authorize(self, cancel):
        """Every check of a request before it is sent, and its token, which Sign Out can cancel to the reply's end."""
        connection = self.connection
        connection.guard(self.model, cancel)
        self.secret = self.stack.enter_context(connection.sessions.authorization(
            connection.host_id, cancel, connection.generation, lambda: connection.guard(self.model, cancel)))
        connection.guard(self.model, cancel)
        return self.secret

    def prepare(self, message, cancel):
        self.authorize(cancel)
        self.message = message
        return self.head(message)

    def head(self, message, *_args):
        message.add_flags(Soup.MessageFlags.NO_REDIRECT)
        message.get_request_headers().replace('Authorization', 'Bearer ' + self.secret)
        return self.secret

    def _field(self, value):
        if (isinstance(value, str) and re.fullmatch(r'[a-zA-Z0-9_.\[\]-]{1,128}', value)
                and self.secret not in value and not value.startswith(('sk-', 'eyJ'))):
            return value
        return None

    def _search_denied(self, status, code, param):
        if (self.search_index is None or status == 401 or code in (*IDENTITY, *RESTRICTED, *TEMPORARY)
                or 'scope' in code):
            return False
        if param and param != 'tools':
            return ('web_search' in param or param.startswith(f'tools[{self.search_index}]')
                    or param.startswith(f'tools.{self.search_index}'))
        return (status == 403 or 'policy' in code or 'web_search' in code or code == UNSUPPORTED[0]
                or param == 'tools' and self.search_index == 0)

    def check(self, error, event, round_):
        """Which check of `functions.Round` a reply did not pass, for the run's record (`failure`'s `check`): its place
        in the source, the event's type and its item's type, name, namespace and status, the types of the items
        streamed and of the final response's, and the names of the fields in which those differ. Never a text, an
        argument or an id the server sent."""
        frames = [frame for frame in traceback.extract_tb(error.__traceback__)
                  if frame.filename.endswith('chatgpt_tools.py') and frame.name != '_require']
        item, output = table(event.get('item')), table(event.get('response')).get('output')
        final = output if isinstance(output, list) else []

        def types(items):
            return [self._field(table(one).get('type')) for one in items][:20]

        found = dict(at=f'{frames[-1].name}:{frames[-1].lineno}' if frames else None,
                     event=self._field(event.get('type')), streamed=types(round_.parts.values()), final=types(final))
        if item:
            found['item'] = {name: self._field(item.get(name)) for name in ('type', 'name', 'namespace', 'status')}
        differ = {}
        for index, one in list(round_.finished.items())[:20]:
            last = table(final[index]) if index < len(final) else {}
            names = [self._field(name) for name in sorted({*one, *last}, key=str) if one.get(name) != last.get(name)]
            if last and names:
                differ[str(index)] = names[:20]
        if differ:
            found['differ'] = differ
        return found

    def failure(self, status, decoded, check=None):
        raw = table(decoded)
        response = table(raw.get('response'))
        source = response if response.get('error') or response.get('detail') else raw
        shape = next((name for name in ('error', 'detail') if source.get(name)), 'event' if not status else 'body')
        detail = table(source.get(shape)) if shape in ('error', 'detail') else source
        fields = [detail, source, raw]
        if isinstance(detail.get('error'), dict):
            fields.insert(0, detail['error'])
            shape += '.error'

        def get(name):
            return next((row[name] for row in fields if row.get(name)), None)

        code = self._field(get('code'))
        param = self._field(get('param'))
        if param is None and CACHE_KEY in text(raw.get('detail')):
            param = CACHE_KEY  # refused before the Responses API, which names no field apart from its words
        # Over a WebSocket there is no message of this request's own: the handshake's id is not its id.
        headers = self.message.get_response_headers() if self.message is not None else None
        request = self._field(headers and headers.get_one('x-request-id') or
                              get('request_id') or response.get('request_id'))
        kind = STATUS if status else ANSWER
        status = status or next((value for row in fields for value in (row.get('status_code'), row.get('status'))
                                 if type(value) is int and 100 <= value <= 599), None)
        info = dict(status=status, shape=shape, code=code, param=param, requestId=request,
                    type=self._field(get('type')))
        counts = platform.counts(table(response.get('usage')), 0)
        if counts:
            info['metrics'] = counts
        if check:
            info['check'] = check
        if code == LIMIT:
            info.update(recovery='usage', url=USAGE)
            words = _limited()
        elif self._search_denied(status, code or '', param or ''):
            info.update(recovery='restricted')
            words = str(functions.search_refused())
        elif code in UNSUPPORTED:
            info.update(recovery='unsupported')
            words = str(_refused(param or (self.message.get_uri().get_path() if self.message is not None else REPLIES)))
        elif code in RESTRICTED or 'policy' in (code or '') or 'scope' in (code or ''):
            info.update(recovery='restricted')
            words = _restricted()
        elif status == 401 or code in IDENTITY:
            info.update(recovery='session')
            words = _session()
        elif status == 403:
            info.update(recovery='restricted')
            words = _restricted()
        elif code in TEMPORARY or status == 503:
            info.update(recovery='temporary')
            words = _('The host is busy or could not answer. Try again later.')
        else:
            words = _('The response failed.')
        return ProviderError(words, status, kind, code, info)

    def inspect(self, result):
        if (result.get('error') or result.get('detail') or table(result.get('response')).get('error')
                or table(result.get('response')).get('detail')):
            raise self.failure(None, result)
        if not isinstance(result.get('models'), list):
            raise ProviderError(_('Invalid JSON received from the server'))
        for entry in result['models']:
            if (not isinstance(entry, dict) or self.secret in text(entry.get('slug'))
                    or self.secret in text(entry.get('display_name'))
                    or entry.get('visibility') == 'list' and not text(entry.get('slug')).strip()):
                raise ProviderError(_('Invalid JSON received from the server'))

    def decode(self, line):
        return self._checked(platform.read_event(line, parse_json))

    def received(self, raw):
        """`decode` for a message of a WebSocket. A request refused there is answered by one event with the status HTTP
        would have had, and the connection stays open; an error after other events is the reply's, as in a stream."""
        self.came += 1
        event = platform.read_event(b'data:' + raw, parse_json)
        status = event.get('status')
        if (self.came == 1 and event.get('type') == 'error' and type(status) is int and 100 <= status <= 599):
            self.refused = True
            raise self.failure(status, event)
        return self._checked(event)

    def _checked(self, event):
        if event is not None:
            response = table(event.get('response'))
            if (event.get('type') in ('error', 'response.failed', 'response.incomplete', 'response.cancelled')
                    or event.get('error') or event.get('detail') or response.get('error') or response.get('detail')
                    or response.get('status') in ('failed', 'incomplete', 'cancelled')):
                raise self.failure(None, event)
            if event.get('type') == 'response.output_text.delta':
                # Hold a possible prefix across events so a split echo never reaches the message log.
                event['length'] = len(text(event.get('delta')))
                delta = self.pending + text(event.get('delta'))
                if self.secret in delta:
                    raise ProviderError(_('The response failed.'))
                start = max(0, len(delta) - len(self.secret) + 1)
                while start < len(delta):
                    match = delta.find(self.secret[0], start)
                    if match < 0:
                        start = len(delta)
                        break
                    if self.secret.startswith(delta[match:]):
                        start = match
                        break
                    start = match + 1
                event['delta'], self.pending = delta[:start], delta[start:]
        return event


@dataclass(frozen=True)
class ChatGPTProvider(Provider):
    kind = 'chatgpt'
    fixed_url = platform.URL
    label = default_name = name_example = 'ChatGPT'
    is_paid = True
    capabilities = Capabilities(tools=True, web_search=True, carries_reasoning=True, thinking_levels=True, documents=True,
                                page_tokens=platform.PAGE_TOKENS, left_out=tuple(OPTION_LABELS))
    sessions: Any = field(default=None, repr=False, compare=False)
    generation: int | None = None
    allows: Any = field(default=None, repr=False, compare=False)
    seat: Any = field(default=None, repr=False, compare=False)  # the `chatgpt_lines.Seat` of a run with a WebSocket

    @property
    def registration(self):
        if self.sessions is None or not self.host_id or self.generation is None:
            return None
        try:
            return self.sessions.history_tag(self.host_id, self.generation)
        except Failed as exc:
            raise _local_error(exc) from None

    @classmethod
    def check_url(cls, url):
        if url != platform.URL:
            raise ValueError(_('OpenAI requires {0}.').format(platform.URL))

    def guard(self, model=None, cancel=None):
        """Check the originating action, even for a cache hit. No token lookup."""
        try:
            if cancel is not None and cancel.is_cancelled():
                raise RequestCancelled(_('Request stopped'))
            if (self.url != platform.URL or not self.host_id or self.credential_id or self.generation is None
                    or not self.sessions or not self.allows or not self.allows(self.host_id, self.generation, model)):
                raise ProviderError(_session())
            if self.sessions.usage_paused(self.host_id, self.generation):
                raise ProviderError(_limited(), code=LIMIT, diagnostics=dict(recovery='usage', url=USAGE))
        except Failed as exc:
            raise _local_error(exc) from None

    @contextmanager
    def _request(self, model=None):
        try:
            with ExitStack() as stack:
                request = _Request(self, stack, model)
                try:
                    yield request
                except ProviderError as error:
                    info = error.diagnostics or {}
                    if error.code == LIMIT:
                        self.sessions.usage_limit(self.host_id, self.generation)
                    elif info.get('recovery') == 'session' or error.status == 401:
                        self.guard(model)
                        state = self.sessions.state(self.host_id)
                        info.update(session=state.status, plan=state.plan)
                    raise
        except Failed as exc:
            raise _local_error(exc) from None

    def model_capabilities(self, details):
        return replace(self.capabilities, tools=supports(details, 'tools') is True,
                       web_search=supports(details, WEB_SEARCH) is True,
                       documents=supports(details, 'documents') is True,
                       thinking_levels=supports(details, 'thinking') is True)

    def check(self, wire, host, model, details):
        super().check(wire, host, model, details)
        self.request_body(model, [], tools=wire.tools, **wire.provider_args())

    request_body = staticmethod(responses_body)
    list_embedding_models = embedding_context = Provider._unavailable

    def _learned(self):
        try:
            return self.sessions.learned(self.host_id, self.generation)
        except Failed as exc:
            raise _local_error(exc) from None

    def list_models(self, timeout=10, cancellable=None):
        cancel = cancellable or Gio.Cancellable()
        for attempt in range(2):
            self.guard(cancel=cancel)
            try:
                with self._request() as request:
                    raw = self.transport.request(platform.URL + '/v1/models', method='GET', timeout=timeout,
                                                 cancellable=cancel, prepare=request.prepare, failure=request.failure,
                                                 inspect_answer=request.inspect)
                    self.guard(cancel=cancel)
                    found = [{'name': entry['slug'], 'display_name': text(entry.get('display_name')) or entry['slug']}
                             for entry in platform.entries(raw.get('models'))
                             if entry.get('visibility') == 'list' and text(entry.get('slug')).strip()]
                    self._learned().models = dict.fromkeys((model['name'] for model in found), time.monotonic())
                    return found
            except ProviderError as error:
                if attempt or (error.diagnostics or {}).get('recovery') != 'temporary':
                    raise
                time.sleep(.25)

    def show_model(self, name, timeout=10, cancellable=None):
        find(self.list_models(timeout, cancellable), 'name', name)
        return describe(name)

    def probe(self, cancellable=None):
        return _('Connected\nAvailable models: {0}').format(len(self.list_models(cancellable=cancellable)))

    def chat(self, model, messages, options=None, thinking=None, logprobs=False, top_logprobs=None, images=None,
             timeout=300, cancellable=None, format=None, keep_alive=None, tools=None, **extra):
        cancel = cancellable or Gio.Cancellable()
        body = self.request_body(model, messages, options, thinking, logprobs, top_logprobs, images, format,
                                 keep_alive, tools, **extra)
        self.guard(model, cancel)
        learned = self._learned()
        seen = learned.models.get(model)
        if seen is None or time.monotonic() - seen >= OFFERED_SECONDS:
            self.show_model(model, cancellable=cancel)
            self.guard(model, cancel)
        if not learned.cache_key:
            del body[CACHE_KEY]
        while True:
            try:
                yield from self._reply(model, body, timeout, cancel)
                return
            except ProviderError as error:
                if error.kind != STATUS or CACHE_KEY not in body or (error.diagnostics or {}).get('param') != CACHE_KEY:
                    learned.models.pop(model, None)  # the next request asks for the list again
                    raise
            # Refused before any reply, for a field the request can do without. This sign-in's requests leave it out.
            log.warning('The ChatGPT plan refused %s: requests are sent without it', CACHE_KEY)
            learned.cache_key = False
            del body[CACHE_KEY]

    def _events(self, request, body, timeout, cancel):
        seat = self.seat
        if (seat is not None and not seat.lines.over_http(seat)
                and (yield from self._over_socket(request, body, timeout, cancel))):
            return
        yield from self.transport.stream_lines(platform.URL + REPLIES, body, timeout, cancel, decode=request.decode,
                                               prepare=request.prepare, failure=request.failure)

    def _over_socket(self, request, body, timeout, cancel):
        """The reply's events over the run's own WebSocket, and True; False, with none yielded, where the request is to go
        over HTTP: it is too large, or the run has no WebSocket.

        A request goes again, once and on a new connection, only where it cannot have been taken: nothing of it was
        sent, or its one answer was that the connection is too old. Whatever else breaks once it was sent ends the reply
        and the connection. The connection is given back as soon as the reply's last event has come."""
        sent = {'type': 'response.create', **{name: value for name, value in body.items() if name != 'stream'}}
        if len(json.dumps(sent)) > MESSAGE_BYTES:
            return False
        secret = request.authorize(cancel)
        lines, again = self.seat.lines, None
        while True:
            line = lines.take(self.seat, secret, SOCKET, request.head, cancel, again)
            if line is None:
                return False
            held = True
            why: str | None = reasons.UNREAD
            try:
                self.guard(request.model, cancel)
                try:
                    line.socket.send(sent)
                except RequestCancelled:
                    raise
                except ProviderError:
                    why = None
                    if again:
                        raise
                    again = reasons.FOUND_CLOSED
                    continue
                events = line.socket.events(timeout, cancel, request.received)
                try:
                    for event in events:
                        if event.get('type') == 'response.completed':
                            events.close()
                            held = False
                            lines.rest(line)
                            yield event
                            return True
                        yield event
                finally:
                    events.close()
            except RequestCancelled:
                raise
            except ProviderError as error:
                if request.refused and error.code == PAST_AGE:
                    why = reasons.REFUSED_AGE
                    if again:
                        raise
                    again, request.came, request.refused = why, 0, False
                    continue
                if request.refused:
                    held = False
                    lines.rest(line)
                elif error.kind == TIMEOUT:
                    why = reasons.SILENT
                elif error.kind == CONNECTION:
                    why, code = None, line.socket.close_code
                    if not request.came and code == Soup.WebsocketCloseCode.TOO_BIG:
                        return False
                    if code is not None:  # the server's own end of it, which over HTTP is a body that ends early
                        raise ProviderError(_('Response ended before completion.')) from None
                raise
            finally:
                if held:
                    lines.end(line, self.seat.why() if cancel.is_cancelled() else why)

    def _reply(self, model, body, timeout, cancel):
        round_ = functions.Round(body)
        unfit = None
        with self._request(model) as request:
            if round_.search:
                request.search_index = len(body['tools']) - 1
            lines = self._events(request, body, timeout, cancel)
            try:
                for event in lines:
                    self.guard(model, cancel)
                    if event is None:
                        continue
                    kind = event.get('type')
                    if unfit is None:
                        try:
                            round_.take(event)
                        except (TypeError, ValueError, KeyError) as error:
                            # Keep streamed text and a subsequent failure's diagnostics, never partial calls.
                            unfit = request.check(error, event, round_)
                    if kind == 'response.output_text.delta' and event.get('delta'):
                        yield {'message': {'content': text(event.get('delta'))}}
                    elif kind == 'response.completed':
                        response = table(event.get('response'))
                        if unfit or response.get('status') != 'completed' or response.get('incomplete_details'):
                            raise request.failure(None, event, unfit)
                        try:
                            message = round_.finish(response, request.secret, self.registration)
                        except (TypeError, ValueError, KeyError, RecursionError) as error:
                            raise request.failure(None, event, request.check(error, event, round_)) from None
                        self.guard(model, cancel)
                        figures = platform.counts(table(response.get('usage')), 0, len(message.get('searches', ())))
                        message['content'] = request.pending
                        reason = 'tool_calls' if 'tool_calls' in message else 'stop'
                        self._learned().models[model] = time.monotonic()  # a reply shows it as well as the list
                        yield dict(message=message, done=True, done_reason=reason, **figures)
                        return
                raise ProviderError(_('Response ended before completion.'))
            finally:
                lines.close()


def _local_error(error):
    if error.code == 'cancelled':
        return RequestCancelled(_('Request stopped'))
    return ProviderError(_restricted() if error.code == 'planOff' else _session(),
                         diagnostics=dict(recovery='session', session=error.code))
