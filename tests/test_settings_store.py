"""The settings store: its tables, the descriptors, the layering
rule, and the change notice."""
import gettext
import json
import re
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from legacy_schema import database_at, old_host
from src import settings_policy, settings_registry
from src.agent import blocks
from src.database import DatabaseManager
from src.providers.registry import PROVIDERS
from src.settings_descriptors import (GENERAL, LAYERS, Descriptor, Group, InvalidValue, LooserValue, MalformedSettings, NotOverridable,
                                      NotPerProfile, Registry, SettingRefused, UnknownSetting, validate)
from src.settings_registry import default_registry
from src.allowed_entries import merged
from src.settings_store import SHORT_NAME, Resolved, SettingsChange, SkipRefused, short_name_for
from src.search_reader import SCHEMA_VERSION

ROOT = Path(__file__).resolve().parents[1]

# The SQL of the storage schema's "Settings" section, as the page writes it.
PAGE_SQL = '''
CREATE TABLE settings(
    key TEXT NOT NULL,
    profile TEXT NOT NULL DEFAULT '' CHECK(profile IN ('', 'tab', 'cli', 'mcp', 'agent')),
    value TEXT NOT NULL,
    set_by TEXT NOT NULL CHECK(set_by IN ('preferences', 'approval', 'command', 'import', 'default')),
    set_ref TEXT,
    updated_at REAL NOT NULL,
    PRIMARY KEY(key, profile)) WITHOUT ROWID;
ALTER TABLE hosts ADD COLUMN is_paid INTEGER;
ALTER TABLE hosts ADD COLUMN short_name TEXT;
CREATE UNIQUE INDEX hosts_short_name ON hosts(short_name);
CREATE TABLE allowed_models(
    id INTEGER PRIMARY KEY,
    profile TEXT NOT NULL CHECK(profile IN ('tab', 'cli', 'mcp', 'agent')),
    host_id TEXT REFERENCES hosts(id) ON DELETE CASCADE,
    model TEXT,
    added_by TEXT NOT NULL CHECK(added_by IN ('preferences', 'approval', 'command', 'import', 'default')),
    added_ref TEXT,
    added_at REAL NOT NULL,
    CHECK(host_id IS NOT NULL OR model IS NULL));
CREATE UNIQUE INDEX allowed_models_key ON allowed_models(profile, ifnull(host_id, ''), ifnull(model, ''));
CREATE TABLE roles(
    name TEXT PRIMARY KEY,
    kind TEXT NOT NULL CHECK(kind IN ('chat', 'decision', 'image', 'embedding')),
    host_id TEXT REFERENCES hosts(id) ON DELETE SET NULL,
    model TEXT,
    is_builtin INTEGER NOT NULL DEFAULT 0,
    updated_at REAL NOT NULL) WITHOUT ROWID;
CREATE TABLE approval_rules(
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL CHECK(kind IN ('tool', 'mcp_tool', 'command', 'site')),
    effect TEXT NOT NULL DEFAULT 'allow' CHECK(effect IN ('allow', 'deny')),
    profile TEXT NOT NULL DEFAULT '' CHECK(profile IN ('', 'mcp')),
    tool TEXT,
    host_id TEXT REFERENCES hosts(id) ON DELETE CASCADE,
    model TEXT,
    server_id TEXT REFERENCES mcp_servers(id) ON DELETE CASCADE,
    prefix TEXT,
    site TEXT,
    added_by TEXT NOT NULL CHECK(added_by IN ('preferences', 'approval', 'command', 'import', 'default')),
    added_ref TEXT,
    added_profile TEXT,
    added_at REAL NOT NULL,
    last_used_at REAL, project_id TEXT REFERENCES projects(id) ON DELETE CASCADE
    CHECK(project_id IS NULL OR profile = ''),
    folders TEXT CHECK(CASE
        WHEN project_id IS NULL OR kind <> 'command' OR effect <> 'allow' THEN folders IS NULL
        WHEN folders IS NULL OR NOT json_valid(folders) THEN 0
        ELSE json_type(folders) = 'array' AND json_array_length(folders) > 0 END),
    CHECK((kind = 'tool' AND tool IS NOT NULL AND (host_id IS NULL) = (model IS NULL)
           AND server_id IS NULL AND prefix IS NULL AND site IS NULL)
       OR (kind = 'mcp_tool' AND tool IS NOT NULL AND server_id IS NOT NULL
           AND host_id IS NULL AND model IS NULL AND prefix IS NULL AND site IS NULL)
       OR (kind = 'command' AND prefix IS NOT NULL
           AND tool IS NULL AND host_id IS NULL AND model IS NULL AND server_id IS NULL AND site IS NULL)
       OR (kind = 'site' AND tool IS NOT NULL AND site IS NOT NULL AND site <> '' AND site = lower(site)
           AND host_id IS NULL AND model IS NULL AND server_id IS NULL AND prefix IS NULL)));
CREATE UNIQUE INDEX approval_rules_key ON approval_rules(
    profile, kind, ifnull(tool, ''), ifnull(host_id, ''), ifnull(model, ''), ifnull(server_id, ''), ifnull(prefix, ''),
    ifnull(site, ''), ifnull(project_id, ''));
CREATE TABLE agent_folders(
    id INTEGER PRIMARY KEY,
    path TEXT NOT NULL UNIQUE,
    trust TEXT NOT NULL DEFAULT 'ask' CHECK(trust IN ('read_only', 'ask', 'trusted')),
    network INTEGER NOT NULL DEFAULT 0,
    environment TEXT NOT NULL DEFAULT '{}',
    added_by TEXT NOT NULL CHECK(added_by IN ('preferences', 'approval', 'command', 'import', 'default')),
    added_ref TEXT,
    added_at REAL NOT NULL,
    repositories TEXT,
    git_held TEXT NOT NULL DEFAULT '[]',
    show_secrets INTEGER NOT NULL DEFAULT 0,
    seen TEXT,
    instructions TEXT NOT NULL DEFAULT 'ask' CHECK(instructions IN ('ask', 'yes', 'no')),
    skills TEXT NOT NULL DEFAULT 'ask' CHECK(skills IN ('ask', 'yes', 'no')),
    skill_choices TEXT NOT NULL DEFAULT '{}');
CREATE TABLE agent_folder_binds(
    folder_id INTEGER NOT NULL REFERENCES agent_folders(id) ON DELETE CASCADE,
    path TEXT NOT NULL,
    PRIMARY KEY(folder_id, path)) WITHOUT ROWID;
CREATE TABLE mcp_servers(
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    transport TEXT NOT NULL CHECK(transport IN ('stdio', 'http')),
    command TEXT,
    arguments TEXT NOT NULL DEFAULT '[]',
    working_folder TEXT,
    environment TEXT NOT NULL DEFAULT '{}',
    url TEXT,
    headers TEXT NOT NULL DEFAULT '{}',
    is_enabled INTEGER NOT NULL DEFAULT 1,
    trust TEXT NOT NULL DEFAULT 'ask' CHECK(trust IN ('ask', 'ask_writes', 'never_ask')),
    start_seconds REAL,
    call_seconds REAL,
    protocol_form TEXT,
    protocol_probed_at REAL,
    added_by TEXT NOT NULL CHECK(added_by IN ('preferences', 'approval', 'command', 'import', 'default')),
    added_ref TEXT,
    added_at REAL NOT NULL,
    updated_at REAL NOT NULL, is_required INTEGER NOT NULL DEFAULT 0, model_answers INTEGER NOT NULL DEFAULT 0,
    contained INTEGER NOT NULL DEFAULT 0, contained_folders TEXT NOT NULL DEFAULT '[]',
    contained_network INTEGER NOT NULL DEFAULT 1, roots INTEGER NOT NULL DEFAULT 0,
    client_id TEXT, client_secret INTEGER NOT NULL DEFAULT 0, sign_in TEXT,
    resources INTEGER NOT NULL DEFAULT 0,
    CHECK((transport = 'stdio' AND command IS NOT NULL AND url IS NULL)
       OR (transport = 'http' AND url IS NOT NULL AND command IS NULL)));
CREATE TABLE mcp_server_tools(
    server_id TEXT NOT NULL REFERENCES mcp_servers(id) ON DELETE CASCADE,
    tool TEXT NOT NULL,
    is_enabled INTEGER NOT NULL DEFAULT 1,
    trust TEXT CHECK(trust IN ('ask', 'ask_writes', 'never_ask')),
    PRIMARY KEY(server_id, tool)) WITHOUT ROWID;
CREATE TABLE model_settings(
    host_id TEXT NOT NULL REFERENCES hosts(id) ON DELETE CASCADE,
    model TEXT NOT NULL,
    key TEXT NOT NULL,
    value TEXT NOT NULL,
    updated_at REAL NOT NULL,
    PRIMARY KEY(host_id, model, key)) WITHOUT ROWID;
'''
# The indexes the artifact store was found to lack (the schema page, 2026-11-28); the names are this version's.
ARTIFACT_INDEXES = '''
CREATE INDEX draft_artifacts_by_artifact ON draft_artifacts(artifact_id);
CREATE INDEX message_artifacts_by_artifact ON message_artifacts(artifact_id);
CREATE INDEX drafts_by_session ON drafts(session_id);
CREATE UNIQUE INDEX artifacts_handle ON artifacts(session_id, name) WHERE name IS NOT NULL;
'''
# The schema page's key table: (default, default for each profile, a value per profile, a session may override).
KEYS = {
    'default_model': (None, {}, False, False),
    'quick_ask.model': (None, {}, False, False),
    'quick_ask.shortcut': (False, {}, False, False),
    'limits.max_tool_calls': (None, {'cli': 100, 'mcp': 50}, True, True),
    'limits.max_turns': (None, {'cli': 50, 'mcp': 50}, True, True),
    'limits.parallel_tool_calls': (4, {}, True, True),
    'limits.agents_at_once': (3, {}, True, True),
    'limits.cost_budget': (None, {}, True, True),
    'limits.max_minutes': (None, {}, True, True),
    'limits.chat_tool_rounds': (20, {}, True, True),
    'limits.host_searches': (5, {}, True, True),
    'limits.running_commands': (4, {}, True, True),
    'approval.paid': ('never', {'cli': 'always', 'mcp': 'always'}, True, True),
    'approval.read': ('never', {}, True, True),
    'approval.write': ('never', {'cli': 'once_per_run', 'mcp': 'once_per_run'}, True, True),
    'approval.execute': ('once_per_run', {'cli': 'always', 'mcp': 'always'}, True, True),
    'approval.network': ('always', {}, True, True),
    'approval.host_search': ('never', {'cli': 'always', 'mcp': 'always'}, True, True),
    'approval.project_plans': ('once_per_run', {}, True, True),
    'approval.wait_seconds': (300, {}, False, False),
    'approval.plan_first': (False, {}, True, True),
    'notify.approval': (True, {}, False, False),
    'notify.run_finished': (True, {}, False, False),
    'notify.reply_finished': (False, {}, False, False),
    'notify.agent_message': (True, {}, False, False),
    'search.enabled': (False, {}, False, False),
    'search.message_text': (False, {}, False, False),
    'activity.record_commands': (True, {}, False, False),
    'activity.keep_days': (30, {}, False, False),
    'agent.max_output_tokens': (None, {}, True, True),
    'agent.result_share': (None, {}, True, True),
    'skills.list_share': (2, {}, True, True),
    'agent.max_result_tokens': (None, {}, True, True),
    'agent.assumed_context': (128000, {}, True, True),
    'agent.near_full_share': (80, {}, True, True),
    'agent.auto_output_share': (25, {}, True, True),
    'agent.auto_output_most': (32768, {}, True, True),
    'agent.autocompact': (True, {}, True, True),
    'chat.autocompact': (False, {}, True, True),
    'agent.summary_model': (None, {}, True, True),
    'agent.summary_kept_share': (50, {}, True, True),
    'agent.reading_factor': (2, {}, True, True),
    'agent.instructions_kib': (32, {}, True, True),
    'mcp_server.tools': ([], {}, False, False),
    'mcp_server.agents': ([], {}, False, False),
    'mcp_server.collections': ([], {}, False, False),
    'mcp_server.http': (False, {}, False, False),
    'mcp_server.http_port': (7750, {}, False, False),
    'mcp_client.start_seconds': (60, {}, False, False),
    'mcp_client.call_seconds': (300, {}, False, False),
    'mcp_client.idle_seconds': (600, {}, False, False),
    'mcp_client.max_tools': (40, {}, False, False),
    'agent.guarded_files': ([], {}, False, False),
    'skills.folders': ([], {}, False, False),
    'agent.command_seconds': (120, {}, False, False),
    'agent.command_seconds_max': (3600, {}, False, False),
    'agent.contain': (True, {}, False, False),
    'agent.hide_home': (True, {}, False, False),
    'agent.network_ports': ([22, 53, 80, 443], {}, False, False),
    'agent.system_prompt': (settings_registry.DEFAULT_AGENT_PROMPT, {}, False, False),
    'agent.own_instructions': ('', {}, False, False),
    'agent.planning_instructions': (settings_registry.DEFAULT_PLANNING, {}, False, True),
    'agent.delegating_instructions': (settings_registry.DEFAULT_DELEGATING, {}, False, True),
    'agent.later_task_instructions': (settings_registry.DEFAULT_LATER_TASK, {}, False, True),
    'agent.summary_instructions': (settings_registry.DEFAULT_SUMMARY, {}, False, True),
    'agent.memory': (True, {}, False, False),
}
# What an import of the settings file does with each setting's value (step 9, WP-228): sets it at once, or lets it wait
# for a window to confirm it. Written out key by key, so that a setting added or moved shows here.
IMPORTS = {
    'default_model': 'confirm', 'quick_ask.model': 'confirm', 'quick_ask.shortcut': 'confirm',
    'limits.max_tool_calls': 'confirm', 'limits.max_turns': 'confirm', 'limits.parallel_tool_calls': 'confirm',
    'limits.agents_at_once': 'confirm', 'limits.cost_budget': 'confirm', 'limits.max_minutes': 'confirm',
    'limits.chat_tool_rounds': 'confirm', 'limits.host_searches': 'confirm', 'limits.running_commands': 'confirm',
    'approval.paid': 'confirm', 'approval.read': 'confirm', 'approval.write': 'confirm',
    'approval.execute': 'confirm', 'approval.network': 'confirm', 'approval.host_search': 'confirm',
    'approval.project_plans': 'confirm',
    'approval.wait_seconds': 'confirm', 'approval.plan_first': 'confirm',
    'notify.approval': 'apply', 'notify.run_finished': 'apply', 'notify.reply_finished': 'apply',
    'notify.agent_message': 'apply',
    'search.enabled': 'confirm', 'search.message_text': 'confirm',
    'activity.record_commands': 'confirm', 'activity.keep_days': 'confirm',
    'skills.list_share': 'confirm',
    'agent.max_output_tokens': 'confirm', 'agent.result_share': 'confirm', 'agent.max_result_tokens': 'confirm',
    'agent.assumed_context': 'confirm', 'agent.near_full_share': 'confirm', 'agent.auto_output_share': 'confirm',
    'agent.auto_output_most': 'confirm', 'agent.autocompact': 'confirm', 'chat.autocompact': 'confirm',
    'agent.summary_model': 'confirm', 'agent.summary_kept_share': 'confirm', 'agent.reading_factor': 'confirm',
    'agent.instructions_kib': 'confirm',
    'mcp_server.tools': 'confirm', 'mcp_server.agents': 'confirm', 'mcp_server.collections': 'confirm',
    'mcp_server.http': 'confirm', 'mcp_server.http_port': 'confirm',
    'mcp_client.start_seconds': 'confirm', 'mcp_client.call_seconds': 'confirm',
    'mcp_client.idle_seconds': 'confirm', 'mcp_client.max_tools': 'confirm',
    'agent.guarded_files': 'confirm', 'agent.command_seconds': 'confirm', 'agent.command_seconds_max': 'confirm',
    'agent.contain': 'confirm', 'agent.hide_home': 'confirm', 'agent.network_ports': 'confirm',
    'agent.system_prompt': 'confirm', 'agent.own_instructions': 'confirm', 'agent.memory': 'confirm', 'skills.folders': 'confirm',
    'agent.planning_instructions': 'confirm', 'agent.delegating_instructions': 'confirm',
    'agent.later_task_instructions': 'confirm', 'agent.summary_instructions': 'confirm',
}
PAID = {'ollama': False, 'lmstudio': False, 'openai': False, 'inference_manager': False,
        'ollama_cloud': True, 'openrouter': True, 'vercel': True, 'openai_official': True,
        'anthropic': True, 'gemini': True, 'chatgpt': True}


