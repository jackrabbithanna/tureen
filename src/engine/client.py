"""The engine over the socket: `EngineClient` has the in-process `Engine`'s calls, with the same arguments, results,
refusals and subscriptions, made to a daemon through a `connection.Connection`. A view given one cannot tell.

A call is the socket's call, its refusal raised as the engine's `EngineError` with the same code, message and
data; `send` gives the task, taken out of `SendMessage`'s `{task}`. Every call has a deadline: `TIMEOUTS`, or
`CALL_SECONDS`, or the caller's `timeout`. One not answered in time raises `CallTimedOut`; the daemon may still
have done it, nothing is cancelled, and its late answer is dropped.

A subscription is a stream the daemon has taken (it says so, or answers); a refusal is raised from the call, as
in process. Its items and its closing record are the engine's: each item names the subscription by
`requestId`, and `closed` gets `{requestId, taskId, reason}` (`{requestId, reason}` for `listen`) after the
last `deliver`. As in process, each subscription has a thread of its own that calls `deliver` in order and
then `closed` once (`feed.Outbox`), never two calls at once, and nothing is delivered once `unsubscribe` has
returned but the item already being handed over. The connection's reader only puts into that thread's queue;
a `deliver` that lets `queue_limit` live items pile up is closed `slow`, its stream cancelled, and joins again
by number, as from the engine. As in the engine, the replay does not count: the opened notice says how many
items come first from the log (`replayed`), and those are held whatever their number, so memory during a
replay is bounded by the run's size, as the engine's own queue is. Items that come before the notice wait for
it, outside the queue. The reasons are the engine's (`finished`, `unsubscribed`, `deleted`, `slow`,
`error`, `stopped`, `unclosed`) and `lost`: the connection went, and the stream is truncated. `close` ends
every subscription `stopped`, as the engine's `stop` does.

A lost connection fails every call still waiting with `ConnectionClosed`, closes every subscription and
listener `lost`, and leaves the client unusable: every call then raises `ConnectionClosed`. Nothing joins
again by itself; `on_lost` is where the window attaches a new client, unless the daemon said, before it went, that a
later version took it over (`exiting`).
"""
import functools
import logging
import threading
from typing import Any, Callable, Optional, Sequence

from .attach import EXITING, HTTP, HTTP_CHANGED, HTTP_TOKEN, NEW_HTTP_TOKEN, attach
from .connection import CALL_SECONDS, Connection, ConnectionClosed, hello
from .errors import EngineError
from .feed import ERROR, LOST, SLOW, STOPPED, UNSUBSCRIBED, Outbox
# The names alone: the engine's calls bring the records' schemas, the knowledge library and the providers.
from .names import PLAN_ASK, PLAN_USE, CHANGES, CLIENT_KINDS, DELETE_ALL_SECONDS, LIST_CHANGED, SESSIONS_CHANGED

log = logging.getLogger(__name__)

# How many items a subscription's `deliver` may have waiting before it is closed `slow`: the engine's limit.
QUEUE_LIMIT = 2000
# The engine's waits, which a call's deadline must outlast: a cancel waits up to `engine.HOLD_SECONDS` for a kind
# keeping what it has, and a deleted session's runs are stopped within `engine.STOP_SECONDS`; then each writes.
# Not imported: the engine's module brings the stores with it. A test holds them to the engine's.
HOLD_SECONDS = 30.0
STOP_SECONDS = 5.0
# A call that asks a host is answered by the engine within `engine.hosts.HOST_SECONDS` of starting, after waiting
# as long at most for the host's lane; an unload or a delete within `engine.models.WRITE_SECONDS` of starting; a
# list of embedding models within `engine.models.EMBEDDING_SECONDS`; a host's write may wait for the keyring to be
# unlocked.
HOST_SECONDS = 20.0
WRITE_SECONDS = 60.0
EMBEDDING_SECONDS = 120.0
HOST_CALL_SECONDS = 2 * HOST_SECONDS + 10.0
KEYRING_SECONDS = 120.0
# A test search of collections embeds its query within `engine.library.SEARCH_SECONDS`, and a check of indexes' models
# is answered within `engine.library.CHECK_SECONDS`, each after waiting for the host's lane.
SEARCH_SECONDS = 120.0
LIBRARY_HOST_SECONDS = SEARCH_SECONDS + HOST_SECONDS + 10.0
# A write of the library waits for the storage writer, which may be deleting many vectors.
LIBRARY_WRITE_SECONDS = WRITE_SECONDS + CALL_SECONDS
# A revert puts back each file under its lock, keeping what it did through the storage writer, each as a file tool
# waits for it (`tools.os_write.KEEP_SECONDS`); a run's revert holds several: its bound is a few times that.
KEEP_SECONDS = 30.0
REVERT_SECONDS = 4 * KEEP_SECONDS + CALL_SECONDS
# An export of the Flatpak's workspace copies up to `tools.workspace.EXPORT_BYTES` into a folder of the document
# portal, which may be slow.
EXPORT_SECONDS = 600.0
# A confirmation of an import applies up to a thousand changes of each kind, each through its own call and the storage
# writer, and a host's or a server's may wait for the keyring to be unlocked once: its deadline is that prompt's and ten
# minutes beside it, far past what as many small writes take, though one too slow is still noticed.
CONFIRM_IMPORT_SECONDS = KEYRING_SECONDS + 600.0
# Removing a skill looks through the library, which may be large, then waits for the desktop's trash, from the Flatpak its
# portal.
REMOVE_SKILL_SECONDS = 2 * CALL_SECONDS
# An archive of skills may take the engine a minute to unpack and look at (`skill_imports.UNPACK_SECONDS`), once its artifact
# was read; an install may let as many skills go to the trash as an archive offers, and looks through the places twice.
UNPACK_SKILLS_SECONDS = 120.0
INSTALL_SKILLS_SECONDS = 120.0
# A search of SkillsMP has thirty seconds (`skills.skillsmp.REQUEST_SECONDS`), once its name was looked up.
SKILLSMP_SECONDS = 45.0
# A sign-in's start finds everything within `mcp.sign_in.FIND_SECONDS`, and a sign-out asks the sign-in server for ten
# seconds at most; the keyring's prompt may come before either.
SIGN_IN_SECONDS = KEYRING_SECONDS + 30.0
# What a server offers is listed or read within the server's own times, which a person may set long (an hour for a call):
# the engine ends it by those, and whoever waits gives it up (`cancel_search`).
SERVER_READ_SECONDS = 2 * 3600.0
# A project's repository is looked at for `agent.command_seconds` at most, a day being the most that takes: the engine ends
# the look by it, and whoever waits gives it up (`cancel_search`).
REPOSITORY_SECONDS = 86400.0 + CALL_SECONDS
# A diagram waits for those before it `diagrams.renderer.TURN_SECONDS` at most, and is drawn within its `DRAW_SECONDS`.
DIAGRAM_SECONDS = 60.0 + 10.0 + CALL_SECONDS
TIMEOUTS = {'CancelTask': HOLD_SECONDS + CALL_SECONDS, 'sessions/delete': STOP_SECONDS + CALL_SECONDS,
            'sessions/deleteAll': DELETE_ALL_SECONDS,
            'sessions/countTokens': HOST_CALL_SECONDS, 'runs/instructionsPreview': HOST_CALL_SECONDS,
            'hosts/status': KEYRING_SECONDS, 'hosts/signIn': SIGN_IN_SECONDS, 'hosts/signOut': SIGN_IN_SECONDS,
            'hosts/finishSignIn': 600.0 + KEYRING_SECONDS,
            'plans/answer': HOST_CALL_SECONDS, 'hosts/test': HOST_CALL_SECONDS, 'hosts/account': HOST_CALL_SECONDS,
            'models/list': EMBEDDING_SECONDS + CALL_SECONDS,
            # A fallback model new to a model's own settings is looked for on its host.
            'modelSettings/set': HOST_CALL_SECONDS,
            'models/get': HOST_CALL_SECONDS, 'models/running': HOST_CALL_SECONDS,
            'models/unload': HOST_SECONDS + WRITE_SECONDS + CALL_SECONDS,
            'models/delete': HOST_SECONDS + WRITE_SECONDS + CALL_SECONDS, 'hosts/add': KEYRING_SECONDS,
            'hosts/update': KEYRING_SECONDS, 'hosts/delete': KEYRING_SECONDS,
            'collections/search': LIBRARY_HOST_SECONDS, 'indexes/check': LIBRARY_HOST_SECONDS,
            'collections/update': LIBRARY_WRITE_SECONDS, 'collections/remove': LIBRARY_WRITE_SECONDS,
            'collections/delete': LIBRARY_WRITE_SECONDS, 'documents/update': LIBRARY_WRITE_SECONDS,
            'documents/delete': LIBRARY_WRITE_SECONDS, 'indexes/delete': LIBRARY_WRITE_SECONDS,
            'documents/extract': LIBRARY_WRITE_SECONDS, HTTP_TOKEN: KEYRING_SECONDS, NEW_HTTP_TOKEN: KEYRING_SECONDS,
            'servers/add': KEYRING_SECONDS, 'servers/update': KEYRING_SECONDS, 'servers/remove': KEYRING_SECONDS,
            'servers/resources': SERVER_READ_SECONDS, 'servers/readResource': SERVER_READ_SECONDS,
            'servers/prompts': SERVER_READ_SECONDS, 'servers/getPrompt': SERVER_READ_SECONDS,
            'servers/completePrompt': SERVER_READ_SECONDS,
            'servers/signIn': SIGN_IN_SECONDS, 'servers/signOut': SIGN_IN_SECONDS,
            'diagrams/draw': DIAGRAM_SECONDS, 'projects/repository': REPOSITORY_SECONDS,
            'changes/revert': REVERT_SECONDS, 'workspace/export': EXPORT_SECONDS,
            'settings/confirmImport': CONFIRM_IMPORT_SECONDS, 'skills/remove': REMOVE_SKILL_SECONDS,
            'skills/unpack': UNPACK_SKILLS_SECONDS, 'skills/install': INSTALL_SKILLS_SECONDS,
            'skillsmp/setToken': KEYRING_SECONDS, 'skillsmp/search': SKILLSMP_SECONDS}

