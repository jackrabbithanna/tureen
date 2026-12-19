"""Tureen's own tools, the registry's source `tureen`, and `search`, the one way the app searches its library.

Three look things up (`search_collection`, `list_models`, `view_image`) and are of the `read` class. Three ask
another model (`generate_text`, `decide`, `generate_image`): each resolves its `role` or its `model` to a host and a
model in `risk`, from the stores alone and with no request to any host, and is `paid` on a paid host and `read` on any
other. A model named that the run may not use is refused by the policy, before anything runs; a role with no binding
the run may use, an unknown role or host, is an error the model reads (`ToolError`). The call then runs on the host
and model the policy checked (`ToolContext.risk`), never on others worked out again, and reserves the model while it
asks it. What the model made is stored, and the result gives its handle, the host's id, the model, the tokens used
and, where the host reports it, the cost.

`tureen_tools(app)` makes the tools over the application's context (`AppContext`: its knowledge service, storage,
providers and catalog); `runtime.Runtime.start` registers them before the engine re-arms the runs that wait, so a
run that waited across a restart finds its tool. The search the app makes before a chat turn and before a
comparison goes through `search` as `search_collection` does; it stays the engine's own call there, unchecked by the
policy, since the person asked for it.

What a model reads (descriptions, errors, summaries) is English and not translated; a tool's title is. Every
check a tool can make before it calls the function the app shares with a tab (`chat_run.check_target`,
`decision_run.prepare`, `image_run.prepare` and `read_answer`, `ModelUseRegistry.using`), it makes itself, in
English: an image that is not one or is empty, a model reserved for loading or deleting, a model that cannot see
images it is sent, an answer with no image. What remains are the shared functions' own refusals of a request as it
stands (a setting the host does not take, too many questions, a model no longer listed, a reservation taken in the
moment between the tool's check and the request): those are the tab's words, in the person's language, since the
same check says them to a person and copying each into English would be a second copy of the rules that drifts.
A model reads them as they are, through `host_error`.

A host's failure reaches a model as `host_error` words it: the kind of failure and, for an error the host answered
with, its message, cut to `SAID` characters, with the host's address and any IP address taken out; the whole error
goes to the log only.
Nothing here imports a store or the engine: the window's process loads this module through `chat_run`.
"""
import base64
import copy
import json
import logging
import re
import time
from dataclasses import asdict
from gettext import gettext as _
from typing import Any
from urllib.parse import urlsplit

from ..knowledge import DEFAULT_RAG, NothingFound, passage
from ..lanes import model_key
from ..providers import ProviderError, RequestCancelled, supports
from ..providers.transport import ANSWER, CONNECTION, PROTOCOL, STATUS, TIMEOUT
from . import target as targets
from .policy import OUTSIDE_MODELS
from .types import PAID, READ, ROLE, Risk, RoleUnbound, Tool, ToolContext, ToolError, ToolResult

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


def _hit(found: dict) -> dict:
    """A retrieved hit as `structured.hits` holds it: its title, text and score, its document and pages, and, where
    they apply, the web page it came from and that it is an image's caption. `knowledge.passage` reads it as it reads
    the retrieval's own, so `{{passages#n}}` gives the text the result gave."""
    hit: dict = {'title': found['title'], 'text': found['text'], 'score': found['score'],
                 'document_id': found['document_id'], 'pages': list(found.get('pages') or [])}
    if found.get('truncated'):
        hit['truncated'] = True
    web = found.get('web_source')
    if isinstance(web, dict) and web.get('final_url'):
        hit['web_source'] = {'final_url': web['final_url']}
    if found.get('media'):
        hit['media'] = {'type': found['media'].get('type')}
    return hit


