"""A comparison as a run of the engine: one prompt sent to two to four models at once, each answering as a
subagent of the run. The checks a tab and the run make, the request a tab or a call fills in, the kind, and a
run read back from its events; no widgets."""
from gettext import gettext as _
import base64
import copy
import json
import logging
import threading
import time
import uuid

import jsonschema
from gi.repository import Gio

from .artifact_ids import ArtifactError, artifact_url, parse_artifact_url
from .chat_run import cut_reasoning, cut_reasoning_words, with_sizes
from .context import estimate_context
from .engine import events as ev
from .engine import reader as rd
from .engine import records as rec
from .engine.run import RunKind, Stopped
from .knowledge import augmented_messages
from .engine.errors import EngineError
from .project_models import NotAgreed
from .providers import ProviderError, RequestCancelled, failure_code, supports, validate_url
from .records import METRIC_KEYS, ModelTarget, RequestSettings, ViewState, WireOptions
from .structured import validate_response
from .tools.tureen import search

# The engine's own search of the sources chosen, written as this tool's call (engine-protocol.md).
SEARCH = 'search_collection'
log = logging.getLogger(__name__)

# The handle kind of each answer a run keeps as its result: `text#1`, numbered in the run.
HANDLE = 'text'
# What a call that starts a comparison takes: the request record's own fields, the prompt and its attachments.
# conductor.md names no such tool yet (it lists `compare` under "Later").
COMPARE = {
    'type': 'object',
    'properties': {
        'prompt': {'type': 'string', 'minLength': 1},
        'targets': {'type': 'array', 'minItems': 2, 'maxItems': 4, 'items': {
            'type': 'object', 'properties': {'hostId': {'type': 'string', 'minLength': 1},
                                             'model': {'type': 'string', 'minLength': 1}},
            'required': ['hostId', 'model'], 'additionalProperties': False}},
        'attachments': {'type': 'array', 'items': {
            'type': 'object', 'properties': {'ref': {'type': 'string'}}, 'required': ['ref'],
            'additionalProperties': False}},
        'system': {'type': 'string'}, 'thinking': {'type': ['boolean', 'string']}, 'options': {'type': 'object'},
        'format': {}, 'knowledge': {'type': 'object'}, 'keepAlive': {'type': ['integer', 'string']},
        'logprobs': {'type': 'boolean'}, 'topLogprobs': {'type': 'integer', 'minimum': 0, 'maximum': 20}},
    'required': ['prompt', 'targets'],
    'additionalProperties': False,
}


# The checks.

class EngineTargets:
    """What `check_targets` asks of the application, answered by the engine's calls (`hosts/get`, `models/list`,
    `models/get`): for the window, whose engine may be the daemon's. A host's connection here only checks what a
    request asks of its type; it is never sent anything, and has no key."""

    def __init__(self, engine):
        self.engine = engine
        self.storage = self

    @property
    def services(self):
        return self

    @property
    def catalog(self):
        return self

    def get_host(self, host_id):
        found = self.engine.get_host({'id': host_id})
        return None if found is None else {'id': found['id'], 'name': found['name'], 'hostname': found['url'],
                                           'provider': found['provider']}

    @staticmethod
    def connection(host):
        # No transport and no key: nothing can be sent through it. The type's class is loaded here, as a request is
        # checked, and never as the window starts.
        from .providers import provider_class
        return provider_class(host['provider'])(host['hostname'], host['id'], transport=None)

    def models(self, connection, cancellable=None):
        if cancellable is not None and cancellable.is_cancelled():
            raise RequestCancelled()
        try:
            listing = self.engine.list_models({'hostId': connection.host_id, 'kind': 'chat'})
        except EngineError as exc:
            raise ProviderError(str(exc)) from None
        return [(entry['name'], listing['details'].get(entry['name'])) for entry in listing['models']]

    def details(self, connection, name, cancellable=None):
        if cancellable is not None and cancellable.is_cancelled():
            raise RequestCancelled()
        try:
            found = self.engine.get_model({'hostId': connection.host_id, 'model': name})
        except EngineError as exc:
            raise ProviderError(str(exc)) from None
        if found.get('details') is None:
            raise ProviderError(_('Error occurred.'))
        return found['details']


