"""What is particular to model conversations in storage: the tables version 12 made.

A model conversation's sessions, runs and turns are in the run store; `model_conversation_runs` and
`model_conversation_attempts` are written no more, and are kept, unread, until the upgrade that removes the old
tables (WP-40).
"""


# Version 12. Its `messages` is today's, which version 17 renames to `legacy_messages`.
def migrate_model_conversations(conn, progress=None):
    conn.execute('''CREATE TABLE model_conversation_runs(
        id TEXT PRIMARY KEY REFERENCES chats(id) ON DELETE CASCADE,
        status TEXT NOT NULL, next_turn INTEGER NOT NULL DEFAULT 0)''')
    conn.execute('''CREATE TABLE model_conversation_attempts(
        id TEXT PRIMARY KEY REFERENCES messages(uid) ON DELETE CASCADE,
        run_id TEXT NOT NULL REFERENCES model_conversation_runs(id) ON DELETE CASCADE,
        turn INTEGER NOT NULL, attempt INTEGER NOT NULL, input_uid TEXT NOT NULL,
        status TEXT NOT NULL, UNIQUE(run_id, turn, attempt))''')
    conn.execute('CREATE UNIQUE INDEX model_conversation_active ON model_conversation_attempts(run_id) WHERE status="running"')
    conn.execute('CREATE UNIQUE INDEX model_conversation_completed ON model_conversation_attempts(run_id,turn) WHERE status="complete"')
