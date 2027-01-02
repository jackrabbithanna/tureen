"""The upgrade to version 47: the old sessions' tables dropped after a backup, everything else kept as it was, and the
engine's tables made; and the versions of development builds, which are refused."""
import contextlib
import os
import re
import sqlite3
import tempfile
import time
import types
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

import engine_kind as kit
from engine_kind import until
from pdf_kit import TWO_PAGES
from legacy_schema import (OLD_INDEXES, OLD_TABLES, OLD_TRIGGERS, RUN_TABLES, SCHEMA_0_21_0, TAKEN, before_project_plans, database_at, old_chat,
                           old_comparison, old_conversation, old_decision, old_draft, old_image, version_0_21_0)
from src import database
from src.connections import ConnectionProvider
from src.database import DatabaseManager, DatabaseUpgradeError
from src.engine import records as rec
from src.knowledge import make_document, new_config
from src.knowledge_store import KnowledgeDatabase
from src.notes_store import EVERYWHERE, in_folder
from src.origin_store import FIELDS
from src.rule_store import INDEX as RULES_KEY
from src.runtime import Runtime
from src.vectors import vector_table
from src.search_reader import SCHEMA_VERSION
from src.tools.types import TRUSTED, UNMARKED, kept_chat_use
from src.session_states import states_of
from test_vectors import add_index
import store_reads

PNG = b'\x89PNG\r\n\x1a\n'
# Images big enough that giving their space back shows in the file's size.
PHOTO = PNG + os.urandom(3 * 1024 * 1024)
TOOL = {'kind': 'tool', 'name': 'echo'}
# The full-text tables' shadow tables.
SHADOW = re.compile(r'^(title_search|message_search)_(data|idx|content|docsize|config)$')


def before_trust(conn):
    """Take from a database what version 64 adds to the tools of outside servers (WP-463), and versions 65 to 70 (WP-465, WP-467)."""
    before_project_plans(conn)
    conn.execute('ALTER TABLE mcp_server_tool_list DROP COLUMN trusted')


def before_costs(conn):
    """Take from a database what version 61 adds to the runs (WP-441), version 62 (WP-444) and 64 (WP-463)."""
    before_trust(conn)
    conn.execute('DROP TABLE run_instructions')
    conn.execute('DROP INDEX runs_of_project')
    for column in ('cost', 'cost_unknown', 'on_plan'):
        conn.execute(f'ALTER TABLE runs DROP COLUMN {column}')
    conn.execute('CREATE INDEX runs_of_project ON runs(project_id, created_at DESC)')


def before_rules(conn):
    """Take from a database what version 60 adds to the approval rules (WP-439), version 61 (WP-441) and 62 (WP-444)."""
    before_costs(conn)
    for index in ('approval_rules_project', 'approval_rules_key'):
        conn.execute(f'DROP INDEX {index}')
    for column in ('folders', 'project_id'):  # the first's check names the second
        conn.execute(f'ALTER TABLE approval_rules DROP COLUMN {column}')
    conn.execute(RULES_KEY)


def master(conn):
    """Every entry of `sqlite_master` but its page numbers."""
    return sorted(tuple(row) for row in conn.execute('SELECT type, name, tbl_name, sql FROM sqlite_master'))


