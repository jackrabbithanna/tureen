"""The rule store (`approval_rules`): each kind added, matched and not matched, a `deny` over an `allow`, S19 both
ways, what the table refuses, a rule given twice, listing, removing, marking used, a host's rules removed with it,
and the change notice; and version 20, which made the table again, from a database at version 19 with rows."""
import contextlib
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from legacy_schema import database_at
from src import database, rule_store
from src.database import DatabaseManager, DatabaseUpgradeError
from src.engine import own
from src.rule_store import COLUMNS, KEPT, migrate_rules, verdict
from src.settings_store import SET_BY, SettingsChange
from src.search_reader import SCHEMA_VERSION

KIND_ROWS = ("INSERT INTO approval_rules(kind, effect, profile, tool, host_id, model, server_id, prefix, site, added_by, "
             "added_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'approval', 1)")


def master(conn):
    return sorted(tuple(row) for row in conn.execute('SELECT type, name, tbl_name, sql FROM sqlite_master'))


def ids(rules):
    return [rule['id'] for rule in rules]


class Fixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = str(Path(self.temp.name) / 'tureen.db')
        self.db = self.open()
        self.rules = self.db.rules
        self.changes = []
        self.db.settings.subscribe(self.changes.append)
        self.a, self.b = self.host('Alpha'), self.host('Beta')
        with self.db._get_conn() as conn:
            for server in ('files', 'web'):
                conn.execute("INSERT INTO mcp_servers(id, name, transport, command, added_by, added_at, updated_at) "
                             "VALUES (?, ?, 'stdio', 'npx', 'preferences', 1, 1)", (server, server))
            conn.commit()

    def open(self):
        db = DatabaseManager(self.path)
        self.addCleanup(db.close)
        return db

    def host(self, name):
        host_id = name.lower()
        self.db.hosts.add_host(host_id, name, 'http://localhost:11434', False, 'ollama')
        return host_id