class SearchCollection(Tool):
    """Searches one collection of the library by its saved embedding configuration; stores the hits as `passages#n`."""
    name = 'search_collection'
    description = ('Search a collection of the knowledge library for passages relevant to a query. The passages are '
                   'stored as passages#n: write {{passages#n}} in a later call to put them into text, or a path such '
                   'as {{passages#n.hits[0].text}} for one. list_models with kind "collections" lists the collections.')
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
    kind = 'passages'
    read_only = True  # its risk is `read` for every call

    def __init__(self, app):
        self.app = app
        self.title = _('Search Collection')

    def risk(self, args, ctx):
        return READ

    def _collection(self, named: str) -> tuple:
        """(the collection, None), or (None, the error a model reads): by its id, else by its name, case aside."""
        rows = self.app.storage.library.knowledge_collections()
        found = [row for row in rows if row['id'] == named]
        if not found:
            wanted = named.strip().casefold()
            found = [row for row in rows if row['name'].strip().casefold() == wanted]
        if len(found) == 1:
            return found[0], None
        if found:
            ids = ', '.join(row['id'] for row in found)
            return None, f'More than one collection is named {named}. Name one by its id: {ids}.'
        return None, f'There is no collection named {named}. The collections are: {_names(rows)}.'

    def run(self, args, ctx: ToolContext, cancel) -> ToolResult:
        began = time.monotonic()
        collection, error = self._collection(args['collection'])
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
        text = '\n\n'.join(passage(number, hit) for number, hit in enumerate(found['hits'], 1))
        count = len(structured['hits'])
        stored = f', stored as {handle}' if handle else ''
        return ToolResult(artifact=handle, content=[{'type': 'text', 'text': text}], structured=structured,
                          summary=f'{count} passage{"s" if count != 1 else ""} found in the collection {name}{stored}.',
                          model=collection['model'], elapsed_seconds=time.monotonic() - began)


# What `list_models` asks the catalog for each kind of model, and what a host's type must offer for it.
LISTS = {'chat': ('request_models', None), 'decision': ('request_decision_models', 'decisions'),
         'image': ('request_image_models', 'image_generation')}
QUESTION_TYPES = ('noul', 'choice', 'score')


def _plain(value: Any) -> Any:
    """A value as JSON holds it: tuples become lists."""
    return json.loads(json.dumps(value))