def statements(sql):
    return [' '.join(part.split()) for part in sql.split(';') if part.strip()]


def created(statement):
    """The name of what a CREATE statement makes."""
    return re.match(r'CREATE (?:UNIQUE )?(?:TABLE|INDEX) (\w+)', statement)[1]


def schema(conn):
    return {row[0]: row[1] for row in conn.execute("SELECT name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'")}


def overrides(**values):
    return {'overrides': {key.replace('__', '.'): value for key, value in values.items()}}


class Fixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = str(Path(self.temp.name) / 'tureen.db')
        self.db = self.open()
        self.settings = self.db.settings
        self.changes = []
        self.settings.subscribe(self.changes.append)

    def open(self):
        db = DatabaseManager(self.path)
        self.addCleanup(db.close)
        return db

    def host(self, name='Local Ollama', provider='ollama', host_id=None):
        host_id = host_id or name.lower().replace(' ', '_')
        self.db.hosts.add_host(host_id, name, 'http://localhost:11434', False, provider)
        return host_id

    def version(self, path):
        with sqlite3.connect(path) as conn:
            return conn.execute('PRAGMA user_version').fetchone()[0]


class MigrationTests(Fixture):
    def version_16(self, names):
        """A database as version 16 stored it, with hosts of these names, in place of the one `setUp` made."""
        self.db.close()
        for path in Path(self.temp.name).glob('tureen.db*'):
            path.unlink()
        old = database_at(self.path, 16)
        with old._get_conn() as conn:
            for index, name in enumerate(names):
                old_host(conn, f'h{index}', name)
            conn.commit()
        old.close()
        self.assertEqual(self.version(self.path), 16)

    def test_a_new_database_has_the_tables_and_indexes_as_the_page_writes_them(self):
        self.assertEqual(self.version(self.path), SCHEMA_VERSION)
        with self.db._get_conn() as conn:
            stored = schema(conn)
            for statement in statements(PAGE_SQL) + statements(ARTIFACT_INDEXES):
                if statement.startswith('ALTER TABLE'):
                    continue
                with self.subTest(name=created(statement)):
                    self.assertEqual(' '.join(stored[created(statement)].split()), statement)
            columns = {row['name']: (row['type'], row['notnull'], row['dflt_value']) for row in conn.execute('PRAGMA table_info(hosts)')}
            self.assertEqual((columns['is_paid'], columns['short_name']), (('INTEGER', 0, None), ('TEXT', 0, None)))
            self.assertEqual(statements(PAGE_SQL).count('ALTER TABLE hosts ADD COLUMN is_paid INTEGER'), 1)
            self.assertEqual(statements(PAGE_SQL).count('ALTER TABLE hosts ADD COLUMN short_name TEXT'), 1)
            tables = {created(s) for s in statements(PAGE_SQL) if s.startswith('CREATE TABLE')}
            self.assertEqual(tables, {'settings', 'allowed_models', 'roles', 'approval_rules', 'agent_folders',
                                      'agent_folder_binds', 'mcp_servers', 'mcp_server_tools', 'model_settings'})

    def test_the_default_rows_are_written_once(self):
        def defaults(conn):
            return ([tuple(row) for row in conn.execute('SELECT profile, host_id, model, added_by FROM allowed_models ORDER BY profile')],
                    [tuple(row) for row in conn.execute('SELECT name, kind, host_id, model, is_builtin FROM roles ORDER BY name')])
        with self.db._get_conn() as conn:
            made = defaults(conn)
            self.assertEqual(conn.execute('SELECT count(*) FROM settings').fetchone()[0], 0)
        self.assertEqual(made, ([('agent', None, None, 'default'), ('cli', None, None, 'default'), ('tab', None, None, 'default')],
                                [('illustrator', 'image', None, None, 1), ('judge', 'decision', None, None, 1),
                                 ('orchestrator', 'chat', None, None, 1), ('planner', 'chat', None, None, 1),
                                 ('researcher', 'embedding', None, None, 1), ('writer', 'chat', None, None, 1)]))
        again = self.open()
        with again._get_conn() as conn:
            self.assertEqual(defaults(conn), made)

    def test_an_upgrade_from_version_16_names_every_host_and_writes_the_defaults(self):
        self.version_16(['Local Ollama', 'local  ollama', 'LM Studio (10.0.0.136)', '本地', '', 'Local-Ollama'])
        db = self.open()
        self.assertIn(f'.pre-v{SCHEMA_VERSION}-', db.backup_path)
        self.assertEqual(self.version(db.backup_path), 16)
        self.assertEqual(self.version(self.path), SCHEMA_VERSION)
        names = [db.settings.short_name(f'h{index}') for index in range(6)]
        self.assertEqual(names, ['local-ollama', 'local-ollama-2', 'lm-studio-10-0-0-136', 'host', 'host-2', 'local-ollama-3'])
        for name in names:
            self.assertTrue(SHORT_NAME.fullmatch(name))
        self.assertEqual(len(db.settings.allowed_models('tab')), 1)
        self.assertEqual(len(db.settings.roles()), 6)
        db.close()
        again = self.open()
        self.assertIsNone(again.backup_path)
        self.assertEqual([again.settings.short_name(f'h{index}') for index in range(6)], names)

    def test_a_second_start_changes_nothing(self):
        self.version_16(['First'])
        with self.open()._get_conn() as conn:
            before = schema(conn), [tuple(r) for r in conn.execute('SELECT * FROM allowed_models')]
        again = self.open()
        self.assertIsNone(again.backup_path)
        with again._get_conn() as conn:
            self.assertEqual((schema(conn), [tuple(r) for r in conn.execute('SELECT * FROM allowed_models')]), before)


