"""The outside MCP servers Tureen may use (step 6, WP-150). The repository (`mcp_servers`): a server of each transport
added, changed and removed; a row that does not fit refused in words, the table's own check among them; a changed
command, arguments or address removing the server's rules, its tools' rows, its tool list with what was accepted, and
its protocol form (S21), and nothing else changing them; the tool list's marks. Version 23 on a store at version 22.
The engine's calls, in both forms of the engine (`engine_modes`): secret values kept in a keyring in memory and in no
row, answer, refusal or log line; a keyring that refuses; each change told. Over the socket only: a command and a
marked connection may list and read and are refused every write. And a daemon of its own: a window's server with a
secret, the secret in no line of the daemon's log."""
import json
import logging
import os
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import engine_modes
import test_daemon
import test_engine
from engine_kind import WAIT, until
from host_kit import MemoryKeys
from legacy_schema import database_at
from src import mcp_servers
from src.database import DatabaseManager
from src.engine import own
from src.engine.calls import EngineService
from src.engine.client import EngineClient
from src.engine.connection import Connection, hello
from src.engine.errors import (ClientNotPermittedError, CredentialRefusedError, EngineError, InvalidParamsError,
                               ServerNotFoundError)
from src.engine.server import Server
from src.mcp_servers import ServerNotFound, ServerRefused
from src.runtime import Runtime
from src.tools import contain
from src.search_reader import SCHEMA_VERSION
from test_socket import Checker

STDIO = {'name': 'notes', 'transport': 'stdio', 'command': 'notes-server', 'arguments': ['--root', '/srv/notes'],
         'working_folder': '/srv', 'environment': {'NOTES_MODE': 'read'}}
HTTP = {'name': 'Tracker', 'transport': 'http', 'url': 'https://tracker.example/mcp',
        'headers': {'X-Team': 'blue'}}
# Values that must never be seen outside the keyring.
TOKEN = 'sk-test-7f3a9c1e5b2d4086a1c3'
HEADER = 'Bearer hdr-0b9e8d7c6a5f4e3d'


class StoreCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='tureen-servers-')
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.path = self.folder / 'tureen.db'
        self.db = self.open()
        self.store = self.db.servers

    def open(self):
        db = DatabaseManager(str(self.path))
        self.addCleanup(db.close)
        return db

    def earned(self, server_id):
        """What a server has earned: its rules, its tools' rows, its tool list and its protocol form."""
        with self.db._get_conn() as conn:
            return {'rules': conn.execute('SELECT count(*) FROM approval_rules WHERE server_id=?', (server_id,)).fetchone()[0],
                    'tools': len(self.store.tool_switches(server_id)), 'list': len(self.store.tool_list(server_id)),
                    'form': self.store.get(server_id)['protocol_form']}

    def earn(self, server_id):
        self.db.rules.add('mcp_tool', tool='search', server_id=server_id)
        self.store.set_tool(server_id, 'search', False, 'never_ask')
        self.store.keep_tool_list(server_id, {'search': ({'name': 'search'}, 'f1'), 'read': ({'name': 'read'}, 'f2')})
        self.store.accept(server_id, ['search', 'read'])
        self.store.remember_form(server_id, '2025-11-25')
        self.assertEqual(self.earned(server_id), {'rules': 1, 'tools': 1, 'list': 2, 'form': '2025-11-25'})


