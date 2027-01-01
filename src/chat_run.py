"""A chat as runs of the engine: one run is one user turn and the model's answer to it. The checks the run makes,
the request a tab or a call fills in, the context a turn is sent with, and the kind; no widgets.

A turn's context is built as the chat before the engine built it (`session.api_messages`, `ChatStrategy.begin`):
the session's current messages in their order, the system prompt first, a reply with nothing said and no calls
left out, thinking sent back, a host's calls as the log keeps them followed by their results (`context_of`), the
images of every turn unless the model is known not to see them, its PDFs (`documents`) where the model reads them and
their text in their place where it does not (`pdf_text`), the texts attached to each, from the copies kept with it
(`attached_text`), before its words, and the passages found for this turn added to its
message alone. What a reply carried for its provider goes back with it (`carried`), to the host, type and model that
made it alone (`providers.carried_for`).
The messages are the run store's derived rows; what the rows leave out (thinking, a call as the host made it,
which results a stop wrote, which runs never reached their host) comes from one bounded read of the logs
(`RunStore.context_details`), never from folding them.

A chat that was compacted (step 15, WP-338, `agent.compact_run`) is sent the summary in place of the turns it stands for,
then the turns after them as they are (`sent_messages`); one that never was, what it always was. A turn the summary tells of
that is made again or edited takes the summary with it (`summary_holds`).

A run that ends before its host is asked (a check fails, its search is given up, it is stopped meanwhile) says
so on the event that closes it (`asked: false` under Tureen's key), and its messages are never sent again: as
before, nothing of such a turn was kept.

A reply that calls Tureen's tools and the playground's keeps the playground's calls on its end (`manualCalls`, the
kind's own: no view draws them from there) until the executor's round is complete; they are then written, each with
its check (`check` on its start, which marks it as the playground's), and the stretch ends `Pending` for them. A turn
that ends before that, at the round limit, at a limit of the executor nobody raised, or at an approval nobody
answered, writes them all the same, each with a refusal as its result (code `rounds` at the round limit, `ended` at
the other two), so that every call of a reply is in the log with a result, once, and a view draws each call from its
start alone. A stop or a failure meanwhile leaves them unwritten, with the rest of the reply's round.
"""
from gettext import gettext as _, ngettext
import base64
import copy
import dataclasses
import json
import logging
import math
import threading
import time
import uuid
from typing import Optional

import jsonschema
from gi.repository import Gio

from . import attached_text, called, citations, fallbacks, pdf_text, quick_model
from .artifact_ids import URL_PREFIX, artifact_url, parse_artifact_url
from .context import estimate_context
from .engine import events as ev
from .engine import reader as rd
from .engine import records as rec
from .engine.run import RunKind
from .knowledge import augmented_messages, validate_rag
from .providers.base import THOUGHT_BY, documents_of
from .providers import (ProviderError, RequestCancelled, carried_for, failure_code, sent_speed, sent_verbosity,
                        supports, too_long, validate_url)
from .records import METRIC_KEYS, ModelTarget, RequestSettings, ViewState, WireOptions
from .run_derived import call_uid
from .sent_files import is_pdf_type, pdf_pages, remove_documents
from .lanes import model_key
from .model_summary import prices
from .settings_policy import CHAT_TOOL_ROUNDS, DESCRIPTORS
from .structured import schema_validator, validate_response
from .tool_calling import InvalidTools, inspect_calls, parse_tools, valid_call
from .agent import context as contexts
from .agent import owner as owners
from .agent.blocks import result_note
from .agent.recipe import fix_note
from .tools import host_search
from .tools.executor import released
from .tools.registry import HOST, PLANS
from .tools.tureen import GENERATE_TEXT, search
from .tools.types import EARLIER, IMAGE_SHOWN, PLAN_CHANGES, PLAN_GIVEN, READ_DOCUMENT, READ_RESOURCE, UNACCEPTED, UNMARKED, Caller, chat_may_choose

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
# How long a count of a request may take in all, where the engine asks for one before it sends the request (`counted`).
COUNT_SECONDS = 3.0
# And where a person asked for it (`Engine.count_tokens`).
ASKED_COUNT_SECONDS = 10
# Pieces of a reply are sent at most this often, as the window drew them.
BATCH_SECONDS = 0.05
# The panel's state a record keeps in `editor`, by the names `ViewState` has.
EDITOR = {'showStats': 'show_stats', 'outputMode': 'output_mode', 'schemaText': 'schema_text',
          'toolsEnabled': 'tools_enabled', 'toolsText': 'tools_text', 'draftSettings': 'draft_settings',
          'unsent': 'unsent', 'extra': 'extra'}
# The tool whose image a model is shown after its result (`context_of`).
VIEW_IMAGE = 'view_image'
# The mark on a message a turn's context adds beside what was said (`context_of`): what a model reads of a call it
# could not make (True), an image it asked to view (`VIEW_IMAGE`). The search's passages never go to one; it is
# joined to a user message beside it and the mark taken off before sending (`_joined`).
NOTE = 'tureen:note'
# The origin `context_of` gives the note of the session's plan a run of an agent was given (`agent.plan.given`,
# WP-282), followed by the run's id: no message row holds it, and `agent.summary` reads its sequence from its event.
GIVEN = 'tureen:planGiven:'
# The origin it gives a note of the project's plan a run works on (`events.PROJECT_NOTE`, WP-467), followed by the run's id.
PROJECT_NOTE = 'tureen:projectNote:'
# And that of the news of that plan (`events.PROJECT_NEWS`), followed by the run's id, a colon and the event's sequence.
PROJECT_NEWS = 'tureen:projectNews:'
# The origin it gives a note of skills Tureen loaded for a run (`events.SKILLS_GIVEN`, WP-300), followed by the run's id,
# a colon and the event's sequence.
SKILLS_GIVEN = 'tureen:skillsGiven:'
# The `code` of a call's result at the round limit: the turn ended, and the call was not run.
ROUNDS_CODE = 'rounds'
# The `code` of a playground call's result when the turn ended before it was left to the user (`ChatKind._ended`).
ENDED_CODE = 'ended'
# The mark the executor's questions carry (`tools.executor.ASKER`): a role's model asked is its, not a failed search.
EXECUTOR = 'executor'
# The executor's code for a call's result when the person asked about it did not answer (`tools.executor`).
UNANSWERED = 'unanswered'
# The executor's code for a call that is no call: no name, or arguments that are not an object (`tools.executor`).
MALFORMED = 'malformed'
# What a model reads for a call of its reply that has no result in the log (`context_of`).
NO_RESULT = 'This call has no result.'
# The code of a `shell` result whose command ran and did not end with exit status 0 (`tools.os_shell`): a recipe's
# check that the model may fix (WP-231, `agent.player`).
CHECK_RAN = 'exit'
# The mark on a failed reply's end whose host refused the request as too long for the model's context (`ask_model`).
TOO_LONG = 'tooLong'
# Beside it, the host and the model that were asked (`{hostId, model}`): a run whose model came from a role has them
# nowhere else (`too_long.refusal`, WP-324).
REFUSED_BY = 'refusedBy'
# The mark on the end of a sub-agent's reply that an interrupt cut (`send_input`, `agent.subagents`, WP-258): kept in
# the log, stopped, never sent back to the model (`context_of`), and no failed request (`agent.loop.state`).
INTERRUPTED = 'interrupted'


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


def request_record(settings, supersedes=None, tool_names=None, ask_search=False):
    """The request record of a chat turn: its target and what `settings` (a RequestSettings, its tools in
    OpenAI's form) sends, the sources it searches (`query` the override), the panel's state as `editor`, the
    messages it replaces, and `tool_names`, Tureen's tools switched on (`toolNames`; the playground's are `tools`), with
    `ask_search` where the person switched the host's search on since the turn before (`askSearch`, kept while it is on)."""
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
        speed=wire.speed, verbosity=wire.verbosity, editor=_editor_of(view, wire), supersedes=list(supersedes) if supersedes else None,
        tool_names=list(tool_names) if tool_names else None,
        ask_search=True if ask_search and host_search.NAME in (tool_names or ()) else None)


def tool_names_of(record):
    """The names of Tureen's tools a request switches on, in their order; none for a record without them."""
    names = record.get('toolNames') if isinstance(record, dict) else None
    return [name for name in names if isinstance(name, str)] if isinstance(names, list) else []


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
                       top_logprobs=record.get('topLogprobs'), speed=record.get('speed'),
                       verbosity=record.get('verbosity'))
    kept = {name: copy.deepcopy(editor[key]) for key, name in EDITOR.items() if key in editor}
    kept.setdefault('tools_enabled', bool(tools))
    # Texts left out because they were what is sent, written again from it: their own spacing is not kept.
    if tools and 'tools_text' not in kept:
        kept['tools_text'] = json.dumps(tools, indent=2, ensure_ascii=False)
    if isinstance(wire.format, dict) and 'schema_text' not in kept:
        kept['schema_text'] = json.dumps(wire.format, indent=2, ensure_ascii=False)
    view = ViewState(knowledge=knowledge, query_override=query, **kept)
    return RequestSettings(target=target_of(record), wire=wire, view=view)


def request_message(prompt, attachments=(), context_id=None, message_id=None, draft=None, names=None, project_id=None):
    """The message of a turn: its prompt as text, then each attachment, an artifact's (id, media type), by its
    URL, with its file's name where `names` has one by its id: kept here, and sent to no model's host. A text's is where it
    came from (`attached_text.Served`), which is sent with it, but for its address. `draft` is the
    (id, revision) of the draft it was written in, `project_id` the project the session it makes is put in."""
    def named(artifact_id, media_type):
        name = (names or {}).get(artifact_id)
        if isinstance(name, attached_text.Served):
            return rec.url_part(artifact_url(artifact_id), media_type, name.name or None,
                                {key: value for key, value in (('server', name.server), ('address', name.address),
                                                               ('size', name.size)) if value})
        return rec.url_part(artifact_url(artifact_id), media_type, name)
    parts = [rec.text_part(prompt)] if prompt else []
    parts += [named(artifact_id, media_type) for artifact_id, media_type in attachments]
    return rec.message(message_id or str(uuid.uuid4()), rec.ROLE_USER, parts, context_id=context_id,
                       metadata=rec.start_metadata(draft, project_id=project_id))


def send_params(settings, prompt, attachments=(), context_id=None, draft=None, supersedes=None, tool_names=None,
                quick=False, names=None, ask_search=False, quick_host=None, project_id=None):
    """`SendMessage` params that start a turn in the session `context_id`, or in a new one; `tool_names` are the
    tools of Tureen's the turn's model may call, `ask_search` is `request_record`'s, `names` the attachments' files' (`request_message`). With `quick`, the new session is a quick ask's (`quick`), which no
    list shows; a later turn in it needs no mark."""
    record = request_record(settings, supersedes, tool_names, ask_search)
    if quick:
        record['quick'] = True
        if quick_host:
            record['quickProvider'] = quick_host['provider']
            if quick_host['provider'] == 'chatgpt':
                record['quickGeneration'] = quick_host['session_generation']
    return rec.send_params(request_message(prompt, attachments, context_id, draft=draft, names=names, project_id=project_id),
                           record)


def _asker(item: dict):
    return ((item.get('metadata') or {}).get(ev.TUREEN) or {}).get('asker')


def asked_after_search(asked) -> bool:
    """Whether the questions a stretch ended with (`asked`) hold the chat's own, after a failed search: a question
    the executor did not ask (a role's model it did ask is the executor's to take up), nor an outside server's start
    (`tools.starting.START`)."""
    return any(item.get('reason') == ev.QUESTION and _asker(item) != EXECUTOR
               and 'serverStart' not in ((item.get('metadata') or {}).get(ev.TUREEN) or {}) for item in asked)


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
    """`SendMessage` params answering a failed search (`choice` is RETRY, WITHOUT or KEEP), or an outside server's
    start that ran out of time (`tools.starting.RETRY` or `WITHOUT`)."""
    generation = None if generation is None else int(generation)
    entry = ev.resume_entry(interrupt_id, payload={'optionId': choice})
    return rec.send_params(rec.resume_message(message_id or str(uuid.uuid4()), task_id, [entry]),
                           if_generation_match=generation)


def turn_of(tree):
    """What one run's tree says of its turn: (prompt, attachments as (id, media type), the uids of every message
    it added to the session): what Run Again, Edit and quick ask's Retry replace and ask again."""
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


def names_of(tree):
    """The names of the files one run's message attached, by their artifacts' ids, of those it names; a text's is where
    it came from (`attached_text.Served`)."""
    asked = (rd.find(tree, rd.MESSAGE, role='user') or {}).get('fields', {})
    return {**citations.file_names(asked.get('parts')), **attached_text.served_of(asked.get('parts'), ev.TUREEN)}


def regenerate_params(settings, turns, context_id, tool_names=None, ask_search=False):
    """A new run asking the first of `turns` (the trees of the current runs from that one on, every one of
    them) again: it repeats the prompt and its attachments and replaces their messages (a chat's Run Again).
    Tureen's tools are those `tool_names` names, else the first turn's."""
    prompt, attachments, _uids = turn_of(turns[0])
    return edit_params(settings, turns, prompt, attachments, context_id, tool_names, names_of(turns[0]), ask_search)


def edit_params(settings, turns, prompt, attachments, context_id, tool_names=None, names=None, ask_search=False):
    """A new run asking `prompt` with `attachments` (`names`, their files') in place of the first of `turns` and all after it (a chat's
    Edit). Tureen's tools switched on are those `tool_names` names, else those the first of `turns` had."""
    supersedes = [uid for tree in turns for uid in turn_of(tree)[2]]
    if tool_names is None:
        tool_names = tool_names_of(turns[0]['fields'].get('request') or {})
    return send_params(settings, prompt, attachments, context_id, supersedes=supersedes, tool_names=tool_names, names=names,
                       ask_search=ask_search)


def whole_tail(named, turns):
    """Whether the message ids a request names in `supersedes` (`named`) replace a whole tail of a session's current
    turns: `turns` as `RunStore.current_turns` gives them, (a run's id, the ids of its current messages) in order.
    An id that names no current message (another session's, one unknown, one replaced already) is left out, as the
    store skips it; what is left must be every current message of the runs from the first it touches to the last,
    or nothing."""
    named = set(named)
    tail = set()
    found = False
    for _run_id, uids in turns:
        found = found or bool(uids & named)
        if found:
            tail |= uids
    held = set().union(*(uids for _run_id, uids in turns)) & named
    return held == tail


def tool_names_in(trees):
    """Tureen's tools switched on in the last chat turn of `trees` (a session's runs' trees, in order; a reader's
    `tree()` each): what a tab opening the session, or a draft in it, starts with. None when no turn is a chat's."""
    for tree in reversed(trees):
        record = tree['fields'].get('request') or {}
        if record.get('kind') == 'chat':
            return tool_names_of(record)
    return None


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

