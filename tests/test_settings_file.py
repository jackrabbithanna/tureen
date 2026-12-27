"""The settings file (WP-227), in both forms of the engine (`engine_modes`) and headless: a store with one of
everything exports a document that holds to its schema, carries no secret the keyring's fake or an address held and
has its marker in each one's place, names hosts, servers and folders by what another computer knows them by, and
leaves out what this computer found out for itself, a setting at its default and a session's own settings; it is an
artifact let go once read; a command the agent started (a marked connection) may make it, as an unmarked command
may; and a file of the engine's own that does not hold to the schema is refused, not stored. `check`, on files made
by hand: a newer version refused whole, another format, an unknown member or field and a wrong type, each by name.
Keys are kept in memory (`host_kit.MemoryKeys`); no host, server or model is reached."""
import copy
import json
import os
import shutil
import tempfile
import unittest
import uuid
from unittest.mock import patch

from jsonschema import Draft202012Validator

import engine_modes
import test_engine
from engine_kind import WAIT
from host_kit import MemoryKeys
from src import agent_folders, mcp_servers, rule_store, settings_descriptors, settings_file, settings_store
from src.engine import own
from src.engine import servers as server_calls
from src.engine.artifacts import read_whole
from src.engine.calls import EngineService
from src.engine.client import EngineClient
from src.engine.connection import Connection, hello
from src.engine.errors import ArtifactNotFoundError, ClientNotPermittedError, EngineError
from src.engine.server import Server
from src.runtime import Runtime
from src.tools import paths
from test_socket import Checker

# Each secret the test gives: a host's key, a user's password in a host's and a server's address, a server's secret
# header and environment value, a folder's secret environment value. None may be in the file.
KEY = 'sk-planted-settings-41c9e7'
HOST_PASSWORD = 'addr-pass-8d2f'
SERVER_PASSWORD = 'srv-pass-5b7a'
HEADER_SECRET = 'hdr-secret-93ae'
ENV_SECRET = 'env-secret-1f60'
FOLDER_SECRET = 'folder-secret-c2d4'
CLIENT_SECRET = 'client-secret-77b1'
SECRETS = (KEY, HOST_PASSWORD, SERVER_PASSWORD, HEADER_SECRET, ENV_SECRET, FOLDER_SECRET)
MARKER = {'secret': True}
# What a computer found out for itself, and what is a session's own: none may be in the file.
TOOL = 'found-tool-x'
FINGERPRINT = 'fingerprint-0a1b2c'
SESSION_MODEL = 'session-only-model-77'
SESSION_TOKENS = 4321
# The names of what the file never has: a local id, what a computer found out, when something was done.
NEVER = {'id', 'hostId', 'serverId', 'folderId', 'contextId', 'credentialId', 'credential_id', 'fingerprint', 'tools',
         'toolCounts', 'seen', 'repositories', 'gitHeld', 'remotes', 'suggestedFolders', 'suggestedBinds', 'state',
         'protocolForm', 'protocolProbedAt', 'addedAt', 'addedBy', 'addedRef', 'addedProfile', 'lastUsedAt',
         'updatedAt', 'capabilities', 'hasKey', 'keyForSessionOnly', 'urlHasCredentials', 'holdsOwn',
         'networkSentence', 'builtin', 'place', 'placeSentence'}
# Each profile's own value of a setting a profile may hold, and a value for every profile.
PER_PROFILE = {'tab': 1001, 'cli': 1002, 'mcp': 1003, 'agent': 1004}

# A file as a person might make it by hand: one of each member.
EXAMPLE = {
    'format': 'tureen-settings', 'version': 1, 'exported': '2026-12-12T10:00:00.000Z', 'tureen': '0.0-test',
    'settings': [{'key': 'limits.max_turns', 'profile': '', 'value': 5}],
    'rules': [{'kind': 'command', 'effect': 'allow', 'profile': '', 'prefix': ['git', 'status']},
              {'kind': 'tool', 'effect': 'deny', 'profile': '', 'tool': 't', 'host': None, 'model': None}],
    'allowedModels': [{'profile': 'cli', 'models': [{'host': {'name': 'Router', 'provider': 'openrouter'},
                                                      'model': None}]}],
    'roles': [{'name': 'writer', 'kind': 'chat', 'binding': None}],
    'hosts': [{'name': 'Router', 'shortName': 'router', 'provider': 'openrouter', 'url': 'https://openrouter.ai/api',
               'isDefault': True, 'paid': True, 'apiKey': MARKER}],
    'mcpServers': [{'name': 'files', 'transport': 'stdio', 'command': 'files-server',
                    'environment': {'TOKEN': MARKER}, 'containedFolders': [{'path': '/srv/data', 'write': False}]}],
    'folders': [{'path': '/srv/work', 'trust': 'ask'}],
}