class ServerStoreTests(StoreCase):
    def test_a_server_of_each_transport_is_added_changed_and_removed(self):
        stdio = self.store.add(STDIO, at=10.0)
        http = self.store.add(HTTP, added_by='import', at=11.0)
        self.assertEqual({key: stdio[key] for key in STDIO}, STDIO)
        self.assertEqual((stdio['url'], stdio['headers'], stdio['is_enabled'], stdio['is_required'],
                          stdio['model_answers'], stdio['trust'], stdio['added_by'], stdio['added_at']),
                         (None, {}, True, False, False, 'ask', 'preferences', 10.0))
        self.assertEqual((http['command'], http['arguments'], http['environment'], http['url'], http['added_by']),
                         (None, [], {}, 'https://tracker.example/mcp', 'import'))
        # By name, case aside; the list by name too.
        self.assertEqual([row['name'] for row in self.store.servers()], ['notes', 'Tracker'])
        self.assertEqual(self.store.named('NOTES')['id'], stdio['id'])
        self.assertEqual(self.store.get(http['id'])['headers'], {'X-Team': 'blue'})
        changed, reset = self.store.update(stdio['id'], {'is_enabled': False, 'trust': 'ask_writes', 'start_seconds': 120,
                                                         'is_required': True, 'model_answers': True}, at=12.0)
        self.assertFalse(reset)
        self.assertEqual((changed['is_enabled'], changed['trust'], changed['start_seconds'], changed['is_required'],
                          changed['model_answers'], changed['updated_at'], changed['added_at']),
                         (False, 'ask_writes', 120, True, True, 12.0, 10.0))
        # From one transport to the other: the other's fields go with it.
        moved, reset = self.store.update(http['id'], {'transport': 'stdio', 'url': None, 'headers': {},
                                                      'command': 'tracker'})
        self.assertTrue(reset)
        self.assertEqual((moved['transport'], moved['command'], moved['url']), ('stdio', 'tracker', None))
        self.assertTrue(self.store.remove(stdio['id']))
        self.assertFalse(self.store.remove(stdio['id']))
        self.assertIsNone(self.store.get(stdio['id']))
        self.assertEqual([row['name'] for row in self.store.servers()], ['Tracker'])
        with self.assertRaises(ServerNotFound):
            self.store.update(stdio['id'], {'trust': 'ask'})

    def refused(self, server, field, server_id=None):
        with self.assertRaises(ServerRefused) as raised:
            if server_id is None:
                self.store.add(server)
            else:
                self.store.update(server_id, server)
        self.assertEqual(raised.exception.field, field)
        words = str(raised.exception)
        self.assertTrue(not words[0].islower() and words.endswith('.'), words)
        return words

    def test_a_server_that_does_not_fit_is_refused_in_words(self):
        made = self.store.add(STDIO)
        cases = [
            ({'name': 'notes', 'transport': 'stdio'}, 'command', 'A server started over stdio needs a command.'),
            ({'name': 'notes', 'transport': 'stdio', 'command': '  '}, 'command', 'needs a command'),
            ({'name': 'web', 'transport': 'http'}, 'url', 'begins with http:// or https://'),
            ({'name': 'web', 'transport': 'http', 'url': 'ftp://files.example/'}, 'url', 'http://'),
            ({'name': 'web', 'transport': 'http', 'url': 'https://'}, 'url', 'http://'),
            ({'name': 'web', 'transport': 'http', 'url': 'https://[::1/mcp'}, 'url', 'http://'),
            ({'name': 'web', 'transport': 'http', 'url': 'http://a.example:99999/mcp'}, 'url', 'from 1 to 65535'),
            ({'name': 'web', 'transport': 'http', 'url': 'http://a.example:abc/mcp'}, 'url', 'from 1 to 65535'),
            ({'name': 'web', 'transport': 'http', 'url': 'http://a.example:0/mcp'}, 'url', 'from 1 to 65535'),
            ({'name': 'web', 'transport': 'http', 'url': 'http://a.example/m\x01cp'}, 'url',
             'An address holds no control characters'),
            ({'name': 'web', 'transport': 'http', 'url': 'https://a.example', 'command': 'x'}, 'command',
             'one reached over HTTP has an address and headers'),
            ({'name': 'web', 'transport': 'stdio', 'command': 'x', 'url': 'https://a.example'}, 'url',
             'one reached over HTTP has an address and headers'),
            ({'name': 'web', 'transport': 'stdio', 'command': 'x', 'headers': {'A': 'b'}}, 'headers', 'headers'),
            ({'name': 'web', 'transport': 'pipe', 'command': 'x'}, 'transport', 'stdio or reached over HTTP'),
            ({'name': 'Tureen', 'transport': 'stdio', 'command': 'x'}, 'name', 'Tureen’s own'),
            ({'name': 'NOTES', 'transport': 'stdio', 'command': 'x'}, 'name', 'Another server is already named notes.'),
            ({'name': 'two__parts', 'transport': 'stdio', 'command': 'x'}, 'name', 'single hyphens or underscores'),
            ({'name': '-lead', 'transport': 'stdio', 'command': 'x'}, 'name', 'up to 32 characters'),
            ({'name': 'with.dot', 'transport': 'stdio', 'command': 'x'}, 'name', 'letters and digits'),
            ({'name': 'x' * 33, 'transport': 'stdio', 'command': 'x'}, 'name', 'up to 32 characters'),
            ({'name': 'web', 'transport': 'stdio', 'command': 'x', 'arguments': ['a', 1]}, 'arguments', 'argument'),
            ({'name': 'web', 'transport': 'stdio', 'command': 'x', 'working_folder': 'srv'}, 'working_folder',
             'full path'),
            ({'name': 'web', 'transport': 'stdio', 'command': 'x', 'environment': {'1A': 'b'}}, 'environment',
             '1A is not a valid name for an environment value.'),
            ({'name': 'web', 'transport': 'stdio', 'command': 'x', 'environment': {'A': 3}}, 'environment',
             'The value of A is text, or marked secret.'),
            ({'name': 'web', 'transport': 'http', 'url': 'https://a.example', 'headers': {'Bad Name': 'b'}}, 'headers',
             'Bad Name is not a valid name for a header.'),
            ({'name': 'web', 'transport': 'http', 'url': 'https://a.example', 'headers': {'A': 'b\r\nC: d'}},
             'headers', 'on one line'),
            ({'name': 'web', 'transport': 'stdio', 'command': 'x', 'trust': 'always'}, 'trust', 'never_ask'),
            ({'name': 'web', 'transport': 'stdio', 'command': 'x', 'call_seconds': 0}, 'call_seconds', 'above 0'),
            ({'name': 'web', 'transport': 'stdio', 'command': 'x', 'start_seconds': True}, 'start_seconds', 'above 0'),
        ]
        for server, field, words in cases:
            with self.subTest(server=server):
                self.assertIn(words, self.refused(server, field))
        # A change is checked whole: an HTTP server cannot keep a command, and another server's name is taken.
        other = self.store.add(HTTP)
        self.assertIn('one reached over HTTP', self.refused({'command': 'x'}, 'command', other['id']))
        self.assertIn('already named notes', self.refused({'name': 'Notes'}, 'name', other['id']))
        # Its own name, in another case, is a rename.
        self.assertEqual(self.store.update(made['id'], {'name': 'Notes'})[0]['name'], 'Notes')
        self.assertEqual([row['name'] for row in self.store.servers()], ['Notes', 'Tracker'])

    def test_a_stdio_server_s_sandbox_is_kept_and_one_over_http_has_none(self):
        """WP-188: `contained`, off to begin with, and the sandbox's further folders, each read-only or writable."""
        made = self.store.add(STDIO)
        self.assertEqual((made['contained'], made['contained_folders']), (False, []))
        folders = [{'path': '/srv/docs', 'write': False}, {'path': '/srv/out', 'write': True}]
        changed, reset = self.store.update(made['id'], {'contained': True, 'contained_folders': folders})
        self.assertEqual((changed['contained'], changed['contained_folders'], reset), (True, folders, False))
        self.assertEqual(self.store.get(made['id'])['contained_folders'], folders)
        words = self.refused(dict(HTTP, contained=True), 'contained')
        self.assertEqual(words, 'Only a server started over stdio can run in a sandbox.')
        self.refused(dict(HTTP, contained_folders=folders), 'contained_folders')
        for given, part in (([{'path': 'docs', 'write': False}], 'A folder is a full path'),
                            ([{'path': '/srv/../etc', 'write': False}], 'A folder is a full path'),
                            ([{'path': '/srv/docs', 'write': 'yes'}], 'write is true or false'),
                            ([{'path': '/srv/docs'}], 'an object with path and write'),
                            (folders + [folders[0]], 'names a folder twice'),
                            ([{'path': f'/srv/{number}', 'write': False} for number in range(17)],
                             'at most 16 further folders')):
            with self.subTest(given=given):
                self.assertIn(part, self.refused({'contained_folders': given}, 'contained_folders', made['id']))
        with self.assertRaises(ServerRefused):
            self.store.update(made['id'], {'contained': 'yes'})

    def test_a_sandbox_s_network_is_on_to_begin_with_and_kept_as_switched(self):
        """WP-224: `contained_network`, on for a new server, kept off and on again, a flag like the others; a server
        over HTTP keeps it but is not refused for it, since nothing reads it there."""
        made = self.store.add(STDIO)
        self.assertIs(made['contained_network'], True)
        changed, reset = self.store.update(made['id'], {'contained': True, 'contained_network': False})
        self.assertEqual((changed['contained'], changed['contained_network'], reset), (True, False, False))
        self.assertIs(self.store.get(made['id'])['contained_network'], False)
        self.assertIs(self.store.update(made['id'], {'contained_network': True})[0]['contained_network'], True)
        with self.assertRaises(ServerRefused) as refused:
            self.store.update(made['id'], {'contained_network': 'off'})
        self.assertEqual(refused.exception.field, 'contained_network')
        self.assertIs(self.store.add(dict(HTTP, contained_network=False))['contained_network'], False)

    def test_telling_a_run_s_folders_is_off_to_begin_with_and_kept_as_switched(self):
        """WP-232: `roots`, off for a new server of either transport, a flag like the others; switching it makes no
        server another program (`reset` false)."""
        made = self.store.add(STDIO)
        self.assertIs(made['roots'], False)
        changed, reset = self.store.update(made['id'], {'roots': True})
        self.assertEqual((changed['roots'], reset), (True, False))
        self.assertIs(self.store.get(made['id'])['roots'], True)
        with self.assertRaises(ServerRefused) as refused:
            self.store.update(made['id'], {'roots': 'yes'})
        self.assertEqual(refused.exception.field, 'roots')
        self.assertIs(self.store.add(HTTP)['roots'], False)
        self.assertIs(self.store.add(dict(HTTP, name='far', url='https://far.example/mcp', roots=True))['roots'], True)

    def test_a_row_the_table_s_own_check_refuses_is_refused_in_words(self):
        # Were the repository's check to let one through, the table's would still refuse it, in the same words.
        with patch.object(mcp_servers, 'check', lambda server: dict(mcp_servers.DEFAULTS, **server)):
            words = self.refused({'name': 'loose', 'transport': 'stdio'}, 'transport')
            self.assertIn('A server started over stdio has a command', words)
            made = self.store.add(STDIO)
            self.assertIn('A server started over stdio has a command',
                          self.refused({'url': 'https://a.example'}, 'transport', made['id']))
        self.assertEqual([row['name'] for row in self.store.servers()], ['notes'])
        with self.db._get_conn() as conn:
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("INSERT INTO mcp_servers(id, name, transport, url, added_by, added_at, updated_at) "
                             "VALUES ('x', 'x', 'stdio', 'https://a.example', 'preferences', 0, 0)")

    def test_a_changed_command_arguments_or_address_removes_what_the_server_earned(self):
        stdio, http = self.store.add(STDIO), self.store.add(HTTP)
        bystander = self.store.add(dict(STDIO, name='other'))
        told = []
        self.db.settings.subscribe(told.append)
        for server, change in ((stdio, {'command': 'notes-server-2'}), (stdio, {'arguments': ['--root', '/tmp']}),
                               (http, {'url': 'https://tracker.example/v2/mcp'})):
            with self.subTest(change=change):
                self.earn(server['id'])
                self.earn(bystander['id'])
                # What does not change the program changes nothing it earned.
                for kept in ({'trust': 'never_ask'}, {'is_enabled': False}, {'call_seconds': 30.5},
                             {'name': server['name'] + '-x'}, {'name': server['name']},
                             {'environment': {'A': 'b'}} if server is stdio else {'headers': {'A': 'b'}},
                             {'working_folder': '/home'} if server is stdio else {},
                             {'arguments': server['arguments']} if server is stdio else {'url': server['url']}):
                    _row, reset = self.store.update(server['id'], kept)
                    self.assertFalse(reset, kept)
                    self.assertEqual(self.earned(server['id'])['rules'], 1, kept)
                told.clear()
                row, reset = self.store.update(server['id'], change)
                self.assertTrue(reset)
                self.assertEqual(self.earned(server['id']), {'rules': 0, 'tools': 0, 'list': 0, 'form': None})
                self.assertIsNone(row['protocol_probed_at'])
                self.assertEqual([change.table for change in told], ['approval_rules'])
                # Another server keeps all of its own.
                self.assertEqual(self.earned(bystander['id']), {'rules': 1, 'tools': 1, 'list': 2, 'form': '2025-11-25'})
                self.db.rules.remove(self.db.rules.rules(kind='mcp_tool')[0]['id'])
        # Removing a server takes all of it, and tells its rules.
        self.earn(stdio['id'])
        told.clear()
        self.assertTrue(self.store.remove(stdio['id']))
        with self.db._get_conn() as conn:
            for table in ('approval_rules', 'mcp_server_tools', 'mcp_server_tool_list'):
                self.assertEqual(conn.execute(f'SELECT count(*) FROM {table} WHERE server_id=?',
                                              (stdio['id'],)).fetchone()[0], 0, table)
        self.assertEqual([change.table for change in told], ['approval_rules'])

    def test_the_tool_list_marks_new_and_changed_tools(self):
        server = self.store.add(STDIO)
        self.store.keep_tool_list(server['id'], {'search': ({'name': 'search', 'description': 'Find'}, 'a'),
                                                 'read': ({'name': 'read'}, 'b')}, at=5.0)
        self.assertEqual([(row['tool'], row['mark'], row['accepted']) for row in self.store.tool_list(server['id'])],
                         [('read', 'new', None), ('search', 'new', None)])
        self.assertEqual(self.store.accept(server['id'], ['search', 'gone'], at=6.0), 1)
        self.assertTrue(self.store.leave_out(server['id'], 'read', 'unfit'))
        listed = {row['tool']: row for row in self.store.tool_list(server['id'])}
        self.assertEqual((listed['search']['mark'], listed['search']['accepted_at'], listed['search']['definition']),
                         (None, 6.0, {'name': 'search', 'description': 'Find'}))
        self.assertEqual(listed['read']['left_out'], 'unfit')
        # Read again: a changed description is marked, the accepted fingerprint kept; a tool gone is dropped.
        self.store.keep_tool_list(server['id'], {'search': ({'name': 'search', 'description': 'Find all'}, 'a2')}, at=7.0)
        (row,) = self.store.tool_list(server['id'])
        self.assertEqual((row['tool'], row['mark'], row['fingerprint'], row['accepted'], row['read_at']),
                         ('search', 'changed', 'a2', 'a', 7.0))
        self.store.accept(server['id'], ['search'])
        self.assertIsNone(self.store.tool_list(server['id'])[0]['mark'])
        self.store.keep_tool_list(server['id'], {})
        self.assertEqual(self.store.tool_list(server['id']), [])
        # A tool's own switch and trust level, and back to its server's.
        self.store.set_tool(server['id'], 'search', False, 'ask')
        self.assertEqual(self.store.tool_switches(server['id']),
                         [{'server_id': server['id'], 'tool': 'search', 'is_enabled': False, 'trust': 'ask'}])
        self.assertTrue(self.store.clear_tool(server['id'], 'search'))
        self.assertEqual(self.store.tool_switches(server['id']), [])
        for call in (lambda: self.store.set_tool('gone', 'search'), lambda: self.store.keep_tool_list('gone', {})):
            with self.assertRaises(ServerNotFound):
                call()

    def registered(self, server_id):
        return {row['tool']: row['registered'] for row in self.store.tool_list(server_id)}

    def test_a_tool_keeps_the_name_it_was_first_given_while_its_row_lives(self):
        server = self.store.add(dict(STDIO, name='fs'))
        listed = {'read.file': ({'name': 'read.file'}, 'a'), 'write': ({'name': 'write'}, 'b')}
        self.store.keep_tool_list(server['id'], listed)
        self.assertEqual(self.registered(server['id']), {'read.file': 'read_file', 'write': 'write'})
        # A tool listed later never takes an earlier one's name, whatever the order of their names.
        listed['read_file'] = ({'name': 'read_file'}, 'c')
        listed['a.b'] = ({'name': 'a.b'}, 'd')
        self.store.keep_tool_list(server['id'], listed)
        self.assertEqual(self.registered(server['id']), {'read.file': 'read_file', 'read_file': 'read_file_2',
                                                         'write': 'write', 'a.b': 'a_b'})
        # Of those first kept together, a name that needs no change is given first.
        listed.update({'a_b': ({'name': 'a_b'}, 'e'), 'x.y': ({'name': 'x.y'}, 'f'), 'x_y': ({'name': 'x_y'}, 'g')})
        self.store.keep_tool_list(server['id'], listed)
        names = self.registered(server['id'])
        self.assertEqual((names['a_b'], names['x_y'], names['x.y']), ('a_b_2', 'x_y', 'x_y_2'))
        # Gone from the list, its name is free again; read again, the others keep theirs.
        del listed['read.file']
        self.store.keep_tool_list(server['id'], listed)
        self.assertEqual(self.registered(server['id'])['read_file'], 'read_file_2')
        listed['read.file'] = ({'name': 'read.file'}, 'a')
        self.store.keep_tool_list(server['id'], listed)
        self.assertEqual(self.registered(server['id'])['read.file'], 'read_file')
        # Cut to fit 64 with the server's name; renamed longer, only a part too long for it is given another.
        long = 'l' * 70
        listed[long] = ({'name': long}, 'h')
        self.store.keep_tool_list(server['id'], listed)
        self.assertEqual(self.registered(server['id'])[long], 'l' * 60)
        self.store.update(server['id'], {'name': 'n' * 32})
        names = self.registered(server['id'])
        self.assertEqual((names[long], names['read_file']), ('l' * 30, 'read_file_2'))
        # S21 takes the names with the rows.
        self.store.update(server['id'], {'command': 'another-server'})
        self.assertEqual(self.registered(server['id']), {})


