"""The names the daemon and its clients share: the protocol's versions, what a client may say it is, the notices and
one call's deadline. It imports nothing, so a client has them without the engine's calls, which bring the records'
schemas, the knowledge library and the providers (`calls`, `own` and `sessions` are where the engine reads them)."""

# The version of this binding: whole numbers. A client of another is refused, and the upgrade rule decides.
PROTOCOL_VERSION = '1'
A2A_VERSION = '1.1'
# What `clientInfo.kind` may say, and the policy profile a run it starts begins from. The kind is the client's own
# claim, and `command` grants something: the `cli` profile's request fields (`canAnswer`, `askWindow`, `yes`, `keep`)
# and the typed call of its `tool` runs (`engine._start`). What stands behind it is the socket's owner-only mode and the peer's user id (the
# same user), and the mark of a process Tureen started, which may only read (`peer`, `server`). `mcp` is not among
# them: no client says it (step 5's decision 5).
CLIENT_KINDS = {'window': 'tab', 'command': 'cli', 'notification': 'tab', 'search': 'tab'}
# The kind and the profile the daemon itself gives a connection that came through the MCP door (`tureen mcp`'s
# opening, `calls.EngineService.bridge`): it speaks MCP only, and has none of the engine's calls.
MCP = 'mcp'
# The kinds that run as an agent: started from the window (a sender of profile `tab`), they take the profile `agent`,
# whose settings and allowed models are the agent's own. A client never names it (`records.DAEMON_FIELDS`); from a
# command they stay `cli`. A session of one of them is an agent's (`run_profile`).
AGENT_KINDS = ('agent', 'recipe')
# What a session's newest run makes of the session (`session_states`, WP-435), for the calls and the window alike; none of
# them is null. The two of `UNREAD_STATES` last until the person has had the session's tab in view (`sessions/seen`).
SESSION_WAITING, SESSION_PAUSED, SESSION_WORKING, SESSION_QUEUED = 'waiting', 'paused', 'working', 'queued'
SESSION_FAILED, SESSION_FINISHED = UNREAD_STATES = ('failed', 'finished')
SESSION_STATES = (SESSION_WAITING, SESSION_PAUSED, SESSION_WORKING, SESSION_QUEUED, SESSION_FAILED, SESSION_FINISHED)


# The bridge's opening (`tureen mcp`, `cli.bridge`): its first line is a JSON object that is no JSON-RPC message,
# `{BRIDGE: BRIDGE_MCP, BRIDGE_FORM: 1, 'version': <its Tureen's>}`, read before any `initialize`
# (`server._Connection`). The daemon answers with one line, `{BRIDGE: ACCEPTED, BRIDGE_FORM, version, dataFolder}`, or
# `{BRIDGE: REFUSED, 'reason', 'message'}` (`reason` is `attach.STOPPING` from a daemon about to exit), and from
# then on the connection carries MCP's lines and nothing of the engine's. Fixed: a later form adds a number.
BRIDGE = 'tureen'
BRIDGE_MCP = 'mcp'
BRIDGE_FORM = 'bridge'
BRIDGE_FORMS = (1,)
ACCEPTED, REFUSED = 'accepted', 'refused'


def run_profile(profile: str, kind: str) -> str:
    """The profile a run of `kind` starts from, sent by a client of `profile`."""
    return 'agent' if profile == 'tab' and kind in AGENT_KINDS else profile

