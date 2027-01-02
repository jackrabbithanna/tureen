"""The window's one copy of the engine's hosts, of the knowledge library's collections and of the projects, and its one
listener of the notices of hosts, models, settings and rules, jobs, collections, projects, recipes, saved agents, outside MCP
servers and the granted folders (`engine.own.CHANGES`), and of how the
daemon's MCP over HTTP is (`engine.attach.HTTP_CHANGED`, signal `http`), shared by every view.

A view reads the hosts (`hosts`, `host`, `default`), the type each is (`type_of`, `capabilities`) and the
keyring's state from here, on the main loop, without a call. The copy is loaded once before the window is made,
on the thread that opens the engine (`load`), and again on a worker whenever `notifications/hosts/list_changed`
comes, from this window's change or another client's; the views are told (`connect('hosts', ...)`) once the new
list is in place, for every such notice, since a change may leave the record as it was (a key replaced). A view
keeps the copy of a model's `models/get` it was given (`remember_model`, `model`) for `MODEL_SECONDS`, dropped
sooner when its host's models or the host change. Calls are made on workers: those that may wait on a host in that
server's lane of `services.lookups`, the others on `services.control`; the same call asked again while one is
made (`shared`) waits for that one and is given its answer or its error, and one whose askers all gave up before
it began is not made.

A host here is the record the views have always read: `id`, `name`, `hostname`, `provider`, `default`, and
`has_key`, `session_key`, `short_name`, `paid`, `refusal_fallback`, `cache_hour`, `keep_nothing`, `no_training`, `region`,
`max_input_price`, `max_output_price`, `url_has_credentials`. Its `hostname` holds no user or password;
the host editor asks for the whole address (`hosts/address`) of a host whose had them.

The collections (`collections`, `collection`) and the embedding configurations they use (`configs`) are read the same
way: loaded with the hosts, and again on a worker for each `notifications/collections/list_changed`, after which
the views are told (`connect('knowledge', ...)`). A collection here is the record the views have always read, with
`config_id`, `host_kind`, `chunk_size`, `ready` and `documents` and its times in seconds. A view waits for one of
the library's jobs to end with `wait_job`.

The projects (`projects`, `project`), each as `projects/list` gives it, are read the same way at each
`notifications/projects/list_changed`, after which the views are told (`connect('projects', ...)`). Which was used last
(`lastActiveAt`) moves with its sessions and no such notice: a view that orders by it asks for them again
(`reload_projects`).

The tools (`tools`, `tool`), as `tools/list` gives them (`name`, `title`, `description`, `inputSchema`, and for an
outside MCP server's tool `outside`: its server's id and name, its own name, whether it is read-only), are read with
the hosts and kept, with the most outside tools a run may have (`tool_limit`, `mcp_client.max_tools`). Tureen's own
do not change while the engine runs; outside servers' do, and `notifications/tools/list_changed` and a change of
that setting read them again. A list that could not be read is None, and is read again on a worker when a view asks
(`reload_tools`) and after attaching again; the views are told (`connect('tools', ...)`) once it is in place."""
import base64
import logging
import threading
import time
import uuid
from concurrent.futures import Future
from gettext import gettext as _
from typing import Any, Callable, Optional

from gi.repository import GLib

from .agent.presets import CREATE_SKILL, DRAW_DIAGRAM, PLAN_CHANGES, PROJECT_PLANS, WRITE_PLAN
from .engine import own
from .run_words import create_skill_title, draw_diagram_title, plan_change_titles, plans_listing, write_plan_title
from .tools import host_search
from .engine.artifacts import write_whole
from .engine.attach import HTTP_CHANGED
from .providers import Capabilities, ProviderError, RequestCancelled, keeps_key
from .settings_registry import MCP_MAX_TOOLS, default_registry
from .lanes import host_key, model_key

log = logging.getLogger(__name__)

# Notices a view may follow by name, and what its callback is given.
SIGNALS = ('command-plan', 'plan', 'hosts', 'models', 'settings', 'rules', 'roles', 'jobs', 'knowledge', 'storage', 'tools', 'recipes',
           'agents', 'servers', 'http', 'folders', 'imports', 'skills', 'model_settings', 'messages', 'changes', 'notes', 'projects',
           'project-plans', 'project-diagrams')
# The profiles whose allowed models the `roles` notice names once attached again (`settings_descriptors.PROFILES`).
PROFILES = ('tab', 'cli', 'mcp', 'agent')
# The `jobs` notice given once attached again (`restart`).
REATTACHED = 'reattached'


def gone() -> str:
    """What a job waited for and gone since is said as: its daemon ended, and the jobs with it."""
    return _('Tureen’s background service stopped while this was in progress. Try again.')