class MigrationTests(StoreCase):
    def version(self, path):
        with sqlite3.connect(path) as conn:
            return conn.execute('PRAGMA user_version').fetchone()[0]

    def test_a_new_database_has_the_columns_and_the_tool_list(self):
        self.assertEqual(self.version(self.path), SCHEMA_VERSION)
        with self.db._get_conn() as conn:
            table, = conn.execute("SELECT sql FROM sqlite_master WHERE name='mcp_server_tool_list'").fetchone()
            columns = {row['name']: (row['type'], row['notnull'], row['dflt_value'])
                       for row in conn.execute('PRAGMA table_info(mcp_servers)')}
        # Versions 24's and 25's columns where SQLite's ALTER TABLE puts them, and 24's index.
        self.assertEqual(table, mcp_servers.TOOL_LIST.replace(
            'accepted_at REAL,', 'accepted_at REAL, registered TEXT, accepted_definition TEXT,'))
        with self.db._get_conn() as conn:
            self.assertIsNotNone(conn.execute("SELECT 1 FROM sqlite_master WHERE name='mcp_server_tool_list_registered'")
                                 .fetchone())
        self.assertEqual((columns['is_required'], columns['model_answers']),
                         (('INTEGER', 1, '0'), ('INTEGER', 1, '0')))
        self.assertEqual((columns['contained'], columns['contained_folders'], columns['contained_network']),
                         (('INTEGER', 1, '0'), ('TEXT', 1, "'[]'"), ('INTEGER', 1, '1')))
        self.assertEqual(columns['roots'], ('INTEGER', 1, '0'))

    @staticmethod
    def kept_at(old) -> dict:
        """A stdio server written into an older store as its own columns stood (the store's code writes today's)."""
        with old._get_conn() as conn:
            conn.execute("INSERT INTO mcp_servers(id, name, transport, command, added_by, added_at, updated_at) "
                         "VALUES ('fs1', 'fs', 'stdio', 'fs-server', 'preferences', 1, 2)")
            conn.commit()
        return {'id': 'fs1'}

    def test_a_store_at_version_23_gives_each_kept_tool_its_name(self):
        self.db.close()
        for path in self.folder.glob('tureen.db*'):
            path.unlink()
        old = database_at(self.path, 23)
        server = self.kept_at(old)
        with old._get_conn() as conn:
            for tool in ('read.file', 'read_file', 'write'):
                conn.execute("INSERT INTO mcp_server_tool_list(server_id, tool, definition, fingerprint, accepted, "
                             "read_at) VALUES (?, ?, '{}', 'a', 'a', 1)", (server['id'], tool))
            conn.commit()
        old.close()
        upgraded = self.open()
        self.assertEqual((self.version(self.path), upgraded.upgraded_from), (SCHEMA_VERSION, 23))
        self.assertEqual({row['tool']: (row['registered'], row['mark']) for row in upgraded.servers.tool_list(server['id'])},
                         {'read.file': ('read_file_2', None), 'read_file': ('read_file', None), 'write': ('write', None)})
        upgraded.close()

    def test_a_store_at_version_24_keeps_each_accepted_definition_where_it_is_still_what_was_accepted(self):
        self.db.close()
        for path in self.folder.glob('tureen.db*'):
            path.unlink()
        old = database_at(self.path, 24)
        server = self.kept_at(old)
        with old._get_conn() as conn:
            for tool, fingerprint, accepted in (('same', 'a', 'a'), ('changed', 'b2', 'b'), ('new', 'c', None)):
                conn.execute("INSERT INTO mcp_server_tool_list(server_id, tool, definition, fingerprint, accepted, "
                             "read_at, registered) VALUES (?, ?, ?, ?, ?, 1, ?)",
                             (server['id'], tool, json.dumps({'name': tool, 'description': 'Said.'}), fingerprint,
                              accepted, tool))
            conn.commit()
        old.close()
        upgraded = self.open()
        self.assertEqual((self.version(self.path), upgraded.upgraded_from), (SCHEMA_VERSION, 24))
        self.assertEqual({row['tool']: (row['mark'], row['accepted_definition'])
                          for row in upgraded.servers.tool_list(server['id'])},
                         {'same': (None, {'name': 'same', 'description': 'Said.'}), 'changed': ('changed', None),
                          'new': ('new', None)})
        upgraded.close()

    def test_a_store_at_version_22_upgrades_and_keeps_its_rows(self):
        self.db.close()
        for path in self.folder.glob('tureen.db*'):
            path.unlink()
        old = database_at(self.path, 22)
        with old._get_conn() as conn:
            conn.execute("INSERT INTO mcp_servers(id, name, transport, command, environment, added_by, added_at, "
                         "updated_at) VALUES ('s1', 'kept', 'stdio', 'kept-server', '{\"A\": \"b\"}', 'preferences', "
                         "1, 2)")
            conn.execute("INSERT INTO mcp_server_tools(server_id, tool, is_enabled) VALUES ('s1', 'search', 0)")
            conn.commit()
        old.rules.add('mcp_tool', tool='search', server_id='s1')
        with old._get_conn() as conn:
            self.assertIsNone(conn.execute("SELECT 1 FROM sqlite_master WHERE name='mcp_server_tool_list'").fetchone())
        old.close()
        self.assertEqual(self.version(self.path), 22)
        upgraded = self.open()
        self.assertIn(f'.pre-v{SCHEMA_VERSION}-', upgraded.backup_path)
        self.assertEqual((self.version(self.path), self.version(upgraded.backup_path), upgraded.upgraded_from),
                         (SCHEMA_VERSION, 22, 22))
        kept = upgraded.servers.get('s1')
        self.assertEqual((kept['name'], kept['command'], kept['environment'], kept['is_required'],
                          kept['model_answers'], kept['added_at']), ('kept', 'kept-server', {'A': 'b'}, False, False, 1.0))
        self.assertEqual(len(upgraded.servers.tool_switches('s1')), 1)
        self.assertEqual(len(upgraded.rules.rules(kind='mcp_tool')), 1)
        self.assertEqual(upgraded.servers.tool_list('s1'), [])
        # The row keeps its place in the schema: the cascade from the server still runs.
        self.assertTrue(upgraded.servers.remove('s1'))
        self.assertEqual(upgraded.rules.rules(kind='mcp_tool'), [])
        upgraded.close()
        again = self.open()
        self.assertIsNone(again.backup_path)


