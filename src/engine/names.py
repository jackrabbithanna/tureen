"""The names the daemon and its clients share: the protocol's versions, what a client may say it is, the notices and
one call's deadline. It imports nothing, so a client has them without the engine's calls, which bring the records'
schemas, the knowledge library and the providers (`calls`, `own` and `sessions` are where the engine reads them)."""

# The version of this binding: whole numbers. A client of another is refused, and the upgrade rule decides.
PROTOCOL_VERSION = '1'
A2A_VERSION = '1.1'
# What `clientInfo.kind` may say, and the policy profile a run it starts begins from. The kind is the client's own
# claim, and `command` grants something: the `cli` profile's request fields (`canAnswer`, `yes`) and the typed call of
# its `tool` runs (`engine._start`). What stands behind it is the socket's owner-only mode and the peer's user id (the
# same user), and the mark of a process Tureen started, which may only read (`peer`, `server`).
CLIENT_KINDS = {'window': 'tab', 'command': 'cli', 'mcp': 'mcp', 'notification': 'tab', 'search': 'tab'}

# Told to every connection when a run is added to a session, or its state moves.
LIST_CHANGED = 'notifications/tasks/list_changed'
# Told to every connection when a session is made, renamed, pinned, given settings or deleted: `{contextIds}`.
# A run added to a session, or one whose state moves, is `notifications/tasks/list_changed`; a send that makes a
# session, and a delete, cause both.
SESSIONS_CHANGED = 'notifications/sessions/list_changed'
# Told to every connection: a host added, changed or removed, its key among it (`{hostIds}`); a host's models
# pulled, deleted or unloaded (`{hostId}`); a setting set or cleared (`{keys}`), or a rule added, changed or removed
# (`{rules}`, their ids); a job's progress, no oftener than `jobs.PROGRESS_SECONDS` but for a new status and its end;
# a job begun or ended (`{id}`).
HOSTS_CHANGED = 'notifications/hosts/list_changed'
MODELS_CHANGED = 'notifications/models/list_changed'
SETTINGS_CHANGED = 'notifications/settings/changed'
JOB_PROGRESS = 'notifications/jobs/progress'
JOBS_CHANGED = 'notifications/jobs/list_changed'
# Told to every connection when anything of the knowledge library changes (`{}`): a collection, a document, an index
# or its state, or what uses an embedding model; a client reads again what it shows, as `knowledge.listeners` did.
COLLECTIONS_CHANGED = 'notifications/collections/list_changed'
# Told to every connection that may write when the engine's store could not make a write (`{message}`): every later
# write waits until `storage/retry`, as the window's Retry asks; a client attaching later reads it in `notices/get`.
STORAGE_FAILED = 'notifications/storage/failed'
# The notices `Engine.listen_changes` delivers, each as `{method, params}`.
CHANGES = (HOSTS_CHANGED, MODELS_CHANGED, SETTINGS_CHANGED, JOB_PROGRESS, JOBS_CHANGED, COLLECTIONS_CHANGED,
           STORAGE_FAILED)

# How long a client waits for `sessions/deleteAll`: each session's working runs are given the time one session's
# delete gives them (the engine's STOP_SECONDS each); a session with none is deleted in a few milliseconds.
DELETE_ALL_SECONDS = 120.0