class MatchTests(Fixture):
    def test_a_tool_rule_matches_the_same_tool_host_and_model(self):
        rule = self.rules.add('tool', tool='generate_text', host_id=self.a, model='m')
        match = self.rules.matching
        self.assertEqual(ids(match('tab', tool='generate_text', host_id=self.a, model='m')), [rule])
        for facts in (dict(tool='generate_text', host_id=self.a, model='other'),
                      dict(tool='generate_text', host_id=self.b, model='m'),
                      dict(tool='generate_image', host_id=self.a, model='m'),
                      dict(tool='generate_text'),
                      dict(tool='generate_text', host_id=self.a, model='m', server_id='files')):
            with self.subTest(facts=facts):
                self.assertEqual(match('tab', **facts), [])

    def test_a_tool_rule_with_no_model_matches_only_a_call_that_uses_none(self):
        rule = self.rules.add('tool', tool='search_collection')
        self.assertEqual(ids(self.rules.matching('tab', tool='search_collection')), [rule])
        self.assertEqual(self.rules.matching('tab', tool='search_collection', host_id=self.a, model='m'), [])
        self.assertEqual(self.rules.matching('tab', tool='list_models'), [])
        # An outside server's tool of the same name is not Tureen's.
        self.assertEqual(self.rules.matching('tab', tool='search_collection', server_id='files'), [])

    def test_an_outside_tool_rule_matches_its_server_and_tool(self):
        rule = self.rules.add('mcp_tool', tool='read', server_id='files')
        self.assertEqual(ids(self.rules.matching('tab', tool='read', server_id='files')), [rule])
        self.assertEqual(self.rules.matching('tab', tool='read', server_id='web'), [])
        self.assertEqual(self.rules.matching('tab', tool='write', server_id='files'), [])
        self.assertEqual(self.rules.matching('tab', tool='read'), [])

    def test_a_command_rule_matches_word_by_word(self):
        rule = self.rules.add('command', prefix=['meson', 'test'])
        self.assertEqual(self.rules.get(rule)['prefix'], ['meson', 'test'])
        for command in (['meson', 'test'], ['meson', 'test', '-C', 'x'], ('meson', 'test', 'x')):
            with self.subTest(command=command):
                self.assertEqual(ids(self.rules.matching('tab', tool='run', command=command)), [rule])
        for command in (['meson', 'testx'], ['meson'], ['ninja', 'test'], ['sudo', 'meson', 'test'], [], None):
            with self.subTest(command=command):
                self.assertEqual(self.rules.matching('tab', tool='run', command=command), [])

    def test_a_site_rule_matches_its_tool_and_the_whole_host_name(self):
        rule = self.rules.add('site', tool='fetch_url', site='Docs.Example.ORG')
        self.assertEqual(self.rules.get(rule)['site'], 'docs.example.org')
        self.assertEqual(ids(self.rules.matching('tab', tool='fetch_url', site='docs.example.org')), [rule])
        self.assertEqual(ids(self.rules.matching('tab', tool='fetch_url', site='DOCS.example.org')), [rule])
        for facts in (dict(tool='fetch_url', site='example.org'), dict(tool='fetch_url', site='www.docs.example.org'),
                      dict(tool='fetch_url', site='docs.example.org.evil'), dict(tool='fetch_url'),
                      dict(tool='fetch_page', site='docs.example.org'),
                      dict(tool='fetch_url', site='docs.example.org', server_id='web')):
            with self.subTest(facts=facts):
                self.assertEqual(self.rules.matching('tab', **facts), [])

    def test_every_rule_a_call_matches_is_given_and_a_deny_wins(self):
        allow = self.rules.add('tool', tool='fetch_url')
        self.assertEqual(verdict(self.rules.matching('tab', tool='fetch_url', site='example.org')), 'allow')
        deny = self.rules.add('site', 'deny', tool='fetch_url', site='example.org')
        found = self.rules.matching('tab', tool='fetch_url', site='example.org')
        self.assertEqual(ids(found), [allow, deny])
        self.assertEqual(verdict(found), 'deny')
        self.assertEqual(verdict(self.rules.matching('tab', tool='fetch_url', site='example.com')), 'allow')
        self.assertIsNone(verdict(self.rules.matching('tab', tool='list_models')))
        self.assertIsNone(verdict([]))

    def test_a_rule_for_every_profile_never_covers_mcp_and_an_mcp_rule_covers_only_mcp(self):
        mine = self.rules.add('tool', tool='list_models')
        theirs = self.rules.add('tool', 'deny', 'mcp', tool='view_image')
        for profile in ('tab', 'cli', 'agent'):
            with self.subTest(profile=profile):
                self.assertEqual(ids(self.rules.matching(profile, tool='list_models')), [mine])
                self.assertEqual(self.rules.matching(profile, tool='view_image'), [])
        self.assertEqual(self.rules.matching('mcp', tool='list_models'), [])
        self.assertEqual(ids(self.rules.matching('mcp', tool='view_image')), [theirs])
        with self.assertRaises(ValueError):
            self.rules.matching('', tool='list_models')
        with self.assertRaises(ValueError):
            self.rules.add('tool', profile='tab', tool='list_models')


