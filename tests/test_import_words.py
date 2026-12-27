"""What an import of the settings file would change, in words (step 9, WP-229, `import_words`): each kind's title
and detail lines, added and changed, a secret said as kept secret and never as a value, what a change names that is
not here, why one cannot be imported, the kinds in the order they are applied; the tables written out beside the
stores' own held to them; and every change a real import of a store holding one of everything leaves waiting said in
words with no secret in them. Headless."""
import json
import unittest

from src import import_words as words
from src import mcp_servers, settings_changes
from src.engine import own
from src.settings_registry import KEEP_DAYS, NOTIFY_APPROVAL, default_registry
from src.tools import paths
import test_settings_import
from test_settings_import import PLANTED, ImportCase

SECRET = {'secret': True}
HOME = {'name': 'Home', 'provider': 'ollama'}
LAB = {'name': 'Lab', 'provider': 'openai'}


def change(change_id, kind, action, named, now, becomes, **more) -> dict:
    return {'id': change_id, 'kind': kind, 'action': action, 'named': named, 'now': now, 'becomes': becomes,
            'importable': True, **more}


class TableTests(unittest.TestCase):
    def test_what_is_written_out_here_is_the_stores_own(self):
        self.assertEqual(words.KINDS, settings_changes.KINDS)
        self.assertEqual(words.KINDS, own.IMPORT_KINDS)
        self.assertEqual(words.MOST_BYTES, settings_changes.MOST_BYTES)
        self.assertEqual(words.TRANSPORTS, mcp_servers.TRANSPORTS)
        self.assertEqual(words.SERVER_TRUST, mcp_servers.TRUST)
        self.assertEqual(words.FOLDER_TRUST, paths.TRUST)
        self.assertEqual(len(words.transport_words()), len(words.TRANSPORTS))
        self.assertEqual(len(words.server_trust_words()), len(words.SERVER_TRUST))
        self.assertEqual(len(words.folder_trust_titles()), len(words.FOLDER_TRUST))
        self.assertEqual([words.kind_title(kind) for kind in words.KINDS],
                         ['Hosts', 'Servers', 'Granted Folders', 'Settings', 'Rules', 'Allowed Models', 'Roles'])