class GuaranteeTests(Fixture):
    def refuses(self, conn, sql, *args):
        with self.assertRaises(sqlite3.IntegrityError, msg=sql):
            conn.execute(sql, args)

    def test_each_check_and_unique_index_refuses_what_it_should(self):
        host = self.host()
        self.host('Second')
        with self.db._get_conn() as conn:
            setting = "INSERT INTO settings VALUES ('k', ?, '1', ?, NULL, 1)"
            self.refuses(conn, setting, 'web', 'preferences')
            self.refuses(conn, setting, '', 'someone')
            conn.execute(setting, ('', 'command'))
            self.refuses(conn, setting, '', 'command')
            allowed = "INSERT INTO allowed_models(profile, host_id, model, added_by, added_at) VALUES (?, ?, ?, 'preferences', 1)"
            self.refuses(conn, allowed, '', None, None)
            self.refuses(conn, allowed, 'mcp', None, 'm')
            self.refuses(conn, allowed, 'tab', None, None)
            conn.execute(allowed, ('tab', host, 'm'))
            self.refuses(conn, allowed, 'tab', host, 'm')
            conn.execute(allowed, ('tab', host, None))
            self.refuses(conn, "INSERT INTO roles(name, kind, updated_at) VALUES ('r', 'video', 1)")
            conn.execute("INSERT INTO mcp_servers(id, name, transport, command, added_by, added_at, updated_at) "
                         "VALUES ('s', 'files', 'stdio', 'npx', 'preferences', 1, 1)")
            server = "INSERT INTO mcp_servers(id, name, transport, command, url, added_by, added_at, updated_at) VALUES (?, ?, ?, ?, ?, 'import', 1, 1)"
            self.refuses(conn, server, 't', 'web', 'http', 'npx', None)
            self.refuses(conn, server, 't', 'web', 'stdio', None, 'http://x')
            self.refuses(conn, server, 't', 'files', 'http', None, 'http://x')
            self.refuses(conn, server, 't', 'web', 'socket', None, 'http://x')
            self.refuses(conn, "INSERT INTO mcp_server_tools VALUES ('s', 'read', 1, 'always')")
            conn.execute("INSERT INTO mcp_server_tools VALUES ('s', 'read', 0, NULL)")
            rule = ("INSERT INTO approval_rules(kind, effect, profile, tool, host_id, model, server_id, prefix, added_by, added_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'approval', 1)")
            conn.execute(rule, ('tool', 'allow', '', 'read', host, 'm', None, None))
            self.refuses(conn, rule, 'tool', 'allow', '', 'read', host, 'm', None, None)
            conn.execute(rule, ('tool', 'allow', 'mcp', 'read', host, 'm', None, None))
            self.refuses(conn, rule, 'tool', 'allow', 'cli', 'read', host, 'm', None, None)
            self.refuses(conn, rule, 'tool', 'maybe', '', 'write', host, 'm', None, None)
            self.refuses(conn, rule, 'tool', 'allow', '', 'read', host, None, None, None)
            self.refuses(conn, rule, 'tool', 'allow', '', 'read', host, 'm', 's', None)
            conn.execute(rule, ('mcp_tool', 'deny', '', 'read', None, None, 's', None))
            self.refuses(conn, rule, 'mcp_tool', 'allow', '', 'read', host, None, 's', None)
            conn.execute(rule, ('command', 'allow', '', None, None, None, None, '["meson", "test"]'))
            self.refuses(conn, rule, 'command', 'allow', '', 'read', None, None, None, '["ls"]')
            self.refuses(conn, rule, 'shell', 'allow', '', None, None, None, None, '["ls"]')
            folder = "INSERT INTO agent_folders(path, trust, added_by, added_at) VALUES (?, ?, 'preferences', 1)"
            conn.execute(folder, ('/work', 'trusted'))
            self.refuses(conn, folder, '/work', 'ask')
            self.refuses(conn, folder, '/other', 'open')
            conn.execute("UPDATE hosts SET short_name='taken' WHERE id=?", (host,))
            self.refuses(conn, "UPDATE hosts SET short_name='taken' WHERE id='second'")
            conn.rollback()

    def test_deleting_a_host_or_a_server_removes_what_names_it(self):
        gone, kept = self.host('Gone'), self.host('Kept')
        with self.db._get_conn() as conn:
            for host in (gone, kept):
                conn.execute("INSERT INTO allowed_models(profile, host_id, model, added_by, added_at) VALUES ('tab', ?, NULL, 'preferences', 1)", (host,))
                conn.execute("INSERT INTO model_settings VALUES (?, 'm', 'edit_format', '\"block\"', 1)", (host,))
                conn.execute("INSERT INTO approval_rules(kind, tool, host_id, model, added_by, added_at) VALUES ('tool', 'read', ?, 'm', 'approval', 1)", (host,))
            conn.execute("UPDATE roles SET host_id=?, model='m' WHERE name='writer'", (gone,))
            conn.execute("UPDATE roles SET host_id=?, model='m' WHERE name='judge'", (kept,))
            conn.execute("INSERT INTO mcp_servers(id, name, transport, url, added_by, added_at, updated_at) VALUES ('s', 'web', 'http', 'http://x', 'import', 1, 1)")
            conn.execute("INSERT INTO mcp_server_tools VALUES ('s', 'fetch', 1, NULL)")
            conn.execute("INSERT INTO approval_rules(kind, tool, server_id, added_by, added_at) VALUES ('mcp_tool', 'fetch', 's', 'approval', 1)")
            conn.execute("INSERT INTO agent_folders(id, path, added_by, added_at) VALUES (1, '/work', 'preferences', 1)")
            conn.execute("INSERT INTO agent_folder_binds VALUES (1, '/home/me/.cargo')")
            conn.commit()
        self.db.hosts.delete_host(gone)
        with self.db._get_conn() as conn:
            for table in ('allowed_models', 'model_settings', 'approval_rules'):
                with self.subTest(table=table):
                    self.assertEqual([row[0] for row in conn.execute(f'SELECT DISTINCT host_id FROM {table} WHERE host_id IS NOT NULL')], [kept])
            self.assertEqual(tuple(conn.execute("SELECT host_id, model FROM roles WHERE name='writer'").fetchone()), (None, 'm'))
            self.assertEqual(tuple(conn.execute("SELECT host_id, model FROM roles WHERE name='judge'").fetchone()), (kept, 'm'))
            conn.execute("DELETE FROM mcp_servers WHERE id='s'")
            conn.execute('DELETE FROM agent_folders WHERE id=1')
            conn.commit()
            for table in ('mcp_server_tools', 'agent_folder_binds'):
                self.assertEqual(conn.execute(f'SELECT count(*) FROM {table}').fetchone()[0], 0)
            self.assertEqual(conn.execute("SELECT count(*) FROM approval_rules WHERE kind='mcp_tool'").fetchone()[0], 0)
            self.assertEqual(conn.execute("SELECT count(*) FROM approval_rules").fetchone()[0], 1)


