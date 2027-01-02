"""The engine's calls as the socket serves them: `initialize`, with the versions and the Agent Card, and the table
of every call the in-process engine has, each saying whether it writes.

Each call is the engine's own public call, with its records unchanged, but for `SendMessage`, whose result is
A2A's `SendMessageResponse` (the task under `task`) where the engine gives the bare task. A stream's items
are the engine's items as notifications; its response, `{reason}`, says why it ended. A2A's calls the engine
does not have answer with the error the specification gives them.
"""
import functools
import logging
import re
import threading
from typing import Any, Callable, Optional

from . import events as ev
from . import own
from . import records as rec
from ..project_models import unsaid
from .errors import (ExtendedAgentCardNotConfiguredError, ExtensionSupportRequiredError, InvalidParamsError,
                     PushNotificationNotSupportedError, UnsupportedOperationError, VersionNotSupportedError)
from .plan_work import KEPT_BY, KeptBack, untold
from .names import (A2A_VERSION, BRIDGE, BRIDGE_FORM, BRIDGE_FORMS, BRIDGE_MCP, CLIENT_KINDS, LIST_CHANGED, MCP,
                    PROTOCOL_VERSION, SESSIONS_CHANGED)
from ..mcp import server as mcp_server
from .server import READ, WINDOW, WRITE, Caller, McpSide, Method, Methods, Service, access_refusal

log = logging.getLogger(__name__)

BINDING = 'https://github.com/jackrabbithanna/tureen/protocol/binding/unix-jsonrpc/v1'

EVENT_NOTICE = ev.EVENT_NOTICE
TASK_NOTICE = 'notifications/task/update'
# The reason the engine closes a reader that fell behind (`feed.SLOW`; feed is not imported, for it needs GLib).
SLOW = 'slow'
# The reason it closes a reader whose function raised (`feed.ERROR`).
ERROR = 'error'

SKILLS = {
    'chat': 'A chat turn with one model, with thinking, tools and knowledge sources',
    'generate': 'A single response from one model, with no history',
    'comparison': 'One prompt to two to four models side by side',
    'conversation': 'Two models talking to each other in turns',
    'decision': 'Questions answered about a text or an image, as structured data',
    'image': 'An image generated from a prompt',
    'agent': 'An agent working on a task with tools',
    'recipe': 'A recipe run with its variables',
    'tool': 'One tool called with its arguments',
}
MODES_IN = ['text/plain', 'image/png', 'image/jpeg', 'image/webp']
MODES_OUT = ['text/plain', 'application/json', 'image/png']
VERSION = re.compile(r'(\d+)\.(\d+)')


def agent_card(kinds, address: str, version: str) -> dict:
    """The smallest card A2A allows: one skill for each kind of run `kinds` names."""
    card = {
        'name': 'Tureen',
        'description': "Tureen's engine: runs of local and remote models, followed as AG-UI events",
        'supportedInterfaces': [{'url': address, 'protocolBinding': BINDING, 'protocolVersion': A2A_VERSION}],
        'version': version,
        'capabilities': {'streaming': True, 'pushNotifications': False, 'extendedAgentCard': False,
                         'extensions': [{'uri': rec.EXT, 'description': "Tureen's request records and calls",
                                         'required': True}]},
        'defaultInputModes': MODES_IN,
        'defaultOutputModes': MODES_OUT,
        'skills': [{'id': kind, 'name': kind, 'description': SKILLS.get(kind, kind), 'tags': [kind]}
                   for kind in kinds],
    }
    return rec.check('AgentCard', card)


def _version(text) -> Optional[tuple]:
    if not isinstance(text, str):
        return None
    found = VERSION.fullmatch(text)
    return (int(found.group(1)), int(found.group(2))) if found else None


def _major(text: str) -> int:
    return int(text.split('.')[0])


def _refused_version(name: str, given, served: str, data: dict):
    return VersionNotSupportedError(f'{name} {given!r} is not served; this daemon speaks {served}', data)


