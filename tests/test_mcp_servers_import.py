"""Import and export of outside MCP servers (step 6, WP-157), headless: files in the shapes Claude Desktop, Claude Code,
VS Code (its `mcp.json` and its settings) and goose (its YAML, and the same shape in JSON) write, made up here; each
entry that can be read arriving as `servers/add` takes it, off, and each that cannot said by its name while the rest
still arrive; names taken or unfit offered another; values that look secret offered as secret; variables the other
program fills left out or kept, and said; `sse` kept as HTTP and said. Files that cannot be read at all, in words. The
part of YAML read, and what is refused with its line. Through the engine: `servers/add` with `importedFrom` keeps the
server off, added by `import` with the file's name, with no tool accepted; a path is refused; in the Flatpak a stdio
entry is kept, off. An export read back in gives the same servers without their secrets."""
import json
import os
import tempfile
import unittest
from unittest.mock import patch

from src import flatpak
from src.engine.errors import InvalidParamsError
from src.mcp_import import (SECRET_PLACEHOLDER, Entry, ImportRefused, Yaml, YamlError, export, looks_secret,
                            offered_name, params, read)
from test_mcp_servers import HEADER, TOKEN, ServerCase

SSE_WORDS = ('It uses HTTP with server-sent events, an older transport Tureen does not speak; it is kept as an HTTP '
             'server: test it before turning it on.')

CLAUDE_DESKTOP = {'mcpServers': {
    'filesystem': {'command': 'npx', 'args': ['-y', '@modelcontextprotocol/server-filesystem', '/home/ann/Notes']},
    'weather': {'command': '/usr/local/bin/weather-mcp', 'args': [], 'env': {'WEATHER_API_KEY': 'wk-123',
                                                                              'UNITS': 'metric'}},
}}

CLAUDE_CODE = {'mcpServers': {
    'tracker': {'type': 'http', 'url': 'https://tracker.example/mcp',
                'headers': {'Authorization': 'Bearer tk-9', 'X-Team': 'blue'}},
    'legacy': {'type': 'sse', 'url': 'https://legacy.example/sse', 'headers': {'X-Api-Key': 'lk-1'}},
    'local': {'type': 'stdio', 'command': 'python3', 'args': ['server.py', '--root', '${HOME}/work'],
              'env': {'DB_TOKEN': '${DB_TOKEN}', 'MODE': 'fast'}},
    'socket': {'type': 'ws', 'url': 'ws://localhost:9000'},
    'broken': ['not', 'an', 'object'],
    'helper': {'type': 'http', 'url': 'https://helper.example/mcp', 'headersHelper': '/usr/bin/get-headers'},
    'nothing': {'description': 'neither a command nor an address'},
}}

VSCODE = {
    'inputs': [{'type': 'promptString', 'id': 'api-key', 'description': 'The API key', 'password': True}],
    'servers': {
        'github': {'type': 'http', 'url': 'https://api.example.com/mcp/',
                   'headers': {'Authorization': 'Bearer ${input:api-key}'}},
        'perplexity': {'type': 'stdio', 'command': 'npx', 'args': ['-y', 'server-perplexity-ask'],
                       'env': {'PERPLEXITY_API_KEY': '${input:api-key}'}, 'envFile': '${workspaceFolder}/.env',
                       'cwd': '${workspaceFolder}'},
        'plain': {'command': 'uvx', 'args': ['mcp-server-time'], 'cwd': '/srv/time'},
    },
}

VSCODE_SETTINGS = {'editor.fontSize': 14, 'mcp': {'servers': {'time': {'type': 'stdio', 'command': 'uvx',
                                                                        'args': ['mcp-server-time']}}}}