class GuaranteeTests(Fixture):
    def test_the_table_refuses_a_rule_malformed_for_its_kind(self):
        a = self.a
        refused = {
            'a tool with a host and no model': ('tool', 'allow', '', 't', a, None, None, None, None),
            'a tool with a model and no host': ('tool', 'allow', '', 't', None, 'm', None, None, None),
            'a tool with no name': ('tool', 'allow', '', None, None, None, None, None, None),
            'a tool with a site': ('tool', 'allow', '', 't', None, None, None, None, 'example.org'),
            'an outside tool with no server': ('mcp_tool', 'allow', '', 't', None, None, None, None, None),
            'an outside tool with a site': ('mcp_tool', 'allow', '', 't', None, None, 'files', None, 'example.org'),
            'a command with a tool': ('command', 'allow', '', 't', None, None, None, '["ls"]', None),
            'a command with a site': ('command', 'allow', '', None, None, None, None, '["ls"]', 'example.org'),
            'a site with no tool': ('site', 'allow', '', None, None, None, None, None, 'example.org'),
            'a site with no site': ('site', 'allow', '', 'fetch_url', None, None, None, None, None),
            'a site that is empty': ('site', 'allow', '', 'fetch_url', None, None, None, None, ''),
            'a site in capitals': ('site', 'allow', '', 'fetch_url', None, None, None, None, 'Example.org'),
            'a site with a model': ('site', 'allow', '', 'fetch_url', a, 'm', None, None, 'example.org'),
            'an unknown kind': ('url', 'allow', '', 'fetch_url', None, None, None, None, 'example.org'),
            'an unknown effect': ('tool', 'ask', '', 't', None, None, None, None, None),
            'a profile of a client': ('tool', 'allow', 'tab', 't', None, None, None, None, None),
        }
        with self.db._get_conn() as conn:
            for name, row in refused.items():
                with self.subTest(name):
                    with self.assertRaises(sqlite3.IntegrityError):
                        conn.execute(KIND_ROWS, row)
            for row in (('tool', 'allow', '', 't', None, None, None, None, None),
                        ('tool', 'allow', '', 't', a, 'm', None, None, None),
                        ('site', 'deny', 'mcp', 'fetch_url', None, None, None, None, 'example.org')):
                conn.execute(KIND_ROWS, row)
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(KIND_ROWS, ('site', 'allow', 'mcp', 'fetch_url', None, None, None, None, 'example.org'))
            conn.rollback()

    def test_the_store_refuses_the_same_before_writing(self):
        refused = [dict(kind='tool', tool='t', host_id=self.a), dict(kind='tool', tool='t', model='m'),
                   dict(kind='tool', tool=''), dict(kind='tool', tool='t', site='example.org'),
                   dict(kind='mcp_tool', tool='t'), dict(kind='command', prefix=[]), dict(kind='command', prefix='ls'),
                   dict(kind='command', prefix=['ls', '']), dict(kind='command', tool='t', prefix=['ls']),
                   dict(kind='site', tool='fetch_url'), dict(kind='site', tool='fetch_url', site='  '),
                   dict(kind='site', site='example.org'), dict(kind='url', tool='t'),
                   dict(kind='tool', tool='t', effect='ask'), dict(kind='tool', tool='t', added_by='someone'),
                   dict(kind='tool', tool='t', added_profile='web')]
        for given in refused:
            with self.subTest(given=given):
                with self.assertRaises(ValueError):
                    self.rules.add(**given)
        with self.assertRaises(KeyError):
            self.rules.add('tool', tool='t', host_id='no-such-host', model='m')
        with self.assertRaises(KeyError):
            self.rules.add('mcp_tool', tool='t', server_id='no-such-server')
        self.assertEqual(self.rules.rules(), [])
        self.assertEqual(self.changes, [])

    def test_the_record_s_names_are_the_table_s(self):
        self.assertEqual(rule_store.KINDS, own.RULE_KINDS)
        self.assertEqual(rule_store.RULE_PROFILES, own.RULE_PROFILES)
        self.assertEqual(SET_BY, own.ADDED_BY)
        with self.db._get_conn() as conn:
            self.assertEqual(tuple(row[1] for row in conn.execute('PRAGMA table_info(approval_rules)')), COLUMNS)