def check_versions(params: dict) -> None:
    """Refuse another major version of A2A or AG-UI, or another version of this binding; serve a newer minor.

    Checked before anything else in `initialize`, so that a client of another version always learns this
    daemon's, in the error's data, whatever else it sends. A version that cannot be read as Major.Minor is
    refused as another version: nothing shows the client speaks one that is served.
    """
    if params.get('protocolVersion') != PROTOCOL_VERSION:
        raise _refused_version('Version of the binding', params.get('protocolVersion'), PROTOCOL_VERSION,
                               {'protocolVersion': PROTOCOL_VERSION})
    service = params.get('serviceParameters', {})
    if not isinstance(service, dict) or not all(isinstance(value, str) for value in service.values()):
        raise InvalidParamsError('serviceParameters holds strings', {'path': ['serviceParameters']})
    # A2A: a client that names no version speaks 0.3.
    given = service.get('A2A-Version', '0.3')
    a2a = _version(given)
    if a2a is None or a2a[0] != _major(A2A_VERSION):
        raise _refused_version('A2A', given, A2A_VERSION, {'A2A-Version': A2A_VERSION})
    ag_ui = params.get('agUiProtocolVersion')
    if ag_ui is not None:
        found = _version(ag_ui)
        if found is None or found[0] != _major(ev.PROTOCOL_VERSION):
            raise _refused_version('AG-UI', ag_ui, ev.PROTOCOL_VERSION, {'agUiProtocolVersion': ev.PROTOCOL_VERSION})


def check_extensions(params: dict) -> None:
    """A2A: a client that does not declare an extension the card marks required is refused."""
    service = params.get('serviceParameters', {})
    extensions = [uri.strip() for uri in service.get('A2A-Extensions', '').split(',')]
    if rec.EXT not in extensions:
        raise ExtensionSupportRequiredError(f'The extension {rec.EXT} is required', {'uri': rec.EXT})


def _client(params: dict) -> dict:
    info = params.get('clientInfo')
    if not isinstance(info, dict) or set(info) - {'name', 'version', 'kind'}:
        raise InvalidParamsError('clientInfo has name, version and kind', {'path': ['clientInfo']})
    for key in ('name', 'version'):
        if not isinstance(info.get(key), str) or not info[key]:
            raise InvalidParamsError(f'clientInfo.{key} is a string', {'path': ['clientInfo', key]})
    if info.get('kind') == MCP:
        raise InvalidParamsError('clientInfo.kind: an MCP client does not use the engine\'s handshake; it connects '
                                 'through tureen mcp, and the daemon gives that connection the mcp profile itself',
                                 {'path': ['clientInfo', 'kind']})
    if info.get('kind') not in CLIENT_KINDS:
        raise InvalidParamsError(f'clientInfo.kind is one of {", ".join(CLIENT_KINDS)}',
                                 {'path': ['clientInfo', 'kind']})
    return info


def _unsupported(error) -> Callable:
    def call(_caller, _params):
        raise error
    return call


def _kept_back(engine, caller: Caller) -> Callable[..., Optional[KeptBack]]:
    """For one call or stream: what is kept from this caller of the log of a run, by its id; None for nothing. It is the calls of the plan tools, kept from a marked connection
    that may not read the plans of that run's project (`Engine._plans_kept_back`). They are known by the run's whole log: by its `rows` where the call has read them all, else by
    the few events the store is asked for as they are needed."""
    kept = engine._plans_kept_back(caller)

    def of_run(run_id: Any, rows: Optional[list] = None) -> Optional[KeptBack]:
        if kept is None or not isinstance(run_id, str) or not kept(run_id):  # what is no id is the engine's to refuse
            return None
        return KeptBack(functools.partial(engine.run_store.outline_events, run_id, KEPT_BY) if rows is None else lambda: [row['event'] for row in rows])
    return of_run


def _told(caller: Caller, value: Any, kept: Optional[Callable[[Any], Any]] = None) -> Any:
    """What a run's records and events hold, as this caller is given it: a marked connection, a program an agent started, nothing of a task of a project's plan
    (`plan_work.untold`), and where `kept` is given, first what that leaves of it (`plan_work.KeptBack`)."""
    return untold(kept(value) if kept is not None else value) if caller.marked else value


def _events_for(engine, caller: Caller, params: Any) -> list:
    rows = engine.read_events(params)
    kept = _kept_back(engine, caller)(params.get('taskId'))
    return _told(caller, rows, kept.rows if kept is not None else None)


def _task_for(engine, caller: Caller, task: dict, kept_back: Optional[Callable] = None) -> dict:
    kept = (kept_back or _kept_back(engine, caller))(task['id'])
    return _told(caller, task, kept.task if kept is not None else None)


def _tasks_for(engine, caller: Caller, page: dict) -> dict:
    kept_back = _kept_back(engine, caller)
    return {**page, 'tasks': [_task_for(engine, caller, task, kept_back) for task in page['tasks']]}


