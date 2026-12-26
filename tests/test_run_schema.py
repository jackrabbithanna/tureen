"""The run store's tables: their schema, the upgrade to version 17, and the guarantees the database keeps."""
import re
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from legacy_schema import OLD_TABLES, database_at, old_chat, version_0_21_0
from src import database
from src.database import DatabaseManager, DatabaseUpgradeError
from src.run_store import migrate_runs
from src.search_reader import SCHEMA_VERSION

OPEN = 'TASK_STATE_WORKING'

# The storage schema's tables, written out from its page: (name, type, not null, default, place in the key).
COLUMNS = {
    'sessions': [('id', 'TEXT', 0, None, 1), ('kind', 'TEXT', 1, None, 0), ('title', 'TEXT', 1, None, 0),
                 ('is_pinned', 'INTEGER', 1, '0', 0), ('origin', 'TEXT', 1, "'window'", 0),
                 ('settings', 'TEXT', 1, "'{}'", 0), ('created_at', 'REAL', 1, None, 0), ('updated_at', 'REAL', 1, None, 0),
                 ('plan_approval', 'TEXT', 0, None, 0)],
    'runs': [('id', 'TEXT', 0, None, 1), ('session_id', 'TEXT', 1, None, 0), ('ordinal', 'INTEGER', 1, None, 0),
             ('kind', 'TEXT', 1, None, 0), ('state', 'TEXT', 1, None, 0), ('status_message', 'TEXT', 0, None, 0),
             ('generation', 'INTEGER', 1, '1', 0), ('last_sequence', 'INTEGER', 1, '0', 0), ('request', 'TEXT', 1, None, 0),
             ('usage', 'TEXT', 0, None, 0), ('created_at', 'REAL', 1, None, 0), ('updated_at', 'REAL', 1, None, 0),
             ('finished_at', 'REAL', 0, None, 0)],
    'run_events': [('session_id', 'TEXT', 1, None, 1), ('ordinal', 'INTEGER', 1, None, 2), ('sequence', 'INTEGER', 1, None, 3),
                   ('stretch_id', 'TEXT', 1, None, 0), ('type', 'TEXT', 1, None, 0), ('at', 'REAL', 1, None, 0),
                   ('event', 'TEXT', 1, None, 0), ('content', 'TEXT', 0, None, 0)],
    'run_changes': [('run_id', 'TEXT', 1, None, 1), ('generation', 'INTEGER', 1, None, 2), ('at', 'REAL', 1, None, 0),
                    ('change', 'TEXT', 1, None, 0)],
    'artifacts': [('id', 'TEXT', 0, None, 1), ('session_id', 'TEXT', 0, None, 0), ('run_id', 'TEXT', 0, None, 0),
                  ('name', 'TEXT', 0, None, 0), ('media_type', 'TEXT', 1, None, 0), ('size', 'INTEGER', 1, None, 0),
                  ('sha256', 'TEXT', 1, None, 0), ('created_at', 'REAL', 1, None, 0),
                  ('pages', 'INTEGER', 0, None, 0)],  # version 35 (WP-253): a PDF's pages
    'messages': [('uid', 'TEXT', 0, None, 1), ('session_id', 'TEXT', 1, None, 0), ('run_id', 'TEXT', 1, None, 0),
                 ('position', 'INTEGER', 1, None, 0), ('is_current', 'INTEGER', 1, '1', 0), ('role', 'TEXT', 1, None, 0),
                 ('name', 'TEXT', 0, None, 0), ('content', 'TEXT', 1, "''", 0), ('tool_calls', 'TEXT', 0, None, 0),
                 ('tool_call_id', 'TEXT', 0, None, 0)],
    'message_artifacts': [('message_uid', 'TEXT', 1, None, 1), ('position', 'INTEGER', 1, None, 2),
                          ('artifact_id', 'TEXT', 1, None, 0)],
    'drafts': [('id', 'TEXT', 0, None, 1), ('mode', 'TEXT', 1, None, 0), ('session_id', 'TEXT', 0, None, 0),
               ('text', 'TEXT', 1, None, 0), ('settings', 'TEXT', 1, None, 0), ('targets', 'TEXT', 1, None, 0),
               ('revision', 'INTEGER', 1, None, 0), ('updated_at', 'REAL', 1, None, 0)],
    'draft_artifacts': [('draft_id', 'TEXT', 1, None, 1), ('position', 'INTEGER', 1, None, 2),
                        ('artifact_id', 'TEXT', 1, None, 0)],
    # Version 46 (WP-330).
    'plan_documents': [('session_id', 'TEXT', 1, None, 1), ('version', 'INTEGER', 1, None, 2), ('run_id', 'TEXT', 1, None, 0),
                       ('at', 'REAL', 1, None, 0), ('size', 'INTEGER', 1, None, 0), ('text', 'TEXT', 1, None, 0)],
}
WITHOUT_ROWID = {'run_events', 'run_changes', 'message_artifacts', 'draft_artifacts'}
SEARCH = {'title_search': ['session_id', 'title'], 'message_search': ['session_id', 'message_uid', 'content']}
# Name: (table, unique, partial, [(column, descending)]).
INDEXES = {
    'sessions_recent': ('sessions', 0, 0, [('is_pinned', 1), ('updated_at', 1), ('id', 0)]),
    'runs_one_open': ('runs', 1, 1, [('session_id', 0)]),
    'runs_by_state': ('runs', 0, 0, [('state', 0), ('created_at', 1)]),
    'artifacts_by_run': ('artifacts', 0, 0, [('run_id', 0)]),
    'artifacts_by_session': ('artifacts', 0, 0, [('session_id', 0)]),
    'messages_current': ('messages', 1, 1, [('session_id', 0), ('position', 0)]),
    'messages_by_run': ('messages', 0, 0, [('run_id', 0)]),
}
# Table: {(columns, parent, parent columns, on delete)}.
FOREIGN_KEYS = {
    'sessions': set(),
    'runs': {(('session_id',), 'sessions', ('id',), 'CASCADE')},
    'run_events': {(('session_id', 'ordinal'), 'runs', ('session_id', 'ordinal'), 'CASCADE')},
    'run_changes': {(('run_id',), 'runs', ('id',), 'CASCADE')},
    'artifacts': {(('session_id',), 'sessions', ('id',), 'CASCADE'), (('run_id',), 'runs', ('id',), 'CASCADE')},
    'messages': {(('session_id',), 'sessions', ('id',), 'CASCADE'), (('run_id',), 'runs', ('id',), 'CASCADE')},
    'message_artifacts': {(('message_uid',), 'messages', ('uid',), 'CASCADE'),
                          (('artifact_id',), 'artifacts', ('id',), 'CASCADE')},
    'drafts': {(('session_id',), 'sessions', ('id',), 'CASCADE')},
    'draft_artifacts': {(('draft_id',), 'drafts', ('id',), 'CASCADE'), (('artifact_id',), 'artifacts', ('id',), 'CASCADE')},
    'plan_documents': {(('session_id',), 'sessions', ('id',), 'CASCADE'), (('run_id',), 'runs', ('id',), 'CASCADE')},
}
# A table name that, in a trigger or a foreign key of the old tables, would mean a new table.
NEW_NAME = re.compile(r'(?<![\w"])"?(messages|drafts|title_search|message_search)"?(?![\w])')