def check_targets(app, targets, wire, images=(), cancellable=None, led=None):
    """Each target as it will be asked, (target, host, connection, sees images), or ValueError (ProviderError for
    a host's address that is not one, or a host that cannot say) saying what has to change first. `targets` are `{host_id, model}`; `wire` the WireOptions every target shares; `led` a run's look at
    what it was sent for (`RunContext.led`), by the very row the connection is made from, before the host is asked anything (`NotAgreed`).

    Asks each host for its models, so it is called off the main loop; RequestCancelled once `cancellable` is."""
    cancellable = cancellable or Gio.Cancellable()
    if not 2 <= len(targets) <= 4:
        raise ValueError(_('Choose two to four targets.'))
    identities = [(t['host_id'], t['model']) for t in targets]
    if len(set(identities)) != len(identities):
        raise ValueError(_('Each target must use a different host and model pair.'))
    resolved = []
    for target in targets:
        if cancellable.is_cancelled():
            raise RequestCancelled()
        host = app.storage.get_host(target['host_id']) if target['host_id'] else None
        if host is None or not target['model']:
            raise ValueError(_('Select an available model before sending.'))
        validate_url(host['hostname'])
        refused = led(host, target['model']) if led is not None else None
        if refused is not None:
            raise NotAgreed(refused)
        connection = app.connection(host)
        models = dict(app.services.catalog.models(connection, cancellable))
        if target['model'] not in models:
            raise ValueError(_('Selected model is no longer available.'))
        details = models[target['model']]
        if details is None:
            try:
                details = app.services.catalog.details(connection, target['model'], cancellable)
            except RequestCancelled:
                raise
            except ProviderError:
                details = None
        caps = details.get('capabilities') if details else None
        if caps is not None:
            if 'embedding' in caps and 'completion' not in caps:
                raise ValueError(_('Embedding models cannot generate comparisons.'))
            if 'decision' in caps and 'completion' not in caps:
                raise ValueError(_('Decision models cannot generate text.'))
            if wire.thinking not in (None, False) and 'thinking' not in caps:
                raise ValueError(_('Every target must support the selected thinking option.'))
        # Asked apart from the list: some servers report capabilities one by one.
        if images and supports(details, 'vision') is False:
            raise ValueError(_('Every target must support the shared images.'))
        connection.check(wire, host, target['model'], details)
        family = (details or {}).get('details', {}).get('family', '').replace('-', '').lower()
        if family == 'gptoss' and wire.thinking not in (None, 'low', 'medium', 'high'):
            raise ValueError(_('The selected thinking level is incompatible with a target.'))
        levels = (details or {}).get('thinking_levels')
        if levels is not None and wire.thinking is not None and wire.thinking not in levels:
            raise ValueError(_('The selected thinking level is incompatible with a target.'))
        resolved.append((target, host, connection, supports(details, 'vision') is True))
    return resolved


# The request.

def request_record(settings, targets, editor=None):
    """The request record of a comparison: its targets (`{host_id, model}`), what `settings` (a RequestSettings)
    sends every one of them, the sources it searches, and `editor`, what the tab's editor held besides."""
    wire, view = settings.wire, settings.view
    knowledge = None
    if view.knowledge.get('enabled'):
        knowledge = copy.deepcopy(view.knowledge)
        if view.query_override:
            knowledge['query'] = view.query_override
    return rec.request_record(
        'comparison', targets=[rec.target(t['host_id'], t['model']) for t in targets], system=wire.system or None,
        thinking=wire.thinking, options=copy.deepcopy(wire.options) or None, format=copy.deepcopy(wire.format),
        keep_alive=wire.keep_alive, logprobs=True if wire.logprobs else None,
        top_logprobs=wire.top_logprobs if wire.logprobs else None, knowledge=knowledge,
        editor=copy.deepcopy(editor) if editor else None)


def settings_from_record(record):
    """The RequestSettings a record sends every target, and the editor state it keeps, with no target."""
    knowledge = copy.deepcopy(record.get('knowledge') or {})
    query = knowledge.pop('query', '')
    editor = record.get('editor') or {}
    wire = WireOptions(options=copy.deepcopy(record.get('options') or {}), system=record.get('system'),
                       thinking=record.get('thinking'), format=copy.deepcopy(record.get('format')),
                       keep_alive=record.get('keepAlive'), logprobs=bool(record.get('logprobs')),
                       top_logprobs=record.get('topLogprobs'))
    view = ViewState(show_stats=editor.get('showStats', True), knowledge=knowledge, query_override=query,
                     draft_settings=copy.deepcopy(editor.get('settings') or {}),
                     unsent=copy.deepcopy(editor.get('unsent') or {}))
    return RequestSettings(wire=wire, view=view)