def _event_of(kept: KeptBack, item: dict) -> dict:
    return {**item, 'event': kept.event(item['event'])}


def _update_of(kept: KeptBack, item: dict) -> dict:
    return {**item, 'update': kept.update(item['update'])}


def _stream(engine, subscribe, notice, key, of) -> Callable:
    """A subscription to a run, which `params` name by `key`; `of(kept, item)` is an item of it without what is kept back."""
    def call(caller, params, stream):
        kept = _kept_back(engine, caller)(params.get(key) if isinstance(params, dict) else None)
        left = functools.partial(of, kept) if kept is not None else None
        def closed(record):
            if record['reason'] == SLOW:
                stream.drop(SLOW)
            else:
                stream.end({'reason': record['reason']})
        def replayed(count):
            stream.opened['replayed'] = count  # sent in the opened notice: a client counts only what follows
        subscription = subscribe(params, lambda item: stream.notify(notice, _told(caller, item, left)), closed,
                                 request_id=stream.request_id, replayed=replayed)
        return lambda: engine.unsubscribe(subscription)
    return call


# Tureen's own calls on sessions, drafts and artifacts, hosts, models, jobs, settings, rules, roles, recipes, saved
# agents, skills, outside MCP servers, granted folders and knowledge, by class
# (engine-protocol.md, "The calls, written out").
OWN_ACCESS = {
    'hosts/status': WINDOW, 'hosts/signIn': WINDOW, 'hosts/finishSignIn': WINDOW,
    'hosts/giveUpSignIn': WINDOW, 'hosts/signOut': WINDOW, 'hosts/reviewUsage': WINDOW,
    # What is asked of a plan's use is the person's to choose at the window, and what ends with a window its own to ask.
    'hosts/planUse': WINDOW, 'plans/ending': WINDOW,
    'plans/prepare': WRITE, 'plans/answer': WRITE,
    'sessions/get': READ, 'sessions/overview': READ, 'sessions/list': READ, 'sessions/search': READ,
    # A session's own settings are a window's to change for any session, a command's for a command's session alone
    # (`sessions.settings_refusal`): the call is told who asks, as the session's role and allowed-model calls are.
    'sessions/context': READ, 'sessions/plan': READ, 'sessions/planDocument': READ,
    'sessions/diagrams': READ, 'sessions/diagram': READ, 'runs/outline': READ,
    'sessions/clearPlanDocument': WRITE, 'sessions/restorePlanDocument': WRITE, 'sessions/compact': WRITE,
    'sessions/undoCompact': WRITE,
    # It writes nothing, but sends a chat and a draft to a host at a person's word: the window's, whose button it is.
    'sessions/countTokens': WINDOW,
    # What instructions a run was sent and the next would be: the person's own words and files in them, shown in the window. No
    # command reads them, an agent's own among them, and no outside client.
    'runs/instructions': WINDOW, 'runs/instructionsPreview': WINDOW,
    # What the person had in view is the window's to say, and what asks for a look, over the whole history, its own to ask.
    'sessions/seen': WINDOW, 'sessions/attention': WINDOW,
    # What a move to a project would change, asked by the window's question before it.
    'sessions/moveEffects': WINDOW,
    'sessions/export': WRITE, 'sessions/update': WRITE, 'sessions/deleteAll': WINDOW,
    'drafts/list': READ, 'drafts/get': READ, 'drafts/save': WRITE, 'drafts/delete': WRITE,
    'artifacts/read': READ, 'artifacts/write': WRITE,
    'hosts/list': READ, 'hosts/get': READ, 'hosts/address': WINDOW, 'hosts/test': READ, 'hosts/add': WINDOW,
    'hosts/update': WINDOW, 'hosts/delete': WINDOW,
    # As `hosts/test`: it writes nothing and keeps nothing, and a person asks for it by a command too.
    'hosts/account': READ,
    'models/list': READ, 'models/get': READ, 'models/resolve': READ, 'models/running': READ, 'models/unload': WRITE,
    'models/load': WRITE, 'models/pull': WRITE, 'models/delete': WINDOW,
    'jobs/list': READ, 'jobs/get': READ, 'jobs/cancel': WRITE,
    'settings/get': READ, 'settings/set': WINDOW, 'settings/clear': WINDOW, 'rules/list': READ, 'rules/delete': WINDOW,
    'rules/addNever': WINDOW,
    # The settings file: Read, so that a command the agent started may make it (step 9, WP-227). It stores the file as
    # an artifact no run takes, let go as `sessions/export`'s is, and holds nothing the Read calls do not give.
    'settings/export': READ,
    # Importing it (WP-228): a command may, a marked one not; what is not harmless only waits, and is the window's to
    # confirm, as it is the window's to set; and to list, as an import's changes name the hosts and servers it adds.
    'settings/import': WRITE, 'settings/imports': WINDOW, 'settings/confirmImport': WINDOW,
    # A model's own settings: anyone may read them; a command may change them (`tureen settings model`), and a marked one
    # not: a context size is the person's, never written by a run.
    'modelSettings/get': READ, 'modelSettings/set': WRITE,
    'tools/list': READ,
    # A value for every session is the window's alone; a session's own is any writer's (`engine.roles`).
    'roles/list': READ, 'roles/set': WRITE, 'roles/clear': WRITE, 'allowedModels/list': READ,
    'allowedModels/set': WRITE,
    # A command the agent started may read and check recipes, as it may read sessions; storing one writes.
    'recipes/list': READ, 'recipes/get': READ, 'recipes/check': READ, 'recipes/put': WRITE, 'recipes/delete': WRITE,
    'recipes/import': WRITE,
    # Saved agents (step 11) as recipes, but that only the window stores one as the person set it, not narrowed: an
    # import, which only narrows and tightens, is any writer's.
    'agents/list': READ, 'agents/get': READ, 'agents/put': WINDOW, 'agents/delete': WRITE, 'agents/import': WRITE,
    # What outside clients may start, as the window that sets it shows it (WP-360).
    'agents/forClients': WINDOW,
    # Projects (step 23): anyone may read them; only the window makes, changes or deletes one, for what a project allows its
    # runs do. Moving a session to one is the window's too (`projects.move_refusal`).
    'projects/list': READ, 'projects/get': READ, 'projects/put': WINDOW, 'projects/delete': WINDOW,
    'projects/usedFolders': WINDOW, 'projects/fromFolders': WINDOW,
    # The plans and the costs are in what `sessions/plan` and `events/read` give anyone. The repository's look starts a program and
    # names files of a folder the caller's run may not have: it writes nothing, and is WRITE so that a marked connection is refused it.
    'projects/overview': READ, 'projects/repository': WRITE,
    # The plans of a project (step 25): anyone may read those of every project but a program an agent started, which the engine refuses the plans its run is not given
    # (`Engine._plans_refusal`, WP-473); only the window may change them, and read and write what is the person's of them.
    'projectPlans/list': READ, 'projectPlans/get': READ, 'projectPlans/put': WINDOW, 'projectPlans/delete': WINDOW,
    'projectPlans/version': READ, 'projectPlans/write': WINDOW, 'projectPlans/restore': WINDOW, 'projectPlans/approve': WINDOW,
    'projectPlans/takeBack': WINDOW, 'projectPlans/changeTasks': WINDOW, 'projectPlans/copySession': WINDOW,
    'projectPlans/text': WINDOW, 'projectPlans/keepText': WINDOW, 'projectPlans/changeComments': WINDOW,
    'projectPlans/sendComments': WINDOW,
    # So are its named diagrams, which `sessions/diagram` and `sessions/diagrams`, that anyone may read, never give.
    'projectDiagrams/list': WINDOW, 'projectDiagrams/get': WINDOW, 'projectDiagrams/remove': WINDOW,
    # Skills outside a project (step 13): a command may switch one, as `tureen skills on` does, and a marked one not, so
    # that no agent's own command switches a skill on, lets its scripts run, removes one or brings one in.
    'skills/list': READ, 'skills/get': READ, 'skills/update': WRITE, 'skills/remove': WRITE,
    'skills/unpack': WRITE, 'skills/fetch': WRITE, 'skills/check': WRITE, 'skills/preview': WRITE, 'skills/install': WRITE,
    'skills/discard': WRITE,
    'skillsmp/status': READ, 'skillsmp/setToken': WINDOW, 'skillsmp/search': WRITE,
    # Outside MCP servers: anyone may read the list; only the window may change it, as it does hosts.
    'servers/list': READ, 'servers/get': READ, 'servers/add': WINDOW, 'servers/update': WINDOW,
    'servers/remove': WINDOW, 'servers/accept': WINDOW, 'servers/setTool': WINDOW,
    # That a tool may be used in chats is the person's word at the window, and nobody else's (WP-463).
    'servers/trustTool': WINDOW,
    # A test starts the program it is given; a server's log may hold what it was given: the window's alone too.
    'servers/test': WINDOW, 'servers/log': WINDOW, 'servers/resources': WINDOW, 'servers/readResource': WINDOW,
    'servers/prompts': WINDOW, 'servers/getPrompt': WINDOW, 'servers/completePrompt': WINDOW,
    # Only a person at the window signs in to a server, and out of it (WP-358).
    'servers/signIn': WINDOW, 'servers/giveUpSignIn': WINDOW, 'servers/signOut': WINDOW,
    # The folders granted to the agent: anyone may read the list; only the window may change it.
    'folders/list': READ, 'folders/add': WINDOW, 'folders/update': WINDOW, 'folders/remove': WINDOW,
    # The titles of the sessions with an unfinished run in a folder, for the person at the window: told to no command and no agent.
    'folders/workers': WINDOW,
    'workspace/files': WINDOW, 'workspace/export': WINDOW,
    # What the file tools changed: anyone may read it; the window and the person's terminal (`tureen revert`, WP-377) may
    # put a change back, and a command an agent runs never.
    'changes/list': READ, 'changes/diff': READ, 'changes/revert': WRITE,
    # The notes agents keep between sessions: the person's alone (step 17, WP-375). The list writes nothing, and is WRITE so
    # that a marked connection is refused it: `tureen memory list` reads it from the person's terminal, and a command an
    # agent runs may not, for an agent reads the notes of its own folder, by its own tool.
    'notes/list': WRITE, 'notes/add': WINDOW, 'notes/change': WINDOW, 'notes/forget': WINDOW, 'notes/forgetAll': WINDOW,
    'collections/list': READ, 'collections/get': READ, 'collections/create': WRITE, 'collections/update': WRITE,
    'collections/build': WRITE, 'collections/remove': WRITE, 'collections/delete': WRITE,
    'collections/search': READ, 'collections/check': READ, 'collections/cancelSearch': READ,
    'documents/list': READ, 'documents/get': READ, 'documents/update': WRITE, 'documents/delete': WRITE,
    'documents/media': READ, 'documents/extract': WRITE, 'documents/fetch': WINDOW, 'documents/preview': READ,
    'documents/import': WRITE, 'documents/saveWeb': WRITE, 'documents/discard': WRITE,
    'indexes/list': READ, 'indexes/create': WRITE, 'indexes/build': WRITE, 'indexes/delete': WRITE,
    'indexes/chunks': READ, 'indexes/chunkIds': READ, 'indexes/vector': READ, 'indexes/check': READ,
    # It writes nothing, and asks nothing outside this computer.
    'diagrams/draw': READ,
    'notices/get': WINDOW, 'notices/settle': WINDOW, 'notices/answer': WINDOW, 'storage/retry': WINDOW}


