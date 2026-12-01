"""Tureen's own tools, the registry's source `tureen`, and `search`, the one way the app searches its library.

`tureen_tools(app)` makes the tools over the application's context (`AppContext`: its knowledge service, storage,
providers and catalog); `runtime.Runtime.start` registers them before the engine re-arms the runs that wait, so a
run that waited across a restart finds its tool. The search the app makes before a chat turn and before a
comparison goes through `search` as `search_collection` does; it stays the engine's own call there, unchecked by the
policy, since the person asked for it.

What a model reads (descriptions, errors, summaries) is English and not translated; a tool's title is.
Nothing here imports a store or the engine: the window's process loads this module through `chat_run`.
"""
import base64
import copy
import json
import time
from dataclasses import asdict
from gettext import gettext as _
from typing import Any

from ..knowledge import DEFAULT_RAG, NothingFound, passage
from ..providers import RequestCancelled, supports
from .types import READ, Tool, ToolContext, ToolResult

SOURCE = 'tureen'
# How long `list_models` waits for the hosts' lists, all of them together, as the engine's own calls wait for one.
HOST_SECONDS = 20.0
# The value form of a handle (conductor.md's `$defs/ref`).
REF = {'type': 'object', 'properties': {'ref': {'type': 'string', 'pattern': '^[a-z]+#[0-9]+$'}}, 'required': ['ref']}
# How many names an error lists at most.
NAMED = 20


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
            return ToolResult(error=f'The search of the collection {name} failed: {str(exc) or type(exc).__name__}')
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

    def __init__(self, app, settings, runs):
        self.app, self.settings, self.runs = app, settings, runs
        self.title = _('List Models')

    def risk(self, args, ctx):
        return READ

    def run(self, args, ctx: ToolContext, cancel) -> ToolResult:
        kind = args.get('kind', 'chat')
        if kind == 'collections':
            return self._collections()
        none = ToolResult(structured={'kind': kind, 'models': []}, summary='No models are allowed for this run.')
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
            except ValueError:
                unavailable.append(host['name'])
                continue
            asked.append((host, connection, getattr(catalog, method)(connection, cancel)))
        roles = self._roles(kind, ctx)
        deadline = time.monotonic() + HOST_SECONDS
        models = []
        for host, connection, future in asked:
            try:
                entries = future.result(max(0.0, deadline - time.monotonic()))
            except Exception:  # no answer in time, an error of the host's, or a stop
                if cancel is not None and cancel.is_cancelled():
                    return ToolResult(error='The list of models was stopped.')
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
        """The roles of `kind` bound for this run, by (host id, model)."""
        settings = self.settings
        row = self.runs.get_session(ctx.session_id) if ctx.session_id else None
        session = row['settings'] if row else None
        bound: dict = {}
        for role in settings.roles():
            if role['kind'] != kind:
                continue
            binding = settings.resolve_role(role['name'], ctx.profile, session=session).value
            if binding:
                bound.setdefault((binding['hostId'], binding['model']), []).append(role['name'])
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


def tureen_tools(app) -> list:
    """Tureen's own tools over the application's context `app`, to register under `SOURCE`."""
    db = app.storage.db
    return [SearchCollection(app), ListModels(app, db.settings, db.runs), ViewImage()]


__all__ = ['HOST_SECONDS', 'ListModels', 'SOURCE', 'SearchCollection', 'ViewImage', 'search', 'tureen_tools']