# The engine's public members a client has, and those it has not, with why. A test holds these to `Engine`.
MIRRORED = ('send', 'get_task', 'list_tasks', 'cancel_task', 'subscribe_task', 'subscribe_events', 'unsubscribe',
            'listen', 'pause', 'stop_subagent', 'get_run', 'read_events', 'get_session', 'read_session',
            'delete_session', 'queue_limit', 'stopped',
            # Tureen's own calls on sessions, drafts and artifacts.
            'sessions_overview', 'list_sessions', 'search_sessions', 'update_session', 'delete_all_sessions',
            'session_seen', 'sessions_attention', 'move_effects',
            'export_session', 'session_context', 'session_plan', 'session_plan_document', 'clear_plan_document',
            'restore_plan_document', 'session_diagrams', 'session_diagram', 'run_outline',
            'run_instructions', 'instructions_preview',
            'compact_session', 'undo_compact', 'count_tokens',
            'listen_sessions', 'list_drafts', 'get_draft', 'save_draft', 'delete_draft', 'read_artifact', 'write_artifact',
            # On hosts, models, jobs and settings, and their notices.
            'list_hosts', 'get_host', 'host_address', 'test_host', 'host_account', 'add_host', 'update_host', 'delete_host',
            'host_status', 'sign_in_host', 'finish_host_sign_in',
            'give_up_host_sign_in', 'sign_out_host', 'review_host_usage', 'set_plan_use',
            'list_models', 'prepare_plan', 'answer_plan', 'ending_plans',
            'get_model', 'resolve_model', 'running_models', 'load_model', 'unload_model', 'pull_model', 'delete_model', 'list_jobs', 'get_job',
            'cancel_job', 'get_settings', 'set_setting', 'clear_setting', 'export_settings', 'listen_changes',
            # On importing the settings file.
            'import_settings', 'waiting_imports', 'confirm_import',
            # On a model's own settings.
            'get_model_settings', 'set_model_settings',
            # On the remembered answers to approvals.
            'list_rules', 'delete_rule', 'add_never',
            # On roles and allowed models.
            'list_roles', 'set_role', 'clear_role', 'list_allowed_models', 'set_allowed_models',
            # On recipes.
            'list_recipes', 'get_recipe', 'check_recipe', 'put_recipe', 'delete_recipe', 'import_recipe',
            # On saved agents.
            'list_agents', 'get_agent', 'put_agent', 'delete_agent', 'import_agent', 'agents_for_clients',
            # On projects.
            'list_projects', 'get_project', 'put_project', 'delete_project', 'used_folders', 'projects_from_folders',
            'project_overview', 'project_repository',
            # On the plans of a project.
            'list_project_plans', 'get_project_plan', 'put_project_plan', 'delete_project_plan', 'project_plan_version',
            'write_plan_version', 'restore_plan_version', 'approve_plan_version', 'take_back_plan_version',
            'change_plan_tasks', 'copy_session_plan', 'project_plan_text', 'keep_plan_text', 'change_plan_comments',
            'send_plan_comments',
            # On the named diagrams of a project.
            'list_project_diagrams', 'get_project_diagram', 'remove_project_diagram',
            # On skills outside a project.
            'list_skills', 'get_skill', 'update_skill', 'remove_skill', 'unpack_skills', 'fetch_skills', 'check_skills',
            'preview_skill', 'install_skills', 'discard_skills',
            # On SkillsMP.
            'skillsmp_status', 'set_skillsmp_token', 'search_skillsmp',
            # On outside MCP servers.
            'list_servers', 'get_server', 'add_server', 'update_server', 'remove_server', 'test_server',
            'accept_server_tools', 'set_server_tool', 'trust_server_tool', 'server_log',
            'list_server_resources',
            'read_server_resource', 'list_server_prompts', 'get_server_prompt', 'complete_server_prompt',
            'sign_in_server', 'give_up_sign_in', 'sign_out_server',
            # On the folders granted to the agent.
            'list_folders', 'add_folder', 'update_folder', 'remove_folder', 'folder_workers', 'workspace_files', 'export_workspace',
            # On what the file tools changed.
            'list_changes', 'diff_changes', 'revert_changes',
            # On the notes agents keep between sessions.
            'list_notes', 'add_note', 'change_note', 'forget_note', 'forget_all_notes',
            # On diagrams.
            'draw_diagram',
            # On Tureen's tools.
            'list_tools',
            # On the knowledge library.
            'list_collections', 'get_collection', 'create_collection', 'update_collection', 'build_collection', 'remove_from_collection', 'delete_collection', 'search_collections', 'cancel_search', 'check_sources', 'list_documents', 'get_document', 'update_document', 'delete_document', 'document_media', 'extract_document', 'fetch_document', 'read_preview', 'import_document', 'save_web_document', 'discard_preview', 'list_indexes', 'create_index', 'build_index', 'delete_index', 'list_chunks', 'chunk_ids', 'read_vector', 'check_indexes',
            # On the store itself.
            'get_notices', 'settle_notices', 'answer_notice', 'retry_storage')