def may_call(method: str, caller: Caller) -> bool:
    """Whether the server would let `caller` make this call of Tureen's own."""
    return access_refusal(OWN_ACCESS[method], caller) is None


def _own(engine, name) -> Callable:
    call = getattr(engine, name)
    return lambda _caller, params: call(params)


def own_methods(engine, holder_of: Callable = lambda caller: None) -> list:
    """Tureen's own calls: each is the engine's call of `own.CALLS`."""
    held = {'hosts/signIn', 'hosts/giveUpSignIn', 'hosts/finishSignIn', 'sessions/compact', 'plans/prepare', 'plans/answer',
            'plans/ending', 'hosts/planUse', 'projectPlans/put', 'projectPlans/copySession',
            'projectPlans/sendComments'}
    owned = {'artifacts/write': engine._write_artifact, 'documents/extract': engine._extract,
             'documents/fetch': engine._fetch, 'documents/preview': engine._read_preview,
             'documents/media': engine._document_media, 'documents/discard': engine._discard_preview,
             'documents/import': engine._import, 'documents/saveWeb': engine._save_web,
             'collections/search': engine._search, 'indexes/check': engine._check,
             'servers/resources': engine._list_resources, 'servers/readResource': engine._read_resource,
             'servers/prompts': engine._list_prompts, 'servers/getPrompt': engine._get_prompt,
             'servers/completePrompt': engine._complete_prompt,
             # How many notes a project has is told to none that is refused the notes themselves (WP-438), nor is what the person
             # wrote of it (WP-442): a command Tureen's agent started.
             'projects/list': lambda params, caller: engine.list_projects(params, may_call('notes/list', caller)),
             'projects/get': lambda params, caller: engine.get_project(params, may_call('notes/list', caller)),
             'projects/repository': engine._project_repository,
             'projectPlans/list': lambda params, caller: engine.list_project_plans(params, holder_of(caller), caller),
             'projectPlans/get': lambda params, caller: engine.get_project_plan(params, holder_of(caller), caller),
             'projectPlans/version': engine.project_plan_version,
             'sessions/get': lambda params, caller: _unplanned(caller, _asks_for(caller, engine.get_session(params))),
             'sessions/list': lambda params, caller: _unplanned_page(caller, engine.list_sessions(params)),
             'sessions/context': engine.session_context,
             'collections/cancelSearch': engine._cancel_search,
             'sessions/update': lambda params, caller: _unplanned(caller, engine.update_session(params, caller)),
             'drafts/get': lambda params, caller: _unplanned(caller, engine.get_draft(params)),
             'drafts/save': engine.save_draft,
             'roles/set': engine.set_role,
             'roles/clear': engine.clear_role, 'allowedModels/set': engine.set_allowed_models,
             'recipes/check': engine.check_recipe, 'recipes/put': engine.put_recipe,
             'recipes/import': engine.import_recipe, 'skills/unpack': engine._unpack_skills,
             'skills/fetch': engine._fetch_skills, 'skills/preview': engine._preview_skill, 'skills/install': engine._install_skills,
             'skills/discard': engine._discard_skills}
    made = [Method(method, OWN_ACCESS[method], _own(engine, name)) for method, name in own.CALLS.items()
            if method not in owned and method not in held]
    made.extend(Method(method, OWN_ACCESS[method],
                       lambda caller, params, call=getattr(engine, own.CALLS[method]): call(params, holder_of(caller)))
                for method in held)
    # An upload, a preview, a named search and a named read of a server are their connection's: only it may use them,
    # and they are dropped when it closes (`EngineService.attached`). A role's binding and the allowed models for every session are the
    # window's to set, a session's own (and its settings) a window's or, for a command's session, a command's: the
    # call is told who asks, as is one that reads a project's plans. A recipe is checked for the profile
    # its run would have from the caller.
    return made + [Method(method, OWN_ACCESS[method], lambda caller, params, call=call: call(params, caller))
                   for method, call in owned.items()]


