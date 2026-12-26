"""The upgrade to version 19: the old sessions' tables dropped after a backup, everything else kept as it was."""
import contextlib
import json
import os
import re
import sqlite3
import tempfile
import types
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

import engine_kind as kit
from engine_kind import until
from pdf_kit import TWO_PAGES
from legacy_schema import (OLD_INDEXES, OLD_TABLES, OLD_TRIGGERS, RUN_TABLES, SCHEMA_0_21_0, database_at, old_chat,
                           old_comparison, old_conversation, old_decision, old_draft, old_image, table, version_0_21_0)
from src import database, legacy_tables, skill_store
from src.connections import ConnectionProvider
from src.database import DatabaseManager, DatabaseUpgradeError
from src.engine import events as ev
from src.engine import records as rec
from src.knowledge import make_document, new_config
from src.knowledge_store import KnowledgeDatabase
from src.runtime import Runtime
from src.tools import paths
from src.vectors import vector_table
from src.search_reader import SCHEMA_VERSION
from test_vectors import add_index
import store_reads

PNG = b'\x89PNG\r\n\x1a\n'
# Images big enough that giving their space back shows in the file's size.
PHOTO = PNG + os.urandom(3 * 1024 * 1024)
TOOL = {'kind': 'tool', 'name': 'echo'}
# The old tables as 0.21.0 named them, and the full-text tables' shadow tables.
NAMES_0_21_0 = {name.removeprefix('legacy_') for name in OLD_TABLES}
SHADOW = re.compile(r'^(legacy_)?(title_search|message_search)_(data|idx|content|docsize|config)$')


def master(conn):
    """Every entry of `sqlite_master` but its page numbers."""
    return sorted(tuple(row) for row in conn.execute('SELECT type, name, tbl_name, sql FROM sqlite_master'))


