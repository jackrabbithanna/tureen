"""Importing the settings file (WP-228), in both forms of the engine (`engine_modes`) and headless: a file is checked
whole before anything of it is applied, and refused with nothing changed; what an import sets at once is only what
its descriptors say `apply`; every other thing that would change waits, with how it is now and what it becomes, for
a window to confirm it, each kind added and changed; a confirmation applies each change through its call, recorded as
an import of the file's name, refuses what is not importable here or names what is not here, by name, and goes on;
nothing is removed; a secret never comes out of a marker or into an answer; a server arrives off, a change switches
one off, and one keeping a secret is never moved to another address or program; a rule that refuses is never made one
that allows; a folder is shown by its real path and granted only where it is a folder Preferences would grant without
asking twice, and never in the Flatpak; a file over a bound is refused whole; imports wait in memory, at most eight,
are let go once nothing of them is left, are listed to a window alone and told to it once; a change that is not as it
was listed, or that fails, is refused alone; and a file exported, imported into an empty
store and confirmed exports again as it was, but for what the file cannot carry. Keys are kept in memory
(`host_kit.MemoryKeys`); no host, server or model is reached."""
import copy
import json
import os
import shutil
import tempfile
import threading
import unittest
import uuid
from unittest.mock import patch

import engine_modes
from engine_kind import WAIT
from host_kit import MemoryKeys
from src import flatpak, settings_changes, settings_file
from src.engine import own
from src.engine.calls import EngineService
from src.engine.client import EngineClient
from src.engine.connection import Connection, hello
from src.engine.errors import (ArtifactNotFoundError, ClientNotPermittedError, ImportNotFoundError,
                               ImportRefusedError, InvalidParamsError)
from src.engine.server import Server
from src.engine.settings_import import MOST_WAITING
from src.runtime import Runtime
from src.settings_registry import default_registry
from test_settings_file import SECRETS, SettingsFileCase
from test_socket import Checker
from test_tureen_tools import add_collection

FILE = 'tureen-settings.json'
MARKER = {'secret': True}
KEY = 'sk-import-planted-0c3e'
ENV_SECRET = 'env-import-secret-77a1'
FOLDER_SECRET = 'folder-import-secret-4d2b'
PLANTED = (KEY, ENV_SECRET, FOLDER_SECRET, *SECRETS)


def place(document, member, **named):
    """The id of the entry of `member` whose fields are those `named`: its place in the file."""
    for index, entry in enumerate(document[member]):
        if all(entry.get(name) == value for name, value in named.items()):
            return f'{member}[{index + 1}]'
    raise AssertionError(f'No entry of {member} is {named}')


class ImportCase(SettingsFileCase):
    """What a test imports with, beside what `SettingsFileCase` exports with."""

    def setUp(self):
        super().setUp()
        self.other = self.place('other')

    def restart(self):
        runtime = super().restart()
        self.db.folders.environ = {'HOME': self.home}
        return runtime

    @property
    def inner(self):
        return getattr(self.engine, 'inner', self.engine)

    def stored(self, data: bytes) -> str:
        """An artifact of `data`, as a client's upload leaves one, written to the store whatever its size."""
        inner = self.inner
        file = inner.artifact_store.write(data, 'application/json')
        return inner.write(lambda: inner.artifact_store.add(file))['id']

    def imported(self, document, engine=None, filename=FILE) -> dict:
        """`settings/import` of `document` (bytes as they are, else its JSON) through `engine` (the case's
        without), its result held to the call's schema."""
        data = document if isinstance(document, bytes) else json.dumps(document).encode('utf-8')
        made = (engine or self.engine).import_settings({'artifactId': self.stored(data), 'filename': filename})
        own.result('settings/import', made)
        return made

    def confirmed(self, import_id, accept, engine=None) -> dict:
        made = (engine or self.engine).confirm_import({'importId': import_id, 'accept': accept})
        own.result('settings/confirmImport', made)
        return made

    def members(self, engine=None) -> dict:
        """What the stores hold, as the settings file writes it: its members."""
        document = json.loads(self.export(engine)[1])
        return {name: document[name] for name in settings_file.MEMBERS}

    def document(self, **members) -> dict:
        """A settings file of the stores as they are, with `members` in place of theirs."""
        made = json.loads(self.export()[1])
        made.update(members)
        return made

    def connect(self, marked=False, kind='command'):
        """A connection of `kind` to this engine over a socket of its own; marked, as a command the agent started."""
        folder = tempfile.mkdtemp(prefix='tc')
        self.addCleanup(shutil.rmtree, folder, True)
        path = os.path.join(folder, 's')
        server = Server(path, EngineService(self.inner, f'unix:{path}', '0.0-test'),
                        marks=lambda _sock: marked).start()
        self.addCleanup(server.stop)
        checker = Checker()
        client = EngineClient(Connection.open(path, hello('test', '0', kind), tap=checker))
        self.addCleanup(client.close)
        return client, checker

    def heard(self, client) -> list:
        """`client`'s change notices from now on (`engine_modes.heard`, its fence told by the engine itself)."""
        fence = {'method': own.SETTINGS_CHANGED, 'params': {'keys': [f'test.fence.{uuid.uuid4()}']}}
        found: list = []
        passed = threading.Event()

        def deliver(notice):
            if passed.is_set():
                found.append(notice)
            elif notice == fence:
                passed.set()
        client.listen_changes(deliver)
        self.inner._changed(fence['method'], fence['params'])
        if not passed.wait(WAIT):
            raise AssertionError('The fence was not told')
        return found

    def base(self):
        """A host, a server, a folder, a setting, a rule, a profile's allowed models and a role: what the table's
        changes change. Their ids, by name."""
        engine, store = self.engine, self.db.settings
        plain = engine.add_host({'name': 'Plain', 'url': 'http://127.0.0.1:9', 'provider': 'ollama'})
        server = engine.add_server({'name': 'local-files', 'transport': 'stdio', 'command': '/bin/true',
                                    'environment': {'MODE': 'plain'}, 'isEnabled': False})
        folder = engine.add_folder({'path': self.work, 'trust': 'ask'})
        engine.set_setting({'key': 'limits.max_turns', 'value': 5})
        self.db.rules.add('tool', tool='list_files', added_by='preferences')
        store.set_allowed_models('cli', [(plain['id'], None)])
        store.add_role('poet', 'chat')
        return {'Plain': plain['id'], 'local-files': server['id'], 'folder': folder['id']}