def _run_for(engine, caller: Caller, run: Optional[dict], kept_back: Optional[Callable] = None) -> Optional[dict]:
    """A run's row as this caller is given it: what the run was sent for (`project_models.SENT`) holds the addresses of hosts, which are a window's to read."""
    if run is None or caller.kind == 'window' and not caller.marked:
        return run
    kept = (kept_back or _kept_back(engine, caller))(run['id'], run.get('events'))
    return _told(caller, {**run, 'request': unsaid(run['request'])}, kept.run if kept is not None else None)


def _page_for(engine, caller: Caller, page: dict) -> dict:
    kept_back = _kept_back(engine, caller)
    return {**page, 'runs': [_run_for(engine, caller, run, kept_back) for run in page['runs']]}


def _unplanned(caller: Caller, record: Optional[dict]) -> Optional[dict]:
    """A session or a draft as this caller is given it: to a marked connection, a program an agent started, it says neither that it works on a plan of a project
    nor how that is sent and what for, whichever plans that program may read."""
    if record is None or not caller.marked:
        return record
    told = {name: value for name, value in record.items() if name not in ('planId', 'planSent', 'planWork', 'nextWork', 'planTaskWas')}
    if told.get('settings'):
        told['settings'] = {name: value for name, value in told['settings'].items() if name not in (rec.DRAFT_CARRIES, rec.DRAFT_REVIEWS)}
    return told