def targets_of(record):
    return [dict(host_id=target['hostId'], model=target['model']) for target in record.get('targets') or []]


def request_message(prompt, attachments=(), context_id=None, message_id=None, draft=None, project_id=None):
    """The message that starts a comparison: its prompt as text, then each attachment, an artifact's
    (id, media type), by its URL. `draft` is the (id, revision) of the draft it was written in,
    `project_id` the project the session it makes is put in."""
    parts = [rec.text_part(prompt)] if prompt else []
    parts += [rec.url_part(artifact_url(artifact_id), media_type) for artifact_id, media_type in attachments]
    return rec.message(message_id or str(uuid.uuid4()), rec.ROLE_USER, parts, context_id=context_id,
                       metadata=rec.start_metadata(draft, project_id=project_id))


def send_params(settings, targets, prompt, attachments=(), context_id=None, draft=None, editor=None, project_id=None):
    """`SendMessage` params that start a comparison in the session `context_id`, or in a new one; the run
    consumes the draft (id, revision) `draft` names."""
    return rec.send_params(request_message(prompt, attachments, context_id, draft=draft, project_id=project_id),
                           request_record(settings, targets, editor))


def request_from_arguments(arguments, resolve=None, context_id=None):
    """The `SendMessage` params a call starts a comparison with: the record's own fields, `prompt`, and
    `attachments` by handle (`{"ref": "image#2"}`), which `resolve` turns into an artifact's (id, media type).

    Arguments the schema or the record refuses raise `records.InvalidRequest`; targets the hosts refuse are
    refused when the run asks them, in the words the tab uses."""
    try:
        jsonschema.validate(arguments, COMPARE)
    except jsonschema.ValidationError as exc:
        raise rec.InvalidRequest(f'compare: {exc.message}', tuple(exc.absolute_path)) from None
    fields = {key: copy.deepcopy(value) for key, value in arguments.items() if key not in ('prompt', 'attachments')}
    record = rec.check_request({'kind': 'comparison', **fields})
    ComparisonKind.check_record(record)
    references = arguments.get('attachments', [])
    if references and resolve is None:
        raise rec.InvalidRequest('attachments: no handle can be resolved here', ('attachments',))
    attachments = [resolve(reference['ref']) for reference in references]
    return rec.send_params(request_message(arguments['prompt'], attachments, context_id), record)


def _usage(provider, model, metrics):
    """A column's token usage, from the counts its host gave on its last chunk; None without them."""
    counted = [metrics.get(name) for name in ('prompt_eval_count', 'eval_count', 'prompt_eval_cached_count',
                                              'prompt_eval_cache_write_count')]
    counted = [value if type(value) is int and value >= 0 else None for value in counted]
    if counted[0] is None and counted[1] is None:
        return None
    cached, written = (value if value is not None and counted[0] is not None and value <= counted[0] else None
                       for value in counted[2:])
    # The two parts are disjoint: a written count that does not fit beside the cached one is left out.
    if written is not None and (cached or 0) + written > counted[0]:
        written = None
    return ev.token_usage(provider, model, counted[0], counted[1], cached_input_tokens=cached,
                          cache_write_input_tokens=written)


def _piece(chunk):
    """What one chunk of a chat stream adds: (content, thinking, logprobs, what it carries for its provider: the parts
    of `carried` that go with no call, as a comparison makes none); a chunk saying an error raises."""
    if 'error' in chunk:
        raise ProviderError(str(chunk['error']))
    message = chunk.get('message') or {}
    content = message.get('content') or chunk.get('response', '')
    thinking = message.get('thinking') or chunk.get('thinking', '')
    logprobs = chunk.get('logprobs') or message.get('logprobs')
    carried = message.get('carried')
    return content, thinking, logprobs, [copy.deepcopy(part) for part in (carried if isinstance(carried, list) else ())
                                         if isinstance(part, dict)
                                         and isinstance(part.get('value'), str) and part.get('call') is None]


# The run.

# How a column ended: answered whole, stopped by itself, or failed. None while it runs, or when the run's stop
# ended it.
ANSWERED, STOPPED, FAILED = 'answered', 'stopped', 'failed'