NOT_MIRRORED = {
    'start': 'The daemon starts its engine; a client is ready once it is made.',
    'stop': "The daemon stops its engine; a client lets go of its connection with `close`, its subscriptions "
            "ending `stopped`.",
    'idle': "The daemon's own measure of its life; a client counts as attached instead.",
    'register': 'Kinds are made where the engine runs; the Agent Card lists them, one skill each.',
    'kind': 'The same: a kind is code in the daemon.',
    'write': "The engine's storage writer.",
    'look_at_made': "The `create_skill` tool's, in the daemon: a skill of its arguments looked at before a person is asked.",
    'install_made': 'The same: installed once a person said yes to the approval, which is the only way to it.',
    'submit': "The engine's storage writer.",
    'published': "The engine's hand-over from the writer to a run's feed.",
    'instructions_store': "What each run was sent; the client asks by `runs/instructions`.",
    'ended': "The engine's table of runs in memory.",
    'later': "The engine's timer thread.",
    'arm': "The engine's timer for interrupts that expire.",
    'deleted': "The engine's table of sessions deleted while it runs; a send into one is refused.",
    'storage': 'A view never opens the store.',
    'run_store': 'A view never opens the store.',
    'settings_store': 'A view never opens the store.',
    'artifact_store': 'A view never opens the store.',
    'connections': 'A view never opens the store.',
    'host_store': 'A view never opens the store.',
    'rule_store': 'A view never opens the store.',
    'recipe_store': 'A view never opens the store.',
    'agent_store': 'A view never opens the store.',
    'project_store': 'A view never opens the store.', 'project_plan_store': 'A view never opens the store.',
    'project_task_store': 'A view never opens the store.', 'plan_work_store': 'A view never opens the store.',
    'project_diagram_store': 'A view never opens the store.', 'project_text_store': 'A view never opens the store.',
    'project_comment_store': 'A view never opens the store.',
    'plan_work_changed': "The engine's own, as a run on a project's plan is made, begins, waits and ends; a client hears of it as one that changed.",
    'plan_version_given': "The engine's own, as a run is given a version of a project's plan; a client hears of it as one that changed.",
    'message_read': "The engine's own, as a run's agent is given a message that was sent to it; a client hears of a plan's comments that were in it as the plan changed.",
    'message_dropped': "The engine's own, as a run comes to wait with a message it did not take, or is stopped before it began; a client hears of it likewise.",
    'asking': 'What is asked of a project’s models is decided in the engine, and a client has it as an error.',
    'skill_store': 'A view never opens the store.',
    'server_store': 'A view never opens the store.',
    'folder_store': 'A view never opens the store.',
    'change_store': 'A view never opens the store.',
    'note_store': 'A view never opens the store.', 'diagram_store': 'A view never opens the store.',
    'max_running': "The daemon's pool of workers.",
    'round_trip': 'A test mode of the in-process engine; over the socket every message is JSON.',
    'context': "The application's services the daemon made its engine with.",
    'on_host': "The engine's lanes to each host, for its own calls.",
    'start_job': "Jobs are begun by the engine's own calls, such as `models/pull`.",
    'find_job': "The engine's own calls look for a job already asked; a client lists them with `jobs/list`.",
    'holder': "The server's: a connection's holder starts its runs, may answer them, counts as attached, and for a "
              "command holds the sessions its runs make that are not kept.",
    'let_go': 'The same: the server lets go as the connection closes.',
    'starter_here': "The engine's own, as a run asks: whether the connection that started it is still open.",
    'may_answer': "The engine's own check of an answer; a client is the caller its connection is.",
    'reachable': "The engine's own, as a question is asked and a connection closes: whether somebody can be told.",
    'notifier': "The daemon's: who tells a person that a run waits, with nobody attached.",
    'teller': "The daemon's: whether a person could be told by a notification now, before anything is asked.",
    'messenger': "The daemon's: sends an agent's message to the person as a notification, with no window attached.",
    'tell_person': "The `notify` tool's, in the daemon: a client's window hears of the message and answers it with "
                   "`answer_notice`.",
    'version': "The daemon's version, written in the settings file it exports; a client is told it by `initialize`.",
    'containment': "The daemon's start-up check of the commands' mode; a client reads it in `folders/list`.",
    'mode_decided': "The daemon's, as it has decided that mode; a client's window hears of it as of a change of the granted folders.",
    'server_containment': "The daemon's start-up check of whether stdio MCP servers can run in a sandbox; a client "
                          "reads it in `servers/list`.",
    'window_reachable': "The engine's own, as an outside client's run would ask: whether a person at a window can be "
                        "asked now.",
    'held_by_questions': "The daemon's own measure of its life, as `idle` is.",
    'compact': "The engine's own, in process: a compact between an agent's session's runs (WP-336), which "
               "`compact_session` starts for a client.",
    'unkept_ended': "The engine's own, as a run whose session is not kept ends.",
    'kept': "The engine's own, as a session not kept has a second turn or is moved to the history.",
    'delete_unkept': 'The daemon deletes what a stop left of sessions not kept, as it starts.',
    'start_sweeping': "The daemon starts the activity's sweep once it serves.",
    'sweep_activity': "The daemon's timer sweeps the activity; the setting `activity.keep_days` says how old.",
    'artifact_held': "The daemon's MCP server's, in process: whose an artifact is, for `resources/read`; no call.",
    'answer_as_client': "The daemon's MCP server's, in process: an outside client's own user answers the run that "
                        "client started; no call, and a client answers with `send`.",
    'server_moved': "The daemon's, as an outside MCP server starts, fails or ends; a client hears the change.",
    'keep_server_tools': "The daemon's, as it reads an outside MCP server's tools; a client hears the change.",
}
# Parameters of a mirrored call the client does not take, with why.
NOT_TAKEN = {
    ('subscribe_events', 'request_id'): "The server's, to name items by the socket's request; a client's items "
                                        "name its subscription.",
    ('subscribe_task', 'request_id'): 'The same.',
    ('subscribe_events', 'replayed'): "The server's, to tell a client in the opened notice how many items are the "
                                      "replay; the client counts it itself.",
    ('subscribe_task', 'replayed'): 'The same.',
    ('compact_session', 'holder'): "The connection that asked for the compact.",
    ('sign_in_host', 'holder'): "The window that owns this attempt.",
    ('finish_host_sign_in', 'holder'): "The window that owns this attempt.",
    ('give_up_host_sign_in', 'holder'): "The window that owns this attempt.",
    ('prepare_plan', 'holder'): "The connection that asked for discovery.",
    ('answer_plan', 'holder'): "The connection answering its own pending operation.",
    ('ending_plans', 'holder'): "The window whose runs are asked about.",
    ('set_plan_use', 'holder'): "The window whose person chooses.",
    ('list_project_plans', 'holder'): "The window that asks: whether a run takes a message of its own.",
    ('get_project_plan', 'holder'): 'The same.',
    ('list_project_plans', 'caller'): "The server's, who asks: a program an agent started is told only of the plans its run is given; a client is the caller its connection is.",
    ('get_project_plan', 'caller'): 'The same.',
    ('project_plan_version', 'caller'): 'The same.',
    ('put_project_plan', 'holder'): 'The same.',
    ('copy_session_plan', 'holder'): 'The same.',
    ('send_plan_comments', 'holder'): "The window that sends them, as of a message (`send`).",
    ('get_project', 'with_notes'): "The server's, by who asks (`calls.may_call`).",
    ('list_projects', 'described'): 'The same.',
    ('send', 'holder'): "The server's, for the connection that sends (`Engine.holder`); a client's connection is "
                        "its own.",
    ('send', 'title'): "The daemon's MCP server's, in process, for the session it makes; no client sends a title.",
    ('delete_session', 'deadline'): "The engine's bound on stopping the session's runs; the socket's call has "
                                    "none, and the engine's own applies.",
    ('set_role', 'caller'): "The server's, who asks: a value for every session is the window's alone; a client is "
                            "the caller its connection is.",
    ('update_session', 'caller'): "The server's, who asks: a session's settings are a window's to change, or a "
                                  "command's for a command's session; a client is the caller its connection is.",
    ('save_draft', 'caller'): "The server's, who asks: which plan a draft works on is a window's to say.",
    ('session_context', 'caller'): "The server's, who asks: a program an agent started is told nothing a result says of a "
                                   "task of a project's plan.",
    ('clear_role', 'caller'): 'The same.',
    ('set_allowed_models', 'caller'): 'The same.',
    ('check_recipe', 'caller'): "The server's, who asks: a recipe is checked for the profile its run would have from "
                                "the caller; a client is the caller its connection is.",
    ('put_recipe', 'caller'): 'The same.',
    ('import_recipe', 'caller'): 'The same.',
}