class Logged(logging.Handler):
    """Every record logged anywhere, formatted, at any level."""

    def __init__(self):
        super().__init__(logging.DEBUG)
        self.lines: list = []

    def emit(self, record):
        self.lines.append(self.format(record))


class ServerCase(test_engine.EngineCase):
    mode = 'in-process'

    def open(self):
        if not hasattr(self, 'keys'):
            self.keys = MemoryKeys()
        runtime = Runtime(self.folder, credentials=self.keys, kinds=self.kinds.values()).start()
        self.addCleanup(runtime.stop)
        self.engine = runtime.engine
        self.db = runtime.context.storage.db
        return runtime

    def call(self, name, params=None):
        method = {value: key for key, value in own.CALLS.items()}[name]
        made = getattr(self.engine, name)(params) if params is not None else getattr(self.engine, name)()
        own.result(method, made)
        return made

    def told(self, notices, count):
        until(lambda: len([item for item in notices if item['method'] == own.SERVERS_CHANGED]) >= count, WAIT)
        return [item['params'] for item in notices if item['method'] == own.SERVERS_CHANGED]

    def logged(self):
        handler = Logged()
        root = logging.getLogger()
        level = root.level
        root.addHandler(handler)
        root.setLevel(logging.DEBUG)

        def restore():
            root.removeHandler(handler)
            root.setLevel(level)
        self.addCleanup(restore)
        return handler

    def stored(self):
        """Every row of the server tables, as text."""
        with self.db._get_conn() as conn:
            return json.dumps([[tuple(row) for row in conn.execute(f'SELECT * FROM {table}')]
                               for table in ('mcp_servers', 'mcp_server_tools', 'mcp_server_tool_list')])