class _Column:
    """One target being asked, on a thread of its own, as one subagent of the run."""
    calls = ()  # a comparison offers no tools: what `chat_run.cut_reasoning` reads of a reply

    def __init__(self, target, host, connection, sees, claim):
        self.target, self.host, self.connection, self.sees, self.claim = target, host, connection, sees, claim
        self.subagent = None
        self.wire = None
        self.text = ''
        self.thought = ''
        self.usage = None
        self.ended = None
        # What it has open, and its times: when it was asked, and how long its first piece took.
        self.reasoning = self.message = None
        self.started = 0.0
        self.first = None
        self.logprobs: list = []
        self.carried: list = []  # what the reply carried for its provider, written on its answer as it ends


class ComparisonKind(RunKind):
    """One prompt sent to every target at once, each answering as a subagent that streams its text and its
    reasoning; one that fails or is stopped leaves the others answering, as does one whose reply was reasoning alone
    cut off at its length, which fails in words (`chat_run.cut_reasoning`). The run ends done when one answered,
    stopped when each was stopped by itself, and failed otherwise.

    Constructed with the application's context, for its hosts, providers, model claims, catalogue and sources.
    """
    name = 'comparison'
    pausable = False  # it never reaches a safe point: a pause is refused

    def __init__(self, context):
        self.app = context

    @staticmethod
    def check_record(record):
        if 'tools' in record:
            raise rec.InvalidRequest('tools: a comparison sends no tools', ('tools',))
        identities = [(t['hostId'], t['model']) for t in record['targets']]
        if len(set(identities)) != len(identities):
            raise rec.InvalidRequest(_('Each target must use a different host and model pair.'), ('targets',))

    def check(self, record):
        self.check_record(record)

    def title(self, record, message):
        text = ''.join(part['text'] for part in message.get('parts', []) if 'text' in part)
        return (text.strip().splitlines() or [''])[0][:60] or None

    def run(self, context):
        """Each target's model is counted in use from here until its column ends, however the run ends."""
        columns = []
        try:
            for target in targets_of(context.request):
                host = self.app.storage.get_host(target['host_id'])
                connection = self.app.connection(host) if host else None
                claim = self.app.services.models.claim(connection, target['model']) if connection else None
                columns.append(_Column(target, host, connection, False, claim))
            return self._run(context, columns)
        finally:
            for column in columns:
                if column.claim is not None:
                    column.claim.release()

    def _run(self, context, columns):
        app, record = self.app, context.request
        settings = settings_from_record(record)
        wire = settings.wire
        parts = (context.message or {}).get('parts', [])
        prompt = ''.join(part['text'] for part in parts if 'text' in part)
        try:
            images = [base64.b64encode(context.read_artifact(parse_artifact_url(part['url']))[0]).decode('ascii')
                      for part in parts if 'url' in part]
        except (KeyError, ValueError):
            return context.fail(_('Error occurred.'), 'artifact')
        cancel = Gio.Cancellable()
        context.on_cancel(cancel)
        try:
            resolved = check_targets(app, targets_of(record), wire, images, cancel, context.led)
        except RequestCancelled:
            context.check()
            return context.fail(_('Stopped'), 'cancelled')
        except (ValueError, ProviderError) as exc:
            return context.fail(str(exc) or _('Error occurred.'))
        for column, (_target, host, connection, sees) in zip(columns, resolved):
            column.host, column.connection, column.sees = host, connection, sees
            # Each model with the context size it was given, where its host takes one with the request.
            model = column.target['model']
            details = app.services.catalog.cached_details(connection, model)
            column.wire, _sizes = with_sizes(app, connection, model, details, wire, cancel=cancel)
        asked: dict = {'role': 'user', 'content': prompt}
        if images:
            asked['images'] = images
        messages = [asked]
        if wire.system:
            messages.insert(0, {'role': 'system', 'content': wire.system})
        retrieval = None
        if settings.view.knowledge.get('enabled'):
            query = settings.view.query_override or prompt
            try:
                retrieval = search(app.knowledge, settings.view.knowledge, query, cancel)
            except RequestCancelled:
                context.check()
                return context.fail(_('Stopped'), 'cancelled')
            except Exception as exc:
                return context.fail(str(exc) or _('Error occurred.'))
            context.check()
            call = context.tool_call(SEARCH, {'query': query}, origin=ev.ENGINE)
            context.tool_result(call, json.dumps(retrieval, ensure_ascii=False))
        sent = augmented_messages(messages, retrieval)
        # Retrieved images go only to the targets that see them.
        pictures = app.knowledge.hit_images(retrieval) if retrieval else []
        seeing = augmented_messages(messages, retrieval, pictures) if pictures else sent
        # Every column is announced before any is asked, so the log names them in the order they were chosen.
        for column in columns:
            column.subagent = context.subagent(f"{column.host.get('name') or column.host['hostname']} / "
                                               f"{column.target['model']}")
        lock = threading.Lock()
        threads = [threading.Thread(target=self._column, name='TureenComparison',
                                    args=(context, column, seeing if column.sees else sent, column.wire, lock, columns),
                                    daemon=True) for column in columns]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        usage = [column.usage for column in columns if column.usage] or None
        answered = [column for column in columns if column.ended == ANSWERED]
        if answered:
            # What was answered is the run's result, though a stop comes now; one that came first wins.
            with context.keeping():
                artifacts = [context.artifact([rec.text_part(column.text)], name=f'{HANDLE}#{number}')
                             for number, column in enumerate(answered, 1)]
                return context.finish(artifacts, usage=usage)
        context.check()
        if all(column.ended == STOPPED for column in columns):
            return context.cancelled(usage=usage)  # each was stopped by itself: the run is stopped
        return context.fail(_('Every model failed.'), usage=usage)

    def _column(self, context, column, messages, wire, lock, columns):
        """Ask one target and write what it answers under its subagent. A stop of the run ends here at once,
        the engine closing what is open; a stop of this column alone ends it as stopped, and the others go on.
        An answer whose last chunk came is written whole, with what it cost, whichever stop comes with it."""
        subagent, model = column.subagent.id, column.target['model']
        cancellable = Gio.Cancellable()
        context.on_cancel(cancellable, subagent=subagent)
        column.started = time.monotonic()
        try:
            try:
                if cancellable.is_cancelled():
                    raise RequestCancelled()
                with self.app.services.models.using(column.connection, model):
                    for chunk in column.connection.chat(model=model, messages=copy.deepcopy(messages),
                                                        cancellable=cancellable, **wire.provider_args()):
                        # A chunk is taken before a stop is looked at: a stop that comes with the last one does
                        # not lose the answer it ends.
                        piece = _piece(chunk)
                        if chunk.get('done'):
                            done = chunk
                            break
                        self._write(context, column, *piece)
                        if cancellable.is_cancelled():
                            raise RequestCancelled()
                    else:
                        raise ProviderError(_('Response ended before completion.'))
            except RequestCancelled:
                if context.stopping:
                    return  # the run is stopped: the engine closes what is open, keeping the text
                self._close(context, column)
                column.ended = STOPPED
                column.subagent.fail(_('Stopped'), 'cancelled')
                return
            except Stopped:
                return
            except Exception as exc:
                self._close(context, column)
                column.ended = FAILED
                column.subagent.fail(str(exc) or _('Error occurred.'), failure_code(exc))
                return
            # The host's own reason it stopped is said once, as `doneReason`.
            metrics = {key: done[key] for key in METRIC_KEYS if key in done and key != 'done_reason'}
            # What it cost is the run's at once, before the answer's end is written: a stop then keeps it. Said
            # under the lock, so a column that ends later never has its figures replaced by an earlier one's.
            with lock:
                column.usage = _usage(column.connection.kind, model, metrics)
                context.spent([one.usage for one in columns if one.usage] or None)
            with context.holding():
                self._write(context, column, *piece)
                cutting = cut_reasoning(column, done)
                if cutting is not None:
                    self._close(context, column)
                    column.ended = FAILED
                    column.subagent.fail(cut_reasoning_words((wire.options or {}).get('num_predict'), cutting),
                                         'length')
                    return
                try:
                    validation = (validate_response(column.text, wire.format, 'complete')
                                  if wire.format is not None else None)
                except Exception as exc:
                    validation = {'status': 'incomplete', 'error': str(exc)}
                if column.reasoning is not None:
                    column.reasoning.end()
                column.message = column.message or context.text(subagent=subagent)
                if column.carried:
                    # What the reply carried, on its answer, with who made it: a comparison has no later turn to
                    # give it back to, and keeps it as every reply does.
                    column.message.flush()
                    for part in column.carried:
                        kind_of = part.get('type') if isinstance(part.get('type'), str) else None
                        context.emit(ev.reasoning_encrypted_value(
                            'message', column.message.id, part['value'], subagent, ev.carried_metadata(
                                column.connection.kind, column.connection.host_id, model, kind_of)))
                column.message.end(metadata=ev.tureen_metadata(
                    metrics=metrics or None, firstTokenSeconds=column.first,
                    elapsedSeconds=time.monotonic() - column.started, doneReason=done.get('done_reason'),
                    logprobs=column.logprobs or None, validation=validation))
                column.ended = ANSWERED
                column.subagent.finish(metadata=ev.tureen_metadata(usage=column.usage) if column.usage else None)
        except Stopped:
            return
        except Exception:
            # What could not be written fails the run as the engine says; the other columns end as they do.
            column.ended = FAILED
            log.exception('A column of comparison %s could not be written', context.task_id)
        finally:
            if column.claim is not None:
                column.claim.release()

    @staticmethod
    def _write(context, column, content, thinking, logprobs, carried=()):
        """One chunk's text and reasoning under the column's subagent: reasoning opens with the first thinking and
        closes with the first answer. What it carries is kept for the answer's end."""
        column.carried.extend(carried)
        if (content or thinking) and column.first is None:
            column.first = time.monotonic() - column.started
        if thinking:
            column.reasoning = column.reasoning or context.reasoning(column.subagent.id)
            column.reasoning.write(thinking)
            column.thought += thinking
        if content:
            if column.reasoning is not None:
                column.reasoning.end()
                column.reasoning = None
            column.message = column.message or context.text(subagent=column.subagent.id)
            column.message.write(content)
            column.text += content
        if logprobs:
            column.logprobs.extend(logprobs if isinstance(logprobs, list) else [logprobs])

    @staticmethod
    def _close(context, column):
        """End what a column has open as it stops or fails: the text so far is kept."""
        if column.reasoning is not None:
            column.reasoning.end()
        if column.message is not None:
            column.message.end(metadata=ev.tureen_metadata(firstTokenSeconds=column.first,
                                                           elapsedSeconds=time.monotonic() - column.started))


