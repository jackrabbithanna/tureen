"""A chat as runs of the engine: one run is one user turn and the model's answer to it. The checks the run makes,
the request a tab or a call fills in, the context a turn is sent with, and the kind; no widgets.

A turn's context is built as the chat before the engine built it (`session.api_messages`, `ChatStrategy.begin`):
the session's current messages in their order, the system prompt first, a reply with nothing said and no calls
left out, thinking sent back, a host's calls as it made them followed by their results, the images of every turn
unless the model is known not to see them, and the passages found for this turn added to its message alone.
The messages are the run store's derived rows; what the rows leave out (thinking, a call as the host made it,
which results a stop wrote, which runs never reached their host) comes from one bounded read of the logs
(`RunStore.context_details`), never from folding them.

A run that ends before its host is asked (a check fails, its search is given up, it is stopped meanwhile) says
so on the event that closes it (`asked: false` under Tureen's key), and its messages are never sent again: as
before, nothing of such a turn was kept.
"""
from gettext import gettext as _
import base64
import copy
import json
import logging
import time
import uuid

import jsonschema
from gi.repository import Gio

from .artifact_ids import URL_PREFIX, artifact_url, parse_artifact_url
from .context import estimate_context
from .engine import events as ev
from .engine import reader as rd
from .engine import records as rec
from .engine.run import RunKind
from .knowledge import augmented_messages, validate_rag
from .providers import ProviderError, RequestCancelled, supports, validate_url
from .records import METRIC_KEYS, ModelTarget, RequestSettings, ViewState, WireOptions
from .run_derived import call_uid
from .lanes import model_key
from .structured import validate_response
from .tool_calling import InvalidTools, inspect_calls, parse_tools
from .tools.tureen import search

log = logging.getLogger(__name__)

# The engine's own search of the sources chosen, written as this tool's call (engine-protocol.md).
SEARCH = 'search_collection'
# The handle kind of the answer a run keeps as its result: `text#1`.
HANDLE = 'text'
# How a reply ended, as its end's metadata says (today's `status`).
COMPLETE, STOPPED, FAILED = 'complete', 'stopped', 'failed'
# What a failed search asks, as the window's dialog does: search again, go on without passages, or keep the draft.
RETRY, WITHOUT, KEEP = 'retry', 'without_knowledge', 'keep_draft'
# A tool message given with this `error` cancels the call it answers: a round answered in part and cancelled.
CANCELLED_RESULT = 'cancelled'
# Pieces of a reply are sent at most this often, as the window drew them.
BATCH_SECONDS = 0.05
# The panel's state a record keeps in `editor`, by the names `ViewState` has.
EDITOR = {'showStats': 'show_stats', 'outputMode': 'output_mode', 'schemaText': 'schema_text',
          'toolsEnabled': 'tools_enabled', 'toolsText': 'tools_text', 'draftSettings': 'draft_settings',
          'unsent': 'unsent', 'extra': 'extra'}

# What a `generate_text` tool call takes (conductor.md, its version 1); a role is resolved before the call comes here.
GENERATE_TEXT = {
    'type': 'object',
    'properties': {
        'role': {'type': 'string'},
        'model': {'type': 'object', 'properties': {'host': {'type': 'string'}, 'name': {'type': 'string'}},
                  'required': ['host', 'name'], 'additionalProperties': False},
        'prompt': {'type': 'string', 'minLength': 1},
        'system': {'type': 'string'},
        'images': {'type': 'array', 'items': {'$ref': '#/$defs/ref'}, 'maxItems': 8},
        'schema': {'type': 'object'},
        'temperature': {'type': 'number', 'minimum': 0, 'maximum': 2},
        'max_tokens': {'type': 'integer', 'minimum': 1}},
    'required': ['prompt'],
    'additionalProperties': False,
    '$defs': {'ref': {'type': 'object', 'properties': {'ref': {'type': 'string'}}, 'required': ['ref'],
                      'additionalProperties': False}},
}


def _not_asked():
    return ev.tureen_metadata(asked=False)


# Tools: OpenAI's form as pasted and sent, AG-UI's as the record holds them.

def agui_tools(tools):
    """Function tools in OpenAI's form (`tool_calling.parse_tools`) as AG-UI `Tool`s. What the round trip would
    not give back (a missing description, keys of its own) is kept whole under Tureen's key in the metadata."""
    made = []
    for tool in tools or []:
        function = tool['function']
        item = ev.tool(function['name'], function.get('description', ''), function.get('parameters'))
        if openai_tool(item) != tool:
            item['metadata'] = ev.tureen_metadata(definition=copy.deepcopy(tool))
        made.append(item)
    return made


def openai_tool(tool):
    """An AG-UI `Tool` as a host is sent it."""
    kept = ((tool.get('metadata') or {}).get(ev.TUREEN) or {}).get('definition')
    if kept is not None:
        return copy.deepcopy(kept)
    function = {'name': tool['name'], 'description': tool['description']}
    if 'parameters' in tool:
        function['parameters'] = copy.deepcopy(tool['parameters'])
    return {'type': 'function', 'function': function}


