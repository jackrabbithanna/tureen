"""The tables sessions were kept in before the engine: the migrations that made them, and the one that drops them.

Versions 11, 12, 14 and 15 run before version 17, so `messages`, `drafts` and the two search tables they name
are the old ones, which version 17 renames to `legacy_…` with the triggers that feed them. Version 19 drops
every one of these tables; the upgrade's backup file still holds them. It also makes the table that keeps the
warning owed to the user, which names that file, until the user has read it.
"""
import os
import uuid

from .store_common import Repository


# Version 11.
def migrate_workspace(conn, progress=None):
    conn.execute('ALTER TABLE messages ADD COLUMN uid TEXT')
    conn.execute('ALTER TABLE messages ADD COLUMN extra TEXT')
    for row in conn.execute('SELECT id FROM messages').fetchall():
        conn.execute('UPDATE messages SET uid=? WHERE id=?', (str(uuid.uuid4()), row['id']))
    conn.execute('CREATE UNIQUE INDEX messages_uid ON messages(uid)')
    conn.execute('CREATE UNIQUE INDEX messages_order ON messages(chat_id, order_index)')
    conn.execute("ALTER TABLE chats ADD COLUMN kind TEXT NOT NULL DEFAULT 'chat'")
    conn.execute('CREATE INDEX chats_recent ON chats(is_pinned DESC, updated_at DESC, id)')
    conn.execute('''CREATE TABLE drafts(id TEXT PRIMARY KEY, mode TEXT NOT NULL,
        chat_id TEXT REFERENCES chats(id) ON DELETE CASCADE, text TEXT NOT NULL,
        settings TEXT NOT NULL, targets TEXT NOT NULL, revision INTEGER NOT NULL, updated_at REAL NOT NULL)''')
    conn.execute('''CREATE TABLE draft_images(draft_id TEXT REFERENCES drafts(id) ON DELETE CASCADE,
        position INTEGER NOT NULL, image_data BLOB NOT NULL, PRIMARY KEY(draft_id, position))''')
    conn.execute('''CREATE TABLE comparison_targets(id TEXT PRIMARY KEY,
        run_id TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE, position INTEGER NOT NULL,
        settings TEXT NOT NULL, request TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'queued',
        UNIQUE(run_id, position))''')
    conn.execute("CREATE VIRTUAL TABLE title_search USING fts5(chat_id UNINDEXED, title, tokenize='unicode61')")
    conn.execute("CREATE VIRTUAL TABLE message_search USING fts5(chat_id UNINDEXED, message_uid UNINDEXED, content, tokenize='unicode61')")
    conn.execute('INSERT INTO title_search(rowid,chat_id,title) SELECT rowid,id,title FROM chats')
    conn.execute("INSERT INTO message_search(rowid,chat_id,message_uid,content) SELECT id,chat_id,uid,content FROM messages WHERE role IN ('user','assistant')")
    triggers = {
        'chat_search_insert': 'AFTER INSERT ON chats BEGIN INSERT INTO title_search(rowid,chat_id,title) VALUES (new.rowid,new.id,new.title); END',
        'chat_search_update': 'AFTER UPDATE OF title ON chats BEGIN UPDATE title_search SET title=new.title WHERE rowid=old.rowid; END',
        'chat_search_delete': 'AFTER DELETE ON chats BEGIN DELETE FROM title_search WHERE rowid=old.rowid; END',
        'message_search_insert': "AFTER INSERT ON messages WHEN new.role IN ('user','assistant') BEGIN INSERT INTO message_search(rowid,chat_id,message_uid,content) VALUES (new.id,new.chat_id,new.uid,new.content); END",
        'message_search_update': "AFTER UPDATE ON messages BEGIN DELETE FROM message_search WHERE rowid=old.id; INSERT INTO message_search(rowid,chat_id,message_uid,content) SELECT new.id,new.chat_id,new.uid,new.content WHERE new.role IN ('user','assistant'); END",
        'message_search_delete': 'AFTER DELETE ON messages BEGIN DELETE FROM message_search WHERE rowid=old.id; END',
    }
    for name, sql in triggers.items():
        conn.execute(f'CREATE TRIGGER {name} {sql}')


# Version 12.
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


# Version 14: Decision runs; the session is a chat of kind 'decision'.
DECISION_MIGRATION = '''
CREATE TABLE decision_runs(
    id TEXT PRIMARY KEY REFERENCES messages(uid) ON DELETE CASCADE,
    session_id TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
    position INTEGER NOT NULL, state_mode TEXT NOT NULL DEFAULT 'text',
    questions TEXT NOT NULL, target TEXT NOT NULL, status TEXT NOT NULL,
    result TEXT, error TEXT, created_at REAL NOT NULL, finished_at REAL,
    UNIQUE(session_id, position));
'''

# Version 15: Image runs; the session is a chat of kind 'image'.
IMAGE_MIGRATION = '''
CREATE TABLE image_runs(
    id TEXT PRIMARY KEY REFERENCES messages(uid) ON DELETE CASCADE,
    session_id TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
    position INTEGER NOT NULL, output_id TEXT REFERENCES messages(uid) ON DELETE SET NULL,
    options TEXT NOT NULL, target TEXT NOT NULL, status TEXT NOT NULL,
    result TEXT, error TEXT, created_at REAL NOT NULL, finished_at REAL,
    UNIQUE(session_id, position));
CREATE INDEX image_runs_output ON image_runs(output_id);
'''

# Every table of the old sessions as version 18 has them, a table before the one its foreign keys name.
# Their indexes and triggers go with them.
TABLES = ('message_images', 'decision_runs', 'image_runs', 'model_conversation_attempts', 'model_conversation_runs',
          'comparison_targets', 'draft_images', 'legacy_drafts', 'legacy_messages', 'legacy_title_search',
          'legacy_message_search', 'chats')
# The version that drops them.
DROPPED_AT = 19
# One row while the warning about the removed sessions is owed: the backup that still holds them.
NOTICE_TABLE = 'CREATE TABLE removed_sessions_notice(backup_path TEXT)'


def drop_legacy(conn, progress=None):
    """Version 19: drop the old sessions' tables, give drafts of model conversations their type's name, and make
    the table of the warning, empty; an upgrade fills it in the same transaction (`owe_notice`)."""
    for name in TABLES:
        conn.execute(f'DROP TABLE {name}')
    # Written by earlier builds of this branch, before the type was named `conversation` (WP-36).
    conn.execute("UPDATE drafts SET mode='conversation' WHERE mode='model_conversation'")
    conn.execute(NOTICE_TABLE)


def owe_notice(conn, backup_path):
    """Note, in version 19's transaction, that the warning is owed to whoever used the database before."""
    conn.execute('INSERT INTO removed_sessions_notice(backup_path) VALUES (?)',
                 (os.path.abspath(backup_path) if backup_path else None,))


class NoticeDatabase(Repository):
    """The warning about the sessions version 19 removed, kept until the user has read it."""

    def owed(self):
        """None when nothing is owed; otherwise {'backup_path': the file that holds the old sessions}."""
        with self._get_conn() as conn:
            # A development build made version 19 for a day without this table: nothing is owed there.
            if conn.execute("SELECT 1 FROM sqlite_master WHERE name='removed_sessions_notice'").fetchone() is None:
                return None
            row = conn.execute('SELECT backup_path FROM removed_sessions_notice').fetchone()
        return None if row is None else {'backup_path': row[0]}

    def settle(self):
        """The user has read the warning."""
        with self._get_conn() as conn:
            conn.execute('DELETE FROM removed_sessions_notice')
            conn.commit()