# A run, read back from its events.

# A refused run is shown failed, its refusal as its error.
STATUS = {rd.FINISHED_STATE: 'done', rd.FAILED: 'failed', rd.CANCELLED: 'cancelled', rd.REJECTED: 'failed'}


def _column_of(item, target, host_name):
    """One column as its view and export show it, from its subagent's item (None before it was announced)."""
    fields = (item or {}).get('fields', {})
    message = rd.find(item, rd.MESSAGE) if item else None
    said = (message or {}).get('fields', {})
    thinking = ''.join(found['fields'].get('text', '') for found in rd.find_all(item, rd.REASONING)) if item else ''
    ours = ((said.get('metadata') or {}).get(ev.TUREEN)) or {}
    state = fields.get('state')
    if state == rd.DONE:
        status = 'complete'
    elif state == rd.FAILED:
        status = 'stopped' if fields.get('code') == 'cancelled' else 'failed'
    elif state == rd.ACTIVE:
        status = 'running'
    else:
        status = 'queued'
    usage = (((fields.get('metadata') or {}).get(ev.TUREEN)) or {}).get('usage')
    # The host's name as it was when the run began, which its subagent is named by; a renamed host keeps it.
    named = fields.get('name') or ''
    if named.endswith(' / ' + target['model']):
        host_name = named[:-len(' / ' + target['model'])]
    metadata = {'status': status}
    for key, name in (('metrics', 'metrics'), ('firstTokenSeconds', 'first_token_seconds'),
                      ('elapsedSeconds', 'elapsed_seconds'), ('validation', 'validation'), ('doneReason', 'done_reason')):
        if ours.get(key) is not None:
            metadata[name] = copy.deepcopy(ours[key])
    if status in ('failed', 'stopped') and fields.get('error') and fields.get('code') != 'cancelled':
        metadata['error'] = fields['error']
    return dict(id=fields.get('subagentRunId') or target['model'], name=fields.get('name'),
                host_id=target['host_id'], model=target['model'], host_name=host_name, status=status,
                text=said.get('text', ''), thinking=thinking, logprobs=copy.deepcopy(ours.get('logprobs') or []),
                usage=copy.deepcopy(usage), response_metadata=metadata,
                message_id=message['id'].rpartition(rd.MESSAGE + ':')[2] if message else None)