# The states a job ends in.
ENDED = frozenset(own.JOB_STATES) - {'queued', 'working'}
# How long a copy of what `models/get` said of a model is used before it is asked again.
MODEL_SECONDS = 60


class HostType:
    """A type a host may be, as `hosts/list` gives it, with the names the views read of a provider class."""

    def __init__(self, record, suffixes):
        self.kind = record['provider']
        self.label, self.default_url = record['label'], record['defaultUrl']
        self.default_name, self.key_url = record['defaultName'], record['keyUrl']
        self.name_example, self.url_example = record['nameExample'], record['urlExample']
        self.optional_suffix, self.empty_notice = record['optionalSuffix'], record['emptyNotice']
        self.open_notice, self.fixed_url = record['openNotice'], record['fixedUrl']
        self.requires_key, self.key_optional = record['requiresKey'], record['keyOptional']
        self.is_paid = record['paid']
        self.capabilities = own.read_capabilities(record['capabilities'])
        self._suffixes = suffixes

    def keeps_key(self, host, url):
        """As `Provider.keeps_key`, for a view's host record."""
        return keeps_key(self, host, url, self._suffixes)


# The type of a host whose type this version does not know: it can be sent nothing.
UNKNOWN = HostType({'provider': '', 'label': '', 'defaultUrl': '', 'defaultName': '', 'keyUrl': '',
                    'nameExample': '', 'urlExample': '', 'optionalSuffix': '', 'emptyNotice': '', 'openNotice': '',
                    'fixedUrl': None, 'requiresKey': False, 'keyOptional': False, 'paid': True,
                    'capabilities': own.capabilities(Capabilities())}, {})


def view_collection(record: dict) -> dict:
    """A collection of `collections/list` as the views read one."""
    return {'id': record['id'], 'name': record['name'], 'config_id': record['configId'], 'host': record['host'],
            'host_kind': record['hostKind'], 'model': record['model'], 'chunk_size': record['chunkSize'],
            'overlap': record['overlap'], 'digest': record['digest'], 'dimensions': record['dimensions'],
            'preset': record['preset'], 'documents': record['documents'], 'ready': record['ready'],
            'created_at': own.seconds(record['createdAt']), 'updated_at': own.seconds(record['updatedAt'])}


def view_config(record: dict) -> dict:
    """An embedding configuration of `collections/list` as the views read one."""
    return {'id': record['id'], 'model': record['model'], 'digest': record['digest'],
            'dimensions': record['dimensions'], 'requested_dimensions': record['requestedDimensions'],
            'preset': record['preset'], 'document_prefix': record['documentPrefix'],
            'query_prefix': record['queryPrefix'], 'created_at': own.seconds(record['createdAt'])}


def view_member(record: dict) -> dict:
    """A document of `collections/get`, with the state of its index, as the views read one."""
    return {'id': record['id'], 'title': record['title'], 'filename': record['filename'],
            'characters': record['characters'], 'index_id': record['indexId'], 'status': record['status'],
            'error': record['error'], 'chunks': record['chunks']}


def view_index(record: dict) -> dict:
    """An index of `indexes/list` as the views read one."""
    return {'id': record['id'], 'document_id': record['documentId'], 'config_id': record['configId'],
            'host': record['host'], 'host_kind': record['hostKind'], 'model': record['model'],
            'chunk_size': record['chunkSize'], 'overlap': record['overlap'], 'status': record['status'],
            'error': record['error'], 'created_at': own.seconds(record['createdAt']),
            'completed_at': own.seconds(record['completedAt']) if record['completedAt'] else None,
            'title': record['title'], 'digest': record['digest'], 'dimensions': record['dimensions'],
            'preset': record['preset'], 'chunks': record['chunks']}


def view_media(record: Optional[dict]) -> Optional[dict]:
    """An image of `documents/media` as the views read one: its PNG bytes, type and size."""
    if record is None:
        return None
    return {'mime': record['mediaType'], 'data': base64.b64decode(record['data']), 'width': record['width'],
            'height': record['height']}


def read_text(read: Callable, params: dict, offset=0) -> str:
    """The text of a document (`documents/get`) or a preview (`documents/preview`) from `offset` to its end, read
    piece by piece."""
    pieces = []
    while True:
        found = read(dict(params, offset=offset))
        if found is None:
            return ''
        pieces.append(found['text'])
        offset += len(found['text'])
        if not found['text'] or offset >= found['characters']:
            return ''.join(pieces)


def text_params(engine, text: str) -> dict:
    """A text for `documents/import` or `documents/saveWeb`: in the call up to `own.TEXT_PIECE` characters, else
    written first as an artifact, in pieces, which the call names (`textArtifactId`). On a worker."""
    if len(text) <= own.TEXT_PIECE:
        return {'text': text}
    return {'textArtifactId': write_whole(engine, text.encode('utf-8'), 'text/plain')['artifactId']}