def keys_of(value) -> set:
    """Every key of every object in `value`, however deep."""
    found: set = set()
    if isinstance(value, dict):
        for key, inner in value.items():
            found.add(key)
            found |= keys_of(inner)
    elif isinstance(value, list):
        for inner in value:
            found |= keys_of(inner)
    return found


class SettingsFileCase(test_engine.EngineCase):
    """A runtime whose keys are kept in memory, and folders of the test's own: a fake home, a folder to grant and
    one for a server's sandbox, under a temporary folder outside `/tmp`, which a server's sandbox hides."""

    mode = 'in-process'

    def open(self):
        if not hasattr(self, 'keys'):
            self.keys = MemoryKeys()
        runtime = Runtime(self.folder, kinds=self.kinds.values(), credentials=self.keys).start()
        self.addCleanup(runtime.stop)
        self.engine = runtime.engine
        self.db = runtime.context.storage.db
        return runtime

    def setUp(self):
        super().setUp()
        writable = os.path.isdir('/var/tmp') and os.access('/var/tmp', os.W_OK)
        self.root = os.path.realpath(tempfile.mkdtemp(prefix='tureen-settings-file-',
                                                      dir='/var/tmp' if writable else None))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.home, self.work, self.tools = (self.place(name) for name in ('home', 'work', 'tools'))
        self.db.folders.environ = {'HOME': self.home}

    def place(self, name):
        path = os.path.join(self.root, name)
        os.makedirs(path)
        return path

    def fill(self):
        """One of everything the file carries: a setting for every profile and one in each profile, a model's, and
        one left at its default; three hosts (a key, a password in the address, neither); two servers (stdio,
        contained with no network, a secret environment value; HTTP, a password in its address and a secret header),
        one with a tool list read and a tool's switch; a rule of each kind; each profile's allowed models; a role
        bound and one made; a folder with a trust level, a bind and a secret value, its repositories looked at; and a
        session's own settings. Their ids, by name."""
        engine, store = self.engine, self.db.settings
        router = engine.add_host({'name': 'Router', 'url': 'https://openrouter.ai/api', 'provider': 'openrouter',
                                  'apiKey': KEY})
        locked = engine.add_host({'name': 'Locked', 'url': f'http://alice:{HOST_PASSWORD}@127.0.0.1:9',
                                  'provider': 'ollama'})
        plain = engine.add_host({'name': 'Plain', 'url': 'http://127.0.0.1:9', 'provider': 'ollama'})
        engine.set_setting({'key': 'limits.max_turns', 'value': 5})
        for profile, value in PER_PROFILE.items():
            engine.set_setting({'key': 'agent.max_output_tokens', 'value': value, 'profile': profile})
        engine.set_setting({'key': 'quick_ask.model', 'value': {'hostId': router['id'], 'model': 'quick-model'}})
        local = engine.add_server({'name': 'local-files', 'transport': 'stdio', 'command': '/bin/true',
                                   'arguments': ['--serve'], 'workingFolder': self.work,
                                   'environment': {'MODE': 'plain', 'API_TOKEN': {'secret': ENV_SECRET}},
                                   'isEnabled': False, 'contained': True, 'containedNetwork': False,
                                   'containedFolders': [{'path': self.tools, 'write': False}]})
        remote = engine.add_server({'name': 'remote-search', 'transport': 'http',
                                    'url': f'https://bob:{SERVER_PASSWORD}@mcp.example.invalid/mcp',
                                    'headers': {'X-Plain': 'yes', 'Authorization': {'secret': HEADER_SECRET}},
                                    'trust': 'ask_writes', 'callSeconds': 30, 'roots': True, 'resources': True,
                                    'clientId': 'tureen-here', 'clientSecret': {'secret': CLIENT_SECRET}})
        definition = {'name': TOOL, 'description': 'Found', 'inputSchema': {'type': 'object'}}
        self.db.servers.keep_tool_list(remote['id'], {TOOL: (definition, FINGERPRINT)})
        self.db.servers.set_tool(remote['id'], TOOL, False, 'never_ask')
        rules = self.db.rules
        rules.add('tool', tool='generate_text', host_id=router['id'], model='rule-model', added_by='preferences')
        rules.add('tool', tool='list_files', added_by='preferences')
        rules.add('mcp_tool', effect='deny', profile='mcp', tool='search', server_id=remote['id'])
        rules.add('command', prefix=['git', 'status'], added_by='approval')
        rules.add('site', tool='fetch_page', site='Example.org')
        store.set_allowed_models('cli', [(router['id'], 'model-a'), (plain['id'], None)])
        store.set_allowed_models('mcp', [(locked['id'], 'locked-model')])
        store.bind_role('writer', router['id'], 'writer-model')
        store.add_role('poet', 'chat')
        granted = engine.add_folder({'path': self.work, 'trust': 'trusted', 'network': True, 'showSecrets': True,
                                     'environment': {'LANG': 'C', 'DEPLOY_TOKEN': {'secret': FOLDER_SECRET}},
                                     'binds': [os.path.join(self.home, '.rustup')]})
        self.db.folders.set_repositories(int(granted['id']), [os.path.join(self.work, '.git')])
        session = str(uuid.uuid4())
        with self.db._get_conn() as conn:
            conn.execute("INSERT INTO sessions(id, kind, title, created_at, updated_at) VALUES (?, 'chat', 'S', 1, 1)",
                         (session,))
            conn.commit()
        engine.update_session({'contextId': session, 'settings': {
            'overrides': {'agent.max_output_tokens': SESSION_TOKENS},
            'allowedModels': [{'hostId': router['id'], 'model': SESSION_MODEL}]}})
        return {'Router': router['id'], 'Locked': locked['id'], 'Plain': plain['id'], 'local-files': local['id'],
                'remote-search': remote['id'], 'folder': granted['id'], 'session': session}

    def export(self, engine=None):
        """`settings/export` through `engine` (the case's without), its result checked against the call's schema, and
        the file it stored, read to its end: (the result, the file's text, its media type)."""
        engine = engine or self.engine
        made = engine.export_settings()
        own.result('settings/export', made)
        data, media_type = read_whole(engine, made['artifactId'])
        return made, data.decode('utf-8'), media_type

    def host_record(self, name):
        return next(host for host in self.engine.list_hosts()['hosts'] if host['name'] == name)