class TableTests(ImportCase):
    def test_each_kind_added_and_changed_waits_for_a_window_and_a_window_applies_it_as_an_import(self):
        self.base()
        studio = {'name': 'Studio', 'provider': 'lmstudio'}
        plain = {'name': 'Plain', 'provider': 'ollama'}
        document = self.document()
        hosts = document['hosts']
        next(host for host in hosts if host['name'] == 'Plain')['paid'] = True
        hosts.append({**studio, 'shortName': None, 'url': 'http://127.0.0.1:8', 'isDefault': False, 'paid': False})
        servers = document['mcpServers']
        servers[0]['trust'] = 'ask_writes'
        servers.append({'name': 'notes', 'transport': 'stdio', 'command': '/bin/true', 'isEnabled': True})
        document['folders'][0]['trust'] = 'read_only'
        document['folders'].append({'path': self.other, 'trust': 'trusted'})
        document['settings'] = [{'key': 'limits.max_turns', 'profile': '', 'value': 3},
                                {'key': 'agent.command_seconds', 'profile': '', 'value': 60}]
        document['rules'][0]['effect'] = 'deny'
        document['rules'].append({'kind': 'command', 'effect': 'allow', 'profile': '', 'prefix': ['ls']})
        cli = next(entry for entry in document['allowedModels'] if entry['profile'] == 'cli')
        cli['models'].append({'host': studio, 'model': 'm1'})
        document['roles'] = [{'name': 'poet', 'kind': 'chat', 'binding': {'host': plain, 'model': 'poem-model'}},
                             {'name': 'critic', 'kind': 'decision', 'binding': None}]
        before = self.members()
        command, checker = self.connect()
        made = self.imported(document, command)
        checker.assertClean(self)
        # Nothing applied: the store is as it was.
        self.assertEqual(made['applied'], [])
        self.assertEqual(self.members(), before)
        waiting = {change['id']: change for change in made['waiting']}
        expected = {
            place(document, 'hosts', name='Plain'): ('host', 'change', plain, {'paid': False}, {'paid': True}),
            place(document, 'hosts', name='Studio'): (
                'host', 'add', studio, None,
                {**studio, 'shortName': None, 'url': 'http://127.0.0.1:8', 'isDefault': False, 'paid': False}),
            place(document, 'mcpServers', name='local-files'): (
                'server', 'change', {'name': 'local-files'}, {'trust': 'ask'}, {'trust': 'ask_writes'}),
            place(document, 'mcpServers', name='notes'): (
                'server', 'add', {'name': 'notes'}, None,
                {'name': 'notes', 'transport': 'stdio', 'command': '/bin/true'}),
            place(document, 'folders', path=self.work): (
                'folder', 'change', {'path': self.work}, {'trust': 'ask'}, {'trust': 'read_only'}),
            place(document, 'folders', path=self.other): (
                'folder', 'add', {'path': self.other}, None, {'path': self.other, 'trust': 'trusted'}),
            'settings[1]': ('setting', 'change', {'key': 'limits.max_turns', 'profile': ''}, {'value': 5},
                            {'value': 3}),
            'settings[2]': ('setting', 'add', {'key': 'agent.command_seconds', 'profile': ''}, None, {'value': 60}),
            'rules[1]': ('rule', 'change', {'kind': 'tool', 'profile': '', 'tool': 'list_files', 'host': None,
                                            'model': None}, {'effect': 'allow'}, {'effect': 'deny'}),
            'rules[2]': ('rule', 'add', {'kind': 'command', 'profile': '', 'prefix': ['ls']}, None,
                         {'kind': 'command', 'effect': 'allow', 'profile': '', 'prefix': ['ls']}),
            place(document, 'allowedModels', profile='cli'): (
                'allowedModels', 'change', {'profile': 'cli'}, {'models': [{'host': plain, 'model': None}]},
                {'models': [{'host': plain, 'model': None}, {'host': studio, 'model': 'm1'}]}),
            'roles[1]': ('role', 'change', {'name': 'poet', 'kind': 'chat'}, {'binding': None},
                         {'binding': {'host': plain, 'model': 'poem-model'}}),
            'roles[2]': ('role', 'add', {'name': 'critic', 'kind': 'decision'}, None, {'binding': None}),
        }
        self.assertEqual({change_id: (change['kind'], change['action'], change['named'], change['now'],
                                      change['becomes']) for change_id, change in waiting.items()}, expected)
        self.assertTrue(all(change['importable'] for change in waiting.values()))
        # The allowed model names a host the file adds: it says so.
        self.assertEqual(waiting[place(document, 'allowedModels', profile='cli')]['needs'],
                         [{'host': studio, 'inFile': True}])
        # The order a confirmation applies them in: hosts first, roles last.
        self.assertEqual([change['kind'] for change in made['waiting']],
                         sorted((change['kind'] for change in made['waiting']), key=settings_changes.KINDS.index))
        # A command may import, not confirm.
        with self.assertRaises(ClientNotPermittedError):
            command.confirm_import({'importId': made['importId'], 'accept': list(waiting)}, WAIT)
        self.assertEqual(self.members(), before)
        done = self.confirmed(made['importId'], list(waiting))
        self.assertEqual((sorted(done['applied']), done['refused'], done['unchanged']), (sorted(waiting), [], []))
        after = self.members()
        self.assertTrue(next(host for host in after['hosts'] if host['name'] == 'Plain')['paid'])
        self.assertIn('Studio', [host['name'] for host in after['hosts']])
        self.assertEqual({server['name']: server['trust'] for server in after['mcpServers']},
                         {'local-files': 'ask_writes', 'notes': 'ask'})
        self.assertEqual({folder['path']: folder['trust'] for folder in after['folders']},
                         {self.work: 'read_only', self.other: 'trusted'})
        self.assertEqual([(rule['kind'], rule['effect']) for rule in after['rules']],
                         [('tool', 'deny'), ('command', 'allow')])
        self.assertEqual(next(entry for entry in after['allowedModels'] if entry['profile'] == 'cli')['models'],
                         [{'host': plain, 'model': None}, {'host': studio, 'model': 'm1'}])
        self.assertEqual({role['name']: role['binding'] for role in after['roles']},
                         {'poet': {'host': plain, 'model': 'poem-model'}, 'critic': None})
        # Each recorded as an import of the file, where its store records how a thing arrived.
        settings = {row['key']: row for row in self.db.settings.rows()}
        for key in ('limits.max_turns', 'agent.command_seconds'):
            self.assertEqual((settings[key]['set_by'], settings[key]['set_ref']), ('import', FILE))
        servers = {row['name']: row for row in self.db.servers.servers()}
        self.assertEqual((servers['notes']['added_by'], servers['notes']['added_ref']), ('import', FILE))
        folders = {row['path']: row for row in self.db.folders.folders()}
        self.assertEqual((folders[self.other]['added_by'], folders[self.other]['added_ref']), ('import', FILE))
        self.assertEqual([(rule['added_by'], rule['added_ref']) for rule in self.db.rules.rules()],
                         [('import', FILE), ('import', FILE)])
        cli_rows = self.db.settings.allowed_models('cli')
        self.assertEqual([(row['added_by'], row['added_ref']) for row in cli_rows],
                         [('preferences', None), ('import', FILE)])
        # The import is gone.
        with self.assertRaises(ImportNotFoundError):
            self.confirmed(made['importId'], [])
        self.assertEqual(self.engine.waiting_imports()['imports'], [])

    def test_a_command_s_import_sets_what_applies_at_once_and_leaves_each_limit_waiting(self):
        command, checker = self.connect()
        self.engine.set_setting({'key': 'notify.run_finished', 'value': False})
        document = self.document(settings=[
            {'key': 'notify.reply_finished', 'profile': '', 'value': True},
            {'key': 'notify.run_finished', 'profile': '', 'value': False},  # as it is stored: no change
            {'key': 'limits.max_turns', 'profile': '', 'value': 60},  # tighter than none, a terminal's looser
            {'key': 'limits.max_tool_calls', 'profile': 'cli', 'value': 5},  # tighter than 100
            {'key': 'activity.record_commands', 'profile': '', 'value': False},  # hides what commands do: waits
            {'key': 'limits.max_minutes', 'profile': '', 'value': 30}])  # a limit, tighter than none: waits
        made = self.imported(document, command)
        checker.assertClean(self)
        self.assertEqual(made['applied'], [{'key': 'notify.reply_finished', 'profile': '', 'value': True}])
        self.assertEqual(self.db.settings.rows('notify.run_finished')[0]['set_by'], 'preferences')
        rows = {(row['key'], row['profile']): row for row in self.db.settings.rows()}
        self.assertEqual((rows[('notify.reply_finished', '')]['value'], rows[('notify.reply_finished', '')]['set_by'],
                          rows[('notify.reply_finished', '')]['set_ref']), (True, 'import', FILE))
        self.assertNotIn(('limits.max_turns', ''), rows)
        self.assertNotIn(('limits.max_tool_calls', 'cli'), rows)
        self.assertNotIn(('activity.record_commands', ''), rows)
        self.assertNotIn(('limits.max_minutes', ''), rows)
        self.assertEqual([(change['id'], change['action'], change['becomes']) for change in made['waiting']],
                         [('settings[3]', 'add', {'value': 60}), ('settings[4]', 'add', {'value': 5}),
                          ('settings[5]', 'add', {'value': False}), ('settings[6]', 'add', {'value': 30})])
        self.assertIsNotNone(made['importId'])
        # A file with nothing that waits keeps no import.
        again = self.imported(self.document(settings=[{'key': 'notify.approval', 'profile': '', 'value': False}]),
                              command)
        self.assertEqual((again['waiting'], again['importId']), ([], None))
        self.assertEqual(self.db.settings.rows('notify.approval')[0]['value'], False)

    def test_a_command_the_agent_started_may_not_import(self):
        marked, checker = self.connect(marked=True)
        before = self.members()
        with self.assertRaises(ClientNotPermittedError):
            self.imported(self.document(settings=[{'key': 'notify.approval', 'profile': '', 'value': False}]),
                          marked)
        with self.assertRaises(ClientNotPermittedError):
            marked.waiting_imports({}, WAIT)
        checker.assertClean(self)
        self.assertEqual(self.members(), before)

    def test_nothing_the_file_does_not_name_is_removed(self):
        ids = self.fill()
        before = self.members()
        studio = {'name': 'Studio', 'provider': 'lmstudio'}
        document = self.document(
            settings=[{'key': 'limits.max_turns', 'profile': '', 'value': 7}],
            rules=[{'kind': 'command', 'effect': 'deny', 'profile': '', 'prefix': ['rm']}],
            allowedModels=[{'profile': 'mcp', 'models': [{'host': None, 'model': None}]},
                           {'profile': 'cli', 'models': []}],
            roles=[{'name': 'writer', 'kind': 'chat', 'binding': None}],
            hosts=[{**studio, 'shortName': None, 'url': 'http://127.0.0.1:8', 'isDefault': False, 'paid': False}],
            mcpServers=[], folders=[])
        made = self.imported(document)
        # An empty list adds nothing; a binding of none changes nothing.
        self.assertEqual(sorted(change['id'] for change in made['waiting']),
                         ['allowedModels[1]', 'hosts[1]', 'rules[1]', 'settings[1]'])
        done = self.confirmed(made['importId'], [change['id'] for change in made['waiting']])
        self.assertEqual(done['refused'], [])
        after = self.members()
        for member in ('hosts', 'rules', 'roles', 'mcpServers', 'folders'):
            with self.subTest(member=member):
                self.assertEqual([entry for entry in after[member] if entry not in before[member]],
                                 {'hosts': [{**studio, 'shortName': 'studio', 'url': 'http://127.0.0.1:8',
                                             'isDefault': False, 'paid': False, 'refusalFallback': True,
                                             'cacheHour': False, 'keepNothing': False, 'noTraining': False,
                                             'region': None, 'maxInputPrice': None, 'maxOutputPrice': None}],
                                  'rules': [document['rules'][0]]}.get(member, []))
                self.assertEqual([entry for entry in before[member] if entry not in after[member]], [])
        allowed = {entry['profile']: entry['models'] for entry in after['allowedModels']}
        self.assertEqual(allowed['mcp'], [{'host': {'name': 'Locked', 'provider': 'ollama'}, 'model': 'locked-model'},
                                          {'host': None, 'model': None}])
        self.assertEqual(allowed['cli'], {entry['profile']: entry['models']
                                          for entry in before['allowedModels']}['cli'])
        self.assertEqual(self.db.settings.role('writer')['host_id'], ids['Router'])


class RefusalFallbackTests(ImportCase):
    """A host's switch for another model answering a declined request (WP-245) travels as its other values do."""

    def test_the_switch_is_exported_imported_as_a_change_and_a_file_without_it_changes_nothing(self):
        ids = self.base()
        document = self.document()
        entry = next(host for host in document['hosts'] if host['name'] == 'Plain')
        self.assertIs(entry['refusalFallback'], True)
        entry['refusalFallback'] = False
        made = self.imported(document)
        change, = made['waiting']
        self.assertEqual((change['kind'], change['action'], change['named'], change['now'], change['becomes']),
                         ('host', 'change', {'name': 'Plain', 'provider': 'ollama'}, {'refusalFallback': True},
                          {'refusalFallback': False}))
        done = self.confirmed(made['importId'], [change['id']])
        self.assertEqual(done['applied'], [change['id']])
        self.assertIs(self.engine.get_host({'id': ids['Plain']})['refusalFallback'], False)
        self.assertIs(next(host for host in self.members()['hosts'] if host['name'] == 'Plain')['refusalFallback'],
                      False)
        # A file made before the switch was kept says nothing of it: the host keeps its own, and nothing waits.
        document = self.document()
        for host in document['hosts']:
            del host['refusalFallback']
        settings_file.check(document)
        self.assertEqual(self.imported(document)['waiting'], [])
        self.assertIs(self.engine.get_host({'id': ids['Plain']})['refusalFallback'], False)
        # A host the file adds takes it as it is written.
        document = self.document()
        document['hosts'].append({'name': 'Studio', 'provider': 'lmstudio', 'shortName': None,
                                  'url': 'http://127.0.0.1:8', 'isDefault': False, 'paid': False,
                                  'refusalFallback': False})
        made = self.imported(document)
        added, = made['waiting']
        self.assertEqual(added['becomes']['refusalFallback'], False)
        self.confirmed(made['importId'], [added['id']])
        studio = next(host for host in self.engine.list_hosts()['hosts'] if host['name'] == 'Studio')
        self.assertIs(studio['refusalFallback'], False)