class DescriptorTests(unittest.TestCase):
    def test_the_declared_keys_are_the_schemas_with_its_defaults_and_flags(self):
        registry = default_registry()
        self.assertEqual({d.key: (d.default, dict(d.profile_defaults), d.per_profile, d.session) for d in registry}, KEYS)
        policy = {d.key for d in registry if d.is_policy}
        self.assertEqual(policy, {'limits.max_tool_calls', 'limits.max_turns', 'limits.cost_budget',
                                  'limits.max_minutes', 'limits.chat_tool_rounds', 'limits.host_searches',
                                  'limits.running_commands', 'approval.paid',
                                  'approval.read', 'approval.write', 'approval.execute', 'approval.network',
                                  'approval.host_search', 'approval.project_plans', 'approval.plan_first'})
        self.assertEqual(registry.get('approval.write').choices, ('never', 'once_per_run', 'always'))
        self.assertEqual(registry.get('limits.parallel_tool_calls').maximum, 4)

    def test_every_declared_default_passes_its_own_validation(self):
        for descriptor in default_registry():
            with self.subTest(key=descriptor.key):
                self.assertEqual(validate(descriptor, descriptor.default), descriptor.default)
                for value in descriptor.profile_defaults.values():
                    validate(descriptor, value)

    def test_registering_a_key_twice_is_an_error(self):
        registry = Registry(settings_policy.DESCRIPTORS)
        with self.assertRaises(ValueError):
            registry.register(Descriptor('limits.max_turns', 'number', 3, imports='confirm'))
        with self.assertRaises(ValueError):
            Registry(settings_policy.DESCRIPTORS, settings_policy.DESCRIPTORS[:1])
        with self.assertRaises(UnknownSetting) as caught:
            registry.get('limits.nothing')
        self.assertEqual(caught.exception.key, 'limits.nothing')
        self.assertIn('limits.nothing', str(caught.exception))

    def test_a_declaration_that_cannot_hold_is_refused(self):
        with self.assertRaises(ValueError):
            Descriptor('a', 'slider', imports='confirm')
        with self.assertRaises(ValueError):
            Descriptor('a', 'switch', False, tighter='smaller', imports='confirm')
        with self.assertRaises(ValueError):
            Descriptor('a', 'choice', 'b', choices=('a', 'b'), tighter='on', imports='confirm')
        with self.assertRaises(ValueError):
            Descriptor('a', 'number', 1, tighter='on', imports='confirm')
        self.assertEqual(Descriptor('a', 'switch', False, tighter='on', imports='confirm').tighter, 'on')
        with self.assertRaises(ValueError):
            Descriptor('a', 'number', 1, {'mcp': 2}, imports='confirm')
        with self.assertRaises(ValueError):
            Descriptor('a', 'number', 1, {'web': 2}, per_profile=True, imports='confirm')
        with self.assertRaises(InvalidValue):
            Registry([Descriptor('a', 'number', -1, minimum=0, imports='confirm')])
        # Shown in Preferences only with a place there; labels for choices only on a choice.
        with self.assertRaisesRegex(ValueError, 'no group'):
            Descriptor('a', 'switch', False, shown=True, imports='confirm')
        with self.assertRaisesRegex(ValueError, 'labels for choices'):
            Descriptor('a', 'switch', False, choice_labels=lambda: ('On',), imports='confirm')
        # What an import does with its value is said by every setting, and is one of the two (WP-228).
        with self.assertRaises(TypeError):
            Descriptor('a', 'switch', False)
        with self.assertRaisesRegex(ValueError, 'neither apply nor confirm'):
            Descriptor('a', 'switch', False, imports='ask')
        self.assertEqual(Descriptor('a', 'switch', False, imports='apply').imports, 'apply')
        # A word for an empty value only on a setting that may be empty (WP-240); the reply's length has one, and what a
        # model reads of a tool's result, its share and its most (WP-278). The three limits that may be none say
        # Unlimited (WP-325).
        with self.assertRaisesRegex(ValueError, 'a word for an empty value'):
            Descriptor('a', 'number', 1, empty=lambda: 'Automatic', imports='confirm')
        automatic = ['agent.max_output_tokens', 'agent.result_share', 'agent.max_result_tokens']
        unlimited = ['limits.max_tool_calls', 'limits.max_turns', 'limits.chat_tool_rounds']
        self.assertEqual({d.key for d in default_registry() if d.empty is not None}, {*automatic, *unlimited,
                                                                                          'agent.summary_model'})
        self.assertEqual(default_registry().get('agent.summary_model').empty(), 'The session’s own')  # WP-340
        for key in unlimited:
            self.assertEqual(default_registry().get(key).empty(), 'Unlimited')
        for key in automatic:
            self.assertEqual(default_registry().get(key).empty(), 'Automatic')

    def test_every_setting_says_what_an_import_does_with_it(self):
        # Kept by hand, key by key (WP-228): a setting added, or moved from one to the other, is seen here. `apply`
        # only what widens nothing a model or a program may do.
        self.assertEqual({descriptor.key: descriptor.imports for descriptor in default_registry()}, IMPORTS)
        self.assertEqual(blocks.FORMAT.imports, 'confirm')

    def test_no_declared_setting_is_shown_in_preferences_until_something_reads_it(self):
        # What the policy reads is shown (WP-72), the turns and the budget among it (WP-105), and the agent's output
        # cap beside the limits (WP-106), the notifications' switches (WP-109), the agent's commands and folders (WP-183),
        # the desktop search's switches (WP-203), how many sub-agents work at once (WP-262), a run's time limit (WP-263);
        # default_model has no reader yet. A declared setting is not shown by default.
        self.assertEqual([d.key for d in default_registry() if d.shown],
                         ['limits.max_tool_calls', 'limits.max_turns', 'limits.parallel_tool_calls',
                          'limits.agents_at_once', 'limits.cost_budget', 'limits.max_minutes',
                          'limits.chat_tool_rounds', 'limits.host_searches', 'limits.running_commands',
                          'approval.paid', 'approval.read', 'approval.write', 'approval.execute', 'approval.network',
                          'approval.host_search', 'approval.project_plans', 'approval.wait_seconds', 'approval.plan_first', 'notify.approval', 'notify.run_finished',
                          'notify.reply_finished', 'notify.agent_message', 'search.enabled', 'search.message_text',
                          'activity.record_commands', 'activity.keep_days',
                          'agent.max_output_tokens', 'agent.result_share', 'agent.max_result_tokens',
                          'agent.assumed_context', 'agent.near_full_share', 'agent.auto_output_share',
                          'agent.auto_output_most', 'agent.autocompact', 'chat.autocompact', 'agent.summary_model',
                          'agent.summary_kept_share', 'agent.reading_factor',
                          'agent.instructions_kib', 'skills.list_share', 'agent.contain', 'agent.hide_home', 'agent.network_ports',
                          'agent.guarded_files',
                          'agent.command_seconds', 'agent.command_seconds_max', 'agent.memory'])
        self.assertFalse(Descriptor('a', 'switch', False, group=Group('g', GENERAL), imports='confirm').shown)

    def test_each_type_is_validated(self):
        def entry(agent, **fields):
            return {'agent': agent, 'folder': '/x', 'folders': [], 'allowed': allowed(), **fields}

        def allowed(**fields):
            return {'tools': ['read', 'write'], 'runs': ['h/m'], 'models': ['*'], 'skills': [], 'recipes': [],
                    'subagents': False, **fields}
        cases = [
            (Descriptor('switch', 'switch', False, imports='confirm'), ([True, False], [1, 0, 'on', None])),
            (Descriptor('count', 'number', 2, integer=True, minimum=1, maximum=4, imports='confirm'), ([1, 4], [0, 5, 2.5, True, '3', None])),
            (Descriptor('amount', 'number', None, minimum=0, nullable=True, imports='confirm'), ([0, 2.5, None, 10**6], [-0.01, float('nan'), float('inf'), False])),
            (Descriptor('text', 'text', '', imports='confirm'), (['', 'words'], [3, None, ['a']])),
            (Descriptor('bounded', 'text', '', most=8, imports='confirm'), (
                ['', 'a\n\tb\r\nc', 'ü' * 4, '\u2600\ufe0f'],
                [3, None, 'x' * 9, 'ü' * 5, 'a\x1b[1m', 'a\rb', 'a\u200bb', 'a\u202eb', '\ufeffa', '\ud800'])),
            (Descriptor('choice', 'choice', 'b', choices=('a', 'b'), imports='confirm'), (['a', 'b'], ['c', None, 0])),
            (Descriptor('target', 'model', None, nullable=True, imports='confirm'), (
                [None, {'hostId': 'h', 'model': 'm'}],
                [{'hostId': 'h'}, {'hostId': 'h', 'model': ''}, {'hostId': 'h', 'model': 'm', 'extra': 1}, 'h/m', {'hostId': 1, 'model': 'm'}])),
            (Descriptor('off', 'names', [], imports='confirm'), ([[], ['a'], ['a', 'b']], [None, 'a', ['a', 'a'], [''], [1], ('a',), {'a': 1}])),
            (Descriptor('few', 'names', [], most=2, imports='confirm'), ([[], ['a', 'b']], [['a', 'a'], ['a', 'b', 'c']])),
            (Descriptor('ports', 'numbers', [], integer=True, minimum=1, maximum=9, most=2, imports='confirm'),
             ([[], [1], [9, 1]], [None, 1, [0], [10], [1, 1], [1, 2, 3], ['1'], [1.0], [True], (1,)])),
            (Descriptor('agents', 'agents', [], most=2, imports='confirm'), (
                [[], [entry('a')], [entry('a'), entry('b', folders=['/x', '/y'])],
                 [entry('a', allowed=allowed(tools=[f'{number:03}' + 'x' * 197 for number in range(512)]))]],
                [None, 'a', {}, ['a'], [entry('a'), entry('a')], [entry('a'), entry('b'), entry('c')], [entry('')],
                 [entry('a', folder='x')], [entry('a', folder='/x\0')], [entry('a', folders='/x')],
                 [entry('a', folders=['x'])], [entry('a', folders=['/x', '/x'])], [entry('a', allowed=None)],
                 [{**{key: value for key, value in entry('a').items() if key != 'allowed'}, 'updatedAt': 'x'}],
                 [entry('a', updatedAt='x')], [entry('a', allowed=allowed(more=[]))], [entry('a', allowed={})],
                 [entry('a', allowed={key: value for key, value in allowed().items() if key != 'runs'})],
                 [entry('a', allowed=allowed(runs=['h/n', 'h/m']))],
                 [entry('a', allowed=allowed(subagents=None))], [entry('a', allowed=allowed(tools='read'))],
                 [entry('a', allowed=allowed(tools=['write', 'read']))], [entry('a', allowed=allowed(models=['m', 'm']))],
                 [entry('a', allowed=allowed(skills=['']))], [entry('a', allowed=allowed(recipes=[1]))],
                 [entry('a', allowed=allowed(tools=['x' * 201]))],
                 [entry('a', allowed=allowed(tools=[f'{number:03}' for number in range(513)]))],
                 [entry('a', folders=[f'/{number}' for number in range(17)])], [entry('a', extra=1)]])),
        ]
        for descriptor, (good, bad) in cases:
            for value in good:
                with self.subTest(key=descriptor.key, value=value):
                    self.assertEqual(validate(descriptor, value), value)
            for value in bad:
                with self.subTest(key=descriptor.key, value=value):
                    with self.assertRaises(InvalidValue) as caught:
                        validate(descriptor, value, 'session')
                    self.assertEqual((caught.exception.key, caught.exception.layer), (descriptor.key, 'session'))
                    self.assertIn(descriptor.key, str(caught.exception))

    def test_tighter_follows_each_direction(self):
        registry = default_registry()
        limit, budget = registry.get('limits.max_tool_calls'), registry.get('limits.cost_budget')
        minutes = registry.get('limits.max_minutes')
        self.assertTrue(minutes.looser(None, 5))
        self.assertTrue(minutes.looser(6, 5))
        self.assertFalse(minutes.looser(5, None))
        self.assertTrue(limit.looser(None, 20))
        self.assertFalse(limit.looser(0, None))
        self.assertTrue(limit.looser(21, 20))
        self.assertFalse(limit.looser(20, 20))
        self.assertFalse(limit.looser(5, 20))
        self.assertTrue(budget.looser(None, 5))
        self.assertFalse(budget.looser(5, None))
        self.assertFalse(budget.looser(None, None))
        ask = registry.get('approval.write')
        self.assertTrue(ask.looser('never', 'once_per_run'))
        self.assertFalse(ask.looser('always', 'once_per_run'))
        self.assertFalse(registry.get('limits.parallel_tool_calls').looser(4, 1))
        # A switch that may be switched on and not off (WP-285): off is looser than on.
        plan_first = registry.get('approval.plan_first')
        self.assertTrue(plan_first.looser(False, True))
        self.assertFalse(plan_first.looser(True, False))
        self.assertFalse(plan_first.looser(True, True))
        self.assertFalse(plan_first.looser(False, False))

    def test_labels_and_help_are_translated_when_asked(self):
        asked = []

        def marked(text):
            asked.append(text)
            return '«' + text + '»'
        with patch.object(settings_policy, '_', marked), patch.object(settings_registry, '_', marked):
            for descriptor in default_registry():
                with self.subTest(key=descriptor.key):
                    for text in (descriptor.label(), descriptor.help()):
                        self.assertTrue(text.startswith('«') and len(text) > 2, text)
        self.assertEqual(len(asked), 2 * len(KEYS))

    @unittest.skipUnless(shutil.which('msgfmt'), 'Translation checks require GNU gettext tools')
    def test_every_label_and_help_has_a_translation_in_each_catalogue(self):
        languages = [line for line in (ROOT / 'po/LINGUAS').read_text().splitlines() if line and not line.startswith('#')]
        texts = [text for d in default_registry() for text in (d.label(), d.help())]
        with tempfile.TemporaryDirectory() as folder:
            for language in languages:
                output = Path(folder) / f'{language}.mo'
                subprocess.run(['msgfmt', '-o', str(output), str(ROOT / f'po/{language}.po')], check=True, capture_output=True)
                with output.open('rb') as stream:
                    catalog = gettext.GNUTranslations(stream)
                for text in texts:
                    with self.subTest(language=language, text=text):
                        self.assertNotEqual(catalog.gettext(text), text)