class ListModels(Tool):
    """Lists the models of a kind the run may use, from the catalog's cached lists, or the library's collections."""
    name = 'list_models'
    description = ('List the models this run may use, of one kind: chat (the default), decision or image; or, with '
                   'kind "collections", the collections search_collection can search. Each model gives its host, '
                   'its name, whether its host is paid, the roles bound to it and what it takes. Name one in a call '
                   'as {"host": host, "name": name}.')
    input_schema = {
        'type': 'object',
        'properties': {'kind': {'enum': ['chat', 'decision', 'image', 'collections']}},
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
            return self._collections()
        words = 'No models are allowed for this run.'
        none = ToolResult(structured={'kind': kind, 'models': []},
                          summary=f'{words} {OUTSIDE_MODELS}' if ctx.profile == 'mcp' else words)
        settings = self.settings
        if ctx.is_allowed is None or ctx.profile is None:
            return none
        rows = settings.allowed_models(ctx.profile)
        if not rows:
            return none
        every = any(row['host_id'] is None for row in rows)
        named = {row['host_id'] for row in rows}
        method, needs = LISTS[kind]
        catalog = self.app.services.catalog
        asked, unavailable = [], []
        for host in self.app.storage.get_all_hosts():
            if not every and host['id'] not in named:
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
        models = []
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
            paid = settings.is_paid(host['id'])
            for entry in entries:
                name = entry.get('name')
                if not isinstance(name, str) or not name or not ctx.is_allowed(host['id'], name):
                    continue
                model = {'host': host['name'], 'hostId': host['id'], 'name': name, 'paid': paid,
                         'roles': roles.get((host['id'], name), [])}
                model.update(self._takes(kind, catalog, connection, entry))
                models.append(model)
        structured: dict = {'kind': kind, 'models': models}
        if unavailable:
            structured['unavailable'] = unavailable
        if models:
            summary = f'{len(models)} {kind} model{"s" if len(models) != 1 else ""} may be used.'
        else:
            summary = f'No allowed {kind} models were found.'
        if unavailable:
            summary += ' These hosts did not answer: ' + ', '.join(unavailable) + '.'
        return ToolResult(structured=_plain(structured), summary=summary)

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
        """What a model of `kind` takes, from its entry and the details the catalog holds; nothing is asked."""
        if kind == 'chat':
            details = catalog.cached_details(connection, entry['name'])
            capabilities = connection.model_capabilities(details)
            vision = supports(details, 'vision') if details is not None else supports(entry, 'vision')
            return {'vision': vision, 'tools': capabilities.tools, 'structuredOutput': capabilities.structured_output}
        if kind == 'decision':
            capabilities = connection.decision_capabilities(entry)
            types = [*QUESTION_TYPES, 'box'] if capabilities.decision_boxes else list(QUESTION_TYPES)
            return {'images': capabilities.decision_images, 'questionTypes': types,
                    'questionLimit': capabilities.decision_question_limit or None}
        return {'settings': asdict(connection.image_parameters(entry))}

    def _collections(self) -> ToolResult:
        rows = self.app.storage.library.knowledge_collections()
        collections = [{'name': row['name'], 'id': row['id'], 'documents': row['documents'],
                        'ready': bool(row['documents']) and row['ready'] == row['documents']} for row in rows]
        summary = (f'{len(collections)} collection{"s" if len(collections) != 1 else ""}.' if collections
                   else 'The library has no collections.')
        return ToolResult(structured={'kind': 'collections', 'collections': collections}, summary=summary)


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


class _AsksAModel(Tool):
    """A tool that asks another model: its target worked out in `risk`, the host and model checked used in `run`.
    A subclass sets `role` (its natural role) and `model_kind` (the kind of role and model: chat, decision, image)."""
    role = ''
    model_kind = ''

    def __init__(self, app, settings):
        self.app, self.settings = app, settings

    def risk(self, args, ctx):
        host_id, model = self.target(args, ctx)
        return Risk(PAID if self.settings.is_paid(host_id) else READ, host_id=host_id, model=model)

    def target(self, args: dict, ctx: ToolContext) -> tuple:
        """(host id, model) the call names: its `model` when given, else its role's binding for the run
        (`tools.target`). Reads the stores alone. ToolError, in words a model reads, when there is none."""
        try:
            return targets.target(args, self.model_kind, self.role, self.app.storage.get_all_hosts, self.settings,
                                  ctx.resolve_role or (lambda _name: None))
        except targets.NoTarget as missing:
            if missing.reason == targets.UNBOUND:
                raise RoleUnbound(self._missing(missing, ctx), missing.named, self.model_kind) from None
            raise ToolError(self._missing(missing, ctx)) from None

    def _missing(self, missing: targets.NoTarget, ctx: ToolContext) -> str:
        """Why the call names no model, in words a model reads."""
        kind, named = self.model_kind, missing.named
        if missing.reason == targets.TWO_HOSTS:
            return f'More than one host is named {named}. Name one by its id: ' \
                   f'{", ".join(host["id"] for host in missing.found)}.'
        if missing.reason == targets.UNKNOWN_HOST:
            return f'There is no host named {named}. The hosts this run may use are: ' \
                   f'{_names(self._usable(self.app.storage.get_all_hosts(), ctx))}.'
        if missing.reason == targets.NO_ROLE:
            names = [found['name'] for found in self.settings.roles() if found['kind'] == kind]
            return f'There is no role named {named}. The {kind} roles are: {", ".join(names) or "none"}.'
        if missing.reason == targets.OTHER_KIND:
            return f'The role {named} is for {missing.role_kind} models, not {kind} models. {self.name} takes a ' \
                   f'{kind} role, such as {self.role}.'
        words = f'The role {named} is not bound to a model this run may use. Name a model instead, as ' \
                f'{{"host": host, "name": name}}; list_models with kind "{kind}" lists the models this run may use.'
        return f'{words} {OUTSIDE_MODELS}' if ctx.profile == 'mcp' else words

    def _usable(self, hosts: list, ctx: ToolContext) -> list:
        """The hosts with a model this run may use, as far as the allowed list says without asking a host: every
        host where it allows any, a host it names with any of its models, and a host it names with a model only when
        the run may use that model. None without a profile: a host the run may not use is never named."""
        if ctx.profile is None or ctx.is_allowed is None:
            return []
        rows = self.settings.allowed_models(ctx.profile)
        if any(row['host_id'] is None for row in rows):
            return hosts
        ids = {row['host_id'] for row in rows if row['model'] is None or ctx.is_allowed(row['host_id'], row['model'])}
        return [host for host in hosts if host['id'] in ids]

    def checked(self, ctx: ToolContext) -> tuple:
        """(host record, model) of the host and model the policy checked for this call; ToolError when there are
        none, the host is gone, or the model is reserved (being loaded, unloaded or deleted) and cannot be asked."""
        risk = ctx.risk
        if risk is None or risk.host_id is None or risk.model is None:
            raise ToolError('This call was not checked, so no model was asked.')
        host = self.app.storage.get_host(risk.host_id)
        if host is None:
            raise ToolError(f'The host of {risk.model} no longer exists.')
        try:
            reserved = model_key(host, risk.model) in self.app.services.models.reserved
        except (ProviderError, ValueError):  # an address that is not one: the request to it says so
            reserved = False
        if reserved:
            raise ToolError(f'{risk.model} on {host["name"]} is being loaded, unloaded or deleted, so it cannot be '
                            'asked now. Try again later.')
        return host, risk.model

    @staticmethod
    def stopped(host, model) -> ToolResult:
        return ToolResult(error=f'The request to {model} on {host["name"]} was stopped.', host=host['id'], model=model)

    @staticmethod
    def failed(host, model, exc, doing='failed') -> ToolResult:
        """The error result for a host that failed (`doing` says at what), in `host_error`'s words."""
        said = host_error(exc, f'{model} on {host["name"]}', [host.get('hostname')])
        return ToolResult(error=f'{model} on {host["name"]} {doing}: {said}', host=host['id'], model=model)

    @staticmethod
    def unkept(record, exc, kept=(), **figures) -> ToolResult:
        """The error result for an answer the host `record` gave (and was paid for) that could not be stored:
        `figures` (its host and model, what it cost and used) still go with it; `kept` are the handles stored before
        the store failed."""
        model, named = figures['model'], record['name']
        log.warning('%s on %s answered, but the answer could not be stored', model, named, exc_info=exc)
        if kept:
            words = f'{model} on {named} answered, but only {", ".join(kept)} could be stored; the rest of its answer ' \
                    'is lost.'
        else:
            words = f'{model} on {named} answered, but the answer could not be stored, so it is lost.'
        return ToolResult(error=words, artifact=kept[0] if kept else None, **figures)


class GenerateText(_AsksAModel):
    """Asks a chat model for text (`Provider.chat`, as a chat turn asks it, with no history and no tools), its reply
    stored as `text#n`. With `schema`, the schema is checked first, and the reply is checked against it and its JSON
    is the result's `structured`.

    What it cost is what its host said, else its tokens at the prices the model's details list
    (`chat_run.reply_cost`), which the run's cost budget counts; None where neither says, a cost not known. A paid
    host is asked about by its class."""
    name = 'generate_text'
    description = ('Ask another model for text: a prompt, with an optional system prompt and images as '
                   '{"ref": "image#n"}. Name the model by role (writer by default) or as model {"host", "name"} from '
                   'list_models. With schema (a JSON Schema), the reply must be JSON that matches it, and comes back '
                   'as structured. The reply is stored as text#n: write {{text#n}} in a later call to put it into '
                   'text, or a path such as {{text#n.title}} for part of a JSON reply.')
    input_schema = GENERATE_TEXT
    kind = 'text'
    role = 'writer'
    model_kind = 'chat'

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
        try:
            _found, connection, sees, details = chat_run.check_target(self.app, {'hostId': host_id, 'model': model},
                                                                      wire, False, cancel)
        except RequestCancelled:
            return self.stopped(host, model)
        except Exception as exc:
            return self.failed(host, model, exc, 'cannot be asked')
        if images and sees is False:
            return ToolResult(error=f'{model} on {named} cannot see images, so it cannot be sent '
                                    f'{_plural(len(images), "image")}.', host=host_id, model=model)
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
                    if chunk.get('done'):
                        done = chunk
                        break
                    if cancel is not None and cancel.is_cancelled():
                        raise RequestCancelled()
                else:
                    raise ProviderError('The reply ended before it was complete.')
        except RequestCancelled:
            return self.stopped(host, model)
        except Exception as exc:
            if cancel is not None and cancel.is_cancelled():
                return self.stopped(host, model)
            return self.failed(host, model, exc)
        usage = chat_run._usage(connection.kind, model, {key: done[key] for key in METRIC_KEYS if key in done})
        figures: dict = dict(host=host_id, model=model, usage=usage, cost=chat_run.reply_cost(details, usage, done),
                             elapsed_seconds=time.monotonic() - began)
        if not text.strip() and done.get('done_reason') == 'length':
            spent = ', having spent them on reasoning' if thought else ''
            return ToolResult(error=f'The reply of {model} on {named} was cut: it reached its token limit before it '
                                    f'gave any text{spent}. A larger max_tokens leaves it room to answer.', **figures)
        if not text.strip():
            return ToolResult(error=f'{model} on {named} gave an empty reply.', **figures)
        try:
            handle = ctx.store_artifact('text', text=text) if ctx.store_artifact is not None else None
        except Exception as exc:
            return self.unkept(host, exc, **figures)
        stored = f', stored as {handle}' if handle else ''
        if schema is None:
            if len(text) <= SHOWN:
                shown = text
            else:
                whole = f'the whole reply is {handle}' if handle else 'the rest is not stored'
                shown = text[:SHOWN] + f'\n… (cut here; {whole})'
            return ToolResult(artifact=handle, content=[{'type': 'text', 'text': text}],
                              summary=f'{model} on {named} replied{stored}:\n{shown}', **figures)
        checked = validate_response(text, schema, chat_run.COMPLETE)
        if checked['status'] != 'valid':
            if checked['status'] == 'invalid_json':
                wrong = 'is not JSON'
            elif checked['status'] == 'schema_mismatch':
                wrong = f'does not match the schema at {checked.get("path") or "/"}'
            else:
                wrong = 'could not be checked against the schema'
            message = str(checked.get('message') or '').rstrip('.')
            words = f'The reply of {model} on {named} {wrong}: {message}.'
            if handle:
                words += f' It is stored as {handle}.'
            return ToolResult(artifact=handle, content=[{'type': 'text', 'text': text}], error=words, **figures)
        value = parse_json(text)
        structured = value if isinstance(value, dict) else {'value': value}
        return ToolResult(artifact=handle, content=[{'type': 'text', 'text': text}], structured=_plain(structured),
                          summary=f'{model} on {named} replied with JSON that matches the schema{stored}.', **figures)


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
        the host, and a list that is not held, or empty, is not known)."""
        found = super().risk(args, ctx)
        host = self.app.storage.get_host(found.host_id)
        try:
            listed = self.app.services.catalog.cached_kind(self.app.connection(host), 'decision') if host else None
        except Exception:
            listed = None
        if listed is not None and found.model not in listed:
            named = host['name']
            raise ToolError(f'{found.model} on {named} is not a decision model, so decide cannot ask it. The decision '
                            f'models of {named} are: {", ".join(sorted(listed))}.')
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
        except Exception as exc:
            if cancel is not None and cancel.is_cancelled():
                return self.stopped(host, model)
            return self.failed(host, model, exc, 'cannot make this image')
        try:
            raw = image_run.send(self.app, prepared, model, cancel)
        except RequestCancelled:
            return self.stopped(host, model)
        except Exception as exc:
            if cancel is not None and cancel.is_cancelled():
                return self.stopped(host, model)
            return self.failed(host, model, exc)
        try:
            generated = image_run.read_answer(connection, model, raw)
        except Exception as exc:
            return self.failed(host, model, exc, 'gave an answer that cannot be read')
        result = generated.result
        figures: dict = dict(host=host_id, model=model, cost=result.cost, usage=generated.usage,
                             elapsed_seconds=time.monotonic() - began)
        said = f' It wrote: {result.text}' if result.text else ''
        if not result.images:
            return ToolResult(error=f'{model} on {named} answered without an image.{said}', **figures)
        if generated.error is not None or not all(str(media).startswith('image/') for _data, media in generated.images):
            return ToolResult(error=f'{model} on {named} sent an image that cannot be read, so none was kept.{said}',
                              **figures)
        handles: list = []
        try:
            for data, media in generated.images:
                handles.append(ctx.store_artifact('image', data=data, media_type=media))
        except Exception as exc:
            return self.unkept(host, exc, handles, **figures)
        structured: dict = {'images': handles}
        if result.text:
            structured['text'] = result.text
        return ToolResult(artifact=handles[0], structured=structured,
                          summary=f'{model} on {named} made {_plural(len(handles), "image")}, stored as '
                                  f'{", ".join(handles)}. Pass one on as {{"ref": "{handles[0]}"}}.', **figures)


def tureen_tools(app) -> list:
    """Tureen's own tools over the application's context `app`, to register under `SOURCE`."""
    db = app.storage.db
    return [SearchCollection(app), ListModels(app, db.settings), ViewImage(),
            GenerateText(app, db.settings), Decide(app, db.settings), GenerateImage(app, db.settings)]


__all__ = ['DECIDE', 'GENERATE_IMAGE', 'GENERATE_TEXT', 'HOST_SECONDS', 'IMAGES', 'REF', 'SAID', 'Decide',
           'GenerateImage', 'GenerateText', 'ListModels', 'SOURCE', 'SearchCollection', 'ViewImage', 'host_error',
           'scrubbed', 'search', 'tureen_tools']