class SecretTests(ImportCase):
    def test_a_host_s_key_never_comes_from_the_file_and_is_kept_or_dropped_by_the_host_s_own_rule(self):
        compat = self.engine.add_host({'name': 'Compat', 'url': 'http://127.0.0.1:7/v1', 'provider': 'openai',
                                       'apiKey': KEY})
        moving = self.engine.add_host({'name': 'Moving', 'url': 'http://127.0.0.1:6/v1', 'provider': 'openai',
                                       'apiKey': KEY + '2'})
        document = self.document()
        hosts = {host['name']: host for host in document['hosts']}
        self.assertEqual(hosts['Compat']['apiKey'], MARKER)
        hosts['Compat']['url'] = 'http://127.0.0.1:7/v2'  # the same server
        hosts['Moving']['url'] = 'http://127.0.0.2:6/v1'  # another
        document['hosts'] += [
            {'name': 'Keyed', 'shortName': None, 'provider': 'openai', 'url': 'http://127.0.0.1:5/v1',
             'isDefault': False, 'paid': False, 'apiKey': MARKER},
            {'name': 'Router', 'shortName': None, 'provider': 'openrouter', 'url': 'https://openrouter.ai/api',
             'isDefault': False, 'paid': True, 'apiKey': MARKER},
            {'name': 'Elsewhere', 'shortName': None, 'provider': 'ollama', 'url': 'http://127.0.0.1:4',
             'isDefault': False, 'paid': False, 'urlCredentials': MARKER}]
        made = self.imported(document)
        waiting = {change['named']['name']: change for change in made['waiting']}
        self.assertEqual(waiting['Compat']['becomes'], {'url': 'http://127.0.0.1:7/v2'})
        self.assertNotIn('notes', waiting['Compat'])
        self.assertEqual(waiting['Moving']['notes'],
                         ['Its saved API key is removed, since the new address names another server.'])
        self.assertNotIn('apiKey', waiting['Keyed']['becomes'])
        self.assertEqual(waiting['Keyed']['notes'], ['Its API key is not in the file: edit the host to enter it.'])
        self.assertFalse(waiting['Router']['importable'])
        self.assertIn('needs an API key', waiting['Router']['reason'])
        self.assertNotIn('urlCredentials', waiting['Elsewhere']['becomes'])
        self.assertIn('user and a password', waiting['Elsewhere']['notes'][0])
        done = self.confirmed(made['importId'], [change['id'] for change in made['waiting']])
        self.assertEqual([found['id'] for found in done['refused']], [waiting['Router']['id']])
        records = {host['name']: host for host in self.engine.list_hosts()['hosts']}
        self.assertTrue(records['Compat']['hasKey'])    # along one origin, kept
        self.assertFalse(records['Moving']['hasKey'])   # across, dropped
        self.assertFalse(records['Keyed']['hasKey'])    # arrived without one
        self.assertNotIn('Router', records)
        self.assertEqual((records['Compat']['id'], records['Moving']['id']), (compat['id'], moving['id']))
        self.assertIn(KEY, self.keys.saved.values())
        self.assertNotIn(KEY + '2', self.keys.saved.values())
        self.assertNoSecret(made, done)

    def test_a_marked_value_of_a_server_or_a_folder_is_kept_where_it_was_and_otherwise_named_and_left_out(self):
        self.engine.add_server({'name': 'local-files', 'transport': 'stdio', 'command': '/bin/true',
                                'environment': {'MODE': 'plain', 'API_TOKEN': {'secret': ENV_SECRET}},
                                'isEnabled': False})
        self.engine.add_folder({'path': self.work, 'environment': {'DEPLOY_TOKEN': {'secret': FOLDER_SECRET}}})
        document = self.document()
        document['mcpServers'][0]['environment'] = {'MODE': 'changed', 'API_TOKEN': MARKER, 'NEW_TOKEN': MARKER}
        document['mcpServers'].append({'name': 'fresh', 'transport': 'http', 'url': 'https://mcp.example.invalid/m',
                                       'headers': {'Authorization': MARKER, 'X-Plain': 'yes'}})
        document['folders'][0]['environment'] = {'DEPLOY_TOKEN': MARKER, 'OTHER_TOKEN': MARKER, 'LANG': 'C'}
        document['folders'].append({'path': self.other, 'environment': {'THEIR_TOKEN': MARKER}})
        made = self.imported(document)
        waiting = {change['id']: change for change in made['waiting']}
        server = waiting['mcpServers[1]']
        self.assertEqual(server['now'], {'environment': {'MODE': 'plain', 'API_TOKEN': MARKER}})
        self.assertEqual(server['becomes'], {'environment': {'MODE': 'changed', 'API_TOKEN': MARKER}})
        self.assertEqual(len(server['notes']), 1)
        self.assertIn('NEW_TOKEN', server['notes'][0])
        fresh = waiting['mcpServers[2]']
        self.assertEqual(fresh['becomes']['headers'], {'X-Plain': 'yes'})
        self.assertIn('Authorization', fresh['notes'][0])
        folder = waiting['folders[1]']
        self.assertEqual(folder['becomes'], {'environment': {'DEPLOY_TOKEN': MARKER, 'LANG': 'C'}})
        self.assertIn('OTHER_TOKEN', folder['notes'][0])
        self.assertEqual(waiting['folders[2]']['becomes'], {'path': self.other, 'environment': {}})
        self.assertIn('THEIR_TOKEN', waiting['folders[2]']['notes'][0])
        done = self.confirmed(made['importId'], list(waiting))
        self.assertEqual(done['refused'], [])
        # The secrets kept are the ones kept before, and no other.
        self.assertEqual(sorted(self.keys.server_secrets.values()), [ENV_SECRET])
        self.assertEqual(sorted(self.keys.folder_secrets.values()), [FOLDER_SECRET])
        after = self.members()
        servers = {server['name']: server for server in after['mcpServers']}
        self.assertEqual(servers['local-files']['environment'], {'MODE': 'changed', 'API_TOKEN': MARKER})
        self.assertEqual(servers['fresh']['headers'], {'X-Plain': 'yes'})
        folders = {folder['path']: folder for folder in after['folders']}
        self.assertEqual(folders[self.work]['environment'], {'DEPLOY_TOKEN': MARKER, 'LANG': 'C'})
        self.assertEqual(folders[self.other]['environment'], {})
        self.assertNoSecret(made, done, self.engine.waiting_imports())

    def test_no_secret_is_in_any_answer(self):
        self.fill()
        document = self.document()
        for host in document['hosts']:
            host['paid'] = not host['paid']
        for server in document['mcpServers']:
            server['trust'] = 'ask'
            server['callSeconds'] = 99
        made = self.imported(document)
        listed = self.engine.waiting_imports()
        done = self.confirmed(made['importId'], [change['id'] for change in made['waiting']])
        # A key in a marker's place is refused without being quoted.
        document['hosts'][0]['apiKey'] = KEY
        with self.assertRaises(ImportRefusedError) as raised:
            self.imported(document)
        self.assertNoSecret(made, listed, done, raised.exception.message, raised.exception.data)

    def assertNoSecret(self, *answers):
        text = json.dumps(answers)
        for secret in (*PLANTED, *self.keys.saved.values(), *self.keys.server_secrets.values(),
                       *self.keys.folder_secrets.values()):
            with self.subTest(secret=secret):
                self.assertNotIn(secret, text)