def check_tools(tools):
    """Refuse, with `records.InvalidRequest`, tools a chat could not send as the window would: each, as the host
    is sent it, passes `tool_calling.parse_tools`, and a definition kept for it is its own."""
    for index, tool in enumerate(tools or []):
        kept = ((tool.get('metadata') or {}).get(ev.TUREEN) or {}).get('definition')
        if kept is not None and not (isinstance(kept, dict) and isinstance(kept.get('function'), dict)
                                     and kept['function'].get('name') == tool['name']):
            raise rec.InvalidRequest(f'tools/{index}/metadata: the definition kept is not this tool\'s',
                                     ('tools', index, 'metadata'))
    if tools:
        try:
            parse_tools(json.dumps([openai_tool(tool) for tool in tools]))
        except InvalidTools as exc:
            raise rec.InvalidRequest(f'tools: {exc}', ('tools',)) from None


# The request.

def _parses_to(text, value):
    """Whether the JSON `text` is exactly `value` (not None)."""
    if value is None or not isinstance(text, str):
        return False
    try:
        return json.loads(text) == value
    except (ValueError, RecursionError):
        return False


def _editor_of(view, wire):
    """The panel's state a record keeps: what differs from a new panel's, the sources chosen though switched off
    among it (sources switched on are the record's `knowledge`). The tools' and the schema's text are kept as
    they were written; while the whole is over the editor's bound, those that are what the record sends are
    left out first (`settings_from_record` writes them again from it), then those that were not applied, the
    tools' first, rather than the request be refused."""
    blank = ViewState()
    made = {key: copy.deepcopy(getattr(view, name)) for key, name in EDITOR.items()
            if getattr(view, name) != getattr(blank, name)}
    if view.knowledge and not view.knowledge.get('enabled'):
        made['knowledge'] = copy.deepcopy(view.knowledge)
        if view.query_override:
            made['knowledge']['query'] = view.query_override

    def over():
        return len(json.dumps(made, ensure_ascii=False).encode()) > rec.EDITOR_BYTES
    sent = {'toolsText': wire.tools, 'schemaText': wire.format if isinstance(wire.format, dict) else None}
    for applied in (True, False):
        for key in ('toolsText', 'schemaText'):
            if key in made and over() and _parses_to(made[key], sent[key]) == applied:
                if not applied:
                    log.warning('The panel\'s %s is too large to keep with the request; it is left out', key)
                del made[key]
    return made or None


def request_record(settings, supersedes=None):
    """The request record of a chat turn: its target and what `settings` (a RequestSettings, its tools in
    OpenAI's form) sends, the sources it searches (`query` the override), the panel's state as `editor`, and the
    messages it replaces."""
    wire, view, target = settings.wire, settings.view, settings.target
    knowledge = None
    if view.knowledge.get('enabled'):
        knowledge = copy.deepcopy(view.knowledge)
        if view.query_override:
            knowledge['query'] = view.query_override
    return rec.request_record(
        'chat', target=record_target(target), system=wire.system or None,
        thinking=wire.thinking, options=copy.deepcopy(wire.options) or None, format=copy.deepcopy(wire.format),
        tools=agui_tools(wire.tools) or None, knowledge=knowledge, keep_alive=wire.keep_alive,
        logprobs=True if wire.logprobs else None, top_logprobs=wire.top_logprobs if wire.logprobs else None,
        editor=_editor_of(view, wire), supersedes=list(supersedes) if supersedes else None)


def record_target(target):
    """A ModelTarget as a request record holds it: with the host's name and address it had when sent."""
    return rec.target(target.host_id, target.model, target.host_name, target.url)


def target_of(record):
    """The ModelTarget a request record names, with the host's name and address as they were when it was sent
    (None for a record that did not keep them)."""
    target = record.get('target')
    return ModelTarget(target['hostId'], target.get('hostUrl'), target['model'], target.get('hostName')) if target else None


def settings_from_record(record):
    """The RequestSettings a record sends (tools in OpenAI's form) and the panel's state it keeps: sources
    switched off come back from the panel's state, as they were chosen."""
    editor = record.get('editor') or {}
    knowledge = copy.deepcopy(record.get('knowledge') or editor.get('knowledge') or {})
    query = knowledge.pop('query', '')
    tools = [openai_tool(tool) for tool in record.get('tools') or []] or None
    wire = WireOptions(options=copy.deepcopy(record.get('options') or {}), system=record.get('system'),
                       thinking=record.get('thinking'), format=copy.deepcopy(record.get('format')),
                       keep_alive=record.get('keepAlive'), tools=tools, logprobs=bool(record.get('logprobs')),
                       top_logprobs=record.get('topLogprobs'))
    kept = {name: copy.deepcopy(editor[key]) for key, name in EDITOR.items() if key in editor}
    kept.setdefault('tools_enabled', bool(tools))
    # Texts left out because they were what is sent, written again from it: their own spacing is not kept.
    if tools and 'tools_text' not in kept:
        kept['tools_text'] = json.dumps(tools, indent=2, ensure_ascii=False)
    if isinstance(wire.format, dict) and 'schema_text' not in kept:
        kept['schema_text'] = json.dumps(wire.format, indent=2, ensure_ascii=False)
    view = ViewState(knowledge=knowledge, query_override=query, **kept)
    return RequestSettings(target=target_of(record), wire=wire, view=view)


def request_message(prompt, attachments=(), context_id=None, message_id=None, draft=None):
    """The message of a turn: its prompt as text, then each attachment, an artifact's (id, media type), by its
    URL. `draft` is the (id, revision) of the draft it was written in."""
    parts = [rec.text_part(prompt)] if prompt else []
    parts += [rec.url_part(artifact_url(artifact_id), media_type) for artifact_id, media_type in attachments]
    return rec.message(message_id or str(uuid.uuid4()), rec.ROLE_USER, parts, context_id=context_id,
                       metadata=rec.draft_metadata(*draft) if draft else None)