def kept(conn):
    """Every row of every table an upgrade must leave alone, by table, over the columns the table has here."""
    names = [row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
    rows = {}
    for name in names:
        if name in OLD_TABLES or SHADOW.match(name) or name.startswith('sqlite_'):
            continue
        columns = [row[1] for row in conn.execute(f'PRAGMA table_info("{name}")')]
        rows[name] = (columns, sorted((tuple(row) for row in conn.execute(f'SELECT * FROM "{name}"')), key=repr))
    return rows


def kept_after(conn, before):
    """The same tables, read after the upgrade over the columns they had before it."""
    return {name: (columns, sorted((tuple(row) for row in conn.execute(
                f'SELECT {", ".join(chr(34) + c + chr(34) for c in columns)} FROM "{name}"')), key=repr))
            for name, (columns, _rows) in before.items()}


def old_sessions(conn):
    """One of each kind of session the stores before the engine kept, with images, and drafts."""
    old_chat(conn, 'chat', 'Lighthouse keeping notes', [
        dict(uid='question', role='user', content='How bright is the lantern?', images=[PHOTO]),
        dict(uid='answer', role='assistant', content='Visible for twenty miles', model='model',
             response_metadata={'status': 'complete'})], options={'temperature': 0.5})
    old_chat(conn, 'pinned', 'Pinned harbour log', [dict(uid='pinned-question', role='user', content='tide tables')],
             pinned=True)
    old_comparison(conn, 'comparison', 'Compare the foghorns', 'Both are loud')
    old_conversation(conn, 'conversation', 'Discuss the keeper', 'The keeper sleeps by day')
    old_decision(conn, 'decision', 'decided', 'a stormy state', {'spam': {'type': 'noul'}},
                 {'answers': {'spam': {'type': 'noul', 'noul': 0}}})
    old_image(conn, 'image', 'pictured', 'A lighthouse at dusk', [PHOTO])
    old_draft(conn, 'draft', 'unsent beacon', images=[PHOTO])
    old_draft(conn, 'chat-draft', 'more about the lantern', chat_id='chat')


def knowledge(path):
    """A collection with a document, its index and vectors, and an image document, through the knowledge store."""
    connections = ConnectionProvider(str(path))
    try:
        db = types.SimpleNamespace(knowledge=KnowledgeDatabase(connections), _get_conn=connections.connection)
        config = new_config('qwen3-embedding:0.6b', 'digest')
        document, config, chunks = add_index(db, 'indexed', [[1, 0], [0, 1], [.6, .8]], config)
        db.knowledge.create_knowledge_collection(dict(
            id='manuals', name='Manuals', config_id=config['id'], host='http://localhost:11434', model=config['model'],
            chunk_size=1600, overlap=200, created_at=1, updated_at=2), [document['id']])
        with connections.connection() as conn:
            conn.execute("UPDATE knowledge_collection_documents SET index_id='indexed' WHERE collection_id='manuals'")
            conn.commit()
        picture = dict(make_document('Chart', 'A chart of the harbour.'), media_type='image/png',
                       media=dict(mime='image/png', data=PNG + b'chart', width=4, height=3))
        db.knowledge.add_knowledge_document(picture)
        return config
    finally:
        connections.close()


class UpgradeCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.path = self.folder / 'tureen.db'

    def open(self, path=None):
        db = DatabaseManager(str(path or self.path))
        self.addCleanup(db.close)
        return db

    def size(self):
        """The database's size on disk, its write-ahead log included."""
        return sum(path.stat().st_size for path in (self.path, Path(str(self.path) + '-wal')) if path.exists())

    def version(self, path):
        with sqlite3.connect(path) as conn:
            return conn.execute('PRAGMA user_version').fetchone()[0]

    def read(self, path, read):
        """What `read` gives of a database file, over a connection that has sqlite-vec."""
        connections = ConnectionProvider(str(path))
        try:
            with connections.connection() as conn:
                return read(conn)
        finally:
            connections.close()

    def release_0_21_0(self):
        """A database 0.21.0 left: a host, knowledge, and old sessions holding images. Returns the knowledge config."""
        version_0_21_0(self.path)
        with contextlib.closing(sqlite3.connect(self.path)) as conn:
            conn.execute("INSERT INTO hosts(id,name,hostname,is_default,provider,credential_id) "
                         "VALUES ('host-1','Desk','http://localhost:11434',1,'ollama',NULL), "
                         "('host-2','Router','https://openrouter.ai/api/v1',0,'openrouter','key-ref')")
            old_sessions(conn)
            conn.commit()
        return knowledge(self.path)

    def pages(self, conn):
        """The database's size in pages, and how many of them are free."""
        return (conn.execute('PRAGMA page_count').fetchone()[0] * conn.execute('PRAGMA page_size').fetchone()[0],
                conn.execute('PRAGMA freelist_count').fetchone()[0])

    def assertNoOldTables(self, conn):
        names = {row[0] for row in conn.execute('SELECT name FROM sqlite_master')}
        self.assertEqual(names & {*(set(OLD_TABLES) - set(TAKEN)), *OLD_INDEXES, *OLD_TRIGGERS}, set())
        # The four names the run store took are its own tables.
        for name, column in (('messages', 'order_index'), ('drafts', 'chat_id'), ('title_search', 'chat_id'),
                             ('message_search', 'chat_id')):
            self.assertNotIn(column, [row[1] for row in conn.execute(f'PRAGMA table_info({name})')])
        if 'sqlite_sequence' in names:
            self.assertEqual(conn.execute("SELECT count(*) FROM sqlite_sequence WHERE name IN ('messages', 'message_images')")
                             .fetchone()[0], 0)


class ReleaseUpgradeTests(UpgradeCase):
    """A database of 0.21.0, the release before the engine, upgraded to the current version."""

    def test_the_release_schema_is_what_the_migrations_make_of_a_new_database(self):
        version_0_21_0(self.path)
        made = self.folder / 'made.db'
        database_at(made, 16).close()
        self.assertEqual(self.version(made), 16)
        self.assertEqual(self.version(self.path), 16)
        with sqlite3.connect(made) as conn, sqlite3.connect(self.path) as release:
            self.assertEqual(master(conn), master(release))
        self.assertEqual(len(SCHEMA_0_21_0), 45)

    def test_an_upgrade_drops_the_old_sessions_and_keeps_the_rest(self):
        config = self.release_0_21_0()
        before = self.read(self.path, kept)
        self.assertEqual(set(before), {'hosts', 'knowledge_documents', 'embedding_configs', 'knowledge_indexes',
                                       'knowledge_chunks', 'knowledge_collections', 'knowledge_collection_documents',
                                       'knowledge_web_sources', 'knowledge_media'} | {name for name in before if name.startswith('knowledge_vec_')})
        vectors = vector_table(config['id'])
        self.assertIn(vectors, before)
        self.assertEqual({name for name, (_c, rows) in before.items() if not rows and not name.startswith(vectors)},
                         {'knowledge_web_sources'})
        size, free = self.read(self.path, self.pages)
        self.assertGreater(size, 9 * 1024 * 1024)
        self.assertEqual(free, 0)
        db = self.open()
        self.assertEqual(self.version(self.path), SCHEMA_VERSION)
        # The backup holds the database as it was, old sessions and all.
        self.assertIn(f'.pre-v{SCHEMA_VERSION}-', db.backup_path)
        self.assertEqual(db.upgraded_from, 16)
        self.assertTrue(db.removed_old_sessions)
        # The warning is owed, naming the backup, until the user has read it.
        self.assertEqual(db.notices.owed(), {'backup_path': db.backup_path})
        self.assertEqual(self.version(db.backup_path), 16)
        with sqlite3.connect(f'file:{db.backup_path}?mode=ro', uri=True) as backup:
            self.assertEqual(backup.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
            self.assertEqual(sorted(row[0] for row in backup.execute('SELECT id FROM chats')),
                             ['chat', 'comparison', 'conversation', 'decided', 'pictured', 'pinned'])
            self.assertEqual(backup.execute("SELECT content FROM messages WHERE uid='question'").fetchone()[0],
                             'How bright is the lantern?')
            self.assertEqual(backup.execute('SELECT count(*) FROM message_images').fetchone()[0], 2)
            self.assertEqual(backup.execute('SELECT count(*) FROM drafts').fetchone()[0], 2)
        with db._get_conn() as conn:
            self.assertNoOldTables(conn)
            # Hosts, knowledge and vectors are as they were, to the byte.
            self.assertEqual(kept_after(conn, before), before)
            self.assertEqual(conn.execute('PRAGMA foreign_key_check').fetchall(), [])
            self.assertEqual(conn.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
            # The new tables are there, and empty.
            for name in RUN_TABLES:
                with self.subTest(table=name):
                    self.assertEqual(conn.execute(f'SELECT count(*) FROM {name}').fetchone()[0], 0)
        self.assertEqual([hit['id'] for hit in db.knowledge.search_knowledge(config['id'], {'indexed': None}, [1, 0], count=1)],
                         ['indexed-00000'])
        self.assertEqual([c['id'] for c in db.knowledge.knowledge_collections()], ['manuals'])
        self.assertTrue((self.folder / 'artifacts').is_dir())
        # The space the old images took is given back.
        with db._get_conn() as conn:
            self.assertEqual(self.pages(conn)[1], 0)
            self.assertLess(self.pages(conn)[0], size - 8 * 1024 * 1024)
        self.assertLess(self.size(), size - 8 * 1024 * 1024)
        db.close()
        # A second start upgrades nothing and makes no backup.
        with sqlite3.connect(self.path) as conn:
            shape = master(conn)
        again = self.open()
        self.assertEqual((again.backup_path, again.upgraded_from, again.removed_old_sessions), (None, None, False))
        self.assertEqual(again.notices.owed(), {'backup_path': db.backup_path})
        again.notices.settle()
        self.assertIsNone(again.notices.owed())
        with again._get_conn() as conn:
            self.assertEqual(master(conn), shape)
        self.assertEqual(len(list(self.folder.glob('*.bak'))), 1)

    def test_the_app_opens_an_upgraded_release_and_starts_a_session(self):
        self.release_0_21_0()
        kinds = {kind.name: kind for kind in kit.kinds()}
        runtime = Runtime(str(self.folder), kinds=kinds.values()).start()
        self.addCleanup(runtime.stop)
        storage = runtime.context.storage
        self.assertTrue(storage.removed_old_sessions)
        self.assertTrue(Path(storage.backup_path).exists())
        self.assertEqual([host['id'] for host in storage.get_all_hosts()], ['host-1', 'host-2'])
        self.assertEqual(storage.db.settings.short_name('host-2'), 'router')
        self.assertEqual(store_reads.sidebar_snapshot(storage)['groups']['chat'], [])
        context_id = str(uuid.uuid4())
        kinds['tool'].script(context_id, [[]])
        message = rec.message(str(uuid.uuid4()), rec.ROLE_USER, [rec.text_part('After the upgrade')], context_id=context_id)
        task = runtime.engine.send(rec.send_params(message, TOOL))
        until(lambda: runtime.engine.get_task({'id': task['id']})['status']['state'] == rec.COMPLETED)
        self.assertEqual(storage.db.runs.get_session(context_id)['title'], 'After the upgrade')
        self.assertTrue(storage.db.runs.read_events(task['id']))

    def test_a_failed_compaction_is_logged_and_the_upgrade_stands(self):
        self.release_0_21_0()
        before = self.read(self.path, kept)
        with patch.object(DatabaseManager, '_vacuum', side_effect=sqlite3.OperationalError('database or disk is full')):
            db = self.open()
        self.assertEqual(self.version(self.path), SCHEMA_VERSION)
        self.assertTrue(db.removed_old_sessions)
        self.assertTrue((self.folder / 'artifacts').is_dir())
        with db._get_conn() as conn:
            self.assertNoOldTables(conn)
            self.assertEqual(kept_after(conn, before), before)
        # The file keeps the old images' space until something compacts it.
        with db._get_conn() as conn:
            self.assertGreater(self.pages(conn)[1] * conn.execute('PRAGMA page_size').fetchone()[0], 8 * 1024 * 1024)
        self.assertGreater(self.size(), 8 * 1024 * 1024)
        db.close()
        again = self.open()
        self.assertIsNone(again.backup_path)

    def test_a_failure_in_the_upgrade_leaves_version_16_and_every_table(self):
        self.release_0_21_0()
        with sqlite3.connect(self.path) as conn:
            shape = master(conn)
            rows = {name: conn.execute(f'SELECT count(*) FROM {name}').fetchone()[0] for name in OLD_TABLES}

        def fail(conn, progress=None):
            database.migrate_engine(conn)
            raise ValueError('injected failure')
        with patch.object(database, 'MIGRATIONS', database.MIGRATIONS[:15] + [fail]):
            with self.assertRaises(DatabaseUpgradeError) as caught:
                DatabaseManager(str(self.path))
        self.assertTrue(Path(caught.exception.backup_path).exists())
        self.assertEqual(self.version(self.path), 16)
        with sqlite3.connect(self.path) as conn:
            self.assertEqual(master(conn), shape)
            self.assertEqual({name: conn.execute(f'SELECT count(*) FROM {name}').fetchone()[0] for name in OLD_TABLES}, rows)
        self.assertEqual(rows['chats'], 6)
        db = self.open()
        self.assertEqual(self.version(self.path), SCHEMA_VERSION)
        self.assertTrue(db.removed_old_sessions)
        self.assertEqual(db.notices.owed(), {'backup_path': db.backup_path})

    def test_an_upgraded_release_has_a_new_database_s_schema(self):
        self.release_0_21_0()
        fresh = self.folder / 'fresh.db'
        with self.open()._get_conn() as conn, self.open(fresh)._get_conn() as new:
            # The knowledge library makes a table of vectors for each configuration it has.
            self.assertEqual([row for row in master(conn) if not row[2].startswith('knowledge_vec_')], master(new))

    def test_a_version_of_a_development_build_is_refused_and_left_alone(self):
        for version in (17, 30, 46):
            with self.subTest(version=version):
                path = self.folder / f'development-{version}.db'
                with contextlib.closing(sqlite3.connect(path)) as conn:
                    conn.execute('CREATE TABLE sessions(id TEXT PRIMARY KEY)')
                    conn.execute(f'PRAGMA user_version={version}')
                    conn.commit()
                with self.assertRaisesRegex(DatabaseUpgradeError, f'at version {version}, of a development build'):
                    DatabaseManager(str(path))
                self.assertEqual(self.version(path), version)
                with contextlib.closing(sqlite3.connect(path)) as conn:
                    self.assertEqual([row[1] for row in master(conn) if row[0] == 'table'], ['sessions'])
        self.assertEqual(list(self.folder.glob('*.bak')), [])

    def test_the_version_after_is_74(self):
        self.assertEqual([database.version_of(index) for index in (0, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33, 34, 35, 36, 37, 38, 39, 40, 41, 42)],
                         [2, 16, 47, 48, 49, 50, 51, 52, 53, 54, 55, 56, 57, 58, 59, 60, 61, 62, 63, 64, 65, 66, 67, 68, 69, 70, 71, 72, 73, 74])
        self.assertEqual(len(database.MIGRATIONS), 42)
        self.assertEqual(database.target_version(), SCHEMA_VERSION)

    def test_an_outside_server_of_version_51_has_its_resources_switched_off(self):
        """WP-366: the column added to a database that has servers, off for each, and the rest of a server kept."""
        db = self.open()
        kept = db.servers.add({'name': 'docs', 'transport': 'stdio', 'command': 'docs-server', 'roots': True})
        with db._get_conn() as conn:
            conn.execute('ALTER TABLE mcp_servers DROP COLUMN resources')
            conn.execute('DROP TABLE knowledge_origins')
            self.before_what_was_written(conn)
            conn.execute('PRAGMA user_version=51')
            conn.commit()
        db.close()
        upgraded = self.open()
        self.assertEqual((upgraded.upgraded_from, self.version(self.path)), (51, SCHEMA_VERSION))
        self.assertEqual(upgraded.servers.get(kept['id']), kept)
        self.assertIs(kept['resources'], False)
        self.assertEqual(len(list(self.folder.glob(f'*.pre-v{SCHEMA_VERSION}-*.bak'))), 1)

    def test_the_documents_of_version_52_came_from_nowhere_told_and_a_new_one_may_say(self):
        """WP-369: the table added to a database that has a document, which is kept as it was and has no origin."""
        db = self.open()
        document = make_document('Notes', 'The heron is grey.')
        db.knowledge.add_knowledge_document(document)
        kept = db.knowledge.knowledge_document(document['id'])
        with db._get_conn() as conn:
            conn.execute('DROP TABLE knowledge_origins')
            self.before_what_was_written(conn)
            conn.execute('PRAGMA user_version=52')
            conn.commit()
        self.assertEqual(db.knowledge.knowledge_document(document['id']), kept)  # read before it is upgraded
        db.close()
        upgraded = self.open()
        self.assertEqual((upgraded.upgraded_from, self.version(self.path)), (52, SCHEMA_VERSION))
        self.assertEqual(upgraded.knowledge.knowledge_document(document['id']), kept)
        self.assertIsNone(kept['origin'])
        self.assertEqual(len(list(self.folder.glob(f'*.pre-v{SCHEMA_VERSION}-*.bak'))), 1)
        with upgraded._get_conn() as conn:
            self.assertEqual([row['name'] for row in conn.execute('PRAGMA table_info(knowledge_origins)')],
                             ['document_id', *FIELDS])

    @staticmethod
    def before_projects(conn):
        """Take from a database what version 57 adds (WP-432), version 58 (WP-435), 59 (WP-438), 60 (WP-439), 61 (WP-441) and 62 (WP-444)."""
        before_rules(conn)
        conn.execute('ALTER TABLE sessions DROP COLUMN seen_at')
        conn.execute('DROP INDEX notes_project')
        conn.execute('ALTER TABLE notes DROP COLUMN project_id')
        for table, index in (('sessions', 'sessions_of_project'), ('runs', 'runs_of_project'), ('drafts', None)):
            if index is not None:
                conn.execute(f'DROP INDEX {index}')
            conn.execute(f'ALTER TABLE {table} DROP COLUMN project_id')
        conn.execute('DROP TABLE project_collections')
        conn.execute('DROP TABLE projects')

    def before_what_was_written(self, conn):
        """Take from a database what version 54 adds (WP-376), version 55 (WP-374), 56 (WP-401), 57 (WP-432), 58 (WP-435), 59 (WP-438), 60 (WP-439), 61 (WP-441) and 62 (WP-444)."""
        self.before_projects(conn)
        conn.execute('DROP TABLE named_diagrams')
        conn.execute('DROP TABLE notes')
        conn.execute('DROP INDEX file_changes_by_after')
        conn.execute('ALTER TABLE file_changes DROP COLUMN after_artifact')
        conn.execute('ALTER TABLE file_changes DROP COLUMN guarded')
        conn.execute('DROP TABLE run_repositories')
        conn.execute('DROP TABLE outside_changes')

    def test_a_change_of_version_53_keeps_what_was_before_and_has_no_text_of_what_it_wrote(self):
        """WP-376: the columns and tables added to a database that has a change of a file, which is kept as it was."""
        db = self.open()
        db.runs.start_run('s', 'r', 'agent', {}, {}, session={'kind': 'agent', 'title': 'A'})
        path = str(self.folder / 'a.txt')
        db.changes.add('r', 'c', path, db.changes.keep_file(b'one'), 0o644, 'f' * 64)
        kept, = db.changes.changes(run_id='r')
        with db._get_conn() as conn:
            self.before_what_was_written(conn)
            conn.execute('PRAGMA user_version=53')
            conn.commit()
        db.close()
        upgraded = self.open()
        self.assertEqual((upgraded.upgraded_from, self.version(self.path)), (53, SCHEMA_VERSION))
        change, = upgraded.changes.changes(run_id='r')
        self.assertEqual(change, kept)
        self.assertEqual((change['after_artifact'], change['guarded']), (None, 0))
        self.assertEqual((upgraded.changes.before(change), upgraded.changes.after(change)), (b'one', None))
        self.assertIsNone(upgraded.changes.outside('r'))
        self.assertEqual(len(list(self.folder.glob(f'*.pre-v{SCHEMA_VERSION}-*.bak'))), 1)

    def test_a_database_of_version_54_has_room_for_notes_and_none_to_begin_with(self):
        """WP-374: the table added to a database that has a session, which keeps its own."""
        db = self.open()
        db.runs.start_run('s', 'r', 'agent', {}, {}, session={'kind': 'agent', 'title': 'A'})
        with db._get_conn() as conn:
            self.before_projects(conn)
            conn.execute('DROP TABLE named_diagrams')
            conn.execute('DROP TABLE notes')
            conn.execute('PRAGMA user_version=54')
            conn.commit()
        db.close()
        upgraded = self.open()
        self.assertEqual((upgraded.upgraded_from, self.version(self.path)), (54, SCHEMA_VERSION))
        self.assertEqual(len(list(self.folder.glob(f'*.pre-v{SCHEMA_VERSION}-*.bak'))), 1)
        self.assertEqual((upgraded.notes.of(EVERYWHERE), upgraded.runs.get_session('s')['title']), ([], 'A'))
        first = upgraded.notes.add('One.', in_folder('/work'), 'agent', 'Reviewer', 's', 'r')
        self.assertEqual((first['id'], first['author'], first['agent']), (1, 'agent', 'Reviewer'))
        self.assertTrue(upgraded.notes.forget(1, 'One.'))
        self.assertEqual(upgraded.notes.add('Two.', EVERYWHERE, 'person')['id'], 2)

    def test_a_database_of_version_55_has_room_for_diagrams_and_keeps_its_plan_document_and_notes(self):
        """WP-401: the table added to a database that has a session, a version of its plan document and a note."""
        db = self.open()
        db.runs.start_run('s', 'r', 'agent', {}, {}, session={'kind': 'agent', 'title': 'A'})
        db.runs.write_plan_document('s', 'r', lambda _newest: 'The plan.')
        note = db.notes.add('One.', in_folder('/work'), 'agent', 'Reviewer', 's', 'r')
        kept = db.runs.plan_document_versions('s')
        with db._get_conn() as conn:
            self.before_projects(conn)
            conn.execute('DROP TABLE named_diagrams')
            conn.execute('PRAGMA user_version=55')
            conn.commit()
        db.close()
        upgraded = self.open()
        self.assertEqual((upgraded.upgraded_from, self.version(self.path)), (55, SCHEMA_VERSION))
        self.assertEqual(len(list(self.folder.glob(f'*.pre-v{SCHEMA_VERSION}-*.bak'))), 1)
        self.assertEqual((upgraded.runs.plan_document_versions('s'), upgraded.notes.of(in_folder('/work'))), (kept, [note]))
        self.assertEqual(upgraded.diagrams.listed('s'), [])
        upgraded.diagrams.write('s', 'r', 'flow', lambda _newest: ('Flow', 'flowchart LR\n  A --> B'))
        self.assertEqual(upgraded.diagrams.versions('s', 'flow')[0]['version'], 1)

    def test_every_session_of_a_database_of_version_57_is_read_and_a_run_after_it_is_not(self):
        """WP-435: the column added to a database that has sessions whose runs ended, one that waits and one with none."""
        db = self.open()
        states = {'done': 'TASK_STATE_COMPLETED', 'failed': 'TASK_STATE_FAILED', 'waits': 'TASK_STATE_INPUT_REQUIRED', 'none': None}

        def run(conn, session, state, ordinal, at):
            ended = at if state in ('TASK_STATE_COMPLETED', 'TASK_STATE_FAILED') else None
            conn.execute("INSERT INTO runs(id,session_id,ordinal,kind,state,request,created_at,updated_at,finished_at) "
                         "VALUES (?,?,?,'agent',?,'{}',?,?,?)", (f'{session}-{ordinal}', session, ordinal, state, at, at, ended))
        with db._get_conn() as conn:
            for session, state in states.items():
                conn.execute("INSERT INTO sessions(id,kind,title,created_at,updated_at) VALUES (?,'agent','A',1,2)", (session,))
                if state is not None:
                    run(conn, session, state, 1, time.time() - 60)
            before_rules(conn)
            conn.execute('ALTER TABLE sessions DROP COLUMN seen_at')
            conn.execute('DROP INDEX notes_project')
            conn.execute('ALTER TABLE notes DROP COLUMN project_id')
            conn.execute('PRAGMA user_version=57')
            conn.commit()
        db.close()
        upgraded = self.open()
        self.assertEqual((upgraded.upgraded_from, self.version(self.path)), (57, SCHEMA_VERSION))
        self.assertEqual(len(list(self.folder.glob(f'*.pre-v{SCHEMA_VERSION}-*.bak'))), 1)
        with upgraded._get_conn() as conn:
            self.assertEqual(states_of(conn, states), {'done': None, 'failed': None, 'waits': 'waiting', 'none': None})
            for session in ('done', 'none'):
                run(conn, session, 'TASK_STATE_FAILED', 2, time.time() + 60)
            conn.commit()
            self.assertEqual(states_of(conn, states), {'done': 'failed', 'failed': None, 'waits': 'waiting', 'none': 'failed'})

    def test_a_run_at_work_or_queued_at_the_upgrade_is_cut_off_and_its_session_failed(self):
        """WP-435: read as the version says, but not what came of a run that the start after the upgrade closes."""
        db = self.open()
        with db._get_conn() as conn:
            for session, state in (('works', 'TASK_STATE_WORKING'), ('queued', 'TASK_STATE_SUBMITTED')):
                conn.execute("INSERT INTO sessions(id,kind,title,created_at,updated_at) VALUES (?,'agent','A',1,2)", (session,))
                conn.execute("INSERT INTO runs(id,session_id,ordinal,kind,state,request,created_at,updated_at) "
                             "VALUES (?,?,1,'agent',?,'{}',5,5)", (session, session, state))
            before_rules(conn)
            conn.execute('ALTER TABLE sessions DROP COLUMN seen_at')
            conn.execute('DROP INDEX notes_project')
            conn.execute('ALTER TABLE notes DROP COLUMN project_id')
            conn.execute('PRAGMA user_version=57')
            conn.commit()
        db.close()
        upgraded = self.open()
        with upgraded._get_conn() as conn:
            self.assertEqual(states_of(conn, ('works', 'queued')), {'works': 'working', 'queued': 'queued'})
        self.assertEqual(len(upgraded.runs.close_interrupted()), 2)  # as the daemon does once it has opened it
        with upgraded._get_conn() as conn:
            self.assertEqual(states_of(conn, ('works', 'queued')), {'works': 'failed', 'queued': 'failed'})

    def test_no_tool_of_a_database_of_version_63_is_trusted_for_chats(self):
        """WP-463: the column added to a database that has a tool accepted, empty, and the rest of the tool kept."""
        db = self.open()
        server = db.servers.add({'name': 'docs', 'transport': 'stdio', 'command': 'docs-server'})['id']
        db.servers.keep_tool_list(server, {'search': ({'name': 'search'}, 'f')})
        db.servers.accept(server, ['search'])
        kept = db.servers.tool_list(server)
        with db._get_conn() as conn:
            before_trust(conn)
            conn.execute('PRAGMA user_version=63')
            conn.commit()
        db.close()
        upgraded = self.open()
        self.assertEqual((upgraded.upgraded_from, self.version(self.path)), (63, SCHEMA_VERSION))
        self.assertEqual(len(list(self.folder.glob(f'*.pre-v{SCHEMA_VERSION}-*.bak'))), 1)
        self.assertEqual(upgraded.servers.tool_list(server), kept)
        self.assertEqual((kept[0]['trusted'], kept_chat_use(kept[0])), (None, UNMARKED))
        upgraded.servers.trust_for_chats(server, 'search', 'f', True)
        self.assertEqual(kept_chat_use(upgraded.servers.kept_tool(server, 'search')), TRUSTED)

    def test_a_database_from_a_newer_version_is_refused_and_left_alone(self):
        version_0_21_0(self.path)
        with sqlite3.connect(self.path) as conn:
            conn.execute(f'PRAGMA user_version={SCHEMA_VERSION + 1}')
        with self.assertRaisesRegex(DatabaseUpgradeError, 'newer'):
            DatabaseManager(str(self.path))
        self.assertEqual(self.version(self.path), SCHEMA_VERSION + 1)
        self.assertEqual(list(self.folder.glob('*.bak')), [])

    def test_a_new_database_has_none_of_the_old_tables(self):
        db = self.open()
        self.assertEqual(self.version(self.path), SCHEMA_VERSION)
        self.assertEqual((db.backup_path, db.upgraded_from, db.removed_old_sessions), (None, 0, False))
        self.assertIsNone(db.notices.owed())
        with db._get_conn() as conn:
            self.assertNoOldTables(conn)

    def test_a_development_database_made_before_the_warning_s_table_owes_nothing(self):
        db = self.open()
        with db._get_conn() as conn:
            conn.execute('DROP TABLE removed_sessions_notice')
            conn.commit()
        self.assertIsNone(self.open().notices.owed())


class NewStoreTests(UpgradeCase):
    """What a store keeps in the columns development builds added one by one, as a new database has them."""

    def folder_row(self, db):
        outside = tempfile.TemporaryDirectory(prefix='tureen-upgrade-work-')
        self.addCleanup(outside.cleanup)
        db.folders.environ = {'HOME': str(self.folder / 'home')}
        return db.folders.add(outside.name)

    def test_a_host_added_lets_another_model_answer_until_that_is_switched_off(self):
        db = self.open()
        db.hosts.add_host('h1', 'Claude', 'https://api.anthropic.com', False, 'anthropic')
        self.assertIs(db.hosts.get_host('h1')['refusal_fallback'], True)
        db.settings.set_refusal_fallback('h1', False)
        self.assertFalse(db.hosts.get_host('h1')['refusal_fallback'])
        with self.assertRaises(KeyError):
            db.settings.set_refusal_fallback('gone', True)
        with self.assertRaises(ValueError):
            db.settings.set_refusal_fallback('h1', 1)

    def test_a_pdf_stored_has_its_pages(self):
        self.assertEqual(self.open().artifacts.store(TWO_PAGES, 'application/pdf')['pages'], 2)

    def test_a_folder_granted_is_asked_about_and_the_table_refuses_another_value(self):
        db = self.open()
        row = self.folder_row(db)
        self.assertEqual((row['instructions'], row['skills'], row['skill_choices']), ('ask', 'ask', {}))
        with db._get_conn() as conn:
            for column in ('instructions', 'skills'):
                with self.subTest(column=column), self.assertRaises(sqlite3.IntegrityError):
                    conn.execute(f"UPDATE agent_folders SET {column}='maybe' WHERE id=?", (row['id'],))
            conn.rollback()


if __name__ == '__main__':
    unittest.main()