class ExportTests(SettingsFileCase):
    def test_one_of_everything_exports_a_document_that_holds_to_its_schema_with_a_marker_for_each_secret(self):
        self.fill()
        made, text, media_type = self.export()
        self.assertEqual((made['mediaType'], media_type, made['size']), ('application/json', 'application/json',
                                                                         len(text.encode('utf-8'))))
        document = json.loads(text)
        settings_file.check(document)
        Draft202012Validator(settings_file.schema()).validate(document)
        self.assertEqual(list(document), ['format', 'version', 'exported', 'tureen', *settings_file.MEMBERS])
        self.assertEqual((document['format'], document['version']), ('tureen-settings', 1))
        self.assertIsNone(document['tureen'])  # no daemon around this engine to say its version
        router, plain = {'name': 'Router', 'provider': 'openrouter'}, {'name': 'Plain', 'provider': 'ollama'}
        locked = {'name': 'Locked', 'provider': 'ollama'}
        self.assertEqual(document['settings'], [
            *[{'key': 'agent.max_output_tokens', 'profile': profile, 'value': PER_PROFILE[profile]}
              for profile in sorted(PER_PROFILE)],
            {'key': 'limits.max_turns', 'profile': '', 'value': 5},
            {'key': 'quick_ask.model', 'profile': '', 'value': {'host': router, 'model': 'quick-model'}}])
        self.assertEqual(document['rules'], [
            {'kind': 'tool', 'effect': 'allow', 'profile': '', 'tool': 'generate_text', 'host': router,
             'model': 'rule-model'},
            {'kind': 'tool', 'effect': 'allow', 'profile': '', 'tool': 'list_files', 'host': None, 'model': None},
            {'kind': 'mcp_tool', 'effect': 'deny', 'profile': 'mcp', 'tool': 'search', 'server': 'remote-search'},
            {'kind': 'command', 'effect': 'allow', 'profile': '', 'prefix': ['git', 'status']},
            {'kind': 'site', 'effect': 'allow', 'profile': '', 'tool': 'fetch_page', 'site': 'example.org'}])
        self.assertEqual(document['allowedModels'], [
            {'profile': 'tab', 'models': [{'host': None, 'model': None}]},
            {'profile': 'cli', 'models': [{'host': router, 'model': 'model-a'}, {'host': plain, 'model': None}]},
            {'profile': 'mcp', 'models': [{'host': locked, 'model': 'locked-model'}]},
            {'profile': 'agent', 'models': [{'host': None, 'model': None}]}])
        self.assertEqual(document['roles'], [  # a built-in role is written only when it is bound
            {'name': 'poet', 'kind': 'chat', 'binding': None},
            {'name': 'writer', 'kind': 'chat', 'binding': {'host': router, 'model': 'writer-model'}}])
        hosts = {host['name']: host for host in document['hosts']}
        # The host a new store has, and the three added, by name, case aside.
        self.assertEqual([host['name'] for host in document['hosts']], ['localhost', 'Locked', 'Plain', 'Router'])
        for name, host in hosts.items():
            record = self.host_record(name)
            kept = ('shortName', 'isDefault', 'paid', 'refusalFallback', 'cacheHour', 'keepNothing', 'noTraining',
                    'region', 'maxInputPrice', 'maxOutputPrice')
            self.assertEqual({key: host[key] for key in kept}, {key: record[key] for key in kept})
        self.assertEqual((hosts['Router']['url'], hosts['Router']['apiKey']), ('https://openrouter.ai/api', MARKER))
        self.assertNotIn('urlCredentials', hosts['Router'])
        self.assertEqual((hosts['Locked']['url'], hosts['Locked']['urlCredentials']), ('http://127.0.0.1:9', MARKER))
        self.assertNotIn('apiKey', hosts['Locked'])
        self.assertEqual(set(hosts['Plain']), {'name', 'shortName', 'provider', 'url', 'isDefault', 'paid',
                                               'refusalFallback', 'cacheHour', 'keepNothing', 'noTraining', 'region',
                                               'maxInputPrice', 'maxOutputPrice'})
        self.assertEqual(document['mcpServers'], [
            {'name': 'local-files', 'transport': 'stdio', 'command': '/bin/true', 'arguments': ['--serve'],
             'workingFolder': self.work, 'environment': {'MODE': 'plain', 'API_TOKEN': MARKER}, 'url': None,
             'headers': {}, 'isEnabled': False, 'isRequired': False, 'modelAnswers': False, 'trust': 'ask',
             'startSeconds': None, 'callSeconds': None, 'contained': True,
             'containedFolders': [{'path': self.tools, 'write': False}], 'containedNetwork': False, 'roots': False,
             'resources': False,
             'clientId': None, 'clientSecret': None},
            {'name': 'remote-search', 'transport': 'http', 'command': None, 'arguments': [], 'workingFolder': None,
             'environment': {}, 'url': 'https://mcp.example.invalid/mcp', 'urlCredentials': MARKER,
             'headers': {'X-Plain': 'yes', 'Authorization': MARKER}, 'isEnabled': True, 'isRequired': False,
             'modelAnswers': False, 'trust': 'ask_writes', 'startSeconds': None, 'callSeconds': 30,
             'contained': False, 'containedFolders': [], 'containedNetwork': True, 'roots': True,
             'resources': True,
             'clientId': 'tureen-here', 'clientSecret': MARKER}])
        self.assertEqual(document['folders'], [
            {'path': self.work, 'trust': 'trusted', 'network': True,
             'environment': {'LANG': 'C', 'DEPLOY_TOKEN': MARKER}, 'binds': [os.path.join(self.home, '.rustup')],
             'showSecrets': True}])
        # No secret: each the keyring's fake holds, and each password an address held, with its user.
        kept = [*self.keys.saved.values(), *self.keys.server_secrets.values(), *self.keys.folder_secrets.values()]
        self.assertEqual(sorted(kept), sorted([
            KEY, HEADER_SECRET, ENV_SECRET, FOLDER_SECRET, json.dumps({'id': 'tureen-here', 'secret': CLIENT_SECRET})]))
        # The test's own folder, whose random name may hold a user's (`tureen-settings-file-uj0hzbob`), left out.
        written = text.replace(self.root, '')
        for secret in (*kept, *SECRETS, CLIENT_SECRET, 'alice', 'bob'):
            with self.subTest(secret=secret):
                self.assertNotIn(secret, written)

    def test_nothing_this_computer_found_out_or_knows_a_thing_by_is_written(self):
        ids = self.fill()
        _made, text, _media_type = self.export()
        document = json.loads(text)
        self.assertEqual(keys_of(document) & NEVER, set())
        # Each id the test was given (a folder's is a small number, which any value may hold, and is held by NEVER).
        for found in (TOOL, FINGERPRINT, '.git', 'never_ask', *(ids[name] for name in ids if name != 'folder')):
            with self.subTest(found=found):
                self.assertNotIn(found, text)
        for name in ('Router', 'Locked'):
            reference = self.db.hosts.get_host(ids[name])['credential_id']
            if reference:
                self.assertNotIn(reference, text)

    def test_a_setting_at_its_default_and_a_session_s_own_settings_are_left_out(self):
        self.fill()
        _made, text, _media_type = self.export()
        document = json.loads(text)
        written = {(setting['key'], setting['profile']) for setting in document['settings']}
        self.assertNotIn('activity.keep_days', {key for key, _profile in written})
        self.assertEqual({key for key, _profile in written},
                         {'agent.max_output_tokens', 'limits.max_turns', 'quick_ask.model'})
        self.assertNotIn(SESSION_MODEL, text)
        self.assertNotIn(SESSION_TOKENS, [setting['value'] for setting in document['settings']])
        # A value cleared is back at its default, and no longer written.
        self.db.settings.clear('limits.max_turns')
        self.assertEqual([setting['key'] for setting in json.loads(self.export()[1])['settings']
                          if setting['profile'] == ''], ['quick_ask.model'])

    def test_a_new_store_has_every_member(self):
        """Each member is there, a list: empty, but for the host a new store has and each profile's allowed models."""
        document = json.loads(self.export()[1])
        kept = ('allowedModels', 'hosts')
        self.assertEqual({name: document[name] for name in settings_file.MEMBERS if name not in kept},
                         {name: [] for name in settings_file.MEMBERS if name not in kept})
        self.assertEqual(document['hosts'], [{'name': 'localhost', 'shortName': 'localhost', 'provider': 'ollama',
                                              'url': 'http://localhost:11434', 'isDefault': True, 'paid': False,
                                              'refusalFallback': True, 'cacheHour': False, 'keepNothing': False,
                                              'noTraining': False, 'region': None, 'maxInputPrice': None,
                                              'maxOutputPrice': None}])
        self.assertEqual(document['allowedModels'], [
            {'profile': profile, 'models': [] if profile == 'mcp' else [{'host': None, 'model': None}]}
            for profile in ('tab', 'cli', 'mcp', 'agent')])
        settings_file.check(document)

    def test_the_file_is_let_go_once_read_to_its_end(self):
        made = self.engine.export_settings()
        inner = getattr(self.engine, 'inner', self.engine)
        self.assertIn(made['artifactId'], inner._exports)
        read_whole(self.engine, made['artifactId'])
        self.assertNotIn(made['artifactId'], inner._exports)
        with self.assertRaises(ArtifactNotFoundError):
            self.engine.read_artifact({'artifactId': made['artifactId']})

    def test_a_file_of_the_engine_s_own_that_does_not_hold_to_the_schema_is_not_stored(self):
        self.fill()
        members = settings_file.members

        def wrong(*args):
            made = members(*args)
            made['hosts'][0]['hostId'] = 'local'  # a local id: no place for it
            return made
        with self.db._get_conn() as conn:
            before = conn.execute('SELECT COUNT(*) FROM artifacts').fetchone()[0]
        with patch.object(settings_file, 'members', wrong), self.assertRaises(EngineError) as raised:
            self.engine.export_settings()
        self.assertEqual(raised.exception.code, -32603)
        self.assertIn('hosts[1].hostId', raised.exception.message)
        with self.db._get_conn() as conn:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM artifacts').fetchone()[0], before)

    def test_a_command_the_agent_started_may_export_as_an_unmarked_command_may(self):
        self.fill()
        inner = getattr(self.engine, 'inner', self.engine)
        files = []
        for marked in (True, False):
            folder = tempfile.mkdtemp(prefix='tc')
            self.addCleanup(shutil.rmtree, folder, True)
            path = os.path.join(folder, 's')
            server = Server(path, EngineService(inner, f'unix:{path}', '0.0-test'),
                            marks=lambda _sock, marked=marked: marked).start()
            self.addCleanup(server.stop)
            checker = Checker()
            client = EngineClient(Connection.open(path, hello('test', '0', 'command'), tap=checker))
            self.addCleanup(client.close)
            with self.subTest(marked=marked):
                made, text, media_type = self.export(client)
                self.assertEqual(media_type, 'application/json')
                files.append(json.loads(text))
                if marked:  # it is marked: what writes is refused it
                    with self.assertRaises(ClientNotPermittedError):
                        client.set_setting({'key': 'limits.max_turns', 'value': 6}, WAIT)
                checker.assertClean(self)
        self.assertEqual(*[{name: made[name] for name in settings_file.MEMBERS} for made in files])
        for secret in SECRETS:
            self.assertNotIn(secret, json.dumps(files))