def send_params(settings, prompt, attachments=(), context_id=None, draft=None, supersedes=None):
    """`SendMessage` params that start a turn in the session `context_id`, or in a new one."""
    return rec.send_params(request_message(prompt, attachments, context_id, draft=draft),
                           request_record(settings, supersedes))


def tool_results_params(task_id, results, generation=None, message_id=None, cancel_rest=()):
    """`SendMessage` params answering a run's pending tool calls: `results` are (toolCallId, text). With
    `cancel_rest`, the ids of the calls not answered, the round is cancelled as the window's Cancel did: those
    get today's words for a cancelled call, and the run ends with what was given, asking the model nothing.
    `generation` is the task's as it was read (a number, or ProtoJSON's string of one)."""
    generation = None if generation is None else int(generation)
    messages = [ev.tool_message(str(uuid.uuid4()), call_id, content) for call_id, content in results]
    messages += [ev.tool_message(str(uuid.uuid4()), call_id,
                                 _('Tool result not provided: tool round cancelled by user.'), CANCELLED_RESULT)
                 for call_id in cancel_rest]
    return rec.send_params(rec.tool_results_message(message_id or str(uuid.uuid4()), task_id, messages),
                           if_generation_match=generation)


def search_answer_params(task_id, interrupt_id, choice, generation=None, message_id=None):
    """`SendMessage` params answering a failed search: `choice` is RETRY, WITHOUT or KEEP."""
    generation = None if generation is None else int(generation)
    entry = ev.resume_entry(interrupt_id, payload={'optionId': choice})
    return rec.send_params(rec.resume_message(message_id or str(uuid.uuid4()), task_id, [entry]),
                           if_generation_match=generation)


def turn_of(tree):
    """What one run's tree says of its turn: (prompt, attachments as (id, media type), the uids of every message
    it added to the session). Not used by any view yet: for a regenerate or an edit."""
    asked = (rd.find(tree, rd.MESSAGE, role='user') or {}).get('fields', {})
    sources = [part.get('source') for part in asked.get('parts') or [] if isinstance(part, dict)]
    attachments = [(source['value'][len(URL_PREFIX):], source.get('mimeType')) for source in sources
                   if isinstance(source, dict) and source.get('type') == 'url'
                   and str(source.get('value')).startswith(URL_PREFIX)]
    messages = {item['id'].rpartition(rd.MESSAGE + ':')[2] for item in rd.find_all(tree, rd.MESSAGE)}
    uids = [item['id'].rpartition(rd.MESSAGE + ':')[2] for item in rd.find_all(tree, rd.MESSAGE)]
    for call in rd.find_all(tree, rd.TOOL_CALL):
        fields = call['fields']
        if fields.get('parent') not in messages:
            uids.append(call_uid(tree['fields']['taskId'], call['id'].rpartition(rd.TOOL_CALL + ':')[2]))
        if fields.get('resultId'):
            uids.append(fields['resultId'])
    return asked.get('text', ''), attachments, uids


def regenerate_params(settings, turns, context_id):
    """A new run asking the first of `turns` (the trees of the current runs from that one on, every one of
    them) again: it repeats the prompt and its attachments and replaces their messages. Not used by any view
    yet: today's chat has no regenerate."""
    prompt, attachments, _uids = turn_of(turns[0])
    return edit_params(settings, turns, prompt, attachments, context_id)


def edit_params(settings, turns, prompt, attachments, context_id):
    """A new run asking `prompt` with `attachments` in place of the first of `turns` and all after it. Not used by
    any view yet: today's chat has no edit."""
    supersedes = [uid for tree in turns for uid in turn_of(tree)[2]]
    return send_params(settings, prompt, attachments, context_id, supersedes=supersedes)


def request_from_arguments(arguments, target=None, resolve=None, context_id=None):
    """The `SendMessage` params a `generate_text` tool call (conductor.md) starts a turn with, in a new session
    or `context_id`. `target` is the (host id, model) its role or model was resolved to; without one, its
    `model` names them as `{"host", "name"}`. `resolve` turns an image's handle (`{"ref": "image#2"}`) into an
    artifact's (id, media type). `schema` becomes the format, `temperature` and `max_tokens` the options.

    Arguments the schema or the record refuses raise `records.InvalidRequest`; a target the host refuses is
    refused when the run asks it, in the words the tab uses."""
    try:
        jsonschema.validate(arguments, GENERATE_TEXT)
    except jsonschema.ValidationError as exc:
        raise rec.InvalidRequest(f'generate_text: {exc.message}', tuple(exc.absolute_path)) from None
    if target is None:
        model = arguments.get('model')
        if model is None:
            raise rec.InvalidRequest('model: a generate_text call names its model, or is resolved to one', ('model',))
        target = (model['host'], model['name'])
    options = {}
    if 'temperature' in arguments:
        options['temperature'] = arguments['temperature']
    if 'max_tokens' in arguments:
        options['num_predict'] = arguments['max_tokens']
    images = arguments.get('images', [])
    if images and resolve is None:
        raise rec.InvalidRequest('images: no handle can be resolved here', ('images',))
    attachments = []
    for index, image in enumerate(images):
        try:
            attachments.append(resolve(image['ref']))
        except Exception as exc:
            raise rec.InvalidRequest(f"images/{index}: {image['ref']} is no handle of this run ({exc})",
                                     ('images', index)) from None
    settings = RequestSettings(target=ModelTarget(target[0], None, target[1]),
                               wire=WireOptions(options=options, system=arguments.get('system'),
                                                format=copy.deepcopy(arguments.get('schema'))))
    params = send_params(settings, arguments['prompt'], attachments, context_id)
    ChatKind.check_record(rec.read_send(params).request)
    return params