class KindTests(ImportCase):
    def test_a_server_arrives_off_and_a_change_never_switches_one_on(self):
        self.engine.add_server({'name': 'kept-off', 'transport': 'stdio', 'command': '/bin/true', 'isEnabled': False})
        document = self.document()
        document['mcpServers'][0].update(isEnabled=True, trust='ask_writes')
        document['mcpServers'].append({'name': 'new-one', 'transport': 'stdio', 'command': '/bin/true',
                                       'isEnabled': True})
        made = self.imported(document)
        waiting = {change['named']['name']: change for change in made['waiting']}
        self.assertEqual(waiting['kept-off']['becomes'], {'trust': 'ask_writes'})
        self.assertNotIn('isEnabled', waiting['new-one']['becomes'])
        self.confirmed(made['importId'], [change['id'] for change in made['waiting']])
        rows = {row['name']: row for row in self.db.servers.servers()}
        self.assertEqual({name: row['is_enabled'] for name, row in rows.items()}, {'kept-off': False, 'new-one': False})
        self.assertEqual(self.db.servers.tool_list(rows['new-one']['id']), [])
        # Imported again with the file saying on: still nothing to change.
        self.assertEqual(self.imported(document)['waiting'], [])

    def test_the_agents_outside_clients_may_start_wait_for_the_window_and_are_agents_there_are(self):
        # WP-359: the value that names an agent, by its id; the file carries no agent.
        agent = self.engine.put_agent({'document': {'format': 1, 'name': 'Reviewer'}})['agent']
        found, = self.engine.agents_for_clients()['agents']
        entry = {'agent': agent['id'], 'folder': self.work, 'folders': [], 'allowed': found['allowed']}
        for given, refused in ((entry, None), ({**entry, 'agent': 'elsewhere'}, 'no saved agent here has the id')):
            with self.subTest(refused=refused):
                document = self.document(settings=[{'key': 'mcp_server.agents', 'profile': '', 'value': [given]}])
                made = self.imported(document)
                self.assertEqual(([change['becomes'] for change in made['waiting']], made['applied']),
                                 ([{'value': [given]}], []))
                found = self.confirmed(made['importId'], [made['waiting'][0]['id']])
                self.assertEqual([refused in each['reason'] for each in found['refused']], [True] if refused else [])
                self.assertEqual(self.db.settings.resolve('mcp_server.agents', 'tab')[0], [entry])

    def test_the_collections_shared_with_outside_clients_are_carried_by_id_and_refused_where_they_are_not(self):
        # WP-361: the other value that holds ids; the file carries no collection.
        key, collection = 'mcp_server.collections', add_collection(self.inner.storage)
        self.engine.set_setting({'key': key, 'value': [collection]})
        setting, = [each for each in self.members()['settings'] if each['key'] == key]
        self.assertEqual(setting, {'key': key, 'profile': '', 'value': [collection]})
        self.engine.clear_setting({'key': key})
        for given, refused in ((collection, False), ('elsewhere', True)):
            with self.subTest(refused=refused):
                made = self.imported(self.document(settings=[{'key': key, 'profile': '', 'value': [given]}]))
                self.assertEqual(([change['becomes'] for change in made['waiting']], made['applied']),
                                 ([{'value': [given]}], []))
                found = self.confirmed(made['importId'], [made['waiting'][0]['id']])
                self.assertEqual([each['reason'] for each in found['refused']],
                                 [f'{key}: no collection here has the id elsewhere.'] if refused else [])
                self.assertEqual(self.db.settings.resolve(key, 'tab').value, [collection])

    def test_the_person_s_own_instructions_wait_for_the_window_and_are_held_to_the_setting(self):
        # WP-373: words every agent is sent, so none is set by a file alone.
        key, text = 'agent.own_instructions', 'Answer in British English.\nNever commit.'
        made = self.imported(self.document(settings=[{'key': key, 'profile': '', 'value': text}]))
        self.assertEqual(([change['becomes'] for change in made['waiting']], made['applied']), ([{'value': text}], []))
        self.assertEqual(self.db.settings.resolve(key, 'tab').value, '')
        self.assertEqual(self.confirmed(made['importId'], [made['waiting'][0]['id']])['refused'], [])
        self.assertEqual(self.db.settings.resolve(key, 'tab').value, text)
        setting, = [each for each in self.members()['settings'] if each['key'] == key]
        self.assertEqual(setting, {'key': key, 'profile': '', 'value': text})
        for given, why in (('x' * 8193, 'at most 8192 bytes'), ('a\u200bb', 'hidden character, U\\+200B')):
            with self.subTest(why=why), self.assertRaisesRegex(ImportRefusedError, why):
                self.imported(self.document(settings=[{'key': key, 'profile': '', 'value': given}]))
        self.assertEqual(self.db.settings.resolve(key, 'tab').value, text)

    def test_a_folder_that_is_not_there_or_holds_the_home_folder_is_not_importable_and_says_why(self):
        gone = os.path.join(self.root, 'gone')
        a_file = os.path.join(self.root, 'a-file')
        with open(a_file, 'w', encoding='utf-8') as made:
            made.write('x')
        document = self.document(folders=[{'path': gone}, {'path': a_file}, {'path': self.home},
                                          {'path': self.root}, {'path': self.other}])
        made = self.imported(document)
        waiting = {change['id']: change for change in made['waiting']}
        self.assertEqual({change_id: change['importable'] for change_id, change in waiting.items()},
                         {'folders[1]': False, 'folders[2]': False, 'folders[3]': False, 'folders[4]': False,
                          'folders[5]': True})
        self.assertEqual(waiting['folders[1]']['reason'], f'There is no folder at {gone}.')
        self.assertEqual(waiting['folders[2]']['reason'], f'There is no folder at {a_file}.')
        for change_id in ('folders[3]', 'folders[4]'):
            self.assertIn('only Preferences grants it', waiting[change_id]['reason'])
        done = self.confirmed(made['importId'], list(waiting))
        self.assertEqual((done['applied'], [found['id'] for found in done['refused']]),
                         (['folders[5]'], ['folders[1]', 'folders[2]', 'folders[3]', 'folders[4]']))
        self.assertEqual([row['path'] for row in self.db.folders.folders()], [self.other])

    def test_in_the_flatpak_no_folder_is_importable(self):
        self.engine.add_folder({'path': self.work})
        document = self.document()
        document['folders'][0]['trust'] = 'trusted'
        document['folders'].append({'path': self.other})
        info = os.path.join(self.root, 'flatpak-info')
        with open(info, 'w', encoding='utf-8') as made:
            made.write('[Application]\n')
        with patch.object(flatpak, 'FLATPAK_INFO', info):
            made = self.imported(document)
            self.assertEqual([(change['action'], change['importable']) for change in made['waiting']],
                             [('change', False), ('add', False)])
            self.assertTrue(all('Flatpak' in change['reason'] for change in made['waiting']))
            done = self.confirmed(made['importId'], [change['id'] for change in made['waiting']])
        self.assertEqual(done['applied'], [])
        self.assertEqual([(row['path'], row['trust']) for row in self.db.folders.folders()], [(self.work, 'ask')])

    def test_what_names_a_host_that_is_not_there_is_refused_by_name_and_the_rest_is_applied(self):
        ghost = {'name': 'Ghost', 'provider': 'ollama'}
        document = self.document(
            settings=[{'key': 'quick_ask.model', 'profile': '', 'value': {'host': ghost, 'model': 'q'}},
                      {'key': 'limits.max_turns', 'profile': '', 'value': 4}],
            rules=[{'kind': 'tool', 'effect': 'allow', 'profile': '', 'tool': 'generate_text', 'host': ghost,
                    'model': 'g'},
                   {'kind': 'mcp_tool', 'effect': 'allow', 'profile': '', 'tool': 't', 'server': 'nowhere'}],
            allowedModels=[{'profile': 'mcp', 'models': [{'host': ghost, 'model': 'g'}]}],
            roles=[{'name': 'writer', 'kind': 'chat', 'binding': {'host': ghost, 'model': 'w'}}])
        made = self.imported(document)
        waiting = {change['id']: change for change in made['waiting']}
        self.assertEqual(waiting['settings[1]']['needs'], [{'host': ghost, 'inFile': False}])
        self.assertEqual(waiting['rules[2]']['needs'], [{'server': 'nowhere', 'inFile': False}])
        done = self.confirmed(made['importId'], list(waiting))
        self.assertEqual(done['applied'], ['settings[2]'])
        words = 'It names the host Ghost (ollama), which is not here.'
        self.assertEqual(done['refused'], [
            {'id': 'settings[1]', 'reason': words}, {'id': 'rules[1]', 'reason': words},
            {'id': 'rules[2]', 'reason': 'It names the server nowhere, which is not here.'},
            {'id': 'allowedModels[1]', 'reason': words}, {'id': 'roles[1]', 'reason': words}])
        self.assertEqual(self.db.rules.rules(), [])
        self.assertEqual(self.db.settings.allowed_models('mcp'), [])

    def test_a_change_is_worked_out_again_against_the_stores_as_they_are_when_it_is_confirmed(self):
        document = self.document(settings=[{'key': 'limits.max_turns', 'profile': '', 'value': 3},
                                           {'key': 'limits.max_tool_calls', 'profile': '', 'value': 9}])
        made = self.imported(document)
        self.engine.set_setting({'key': 'limits.max_turns', 'value': 3})       # came to be so meanwhile
        self.engine.set_setting({'key': 'limits.max_tool_calls', 'value': 4})  # moved elsewhere meanwhile
        listed = self.engine.waiting_imports()['imports']
        self.assertEqual([(change['id'], change['now']) for change in listed[0]['waiting']],
                         [('settings[2]', {'value': 4})])
        done = self.confirmed(made['importId'], ['settings[1]', 'settings[2]'])
        self.assertEqual((done['applied'], done['unchanged']), (['settings[2]'], ['settings[1]']))
        self.assertEqual(self.db.settings.rows('limits.max_tool_calls')[0]['value'], 9)


class WaitingTests(ImportCase):
    def test_a_file_that_is_not_one_this_version_reads_is_refused_with_nothing_changed(self):
        self.fill()
        before = self.members()
        good = self.document(settings=[{'key': 'notify.approval', 'profile': '', 'value': False},
                                       {'key': 'limits.max_turns', 'profile': '', 'value': 2}])

        def changed(change):
            made = copy.deepcopy(good)
            change(made)
            return made
        router = {'name': 'Router2', 'shortName': 'r', 'provider': 'openrouter', 'url': 'https://openrouter.ai/api',
                  'isDefault': False, 'paid': True}
        cases = [
            (changed(lambda made: made.update(sessions=[])), 'sessions'),
            (changed(lambda made: made['settings'].append({'key': 'nothing.here', 'profile': '', 'value': 1})),
             'settings[3].key'),
            (changed(lambda made: made['settings'].append({'key': 'limits.max_turns', 'profile': 'cli',
                                                           'value': -1})), 'settings[3].value'),
            (changed(lambda made: made['settings'].append({'key': 'notify.approval', 'profile': 'cli',
                                                           'value': True})), 'settings[3].profile'),
            (changed(lambda made: made['settings'].append({'key': 'quick_ask.model', 'profile': '',
                                                           'value': {'hostId': 'h', 'model': 'm'}})),
             'settings[3].value'),
            (changed(lambda made: made['settings'].append(dict(made['settings'][1]))), 'settings[3]'),
            (changed(lambda made: made['hosts'].extend([router, dict(router, shortName='s')])), 'hosts[6]'),
            (changed(lambda made: made['mcpServers'].append(dict(made['mcpServers'][0],
                                                                 name=made['mcpServers'][0]['name'].upper()))),
             'mcpServers[3]'),
            (changed(lambda made: made['hosts'].append(dict(router, isDefault=True))), 'hosts[5].isDefault'),
            (changed(lambda made: made['roles'].append(dict(made['roles'][0]))), 'roles[3]'),
            (changed(lambda made: made.update(version=2)), 'version'),
            (b'{"format": "tureen-settings", ', 'file'),
            ('{"format": "tureen-settings"}'.encode('utf-16'), 'file'),
            (json.dumps(good).encode('utf-8') + b' ' * settings_changes.MOST_BYTES, 'file'),
        ]
        for document, field in cases:
            with self.subTest(field=field):
                with self.assertRaises(ImportRefusedError) as raised:
                    self.imported(document)
                self.assertEqual(raised.exception.data, {'field': field})
                self.assertTrue(raised.exception.message.startswith(f'{field}: '), raised.exception.message)
                self.assertEqual(self.members(), before)
        self.assertEqual(self.engine.waiting_imports()['imports'], [])
        # The artifact is let go, read or not.
        artifact = self.stored(b'[]')
        with self.assertRaises(ImportRefusedError):
            self.engine.import_settings({'artifactId': artifact, 'filename': FILE})
        with self.assertRaises(ArtifactNotFoundError):
            self.engine.read_artifact({'artifactId': artifact})

    def test_a_ninth_import_that_would_wait_is_refused_before_anything_is_applied(self):
        made = [self.imported(self.document(settings=[{'key': 'limits.max_turns', 'profile': '', 'value': number}]))
                for number in range(1, MOST_WAITING + 1)]
        self.assertEqual(len({found['importId'] for found in made}), MOST_WAITING)
        before = self.members()
        with self.assertRaises(ImportRefusedError) as raised:
            self.imported(self.document(settings=[{'key': 'notify.approval', 'profile': '', 'value': False},
                                                  {'key': 'limits.max_turns', 'profile': '', 'value': 99}]))
        self.assertEqual(raised.exception.data, {'reason': 'waiting'})
        self.assertEqual(self.members(), before)
        # One with nothing that waits is no import kept: it goes on.
        self.imported(self.document(settings=[{'key': 'notify.approval', 'profile': '', 'value': False}]))
        self.assertEqual(self.db.settings.rows('notify.approval')[0]['value'], False)
        # One dismissed makes room.
        self.assertEqual(self.confirmed(made[0]['importId'], []), {'applied': [], 'refused': [], 'unchanged': []})
        self.imported(self.document(settings=[{'key': 'limits.max_turns', 'profile': '', 'value': 99}]))

    def test_an_id_the_import_does_not_wait_on_is_refused_whole_and_none_dismisses_it(self):
        made = self.imported(self.document(settings=[{'key': 'limits.max_turns', 'profile': '', 'value': 3}]))
        with self.assertRaises(InvalidParamsError):
            self.confirmed(made['importId'], ['settings[1]', 'hosts[9]'])
        self.assertEqual(self.db.settings.rows('limits.max_turns'), [])
        self.assertEqual([found['importId'] for found in self.engine.waiting_imports()['imports']],
                         [made['importId']])
        self.confirmed(made['importId'], [])
        self.assertEqual(self.db.settings.rows('limits.max_turns'), [])
        with self.assertRaises(ImportNotFoundError) as raised:
            self.confirmed(made['importId'], ['settings[1]'])
        self.assertEqual(raised.exception.data, {'importId': made['importId']})
        with self.assertRaises(ImportNotFoundError):
            self.confirmed('no-such-import', [])

    def test_an_engine_started_again_has_no_import_waiting(self):
        made = self.imported(self.document(settings=[{'key': 'limits.max_turns', 'profile': '', 'value': 3}]))
        self.restart()
        self.assertEqual(self.engine.waiting_imports()['imports'], [])
        with self.assertRaises(ImportNotFoundError):
            self.confirmed(made['importId'], ['settings[1]'])

    def test_the_imports_that_wait_are_listed_and_told_to_a_window_alone_once(self):
        window, window_checker = self.connect(kind='window')
        command, command_checker = self.connect(kind='command')
        heard = {'window': self.heard(window), 'command': self.heard(command)}
        made = self.imported(self.document(settings=[{'key': 'limits.max_turns', 'profile': '', 'value': 3},
                                                     {'key': 'limits.max_tool_calls', 'profile': '', 'value': 3},
                                                     {'key': 'notify.approval', 'profile': '', 'value': False}]),
                             command, filename='mine.json')
        notice = {'method': own.IMPORT_WAITING, 'params': {'importId': made['importId'], 'filename': 'mine.json',
                                                           'waiting': 2}}
        self.heard(window)  # a fence after the notice: what was told before it has come
        self.heard(command)
        self.assertEqual([found for found in heard['window'] if found['method'] == own.IMPORT_WAITING], [notice])
        self.assertEqual([found for found in heard['command'] if found['method'] == own.IMPORT_WAITING], [])
        listed = window.waiting_imports({}, WAIT)
        own.result('settings/imports', listed)
        self.assertEqual([(found['importId'], found['filename'], found['applied'], len(found['waiting']))
                          for found in listed['imports']],
                         [(made['importId'], 'mine.json', [{'key': 'notify.approval', 'profile': '', 'value': False}],
                           2)])
        with self.assertRaises(ClientNotPermittedError):
            command.waiting_imports({}, WAIT)
        window_checker.assertClean(self)
        command_checker.assertClean(self)