class ServerCallTests(ServerCase):
    def test_a_server_of_each_transport_is_added_changed_and_removed_its_secrets_in_the_keyring_alone(self):
        logged = self.logged()
        notices = []
        self.engine.listen_changes(notices.append)
        answers = []
        stdio = self.call('add_server', {'name': 'notes', 'transport': 'stdio', 'command': 'notes-server',
                                         'arguments': ['--root', '/srv'], 'workingFolder': '/srv',
                                         'environment': {'NOTES_MODE': 'read', 'NOTES_TOKEN': {'secret': TOKEN}},
                                         'isRequired': True, 'trust': 'ask_writes', 'startSeconds': 90})
        http = self.call('add_server', {'name': 'tracker', 'transport': 'http', 'url': 'https://tracker.example/mcp',
                                        'headers': {'Authorization': {'secret': HEADER}, 'X-Team': 'blue'}})
        answers += [stdio, http]
        self.assertEqual((stdio['environment'], stdio['arguments'], stdio['workingFolder'], stdio['isRequired'],
                          stdio['modelAnswers'], stdio['isEnabled'], stdio['trust'], stdio['startSeconds'],
                          stdio['url'], stdio['addedBy'], stdio['protocolForm']),
                         ({'NOTES_MODE': 'read', 'NOTES_TOKEN': {'secret': True}}, ['--root', '/srv'], '/srv', True,
                          False, True, 'ask_writes', 90, None, 'preferences', None))
        self.assertEqual((http['headers'], http['command'], http['url']),
                         ({'Authorization': {'secret': True}, 'X-Team': 'blue'}, None, 'https://tracker.example/mcp'))
        self.assertEqual(self.keys.server_secrets, {(stdio['id'], 'environment', 'NOTES_TOKEN'): TOKEN,
                                                    (http['id'], 'headers', 'Authorization'): HEADER})
        answers.append(self.call('list_servers'))
        self.assertEqual([server['name'] for server in answers[-1]['servers']], ['notes', 'tracker'])
        got = self.call('get_server', {'name': 'Tracker'})
        answers.append(got)
        self.assertEqual((got['id'], got['tools']), (http['id'], []))
        self.assertIsNone(self.call('get_server', {'id': 'gone'}))
        # A change: the secret kept as it is, a new one kept, one made plain leaves the keyring.
        changed = self.call('update_server', {'id': stdio['id'], 'environment': {
            'NOTES_MODE': 'write', 'NOTES_TOKEN': {'secret': True}, 'NOTES_KEY': {'secret': 'k-2'}}})
        answers.append(changed)
        self.assertFalse(changed['reset'])
        self.assertEqual(changed['server']['environment'], {'NOTES_MODE': 'write', 'NOTES_TOKEN': {'secret': True},
                                                            'NOTES_KEY': {'secret': True}})
        self.assertEqual(self.keys.server_secrets[(stdio['id'], 'environment', 'NOTES_KEY')], 'k-2')
        changed = self.call('update_server', {'id': stdio['id'], 'environment': {'NOTES_TOKEN': 'plain now'}})
        self.assertEqual(changed['server']['environment'], {'NOTES_TOKEN': 'plain now'})
        self.assertEqual(set(self.keys.server_secrets), {(http['id'], 'headers', 'Authorization')})
        changed = self.call('update_server', {'id': http['id'], 'url': 'https://tracker.example/v2', 'isEnabled': False})
        answers.append(changed)
        self.assertTrue(changed['reset'])
        self.assertEqual((changed['server']['url'], changed['server']['isEnabled'], changed['server']['headers']),
                         ('https://tracker.example/v2', False, {'Authorization': {'secret': True}, 'X-Team': 'blue'}))
        # Nowhere but the keyring: not in a row, an answer or a log line.
        for secret in (TOKEN, HEADER, 'k-2'):
            self.assertNotIn(secret, self.stored())
            self.assertNotIn(secret, json.dumps(answers))
            self.assertNotIn(secret, '\n'.join(logged.lines))
        self.assertEqual(self.call('remove_server', {'id': http['id']}), {'removed': True})
        self.assertEqual(self.call('remove_server', {'id': http['id']}), {'removed': False})
        self.assertEqual(self.call('remove_server', {'id': stdio['id']}), {'removed': True})
        self.assertEqual(self.keys.server_secrets, {})
        self.assertEqual(self.call('list_servers')['servers'], [])
        self.assertEqual(self.told(notices, 7), [{'serverIds': [server_id]} for server_id in
                                                 (stdio['id'], http['id'], stdio['id'], stdio['id'], http['id'],
                                                  http['id'], stdio['id'])])

    def test_a_stdio_server_s_sandbox_is_given_resolved_shown_and_refused_in_words(self):
        """WP-188: `contained` and `containedFolders` given and shown, each folder resolved; a folder the sandbox may
        not show refused in words; the folders suggested for the command; and whether servers can run in a sandbox
        here, from the check the daemon made for them (none here: not known yet)."""
        outside = tempfile.TemporaryDirectory(prefix='tureen-sandbox-')
        self.addCleanup(outside.cleanup)
        docs = os.path.join(outside.name, 'docs')
        os.mkdir(docs)
        os.symlink(docs, os.path.join(outside.name, 'link'))
        made = self.call('add_server', {'name': 'notes', 'transport': 'stdio', 'command': 'notes-server',
                                        'contained': True, 'containedFolders': [
                                            {'path': os.path.join(outside.name, 'link'), 'write': True}]})
        self.assertEqual((made['contained'], made['containedFolders'], made['suggestedFolders']),
                         (True, [{'path': os.path.realpath(docs), 'write': True}], []))
        listed = self.call('list_servers')
        self.assertEqual(listed['sandbox'], {'available': False,
                                             'why': 'Whether servers can run in a sandbox here is not known yet.'})
        self.engine.server_containment = contain.Check(contain.CONTAINED)
        self.assertEqual(self.call('list_servers')['sandbox'], {'available': True})
        self.engine.server_containment = contain.Check(contain.ASK_BY_RULE, contain.MISSING)
        self.assertIn('bubblewrap is not installed', self.call('list_servers')['sandbox']['why'])
        for path, words in (('/', 'The whole file system cannot be granted'),
                            (self.folder, 'which the sandbox keeps from the server'),
                            (os.path.join(outside.name, 'missing'), 'There is no folder at'),
                            ('/proc/self', 'which the sandbox keeps from the server')):
            with self.subTest(path=path), self.assertRaises(InvalidParamsError) as refused:
                self.call('update_server', {'id': made['id'], 'containedFolders': [{'path': path, 'write': False}]})
            self.assertIn(words, str(refused.exception))
        with self.assertRaises(InvalidParamsError) as refused:
            self.call('add_server', {'name': 'web', 'transport': 'http', 'url': 'https://web.example/mcp',
                                     'contained': True})
        self.assertIn('Only a server started over stdio can run in a sandbox.', str(refused.exception))
        changed = self.call('update_server', {'id': made['id'], 'contained': False})
        self.assertEqual((changed['server']['contained'], changed['reset']), (False, False))

    def test_a_sandbox_s_network_is_given_and_shown_on_to_begin_with(self):
        """WP-224: `containedNetwork`, on unless given, through add, update, get and list; true or false only."""
        made = self.call('add_server', {'name': 'notes', 'transport': 'stdio', 'command': 'notes-server',
                                        'contained': True})
        self.assertIs(made['containedNetwork'], True)
        off = self.call('add_server', {'name': 'quiet', 'transport': 'stdio', 'command': 'quiet-server',
                                       'contained': True, 'containedNetwork': False})
        self.assertIs(off['containedNetwork'], False)
        self.assertIs(self.db.servers.get(off['id'])['contained_network'], False)
        listed = self.call('list_servers')['servers']
        self.assertEqual({server['name']: server['containedNetwork'] for server in listed},
                         {'notes': True, 'quiet': False})
        changed = self.call('update_server', {'id': made['id'], 'containedNetwork': False})
        self.assertEqual((changed['server']['containedNetwork'], changed['reset']), (False, False))
        self.assertIs(self.call('get_server', {'id': made['id']})['containedNetwork'], False)
        self.assertIs(self.call('update_server', {'id': off['id'], 'containedNetwork': True})['server'][
            'containedNetwork'], True)
        with self.assertRaises(InvalidParamsError):
            self.engine.update_server({'id': made['id'], 'containedNetwork': 'off'})
        self.assertIs(self.db.servers.get(made['id'])['contained_network'], False)

    def test_telling_a_run_s_folders_is_given_and_shown_off_to_begin_with(self):
        """WP-232: `roots`, off unless given, through add, update, get and list; true or false only."""
        made = self.call('add_server', {'name': 'notes', 'transport': 'stdio', 'command': 'notes-server'})
        self.assertIs(made['roots'], False)
        told = self.call('add_server', {'name': 'far', 'transport': 'http', 'url': 'https://far.example/mcp',
                                        'roots': True})
        self.assertIs(told['roots'], True)
        self.assertIs(self.db.servers.get(told['id'])['roots'], True)
        listed = self.call('list_servers')['servers']
        self.assertEqual({server['name']: server['roots'] for server in listed}, {'notes': False, 'far': True})
        changed = self.call('update_server', {'id': made['id'], 'roots': True})
        self.assertEqual((changed['server']['roots'], changed['reset']), (True, False))
        self.assertIs(self.call('get_server', {'id': made['id']})['roots'], True)
        for given in ('on', 1, None):
            with self.subTest(given=given), self.assertRaises(InvalidParamsError):
                self.engine.update_server({'id': made['id'], 'roots': given})
        with self.assertRaises(InvalidParamsError):
            self.engine.add_server({'name': 'other', 'transport': 'stdio', 'command': 'x', 'roots': 'yes'})
        self.assertIs(self.db.servers.get(made['id'])['roots'], True)
        self.assertNotIn('other', {server['name'] for server in self.call('list_servers')['servers']})

    def test_a_server_that_does_not_fit_is_refused_in_words_quoting_no_secret(self):
        logged = self.logged()
        made = self.call('add_server', {'name': 'notes', 'transport': 'stdio', 'command': 'notes-server'})
        for params, path, words in (
                ({'name': 'tureen', 'transport': 'stdio', 'command': 'x'}, ['name'], 'Tureen’s own'),
                ({'name': 'Notes', 'transport': 'stdio', 'command': 'x'}, ['name'], 'already named notes'),
                ({'name': 'web', 'transport': 'stdio', 'environment': {'TOKEN': {'secret': TOKEN}}}, ['command'],
                 'needs a command'),
                ({'name': 'web', 'transport': 'http', 'url': 'https://a.example', 'command': 'x',
                  'headers': {'Authorization': {'secret': HEADER}}}, ['command'], 'one reached over HTTP'),
                ({'name': 'web', 'transport': 'stdio', 'command': 'x', 'environment': {'TOKEN': {'secret': True}}},
                 ['environment', 'TOKEN'], 'No secret is kept for TOKEN; enter its value.')):
            with self.subTest(params=params):
                with self.assertRaises(InvalidParamsError) as raised:
                    self.engine.add_server(params)
                self.assertIn(words, raised.exception.message)
                self.assertEqual(raised.exception.data, {'path': path})
        # Params that break the call's schema are refused without quoting what was sent.
        with self.assertRaises(InvalidParamsError) as raised:
            self.engine.update_server({'id': made['id'], 'environment': {'TOKEN': {'secret': TOKEN, 'more': HEADER}}})
        self.assertEqual(raised.exception.data['path'][:2], ['environment', 'TOKEN'])
        for secret in (TOKEN, HEADER):
            self.assertNotIn(secret, raised.exception.message)
            self.assertNotIn(secret, '\n'.join(logged.lines))
        with self.assertRaises(ServerNotFoundError):
            self.engine.update_server({'id': 'gone', 'trust': 'ask'})
        self.assertEqual(self.keys.server_secrets, {})
        self.assertEqual([server['name'] for server in self.call('list_servers')['servers']], ['notes'])

    def test_a_keyring_that_refuses_keeps_nothing_and_says_so(self):
        kept = self.call('add_server', {'name': 'kept', 'transport': 'http', 'url': 'https://a.example/mcp',
                                        'headers': {'Authorization': {'secret': HEADER}}})
        self.keys.unavailable = True
        with self.assertRaises(CredentialRefusedError) as raised:
            self.engine.add_server({'name': 'web', 'transport': 'http', 'url': 'https://b.example/mcp',
                                    'headers': {'Authorization': {'secret': TOKEN}}})
        self.assertIn('Unlock the keyring and retry', raised.exception.message)
        self.assertIsNone(self.call('get_server', {'name': 'web'}))
        # A server with no secret needs no keyring: it is added and removed.
        plain = self.call('add_server', {'name': 'plain', 'transport': 'stdio', 'command': 'plain'})
        self.assertEqual(self.call('remove_server', {'id': plain['id']}), {'removed': True})
        # One whose secret the keyring will not remove is kept.
        with self.assertRaises(CredentialRefusedError):
            self.engine.remove_server({'id': kept['id']})
        self.assertIsNotNone(self.call('get_server', {'id': kept['id']}))
        self.assertEqual(self.keys.server_secrets, {(kept['id'], 'headers', 'Authorization'): HEADER})
        self.keys.unavailable = False
        self.assertEqual(self.call('remove_server', {'id': kept['id']}), {'removed': True})
        self.assertEqual(self.keys.server_secrets, {})

    def test_a_changed_address_removes_its_rules_and_tools_and_says_so(self):
        made = self.call('add_server', {'name': 'tracker', 'transport': 'http', 'url': 'https://a.example/mcp'})
        store = self.db.servers
        self.db.rules.add('mcp_tool', tool='search', server_id=made['id'])
        store.set_tool(made['id'], 'search', True, 'never_ask')
        store.keep_tool_list(made['id'], {'search': ({'name': 'search'}, 'f'), 'new': ({'name': 'new'}, 'g')})
        store.accept(made['id'], ['search'])
        store.remember_form(made['id'], '2026-07-28', at=100.0)
        got = self.call('get_server', {'id': made['id']})
        self.assertEqual((got['protocolForm'], got['protocolProbedAt']), ('2026-07-28', '1970-01-01T00:01:40.000Z'))
        self.assertEqual(got['tools'], [{'name': 'new', 'mark': 'new', 'leftOut': None, 'isEnabled': None, 'trust': None,
                                         'title': 'new', 'description': '', 'readOnly': False},
                                        {'name': 'search', 'mark': None, 'leftOut': None, 'isEnabled': True,
                                         'trust': 'never_ask', 'title': 'search', 'description': '',
                                         'readOnly': False}])
        self.assertFalse(self.call('update_server', {'id': made['id'], 'trust': 'never_ask'})['reset'])
        self.assertEqual(len(self.call('list_rules', {'kind': 'mcp_tool'})['rules']), 1)
        self.assertTrue(self.call('update_server', {'id': made['id'], 'url': 'https://b.example/mcp'})['reset'])
        got = self.call('get_server', {'id': made['id']})
        self.assertEqual((got['protocolForm'], got['protocolProbedAt'], got['tools'], got['trust']),
                         (None, None, [], 'never_ask'))
        self.assertEqual(self.call('list_rules', {'kind': 'mcp_tool'})['rules'], [])