def read_document(engine, document_id) -> Optional[tuple]:
    """A document as the views read one (its text whole, its pages, its `web_source` or `origin` and its image as `media`),
    and the collections that hold it; or None. On a worker."""
    found = engine.get_document({'id': document_id})
    if found is None:
        return None
    text = found['text']
    if len(text) < found['characters']:
        text += read_text(engine.get_document, {'id': document_id}, len(text))
    source, origin = found['webSource'], found['origin']
    document = {'id': found['id'], 'title': found['title'], 'filename': found['filename'],
                'content_hash': found['contentHash'], 'created_at': own.seconds(found['createdAt']),
                'characters': found['characters'], 'media_type': found['mediaType'], 'text': text,
                'pages': found['pages'],
                'web_source': None if source is None else {
                    'source_url': source['sourceUrl'], 'final_url': source['finalUrl'],
                    'fetched_at': own.seconds(source['fetchedAt']), 'content_type': source['contentType'],
                    'selector': source['selector'], 'extractor': source['extractor'], 'edited': source['edited']},
                'origin': None if origin is None else {
                    'kind': origin['kind'], 'server': origin['server'], 'address': origin['address'],
                    'session_id': origin['contextId'], 'run_id': origin['taskId'], 'agent': origin['agent'],
                    'path': origin['path'], 'saved_at': own.seconds(origin['savedAt']),
                    'title': origin.get('title'), 'is_open': origin.get('sessionThere', False)}}
    if document['media_type']:
        document['media'] = view_media(engine.document_media({'documentId': document_id}))
    return document, found['collections']


def view_tool(record: dict) -> dict:
    """A tool of `tools/list` as the views read one: its name, its title (translated), the description and input
    schema its model is given, and an outside server's tool's `outside`."""
    made = {'name': record['name'], 'title': record.get('title') or record['name'],
            'description': record.get('description') or '', 'inputSchema': record.get('inputSchema') or {}}
    if isinstance(record.get('outside'), dict):
        made['outside'] = dict(record['outside'])
    return made


def view_host(record: dict) -> dict:
    """A host of `hosts/list` as the views read one."""
    return {'id': record['id'], 'name': record['name'], 'hostname': record['url'], 'provider': record['provider'],
            'default': record['isDefault'], 'has_key': record['hasKey'], 'session_key': record['keyForSessionOnly'],
            'short_name': record['shortName'], 'paid': record['paid'],
            'refusal_fallback': record.get('refusalFallback', True), 'cache_hour': record.get('cacheHour', False),
            'keep_nothing': record.get('keepNothing', False), 'no_training': record.get('noTraining', False),
            'region': record.get('region'),
            'max_input_price': record.get('maxInputPrice'), 'max_output_price': record.get('maxOutputPrice'),
            'url_has_credentials': record.get('urlHasCredentials', False),
            **({'plan_state': record['planState']} if 'planState' in record else {}),
            **({'session_generation': record['sessionGeneration']} if 'sessionGeneration' in record else {})}