# The checks.

def check_target(app, target, wire, images=False, cancellable=None):
    """(host, connection, sees images) for the record's target, or ValueError (ProviderError for an address that
    is not one, or a host that cannot say) saying what has to change first, as the tab says it. `images` says
    whether this turn attaches any. Asks the host for its models, so it is called off the main loop."""
    cancellable = cancellable or Gio.Cancellable()
    host = app.storage.get_host(target['hostId']) if target.get('hostId') else None
    if not host:
        raise ValueError(_('No host configured.'))
    validate_url(host['hostname'])
    model = target.get('model')
    if not model:
        raise ValueError(_('Select an available model before sending.'))
    if model_key(host, model) in app.services.models.reserved:
        raise ValueError(_('Wait for this model to finish unloading before sending.'))
    connection = app.connection(host)
    models = dict(app.services.catalog.models(connection, cancellable))
    if model not in models:
        raise ValueError(_('Selected model is no longer available.'))
    details = models[model]
    if details is None:
        try:
            details = app.services.catalog.details(connection, model, cancellable)
        except RequestCancelled:
            raise
        except ProviderError:
            details = None
    sees = supports(details, 'vision')
    if images and sees is False:
        raise ValueError(_('Remove draft images or select a vision model to send.'))
    connection.check(wire, host, model, details)
    return host, connection, sees


# The context of a turn.

def _not_asked_runs(details):
    """The runs that ended before their host was asked. Each closing event with Tureen's metadata says whether
    the host had been asked by then (`asked: false`, or anything else for yes); a bare one, as the engine writes
    for a stop of a run that waits, says what the one before it said. A restart that closed a run which had
    begun no reply closed one not asked as well."""
    said, last, replied = {}, {}, set()
    for event in details['events']:
        if event['type'] in (ev.RUN_FINISHED, ev.RUN_ERROR):
            last[event['run_id']] = event
            if event['ours']:
                said[event['run_id']] = event['ours'].get('asked') is not False
        elif event['type'] in (ev.TEXT_MESSAGE_START, ev.REASONING_MESSAGE_START) and event['role'] != 'user':
            replied.add(event['run_id'])
    found = set()
    for run_id, state in details['runs'].items():
        closing = last.get(run_id)
        if state not in (rec.FAILED, rec.CANCELED) or closing is None:
            continue
        if said.get(run_id) is False:
            found.add(run_id)
        elif closing['type'] == ev.RUN_ERROR and closing['code'] == 'interrupted' and run_id not in replied:
            found.add(run_id)
    return found


def context_of(details, run_id=None):
    """The messages a turn's context is built from, as a model is sent them, from `RunStore.context_details`:
    each a chat message whose `images` are artifact ids yet.

    Each run's messages go together, in their order, where the run's first message stands (derived positions):
    a run that replaces a turn takes its place with all it said, though its later messages were given places
    after the turns that follow it; and its own context is what came before it and its own, never a later turn
    left current. Returns (messages, retrieval): what the engine's search in the run `run_id` found, for its
    continuation to send again."""
    calls, results, thinking, firsts = {}, {}, {}, {}
    stretch_of = {}
    for event in details['events']:
        kind, owner = event['type'], event['owner']
        if owner is not None:
            continue
        stretch = (event['run_id'], event['stretch_id'])
        if kind == ev.TOOL_CALL_START:
            calls[event['call_id']] = event
        elif kind == ev.TOOL_CALL_RESULT:
            results[event['message_id']] = event
        elif kind == ev.REASONING_MESSAGE_START:
            thinking[stretch] = thinking.get(stretch, '') + (event['content'] or '')
        elif kind == ev.TEXT_MESSAGE_START and event['role'] != 'user':
            firsts.setdefault(stretch, event['message_id'])
            stretch_of[event['message_id']] = stretch
    dropped = _not_asked_runs(details)
    state = details['runs']
    first = {}
    for row in details['messages']:
        first[row['run_id']] = min(first.get(row['run_id'], row['position']), row['position'])
    before = first.get(run_id)
    made, children, order = {}, {}, []
    retrieval = None
    for row in sorted(details['messages'], key=lambda row: (first[row['run_id']], row['position'])):
        if row['run_id'] in dropped or (before is not None and first[row['run_id']] > before):
            continue
        uid, role = row['uid'], row['role']
        if role == 'user':
            message = {'role': 'user', 'content': row['content']}
            if row['artifacts']:
                message['images'] = [artifact['id'] for artifact in row['artifacts']]
        elif role == 'assistant':
            sent = []
            for call in row['tool_calls'] or []:
                started = calls.get(call.get('id'))
                ours = (started or {}).get('ours') or {}
                if started is not None and ours.get('origin') != ev.ENGINE and 'call' in ours:
                    sent.append(copy.deepcopy(ours['call']))
            message = {'role': 'assistant', 'content': row['content']}
            stretch = stretch_of.get(uid)
            if stretch is not None and firsts.get(stretch) == uid and thinking.get(stretch):
                message['thinking'] = thinking[stretch]
            if sent:
                message['tool_calls'] = sent
            if not row['content'] and not sent:
                continue  # nothing said and no call: left out, as before (an engine's own call among them)
        elif role == 'tool':
            started = calls.get(row['tool_call_id'])
            ours = (started or {}).get('ours') or {}
            if started is None:
                continue
            if ours.get('origin') == ev.ENGINE:
                result = (results.get(uid) or {}).get('ours') or {}
                if started['name'] == SEARCH and 'error' not in result and row['run_id'] == run_id:
                    try:
                        retrieval = json.loads(row['content'])
                    except ValueError:
                        retrieval = None
                continue
            content = row['content']
            if (((results.get(uid) or {}).get('ours') or {}).get('origin') == ev.ENGINE
                    and state.get(row['run_id']) == rec.CANCELED):
                # Written by the stop of a run that waited for its results: as a round cancelled was sent.
                content = _('Tool result not provided: tool round cancelled by user.')
            message = {'role': 'tool', 'content': content, 'tool_name': started['name']}
            if isinstance(ours.get('call', {}).get('id'), str):
                message['tool_call_id'] = ours['call']['id']
            if started['parent'] in made:
                children.setdefault(started['parent'], []).append(message)
                continue
        else:
            continue
        made[uid] = message
        order.append(uid)
    messages = []
    for uid in order:
        messages.append(made[uid])
        messages += children.get(uid, [])  # a call's result follows its reply, whatever came between
    return messages, retrieval