# Why a request cannot be sent as it stands (`CannotSend.reason`).
NO_HOST, NO_MODEL, UNLOADING, LOADING, GONE, NO_VISION, NO_DOCUMENTS, NOT_AGREED = (
    'no_host', 'no_model', 'unloading', 'loading', 'gone', 'no_vision', 'no_documents', 'not_agreed')


class CannotSend(ValueError):
    """A request that cannot be sent as it stands, for `reason` (`NO_HOST`, `NO_MODEL`, `UNLOADING`, `LOADING`,
    `GONE`, `NO_VISION`, `NO_DOCUMENTS`, `NOT_AGREED`): its words are a tab's, translated, for a person; a tool that asks a model says the
    reason in its own English (`tools.tureen.cannot_send`)."""

    def __init__(self, reason: str, words: str):
        super().__init__(words)
        self.reason = reason


def check_target(app, target, wire, images=False, cancellable=None, documents=False, access=None, action=None, agent=None,
                 led=None):
    """(host, connection, sees images, the model's details or None) for the record's target, or ValueError
    (`CannotSend` for what has to change first, as the tab says it; ProviderError for an address that is not one, or
    a host that cannot say). `images` says whether this turn attaches any, `documents` whether it attaches a PDF.
    Asks the host for its models, and for the model's details when the catalog holds none, so it is called off the
    main loop. A chat says no `documents`: a model that reads no PDF is sent its text (`prepare`). `access` is the run's
    use of a ChatGPT plan (`engine.plans.Access`), `action` what asks for it and `agent` the sub-agent that does, by its id. `led`
    is the run's look at what its project's default lets it ask (`RunContext.led`), made of the very row the connection is, before
    the host is asked anything (`NOT_AGREED`)."""
    cancellable = cancellable or Gio.Cancellable()
    host = app.storage.get_host(target['hostId']) if target.get('hostId') else None
    if not host:
        raise CannotSend(NO_HOST, _('No host configured.'))
    if access is not None and access.run.request.get('quickProvider') and not quick_model.same_host(host, access.run.request):
        raise CannotSend(NO_HOST, quick_model.changed())
    validate_url(host['hostname'])
    model = target.get('model')
    if not model:
        raise CannotSend(NO_MODEL, _('Select an available model before sending.'))
    refused = led(host, model) if led is not None else None
    if refused is not None:
        raise CannotSend(NOT_AGREED, refused)
    if model_key(host, model) in app.services.models.loading:
        raise CannotSend(LOADING, _('Wait for this model to finish loading before sending.'))
    if model_key(host, model) in app.services.models.reserved:
        raise CannotSend(UNLOADING, _('Wait for this model to finish unloading before sending.'))
    if access is not None and (host.get('provider') == 'chatgpt' or host['id'] in access.hosts):
        connection = access.connection(host, model, action, cancellable, agent)
    else:
        connection = app.connection(host)
    models = dict(app.services.catalog.models(connection, cancellable))
    if model not in models:
        raise CannotSend(GONE, _('Selected model is no longer available.'))
    details = models[model]
    if details is None:
        try:
            details = app.services.catalog.details(connection, model, cancellable)
        except RequestCancelled:
            raise
        except ProviderError:
            if connection.kind == 'chatgpt':
                raise
            details = None
    sees = supports(details, 'vision')
    if images and sees is False:
        raise CannotSend(NO_VISION, _('Remove draft images or select a vision model to send.'))
    if documents and not reads_documents(connection, details):
        raise CannotSend(NO_DOCUMENTS, remove_documents())
    connection.check(wire, host, model, details)
    return host, connection, sees, details


def with_sizes(app, connection, model, details, wire, values=None, cancel=None):
    """(`wire` as it is sent to `model`, the sizes of context the settings hold for it, `agent.context.Sizes`): the one
    place a request to a chat model takes them from the settings, the one a person gave the model there
    (`given_context`, sent with it by `with_context`) and the one assumed where nobody says (`assumed_context`), which
    is never sent. `values` are the run's settings by key (`RunContext.settings`), needed where the sizes are measured
    by (`window_of`). The model's fallbacks are put into the wire here too (`_fallbacks`), in place of any it held, which
    were another request's; the details of one the catalog does not hold are asked of the host, until `cancel` is set."""
    stores = app.storage.db
    sizes = contexts.Sizes(contexts.given_context(stores.settings, connection.host_id, model),
                           contexts.assumed_context(values))
    wire = contexts.with_context(wire, details, _per_request(connection, details), sizes.given)
    others = _fallbacks(app, connection, model, details, cancel)
    return wire if wire.fallbacks == others else dataclasses.replace(wire, fallbacks=others), sizes


def _fallbacks(app, connection, model, details, cancel) -> tuple:
    """The fallbacks of `model` on `connection`'s host (`fallbacks.Fallback`), in order; none on a type that takes none.
    One the host's list no longer names is left out where the list is known: OpenRouter refuses the whole request for a
    name it does not know."""
    most = connection.model_capabilities(details).fallback_models
    stores = app.storage.db
    settings = stores.settings
    names = fallbacks.kept(settings, connection.host_id, model)[:most] if most else []
    if not names:
        return ()
    catalog = app.services.catalog
    listed = catalog.cached_list(connection, 'models')
    made = []
    for name in names:
        if listed is not None and name not in listed:
            continue
        found = catalog.cached_details(connection, name)
        if found is None:
            try:
                found = catalog.details(connection, name, cancel)
            except (ProviderError, RequestCancelled, ValueError):
                found = None  # not known: sent, and nothing is measured or priced by it
        made.append(fallbacks.of(name, found, connection.model_capabilities(found),
                                 contexts.given_context(settings, connection.host_id, name)))
    return tuple(made)


def _per_request(connection, details) -> bool:
    return bool(connection.model_capabilities(details).context_size)


def window_of(connection, details, wire, sizes, loaded=None) -> contexts.Window:
    """The context the model of `details` has on `connection`'s host for a request sent as `wire`, with the settings'
    `sizes` (`with_sizes`) and what the host says is `loaded` (`agent.context.window`): what the request's estimate
    warns against, and what its calls' results are measured by (`types.Caller.context`, WP-278). It is the smallest of
    the model's and of the fallbacks' the wire is sent with, any of which may answer."""
    return contexts.window(details, wire.options, _per_request(connection, details), loaded, sizes.given, sizes.assumed,
                           wire.sent_fallbacks())


def reads_documents(connection, details):
    """Whether the model of `details` on `connection`'s host reads a PDF: its type and its details say so."""
    return bool(connection.model_capabilities(details).documents)


def cites(connection, details) -> bool:
    """Whether the host of `connection` says what a reply of the model of `details` cites: its type and its details say
    so; not of one nothing is known of."""
    return bool(connection.model_capabilities(details).citations) and supports(details, 'citations') is True


def page_figure(connection, details) -> int:
    """What a PDF's page is counted as in a request to the model of `details` on `connection`'s host: its type's figure,
    or 0 for a model that reads none, which is sent none."""
    return connection.capabilities.page_tokens if reads_documents(connection, details) else 0


def holds_files(messages) -> bool:
    """Whether a request of `messages`, as a host is sent them, holds a picture or a PDF."""
    return any(message.get(key) for message in messages for key in ('images', 'documents'))


def counted(connection, model, messages, wire, cancel, seconds=COUNT_SECONDS) -> Optional[int]:
    """The input tokens the host counts in the request `ask_model` would send it with the same arguments; None where its
    type counts none (`Capabilities.exact_count`), and where none came within `seconds` in all, however it failed or if
    `cancel` was cancelled: nobody asked for it, so nothing is said of it, and the estimate stands."""
    if not connection.capabilities.exact_count:
        return None
    # The transport's time is of each wait alone: a large PDF sent slowly would pass it. One cancellable of its own ends
    # the whole at its time, or with the run's.
    own = Gio.Cancellable()
    handler = cancel.connect(lambda *_args: own.cancel())
    clock = threading.Timer(seconds, own.cancel)
    clock.daemon = True
    clock.start()
    try:
        tokens = connection.count(model=model, messages=messages, timeout=math.ceil(seconds), cancellable=own,
                                  tools=wire.tools, **wire.provider_args())
        return None if own.is_cancelled() else tokens
    except Exception as exc:
        log.debug('A request could not be counted: %s', type(exc).__name__)
        return None
    finally:
        clock.cancel()
        if handler:
            cancel.disconnect(handler)


def attached_kinds(message):
    """(whether a turn's message attaches images, whether it attaches a PDF), from its parts' media types; a text is
    neither."""
    urls = [part for part in (message or {}).get('parts', [])
            if 'url' in part and not attached_text.is_text_type(part.get('mediaType'))]
    return (any(not is_pdf_type(part.get('mediaType')) for part in urls),
            any(is_pdf_type(part.get('mediaType')) for part in urls))


# The context of a turn.

def _attachments(artifacts, served=None) -> dict:
    """What a user's message holds beside its words, from the rows of its `artifacts`: the `images`, the PDFs
    (`documents`, each its id and pages) and the `texts` (each its id, the `tokens` it is estimated at and its `served`,
    where it came from: the row's own, or that of `served`, by its id), those there are."""
    images, documents, texts = [], [], []
    for row in artifacts:
        if attached_text.is_text_type(row.get('media_type')):
            told = (row.get('served') or (served or {}).get(row['id']) or attached_text.Served())._replace(
                size=row.get('size') or 0)
            texts.append({'id': row['id'], 'tokens': attached_text.tokens(told), 'served': told})
        elif is_pdf_type(row.get('media_type')):
            documents.append({'id': row['id'], 'pages': row.get('pages')})
        else:
            images.append(row['id'])
    return {key: found for key, found in (('images', images), ('documents', documents), ('texts', texts)) if found}


def not_asked_runs(details):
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


def message_order(details):
    """The message rows of `RunStore.context_details` in the order a context is built from them: each run's
    together, in their order, where the run's first message stands."""
    first = {}
    for row in details['messages']:
        first[row['run_id']] = min(first.get(row['run_id'], row['position']), row['position'])
    return sorted(details['messages'], key=lambda row: (first[row['run_id']], row['position']))


def summary_holds(value, runs) -> bool:
    """Whether a summary's record `value` (`agent.summary`) still stands for what the session holds: every run whose
    messages it stands for (its `runs`, and `taskId`, the run its range is of) is among `runs`, those that hold a current
    message (`RunStore.context_details`' `runs`). A turn made again or edited holds none any more, and a summary that
    tells of it is not used. The run that wrote the record is not asked about: a compact made between runs holds no
    message ever."""
    named = [*(value.get('runs') or ()), *([value['taskId']] if value.get('taskId') else ())]
    return all(run_id in runs for run_id in named)


def trimmed_results(value) -> list:
    """(the call's id, the words sent in place of its result) of each result a record of trimming names
    (`agent.trimming`), from its `value`."""
    results = value.get('results') if isinstance(value, dict) else None
    return [(each['callId'], each['content']) for each in results if isinstance(each, dict)
            and isinstance(each.get('callId'), str) and isinstance(each.get('content'), str)] \
        if isinstance(results, list) else []


def sent_messages(details, run_id=None, joined=False):
    """(the messages a turn is sent after what its session holds, as `context_of` gives them, what the search of the run
    `run_id` found): from the latest summary that still holds (`agent.summary.latest`) onward, that summary first, else all of
    them. `joined` marks the summary to be joined to the user's message after it, for a host whose templates may refuse
    two in a row (`agent.summary.JOINED`); `cleared` says whether the session's plan document stands cleared
    (`agent.summary.standing`)."""
    from .agent import summary as summaries  # the engine's side alone, and it reads this module
    found = summaries.latest(details)
    messages, retrieval = context_of(summaries.without(details, found), run_id)
    if found is not None:
        messages.insert(0, summaries.note(found.text, found.truncated, joined, prefix=summaries.CHAT_PREFIX))
    return messages, retrieval


def _makers(details):
    """A function that gives the event of `details` (`RunStore.context_details`) that made a message row, whose owner
    is the row's (`agent.owner`): a text message's start; a result's event, else its call's start; an assistant row
    made for a call that names no reply, its call's start; {} for none (a user's message given with `RUN_STARTED`,
    the run's own)."""
    made, calls = {}, {}
    for event in details['events']:
        if event['type'] in (ev.TEXT_MESSAGE_START, ev.TOOL_CALL_RESULT) and event.get('message_id'):
            made.setdefault(event['message_id'], event)
        elif event['type'] == ev.TOOL_CALL_START:
            calls.setdefault(event['call_id'], event)

    def maker(row):
        if row['uid'] in made:
            return made[row['uid']]
        if row['role'] == 'tool':
            return calls.get(row['tool_call_id']) or {}
        return next((calls[call['id']] for call in row['tool_calls'] or () if call.get('id') in calls), {})
    return maker