def run_from_tree(tree, position, host_name=lambda host_id: None):
    """A comparison run as its view and its export show it, from a reader's tree of the run.

    `columns` are one per target in the order chosen, each with its text, thinking, status and figures;
    `references` are the ids of the artifacts sent with it; `retrieval` what the sources gave, or None."""
    fields = tree['fields']
    record = fields.get('request') or {}
    stretch = rd.find(tree, rd.STRETCH)
    asked = (rd.find(stretch, rd.MESSAGE, role='user') or {}).get('fields', {})
    status = STATUS.get(fields['state'], 'running')
    if (status == 'failed' and fields.get('code') == 'interrupted') or fields.get('truncated'):
        status = 'interrupted'
    items = rd.find_all(tree, rd.SUBAGENT)
    targets = targets_of(record)
    columns = [_column_of(items[index] if index < len(items) else None, target, host_name(target['host_id']))
               for index, target in enumerate(targets)]
    if status != 'running':
        for column in columns:
            if column['status'] in ('running', 'queued'):
                # A run that ended leaves no column waiting: the run's end is its end.
                column['status'] = column['response_metadata']['status'] = (
                    'stopped' if status == 'cancelled' else 'failed')
                if status != 'cancelled' and fields.get('error'):
                    column['response_metadata']['error'] = fields['error']
    call = rd.find(stretch, rd.TOOL_CALL, name=SEARCH) or {}
    retrieval = None
    if call.get('fields', {}).get('state') == rd.CALL_ANSWERED and isinstance(call['fields'].get('result'), str):
        try:
            retrieval = json.loads(call['fields']['result'])
        except ValueError:
            retrieval = None
    settings = settings_from_record(record)
    prompt = asked.get('text', '')
    sent = [{'role': 'user', 'content': prompt, **({'images': ['']} if asked.get('artifacts') else {})}]
    cost = ((fields.get('figures') or {}).get('cost') or {}).get('amount')
    return dict(id=fields['taskId'], position=position, status=status, prompt=prompt,
                references=list(asked.get('artifacts') or []), record=copy.deepcopy(record), columns=columns,
                retrieval=retrieval, context_estimate=estimate_context(sent, settings.wire, retrieval),
                usage=copy.deepcopy(fields.get('usage') or []), cost=cost,
                error=fields.get('error') if status in ('failed', 'interrupted') else None,
                messages=[message.get('id') for message in (stretch['fields'].get('given') or [])] if stretch else [],
                answers=[column['message_id'] for column in columns if column['message_id']])