# Told to every connection when a run is added to a session, or its state moves.
LIST_CHANGED = 'notifications/tasks/list_changed'
# Told to every connection when a session is made, renamed, pinned, given settings or deleted: `{contextIds}`.
# A run added to a session, or one whose state moves, is `notifications/tasks/list_changed`; a send that makes a
# session, and a delete, cause both.
SESSIONS_CHANGED = 'notifications/sessions/list_changed'
# Told to every connection: a host added, changed or removed, its key among it (`{hostIds}`); a host's models
# pulled, deleted or unloaded (`{hostId}`); a setting set or cleared (`{keys}`), a rule added, changed or removed
# (`{rules}`, their ids), a role bound or unbound for every session (`{roles}`, their names) or a profile's allowed
# models changed (`{allowedModels}`, the profiles); a job's progress, no oftener than `jobs.PROGRESS_SECONDS` but for a new status and its end;
# a job begun or ended (`{id}`).
HOSTS_CHANGED = 'notifications/hosts/list_changed'
MODELS_CHANGED = 'notifications/models/list_changed'
SETTINGS_CHANGED = 'notifications/settings/changed'
JOB_PROGRESS = 'notifications/jobs/progress'
JOBS_CHANGED = 'notifications/jobs/list_changed'
# Told to every connection when anything of the knowledge library changes (`{}`): a collection, a document, an index
# or its state, or what uses an embedding model; a client reads again what it shows, as `knowledge.listeners` did.
COLLECTIONS_CHANGED = 'notifications/collections/list_changed'
# Told to every connection when a recipe is stored, replaced, renamed or deleted (`{recipeIds}`).
RECIPES_CHANGED = 'notifications/recipes/list_changed'
# Told to every connection when a saved agent is stored, replaced, renamed or deleted (`{agentIds}`, step 11).
AGENTS_CHANGED = 'notifications/agents/list_changed'
# Told to every connection when a project is made, changed, archived or deleted (`{projectIds}`, step 23).
PROJECTS_CHANGED = 'notifications/projects/list_changed'
# Told to a window's connections alone when plans of a project change, or which sessions work on them (`{projectId, planIds}`, step 25): one made,
# changed, written, approved or deleted; a window reads `projectPlans/list` again.
PROJECT_PLANS_CHANGED = 'notifications/projectPlans/list_changed'
# Told to a window's connections alone when named diagrams of a project change (`{projectId, names}`, step 25, WP-468): one drawn, drawn again or removed;
# a window reads again those of them it shows.
PROJECT_DIAGRAMS_CHANGED = 'notifications/projectDiagrams/changed'
# Told to every connection when what the person said of a skill outside a project changes (`{}`, step 13): one switched, or
# its scripts let run or not; a client reads `skills/list` again.
SKILLS_CHANGED = 'notifications/skills/list_changed'
# Told to every connection when an outside MCP server is added, changed or removed (`{serverIds}`).
SERVERS_CHANGED = 'notifications/servers/list_changed'
# Told to every connection when the granted folders change (`{}`, no path): one granted, changed, looked at again or
# forgotten, and what a check after a command found kept with one; a client reads `folders/list` again.
FOLDERS_CHANGED = 'notifications/folders/list_changed'
# Told to every connection when changes the file tools made are put back (`{contextId, runId, paths}`, step 17,
# WP-376): the files put back, of one run; a client reads `changes/list` again where it shows them.
CHANGES_REVERTED = 'notifications/changes/reverted'
# Told to a window's connections alone when a note agents keep between sessions was kept, changed, moved or forgotten, by
# whomever (`{}`, step 17, WP-375): a window reads `notes/list` again where it shows them.
NOTES_CHANGED = 'notifications/notes/list_changed'
# Told to every connection when the tools `tools/list` gives change: an outside server's tools registered again
# differently (`{serverIds}`): a server added, accepted, switched, renamed or removed, or its list read again.
TOOLS_CHANGED = 'notifications/tools/list_changed'
# Told to every connection that may write when the engine's store could not make a write (`{message}`): every later
# write waits until `storage/retry`, as the window's Retry asks; a client attaching later reads it in `notices/get`.
STORAGE_FAILED = 'notifications/storage/failed'
# Told to a window's connections when an import of the settings file leaves changes waiting for a window to confirm
# them (`{importId, filename, waiting}`, the count: `settings/imports` gives them), as a command's import may (step 9,
# WP-228). A connection of another kind is not told.
IMPORT_WAITING = 'notifications/settings/import_waiting'
# Told to a window's connections alone when an agent sends the person a message (`{noticeId, title, body, contextId}`,
# step 17, WP-372): the window sends it as a desktop notification, or not, and says which with `notices/answer`.
MESSAGE = 'notifications/agents/message'
# Private to the initiating connection. Never put this in the broadcast list.
PLAN_ASK = 'notifications/plans/ask'
# Private as well: a run begins to use a plan its person allowed in Manage Hosts, with no question
# (`{taskId, hostId, generation, model, action}`, step 21, WP-409). The window shows it by the run.
PLAN_USE = 'notifications/plans/use'
# The notices `Engine.listen_changes` delivers, each as `{method, params}`.
CHANGES = (HOSTS_CHANGED, MODELS_CHANGED, SETTINGS_CHANGED, JOB_PROGRESS, JOBS_CHANGED, COLLECTIONS_CHANGED,
           RECIPES_CHANGED, AGENTS_CHANGED, SERVERS_CHANGED, TOOLS_CHANGED, STORAGE_FAILED, FOLDERS_CHANGED,
           IMPORT_WAITING, SKILLS_CHANGED, MESSAGE, CHANGES_REVERTED, NOTES_CHANGED, PROJECTS_CHANGED,
           PROJECT_PLANS_CHANGED, PROJECT_DIAGRAMS_CHANGED)