def foreign_keys(conn, table):
    keys: dict = {}
    for row in conn.execute(f'PRAGMA foreign_key_list({table})'):
        columns, parent, to, action = keys.get(row['id'], ((), row['table'], (), row['on_delete']))
        keys[row['id']] = (columns + (row['from'],), parent, to + (row['to'],), action)
    return set(keys.values())


def schema(conn):
    """Every table's columns and foreign keys, and every index and trigger, by name."""
    shape = {}
    for row in conn.execute("SELECT type,name,tbl_name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' ORDER BY name"):
        if row['type'] == 'table':
            shape[row['name']] = ([tuple(c)[1:] for c in conn.execute(f'PRAGMA table_info("{row["name"]}")')],
                                  sorted(foreign_keys(conn, f'"{row["name"]}"')))
        else:
            shape[row['name']] = (row['type'], row['tbl_name'])
    return shape


class RunSchemaTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = str(Path(self.temp.name) / 'tureen.db')

    def open(self, path=None):
        db = DatabaseManager(path or self.path)
        self.addCleanup(db.close)
        return db

    def version(self, path):
        with sqlite3.connect(path) as conn:
            return conn.execute('PRAGMA user_version').fetchone()[0]

    def test_a_new_database_has_the_schemas_tables_as_written(self):
        db = self.open()
        self.assertEqual(self.version(self.path), SCHEMA_VERSION)
        self.assertIsNone(db.backup_path)
        with db._get_conn() as conn:
            for table, columns in COLUMNS.items():
                with self.subTest(table=table):
                    self.assertEqual([(c['name'], c['type'], c['notnull'], c['dflt_value'], c['pk'])
                                      for c in conn.execute(f'PRAGMA table_info({table})')], columns)
                    listed = conn.execute('SELECT type,wr FROM pragma_table_list WHERE name=?', (table,)).fetchone()
                    self.assertEqual(tuple(listed), ('table', int(table in WITHOUT_ROWID)))
                    self.assertEqual(foreign_keys(conn, table), FOREIGN_KEYS[table])
            for table, columns in SEARCH.items():
                with self.subTest(table=table):
                    self.assertEqual([c['name'] for c in conn.execute(f'PRAGMA table_info({table})')], columns)
                    sql = conn.execute('SELECT sql FROM sqlite_master WHERE name=?', (table,)).fetchone()[0]
                    self.assertIn('USING fts5(', sql)
                    self.assertIn("tokenize='unicode61'", sql)
            for name, (table, unique, partial, columns) in INDEXES.items():
                with self.subTest(index=name):
                    listed = {row['name']: row for row in conn.execute(f'PRAGMA index_list({table})')}
                    self.assertEqual((listed[name]['unique'], listed[name]['partial']), (unique, partial))
                    self.assertEqual([(row['name'], row['desc']) for row in conn.execute(f'PRAGMA index_xinfo({name})')
                                      if row['key']], columns)
            one_open = conn.execute("SELECT sql FROM sqlite_master WHERE name='runs_one_open'").fetchone()[0]
            self.assertEqual(set(re.findall(r"'(TASK_STATE_\w+)'", one_open)), {
                'TASK_STATE_SUBMITTED', 'TASK_STATE_WORKING', 'TASK_STATE_INPUT_REQUIRED', 'TASK_STATE_AUTH_REQUIRED'})
            self.assertTrue(conn.execute("SELECT sql FROM sqlite_master WHERE name='messages_current'")
                            .fetchone()[0].endswith('WHERE is_current'))
            # The old tables, which version 17 renamed, version 19 dropped (test_upgrade).
            for name in OLD_TABLES:
                self.assertIsNone(conn.execute('SELECT 1 FROM sqlite_master WHERE name=?', (name,)).fetchone())
            # The settings tables are version 18's, checked in test_settings_store.

    def test_the_old_tables_triggers_and_keys_follow_them_to_their_new_names(self):
        db = database_at(self.path, 18)
        self.addCleanup(db.close)
        with db._get_conn() as conn:
            triggers = {row['name']: (row['tbl_name'], row['sql']) for row in
                        conn.execute("SELECT name,tbl_name,sql FROM sqlite_master WHERE type='trigger'")}
            search = {name: table for name, (table, _) in triggers.items() if '_search_' in name}
            self.assertEqual(search, {
                'chat_search_insert': 'chats', 'chat_search_update': 'chats', 'chat_search_delete': 'chats',
                'message_search_insert': 'legacy_messages', 'message_search_update': 'legacy_messages',
                'message_search_delete': 'legacy_messages'})
            for name, (_, sql) in triggers.items():
                with self.subTest(trigger=name):
                    body = sql.split(' ', 2)[2].replace(name, '')
                    self.assertIsNone(NEW_NAME.search(body), sql)
                    if name in search:
                        self.assertIn('legacy_title_search' if name.startswith('chat') else 'legacy_message_search', sql)
            parents = {table: {key[1] for key in foreign_keys(conn, table)} for table in
                       ('message_images', 'decision_runs', 'image_runs', 'model_conversation_attempts', 'draft_images')}
            self.assertEqual(parents, {'message_images': {'legacy_messages'}, 'decision_runs': {'legacy_messages', 'chats'},
                                       'image_runs': {'legacy_messages', 'chats'},
                                       'model_conversation_attempts': {'legacy_messages', 'model_conversation_runs'},
                                       'draft_images': {'legacy_drafts'}})
            self.assertEqual(foreign_keys(conn, 'legacy_drafts'), {(('chat_id',), 'chats', ('id',), 'CASCADE')})
            indexes = {row['name']: row['tbl_name'] for row in conn.execute("SELECT name,tbl_name FROM sqlite_master WHERE type='index'")}
            for name in ('messages_uid', 'messages_order', 'idx_messages_chat_id'):
                self.assertEqual(indexes[name], 'legacy_messages')

    def version_16(self):
        """A database as 0.21.0 left it, at version 16, with an old chat."""
        version_0_21_0(self.path)
        with sqlite3.connect(self.path) as conn:
            old_chat(conn, 'chat', 'Kept title', [dict(uid='question', role='user', content='kept words')])
            conn.commit()

    def test_upgrade_from_version_16_renames_the_old_tables_and_makes_the_new_ones_empty(self):
        self.version_16()
        db = database_at(self.path, 18)
        self.addCleanup(db.close)
        self.assertIn('.pre-v18-', db.backup_path)
        self.assertEqual(self.version(db.backup_path), 16)
        with db._get_conn() as conn:
            self.assertEqual([tuple(row) for row in conn.execute('SELECT chat_id, uid, content FROM legacy_messages')],
                             [('chat', 'question', 'kept words')])
            # The triggers survived the rename: the old search tables are still fed.
            self.assertEqual(conn.execute("SELECT count(*) FROM legacy_message_search WHERE legacy_message_search MATCH 'kept'")
                             .fetchone()[0], 1)
            conn.execute("UPDATE chats SET title='Renamed watchtower' WHERE id='chat'")
            self.assertEqual(conn.execute("SELECT chat_id FROM legacy_title_search WHERE legacy_title_search MATCH 'watchtower'")
                             .fetchall()[0][0], 'chat')
            conn.rollback()
            for table in [*(name for name in COLUMNS if name != 'plan_documents'), *SEARCH]:
                self.assertEqual(conn.execute(f'SELECT count(*) FROM {table}').fetchone()[0], 0, table)

    def test_a_fresh_database_starts_again_unchanged(self):
        first = self.open()
        with first._get_conn() as conn:
            self.add_session(conn, 'kept')
            conn.commit()
            before = schema(conn)
        first.close()
        again = self.open()
        self.assertIsNone(again.backup_path)
        with again._get_conn() as conn:
            self.assertEqual(schema(conn), before)
        self.assertEqual(again.runs.get_session('kept')['title'], 'A title')

    def test_a_failed_upgrade_leaves_version_16_and_a_backup(self):
        self.version_16()

        def fail(conn, progress=None):
            migrate_runs(conn)
            raise ValueError('injected failure')
        with patch.object(database, 'MIGRATIONS', database.MIGRATIONS[:15] + [fail]):
            with self.assertRaises(DatabaseUpgradeError) as caught:
                DatabaseManager(self.path)
        self.assertTrue(Path(caught.exception.backup_path).exists())
        self.assertEqual(self.version(self.path), 16)
        with sqlite3.connect(self.path) as conn:
            names = {row[0] for row in conn.execute('SELECT name FROM sqlite_master')}
            self.assertFalse(names & {'sessions', 'runs', 'legacy_messages', 'legacy_drafts'})
            self.assertIn('order_index', [c[1] for c in conn.execute('PRAGMA table_info(messages)')])
            self.assertEqual(conn.execute('SELECT title FROM chats').fetchall(), [('Kept title',)])
        self.open()
        self.assertEqual(self.version(self.path), SCHEMA_VERSION)

    def add_session(self, conn, id):
        conn.execute("INSERT INTO sessions(id,kind,title,created_at,updated_at) VALUES (?,'chat','A title',1,1)", (id,))

    def add_run(self, conn, id, session, ordinal, state=OPEN):
        conn.execute("INSERT INTO runs(id,session_id,ordinal,kind,state,request,created_at,updated_at) "
                     "VALUES (?,?,?,'chat',?,'{}',1,1)", (id, session, ordinal, state))

    def add_event(self, conn, session, ordinal, sequence):
        conn.execute("INSERT INTO run_events VALUES (?,?,?,'stretch','RUN_STARTED',1,'{}',NULL)", (session, ordinal, sequence))

    def add_message(self, conn, uid, session, run, position):
        conn.execute("INSERT INTO messages(uid,session_id,run_id,position,role,content) VALUES (?,?,?,?,'user','words')",
                     (uid, session, run, position))

    def test_the_database_keeps_the_guarantees(self):
        db = self.open()
        with db._get_conn() as conn:
            self.add_session(conn, 's')
            self.add_run(conn, 'r1', 's', 1)
            with self.assertRaises(sqlite3.IntegrityError):
                self.add_run(conn, 'r2', 's', 2, 'TASK_STATE_INPUT_REQUIRED')
            conn.execute("UPDATE runs SET state='TASK_STATE_COMPLETED' WHERE id='r1'")
            self.add_run(conn, 'r2', 's', 2)
            with self.assertRaises(sqlite3.IntegrityError):
                self.add_run(conn, 'r3', 's', 2, 'TASK_STATE_COMPLETED')
            self.add_message(conn, 'm1', 's', 'r1', 0)
            with self.assertRaises(sqlite3.IntegrityError):
                self.add_message(conn, 'm2', 's', 'r2', 0)
            conn.execute("UPDATE messages SET is_current=0 WHERE uid='m1'")
            self.add_message(conn, 'm2', 's', 'r2', 0)
            self.assertEqual([tuple(row) for row in conn.execute('SELECT uid,is_current FROM messages ORDER BY uid')],
                             [('m1', 0), ('m2', 1)])
            self.add_event(conn, 's', 1, 1)
            with self.assertRaises(sqlite3.IntegrityError):
                self.add_event(conn, 's', 1, 1)
            self.add_event(conn, 's', 1, 2)
            with self.assertRaises(sqlite3.IntegrityError):
                self.add_event(conn, 's', 9, 1)
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("INSERT INTO sessions(id,kind,title,origin,created_at,updated_at) VALUES ('web','chat','t','web',1,1)")
            for origin in ('window', 'cli', 'mcp', 'quick'):
                conn.execute("INSERT INTO sessions(id,kind,title,origin,created_at,updated_at) VALUES (?,'chat','t',?,1,1)",
                             (origin, origin))
            conn.commit()

    def test_deleting_a_session_removes_everything_below_it(self):
        db = self.open()
        with db._get_conn() as conn:
            for s in ('gone', 'kept'):
                self.add_session(conn, s)
                self.add_run(conn, s + '-run', s, 1)
                self.add_event(conn, s, 1, 1)
                self.add_event(conn, s, 1, 2)
                conn.execute("INSERT INTO run_changes VALUES (?,1,1,'{}')", (s + '-run',))
                conn.execute("INSERT INTO artifacts VALUES (?,?,?,'image#1','image/png',4,'digest',1,NULL)", (s + '-made', s, s + '-run'))
                conn.execute("INSERT INTO artifacts VALUES (?,?,NULL,NULL,'image/png',4,'digest',1,NULL)", (s + '-attached', s))
                self.add_message(conn, s + '-message', s, s + '-run', 0)
                conn.execute('INSERT INTO message_artifacts VALUES (?,0,?)', (s + '-message', s + '-made'))
                conn.execute("INSERT INTO drafts VALUES (?,'chat',?,'unsent','{}','[]',1,1)", (s + '-draft', s))
                conn.execute('INSERT INTO draft_artifacts VALUES (?,0,?)', (s + '-draft', s + '-attached'))
            conn.commit()
            tables = ('runs', 'run_events', 'run_changes', 'artifacts', 'messages', 'message_artifacts', 'drafts', 'draft_artifacts')
            counts = {t: conn.execute(f'SELECT count(*) FROM {t}').fetchone()[0] for t in tables}
            conn.execute("DELETE FROM sessions WHERE id='gone'")
            conn.commit()
            naming = {
                'runs': "session_id='gone'", 'run_events': "session_id='gone'", 'run_changes': "run_id='gone-run'",
                'artifacts': "id LIKE 'gone-%' OR session_id='gone'", 'messages': "session_id='gone'",
                'message_artifacts': "message_uid='gone-message' OR artifact_id LIKE 'gone-%'",
                'drafts': "session_id='gone'", 'draft_artifacts': "draft_id='gone-draft' OR artifact_id LIKE 'gone-%'"}
            for table, where in naming.items():
                with self.subTest(table=table):
                    self.assertEqual(conn.execute(f'SELECT count(*) FROM {table} WHERE {where}').fetchone()[0], 0)
                    self.assertEqual(conn.execute(f'SELECT count(*) FROM {table}').fetchone()[0], counts[table] // 2)
        # The search tables are not cascaded by SQLite; the engine removes their entries with the session.

    def test_the_log_is_read_by_its_key(self):
        db = self.open()
        reads = ('SELECT * FROM run_events WHERE session_id=? AND ordinal=? AND sequence>? ORDER BY sequence',
                 'SELECT * FROM run_events WHERE session_id=? ORDER BY ordinal,sequence')
        with db._get_conn() as conn:
            for sql in reads:
                with self.subTest(sql=sql):
                    plan = [row[3] for row in conn.execute('EXPLAIN QUERY PLAN ' + sql, ('s', 1, 0)[:sql.count('?')])]
                    self.assertTrue(plan)
                    for step in plan:
                        self.assertTrue(step.startswith('SEARCH run_events USING PRIMARY KEY'), plan)
                        self.assertNotIn('TEMP B-TREE', step)


if __name__ == '__main__':
    unittest.main()