GOOSE = """\
# goose's configuration, made up for the test
GOOSE_PROVIDER: ollama
GOOSE_MODEL: small
extensions:
  developer:
    bundled: true
    display_name: Developer
    enabled: true
    name: developer
    timeout: 300
    type: builtin
  github:
    args:
    - -y
    - '@modelcontextprotocol/server-github'
    bundled: null
    cmd: npx
    description: |-
      GitHub's issues
      and pull requests
    enabled: true
    env_keys:
    - GITHUB_PERSONAL_ACCESS_TOKEN
    envs: {}
    name: github
    timeout: 300
    type: stdio
  notes:
    available_tools: []
    cmd: "/opt/notes/bin/notes-mcp"
    args: ["--root", '/srv/notes']
    envs:
      NOTES_SECRET: ns-1
      NOTES_MODE: read
    enabled: false
    name: notes
    type: stdio
  remote:
    enabled: true
    envs: {}
    env_keys: []
    headers: {Authorization: Bearer rk-2, X-Team: blue}
    name: remote
    timeout: 120
    type: streamable_http
    uri: https://remote.example/mcp
  stream:
    name: stream
    type: sse
    uri: http://localhost:8000/sse
"""

GOOSE_JSON = {'extensions': {'search': {'type': 'streamable_http', 'uri': 'https://search.example/mcp',
                                        'headers': {}, 'envs': {}, 'env_keys': [], 'timeout': 60}}}


def encoded(document) -> bytes:
    return json.dumps(document).encode('utf-8')


def by_source(entries) -> dict:
    return {entry.source: entry for entry in entries}


def unread_of(unread) -> dict:
    return {item.source: item.words for item in unread}