def retrieval_of(tree):
    """What the engine's last search in a run found, or None: for a view's sources."""
    found = None
    for call in rd.find_all(tree, rd.TOOL_CALL, name=SEARCH, origin=ev.ENGINE):
        fields = call['fields']
        failed = ((fields.get('metadata') or {}).get(ev.TUREEN) or {}).get('error')
        if fields.get('state') == rd.CALL_ANSWERED and isinstance(fields.get('result'), str) and not failed:
            try:
                found = json.loads(fields['result'])
            except ValueError:
                pass
    return found


def asked(fields, replied=lambda: True):
    """Whether a run's host was asked, from its run item's fields as a reader folds them: `_not_asked_runs`'
    rule, for a reader of the log. A refused run, one whose closing event says it had not been asked yet, and one
    a restart closed before it began a reply (`replied()` says whether it had one) were not; any other was, or
    still may be."""
    state = fields.get('state')
    if state == rd.REJECTED:
        return False
    if state not in (rd.FAILED, rd.CANCELLED):
        return True
    if (fields.get('figures') or {}).get('asked') is False:
        return False
    if fields.get('code') == 'interrupted':
        return replied()
    return True


_LEGACY = {'status': 'status', 'error': 'error', 'metrics': 'metrics', 'elapsedSeconds': 'elapsed_seconds',
           'firstTokenSeconds': 'first_token_seconds', 'validation': 'validation', 'toolRound': 'tool_round',
           'historyImagesOmitted': 'history_images_omitted', 'contextEstimate': 'context_estimate',
           'logprobs': 'logprobs', 'doneReason': 'done_reason'}


def snapshot(session, runs, read_artifact, host_name=lambda host_id: None):
    """What export writes of a chat session: its title, its system prompt and options as its last turn sent
    them, and each turn whose host was asked as the messages the chat kept, its images as base64. `runs` are
    the session's runs as `read_session` gives them."""
    def encoded(artifact_id):
        try:
            return base64.b64encode(read_artifact(artifact_id)).decode('ascii')
        except Exception:
            return None  # a file that is gone: the turn is written without it
    messages, record = [], {}
    for reader in rd.SessionReader.fold(runs):
        tree = reader.tree()
        if not asked(tree['fields'], lambda: any(item['fields'].get('role') != 'user'
                                                 for item in rd.find_all(tree, rd.MESSAGE))
                     or bool(rd.find(tree, rd.REASONING))):
            continue
        record = tree['fields'].get('request') or {}
        settings = settings_from_record(record)
        target = settings.target or ModelTarget()
        # The name the host had when the turn was sent, or, for a turn that did not keep it, its name now.
        details = RequestSettings(ModelTarget(target.host_id, target.url, target.model,
                                              target.host_name if target.host_name is not None
                                              else host_name(target.host_id)), settings.wire).api_details()
        for stretch in tree['children']:
            thinking, found = '', None
            for item in stretch['children']:
                fields = item['fields']
                if item['kind'] == rd.REASONING:
                    thinking += fields.get('text') or ''
                elif item['kind'] == rd.TOOL_CALL and fields.get('origin') == ev.ENGINE:
                    if fields.get('name') == SEARCH and fields.get('state') == rd.CALL_ANSWERED and not (
                            (fields.get('metadata') or {}).get(ev.TUREEN) or {}).get('error'):
                        try:
                            found = json.loads(fields.get('result') or '')
                        except ValueError:
                            found = None
                elif item['kind'] == rd.MESSAGE and fields.get('role') == 'user':
                    images = [data for data in map(encoded, fields.get('artifacts') or []) if data is not None]
                    messages.append(dict(role='user', content=fields.get('text') or '',
                                         **({'images': images} if images else {})))
                elif item['kind'] == rd.MESSAGE:
                    ours = (fields.get('metadata') or {}).get(ev.TUREEN) or {}
                    metadata = {_LEGACY[key]: copy.deepcopy(value) for key, value in ours.items()
                                if key in _LEGACY and value is not None}
                    if found:
                        metadata['retrieval'], found = found, None
                    uid = item['id'].rpartition(rd.MESSAGE + ':')[2]
                    calls = [call for call in rd.find_all(tree, rd.TOOL_CALL, parent=uid)
                             if call['fields'].get('origin') != ev.ENGINE]
                    message = dict(role='assistant', model=target.model, content=fields.get('text') or '',
                                   thinking_content=thinking, api_details=details, response_metadata=metadata)
                    sent = [((call['fields'].get('metadata') or {}).get(ev.TUREEN) or {}).get('call') for call in calls]
                    if any(sent):
                        message['tool_calls'] = [call for call in sent if call]
                    messages.append(message)
                    thinking = ''
                    for call in calls:
                        if call['fields'].get('state') == rd.CALL_ANSWERED:
                            messages.append(dict(role='tool', content=call['fields'].get('result') or '',
                                                 tool_name=call['fields'].get('name')))
    settings = settings_from_record(record)
    return dict(id=session['id'], title=session['title'], kind='chat', created_at=session['created_at'],
                updated_at=session['updated_at'], system=settings.wire.system,
                options=settings.to_chat_options(), messages=messages)