EXCLUDED: dict = {}
engine_modes.over_socket(globals(), ServerCase, EXCLUDED)


class ServerAccessTests(ServerCase):
    """Over the socket alone: what a command and a marked connection may do."""

    def connect(self, marked, kind):
        folder = tempfile.mkdtemp(prefix='tc')
        self.addCleanup(shutil.rmtree, folder, True)
        path = os.path.join(folder, 's')
        server = Server(path, EngineService(self.engine, f'unix:{path}', '0.0-test'),
                        marks=lambda _sock: marked).start()
        self.addCleanup(server.stop)
        checker = Checker()
        made = EngineClient(Connection.open(path, hello('test', '0', kind), tap=checker))
        self.addCleanup(made.close)
        return made, checker

    def test_a_command_and_a_marked_connection_may_read_and_are_refused_every_write(self):
        made = self.engine.add_server({'name': 'notes', 'transport': 'stdio', 'command': 'notes-server',
                                       'environment': {'TOKEN': {'secret': TOKEN}}})
        for marked, kind, data in ((False, 'command', None), (True, 'command', {'reason': 'marked'}),
                                   (True, 'window', {'reason': 'marked'})):
            with self.subTest(marked=marked, kind=kind):
                client, checker = self.connect(marked, kind)
                self.assertEqual([server['id'] for server in client.list_servers()['servers']], [made['id']])
                self.assertEqual(client.get_server({'name': 'notes'})['environment'], {'TOKEN': {'secret': True}})
                for call, params in (('add_server', {'name': 'web', 'transport': 'http', 'url': 'https://a.example'}),
                                     ('update_server', {'id': made['id'], 'command': 'other'}),
                                     ('remove_server', {'id': made['id']})):
                    with self.assertRaises(ClientNotPermittedError) as raised:
                        getattr(client, call)(params)
                    self.assertEqual(raised.exception.data, data)
                checker.assertClean(self)
        self.assertEqual([(server['id'], server['command']) for server in self.engine.list_servers()['servers']],
                         [(made['id'], 'notes-server')])
        self.assertEqual(set(self.keys.server_secrets), {(made['id'], 'environment', 'TOKEN')})