def context_of(details, run_id=None, origins=None, notes=None, owner=None, gave=None, earlier=False):
    """The messages a turn's context is built from, as a model is sent them, from `RunStore.context_details`:
    each a chat message whose `images` are artifact ids yet. Where `origins` is a list, it is given, for each
    message in turn, the uid of the message row it was made from (a result's, for what is added after a result;
    the reply's, for the words answering a call left with no result).

    Each run's messages go together, in their order, where the run's first message stands (derived positions):
    a run that replaces a turn takes its place with all it said, though its later messages were given places
    after the turns that follow it; and its own context is what came before it and its own, never a later turn
    left current. Returns (messages, retrieval): what the engine's search in the run `run_id` found, for its
    continuation to send again.

    A reply's thinking goes with it: what a stretch thought before a reply began is that reply's, and what it
    thought after its last reply began is that one's, unless a call or a result came between (a later ask's).

    A call the model made is sent back as the log keeps it, whatever its ending and whoever answered it: its name,
    its arguments (an object), and the model's own id where it gave a string, else one made from the log's id
    (`_call_id`), each result after its reply with the same id. What decides is the result, not the call as the
    model sent it: a call the executor settled as no call at all (`invalid`, code `malformed`) is not sent, and the
    model reads why, in fixed words naming the call (`_malformed_note`), after the results of its reply. A call
    with no result, which no run leaves now but an older log may, is answered with fixed words (`NO_RESULT`), so
    that what a host is sent is always a call and its result. The image `view_image`,
    `read_document` or `read_resource` gave a model follows the results of its reply as a user's message with that image (a host takes no image in a tool's result), read
    again from its artifact. Such added messages carry `NOTE` (`_sendable` joins them to a user message beside
    them). A call Tureen made for a search/replace block of a reply's text (marked `block`, WP-181) is not sent as a
    call: the reply is its text, and each block's result follows its results as the user's words
    (`agent.blocks.result_note`), its number and path, in the order the results were written. A recipe's check
    (marked `check`, WP-231), the call Tureen makes after a reply that answered, is not sent as a call either: where
    its command ran and failed, its result follows the reply as the user's words (`agent.recipe.fix_note`), the turn
    that tells the model to fix the work; one that passed or was refused ended the run, and is not sent. A search a
    model's host made (marked `hosted`) and the permit that let it (`permit`, WP-254) are not sent either: what the
    host wants back of a search goes as the reply carried it. A reply whose end is marked `INTERRUPTED`, a sub-agent's
    that an interrupt cut (WP-258), is not sent, nor anything of its: it is kept in the log alone.

    A reply's thinking text made where the run's log says the model of its stretch (`events.STRETCH_MODEL`, a run that
    planned with the planner's model, WP-289) goes with that model's host id and model (`providers.base.THOUGHT_BY`),
    and only to that model (`providers.carried_for`): a later model of the run or of the session is not sent it.

    What a reply carried for its provider (`REASONING_ENCRYPTED_VALUE`) goes with it, as `carried`: each part, in
    order, with the host, type and model that made it, whether it was made before the session's latest summary
    (`summarised`), and, for a part of a call, the call's place among the message's `tool_calls` (`call`); a part of
    a call that is not sent goes with that call, and a reply that is not sent takes its parts with it. Which parts a
    provider is sent is decided in one place, as it is asked (`providers.carried_for`).

    `notes`, where given (an agent's run), says what the model was told after its replies: a function of the reply
    ends (`{message id: Tureen's metadata on its end, as `context_details` reads it}`, in order) and of the calls'
    replies (`{call id: its reply's message id}`) that gives `{reply message id: [words, ...]}`. Each note follows
    its reply, after its results and what was added beside them, as the user's words marked `NOTE`, in every request
    that sends the reply's place, a reply with nothing said among them; it goes with its reply.

    The session's plan a run was given as it began (`events.PLAN_GIVEN`, `agent.plan.given`, WP-282) follows that run's
    first message from the user, its words as the event keeps them, as the user's words marked `NOTE`, joined to the
    message before it: here the same bytes in every request that sends the run, its own and a later run's, the earlier
    runs' messages before it as they were. The loop then takes out what such a note says of a plan document that stands in the request
    no more, as after a summary (`AgentKind._own_notes`, WP-477). Its origin is `GIVEN` and the run's id. The skills Tureen loaded for a run
    (`events.SKILLS_GIVEN`, `agent.skill_tools.give`, WP-300) are such a note too, one for each event, after the run's
    last message from the user before the event, and after the plan's note where both follow one message; one whose words are empty
    is none.

    The note of the project's plan a run works on (`events.PROJECT_NOTE`, step 25, WP-467) is such a note too, after the
    session's plan and before the skills, the newest of each run that has several: that of the run `run_id`, and with `earlier` those
    of the runs before it that `details` holds, from which the loop has left out those that are not to be sent
    (`agent.summary.project_notes`). Its origin is `PROJECT_NOTE` and the run's id. The news of that plan which such a run was told as it
    worked (`events.PROJECT_NEWS`) is one too, for each event, after all that goes with the last message of the run that is sent and older than the event, by
    their sequences: a reply's results and what it was told after it, or a message of the user's. So nothing before it is changed. Its origin is `PROJECT_NEWS`, the run's id and the sequence.

    The person's answer to a plan's question (`events.PLAN_ANSWERED`, `agent.plan_first`, WP-285) follows the reply
    that ended planning, as what the model was told after it (`notes`) is, after any such words: approved, or sent
    back without words. Sent back with words, those are the person's message, and no note is written.

    An old tool result a run trimmed to make room (`events.TRIMMED`, `agent.trimming`, WP-341) is sent as the words that
    event keeps, in every later request, whichever run of the session makes it: the first event that names a call holds.

    Where `gave` is a list, it is given what the messages say of a project's plans and of the agent's own, in their order (`tools.plan_looks`): for
    each result sent whole, each note of what a run was given (the session's plan's has a list of them), and each reply kept as the plan document
    (`events.PLAN_ANSWERED`), whose facts have a `types.PLAN_GIVEN`, (the mark of the
    reply that made the call, None for a note, that, what it came from: the call's id, or the note's origin), that of an earlier run
    marked so (`types.EARLIER`). So nothing a summary took in, or that is sent in short, is among them.

    The context is one agent's (`agent.owner`): `owner`'s, None for the run's first. Only its events are read, and
    only its message rows are sent, each row's owner that of the event that made it (`_makers`): a sub-agent's
    context is its own messages, calls and results alone. Before WP-256 the events of any owner but None were passed
    over already, and the rows were not: a row of another owner's text message would have been sent as it stood, its
    calls and their results not (their starts were passed over). No run of a chat or an agent writes such a row (a
    comparison's columns do, in sessions of their own that no request reads this way)."""
    calls, results, thinking, unspoken, last, moved = {}, {}, {}, {}, {}, set()
    parts, ends, summary, planned, approvals = {}, {}, None, {}, {}
    looks: dict = {}  # what a message says of plans, by its id: its mark, all it gave, and what it came from
    planned_looks, answer_looks = {}, {}  # and a run's note of its session's, by the run; and a reply that became the document, by the message
    noted: dict = {}  # the note of the project's plan a run was given, by the run
    news: list = []  # and the news of it the run was told after that: (the run's id, the event's sequence, its value)
    trimmed: dict = {}  # each call whose result is sent in short: the words
    skilled = []  # the notes of skills Tureen loaded: (the run's id, the event's sequence, the words)
    asked, thought = {}, {}  # each run's model as its log last said it (WP-289), and each reply's where it said one
    for index, event in enumerate(details['events']):
        kind = event['type']
        if not owners.mine(event, owner):
            continue
        stretch = (event['run_id'], event['stretch_id'])
        if kind == ev.CUSTOM and event.get('name') == ev.STRETCH_MODEL:
            ours = event.get('ours') if isinstance(event.get('ours'), dict) else {}
            if isinstance(ours.get('hostId'), str) and isinstance(ours.get('model'), str):
                asked[event['run_id']] = (ours['hostId'], ours['model'])
        elif kind == ev.REASONING_ENCRYPTED_VALUE:
            if isinstance(event.get('value'), str):
                parts.setdefault(event['message_id'], []).append((index, event))
        elif kind == ev.TEXT_MESSAGE_END:
            ends[event['message_id']] = event['ours'] or {}
        elif kind == ev.CUSTOM and event.get('name') == ev.PLAN_GIVEN:
            if isinstance(event.get('ours'), dict) and isinstance(event['ours'].get('content'), str):
                planned.setdefault(event['run_id'], event['ours']['content'])
                planned_looks.setdefault(event['run_id'], event['ours'].get(PLAN_GIVEN))
        elif kind == ev.CUSTOM and event.get('name') == ev.PROJECT_NOTE:
            if (earlier or event['run_id'] == run_id) and isinstance(event.get('ours'), dict) and isinstance(event['ours'].get('content'), str):
                noted[event['run_id']] = event['ours']
                news = [each for each in news if each[0] != event['run_id']]
        elif kind == ev.CUSTOM and event.get('name') == ev.PROJECT_NEWS:
            if (earlier or event['run_id'] == run_id) and isinstance(event.get('ours'), dict) and isinstance(event['ours'].get('content'), str):
                news.append((event['run_id'], event['sequence'], event['ours']))
        elif kind == ev.CUSTOM and event.get('name') == ev.SKILLS_GIVEN:
            if isinstance(event.get('ours'), dict) and isinstance(event['ours'].get('content'), str) \
                    and event['ours']['content']:  # empty where Tureen loaded none and says so to the person alone
                skilled.append((event['run_id'], event['sequence'], event['ours']['content']))
        elif kind == ev.CUSTOM and event.get('name') == ev.PLAN_ANSWERED:
            ours = event.get('ours') if isinstance(event.get('ours'), dict) else {}
            if isinstance(ours.get('messageId'), str) and isinstance(ours.get(PLAN_GIVEN), dict):
                answer_looks[ours['messageId']] = [ours[PLAN_GIVEN]]
            if isinstance(ours.get('messageId'), str) and isinstance(ours.get('content'), str) and ours['content']:
                approvals.setdefault(ours['messageId'], []).append(ours['content'])
        elif kind == ev.CUSTOM and event.get('name') == ev.TRIMMED:
            for call_id, words in trimmed_results(event.get('ours')):
                trimmed.setdefault(call_id, words)
        elif kind == ev.CUSTOM:
            if isinstance(event.get('ours'), dict) and isinstance(event['ours'].get('text'), str) \
                    and summary_holds(event['ours'], details['runs']):
                summary = index  # the latest summary that still holds (`agent.summary.latest`)
        elif kind == ev.TOOL_CALL_START:
            calls[event['call_id']] = event
            moved.add(stretch)
        elif kind == ev.TOOL_CALL_RESULT:
            results[event['call_id']] = event
            moved.add(stretch)
        elif kind == ev.REASONING_MESSAGE_START:
            unspoken[stretch] = unspoken.get(stretch, '') + (event['content'] or '')
        elif kind == ev.TEXT_MESSAGE_START and event['role'] != 'user':
            if event['run_id'] in asked:
                thought[event['message_id']] = asked[event['run_id']]
            if unspoken.get(stretch):
                thinking[event['message_id']] = unspoken.pop(stretch)
            last[stretch] = event['message_id']
            moved.discard(stretch)
    for stretch, text in unspoken.items():
        # What was thought after the last reply began is its own, unless calls came between: then it was a later
        # ask's, stopped before it said anything, which nothing is sent of.
        if text and stretch in last and stretch not in moved:
            thinking[last[stretch]] = thinking.get(last[stretch], '') + text
    dropped = not_asked_runs(details)
    state = details['runs']
    ordered = message_order(details)
    first = {}
    for row in ordered:
        first.setdefault(row['run_id'], len(first))
    before = first.get(run_id)
    made, children, beside, order, holder, sent_ids, answered = {}, {}, {}, [], {}, {}, set()
    tails: dict = {}  # of each message of the user's and each reply that is sent, or something after it: its run, and the last in `order` that goes with it
    blocked = {}  # a block's call (WP-181): its (number, path); and the replies whose block results began
    began = set()
    checked = {}  # a recipe's check's call (WP-231): its command
    origin = {}
    retrieval = None
    told = notes(ends, {call_id: event.get('parent') for call_id, event in calls.items()}) if notes else {}
    for message_id, words in approvals.items():  # what the person's answer to the plan said, after that answer
        told = {**told, message_id: [*told.get(message_id, ()), *words]}
    maker = _makers(details)

    def look(message, mark, given, source, run):
        """Keep what a message gave of plans, that of an earlier run marked so."""
        looks[id(message)] = mark, [each if run == run_id else {**each, EARLIER: True} for each in given], source
    loads = _after_users(details, [row for row in ordered if owners.mine(maker(row), owner)], skilled) if skilled else {}
    for row in ordered:
        if row['run_id'] in dropped or (before is not None and first[row['run_id']] > before):
            continue
        if not owners.mine(maker(row), owner):
            continue
        uid, role = row['uid'], row['role']
        added = []
        if role == 'user':
            message = {'role': 'user', 'content': row['content']}
            message.update(_attachments(row['artifacts']))
        elif role == 'assistant':
            if (ends.get(uid) or {}).get(INTERRUPTED):
                continue  # cut by an interrupt: kept, never sent, and its calls' results with it
            sent, own = [], []
            for call in row['tool_calls'] or []:
                started = calls.get(call.get('id'))
                if started is None or ((started['ours'] or {}).get('origin')) == ev.ENGINE or _by_host(started):
                    continue  # the engine's own, or a host's search and its permit: what the host wants is carried
                holder[call['id']] = uid
                number = (started['ours'] or {}).get('block')
                if number is not None:
                    blocked[call['id']] = (number, _block_path(call))
                    continue  # Tureen's call for a block of the reply's text: its result is the user's words
                if (started['ours'] or {}).get('check') is True:
                    checked[call['id']] = _arguments_of(call).get('command')
                    continue  # a recipe's check, made after the answer: a failure is the user's words
                if _malformed(results.get(call['id'])):
                    continue
                made_call = _sent_call(call, started)
                sent_ids[call['id']] = made_call.get('id')
                sent.append(made_call)
                own.append(((started['ours'] or {}).get('call') or {}).get('id'))
            message = {'role': 'assistant', 'content': row['content']}
            if thinking.get(uid):
                message['thinking'] = thinking[uid]
                if uid in thought:
                    message[THOUGHT_BY] = thought[uid]
            if sent:
                message['tool_calls'] = sent
            if not row['content'] and not sent:
                # Nothing said and no call: left out, as before (an engine's own call among them), but not what the
                # model was told after it.
                for number, words in enumerate(told.get(uid, ())):
                    note = {'role': 'user', 'content': words, NOTE: True}
                    made[f'{uid}#told{number}'] = note
                    origin[id(note)] = uid
                    order.append(f'{uid}#told{number}')
                    tails[uid] = (row['run_id'], order[-1])
                continue
            kept = _carried(parts.get(uid, ()), own, summary)
            if kept:
                message['carried'] = kept
        elif role == 'tool':
            call_id = row['tool_call_id']
            started = calls.get(call_id)
            ours = (started or {}).get('ours') or {}
            if started is None:
                continue
            result = (results.get(call_id) or {}).get('ours') or {}
            if ours.get('origin') == ev.ENGINE:
                if started['name'] == SEARCH and 'error' not in result and row['run_id'] == run_id:
                    try:
                        retrieval = json.loads(row['content'])
                    except ValueError:
                        retrieval = None
                continue
            content = row['content']
            if result.get('origin') == ev.ENGINE and state.get(row['run_id']) == rec.CANCELED:
                # Written by the stop of a run that waited for its results: as a round cancelled was sent.
                content = _('Tool result not provided: tool round cancelled by user.')
            if _malformed(results.get(call_id)):
                message = {'role': 'user', 'content': _malformed_note(started['name']), NOTE: True}
            elif call_id in blocked:
                parent = holder.get(call_id)
                number, path = blocked[call_id]
                message = {'role': 'user', NOTE: True, 'content': result_note(
                    number, path, content, result.get('ending') == ev.ENDED_OK, parent not in began)}
                began.add(parent)
            elif call_id in checked:
                if result.get('ending') != ev.ENDED_ERROR or result.get('code') != CHECK_RAN:
                    continue  # one that passed ends the run, and one refused fails it: no model reads either
                message = {'role': 'user', NOTE: True, 'content': fix_note(checked[call_id], content)}
            elif call_id in sent_ids:
                answered.add(call_id)
                message = _tool_message(trimmed.get(call_id, content), started['name'], sent_ids[call_id])
                given = (result.get('facts') or {}).get(PLAN_GIVEN)
                if given is not None and call_id not in trimmed:
                    look(message, ours.get('round'), [given], call_id, row['run_id'])
                image = _viewed(started, result)
                if image is not None:
                    added.append({'role': 'user', 'content': f'The image {result.get("artifact")}, from {started["name"]}.',
                                  'images': [image], NOTE: VIEW_IMAGE})
            else:
                continue  # its reply is not sent: neither is its result
            origin[id(message)] = uid
            for extra in added:
                origin[id(extra)] = uid
            parent = holder.get(call_id)
            if parent in made:
                held = beside if message['role'] == 'user' else children
                held.setdefault(parent, []).append(message)
                beside.setdefault(parent, []).extend(added)
                continue
            if message['role'] == 'tool':
                continue  # a result whose reply is not sent: no host takes it alone
        else:
            continue
        made[uid] = message
        origin[id(message)] = uid
        if uid in answer_looks and role == 'assistant':
            look(message, None, answer_looks[uid], uid, row['run_id'])
        order.append(uid)
        for number, extra in enumerate(added):
            origin[id(extra)] = uid
            made[f'{uid}#{number}'] = extra
            order.append(f'{uid}#{number}')
        if role == 'user' and row['run_id'] in planned:
            # The session's plan the run was given, after its first message from the user, once.
            note = {'role': 'user', 'content': planned.pop(row['run_id']), NOTE: True}
            made[GIVEN + row['run_id']] = note
            origin[id(note)] = GIVEN + row['run_id']
            if planned_looks.get(row['run_id']):
                look(note, None, planned_looks[row['run_id']], GIVEN + row['run_id'], row['run_id'])
            order.append(GIVEN + row['run_id'])
        if role == 'user' and row['run_id'] in noted:
            # The note of the project's plan it works on, after that, once.
            value, source = noted.pop(row['run_id']), PROJECT_NOTE + row['run_id']
            note = {'role': 'user', 'content': value['content'], NOTE: True}
            made[source] = note
            origin[id(note)] = source
            if value.get(PLAN_GIVEN) is not None:
                look(note, None, [value[PLAN_GIVEN]], source, row['run_id'])
            order.append(source)
        for sequence, words in loads.get(uid, ()):
            note = {'role': 'user', 'content': words, NOTE: True}
            made[f'{SKILLS_GIVEN}{row["run_id"]}:{sequence}'] = note
            origin[id(note)] = f'{SKILLS_GIVEN}{row["run_id"]}:{sequence}'
            order.append(f'{SKILLS_GIVEN}{row["run_id"]}:{sequence}')
        if role != 'tool':
            tails[uid] = (row['run_id'], order[-1])
    # A call sent with no result is answered, so that a host is never sent a call left open.
    for call_id, model_id in sent_ids.items():
        if call_id not in answered and holder.get(call_id) in made:
            answer = _tool_message(NO_RESULT, calls[call_id]['name'], model_id)
            origin[id(answer)] = holder[call_id]
            children.setdefault(holder[call_id], []).append(answer)
    after: dict = {}  # the news by what in `order` it follows
    said = _sequences(details) if news else {}
    for task_id, sequence, value in news:
        follows = next((last for uid, (owns, last) in reversed(tails.items()) if owns == task_id and said.get(uid, 0) < sequence), None)
        if follows is not None:
            note, source = {'role': 'user', 'content': value['content'], NOTE: True}, f'{PROJECT_NEWS}{task_id}:{sequence}'
            after.setdefault(follows, []).append(note)
            origin[id(note)] = source
            if value.get(PLAN_GIVEN) is not None:
                look(note, None, [value[PLAN_GIVEN]], source, task_id)
    messages = []
    for uid in order:
        messages.append(made[uid])
        messages += children.get(uid, [])  # a call's result follows its reply, whatever came between
        messages += beside.get(uid, [])  # and what the model reads beside its results, after them all
        if uid in made and made[uid]['role'] == 'assistant':
            for words in told.get(uid, ()):  # then what it was told after the reply (`notes`)
                note = {'role': 'user', 'content': words, NOTE: True}
                origin[id(note)] = uid
                messages.append(note)
        messages += after.get(uid, [])  # and last the news of its plan
    if origins is not None:
        origins.extend(origin[id(message)] for message in messages)
    if gave is not None:
        for mark, given, source in (looks[id(message)] for message in messages if id(message) in looks):
            gave.extend((mark, each, source) for each in given)
    return messages, retrieval