def kept(conn):
    """Every row of every table an upgrade must leave alone, by table, over the columns the table has here."""
    names = [row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
    # From version 17 on, `messages`, `drafts` and the search tables are the run store's.
    old = OLD_TABLES if 'sessions' in names else NAMES_0_21_0
    rows = {}
    for name in names:
        if name in old or SHADOW.match(name) or name.startswith('sqlite_'):
            continue
        columns = [row[1] for row in conn.execute(f'PRAGMA table_info("{name}")')]
        rows[name] = (columns, sorted((tuple(row) for row in conn.execute(f'SELECT * FROM "{name}"')), key=repr))
    return rows


# The built-in roles a later version adds, by name (version 40's planner, `settings_store.migrate_planner`): an upgrade
# from before it has them beside the rows it kept.
ADDED_ROLES = ('planner',)


def kept_after(conn, before):
    """The same tables, read after the upgrade over the columns they had before it, without the built-in roles a
    later version adds (`ADDED_ROLES`) where the table had none of them before."""
    found = {name: (columns, sorted((tuple(row) for row in conn.execute(
                f'SELECT {", ".join(chr(34) + c + chr(34) for c in columns)} FROM "{name}"')), key=repr))
             for name, (columns, _rows) in before.items()}
    if 'roles' in found and 'name' in found['roles'][0]:
        columns, rows = found['roles']
        at = columns.index('name')
        had = {row[at] for row in before['roles'][1]}
        found['roles'] = (columns, [row for row in rows if row[at] not in ADDED_ROLES or row[at] in had])
    return found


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
        entries = conn.execute('SELECT type, name, tbl_name FROM sqlite_master').fetchall()
        self.assertEqual([entry for entry in entries if entry[0] == 'table' and
                          (entry[1] in OLD_TABLES or entry[1] in ('chats', 'message_images', 'draft_images')
                           or entry[1].startswith('legacy_'))], [])
        self.assertEqual([entry for entry in entries if entry[2] in OLD_TABLES], [])
        self.assertEqual([entry for entry in entries if entry[1] in OLD_INDEXES + OLD_TRIGGERS], [])
        if conn.execute("SELECT 1 FROM sqlite_master WHERE name='sqlite_sequence'").fetchone():
            self.assertEqual(conn.execute("SELECT count(*) FROM sqlite_sequence WHERE name IN ('legacy_messages', 'message_images')")
                             .fetchone()[0], 0)


class ReleaseUpgradeTests(UpgradeCase):
    """A database of 0.21.0, the release before the engine, upgraded step by step to the current version."""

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

    def test_a_failure_in_the_upgrade_leaves_version_18_and_every_table(self):
        self.release_0_21_0()
        database_at(self.path, 18).close()
        with sqlite3.connect(self.path) as conn:
            shape = master(conn)
            rows = {name: conn.execute(f'SELECT count(*) FROM {name}').fetchone()[0] for name in OLD_TABLES}

        def fail(conn, progress=None):
            legacy_tables.drop_legacy(conn)
            raise ValueError('injected failure')
        with patch.object(database, 'MIGRATIONS', database.MIGRATIONS[:17] + [fail]):
            with self.assertRaises(DatabaseUpgradeError) as caught:
                DatabaseManager(str(self.path))
        self.assertTrue(Path(caught.exception.backup_path).exists())
        self.assertEqual(self.version(self.path), 18)
        with sqlite3.connect(self.path) as conn:
            self.assertEqual(master(conn), shape)
            self.assertEqual({name: conn.execute(f'SELECT count(*) FROM {name}').fetchone()[0] for name in OLD_TABLES}, rows)
        self.assertEqual(rows['chats'], 6)
        db = self.open()
        self.assertEqual(self.version(self.path), SCHEMA_VERSION)
        self.assertTrue(db.removed_old_sessions)
        self.assertEqual(db.notices.owed(), {'backup_path': db.backup_path})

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

    def test_a_version_19_database_made_before_the_warning_s_table_owes_nothing(self):
        db = self.open()
        with db._get_conn() as conn:
            conn.execute('DROP TABLE removed_sessions_notice')
            conn.commit()
        self.assertIsNone(self.open().notices.owed())


class FileChangesUpgradeTests(UpgradeCase):
    """Version 26 (WP-174) keeps what the file tools changed: a database of version 25 gains the empty table, and its
    runs keep their rows."""

    def test_a_version_25_database_gains_the_file_changes_and_keeps_its_runs(self):
        with contextlib.closing(database_at(self.path, 25)) as older:
            with older._get_conn() as conn:
                conn.execute("INSERT INTO sessions(id, kind, title, created_at, updated_at) "
                             "VALUES ('s', 'agent', 'T', 1, 1)")
                conn.execute("INSERT INTO runs(id, session_id, ordinal, kind, state, request, created_at, updated_at) "
                             "VALUES ('r', 's', 1, 'agent', 'completed', '{}', 1, 1)")
                self.assertIsNone(conn.execute("SELECT 1 FROM sqlite_master WHERE name='file_changes'").fetchone())
                conn.commit()
        self.assertEqual(self.version(self.path), 25)
        db = self.open()
        self.assertEqual((self.version(self.path), db.upgraded_from), (SCHEMA_VERSION, 25))
        self.assertIn(f'.pre-v{SCHEMA_VERSION}-', db.backup_path)
        self.assertEqual(db.changes.changes(run_id='r'), [])
        change = db.changes.add('r', 'c1', '/made/by/test', db.changes.keep_file(b'before'), 0o644, 'a' * 64)
        self.assertEqual(db.changes.before(db.changes.get(change)), b'before')
        with db._get_conn() as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM runs WHERE id='r'").fetchone()[0], 1)
            conn.execute("DELETE FROM sessions WHERE id='s'")
            conn.commit()
        self.assertIsNone(db.changes.get(change))


class FolderRepositoriesUpgradeTests(UpgradeCase):
    """Version 27 (WP-178) keeps the repositories each granted folder held: a database of version 26 keeps its folders,
    each with none recorded (the git tool asks for it to be looked at again) and nothing held against it."""

    def test_a_version_26_database_keeps_its_folders_with_no_repositories_recorded(self):
        granted = str(self.folder / 'granted')
        with contextlib.closing(database_at(self.path, 26)) as older:
            with older._get_conn() as conn:
                conn.execute("INSERT INTO agent_folders(id, path, trust, network, environment, added_by, added_at) "
                             "VALUES (1, ?, 'ask', 0, '{}', 'preferences', 1)", (granted,))
                columns = [row[1] for row in conn.execute('PRAGMA table_info(agent_folders)')]
                self.assertNotIn('repositories', columns)
                conn.commit()
        db = self.open()
        self.assertEqual((self.version(self.path), db.upgraded_from), (SCHEMA_VERSION, 26))
        self.assertIn(f'.pre-v{SCHEMA_VERSION}-', db.backup_path)
        row = db.folders.get(1)
        self.assertEqual((row['path'], row['repositories'], row['git_held']), (granted, None, []))
        row = db.folders.hold_git(1, ['found'])
        self.assertEqual(row['git_held'], ['found'])
        row = db.folders.set_repositories(1, [granted + '/.git'])
        self.assertEqual((row['repositories'], row['git_held']), ([granted + '/.git'], []))


class FolderSecretsUpgradeTests(UpgradeCase):
    """Version 28 (WP-191): whether commands in each granted folder may read its files that may hold secrets. A database
    of version 27 keeps its folders, each with them covered (off), and the switch can be turned on."""

    def test_a_version_27_database_keeps_its_folders_with_their_files_that_may_hold_secrets_covered(self):
        granted = str(self.folder / 'granted')
        with contextlib.closing(database_at(self.path, 27)) as older:
            with older._get_conn() as conn:
                conn.execute("INSERT INTO agent_folders(id, path, trust, network, environment, added_by, added_at, "
                             "repositories, git_held) VALUES (1, ?, 'trusted', 1, '{}', 'preferences', 1, NULL, '[]')",
                             (granted,))
                columns = [row[1] for row in conn.execute('PRAGMA table_info(agent_folders)')]
                self.assertIn('git_held', columns)
                self.assertNotIn('show_secrets', columns)
                conn.commit()
        self.assertEqual(self.version(self.path), 27)
        db = self.open()
        self.assertEqual((self.version(self.path), db.upgraded_from), (SCHEMA_VERSION, 27))
        self.assertIn(f'.pre-v{SCHEMA_VERSION}-', db.backup_path)
        row = db.folders.get(1)
        self.assertEqual((row['path'], row['trust'], row['network'], row['show_secrets']), (granted, 'trusted', True,
                                                                                               False))
        self.assertFalse(db.folders.grants()[0].show_secrets)
        self.assertTrue(db.folders.update(1, {'show_secrets': True})['show_secrets'])
        self.assertTrue(db.folders.grants()[0].show_secrets)


class ServerSandboxUpgradeTests(UpgradeCase):
    """Version 29 (WP-188): whether each stdio MCP server runs in a sandbox, and its sandbox's folders. A database of
    version 28 keeps its servers, each not contained and with no folders, and the switch can be turned on."""

    def test_a_version_28_database_keeps_its_servers_not_contained(self):
        with contextlib.closing(database_at(self.path, 28)) as older:
            with older._get_conn() as conn:
                conn.execute("INSERT INTO mcp_servers(id, name, transport, command, added_by, added_at, updated_at) "
                             "VALUES ('s1', 'kept', 'stdio', 'kept-server', 'preferences', 1, 2)")
                columns = [row[1] for row in conn.execute('PRAGMA table_info(mcp_servers)')]
                self.assertNotIn('contained', columns)
                conn.commit()
        self.assertEqual(self.version(self.path), 28)
        db = self.open()
        self.assertEqual((self.version(self.path), db.upgraded_from), (SCHEMA_VERSION, 28))
        self.assertIn(f'.pre-v{SCHEMA_VERSION}-', db.backup_path)
        row = db.servers.get('s1')
        self.assertEqual((row['name'], row['command'], row['contained'], row['contained_folders']),
                         ('kept', 'kept-server', False, []))
        changed, reset = db.servers.update('s1', {'contained': True, 'contained_folders': [{'path': '/srv/docs',
                                                                                           'write': False}]})
        self.assertEqual((changed['contained'], changed['contained_folders'], reset),
                         (True, [{'path': '/srv/docs', 'write': False}], False))


class FolderSeenUpgradeTests(UpgradeCase):
    """Version 30 (WP-186): the path a granted folder is opened at, where it is not its real one (the Flatpak's file
    dialog). A database of version 29 keeps its folders, none with such a path, and maps nothing."""

    def test_a_version_29_database_keeps_its_folders_with_no_path_seen(self):
        work = os.path.join(str(self.folder), 'work')
        os.makedirs(work)
        with contextlib.closing(database_at(self.path, 29)) as older:
            with older._get_conn() as conn:
                conn.execute("INSERT INTO agent_folders(path, trust, network, environment, added_by, added_at) "
                             "VALUES (?, 'ask', 0, '{}', 'preferences', 1)", (work,))
                columns = [row[1] for row in conn.execute('PRAGMA table_info(agent_folders)')]
                self.assertNotIn('seen', columns)
                conn.commit()
        self.assertEqual(self.version(self.path), 29)
        db = self.open()
        self.assertEqual((self.version(self.path), db.upgraded_from), (SCHEMA_VERSION, 29))
        self.assertIn(f'.pre-v{SCHEMA_VERSION}-', db.backup_path)
        row = db.folders.get(1)
        self.assertEqual((row['path'], row['trust']), (work, 'ask'))
        self.assertNotIn('seen', row)
        with db._get_conn() as conn:
            self.assertIsNone(conn.execute('SELECT seen FROM agent_folders').fetchone()[0])
        self.assertEqual(paths.views(), ())


class QuickOriginUpgradeTests(UpgradeCase):
    """Version 31 (WP-208): `sessions` made again with a fourth origin, `quick`, the quick ask's. A database of version
    30 keeps every session of each origin and everything below them, row for row, with the table's index and the
    keys that name it; the foreign keys are on again after, and a failure leaves version 30 as it was."""

    def version_30(self):
        """Sessions of the three origins, with runs, events, messages, an artifact, search entries and a draft."""
        with patch.object(database, 'MIGRATIONS', database.MIGRATIONS[:29]):
            kinds = {kind.name: kind for kind in kit.kinds()}
            runtime = Runtime(str(self.folder), kinds=kinds.values()).start()
        try:
            storage = runtime.context.storage
            self.assertEqual(self.version(self.path), 30)

            def made(context):
                file = context.write_artifact(PNG + b'buoy', 'image/png', 'image')
                call = context.tool_call('make', {})
                context.emit(ev.tool_call_result(context.new_id(), call, [
                    ev.media_part('image', context.artifact_url(file), 'image/png')]), [file])
            ids = []
            for text in ('Chart the buoys', 'Name the reef', 'Count the gulls'):
                context_id = str(uuid.uuid4())
                kinds['tool'].script(context_id, [[made]])
                message = rec.message(str(uuid.uuid4()), rec.ROLE_USER, [rec.text_part(text)], context_id=context_id)
                task = runtime.engine.send(rec.send_params(message, TOOL))
                until(lambda: runtime.engine.get_task({'id': task['id']})['status']['state'] == rec.COMPLETED)
                ids.append(context_id)
            store_reads.keep_draft(storage.db.runs, dict(id='reef-draft', mode='chat', text='More of the reef',
                                                         settings={}, targets=[], revision=1, session_id=ids[1]))
            storage.writer.flush().result(5)
            with storage.db._get_conn() as conn:
                conn.execute("UPDATE sessions SET origin='cli' WHERE id=?", (ids[1],))
                conn.execute("UPDATE sessions SET origin='mcp' WHERE id=?", (ids[2],))
                conn.commit()
        finally:
            runtime.stop()
        return ids

    def entries(self, conn):
        """`sqlite_master` but the sessions table's own entry, which the upgrade writes again, and `mcp_servers`',
        `hosts`', `artifacts`' and `agent_folders`', which the columns of versions 32, 34, 35, 36, 42 and 43, applied after it,
        change (WP-224, WP-245, WP-253, WP-264, WP-302, WP-305), the saved agents' table and its index, which version 38 makes
        (WP-271), and the skills' table, which version 41 makes (WP-296),
        and the plan documents', which version 46 makes (WP-330)."""
        return [entry for entry in master(conn) if entry[1] not in ('sessions', 'mcp_servers', 'hosts', 'artifacts',
                                                                    'agent_folders') and entry[2] not in (
                                                                        'agents', 'skills', 'plan_documents')]

    def test_a_version_30_database_keeps_every_session_and_takes_the_quick_origin(self):
        ids = self.version_30()
        before = self.read(self.path, kept)
        counts = {name: len(rows) for name, (_c, rows) in before.items()}
        self.assertEqual({name: counts[name] for name in ('sessions', 'runs', 'artifacts', 'title_search', 'drafts')},
                         dict(sessions=3, runs=3, artifacts=3, title_search=3, drafts=1))
        self.assertTrue(counts['run_events'] and counts['messages'] and counts['message_artifacts'])
        with sqlite3.connect(self.path) as conn:
            shape = self.entries(conn)
            rowids = conn.execute('SELECT rowid, id FROM sessions ORDER BY rowid').fetchall()
        db = self.open()
        self.assertEqual((self.version(self.path), db.upgraded_from), (SCHEMA_VERSION, 30))
        self.assertIn(f'.pre-v{SCHEMA_VERSION}-', db.backup_path)
        with db._get_conn() as conn:
            self.assertEqual(kept_after(conn, before), before)
            self.assertEqual(self.entries(conn), shape)
            self.assertEqual([tuple(row) for row in conn.execute('SELECT rowid, id FROM sessions ORDER BY rowid')],
                             rowids)
            self.assertIn("'quick'", conn.execute("SELECT sql FROM sqlite_master WHERE name='sessions'").fetchone()[0])
            self.assertIsNone(conn.execute("SELECT 1 FROM sqlite_master WHERE name LIKE 'sessions_v%'").fetchone())
            self.assertEqual(conn.execute('PRAGMA foreign_keys').fetchone()[0], 1)
            self.assertEqual(conn.execute('PRAGMA foreign_key_check').fetchall(), [])
            self.assertEqual(conn.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
            self.assertEqual(sorted(row[0] for row in conn.execute('SELECT origin FROM sessions')), ['cli', 'mcp', 'window'])
        self.assertEqual(db.runs.create_session('quick-one', 'chat', 'Asked quickly', origin='quick')['origin'], 'quick')
        # The keys still name the table: deleting a session takes what is below it.
        db.runs.delete_session(ids[1])
        with db._get_conn() as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM runs WHERE session_id=?', (ids[1],)).fetchone()[0], 0)
            self.assertEqual(conn.execute('SELECT count(*) FROM drafts').fetchone()[0], 0)
            self.assertEqual(conn.execute('SELECT count(*) FROM runs').fetchone()[0], 2)

    def test_a_failure_in_it_leaves_version_30_and_every_row(self):
        self.version_30()
        before = self.read(self.path, kept)
        with sqlite3.connect(self.path) as conn:
            shape = master(conn)

        def fail(conn, progress=None):
            database.migrate_quick_origin(conn)
            raise ValueError('injected failure')
        with patch.object(database, 'MIGRATIONS', database.MIGRATIONS[:29] + [fail]), \
                patch.object(database, 'REBUILDS', (fail,)):
            with self.assertRaises(DatabaseUpgradeError):
                DatabaseManager(str(self.path))
        self.assertEqual(self.version(self.path), 30)
        with sqlite3.connect(self.path) as conn:
            self.assertEqual(master(conn), shape)
        self.assertEqual(self.read(self.path, kept), before)
        db = self.open()
        self.assertEqual((self.version(self.path), db.upgraded_from), (SCHEMA_VERSION, 30))
        with db._get_conn() as conn:
            self.assertEqual(kept_after(conn, before), before)

    def test_with_foreign_keys_left_on_it_is_refused_and_no_run_is_lost(self):
        # Dropping the old table with the keys on would delete every run below it: the migration looks first.
        self.version_30()
        before = self.read(self.path, kept)
        with patch.object(database, 'REBUILDS', ()):
            with self.assertRaises(DatabaseUpgradeError):
                DatabaseManager(str(self.path))
        self.assertEqual(self.version(self.path), 30)
        self.assertEqual(self.read(self.path, kept), before)
        db = self.open()
        self.assertEqual((self.version(self.path), db.upgraded_from), (SCHEMA_VERSION, 30))
        with db._get_conn() as conn:
            self.assertEqual(kept_after(conn, before), before)


class ServerNetworkUpgradeTests(UpgradeCase):
    """Version 32 (WP-224): whether a contained MCP server's sandbox has the network. A database of version 31 keeps
    its servers, a contained one with its folders among them, each with the network on, as it ran before; the switch
    can then be turned off."""

    def test_a_version_31_database_keeps_its_servers_with_their_sandbox_s_network_on(self):
        with contextlib.closing(database_at(self.path, 31)) as older:
            with older._get_conn() as conn:
                conn.execute("INSERT INTO mcp_servers(id, name, transport, command, contained, contained_folders, "
                             "added_by, added_at, updated_at) VALUES ('s1', 'kept', 'stdio', 'kept-server', 1, "
                             "'[{\"path\": \"/srv/docs\", \"write\": false}]', 'preferences', 1, 2)")
                conn.execute("INSERT INTO mcp_servers(id, name, transport, command, added_by, added_at, updated_at) "
                             "VALUES ('s2', 'plain', 'stdio', 'plain-server', 'preferences', 1, 2)")
                columns = [row[1] for row in conn.execute('PRAGMA table_info(mcp_servers)')]
                self.assertNotIn('contained_network', columns)
                conn.commit()
        self.assertEqual(self.version(self.path), 31)
        db = self.open()
        self.assertEqual((self.version(self.path), db.upgraded_from), (SCHEMA_VERSION, 31))
        self.assertIn(f'.pre-v{SCHEMA_VERSION}-', db.backup_path)
        self.assertEqual(self.version(db.backup_path), 31)
        with db._get_conn() as conn:
            self.assertEqual([tuple(row) for row in conn.execute(
                'SELECT id, contained, contained_network FROM mcp_servers ORDER BY id')], [('s1', 1, 1), ('s2', 0, 1)])
        row = db.servers.get('s1')
        self.assertEqual((row['name'], row['command'], row['contained'], row['contained_folders'],
                          row['contained_network']),
                         ('kept', 'kept-server', True, [{'path': '/srv/docs', 'write': False}], True))
        changed, reset = db.servers.update('s1', {'contained_network': False})
        self.assertEqual((changed['contained_network'], changed['contained'], reset), (False, True, False))


class ServerRootsUpgradeTests(UpgradeCase):
    """Version 33 (WP-232): whether an MCP server is told the folders of a New Agent's run. A database of version 32
    keeps its servers, of either transport, each with every column as it was and the new switch off; the switch can
    then be turned on, which makes no server another program."""

    def test_a_version_32_database_keeps_its_servers_each_with_roots_off(self):
        with contextlib.closing(database_at(self.path, 32)) as older:
            with older._get_conn() as conn:
                conn.execute("INSERT INTO mcp_servers(id, name, transport, command, contained, contained_network, "
                             "model_answers, added_by, added_at, updated_at) VALUES ('s1', 'kept', 'stdio', "
                             "'kept-server', 1, 0, 1, 'preferences', 1, 2)")
                conn.execute("INSERT INTO mcp_servers(id, name, transport, url, added_by, added_ref, added_at, "
                             "updated_at) VALUES ('s2', 'far', 'http', 'https://example.org/mcp', 'import', "
                             "'servers.json', 3, 4)")
                columns = [row[1] for row in conn.execute('PRAGMA table_info(mcp_servers)')]
                self.assertNotIn('roots', columns)
                conn.commit()
        self.assertEqual(self.version(self.path), 32)
        before = self.read(self.path, kept)
        db = self.open()
        self.assertEqual((self.version(self.path), db.upgraded_from), (SCHEMA_VERSION, 32))
        self.assertIn(f'.pre-v{SCHEMA_VERSION}-', db.backup_path)
        self.assertEqual(self.version(db.backup_path), 32)
        with db._get_conn() as conn:
            self.assertEqual(kept_after(conn, before), before)
            self.assertEqual([tuple(row) for row in conn.execute('SELECT id, roots FROM mcp_servers ORDER BY id')],
                             [('s1', 0), ('s2', 0)])
        self.assertEqual([(row['name'], row['roots'], row['contained_network'], row['model_answers'])
                          for row in db.servers.servers()], [('far', False, True, False), ('kept', False, False, True)])
        changed, reset = db.servers.update('s2', {'roots': True})
        self.assertEqual((changed['roots'], changed['url'], reset), (True, 'https://example.org/mcp', False))


class RefusalFallbackUpgradeTests(UpgradeCase):
    """Version 34 (WP-245): whether a host lets another of its models answer a request its model declines. A database
    of version 33 keeps its hosts, each with every column as it was and the switch on, its copy made first; a new
    store has the column at 34, and a host added later is on."""

    def test_a_version_33_database_keeps_its_hosts_each_with_the_switch_on_and_its_copy(self):
        with contextlib.closing(database_at(self.path, 33)) as older:
            with older._get_conn() as conn:
                conn.execute("INSERT INTO hosts(id, name, hostname, is_default, provider, credential_id, short_name, "
                             "is_paid) VALUES ('h1', 'Claude', 'https://api.anthropic.com', 1, 'anthropic', 'c1', "
                             "'claude', 1)")
                conn.execute("INSERT INTO hosts(id, name, hostname, is_default, provider, short_name) VALUES "
                             "('h2', 'Desk', 'http://localhost:11434', 0, 'ollama', 'desk')")
                self.assertNotIn('refusal_fallback', [row[1] for row in conn.execute('PRAGMA table_info(hosts)')])
                conn.commit()
        self.assertEqual(self.version(self.path), 33)
        before = self.read(self.path, kept)
        db = self.open()
        self.assertEqual((self.version(self.path), db.upgraded_from), (SCHEMA_VERSION, 33))
        self.assertIn(f'.pre-v{SCHEMA_VERSION}-', db.backup_path)
        self.assertEqual(self.version(db.backup_path), 33)
        with sqlite3.connect(db.backup_path) as backup:
            self.assertNotIn('refusal_fallback', [row[1] for row in backup.execute('PRAGMA table_info(hosts)')])
            self.assertEqual(backup.execute('SELECT count(*) FROM hosts').fetchone()[0], 2)
        with db._get_conn() as conn:
            self.assertEqual(kept_after(conn, before), before)
            self.assertEqual([tuple(row) for row in conn.execute('SELECT id, refusal_fallback FROM hosts ORDER BY id')],
                             [('h1', 1), ('h2', 1)])
            column, = [tuple(row)[2:5] for row in conn.execute('PRAGMA table_info(hosts)')
                       if row[1] == 'refusal_fallback']
            self.assertEqual(column, ('INTEGER', 1, '1'))
        self.assertEqual([(host['id'], host['refusal_fallback']) for host in db.hosts.get_all_hosts()],
                         [('h1', True), ('h2', True)])
        db.settings.set_refusal_fallback('h1', False)
        self.assertFalse(db.hosts.get_host('h1')['refusal_fallback'])
        db.hosts.add_host('h3', 'Later', 'https://api.anthropic.com', False, 'anthropic')
        self.assertTrue(db.hosts.get_host('h3')['refusal_fallback'])
        with self.assertRaises(KeyError):
            db.settings.set_refusal_fallback('gone', True)
        with self.assertRaises(ValueError):
            db.settings.set_refusal_fallback('h1', 1)
        # Opened again: nothing more to do, no copy.
        db.close()
        self.assertIsNone(self.open().backup_path)

    def test_a_new_store_has_the_column(self):
        db = self.open()
        self.assertEqual((self.version(self.path), db.backup_path), (SCHEMA_VERSION, None))
        with db._get_conn() as conn:
            self.assertIn('refusal_fallback', [row[1] for row in conn.execute('PRAGMA table_info(hosts)')])
        db.hosts.add_host('h1', 'Claude', 'https://api.anthropic.com', False, 'anthropic')
        self.assertIs(db.hosts.get_host('h1')['refusal_fallback'], True)


class ArtifactPagesUpgradeTests(UpgradeCase):
    """Version 35 (WP-253): the pages of a PDF attached to a chat, kept with its file. A database of version 34 keeps
    its files, each with every column as it was and no pages, its copy made first; a new store has the column, and a
    PDF stored later its pages."""

    def test_a_version_34_database_keeps_its_files_each_with_no_pages_and_its_copy(self):
        with contextlib.closing(database_at(self.path, 34)) as older:
            with older._get_conn() as conn:
                conn.executemany('INSERT INTO artifacts(id, media_type, size, sha256, created_at) VALUES (?,?,?,?,?)',
                                 [('00000000-0000-4000-8000-000000000001', 'application/pdf', 896, 'a' * 64, 1.0),
                                  ('00000000-0000-4000-8000-000000000002', 'image/png', 24, 'b' * 64, 2.0)])
                self.assertNotIn('pages', [row[1] for row in conn.execute('PRAGMA table_info(artifacts)')])
                conn.commit()
        self.assertEqual(self.version(self.path), 34)
        before = self.read(self.path, kept)
        db = self.open()
        self.assertEqual((self.version(self.path), db.upgraded_from), (SCHEMA_VERSION, 34))
        self.assertIn(f'.pre-v{SCHEMA_VERSION}-', db.backup_path)
        self.assertEqual(self.version(db.backup_path), 34)
        with sqlite3.connect(db.backup_path) as backup:
            self.assertNotIn('pages', [row[1] for row in backup.execute('PRAGMA table_info(artifacts)')])
            self.assertEqual(backup.execute('SELECT count(*) FROM artifacts').fetchone()[0], 2)
        with db._get_conn() as conn:
            self.assertEqual(kept_after(conn, before), before)
            self.assertEqual([tuple(row) for row in conn.execute('SELECT media_type, pages FROM artifacts ORDER BY id')],
                             [('application/pdf', None), ('image/png', None)])
            column, = [tuple(row)[2:5] for row in conn.execute('PRAGMA table_info(artifacts)') if row[1] == 'pages']
            self.assertEqual(column, ('INTEGER', 0, None))
        self.assertIsNone(db.artifacts.get('00000000-0000-4000-8000-000000000001')['pages'])
        # Opened again: nothing more to do, no copy.
        db.close()
        self.assertIsNone(self.open().backup_path)

    def test_a_new_store_has_the_column_and_a_pdf_stored_its_pages(self):
        db = self.open()
        self.assertEqual((self.version(self.path), db.backup_path), (SCHEMA_VERSION, None))
        self.assertEqual(db.artifacts.store(TWO_PAGES, 'application/pdf')['pages'], 2)


class FolderInstructionsUpgradeTests(UpgradeCase):
    """Version 36 (WP-264): whether an agent's run in each granted folder reads its AGENTS.md. A database of version 35
    keeps its folders, each as it was and asked about, its copy made first; a new store has the column, refusing any
    other value."""

    def test_a_version_35_database_keeps_its_folders_each_asked_about_and_its_copy(self):
        granted = str(self.folder / 'granted')
        with contextlib.closing(database_at(self.path, 35)) as older:
            with older._get_conn() as conn:
                conn.execute("INSERT INTO agent_folders(id, path, trust, network, environment, added_by, added_at, "
                             "git_held, show_secrets) VALUES (1, ?, 'trusted', 1, '{}', 'preferences', 1, '[]', 1)",
                             (granted,))
                self.assertNotIn('instructions', [row[1] for row in conn.execute('PRAGMA table_info(agent_folders)')])
                conn.commit()
        self.assertEqual(self.version(self.path), 35)
        before = self.read(self.path, kept)
        db = self.open()
        self.assertEqual((self.version(self.path), db.upgraded_from), (SCHEMA_VERSION, 35))
        self.assertIn(f'.pre-v{SCHEMA_VERSION}-', db.backup_path)
        self.assertEqual(self.version(db.backup_path), 35)
        with sqlite3.connect(db.backup_path) as backup:
            self.assertNotIn('instructions', [row[1] for row in backup.execute('PRAGMA table_info(agent_folders)')])
        with db._get_conn() as conn:
            self.assertEqual(kept_after(conn, before), before)
            column, = [tuple(row)[2:5] for row in conn.execute('PRAGMA table_info(agent_folders)')
                       if row[1] == 'instructions']
            self.assertEqual(column, ('TEXT', 1, "'ask'"))
        row = db.folders.get(1)
        self.assertEqual((row['path'], row['trust'], row['network'], row['show_secrets'], row['instructions']),
                         (granted, 'trusted', True, True, 'ask'))
        self.assertEqual(db.folders.update(1, {'instructions': 'yes'})['instructions'], 'yes')
        db.close()
        self.assertIsNone(self.open().backup_path)

    def test_a_new_store_has_the_column_and_refuses_another_value(self):
        db = self.open()
        self.assertEqual((self.version(self.path), db.backup_path), (SCHEMA_VERSION, None))
        outside = tempfile.TemporaryDirectory(prefix='tureen-upgrade-work-')
        self.addCleanup(outside.cleanup)
        db.folders.environ = {'HOME': str(self.folder / 'home')}
        row = db.folders.add(outside.name)
        self.assertEqual(row['instructions'], 'ask')
        with db._get_conn() as conn:
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("UPDATE agent_folders SET instructions='maybe' WHERE id=?", (row['id'],))
            conn.rollback()


class ConductorMarksUpgradeTests(UpgradeCase):
    """Version 37 (WP-270): an agent session, or a draft of an agent's tab, that names no preset and no tools is marked
    with Conductor's preset, the default it had (a session's `request` made, with its kind, where it had none; a preset
    other than the two, read as Conductor's, made Conductor's); every other row and column as it was, its copy made
    first."""
    SESSIONS = {
        'no-settings': ('agent', {}),
        'no-request': ('agent', {'roles': {'orchestrator': {'hostId': 'h', 'model': 'm'}}}),
        'thinking': ('agent', {'request': {'kind': 'agent', 'thinking': True, 'system': 'Be brief.'}}),
        'unknown': ('agent', {'request': {'kind': 'agent', 'preset': 'nobody'}}),
        'conductor': ('agent', {'request': {'kind': 'agent', 'preset': 'conductor'}}),
        'agent': ('agent', {'request': {'kind': 'agent', 'preset': 'agent', 'folder': '/w'}}),
        'tools': ('agent', {'request': {'kind': 'agent', 'tools': ['read']}}),
        'none': ('agent', {'request': {'kind': 'agent', 'tools': []}}),
        # Not a list of names as `presets.names` reads one: read as naming none, Conductor's default then.
        'blank-name': ('agent', {'request': {'kind': 'agent', 'tools': ['read', '']}}),
        'number': ('agent', {'request': {'kind': 'agent', 'tools': [1]}}),
        'chat': ('chat', {}),
        'tool': ('tool', {'request': {'kind': 'tool'}})}
    DRAFTS = {
        'empty': ('agent', {}),
        'nothing-named': ('agent', {'tools': None, 'folder': None, 'target': {'hostId': 'h', 'model': 'm'}}),
        'conductor': ('agent', {'preset': 'conductor', 'tools': None}),
        'agent': ('agent', {'preset': 'agent'}),
        'tools': ('agent', {'tools': ['read']}),
        'blank-name': ('agent', {'tools': ['']}),
        'number': ('agent', {'tools': [1], 'thinking': True}),
        'chat': ('chat', {}),
        'image': ('image', {'tools': None})}
    CONDUCTOR = {'kind': 'agent', 'preset': 'conductor'}

    def rows(self, path):
        """Every session's and draft's columns but their settings, and their settings read."""
        with sqlite3.connect(path) as conn:
            return ([tuple(row) for row in conn.execute('SELECT id, kind, title, is_pinned, origin, created_at, '
                                                        'updated_at FROM sessions ORDER BY id')],
                    [tuple(row) for row in conn.execute('SELECT id, mode, session_id, text, targets, revision, '
                                                        'updated_at FROM drafts ORDER BY id')],
                    {row[0]: json.loads(row[1]) for row in conn.execute('SELECT id, settings FROM sessions')},
                    {row[0]: json.loads(row[1]) for row in conn.execute('SELECT id, settings FROM drafts')})

    def test_a_version_36_database_marks_exactly_the_sessions_and_drafts_that_named_neither(self):
        with contextlib.closing(database_at(self.path, 36)) as older:
            with older._get_conn() as conn:
                for session_id, (kind, settings) in self.SESSIONS.items():
                    conn.execute("INSERT INTO sessions(id, kind, title, is_pinned, origin, settings, created_at, "
                                 "updated_at) VALUES (?, ?, ?, 0, 'window', ?, 1, 2)",
                                 (session_id, kind, session_id.title(), json.dumps(settings)))
                for draft_id, (mode, settings) in self.DRAFTS.items():
                    conn.execute("INSERT INTO drafts(id, mode, session_id, text, settings, targets, revision, "
                                 "updated_at) VALUES (?, ?, NULL, 'Do it.', ?, '[]', 3, 4)",
                                 (draft_id, mode, json.dumps(settings)))
                conn.commit()
        self.assertEqual(self.version(self.path), 36)
        before = self.read(self.path, kept)
        older_rows = self.rows(self.path)
        db = self.open()
        self.assertEqual((self.version(self.path), db.upgraded_from), (SCHEMA_VERSION, 36))
        self.assertIn(f'.pre-v{SCHEMA_VERSION}-', db.backup_path)
        self.assertEqual(self.version(db.backup_path), 36)
        self.assertEqual(self.rows(db.backup_path), older_rows)
        kept_sessions, kept_drafts, settings, drafted = self.rows(self.path)
        self.assertEqual((kept_sessions, kept_drafts), older_rows[:2])
        self.assertEqual(settings, {
            **{session_id: given for session_id, (_kind, given) in self.SESSIONS.items()},
            'no-settings': {'request': self.CONDUCTOR},
            'no-request': {'roles': {'orchestrator': {'hostId': 'h', 'model': 'm'}}, 'request': self.CONDUCTOR},
            'thinking': {'request': {'kind': 'agent', 'thinking': True, 'system': 'Be brief.', 'preset': 'conductor'}},
            'unknown': {'request': self.CONDUCTOR},
            'blank-name': {'request': {'kind': 'agent', 'tools': ['read', ''], 'preset': 'conductor'}},
            'number': {'request': {'kind': 'agent', 'tools': [1], 'preset': 'conductor'}}})
        self.assertEqual(drafted, {
            **{draft_id: given for draft_id, (_mode, given) in self.DRAFTS.items()},
            'empty': {'preset': 'conductor'},
            'nothing-named': {'tools': None, 'folder': None, 'target': {'hostId': 'h', 'model': 'm'},
                              'preset': 'conductor'},
            'blank-name': {'tools': [''], 'preset': 'conductor'},
            'number': {'tools': [1], 'thinking': True, 'preset': 'conductor'}})
        # Every other table as it was.
        with db._get_conn() as conn:
            after = kept_after(conn, before)
        for name in ('sessions', 'drafts'):
            before.pop(name, None), after.pop(name, None)
        self.assertEqual(after, before)
        # Through to version 38 (WP-271): the saved agents' table, empty.
        self.assertEqual(db.agents.agents(), [])
        # Opened again: nothing more to do, no copy.
        db.close()
        self.assertIsNone(self.open().backup_path)


class AgentsUpgradeTests(UpgradeCase):
    """Version 38 (WP-271): the saved agents' table and its index on the name with case set aside, made empty; every
    other row as it was, its copy made first."""

    def test_a_version_37_database_gains_the_agents_table_and_keeps_its_rows(self):
        with contextlib.closing(database_at(self.path, 37)) as older:
            older.hosts.add_host('a41d', 'Local', 'http://127.0.0.1:9', False)
            older.settings.set('limits.max_turns', 7, 'agent')
            older.recipes.put({'format': 1, 'name': 'Summarise', 'prompt': 'Summarise it.'}, at=10.0)
            older.runs.create_session('s1', 'agent', 'Kept', settings={'request': {'kind': 'agent', 'tools': ['read']}})
            with older._get_conn() as conn:
                self.assertIsNone(conn.execute("SELECT 1 FROM sqlite_master WHERE name='agents'").fetchone())
        self.assertEqual(self.version(self.path), 37)
        before = self.read(self.path, kept)
        self.assertEqual([len(before[name][1]) for name in ('hosts', 'recipes', 'sessions')], [1, 1, 1])
        db = self.open()
        self.assertEqual((self.version(self.path), db.upgraded_from), (SCHEMA_VERSION, 37))
        self.assertIn(f'.pre-v{SCHEMA_VERSION}-', db.backup_path)
        self.assertEqual(self.version(db.backup_path), 37)
        with db._get_conn() as conn:
            self.assertEqual(kept_after(conn, before), before)
            sql = conn.execute("SELECT sql FROM sqlite_master WHERE name='agents'").fetchone()[0]
            index = conn.execute("SELECT sql FROM sqlite_master WHERE name='agents_folded_name'").fetchone()[0]
        self.assertEqual(' '.join(sql.split()), 'CREATE TABLE agents( id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE, '
                                                'document TEXT NOT NULL, format INTEGER NOT NULL, created_at REAL NOT '
                                                'NULL, updated_at REAL NOT NULL)')
        self.assertEqual(index, 'CREATE UNIQUE INDEX agents_folded_name ON agents(casefold(name))')
        self.assertEqual(db.agents.agents(), [])
        made, created = db.agents.put({'format': 1, 'name': 'Reviewer'}, at=20.0)
        self.assertTrue(created)
        self.assertEqual(db.agents.agents(), [made])
        # Opened again: nothing more to do, no copy, the agent kept.
        db.close()
        again = self.open()
        self.assertIsNone(again.backup_path)
        self.assertEqual(again.agents.named('reviewer'), made)


class PlanApprovalUpgradeTests(UpgradeCase):
    """Version 39 (WP-285): a session's approval of its plan, a column of `sessions` the engine alone writes, null for
    every session kept before; every other row as it was, its copy made first."""

    def test_a_version_38_database_opens_at_39_with_every_session_unmarked(self):
        with contextlib.closing(database_at(self.path, 38)) as older:
            older.runs.create_session('s1', 'agent', 'Kept', settings={
                'request': {'kind': 'agent', 'tools': ['read']}, 'overrides': {'approval.plan_first': True}})
            older.runs.create_session('s2', 'chat', 'Chat')
        self.assertEqual(self.version(self.path), 38)
        before = self.read(self.path, kept)
        db = self.open()
        self.assertEqual((self.version(self.path), db.upgraded_from), (SCHEMA_VERSION, 38))
        self.assertIn(f'.pre-v{SCHEMA_VERSION}-', db.backup_path)
        with db._get_conn() as conn:
            self.assertEqual(kept_after(conn, before), before)
            self.assertEqual([tuple(row) for row in conn.execute('SELECT id, plan_approval FROM sessions ORDER BY id')],
                             [('s1', None), ('s2', None)])
        self.assertIsNone(db.runs.get_session('s1')['plan_approval'])
        # The engine's write, and the person's clearing.
        approval = {'at': 5.0, 'taskId': 't1', 'text': 'The plan.'}
        self.assertTrue(db.runs.approve_plan('s1', approval))
        self.assertEqual(db.runs.get_session('s1')['plan_approval'], approval)
        self.assertEqual(db.runs.get_session('s1')['settings']['overrides'], {'approval.plan_first': True})
        self.assertTrue(db.runs.clear_plan_approval('s1'))
        self.assertFalse(db.runs.clear_plan_approval('s1'))
        self.assertIsNone(db.runs.get_session('s1')['plan_approval'])
        self.assertFalse(db.runs.approve_plan('none', approval))
        db.close()
        self.assertIsNone(self.open().backup_path)


class SkillsUpgradeTests(UpgradeCase):
    """Version 41 (WP-296): the table of what the person said of each skill, made empty; every other row as it was, its
    copy made first."""

    def test_a_version_40_database_gains_the_skills_table_and_keeps_its_rows(self):
        with contextlib.closing(database_at(self.path, 40)) as older:
            older.hosts.add_host('a41d', 'Local', 'http://127.0.0.1:9', False)
            older.settings.set('limits.max_turns', 7, 'agent')
            older.agents.put({'format': 1, 'name': 'Reviewer'}, at=10.0)
            older.runs.create_session('s1', 'agent', 'Kept', settings={'request': {'kind': 'agent', 'tools': ['read']}})
            with older._get_conn() as conn:
                self.assertIsNone(conn.execute("SELECT 1 FROM sqlite_master WHERE name='skills'").fetchone())
        self.assertEqual(self.version(self.path), 40)
        before = self.read(self.path, kept)
        self.assertEqual([len(before[name][1]) for name in ('hosts', 'agents', 'sessions')], [1, 1, 1])
        db = self.open()
        self.assertEqual((self.version(self.path), db.upgraded_from), (SCHEMA_VERSION, 40))
        self.assertIn(f'.pre-v{SCHEMA_VERSION}-', db.backup_path)
        self.assertEqual(self.version(db.backup_path), 40)
        with db._get_conn() as conn:
            made_there = kept(conn)
            sql = conn.execute("SELECT sql FROM sqlite_master WHERE name='skills'").fetchone()[0]
            self.assertEqual(kept_after(conn, before), before)
        self.assertEqual(made_there.pop('skills')[1], [])
        self.assertEqual(made_there.pop('plan_documents')[1], [])  # version 46's
        self.assertEqual(set(made_there), set(before))
        self.assertEqual(re.sub(', installed_hash .*, installed_at REAL, update_state .*json_valid.update_state..', '', sql),
                         skill_store.TABLE)  # but the columns of versions 44 and 45
        made = db.skills.say('agents', 'sums', on=True, files='a' * 64, at=20.0)
        # Opened again: nothing more to do, no copy, the row kept.
        db.close()
        again = self.open()
        self.assertIsNone(again.backup_path)
        self.assertEqual(again.skills.rows(), [made])


class FolderSkillsUpgradeTests(UpgradeCase):
    """Version 42 (WP-302): whether an agent's run in each granted folder is offered its project's skills. A database of
    version 41 keeps its folders, each as it was and asked about, its copy made first; a new store has the column, refusing
    any other value."""

    def test_a_version_41_database_keeps_its_folders_each_asked_about_and_its_copy(self):
        granted = str(self.folder / 'granted')
        with contextlib.closing(database_at(self.path, 41)) as older:
            with older._get_conn() as conn:
                conn.execute("INSERT INTO agent_folders(id, path, trust, network, environment, added_by, added_at, "
                             "git_held, show_secrets, instructions) VALUES "
                             "(1, ?, 'trusted', 1, '{}', 'preferences', 1, '[]', 1, 'yes')", (granted,))
                self.assertNotIn('skills', [row[1] for row in conn.execute('PRAGMA table_info(agent_folders)')])
                conn.commit()
            older.skills.say('agents', 'sums', on=True, files='a' * 64, at=20.0)
        self.assertEqual(self.version(self.path), 41)
        before = self.read(self.path, kept)
        db = self.open()
        self.assertEqual((self.version(self.path), db.upgraded_from), (SCHEMA_VERSION, 41))
        self.assertIn(f'.pre-v{SCHEMA_VERSION}-', db.backup_path)
        self.assertEqual(self.version(db.backup_path), 41)
        with sqlite3.connect(db.backup_path) as backup:
            self.assertNotIn('skills', [row[1] for row in backup.execute('PRAGMA table_info(agent_folders)')])
        with db._get_conn() as conn:
            self.assertEqual(kept_after(conn, before), before)
            column, = [tuple(row)[2:5] for row in conn.execute('PRAGMA table_info(agent_folders)') if row[1] == 'skills']
            self.assertEqual(column, ('TEXT', 1, "'ask'"))
        row = db.folders.get(1)
        self.assertEqual((row['path'], row['trust'], row['instructions'], row['skills']), (granted, 'trusted', 'yes', 'ask'))
        self.assertEqual(db.folders.update(1, {'skills': 'yes'})['skills'], 'yes')
        db.close()
        self.assertIsNone(self.open().backup_path)

    def test_a_new_store_has_the_column_and_refuses_another_value(self):
        db = self.open()
        self.assertEqual((self.version(self.path), db.backup_path), (SCHEMA_VERSION, None))
        outside = tempfile.TemporaryDirectory(prefix='tureen-upgrade-work-')
        self.addCleanup(outside.cleanup)
        db.folders.environ = {'HOME': str(self.folder / 'home')}
        row = db.folders.add(outside.name)
        self.assertEqual(row['skills'], 'ask')
        with db._get_conn() as conn:
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("UPDATE agent_folders SET skills='maybe' WHERE id=?", (row['id'],))
            conn.rollback()


class FolderSkillChoicesUpgradeTests(UpgradeCase):
    """Version 43 (WP-305): what each granted folder keeps of skills by name. A database of version 42, and one of version
    26, keep their folders, each as it was and with nothing kept, their copy made first; a new store has the column."""

    def columns(self, conn):
        return [row[1] for row in conn.execute('PRAGMA table_info(agent_folders)')]

    def test_a_version_42_database_keeps_its_folders_with_nothing_kept_and_its_copy(self):
        granted = str(self.folder / 'granted')
        with contextlib.closing(database_at(self.path, 42)) as older:
            with older._get_conn() as conn:
                conn.execute("INSERT INTO agent_folders(id, path, trust, network, environment, added_by, added_at, "
                             "git_held, show_secrets, instructions, skills) VALUES "
                             "(1, ?, 'trusted', 1, '{\"A\":\"b\"}', 'preferences', 1, '[]', 1, 'yes', 'no')", (granted,))
                self.assertNotIn('skill_choices', self.columns(conn))
                conn.commit()
            older.skills.say('agents', 'sums', on=True, files='a' * 64, at=20.0)
        self.assertEqual(self.version(self.path), 42)
        before = self.read(self.path, kept)
        db = self.open()
        self.assertEqual((self.version(self.path), db.upgraded_from), (SCHEMA_VERSION, 42))
        self.assertIn(f'.pre-v{SCHEMA_VERSION}-', db.backup_path)
        self.assertEqual(self.version(db.backup_path), 42)
        with sqlite3.connect(db.backup_path) as backup:
            self.assertNotIn('skill_choices', self.columns(backup))
        with db._get_conn() as conn:
            self.assertEqual(kept_after(conn, before), before)
            column, = [tuple(row)[2:5] for row in conn.execute('PRAGMA table_info(agent_folders)')
                       if row[1] == 'skill_choices']
            self.assertEqual(column, ('TEXT', 1, "'{}'"))
        row = db.folders.get(1)
        self.assertEqual((row['path'], row['trust'], row['environment'], row['instructions'], row['skills'],
                          row['skill_choices']), (granted, 'trusted', {'A': 'b'}, 'yes', 'no', {}))
        self.assertEqual(db.folders.update(1, {'skill_choices': {'sums': 'always'}})['skill_choices'], {'sums': 'always'})
        db.close()
        again = self.open()
        self.assertIsNone(again.backup_path)
        self.assertEqual(again.folders.get(1)['skill_choices'], {'sums': 'always'})

    def test_an_old_database_opens_and_its_folder_keeps_nothing(self):
        granted = str(self.folder / 'granted')
        with contextlib.closing(database_at(self.path, 26)) as older:
            with older._get_conn() as conn:
                conn.execute("INSERT INTO agent_folders(id, path, trust, network, environment, added_by, added_at) "
                             "VALUES (1, ?, 'ask', 0, '{}', 'preferences', 1)", (granted,))
                conn.commit()
        db = self.open()
        self.assertEqual((self.version(self.path), db.upgraded_from), (SCHEMA_VERSION, 26))
        row = db.folders.get(1)
        self.assertEqual((row['path'], row['skills'], row['skill_choices']), (granted, 'ask', {}))

    def test_a_new_store_has_the_column_with_nothing_kept(self):
        db = self.open()
        self.assertEqual((self.version(self.path), db.backup_path), (SCHEMA_VERSION, None))
        outside = tempfile.TemporaryDirectory(prefix='tureen-upgrade-work-')
        self.addCleanup(outside.cleanup)
        db.folders.environ = {'HOME': str(self.folder / 'home')}
        self.assertEqual(db.folders.add(outside.name)['skill_choices'], {})


class SkillsInstalledUpgradeTests(UpgradeCase):
    """Version 44 (WP-307): what each skill Tureen installed was as it was installed. A database of version 43 keeps its rows
    of skills, each as it was and with nothing said of an install, its copy made first; a new store has the columns."""
    COLUMNS = {'installed_hash': ('TEXT', 1, "''"), 'installed_at': ('REAL', 0, None)}

    def columns(self, conn):
        return {row[1]: tuple(row)[2:5] for row in conn.execute('PRAGMA table_info(skills)') if row[1] in self.COLUMNS}

    def test_a_version_43_database_keeps_its_skills_with_nothing_of_an_install_and_its_copy(self):
        with contextlib.closing(database_at(self.path, 43)) as older:
            with older._get_conn() as conn:
                self.assertEqual(self.columns(conn), {})
            older.skills.say('agents', 'sums', on=True, scripts=True, files='a' * 64, at=20.0)
            older.skills.say('folder', 'poems', '/srv/skills', on=False, at=30.0)
        self.assertEqual(self.version(self.path), 43)
        before = self.read(self.path, kept)
        self.assertEqual(len(before['skills'][1]), 2)
        db = self.open()
        self.assertEqual((self.version(self.path), db.upgraded_from), (SCHEMA_VERSION, 43))
        self.assertIn(f'.pre-v{SCHEMA_VERSION}-', db.backup_path)
        self.assertEqual(self.version(db.backup_path), 43)
        with sqlite3.connect(db.backup_path) as backup:
            self.assertEqual(self.columns(backup), {})
        with db._get_conn() as conn:
            self.assertEqual(kept_after(conn, before), before)
            self.assertEqual(self.columns(conn), self.COLUMNS)
            for hash in ('x', None):
                with self.assertRaises(sqlite3.IntegrityError):
                    conn.execute('UPDATE skills SET installed_hash=?', (hash,))
            conn.rollback()
        self.assertEqual([(row['name'], row['is_on'], row['installed_hash'], row['installed_at']) for row in db.skills.rows()],
                         [('sums', True, '', None), ('poems', False, '', None)])
        made = db.skills.installed('sums', files='b' * 64, scripts=False, source={'kind': 'zip', 'name': 'a.zip'}, findings=[],
                                   check_version=1, replaced=False)
        db.close()
        again = self.open()
        self.assertIsNone(again.backup_path)
        self.assertEqual([row for row in again.skills.rows() if row['place'] == 'library'], [made])

    def test_a_new_store_has_the_columns(self):
        db = self.open()
        self.assertEqual((self.version(self.path), db.backup_path), (SCHEMA_VERSION, None))
        with db._get_conn() as conn:
            self.assertEqual(self.columns(conn), self.COLUMNS)


class SkillsUpdatesUpgradeTests(UpgradeCase):
    """Version 45 (WP-310): what the last check for an update of a skill found. A database of version 44 keeps its rows of
    skills with none checked, its copy made first; a new store has the column."""
    COLUMN = ('TEXT', 0, None)

    def column(self, conn):
        return next((tuple(row)[2:5] for row in conn.execute('PRAGMA table_info(skills)') if row[1] == 'update_state'), None)

    def test_a_version_44_database_keeps_its_skills_none_of_them_checked_and_its_copy(self):
        source = {'kind': 'github', 'owner': 'owner', 'repo': 'repo', 'ref': 'main', 'refKind': 'branch', 'commit': 'a' * 40,
                  'path': 'sums', 'at': 10.0}
        with contextlib.closing(database_at(self.path, 44)) as older:
            with older._get_conn() as conn:
                self.assertIsNone(self.column(conn))
            older.skills.installed('sums', files='b' * 64, scripts=True, source=source, findings=[], check_version=1,
                                   replaced=False, at=20.0)
            older.skills.say('folder', 'poems', '/srv/skills', on=False, at=30.0)
        self.assertEqual(self.version(self.path), 44)
        before = self.read(self.path, kept)
        self.assertEqual(len(before['skills'][1]), 2)
        db = self.open()
        self.assertEqual((self.version(self.path), db.upgraded_from), (SCHEMA_VERSION, 44))
        self.assertIn(f'.pre-v{SCHEMA_VERSION}-', db.backup_path)
        self.assertEqual(self.version(db.backup_path), 44)
        with sqlite3.connect(db.backup_path) as backup:
            self.assertIsNone(self.column(backup))
        with db._get_conn() as conn:
            self.assertEqual(kept_after(conn, before), before)
            self.assertEqual(self.column(conn), self.COLUMN)
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("UPDATE skills SET update_state='{'")
            conn.rollback()
        self.assertEqual({row['name']: (row['is_on'], row['source'], row['update_state']) for row in db.skills.rows()},
                         {'sums': (True, source, None), 'poems': (False, {}, None)})
        found = {'state': 'update', 'commit': 'c' * 40, 'checked': 40.0}
        made = db.skills.checked('sums', source, found, 'd' * 40)
        self.assertEqual((made['update_state'], made['source']), (found, {**source, 'pathCommit': 'd' * 40}))
        db.close()
        again = self.open()
        self.assertIsNone(again.backup_path)
        self.assertEqual([row for row in again.skills.rows() if row['place'] == 'library'], [made])

    def test_a_new_store_has_the_column(self):
        db = self.open()
        self.assertEqual((self.version(self.path), db.backup_path), (SCHEMA_VERSION, None))
        with db._get_conn() as conn:
            self.assertEqual(self.column(conn), self.COLUMN)


class DevelopmentUpgradeTests(UpgradeCase):
    """A database of an earlier build of this branch, at version 18, with old rows beside sessions of the run store."""

    def development(self):
        """Old sessions in the `legacy_` tables, a setting, and sessions the engine stored, with an artifact."""
        with patch.object(database, 'MIGRATIONS', database.MIGRATIONS[:17]):
            kinds = {kind.name: kind for kind in kit.kinds()}
            runtime = Runtime(str(self.folder), kinds=kinds.values()).start()
        try:
            storage = runtime.context.storage
            self.assertEqual(self.version(self.path), 18)
            storage.db.settings.set('default_model', 'gemma3')

            def made(context):
                file = context.write_artifact(PNG + b'lighthouse', 'image/png', 'image')
                call = context.tool_call('make', {})
                context.emit(ev.tool_call_result(context.new_id(), call, [
                    ev.media_part('image', context.artifact_url(file), 'image/png')]), [file])
            tasks = []
            for text in ('Draw the lighthouse', 'Name the harbour'):
                context_id = str(uuid.uuid4())
                kinds['tool'].script(context_id, [[made]])
                message = rec.message(str(uuid.uuid4()), rec.ROLE_USER, [rec.text_part(text)], context_id=context_id)
                tasks.append(runtime.engine.send(rec.send_params(message, TOOL)))
            for task in tasks:
                until(lambda: runtime.engine.get_task({'id': task['id']})['status']['state'] == rec.COMPLETED)
            store_reads.keep_draft(storage.db.runs, dict(id='conversing', mode='model_conversation', text='Talk about tides',
                                            settings={}, targets=[], revision=1))
            store_reads.keep_draft(storage.db.runs, dict(id='chatting', mode='chat', text='A chat to come', settings={},
                                            targets=[], revision=1))
            storage.writer.flush().result(5)
            with storage.db._get_conn() as conn:
                old_sessions(conn)
                conn.commit()
        finally:
            runtime.stop()
        return [task['id'] for task in tasks]

    def test_the_run_store_sessions_survive_and_the_old_rows_go(self):
        tasks = self.development()
        self.assertEqual(self.version(self.path), 18)
        before = self.read(self.path, kept)
        counts = {name: len(rows) for name, (_c, rows) in before.items()}
        self.assertEqual({name: counts[name] for name in ('sessions', 'runs', 'artifacts', 'title_search', 'message_search',
                                                          'drafts', 'settings')},
                         dict(sessions=2, runs=2, artifacts=2, title_search=2, message_search=2, drafts=2, settings=1))
        self.assertTrue(counts['run_events'] and counts['messages'] and counts['message_artifacts'])
        with sqlite3.connect(self.path) as conn:
            self.assertEqual(table(conn, 'messages'), 'legacy_messages')
            self.assertEqual(conn.execute('SELECT count(*) FROM legacy_messages').fetchone()[0], 10)
        files = sorted(str(path.relative_to(self.folder)) for path in (self.folder / 'artifacts').rglob('*') if path.is_file())
        self.assertEqual(len(files), 2)
        db = self.open()
        self.assertIn(f'.pre-v{SCHEMA_VERSION}-', db.backup_path)
        self.assertEqual(self.version(db.backup_path), 18)
        self.assertEqual((db.upgraded_from, db.removed_old_sessions), (18, True))
        self.assertEqual(db.notices.owed(), {'backup_path': db.backup_path})
        with sqlite3.connect(f'file:{db.backup_path}?mode=ro', uri=True) as backup:
            self.assertEqual(backup.execute('SELECT count(*) FROM chats').fetchone()[0], 6)
            self.assertEqual(backup.execute("SELECT mode FROM drafts WHERE id='conversing'").fetchone()[0], 'model_conversation')
        with db._get_conn() as conn:
            self.assertNoOldTables(conn)
            after = kept_after(conn, before)
            # Version 21 adds the orchestrator role (`settings_store.migrate_roles`); version 40's planner is left out
            # by `kept_after`, and is there.
            columns, roles = after['roles']
            self.assertEqual([row[:2] for row in roles if row[0] == 'orchestrator'], [('orchestrator', 'chat')])
            after['roles'] = (columns, [row for row in roles if row[0] != 'orchestrator'])
            self.assertEqual([tuple(row) for row in conn.execute("SELECT name, kind FROM roles WHERE name='planner'")],
                             [('planner', 'chat')])
            # A draft of the conversation is given its type's name; every other row is as it was.
            self.assertEqual(sorted(row[:2] for row in after['drafts'][1]), [('chatting', 'chat'), ('conversing', 'conversation')])
            self.assertEqual({name: rows for name, rows in after.items() if name != 'drafts'},
                             {name: rows for name, rows in before.items() if name != 'drafts'})
            self.assertEqual([row[2:] for row in after['drafts'][1]], [row[2:] for row in before['drafts'][1]])
            self.assertEqual(conn.execute('PRAGMA foreign_key_check').fetchall(), [])
        self.assertEqual(sorted(str(path.relative_to(self.folder)) for path in (self.folder / 'artifacts').rglob('*')
                                if path.is_file()), files)
        for task_id in tasks:
            self.assertTrue(db.runs.read_events(task_id))
        self.assertEqual([(row['key'], row['value']) for row in db.settings.rows()], [('default_model', 'gemma3')])


if __name__ == '__main__':
    unittest.main()