class SingleValueTests(Fixture):
    def test_a_stored_value_of_a_key_no_longer_registered_is_ignored(self):
        # `approval.remember`, removed in step 4, may still be stored: nothing reads it, and nothing fails on it.
        with self.db._get_conn() as conn:
            conn.execute("INSERT INTO settings(key, profile, value, set_by, updated_at) VALUES "
                         "('approval.remember', '', '\"run\"', 'preferences', 1.0)")
            conn.commit()
        self.assertNotIn('approval.remember', self.settings.resolve_all('tab'))
        self.assertEqual(self.settings.resolve('approval.paid', 'cli').value, 'always')
        self.settings.set('limits.max_turns', 10)
        self.assertEqual(self.settings.resolve_all('cli')['limits.max_turns']['value'], 10)
        # `settings/clear` still removes it, once.
        self.assertTrue(self.settings.clear('approval.remember'))
        self.assertEqual([row['key'] for row in self.settings.rows('approval.remember')], [])
        self.assertFalse(self.settings.clear('approval.remember'))

    def test_set_validates_and_records_how_it_was_set(self):
        self.assertTrue(self.settings.set('limits.max_turns', 10, set_by='command', set_ref='run-1', at=5.0))
        self.assertEqual(self.settings.rows(), [dict(key='limits.max_turns', profile='', value=10, set_by='command',
                                                     set_ref='run-1', updated_at=5.0)])
        with self.assertRaises(UnknownSetting):
            self.settings.set('limits.unknown', 1)
        with self.assertRaises(InvalidValue):
            self.settings.set('limits.max_turns', 0)
        with self.assertRaises(NotPerProfile) as caught:
            self.settings.set('approval.wait_seconds', 60, profile='tab')
        self.assertEqual(caught.exception.key, 'approval.wait_seconds')
        with self.assertRaises(NotPerProfile):
            self.settings.set('default_model', 'qwen3', profile='cli')
        with self.assertRaises(ValueError):
            self.settings.set('limits.max_turns', 4, profile='web')
        with self.assertRaises(ValueError):
            self.settings.set('limits.max_turns', 4, set_by='someone')
        self.assertEqual(len(self.settings.rows()), 1)
        self.assertTrue(self.settings.set('default_model', 'qwen3:4b'))
        self.assertTrue(self.settings.set('limits.max_turns', 3, profile='agent'))
        self.assertEqual([(r['key'], r['profile'], r['value']) for r in self.settings.rows()],
                         [('default_model', '', 'qwen3:4b'), ('limits.max_turns', '', 10), ('limits.max_turns', 'agent', 3)])
        self.assertTrue(self.settings.clear('limits.max_turns', 'agent'))
        self.assertFalse(self.settings.clear('limits.max_turns', 'agent'))

    def test_each_layer_can_supply_the_value_and_clearing_falls_to_the_one_below(self):
        resolve = self.settings.resolve
        self.assertEqual(resolve('limits.max_tool_calls', 'tab'), Resolved(None, 'default'))
        self.assertEqual(resolve('limits.max_tool_calls', 'mcp'), Resolved(50, 'profile_default'))
        self.settings.set('limits.max_tool_calls', 30)
        self.assertEqual(resolve('limits.max_tool_calls', 'mcp'), Resolved(30, 'global'))
        self.settings.set('limits.max_tool_calls', 40, profile='mcp')
        self.assertEqual(resolve('limits.max_tool_calls', 'mcp'), Resolved(40, 'profile'))
        self.assertEqual(resolve('limits.max_tool_calls', 'tab'), Resolved(30, 'global'))
        session = overrides(limits__max_tool_calls=60)
        self.assertEqual(resolve('limits.max_tool_calls', 'mcp', session=session), Resolved(60, 'session'))
        recipe = overrides(limits__max_tool_calls=25)
        self.assertEqual(resolve('limits.max_tool_calls', 'mcp', session, recipe), Resolved(25, 'recipe'))
        request = overrides(limits__max_tool_calls=24)
        self.assertEqual(resolve('limits.max_tool_calls', 'mcp', session, recipe, request), Resolved(24, 'request'))
        self.settings.clear('limits.max_tool_calls', 'mcp')
        self.assertEqual(resolve('limits.max_tool_calls', 'mcp'), Resolved(30, 'global'))
        self.settings.clear('limits.max_tool_calls')
        self.assertEqual(resolve('limits.max_tool_calls', 'mcp'), Resolved(50, 'profile_default'))
        self.assertEqual(resolve('limits.max_tool_calls', 'cli'), Resolved(100, 'profile_default'))
        self.assertEqual(LAYERS, ('default', 'profile_default', 'global', 'profile', 'session', 'recipe', 'request'))

    def test_preferences_reads_the_layers_up_to_the_value_for_every_profile(self):
        resolve = self.settings.resolve_global
        self.assertEqual(resolve('limits.max_tool_calls', 'tab'), Resolved(None, 'default'))
        self.assertEqual(resolve('limits.max_tool_calls', 'mcp'), Resolved(50, 'profile_default'))
        self.settings.set('limits.max_tool_calls', 40, profile='tab')
        self.assertEqual(resolve('limits.max_tool_calls', 'tab'), Resolved(None, 'default'))
        self.settings.set('limits.max_tool_calls', 30)
        self.assertEqual(resolve('limits.max_tool_calls', 'tab'), Resolved(30, 'global'))
        self.assertEqual(resolve('limits.max_tool_calls', 'mcp'), Resolved(30, 'global'))
        self.assertEqual(self.settings.resolve('limits.max_tool_calls', 'tab'), Resolved(40, 'profile'))
        self.settings.set('limits.cost_budget', None)
        self.assertEqual(resolve('limits.cost_budget', 'tab'), Resolved(None, 'global'))
        with self.assertRaises(ValueError):
            resolve('limits.max_tool_calls', '')

    def test_a_key_without_a_value_per_profile_ignores_the_profile_layers(self):
        self.settings.set('approval.wait_seconds', 120)
        self.assertEqual(self.settings.resolve('approval.wait_seconds', 'mcp'), Resolved(120, 'global'))
        with self.settings.connections.connection() as conn:
            conn.execute("INSERT INTO settings VALUES ('approval.wait_seconds', 'mcp', '5', 'import', NULL, 1)")
            conn.execute("INSERT INTO settings VALUES ('limits.max_turns', '', '\"many\"', 'import', NULL, 1)")
            conn.commit()
        self.assertEqual(self.settings.resolve('approval.wait_seconds', 'mcp'), Resolved(120, 'global'))
        # A stored value its descriptor refuses is passed over.
        self.assertEqual(self.settings.resolve('limits.max_turns', 'cli'), Resolved(50, 'profile_default'))

    def test_a_setting_that_is_not_policy_is_replaced_by_the_nearest_layer(self):
        self.settings.set('limits.parallel_tool_calls', 1)
        self.assertEqual(self.settings.resolve('limits.parallel_tool_calls', 'tab', None, overrides(limits__parallel_tool_calls=4)),
                         Resolved(4, 'recipe'))
        self.assertEqual(self.settings.resolve('limits.parallel_tool_calls', 'tab', None, None, overrides(limits__parallel_tool_calls=3)),
                         Resolved(3, 'request'))

    def test_resolving_everything_gives_one_record_with_each_values_layer(self):
        self.settings.set('approval.write', 'always', profile='cli')
        session = overrides(limits__max_turns=6)
        found = self.settings.resolve_all('cli', session=session, request=overrides(limits__max_turns=4), yes={'paid'})
        self.assertEqual(set(found), set(KEYS))
        self.assertEqual(json.loads(json.dumps(found)), found)
        self.assertEqual(found['approval.write'], {'value': 'always', 'layer': 'profile'})
        self.assertEqual(found['limits.max_turns'], {'value': 4, 'layer': 'request'})
        self.assertEqual(found['approval.paid'], {'value': 'never', 'layer': 'request'})
        self.assertEqual(found['limits.cost_budget'], {'value': None, 'layer': 'default'})
        for key, entry in found.items():
            self.assertEqual(self.settings.resolve(key, 'cli', session=session, request=overrides(limits__max_turns=4), yes={'paid'}),
                             Resolved(entry['value'], entry['layer']))


