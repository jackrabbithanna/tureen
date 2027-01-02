"""Tureen's own tools, the registry's source `tureen`, and `search`, the one way the app searches its library.

Four look things up (`search_collection`, `list_models`, `view_image`, `read_result`, which pages a stored result,
WP-277) and are of the `read` class. Three ask another model (`generate_text`, `decide`, `generate_image`): each
resolves its `role` or its `model` to a host and a model in `risk`, from the stores, and is `paid` on a paid host
and `read` on any other. A model `generate_text` and `generate_image` (and `spawn_agent`) name that the host does not
list is looked for there too (WP-276): the host is asked for its list before the call is checked
(`_AsksAModel.before_check`), out of the lock the run's agents share, once for a call and once for a reply's calls
of one host, its wait bounded and ended by the run's stop; the check (`near_name`) never waits. A name equal to
one of its list with case set aside is that model; else the one near name the run may use is the model asked; the
name given is kept beside it (`Risk.named`); several, or none, are an error in words. A model named that the run may
not use is refused by the policy, before anything runs; a role with no binding the run may use, an unknown role or
host, is an error the model reads (`ToolError`). The call then runs on the host and model the policy checked
(`ToolContext.risk`), never on others worked out again, and reserves the model while it asks it. What the model
made is stored, and the result gives its handle, the host's id, the model, the tokens used and, where the host
reports it, the cost.

`read_document`, of the same source, has a module of its own (`tools.documents`).

`tureen_tools(app)` makes the tools over the application's context (`AppContext`: its knowledge service, storage,
providers and catalog); `runtime.Runtime.start` registers them before the engine re-arms the runs that wait, so a
run that waited across a restart finds its tool. The search the app makes before a chat turn and before a
comparison goes through `search` as `search_collection` does; it stays the engine's own call there, unchecked by the
policy, since the person asked for it. `search_collection` and `list_models` see the collections the run may see, as
`tools.shared` says at each call: for an outside client those the person shares, and every one for any other run.

What a model reads (descriptions, errors, summaries) is English and not translated; a tool's title is. Every
check a tool can make before it calls the function the app shares with a tab (`chat_run.check_target`,
`decision_run.prepare`, `image_run.prepare` and `read_answer`, `ModelUseRegistry.using`), it makes itself, in
English: an image that is not one or is empty, a model reserved for loading or deleting, a model that cannot see
images it is sent, an answer with no image. A model that cannot be asked as the request stands, by the check a tab
makes (`chat_run.CannotSend`: no longer listed, being unloaded), is said in the tool's own English (`cannot_send`).
What remains are the shared functions' other refusals of a request as it stands (a setting the host does not take,
too many questions, a reservation taken in the moment between the tool's check and the request): those are the tab's
words, in the person's language, since the same check says them to a person and copying each into English would be a
second copy of the rules that drifts. A model reads them as they are, through `host_error`.

A host's failure reaches a model as `host_error` words it: the kind of failure and, for an error the host answered
with, its message, cut to `SAID` characters, with the host's address and any IP address taken out; the whole error
goes to the log only.
Nothing here imports a store or the engine: the window's process loads this module through `chat_run`.
"""
import base64
import collections
import copy
import functools
import json
import logging
import re
import threading
import time
from dataclasses import asdict
from gettext import gettext as _
from typing import Any, Callable, NamedTuple, Optional
from urllib.parse import urlsplit

from ..hidden_text import visible_line
from ..knowledge import DEFAULT_RAG, NothingFound, passage
from ..lanes import model_key
from ..providers import ProviderError, RequestCancelled, supports, thinking_values
from ..providers.transport import ANSWER, CONNECTION, PROTOCOL, STATUS, TIMEOUT
from ..records import MODEL_DEFAULT, THINKING, named_thinking
from . import handles as found_handles, shared, target as targets
from .policy import OUTSIDE_COLLECTIONS, OUTSIDE_MODELS
from .types import (CARRIED, CARRIED_SCHEMA, ORIGINS, ORIGINS_MOST, PAID, PLAN_GIVEN, READ, READ_RESULT, ROLE, SKILL_MEDIA, Risk,
                    RoleUnbound, Tool, ToolContext, ToolError, ToolResult, how_to_read, object_schema, result_bytes)

log = logging.getLogger(__name__)

SOURCE = 'tureen'
# How long `list_models` waits for the hosts' lists, all of them together, as the engine's own calls wait for one.
HOST_SECONDS = 20.0
# The value form of a handle (conductor.md's `$defs/ref`): that one member, nothing beside it. The executor checks
# a call's arguments against the schema before it puts in what a handle names, so the schema sees `{"ref"}` alone.
REF = {'type': 'object', 'properties': {'ref': {'type': 'string', 'pattern': '^[a-z]+#[0-9]+$'}}, 'required': ['ref'],
       'additionalProperties': False}
# How many names an error lists at most.
NAMED = 20
# How many images a call that asks a model takes; no tab of the app sets a lower bound of its own.
IMAGES = 8
# `role` (`types.ROLE`) and `model`, common to the tools that ask a model (conductor.md, its version 1).
MODEL = {'type': 'object', 'description': 'A specific allowed model, from list_models; overrides role. Its host is '
                                          'the host\'s name, or its hostId.',
         'properties': {'host': {'type': 'string', 'minLength': 1}, 'name': {'type': 'string', 'minLength': 1}},
         'required': ['host', 'name'], 'additionalProperties': False}
# What a `generate_text` call takes; `chat_run.request_from_arguments` starts a chat turn from the same.
GENERATE_TEXT = {
    'type': 'object',
    'properties': {
        'role': ROLE, 'model': MODEL,
        'prompt': {'type': 'string', 'minLength': 1, 'description': 'The request. May hold {{handle}} references.'},
        'system': {'type': 'string'},
        'images': {'type': 'array', 'items': REF, 'maxItems': IMAGES},
        'schema': {'type': 'object', 'description': 'JSON Schema the reply must match.'},
        'temperature': {'type': 'number', 'minimum': 0, 'maximum': 2},
        'max_tokens': {'type': 'integer', 'minimum': 1}},
    'required': ['prompt'],
    'additionalProperties': False,
}
# What a `decide` call takes; `decision_run.request_from_decide` starts a decision from the same.
DECIDE = {
    'type': 'object',
    'properties': {
        'role': ROLE, 'model': MODEL,
        'state': {'type': 'string', 'minLength': 1, 'description': 'What to judge. Usually {{text#n}}.'},
        'images': {'type': 'array', 'items': REF, 'maxItems': IMAGES},
        'questions': {
            'type': 'object', 'minProperties': 1,
            'additionalProperties': {
                'type': 'object',
                'properties': {
                    'type': {'enum': ['noul', 'choice', 'score', 'box']},
                    'criteria': {'type': 'string'},
                    'options': {'type': 'array', 'items': {
                        'type': 'object', 'properties': {'name': {'type': 'string'}, 'description': {'type': 'string'}},
                        'required': ['name']}},
                    'levels': {'type': 'array', 'items': {'type': 'string'}, 'minItems': 1, 'maxItems': 10}},
                'required': ['type']}}},
    'required': ['state', 'questions'],
    'additionalProperties': False,
}
# What a `generate_image` call takes; `image_run.request_from_generate_image` starts an image from the same.
GENERATE_IMAGE = {
    'type': 'object',
    'properties': {
        'role': ROLE, 'model': MODEL,
        'prompt': {'type': 'string', 'minLength': 1},
        'references': {'type': 'array', 'items': REF, 'maxItems': IMAGES},
        'aspect_ratio': {'type': 'string', 'description': 'Such as 1:1, 16:9.'},
        'count': {'type': 'integer', 'minimum': 1, 'maximum': 4},
        'options': {'type': 'object', 'description': 'Other settings the model lists; see list_models.'}},
    'required': ['prompt'],
    'additionalProperties': False,
}
# How much of a reply `generate_text` gives the calling model in its summary; the whole is in the artifact.
SHOWN = 8000
# How much of a host's own message (the message of an error it answered with) a model reads, in characters.
SAID = 500
# An address written out: IPv4, with its port; IPv6 in brackets, as a URL writes it, with its port.
_ADDRESS = re.compile(r'(?<![\w.])\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?(?![\w.])|\[[0-9A-Fa-f:.%]+\](?::\d+)?')


def scrubbed(text: str, urls=()) -> str:
    """`text` with the hosts' addresses taken out: each of `urls` whole, its host and port, its host name, and any
    IP address written out; then cut to `SAID` characters. Every tool's words of what a host or server said go
    through it."""
    for url in urls:
        try:
            parts = urlsplit(str(url or ''))
            pieces = [str(url).rstrip('/'), parts.netloc, parts.hostname]
        except ValueError:
            pieces = [str(url or '')]
        for piece in sorted({piece for piece in pieces if piece}, key=len, reverse=True):
            text = re.sub(r'(?<![\w-])' + re.escape(piece) + r'(?![\w-])', '[host]', text, flags=re.IGNORECASE)
    text = _ADDRESS.sub('[host]', text).strip()
    return text if len(text) <= SAID else text[:SAID - 1].rstrip() + '…'


def _kind_of(exc: BaseException):
    """The `ProviderError` behind `exc` that says what kind of failure it was (`transport`'s kinds), else None."""
    seen: BaseException | None = exc
    while seen is not None:
        if isinstance(seen, ProviderError) and getattr(seen, 'kind', None) is not None:
            return seen
        seen = seen.__cause__
    return None


def host_error(exc: BaseException, subject: str, urls=()) -> str:
    """What went wrong asking a host, as one sentence a model reads, for every tool here: the kind of failure (it
    could not be reached, it did not answer in time, it refused the request with a status, it answered with an error,
    its answer could not be read, the request was stopped) and, where the host answered with an error, its own
    message. Anything else is the app's own words (a check that the request cannot be sent as it is). Whatever the
    words, the addresses of `urls` (the host's) and any IP address are taken out, and they are cut to `SAID`
    characters: a remote model never reads a local host's address, nor a whole error body. The full error goes to
    the log, under `subject` (the host's name and the model, or the collection), never to the model."""
    log.warning('%s: %s', subject, exc)
    if isinstance(exc, RequestCancelled):
        return 'The request was stopped.'
    found = _kind_of(exc)
    kind = found.kind if found is not None else None
    if kind == CONNECTION:
        return 'Could not connect to the host.'
    if kind == TIMEOUT:
        return 'The host did not answer in time.'
    if kind == PROTOCOL:
        return 'The host\'s answer could not be read.'
    said = scrubbed(str(found if found is not None else exc), urls)
    if kind == STATUS:
        status = found.status
        return f'The host refused the request with status {status}' + (f': {said}' if said else '.')
    if kind == ANSWER:
        return 'The host answered with an error' + (f': {said}' if said else '.')
    return said or type(exc).__name__