def _unplanned_page(caller: Caller, page: dict) -> dict:
    return {**page, 'sessions': [_unplanned(caller, session) for session in page['sessions']]}


def _asks_for(caller: Caller, session: Optional[dict]) -> Optional[dict]:
    """A session as this caller is given it, where it asked what a model would be asked about (`asks`): a window has all of it; a command the person typed
    what its words say of what the model is judged by (`project_models.body`), so a host's name only where that is of another model; and a marked
    connection, a program an agent started, that something is asked and nothing of what was kept."""
    if session is None or 'asks' not in session or caller.kind == 'window' and not caller.marked:
        return session

    def given(item: dict) -> dict:
        if caller.marked:
            return {key: item[key] for key in ('role', 'hostId', 'model')}
        was = item['was']
        same = (was['hostId'], was['model']) == (item['hostId'], item['model'])
        return {**item, 'was': {key: value for key, value in was.items() if key != 'hostName' or not same}}
    return {**session, 'asks': [given(item) for item in session['asks']]}


def engine_methods(engine, holder_of: Callable = lambda caller: None) -> list:
    """Every call the in-process engine has, and A2A's others answered as the specification says. `holder_of(caller)`
    is the connection's holder (`Engine.holder`): the starter of its runs, and of the sessions it asks not to keep;
    None for a marked one."""
    no_push = PushNotificationNotSupportedError('Push notifications are not supported')
    return [
        Method('SendMessage', WRITE,
               lambda caller, params: {'task': engine.send(params, caller.profile, holder_of(caller))}),
        Method('GetTask', READ, lambda caller, params: _task_for(engine, caller, engine.get_task(params))),
        Method('ListTasks', READ, lambda caller, params: _tasks_for(engine, caller, engine.list_tasks(params))),
        Method('CancelTask', WRITE, lambda _caller, params: engine.cancel_task(params)),
        Method('SubscribeToTask', READ, _stream(engine, engine.subscribe_task, TASK_NOTICE, 'id', _update_of), stream=True),
        Method('events/subscribe', READ, _stream(engine, engine.subscribe_events, EVENT_NOTICE, 'taskId', _event_of), stream=True),
        Method('runs/pause', WRITE, lambda _caller, params: engine.pause(params)),
        Method('runs/stopSubagent', WRITE, lambda _caller, params: engine.stop_subagent(params)),
        Method('runs/get', READ, lambda caller, params: _run_for(engine, caller, engine.get_run(params))),
        Method('events/read', READ, functools.partial(_events_for, engine)),
        Method('sessions/read', READ, lambda caller, params: _page_for(engine, caller, engine.read_session(params))),
        Method('sessions/delete', WRITE, lambda _caller, params: engine.delete_session(params)),
        Method('SendStreamingMessage', WRITE,
               _unsupported(UnsupportedOperationError('Send the message, then subscribe to the task'))),
        Method('CreateTaskPushNotificationConfig', WRITE, _unsupported(no_push)),
        Method('GetTaskPushNotificationConfig', READ, _unsupported(no_push)),
        Method('ListTaskPushNotificationConfigs', READ, _unsupported(no_push)),
        Method('DeleteTaskPushNotificationConfig', WRITE, _unsupported(no_push)),
        Method('GetExtendedAgentCard', READ, _unsupported(
            ExtendedAgentCardNotConfiguredError('There is no extended card: the card comes with initialize'))),
    ]