class RuleTests(Fixture):
    def test_rule_1_refuses_a_key_only_the_global_layers_may_set(self):
        for layer, key, value in (('session', 'approval.wait_seconds', 9), ('recipe', 'default_model', 'm'),
                                  ('request', 'approval.wait_seconds', 10)):
            given = {layer: {'overrides': {key: value}}}
            for resolve in (lambda: self.settings.resolve(key, 'tab', **given), lambda: self.settings.resolve_all('tab', **given),
                            lambda: self.settings.resolve('limits.max_turns', 'tab', **given)):
                with self.subTest(layer=layer):
                    with self.assertRaises(NotOverridable) as caught:
                        resolve()
                    self.assertEqual((caught.exception.key, caught.exception.layer), (key, layer))
                    self.assertIn(key, str(caught.exception))
        with self.assertRaises(UnknownSetting):
            self.settings.resolve('limits.max_turns', 'tab', session=overrides(limits__forever=1))

    def test_rule_2_refuses_a_looser_recipe_or_request_and_takes_a_tighter_one(self):
        resolve = self.settings.resolve
        self.settings.set('limits.cost_budget', 5.0)
        self.settings.set('approval.write', 'once_per_run')
        self.settings.set('limits.max_minutes', 30)
        refused = [
            ('limits.max_tool_calls', 101, None), ('limits.max_turns', 51, None), ('limits.cost_budget', 5.5, None),
            ('limits.cost_budget', None, None), ('approval.write', 'never', None), ('approval.paid', 'once_per_run', None),
            ('limits.max_tool_calls', 15, 10), ('limits.max_minutes', 31, None), ('limits.max_minutes', None, None),
        ]
        for key, value, recipe_value in refused:
            for layer in ('recipe', 'request'):
                if recipe_value is not None and layer == 'recipe':
                    continue
                recipe = overrides(**{key.replace('.', '__'): recipe_value}) if recipe_value is not None else None
                given = overrides(**{key.replace('.', '__'): value})
                with self.subTest(key=key, value=value, layer=layer):
                    with self.assertRaises(LooserValue) as caught:
                        resolve(key, 'cli', recipe=given if layer == 'recipe' else recipe,
                                request=given if layer == 'request' else None)
                    self.assertEqual((caught.exception.key, caught.exception.layer), (key, layer))
                    self.assertIn(key, str(caught.exception))
        accepted = [('limits.max_tool_calls', 100), ('limits.max_tool_calls', 0), ('limits.max_turns', 2),
                    ('limits.cost_budget', 5.0), ('limits.cost_budget', 0), ('approval.write', 'once_per_run'),
                    ('approval.write', 'always'), ('approval.read', 'once_per_run'), ('limits.max_minutes', 30),
                    ('limits.max_minutes', 1)]
        for key, value in accepted:
            for layer in ('recipe', 'request'):
                with self.subTest(key=key, value=value, layer=layer):
                    self.assertEqual(resolve(key, 'cli', **{layer: overrides(**{key.replace('.', '__'): value})}), Resolved(value, layer))
        self.settings.clear('limits.cost_budget')
        self.assertEqual(resolve('limits.cost_budget', 'cli', recipe=overrides(limits__cost_budget=100)), Resolved(100, 'recipe'))

    def test_plan_first_may_be_switched_on_above_the_session_and_not_off(self):
        # WP-285: a recipe's layer and a request may switch it on, and not off; a person's session sets it either way.
        resolve = self.settings.resolve
        on, off = overrides(approval__plan_first=True), overrides(approval__plan_first=False)
        for layer in ('recipe', 'request'):
            with self.subTest(layer=layer):
                self.assertEqual(resolve('approval.plan_first', 'agent', **{layer: on}), Resolved(True, layer))
                self.assertEqual(resolve('approval.plan_first', 'agent', **{layer: off}), Resolved(False, layer))
                with self.assertRaises(LooserValue) as caught:
                    resolve('approval.plan_first', 'agent', on, **{layer: off})
                self.assertEqual((caught.exception.key, caught.exception.layer), ('approval.plan_first', layer))
        self.assertEqual(resolve('approval.plan_first', 'agent', on), Resolved(True, 'session'))
        self.settings.set('approval.plan_first', True, profile='agent')
        self.assertEqual(resolve('approval.plan_first', 'agent', off), Resolved(False, 'session'))
        with self.assertRaises(LooserValue):
            resolve('approval.plan_first', 'agent', recipe=off)
        with self.assertRaises(LooserValue):
            self.settings.check_recipe(off, 'agent')
        self.assertEqual(self.settings.check_recipe(on, 'agent'), on)

    def test_the_session_may_loosen_and_what_is_above_it_is_held_to_the_session(self):
        session = overrides(limits__max_tool_calls=200, approval__execute='never')
        self.assertEqual(self.settings.resolve('approval.execute', 'tab', session), Resolved('never', 'session'))
        self.assertEqual(self.settings.resolve('limits.max_tool_calls', 'tab', session, overrides(limits__max_tool_calls=50)),
                         Resolved(50, 'recipe'))
        with self.assertRaises(LooserValue):
            self.settings.resolve('limits.max_tool_calls', 'tab', session, overrides(limits__max_tool_calls=50),
                                  overrides(limits__max_tool_calls=60))

    def test_yes_stops_the_asking_for_four_classes_and_no_more(self):
        for name in ('paid', 'read', 'write', 'network'):
            with self.subTest(name=name):
                self.assertEqual(self.settings.resolve(f'approval.{name}', 'cli', yes={name}), Resolved('never', 'request'))
                self.assertEqual(self.settings.resolve(f'approval.{name}', 'cli', request=overrides(**{f'approval__{name}': 'always'}),
                                                       yes={name}), Resolved('never', 'request'))
        self.assertEqual(self.settings.resolve('approval.write', 'cli', yes={'paid'}), Resolved('once_per_run', 'profile_default'))
        with self.assertRaises(SkipRefused) as caught:
            self.settings.resolve('approval.write', 'cli', yes={'write', 'execute'})
        self.assertEqual(caught.exception.key, 'approval.execute')
        for profile in ('mcp',):
            with self.assertRaises(SkipRefused):
                self.settings.resolve('approval.paid', profile, yes={'paid'})
            with self.assertRaises(SkipRefused):
                self.settings.resolve_all(profile, yes={'read'})
        # Without `yes`, a request asking less is refused like any other.
        with self.assertRaises(LooserValue):
            self.settings.resolve('approval.paid', 'cli', request=overrides(approval__paid='never'))

    def test_a_recipe_is_checked_when_it_is_loaded(self):
        self.settings.set('limits.max_turns', 6)
        good = {'overrides': {'limits.max_turns': 4}, 'allowedModels': [{'hostId': 'h', 'model': None}], 'roles': {'writer': None}}
        self.assertIs(self.settings.check_recipe(good, 'tab'), good)
        with self.assertRaises(LooserValue) as caught:
            self.settings.check_recipe(overrides(limits__max_turns=8), 'tab')
        self.assertEqual((caught.exception.key, caught.exception.layer), ('limits.max_turns', 'recipe'))
        loaded = self.settings.check_recipe(overrides(limits__max_turns=8), 'tab', session=overrides(limits__max_turns=9))
        self.assertEqual(loaded, overrides(limits__max_turns=8))
        with self.assertRaises(MalformedSettings):
            self.settings.check_recipe({'request': {}}, 'tab')