def search(knowledge, options: dict, query: str, cancel) -> dict:
    """Search the library: `options` are a request's knowledge options (`knowledge.DEFAULT_RAG`'s shape: the
    embedding configuration, host and model, the sources, `count` and `budget`), `cancel` a `Gio.Cancellable`. The
    retrieval (its `hits` among it), or the error of `KnowledgeService.retrieve`: `NothingFound` when no passage meets
    the criteria, `RequestCancelled` when stopped, ValueError or ProviderError for anything else, in words a person
    reads. The one way the app searches: the chat's search before a turn, the comparison's, and `search_collection`."""
    return knowledge.retrieve(options, query, cancel)


def _names(rows: list) -> str:
    names = [row['name'] for row in rows[:NAMED]]
    return ', '.join(names) + (', …' if len(rows) > NAMED else '') if names else 'none'


# What `_hit` gives, and `search_collection`'s object.
HIT = object_schema({
    'title': {'type': 'string'}, 'text': {'type': 'string'}, 'score': {'type': 'number'},
    'document_id': {'type': 'string'}, 'offset': {'type': 'integer'},
    'pages': {'type': 'array', 'items': {'type': 'integer'}}, 'truncated': {'type': 'boolean'},
    'web_source': object_schema({'final_url': {'type': 'string'}}), 'media': object_schema({'type': {'type': 'string'}}),
}, optional=('truncated', 'web_source', 'media'))
HITS = object_schema({'hits': {'type': 'array', 'items': HIT}, CARRIED: CARRIED_SCHEMA}, optional=(CARRIED,))


def _hit(found: dict) -> dict:
    """A retrieved hit as `structured.hits` holds it: its title, text and score, its document, the character its passage
    starts at there (`offset`, as `read_document` takes it) and its pages, and, where they apply, the web page it came
    from and that it is an image's caption. `knowledge.passage` reads it as it reads the retrieval's own, so `{{passages#n}}` gives the text the result gave."""
    hit: dict = {'title': found['title'], 'text': found['text'], 'score': found['score'],
                 'document_id': found['document_id'], 'offset': found.get('start', 0),
                 'pages': list(found.get('pages') or [])}
    if found.get('truncated'):
        hit['truncated'] = True
    web = found.get('web_source')
    if isinstance(web, dict) and web.get('final_url'):
        hit['web_source'] = {'final_url': web['final_url']}
    if found.get('media'):
        hit['media'] = {'type': found['media'].get('type')}
    return hit


def _origins(hits: list) -> Optional[dict]:
    """Where the documents of `hits` came from, by their ids, for those an outside MCP server gave or an agent saved: kept in the result's
    facts, which the person's views read and no model does, since the hits' object is closed. None for none; what would pass
    `ORIGINS_MOST` bytes is left out."""
    made: dict = {}
    size = 0
    for hit in hits:
        origin = hit.get('origin')
        if not origin or hit['document_id'] in made:
            continue
        origin = {key: value for key, value in origin.items() if value is not None and key != 'is_open'}
        size += len(json.dumps(origin, ensure_ascii=False).encode('utf-8'))
        if size > ORIGINS_MOST:
            break
        made[hit['document_id']] = origin
    return {ORIGINS: made} if made else None


def collection_named(app, settings, named: str, profile: Optional[str]) -> tuple:
    """(The collection, None), or (None, the error a model reads): by its id, else by its name, case aside, else by
    its name as one line, which a model is told of a project's (`ProjectDatabase.collections_told`), among those a run of `profile`
    may see alone (`tools.shared`)."""
    rows = shared.collections(app, settings, profile)
    found = [row for row in rows if row['id'] == named]
    if not found:
        wanted = named.strip().casefold()
        found = [row for row in rows if row['name'].strip().casefold() == wanted] \
            or [row for row in rows if visible_line(row['name'].strip()).casefold() == wanted]
    if len(found) == 1:
        return found[0], None
    if found:
        ids = ', '.join(row['id'] for row in found)
        return None, f'More than one collection is named {named}. Name one by its id: {ids}.'
    if not rows and profile == shared.OUTSIDE:
        return None, f'There is no collection named {named}. {shared.NONE_SHARED}'
    return None, f'There is no collection named {named}. The collections are: {_names(rows)}.'


class SearchCollection(Tool):
    """Searches one collection of the library by its saved embedding configuration; stores the hits as `passages#n`."""
    name = 'search_collection'
    description = ('Search a collection of the knowledge library for passages relevant to a query. The passages are '
                   'stored as passages#n: write {{passages#n}} in a later call to put them into text, or a path such '
                   'as {{passages#n.hits[0].text}} for one. Each hit has its document_id and offset, which '
                   'read_document takes to open the document there. list_models with kind "collections" lists the '
                   'collections.')
    input_schema = {
        'type': 'object',
        'properties': {
            'collection': {'type': 'string', 'description': 'Collection title or id, from list_models(kind: '
                                                            'collections).'},
            'query': {'type': 'string', 'minLength': 1},
            'count': {'type': 'integer', 'minimum': 1, 'maximum': 20, 'default': 6},
            'budget': {'type': 'integer', 'minimum': 256, 'maximum': 64000, 'default': 8000},
        },
        'required': ['collection', 'query'],
        'additionalProperties': False,
    }
    output_schema = HITS
    kind = 'passages'
    read_only = True  # its risk is `read` for every call

    def __init__(self, app, settings):
        self.app, self.settings = app, settings
        self.title = _('Search Collection')

    def risk(self, args, ctx):
        return READ

    def run(self, args, ctx: ToolContext, cancel) -> ToolResult:
        began = time.monotonic()
        collection, error = collection_named(self.app, self.settings, args['collection'], ctx.profile)
        if error is not None:
            return ToolResult(error=error)
        name = collection['name']
        options = dict(copy.deepcopy(DEFAULT_RAG), enabled=True, config_id=collection['config_id'],
                       host=collection['host'], host_kind=collection.get('host_kind') or 'ollama',
                       model=collection['model'], selection={}, collection_ids=[collection['id']],
                       count=args.get('count', 6), budget=args.get('budget', 8000))
        try:
            found = search(self.app.knowledge, options, args['query'], cancel)
        except NothingFound:
            return ToolResult(structured={'hits': []}, model=collection['model'],
                              summary=f'No passage in the collection {name} met the search criteria for this query.')
        except RequestCancelled:
            return ToolResult(error='The search was stopped.')
        except Exception as exc:
            if cancel is not None and cancel.is_cancelled():
                return ToolResult(error='The search was stopped.')
            said = host_error(exc, f'The search of the collection {name}', [collection['host']])
            return ToolResult(error=f'The search of the collection {name} failed: {said}')
        structured = {'hits': [_hit(hit) for hit in found['hits']]}
        handle = ctx.store_artifact('passages', structured=structured) if ctx.store_artifact is not None else None
        # Of the hits as they are stored, so that {{passages#n}} gives the same.
        texts = [passage(number, hit) for number, hit in enumerate(structured['hits'], 1)]
        count = len(structured['hits'])
        stored = f', stored as {handle}' if handle else ''
        summary = f'{count} passage{"s" if count != 1 else ""} found in the collection {name}{stored}.'
        told = handle is not None and not _fits_reading(structured, ctx)
        if handle is not None and told:
            summary = _passages_shown(summary, texts, handle, ctx)
        return ToolResult(artifact=handle, content=[{'type': 'text', 'text': '\n\n'.join(texts)}],
                          structured=structured, summary=summary, told=told, model=collection['model'],
                          facts=_origins(found['hits']), elapsed_seconds=time.monotonic() - began)