def snapshot(session, runs, read_artifact, host_name=lambda host_id: None):
    """What export writes of a comparison session: its title, and each run's prompt, attachments as base64, and
    every column's answer as a message. `runs` are the session's runs as `read_session` gives them."""
    def encoded(artifact_id):
        try:
            return base64.b64encode(read_artifact(artifact_id)).decode('ascii')
        except (KeyError, OSError, ArtifactError):
            return None  # a file that is gone: the run is written without it
    messages, made = [], []
    for position, reader in enumerate(rd.SessionReader.fold(runs)):
        run = run_from_tree(reader.tree(), position, host_name)
        images = [data for data in map(encoded, run['references']) if data is not None]
        messages.append(dict(role='user', content=run['prompt'], **({'images': images} if images else {})))
        settings = settings_from_record(run['record'])
        for column in run['columns']:
            target = ModelTarget(column['host_id'], None, column['model'], column['host_name'])
            messages.append(dict(role='assistant', model=column['model'], content=column['text'],
                                 thinking_content=column['thinking'],
                                 api_details=RequestSettings(target, settings.wire).api_details(),
                                 response_metadata=dict(column['response_metadata'],
                                                        **({'retrieval': run['retrieval']} if run['retrieval'] else {}))))
        made.append(dict(id=run['id'], position=position, status=run['status'], error=run['error'],
                         targets=[dict(host_id=c['host_id'], model=c['model'], host_name=c['host_name'],
                                       status=c['status']) for c in run['columns']], usage=run['usage']))
    last = rd.SessionReader.fold(runs)[-1].root.fields.get('request') if runs else None
    settings = settings_from_record(last or {})
    return dict(id=session['id'], title=session['title'], kind=session['kind'], created_at=session['created_at'],
                updated_at=session['updated_at'], system=settings.wire.system, options=settings.to_stored(),
                messages=messages, targets=made[-1]['targets'] if made else [], comparisons=made)