class SessionSettingsTests(Fixture):
    EXAMPLE = {
        'request': {'kind': 'chat', 'target': {'hostId': 'a41d', 'model': 'qwen3.5:0.8b'}, 'system': 'Answer briefly.',
                    'thinking': True, 'options': {'temperature': 0.2}, 'knowledge': ['c7']},
        'overrides': {'limits.max_tool_calls': 40, 'approval.write': 'always'},
        'allowedModels': [{'hostId': 'a41d', 'model': None}],
        'roles': {'writer': {'hostId': 'a41d', 'model': 'qwen3.5:0.8b'}},
    }

    def test_the_shape_of_the_layering_rule_is_accepted(self):
        for values in (self.EXAMPLE, {}, {'request': 'anything at all'}, {'allowedModels': []},
                       {'allowedModels': [{'hostId': None, 'model': None}]}, {'roles': {'mine': None}},
                       {'agent': {'id': 'a1', 'name': 'Reviewer', 'updatedAt': '2026-12-20T10:00:00.000Z'}}):
            with self.subTest(values=values):
                self.assertIs(self.settings.check_session(values), values)

    def test_malformed_settings_are_refused(self):
        refused = {
            'not an object': (['overrides'], MalformedSettings),
            'an unknown part': ({'target': 'm'}, MalformedSettings),
            'overrides not an object': ({'overrides': [['limits.max_turns', 3]]}, MalformedSettings),
            'an unknown key': ({'overrides': {'limits.forever': 3}}, UnknownSetting),
            'a key a session may not set': ({'overrides': {'approval.wait_seconds': 9}}, NotOverridable),
            'a value its descriptor refuses': ({'overrides': {'limits.max_tool_calls': -1}}, InvalidValue),
            'allowed models not a list': ({'allowedModels': {'hostId': 'h', 'model': None}}, MalformedSettings),
            'an entry missing its model': ({'allowedModels': [{'hostId': 'h'}]}, MalformedSettings),
            'a model with no host': ({'allowedModels': [{'hostId': None, 'model': 'm'}]}, MalformedSettings),
            'an entry with more': ({'allowedModels': [{'hostId': 'h', 'model': 'm', 'why': 'x'}]}, MalformedSettings),
            'roles not an object': ({'roles': ['writer']}, MalformedSettings),
            'a binding with no model': ({'roles': {'writer': {'hostId': 'h'}}}, MalformedSettings),
            'a binding with an empty host': ({'roles': {'writer': {'hostId': '', 'model': 'm'}}}, MalformedSettings),
            # The saved agent a session was taken from (WP-271): its id, name and `updatedAt`, each text.
            'an agent not an object': ({'agent': 'Reviewer'}, MalformedSettings),
            'an agent missing its time': ({'agent': {'id': 'a1', 'name': 'Reviewer'}}, MalformedSettings),
            'an agent with more': ({'agent': {'id': 'a1', 'name': 'R', 'updatedAt': 't', 'document': {}}},
                                   MalformedSettings),
            'an agent with an empty name': ({'agent': {'id': 'a1', 'name': '', 'updatedAt': 't'}}, MalformedSettings),
            'an agent whose id is a number': ({'agent': {'id': 1, 'name': 'R', 'updatedAt': 't'}}, MalformedSettings),
        }
        for name, (values, error) in refused.items():
            with self.subTest(name):
                with self.assertRaises(error) as caught:
                    self.settings.check_session(values)
                self.assertEqual(caught.exception.layer, 'session')
                self.assertIsInstance(caught.exception, SettingRefused)

    def test_a_session_is_made_and_changed_only_with_good_settings(self):
        runs = self.db.runs
        with self.assertRaises(NotOverridable):
            runs.create_session('bad', 'chat', 'Refused', settings={'overrides': {'default_model': 'm'}})
        self.assertIsNone(runs.get_session('bad'))
        runs.create_session('good', 'chat', 'Kept', settings=self.EXAMPLE, at=1.0)
        self.assertEqual(runs.get_session('good')['settings'], self.EXAMPLE)
        with self.assertRaises(MalformedSettings):
            runs.set_session_settings('good', {'target': 'm'})
        self.assertEqual(runs.get_session('good')['settings'], self.EXAMPLE)
        self.assertTrue(runs.set_session_settings('good', overrides(limits__max_turns=3)))
        self.assertEqual(runs.get_session('good'), dict(id='good', kind='chat', title='Kept', is_pinned=0, origin='window',
                                                        settings={'overrides': {'limits.max_turns': 3}}, created_at=1.0, updated_at=1.0,
                                                        plan_approval=None, project_id=None, seen_at=None, plan_id=None, plan_sent='automatic',
                                                        plan_purpose='plan', plan_task=None, plan_may_change=0))
        self.assertFalse(runs.set_session_settings('missing', {}))


class AllowedModelTests(Fixture):
    def setUp(self):
        super().setUp()
        self.a, self.b = self.host('Alpha'), self.host('Beta')

    def test_the_defaults_allow_any_configured_host_except_to_mcp(self):
        for profile in ('tab', 'cli', 'agent'):
            self.assertTrue(self.settings.is_allowed(profile, self.a, 'm'))
        self.assertEqual(self.settings.allowed_models('mcp'), [])
        self.assertFalse(self.settings.is_allowed('mcp', self.a, 'm'))
        self.assertFalse(self.settings.is_allowed('tab', 'no-such-host', 'm'))

    def test_no_rows_means_nothing_and_each_kind_of_row_allows_its_own(self):
        self.assertTrue(self.settings.remove_allowed_model('tab'))
        self.assertFalse(self.settings.remove_allowed_model('tab'))
        self.assertFalse(self.settings.is_allowed('tab', self.a, 'm'))
        self.assertTrue(self.settings.add_allowed_model('tab', self.a, added_by='command', added_ref='r'))
        self.assertFalse(self.settings.add_allowed_model('tab', self.a))
        self.assertTrue(self.settings.add_allowed_model('tab', self.b, 'small'))
        self.assertTrue(self.settings.is_allowed('tab', self.a, 'anything'))
        self.assertTrue(self.settings.is_allowed('tab', self.b, 'small'))
        self.assertFalse(self.settings.is_allowed('tab', self.b, 'large'))
        self.assertEqual([(r['host_id'], r['model'], r['added_by']) for r in self.settings.allowed_models('tab')],
                         [(self.a, None, 'command'), (self.b, 'small', 'preferences')])
        with self.assertRaises(ValueError):
            self.settings.add_allowed_model('tab', None, 'small')
        with self.assertRaises(ValueError):
            self.settings.add_allowed_model('', self.a)
        with self.assertRaises(KeyError):
            self.settings.add_allowed_model('tab', 'no-such-host')
        self.db.hosts.delete_host(self.b)
        self.assertEqual([r['host_id'] for r in self.settings.allowed_models('tab')], [self.a])

    def test_the_session_and_the_recipe_only_narrow(self):
        self.settings.remove_allowed_model('tab')
        self.settings.add_allowed_model('tab', self.a)
        session = {'allowedModels': [{'hostId': self.a, 'model': 'x'}, {'hostId': self.a, 'model': 'y'}]}
        recipe = {'allowedModels': [{'hostId': self.a, 'model': 'y'}, {'hostId': self.b, 'model': None}]}
        allowed = self.settings.is_allowed
        self.assertTrue(allowed('tab', self.a, 'x', session))
        self.assertFalse(allowed('tab', self.a, 'z', session))
        self.assertFalse(allowed('tab', self.a, 'x', session, recipe))
        self.assertTrue(allowed('tab', self.a, 'y', session, recipe))
        self.assertFalse(allowed('tab', self.b, 'y', session, recipe))
        self.assertFalse(allowed('tab', self.b, 'y', {'allowedModels': [{'hostId': None, 'model': None}]}))
        self.assertTrue(allowed('tab', self.a, 'y', {'allowedModels': [{'hostId': None, 'model': None}]}))
        self.assertFalse(allowed('tab', self.a, 'y', {'allowedModels': []}))
        self.assertTrue(allowed('tab', self.a, 'y', {'overrides': {}}))

    def test_what_applies_is_the_intersection_in_the_profile_s_order_on_hosts_that_exist(self):
        settings = self.settings
        settings.remove_allowed_model('tab')
        settings.add_allowed_model('tab', self.a)
        settings.add_allowed_model('tab', self.b, 'small')
        self.assertEqual(settings.allowed('tab'), [(self.a, None), (self.b, 'small')])
        session = {'allowedModels': [{'hostId': self.a, 'model': 'x'}, {'hostId': self.b, 'model': None},
                                     {'hostId': self.a, 'model': None}]}
        # A narrower entry another covers is left out: the host's every model covers one of its models.
        self.assertEqual(settings.allowed('tab', session), [(self.a, None), (self.b, 'small')])
        session = {'allowedModels': [{'hostId': self.a, 'model': 'x'}, {'hostId': self.b, 'model': 'large'}]}
        self.assertEqual(settings.allowed('tab', session), [(self.a, 'x')])
        self.assertEqual(settings.allowed('tab', session, request={'allowedModels': [{'hostId': None, 'model': None}]}),
                         [(self.a, 'x')])
        self.assertEqual(settings.allowed('tab', session, request={'allowedModels': []}), [])
        # Any host, narrowed, is the narrowing's hosts; and each entry is one `is_allowed` agrees with.
        settings.set_allowed_models('tab', [(None, None)])
        self.assertEqual(settings.allowed('tab', session), [(self.a, 'x'), (self.b, 'large')])
        for host_id, model in ((self.a, 'x'), (self.b, 'large'), (self.a, 'y')):
            self.assertEqual(settings.is_allowed('tab', host_id, model, session),
                             (host_id, model) in settings.allowed('tab', session))
        self.assertEqual(merged([(None, None)], None, [('h', None)], [('h', 'm'), ('g', 'm')]), [('h', 'm')])

    def test_a_profile_s_list_is_set_whole_and_told(self):
        settings = self.settings
        self.changes.clear()
        self.assertTrue(settings.set_allowed_models('cli', [(self.a, None), (self.b, 'small')]))
        self.assertEqual([(r['host_id'], r['model']) for r in settings.allowed_models('cli')],
                         [(self.a, None), (self.b, 'small')])
        self.assertFalse(settings.set_allowed_models('cli', [(self.b, 'small'), (self.a, None)]))
        self.assertTrue(settings.set_allowed_models('cli', []))
        self.assertEqual(settings.allowed_models('cli'), [])
        self.assertEqual({(change.table, change.profile) for change in self.changes}, {('allowed_models', 'cli')})
        with self.assertRaises(KeyError):
            settings.set_allowed_models('cli', [('no-such-host', None)])
        with self.assertRaises(ValueError):
            settings.set_allowed_models('cli', [(None, 'm')])

    def test_a_change_bites_at_once(self):
        self.assertTrue(self.settings.is_allowed('tab', self.a, 'm'))
        self.settings.remove_allowed_model('tab')
        self.assertFalse(self.settings.is_allowed('tab', self.a, 'm'))