class ShapeTests(unittest.TestCase):
    def test_claude_desktop(self):
        entries, unread = read(encoded(CLAUDE_DESKTOP))
        self.assertEqual(unread, [])
        self.assertEqual([entry.source for entry in entries], ['filesystem', 'weather'])
        found = by_source(entries)
        self.assertEqual(found['filesystem'].fields, {
            'transport': 'stdio', 'command': 'npx', 'arguments': ['-y', '@modelcontextprotocol/server-filesystem',
                                                                  '/home/ann/Notes'],
            'environment': {}, 'workingFolder': None, 'isEnabled': False})
        weather = found['weather']
        self.assertEqual((weather.name, weather.fields['environment'], weather.secrets, weather.notes),
                         ('weather', {'WEATHER_API_KEY': 'wk-123', 'UNITS': 'metric'},
                          [('environment', 'WEATHER_API_KEY')], []))

    def test_claude_code_with_its_types_and_what_cannot_be_read_entry_by_entry(self):
        entries, unread = read(encoded(CLAUDE_CODE))
        found = by_source(entries)
        self.assertEqual(list(found), ['tracker', 'legacy', 'local', 'helper'])
        tracker = found['tracker']
        self.assertEqual(tracker.fields, {'transport': 'http', 'url': 'https://tracker.example/mcp',
                                          'headers': {'Authorization': 'Bearer tk-9', 'X-Team': 'blue'},
                                          'isEnabled': False})
        self.assertEqual((tracker.secrets, tracker.notes), ([('headers', 'Authorization')], []))
        # `sse` is kept as HTTP, and said.
        legacy = found['legacy']
        self.assertEqual((legacy.fields['transport'], legacy.fields['url'], legacy.secrets, legacy.notes),
                         ('http', 'https://legacy.example/sse', [('headers', 'X-Api-Key')], [SSE_WORDS]))
        # Claude Code's variables: a value of the environment left out, one in the arguments kept; each said.
        local = found['local']
        self.assertEqual((local.fields['arguments'], local.fields['environment'], local.secrets),
                         (['server.py', '--root', '${HOME}/work'], {'MODE': 'fast'}, []))
        self.assertEqual(local.notes, [
            'args names a variable of the program that wrote this file, which Tureen does not fill: edit it before '
            'turning the server on.',
            'The value of DB_TOKEN names a variable of the program that wrote this file, which Tureen does not fill, '
            'so it was left out: enter it in the server’s editor.'])
        self.assertEqual(found['helper'].notes, ['Not read, as Tureen has no such setting: headersHelper.'])
        self.assertEqual(unread_of(unread), {
            'socket': 'Its type ws is not one Tureen can use.',
            'broken': 'This entry is not a server’s settings.',
            'nothing': 'It has neither a command nor an address.'})

    def test_vscode_its_inputs_cannot_be_filled_and_are_said_per_entry(self):
        entries, unread = read(encoded(VSCODE))
        self.assertEqual(unread, [])
        found = by_source(entries)
        github = found['github']
        self.assertEqual((github.fields['headers'], github.secrets), ({}, []))
        self.assertEqual(github.notes, ['VS Code asks for the value of Authorization as the server starts; Tureen '
                                        'cannot, so it was left out: enter it in the server’s editor.'])
        perplexity = found['perplexity']
        self.assertEqual((perplexity.fields['environment'], perplexity.fields['workingFolder']),
                         ({}, '${workspaceFolder}'))
        self.assertEqual(perplexity.notes, [
            'VS Code asks for the value of PERPLEXITY_API_KEY as the server starts; Tureen cannot, so it was left '
            'out: enter it in the server’s editor.',
            'cwd names a variable of the program that wrote this file, which Tureen does not fill: edit it before '
            'turning the server on.',
            'Not read, as Tureen has no such setting: envFile.'])
        self.assertEqual(found['plain'].fields, {'transport': 'stdio', 'command': 'uvx',
                                                 'arguments': ['mcp-server-time'], 'environment': {},
                                                 'workingFolder': '/srv/time', 'isEnabled': False})
        # VS Code's settings, `mcp.servers`.
        entries, unread = read(encoded(VSCODE_SETTINGS))
        self.assertEqual(([entry.source for entry in entries], unread), (['time'], []))

    def test_goose_yaml_and_its_shape_in_json(self):
        entries, unread = read(GOOSE.encode('utf-8'))
        self.assertEqual(unread_of(unread), {'developer': 'This is one of goose’s own extensions, which only goose '
                                                          'runs.'})
        found = by_source(entries)
        self.assertEqual(list(found), ['github', 'notes', 'remote', 'stream'])
        github = found['github']
        self.assertEqual(github.fields, {'transport': 'stdio', 'command': 'npx',
                                         'arguments': ['-y', '@modelcontextprotocol/server-github'],
                                         'environment': {}, 'workingFolder': None, 'callSeconds': 300,
                                         'isEnabled': False})
        self.assertEqual(github.notes, ['goose keeps GITHUB_PERSONAL_ACCESS_TOKEN in its own keyring, so the file '
                                        'does not hold it: enter it in the server’s editor.'])
        notes = found['notes']
        self.assertEqual((notes.fields['command'], notes.fields['arguments'], notes.fields['environment'],
                          notes.secrets, notes.notes),
                         ('/opt/notes/bin/notes-mcp', ['--root', '/srv/notes'],
                          {'NOTES_SECRET': 'ns-1', 'NOTES_MODE': 'read'}, [('environment', 'NOTES_SECRET')],
                          ['Not read, as Tureen has no such setting: available_tools.']))
        remote = found['remote']
        self.assertEqual(remote.fields, {'transport': 'http', 'url': 'https://remote.example/mcp',
                                         'headers': {'Authorization': 'Bearer rk-2', 'X-Team': 'blue'},
                                         'callSeconds': 120, 'isEnabled': False})
        self.assertEqual(remote.secrets, [('headers', 'Authorization')])
        self.assertEqual(found['stream'].notes, [SSE_WORDS])
        entries, unread = read(encoded(GOOSE_JSON))
        self.assertEqual([(entry.source, entry.fields['url'], entry.fields['callSeconds']) for entry in entries],
                         [('search', 'https://search.example/mcp', 60)])

    def test_names_taken_or_unfit_are_offered_another(self):
        document = {'mcpServers': {'notes': {'command': 'a'}, 'Notes': {'command': 'b'}, 'tureen': {'command': 'c'},
                                   'my server!': {'command': 'd'}, 'x' * 40: {'command': 'e'}}}
        entries, _unread = read(encoded(document), taken=['NOTES'])
        self.assertEqual([entry.name for entry in entries],
                         ['notes-2', 'Notes-3', 'tureen-2', 'my-server', 'x' * 32])
        self.assertEqual(entries[0].notes, ['Imported as notes-2: its own name is taken, or is not one Tureen can '
                                            'use.'])
        self.assertEqual(entries[4].notes[0][:14], 'Imported as xx')
        self.assertEqual(offered_name('a__b--c', []), 'a_b-c')
        self.assertEqual(offered_name('!!!', []), 'server')
        self.assertEqual(offered_name('y' * 32, ['y' * 32]), 'y' * 30 + '-2')

    def test_what_looks_secret(self):
        for name in ('Authorization', 'authorization', 'API_KEY', 'GITHUB_TOKEN', 'CLIENT_SECRET', 'X-Api-Key'):
            self.assertTrue(looks_secret(name), name)
        for name in ('X-Team', 'MODE', 'KEYS_PATH', 'TOKENS_DIR'):
            self.assertFalse(looks_secret(name), name)

    def test_in_the_flatpak_a_stdio_entry_is_kept_and_said_to_stay_off(self):
        entries, _unread = read(encoded(CLAUDE_DESKTOP), flatpak=True)
        self.assertEqual([entry.notes[-1] for entry in entries],
                         ['Off: the Flatpak does not start servers over stdio.'] * 2)
        entries, _unread = read(encoded({'mcpServers': {'web': {'url': 'https://a.example/mcp'}}}), flatpak=True)
        self.assertEqual(entries[0].notes, [])

    def test_files_that_cannot_be_read_at_all(self):
        for data, words in (
                (b'\xff\xfe{', 'This file is not text in UTF-8.'),
                (b'{"mcpServers": {', 'This file is not JSON: line 1, column 17.'),
                (b'[1, 2]', 'This file lists no MCP servers: Tureen reads mcpServers (Claude Desktop, Claude Code), '
                            'servers (VS Code) and extensions (goose).'),
                (b'{"other": {}}', 'This file lists no MCP servers: Tureen reads mcpServers (Claude Desktop, Claude '
                                   'Code), servers (VS Code) and extensions (goose).'),
                (b'extensions:\n  a: &anchor\n    type: stdio\n', 'This file is neither JSON nor YAML as goose '
                                                                   'writes it: line 2.'),
                (b' ' * (1024 * 1024 + 1), 'This file is larger than 1024 KiB: it cannot be a list of servers.')):
            with self.subTest(words=words):
                with self.assertRaises(ImportRefused) as raised:
                    read(data)
                self.assertEqual(str(raised.exception), words)

    def test_params_send_the_secrets_confirmed_and_name_the_file(self):
        entry = Entry('tracker', 'tracker', {'transport': 'http', 'url': 'https://a.example/mcp',
                                             'headers': {'Authorization': 'Bearer x', 'X-Team': 'blue'},
                                             'isEnabled': False})
        self.assertEqual(params(entry, 'mine', {('headers', 'Authorization')}, 'mcp.json'),
                         {'name': 'mine', 'transport': 'http', 'url': 'https://a.example/mcp',
                          'headers': {'Authorization': {'secret': 'Bearer x'}, 'X-Team': 'blue'},
                          'isEnabled': False, 'importedFrom': 'mcp.json'})
        self.assertEqual(params(entry, 'mine', set(), None)['headers'], {'Authorization': 'Bearer x',
                                                                          'X-Team': 'blue'})