class RoundTripTests(ImportCase):
    def target(self):
        """An empty store of another runtime, its home the test's, keys in memory: (its engine, its keys)."""
        folder = tempfile.mkdtemp(prefix='tureen-import-target-', dir=os.path.dirname(self.root))
        self.addCleanup(shutil.rmtree, folder, True)
        keys = MemoryKeys()
        runtime = Runtime(folder, kinds=self.kinds.values(), credentials=keys).start()
        self.addCleanup(runtime.stop)
        runtime.context.storage.db.folders.environ = {'HOME': self.home}
        return runtime.engine, keys

    def round_trip(self, document):
        """`document` imported into an empty store and every change confirmed: (the target's engine, the
        confirmation, the target's file)."""
        engine, _keys = self.target()
        data = json.dumps(document).encode('utf-8')
        file = engine.artifact_store.write(data, 'application/json')
        artifact = engine.write(lambda: engine.artifact_store.add(file))['id']
        made = engine.import_settings({'artifactId': artifact, 'filename': FILE})
        done = engine.confirm_import({'importId': made['importId'],
                                      'accept': [change['id'] for change in made['waiting']]})
        return engine, done, json.loads(self.export(engine)[1])

    def source(self):
        """A store of everything a file carries whole: hosts with no key and no password in their addresses, servers
        off with no secret, a folder whose binds are in the home folder, each profile's allowed models beginning as
        a new store's do."""
        engine, store = self.engine, self.db.settings
        studio = engine.add_host({'name': 'Studio', 'url': 'http://127.0.0.1:8', 'provider': 'lmstudio', 'paid': True})
        compat = engine.add_host({'name': 'Compat', 'url': 'http://127.0.0.1:7/v1', 'provider': 'openai',
                                  'shortName': 'compat-one'})
        engine.set_setting({'key': 'limits.max_turns', 'value': 5})
        engine.set_setting({'key': 'notify.reply_finished', 'value': True})
        engine.set_setting({'key': 'agent.max_output_tokens', 'value': 1002, 'profile': 'cli'})
        engine.set_setting({'key': 'quick_ask.model', 'value': {'hostId': studio['id'], 'model': 'quick'}})
        local = engine.add_server({'name': 'local-files', 'transport': 'stdio', 'command': '/bin/true',
                                   'arguments': ['--serve'], 'workingFolder': self.work,
                                   'environment': {'MODE': 'plain'}, 'isEnabled': False, 'contained': True,
                                   'containedNetwork': False,
                                   'containedFolders': [{'path': self.tools, 'write': False}]})
        engine.add_server({'name': 'remote-search', 'transport': 'http', 'url': 'https://mcp.example.invalid/mcp',
                           'headers': {'X-Plain': 'yes'}, 'trust': 'ask_writes', 'callSeconds': 30, 'roots': True,
                           'resources': True,
                           'isEnabled': False, 'clientId': 'tureen-here'})
        rules = self.db.rules
        rules.add('tool', tool='generate_text', host_id=studio['id'], model='rule-model', added_by='preferences')
        rules.add('mcp_tool', effect='deny', profile='mcp', tool='search', server_id=local['id'])
        rules.add('command', prefix=['git', 'status'], added_by='approval')
        rules.add('site', tool='fetch_page', site='Example.org')
        store.set_allowed_models('cli', [(None, None), (studio['id'], 'model-a')])
        store.set_allowed_models('mcp', [(compat['id'], 'mcp-model')])
        store.bind_role('writer', studio['id'], 'writer-model')
        store.add_role('poet', 'chat')
        store.bind_role('poet', compat['id'], 'poem-model')
        store.add_role('critic', 'decision')
        engine.add_folder({'path': self.work, 'trust': 'trusted', 'network': True, 'showSecrets': True,
                           'environment': {'LANG': 'C'}, 'binds': [os.path.join(self.home, '.rustup')]})

    def test_plan_import_keeps_only_the_local_choice(self):
        url = 'https://api.openai.com'
        saved = self.engine.add_host(dict(name='Work', provider='chatgpt', url=url))
        status = self.engine.host_status(dict(id=saved['id']))
        exported = self.document()
        self.assertNotIn(status['label'], str(exported))
        self.assertNotIn(saved['id'], str(exported))
        engine, done, again = self.round_trip(exported)
        self.assertEqual(done['refused'], [])
        self.assertEqual(exported['hosts'], again['hosts'])
        other = next(host for host in engine.list_hosts()['hosts'] if host['provider'] == 'chatgpt')
        imported = engine.host_status(dict(id=other['id']))
        self.assertFalse(imported['plan'])
        self.assertEqual(imported['status'], 'out')
        self.assertNotEqual(imported['label'], status['label'])
        host = next(row for row in exported['hosts'] if row['provider'] == 'chatgpt')
        for change in (dict(paid=False), dict(url='https://example.invalid'), dict(apiKey=MARKER)):
            pending = self.imported(self.document(hosts=[dict(host, **change)]))
            self.assertFalse(pending['waiting'][0]['importable'])

    def test_a_file_exported_imported_into_an_empty_store_and_confirmed_exports_as_it_was(self):
        self.source()
        exported = json.loads(self.export()[1])
        engine, done, again = self.round_trip(exported)
        self.assertEqual(done['refused'], [])
        self.assertEqual({name: again[name] for name in settings_file.MEMBERS},
                         {name: exported[name] for name in settings_file.MEMBERS})
        self.assertEqual(set(again) - set(settings_file.MEMBERS), {'format', 'version', 'exported', 'tureen'})
        # Imported again, it is no change at all.
        file = engine.artifact_store.write(json.dumps(exported).encode('utf-8'), 'application/json')
        artifact = engine.write(lambda: engine.artifact_store.add(file))['id']
        self.assertEqual(engine.import_settings({'artifactId': artifact, 'filename': FILE}),
                         {'applied': [], 'waiting': [], 'importId': None})

    @staticmethod
    def cap(engine):
        found = engine.get_settings({'keys': ['agent.max_output_tokens']})['values']['agent.max_output_tokens']
        return found['value'], found['layer']

    def test_a_stored_null_output_cap_travels_as_automatic_and_waits_for_the_window(self):
        # WP-240: the reply's length emptied (null) is automatic; exported as null, an import of it waits for the
        # window like any value of the key, and once confirmed it is null, read as automatic, again.
        self.engine.set_setting({'key': 'agent.max_output_tokens', 'value': None})
        self.engine.set_setting({'key': 'agent.max_output_tokens', 'value': 0, 'profile': 'cli'})
        exported = json.loads(self.export()[1])
        self.assertEqual([setting for setting in exported['settings'] if setting['key'] == 'agent.max_output_tokens'],
                         [{'key': 'agent.max_output_tokens', 'profile': '', 'value': None},
                          {'key': 'agent.max_output_tokens', 'profile': 'cli', 'value': 0}])
        engine, _keys = self.target()
        engine.set_setting({'key': 'agent.max_output_tokens', 'value': 2000})
        file = engine.artifact_store.write(json.dumps(exported).encode('utf-8'), 'application/json')
        made = engine.import_settings({'artifactId': engine.write(lambda: engine.artifact_store.add(file))['id'],
                                       'filename': FILE})
        waiting = [change for change in made['waiting'] if change['kind'] == 'setting'
                   and change['named']['key'] == 'agent.max_output_tokens']
        self.assertEqual([(change['named']['profile'], change['becomes']) for change in waiting],
                         [('', {'value': None}), ('cli', {'value': 0})])
        self.assertEqual(self.cap(engine), (2000, 'global'))  # not yet
        self.confirmed(made['importId'], [change['id'] for change in waiting], engine)
        again = json.loads(self.export(engine)[1])
        self.assertEqual([setting for setting in again['settings'] if setting['key'] == 'agent.max_output_tokens'],
                         [{'key': 'agent.max_output_tokens', 'profile': '', 'value': None},
                          {'key': 'agent.max_output_tokens', 'profile': 'cli', 'value': 0}])
        self.assertEqual(self.cap(engine), (None, 'global'))  # stored null: automatic

    def test_what_a_model_reads_of_a_result_travels_for_every_profile_and_one_and_waits_for_the_window(self):
        # WP-278: the share of the context (a number that need not be whole) and the most tokens, each for every
        # profile or for one, are written, imported once a window confirms them, and read back as they were.
        self.engine.set_setting({'key': 'agent.result_share', 'value': 6.5})
        self.engine.set_setting({'key': 'agent.result_share', 'value': 25, 'profile': 'cli'})
        self.engine.set_setting({'key': 'agent.max_result_tokens', 'value': 2048, 'profile': 'agent'})
        exported = json.loads(self.export()[1])
        written = [setting for setting in exported['settings'] if setting['key'].startswith('agent.')]
        self.assertEqual(written, [{'key': 'agent.max_result_tokens', 'profile': 'agent', 'value': 2048},
                                   {'key': 'agent.result_share', 'profile': '', 'value': 6.5},
                                   {'key': 'agent.result_share', 'profile': 'cli', 'value': 25}])
        engine, _keys = self.target()
        file = engine.artifact_store.write(json.dumps(exported).encode('utf-8'), 'application/json')
        made = engine.import_settings({'artifactId': engine.write(lambda: engine.artifact_store.add(file))['id'],
                                       'filename': FILE})
        waiting = [change for change in made['waiting'] if change['kind'] == 'setting']
        self.assertEqual(sorted((change['named']['key'], change['named']['profile']) for change in waiting),
                         [('agent.max_result_tokens', 'agent'), ('agent.result_share', ''),
                          ('agent.result_share', 'cli')])
        self.assertEqual(made['applied'], [])
        self.confirmed(made['importId'], [change['id'] for change in waiting], engine)
        again = json.loads(self.export(engine)[1])
        self.assertEqual([setting for setting in again['settings'] if setting['key'].startswith('agent.')], written)
        for profile, share, most in (('tab', 6.5, None), ('cli', 25, None), ('agent', 6.5, 2048)):
            found = engine.get_settings({'keys': ['agent.result_share', 'agent.max_result_tokens'],
                                         'profile': profile})['values']
            self.assertEqual((found['agent.result_share']['value'], found['agent.max_result_tokens']['value']),
                             (share, most), profile)

    def test_what_the_file_cannot_carry_is_what_differs_after_a_round_trip(self):
        self.source()
        self.engine.add_host({'name': 'Keyed', 'url': 'http://127.0.0.1:5/v1', 'provider': 'openai', 'apiKey': KEY})
        self.engine.add_server({'name': 'switched-on', 'transport': 'http', 'url': 'https://on.example.invalid/m',
                                'headers': {'Authorization': {'secret': ENV_SECRET}}})
        gone = self.place('gone')
        self.engine.add_folder({'path': gone})
        exported = json.loads(self.export()[1])
        shutil.rmtree(gone)
        _engine, done, again = self.round_trip(exported)
        self.assertEqual(done['refused'], [{'id': place(exported, 'folders', path=gone),
                                            'reason': f'There is no folder at {gone}.'}])
        expected = copy.deepcopy({name: exported[name] for name in settings_file.MEMBERS})
        keyed = next(host for host in expected['hosts'] if host['name'] == 'Keyed')
        del keyed['apiKey']                                       # no key arrives
        switched = next(server for server in expected['mcpServers'] if server['name'] == 'switched-on')
        switched['isEnabled'] = False                             # a server arrives off
        switched['headers'] = {}                                  # a secret's name with no value is left out
        expected['folders'] = [folder for folder in expected['folders'] if folder['path'] != gone]  # not granted
        self.assertEqual({name: again[name] for name in settings_file.MEMBERS}, expected)