def _sequences(details):
    """The sequence by which each message row of a user's or a reply came into its run, by its uid: the start of the stretch it was given to, or its own start."""
    said = dict(details.get('given') or {})
    for event in details['events']:
        if event['type'] == ev.TEXT_MESSAGE_START:
            said.setdefault(event['message_id'], event['sequence'])
    return said


def _after_users(details, ordered, notes):
    """The notes of a run (`notes`, each (its run's id, its event's sequence, its words)) by the uid of the message row
    of the user's each follows: the last of its run before the event, else the run's first; as (sequence, words)."""
    said, found = _sequences(details), {}
    for run_id, sequence, words in notes:
        rows = [row['uid'] for row in ordered if row['run_id'] == run_id and row['role'] == 'user']
        if rows:
            uid = next((uid for uid in reversed(rows) if said.get(uid, 0) < sequence), rows[0])
            found.setdefault(uid, []).append((sequence, words))
    return found


def _by_host(started):
    """Whether a call's start (as `context_details` reads it) is a search a model's host made, or the permit that let
    it (`tools.host_search`): never sent back as a call."""
    ours = started.get('ours') or {}
    return ours.get('hosted') is True or ours.get('permit') is True


def _carried(found, own, summary):
    """A reply's parts (`found`: (the event's place in the details' events, the event)) as `context_of` gives them
    with it: each with who made it, whether before the latest summary (at the place `summary`), and its call's place
    among `own`, the model's own ids of the calls sent; one whose call is not sent is left out."""
    kept = []
    for index, event in found:
        ours = event.get('ours') or {}
        part = {'value': event['value'], 'provider': ours.get('provider'), 'hostId': ours.get('hostId'),
                'model': ours.get('model'), 'summarised': summary is not None and index < summary}
        if isinstance(ours.get('registration'), str):
            part['registration'] = ours['registration']
        if isinstance(ours.get('encryptedValueType'), str):
            part['type'] = ours['encryptedValueType']
        if 'call' in ours:
            if ours['call'] is None or ours['call'] not in own:
                continue
            part['call'] = own.index(ours['call'])
        kept.append(part)
    return kept


def _arguments_of(call):
    """A call's arguments as the log keeps them, an object; the empty one where they are not."""
    try:
        arguments = json.loads(call['function'].get('arguments') or '{}')
    except (TypeError, ValueError, RecursionError):
        return {}
    return arguments if isinstance(arguments, dict) else {}


def _block_path(call):
    """The path a block's call names, from its arguments as the log keeps them; None where it names none."""
    path = _arguments_of(call).get('path')
    return path if isinstance(path, str) else None


def _malformed(result):
    """Whether the result event (as `context_details` reads it) settled its call as no call at all."""
    ours = (result or {}).get('ours') or {}
    return ours.get('ending') == ev.ENDED_INVALID and ours.get('code') == MALFORMED


def _malformed_note(name):
    """What a model reads of a call of its reply that was no call: fixed words, naming the call by at most 64
    characters of its name on one line, never what a host or a tool said of it."""
    name = ' '.join(str(name or '').split())[:64]
    named = f' to {name}' if name else ''
    return (f'A tool call{named} in your reply could not be read, so it was not run: a call needs the name of one '
            'of the tools and its arguments as a JSON object.')


def _call_id(call_id, model_id):
    """The id a call is sent back with: the model's own when it gave a string, else one made from the log's id."""
    if isinstance(model_id, str) and model_id:
        return model_id
    return 'call_' + ''.join(char for char in call_id if char.isalnum())[:24]


def _sent_call(call, started):
    """A call as a host is sent it back, from the log: the start's name, the arguments as logged (an object; the
    empty one when they are not), and the id (`_call_id`); no id where the model gave none, as before."""
    try:
        arguments = json.loads(call['function'].get('arguments') or '{}')
    except (TypeError, ValueError, RecursionError):
        arguments = {}
    if not isinstance(arguments, dict):
        arguments = {}
    made = {'function': {'name': started['name'], 'arguments': arguments}}
    model_call = (started['ours'] or {}).get('call')
    if isinstance(model_call, dict) and 'id' in model_call:
        made['id'] = _call_id(call['id'], model_call['id'])
    return made


def _tool_message(content, name, model_id):
    message = {'role': 'tool', 'content': content, 'tool_name': name}
    if model_id is not None:
        message['tool_call_id'] = model_id
    return message


def _viewed(started, result):
    """The artifact id of the image `view_image`, `read_document` of an image document or `read_resource` of an image, gave a model, from its call's
    start and its result's metadata; None for any other call, one that did not end `ok`, or one whose result says the image
    was not shown (`IMAGE_SHOWN`)."""
    if result.get('ending') != ev.ENDED_OK or started['name'] != VIEW_IMAGE and not (
            started['name'] in (READ_DOCUMENT, READ_RESOURCE) and str(result.get('artifact')).startswith('image#')
            and (result.get('facts') or {}).get(IMAGE_SHOWN) is not False):
        return None
    try:
        return parse_artifact_url(result.get('artifactUrl'))
    except ValueError:
        return None


def _sendable(messages):
    """`messages` with the passages' place kept off the notes: (head, tail), the head ending with the last user
    message that is no note, which gets them (`knowledge.augmented_messages`), and the notes after it."""
    index = next((i for i in range(len(messages) - 1, -1, -1)
                  if messages[i]['role'] == 'user' and not messages[i].get(NOTE)), len(messages) - 1)
    return messages[:index + 1], messages[index + 1:]


def measured(said, wire, connection, model):
    """`said` (`context_of`) as `prepare` makes a request of it, for its size alone to be reckoned: nothing is read and nobody asked. An image or a PDF is counted by what its message
    says of it."""
    messages = [*([{'role': 'system', 'content': wire.system}] if wire.system else []), *(dict(message) for message in said)]
    return carried_for(_joined(messages), connection.capabilities, connection.host_id, connection.kind, model, getattr(connection, 'registration', None))


def _joined(messages):
    """`messages` with each note joined to a user message beside it, so that a host is never sent two user messages
    in a row because of one (chat templates that insist on turns taking their place): its text after the one before
    it, or before the one after it, with a blank line between, and its images, its PDFs and the passages it holds apart
    after theirs. The marks are taken off."""
    joined = []
    for message in messages:
        before = joined[-1] if joined else None
        if (before is not None and message['role'] == 'user' and before['role'] == 'user'
                and (message.get(NOTE) or before.get(NOTE))):
            before['content'] = '\n\n'.join(text for text in (before['content'], message['content']) if text)
            images = [*(before.get('images') or []), *(message.get('images') or [])]
            if images:
                before['images'] = images
            for key in ('documents', 'passages'):
                held = [*(before.get(key) or []), *(message.get(key) or [])]
                if held:
                    before[key] = held
            if not message.get(NOTE):
                before.pop(NOTE, None)
            continue
        joined.append(message)
    for message in joined:
        message.pop(NOTE, None)
    return joined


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
    """Whether a run's host was asked, from its run item's fields as a reader folds them: `not_asked_runs`'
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
           'historyImagesOmitted': 'history_images_omitted',
           'historyDocumentsOmitted': 'history_documents_omitted', 'contextEstimate': 'context_estimate',
           'logprobs': 'logprobs', 'doneReason': 'done_reason', citations.CITATIONS: 'citations',
           citations.DROPPED: 'citations_dropped'}


def exported_runs(runs):
    """The trees of the runs export writes, as `read_session` gives them: each whose host was asked."""
    return _asked_trees(rd.SessionReader.fold(runs))


def _asked_trees(readers):
    """The trees of those of `readers` whose host was asked, in order."""
    for reader in readers:
        tree = reader.tree()
        if asked(tree['fields'], lambda: any(item['fields'].get('role') != 'user'
                                             for item in rd.find_all(tree, rd.MESSAGE))
                 or bool(rd.find(tree, rd.REASONING))):
            yield tree


def encoder(read_artifact):
    """A function that gives an artifact's bytes as base64, or None for a file that is gone."""
    def encoded(artifact_id):
        try:
            return base64.b64encode(read_artifact(artifact_id)).decode('ascii')
        except Exception:
            return None  # a file that is gone: the turn is written without it
    return encoded


def _unstepped(items):
    """`items` in order, each step's own in its place."""
    for item in items:
        if item['kind'] == rd.STEP:
            yield from _unstepped(item['children'])
        else:
            yield item


def transcript(tree, encoded, reply, custom=lambda fields: None) -> list:
    """A run's messages as export writes them: the user's, with their images and apart from them their PDFs
    (`documents`), each base64 (`encoded`), and the texts attached to it (`texts`: each its name, its server, its address
    as shown and its text); each reply, made by
    `reply(text, thinking, metadata)`, with the model's calls of Tureen's tools and of the playground's; and each
    call's result, a step's (an agent's turn's) in their place. What the engine's own search found is the next reply's
    `retrieval`. A custom event is the message `custom(fields)` makes of it, in its place, or none.

    An agent's sub-agents (WP-262): each one's messages follow the result of the call that started it, every time it
    was announced, each marked with its name (`agent`), a reply with its own model where `reply` names one. The
    message that told the run's agent a sub-agent ended is the run's (role `run`), naming that one (`ended`)."""
    from .run_words import agent_names
    messages: list = []
    names = agent_names(tree)
    for stretch in tree['children']:
        _transcribed(tree, stretch['children'], encoded, reply, custom, messages, names, None)
    return messages