class StoreTests(Fixture):
    def test_a_rule_given_again_stays_one_row_and_a_new_effect_replaces_the_old(self):
        first = self.rules.add('tool', tool='fetch_url', added_by='approval', added_ref='run-1', added_profile='tab',
                               at=10.0)
        self.rules.mark_used([first], at=20.0)
        self.assertEqual(self.rules.add('tool', tool='fetch_url', added_by='import', added_ref='file.json', at=30.0),
                         first)
        kept = self.rules.get(first)
        self.assertEqual((kept['effect'], kept['added_by'], kept['added_ref'], kept['added_at'], kept['last_used_at']),
                         ('allow', 'approval', 'run-1', 10.0, 20.0))
        # "Never" after "always": one row, denying, as the answer that made it a deny arrived.
        self.assertEqual(self.rules.add('tool', 'deny', tool='fetch_url', added_ref='run-2', added_profile='cli',
                                        at=40.0), first)
        self.assertEqual(self.rules.rules(), [dict(
            id=first, kind='tool', effect='deny', profile='', tool='fetch_url', host_id=None, model=None,
            server_id=None, prefix=None, site=None, added_by='approval', added_ref='run-2', added_profile='cli',
            added_at=40.0, last_used_at=None)])
        self.assertEqual(verdict(self.rules.matching('tab', tool='fetch_url')), 'deny')
        # An answer's "always" never undoes a "never": with keep_deny the deny stays, as it was.
        with self.assertLogs('src.rule_store', 'INFO'):
            self.assertEqual(self.rules.add('tool', tool='fetch_url', added_ref='run-3', at=50.0, keep_deny=True),
                             first)
        self.assertEqual((self.rules.get(first)['effect'], self.rules.get(first)['added_ref']), ('deny', 'run-2'))
        # The same kind for another profile, or naming more, is another rule.
        self.assertNotEqual(self.rules.add('tool', profile='mcp', tool='fetch_url'), first)
        self.assertNotEqual(self.rules.add('tool', tool='fetch_url', host_id=self.a, model='m'), first)
        self.assertEqual(self.rules.add('command', prefix=['ls']), self.rules.add('command', prefix=('ls',)))
        self.assertEqual(self.rules.add('site', tool='fetch_url', site='a.org'),
                         self.rules.add('site', tool='fetch_url', site='A.ORG'))
        self.assertEqual(len(self.rules.rules()), 5)

    def test_rules_are_listed_by_kind_and_by_profile_and_removed_by_id(self):
        tool = self.rules.add('tool', tool='list_models')
        site = self.rules.add('site', tool='fetch_url', site='example.org')
        mcp = self.rules.add('mcp_tool', 'deny', 'mcp', tool='read', server_id='files')
        command = self.rules.add('command', prefix=['ls'])
        self.assertEqual(ids(self.rules.rules()), [tool, site, mcp, command])
        self.assertEqual(ids(self.rules.rules(kind='site')), [site])
        self.assertEqual(ids(self.rules.rules(profile='mcp')), [mcp])
        self.assertEqual(ids(self.rules.rules(profile='')), [tool, site, command])
        self.assertEqual(ids(self.rules.rules(kind='mcp_tool', profile='')), [])
        self.assertTrue(self.rules.remove(site))
        self.assertFalse(self.rules.remove(site))
        self.assertFalse(self.rules.remove(9999))
        self.assertIsNone(self.rules.get(site))
        self.assertEqual(ids(self.rules.rules()), [tool, mcp, command])
        self.assertEqual(self.rules.matching('tab', tool='fetch_url', site='example.org'), [])

    def test_marking_rules_used_records_when(self):
        first, second = self.rules.add('tool', tool='a'), self.rules.add('tool', tool='b')
        self.assertIsNone(self.rules.get(first)['last_used_at'])
        self.assertEqual(self.rules.mark_used([first, second, 9999], at=50.0), 2)
        self.assertEqual([rule['last_used_at'] for rule in self.rules.rules()], [50.0, 50.0])
        self.assertEqual(self.rules.mark_used([first], at=60.0), 1)
        self.assertEqual(self.rules.get(first)['last_used_at'], 60.0)
        self.assertEqual(self.rules.mark_used([]), 0)

    def test_removing_a_host_or_a_server_removes_its_rules(self):
        gone = self.rules.add('tool', tool='generate_text', host_id=self.a, model='m')
        kept = self.rules.add('tool', tool='generate_text', host_id=self.b, model='m')
        free = self.rules.add('tool', tool='generate_text')
        outside = self.rules.add('mcp_tool', tool='read', server_id='files')
        self.db.hosts.delete_host(self.a)
        self.assertEqual(ids(self.rules.rules()), [kept, free, outside])
        self.assertIsNone(self.rules.get(gone))
        with self.db._get_conn() as conn:
            conn.execute("DELETE FROM mcp_servers WHERE id='files'")
            conn.commit()
        self.assertEqual(ids(self.rules.rules()), [kept, free])

    def test_each_change_is_told_and_nothing_else(self):
        tool = self.rules.add('tool', tool='a')
        self.rules.add('tool', tool='a')
        self.rules.add('tool', 'deny', tool='a')
        site = self.rules.add('site', tool='fetch_url', site='example.org')
        self.rules.mark_used([tool, site])
        self.rules.remove(site)
        self.rules.remove(site)
        with self.assertRaises(ValueError):
            self.rules.add('site', tool='fetch_url', site='')
        self.assertEqual(self.changes, [SettingsChange('approval_rules', row=tool), SettingsChange('approval_rules', row=tool),
                                        SettingsChange('approval_rules', row=site), SettingsChange('approval_rules', row=site)])