# How long a client waits for `sessions/deleteAll`: each session's working runs are given the time one session's
# delete gives them (the engine's STOP_SECONDS each); a session with none is deleted in a few milliseconds.
DELETE_ALL_SECONDS = 120.0

# How a `tool` run whose call did not end `ok` fails: `RUN_ERROR.code`, for a caller to act on (a command's exit
# status, `cli.runner.status_of`). Fixed: a code may be added, and none taken away or given another meaning. Here, and
# not in `tool_run`, so that a command has them without the executor.
REFUSED = 'refused'  # the policy refused the call: a deny rule, a model not allowed, a class switched off
NOBODY = 'nobody'  # the policy would ask, and nobody can be asked: the `mcp` profile, or `cli` without `canAnswer`
REJECTED = 'rejected'  # a person answered no, or never
UNANSWERED = 'unanswered'  # nobody answered: the question expired, or was walked away from
LIMIT = 'limit'  # the run reached a limit (tool calls, the cost budget) and it was not raised
INVALID = 'invalid'  # the call no longer fits a tool: none of its name is registered now, or its arguments changed
ERROR = 'error'  # the tool failed: it raised, gave an error or no result, or could not say what the call may do
CODES = (REFUSED, NOBODY, REJECTED, UNANSWERED, LIMIT, INVALID, ERROR)

# Why `SendMessage` refused a new turn in a session (`data.reason` of its UnsupportedOperationError), for a caller to
# act on: the session has a run that is not finished, or it was deleted. Fixed, as the codes above.
SESSION_BUSY = 'busy'
SESSION_DELETED = 'deleted'
# Why a call was refused to a connection whose peer this daemon started (`data.reason` of its
# ClientNotPermittedError): it may only read. A command says so in its own words (`cli.service`).
MARKED = 'marked'
# Why such a connection was refused a project's plans (the same), as `Engine._plans_refusal` decides: it cannot be told for which run its
# peer was started; that run is given no project's plans itself; or they are another project's than the one the run began in.
PLANS_UNTOLD, PLANS_NOT_GIVEN, PLANS_ELSEWHERE = 'plansUntold', 'plansNotGiven', 'plansElsewhere'
# What `projectPlans/get` gives of a plan for a person in the window alone (`own.PLAN_FOR_A_PERSON`): a program an agent started is given none of it, and a command prints none.
PLAN_PERSON = ('workers', 'workersMore', 'noteShare', 'unsaved', 'comments')
# Why an answer to a waiting run was refused (`data.reason` of its ClientNotPermittedError): it came from neither a
# window nor the connection that started the run (decision 12 of step 4). The question stays open.
NOT_YOURS = 'notYours'
# Why an answer to a plan's question was refused (`data.reason` of its TaskGenerationMismatchError): it names an older
# version of the plan document than the one the run now asks about (WP-331). The question stays open.
PLAN_VERSION = 'planVersion'
# Who cleared a session's plan document (`sessions/planDocument`'s `clearedBy`, WP-418).
CLEARED_BY_AGENT, CLEARED_BY_PERSON = 'agent', 'person'
# Why a change of a session's own settings was refused (`data.reason` of its ClientNotPermittedError): a window
# changes any session's, a command only those of a session a command made (origin `cli`), any other client none
# (step 5's decision 8). A command says so in its own words (`cli.service`).
NOT_COMMANDS = 'notCommands'
# The client kind that may answer any waiting run; in process, a caller of the profile `tab` is taken as one.
WINDOW = 'window'
# What a caller in process is taken to be, by the profile it sends with: it has no `clientInfo` of its own. The `mcp`
# profile is the in-process way to an `mcp` caller; over the socket only the door gives one.
IN_PROCESS_KINDS = {'tab': WINDOW, 'cli': 'command', 'mcp': MCP}