def _transcribed(tree, items, encoded, reply, custom, messages, names, agent) -> None:
    """`transcript` of `items` (a stretch's, or a sub-agent's `agent`, an item of the reader's tree), into
    `messages`."""
    from .run_words import agent_record, told
    thinking, found = '', None
    name = (agent['fields'].get('name') or names.get(agent['fields'].get('subagentRunId'))) if agent else None
    target = ((agent_record(agent['fields']) or {}).get('target') or {}) if agent else {}

    def marked(message):
        if agent is not None:
            message['agent'] = name
            if 'model' in message and isinstance(target, dict) and target.get('model'):
                message['model'] = target['model']
        return message
    for item in _unstepped(items):
        fields = item['fields']
        if item['kind'] == rd.CUSTOM:
            made = custom(fields)
            if made is not None:
                messages.append(marked(made))
        elif item['kind'] == rd.REASONING:
            thinking += fields.get('text') or ''
        elif item['kind'] == rd.TOOL_CALL and fields.get('origin') == ev.ENGINE:
            if fields.get('name') == SEARCH and fields.get('state') == rd.CALL_ANSWERED and not (
                    (fields.get('metadata') or {}).get(ev.TUREEN) or {}).get('error'):
                try:
                    found = json.loads(fields.get('result') or '')
                except ValueError:
                    found = None
        elif item['kind'] == rd.MESSAGE and fields.get('role') == 'user' and told(fields):
            # The run's words to its agent, not the user's.
            messages.append(dict(role='run', content=fields.get('text') or '',
                                 ended=names.get(told(fields)) or told(fields)))
        elif item['kind'] == rd.MESSAGE and fields.get('role') == 'user':
            # A PDF goes apart from the images (`documents`), told by the type its part names.
            pdfs = {parse_artifact_url(source['value']) for source in (part.get('source') for part in
                    fields.get('parts') or () if isinstance(part, dict))
                    if isinstance(source, dict) and is_pdf_type(source.get('mimeType'))
                    and str(source.get('value')).startswith(URL_PREFIX)}
            served = attached_text.served_of(fields.get('parts'), ev.TUREEN)
            given = [one for one in fields.get('artifacts') or [] if one not in served]
            texts = [dict(served[one].said, text=attached_text.as_text(base64.b64decode(data)))
                     for one, data in ((one, encoded(one)) for one in fields.get('artifacts') or [] if one in served)
                     if data is not None]
            images = [data for data in map(encoded, [one for one in given if one not in pdfs]) if data is not None]
            documents = [data for data in map(encoded, [one for one in given if one in pdfs]) if data is not None]
            messages.append(marked(dict(role='user', content=fields.get('text') or '',
                                        **({'images': images} if images else {}),
                                        **({'documents': documents} if documents else {}),
                                        **({'texts': texts} if texts else {}))))
        elif item['kind'] == rd.MESSAGE:
            ours = (fields.get('metadata') or {}).get(ev.TUREEN) or {}
            metadata = {_LEGACY[key]: copy.deepcopy(value) for key, value in ours.items()
                        if key in _LEGACY and value is not None}
            if found:
                metadata['retrieval'], found = found, None
            uid = item['id'].rpartition(rd.MESSAGE + ':')[2]
            calls = [call for call in rd.find_all(tree, rd.TOOL_CALL, parent=uid)
                     if call['fields'].get('origin') != ev.ENGINE and not (
                         (call['fields'].get('metadata') or {}).get(ev.TUREEN) or {}).get('hosted')]
            message = marked(reply(fields.get('text') or '', thinking, metadata))
            sent = [((call['fields'].get('metadata') or {}).get(ev.TUREEN) or {}).get('call') for call in calls]
            if any(sent):
                message['tool_calls'] = [called.shown(call) for call in sent if call]
            messages.append(message)
            thinking = ''
            for call in calls:
                if call['fields'].get('state') == rd.CALL_ANSWERED:
                    messages.append(marked(dict(role='tool', content=call['fields'].get('result') or '',
                                                tool_name=call['fields'].get('name'))))
                # The sub-agent the call started, under it, each time it was announced.
                for child in call['children']:
                    if child['kind'] == rd.SUBAGENT and agent_record(child['fields']) is not None:
                        _transcribed(tree, child['children'], encoded, reply, custom, messages, names, child)


def summary_message(fields):
    """A summary of earlier work, or of earlier turns, as export writes it, in its place: its text, and the rest of its
    record (`agent.summary`); the old tool results a run trimmed (`agent.trimming`, role `trimmed`), whose content stays
    where each was; None for any other custom event."""
    value = fields.get('value')
    if fields.get('name') == ev.TRIMMED and isinstance(value, dict):
        return dict(role='trimmed', content='', trimmed=value)
    if fields.get('name') != ev.SUMMARY or not isinstance(value, dict):
        return None
    return dict(role='summary', content=value.get('text') if isinstance(value.get('text'), str) else '',
                summary={key: item for key, item in value.items() if key != 'text'})


def snapshot(session, runs, read_artifact, host_name=lambda host_id: None):
    """What export writes of a chat session: its title, its system prompt and options as its last turn sent
    them, and each turn whose host was asked as the messages the chat kept, its images as base64, and each summary of a
    compact where it was made (role `summary`), the messages it stands for still there. `runs` are
    the session's runs as `read_session` gives them. A turn another took the place of (`reader.replaced_runs`) is
    written too, each of its messages marked `replacedBy` with the id of the run that replaced it, and so is a summary
    that tells of such a turn, which no request is sent any more (`summary_holds`); the Markdown file leaves such
    messages out (`export.export_markdown`). The summary of a compact that was undone (WP-342) is marked `undoneBy` with the
    id of the run that undid it, and the Markdown file says so under it."""
    from .run_words import undone as undone_among
    encoded = encoder(read_artifact)
    messages, record = [], {}
    readers = rd.SessionReader.fold(runs)
    replaced = rd.replaced_runs(readers)
    undone = undone_among(reader.root for reader in readers)
    for tree in _asked_trees(readers):
        own = tree['fields'].get('request') or {}
        if own.get('kind') != rec.COMPACT:  # which has no system prompt and no options of the chat's
            record = own
        settings = settings_from_record(own)
        target = settings.target or ModelTarget()
        # The name the host had when the turn was sent, or, for a turn that did not keep it, its name now.
        details = RequestSettings(ModelTarget(target.host_id, target.url, target.model,
                                              target.host_name if target.host_name is not None
                                              else host_name(target.host_id)), settings.wire).api_details()
        made = transcript(tree, encoded, lambda text, thinking, metadata, model=target.model, details=details: dict(
            role='assistant', model=model, content=text, thinking_content=thinking, api_details=details,
            response_metadata=metadata), summary_message)
        by = replaced.get(tree['fields'].get('taskId'))
        if by is not None:
            for message in made:
                message['replacedBy'] = by
        for message in made:
            if message['role'] == 'summary':
                told = message['summary']
                gone = next((replaced[each] for each in (*(told.get('runs') or ()), told.get('taskId')) if each in replaced),
                            None)
                if gone is not None:
                    message['replacedBy'] = gone
                if tree['fields'].get('taskId') in undone:
                    message['undoneBy'] = undone[tree['fields']['taskId']]
        messages += made
    settings = settings_from_record(record)
    return dict(id=session['id'], title=session['title'], kind='chat', created_at=session['created_at'],
                updated_at=session['updated_at'], system=settings.wire.system,
                options=settings.to_chat_options(), messages=messages)


# The run.

def _usage(provider, model, metrics):
    """The turn's token usage, from the counts its host gave on its last chunk; None without them."""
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
    """What one chunk adds: (content, thinking, logprobs as a list, tool calls, what it carries for its provider to
    be given back: `carried`, parts `{'value', 'type', 'call'}`, `call` the place of a call among this chunk's tool
    calls); a chunk saying an error, or one that is no chunk, raises ProviderError. Whatever else a host sends is
    taken as nothing."""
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
    carried = message.get('carried')
    return (content if isinstance(content, str) else '', thinking if isinstance(thinking, str) else '',
            (copy.deepcopy(logprobs) if isinstance(logprobs, list) else [copy.deepcopy(logprobs)]) if logprobs else [],
            calls, copy.deepcopy(carried) if isinstance(carried, list) else [])


def chat_title(prompt):
    """A chat's title from its first prompt, as the chat store gave it: the first line, at most 30 characters."""
    prompt = prompt.strip()
    if not prompt:
        return None
    return prompt.splitlines()[0][:30] + ('...' if len(prompt) > 30 else '')


class _Reply:
    """The model's reply as it is written: its reasoning, its message, its figures. `base` is what its end says
    however it ends (the context's estimate, images left out). `maker`, (the host's id, its type, the model), is who
    the parts the reply carries were made by: they are written as it ends (`end`), each a `REASONING_ENCRYPTED_VALUE`
    on its message, where the host gave the reply whole (`whole`, its stream ended: `ask_model`), whatever the reply
    then ends as; a part of a call it no longer has, and every part of a reply with no maker or that the host did not
    give whole (stopped, or failed as it streamed), is not."""

    def __init__(self, context, wire, base, maker=None):
        self.context, self.wire, self.base, self.maker = context, wire, base, maker
        self.carried = []  # (the part, the model's own id of its call or None)
        self.whole = False  # the host's stream ended: its parts are written as the reply ends
        self.started = time.monotonic()
        self.first = None
        self.reasoning = self.message = None
        self.text = ''
        self.thought = ''
        self.logprobs = []
        self.calls = []
        self.waiting = []  # log probabilities that came before any text

    def write(self, content, thinking, logprobs, calls, carried=()):
        context = self.context
        for part in carried:
            self._carry(part, calls)
        if (content or thinking) and self.first is None:
            self.first = time.monotonic() - self.started
        if thinking:
            self.reasoning = self.reasoning or context.reasoning(batch=BATCH_SECONDS)
            self.reasoning.write(thinking)
            self.thought += thinking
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

    def _carry(self, part, calls):
        """Keep a part this chunk carried: its call named by the id the model gave it, else the part is dropped."""
        if not isinstance(part, dict) or not isinstance(part.get('value'), str):
            return
        place = part.get('call')
        call_id = None
        if place is not None:
            call = calls[place] if type(place) is int and 0 <= place < len(calls) else None
            call_id = call.get('id') if isinstance(call, dict) else None
            if not isinstance(call_id, str) or not call_id:
                return
        self.carried.append((part, call_id))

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
        """End what is open, the message with its figures (it is opened now when nothing was said), what it carried
        written on it before its end."""
        if self.reasoning is not None:
            self.reasoning.end()
            self.reasoning = None
        self._open()
        if self.maker is not None and self.carried and self.whole:
            self.message.flush()
            host_id, kind, model = self.maker
            ids = {call.get('id') for call in self.calls if isinstance(call, dict)}
            for part, call_id in self.carried:
                if call_id is None or call_id in ids:
                    kind_of = part.get('type') if isinstance(part.get('type'), str) else None
                    metadata = ev.carried_metadata(kind, host_id, model, kind_of, call_id, part.get('registration'))
                    self.context.emit(ev.reasoning_encrypted_value('message', self.message.id, part['value'],
                                                                   metadata=metadata))
        self.message.end(metadata=self.metadata(status, **figures))


class Spent:
    """What a stretch has used so far, told to the engine as it grows so that its close says it however the
    stretch ends: each reply's token usage and the usage of what its rounds' tools asked (`executor.spent_by`),
    each once, their cost (a reply's where its kind knows it, `reply_cost`), and the figures of the last reply."""

    def __init__(self):
        self.usages, self.cost, self.figures = [], None, {}

    def replied(self, usage, figures, cost=None):
        if usage:
            self.usages.append([usage])
        if cost is not None:
            self.cost = (self.cost or 0) + cost
        self.figures = dict(figures.get(ev.TUREEN) or {})

    def ran(self, spent):
        usage, cost = spent
        if usage:
            self.usages.append(usage)
        if cost is not None:
            self.cost = (self.cost or 0) + cost

    def usage(self):
        return self.usages[0] if len(self.usages) == 1 else ev.add_usage(*self.usages)

    def metadata(self, **more):
        values = dict(self.figures)
        if self.cost is not None:
            values['cost'] = ev.cost(self.cost)
        values.update(more)
        return ev.tureen_metadata(**values)


def _arguments_text(call):
    """A call's arguments as a log keeps them, the empty object for none; '' for what JSON cannot hold."""
    function = call.get('function') if isinstance(call, dict) else None
    arguments = function.get('arguments') if isinstance(function, dict) else None
    if arguments is None or arguments == '':
        return '{}'
    if isinstance(arguments, str):
        return arguments
    try:
        return json.dumps(arguments, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError, RecursionError):
        return ''


def _kept_call(call):
    """The model's call as a start keeps it under Tureen's key, when JSON can hold it; else None."""
    try:
        kept = json.loads(json.dumps(call, ensure_ascii=False, allow_nan=False))
    except (TypeError, ValueError, RecursionError):
        return None
    return kept if isinstance(kept, dict) else None


def _no_call(call):
    """Whether a model's call is no call at all, as the executor settles one (`malformed`): no name, or arguments
    that are not an object."""
    if not _name_of(call).strip():
        return True
    text = _arguments_text(call)
    try:
        return not isinstance(json.loads(text), dict)
    except (TypeError, ValueError, RecursionError):
        return True


def _name_of(call):
    function = call.get('function') if isinstance(call, dict) else None
    name = function.get('name') if isinstance(function, dict) else None
    return name if isinstance(name, str) else ''


# Asking a model, shared by every kind that asks a chat model with the session's context: the chat's turn and the
# agent's loop (`agent.loop`).

def prepare(app, context, said, wire, retrieval, sees, asking, connection, model, reads=False,
            window=contexts.Window(None), texts=None, cancel=None, citable=None, apart=False):
    """(messages, base): what the host is sent, the system prompt first and the passages on the turn's own
    message, and what its reply's end says however it ends; or the failure of the run. `said` is the context
    (`context_of`), `asking` whether the host has not been asked in this run yet; what the replies carried goes only
    to the host `connection`, its type and `model`, where they made it (`providers.carried_for`). A model that does
    not read PDFs (`reads` false, as for every type whose capabilities do not say `documents`) is sent none. With
    `texts` (`pdf_text.Held`, a chat's) it is sent the text of each in its place, before the words of the message that
    holds it (`_with_texts`), taken out until `cancel` is set, and the reply's end says so only where one could not be;
    without it (an agent's run) the history's are left out and the reply's end says so. Each PDF sent is its base64 and
    its pages. `window` is the model's context, which the estimate warns against (`window_of`).

    `citable` (`citations.Citable`), where given, is told what the request holds that its reply may cite, in the order
    its host counts them. The passages go into the message's text or, where `apart`, beside it (`passages`), which only a
    type that says what a reply cites is sent (`cites`): a message has that key by this alone."""
    kept = said
    # A model known not to see images is sent none of the history's (it was refused one of its own).
    omitted = sees is False and any('images' in message for message in said)
    # Nor is a model that reads no PDF sent any.
    left_out = not reads and any('documents' in message for message in said)
    said = copy.deepcopy(said)
    if omitted:
        for message in said:
            message.pop('images', None)
    try:
        for message in said:
            if 'texts' in message:
                message['content'] = attached_text.sent(
                    [(words, text['served']) for text in message.pop('texts')
                     for words in [_attached_text(context, text['id'])] if words is not None], message.get('content') or '')
        if left_out:
            left_out = _with_texts(context, said, texts, model, cancel)
        for message in said:
            if 'images' in message:
                message['images'] = [_image(context, artifact_id) for artifact_id in message['images']]
                message['images'] = [image for image in message['images'] if image is not None]
                if not message['images']:
                    del message['images']
            if 'documents' in message:
                found = [(document['id'], _document(context, document)) for document in message['documents']]
                message['documents'] = [dict(document, id=artifact_id) for artifact_id, document in found
                                        if document is not None]
                if not message['documents']:
                    del message['documents']
    except KeyError:
        return context.fail(_('Error occurred.'), 'artifact', metadata=_not_asked() if asking else None)
    except Unreadable as exc:
        return context.fail(str(exc), 'artifact', metadata=_not_asked() if asking else None)
    except RequestCancelled:
        context.check()
        return context.fail(_('Stopped'), 'cancelled', metadata=_not_asked() if asking else None)
    # As the window estimated it: over the history it kept, its images among it; its PDFs as they go, each counted by
    # its pages, or by its text where that is what is sent.
    estimate = estimate_context([dict({key: value for key, value in before.items() if key not in ('documents', 'texts')},
                                      **{key: after[key] for key in ('content', 'documents') if after.get(key)})
                                 for before, after in zip(kept, said)], wire, retrieval,
                                connection.capabilities.page_tokens, window.limit, window.source,
                                contexts.near_share(context.settings))
    # An image `view_image` showed that is not sent (gone, or the model does not see): nor are the words about it.
    messages = [message for message in said if not (message.get(NOTE) == VIEW_IMAGE and not message.get('images'))]
    if wire.system:
        messages.insert(0, {'role': 'system', 'content': wire.system})
    pictures = app.knowledge.hit_images(retrieval) if retrieval and sees is True else None
    head, tail = _sendable(messages)
    messages = _joined(augmented_messages(head, retrieval, pictures or None, apart) + tail)
    # Which attachment each PDF is, in the order the host counts them: known here alone, and sent to none.
    held = [document.pop('id') for document in documents_of(messages)]
    if citable is not None:
        citable.documents = held
        citable.passages = [citations.passage(number, hit) for number, hit in enumerate(retrieval['hits'], 1)] \
            if apart and retrieval else []
    messages = carried_for(messages, connection.capabilities, connection.host_id, connection.kind, model,
                           getattr(connection, 'registration', None))
    return messages, {'contextEstimate': estimate, 'historyImagesOmitted': True if omitted else None,
                      'historyDocumentsOmitted': True if left_out else None}