PASSWORD = 'pw-import-planted-91c4'
SWITCHED_OFF = 'The import switches this server off; switch it on again in Preferences.'
CHANGED_SINCE = ('This changed in Tureen since the import was listed: import the file again to see what it would '
                 'change now.')


class ServerChangeTests(ImportCase):
    """A server here: never moved where its secrets would follow, never made another thing, switched off by a change,
    and told when it becomes another program."""

    def on(self, server: dict) -> str:
        """A server added off and switched on in its store, so that nothing is started: its id."""
        server_id = self.engine.add_server(dict(server, isEnabled=False))['id']
        self.db.servers.update(server_id, {'is_enabled': True})
        return server_id

    @staticmethod
    def entry(document, name) -> dict:
        return next(server for server in document['mcpServers'] if server['name'] == name)

    def rows(self) -> dict:
        return {row['name']: row for row in self.db.servers.servers()}

    def test_a_server_keeping_a_secret_is_never_sent_to_another_address_or_given_to_another_program(self):
        self.on({'name': 'remote', 'transport': 'http', 'url': 'https://mcp.example.invalid/a',
                 'headers': {'Authorization': {'secret': ENV_SECRET}}})
        self.on({'name': 'local', 'transport': 'stdio', 'command': '/bin/true',
                 'environment': {'TOKEN': {'secret': FOLDER_SECRET}}})
        before = self.rows()
        document = self.document()
        self.entry(document, 'remote').update(url='https://elsewhere.example.invalid/a', trust='ask')
        self.entry(document, 'local').update(command='/bin/echo', callSeconds=99)
        made = self.imported(document)
        waiting = {change['named']['name']: change for change in made['waiting']}
        for name, secret in (('remote', 'Authorization'), ('local', 'TOKEN')):
            with self.subTest(name=name):
                self.assertFalse(waiting[name]['importable'])
                self.assertIn(secret, waiting[name]['reason'])
                self.assertIn('Preferences', waiting[name]['reason'])
        done = self.confirmed(made['importId'], [change['id'] for change in made['waiting']])
        self.assertEqual((done['applied'], sorted(found['id'] for found in done['refused'])),
                         ([], sorted(change['id'] for change in made['waiting'])))
        # Nothing of either entry is applied, and the secrets stay where they were.
        self.assertEqual(self.rows(), before)
        self.assertEqual(sorted(self.keys.server_secrets.values()), sorted([ENV_SECRET, FOLDER_SECRET]))
        self.assertNotIn(ENV_SECRET, json.dumps([made, done]))

    def test_a_client_secret_is_kept_with_its_id_and_never_taken_from_a_file(self):
        """WP-357: a client secret here stays while the file gives its id, goes with another, never goes to another
        address, and is named where there is none here."""
        self.on({'name': 'remote', 'transport': 'http', 'url': 'https://mcp.example.invalid/a', 'clientId': 'mine',
                 'clientSecret': {'secret': ENV_SECRET}})
        document = self.document()
        self.assertEqual(self.entry(document, 'remote')['clientSecret'], MARKER)
        self.assertNotIn(ENV_SECRET, json.dumps(document))
        self.entry(document, 'remote')['callSeconds'] = 99
        document['mcpServers'].append(dict(self.entry(document, 'remote'), name='fresh'))
        waiting = {change['named']['name']: change for change in self.imported(document)['waiting']}
        self.assertNotIn('clientSecret', waiting['remote']['becomes'])
        self.assertNotIn('clientSecret', waiting['fresh']['becomes'])
        self.assertIn('Client Secret', ' '.join(waiting['fresh']['notes']))
        document = self.document()
        self.entry(document, 'remote')['url'] = 'https://elsewhere.example.invalid/a'
        change, = self.imported(document)['waiting']
        self.assertFalse(change['importable'])
        self.assertIn('Client Secret', change['reason'])
        document = self.document()
        self.entry(document, 'remote')['clientId'] = 'theirs'
        made = self.imported(document)
        change, = made['waiting']
        self.assertEqual((change['now']['clientSecret'], change['becomes']['clientSecret']), (MARKER, None))
        self.assertEqual(self.confirmed(made['importId'], [change['id']])['refused'], [])
        self.assertEqual((self.rows()['remote']['client_id'], self.rows()['remote']['client_secret']), ('theirs', None))
        self.assertEqual(self.keys.server_secrets, {})

    def test_a_change_of_a_server_that_is_on_switches_it_off_along_one_address_too(self):
        self.on({'name': 'remote', 'transport': 'http', 'url': 'https://mcp.example.invalid/a',
                 'headers': {'Authorization': {'secret': ENV_SECRET}}})
        self.on({'name': 'plain', 'transport': 'stdio', 'command': '/bin/true'})
        document = self.document()
        self.entry(document, 'remote')['url'] = 'https://mcp.example.invalid/b'  # the same server, another path
        self.entry(document, 'plain').update(callSeconds=99, trust='never_ask')
        made = self.imported(document)
        waiting = {change['named']['name']: change for change in made['waiting']}
        self.assertEqual((waiting['remote']['now'], waiting['remote']['becomes']),
                         ({'url': 'https://mcp.example.invalid/a', 'isEnabled': True},
                          {'url': 'https://mcp.example.invalid/b', 'isEnabled': False}))
        self.assertEqual((waiting['plain']['now'], waiting['plain']['becomes']),
                         ({'callSeconds': None, 'trust': 'ask', 'isEnabled': True},
                          {'callSeconds': 99, 'trust': 'never_ask', 'isEnabled': False}))
        self.assertTrue(all(change['importable'] for change in made['waiting']))
        self.assertEqual(waiting['plain']['notes'], [SWITCHED_OFF])
        self.assertIn(SWITCHED_OFF, waiting['remote']['notes'])
        done = self.confirmed(made['importId'], [change['id'] for change in made['waiting']])
        self.assertEqual(done['refused'], [])
        rows = self.rows()
        self.assertEqual((rows['remote']['url'], rows['remote']['is_enabled']),
                         ('https://mcp.example.invalid/b', False))
        self.assertEqual((rows['plain']['call_seconds'], rows['plain']['trust'], rows['plain']['is_enabled']),
                         (99, 'never_ask', False))
        self.assertEqual(list(self.keys.server_secrets.values()), [ENV_SECRET])

    def test_telling_a_run_s_folders_waits_switches_the_server_off_and_is_applied_only_when_accepted(self):
        """WP-232: `roots` from a file is a change that waits, as any of a server's, and switches the server off; it
        is not applied by the import, nor by a confirmation that leaves it out, nor where it is dismissed."""
        self.on({'name': 'plain', 'transport': 'stdio', 'command': '/bin/true'})
        self.assertIs(self.rows()['plain']['roots'], False)
        document = self.document()
        self.assertIs(self.entry(document, 'plain')['roots'], False)
        self.entry(document, 'plain')['roots'] = True
        made = self.imported(document)
        self.assertEqual(made['applied'], [])
        waiting, = made['waiting']
        self.assertEqual((waiting['importable'], waiting['now'], waiting['becomes'], waiting['notes']),
                         (True, {'roots': False, 'isEnabled': True}, {'roots': True, 'isEnabled': False},
                          [SWITCHED_OFF]))
        self.assertEqual((self.rows()['plain']['roots'], self.rows()['plain']['is_enabled']), (False, True))
        # Confirmed with nothing accepted, nothing changes; the import is then let go.
        self.assertEqual(self.confirmed(made['importId'], [])['applied'], [])
        self.assertEqual((self.rows()['plain']['roots'], self.rows()['plain']['is_enabled']), (False, True))
        again = self.imported(document)
        done = self.confirmed(again['importId'], [again['waiting'][0]['id']])
        self.assertEqual(done['refused'], [])
        self.assertEqual((self.rows()['plain']['roots'], self.rows()['plain']['is_enabled']), (True, False))
        # A file without the field leaves it as it is here.
        document = self.document()
        del self.entry(document, 'plain')['roots']
        self.assertEqual(self.imported(document)['waiting'], [])

    def test_a_server_s_resources_wait_switch_the_server_off_and_is_applied_only_when_accepted(self):
        """WP-366: `resources` from a file is a change that waits, as any of a server's, and switches the server off; it
        is not applied by the import, nor by a confirmation that leaves it out, nor where it is dismissed."""
        self.on({'name': 'plain', 'transport': 'stdio', 'command': '/bin/true'})
        self.assertIs(self.rows()['plain']['resources'], False)
        document = self.document()
        self.assertIs(self.entry(document, 'plain')['resources'], False)
        self.entry(document, 'plain')['resources'] = True
        made = self.imported(document)
        self.assertEqual(made['applied'], [])
        waiting, = made['waiting']
        self.assertEqual((waiting['importable'], waiting['now'], waiting['becomes'], waiting['notes']),
                         (True, {'resources': False, 'isEnabled': True}, {'resources': True, 'isEnabled': False},
                          [SWITCHED_OFF]))
        self.assertEqual((self.rows()['plain']['resources'], self.rows()['plain']['is_enabled']), (False, True))
        # Confirmed with nothing accepted, nothing changes; the import is then let go.
        self.assertEqual(self.confirmed(made['importId'], [])['applied'], [])
        self.assertEqual((self.rows()['plain']['resources'], self.rows()['plain']['is_enabled']), (False, True))
        again = self.imported(document)
        done = self.confirmed(again['importId'], [again['waiting'][0]['id']])
        self.assertEqual(done['refused'], [])
        self.assertEqual((self.rows()['plain']['resources'], self.rows()['plain']['is_enabled']), (True, False))
        # A file without the field leaves it as it is here.
        document = self.document()
        del self.entry(document, 'plain')['resources']
        self.assertEqual(self.imported(document)['waiting'], [])

    def test_a_change_of_transport_is_not_importable(self):
        self.engine.add_server({'name': 'remote', 'transport': 'http', 'url': 'https://mcp.example.invalid/a',
                                'isEnabled': False})
        before = self.rows()
        document = self.document()
        self.entry(document, 'remote').update(transport='stdio', command='/bin/true', url=None, headers={})
        made = self.imported(document)
        self.assertEqual([(change['importable'], change['now'], change['becomes']) for change in made['waiting']],
                         [(False, {'transport': 'http'}, {'transport': 'stdio'})])
        self.assertIn('reached another way', made['waiting'][0]['reason'])
        done = self.confirmed(made['importId'], [made['waiting'][0]['id']])
        self.assertEqual(done['applied'], [])
        self.assertEqual(self.rows(), before)

    def test_a_change_that_makes_a_server_another_program_says_what_it_removes(self):
        tooled = self.engine.add_server({'name': 'tooled', 'transport': 'stdio', 'command': '/bin/true',
                                         'arguments': ['--a'], 'isEnabled': False})['id']
        definition = {'name': 'found', 'description': 'Found', 'inputSchema': {'type': 'object'}}
        self.db.servers.keep_tool_list(tooled, {'found': (definition, 'fingerprint')})
        self.db.rules.add('mcp_tool', tool='found', server_id=tooled, added_by='preferences')
        self.engine.add_server({'name': 'bare', 'transport': 'stdio', 'command': '/bin/true', 'isEnabled': False})
        document = self.document()
        self.entry(document, 'tooled')['arguments'] = ['--b']
        self.entry(document, 'bare')['arguments'] = ['--c']
        made = self.imported(document)
        waiting = {change['named']['name']: change for change in made['waiting']}
        self.assertEqual(len(waiting['tooled']['notes']), 1)
        self.assertIn('approval rules', waiting['tooled']['notes'][0])
        self.assertEqual(len(waiting['bare']['notes']), 1)
        self.assertIn('another program', waiting['bare']['notes'][0])
        self.assertNotIn('approval rules', waiting['bare']['notes'][0])
        done = self.confirmed(made['importId'], [change['id'] for change in made['waiting']])
        self.assertEqual(done['refused'], [])
        self.assertEqual(self.db.rules.rules(), [])
        self.assertEqual(self.db.servers.tool_list(tooled), [])
        # A server whose one rule is a project's loses that too, and the note says so.
        project = self.db.projects.put({'name': 'Heron'})[0]['id']
        self.db.rules.add('mcp_tool', 'deny', tool='found', server_id=tooled, project_id=project)
        document = self.document()
        self.entry(document, 'tooled')['arguments'] = ['--c']
        self.assertEqual(document['rules'], [])
        made = self.imported(document)
        change, = made['waiting']
        self.assertIn('approval rules', change['notes'][0])
        self.assertEqual(self.confirmed(made['importId'], [change['id']])['refused'], [])
        self.assertEqual(self.db.rules.in_projects(), 0)
        # A change that keeps it the same program says nothing of it.
        document = self.document()
        self.entry(document, 'tooled')['callSeconds'] = 77
        self.assertNotIn('notes', self.imported(document)['waiting'][0])

    def test_an_address_holding_a_user_or_a_password_refuses_the_file_whole_without_quoting_it(self):
        self.fill()
        before = self.members()
        host = {'name': 'Cred', 'shortName': None, 'provider': 'ollama', 'url': f'http://alice:{PASSWORD}@127.0.0.1:3',
                'isDefault': False, 'paid': False}
        server = {'name': 'cred', 'transport': 'http', 'url': f'https://bob:{PASSWORD}@mcp.example.invalid/m'}
        for member, entry in (('hosts', host), ('mcpServers', server)):
            with self.subTest(member=member):
                document = self.document()
                document[member].append(entry)
                field = f'{member}[{len(document[member])}].url'
                with self.assertRaises(ImportRefusedError) as raised:
                    self.imported(document)
                self.assertEqual(raised.exception.data, {'field': field})
                self.assertNotIn(PASSWORD, raised.exception.message)
                self.assertNotIn('alice', raised.exception.message)
                self.assertEqual(self.members(), before)