class ServerDaemonTests(test_daemon.DaemonCase):
    """A daemon of its own, with its keys in memory: the window keeps a server with a secret, which is in no line of
    the daemon's log; a command is refused the write."""

    def test_a_window_keeps_a_server_whose_secret_is_in_no_log_line(self):
        window = self.attach(grace=0.5, kind='window')
        found = self.state(window)
        made = window.call('servers/add', {'name': 'tracker', 'transport': 'http', 'url': 'https://a.example/mcp',
                                           'headers': {'Authorization': {'secret': HEADER}}}, WAIT)
        own.result('servers/add', made)
        self.assertEqual(made['headers'], {'Authorization': {'secret': True}})
        command = self.attach(grace=0.5)
        listed = command.call('servers/list', {}, WAIT)
        self.assertEqual([server['id'] for server in listed['servers']], [made['id']])
        with self.assertRaises(EngineError) as raised:
            command.call('servers/remove', {'id': made['id']}, WAIT)
        self.assertEqual(raised.exception.code, ClientNotPermittedError.code)
        self.assertEqual(window.call('servers/remove', {'id': made['id']}, WAIT), {'removed': True})
        with open(found['log'], encoding='utf-8') as file:
            logged = file.read()
        self.assertNotIn(HEADER, logged)
        self.assertNotIn(HEADER, json.dumps([made, listed]))
        self.assertNotIn(HEADER, test_daemon.cmdline(found['pid']))


if __name__ == '__main__':
    unittest.main()