class Unreadable(ValueError):
    """A PDF of this turn that cannot be read as one, or as text, in words (`sent_files.pdf_pages`, `pdf_text`)."""


def _attached_text(context, artifact_id):
    """A text attached to a message of the context, from the copy kept with it; one of this turn's that is gone fails the
    run (KeyError), an earlier turn's is None and is left out."""
    try:
        return attached_text.as_text(context.read_artifact(artifact_id)[0])
    except KeyError:
        if _this_turns(context, artifact_id):
            raise
        log.warning('Chat %s: an earlier turn\'s text %s is gone; it is not sent', context.task_id, artifact_id)
        return None


def _with_texts(context, said, texts, model, cancel):
    """Take the PDFs out of the messages `said` for a model that reads none and, with `texts`, put the text of each
    before its message's words (`pdf_text.block`): whether any was left out."""
    left_out = False
    for message in said:
        documents = message.pop('documents', None) or []
        found = [None if texts is None else _text_of(context, document['id'], texts, model, cancel)
                 for document in documents]
        blocks = [pdf_text.block(text, place, len(documents)) for place, text in enumerate(found, 1)
                  if text is not None]
        if blocks:
            message['content'] = '\n\n'.join([*blocks, *([message['content']] if message.get('content') else [])])
        left_out = left_out or len(blocks) < len(documents)
    return left_out


def _text_of(context, artifact_id, texts, model, cancel):
    """The text of a PDF of the context (`pdf_text.PdfText`), held in `texts` once it is taken out. One of this
    turn's that has none that can be sent fails the run in words (`Unreadable`), one of this turn's that is gone too
    (KeyError); an earlier turn's is None, and is not tried again while the engine runs."""
    ours = _this_turns(context, artifact_id)
    found = texts.get(artifact_id)
    if found is not None or (artifact_id in texts and not ours):
        return found
    try:
        found = pdf_text.take_out(context.read_artifact(artifact_id)[0], model, cancel)
    except KeyError:
        if ours:
            raise
        log.warning('Chat %s: an earlier turn\'s PDF %s is gone; it is not sent', context.task_id, artifact_id)
        return None
    except pdf_text.Unsendable as exc:
        if ours:
            raise Unreadable(str(exc)) from None
        log.warning('Chat %s: an earlier turn\'s PDF %s cannot be sent as text', context.task_id, artifact_id)
    texts.keep(artifact_id, found)
    return found


def _this_turns(context, artifact_id):
    """Whether the turn's own message names the artifact."""
    return any(parse_artifact_url(part['url']) == artifact_id
               for part in (context.message or {}).get('parts', []) if 'url' in part)


def _document(context, document):
    """A PDF of the context as it is sent, `{data, pages}`; None for an earlier turn's that is gone or cannot be read.
    One stored with no pages (one the daemon could not read as it was stored) is counted
    here, where its bytes are read anyway, and the count kept on its row, so it is counted once; one of this turn's
    that cannot be read fails the run in words (`Unreadable`), one of this turn's that is gone too (KeyError)."""
    try:
        data = context.read_artifact(document['id'])[0]
    except KeyError:
        if _this_turns(context, document['id']):
            raise
        log.warning('Chat %s: an earlier turn\'s PDF %s is gone; it is not sent', context.task_id, document['id'])
        return None
    pages = document.get('pages')
    if not pages:
        try:
            pages = pdf_pages(data)
        except ValueError as exc:
            if _this_turns(context, document['id']):
                raise Unreadable(str(exc)) from None
            log.warning('Chat %s: an earlier turn\'s PDF %s cannot be read; it is not sent', context.task_id,
                        document['id'])
            return None
        try:
            context.keep_pages(document['id'], pages)
        except Exception:
            log.warning('Chat %s: the pages of PDF %s could not be kept', context.task_id, document['id'])
    return {'data': base64.b64encode(data).decode('ascii'), 'pages': pages}


def _image(context, artifact_id):
    """An image or a PDF of the context as base64; one of this turn's that is gone fails the run (KeyError), an
    earlier turn's is left out."""
    try:
        return base64.b64encode(context.read_artifact(artifact_id)[0]).decode('ascii')
    except KeyError:
        if any(parse_artifact_url(part['url']) == artifact_id
               for part in (context.message or {}).get('parts', []) if 'url' in part):
            raise
        log.warning('Chat %s: an earlier turn\'s image %s is gone; it is not sent', context.task_id, artifact_id)
        return None


def asking(context, spent, asked_at, base):
    """Say that the host is asked from here: a stop before it says anything closes the run with how long it was
    asked, and what the stretch had used by then."""
    carried = {'cost': ev.cost(spent.cost)} if spent.cost is not None else {}
    context.spent(spent.usage(), lambda: ev.tureen_metadata(
        asked=True, elapsedSeconds=time.monotonic() - asked_at, historyImagesOmitted=base['historyImagesOmitted'],
        historyDocumentsOmitted=base.get('historyDocumentsOmitted'), **carried))


def plan_failure(error):
    recovery = (getattr(error, 'diagnostics', None) or {}).get('recovery')
    return {'usage': 'limit', 'session': 'refused', 'restricted': 'refused'}.get(recovery)


def ask_model(app, context, connection, model, messages, sending, cancel, base, agent_turn=False):
    """(the reply, its last piece, the host's last chunk), the reply written all but its end; or the run's
    end when the host failed (`Fail`) or was stopped. `sending` is the wire with every tool offered: a stopped
    reply's calls are checked against all of them. `agent_turn` is `stream_model`'s."""
    reply = _Reply(context, sending, base, (connection.host_id, connection.kind, model))
    try:
        piece, done = stream_model(app, connection, model, messages, sending, cancel, reply.write, agent_turn)
    except RequestCancelled:
        context.check()  # the run is stopped: the engine closes what is open with the reply's figures
        reply.end(STOPPED)  # the host gave up by itself: a stopped reply, as before
        return context.cancelled()
    except Exception as exc:
        context.check()
        error = str(exc) or _('Error occurred.')
        # A host that refused the request as too long for the model's context says so on the reply's end, with what was asked
        # (`providers.too_long`), for the agent's loop to summarise and try again (`agent.summary`). What had come
        # stays as it was written; a request the model declined fails with its code (`providers.failure_code`).
        refused = {TOO_LONG: True, REFUSED_BY: {'hostId': connection.host_id, 'model': model}} \
            if too_long(exc, connection.kind) else {}
        if isinstance(exc, ProviderError) and exc.diagnostics:
            refused['providerError'] = exc.diagnostics
            if exc.diagnostics.get('metrics'):
                refused['metrics'] = exc.diagnostics['metrics']
        reply.end(FAILED, error=error, **refused)
        return context.fail(error, plan_failure(exc) or failure_code(exc))
    reply.whole = True
    return reply, piece, done


def stream_model(app, connection, model, messages, sending, cancel, write, agent_turn=False):
    """Ask `model` on `connection` with `messages` and the wire `sending`, each chunk's piece (`_piece`: content,
    thinking, logprobs, calls, what it carried for its provider) given to `write` as it comes: (the last piece, the host's last chunk). Raises
    `RequestCancelled` on a stop, and what the host raised; a stream that ends before its last chunk is an error.
    `agent_turn` says that the request is a turn of an agent's run, which may wait long before its next one; it is handed
    only to a type that may keep its cache an hour for one (`Capabilities.cache_hour`)."""
    named = {'agent_turn': True} if agent_turn and connection.capabilities.cache_hour else {}
    if cancel.is_cancelled():
        raise RequestCancelled()
    with app.services.models.using(connection, model):
        for chunk in connection.chat(model=model, messages=messages, cancellable=cancel, tools=sending.tools,
                                     **sending.provider_args(), **named):
            # A chunk is taken before a stop is looked at: a stop that comes with the last one does not lose the
            # answer it ends.
            piece = _piece(chunk)
            if chunk.get('done'):
                return piece, chunk
            write(*piece)
            if cancel.is_cancelled():
                raise RequestCancelled()
    raise ProviderError(_('Response ended before completion.'))


def usage_of(provider, model, done):
    """The token usage a host's last chunk `done` gives, or None."""
    return _usage(provider, model, {key: done[key] for key in METRIC_KEYS if key in done})


def reply_figures(provider, model, reply, done):
    """(metrics, usage, figures) of a reply its host has finished: the counts on its last chunk `done`, the token
    usage they make, and how long the reply took."""
    metrics = {key: done[key] for key in METRIC_KEYS if key in done}
    usage = _usage(provider, model, metrics)
    figures = ev.figures(first_token_seconds=reply.first, elapsed_seconds=time.monotonic() - reply.started,
                         done_reason=done.get('done_reason'))
    return metrics, usage, figures


def searched(done):
    """What a reply's last chunk `done` says of the searches its host made (`tools.host_search`): (the searches, the
    sources its text cites, the host's search suggestions), each a list."""
    message = done.get('message') if isinstance(done.get('message'), dict) else {}
    return (host_search.searches(message.get('searches')), host_search.sources(message.get('sources')),
            host_search.sources(message.get('suggestions'), host_search.MOST_SUGGESTIONS))


def found_on_end(done):
    """The figures a reply's end keeps of what its host's searches found: its sources (`webSources`) and the host's
    search suggestions (`searchSuggestions`), kept with the reply and shown again as links; none where there are
    none."""
    _searches, sources, suggestions = searched(done)
    return {'webSources': sources or None, 'searchSuggestions': suggestions or None}


def cited_on_end(context, reply, done, citable):
    """The figures a reply's end keeps of what its text cites of the PDFs and passages its request held (`citable`), as its
    host says on its last chunk `done` (`citations.record`); none where it cites none."""
    message = done.get('message') if isinstance(done.get('message'), dict) else {}
    given = message.get('citations')
    return citations.record(given, citable, context.attachment_names, reply.text) if given else {}


def write_searches(app, context, reply, done):
    """Write each search the host made for the reply as a call with its result, after its end, under it
    (`Executor.host_calls`): counted toward `limits.max_tool_calls`."""
    searches = searched(done)[0]
    if searches:
        app.executor.host_calls(context, host_search.NAME, searches, parent=reply.message.id)


def search_offered(app, context, connection, details, tools, caller, earlier=lambda: None):
    """(the entry of the host's search among the next request's tools or None, the outcome that ends the stretch to
    ask or None). Offered where the run's tools have it on (`ToolSet.hosted`), the model says its host can search,
    calls are left under `limits.max_tool_calls`, and the run's permit let it: asked for once, before the first
    request that would offer it (`Executor.permit`), as Web search by the host says in the window and Network access in a
    terminal and for an outside client (`policy`); `earlier` gives what a person answered
    before the run that stands in for the question, a chat's alone (`ChatKind._answered_before`). A permit nobody answered
    lets nothing. Its `max_uses` is one number for the run (`host_search.entry`), what is left beside it, never sent."""
    if host_search.NAME not in tools.hosted() or not connection.model_capabilities(details).web_search:
        return None, None
    left = app.executor.calls_left(context)
    if left is not None and left < 1:
        return None, None
    allowed = app.executor.permitted(context, host_search.NAME)
    if allowed is None:
        if connection.kind == 'chatgpt':
            caller = dataclasses.replace(caller, plan_search=True)
        made = app.executor.permit(context, tools, host_search.NAME, caller, earlier())
        if made.ask is not None:
            return None, made.ask
        allowed = app.executor.permitted(context, host_search.NAME)
    return (host_search.entry(app.executor.call_limit(context), left,
                              host_search.most_searches(context.settings)), None) if allowed else (None, None)


def reply_cost(details, usage, done, others=()):
    """What a reply cost in US dollars: what its host said on its last chunk `done` (`cost`), else its token `usage`
    at the prices its model's `details` list per token (`prompt`, `completion`, and `input_cache_read` for the input
    read from a cache and `input_cache_write` for the input written to one, where listed); None where neither says,
    which is a cost not known, never a free one. A reply that one of `others` gave (`WireOptions.fallbacks`, by the last
    chunk's `answered_by`) is priced by that model's own details."""
    said = done.get('cost') if isinstance(done, dict) else None
    if type(said) in (int, float) and math.isfinite(said) and said >= 0:
        return float(said)
    answered = done.get('answered_by') if isinstance(done, dict) else None
    costs = prices(next((each.details for each in others if each.model == answered), details))
    entry = usage[0] if isinstance(usage, list) and len(usage) == 1 else usage
    if not isinstance(entry, dict) or 'prompt' not in costs or 'completion' not in costs:
        return None
    given, made = entry.get('inputTokens'), entry.get('outputTokens')
    if type(given) is not int or type(made) is not int:
        return None
    cached = entry.get('cachedInputTokens') if 'input_cache_read' in costs else None
    cached = cached if type(cached) is int and 0 <= cached <= given else 0
    written = entry.get('cacheWriteInputTokens') if 'input_cache_write' in costs else None
    written = written if type(written) is int and 0 <= written <= given - cached else 0
    amount = (costs['prompt'] * (given - cached - written) + costs.get('input_cache_read', 0) * cached
              + costs.get('input_cache_write', 0) * written + costs['completion'] * made)
    return float(amount)