# The run.

def _usage(provider, model, metrics):
    """The turn's token usage, from the counts its host gave on its last chunk; None without them."""
    counted = [metrics.get(name) for name in ('prompt_eval_count', 'eval_count', 'prompt_eval_cached_count')]
    counted = [value if type(value) is int and value >= 0 else None for value in counted]
    if counted[0] is None and counted[1] is None:
        return None
    cached = counted[2] if counted[2] is not None and counted[0] is not None and counted[2] <= counted[0] else None
    return ev.token_usage(provider, model, counted[0], counted[1], cached_input_tokens=cached)


def _piece(chunk):
    """What one chunk adds: (content, thinking, logprobs as a list, tool calls); a chunk saying an error, or one
    that is no chunk, raises ProviderError. Whatever else a host sends is taken as nothing."""
    if not isinstance(chunk, dict):
        raise ProviderError(_('Error occurred.'))
    if 'error' in chunk:
        raise ProviderError(str(chunk['error']))
    message = chunk.get('message') if isinstance(chunk.get('message'), dict) else {}
    content = message.get('content') or chunk.get('response') or ''
    thinking = message.get('thinking') or chunk.get('thinking') or ''
    logprobs = chunk.get('logprobs') or message.get('logprobs')
    calls = message.get('tool_calls')
    calls = copy.deepcopy(calls if isinstance(calls, list) else [calls]) if calls not in (None, []) else []
    return (content if isinstance(content, str) else '', thinking if isinstance(thinking, str) else '',
            (copy.deepcopy(logprobs) if isinstance(logprobs, list) else [copy.deepcopy(logprobs)]) if logprobs else [],
            calls)


def chat_title(prompt):
    """A chat's title from its first prompt, as the chat store gave it: the first line, at most 30 characters."""
    prompt = prompt.strip()
    if not prompt:
        return None
    return prompt.splitlines()[0][:30] + ('...' if len(prompt) > 30 else '')


class _Reply:
    """The model's reply as it is written: its reasoning, its message, its figures. `base` is what its end says
    however it ends (the context's estimate, images left out)."""

    def __init__(self, context, wire, base):
        self.context, self.wire, self.base = context, wire, base
        self.started = time.monotonic()
        self.first = None
        self.reasoning = self.message = None
        self.text = ''
        self.logprobs = []
        self.calls = []
        self.waiting = []  # log probabilities that came before any text

    def write(self, content, thinking, logprobs, calls):
        context = self.context
        if (content or thinking) and self.first is None:
            self.first = time.monotonic() - self.started
        if thinking:
            self.reasoning = self.reasoning or context.reasoning(batch=BATCH_SECONDS)
            self.reasoning.write(thinking)
        self.logprobs.extend(logprobs)
        self.calls.extend(calls)
        if content:
            if self.reasoning is not None:
                self.reasoning.end()
                self.reasoning = None
            self._open()
            self.message.write(content, logprobs)
            self.text += content
        elif logprobs and self.message is not None:
            self.message.write('', logprobs)  # carried with the next piece of text
        elif logprobs:
            self.waiting.extend(logprobs)

    def _open(self):
        if self.message is None:
            self.message = self.context.text(batch=BATCH_SECONDS)
            # A stop closes it as the window kept a stopped reply: its figures and what it had.
            self.message.closing(lambda: self.metadata(STOPPED))
            if self.waiting:
                self.message.write('', self.waiting)
                self.waiting = []

    def metadata(self, status, **figures):
        """The end's metadata: today's `response_metadata`, by Tureen's names."""
        values = dict(self.base, status=status, firstTokenSeconds=self.first,
                      elapsedSeconds=time.monotonic() - self.started, logprobs=list(self.logprobs) or None)
        if status != COMPLETE:
            if self.calls:
                values['toolRound'] = {'state': 'incomplete', 'calls': copy.deepcopy(self.calls),
                                       'validation': inspect_calls(self.calls, self.wire.tools, status)['validation']}
            elif self.wire.format is not None:
                values['validation'] = validate_response(self.text, self.wire.format, status)
        values.update(figures)
        return ev.tureen_metadata(**values)

    def end(self, status, **figures):
        """End what is open, the message with its figures (it is opened now when nothing was said)."""
        if self.reasoning is not None:
            self.reasoning.end()
            self.reasoning = None
        self._open()
        self.message.end(metadata=self.metadata(status, **figures))