def _fits_reading(structured: dict, ctx: ToolContext) -> bool:
    """Whether a result's structured part, as compact JSON (as the executor writes it after the summary), is within
    what a model reads of a result (`types.result_bytes`)."""
    text = json.dumps(structured, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
    return len(text.encode('utf-8')) <= result_bytes(ctx)


def _passages_shown(summary: str, texts: list, handle: str, ctx: ToolContext) -> str:
    """What a model reads of a search whose passages, as JSON, are too long to read whole (WP-277): the summary, which
    of them follow and how to read the next, then the first passages whose text fits what a model reads of a result
    (`types.result_bytes`), whole, the first one at least, cut with a mark where it alone is too long."""
    most = result_bytes(ctx)

    def made(shown: list, cut: bool = False) -> str:
        if cut:
            which = f'The first passage follows, cut to fit. {how_to_read(handle, ctx, path="hits[0]")}'
        elif len(shown) == len(texts):
            span = f'All {len(texts)} follow' if len(texts) > 1 else 'It follows'
            which = f'{span}. {how_to_read(handle, ctx)}'
        else:
            span = 'The first passage follows' if len(shown) == 1 else f'Passages 1 to {len(shown)} follow'
            which = f'{span}. {how_to_read(handle, ctx, path=f"hits[{len(shown)}]")}'
        return f'{summary} {which}\n\n' + '\n\n'.join(shown)
    shown = [texts[0]]
    for text in texts[1:]:
        if len(made([*shown, text]).encode('utf-8')) > most:
            break
        shown.append(text)
    words = made(shown)
    if len(shown) == 1 and len(words.encode('utf-8')) > most:
        mark = ' … [the passage is cut here]'
        room = most - len(made([''], cut=True).encode('utf-8')) - len(mark.encode('utf-8'))
        words = made([texts[0].encode('utf-8')[:max(room, 0)].decode('utf-8', 'ignore') + mark], cut=True)
    return words


# What `list_models` asks the catalog for each kind of model, and what a host's type must offer for it.
LISTS = {'chat': ('request_models', None), 'decision': ('request_decision_models', 'decisions'),
         'image': ('request_image_models', 'image_generation')}
QUESTION_TYPES = ('noul', 'choice', 'score')
# The most characters of `list_models`'s `query`, and the most entries its `limit` asks for.
QUERY_CHARACTERS = 200
LIMIT_MOST = 500


def _plain(value: Any) -> Any:
    """A value as JSON holds it: tuples become lists."""
    return json.loads(json.dumps(value))


def list_bytes(ctx: Optional[ToolContext]) -> int:
    """The most bytes of a `list_models` answer's structured part, as compact JSON: three quarters of what the calling
    model reads of a result (`types.result_bytes`), with room for the summary, as `find_tools`'s is."""
    return result_bytes(ctx) * 3 // 4


def _fits(structured: dict, most: int) -> bool:
    """Whether a `list_models` answer may be given as it is: its structured part, as compact JSON (as the executor
    writes it), at most `most` bytes (`list_bytes`)."""
    text = json.dumps(structured, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
    return len(text.encode('utf-8')) <= most


def _most(made: Callable[[int], dict], top: int, most: int) -> int:
    """The most entries, of `top`, whose answer `made(n)` fits in `most` bytes (`_fits`), found by halves; -1 when not
    even none fit."""
    low, high = -1, top
    while low < high:
        middle = (low + high + 1) // 2
        if _fits(made(middle), most):
            low = middle
        else:
            high = middle - 1
    return low


def _joined(words: list) -> str:
    """Words as a sentence lists them: `a`, `a and b`, `a, b and c`."""
    return words[0] if len(words) == 1 else ', '.join(words[:-1]) + ' and ' + words[-1]


class ListModels(Tool):
    """Lists the models of a kind the run may use, from the catalog's cached lists, grouped by host, or the library's
    collections: those that meet `host` and `query`, the first `limit` of them, as many as fit (`_fits`); where they
    do not fit and no limit was given, each host's count and the models bound to roles (`_listed`)."""
    name = 'list_models'
    description = ('List the models this run may use, of one kind: chat (the default), decision or image; or, with '
                   'kind "collections", the collections search_collection can search. host lists one host\'s models, '
                   'query those whose name holds each of its words, limit the first of them. Models come grouped by '
                   'host, each with its name, the roles bound to it and what it takes. Where there are too many to '
                   'list at once, the answer is each host\'s count and the models bound to roles: narrow it with host '
                   'or query. Name one in a call as {"host": host, "name": name}.')
    input_schema = {
        'type': 'object',
        'properties': {
            'kind': {'enum': ['chat', 'decision', 'image', 'collections'],
                     'description': 'The kind of model, chat by default; or collections.'},
            'host': {'type': 'string', 'minLength': 1,
                     'description': 'Only this host\'s models: its name, or its hostId. Not with collections.'},
            'query': {'type': 'string', 'maxLength': QUERY_CHARACTERS,
                      'description': 'Words, each of which a name must hold, case aside.'},
            'limit': {'type': 'integer', 'minimum': 1, 'maximum': LIMIT_MOST,
                      'description': 'List at most this many, the first in order.'}},
        'additionalProperties': False,
    }
    kind = None
    read_only = True  # its risk is `read` for every call

    def __init__(self, app, settings):
        self.app, self.settings = app, settings
        self.title = _('List Models')

    def risk(self, args, ctx):
        return READ

    def run(self, args, ctx: ToolContext, cancel) -> ToolResult:
        kind = args.get('kind', 'chat')
        if kind == 'collections':
            if args.get('host') is not None:
                return ToolResult(error='Collections have no host: list_models with kind "collections" takes none.')
            return self._collections(args, list_bytes(ctx), ctx.profile, ctx.project_collections)
        empty = {'kind': kind, 'count': 0, 'listed': 0, 'hosts': []}
        words = 'No models are allowed for this run.'
        none = ToolResult(structured=empty, summary=f'{words} {OUTSIDE_MODELS}' if ctx.profile == 'mcp' else words)
        settings = self.settings
        if ctx.is_allowed is None or ctx.profile is None:
            return none
        rows = settings.allowed_models(ctx.profile)
        if not rows:
            return none
        every = any(row['host_id'] is None for row in rows)
        named = {row['host_id'] for row in rows}
        # Never scan plan catalogues from a tool, including a wildcard list.
        stored = [host for host in self.app.storage.get_all_hosts() if host.get('provider') != 'chatgpt']
        wanted, where = None, ''
        if args.get('host') is not None:
            try:
                wanted = targets.host_id(stored, settings.host_by_short_name, args['host'])
                if not any(host['id'] == wanted for host in stored):
                    raise targets.NoTarget(targets.UNKNOWN_HOST, args['host'])
            except targets.NoTarget as missing:
                return ToolResult(error=_no_host(missing, _usable(settings, stored, ctx)))
            where = ' on ' + next((host['name'] for host in stored if host['id'] == wanted), args['host'])
            if not every and wanted not in named:
                return ToolResult(structured=empty, summary=f'This run may use no model{where}.')
        query = targets.words(args.get('query'))
        if query:
            where += f' whose name holds {_joined(query)}'
        method, needs = LISTS[kind]
        catalog = self.app.services.catalog
        asked, unavailable = [], []
        for host in stored:
            if (wanted is not None and host['id'] != wanted) or (not every and host['id'] not in named):
                continue
            try:
                if needs is not None and not getattr(self.app.capabilities(host), needs):
                    continue
                connection = self.app.connection(host)
            except ValueError as exc:
                log.warning('list_models: the host %s cannot be asked: %s', host['name'], exc)
                unavailable.append(host['name'])
                continue
            asked.append((host, connection, getattr(catalog, method)(connection, cancel)))
        roles = self._roles(kind, ctx)
        deadline = time.monotonic() + HOST_SECONDS
        groups = []
        for host, connection, future in asked:
            try:
                entries = future.result(max(0.0, deadline - time.monotonic()))
            except Exception as exc:  # no answer in time, an error of the host's, or a stop
                if cancel is not None and cancel.is_cancelled():
                    return ToolResult(error='The list of models was stopped.')
                # Which host did not answer, and nothing of why: the full error is the log's.
                log.warning('list_models: the host %s did not answer: %r', host['name'], exc)
                unavailable.append(host['name'])
                continue
            models = []
            for entry in entries:
                name = entry.get('name')
                if not isinstance(name, str) or not name or not ctx.is_allowed(host['id'], name) \
                        or not targets.holds(name, query):
                    continue
                model = {'name': name, 'roles': roles.get((host['id'], name), [])}
                model.update(self._takes(kind, catalog, connection, entry))
                models.append(model)
            if models:
                groups.append(({'host': host['name'], 'hostId': host['id'], 'paid': settings.is_paid(host['id'])},
                               _plain(models)))
        # As many of the hosts that did not answer as a list of names holds (`NAMED`): the answer fits however many.
        silent = unavailable[:NAMED]
        structured, summary = _listed(kind, groups, args.get('limit'), where, _narrower(args), silent,
                                      list_bytes(ctx))
        if unavailable:
            more = f' and {len(unavailable) - NAMED} more' if len(unavailable) > NAMED else ''
            summary += f' These hosts did not answer: {", ".join(silent)}{more}.'
        return ToolResult(structured=structured, summary=summary)

    def _roles(self, kind: str, ctx: ToolContext) -> dict:
        """The roles of `kind` bound for this run, by (host id, model), as the tools that ask a model resolve them
        (`ToolContext.resolve_role`: the request's layer, the session's, the profile's)."""
        bound: dict = {}
        if ctx.resolve_role is None:
            return bound
        for role in self.settings.roles():
            if role['kind'] != kind:
                continue
            binding = ctx.resolve_role(role['name'])
            if binding:
                bound.setdefault(tuple(binding), []).append(role['name'])
        return bound

    @staticmethod
    def _takes(kind: str, catalog, connection, entry: dict) -> dict:
        """What a model of `kind` takes, from its entry and the details the catalog holds; nothing is asked. A chat model
        whose details offer more thinking than its default has `thinking`, those `spawn_agent` may name beside it; one
        whose details say nothing of thinking has none, though a chat's list then offers every one."""
        if kind == 'chat':
            details = catalog.cached_details(connection, entry['name'])
            capabilities = connection.model_capabilities(details)
            vision = supports(details, 'vision') if details is not None else supports(entry, 'vision')
            takes = {'vision': vision, 'tools': capabilities.tools, 'structuredOutput': capabilities.structured_output}
            values = thinking_values(details) if details is not None else []
            said = len(values) < len(THINKING) or supports(details, 'thinking')
            levels = named_thinking(values) if said else []
            levels = [level for level in levels if level != MODEL_DEFAULT]
            return {**takes, 'thinking': levels} if levels else takes
        if kind == 'decision':
            capabilities = connection.decision_capabilities(entry)
            types = [*QUESTION_TYPES, 'box'] if capabilities.decision_boxes else list(QUESTION_TYPES)
            return {'images': capabilities.decision_images, 'questionTypes': types,
                    'questionLimit': capabilities.decision_question_limit or None}
        return {'settings': asdict(connection.image_parameters(entry))}

    def _collections(self, args: dict, most: int, profile: Optional[str], project: tuple = ()) -> ToolResult:
        """The collections the run may see (`tools.shared`) whose name holds the query's words: the first `limit` of them,
        as many as fit in `most` bytes. Those of the run's `project`, by id, come first, each marked, but for an outside client,
        which is told of no project."""
        ours = set(project) if profile != shared.OUTSIDE else set()
        query = targets.words(args.get('query'))
        seen = shared.collections(self.app, self.settings, profile)
        rows = sorted((row for row in seen if targets.holds(row['name'], query)), key=lambda row: row['id'] not in ours)
        collections = [{'name': row['name'], 'id': row['id'], 'documents': row['documents'],
                        'ready': bool(row['documents']) and row['ready'] == row['documents'],
                        **({'project': True} if row['id'] in ours else {})} for row in rows]
        count = len(collections)
        top = min(count, args.get('limit') or count)

        def made(listed: int) -> dict:
            return {'kind': 'collections', 'count': count, 'listed': listed, 'collections': collections[:listed]}
        listed = max(0, _most(made, top, most))
        where = f' whose name holds {_joined(query)}' if query else ''
        if not count:
            summary = f'No collection{where} was found.' if query else 'The library has no collections.'
            if not seen and profile == shared.OUTSIDE:
                summary = f'{summary} {OUTSIDE_COLLECTIONS}' if query else shared.NONE_SHARED
        elif listed == count:
            summary = f'{_plural(count, "collection")}{where}.'
        else:
            more = 'more words' if query else 'a word'
            summary = f'{listed} of {count} collections{where} are listed' + \
                (f'. A larger limit lists more; to find others, give query with {more} of the name.' if listed == top
                 else f'. To find others, give query with {more} of the name.')
        marked = sum(row['id'] in ours for row in rows[:listed])
        if marked:
            summary += (' The first, marked project, is' if marked == 1 else f' The first {marked}, marked project, are') + \
                ' of the project this session is of.'
        return ToolResult(structured=made(listed), summary=summary)


def _narrower(args: dict) -> str:
    """How a `list_models` call that named `args` lists fewer models, in words that follow "To ..."."""
    more = 'more words' if targets.words(args.get('query')) else 'a word'
    if args.get('host') is not None:
        return f'give query with {more} of the name'
    return f'give host, or query with {more} of the name, or both'


def _listed(kind: str, groups: list, limit: Optional[int], where: str, narrower: str, unavailable: list,
            most: int) -> tuple:
    """`list_models`'s structured answer and summary, of `groups` (each host's part, `{host, hostId, paid}`, and its
    models that met the call, in order): the first `limit` of them, as many as fit; where no `limit` was given and
    they do not fit, each host's count and its models bound to roles, as many of those as fit, then as many hosts as
    fit. `where` says how the call narrowed the list (" on OpenAI whose name holds luna"), `narrower` how to narrow it
    more; `unavailable` are the hosts that did not answer; `most` the bytes the answer may hold (`list_bytes`)."""
    count = sum(len(models) for _host, models in groups)
    every = [(number, model) for number, (_host, models) in enumerate(groups) for model in models]

    def made(picked: list, hosts: Optional[int] = None) -> dict:
        """The answer of the models `picked`, under the hosts that have one of them; with `hosts`, under the first
        `hosts` hosts, each whether it has one or not."""
        shown: dict = {}
        for number, model in picked:
            shown.setdefault(number, []).append(model)
        numbers = range(hosts) if hosts is not None else sorted(shown)
        answer = {'kind': kind, 'count': count, 'listed': len(picked),
                  'hosts': [dict(groups[number][0], count=len(groups[number][1]), models=shown.get(number, []))
                            for number in numbers]}
        if unavailable:
            answer['unavailable'] = list(unavailable)
        return answer
    top = min(count, limit or count)
    listed = _most(lambda many: made(every[:many]), top, most)
    if listed == top or (limit is not None and listed > 0):
        if not count:
            return made([]), f'No allowed {kind} models{where} were found.'
        if listed == count:
            return made(every), f'{_plural(count, kind + " model")}{where} may be used.'
        return made(every[:listed]), f'{listed} of {count} {kind} models{where} are listed' + \
            (f'. A larger limit lists more; to find others, {narrower}.' if listed == top else
             f', as many as fit at once. To find others, {narrower}.')
    bound = [(number, model) for number, model in every if model['roles']]
    hosts = len(groups)
    shown = _most(lambda many: made(bound[:many], hosts), len(bound), most)
    if shown < 0:
        shown, hosts = 0, max(0, _most(lambda many: made([], many), hosts, most))
    head = f'{count} {kind} models{where} may be used' + ('' if where.startswith(' on ') else
                                                          f', on {_plural(len(groups), "host")}')
    if len(groups) == 1:
        counts = 'The host\'s count is given'
    elif hosts == len(groups):
        counts = 'Each host\'s count is given'
    else:
        counts = f'The counts of {hosts} of {len(groups)} hosts are given'
    if bound:
        counts += ', and the models bound to roles' if shown == len(bound) else \
            f', and {shown} of the {len(bound)} models bound to roles'
    return made(bound[:shown], hosts), f'{head}: too many to list at once. {counts}. To list a part, {narrower}; ' \
                                       'limit lists the first of them.'


class ViewImage(Tool):
    """Gives the model that calls it an image artifact of the session to look at; stores nothing."""
    name = 'view_image'
    description = ('Look at an image of this session, such as one generate_image made: pass it as '
                   '{"image": {"ref": "image#2"}}, and the image comes with the result.')
    input_schema = {'type': 'object', 'properties': {'image': REF}, 'required': ['image'],
                    'additionalProperties': False}
    kind = 'image'
    read_only = True  # its risk is `read` for every call

    def __init__(self):
        self.title = _('View Image')

    def risk(self, args, ctx):
        return READ

    def run(self, args, ctx: ToolContext, cancel) -> ToolResult:
        value = args['image']
        handle = value.get('ref', '')
        media = str(value.get('mediaType') or '').split(';')[0].strip().lower()
        if 'artifactId' not in value or ctx.read_artifact is None:
            return ToolResult(error=f'The image {handle} is not an artifact of this session.')
        if not media.startswith('image/'):
            return ToolResult(error=f'{handle} is {media or "not an image"}, not an image, so it cannot be viewed.')
        caller = ctx.caller
        if caller is not None and caller.sees_images is False:
            return ToolResult(error=f'The model {caller.model} cannot see images, so it cannot view {handle}.')
        try:
            data, stored = ctx.read_artifact(value['artifactId'])
        except KeyError:
            return ToolResult(error=f'The image {handle} cannot be read.')
        if not data:
            return ToolResult(error=f'The image {handle} is empty.')
        mime = str(stored or media).split(';')[0].strip().lower()
        return ToolResult(artifact=handle,
                          content=[{'type': 'image', 'data': base64.b64encode(data).decode('ascii'), 'mimeType': mime}],
                          summary=f'{handle}: a {mime} image of {len(data)} bytes.')


# The most characters of `read_result`'s path; the most of them a page's head and note show (cut with `…`), so that
# they stay small whatever the path; the fewest bytes of a page's text, so that a page always goes on (room for a
# character of four bytes many times over), which a measure of 1 KiB, its head and note taken, always leaves; and the
# most bytes of a stored result it pages (`READ_MOST`): one larger is not read whole for a page.
PATH_CHARACTERS = 200
PATH_SHOWN = 60
PAGE_LEAST = 64
READ_MOST = 16 * 1024 * 1024
# The text of the last stored value `read_result` read, by (its artifact's id, the path): the pages of one result
# read, decode and parse it once. One entry; an artifact is never changed once stored.
_last_read: dict = {}
_last_lock = threading.Lock()
# The sections of that text (`plan_sections.Sections`), once they were looked for, by the same; and the longest text, in bytes, they are looked for in:
# where they are asked for, and where the first page says by itself how many there are. One that is nothing but headings takes up to seven seconds, and two.
_last_sections: dict = {}
SECTIONS_MOST = 1024 * 1024
UNASKED_MOST = 256 * 1024


class ReadResult(Tool):
    """Gives the model that calls it a page of a result stored under a handle of the session, or of one part of a
    stored JSON by a path (WP-277); stores nothing. A page is held to what a model reads of a result
    (`types.result_bytes`), counted in characters from `offset`, and ends at a line break in its last fifth where it
    can.

    Of a text with headings it gives one section too, by its heading (`section`, `tools.section_names`), in pages where it is long, and the
    list of them (`sections`; of the smaller ones in one, with `section`), which goes on from the sections that begin at `offset`. An offset is a
    character of the whole text in each (WP-477).

    `held`, which an agent's loop gives its own (`agent.loop`), says what a handle holds of that agent's plan, `{plan, version}`, or None: a page of it
    says in its facts what it gave (`types.PLAN_GIVEN`), by which the agent counts as having seen that."""
    name = READ_RESULT
    description = ('Read a result stored under a handle (text#n, passages#n, decision#n), a page at a time: offset is '
                   'the character to begin at, and a page that does not reach the end says the offset to go on from. '
                   'path reaches one part of a stored JSON, such as hits[3] or hits[3].text. An image is looked at '
                   'with view_image. {{text#n}} still puts a stored result into another call\'s text.')
    input_schema = {
        'type': 'object',
        'properties': {
            'result': dict(REF, description='The stored result, as {"ref": "text#3"}.'),
            'path': {'type': 'string', 'minLength': 1, 'maxLength': PATH_CHARACTERS,
                     'description': 'A path into a stored JSON, such as hits[3] or hits[3].text.'},
            'section': {'type': 'string', 'description': 'Read one section of a text, by its heading.'},
            'sections': {'type': 'boolean', 'description': 'List the sections instead.'},
            'offset': {'type': 'integer', 'minimum': 0, 'default': 0,
                       'description': 'The character to begin at, counting from 0.'},
            'limit': {'type': 'integer', 'minimum': 1, 'description': 'The most characters to give.'},
        },
        'required': ['result'],
        'additionalProperties': False,
    }
    read_only = True  # its risk is `read` for every call

    def __init__(self, held: Optional[Callable[[str], Optional[dict]]] = None):
        self.title = _('Read Stored Result')
        self._held = held

    def risk(self, args, ctx):
        return READ

    def run(self, args, ctx: ToolContext, cancel) -> ToolResult:
        value = args['result']
        handle = str(value.get('ref', ''))
        media = str(value.get('mediaType') or '').split(';')[0].strip().lower()
        if 'artifactId' not in value or ctx.read_artifact is None:
            return ToolResult(error=f'There is no stored result {handle} in this session.')
        if media.startswith('image/'):
            return ToolResult(error=f'{handle} is an image ({media}), not text: look at it with view_image '
                                    f'{{"image": {{"ref": "{handle}"}}}}.')
        size = value.get('size') if isinstance(value.get('size'), int) else 0
        if not media.startswith('text/') and media != 'application/json':
            return ToolResult(error=f'{handle} is {media or "of no stated type"}, {_plural(size, "byte")}, not text, so '
                                    'read_result does not read it.')
        if size > READ_MOST:
            put = (f'{{{{{handle}.path}}}} puts one part of it into a later call\'s text, such as '
                   f'{{{{{handle}.hits[3].text}}}}' if media == 'application/json' else
                   f'{{{{{handle}}}}} puts it into a later call\'s text')
            return ToolResult(error=f'{handle} is {_plural(size, "byte")}, more than the {READ_MOST} bytes '
                                    f'read_result pages, so it is not read here; {put}.')
        of_skill = value.get('mediaType') == SKILL_MEDIA
        if of_skill:
            from ..skills import fence  # here: no other result needs it
        path = args.get('path')
        key = (value['artifactId'], path)
        with _last_lock:
            text = _last_read.get(key)
        if text is None:
            try:
                data, _stored = ctx.read_artifact(value['artifactId'])
            except (KeyError, OSError, ValueError):
                return ToolResult(error=f'The stored result {handle} could not be read.')
            stored = found_handles.Artifact(handle, value['artifactId'], media, len(data), lambda: data)
            try:
                if path is not None:
                    text = _as_text(found_handles.value_at(stored, path))
                elif media == 'application/json':
                    text = _as_text(json.loads(data.decode('utf-8')))
                else:
                    text = data.decode('utf-8', 'replace')
            except found_handles.HandleError as exc:
                return ToolResult(error=str(exc))
            except (UnicodeDecodeError, ValueError, RecursionError):
                return ToolResult(error=f'The stored result {handle} cannot be read: it is not the JSON it says it '
                                        'is.')
            text = text.encode('utf-8', 'replace').decode('utf-8')
            if of_skill:
                text = fence.given(text)
            with _last_lock:
                _last_read.clear()
                _last_sections.clear()
                _last_read[key] = text
        name, offset, limit, most = _shown_name(handle, path), args.get('offset', 0), args.get('limit'), result_bytes(ctx)
        fenced = f'file {handle}' if of_skill else None
        named = (args.get('section') or '').strip()
        held = self._held(handle) if self._held is not None and path is None else None
        if not named and not args.get('sections'):
            return _page_of(name, text, offset, limit, most, fenced, held=held, headings=lambda: _headings(key, text))
        from .section_names import Refused, TextOutline  # here: no window that loads this module needs them
        sections = _sections_of(key, text)
        if sections is None:
            return ToolResult(error=f'{name} is more than {SECTIONS_MOST} bytes long, so read_result does not look for its sections: read it by offset.')
        if not any(section.level for section in sections.all):
            return ToolResult(error=f'{name} has no headings, so it has no sections: read it by offset.')
        outline = TextOutline(sections, name, _reading(handle, path, sections=True), most)
        try:
            index = outline.found(named) if named else None
        except Refused as exc:
            return ToolResult(error=str(exc))
        if args.get('sections'):
            return _sections_listed(outline, index if named else -1, offset, lambda **more: _reading(handle, path, **more))
        start, end = outline.opening if index is None else (sections.all[index].start, sections.all[index].end)
        ref = '#' if index is None else outline.ref(index)
        call = functools.partial(_reading, handle, path, section=ref) if held is not None else None
        return _page_of(name, text, offset, limit, most, fenced, _Part(start, end, ref, call), held)


def _shown_name(handle: str, path: Optional[str]) -> str:
    """A stored result as a page's head and note name it: its handle, and its path, at most `PATH_SHOWN` characters
    of it, cut with `…`."""
    if path is None:
        return handle
    shown = path.strip().lstrip('.')
    return f'{handle} {shown[:PATH_SHOWN - 1] + "…" if len(shown) > PATH_SHOWN else shown}'


def _as_text(value: Any) -> str:
    """A stored value as `read_result` reads it: a string as it is, anything else as JSON a page of which reads."""
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=1)


def page_cut(piece: str, left: int, room: int) -> str:
    """What a page gives of `piece`, the start of a text's `left` characters still to give: at most `room` bytes of it as
    UTF-8, never cut inside a character, ended at a line break in its last fifth where the text goes on. The one rule of
    `read_result`'s pages and `read_document`'s."""
    raw = piece.encode('utf-8')
    if len(raw) > room:
        piece = raw[:room].decode('utf-8', 'ignore')
    if len(piece) < left:
        line = piece.rfind('\n', len(piece) * 4 // 5)
        if line >= 0:
            piece = piece[:line + 1]
    return piece


def _sections_of(key: tuple, text: str, most: Optional[int] = None) -> Any:
    """The sections (`plan_sections.Sections`) of the text `_last_read` keeps under `key`, looked for once; None for one of more than `most` bytes
    (`SECTIONS_MOST` for None)."""
    most = SECTIONS_MOST if most is None else most
    if len(text) > most or len(text.encode('utf-8')) > most:
        return None
    with _last_lock:
        found = _last_sections.get(key)
    if found is None:
        from ..plan_sections import Sections  # here: as in `ReadResult.run`
        found = Sections(text)
        with _last_lock:
            if _last_read.get(key) is text:
                _last_sections[key] = found
    return found


def _size(text: str) -> int:
    return len(text.encode('utf-8', 'replace'))


def _headings(key: tuple, text: str) -> int:
    """How many headings a text has, none for one too long to look though nobody asked (`UNASKED_MOST`)."""
    sections = _sections_of(key, text, UNASKED_MOST)
    return sum(1 for section in sections.all if section.level) if sections is not None else 0


def _reading(handle: str, path: Optional[str], **more: Any) -> str:
    """The call that reads a stored result, or the part of it at `path`, with `more`, written out; where the path is long, what to add to the call."""
    if path is not None and len(path.encode('utf-8')) > PATH_SHOWN:
        return f'{READ_RESULT} again with {json.dumps(more, ensure_ascii=False)}'
    return f'{READ_RESULT} {json.dumps({"result": {"ref": handle}, **({"path": path} if path is not None else {}), **more}, ensure_ascii=False)}'


def _sections_listed(outline: Any, parent: Optional[int], at: int, call: Callable[..., str]) -> ToolResult:
    """The list of a text's sections by its `section_names.TextOutline`, or of those in the section `parent` (-1 for the text, None for its opening), from those that begin at the character `at` on, in at most what
    the model reads of a result; `call` writes out the call that reads the text with other arguments."""
    name = outline.subject
    within: dict = {}
    if parent != -1:
        within = {'section': '#' if parent is None else outline.ref(parent)}
        if parent is None or outline.inside(parent) == parent + 1:
            return ToolResult(error=f'There is no smaller section in that one of {name}. To read it: {call(**within)}')
    head = (f'{name} — {"its sections" if not within else "the smaller sections in that one"}, each with about how long it is with all that is in it. '
            f'To read one: {call(section="…")}')

    def goes_on(to: int) -> str:
        return f'[More follow: {call(**within, sections=True, offset=to)}]'
    room = outline.most - _size(head) - 1
    top = parent if within else None
    lines, to = outline.listed(top, at, room)
    if to is not None:
        lines, to = outline.listed(top, at, room - _size(goes_on(len(outline.sections.text))) - 1)
    if not lines:
        return ToolResult(error=f'No section of {name} begins at the character {at} or after it.')
    return ToolResult(summary='\n'.join([head, *lines, *([goes_on(to)] if to is not None else [])]))


class _Part(NamedTuple):
    """A section a call reads: where it is in the text, how a call names it, and, of one of the agent's own plan, what writes out the call that reads it with other arguments."""
    start: int
    end: int
    ref: str
    call: Optional[Callable[..., str]]


def _page_of(name: str, text: str, offset: int, limit: Optional[int], most: int, fenced: Optional[str] = None,
             part: Optional[_Part] = None, held: Optional[dict] = None, headings: Callable[[], int] = lambda: 0) -> ToolResult:
    """A page of `text`, stored as `name`, from the character `offset`: at most `limit` characters, and with its head
    and its note at most `most` bytes as UTF-8, never cut inside a character, ended at a line break in its last fifth
    where the text goes on. `fenced`, given for a skill's file, names the fence it stands in (`_skill_piece`). With `part` a page of
    that section alone, from its beginning or from an offset in it. `held` says which version of the agent's plan the text is, whose page says what it
    gave; `headings` how many headings the text has, asked on its first page where it goes on past that."""
    total = len(text)
    if not total and not offset:
        return ToolResult(summary=f'{name} is empty: it holds no characters.')
    start, last = (0, total) if part is None else (part.start, part.end)
    if part is not None and offset and not start <= offset < last:
        return ToolResult(error=f'That section of {name} goes from the character {start} to {last}; offset {offset} is outside it.')
    if offset >= total:
        return ToolResult(error=f'{name} has {_plural(total, "character")}; offset {offset} is past its end.')
    offset = max(offset, start)
    of = '' if part is None else ', all of the section asked for' if offset == start else ', of the section asked for'

    def goes_on(end: int) -> str:
        if part is None:
            return f'[More follows: read_result again with offset {end} to go on.]'
        if part.call is None:
            return f'[More of the section follows: read_result again with section "{part.ref}" and offset {end} to go on.]'
        return (f'[That is not all of the section: ~{(_size(text[end:last]) + 3) // 4:,} tokens more follow. Before you go on, read them: '
                f'{part.call(offset=end)}]')
    done = f'[That is the end of {name if part is None else "the section"}.]'
    give = _piece if fenced is None else _skill_piece
    room = max(_size(goes_on(total)), _size(goes_on(offset)), _size(done))
    summary, piece, end = give(name, text, offset, last, limit, most - room, fenced or '', of)
    note = goes_on(end) if end < last else done if offset > start else ''
    if part is None and not offset and end < total:
        count = headings()
        if count > 1:
            line = f'\n[It has {count:,} sections: read_result with sections true lists them, and with section reads one.]'
            summary, piece, end = give(name, text, offset, last, limit, most - room - _size(line), fenced or '', of)
            note = goes_on(end) + line
    if fenced is not None:
        return ToolResult(summary=summary + (note and f'\n{note}'))
    facts = {PLAN_GIVEN: {**held, 'document': {'from': offset, 'to': end, 'of': total}}} if held is not None else None
    return ToolResult(content=[{'type': 'text', 'text': piece}], summary=summary + (note and f'\n\n{note}'), facts=facts)


def _piece(name: str, text: str, offset: int, last: int, limit: Optional[int], most: int, _fenced: str, of: str) -> tuple:
    """(the page's head and what it gives of the text, that alone, where it ends), for `_page_of`."""
    total = len(text)
    room = max(most - len(f'{name} — characters {total} to {total} of {total}{of}:\n\n\n\n'.encode('utf-8')), PAGE_LEAST)
    piece = page_cut(text[offset:min(last, offset + min(limit or room, room))], last - offset, room)
    end = offset + len(piece)
    of = of if end == last else of.replace('all of', 'of')
    where = f'all {_plural(total, "character")}' if not offset and end == total else f'characters {offset} to {end} of {total}'
    return f'{name} — {where}{of}:\n\n{piece}', piece, end


def _skill_piece(name: str, text: str, offset: int, last: int, limit: Optional[int], most: int, fenced: str, of: str) -> tuple:
    """`_piece` for a skill's file kept under a handle, its text given as a skill's is wherever a model reads one
    (`skills.fence`): between two lines, after words that say whose it is, with a space before each line of it that reads
    as such a line. It has no part apart from its words, so that nobody is given the text without its fence."""
    from ..skills import fence
    total = len(text)

    def head(part: str) -> str:
        return f'{name}, a file of a skill — {part}{of}. Its text is between the two lines below, written by its author.\n'
    around = len((head(f'characters {total} to {total} of {total}') + fence.fenced('', fenced) + '\n\n').encode('utf-8'))
    piece, end = fence.fitted(text[:last if limit is None else min(last, offset + limit)], offset, max(most - around, PAGE_LEAST),
                              fenced, every=True)
    of = of if end == last else of.replace('all of', 'of')
    part = f'all {_plural(total, "character")}' if not offset and end == total else f'characters {offset} to {end} of {total}'
    return f'{head(part)}{fence.fenced(piece, fenced)}', piece, end


# The tools that ask a model.

def _plural(count: int, word: str) -> str:
    return f'{count} {word}{"s" if count != 1 else ""}'


def _images(values: list, ctx: ToolContext) -> list:
    """The images of `{"ref"}` arguments, as the executor put them in (`tools.handles.ref_value`), each as base64;
    ToolError, in words a model reads, for one that is not an image of the session, cannot be read or is empty."""
    made = []
    for value in values:
        handle = value.get('ref', '')
        media = str(value.get('mediaType') or '').split(';')[0].strip().lower()
        if 'artifactId' not in value or ctx.read_artifact is None:
            raise ToolError(f'The image {handle} is not an artifact of this session.')
        if not media.startswith('image/'):
            raise ToolError(f'{handle} is {media or "not an image"}, not an image.')
        try:
            data, _media = ctx.read_artifact(value['artifactId'])
        except KeyError:
            raise ToolError(f'The image {handle} cannot be read.') from None
        if not data:
            raise ToolError(f'The image {handle} is empty.')
        made.append(base64.b64encode(data).decode('ascii'))
    return made


def _no_host(missing: targets.NoTarget, usable: list) -> str:
    """Why a call's host is none (`targets.TWO_HOSTS`, `targets.UNKNOWN_HOST`), in words a model reads: `usable` are
    the hosts the run may use (`_usable`), named for a host that is not one."""
    if missing.reason == targets.TWO_HOSTS:
        return f'More than one host is named {missing.named}. Name one by its id: ' \
               f'{", ".join(host["id"] for host in missing.found)}.'
    return f'There is no host named {missing.named}. The hosts this run may use are: {_names(usable)}.'


def _usable(settings, hosts: list, ctx: ToolContext) -> list:
    """The hosts with a model this run may use, as far as the allowed list says without asking a host: every host
    where it allows any, a host it names with any of its models, and a host it names with a model only when the run
    may use that model. None without a profile: a host the run may not use is never named."""
    if ctx.profile is None or ctx.is_allowed is None:
        return []
    hosts = [host for host in hosts if host.get('provider') != 'chatgpt']
    rows = settings.allowed_models(ctx.profile)
    if any(row['host_id'] is None for row in rows):
        return hosts
    ids = {row['host_id'] for row in rows if row['model'] is None or ctx.is_allowed(row['host_id'], row['model'])}
    return [host for host in hosts if host['id'] in ids]


def _answer(answer) -> dict:
    """A decision's answer to one question (`decision.Answer`) as `structured.answers` holds it: its `type` (the
    question's, or `refusal`, `missing`, `invalid`), and what it has of `answer` (the probability of yes, the choice
    or the score), `confidence`, `probabilities`, `legend`, `box`, `note`, and `extra` (what the host added)."""
    made: dict = {'type': answer.type}
    for key, value in (('answer', answer.value), ('confidence', answer.confidence),
                       ('probabilities', answer.probabilities), ('legend', answer.legend), ('box', answer.box),
                       ('note', answer.note), ('extra', answer.extra)):
        if value not in (None, '', {}):
            made[key] = value
    return _plain(made)


def _named_of(ctx: Optional[ToolContext]) -> Optional[str]:
    """The name the call gave its model where the model asked is another (`Risk.named`), else None."""
    return ctx.risk.named if ctx is not None and ctx.risk is not None else None


def _who(model: str, host_name: Optional[str], named: Optional[str] = None) -> str:
    """`model on host`, the model a call asks, with the name the call gave where it was another (`named`): the words
    every error of a tool that asks a model names it by. The model alone where the host is not known."""
    return model + (f' on {host_name}' if host_name else '') + (f' (you named {named})' if named else '')


def _asked(model: str, host_name: str, ctx: Optional[ToolContext]) -> str:
    """`_who`, the name given read from the call's checked risk."""
    return _who(model, host_name, _named_of(ctx))


def _with_named(ctx: Optional[ToolContext]) -> str:
    """The parenthesis a summary puts after its verb where the call named its model otherwise (`Risk.named`)."""
    named = _named_of(ctx)
    return f' (you named {named})' if named else ''


def cannot_send(reason: str, model: str, host_name: Optional[str], role: Optional[str] = None,
                named: Optional[str] = None) -> str:
    """Why `model` on `host_name` cannot be asked as a request stands (`chat_run.CannotSend.reason`), in words a model
    reads, whatever the person's language: `role` is the role the call named, where it named one; `named` the name it
    gave, where the model asked is another. A host not known (None) is not named."""
    from .. import chat_run  # late: chat_run imports this module
    who = _who(model, host_name, named)
    if reason == chat_run.GONE:
        if role is not None:
            return f'The role {role} is bound to {_who(model, host_name)}, which its host no longer lists. Name ' \
                   'another model, or tell the user.'
        return f'{who} is no longer listed by its host, so it cannot be asked.'
    if reason == chat_run.UNLOADING:
        return f'{who} is being unloaded, so it cannot be asked now. Try again shortly.'
    if reason == chat_run.LOADING:
        return f'{who} is being loaded, so it cannot be asked now. Try again shortly.'
    if reason == chat_run.NO_HOST:
        return f'The host of {model} is not configured, so it cannot be asked.'
    if reason == chat_run.NO_MODEL:
        return 'No model was named, so none was asked.'
    if reason == chat_run.NO_VISION:
        return f'{who} cannot see images, so it cannot be sent them.'
    if reason == chat_run.NO_DOCUMENTS:
        return f'{who} cannot read PDF documents, so it cannot be sent them.'
    if reason == chat_run.NOT_AGREED:
        return (f'{who} is on a host that was changed since the user chose it, and the user has not agreed to it, so it '
                'was not asked. Tell the user, who is asked with the next message.')
    return f'{who} cannot be asked.'


# How long a tool that asks a model waits for the host's list of models, to look for a name it does not hold
# (`_AsksAModel.before_check`); past it, the name is taken as given.
NAME_SECONDS = 10.0
# How many calls' askings of a host for a name are remembered (`_lists`), the oldest forgotten first.
NAME_CALLS = 256
# The catalogue's list a name is looked for in, by the kind of model, and the request that asks the host for it.
NAME_LISTS = {'chat': ('models', 'request_models'), 'image': ('image_models', 'request_image_models')}
# What a host gave a call that named a model it did not hold, by (run id, call id): the names, or None where the asking
# failed or did not come in time. Kept for the process, not by a tool, since a tool may be made again each stretch
# (`spawn_agent`'s); bounded by `NAME_CALLS`.
_lists: collections.OrderedDict = collections.OrderedDict()
_lists_lock = threading.Lock()
# The mark in `ToolContext.shared` of a call whose host was asked in this round (`before_check`), by its key; and of
# what a host gave the round, by (`NAMES`, host id, list), so that the calls of one reply ask a host once.
ASKED, NAMES = 'tureen.named.asked', 'tureen.named.names'


def _remembered(key: tuple) -> tuple:
    """(whether the host was asked for the call of `key`, what it gave)."""
    with _lists_lock:
        return key in _lists, _lists.get(key)


def _remember(key: tuple, names: Optional[list]) -> None:
    with _lists_lock:
        _lists[key] = names
        _lists.move_to_end(key)
        while len(_lists) > NAME_CALLS:
            _lists.popitem(last=False)


class _AsksAModel(Tool):
    """A tool that asks another model: its target worked out in `risk`, the host and model checked used in `run`.
    A subclass sets `role` (its natural role) and `model_kind` (the kind of role and model: chat, decision, image), and
    `near_names` where a model the call names that its host does not list is looked for among its near names
    (`before_check`, `near_name`, WP-276)."""
    role = ''
    model_kind = ''
    near_names = False

    def __init__(self, app, settings):
        self.app, self.settings = app, settings

    def risk(self, args, ctx):
        host_id, model, named = self.target(args, ctx)
        return Risk(PAID if self.settings.is_paid(host_id) else READ, host_id=host_id, model=model, named=named)

    def target(self, args: dict, ctx: ToolContext) -> tuple:
        """(host id, model, the name the call gave or None) the call names: its `model` when given, else its role's
        binding for the run (`tools.target`). A model the call names that its host does not list is looked for among
        its near names, where the tool takes them (`near_name`): the name given is the third, where the model found
        is another. ToolError, in words a model reads, when there is none."""
        try:
            host_id, model = targets.target(args, self.model_kind, self.role, self.app.storage.get_all_hosts,
                                            self.settings, ctx.resolve_role or (lambda _name: None))
        except targets.NoTarget as missing:
            if missing.reason == targets.UNBOUND:
                raise RoleUnbound(self._missing(missing, ctx), missing.named, self.model_kind) from None
            raise ToolError(self._missing(missing, ctx)) from None
        host = self.app.storage.get_host(host_id)
        if host and (host.get('provider') == 'chatgpt' or ctx.plan_access and host_id in ctx.plan_access.hosts):
            if (ctx.profile == 'mcp' or self.model_kind != 'chat' or not ctx.plan_access
                    or not ctx.plan_access.may_ask(host_id)):
                raise ToolError('This run may not use that model.')
            return host_id, model, None
        if args.get('model') is None or not self.near_names:
            return host_id, model, None
        found = self.near_name(host_id, model, ctx)
        return host_id, found, (model if found != model else None)

    def _listing(self, host_id: str) -> Optional[tuple]:
        """(host record, connection, the catalogue's list, the catalogue's request for it) of the host `host_id`;
        None for a host there is not, or an address that is not one."""
        host = self.app.storage.get_host(host_id)
        if host is None or host.get('provider') == 'chatgpt':
            return None
        kind, method = NAME_LISTS[self.model_kind]
        try:
            connection = self.app.connection(host)
        except Exception:  # an address that is not one: the request to it says so
            return None
        return host, connection, kind, getattr(self.app.services.catalog, method)

    def before_check(self, args, ctx, cancel) -> None:
        """Out of the lock the run's agents share, before the call is checked: where the call names a model the
        catalogue's held list does not have (or no list is held), the host is asked for its list (again), once for
        the call and once for a reply's calls of one host (`ctx.shared`), waited on at most `NAME_SECONDS` or until
        the run's stop (`cancel`); what it gave is remembered by the run and the call's id for `risk` (`near_name`)."""
        named = args.get('model')
        if not self.near_names or not isinstance(named, dict) or not ctx.run_id or not ctx.call_id:
            return
        key = (ctx.run_id, ctx.call_id)
        if _remembered(key)[0]:
            return
        try:
            host_id = targets.host_id(self.app.storage.get_all_hosts(), self.settings.host_by_short_name,
                                      named['host'])
        except targets.NoTarget:
            return  # `risk` says so
        if ctx.plan_access and host_id in ctx.plan_access.hosts:
            return
        host = self.app.storage.get_host(host_id) if ctx.led is not None else None
        if host is not None and ctx.led is not None and ctx.led(host, named['name']) is not None:
            return  # its project's default did not mean it: `checked` says so, and the host is asked nothing
        found = self._listing(host_id)
        if found is None:
            return
        _host, connection, kind, request = found
        held = self.app.services.catalog.cached_list(connection, kind)
        if held is not None and named['name'] in held:
            return
        shared = ctx.shared if ctx.shared is not None else {}
        round_key = (NAMES, host_id, kind)
        if round_key not in shared:
            shared[round_key] = self._list(request, connection, held is not None, cancel)
        _remember(key, shared[round_key])
        shared[(ASKED, key)] = True

    def near_name(self, host_id: str, given: str, ctx: ToolContext) -> str:
        """The model of the host `host_id` that a call naming `given` asks: `given` where its host lists it, or where
        its list cannot be had; else the one name of its list that equals `given` with case set aside (allowed or
        not: the policy says), else its one near name (`targets.near`) among the models the run may use. ToolError, in
        words a model reads, for several, or none.

        The list: where the host was asked for the call in this round (`before_check`), what it gave, and the name as
        given where it gave nothing; else the catalogue's held list, else what the host gave the call before, else
        the name as given. A check the executor makes (one with a call's id) never waits on a host; one with none (a
        test, a preview) asks the host once itself."""
        found = self._listing(host_id)
        if found is None:
            return given  # the run says the host is gone, or the address is not one
        host, connection, kind, request = found
        held = self.app.services.catalog.cached_list(connection, kind)
        if held is not None and given in held:
            return given
        if not ctx.run_id or not ctx.call_id:
            names = self._list(request, connection, held is not None, None)
        else:
            key = (ctx.run_id, ctx.call_id)
            _asked_before, gave = _remembered(key)
            if ctx.shared is not None and ctx.shared.get((ASKED, key)):
                names = gave
            else:
                names = held if held is not None else gave
        if names is None or given in names:
            return given
        folded = given.casefold()
        same = [name for name in dict.fromkeys(names) if name.casefold() == folded]
        usable = [name for name in names if ctx.is_allowed is None or ctx.is_allowed(host_id, name)]
        found_names = same or targets.near(given, usable)
        if len(found_names) == 1:
            return found_names[0]
        said = f'{host["name"]} lists no model named {given}.'
        if not found_names:
            raise ToolError(f'{said} list_models with host and query finds its names.')
        shown = found_names[:NAMED] + ([f'{len(found_names) - NAMED} more'] if len(found_names) > NAMED else [])
        word = 'that word' if len(targets.words(given)) == 1 else 'those words'
        raise ToolError(f'{said} Its models with {word} are {_joined(shown)}. Name one.')

    @staticmethod
    def _list(request: Callable, connection, refresh: bool, cancel) -> Optional[list]:
        """The names of the host's list, asked of it (again, with `refresh`) by the catalogue's `request`, which shares
        it; None where it fails, does not come within `NAME_SECONDS`, or the run is stopped (`cancel`)."""
        try:
            entries = request(connection, cancel, refresh).result(NAME_SECONDS)
        except Exception:  # no answer in time, the host's error, or a stop: the name is taken as given
            log.warning('The list of models of a host could not be had to look for a name', exc_info=True)
            return None
        return [entry['name'] for entry in entries if isinstance(entry, dict) and isinstance(entry.get('name'), str)]

    def _missing(self, missing: targets.NoTarget, ctx: ToolContext) -> str:
        """Why the call names no model, in words a model reads."""
        kind, named = self.model_kind, missing.named
        if missing.reason == targets.TWO_HOSTS and any(host.get('provider') == 'chatgpt' for host in missing.found):
            missing = targets.NoTarget(targets.UNKNOWN_HOST, missing.named)
        if missing.reason in (targets.TWO_HOSTS, targets.UNKNOWN_HOST):
            return _no_host(missing, _usable(self.settings, self.app.storage.get_all_hosts(), ctx))
        if missing.reason == targets.NO_ROLE:
            names = [found['name'] for found in self.settings.roles() if found['kind'] == kind]
            return f'There is no role named {named}. The {kind} roles are: {", ".join(names) or "none"}.'
        if missing.reason == targets.OTHER_KIND:
            return f'The role {named} is for {missing.role_kind} models, not {kind} models. {self.name} takes a ' \
                   f'{kind} role, such as {self.role}.'
        words = f'The role {named} is not bound to a model this run may use. Name a model instead, as ' \
                f'{{"host": host, "name": name}}; list_models with kind "{kind}" lists the models this run may use.'
        return f'{words} {OUTSIDE_MODELS}' if ctx.profile == 'mcp' else words

    def checked(self, ctx: ToolContext) -> tuple:
        """(host record, model) of the host and model the policy checked for this call; ToolError when there are
        none, the host is gone, or the model is reserved (being loaded, unloaded or deleted) and cannot be asked."""
        risk = ctx.risk
        if risk is None or risk.host_id is None or risk.model is None:
            raise ToolError('This call was not checked, so no model was asked.')
        host = self.app.storage.get_host(risk.host_id)
        if host is None:
            raise ToolError(f'The host of {risk.model} no longer exists.')
        refused = ctx.led(host, risk.model) if ctx.led is not None else None
        if refused is not None:
            if ctx.caller is None:  # the one call of a command's run: the person reads it, in the words a chat's run has
                raise ToolError(refused)
            from .. import chat_run  # late: chat_run imports this module
            raise ToolError(cannot_send(chat_run.NOT_AGREED, risk.model, host['name'], None, _named_of(ctx)))
        try:
            reserved = model_key(host, risk.model) in self.app.services.models.reserved
        except (ProviderError, ValueError):  # an address that is not one: the request to it says so
            reserved = False
        if reserved:
            raise ToolError(f'{_asked(risk.model, host["name"], ctx)} is being loaded, unloaded or deleted, so it '
                            'cannot be asked now. Try again later.')
        return host, risk.model

    def cannot(self, exc, args: dict, host: dict, model: str, ctx: ToolContext) -> ToolResult:
        """The error result for a request that cannot be sent as it stands (`chat_run.CannotSend`), in the tool's own
        English: a role's model that has gone names the role."""
        role = args.get('role', self.role) if args.get('model') is None else None
        log.warning('%s on %s cannot be asked: %s', model, host['name'], exc)
        return ToolResult(error=cannot_send(exc.reason, model, host['name'], role, _named_of(ctx)), host=host['id'],
                          model=model)

    @staticmethod
    def stopped(host, model, ctx: Optional[ToolContext] = None) -> ToolResult:
        return ToolResult(error=f'The request to {_asked(model, host["name"], ctx)} was stopped.', host=host['id'],
                          model=model)

    @staticmethod
    def failed(host, model, exc, doing='failed', ctx: Optional[ToolContext] = None) -> ToolResult:
        """The error result for a host that failed (`doing` says at what), in `host_error`'s words."""
        said = host_error(exc, f'{model} on {host["name"]}', [host.get('hostname')])
        return ToolResult(error=f'{_asked(model, host["name"], ctx)} {doing}: {said}', host=host['id'], model=model)

    @staticmethod
    def unkept(record, exc, kept=(), ctx: Optional[ToolContext] = None, **figures) -> ToolResult:
        """The error result for an answer the host `record` gave (and was paid for) that could not be stored:
        `figures` (its host and model, what it cost and used) still go with it; `kept` are the handles stored before
        the store failed."""
        model, named = figures['model'], record['name']
        log.warning('%s on %s answered, but the answer could not be stored', model, named, exc_info=exc)
        who = _asked(model, named, ctx)
        if kept:
            words = f'{who} answered, but only {", ".join(kept)} could be stored; the rest of its answer is lost.'
        else:
            words = f'{who} answered, but the answer could not be stored, so it is lost.'
        return ToolResult(error=words, artifact=kept[0] if kept else None, **figures)


class GenerateText(_AsksAModel):
    """Asks a chat model for text (`Provider.chat`, as a chat turn asks it, with no history and no tools), its reply
    stored as `text#n`. With `schema`, the schema is checked first, and the reply is checked against it and its JSON
    is the result's `structured`.

    What it cost is what its host said, else its tokens at the prices the model's details list
    (`chat_run.reply_cost`), which the run's cost budget counts; None where neither says, a cost not known. A paid
    host is asked about by its class.

    The reply so far is told to the person as it comes (`_tell`), never to the model whose call this is."""
    name = 'generate_text'
    description = ('Ask another model for text: a prompt, with an optional system prompt and images as '
                   '{"ref": "image#n"}. Name the model by role (writer by default) or as model {"host", "name"} from '
                   'list_models. With schema (a JSON Schema), the reply must be JSON that matches it, and comes back '
                   'as structured. The reply is stored as text#n: write {{text#n}} in a later call to put it into '
                   'text, or a path such as {{text#n.title}} for part of a JSON reply.')
    input_schema = GENERATE_TEXT
    kind = 'text'
    live_output = True
    role = 'writer'
    model_kind = 'chat'
    near_names = True

    def __init__(self, app, settings):
        super().__init__(app, settings)
        self.title = _('Generate Text')

    @staticmethod
    def _schema_error(schema) -> str | None:
        """Why `schema` is not a JSON Schema a reply can be checked against, in words a model reads; None if it is.
        The check is the chat's own (`structured.schema_validator`); its words are the person's, so what it found
        is taken from the error behind them."""
        from ..structured import schema_validator
        try:
            schema_validator(schema)
        except ValueError as exc:
            message, ref = getattr(exc.__cause__, 'message', None), getattr(exc.__cause__, 'ref', None)
            if message:
                return f'The schema is not a valid JSON Schema: {message}'
            if ref:
                return f'The schema refers to {ref}, which it does not hold; give a self-contained schema.'
            return 'The schema is not a JSON Schema this app can check a reply against.'
        return None

    @staticmethod
    def _tell(ctx: ToolContext, text: str, thought: bool, last: bool = False) -> None:
        """Tell the run the reply so far (`ToolContext.progress`), thinned and cut there; before it has any text, that the
        model reasons, and never a word of the reasoning. `last`: the reply has ended, however it did."""
        if ctx.progress is None:
            return
        if text and not text.isspace():
            ctx.progress({'progress': len(text), 'output': text, 'thinking': False, 'last': last})
        elif thought and not last:
            ctx.progress({'progress': 0, 'thinking': True})

    def run(self, args, ctx: ToolContext, cancel) -> ToolResult:
        from .. import chat_run  # late: chat_run imports this module
        from ..records import METRIC_KEYS, WireOptions
        from ..structured import parse_json, validate_response
        began = time.monotonic()
        schema = args.get('schema')
        try:
            wrong = self._schema_error(schema) if schema is not None else None
            if wrong is not None:
                raise ToolError(wrong)
            host, model = self.checked(ctx)
            images = _images(args.get('images', []), ctx)
        except ToolError as exc:
            return ToolResult(error=str(exc))
        options: dict = {}
        if 'temperature' in args:
            options['temperature'] = args['temperature']
        if 'max_tokens' in args:
            options['num_predict'] = args['max_tokens']
        wire = WireOptions(options=options, system=args.get('system'), format=copy.deepcopy(schema))
        named, host_id = host['name'], host['id']
        who, said = _asked(model, named, ctx), _with_named(ctx)
        try:
            _found, connection, sees, details = chat_run.check_target(self.app, {'hostId': host_id, 'model': model},
                                                                      wire, False, cancel, access=ctx.plan_access,
                                                                      action='tool', led=ctx.led)
        except RequestCancelled:
            return self.stopped(host, model, ctx)
        except chat_run.CannotSend as exc:
            return self.cannot(exc, args, host, model, ctx)
        except Exception as exc:
            return self.failed(host, model, exc, 'cannot be asked', ctx)
        if images and sees is False:
            return ToolResult(error=f'{who} cannot see images, so it cannot be sent '
                                    f'{_plural(len(images), "image")}.', host=host_id, model=model)
        wire, _sizes = chat_run.with_sizes(self.app, connection, model, details, wire, cancel=cancel)
        user: dict = {'role': 'user', 'content': args['prompt']}
        if images:
            user['images'] = images
        messages = ([{'role': 'system', 'content': wire.system}] if wire.system else []) + [user]
        text, thought, done = '', False, None
        try:
            if cancel is not None and cancel.is_cancelled():
                raise RequestCancelled()
            with self.app.services.models.using(connection, model):
                for chunk in connection.chat(model=model, messages=messages, cancellable=cancel, tools=None,
                                             **wire.provider_args()):
                    content, thinking, _logprobs, _calls, _carried = chat_run._piece(chunk)
                    text += content
                    thought = thought or bool(thinking)
                    self._tell(ctx, text, thought)
                    if chunk.get('done'):
                        done = chunk
                        break
                    if cancel is not None and cancel.is_cancelled():
                        raise RequestCancelled()
                else:
                    raise ProviderError('The reply ended before it was complete.')
        except RequestCancelled:
            return self.stopped(host, model, ctx)
        except Exception as exc:
            if cancel is not None and cancel.is_cancelled():
                return self.stopped(host, model, ctx)
            return self.failed(host, model, exc, ctx=ctx)
        finally:
            self._tell(ctx, text, thought, last=True)
        usage = chat_run._usage(connection.kind, model, {key: done[key] for key in METRIC_KEYS if key in done})
        cost = chat_run.reply_cost(details, usage, done, wire.fallbacks)
        figures: dict = dict(host=host_id, model=model, usage=usage, cost=cost,
                             elapsed_seconds=time.monotonic() - began)
        if not text.strip() and done.get('done_reason') == 'length':
            spent = ', having spent them on reasoning' if thought else ''
            return ToolResult(error=f'The reply of {who} was cut: it reached its token limit before it gave any '
                                    f'text{spent}. A larger max_tokens leaves it room to answer.', **figures)
        if not text.strip():
            return ToolResult(error=f'{who} gave an empty reply.', **figures)
        try:
            handle = ctx.store_artifact('text', text=text) if ctx.store_artifact is not None else None
        except Exception as exc:
            return self.unkept(host, exc, ctx=ctx, **figures)
        stored = f', stored as {handle}' if handle else ''
        answered = done.get('answered_by')
        if answered:  # another model of the host gave the reply, not the one named
            said += f' in place of {model}'
        by = answered or model
        if schema is None:
            if len(text) <= SHOWN:
                shown = text
            else:
                whole = f'the whole reply is {handle}) {how_to_read(handle, ctx, offset=SHOWN)}' if handle else \
                    'the rest is not stored)'
                shown = text[:SHOWN] + f'\n… (cut here; {whole}'
            return ToolResult(artifact=handle, content=[{'type': 'text', 'text': text}],
                              summary=f'{by} on {named} replied{said}{stored}:\n{shown}', **figures)
        checked = validate_response(text, schema, chat_run.COMPLETE)
        if checked['status'] != 'valid':
            if checked['status'] == 'invalid_json':
                wrong = 'is not JSON'
            elif checked['status'] == 'schema_mismatch':
                wrong = f'does not match the schema at {checked.get("path") or "/"}'
            else:
                wrong = 'could not be checked against the schema'
            message = str(checked.get('message') or '').rstrip('.')
            words = f'The reply of {who} {wrong}: {message}.'
            if handle:
                words += f' It is stored as {handle}.'
            return ToolResult(artifact=handle, content=[{'type': 'text', 'text': text}], error=words, **figures)
        value = parse_json(text)
        structured = value if isinstance(value, dict) else {'value': value}
        return ToolResult(artifact=handle, content=[{'type': 'text', 'text': text}], structured=_plain(structured),
                          summary=f'{by} on {named} replied{said} with JSON that matches the schema{stored}.',
                          **figures)


class Decide(_AsksAModel):
    """Asks a decision model to answer named questions about a state (`decision_run.prepare` and `send`, as the
    decision kind asks it), its answers stored as `decision#n`: `{"answers": {name: answer}, "model"}`."""
    name = 'decide'
    description = ('Ask a decision model to judge a state, with optional images as {"ref": "image#n"}, against named '
                   'questions: noul (yes or no, answered with the probability of yes), choice (one of options), '
                   'score (one of levels) or box (a region of an image); criteria says what is asked. Name the '
                   'model by role (judge by default) or as model {"host", "name"} from list_models with kind '
                   '"decision". The answers are stored as decision#n: {{decision#n.answers.<question>.answer}} puts '
                   'one into text.')
    input_schema = DECIDE
    kind = 'decision'
    role = 'judge'
    model_kind = 'decision'

    def __init__(self, app, settings):
        super().__init__(app, settings)
        self.title = _('Decide')

    def risk(self, args, ctx):
        """As any model's, and refused before anything is asked when the model is not one of its host's decision
        models, as far as the catalogue holds the host's list now (`ModelCatalog.cached_kind`; nothing is asked of
        the host, and a list that is not held, or empty, is not known): its words name the first `NAMED` of them. No
        near name is looked for (`near_names`)."""
        found = super().risk(args, ctx)
        host = self.app.storage.get_host(found.host_id)
        try:
            listed = self.app.services.catalog.cached_kind(self.app.connection(host), 'decision') if host else None
        except Exception:
            listed = None
        if listed is not None and found.model not in listed:
            named, names = host['name'], sorted(listed)
            more = f' and {len(names) - NAMED} more' if len(names) > NAMED else ''
            raise ToolError(f'{found.model} on {named} is not a decision model, so decide cannot ask it. The decision '
                            f'models of {named} are: {", ".join(names[:NAMED])}{more}.')
        return found

    def run(self, args, ctx: ToolContext, cancel) -> ToolResult:
        from .. import decision_run  # late: it imports this module's schema
        from ..records import DecisionSettings, ModelTarget
        began = time.monotonic()
        try:
            host, model = self.checked(ctx)
            images = _images(args.get('images', []), ctx)
        except ToolError as exc:
            return ToolResult(error=str(exc))
        named, host_id = host['name'], host['id']
        settings = DecisionSettings(ModelTarget(host_id, model=model),
                                    decision_run.questions_from_decide(args['questions']), 'text')
        try:
            connection = self.app.connection(host)
            entry = decision_run.model_entry(self.app, connection, model, cancel)
            if images and not connection.decision_capabilities(entry).decision_images:
                return ToolResult(error=f'{model} on {named} cannot see images, so it cannot be sent '
                                        f'{_plural(len(images), "image")}.', host=host_id, model=model)
            prepared = decision_run.prepare(self.app, host, settings, args['state'], images, entry)
        except Exception as exc:
            if cancel is not None and cancel.is_cancelled():
                return self.stopped(host, model)
            return self.failed(host, model, exc, 'cannot decide this')
        try:
            decided = decision_run.send(self.app, prepared, model, cancel)
        except RequestCancelled:
            return self.stopped(host, model)
        except Exception as exc:
            if cancel is not None and cancel.is_cancelled():
                return self.stopped(host, model)
            return self.failed(host, model, exc)
        result = decided.result
        figures: dict = dict(host=host_id, model=model, cost=result.cost, usage=decided.usage,
                             elapsed_seconds=time.monotonic() - began)
        structured = {'answers': {answer.name: _answer(answer) for answer in result.answers},
                      'model': result.model or model}
        try:
            handle = ctx.store_artifact('decision', structured=structured) if ctx.store_artifact is not None else None
        except Exception as exc:
            return self.unkept(host, exc, **figures)
        stored = f', stored as {handle}' if handle else ''
        return ToolResult(artifact=handle, structured=structured,
                          summary=f'{model} on {named} answered {_plural(len(result.answers), "question")}{stored}.',
                          **figures)


class GenerateImage(_AsksAModel):
    """Asks an image model for images (`image_run.prepare` and `send`, as the image kind asks it), each stored as
    `image#n` with its bytes; `artifact` is the first, `structured.images` every handle in order. Each image is
    typed as `image_run.read_answer` types it: as its bytes show, else as the host said, else PNG, which is how
    the image kind stores it too; anything not an image's type is refused."""
    name = 'generate_image'
    description = ('Ask an image model for images from a prompt, with optional reference images as '
                   '{"ref": "image#n"}. Name the model by role (illustrator by default) or as model {"host", "name"} '
                   'from list_models with kind "image", which lists the settings each takes. Each image is stored '
                   'as image#n: pass one on as {"ref": "image#n"}, or look at it with view_image.')
    input_schema = GENERATE_IMAGE
    kind = 'image'
    role = 'illustrator'
    model_kind = 'image'
    near_names = True

    def __init__(self, app, settings):
        super().__init__(app, settings)
        self.title = _('Generate Image')

    def run(self, args, ctx: ToolContext, cancel) -> ToolResult:
        from .. import image_run  # late: it imports this module's schema
        from ..records import ImageSettings, ModelTarget
        began = time.monotonic()
        try:
            host, model = self.checked(ctx)
            references = _images(args.get('references', []), ctx)
            if ctx.store_artifact is None:
                raise ToolError('The images could not be kept here, so none was asked for.')
        except ToolError as exc:
            return ToolResult(error=str(exc))
        named, host_id = host['name'], host['id']
        options = copy.deepcopy(args.get('options', {}))
        for name, option in image_run.NAMED.items():
            if name in args:
                if option in options:
                    return ToolResult(error=f'The setting {option} is given twice, as {name} and in options.')
                options[option] = args[name]
        try:
            image_run.check_options(options)
            connection = self.app.connection(host)
            entry = image_run.model_entry(self.app, connection, model, cancel)
            prepared = image_run.prepare(self.app, host, ImageSettings(ModelTarget(host_id, model=model), options),
                                         args['prompt'], references, entry)
        except image_run.CannotSend as exc:
            return self.cannot(exc, args, host, model, ctx)
        except Exception as exc:
            if cancel is not None and cancel.is_cancelled():
                return self.stopped(host, model, ctx)
            return self.failed(host, model, exc, 'cannot make this image', ctx)
        try:
            raw = image_run.send(self.app, prepared, model, cancel)
        except RequestCancelled:
            return self.stopped(host, model, ctx)
        except Exception as exc:
            if cancel is not None and cancel.is_cancelled():
                return self.stopped(host, model, ctx)
            return self.failed(host, model, exc, ctx=ctx)
        try:
            generated = image_run.read_answer(connection, model, raw)
        except Exception as exc:
            return self.failed(host, model, exc, 'gave an answer that cannot be read', ctx)
        result = generated.result
        figures: dict = dict(host=host_id, model=model, cost=result.cost, usage=generated.usage,
                             elapsed_seconds=time.monotonic() - began)
        said, who = f' It wrote: {result.text}' if result.text else '', _asked(model, named, ctx)
        if not result.images:
            return ToolResult(error=f'{who} answered without an image.{said}', **figures)
        if generated.error is not None or not all(str(media).startswith('image/') for _data, media in generated.images):
            return ToolResult(error=f'{who} sent an image that cannot be read, so none was kept.{said}', **figures)
        handles: list = []
        try:
            for data, media in generated.images:
                handles.append(ctx.store_artifact('image', data=data, media_type=media))
        except Exception as exc:
            return self.unkept(host, exc, handles, ctx=ctx, **figures)
        structured: dict = {'images': handles}
        if result.text:
            structured['text'] = result.text
        return ToolResult(artifact=handles[0], structured=structured,
                          summary=f'{who} made {_plural(len(handles), "image")}, stored as '
                                  f'{", ".join(handles)}. Pass one on as {{"ref": "{handles[0]}"}}.', **figures)


def tureen_tools(app) -> list:
    """Tureen's own tools over the application's context `app`, to register under `SOURCE`."""
    db = app.storage.db
    return [SearchCollection(app, db.settings), ListModels(app, db.settings), ViewImage(), ReadResult(),
            GenerateText(app, db.settings), Decide(app, db.settings), GenerateImage(app, db.settings)]


__all__ = ['DECIDE', 'GENERATE_IMAGE', 'GENERATE_TEXT', 'HOST_SECONDS', 'IMAGES', 'NAME_SECONDS', 'REF', 'SAID',
           'Decide', 'GenerateImage', 'GenerateText', 'ListModels', 'ReadResult', 'SOURCE', 'SearchCollection',
           'ViewImage',
           'cannot_send', 'host_error', 'scrubbed', 'search', 'tureen_tools']