class RoleTests(Fixture):
    def setUp(self):
        super().setUp()
        self.a, self.b = self.host('Alpha'), self.host('Beta')

    def test_the_nearest_binding_wins(self):
        self.assertEqual(self.settings.resolve_role('writer', 'tab'), Resolved(None, None))
        self.assertTrue(self.settings.bind_role('writer', self.a, 'm'))
        self.assertFalse(self.settings.bind_role('writer', self.a, 'm'))
        binding = {'hostId': self.a, 'model': 'm'}
        self.assertEqual(self.settings.resolve_role('writer', 'tab'), Resolved(binding, 'global'))
        session = {'roles': {'writer': {'hostId': self.b, 'model': 's'}}}
        recipe = {'roles': {'writer': {'hostId': self.b, 'model': 'r'}}}
        request = {'roles': {'writer': {'hostId': self.b, 'model': 'q'}}}
        self.assertEqual(self.settings.resolve_role('writer', 'tab', session), Resolved({'hostId': self.b, 'model': 's'}, 'session'))
        self.assertEqual(self.settings.resolve_role('writer', 'tab', session, recipe), Resolved({'hostId': self.b, 'model': 'r'}, 'recipe'))
        self.assertEqual(self.settings.resolve_role('writer', 'tab', session, recipe, request),
                         Resolved({'hostId': self.b, 'model': 'q'}, 'request'))
        # A recipe saved with its roles empty leaves them to the tab.
        self.assertEqual(self.settings.resolve_role('writer', 'tab', session, {'roles': {'writer': None}}),
                         Resolved({'hostId': self.b, 'model': 's'}, 'session'))
        self.assertTrue(self.settings.unbind_role('writer'))
        self.assertEqual(self.settings.resolve_role('writer', 'tab'), Resolved(None, None))

    def test_a_binding_to_a_model_that_is_not_allowed_is_no_binding(self):
        self.settings.bind_role('judge', self.a, 'm')
        self.settings.remove_allowed_model('tab')
        self.settings.add_allowed_model('tab', self.a)
        session = {'roles': {'judge': {'hostId': self.b, 'model': 's'}}}
        self.assertEqual(self.settings.resolve_role('judge', 'tab'), Resolved({'hostId': self.a, 'model': 'm'}, 'global'))
        self.assertEqual(self.settings.resolve_role('judge', 'tab', session), Resolved(None, None))
        self.assertEqual(self.settings.resolve_role('judge', 'tab', None, {'allowedModels': [{'hostId': self.a, 'model': 'x'}]}),
                         Resolved(None, None))
        self.assertEqual(self.settings.resolve_role('judge', 'mcp'), Resolved(None, None))

    def test_the_users_own_roles_and_the_built_in_ones(self):
        self.assertEqual([(r['name'], r['kind'], r['is_builtin']) for r in self.settings.roles()],
                         [('illustrator', 'image', 1), ('judge', 'decision', 1), ('orchestrator', 'chat', 1),
                          ('planner', 'chat', 1), ('researcher', 'embedding', 1), ('writer', 'chat', 1)])
        for change in (lambda: self.settings.remove_role('writer'), lambda: self.settings.rename_role('judge', 'critic')):
            with self.assertRaises(SettingRefused):
                change()
        self.assertTrue(self.settings.add_role('editor', 'chat'))
        with self.assertRaises(SettingRefused):
            self.settings.add_role('writer', 'chat')
        with self.assertRaises(SettingRefused):
            self.settings.add_role('  ', 'chat')
        with self.assertRaises(ValueError):
            self.settings.add_role('painter', 'video')
        with self.assertRaises(SettingRefused):
            self.settings.rename_role('editor', 'judge')
        self.assertTrue(self.settings.bind_role('editor', self.a, 'm'))
        self.assertTrue(self.settings.rename_role('editor', 'reviser'))
        self.assertEqual(self.settings.role('reviser')['host_id'], self.a)
        self.assertIsNone(self.settings.role('editor'))
        with self.assertRaises(KeyError):
            self.settings.bind_role('writer', 'no-such-host', 'm')
        with self.assertRaises(KeyError):
            self.settings.bind_role('nobody', self.a, 'm')
        self.assertTrue(self.settings.remove_role('reviser'))
        self.settings.bind_role('writer', self.b, 'm')
        self.db.hosts.delete_host(self.b)
        self.assertEqual(self.settings.resolve_role('writer', 'tab'), Resolved(None, None))


class HostTests(Fixture):
    def test_a_new_host_gets_a_short_name_that_renaming_keeps(self):
        first, second = self.host('Local Ollama', host_id='one'), self.host('Local Ollama', host_id='two')
        self.assertEqual((self.settings.short_name(first), self.settings.short_name(second)), ('local-ollama', 'local-ollama-2'))
        self.db.hosts.update_host(first, 'Desk', 'http://localhost:11434', False)
        self.assertEqual(self.settings.short_name(first), 'local-ollama')
        self.assertEqual(self.settings.host_by_short_name('local-ollama-2'), second)
        self.assertIsNone(self.settings.host_by_short_name('desk'))

    def test_the_short_name_setter_refuses_a_duplicate_or_an_unusable_name(self):
        first, second = self.host('One'), self.host('Two')
        for name in ('Bad Name', '', 'a' * 33, '-lead', 'trail-', 'double--dash', 'ünï', None):
            with self.subTest(name=name):
                with self.assertRaises(SettingRefused):
                    self.settings.set_short_name(first, name)
        with self.assertRaises(SettingRefused):
            self.settings.set_short_name(first, 'two')
        with self.assertRaises(KeyError):
            self.settings.set_short_name('missing', 'free')
        self.assertTrue(self.settings.set_short_name(first, 'my-box-2'))
        self.assertFalse(self.settings.set_short_name(first, 'my-box-2'))
        self.assertEqual(self.settings.host_by_short_name('my-box-2'), first)
        self.assertEqual(self.settings.short_name(second), 'two')

    def test_the_rule_for_short_names(self):
        self.assertEqual(short_name_for('Ollama on the NAS!'), 'ollama-on-the-nas')
        self.assertEqual(short_name_for('Café Server'), 'cafe-server')
        self.assertEqual(short_name_for('  '), 'host')
        self.assertEqual(short_name_for('x' * 40), 'x' * 32)
        self.assertEqual(short_name_for('x' * 40, ['x' * 32]), 'x' * 30 + '-2')
        self.assertEqual(short_name_for('box', ['box', 'box-2']), 'box-3')

    def test_whether_a_host_is_paid_by_its_type_and_by_the_users_answer(self):
        self.assertEqual({kind: cls.is_paid for kind, cls in PROVIDERS.items()}, PAID)
        for kind, paid in PAID.items():
            with self.subTest(kind=kind):
                self.assertIs(self.settings.is_paid(self.host(kind, kind)), paid)
        local = self.host('Local')
        self.assertTrue(self.settings.set_paid(local, True))
        self.assertFalse(self.settings.set_paid(local, True))
        self.assertTrue(self.settings.is_paid(local))
        self.settings.set_paid('vercel', False)
        self.assertFalse(self.settings.is_paid('vercel'))
        self.settings.set_paid(local, None)
        self.assertFalse(self.settings.is_paid(local))
        with self.assertRaises(KeyError):
            self.settings.is_paid('missing')
        with self.assertRaises(ValueError):
            self.settings.set_paid(local, 1)

    def test_a_models_own_value_wins_over_the_default(self):
        host = self.host()
        self.assertEqual(self.settings.model_setting(host, 'm', 'edit_format', 'tool'), 'tool')
        self.assertTrue(self.settings.set_model_setting(host, 'm', 'edit_format', 'block'))
        self.assertFalse(self.settings.set_model_setting(host, 'm', 'edit_format', 'block'))
        self.assertEqual(self.settings.model_setting(host, 'm', 'edit_format', 'tool'), 'block')
        self.assertEqual(self.settings.model_setting(host, 'other', 'edit_format', 'tool'), 'tool')
        with self.assertRaises(KeyError):
            self.settings.set_model_setting('missing', 'm', 'edit_format', 'block')
        self.assertTrue(self.settings.clear_model_setting(host, 'm', 'edit_format'))
        self.assertFalse(self.settings.clear_model_setting(host, 'm', 'edit_format'))
        self.assertIsNone(self.settings.model_setting(host, 'm', 'edit_format'))


class ChangeNoticeTests(Fixture):
    def test_one_notice_for_each_committed_change_saying_what_changed(self):
        host = self.host()
        self.settings.set('limits.max_turns', 4)
        self.settings.set('limits.max_turns', 4)
        self.settings.set('limits.max_turns', 5, profile='cli')
        self.settings.clear('limits.max_turns', 'mcp')
        self.settings.clear('limits.max_turns')
        self.settings.add_allowed_model('mcp', host, 'm')
        self.settings.add_allowed_model('mcp', host, 'm')
        self.settings.remove_allowed_model('mcp', host, 'm')
        self.settings.bind_role('writer', host, 'm')
        self.settings.add_role('editor', 'chat')
        self.settings.rename_role('editor', 'reviser')
        self.settings.set_paid(host, True)
        self.settings.set_short_name(host, 'desk')
        self.settings.set_model_setting(host, 'm', 'edit_format', 'block')
        self.assertEqual(self.changes, [
            SettingsChange('settings', 'limits.max_turns', ''), SettingsChange('settings', 'limits.max_turns', 'cli'),
            SettingsChange('settings', 'limits.max_turns', ''),
            SettingsChange('allowed_models', profile='mcp', row=(host, 'm')), SettingsChange('allowed_models', profile='mcp', row=(host, 'm')),
            SettingsChange('roles', 'writer'), SettingsChange('roles', 'editor'), SettingsChange('roles', 'editor', row='reviser'),
            SettingsChange('hosts', 'is_paid', row=host), SettingsChange('hosts', 'short_name', row=host),
            SettingsChange('model_settings', 'edit_format', row=(host, 'm'))])

    def test_no_notice_for_a_write_that_failed(self):
        failing = (lambda: self.settings.set('limits.max_turns', -3), lambda: self.settings.set('nothing', 1),
                   lambda: self.settings.add_allowed_model('tab', 'missing'), lambda: self.settings.bind_role('writer', 'missing', 'm'),
                   lambda: self.settings.remove_role('writer'), lambda: self.settings.set_short_name('missing', 'x'),
                   lambda: self.settings.set_paid('missing', True))
        for write in failing:
            with self.assertRaises((SettingRefused, KeyError)):
                write()
        self.assertEqual(self.changes, [])

    def test_a_subscriber_that_raises_breaks_neither_the_write_nor_the_others(self):
        heard = []

        def broken(change):
            raise RuntimeError('subscriber failure')
        self.settings.subscribe(broken)
        unsubscribe = self.settings.subscribe(heard.append)
        with patch('traceback.print_exc'):
            self.assertTrue(self.settings.set('limits.max_turns', 4))
        self.assertEqual(self.settings.resolve('limits.max_turns', 'tab'), Resolved(4, 'global'))
        self.assertEqual(heard, [SettingsChange('settings', 'limits.max_turns', '')])
        self.assertEqual(len(self.changes), 1)
        unsubscribe()
        with patch('traceback.print_exc'):
            self.settings.set('limits.max_turns', 5)
        self.assertEqual(len(heard), 1)
        self.assertEqual(len(self.changes), 2)

    def test_subscribers_are_called_on_the_thread_that_wrote(self):
        threads = []
        self.settings.subscribe(lambda change: threads.append(threading.get_ident()))
        writer = threading.Thread(target=self.settings.set, args=('limits.max_turns', 4))
        writer.start()
        writer.join(10)
        self.assertEqual(threads, [writer.ident])


if __name__ == '__main__':
    unittest.main()
