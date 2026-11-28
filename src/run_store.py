"""The run store: sessions, their runs' event logs, artifacts, and the rows derived from them.

Version 17 creates its tables. Four of today's tables had the names the new ones take, so they are
renamed first and kept under `legacy_` names for the types that have not moved yet.
"""

# Today's tables that the new schema takes the names of.
LEGACY = ('messages', 'drafts', 'title_search', 'message_search')

SCHEMA = '''
CREATE TABLE sessions(
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    title TEXT NOT NULL,
    is_pinned INTEGER NOT NULL DEFAULT 0,
    origin TEXT NOT NULL DEFAULT 'window' CHECK(origin IN ('window', 'cli', 'mcp')),
    settings TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL);
CREATE INDEX sessions_recent ON sessions(is_pinned DESC, updated_at DESC, id);
CREATE TABLE runs(
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    ordinal INTEGER NOT NULL,
    kind TEXT NOT NULL,
    state TEXT NOT NULL,
    status_message TEXT,
    generation INTEGER NOT NULL DEFAULT 1,
    last_sequence INTEGER NOT NULL DEFAULT 0,
    request TEXT NOT NULL,
    usage TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    finished_at REAL,
    UNIQUE(session_id, ordinal));
CREATE UNIQUE INDEX runs_one_open ON runs(session_id)
    WHERE state IN ('TASK_STATE_SUBMITTED','TASK_STATE_WORKING',
                    'TASK_STATE_INPUT_REQUIRED','TASK_STATE_AUTH_REQUIRED');
CREATE INDEX runs_by_state ON runs(state, created_at DESC);
CREATE TABLE run_events(
    session_id TEXT NOT NULL,
    ordinal INTEGER NOT NULL,
    sequence INTEGER NOT NULL,
    stretch_id TEXT NOT NULL,
    type TEXT NOT NULL,
    at REAL NOT NULL,
    event TEXT NOT NULL,
    content TEXT,
    PRIMARY KEY(session_id, ordinal, sequence),
    FOREIGN KEY(session_id, ordinal) REFERENCES runs(session_id, ordinal) ON DELETE CASCADE
) WITHOUT ROWID;
CREATE TABLE run_changes(
    run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    generation INTEGER NOT NULL,
    at REAL NOT NULL,
    change TEXT NOT NULL,
    PRIMARY KEY(run_id, generation)) WITHOUT ROWID;
CREATE TABLE artifacts(
    id TEXT PRIMARY KEY,
    session_id TEXT REFERENCES sessions(id) ON DELETE CASCADE,
    run_id TEXT REFERENCES runs(id) ON DELETE CASCADE,
    name TEXT,
    media_type TEXT NOT NULL,
    size INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    created_at REAL NOT NULL);
CREATE INDEX artifacts_by_run ON artifacts(run_id);
CREATE INDEX artifacts_by_session ON artifacts(session_id);
CREATE TABLE messages(
    uid TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    is_current INTEGER NOT NULL DEFAULT 1,
    role TEXT NOT NULL,
    name TEXT,
    content TEXT NOT NULL DEFAULT '',
    tool_calls TEXT,
    tool_call_id TEXT);
CREATE UNIQUE INDEX messages_current ON messages(session_id, position) WHERE is_current;
CREATE INDEX messages_by_run ON messages(run_id);
CREATE TABLE message_artifacts(
    message_uid TEXT NOT NULL REFERENCES messages(uid) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    artifact_id TEXT NOT NULL REFERENCES artifacts(id) ON DELETE CASCADE,
    PRIMARY KEY(message_uid, position)) WITHOUT ROWID;
CREATE VIRTUAL TABLE title_search USING fts5(session_id UNINDEXED, title, tokenize='unicode61');
CREATE VIRTUAL TABLE message_search USING fts5(session_id UNINDEXED, message_uid UNINDEXED, content, tokenize='unicode61');
CREATE TABLE drafts(
    id TEXT PRIMARY KEY,
    mode TEXT NOT NULL,
    session_id TEXT REFERENCES sessions(id) ON DELETE CASCADE,
    text TEXT NOT NULL,
    settings TEXT NOT NULL,
    targets TEXT NOT NULL,
    revision INTEGER NOT NULL,
    updated_at REAL NOT NULL);
CREATE TABLE draft_artifacts(
    draft_id TEXT NOT NULL REFERENCES drafts(id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    artifact_id TEXT NOT NULL REFERENCES artifacts(id) ON DELETE CASCADE,
    PRIMARY KEY(draft_id, position)) WITHOUT ROWID;
'''


def migrate_runs(conn, progress=None):
    """Version 17: move the four old tables aside, then create the new schema beside the rest."""
    # Renaming also rewrites the triggers, foreign keys and indexes that name them.
    for name in LEGACY:
        conn.execute(f'ALTER TABLE {name} RENAME TO legacy_{name}')
    for statement in SCHEMA.split(';'):
        if statement.strip():
            conn.execute(statement)