class ConfirmTests(ImportCase):
    """What waits, and what a confirmation does with what changed since."""

    def test_an_import_left_with_nothing_to_change_is_let_go_and_its_place_is_free(self):
        same = self.document(settings=[{'key': 'limits.max_turns', 'profile': '', 'value': 3}])
        first, second = self.imported(same), self.imported(same)
        for number in range(1, MOST_WAITING - 1):
            self.imported(self.document(settings=[{'key': 'limits.max_tool_calls', 'profile': '', 'value': number}]))
        self.assertEqual(self.confirmed(first['importId'], ['settings[1]'])['applied'], ['settings[1]'])
        # Seven are kept, the second with nothing left: let go before room is counted, two more fit.
        for number in (20, 21):
            self.imported(self.document(settings=[{'key': 'limits.max_tool_calls', 'profile': '', 'value': number}]))
        listed = [found['importId'] for found in self.engine.waiting_imports()['imports']]
        self.assertEqual(len(listed), MOST_WAITING)
        self.assertNotIn(second['importId'], listed)
        with self.assertRaises(ImportNotFoundError):
            self.confirmed(second['importId'], ['settings[1]'])

    def test_a_change_whose_action_changed_since_it_was_listed_is_refused(self):
        plain = self.engine.add_host({'name': 'Plain', 'url': 'http://127.0.0.1:9', 'provider': 'ollama'})
        document = self.document()
        next(host for host in document['hosts'] if host['name'] == 'Plain')['shortName'] = 'pl'
        change_id = place(document, 'hosts', name='Plain')
        made = self.imported(document)
        self.assertEqual([(change['id'], change['action'], change['becomes']) for change in made['waiting']],
                         [(change_id, 'change', {'shortName': 'pl'})])
        self.engine.waiting_imports()
        self.assertTrue(self.engine.delete_host({'id': plain['id']})['deleted'])
        done = self.confirmed(made['importId'], [change_id])
        self.assertEqual((done['applied'], done['refused']), ([], [{'id': change_id, 'reason': CHANGED_SINCE}]))
        self.assertNotIn('Plain', [host['name'] for host in self.engine.list_hosts()['hosts']])

    def test_a_rule_here_that_refuses_is_never_made_one_that_allows(self):
        self.db.rules.add('command', effect='deny', prefix=['rm'], added_by='preferences')
        self.db.rules.add('command', prefix=['ls'], added_by='preferences')
        made = self.imported(self.document(rules=[
            {'kind': 'command', 'effect': 'allow', 'profile': '', 'prefix': ['rm']},
            {'kind': 'command', 'effect': 'deny', 'profile': '', 'prefix': ['ls']}]))
        waiting = {change['id']: change for change in made['waiting']}
        self.assertFalse(waiting['rules[1]']['importable'])
        self.assertIn('Remove that rule in Preferences first', waiting['rules[1]']['reason'])
        self.assertTrue(waiting['rules[2]']['importable'])  # the file's deny over an allow: a change of effect
        done = self.confirmed(made['importId'], list(waiting))
        self.assertEqual((done['applied'], [found['id'] for found in done['refused']]), (['rules[2]'], ['rules[1]']))
        self.assertEqual(sorted((tuple(rule['prefix']), rule['effect']) for rule in self.db.rules.rules()),
                         [(('ls',), 'deny'), (('rm',), 'deny')])

    def test_a_folder_named_through_a_link_shows_its_real_path_and_is_refused_once_the_link_moves(self):
        link = os.path.join(self.root, 'link')
        os.symlink(self.other, link)
        made = self.imported(self.document(folders=[{'path': link, 'trust': 'trusted'}]))
        change = made['waiting'][0]
        self.assertEqual((change['named'], change['becomes']), ({'path': self.other},
                                                                 {'path': self.other, 'trust': 'trusted'}))
        self.assertEqual(change['notes'], [f'The file names {link}, which leads here.'])
        self.engine.waiting_imports()
        third = self.place('third')
        os.remove(link)
        os.symlink(third, link)
        done = self.confirmed(made['importId'], ['folders[1]'])
        self.assertEqual(done['refused'], [{'id': 'folders[1]', 'reason': CHANGED_SINCE}])
        self.assertEqual(self.db.folders.folders(), [])

    def test_a_link_that_moves_while_a_folder_is_granted_is_refused_as_the_dialog_s_would_be(self):
        link = os.path.join(self.root, 'link')
        os.symlink(self.other, link)
        made = self.imported(self.document(folders=[{'path': link}]))
        inner, other = self.inner, self.other
        third = self.place('third')
        os.remove(link)
        os.symlink(third, link)
        # The confirmation's plan as it was before the link moved: the grant itself finds it moved.
        with patch.object(inner, '_place_of', lambda path: (other, None)):
            done = self.confirmed(made['importId'], ['folders[1]'])
        self.assertEqual([found['id'] for found in done['refused']], ['folders[1]'])
        self.assertNotEqual(done['refused'][0]['reason'], CHANGED_SINCE)
        self.assertEqual(self.db.folders.folders(), [])

    def test_one_change_that_fails_is_refused_in_general_words_and_the_rest_are_applied(self):
        made = self.imported(self.document(
            settings=[{'key': 'limits.max_turns', 'profile': '', 'value': 3}],
            rules=[{'kind': 'command', 'effect': 'allow', 'profile': '', 'prefix': ['ls']}],
            roles=[{'name': 'critic', 'kind': 'decision', 'binding': None}]))
        with patch.object(self.inner.rule_store, 'add', side_effect=OSError('planted-failure-words')), \
                self.assertLogs('src.engine.settings_import', 'WARNING') as logged:
            done = self.confirmed(made['importId'], [change['id'] for change in made['waiting']])
        self.assertEqual(done, {'applied': ['settings[1]', 'roles[1]'],
                                'refused': [{'id': 'rules[1]', 'reason': 'Error occurred.'}], 'unchanged': []})
        self.assertIn('rules[1]', logged.output[0])
        self.assertIn('OSError', logged.output[0])
        self.assertNotIn('planted-failure-words', '\n'.join(logged.output))
        self.assertEqual(self.db.rules.rules(), [])
        self.assertEqual(self.db.settings.rows('limits.max_turns')[0]['value'], 3)

    def test_an_answer_changed_by_its_reader_changes_nothing_that_is_applied(self):
        inner = self.inner
        self.engine.add_host({'name': 'Plain', 'url': 'http://127.0.0.1:9', 'provider': 'ollama'})
        plain = {'name': 'Plain', 'provider': 'ollama'}
        document = self.document(rules=[{'kind': 'command', 'effect': 'allow', 'profile': '', 'prefix': ['ls']}],
                                 allowedModels=[{'profile': 'cli', 'models': [{'host': plain, 'model': 'm'}]}])
        made = self.imported(document, inner)
        listed = inner.waiting_imports()
        for answer in (made['waiting'], listed['imports'][0]['waiting']):
            rule = next(change for change in answer if change['kind'] == 'rule')
            rule['named']['prefix'].append('rm')
            rule['becomes']['prefix'].append('rm')
            allowed = next(change for change in answer if change['kind'] == 'allowedModels')
            allowed['becomes']['models'][-1]['model'] = 'changed'
        done = self.confirmed(made['importId'], [change['id'] for change in made['waiting']], inner)
        self.assertEqual(done['refused'], [])
        self.assertEqual([rule['prefix'] for rule in self.members()['rules']], [['ls']])
        self.assertEqual(self.db.settings.allowed_models('cli')[-1]['model'], 'm')

    def test_a_file_s_name_that_would_break_a_line_or_turn_the_text_around_is_refused(self):
        for filename in ('two\nlines.json', 'evil‮json.txt', 'bell\x07.json', 'next\x85.json',
                         'isolate⁦.json', 'mark؜.json'):
            with self.subTest(filename=filename):
                with self.assertRaises(InvalidParamsError):
                    self.engine.import_settings({'artifactId': self.stored(b'{}'), 'filename': filename})
        own.params('settings/import', {'artifactId': 'a', 'filename': 'Réglages – été.json'})