class YamlTests(unittest.TestCase):
    def test_the_part_goose_writes(self):
        text = ('a:\n  b: 1\n  c: 2.5\n  d: ~\n  e: true\n  f: "x\\ty \\u00e9"\n  g: \'it\'\'s\'\n'
                '  h:\n    - one\n    - two # a comment\n  i: [1, "two", {k: v}]\n  j: {}\n  k: |\n    l1\n    l2\n'
                '  l: >-\n    folded\n    text\n  m:\n  - n: 1\n    o: 2\n  - p\n')
        self.assertEqual(Yaml(text).document(), {'a': {
            'b': 1, 'c': 2.5, 'd': None, 'e': True, 'f': 'x\ty é', 'g': "it's", 'h': ['one', 'two'],
            'i': [1, 'two', {'k': 'v'}], 'j': {}, 'k': 'l1\nl2\n', 'l': 'folded text', 'm': [{'n': 1, 'o': 2}, 'p']}})
        self.assertEqual(Yaml('---\nurl: http://a.example:8080/x\n').document(), {'url': 'http://a.example:8080/x'})

    def test_what_is_refused_with_its_line(self):
        for text, line in (('a: &x 1\n', 1), ('a:\n\tb: 1\n', 2), ('a: b: c\n', 1), ('just words\n', 1),
                           ("a: 'open\n", 1), ('a: 1\na: 2\n', 2), ('a: [1, 2\n', 1), ('a: !!str 1\n', 1),
                           ('a:\n  b: 1\n c: 2\n', 3), ('a: *x\n', 1)):
            with self.subTest(text=text):
                with self.assertRaises(YamlError) as raised:
                    Yaml(text).document()
                self.assertEqual(raised.exception.line, line)