class WordsTests(unittest.TestCase):
    def setUp(self):
        self.registry = default_registry()

    def said(self, made, tool_title=str) -> tuple:
        return words.title(made, self.registry, tool_title), words.details(made, self.registry, tool_title)

    def test_a_host_added_and_changed(self):
        added = change('hosts[1]', 'host', 'add', LAB, None,
                       {'name': 'Lab', 'shortName': 'lab', 'provider': 'openai', 'url': 'https://lab.example',
                        'isDefault': False, 'paid': True},
                       importable=False, reason='Its type needs a key.')
        self.assertEqual(self.said(added), ('Add the host Lab (openai)',
                                            ['Short name: lab', 'Server address: https://lab.example',
                                             'Default Host: No', 'Paid: Yes',
                                             'Cannot Be Imported: Its type needs a key.']))
        changed = change('hosts[2]', 'host', 'change', HOME, {'url': 'http://a:11434', 'paid': False},
                         {'url': 'http://b:11434', 'paid': True})
        self.assertEqual(self.said(changed), ('Change the host Home (ollama)',
                                              ['Server address: http://a:11434 → http://b:11434', 'Paid: No → Yes']))
        # WP-245: the host's switch for another model answering a declined request.
        switched = change('hosts[3]', 'host', 'change', HOME, {'refusalFallback': True}, {'refusalFallback': False})
        self.assertEqual(self.said(switched), ('Change the host Home (ollama)',
                                               ['Let another model answer a declined request: Yes → No']))
        # WP-350: the host's switch for a cache kept an hour.
        switched = change('hosts[4]', 'host', 'change', HOME, {'cacheHour': False}, {'cacheHour': True})
        self.assertEqual(self.said(switched), ('Change the host Home (ollama)',
                                               ['Keep an Agent Run’s Cache for an Hour: No → Yes']))
        # WP-352: a gateway's two switches and its region.
        router = {'name': 'Gate', 'provider': 'vercel'}
        switched = change('hosts[5]', 'host', 'change', router, {'keepNothing': False, 'noTraining': True, 'region': None},
                          {'keepNothing': True, 'noTraining': False, 'region': 'jp'})
        self.assertEqual(self.said(switched), ('Change the host Gate (vercel)', [
            'Only Providers That Keep Nothing: No → Yes', 'Only Providers That Do Not Train on Requests: Yes → No',
            'Region: Any → Japan']))
        # WP-353: an OpenRouter host's price ceiling.
        router = {'name': 'Router', 'provider': 'openrouter'}
        priced = change('hosts[6]', 'host', 'change', router, {'maxInputPrice': None, 'maxOutputPrice': 2.0},
                        {'maxInputPrice': 0.5, 'maxOutputPrice': None})
        self.assertEqual(self.said(priced), ('Change the host Router (openrouter)', [
            'Most per 1M Input Tokens (US dollars): None → $0.5', 'Most per 1M Output Tokens (US dollars): $2 → None']))

    def test_a_server_added_and_changed_its_secret_kept_secret(self):
        added = change('mcpServers[1]', 'server', 'add', {'name': 'files'}, None,
                       {'name': 'files', 'transport': 'stdio', 'command': 'npx', 'arguments': ['-y', 'a b'],
                        'environment': {'MODE': 'plain', 'TOKEN': SECRET}, 'isEnabled': False, 'trust': 'ask_writes',
                        'contained': True, 'containedFolders': [{'path': '/srv', 'write': True}]},
                       notes=['A note the engine gives.'])
        self.assertEqual(self.said(added), (
            'Add the server files',
            ['Started As: A Program on This Computer (stdio)', 'Command: npx',
             "Arguments, separated by spaces: -y 'a b'", 'Environment: MODE=plain, TOKEN=(kept secret)',
             'Switched on: No', 'When to Ask: Ask for Writes', 'Run in a Sandbox: Yes',
             'Folders: /srv (Read and Write)', 'A note the engine gives.']))
        changed = change('mcpServers[2]', 'server', 'change', {'name': 'web'},
                         {'url': 'https://a.example/mcp', 'headers': {'Authorization': SECRET}, 'isEnabled': True},
                         {'url': 'https://b.example/mcp', 'headers': {'Authorization': SECRET, 'X': 'y'},
                          'isEnabled': False})
        self.assertEqual(self.said(changed), (
            'Change the server web',
            ['Address: https://a.example/mcp → https://b.example/mcp',
             'Headers: Authorization=(kept secret) → Authorization=(kept secret), X=y', 'Switched on: Yes → No']))

    def test_telling_a_server_a_run_s_folders_is_said_by_the_switch_s_own_title(self):
        """WP-232: `roots`, changed or given to a server added, in the servers page's words."""
        changed = change('mcpServers[1]', 'server', 'change', {'name': 'files'},
                         {'roots': False, 'isEnabled': True}, {'roots': True, 'isEnabled': False})
        self.assertEqual(self.said(changed), ('Change the server files', [
            'Switched on: Yes → No', 'Tell This Server the Agent’s Folders: No → Yes']))
        added = change('mcpServers[2]', 'server', 'add', {'name': 'web'}, None,
                       {'name': 'web', 'transport': 'http', 'url': 'https://a.example/mcp', 'isEnabled': False,
                        'roots': True})
        self.assertIn('Tell This Server the Agent’s Folders: Yes', self.said(added)[1])

    def test_a_server_s_resources_are_said_by_the_switch_s_own_title(self):
        """WP-366: `resources`, changed or given to a server added, in the servers page's words."""
        changed = change('mcpServers[1]', 'server', 'change', {'name': 'files'},
                         {'resources': False, 'isEnabled': True}, {'resources': True, 'isEnabled': False})
        self.assertEqual(self.said(changed), ('Change the server files', [
            'Switched on: Yes → No', 'Resources and Prompts: No → Yes']))
        added = change('mcpServers[2]', 'server', 'add', {'name': 'web'}, None,
                       {'name': 'web', 'transport': 'http', 'url': 'https://a.example/mcp', 'isEnabled': False,
                        'resources': True})
        self.assertIn('Resources and Prompts: Yes', self.said(added)[1])

    def test_a_folder_added_and_changed(self):
        added = change('folders[1]', 'folder', 'add', {'path': '/home/u/code'}, None,
                       {'path': '/home/u/code', 'trust': 'ask', 'network': False, 'environment': {}})
        self.assertEqual(self.said(added), ('Grant the folder /home/u/code',
                                            ['Trust Level: Ask Before Writing', 'Network: No']))
        changed = change('folders[2]', 'folder', 'change', {'path': '/home/u/notes'}, {'trust': 'read_only'},
                         {'trust': 'trusted'})
        self.assertEqual(self.said(changed), ('Change the folder /home/u/notes',
                                              ['Trust Level: Read Only → Write Without Asking']))

    def test_a_setting_for_every_profile_and_for_one_against_its_value_or_its_default(self):
        changed = change('settings[1]', 'setting', 'change', {'key': KEEP_DAYS, 'profile': ''}, {'value': 30},
                         {'value': 12})
        self.assertEqual(self.said(changed), (f'Set Keep activity for (days) ({KEEP_DAYS})', ['12, was 30']))
        added = change('settings[2]', 'setting', 'add', {'key': 'approval.write', 'profile': 'mcp'}, None,
                       {'value': 'never'})
        default = self.registry.get('approval.write')
        was = words.value_words(default, default.profile_defaults.get('mcp', default.default))
        self.assertEqual(self.said(added), ('Set Writing files (approval.write) for MCP clients',
                                            [f'Allow Without Asking, was {was}']))
        self.assertEqual(words.applied_words({'key': NOTIFY_APPROVAL, 'profile': '', 'value': False}, self.registry),
                         f'A run waits for an answer ({NOTIFY_APPROVAL}): Off')
        unknown = change('settings[3]', 'setting', 'change', {'key': 'no.such', 'profile': ''}, {'value': 1},
                         {'value': 2})
        self.assertEqual(self.said(unknown), ('Set no.such (no.such)', ['2, was 1']))
        # An empty value by the descriptor's word for it (WP-240): the reply's length, automatic, both ways.
        emptied = change('settings[4]', 'setting', 'change', {'key': 'agent.max_output_tokens', 'profile': ''},
                         {'value': 2000}, {'value': None})
        self.assertEqual(self.said(emptied)[1], ['Automatic, was 2000'])
        fixed = change('settings[5]', 'setting', 'add', {'key': 'agent.max_output_tokens', 'profile': 'cli'}, None,
                       {'value': 0})
        self.assertEqual(self.said(fixed)[1], ['0, was Automatic'])
        self.assertEqual(words.value_words(self.registry.get(KEEP_DAYS), None), 'Not set')

    def test_rules_by_preferences_words_with_what_they_need(self):
        added = change('rules[1]', 'rule', 'add', {'kind': 'tool', 'profile': '', 'tool': 'kit_read'}, None,
                       {'effect': 'allow'})
        self.assertEqual(self.said(added, lambda name: {'kit_read': 'Look'}[name]),
                         ('Add a rule: Always allow Look', []))
        changed = change('rules[2]', 'rule', 'change',
                         {'kind': 'tool', 'profile': 'mcp', 'tool': 'generate_text', 'host': LAB, 'model': 'gpt'},
                         {'effect': 'allow'}, {'effect': 'deny'}, needs=[{'host': LAB, 'inFile': True}])
        self.assertEqual(self.said(changed), (
            'Change a rule: Never allow generate_text to use gpt on Lab (openai)',
            ['Never allow generate_text to use gpt on Lab (openai), was Always allow generate_text to use gpt on Lab '
             '(openai)', 'For MCP clients only',
             'It names the host Lab (openai), which this file adds: accept that too.']))
        server = change('rules[3]', 'rule', 'add', {'kind': 'mcp_tool', 'profile': '', 'tool': 'read',
                                                    'server': 'ghost'}, None, {'effect': 'allow'},
                        needs=[{'server': 'ghost', 'inFile': False}])
        self.assertEqual(self.said(server), ('Add a rule: Always allow read of the server ghost',
                                             ['It names the server ghost, which is not here.']))
        command = change('rules[4]', 'rule', 'add', {'kind': 'command', 'profile': '', 'prefix': ['git', 'log x']},
                         None, {'effect': 'deny'})
        self.assertEqual(self.said(command)[0], "Add a rule: Never allow commands starting with git 'log x'")

    def test_allowed_models_say_only_those_added(self):
        made = change('allowedModels[1]', 'allowedModels', 'change', {'profile': 'cli'},
                      {'models': [{'host': None}]},
                      {'models': [{'host': None}, {'host': HOME, 'model': 'qwen'}, {'host': LAB, 'model': None}]})
        self.assertEqual(self.said(made), ('Allow 2 more models for commands',
                                           ['qwen on Home (ollama)', 'Every model of Lab (openai)']))
        one = change('allowedModels[2]', 'allowedModels', 'add', {'profile': 'agent'}, None,
                     {'models': [{'host': None}]})
        self.assertEqual(self.said(one), ('Allow 1 more model for agent runs', ['Any model on any host']))

    def test_roles_added_and_bound(self):
        added = change('roles[1]', 'role', 'add', {'name': 'critic', 'kind': 'chat'}, None,
                       {'binding': {'host': HOME, 'model': 'qwen'}})
        self.assertEqual(self.said(added), ('Add the role critic', ['Model: qwen on Home (ollama)']))
        unbound = change('roles[2]', 'role', 'add', {'name': 'poet', 'kind': 'chat'}, None, {'binding': None})
        self.assertEqual(self.said(unbound), ('Add the role poet', []))
        bound = change('roles[3]', 'role', 'change', {'name': 'summary', 'kind': 'chat'}, {'binding': None},
                       {'binding': {'host': HOME, 'model': 'qwen'}})
        self.assertEqual(self.said(bound), ('Bind the role summary', ['qwen on Home (ollama), was None']))

    def test_grouped_in_the_order_they_are_applied_and_counted(self):
        made = [change('roles[1]', 'role', 'add', {'name': 'a', 'kind': 'chat'}, None, {'binding': None}),
                change('hosts[1]', 'host', 'add', HOME, None, {}),
                change('roles[2]', 'role', 'add', {'name': 'b', 'kind': 'chat'}, None, {'binding': None}),
                change('settings[1]', 'setting', 'add', {'key': KEEP_DAYS, 'profile': ''}, None, {'value': 3})]
        self.assertEqual([(kind, [item['id'] for item in items]) for kind, items in words.grouped(made)],
                         [('host', ['hosts[1]']), ('setting', ['settings[1]']), ('role', ['roles[1]', 'roles[2]'])])
        self.assertEqual(words.waiting_words(1), '1 change waits for confirmation in Tureen’s window')
        self.assertEqual(words.waiting_words(3), '3 changes wait for confirmation in Tureen’s window')
        self.assertEqual(words.too_large_words('big.json'),
                         'big.json: a settings file is at most 1 MiB; this one is larger.')