class Directory:
    """See the module. `engine` is the window's engine, in process or a client of the daemon's."""

    def __init__(self, engine, services) -> None:
        self.engine, self.services = engine, services
        self.plan_questions: dict = {}
        self.plan_uses: dict = {}  # task id -> (until, the notice of a use no question was asked about)
        self.plan_lists: dict = {}
        self.hosts: list = []
        self.types: dict = {}
        self.keyring = 'available'
        self.loaded = False
        self._models: dict = {}  # (host id, model, registration) -> (when, what models/get gave)
        self._forgotten: dict = {}
        self._shared: dict = {}  # key -> the askers of the call being made
        # The models this window is unloading, by server and model (`unloading_key`): not to be sent to meanwhile,
        # through whichever host record names that server.
        self.unloading: set = set()
        self._listeners: dict = {name: [] for name in SIGNALS}
        self._subscription: Optional[int] = None
        self._lock = threading.Lock()
        self._reloading = self._again = self._noticed = False
        self.collections: list = []
        self.configs: dict = {}  # id -> configuration
        self._library_reloading = self._library_again = False
        self._put_projects([])
        self._projects_reading = self._projects_again = False
        self.tools: Optional[list] = None
        self.tool_limit: Optional[int] = None
        self._tools_reading = self._tools_again = False

    # Loading.

    def fetch(self) -> dict:
        """`hosts/list`, on the calling thread: never the main loop's."""
        listing = self.engine.list_hosts()
        for row in listing['hosts']:
            if row['provider'] == 'chatgpt':
                try:
                    state = self.engine.host_status({'id': row['id']})
                except Exception:
                    continue
                if state['generation'] == row.get('sessionGeneration'):
                    row['planState'] = state
        return listing

    def apply(self, listing: dict, noticed=False):
        """Put a listing in place, on the main loop (or before the window is made); the views are told when the
        hosts or their types changed, or when the listing follows a notice of a change (`noticed`)."""
        suffixes = {record['provider']: record['optionalSuffix'] for record in listing['types']}
        types = {record['provider']: HostType(record, suffixes) for record in listing['types']}
        hosts = [view_host(record) for record in listing['hosts']]
        changed = self.loaded and (noticed or hosts != self.hosts or set(types) != set(self.types))
        self.hosts, self.types, self.keyring, self.loaded = hosts, types, listing['keyring'], True
        if changed:
            self.plan_lists = {host['id']: self.plan_lists[host['id']] for host in hosts
                               if host.get('plan_state', {}).get('plan') and host['id'] in self.plan_lists
                               and host.get('session_generation') == self.plan_lists[host['id']][0]}
            self.forget_models()
            self._emit('hosts')

    def load(self):
        """Fetch and put in place at once: before the window is made, on the thread that opened the engine."""
        self.apply(self.fetch())
        self.apply_library(self.engine.list_collections())
        self._put_projects(self.engine.list_projects()['projects'])
        try:
            self.apply_tools(self.engine.list_tools(), limit=self._read_limit())
        except Exception:
            self.tools = None  # read again when a view asks

    def apply_library(self, listing: dict, noticed=False):
        """Put the collections in place, on the main loop (or before the window is made); the views are told when
        the listing follows a notice."""
        self.collections = [view_collection(record) for record in listing['collections']]
        self.configs = {record['id']: view_config(record) for record in listing['configs']}
        if noticed:
            self._emit('knowledge')

    def reload_library(self):
        """Read the collections again on a worker, then put them in place and tell the views. One at a time; a
        notice during one reads again after it."""
        with self._lock:
            if self._library_reloading:
                self._library_again = True
                return
            self._library_reloading, self._library_again = True, False

        def fetched(listing):
            with self._lock:
                self._library_reloading = False
                again = self._library_again
            if listing is not None:
                self.apply_library(listing, noticed=True)
            if again:
                self.reload_library()
            return False

        def work():
            try:
                listing = self.engine.list_collections()
            except Exception:
                listing = None  # the engine has gone; the window's loss of it is told elsewhere
            GLib.idle_add(fetched, listing)
        self.services.control.submit(work)

    def _put_projects(self, projects: list):
        self.projects, self._projects = projects, {project['id']: project for project in projects}

    def reload_projects(self):
        """Read the projects again on a worker, then put them in place and tell the views. One at a time; a notice during one
        reads again after it (`projects_due`, while the views are told of the one before)."""
        with self._lock:
            if self._projects_reading:
                self._projects_again = True
                return
            self._projects_reading, self._projects_again = True, False

        def fetched(listing, error):
            with self._lock:
                self._projects_reading = False
                again = self._projects_again
            if listing is not None:
                self._put_projects(listing['projects'])
                self._emit('projects')
            else:
                log.info('The projects could not be read: %s', error)
            if again:
                self.reload_projects()
        try:
            self.call(self.engine.list_projects, fetched)
        except RuntimeError:  # the workers were shut down as the application quit
            with self._lock:
                self._projects_reading = False

    @property
    def projects_due(self) -> bool:
        """Whether the projects are being read, or read again next: `projects` may lack a change made just now."""
        with self._lock:
            return self._projects_reading or self._projects_again

    def project(self, project_id) -> Optional[dict]:
        return self._projects.get(project_id)

    def apply_tools(self, listing: dict, noticed=False, limit: Optional[int] = None):
        """Put the tools in place, and the most outside tools a run may have where it was read; the views are told
        when the list follows a read they waited for."""
        self.tools = [view_tool(record) for record in listing['tools']]
        if limit is not None:
            self.tool_limit = limit
        if noticed:
            self._emit('tools')

    def _read_limit(self) -> Optional[int]:
        """`mcp_client.max_tools` as the engine resolves it now; None when it cannot be read."""
        try:
            value = self.engine.get_settings({'keys': [MCP_MAX_TOOLS]})['values'][MCP_MAX_TOOLS]['value']
        except Exception:
            return None
        return value if isinstance(value, int) and not isinstance(value, bool) else None

    def reload_tools(self):
        """Read the tools again on a worker, then put them in place and tell the views. One at a time; a notice
        during one reads again after it."""
        with self._lock:
            if self._tools_reading:
                self._tools_again = True
                return
            self._tools_reading, self._tools_again = True, False

        def fetched(listing, limit):
            with self._lock:
                self._tools_reading = False
                again = self._tools_again
            if listing is not None:
                self.apply_tools(listing, noticed=True, limit=limit)
            if again:
                self.reload_tools()
            return False

        def work():
            try:
                listing = self.engine.list_tools()
            except Exception:
                listing = None  # the engine has gone; asked again when a view next asks, or once attached
            GLib.idle_add(fetched, listing, self._read_limit() if listing is not None else None)
        try:
            self.services.control.submit(work)
        except RuntimeError:  # the workers were shut down as the application quit
            with self._lock:
                self._tools_reading = False

    def tool(self, name) -> Optional[dict]:
        """A tool as `tools/list` gives it; the search a model's host runs (`tools.host_search`), which that list holds
        for a default or a session alone, as it does the skill an agent writes (`agent.create_skill`), the plan document it writes (`agent.plan_document`) and the diagram it draws (`agent.draw_diagram`), and the one that reads a project's plans (`tools.project_plans`), as
        its own listing says, so its calls are named by its title."""
        found = next((tool for tool in self.tools or () if tool['name'] == name), None)
        if found is None and name == host_search.NAME:
            return host_search.listing()
        if found is None and name == CREATE_SKILL:
            return {'name': name, 'title': create_skill_title()}
        if found is None and name == WRITE_PLAN:
            return {'name': name, 'title': write_plan_title()}
        if found is None and name == DRAW_DIAGRAM:
            return {'name': name, 'title': draw_diagram_title()}
        if found is None and name == PROJECT_PLANS:
            return plans_listing()
        if found is None and name in PLAN_CHANGES:
            return {'name': name, 'title': plan_change_titles()[name]}
        return found

    def collection(self, collection_id) -> Optional[dict]:
        return next((collection for collection in self.collections if collection['id'] == collection_id), None)

    def ensure_loaded(self):
        if not self.loaded:
            self.load()

    def reload(self, noticed=False):
        """Fetch on a worker, then put in place on the main loop. One at a time; a notice during one reloads
        again after it."""
        with self._lock:
            self._noticed = self._noticed or noticed
            if self._reloading:
                self._again = True
                return
            self._reloading, self._again = True, False
            noticed, self._noticed = self._noticed, False

        def fetched(listing, error):
            with self._lock:
                self._reloading = False
                again = self._again
            if listing is not None:
                self.apply(listing, noticed)
            if again:
                self.reload()
            return False

        def work():
            try:
                GLib.idle_add(fetched, self.fetch(), None)
            except Exception as exc:
                GLib.idle_add(fetched, None, exc)
        self.services.control.submit(work)

    # Notices.

    def start(self):
        """Follow the engine's notices."""
        if self._subscription is None:
            def deliver(item):
                if subscription == self._subscription:
                    self._notice(item)
            subscription = self.engine.listen_changes(lambda item: GLib.idle_add(deliver, item))
            self._subscription = subscription
        return self

    def restart(self):
        """Follow the notices of a new connection, the last one's listener having ended with it, and read the hosts
        and the library and the projects again: what changed while there was none was told to no one. So the views read again
        what they show of the settings, the rules, the roles and the allowed models, the outside servers and the granted
        folders: each is told as if all of it had changed (step 2's row 20, WP-229)."""
        self.plan_questions.clear()
        self.plan_uses.clear()
        self.plan_lists.clear()
        self.forget_models(registration=True)
        self._subscription = None
        self.start()
        self.reload(noticed=True)
        self.reload_library()
        self.reload_projects()
        self.reload_tools()
        # A job's notices were told to no one meanwhile, and a daemon that ended took its jobs with it: whoever
        # waits for one asks again.
        GLib.idle_add(lambda: self._emit('jobs', {REATTACHED: True}) and False)
        GLib.idle_add(self._missed)

    def _missed(self):
        """The notices missed while away, told on the main loop: every setting's key, the rules, the roles and every
        profile's allowed models, the servers (with no id: a view that follows one server reads it on a change it is
        told of), the folders, the skills, the notes, and the plans and the diagrams of every project (`projectId` null, for any)."""
        keys = [descriptor.key for descriptor in default_registry()]
        for signal, args in (('settings', (keys,)), ('rules', ([],)), ('roles', ([], list(PROFILES))),
                             ('servers', ([],)), ('folders', ()), ('skills', ()), ('notes', ()),
                             ('project-plans', ({'projectId': None, 'planIds': []},)),
                             ('project-diagrams', ({'projectId': None, 'names': []},))):
            self._emit(signal, *args)
        return False

    def stop(self):
        if self._subscription is not None:
            subscription, self._subscription = self._subscription, None
            try:
                self.engine.unsubscribe(subscription)
            except Exception:
                pass  # the connection has gone, and the listener with it

    def connect(self, signal: str, callback: Callable) -> Callable[[], None]:
        """Call `callback` on the main loop for each notice of `signal` (`SIGNALS`): `hosts` with nothing,
        `models` with the host's id, `settings` with the keys, `rules` with the ids of the remembered answers
        added, changed or removed (a host removed takes its rules and tells only `hosts`), `roles` with the roles
        whose binding for every session changed and the profiles whose allowed models did, `jobs` with the job's
        progress or `{id}` (or
        `{REATTACHED: True}` once attached again, when every job is to be read again), `storage`
        with the message of a write the engine's store could not make, `recipes` with the ids of the recipes stored,
        replaced or deleted, `servers` with the ids of the outside MCP servers added, changed or removed, `http` with how the daemon's MCP over HTTP now is (`daemon/http`'s result),
        `folders` with nothing, when the granted folders changed (`notifications/folders/list_changed`, from any
        window or client, and once attached again), `imports` with `notifications/settings/import_waiting`'s
        `{importId, filename, waiting}`, when an import of the settings file leaves changes waiting for a window,
        `skills` with nothing, when a skill outside a project was switched or its scripts let run or not,
        `messages` with `notifications/agents/message`'s `{noticeId, title, body, contextId}`, an agent's message to the
        person, which whoever listens must answer (`answer_notice`); with nobody listening it is answered here.
        `changes` with `notifications/changes/reverted`'s `{contextId, runId, paths}`, when files a run changed were put
        back, by this window or another.
        `notes` with nothing, when a note agents keep between sessions was kept, changed, moved or forgotten, by an agent, by
        this window or another.
        `projects` with nothing, once the projects were read again (`reload_projects`).
        `project-plans` with `notifications/projectPlans/list_changed`'s `{projectId, planIds}`, when plans of a project, or which sessions work on
        them, changed.
        `project-diagrams` with `notifications/projectDiagrams/changed`'s `{projectId, names}`, when named diagrams of a project changed.
        `model_settings` with a host's id and a model, when this window changed the model's own settings
        (`model_settings_changed`): the engine sends no notice of those.
        Once attached again, `settings`, `rules`, `roles`, `servers`, `folders`, `skills` and `notes` are told as if everything
        they name had changed (`restart`).
        Returns the disconnecter."""
        self._listeners[signal].append(callback)

        def disconnect():
            if callback in self._listeners[signal]:
                self._listeners[signal].remove(callback)
        return disconnect

    def _emit(self, signal, *args):
        for callback in list(self._listeners[signal]):
            callback(*args)

    def _notice(self, item):
        method, params = item['method'], item['params']
        if method == own.PLAN_ASK and params.get('command'):
            self._emit('command-plan', params)
        elif method == own.PLAN_ASK:
            # The worker may ask before SendMessage hands back the task id.
            now = time.monotonic()
            self.plan_questions = {key: value for key, value in self.plan_questions.items() if value[0] > now}
            self.plan_questions[params['operationId']] = (now + 120, params)
            self._emit('plan')
        elif method == own.PLAN_USE:
            now = time.monotonic()  # this too may come before the task id
            self.plan_uses = {key: value for key, value in self.plan_uses.items() if value[0] > now}
            self.plan_uses[params['taskId']] = (now + 120, params)
            self._emit('plan')
        elif method == own.HOSTS_CHANGED:
            # What the host's models say may change with it (a key replaced): asked again.
            for host_id in params['hostIds'] or [host['id'] for host in self.hosts]:
                self.forget_models(host_id, registration=True)
            self.reload(noticed=True)
        elif method == own.MODELS_CHANGED:
            self.forget_models(params['hostId'])
            self._emit('models', params['hostId'])
        elif method == own.SETTINGS_CHANGED:
            if 'keys' in params:
                if MCP_MAX_TOOLS in params['keys']:
                    self.reload_tools()
                self._emit('settings', params['keys'])
            if 'rules' in params:
                self._emit('rules', params['rules'])
            if 'roles' in params or 'allowedModels' in params:
                self._emit('roles', params.get('roles', []), params.get('allowedModels', []))
        elif method == own.COLLECTIONS_CHANGED:
            self.reload_library()
        elif method == own.STORAGE_FAILED:
            self._emit('storage', params['message'])
        elif method == own.RECIPES_CHANGED:
            self._emit('recipes', params['recipeIds'])
        elif method == own.AGENTS_CHANGED:
            self._emit('agents', params['agentIds'])
        elif method == own.PROJECTS_CHANGED:
            self.reload_projects()
        elif method == own.PROJECT_PLANS_CHANGED:
            self._emit('project-plans', params)
        elif method == own.PROJECT_DIAGRAMS_CHANGED:
            self._emit('project-diagrams', params)
        elif method == own.SERVERS_CHANGED:
            self._emit('servers', params['serverIds'])
        elif method == own.FOLDERS_CHANGED:
            self._emit('folders')
        elif method == own.CHANGES_REVERTED:
            self._emit('changes', params)
        elif method == own.NOTES_CHANGED:
            self._emit('notes')
        elif method == own.SKILLS_CHANGED:
            self._emit('skills')
        elif method == own.TOOLS_CHANGED:
            self.reload_tools()
        elif method == HTTP_CHANGED:
            self._emit('http', params)
        elif method == own.IMPORT_WAITING:
            self._emit('imports', params)  # an import's changes that wait for a window (step 9, WP-229)
        elif method == own.MESSAGE:
            if self._listeners['messages']:
                self._emit('messages', params)
            else:  # a quick ask alone, or a window that closes: the daemon sends it in its turn
                self.answer_notice(params['noticeId'], 'none')
        else:
            self._emit('jobs', params)
        return False

    def answer_notice(self, notice_id: str, outcome: str):
        """Tell the engine what became of an agent's message (`notices/answer`), on a worker."""
        def work():
            try:
                self.engine.answer_notice({'noticeId': notice_id, 'outcome': outcome})
            except Exception:
                log.debug('What became of an agent\'s message could not be told', exc_info=True)
        try:
            self.services.control.submit(work)
        except RuntimeError:
            pass  # the workers are shut down: the engine sees the connection close

    # Reading.

    def host(self, host_id) -> Optional[dict]:
        return next((host for host in self.hosts if host['id'] == host_id), None)

    def default(self) -> Optional[dict]:
        """The default host, or the first with none marked."""
        return next((host for host in self.hosts if host['default']), self.hosts[0] if self.hosts else None)

    def type_of(self, host) -> HostType:
        """The type of a host record; with no host, a local server's (Ollama)."""
        provider = (host.get('provider') if host else None) or 'ollama'
        return self.types.get(provider, UNKNOWN)

    def capabilities(self, host) -> Capabilities:
        return self.type_of(host).capabilities

    def model_generation(self, host):
        """Also changes on a notice, before the worker brings the new host record."""
        if host and host.get('provider') == 'chatgpt':
            return host.get('session_generation'), self._forgotten.get(host['id'], 0)
        return None

    def current_models(self, host, generation):
        return generation is None or generation == self.model_generation(self.host(host['id']))

    def plan_list(self, host):
        saved = self.plan_lists.get(host['id'])
        if saved and host.get('session_generation') == saved[0] and time.monotonic() - saved[1] < MODEL_SECONDS:
            return saved[2]
        return None

    def model(self, host_id, name) -> Optional[dict]:
        """The copy of what `models/get` gave for the model, or None once it is `MODEL_SECONDS` old."""
        kept = self._models.get((host_id, name, self.model_generation(self.host(host_id))))
        return kept[1] if kept and time.monotonic() - kept[0] < MODEL_SECONDS else None

    def remember_model(self, host_id, name, found: dict, generation=None):
        if generation == self.model_generation(self.host(host_id)):
            self._models[(host_id, name, generation)] = (time.monotonic(), found)

    def model_settings_changed(self, host_id, name):
        """Tell this window's views that it changed the own settings of the model `name` (`modelSettings/set`)."""
        self._emit('model_settings', host_id, name)

    def forget_models(self, host_id=None, *, registration=False):
        """Drop the copies of the host's models (every host's, with none): they changed, or the user asked the host
        again."""
        self._models = {key: value for key, value in self._models.items() if host_id is not None and key[0] != host_id}
        if not registration:
            return
        for host in self.hosts:
            if host.get('provider') == 'chatgpt' and host_id in (None, host['id']):
                self._forgotten[host['id']] = self._forgotten.get(host['id'], 0) + 1

    # Calls, off the main loop.

    def lane(self, host) -> Any:
        """Where a call that may wait on `host` runs: its server's lane."""
        return host_key(host)

    @staticmethod
    def unloading_key(host, model):
        """The model on the server (its type at its address) `host` names, as `unloading` holds it; any record of
        that server gives the same key. None for an address that cannot be used."""
        try:
            return model_key(host, model)
        except ValueError:
            return None

    def call(self, call: Callable, done: Callable, *args):
        """Make `call(*args)` on a worker, then `done(result, error)` on the main loop."""
        return self.services.control.submit(self._work, call, done, args)

    def call_apart(self, lane: Any, call: Callable, done: Callable, *args):
        """`call`, for one that waits on a site of the network (a sign-in to an MCP server): in a lane of its own, so that
        no other call waits for it."""
        return self.services.lookups.submit(lane, self._work, call, done, args)

    @staticmethod
    def _work(call: Callable, done: Callable, args: tuple):
        result = error = None
        try:
            result = call(*args)
        except Exception as exc:
            error = exc
        GLib.idle_add(lambda: done(result, error) and False)

    def search(self, address: str, kind: Optional[str], call: Callable, params: dict,
               done: Callable) -> Callable[[], None]:
        """Make `call(params)`, a call that waits on the embedding host at `address` (a test search, a check of
        indexes' models), named so that it may be cancelled (`searchId`), in that server's lane; then
        `done(result, error)` on the main loop, unless it was stopped first. Returns the stop, which cancels the
        call in the engine, where it lets go of the host and of the model."""
        def submit(work):
            try:
                self.submit_for({'provider': kind or 'ollama', 'hostname': address}, work)
            except (ProviderError, TypeError, ValueError):  # an address that names no server: the call says why
                self.services.control.submit(work)
        return self._stoppable(submit, call, params, done)

    def ask_server(self, server_id: str, call: Callable, params: dict, done: Callable) -> Callable[[], None]:
        """`search`, for a call that waits on an outside MCP server: in a lane of that server's own."""
        return self._stoppable(lambda work: self.services.lookups.submit(('mcp', server_id), work), call, params, done)

    def repository(self, project_id: str, done: Callable) -> Callable[[], None]:
        """`search`, for how the repository of a project's main folder stands (`projects/repository`), which runs a program there: in
        a lane of the project's own, so that no other call waits for it."""
        return self._stoppable(lambda work: self.services.lookups.submit(('repository', project_id), work),
                               self.engine.project_repository, {'id': project_id}, done)

    def _stoppable(self, submit: Callable, call: Callable, params: dict, done: Callable) -> Callable[[], None]:
        search_id = str(uuid.uuid4())
        state = {'over': False}

        def work():
            result = error = None
            try:
                result = call(dict(params, searchId=search_id))
            except Exception as exc:
                error = exc

            def deliver():
                if not state['over']:
                    state['over'] = True
                    done(result, error)
                return False
            GLib.idle_add(deliver)
        submit(work)

        def stop():
            if state['over']:
                return
            state['over'] = True
            engine = self.engine

            def cancel():
                try:
                    engine.cancel_search({'searchId': search_id})
                except Exception:  # gone with the engine: so is the search
                    pass
            self.services.control.submit(cancel)
        return stop

    def wait_job(self, job_id: str, done: Callable) -> Callable[[], None]:
        """Call `done(job, error)` on the main loop once the job has ended, with its record as `jobs/get` gives it
        (None for one forgotten), or the error that kept it from being read. Returns what stops the waiting."""
        state = {'over': False}

        def finish(job, error):
            if state['over'] or (error is None and job is not None and job['state'] not in ENDED):
                return
            if job is None and error is None and state.get('reattached'):
                error = gone()
            state['over'] = True
            disconnect()
            done(job, error)

        def check():
            if not state['over']:
                self.call(self.engine.get_job, finish, {'id': job_id})

        def noticed(params):
            if params.get(REATTACHED):
                state['reattached'] = True
                check()
            elif params.get('id') == job_id and params.get('state', 'ended') not in ('queued', 'working'):
                check()
        disconnect = self.connect('jobs', noticed)
        check()

        def stop():
            state['over'] = True
            disconnect()
        return stop

    def submit_for(self, host, work: Callable, *args):
        """Run `work(*args)` in the lane of `host`'s server."""
        return self.services.lookups.submit(self.lane(host), work, *args)

    def shared(self, host, key, call: Callable, cancel=None) -> Future:
        """A future of `call()`, made in the lane of `host`'s server, or of the same call (`key`) being made: every
        asker gets its answer or its error. An asker whose `cancel` is cancelled is given `RequestCancelled` at
        once; a call whose askers have all done so before it begins is not made."""
        generation = self.model_generation(host)
        if generation is not None:
            key = host['id'], generation, key
        future: Future = Future()
        with self._lock:
            leader = key not in self._shared
            askers: list = self._shared.setdefault(key, [])
            askers.append(future)

        def given_up(*args):
            if not future.done():
                try:
                    future.set_exception(RequestCancelled())
                except Exception:
                    pass  # answered meanwhile
        if cancel is not None:
            if cancel.is_cancelled():
                given_up()
            else:
                cancel.connect(given_up)

        def make():
            with self._lock:
                if all(asker.done() for asker in askers):
                    self._shared.pop(key, None)
                    return  # nobody waits for it
            result = error = None
            try:
                if not self.current_models(host, generation):
                    raise RequestCancelled()
                result = call()
            except Exception as exc:
                error = exc
            with self._lock:
                self._shared.pop(key, None)
            for asker in askers:
                if asker.done():
                    continue
                try:
                    if not self.current_models(host, generation):
                        asker.set_exception(RequestCancelled())
                    elif error is not None:
                        asker.set_exception(error)
                    else:
                        asker.set_result(result)
                except Exception:
                    pass  # given up meanwhile
        if leader:
            self.submit_for(host, make)
        return future