EXCLUDED: dict = {}
engine_modes.over_socket(globals(), ImportCase, EXCLUDED)


class PlanTests(unittest.TestCase):
    """`settings_changes` headless: what a schema cannot say, and an empty store's plan."""

    def test_every_member_s_kind_is_named_and_the_calls_kinds_are_the_planner_s(self):
        self.assertEqual(set(settings_changes.MEMBERS.values()), set(settings_file.MEMBERS))
        self.assertEqual(own.IMPORT_KINDS, settings_changes.KINDS)
        self.assertEqual(set(own.IMPORT_FIELDS['server']) | {'isEnabled', 'urlCredentials'},
                         set(settings_file.schema()['$defs']['Server']['properties']))
        self.assertEqual(set(own.IMPORT_FIELDS['host']) | {'apiKey', 'urlCredentials'},
                         set(settings_file.schema()['$defs']['Host']['properties']))
        self.assertEqual(set(own.IMPORT_FIELDS['folder']),
                         set(settings_file.schema()['$defs']['Folder']['properties']))

    def test_a_file_too_large_is_refused_before_it_is_parsed(self):
        with patch.object(json, 'loads') as loads, self.assertRaises(settings_file.FileRefused) as raised:
            settings_changes.read(b' ' * (settings_changes.MOST_BYTES + 1))
        loads.assert_not_called()
        self.assertEqual(raised.exception.field, 'file')

    def test_a_document_that_names_nothing_twice_passes(self):
        document = {'format': 'tureen-settings', 'version': 1, 'exported': '2026-12-12T10:00:00.000Z',
                    'tureen': None, 'settings': [], 'rules': [], 'allowedModels': [], 'roles': [], 'hosts': [],
                    'mcpServers': [], 'folders': []}
        settings_changes.check(document, default_registry())
        held = settings_changes.Held([], [], {}, {}, [], [], [], [], {})
        plan = settings_changes.plan(document, default_registry(), held, lambda path: (path, None))
        self.assertEqual((plan.apply, plan.changes), ([], []))

    @staticmethod
    def empty() -> dict:
        return {'format': 'tureen-settings', 'version': 1, 'exported': '2026-12-12T10:00:00.000Z',
                'tureen': None, 'settings': [], 'rules': [], 'allowedModels': [], 'roles': [], 'hosts': [],
                'mcpServers': [], 'folders': []}

    def test_a_file_over_any_bound_is_refused_whole_by_the_field_s_path(self):
        over = settings_changes.MOST_ITEMS + 1
        names = [f'n{number}' for number in range(over)]
        rule = {'kind': 'command', 'effect': 'allow', 'profile': '', 'prefix': ['ls']}
        server = {'name': 's', 'transport': 'stdio', 'command': '/bin/true'}
        cases = {
            'rules': {'rules': [dict(rule, prefix=[name]) for name in
                                (f'r{number}' for number in range(settings_changes.MOST_ENTRIES + 1))]},
            'allowedModels[1].models': {'allowedModels': [{'profile': 'cli', 'models': [
                {'host': {'name': 'h', 'provider': 'ollama'}, 'model': f'm{number}'}
                for number in range(settings_changes.MOST_MODELS + 1)]}]},
            'mcpServers[1].arguments': {'mcpServers': [dict(server, arguments=names)]},
            'mcpServers[1].containedFolders': {'mcpServers': [dict(server, contained=True, containedFolders=[
                {'path': f'/srv/{name}', 'write': False} for name in names])]},
            'folders[1].binds': {'folders': [{'path': '/srv/work', 'binds': [f'/srv/{name}' for name in names]}]},
            'rules[1].prefix': {'rules': [dict(rule, prefix=names)]},
            'settings[1].value': {'settings': [{'key': 'mcp_server.tools', 'profile': '', 'value': names}]},
        }
        for field, members in cases.items():
            with self.subTest(field=field):
                data = json.dumps(dict(self.empty(), **members)).encode('utf-8')
                self.assertLessEqual(len(data), settings_changes.MOST_BYTES)
                with self.assertRaises(settings_file.FileRefused) as raised:
                    settings_changes.check(settings_changes.read(data), default_registry())
                self.assertEqual(raised.exception.field, field)
                self.assertIn('1000', str(raised.exception))

    def test_a_file_at_its_bounds_naming_a_thousand_hosts_not_here_plans_each_once(self):
        most = settings_changes.MOST_MODELS
        hosts = [{'name': f'h{number}', 'provider': 'ollama'} for number in range(most)]
        document = dict(self.empty(),
                        allowedModels=[{'profile': 'cli', 'models': [{'host': host, 'model': 'm'} for host in hosts]}],
                        rules=[{'kind': 'tool', 'effect': 'allow', 'profile': '', 'tool': 'generate_text',
                                'host': host, 'model': 'm'} for host in hosts])
        data = json.dumps(document).encode('utf-8')
        self.assertLessEqual(len(data), settings_changes.MOST_BYTES)
        document = settings_changes.read(data)
        settings_changes.check(document, default_registry())
        held = settings_changes.Held([], [], {}, {}, [], [], [], [], {})
        plan = settings_changes.plan(document, default_registry(), held, lambda path: (path, None))
        self.assertEqual(len(plan.changes), most + 1)
        allowed = plan.change('allowedModels[1]')
        self.assertEqual(allowed.needs, [{'host': host, 'inFile': False} for host in hosts])
        self.assertEqual(len(allowed.becomes['models']), most)
        self.assertEqual(plan.change(f'rules[{most}]').needs, [{'host': hosts[-1], 'inFile': False}])

    def test_nan_and_infinity_are_not_json(self):
        server = '{"name": "s", "transport": "stdio", "command": "/bin/true", "startSeconds": %s}'
        for constant in ('NaN', 'Infinity', '-Infinity'):
            with self.subTest(constant=constant):
                data = json.dumps(self.empty()).replace('"mcpServers": []',
                                                        f'"mcpServers": [{server % constant}]').encode('utf-8')
                with self.assertRaises(settings_file.FileRefused) as raised:
                    settings_changes.read(data)
                self.assertEqual(raised.exception.field, 'file')
                self.assertIn(constant, str(raised.exception))


if __name__ == '__main__':
    unittest.main()