class ChatKind(RunKind):
    """A turn of a chat: the session's current messages and this turn's sent to one model, its reply streamed
    with its reasoning. Calls to the tools offered are left to the user to answer (the tool playground); with
    the answers the next stretch sends the reply and the results, and the model goes on. A failed search asks
    whether to search again, go on without it, or give the turn up. A chat takes no message while it works.

    Constructed with the application's context, for its hosts, providers, model claims, catalogue and sources.
    """
    name = 'chat'
    steerable = False
    pausable = False  # it never reaches a safe point: a pause is refused

    def __init__(self, context):
        self.app = context

    @staticmethod
    def check_record(record):
        check_tools(record.get('tools'))

    def check(self, record):
        self.check_record(record)

    def title(self, record, message):
        return chat_title(''.join(part['text'] for part in message.get('parts', []) if 'text' in part))

    def run(self, context):
        """The model is counted in use from here until the stretch ends, however it ends."""
        claim = None
        try:
            target = context.request['target']
            host = self.app.storage.get_host(target['hostId'])
            if host is not None:
                try:
                    claim = self.app.services.models.claim(self.app.connection(host), target['model'])
                except ValueError:
                    claim = None  # an address that is no address: the checks say so
            return self._run(context)
        finally:
            if claim is not None:
                claim.release()

    def _run(self, context):
        app, record = self.app, context.request
        settings = settings_from_record(record)
        wire, knowledge = settings.wire, settings.view.knowledge
        # A round answered in part and cancelled: what was given is kept, and the model is asked nothing.
        if any(message.get('error') == CANCELLED_RESULT for message in context.tool_results):
            return context.cancelled()
        choice = None
        if context.resume:  # the answer to a failed search
            entry = context.resume[0]
            choice = (entry.get('payload') or {}).get('optionId') if entry.get('status') == ev.RESOLVED else KEEP
            if choice not in (RETRY, WITHOUT):
                return context.cancelled(metadata=_not_asked())
        asking = context.first or choice is not None  # the host has not been asked in this run yet
        if asking:
            context.spent(None, _not_asked())  # a stop before the host is asked says so
        cancel = Gio.Cancellable()
        context.on_cancel(cancel)
        parts = (context.message or {}).get('parts', [])
        attached = asking and any('url' in part for part in parts)
        try:
            _host, connection, sees = check_target(app, record['target'], wire, attached, cancel)
            if asking and knowledge.get('enabled') and choice != WITHOUT:
                validate_rag(knowledge)
        except RequestCancelled:
            context.check()
            return context.fail(_('Stopped'), 'cancelled', metadata=_not_asked() if asking else None)
        except (ValueError, ProviderError) as exc:
            return context.fail(str(exc) or _('Error occurred.'), metadata=_not_asked() if asking else None)
        details = context.context_details()
        said, retrieval = context_of(details, context.task_id)
        if asking and knowledge.get('enabled') and choice != WITHOUT:
            retrieval = self._search(context, knowledge, settings.view.query_override, parts, cancel)
            if isinstance(retrieval, str):
                return self._ask_again(context, retrieval)
        elif asking:
            retrieval = None
        # As the window estimated it: over the history it kept, its images among it.
        estimate = estimate_context(said, wire, retrieval)
        # A model known not to see images is sent none of the history's (it was refused one of its own).
        omitted = sees is False and any('images' in message for message in said)
        if omitted:
            for message in said:
                message.pop('images', None)
        try:
            for message in said:
                if 'images' in message:
                    message['images'] = [self._image(context, artifact_id) for artifact_id in message['images']]
                    message['images'] = [image for image in message['images'] if image is not None]
                    if not message['images']:
                        del message['images']
        except KeyError:
            return context.fail(_('Error occurred.'), 'artifact', metadata=_not_asked() if asking else None)
        messages = copy.deepcopy(said)
        if wire.system:
            messages.insert(0, {'role': 'system', 'content': wire.system})
        pictures = app.knowledge.hit_images(retrieval) if retrieval and sees is True else None
        messages = augmented_messages(messages, retrieval, pictures or None)
        base = {'contextEstimate': estimate, 'historyImagesOmitted': True if omitted else None}
        # The host is asked from here: a stop before it says anything closes the run with how long it was asked.
        asked_at = time.monotonic()
        context.spent(None, lambda: ev.tureen_metadata(asked=True, elapsedSeconds=time.monotonic() - asked_at,
                                                       historyImagesOmitted=base['historyImagesOmitted']))
        return self._ask(context, connection, record['target']['model'], messages, wire, cancel, base)

    def _search(self, context, knowledge, override, parts, cancel):
        """Search the sources: the call is written before it is made, its result or its error after. Returns
        what was found, or the error as text."""
        prompt = ''.join(part['text'] for part in parts if 'text' in part)
        query = override or prompt
        call = context.tool_call(SEARCH, {'query': query}, origin=ev.ENGINE)
        try:
            found = search(self.app.knowledge, knowledge, query, cancel)
        except RequestCancelled:
            context.check()
            error = _('Stopped')
        except Exception as exc:
            context.check()
            error = str(exc) or _('Error occurred.')
        else:
            context.tool_result(call, json.dumps(found, ensure_ascii=False))
            return found
        context.emit(ev.tool_call_result(context.new_id(), call, error, metadata=ev.tureen_metadata(error=error)))
        return error

    @staticmethod
    def _ask_again(context, error):
        """Ask what to do after a failed search, as the window's dialog did (Adjust Sources is the view's)."""
        options = [ev.permission_option(RETRY, _('Retry'), ev.ALLOW_ONCE),
                   ev.permission_option(WITHOUT, _('Send Without Knowledge'), ev.ALLOW_ONCE),
                   ev.permission_option(KEEP, _('Keep Draft'), ev.REJECT_ONCE)]
        schema = {'type': 'object', 'required': ['optionId'], 'additionalProperties': False,
                  'properties': {'optionId': {'enum': [RETRY, WITHOUT, KEEP]}}}
        return context.ask([context.interrupt(ev.QUESTION, error, response_schema=schema, options=options,
                                              expires=False)])

    def _image(self, context, artifact_id):
        """An image of the context as base64; one of this turn's that is gone fails the run (KeyError), an
        earlier turn's is left out."""
        try:
            return base64.b64encode(context.read_artifact(artifact_id)[0]).decode('ascii')
        except KeyError:
            if any(parse_artifact_url(part['url']) == artifact_id
                   for part in (context.message or {}).get('parts', []) if 'url' in part):
                raise
            log.warning('Chat %s: an earlier turn\'s image %s is gone; it is not sent', context.task_id, artifact_id)
            return None

    def _ask(self, context, connection, model, messages, wire, cancel, base):
        reply = _Reply(context, wire, base)
        tools = wire.tools or None
        try:
            if cancel.is_cancelled():
                raise RequestCancelled()
            with self.app.services.models.using(connection, model):
                for chunk in connection.chat(model=model, messages=messages, cancellable=cancel, tools=tools,
                                             **wire.provider_args()):
                    # A chunk is taken before a stop is looked at: a stop that comes with the last one does not
                    # lose the answer it ends.
                    piece = _piece(chunk)
                    if chunk.get('done'):
                        done = chunk
                        break
                    reply.write(*piece)
                    if cancel.is_cancelled():
                        raise RequestCancelled()
                else:
                    raise ProviderError(_('Response ended before completion.'))
        except RequestCancelled:
            context.check()  # the run is stopped: the engine closes what is open with the reply's figures
            reply.end(STOPPED)  # the host gave up by itself: a stopped reply, as before
            return context.cancelled()
        except Exception as exc:
            context.check()
            error = str(exc) or _('Error occurred.')
            reply.end(FAILED, error=error)
            return context.fail(error)
        try:
            return self._answered(context, connection, model, reply, piece, done, wire, tools)
        except Exception as exc:
            context.check()
            log.exception('Chat %s: the answer could not be written', context.task_id)
            return context.fail(str(exc) or _('Error occurred.'))

    def _answered(self, context, connection, model, reply, piece, done, wire, tools):
        metrics = {key: done[key] for key in METRIC_KEYS if key in done}
        usage = _usage(connection.kind, model, metrics)
        figures = ev.figures(first_token_seconds=reply.first, elapsed_seconds=time.monotonic() - reply.started,
                             done_reason=done.get('done_reason'))
        # What it cost is the stretch's at once, before its reply's end: a stop that comes now keeps it.
        context.spent([usage] if usage else None, figures)
        with context.holding():
            reply.write(*piece)
            calls = reply.calls
            round_ = inspect_calls(calls, tools, COMPLETE) if calls else None
            validation = None
            if not calls and wire.format is not None:
                try:
                    validation = validate_response(reply.text, wire.format, COMPLETE)
                except Exception as exc:
                    validation = {'status': 'incomplete', 'error': str(exc)}
            invalid = round_ is not None and round_['state'] != 'pending'
            reply.end(COMPLETE, metrics=metrics or None, doneReason=done.get('done_reason'), validation=validation,
                      toolRound={'state': round_['state'], 'calls': calls, 'validation': round_['validation']}
                      if invalid else None)
            pending = []
            if round_ is not None and not invalid:
                for call, check in zip(calls, round_['validation']):
                    pending.append(self._call(context, reply.message.id, call, check))
        if pending:
            return context.pending(pending)
        with context.keeping():
            return context.finish([context.artifact([rec.text_part(reply.text)], name=f'{HANDLE}#1')],
                                  usage=[usage] if usage else None, metadata=figures)

    @staticmethod
    def _call(context, parent, call, check):
        """Write a call the host made, to be answered by hand: its arguments as given, the host's own call and
        how it was checked under Tureen's key. Only a well-formed call comes here (`tool_calling.valid_call`)."""
        call_id = context.new_id()
        function = call['function']
        context.emit(ev.tool_call_start(call_id, function['name'], parent,
                                        metadata=ev.tureen_metadata(call=call, check=check)))
        context.emit(ev.tool_call_args(call_id, json.dumps(function['arguments'], ensure_ascii=False)))
        context.emit(ev.tool_call_end(call_id))
        return call_id