class CallTimedOut(EngineError, TimeoutError):
    """A call the daemon did not answer in time. It may have been done all the same; its late answer is dropped."""
    name = 'CallTimedOut'

    def __init__(self, method: str, seconds: Optional[float]):
        super().__init__(f'{method} was not answered in {seconds} s', {'method': method, 'seconds': seconds})


class EngineClient:
    """The engine's calls, made over `connection` (open and initialized). `profile` is the one the connection's
    `clientInfo.kind` chose (`names.CLIENT_KINDS`): a run it starts begins from it."""

    def __init__(self, connection: Connection, profile: str = 'tab', queue_limit: int = QUEUE_LIMIT):
        self.connection = connection
        self.profile = profile
        self.queue_limit = queue_limit
        self._lock = threading.Lock()
        self._subscriptions: dict = {}  # id -> (Outbox, connection.Stream)
        self._listeners: dict = {}      # id -> Outbox
        self._session_listeners: dict = {}  # id -> Outbox
        self._change_listeners: dict = {}  # id -> Outbox
        self._ending = LOST
        # What the daemon said as it went (`attach.EXITING`): `{reason, version}`, the update that took it over.
        self.exiting: Optional[dict] = None
        connection.on(EXITING, self._exiting)
        connection.on(LIST_CHANGED, self._notice)
        connection.on(SESSIONS_CHANGED, self._session_notice)
        for method in (*CHANGES, PLAN_ASK, PLAN_USE, HTTP_CHANGED):
            connection.on(method, functools.partial(self._change_notice, method))
        connection.on_close(self._lost)

    # Calls.

    def _call(self, method: str, params: Any, timeout: Optional[float]) -> Any:
        seconds = timeout if timeout is not None else TIMEOUTS.get(method, CALL_SECONDS)
        try:
            return self.connection.call(method, params, seconds)
        except EngineError:
            raise
        except TimeoutError:
            raise CallTimedOut(method, seconds) from None

    def send(self, params: Any, profile: Optional[str] = None, timeout: Optional[float] = None) -> dict:
        """`SendMessage`: the task. `profile` is the connection's; another is refused (ValueError)."""
        if profile is not None and profile != self.profile:
            raise ValueError(f'This connection starts runs from the profile {self.profile!r}, not {profile!r}')
        return self._call('SendMessage', params, timeout)['task']

    def get_task(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('GetTask', params, timeout)

    def list_tasks(self, params: Any = None, timeout: Optional[float] = None) -> dict:
        return self._call('ListTasks', params or {}, timeout)

    def cancel_task(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('CancelTask', params, timeout)

    def pause(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('runs/pause', params, timeout)

    def stop_subagent(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('runs/stopSubagent', params, timeout)

    def get_run(self, params: Any, timeout: Optional[float] = None) -> Optional[dict]:
        return self._call('runs/get', params, timeout)

    def read_events(self, params: Any, timeout: Optional[float] = None) -> list:
        return self._call('events/read', params, timeout)

    def get_session(self, params: Any, timeout: Optional[float] = None) -> Optional[dict]:
        return self._call('sessions/get', params, timeout)

    def read_session(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('sessions/read', params, timeout)

    def delete_session(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('sessions/delete', params, timeout)

    # Tureen's own calls on sessions, drafts and artifacts: as the engine's (`engine.sessions`, `drafts`,
    # `artifacts`).

    def sessions_overview(self, params: Any = None, timeout: Optional[float] = None) -> dict:
        return self._call('sessions/overview', params or {}, timeout)

    def list_sessions(self, params: Any = None, timeout: Optional[float] = None) -> dict:
        return self._call('sessions/list', params or {}, timeout)

    def search_sessions(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('sessions/search', params, timeout)

    def update_session(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('sessions/update', params, timeout)

    def session_seen(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('sessions/seen', params, timeout)

    def sessions_attention(self, params: Any = None, timeout: Optional[float] = None) -> dict:
        return self._call('sessions/attention', params or {}, timeout)

    def move_effects(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('sessions/moveEffects', params, timeout)

    def delete_all_sessions(self, params: Any = None, timeout: Optional[float] = None) -> dict:
        return self._call('sessions/deleteAll', params or {}, timeout)

    def export_session(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('sessions/export', params, timeout)

    def session_context(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('sessions/context', params, timeout)

    def session_plan(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('sessions/plan', params, timeout)

    def session_plan_document(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('sessions/planDocument', params, timeout)

    def session_diagrams(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('sessions/diagrams', params, timeout)

    def session_diagram(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('sessions/diagram', params, timeout)

    def run_outline(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('runs/outline', params, timeout)

    def run_instructions(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('runs/instructions', params, timeout)

    def instructions_preview(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('runs/instructionsPreview', params, timeout)

    def clear_plan_document(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('sessions/clearPlanDocument', params, timeout)

    def restore_plan_document(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('sessions/restorePlanDocument', params, timeout)

    def compact_session(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('sessions/compact', params, timeout)

    def undo_compact(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('sessions/undoCompact', params, timeout)

    def count_tokens(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('sessions/countTokens', params, timeout)

    def list_drafts(self, params: Any = None, timeout: Optional[float] = None) -> dict:
        return self._call('drafts/list', params or {}, timeout)

    def get_draft(self, params: Any, timeout: Optional[float] = None) -> Optional[dict]:
        return self._call('drafts/get', params, timeout)

    def save_draft(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('drafts/save', params, timeout)

    def delete_draft(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('drafts/delete', params, timeout)

    def read_artifact(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('artifacts/read', params, timeout)

    def write_artifact(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('artifacts/write', params, timeout)

    # Tureen's own calls on hosts, models, jobs and settings: as the engine's (`engine.hosts`, `models`, `jobs`,
    # `settings`).

    def list_hosts(self, params: Any = None, timeout: Optional[float] = None) -> dict:
        return self._call('hosts/list', params or {}, timeout)

    def get_host(self, params: Any, timeout: Optional[float] = None) -> Optional[dict]:
        return self._call('hosts/get', params, timeout)

    def host_address(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('hosts/address', params, timeout)

    def host_status(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('hosts/status', params, timeout)

    def sign_in_host(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('hosts/signIn', params, timeout)

    def finish_host_sign_in(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('hosts/finishSignIn', params, timeout)

    def give_up_host_sign_in(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('hosts/giveUpSignIn', params, timeout)

    def sign_out_host(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('hosts/signOut', params, timeout)

    def review_host_usage(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('hosts/reviewUsage', params, timeout)

    def set_plan_use(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('hosts/planUse', params, timeout)

    def ending_plans(self, params: Any = None, timeout: Optional[float] = None) -> dict:
        return self._call('plans/ending', params or {}, timeout)

    def prepare_plan(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('plans/prepare', params, timeout)

    def answer_plan(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('plans/answer', params, timeout)

    def test_host(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('hosts/test', params, timeout)

    def host_account(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('hosts/account', params, timeout)

    def add_host(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('hosts/add', params, timeout)

    def update_host(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('hosts/update', params, timeout)

    def delete_host(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('hosts/delete', params, timeout)

    def list_models(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('models/list', params, timeout)

    def get_model(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('models/get', params, timeout)

    def resolve_model(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('models/resolve', params, timeout)

    def running_models(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('models/running', params, timeout)

    def load_model(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('models/load', params, timeout)

    def unload_model(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('models/unload', params, timeout)

    def pull_model(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('models/pull', params, timeout)

    def delete_model(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('models/delete', params, timeout)

    def list_jobs(self, params: Any = None, timeout: Optional[float] = None) -> dict:
        return self._call('jobs/list', params or {}, timeout)

    def get_job(self, params: Any, timeout: Optional[float] = None) -> Optional[dict]:
        return self._call('jobs/get', params, timeout)

    def cancel_job(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('jobs/cancel', params, timeout)

    def get_settings(self, params: Any = None, timeout: Optional[float] = None) -> dict:
        return self._call('settings/get', params or {}, timeout)

    def set_setting(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('settings/set', params, timeout)

    def clear_setting(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('settings/clear', params, timeout)

    def export_settings(self, params: Any = None, timeout: Optional[float] = None) -> dict:
        return self._call('settings/export', params or {}, timeout)

    def import_settings(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('settings/import', params, timeout)

    def waiting_imports(self, params: Any = None, timeout: Optional[float] = None) -> dict:
        return self._call('settings/imports', params or {}, timeout)

    def confirm_import(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('settings/confirmImport', params, timeout)

    def get_model_settings(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('modelSettings/get', params, timeout)

    def set_model_settings(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('modelSettings/set', params, timeout)

    # On the remembered answers to approvals (`engine.rules`).

    def list_rules(self, params: Any = None, timeout: Optional[float] = None) -> dict:
        return self._call('rules/list', params or {}, timeout)

    def delete_rule(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('rules/delete', params, timeout)

    def add_never(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('rules/addNever', params, timeout)

    # On roles and allowed models (`engine.roles`).

    def list_roles(self, params: Any = None, timeout: Optional[float] = None) -> dict:
        return self._call('roles/list', params or {}, timeout)

    def set_role(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('roles/set', params, timeout)

    def clear_role(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('roles/clear', params, timeout)

    def list_allowed_models(self, params: Any = None, timeout: Optional[float] = None) -> dict:
        return self._call('allowedModels/list', params or {}, timeout)

    def set_allowed_models(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('allowedModels/set', params, timeout)

    # On recipes (`engine.recipes`).

    def list_recipes(self, params: Any = None, timeout: Optional[float] = None) -> dict:
        return self._call('recipes/list', params or {}, timeout)

    def get_recipe(self, params: Any, timeout: Optional[float] = None) -> Optional[dict]:
        return self._call('recipes/get', params, timeout)

    def check_recipe(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('recipes/check', params, timeout)

    def put_recipe(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('recipes/put', params, timeout)

    def delete_recipe(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('recipes/delete', params, timeout)

    def import_recipe(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('recipes/import', params, timeout)

    # On saved agents (`engine.agents`).

    def list_agents(self, params: Any = None, timeout: Optional[float] = None) -> dict:
        return self._call('agents/list', params or {}, timeout)

    def get_agent(self, params: Any, timeout: Optional[float] = None) -> Optional[dict]:
        return self._call('agents/get', params, timeout)

    def put_agent(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('agents/put', params, timeout)

    def delete_agent(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('agents/delete', params, timeout)

    def import_agent(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('agents/import', params, timeout)

    def agents_for_clients(self, params: Any = None, timeout: Optional[float] = None) -> dict:
        return self._call('agents/forClients', params or {}, timeout)

    # On projects (`engine.projects`).

    def list_projects(self, params: Any = None, timeout: Optional[float] = None) -> dict:
        return self._call('projects/list', params or {}, timeout)

    def get_project(self, params: Any, timeout: Optional[float] = None) -> Optional[dict]:
        return self._call('projects/get', params, timeout)

    def put_project(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('projects/put', params, timeout)

    def delete_project(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('projects/delete', params, timeout)

    def used_folders(self, params: Any = None, timeout: Optional[float] = None) -> dict:
        return self._call('projects/usedFolders', params or {}, timeout)

    def projects_from_folders(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('projects/fromFolders', params, timeout)

    def project_overview(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('projects/overview', params, timeout)

    def project_repository(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('projects/repository', params, timeout)

    # On the plans of a project (`engine.project_plans`).

    def list_project_plans(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('projectPlans/list', params, timeout)

    def get_project_plan(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('projectPlans/get', params, timeout)

    def put_project_plan(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('projectPlans/put', params, timeout)

    def delete_project_plan(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('projectPlans/delete', params, timeout)

    def project_plan_version(self, params: Any, timeout: Optional[float] = None) -> Optional[dict]:
        return self._call('projectPlans/version', params, timeout)

    def write_plan_version(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('projectPlans/write', params, timeout)

    def restore_plan_version(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('projectPlans/restore', params, timeout)

    def approve_plan_version(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('projectPlans/approve', params, timeout)

    def take_back_plan_version(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('projectPlans/takeBack', params, timeout)

    def change_plan_tasks(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('projectPlans/changeTasks', params, timeout)

    def copy_session_plan(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('projectPlans/copySession', params, timeout)

    def project_plan_text(self, params: Any, timeout: Optional[float] = None) -> Optional[dict]:
        return self._call('projectPlans/text', params, timeout)

    def keep_plan_text(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('projectPlans/keepText', params, timeout)

    def change_plan_comments(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('projectPlans/changeComments', params, timeout)

    def send_plan_comments(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('projectPlans/sendComments', params, timeout)

    # On the named diagrams of a project (`engine.project_diagrams`).

    def list_project_diagrams(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('projectDiagrams/list', params, timeout)

    def get_project_diagram(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('projectDiagrams/get', params, timeout)

    def remove_project_diagram(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('projectDiagrams/remove', params, timeout)

    # On skills outside a project (`engine.skills`).

    def list_skills(self, params: Any = None, timeout: Optional[float] = None) -> dict:
        return self._call('skills/list', params or {}, timeout)

    def get_skill(self, params: Any, timeout: Optional[float] = None) -> Optional[dict]:
        return self._call('skills/get', params, timeout)

    def update_skill(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('skills/update', params, timeout)

    def remove_skill(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('skills/remove', params, timeout)

    # On bringing skills in from an archive or from GitHub (`engine.skill_imports`).

    def unpack_skills(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('skills/unpack', params, timeout)

    def fetch_skills(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('skills/fetch', params, timeout)

    def check_skills(self, params: Any = None, timeout: Optional[float] = None) -> dict:
        return self._call('skills/check', params or {}, timeout)

    def preview_skill(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('skills/preview', params, timeout)

    def install_skills(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('skills/install', params, timeout)

    def discard_skills(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('skills/discard', params, timeout)

    # On SkillsMP (`engine.skillsmp`).

    def skillsmp_status(self, params: Any = None, timeout: Optional[float] = None) -> dict:
        return self._call('skillsmp/status', params or {}, timeout)

    def set_skillsmp_token(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('skillsmp/setToken', params, timeout)

    def search_skillsmp(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('skillsmp/search', params, timeout)

    # On outside MCP servers (`engine.servers`).

    def list_servers(self, params: Any = None, timeout: Optional[float] = None) -> dict:
        return self._call('servers/list', params or {}, timeout)

    def get_server(self, params: Any, timeout: Optional[float] = None) -> Optional[dict]:
        return self._call('servers/get', params, timeout)

    def add_server(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('servers/add', params, timeout)

    def update_server(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('servers/update', params, timeout)

    def remove_server(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('servers/remove', params, timeout)

    def test_server(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('servers/test', params, timeout)

    def accept_server_tools(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('servers/accept', params, timeout)

    def set_server_tool(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('servers/setTool', params, timeout)

    def trust_server_tool(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('servers/trustTool', params, timeout)

    def server_log(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('servers/log', params, timeout)

    def list_server_resources(self, params: Any = None, timeout: Optional[float] = None) -> dict:
        return self._call('servers/resources', params or {}, timeout)

    def read_server_resource(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('servers/readResource', params, timeout)

    def list_server_prompts(self, params: Any = None, timeout: Optional[float] = None) -> dict:
        return self._call('servers/prompts', params or {}, timeout)

    def get_server_prompt(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('servers/getPrompt', params, timeout)

    def complete_server_prompt(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('servers/completePrompt', params, timeout)

    def sign_in_server(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('servers/signIn', params, timeout)

    def give_up_sign_in(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('servers/giveUpSignIn', params, timeout)

    def sign_out_server(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('servers/signOut', params, timeout)

    # On the folders granted to the agent (`engine.folders`).

    def list_folders(self, params: Any = None, timeout: Optional[float] = None) -> dict:
        return self._call('folders/list', params or {}, timeout)

    def add_folder(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('folders/add', params, timeout)

    def folder_workers(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('folders/workers', params, timeout)

    def update_folder(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('folders/update', params, timeout)

    def remove_folder(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('folders/remove', params, timeout)

    def workspace_files(self, params: Any = None, timeout: Optional[float] = None) -> dict:
        return self._call('workspace/files', params or {}, timeout)

    def export_workspace(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('workspace/export', params, timeout)

    # On what the file tools changed (`engine.changes`).

    def list_changes(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('changes/list', params, timeout)

    def diff_changes(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('changes/diff', params, timeout)

    def revert_changes(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('changes/revert', params, timeout)

    # On the notes agents keep between sessions (`engine.notes`).

    def list_notes(self, params: Any = None, timeout: Optional[float] = None) -> dict:
        return self._call('notes/list', params or {}, timeout)

    def add_note(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('notes/add', params, timeout)

    def change_note(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('notes/change', params, timeout)

    def forget_note(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('notes/forget', params, timeout)

    def forget_all_notes(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('notes/forgetAll', params, timeout)

    # On diagrams (`engine.diagrams`).

    def draw_diagram(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('diagrams/draw', params, timeout)

    # On Tureen's tools (`engine.tools`).

    def list_tools(self, params: Any = None, timeout: Optional[float] = None) -> dict:
        return self._call('tools/list', params or {}, timeout)

    # On the knowledge library.

    def list_collections(self, params: Any = None, timeout: Optional[float] = None) -> dict:
        return self._call('collections/list', params or {}, timeout)

    def get_collection(self, params: Any, timeout: Optional[float] = None) -> Any:
        return self._call('collections/get', params, timeout)

    def create_collection(self, params: Any, timeout: Optional[float] = None) -> Any:
        return self._call('collections/create', params, timeout)

    def update_collection(self, params: Any, timeout: Optional[float] = None) -> Any:
        return self._call('collections/update', params, timeout)

    def build_collection(self, params: Any, timeout: Optional[float] = None) -> Any:
        return self._call('collections/build', params, timeout)

    def remove_from_collection(self, params: Any, timeout: Optional[float] = None) -> Any:
        return self._call('collections/remove', params, timeout)

    def delete_collection(self, params: Any, timeout: Optional[float] = None) -> Any:
        return self._call('collections/delete', params, timeout)

    def search_collections(self, params: Any, timeout: Optional[float] = None) -> Any:
        return self._call('collections/search', params, timeout)

    def cancel_search(self, params: Any, timeout: Optional[float] = None) -> Any:
        return self._call('collections/cancelSearch', params, timeout)

    def check_sources(self, params: Any, timeout: Optional[float] = None) -> Any:
        return self._call('collections/check', params, timeout)

    def list_documents(self, params: Any = None, timeout: Optional[float] = None) -> dict:
        return self._call('documents/list', params or {}, timeout)

    def get_document(self, params: Any, timeout: Optional[float] = None) -> Any:
        return self._call('documents/get', params, timeout)

    def update_document(self, params: Any, timeout: Optional[float] = None) -> Any:
        return self._call('documents/update', params, timeout)

    def delete_document(self, params: Any, timeout: Optional[float] = None) -> Any:
        return self._call('documents/delete', params, timeout)

    def document_media(self, params: Any, timeout: Optional[float] = None) -> Any:
        return self._call('documents/media', params, timeout)

    def extract_document(self, params: Any, timeout: Optional[float] = None) -> Any:
        return self._call('documents/extract', params, timeout)

    def fetch_document(self, params: Any, timeout: Optional[float] = None) -> Any:
        return self._call('documents/fetch', params, timeout)

    def read_preview(self, params: Any, timeout: Optional[float] = None) -> Any:
        return self._call('documents/preview', params, timeout)

    def import_document(self, params: Any, timeout: Optional[float] = None) -> Any:
        return self._call('documents/import', params, timeout)

    def save_web_document(self, params: Any, timeout: Optional[float] = None) -> Any:
        return self._call('documents/saveWeb', params, timeout)

    def discard_preview(self, params: Any, timeout: Optional[float] = None) -> Any:
        return self._call('documents/discard', params, timeout)

    def list_indexes(self, params: Any, timeout: Optional[float] = None) -> Any:
        return self._call('indexes/list', params, timeout)

    def create_index(self, params: Any, timeout: Optional[float] = None) -> Any:
        return self._call('indexes/create', params, timeout)

    def build_index(self, params: Any, timeout: Optional[float] = None) -> Any:
        return self._call('indexes/build', params, timeout)

    def delete_index(self, params: Any, timeout: Optional[float] = None) -> Any:
        return self._call('indexes/delete', params, timeout)

    def list_chunks(self, params: Any, timeout: Optional[float] = None) -> Any:
        return self._call('indexes/chunks', params, timeout)

    def chunk_ids(self, params: Any, timeout: Optional[float] = None) -> Any:
        return self._call('indexes/chunkIds', params, timeout)

    def read_vector(self, params: Any, timeout: Optional[float] = None) -> Any:
        return self._call('indexes/vector', params, timeout)

    def check_indexes(self, params: Any, timeout: Optional[float] = None) -> Any:
        return self._call('indexes/check', params, timeout)

    # On the store itself.

    def get_notices(self, params: Any = None, timeout: Optional[float] = None) -> dict:
        return self._call('notices/get', params or {}, timeout)

    def settle_notices(self, params: Any = None, timeout: Optional[float] = None) -> dict:
        return self._call('notices/settle', params or {}, timeout)

    def answer_notice(self, params: Any, timeout: Optional[float] = None) -> dict:
        return self._call('notices/answer', params, timeout)

    def retry_storage(self, params: Any = None, timeout: Optional[float] = None) -> dict:
        return self._call('storage/retry', params or {}, timeout)

    # The daemon's own calls on MCP over HTTP (step 5), which an engine in process has not: how it is (`attach.HTTP`,
    # told again as it changes among the notices `listen_changes` gives), and its token, the window's alone.

    def http_state(self, timeout: Optional[float] = None) -> dict:
        return self._call(HTTP, {}, timeout)

    def http_token(self, timeout: Optional[float] = None) -> dict:
        return self._call(HTTP_TOKEN, {}, timeout)

    def new_http_token(self, timeout: Optional[float] = None) -> dict:
        return self._call(NEW_HTTP_TOKEN, {}, timeout)

    # Following.

    def subscribe_events(self, params: Any, deliver: Callable[[dict], Any], closed: Optional[Callable] = None,
                         timeout: Optional[float] = None) -> int:
        """`events/subscribe`: as the engine's. Returns the subscription, for `unsubscribe`."""
        return self._subscribe('events/subscribe', params, 'taskId', deliver, closed, timeout)

    def subscribe_task(self, params: Any, deliver: Callable[[dict], Any], closed: Optional[Callable] = None,
                       timeout: Optional[float] = None) -> int:
        """`SubscribeToTask`: as the engine's. Returns the subscription, for `unsubscribe`."""
        return self._subscribe('SubscribeToTask', params, 'id', deliver, closed, timeout)

    def _subscribe(self, method, params, key, deliver, closed, timeout) -> int:
        subscription = self.connection.new_id()
        task_id = params.get(key) if isinstance(params, dict) else None

        def closing(record):
            with self._lock:
                self._subscriptions.pop(subscription, None)
            if record['reason'] in (SLOW, ERROR):
                self._cancel(stream)  # closed here, not by the daemon: its stream is ended too
            if closed is not None:
                closed(record)

        outbox = Outbox(deliver, closing, self.queue_limit, {'requestId': subscription, 'taskId': task_id},
                        f'TureenClientSubscription{subscription}')

        replay = _Replay(outbox)

        def ended(stream):
            # Truncated: the connection went (or the client closed it). Not opened: refused, and raised below.
            replay.open(None)  # a stream that ended before its notice: what came is the replay, and all there is
            if stream.truncated:
                outbox.end(self._ending)
            elif stream.opened:
                outbox.end(stream.reason if stream.reason is not None else ERROR)

        stream = self.connection.stream(method, params, replay.take, ended, subscription, replay.open)
        seconds = timeout if timeout is not None else CALL_SECONDS
        if not stream.wait_opened(seconds):
            self._cancel(stream)
            raise CallTimedOut(method, seconds)
        if stream.truncated and not stream.opened:
            raise ConnectionClosed(f'The connection closed before {method} was answered ({self.connection.reason})')
        if not stream.opened:
            assert stream.error is not None
            raise stream.error
        with self._lock:
            if not stream.closed:
                self._subscriptions[subscription] = (outbox, stream)
        outbox.start()
        return subscription

    def _cancel(self, stream):
        try:
            stream.cancel()
        except EngineError:
            pass  # the connection has gone: the daemon has ended the stream itself

    def listen(self, deliver: Callable[[dict], Any], closed: Optional[Callable] = None) -> int:
        """`notifications/tasks/list_changed`: as the engine's. Returns the subscription, for `unsubscribe`."""
        return self._listen(self._listeners, deliver, closed, 'TureenClientListener')

    def _listen(self, table, deliver, closed, name) -> int:
        if self.connection.closed.is_set():
            raise ConnectionClosed(f'The connection is closed ({self.connection.reason})')
        subscription = self.connection.new_id()

        def closing(record):
            with self._lock:
                table.pop(subscription, None)
            if closed is not None:
                closed(record)
        outbox = Outbox(deliver, closing, self.queue_limit, {'requestId': subscription}, f'{name}{subscription}')
        with self._lock:
            table[subscription] = outbox
        if self.connection.closed.is_set():
            outbox.end(self._ending)
        outbox.start()
        return subscription

    def listen_sessions(self, deliver: Callable[[dict], Any], closed: Optional[Callable] = None) -> int:
        """`notifications/sessions/list_changed`: as the engine's. Returns the subscription, for `unsubscribe`."""
        return self._listen(self._session_listeners, deliver, closed, 'TureenClientSessions')

    def listen_changes(self, deliver: Callable[[dict], Any], closed: Optional[Callable] = None) -> int:
        """The notices of hosts, models, settings and jobs (`names.CHANGES`): as the engine's; and the daemon's own of
        how its MCP over HTTP is (`attach.HTTP_CHANGED`). Returns the subscription, for `unsubscribe`."""
        return self._listen(self._change_listeners, deliver, closed, 'TureenClientChanges')

    def _change_notice(self, method, params):
        with self._lock:
            listeners = list(self._change_listeners.values())
        for outbox in listeners:
            outbox.put({'method': method, 'params': params})

    def _exiting(self, params):
        if isinstance(params, dict):
            self.exiting = params

    def _notice(self, params):
        with self._lock:
            listeners = list(self._listeners.values())
        for outbox in listeners:
            outbox.put(params)

    def _session_notice(self, params):
        with self._lock:
            listeners = list(self._session_listeners.values())
        for outbox in listeners:
            outbox.put(params)

    def unsubscribe(self, subscription: int):
        """End a stream, or a listener: its `closed` is called with the reason `unsubscribed`."""
        with self._lock:
            found = self._subscriptions.pop(subscription, None)
            listener = (self._listeners.pop(subscription, None) or self._session_listeners.pop(subscription, None)
                        or self._change_listeners.pop(subscription, None))
        if listener is not None:
            listener.end(UNSUBSCRIBED, drain=False)
        if found is not None:
            outbox, stream = found
            outbox.end(UNSUBSCRIBED, drain=False)
            self._cancel(stream)

    # The connection.

    @property
    def stopped(self) -> bool:
        """Whether the connection has closed or was lost: the client takes no more calls."""
        return self.connection.closed.is_set()

    def on_lost(self, handler: Callable[[str], Any]):
        """Call `handler(reason)` once the connection has closed, from whichever thread closed it."""
        self.connection.on_close(handler)

    def close(self):
        """Let go of the connection: calls still waiting fail, every subscription and listener ends `stopped`."""
        self._ending = STOPPED
        self._lost('closed by the client')
        self.connection.close()

    def _lost(self, _reason: str):
        with self._lock:
            outboxes = [outbox for outbox, _stream in self._subscriptions.values()] + list(self._listeners.values())
            outboxes += list(self._session_listeners.values()) + list(self._change_listeners.values())
            self._subscriptions.clear()
            self._listeners.clear()
            self._session_listeners.clear()
            self._change_listeners.clear()
        for outbox in outboxes:
            outbox.end(self._ending)


class _Replay:
    """Puts a subscription's items in its queue, counting against the bound only those after the replay. Items
    that come before the opened notice are held until it says how many the replay is; called on the
    connection's reader, and at the stream's end from whichever thread ends it."""

    def __init__(self, outbox: Outbox):
        self.outbox = outbox
        self.lock = threading.Lock()
        self.waiting: Optional[list] = []  # items before the notice; None once it has come
        self.left = 0  # replayed items still to come

    def open(self, notice: Optional[dict]):
        with self.lock:
            if self.waiting is None:
                return
            waiting, self.waiting = self.waiting, None
            # No notice (the stream ended first): what came is all there is, and none of it counts.
            replayed = notice.get('replayed', 0) if isinstance(notice, dict) else len(waiting)
            self.left = replayed if isinstance(replayed, int) and replayed > 0 else 0
            for item in waiting:
                self._put(item)

    def take(self, item):
        with self.lock:
            if self.waiting is not None:
                self.waiting.append(item)
                return
            self._put(item)

    def _put(self, item):
        live = self.left <= 0
        if not live:
            self.left -= 1
        self.outbox.put(item, live=live)


def attached(version: str, runtime: Optional[str] = None, data: Optional[str] = None,
             command: Optional[Sequence[str]] = None, kind: str = 'window', name: str = 'tureen',
             **options) -> EngineClient:
    """An engine for this process: a client of the daemon serving `data`, started with `command` when none is
    there (`attach`, whose `options` these are). The one way a frontend gets an engine over the socket."""
    connection = attach(hello(name, version, kind), runtime, data, command, **options)
    return EngineClient(connection, CLIENT_KINDS[kind])