EXCLUDED: dict = {}
engine_modes.over_socket(globals(), SettingsFileCase, EXCLUDED)


class CheckTests(unittest.TestCase):
    """`check` on files made by hand, as an import (WP-228) will be given them."""

    def refused(self, document, field, words):
        with self.assertRaises(settings_file.FileRefused) as raised:
            settings_file.check(document)
        self.assertEqual(raised.exception.field, field)
        self.assertEqual(str(raised.exception), f'{field}: {words}')
        return raised.exception

    def changed(self, change):
        made = copy.deepcopy(EXAMPLE)
        change(made)
        return made

    def test_a_file_made_by_hand_holds_to_the_schema(self):
        settings_file.check(EXAMPLE)

    def test_a_newer_version_is_refused_whole(self):
        self.refused(self.changed(lambda made: made.update(version=2)), 'version',
                     'this file was made by a newer version of Tureen (version 2). Update Tureen to import it.')
        # Refused whole: what this version would not read in it is not judged.
        self.refused(self.changed(lambda made: made.update(version=2, theirs=[], hosts='?')), 'version',
                     'this file was made by a newer version of Tureen (version 2). Update Tureen to import it.')
        self.refused(self.changed(lambda made: made.update(version=0)), 'version',
                     'must be a whole number: 1 for this version of Tureen.')
        self.refused(self.changed(lambda made: made.update(version=True)), 'version',
                     'must be a whole number: 1 for this version of Tureen.')
        self.refused(self.changed(lambda made: made.pop('version')), 'version', 'this field is needed.')

    def test_another_format_or_no_object_is_not_a_settings_file(self):
        self.refused(self.changed(lambda made: made.update(format='tureen-conversation')), 'format',
                     'this is not a Tureen settings file.')
        self.refused(self.changed(lambda made: made.pop('format')), 'format', 'this is not a Tureen settings file.')
        self.refused([EXAMPLE], 'file', 'must be a JSON object.')

    def test_an_unknown_member_or_field_is_refused_by_its_name(self):
        self.refused(self.changed(lambda made: made.update(sessions=[])), 'sessions', 'there is no such field here.')
        self.refused(self.changed(lambda made: made['mcpServers'][0]['containedFolders'][0].update(mode='x')),
                     'mcpServers[1].containedFolders[1].mode', 'there is no such field here.')
        self.refused(self.changed(lambda made: made['hosts'][0].update(id='h1')), 'hosts[1].id',
                     'there is no such field here.')
        # A field another kind of rule has.
        self.refused(self.changed(lambda made: made['rules'][0].update(tool='git')), 'rules[1].tool',
                     'there is no such field here.')
        self.refused(self.changed(lambda made: made['rules'][1].pop('host')), 'rules[2].host',
                     'this field is needed.')
        self.refused(self.changed(lambda made: made.pop('folders')), 'folders', 'this field is needed.')
        # What a folder keeps of skills, which only the window gives it (WP-305).
        for name in ('skillChoices', 'skill_choices'):
            self.refused(self.changed(lambda made, name=name: made['folders'][0].update({name: {'sums': 'always'}})),
                         f'folders[1].{name}', 'there is no such field here.')

    def test_a_wrong_type_is_refused_by_its_name_and_a_key_in_a_marker_s_place_is_never_quoted(self):
        self.refused(self.changed(lambda made: made['hosts'][0].update(isDefault='yes')), 'hosts[1].isDefault',
                     'must be true or false.')
        self.refused(self.changed(lambda made: made.update(rules={})), 'rules', 'must be a list.')
        self.refused(self.changed(lambda made: made['folders'][0].update(path=7)), 'folders[1].path', 'must be text.')
        self.refused(self.changed(lambda made: made['mcpServers'][0].update(startSeconds='soon')),
                     'mcpServers[1].startSeconds', 'must be a number.')
        self.refused(self.changed(lambda made: made['folders'][0].update(trust='all')), 'folders[1].trust',
                     'does not fit what a settings file holds here.')
        refusal = self.refused(self.changed(lambda made: made['hosts'][0].update(apiKey=KEY)), 'hosts[1].apiKey',
                               'must be an object.')
        self.assertNotIn(KEY, str(refusal))
        refusal = self.refused(self.changed(lambda made: made['mcpServers'][0]['environment'].update(
            TOKEN={'secret': KEY})), 'mcpServers[1].environment.TOKEN.secret',
            'does not fit what a settings file holds here.')
        self.assertNotIn(KEY, str(refusal))

    def test_the_schema_s_lists_are_the_source_s(self):
        """The schema is a file kept by hand: its lists are held to the stores' and the calls' own."""
        defs = settings_file.schema()['$defs']
        self.assertEqual(settings_file.schema()['required'],
                         ['format', 'version', 'exported', 'tureen', *settings_file.MEMBERS])
        self.assertEqual(tuple(defs['Rule']['properties']['kind']['enum']), rule_store.KINDS)
        self.assertEqual(tuple(defs['Rule']['properties']['effect']['enum']), rule_store.EFFECTS)
        self.assertEqual(tuple(defs['Rule']['properties']['profile']['enum']), rule_store.RULE_PROFILES)
        self.assertEqual(tuple(defs['Allowed']['properties']['profile']['enum']), settings_descriptors.PROFILES)
        self.assertEqual(settings_file.PROFILES, settings_descriptors.PROFILES)
        self.assertEqual(defs['Setting']['properties']['profile']['enum'], ['', *settings_descriptors.PROFILES])
        self.assertEqual(tuple(defs['Role']['properties']['kind']['enum']), settings_store.ROLE_KINDS)
        self.assertEqual(tuple(defs['Server']['properties']['transport']['enum']), mcp_servers.TRANSPORTS)
        self.assertEqual(tuple(defs['Server']['properties']['trust']['enum']), mcp_servers.TRUST)
        self.assertEqual(tuple(defs['Folder']['properties']['trust']['enum']), paths.TRUST)
        self.assertEqual(settings_file.SERVER_FIELDS, server_calls.FIELDS)
        self.assertEqual(set(defs['Server']['properties']) - {'urlCredentials'}, set(server_calls.FIELDS))
        # A folder's switches for its instructions file (WP-264) and its project's skills (WP-302), and what it keeps of
        # skills by name (WP-305), are no members: a file never answers those questions, nor chooses for a folder.
        self.assertEqual(set(defs['Folder']['properties']),
                         {'path', 'showSecrets', *(field for field in agent_folders.FIELDS
                                                   if field not in ('show_secrets', 'instructions', 'skills', 'skill_choices'))})
        self.assertEqual(settings_file.SECRET, mcp_servers.SECRET)


if __name__ == '__main__':
    unittest.main()
