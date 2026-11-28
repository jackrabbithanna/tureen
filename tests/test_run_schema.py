"""The run store's tables: their schema, the upgrade to version 17, and the guarantees the database keeps."""
import base64
import re
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from legacy_schema import remove_runs
from src import database, history
from src.database import DatabaseManager, DatabaseUpgradeError
from src.image_generation import GeneratedImage, ImageResult
from src.run_store import migrate_runs

PNG = base64.b64encode(b'\x89PNG\r\n\x1a\n image').decode()
WEBP = base64.b64encode(b'RIFF\0\0\0\0WEBPVP8 still').decode()
OPEN = 'TASK_STATE_WORKING'

# The storage schema's tables, written out from its page: (name, type, not null, default, place in the key).
COLUMNS = {
    'sessions': [('id', 'TEXT', 0, None, 1), ('kind', 'TEXT', 1, None, 0), ('title', 'TEXT', 1, None, 0),
                 ('is_pinned', 'INTEGER', 1, '0', 0), ('origin', 'TEXT', 1, "'window'", 0),
                 ('settings', 'TEXT', 1, "'{}'", 0), ('created_at', 'REAL', 1, None, 0), ('updated_at', 'REAL', 1, None, 0)],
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
                  ('sha256', 'TEXT', 1, None, 0), ('created_at', 'REAL', 1, None, 0)],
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
}
LEGACY = ('legacy_messages', 'legacy_drafts', 'legacy_title_search', 'legacy_message_search')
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
        self.assertEqual(self.version(self.path), 17)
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
            # Today's tables, under their new names, with their own columns.
            self.assertIn('order_index', [c['name'] for c in conn.execute('PRAGMA table_info(legacy_messages)')])
            self.assertIn('chat_id', [c['name'] for c in conn.execute('PRAGMA table_info(legacy_drafts)')])
            for name in LEGACY:
                self.assertIsNotNone(conn.execute('SELECT 1 FROM sqlite_master WHERE name=?', (name,)).fetchone())
            # Settings are not this version's.
            for name in ('settings', 'allowed_models', 'roles', 'approval_rules', 'agent_folders', 'mcp_servers', 'model_settings'):
                self.assertIsNone(conn.execute('SELECT 1 FROM sqlite_master WHERE name=?', (name,)).fetchone())

    def test_the_old_tables_triggers_and_keys_follow_them_to_their_new_names(self):
        db = self.open()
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

    def test_legacy_schema_undoes_version_17_to_what_version_16_made(self):
        made = str(Path(self.temp.name) / 'made.db')
        with patch.object(database, 'MIGRATIONS', database.MIGRATIONS[:15]):
            DatabaseManager(made).close()
        db = self.open()
        with db._get_conn() as conn:
            remove_runs(conn)
            undone = schema(conn)
        with sqlite3.connect(made) as conn:
            conn.row_factory = sqlite3.Row
            self.assertEqual(undone, schema(conn))

    def seed(self, db):
        """One of each kind of session that version 16 kept, written through today's stores."""
        chats, workspace = db.chats, db.workspace
        chats.create_chat('chat', 'Lighthouse keeping notes', 1, 2, 'model')
        chats.save_chat('chat', [dict(uid='question', role='user', content='How bright is the lantern?', images=[PNG]),
                                 dict(uid='answer', role='assistant', content='Visible for twenty miles', model='model')])
        chats.create_chat('pinned', 'Pinned harbour log', 1, 3, 'model')
        chats.save_chat('pinned', [dict(uid='pinned-question', role='user', content='tide tables')])
        chats.update_chat_pinned('pinned', True)
        workspace.create_comparison(dict(id='comparison', prompt='Compare the foghorns', settings={}, message_uid='asked',
            targets=[dict(id='target', settings={'model': 'a'}, request={'model': 'a'})]))
        workspace.finish_comparison_target('target', dict(uid='compared', role='assistant', content='Both are loud',
                                                          response_metadata={'status': 'complete'}))
        conversations = db.model_conversations
        conversations.create_model_conversation(dict(id='conversation', prompt='Discuss the keeper', prompt_uid='opening',
                                                     settings={'rounds': 1}))
        conversations.start_model_conversation_attempt('conversation', 0, 'turn', 'opening',
                                                       dict(uid='turn', role='assistant', content=''))
        conversations.finish_model_conversation_attempt('turn', dict(uid='turn', role='assistant', content='The keeper sleeps by day',
                                                                     response_metadata={'status': 'complete'}))
        db.decisions.create_decision_run(dict(id='decision', session_id='decided', new_session=True, state='a stormy state',
                                              questions={'spam': {'type': 'noul'}}, target={}))
        db.decisions.finish_decision_run('decision', 'done', {'answers': {'spam': {'type': 'noul', 'noul': 0}}})
        db.images.create_image_run(dict(id='image', session_id='pictured', new_session=True, prompt='A lighthouse at dusk',
                                        options={}, target={'model': 'painter'}, references=[PNG]))
        db.images.finish_image_run('image', 'done', ImageResult((GeneratedImage(WEBP, 'image/webp'),), 'Here it is', None, {}))
        workspace.save_draft(dict(id='draft', mode='chat', text='unsent beacon', settings={}, revision=1, images=[PNG]))

    def version_16(self):
        """A database as version 16 stored it, holding every kind of session."""
        db = DatabaseManager(self.path)
        self.seed(db)
        with db._get_conn() as conn:
            remove_runs(conn)
            conn.execute('PRAGMA user_version=16')
            conn.commit()
        db.close()
        self.assertEqual(self.version(self.path), 16)

    def test_upgrade_from_version_16_keeps_every_old_session_readable(self):
        self.version_16()
        db = self.open()
        self.assertIn('.pre-v17-', db.backup_path)
        self.assertTrue(Path(db.backup_path).exists())
        self.assertEqual(self.version(db.backup_path), 16)
        self.assertEqual(self.version(self.path), 17)
        chat = db.chats.get_chat('chat')
        self.assertEqual([(m['role'], m['content'], m.get('images')) for m in chat['messages']],
                         [('user', 'How bright is the lantern?', [PNG]), ('assistant', 'Visible for twenty miles', None)])
        listed = {row['id']: row for row in db.workspace.list_history()}
        self.assertEqual(set(listed), {'chat', 'pinned', 'comparison', 'conversation', 'decided', 'pictured'})
        self.assertTrue(listed['pinned']['is_pinned'])
        self.assertEqual([row['id'] for row in db.workspace.list_history('harbour')], ['pinned'])
        self.assertEqual([(row['id'], row['match_uid']) for row in db.workspace.list_history('twenty')], [('chat', 'answer')])
        snapshot = history.sidebar_snapshot(db.connections, 'lante')
        self.assertEqual([row['id'] for row in snapshot['groups']['chat']], ['chat'])
        self.assertEqual([row['id'] for row in history.sidebar_snapshot(db.connections)['groups']['pinned']], ['pinned'])
        comparison = db.workspace.conversation_page('comparison')
        self.assertEqual([m['content'] for m in comparison['messages']], ['Compare the foghorns', 'Both are loud'])
        self.assertEqual([t['status'] for t in db.workspace.export_snapshot('comparison')['targets']], ['complete'])
        conversation = db.workspace.conversation_page('conversation')
        self.assertEqual([m['content'] for m in conversation['messages']], ['Discuss the keeper', 'The keeper sleeps by day'])
        self.assertEqual((conversation['run']['next_turn'], [a['status'] for a in conversation['attempts']]), (1, ['complete']))
        decided = db.workspace.conversation_page('decided')
        self.assertEqual([(r['state'], r['status']) for r in decided['runs']], [('a stormy state', 'done')])
        pictured = db.workspace.conversation_page('pictured')['runs'][0]
        self.assertEqual((pictured['prompt'], pictured['references'], pictured['text'], pictured['images']),
                         ('A lighthouse at dusk', [PNG], 'Here it is', [dict(data=WEBP, media_type='image/webp')]))
        draft = db.workspace.get_draft('draft')
        self.assertEqual((draft['text'], draft['images']), ('unsent beacon', [PNG]))
        self.assertEqual([row['id'] for row in history.sidebar_snapshot(db.connections)['groups']['drafts']], ['draft'])
        # The triggers survived the rename: new words and titles are still found.
        db.chats.append_messages('chat', [dict(uid='later', role='user', content='What about the semaphore?')], 2)
        self.assertEqual([(row['id'], row['match_uid']) for row in db.workspace.list_history('semaphore')], [('chat', 'later')])
        db.chats.update_chat_title('chat', 'Renamed watchtower', 4)
        self.assertEqual([row['id'] for row in db.workspace.list_history('watchtower')], ['chat'])
        db.chats.delete_chat('chat')
        # Nothing was written to the new tables.
        with db._get_conn() as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM legacy_message_search WHERE chat_id='chat'").fetchone()[0], 0)
            self.assertEqual(conn.execute("SELECT count(*) FROM legacy_title_search WHERE chat_id='chat'").fetchone()[0], 0)
            for table in [*COLUMNS, *SEARCH]:
                self.assertEqual(conn.execute(f'SELECT count(*) FROM {table}').fetchone()[0], 0, table)

    def test_a_second_start_changes_nothing(self):
        self.version_16()
        self.open()
        with sqlite3.connect(self.path) as conn:
            conn.row_factory = sqlite3.Row
            before = schema(conn)
        again = self.open()
        self.assertIsNone(again.backup_path)
        self.assertEqual(self.version(self.path), 17)
        with again._get_conn() as conn:
            self.assertEqual(schema(conn), before)
        self.assertEqual(again.chats.get_chat('chat')['messages'][0]['images'], [PNG])
        again.chats.create_chat('new', 'New after the upgrade', 5, 5, 'model')
        again.chats.save_chat('new', [dict(role='user', content='fresh words')])
        self.assertEqual([row['id'] for row in again.workspace.list_history('fresh')], ['new'])

    def test_a_fresh_database_starts_again_unchanged(self):
        first = self.open()
        first.chats.create_chat('chat', 'First', 1, 1, 'model')
        first.chats.save_chat('chat', [dict(role='user', content='kept', images=[PNG])])
        with first._get_conn() as conn:
            before = schema(conn)
        first.close()
        again = self.open()
        self.assertIsNone(again.backup_path)
        with again._get_conn() as conn:
            self.assertEqual(schema(conn), before)
        self.assertEqual(again.chats.get_chat('chat')['messages'], [dict(role='user', content='kept', images=[PNG])])

    def test_a_failed_upgrade_leaves_version_16_and_a_backup(self):
        with patch.object(database, 'MIGRATIONS', database.MIGRATIONS[:15]):
            old = DatabaseManager(self.path)
        old.chats.create_chat('chat', 'Kept title', 1, 1, 'model')
        old.close()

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
        db = self.open()
        self.assertEqual(self.version(self.path), 17)
        self.assertEqual([row['id'] for row in db.workspace.list_history('kept')], ['chat'])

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
            for origin in ('window', 'cli', 'mcp'):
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
                conn.execute("INSERT INTO artifacts VALUES (?,?,?,'image#1','image/png',4,'digest',1)", (s + '-made', s, s + '-run'))
                conn.execute("INSERT INTO artifacts VALUES (?,?,NULL,NULL,'image/png',4,'digest',1)", (s + '-attached', s))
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