class RuleUpgradeTests(unittest.TestCase):
    """Version 20 from a database at version 19 holding a rule of each kind it had."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.path = self.folder / 'tureen.db'

    def version(self, path):
        with contextlib.closing(sqlite3.connect(path)) as conn:
            return conn.execute('PRAGMA user_version').fetchone()[0]

    def open(self, path=None):
        db = DatabaseManager(str(path or self.path))
        self.addCleanup(db.close)
        return db

    def version_19(self):
        """A database at version 19 with two hosts, a server and a rule of each old kind, ids with gaps; the rows."""
        old = database_at(self.path, 19)
        with old._get_conn() as conn:
            conn.execute("INSERT INTO hosts(id, name, hostname, is_default) VALUES ('h1', 'One', 'http://a', 1), "
                         "('h2', 'Two', 'http://b', 0)")
            conn.execute("INSERT INTO mcp_servers(id, name, transport, url, added_by, added_at, updated_at) "
                         "VALUES ('s1', 'web', 'http', 'http://x', 'import', 1, 1)")
            conn.executemany(f'INSERT INTO approval_rules({KEPT}) VALUES ({", ".join("?" * 14)})', [
                (3, 'tool', 'allow', '', 'generate_text', 'h1', 'qwen3', None, None, 'approval', 'run-a', 'tab', 100.5,
                 200.25),
                (4, 'tool', 'deny', 'mcp', 'generate_image', 'h2', 'flux', None, None, 'preferences', None, None, 101.0,
                 None),
                (7, 'mcp_tool', 'deny', 'mcp', 'fetch', None, None, 's1', None, 'import', 'rules.json', None, 102.0,
                 None),
                (12, 'command', 'allow', '', None, None, None, None, '["meson", "test"]', 'command', 'run-b', 'cli',
                 103.0, 300.0)])
            conn.commit()
            rows = [tuple(row) for row in conn.execute(f'SELECT {KEPT} FROM approval_rules ORDER BY id')]
        old.close()
        self.assertEqual(self.version(self.path), 19)
        return rows

    def test_every_rule_is_kept_with_its_id_and_the_new_kinds_are_taken(self):
        rows = self.version_19()
        db = self.open()
        self.assertEqual(self.version(self.path), SCHEMA_VERSION)
        self.assertIn(f'.pre-v{SCHEMA_VERSION}-', db.backup_path)
        self.assertEqual((db.upgraded_from, db.removed_old_sessions), (19, False))
        self.assertEqual(self.version(db.backup_path), 19)
        with db._get_conn() as conn:
            self.assertEqual([tuple(row) for row in conn.execute(f'SELECT {KEPT} FROM approval_rules ORDER BY id')], rows)
            self.assertEqual(conn.execute('SELECT count(*) FROM approval_rules WHERE site IS NOT NULL').fetchone()[0], 0)
            self.assertIsNone(conn.execute("SELECT 1 FROM sqlite_master WHERE name LIKE 'approval_rules_v%'").fetchone())
            self.assertEqual(conn.execute('PRAGMA foreign_key_check').fetchall(), [])
            self.assertEqual(conn.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
            # What version 19 refused, it still refuses; what it could not hold, it now takes.
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(KIND_ROWS, ('tool', 'allow', '', 't', 'h1', None, None, None, None))
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(KIND_ROWS, ('tool', 'allow', '', 'generate_text', 'h1', 'qwen3', None, None, None))
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(KIND_ROWS, ('mcp_tool', 'allow', '', 't', 'h1', None, 's1', None, None))
            conn.rollback()
        rules = db.rules
        self.assertEqual(ids(rules.matching('tab', tool='generate_text', host_id='h1', model='qwen3')), [3])
        self.assertEqual(ids(rules.matching('mcp', tool='fetch', server_id='s1')), [7])
        self.assertEqual(ids(rules.matching('agent', tool='run', command=['meson', 'test', '-v'])), [12])
        site = rules.add('site', tool='fetch_url', site='example.org')
        free = rules.add('tool', tool='search_collection')
        self.assertGreater(min(site, free), 12)
        self.assertEqual(ids(rules.matching('tab', tool='fetch_url', site='example.org')), [site])
        self.assertEqual(ids(rules.matching('tab', tool='search_collection')), [free])
        # The cascades hold on the table made again.
        db.hosts.delete_host('h1')
        self.assertEqual(ids(rules.rules(kind='tool')), [4, free])
        with db._get_conn() as conn:
            conn.execute("DELETE FROM mcp_servers WHERE id='s1'")
            conn.commit()
        self.assertEqual(ids(rules.rules()), [4, 12, site, free])

    def test_the_upgraded_schema_is_a_new_database_s(self):
        self.version_19()
        upgraded = self.open()
        fresh = self.open(self.folder / 'fresh.db')
        with upgraded._get_conn() as conn, fresh._get_conn() as new:
            self.assertEqual(master(conn), master(new))
            table, = conn.execute("SELECT sql FROM sqlite_master WHERE name='approval_rules'").fetchone()
        self.assertEqual(table, rule_store.TABLE)
        self.assertEqual(self.version(self.folder / 'fresh.db'), SCHEMA_VERSION)

    def test_a_failed_upgrade_leaves_version_19_and_its_rules(self):
        rows = self.version_19()
        with contextlib.closing(sqlite3.connect(self.path)) as conn:
            shape = master(conn)

        def fail(conn, progress=None):
            migrate_rules(conn)
            raise ValueError('injected failure')
        with patch.object(database, 'MIGRATIONS', database.MIGRATIONS[:18] + [fail]):
            with self.assertRaises(DatabaseUpgradeError) as caught:
                DatabaseManager(str(self.path))
        self.assertTrue(Path(caught.exception.backup_path).exists())
        self.assertEqual(self.version(self.path), 19)
        with contextlib.closing(sqlite3.connect(self.path)) as conn:
            self.assertEqual(master(conn), shape)
            self.assertEqual([tuple(row) for row in conn.execute(f'SELECT {KEPT} FROM approval_rules ORDER BY id')], rows)
        db = self.open()
        self.assertEqual(self.version(self.path), SCHEMA_VERSION)
        self.assertEqual([rule['id'] for rule in db.rules.rules()], [3, 4, 7, 12])


if __name__ == '__main__':
    unittest.main()