class ImportEngineTests(ServerCase):
    """`servers/add` with `importedFrom`, and an export read back in, over an engine in process."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.info = os.path.join(self.temp.name, 'flatpak-info')
        sandbox = patch.object(flatpak, 'FLATPAK_INFO', self.info)
        sandbox.start()
        self.addCleanup(sandbox.stop)
        super().setUp()

    def test_an_imported_server_arrives_off_marked_import_with_no_tool_accepted(self):
        made = self.call('add_server', {'name': 'tracker', 'transport': 'http', 'url': 'https://a.example/mcp',
                                        'isEnabled': True, 'importedFrom': 'mcp.json'})
        self.assertEqual((made['isEnabled'], made['addedBy'], made['addedRef'], made['toolCounts']),
                         (False, 'import', 'mcp.json', {'accepted': 0, 'marked': 0}))
        self.assertEqual(self.db.servers.tool_list(made['id']), [])
        plain = self.call('add_server', {'name': 'web', 'transport': 'http', 'url': 'https://b.example/mcp'})
        self.assertEqual((plain['isEnabled'], plain['addedBy'], plain['addedRef']), (True, 'preferences', None))
        for name in ('/home/ann/mcp.json', ''):
            with self.subTest(name=name):
                with self.assertRaises(InvalidParamsError):
                    self.engine.add_server({'name': 'other', 'transport': 'http', 'url': 'https://c.example/mcp',
                                            'importedFrom': name})
        # In the Flatpak, a stdio entry is kept, off.
        with open(self.info, 'w', encoding='utf-8') as file:
            file.write('[Application]\n')
        kept = self.call('add_server', {'name': 'notes', 'transport': 'stdio', 'command': 'notes-server',
                                        'importedFrom': 'claude_desktop_config.json'})
        self.assertEqual((kept['isEnabled'], kept['state'], kept['addedBy']),
                         (False, {'state': 'off'}, 'import'))

    def test_an_export_read_back_in_gives_the_same_servers_without_their_secrets(self):
        originals = [
            self.call('add_server', {'name': 'notes', 'transport': 'stdio', 'command': 'notes-server',
                                     'arguments': ['--root', '/srv/notes'], 'workingFolder': '/srv',
                                     'environment': {'NOTES_MODE': 'read', 'NOTES_TOKEN': {'secret': TOKEN}}}),
            self.call('add_server', {'name': 'tracker', 'transport': 'http', 'url': 'https://tracker.example/mcp',
                                     'headers': {'Authorization': {'secret': HEADER}, 'X-Team': 'blue'}}),
            self.call('add_server', {'name': 'time', 'transport': 'stdio', 'command': 'uvx',
                                     'arguments': ['mcp-server-time']}),
        ]
        text = export(self.call('list_servers')['servers'])
        for secret in (TOKEN, HEADER):
            self.assertNotIn(secret, text)
        self.assertEqual(json.loads(text), {'mcpServers': {
            'notes': {'command': 'notes-server', 'args': ['--root', '/srv/notes'],
                      'env': {'NOTES_MODE': 'read', 'NOTES_TOKEN': SECRET_PLACEHOLDER}, 'cwd': '/srv'},
            'time': {'command': 'uvx', 'args': ['mcp-server-time']},
            'tracker': {'type': 'http', 'url': 'https://tracker.example/mcp',
                        'headers': {'Authorization': SECRET_PLACEHOLDER, 'X-Team': 'blue'}}}})
        for server in originals:
            self.assertEqual(self.call('remove_server', {'id': server['id']}), {'removed': True})
        entries, unread = read(text.encode('utf-8'), taken=[])
        self.assertEqual(unread, [])
        self.assertEqual([entry.notes for entry in entries], [
            ['The secret value of NOTES_TOKEN was not in the file: enter it in the server’s editor.'], [],
            ['The secret value of Authorization was not in the file: enter it in the server’s editor.']])
        for entry in entries:
            self.call('add_server', params(entry, entry.name, entry.secrets, 'mcp-servers.json'))
        fields = ('name', 'transport', 'command', 'arguments', 'workingFolder', 'environment', 'url', 'headers')
        back = {server['name']: server for server in self.call('list_servers')['servers']}
        for original in originals:
            again = back[original['name']]
            for part in ('environment', 'headers'):
                original[part] = {name: value for name, value in original[part].items() if value != {'secret': True}}
            self.assertEqual({name: again[name] for name in fields}, {name: original[name] for name in fields})
            self.assertEqual((again['isEnabled'], again['addedBy'], again['addedRef']),
                             (False, 'import', 'mcp-servers.json'))
        self.assertEqual(self.keys.server_secrets, {})

    def test_an_imported_server_has_its_sandbox_s_network_on_and_the_export_keeps_claude_desktop_s_form(self):
        """WP-224: a file of another program says nothing of a sandbox, so an imported server takes the default, its
        sandbox's network on. The export is Claude Desktop's form, which holds no sandbox: a contained server with its
        network off is written as any other, as `contained` and its folders are not written either."""
        quiet = self.call('add_server', {'name': 'quiet', 'transport': 'stdio', 'command': 'quiet-server',
                                         'contained': True, 'containedNetwork': False})
        text = export(self.call('list_servers')['servers'])
        self.assertEqual(json.loads(text), {'mcpServers': {'quiet': {'command': 'quiet-server', 'args': []}}})
        self.assertEqual(self.call('remove_server', {'id': quiet['id']}), {'removed': True})
        entries, unread = read(text.encode('utf-8'), taken=[])
        self.assertEqual((unread, [entry.notes for entry in entries]), ([], [[]]))
        self.assertNotIn('containedNetwork', entries[0].fields)
        made = self.call('add_server', params(entries[0], entries[0].name, entries[0].secrets, 'mcp-servers.json'))
        self.assertEqual((made['contained'], made['containedNetwork'], made['isEnabled']), (False, True, False))
        self.assertIs(self.db.servers.get(made['id'])['contained_network'], True)

    def test_an_imported_server_is_told_no_folder_and_the_export_does_not_write_the_switch(self):
        """WP-232: Claude Desktop's form says nothing of a run's folders, so an imported server is not told them; a
        server here that is told them is written out as any other."""
        told = self.call('add_server', {'name': 'told', 'transport': 'http', 'url': 'https://told.example/mcp',
                                        'roots': True})
        text = export(self.call('list_servers')['servers'])
        self.assertEqual(json.loads(text), {'mcpServers': {'told': {'type': 'http',
                                                                    'url': 'https://told.example/mcp'}}})
        self.assertEqual(self.call('remove_server', {'id': told['id']}), {'removed': True})
        entries, unread = read(text.encode('utf-8'), taken=[])
        self.assertEqual(unread, [])
        self.assertNotIn('roots', entries[0].fields)
        made_params = params(entries[0], entries[0].name, entries[0].secrets, 'mcp-servers.json')
        self.assertNotIn('roots', made_params)
        made = self.call('add_server', made_params)
        self.assertEqual((made['roots'], made['isEnabled']), (False, False))


if __name__ == '__main__':
    unittest.main()