def said_nothing(reply, done, retried, host_name):
    """What a reply that ended says of the small-model rules (architecture.md, "Small local models"): (unsaid,
    reasoned, failure). Unsaid: no text at all (a reply of spaces is a reply) and no call. Reasoned: unsaid, with
    reasoning, which is asked again once, unless the host cut it short at its length (`done_reason` `length`, as
    every provider reports it). The failure, in words, when it was asked again already (`retried`), or when it is
    unsaid with no reasoning and output tokens counted, and not a reply cut off as it reasoned (`cut_reasoning`): an
    error that names the host."""
    unsaid = not reply.calls and reply.text == ''
    reasoned = unsaid and bool(reply.thought) and done.get('done_reason') != 'length'
    counted = done.get('eval_count')
    failure = None
    if reasoned and retried:
        failure = _('The model gave only its reasoning, and no answer when asked again.')
    elif unsaid and not reply.thought and type(counted) is int and counted > 0 and cut_reasoning(reply, done) is None:
        failure = _('{0} sent an empty reply, though it counted {1} output tokens.').format(host_name, counted)
    return unsaid, reasoned, failure


# A model's own markers of a tool call, which a reasoning may hold as text: never parsed, never run (architecture.md,
# "Small local models"); a reasoning that holds one is said to.
CALL_MARKERS = ('<tool_call>', '<function=')


def cut_reasoning(reply, done) -> Optional[bool]:
    """Whether a reply that ended (its `text`, `thought` and `calls`; its host's last chunk `done`) was cut off at its
    length while the model was still reasoning: no text (a reply of spaces is a reply), no call, `done_reason`
    `length`, and reasoning: its text, or a count of the tokens it reasoned with above zero (`eval_reasoning_count`),
    for a host that may give its reasoning's summary empty. None where it is not that reply; else whether its
    reasoning holds a model's own tool-call markers as text (`CALL_MARKERS`). Every kind that asks a chat model reads
    it; `said_nothing` gives such a reply neither as reasoned nor as a failure."""
    if reply.calls or reply.text != '' or done.get('done_reason') != 'length':
        return None
    counted = done.get('eval_reasoning_count')
    if not reply.thought and not (type(counted) is int and counted > 0):
        return None
    return any(marker in reply.thought for marker in CALL_MARKERS)


def calls_as_text(words, marked) -> str:
    """`words` of a reply cut off as it reasoned, with the sentence that says its reasoning held tool calls as text
    where it did (`marked`, as `cut_reasoning` gave it)."""
    if not marked:
        return words
    return words + ' ' + _('The model wrote its tool calls as text in its reasoning, which Tureen does not run.')


def cut_reasoning_words(cap, marked) -> str:
    """What a person reads of a reply cut off as the model reasoned (`cut_reasoning`) in a chat's turn, a single
    response, a comparison's column and a model-to-model turn, which each fail at once: the request's maximum output
    tokens `cap` (the tab's option) where it named a positive one, else that the host cut it."""
    if type(cap) is int and cap > 0:
        words = _('The reply was cut off at its length limit of {0} tokens while the model was still reasoning, so it '
                  'gave no answer. Raise Maximum output tokens, or turn thinking off.').format(cap)
    else:
        words = _('The host cut the reply off at its length limit while the model was still reasoning, so it gave no '
                  'answer. Turn thinking off, or use a model with more room for a reply.')
    return calls_as_text(words, marked)


def round_end(context, made, spent, spent_by):
    """(the ask, the ending) of the executor's round `made`, what its tools spent added to the stretch's first: the
    outcome that ends the stretch to ask, or None; and, when the run ends here, the figures its close names (an
    approval of the round nobody answered, in this stretch or an earlier one of it: `unanswered`; a limit nobody
    raised: `limit`; and a `note` for a person), or None for the model to be asked again, as it is after a permit of the
    host's search nobody answered (`Settled.permit`)."""
    spent.ran(spent_by(made))
    context.spent(spent.usage(), spent.metadata())
    if made.ask is not None:
        return made.ask, None
    unanswered = made.unanswered or any(settled.code == UNANSWERED and not settled.permit for settled in made.settled)
    if not unanswered and made.limit is None:
        return None, None
    note = _('Limit reached') if made.limit is not None else _('Stopped: a question about a tool call was not answered.')
    return None, {'limit': made.limit, 'unanswered': True if unanswered else None, 'note': note}


def close(context, text, spent, **figures):
    """Complete the run with `text`, the last reply's, as its answer (`text#1`), with what the stretch spent and
    `figures`; call inside `context.keeping()`."""
    return context.finish([context.artifact([rec.text_part(text)], name=f'{HANDLE}#1')], usage=spent.usage(),
                          metadata=spent.metadata(**figures))


def round_limit_note(rounds):
    """What a person reads of a turn ended at the round limit (the closing's `note`)."""
    return ngettext('Stopped after {0} round of tool calls.', 'Stopped after {0} rounds of tool calls.',
                    rounds).format(rounds)