class RealImportTests(ImportCase):
    def test_every_change_of_a_store_holding_one_of_everything_is_said_with_no_secret(self):
        self.fill()
        data = json.dumps(self.document()).encode('utf-8')
        # Into an empty store of another runtime, as on another computer.
        target, _keys = test_settings_import.RoundTripTests.target(self)  # its loader finds no case here
        file = target.artifact_store.write(data, 'application/json')
        artifact = target.write(lambda: target.artifact_store.add(file))['id']
        made = target.import_settings({'artifactId': artifact, 'filename': 'carried.json'})
        registry = default_registry()
        seen = set()
        for found in made['waiting']:
            with self.subTest(change=found['id']):
                said = words.title(found, registry)
                self.assertNotEqual(said, found['id'])
                lines = words.details(found, registry)
                for planted in PLANTED:
                    self.assertNotIn(planted, ' '.join([said, *lines]))
                seen.add(found['kind'])
        self.assertEqual(seen, set(words.KINDS))
        for found in made['applied']:
            self.assertNotEqual(words.applied_words(found, registry), '')


class SkillWordsTests(unittest.TestCase):
    def test_what_an_agent_chooses_of_skills_and_which_are_not_on(self):
        for value, said in (({}, ('On', [])), ({'on': False}, ('Off', [])),
                            ({'choices': {'a': 'always', 'b': 'off', 'c': 'choose'}},
                             ('On', ['a: Always Loaded', 'b: Off', 'c: Model Chooses']))):
            with self.subTest(value=value):
                self.assertEqual(words.skills_words(value), said)
        self.assertEqual(words.not_on_words(['a', 'b']),
                         'Names skills that are not on here, and runs without them: a, b.')