def _change(caller: Caller, notify, item: dict):
    """A change told to a connection: a write the store could not make only to one that may write; an import's
    changes that wait only to a window, whose alone they are to confirm, and so an agent's message to the person and that a
    note, a project's plan or a project's diagram changed, which no marked one is told either."""
    if item['method'] in (own.STORAGE_FAILED, own.NOTES_CHANGED, own.PROJECT_PLANS_CHANGED, own.PROJECT_DIAGRAMS_CHANGED) and caller.marked:
        return
    if item['method'] in (own.IMPORT_WAITING, own.MESSAGE, own.NOTES_CHANGED, own.PROJECT_PLANS_CHANGED, own.PROJECT_DIAGRAMS_CHANGED) and caller.kind != 'window':
        return
    notify(item['method'], item['params'])


class EngineService(Service):
    """The engine behind a socket: its calls, Tureen's own, and `notifications/tasks/list_changed` and
    `notifications/sessions/list_changed` to every connection. A connection that may write has a holder
    (`Engine.holder`): it starts runs, answers the ones it started, counts as attached while open, and, for a
    command, holds the sessions its runs make that are not kept, each deleted once its run has ended and the
    connection has closed."""

    def __init__(self, engine, address: str, version: str):
        self.engine = engine
        self._holders: dict = {}  # id(caller) -> (caller, Holder), while the command's connection is open
        self._holders_lock = threading.Lock()
        self.methods = Methods(engine_methods(engine, self._holder_of) + own_methods(engine, self._holder_of))
        # The card offers the kinds a client's message may name: a compact is the engine's to start (`records.COMPACT`).
        self.card = agent_card([name for name in rec.KINDS if name != rec.COMPACT and engine.kind(name) is not None],
                               address, version)
        self.version = version
        # The MCP server's second-form sessions, one for each client name, shared by every bridged connection.
        self.mcp_sessions = mcp_server.Sessions()

    def initialize(self, params: Any, marked: bool, pid: int) -> tuple:
        if not isinstance(params, dict):
            raise InvalidParamsError('The params are a JSON object')
        check_versions(params)
        unknown = set(params) - {'protocolVersion', 'clientInfo', 'serviceParameters', 'agUiProtocolVersion'}
        if unknown:
            raise InvalidParamsError(f'No field {sorted(unknown)[0]!r}', {'path': [sorted(unknown)[0]]})
        check_extensions(params)
        info = _client(params)
        caller = Caller(info['kind'], CLIENT_KINDS[info['kind']], marked, pid, info['name'], info['version'])
        result = {'protocolVersion': PROTOCOL_VERSION,
                  'serverInfo': {'name': 'tureen', 'version': self.version},
                  'serviceParameters': {'A2A-Version': A2A_VERSION, 'A2A-Extensions': rec.EXT},
                  'agUiProtocolVersion': ev.PROTOCOL_VERSION,
                  'agentCard': self.card}
        return caller, result

    def bridge(self, opening: dict, marked: bool, pid: int) -> tuple:
        """`tureen mcp`'s opening (`names.BRIDGE`): a caller of kind and profile `mcp`, which the daemon gives here
        and no client can claim (`_client`). No engine call is served to it and no notice is sent; its lines go to the
        service's MCP side (`Service.mcp`). Nothing to end."""
        if opening.get(BRIDGE) != BRIDGE_MCP or opening.get(BRIDGE_FORM) not in BRIDGE_FORMS:
            raise InvalidParamsError(f'No bridge {opening.get(BRIDGE)!r} of form {opening.get(BRIDGE_FORM)!r} is served')
        version = opening.get('version')
        if not isinstance(version, str) or not version:
            raise InvalidParamsError('The bridge names its version')
        caller = Caller(MCP, MCP, marked, pid, 'tureen mcp', version)
        return caller, {BRIDGE_FORM: opening[BRIDGE_FORM], 'version': self.version}, None

    def mcp(self, caller: Caller, send) -> McpSide:
        """The MCP server for a bridged connection (`mcp.server`), given this engine and the second form's sessions
        by client name, which every connection shares."""
        return mcp_server.Connection(self.engine, caller, send, self.version, self.mcp_sessions)

    def _holder_of(self, caller: Caller):
        with self._holders_lock:
            found = self._holders.get(id(caller))
        return found[1] if found is not None and found[0] is caller else None

    def attached(self, caller: Caller, notify, close) -> Optional[Callable[[], None]]:
        def closed(record):
            # A connection that missed notices cannot know what changed: it is closed, and opens again.
            if record['reason'] in (SLOW, ERROR):
                close(record['reason'])
        try:
            listener = self.engine.listen(lambda item: notify(LIST_CHANGED, item), closed)
            sessions = self.engine.listen_sessions(lambda item: notify(SESSIONS_CHANGED, item), closed)
            changes = self.engine.listen_changes(functools.partial(_change, caller, notify), closed)
        except UnsupportedOperationError:
            return None  # the engine has stopped: there is nothing to be told of
        self.engine._import_owner(caller)  # who may hold skills of an archive, until it is detached
        # A connection that may write is known to the engine as a holder: who starts a run and may answer it beside
        # a window, who is attached to be asked, and a command's sessions not kept. A marked one may only read.
        holder = None if caller.marked else self.engine.holder(caller.kind)
        if holder is not None:
            if caller.kind in ('window', 'command'):
                holder.notify = notify
            with self._holders_lock:
                self._holders[id(caller)] = (caller, holder)

        def detach():
            if holder is not None:
                with self._holders_lock:
                    self._holders.pop(id(caller), None)
                # The runs it started and the sessions it asked not to keep, whose runs have ended; and the questions
                # nobody can now be told of.
                self.engine.let_go(holder)
            self.engine.unsubscribe(listener)
            self.engine.unsubscribe(sessions)
            self.engine.unsubscribe(changes)
            self.engine._sweep_uploads(owner=caller)  # what this connection was uploading
            self.engine._sweep_previews(owner=caller)  # and holding for review
            self.engine._sweep_imports(owner=caller)  # and the skills of archives it was
            self.engine._cancel_searches(owner=caller)  # and searching
        return detach