class ChatKind(RunKind):
    """A turn of a chat: the session's current messages and this turn's sent to one model, its reply streamed
    with its reasoning. A failed search asks whether to search again, go on without it, or give the turn up. A chat
    takes no message while it works.

    Two kinds of tool. Calls to the playground's (the record's `tools`) are left to the user to answer by hand
    (`Pending`); with the answers the next stretch sends the reply and the results, and the model goes on. Calls
    to Tureen's tools switched on (`toolNames`) go to the executor, one `run_calls` for a reply's calls, and the
    model is asked again with the results, for at most `limits.chat_tool_rounds` rounds in the turn (any number where
    it is empty): a round is a reply that called one of Tureen's tools, counted from the log as the executor's round
    marks of the run, so the count holds across stretches and a restart. A reply over the limit stands: each of its calls is written with a
    refusal saying so (`ROUNDS_CODE`) and the turn ends, its closing naming the limit and a note for a person.
    Over `mcp_client.max_tools` outside tools, their definitions are held back and the model is offered `find_tools`,
    which finds among those their server marks read-only, and `call_tool`, through which it calls what it finds: the
    tools sent are the same in every request (`tools.finding`).

    A reply that calls both runs Tureen's first, across as many stretches as their questions take; once the
    executor's round is complete, the playground's calls are written and the stretch ends `Pending` for them (kept
    till then on the reply's end as `manualCalls`). Every later stretch first takes up what the executor left
    waiting (`Executor.resume`): a question asked again ends the stretch again; an approval nobody answered ends
    the turn (`unanswered` on the closing); a limit nobody raised completes it with the limit named (`limit`).
    What the tools of a stretch spent is added to the stretch's figures before it ends, as the model's own.

    The host's search is asked about once for the chat: a turn that would ask goes by what a person answered in the turn
    before it on the same host (`_answered_before`).

    A reply with reasoning and nothing else is asked again once, then reported as a failure; an empty reply whose
    host counted output tokens is a failure that names the host.

    Constructed with the application's context, for its hosts, providers, model claims, catalogue, sources, tools
    and executor.
    """
    name = 'chat'
    steerable = False
    pausable = False  # it never reaches a safe point: a pause is refused

    def released(self, task_id: str) -> None:
        released(task_id)  # a server's question it held (WP-159)

    def __init__(self, context):
        self.app = context
        # The text of the PDFs sent to models that read none, held while the engine runs.
        self.texts = pdf_text.Held()

    @staticmethod
    def check_record(record):
        check_tools(record.get('tools'))
        names = tool_names_of(record)
        if len(set(names)) != len(names):
            raise rec.InvalidRequest('toolNames: a tool is named more than once', ('toolNames',))

    def check(self, record):
        self.check_record(record)

    def check_replaced(self, record, turns):
        """A chat replaces a turn with every turn after it, as Run Again, Edit and quick ask's Retry send it
        (`whole_tail`): what names any other part of the session's current turns is refused, and nothing stored."""
        if not whole_tail(rec.supersedes(record), turns):
            raise rec.InvalidRequest(_('A turn can be replaced only together with every turn after it: this request '
                                       'names messages that are not all those of the chat’s turns from one turn to '
                                       'the last.'), ('metadata', rec.EXT, 'supersedes'))

    def refuse(self, record, settings):
        # A schema the reply is to fit is checked as a schema before any host is asked, as the window checks it
        # before it sends (`structured.request_format`): one that is not is refused in words.
        if isinstance(record.get('format'), dict):
            try:
                schema_validator(record['format'])
            except (ValueError, RecursionError) as exc:
                return str(exc) if isinstance(exc, ValueError) else _('The schema nests too deep.')
        registered = set(self.app.tools.listed((HOST, PLANS))) - set(PLAN_CHANGES)  # those are an agent's
        names = tool_names_of(record)
        for name in names:
            if name not in registered:
                return _('There is no tool named {0}.').format(name)
        manual = {tool.get('name') for tool in record.get('tools') or []}
        for name in names:
            if name in manual:
                return _('A manual tool has the name of one of Tureen’s tools: {0}.').format(name)
        # An outside tool its server does not mark read-only is a chat's only where its server says nothing of it and the
        # person trusts it for chats (decision 2 of step 6, WP-463), however the request came to name it.
        for name in names:
            tool = self.app.tools.get(name)
            if tool is not None and not chat_may_choose(tool):
                use = tool.chat_use()
                if use == UNACCEPTED:
                    return _('The outside tool {0} is not accepted: it is new or changed, and waits to be looked at in '
                             'Preferences.').format(name)
                if use == UNMARKED:
                    return _('The tool {0} is from the outside MCP server {1}, which does not mark it read-only. If you '
                             'know that it changes nothing, trust it for chats in Preferences, under MCP Servers; or use '
                             'it in an agent run, in the Agents section.').format(name, tool.server_name)
                return _('The tool {0} is from the outside MCP server {1}, which does not mark it read-only, so it '
                         'may change things, which a chat does not do. Such tools run in an agent run, in the Agents '
                         'section, not in a chat.').format(name, getattr(tool, 'server_name', None) or tool.server_id)
        return None

    def tools(self, record):
        """The playground's tools, then Tureen's switched on, as the model is offered them as the turn starts; over
        the most outside tools a run may send, `find_tools` and `call_tool` in their place (`tools.finding`)."""
        from .tools import finding  # the engine's side alone
        tools = self._tool_set(record)
        searched = finding.searching(tools, finding.over(tools, record.get('settings')), chat=True)
        offered = list(record.get('tools') or []) + agui_tools(searched.wire_tools())
        return offered or None

    def left_out(self, record, events):
        """The names of the tools of the outside servers this run left out (`tools.starting`): no longer offered."""
        from .tools.starting import left_out_names  # the engine's side alone
        return left_out_names(self.app.tools, events)

    def title(self, record, message):
        return chat_title(''.join(part['text'] for part in message.get('parts', []) if 'text' in part))

    def _tool_set(self, record, in_project=False):
        """Tureen's tools the record switches on that are registered and listed now (`ToolRegistry.listed`: never
        the OS tools), the host's search among them where the chat's switch is on (`tools.host_search`); a name no
        longer registered is left out, and a call to it is settled as unknown. So is the tool that reads a project's plans unless the
        turn began in one (`in_project`, WP-466), which its record does not say."""
        registry = self.app.tools
        known = set(registry.listed((HOST, PLANS) if in_project else (HOST,))) - set(PLAN_CHANGES)
        return registry.tool_set([name for name in tool_names_of(record) if name in known])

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
        from .agent import summary as summaries  # the engine's side alone, as are these
        from .agent.loop import _calls_tools
        from .tools import finding, starting, switched_off  # the engine's side alone: the window's process never loads them
        from .tools.executor import spent_by
        app, record = self.app, context.request
        settings = settings_from_record(record)
        wire, knowledge = settings.wire, settings.view.knowledge
        stores = app.storage.db
        tools = self._tool_set(record, stores.projects.of_run(context.task_id) is not None)
        # Over the most outside tools a run may send, they are held back and the model finds among them, those a chat
        # may use alone (`tools.finding`).
        search = finding.over(tools, context.settings)
        question = starting.answered(context)
        # A round answered in part and cancelled: what was given is kept, and the model is asked nothing.
        if any(message.get('error') == CANCELLED_RESULT for message in context.tool_results):
            return context.cancelled()
        choice = None
        if context.resume and asked_after_search(context.asked()):
            entry = context.resume[0]  # the answer to a failed search
            choice = (entry.get('payload') or {}).get('optionId') if entry.get('status') == ev.RESOLVED else KEEP
            if choice not in (RETRY, WITHOUT):
                return context.cancelled(metadata=_not_asked())
        # The host has not been asked in this run yet: its first stretch, one after a failed search, or one that
        # answers the question of an outside server's start.
        first_ask = context.first or choice is not None or question is not None
        if first_ask:
            context.spent(None, _not_asked())  # a stop before the host is asked says so
        starts = context.first or question is not None
        if not starts:
            tools = starting.without(tools, starting.left_out(context))
        plain = tools
        tools = finding.searching(plain, search, chat=True)
        model = record['target']['model']
        spent = Spent()
        # What the model is offered: the playground's tools and Tureen's, which the host is checked for as well.
        offered = [*(wire.tools or []), *tools.wire_tools()] or None
        sending = dataclasses.replace(wire, tools=offered)
        if not context.first and choice is None and question is None:
            # What the executor left waiting is taken up first, before the host is asked anything: a turn that ends
            # here (an approval nobody answered, a limit nobody raised) needs no host. Whether the model sees images
            # is not known yet: a tool refuses only a model known not to. Its results are measured as the round's
            # were when it asked, which the executor kept on its question (`executor.RESULT_KEY`, WP-278).
            waited = app.executor.resume(context, tools, caller=Caller(record['target']['hostId'], model, None))
            if waited is not None:
                outcome = self._after(context, waited, spent, spent_by)
                if outcome is not None:
                    return outcome
        cancel = Gio.Cancellable()
        context.on_cancel(cancel)
        parts = (context.message or {}).get('parts', [])
        images = attached_kinds(context.message)[0] if first_ask else False
        try:
            host, connection, sees, details = check_target(app, record['target'], sending, images, cancel,
                                                            access=context.plan_access, led=context.led)
            if first_ask and knowledge.get('enabled') and choice != WITHOUT:
                validate_rag(knowledge)
        except RequestCancelled:
            context.check()
            return context.fail(_('Stopped'), 'cancelled', metadata=_not_asked() if first_ask else None)
        except (ValueError, ProviderError) as exc:
            return context.fail(str(exc) or _('Error occurred.'), plan_failure(exc), metadata=_not_asked() if first_ask else None)
        if starts:
            # The turn's other checks passed: the outside servers its tools need are started before the host is
            # asked, and those left out go from what it is offered (`tools.starting`). How many of their tools are switched
            # off is kept first, for a model that may call tools.
            if _calls_tools(connection, details) and not rec.is_quick(record):
                switched_off.take(context, app, plain, chat=True)
            plain, started = starting.start(app, context, plain, question, _not_asked())
            if started is not None:
                return started
            tools = finding.searching(plain, search, chat=True)
            sending = dataclasses.replace(wire, tools=[*(wire.tools or []), *tools.wire_tools()] or None)
        # The model's context, its sizes of the settings read once for the stretch: every request of it is sent with
        # the one a person gave where the host takes it, and measured by the same.
        wire, sizes = with_sizes(app, connection, model, details, wire, context.settings, cancel)
        # The person's own instructions, and after them what the model is told of outside servers (WP-456), from the log.
        wire = switched_off.after(wire, None if switched_off.for_a_client(context) else switched_off.words(
            [event for _s, event in context.history()], tool_names_of(record), chat=True))
        # Fast and Reply Detail only for a model that has them.
        sending = dataclasses.replace(sending, system=wire.system, options=wire.options, speed=sent_speed(wire.speed, details),
                                      verbosity=sent_verbosity(wire.verbosity, details), fallbacks=wire.fallbacks)
        window = window_of(connection, details, sending, sizes)
        caller = Caller(record['target']['hostId'], model, sees, window.limit)
        # Of a chat that was compacted, from its summary on.
        joined = connection.kind in summaries.JOINED
        said, retrieval = sent_messages(context.context_details(), context.task_id, joined)
        if first_ask and knowledge.get('enabled') and choice != WITHOUT:
            retrieval = self._search(context, knowledge, settings.view.query_override, parts, cancel)
            if isinstance(retrieval, str):
                return self._ask_again(context, retrieval)
        elif first_ask:
            retrieval = None
        name = host.get('name') or record['target']['hostId']
        # A model whose host says what it cites is sent the passages apart from the message's text; not beside an output
        # format, with which it cites nothing.
        citable, apart = citations.Citable(), wire.format is None and cites(connection, details)
        asked_at, retried = None, False
        while True:
            # The host's search where the switch is on, the model can and the run's permit let it (asked once).
            entry, ask = search_offered(app, context, connection, details, tools, caller,
                                        lambda: self._answered_before(context))
            if ask is not None:
                return ask
            sending = dataclasses.replace(sending, tools=[*([entry] if entry else []), *(wire.tools or []),
                                                          *tools.wire_tools()] or None)
            prepared = prepare(app, context, said, sending, retrieval, sees, first_ask, connection, model,
                               reads_documents(connection, details), window, self.texts, cancel, citable, apart)
            if not isinstance(prepared, tuple):
                return prepared
            messages, base = prepared
            estimate = base['contextEstimate']
            if (first_ask and len(said) == 1 and holds_files(messages)) or (window.limit and estimate['warning']):
                # The chat's first request, with a picture or a PDF, or one that nearly fills the context by the estimate:
                # counted by a host that does. The estimate is kept as it is, the count beside it.
                tokens = counted(connection, model, messages, sending, cancel)
                context.check()  # stopped as it was counted: the host was not asked
                if tokens is not None:
                    base = dict(base, contextEstimate=dict(estimate, counted=tokens))
            # The host is asked from here: a stop before it says anything closes the run with how long it was
            # asked, and what the stretch had used by then.
            asked_at = asked_at or time.monotonic()
            asking(context, spent, asked_at, base)
            first_ask = False
            replied = ask_model(app, context, connection, model, messages, sending, cancel, base)
            if not isinstance(replied, tuple):
                return replied
            reply, piece, done = replied
            try:
                step, value = self._answered(context, connection, model, reply, piece, done, wire, tools, spent,
                                             name, retried, citable)
                if step == 'done':
                    return value
                retried = step == 'retry'
                if step == 'calls':
                    outcome = self._round(context, reply, value, tools, caller, spent, spent_by)
                    if outcome is not None:
                        return outcome
            except Exception as exc:
                context.check()
                log.exception('Chat %s: the answer could not be written', context.task_id)
                return context.fail(str(exc) or _('Error occurred.'))
            said = sent_messages(context.context_details(), context.task_id, joined)[0]

    def _answered_before(self, context):
        """(the option a person chose about the host's search, the turn's run) of the chat's turn before this one, one
        sent and since replaced among them, where it was of the same host: its own question's or the one it went by, so that
        one answer covers every turn that follows. None, and the turn asks anew: the chat's first; after a turn of another
        host, one with the search off, or one nobody answered; and where the person switched the search on since
        (`askSearch`)."""
        if context.request.get('askSearch'):
            return None
        before = self.app.executor.runs.turn_before(context.context_id, context.task_id, self.name)
        if before is None or before['request']['target']['hostId'] != context.request['target']['hostId']:
            return None
        option = self.app.executor.permit_answer(before['id'], host_search.NAME)
        return None if option is None else (option, before['id'])

    def count_request(self, record, prompt, files, details, values, reading, cancel):
        """(the connection, a function that has the request counted, given a cancellable) of the request a turn of `record`
        would send first (`Engine.count_tokens`): the session's messages (`details`, `RunStore.context_details`), then the
        message of `prompt` and its `files` (the rows of its artifacts), with the tools a turn is offered as it starts.
        `values` are the settings by key, `reading` what the run's context is to `prepare`. Nothing is written, no
        outside server is started and no source searched. Raises, in words, what the turn would be refused for."""
        from .agent import summary as summaries  # the engine's side alone, as is this
        from .agent.loop import _calls_tools
        from .tools import finding, switched_off
        app, wire, target = self.app, settings_from_record(record).wire, record['target']
        chosen = self._tool_set(record, reading.project_id is not None)
        tools = finding.searching(chosen, finding.over(chosen, values), chat=True)
        offered = [*(wire.tools or []), *tools.wire_tools()] or None
        attached = _attachments(files, attached_text.served_of((reading.message or {}).get('parts'), rec.EXT))
        _host, connection, sees, found = check_target(app, target, dataclasses.replace(wire, tools=offered),
                                                      attached.get('images', []), cancel, led=getattr(reading, 'led', None))
        wire, sizes = with_sizes(app, connection, target['model'], found, wire, values, cancel)
        if _calls_tools(connection, found) and not rec.is_quick(record):
            wire = switched_off.after(wire, switched_off.off_words(switched_off.counted(app, chosen, chat=True), chat=True))
        if host_search.NAME in tools.hosted() and connection.model_capabilities(found).web_search:
            offered = [host_search.entry(None, None, host_search.most_searches(values)), *(offered or [])]
        sending = dataclasses.replace(wire, tools=offered, speed=sent_speed(wire.speed, found),
                                      verbosity=sent_verbosity(wire.verbosity, found))
        said = sent_messages(details, None, connection.kind in summaries.JOINED)[0]
        said.append({'role': 'user', 'content': prompt, **attached})
        messages = prepare(app, reading, said, sending, None, sees, False, connection, target['model'],
                           reads_documents(connection, found), window_of(connection, found, sending, sizes),
                           self.texts, cancel)[0]
        return connection, lambda cancel: connection.count(
            model=target['model'], messages=messages, cancellable=cancel, tools=sending.tools,
            timeout=ASKED_COUNT_SECONDS, **sending.provider_args())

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

    @staticmethod
    def _split(calls, tools, wire):
        """A reply's calls as (Tureen's, the playground's). With none of Tureen's switched on, every call is the
        playground's, as before. Else a call is Tureen's when it names one of them, when there is no playground, or
        when it is no call at all (the executor settles it, and the model reads why); the rest are the user's."""
        if not len(tools):
            return [], list(calls)
        ours, manual = [], []
        for call in calls:
            name = _name_of(call)
            (ours if name in tools or not wire.tools or not valid_call(call) else manual).append(call)
        return ours, manual

    def _answered(self, context, connection, model, reply, piece, done, wire, tools, spent, host_name, retried, citable):
        """End the reply and say what comes of it: ('done', the run's outcome), ('retry', None) for a reply with
        reasoning alone asked once, or ('calls', (Tureen's calls, the playground's as (call, check))) for a round."""
        metrics, usage, figures = reply_figures(connection.kind, model, reply, done)
        # What it cost is the stretch's at once, before its reply's end: a stop that comes now keeps it.
        spent.replied(usage, figures)
        context.spent(spent.usage(), spent.metadata())
        with context.holding():
            reply.write(*piece)
            calls = reply.calls
            ours, manual = self._split(calls, tools, wire)
            round_ = inspect_calls(manual, wire.tools, COMPLETE) if manual else None
            validation = None
            if not calls and wire.format is not None:
                try:
                    validation = validate_response(reply.text, wire.format, COMPLETE)
                except Exception as exc:
                    validation = {'status': 'incomplete', 'error': str(exc)}
            invalid = round_ is not None and round_['state'] != 'pending'
            # Nothing said, it may be asked again once; else it may be an error (`said_nothing`). A reply cut off at
            # its length as the model reasoned fails at once, in words (`cut_reasoning`); one cut short after it said
            # something ends as a reply cut short always did.
            _unsaid, reasoned, failure = said_nothing(reply, done, retried, host_name)
            code = 'empty'
            cutting = cut_reasoning(reply, done)
            if cutting is not None:
                failure, code = cut_reasoning_words((wire.options or {}).get('num_predict'), cutting), 'length'
            kept = [(call, check) for call, check in zip(manual, round_['validation'])] if ours and manual else []
            reply.end(FAILED if failure else COMPLETE, error=failure, metrics=metrics or None,
                      doneReason=done.get('done_reason'), validation=validation,
                      toolRound={'state': round_['state'], 'calls': calls, 'validation': round_['validation']}
                      if invalid else None,
                      manualCalls=[{'call': call, 'check': check} for call, check in kept] or None,
                      **found_on_end(done), **cited_on_end(context, reply, done, citable))
            write_searches(self.app, context, reply, done)
            pending = []
            if not ours and round_ is not None and not invalid:
                for call, check in zip(manual, round_['validation']):
                    pending.append(self._call(context, reply.message.id, call, check))
        if failure:
            return 'done', context.fail(failure, code, usage=spent.usage(), metadata=spent.metadata())
        if pending:
            return 'done', context.pending(pending)
        if ours:
            return 'calls', (ours, kept)
        if reasoned:
            return 'retry', None
        with context.keeping():
            return 'done', self._close(context, reply.text, spent)

    def _round(self, context, reply, value, tools, caller, spent, spent_by):
        """Run a reply's calls of Tureen's tools: through the executor, or, over the round limit, not at all."""
        ours, manual = value
        parent = reply.message.id
        limit = _round_limit(context)
        if limit is not None and _rounds(context) >= limit:
            said = 'The turn has reached its limit of {0} rounds of tool calls, so {1} was not run.'
            kept = {id(call): check for call, check in manual}
            with context.keeping():
                for call in reply.calls:
                    name = _name_of(called.shown(call))
                    if id(call) in kept:
                        call_id = self._call(context, parent, call, kept[id(call)])
                    else:
                        call_id = context.tool_call(_name_of(call), _arguments_text(call), parent=parent,
                                                    metadata=ev.tureen_metadata(call=_kept_call(call)))
                    if _no_call(call):
                        context.tool_result(call_id, 'The tool call is malformed.',
                                            metadata=ev.tureen_metadata(ending=ev.ENDED_INVALID, code=MALFORMED))
                    else:
                        context.tool_result(call_id, said.format(limit, name),
                                            metadata=ev.tureen_metadata(ending=ev.ENDED_REFUSED, code=ROUNDS_CODE))
                return self._close(context, reply.text, spent, limit={'key': CHAT_TOOL_ROUNDS, 'value': limit},
                                   note=round_limit_note(limit))
        made = self.app.executor.run_calls(context, tools, ours, parent=parent, caller=caller)
        return self._after(context, made, spent, spent_by, parent, reply.text, manual)

    def _after(self, context, made, spent, spent_by, parent=None, text=None, manual=None):
        """What follows the executor's round `made` (`round_end`): the stretch ends to ask again, the turn ends (an
        approval nobody answered, a limit nobody raised), the playground's calls of the reply are left to the user,
        or None: the model is asked again."""
        asked, ending = round_end(context, made, spent, spent_by)
        if asked is not None:
            return asked
        if parent is None:
            parent = _parent_of(context, made)
        if manual is None:
            manual = _manual_of(context, parent)
        if ending is not None:
            with context.keeping():
                for call, check in manual:
                    call_id = self._call(context, parent, call, check)
                    context.tool_result(call_id, f'The turn ended before this call was given to the user, so '
                                                 f'{call["function"]["name"]} was not run.',
                                        metadata=ev.tureen_metadata(ending=ev.ENDED_REFUSED, code=ENDED_CODE))
                return close(context, _said_in(context, parent) if text is None else text, spent, **ending)
        if manual:
            return context.pending([self._call(context, parent, call, check) for call, check in manual])
        return None

    @staticmethod
    def _close(context, text, spent, **figures):
        return close(context, text, spent, **figures)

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


# What a stretch reads of its run's log: each from the log alone, nothing being kept between stretches.

def _ours_of(event):
    return (event.get('metadata') or {}).get(ev.TUREEN) or {}


def _round_limit(context):
    """The run's `limits.chat_tool_rounds`, None set as no limit; the built-in default for its profile where it
    carries none."""
    if CHAT_TOOL_ROUNDS in context.settings:
        value = context.settings[CHAT_TOOL_ROUNDS]
        if value is None or type(value) is int and value >= 1:
            return value
    descriptor = next(item for item in DESCRIPTORS if item.key == CHAT_TOOL_ROUNDS)
    return descriptor.profile_defaults.get(context.profile, descriptor.default)


def _rounds(context):
    """How many rounds of Tureen's tools the run has made: the executor's round marks on its calls' starts, one for
    each reply whose calls it was handed."""
    return len({_ours_of(event).get('round') for _s, event in context.history()
                if event['type'] == ev.TOOL_CALL_START and _ours_of(event).get('origin') != ev.ENGINE
                and not _ours_of(event).get('permit') and isinstance(_ours_of(event).get('round'), str)})


def _parent_of(context, made):
    """The reply whose calls the executor's round `made` settled: the message their starts name."""
    ids = {settled.call_id for settled in made.settled} | {written.call_id for written in made.waiting}
    for _s, event in context.history():
        if event['type'] == ev.TOOL_CALL_START and event['toolCallId'] in ids:
            return event.get('parentMessageId')
    return None


def _manual_of(context, parent):
    """The playground's calls of the reply `parent` as (call, check), kept on its end, when none is written yet."""
    kept, written = [], False
    for _s, event in context.history():
        if event['type'] == ev.TEXT_MESSAGE_END and event['messageId'] == parent:
            kept = _ours_of(event).get('manualCalls') or []
        elif (event['type'] == ev.TOOL_CALL_START and event.get('parentMessageId') == parent
              and 'check' in _ours_of(event)):
            written = True
    if written:
        return []
    return [(item['call'], item.get('check')) for item in kept
            if isinstance(item, dict) and valid_call(item.get('call'))]


def _said_in(context, message_id):
    """The text of the run's message `message_id`."""
    for item in rd.find_all(context.tree(), rd.MESSAGE):
        if item['id'].rpartition(rd.MESSAGE + ':')[2] == message_id:
            return item['fields'].get('text') or ''
    return ''
