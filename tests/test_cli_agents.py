"""`tureen agents` and `tureen run --agent` (step 11, WP-273, `cli.agents`): saved agents listed, shown, exported,
imported and deleted from a terminal, and a run started from one.

The tests call `cli.main(argv)` in this process against an engine in this process (`test_cli_agent.Case`: the agent's
kind, the scripted host, the kit's tools on in the one default), reached over a socket by a client of kind `command`,
as `test_cli_recipe` does. An agent is put as the window puts one, in process. A question is asked on a
pseudo-terminal the test opens (`Screen`), never the test's own. No model provider is called: the host's chat is
scripted. A second Tureen, a runtime over a data folder of its own, is where an exported agent is imported
elsewhere (`ElsewhereTests`)."""
import contextlib
import copy
import io
import json
import os
import sys
import shutil
import tempfile
import threading
import uuid
from dataclasses import replace
from unittest.mock import patch

import test_cli_chat
import test_cli_agent
import test_tool_run
from src.agent import presets, saved
from src.agent.recipe import MOST_BYTES
from src.cli import statuses
from src.cli.service import Service, marked_words
from src.engine import records as rec
from src.engine.calls import EngineService
from src.engine.client import EngineClient
from src.engine.connection import Connection, hello
from src.engine.errors import ClientNotPermittedError
from src.engine.server import Server
from src.export import READ_TIMES, agent_json
from src.runtime import APP_KINDS, Runtime
from src.tools import contain
from test_chat_run import done, piece
from test_cli_approval import Screen
from tool_kit import KitTool, _object
from test_cli_chat import BASES, MODEL, VERSION, WAIT, Piped, setUpModule, tearDownModule  # noqa: F401

LOCAL = {'hostId': 'a41d', 'model': 'one'}
# An agent with every field.
REVIEWER = {'format': 1, 'name': 'Reviewer', 'description': 'Reads a change.', 'target': {'hostId': 'a41d', 'model': 'two'},
            'thinking': True, 'verbosity': 'low', 'system': 'Be exact.\nBe brief.', 'tools': ['kit_read', 'kit_counted'],
            'agentRecipes': ['Summarise'], 'roles': {'writer': dict(LOCAL), 'orchestrator': None},
            'allowedModels': [{'hostId': 'a41d', 'model': None}],
            'skills': {'choices': {'sums': 'always', 'tidy': 'off', 'far': 'choose'}}, 'memory': {'on': False},
            'settings': {'limits.max_turns': 5, 'approval.read': 'always'}}
# What an import of it says: none of these is on.
NOT_ON = 'Names skills that are not on here, and runs without them: sums, far.\n'
# The words `delete` asks with.
DELETE_PROMPT = 'Type its name'


class Gone(KitTool):
    """A tool of a source that goes away (an MCP server's, say): an agent saved while it was there still names it."""
    name, title = 'kit_gone', 'Gone'
    description = 'A tool that is not there for long.'
    input_schema = _object({})


def changed(document, **parts):
    made = copy.deepcopy(document)
    for name, value in parts.items():
        if value is None:
            made.pop(name, None)
        else:
            made[name] = value
    return made


class Case(test_cli_agent.Case):
    """A command against `test_cli_agent.Case`'s engine; a saved prompt recipe, Summarise, kept."""

    def setUp(self):
        super().setUp()
        self.recipe = self.engine.put_recipe({'document': {'format': 1, 'name': 'Summarise',
                                                           'prompt': 'Summarise it.'}})['recipe']

    def put(self, document) -> dict:
        """An agent put as the window puts one."""
        return self.engine.put_agent({'document': copy.deepcopy(document)})['agent']

    def agents(self) -> list:
        return [agent['name'] for agent in self.engine.list_agents()['agents']]

    def written(self, document, name='agent.json') -> str:
        return self.file(name, document if isinstance(document, (str, bytes)) else json.dumps(document))

    def marked(self, *argv):
        """`tureen ARGV` as a command Tureen's agent started: (status, standard output, standard error)."""
        client = test_tool_run.ToolCase.client_of(self, 'command', marked=True)
        with patch.object(Service, 'engine', lambda _self: client), \
                patch.object(sys, 'stdin', Piped(b'')), patch.object(sys, 'stdout', io.StringIO()) as out, \
                patch.object(sys, 'stderr', io.StringIO()) as err:
            status = test_cli_chat.cli.main(list(argv), VERSION)
        return status, out.getvalue(), err.getvalue()

    def session(self) -> dict:
        return self.engine.get_session({'contextId': self.last()['contextId']})


class ListShowTests(Case):
    def test_list_in_words_and_as_json(self):
        status, out, err = self.tureen('agents', 'list')
        self.assertEqual((status, out, err), (statuses.OK, '', 'tureen: No agent is saved. tureen agents import FILE '
                                                               'adds one.\n'))
        self.put(REVIEWER)
        self.put({'format': 1, 'name': 'Plain'})
        status, out, err = self.tureen('agents', 'list')
        self.assertEqual((status, err), (statuses.OK, ''))
        self.assertEqual(sorted(line.split('\t') for line in out.splitlines()),
                         [['Plain', ''], ['Reviewer', 'Reads a change.']])
        status, out, _err = self.tureen('agents', 'list', '--json')
        self.assertEqual(status, statuses.OK)
        self.assertEqual(json.loads(out), self.command_client.list_agents())

    def test_show_in_words_by_its_name_in_any_case_and_as_json(self):
        self.put(REVIEWER)
        status, out, err = self.tureen('agents', 'show', 'REVIEWER')
        self.assertEqual((status, err), (statuses.OK, ''))
        lines = out.splitlines()
        for words in ('Name: Reviewer', 'Description: Reads a change.', 'Model: two on Local', 'Thinking: On',
                      'Speed: Standard', 'Reply Detail: Low',
                      'Tools: Look, Counted', 'Recipes sub-agents may run: Summarise', 'Roles', '  writer: one on Local',
                      '  orchestrator: Not bound', 'Allowed Models', '  Every model of Local', 'Settings',
                      'Skills: On', '  sums: Always Loaded', '  tidy: Off', '  far: Model Chooses', 'Memory: Off',
                      '  limits.max_turns: 5', 'Instructions', '  Be exact.', '  Be brief.'):
            self.assertIn(words, lines)
        self.assertTrue(any(line.startswith('  approval.read: ') for line in lines), lines)
        status, out, _err = self.tureen('agents', 'show', 'reviewer', '--json')
        self.assertEqual(status, statuses.OK)
        self.assertEqual(json.loads(out), self.command_client.get_agent({'name': 'Reviewer'}))

    def test_an_agent_that_names_no_model_and_no_tools_is_shown_with_the_role_s_and_the_default_s(self):
        self.put({'format': 1, 'name': 'Plain', 'allowedModels': []})
        status, out, _err = self.tureen('agents', 'show', 'Plain')
        self.assertEqual(status, statuses.OK)
        lines = out.splitlines()
        titles = {tool['name']: tool['title'] for tool in self.command_client.list_tools({'preset': 'agent'})['tools']}
        self.assertIn('Model: The model bound to the role orchestrator', lines)
        self.assertIn('Thinking: Model default', lines)
        self.assertFalse([line for line in lines if line.startswith('Skills')])
        self.assertIn(f"Tools: {', '.join(titles.values())} (Default)", lines)
        self.assertEqual(lines[lines.index('Allowed Models') + 1], '  None')
        self.assertEqual(lines[-2:], ['Instructions', '  Left empty, Tureen’s default instructions for an agent are '
                                                      'used.'])

    def test_a_name_no_agent_has_is_bad_arguments(self):
        for argv in (('show', 'Nobody'), ('export', 'Nobody'), ('delete', 'Nobody', '--yes-delete')):
            with self.subTest(argv=argv):
                status, out, err = self.tureen('agents', *argv)
                self.assertEqual((status, out, err), (statuses.USAGE, '', 'tureen: There is no agent named Nobody. '
                                                                          'tureen agents list gives the agents.\n'))


class ExportImportTests(Case):
    def test_an_agent_exported_and_imported_again_has_every_field(self):
        stored = self.put(REVIEWER)
        document = self.engine.get_agent({'id': stored['id']})['document']
        self.assertEqual(set(document), set(saved.FIELDS) - {'speed'})  # an import may not ask for Fast
        status, out, err = self.tureen('agents', 'export', 'reviewer')
        self.assertEqual((status, err), (statuses.OK, ''))
        self.assertEqual(out, agent_json(document))
        self.assertIn('\n  "format": 1', out)  # pretty-printed, as the window writes it
        folder = tempfile.mkdtemp(dir=BASES[0])
        self.addCleanup(lambda: [os.remove(os.path.join(folder, name)) for name in os.listdir(folder)])
        status, out, err = self.tureen('agents', 'export', 'Reviewer', '-o', folder)
        path = os.path.join(folder, 'Reviewer.json')
        self.assertEqual((status, out, err), (statuses.OK, path + '\n', ''))
        # Elsewhere: no agent of that name; checked first, then kept.
        self.engine.delete_agent({'id': stored['id']})
        status, out, err = self.tureen('agents', 'import', path, '--dry-run')
        self.assertEqual((status, out, err), (statuses.OK, 'Reviewer can be imported. Nothing was kept.\n' + NOT_ON, ''))
        self.assertEqual(self.agents(), [])
        status, out, err = self.tureen('agents', 'import', path)
        self.assertEqual((status, out, err), (statuses.OK, 'Imported Reviewer.\n' + NOT_ON, ''))
        self.assertEqual(self.engine.get_agent({'name': 'Reviewer'})['document'], document)
        # Imported again, its name is another agent's.
        status, out, err = self.tureen('agents', 'import', path, '--json')
        self.assertEqual((status, out and json.loads(out)['findings'][0]['field']), (statuses.USAGE, 'name'))

    def test_a_folder_a_looser_setting_a_wider_allowed_model_or_a_model_not_allowed_is_refused_naming_its_field(self):
        settings = self.db.settings
        cases = (
            ('folder', changed(REVIEWER, folder='/home'), lambda: None),
            ('settings.approval.read', changed(REVIEWER, settings={'approval.read': 'never'}),
             lambda: settings.set('approval.read', 'always', 'cli')),
            ('allowedModels[2]', changed(REVIEWER, allowedModels=[{'hostId': 'a41d', 'model': None},
                                                                  {'hostId': 'b52e', 'model': None}]),
             lambda: settings.set_allowed_models('cli', [('a41d', None)])),
            ('target', changed(REVIEWER, allowedModels=None, roles=None),
             lambda: settings.set_allowed_models('agent', [('b52e', None)])),
        )
        for field, document, strict in cases:
            with self.subTest(field=field):
                strict()
                path = self.written(document)
                for extra in ((), ('--dry-run',)):
                    status, out, err = self.tureen('agents', 'import', path, *extra)
                    self.assertEqual((status, out), (statuses.USAGE, ''))
                    self.assertIn(f'tureen: {field}: ', err)
                    self.assertTrue(err.endswith('tureen: Nothing was imported.\n'), err)
                status, out, _err = self.tureen('agents', 'import', path, '--json')
                self.assertEqual(status, statuses.USAGE)
                self.assertIn(field, [item['field'] for item in json.loads(out)['findings']])
                self.assertEqual(self.agents(), [])
                for profile in saved.RUN_PROFILES:
                    settings.clear('approval.read', profile)
                    settings.set_allowed_models(profile, [(None, None)])

    def test_a_file_that_cannot_be_an_agent_is_refused_in_words(self):
        most = READ_TIMES * MOST_BYTES
        for content, words in ((b'{not json', 'This file is not JSON: line 1, column 2.'),
                               (b'[1]', 'This file is not an agent.'),
                               (b'\xff', 'This file is not text in UTF-8.'),
                               (b' ' * (most + 1), f'This file is larger than {most // 1024} KiB: it cannot be an '
                                                   'agent.')):
            with self.subTest(words=words):
                path = self.written(content)
                status, out, err = self.tureen('agents', 'import', path)
                self.assertEqual((status, out, err), (statuses.USAGE, '', f'tureen: {path}: {words}\n'))
        self.assertEqual(self.agents(), [])


class DeleteTests(Case):
    def setUp(self):
        super().setUp()
        self.put(REVIEWER)

    def asked(self, screen, *steps, argv=('Reviewer',)):
        """`tureen agents delete ARGV` with standard error a terminal and the device `screen`: each step typed once the
        question has appeared. (status, out, err)."""
        failures: list = []

        def drive():
            try:
                for number, step in enumerate(steps, 1):
                    screen.wait_for(DELETE_PROMPT, number)
                    screen.type(step)
            except BaseException as error:
                failures.append(error)
        thread = threading.Thread(target=drive, daemon=True)
        thread.start()
        made = self.tureen('agents', 'delete', *argv, screen=screen)
        thread.join(WAIT)
        if failures:
            raise failures[0]
        return made

    def test_on_a_terminal_its_name_is_asked_again_in_capitals_or_not(self):
        screen = Screen(self)
        status, out, err = self.asked(screen, b'\n')
        self.assertEqual((status, out, err), (statuses.FAILED, '', 'tureen: Nothing was deleted.\n'))
        self.assertEqual(self.agents(), ['Reviewer'])
        screen = Screen(self)
        status, out, err = self.asked(screen, b'reviewer\n', argv=('REVIEWER',))
        self.assertEqual((status, out, err), (statuses.OK, '', 'tureen: Deleted the agent “Reviewer”.\n'))
        self.assertEqual(self.agents(), [])
        self.assertEqual(screen.text(), 'tureen: Delete the agent “Reviewer”? This cannot be undone.\n'
                                        '  Sessions made from it keep their settings.\n'
                                        'Type its name, in capitals or not, to delete it, Enter to keep it: '
                                        'reviewer\n')

    def test_without_a_terminal_it_needs_yes_delete_and_with_it_nothing_is_asked(self):
        status, out, err = self.tureen('agents', 'delete', 'Reviewer')
        self.assertEqual((status, out, err), (statuses.USAGE, '', 'tureen: Deleting an agent is asked about on a '
                                                                  'terminal, and there is none here: give --yes-delete '
                                                                  'to delete it without asking.\n'))
        self.assertEqual(self.agents(), ['Reviewer'])
        screen = Screen(self)
        status, out, err = self.asked(screen, argv=('reviewer', '--yes-delete'))
        self.assertEqual((status, out, err), (statuses.OK, '', 'tureen: Deleted the agent “Reviewer”.\n'))
        self.assertEqual(screen.raw(), b'')
        self.assertEqual(self.agents(), [])


class ElsewhereTests(Case):
    """An agent exported here and imported into another Tureen: a second runtime over a data folder of its own, fresh,
    with the same tools, reached by a command client over a socket of its own; HOME and the XDG folders its own while
    it runs; stopped (bounded, `Runtime.stop`) before the test ends."""

    @contextlib.contextmanager
    def elsewhere(self):
        """(the second engine, its database), `tureen` reaching it while the block runs."""
        root = tempfile.mkdtemp(prefix='tureen-elsewhere-', dir=BASES[0])
        self.addCleanup(shutil.rmtree, root, True)
        homes = {name: os.path.join(root, part) for name, part in (
            ('HOME', 'home'), ('XDG_DATA_HOME', 'data'), ('XDG_CONFIG_HOME', 'config'), ('XDG_CACHE_HOME', 'cache'),
            ('XDG_STATE_HOME', 'state'))}
        for path in homes.values():
            os.makedirs(path)
        here = self.command_client
        with patch.dict(os.environ, homes):
            runtime = Runtime(os.path.join(homes['XDG_DATA_HOME'], 'tureen'), kinds=[*APP_KINDS]).start()
            self.addCleanup(runtime.stop)
            try:
                runtime.context.tools.register('kit', self.kit.values())
                path = os.path.join(root, 's')
                server = Server(path, EngineService(runtime.engine, f'unix:{path}', '0.0-test'),
                                marks=lambda _sock: False).start()
                try:
                    self.command_client = EngineClient(Connection.open(path, hello('test', '0', 'command')),
                                                       profile=test_tool_run.calls_profile('command'))
                    try:
                        yield runtime.engine, runtime.context.storage.db
                    finally:
                        self.command_client.close()
                finally:
                    server.stop()
            finally:
                self.command_client = here
                runtime.stop()

    def test_an_agent_exported_here_and_imported_elsewhere_has_every_field_once_its_host_and_recipe_are_there(self):
        stored = self.put(REVIEWER)
        document = self.engine.get_agent({'id': stored['id']})['document']
        folder = tempfile.mkdtemp(dir=BASES[0])
        self.addCleanup(shutil.rmtree, folder, True)
        status, out, err = self.tureen('agents', 'export', 'Reviewer', '-o', folder)
        self.assertEqual(status, statuses.OK, err)
        path = out.strip()
        with self.elsewhere() as (engine, db):
            self.assertIsNone(db.hosts.get_host('a41d'))
            # There, no host has the id its models name, and no saved prompt recipe its name: each said by its field.
            status, out, err = self.tureen('agents', 'import', path, '--json')
            self.assertEqual(status, statuses.USAGE, err)
            self.assertEqual(sorted((item['field'], item['message']) for item in json.loads(out)['findings']), [
                ('agentRecipes[1]', 'agentRecipes[1]: there is no saved prompt recipe named Summarise.'),
                ('allowedModels[1]', 'allowedModels[1]: names a host that does not exist.'),
                ('roles.writer', 'roles.writer: names a host that does not exist.'),
                ('target', 'target: names a host that does not exist.')])
            self.assertEqual(engine.list_agents()['agents'], [])
            # The same host (by its id) and a recipe of that name there: kept, every field as it was exported.
            db.hosts.add_host('a41d', 'Local', 'http://127.0.0.1:9', False)
            engine.put_recipe({'document': {'format': 1, 'name': 'summarise', 'prompt': 'Sum it up.'}})
            status, out, err = self.tureen('agents', 'import', path)
            self.assertEqual((status, out, err), (statuses.OK, 'Imported Reviewer.\n' + NOT_ON, ''))
            there = engine.get_agent({'name': 'Reviewer'})
            self.assertEqual(there['document'], document)
            self.assertEqual(set(there['document']), set(saved.FIELDS) - {'speed'})
            self.assertNotEqual(there['id'], stored['id'])
        # Here, nothing changed.
        self.assertEqual(self.agents(), ['Reviewer'])


class MarkedTests(Case):
    def test_a_marked_command_may_list_show_and_export_and_is_refused_import_delete_and_a_run(self):
        self.put(REVIEWER)
        for argv in (('agents', 'list'), ('agents', 'show', 'Reviewer'), ('agents', 'export', 'Reviewer')):
            status, out, err = self.marked(*argv)
            self.assertEqual((status, err), (statuses.OK, ''), argv)
            self.assertTrue(out)
        path = self.written(changed(REVIEWER, name='Other'))
        for argv in (('agents', 'import', path), ('agents', 'import', path, '--dry-run'),
                     ('agents', 'delete', 'Reviewer', '--yes-delete'), ('run', '--agent', 'Reviewer', 'Do it.')):
            status, out, err = self.marked(*argv)
            self.assertEqual((status, out, err), (statuses.REFUSED, '', f'tureen: {marked_words()}\n'), argv)
        self.assertEqual((self.agents(), self.tasks()), (['Reviewer'], []))


class RunTests(Case):
    def test_the_agent_s_model_thinking_instructions_tools_and_settings_are_the_run_s(self):
        stored = self.put(REVIEWER)
        self.replies([piece('Done.'), done()])
        status, out, err = self.ask('--agent', 'reviewer', 'Do it.')
        self.assertEqual((status, out, err), (statuses.OK, 'Done.\n', 'tureen: Not loaded: sums (not offered to this run).\n'
                                                             'tureen: Turn 1\n'))
        request = self.request()
        self.assertEqual((request['target'], request['thinking'], request['system'], request['tools']),
                         (rec.target('a41d', 'two'), True, 'Be exact.\nBe brief.', ['kit_read', 'kit_counted']))
        # The tools of sub-agents are off: its recipes are not sent.
        self.assertNotIn('agentRecipes', request)
        # The scripted host's models take no Reply Detail: the run asks, and the request does not.
        self.assertEqual(request['verbosity'], 'low')
        self.assertNotIn('verbosity', self.calls[-1])
        self.assertEqual(self.offered(), ['kit_read', 'kit_counted'])
        self.assertEqual(self.calls[-1]['model'], 'two')
        self.assertTrue(self.given()[0]['content'].endswith('\n\nBe exact.\nBe brief.'))
        # Its roles (one left unbound not among them), allowed models and settings: the new session's own.
        # What the run is sent, its part `request`, as a tab's new session keeps it: no folder.
        session = self.session()
        self.assertEqual(session['origin'], 'cli')
        self.assertEqual(session['settings'], {
            'roles': {'writer': LOCAL}, 'allowedModels': REVIEWER['allowedModels'], 'overrides': REVIEWER['settings'],
            'agent': {'id': stored['id'], 'name': 'Reviewer', 'updatedAt': stored['updatedAt']},
            'request': {'kind': 'agent', 'tools': ['kit_read', 'kit_counted'], 'thinking': True,
                        'verbosity': 'low', 'system': 'Be exact.\nBe brief.', 'skills': REVIEWER['skills'],
                             'memory': {'on': False}}})
        self.assertEqual(presets.requested(session['settings']), {'tools': ['kit_read', 'kit_counted'],
                                                                  'system': 'Be exact.\nBe brief.', 'thinking': True,
                                                                  'verbosity': 'low', 'skills': REVIEWER['skills'],
                             'memory': {'on': False}})
        self.assertEqual(request['settings']['limits.max_turns'], {'value': 5, 'layer': 'session'})

    def test_an_agent_s_thinking_is_shown_in_words_and_sent_at_its_level_or_at_the_model_s_default(self):
        for name, fields, words, asked, sent in (
                ('Deep', {'thinking': 'high'}, 'High', 'high', 'high'), ('On', {'thinking': True}, 'On', True, True),
                ('Off', {'thinking': False}, 'Off', False, False), ('Nothing', {}, 'Model default', 'default', None),
                ('Said', {'thinking': 'default'}, 'Model default', 'default', None)):
            with self.subTest(name):
                self.put({'format': 1, 'name': name, 'target': LOCAL, **fields})
                _status, out, _err = self.tureen('agents', 'show', name)
                self.assertIn(f'Thinking: {words}', out.splitlines())
                self.replies([piece('Done.'), done()])
                status, _out, err = self.ask('--agent', name, 'Do it.')
                self.assertEqual(status, statuses.OK, err)
                self.assertEqual((self.request()['thinking'], self.calls[-1]['thinking']), (asked, sent))
                self.assertEqual(presets.requested(self.session()['settings']).get('thinking'),
                                 None if sent is None else asked)
        # A level goes out in a file and comes in with one.
        status, out, err = self.tureen('agents', 'export', 'Deep')
        self.assertEqual((status, json.loads(out)['thinking']), (statuses.OK, 'high'), err)
        path = self.written(changed(json.loads(out), name='Deep too'))
        status, _out, err = self.tureen('agents', 'import', path)
        self.assertEqual(status, statuses.OK, err)
        self.assertEqual(self.engine.get_agent({'name': 'Deep too'})['document']['thinking'], 'high')

    def test_a_fast_agent_is_shown_so_and_its_run_and_session_ask_for_fast_and_its_file_is_refused(self):
        stored = self.put({'format': 1, 'name': 'Quick', 'target': LOCAL, 'speed': 'fast'})
        _status, out, _err = self.tureen('agents', 'show', 'Quick')
        self.assertIn('Speed: Fast', out.splitlines())
        self.replies([piece('Done.'), done()])
        status, _out, err = self.ask('--agent', 'Quick', 'Do it.')
        self.assertEqual(status, statuses.OK, err)
        self.assertEqual(self.request()['speed'], 'fast')
        self.assertEqual(presets.requested(self.session()['settings'])['speed'], 'fast')
        # The scripted host's models have no Fast: the request asks for none.
        self.assertNotIn('speed', self.calls[-1])
        self.engine.delete_agent({'id': stored['id']})
        path = self.written({'format': 1, 'name': 'Quick', 'target': LOCAL, 'speed': 'fast'})
        status, _out, err = self.tureen('agents', 'import', path)
        self.assertNotEqual(status, statuses.OK)
        self.assertIn('speed: an imported agent may not ask for Fast', err)
        self.assertEqual(self.agents(), [])

    def test_the_new_session_s_request_is_what_the_run_is_sent_and_a_run_without_it_sends_no_session_settings(self):
        self.put(REVIEWER)
        self.put({'format': 1, 'name': 'Default', 'target': LOCAL})
        self.replies(*[[piece('Done.'), done()]] * 5)
        for argv, kept in ((('--agent', 'Reviewer', '--tools', 'kit_read', '--system', 'Other.'),
                            {'tools': ['kit_read'], 'system': 'Other.', 'thinking': True, 'verbosity': 'low',
                             'skills': REVIEWER['skills'],
                             'memory': {'on': False}}),
                           (('--agent', 'Reviewer', '--tools', 'none', '--no-skills'),
                            {'tools': [], 'system': 'Be exact.\nBe brief.', 'thinking': True, 'verbosity': 'low',
                             'skills': {**REVIEWER['skills'], 'on': False}, 'memory': {'on': False}}),
                           (('--agent', 'Reviewer', '--tools', 'none'),
                            {'tools': [], 'system': 'Be exact.\nBe brief.', 'thinking': True, 'verbosity': 'low',
                             'skills': REVIEWER['skills'],
                             'memory': {'on': False}}),
                           # One that names no tools, no instructions and no Thinking: the one default, nothing kept.
                           (('--agent', 'Default'), None)):
            with self.subTest(argv=argv):
                status, _out, err = self.ask(*argv, 'Do it.')
                self.assertEqual(status, statuses.OK, err)
                settings = self.session()['settings']
                self.assertEqual(presets.requested(settings) or None, kept)
                if kept is None:
                    self.assertNotIn('request', settings)
                else:
                    self.assertEqual({key: value for key, value in kept.items() if key != 'tools'},
                                     {key: self.request()[key] for key in kept if key != 'tools'})
                    self.assertEqual(kept['tools'], self.request()['tools'])
                self.assertIn('agent', settings)
        # Without --agent: no sessionSettings at all.
        with patch.object(rec, 'start_metadata', wraps=rec.start_metadata) as made:
            status, _out, err = self.ask(*MODEL, 'Do it.')
        self.assertEqual(status, statuses.OK, err)
        self.assertEqual(made.call_count, 1)
        self.assertIsNone(made.call_args.kwargs.get('session_settings'))
        self.assertFalse(self.session()['settings'])

    def test_a_tool_it_names_that_tureen_does_not_list_is_left_out_and_said(self):
        tools = self.context.tools
        tools.register('gone', [Gone()])
        self.addCleanup(tools.remove, 'gone')
        self.put(changed(REVIEWER, tools=['kit_read', 'kit_gone']))
        tools.remove('gone')
        self.assertNotIn('kit_gone', [tool['name'] for tool in self.command_client.list_tools()['tools']])
        self.replies([piece('Done.'), done()], [piece('Done.'), done()])
        status, out, err = self.ask('--agent', 'Reviewer', 'Do it.')
        self.assertEqual((status, out), (statuses.OK, 'Done.\n'), err)
        self.assertEqual(err.splitlines()[0], 'tureen: Left out, as there is no tool by its name here: kit_gone')
        self.assertEqual(self.request()['tools'], ['kit_read'])
        self.assertEqual(presets.requested(self.session()['settings'])['tools'], ['kit_read'])
        # Narrowed to the ones it has, nothing is said.
        status, _out, err = self.ask('--agent', 'Reviewer', '--tools', 'kit_read', 'Do it.')
        self.assertEqual(status, statuses.OK, err)
        self.assertNotIn('Left out', err)

    def test_the_command_s_options_are_laid_over_the_agent_s(self):
        self.put(REVIEWER)
        self.db.settings.bind_role('writer', 'a41d', 'two')
        self.replies([piece('Done.'), done()], [piece('Done.'), done()])
        status, _out, err = self.ask('--agent', 'Reviewer', *MODEL, '--system', 'Other.', 'Do it.')
        self.assertEqual(status, statuses.OK, err)
        self.assertEqual((self.request()['target'], self.request()['system']), (rec.target('a41d', 'one'), 'Other.'))
        # A role the agent binds is its binding, not the command's.
        status, _out, err = self.ask('--agent', 'Reviewer', '--role', 'writer', 'Do it.')
        self.assertEqual(status, statuses.OK, err)
        self.assertEqual(self.request()['target'], rec.target('a41d', 'one'))

    def test_with_no_model_its_own_binding_of_the_orchestrator_is_the_run_s(self):
        self.put({'format': 1, 'name': 'Bound', 'roles': {'orchestrator': {'hostId': 'a41d', 'model': 'two'}}})
        self.put({'format': 1, 'name': 'Unbound'})
        self.replies([piece('Done.'), done()])
        status, out, err = self.ask('--agent', 'Bound', 'Do it.')
        self.assertEqual((status, out), (statuses.OK, 'Done.\n'), err)
        self.assertNotIn('target', self.request())  # the run resolved the role, the session's binding first
        self.assertEqual(self.calls[-1]['model'], 'two')
        count = len(self.tasks())
        status, out, err = self.ask('--agent', 'Unbound', 'Do it.')
        self.assertEqual((status, out), (statuses.USAGE, ''))
        self.assertIn('No model is bound to the role orchestrator.', err)
        self.assertEqual(len(self.tasks()), count)

    def test_tools_only_narrows_the_agent_s_and_a_name_it_has_not_is_refused(self):
        self.put(REVIEWER)
        self.put({'format': 1, 'name': 'Default', 'target': LOCAL})
        self.replies(*[[piece('Done.'), done()]] * 4)
        for argv, sent in ((('--tools', 'kit_read'), ['kit_read']), (('--tools', 'all'), ['kit_read', 'kit_counted']),
                           (('--tools', 'none'), [])):
            with self.subTest(argv=argv):
                status, _out, err = self.ask('--agent', 'Reviewer', *argv, 'Do it.')
                self.assertEqual((status, self.request()['tools']), (statuses.OK, sent), err)
        # An agent that names none narrows the default's.
        status, _out, err = self.ask('--agent', 'Default', '--tools', 'kit_network', 'Do it.')
        self.assertEqual((status, self.request()['tools']), (statuses.OK, ['kit_network']), err)
        count = len(self.tasks())
        for agent, name in (('Reviewer', 'kit_network'), ('Default', 'no_such_tool')):
            with self.subTest(agent=agent):
                status, out, err = self.ask('--agent', agent, '--tools', f'kit_read,{name}', 'Do it.')
                self.assertEqual((status, out, err), (statuses.USAGE, '', f'tureen: {name} is not one of the agent’s '
                                                                          'tools: with --agent, --tools can only narrow '
                                                                          'them.\n'))
        self.assertEqual(len(self.tasks()), count)

    def test_its_recipes_by_name_are_sent_as_ids_while_the_tools_of_sub_agents_are_on_and_a_missing_one_is_said(self):
        own = patch.dict(presets.PRESETS, {presets.AGENT: replace(presets.PRESETS[presets.AGENT],
                                                                  own=presets.OWN_TOOLS)})
        own.start()
        self.addCleanup(own.stop)
        gone = self.engine.put_recipe({'document': {'format': 1, 'name': 'Gone', 'prompt': 'Go.'}})['recipe']
        self.put({'format': 1, 'name': 'Lead', 'target': LOCAL, 'agentRecipes': ['summarise', 'Gone']})
        self.engine.delete_recipe({'id': gone['id']})
        self.replies([piece('Done.'), done()], [piece('Done.'), done()])
        status, out, err = self.ask('--agent', 'Lead', 'Do it.')
        self.assertEqual((status, out), (statuses.OK, 'Done.\n'), err)
        self.assertEqual(err.splitlines()[0], 'tureen: Left out, as no saved prompt recipe has its name: Gone.')
        self.assertEqual(self.request()['agentRecipes'], [self.recipe['id']])
        self.assertEqual(presets.requested(self.session()['settings'])['agentRecipes'], [self.recipe['id']])
        # The tools of sub-agents off: none is sent, none kept, and the one missing not said.
        status, _out, err = self.ask('--agent', 'Lead', '--tools', 'kit_read', 'Do it.')
        self.assertEqual(status, statuses.OK, err)
        self.assertNotIn('agentRecipes', self.request())
        self.assertNotIn('agentRecipes', presets.requested(self.session()['settings']))
        self.assertNotIn('Left out', err)

    def test_limits_may_only_lower_the_agent_s(self):
        self.put(changed(REVIEWER, settings={'limits.max_turns': 5, 'limits.max_minutes': 3}))
        status, out, err = self.ask('--agent', 'Reviewer', '--max-turns', '6', 'Do it.')
        self.assertEqual((status, out, err), (statuses.USAGE, '', 'tureen: --max-turns can only lower the limit of '
                                                                  'turns, which is 5 for this agent.\n'))
        status, out, err = self.ask('--agent', 'Reviewer', '--max-minutes', '4', 'Do it.')
        self.assertEqual((status, out, err), (statuses.USAGE, '', 'tureen: --max-minutes can only lower the time '
                                                                  'limit, which is 3 minutes for this agent.\n'))
        self.assertEqual(self.tasks(), [])
        self.replies([piece('Done.'), done()])
        status, _out, err = self.ask('--agent', 'Reviewer', '--max-turns', '4', 'Do it.')
        self.assertEqual(status, statuses.OK, err)
        self.assertEqual(self.request()['overrides'], {'limits.max_turns': 4})
        self.assertEqual(self.request()['settings']['limits.max_turns'], {'value': 4, 'layer': 'request'})

    def test_an_unknown_or_empty_agent_is_bad_arguments_and_nothing_is_sent(self):
        for given, words in (('Nobody', 'There is no agent named Nobody. tureen agents list gives the agents.'),
                             ('', '--agent cannot be empty.')):
            with self.subTest(given=given):
                status, out, err = self.ask('--agent', given, 'Do it.')
                self.assertEqual((status, out, err), (statuses.USAGE, '', f'tureen: {words}\n'))
        self.assertEqual((self.tasks(), self.chat.call_count), ([], 0))

    def test_a_command_could_give_a_new_session_these_settings_without_it(self):
        """Point 4 of the brief: what `--agent` sends a command may already send itself. A starting message's
        `sessionSettings` are any a session may hold, checked as `sessions/update` checks them, from a command too, a
        looser asking among them; a command Tureen's agent started sends no run at all."""
        self.db.settings.set('approval.read', 'always', 'cli')
        given = {'roles': {'writer': LOCAL}, 'allowedModels': [{'hostId': 'a41d', 'model': None}],
                 'overrides': {'approval.read': 'never', 'limits.max_turns': 30},
                 'agent': {'id': 'any', 'name': 'Any', 'updatedAt': '2026-12-20T00:00:00Z'}}
        self.replies([piece('Done.'), done()])
        message = rec.message(str(uuid.uuid4()), rec.ROLE_USER, [rec.text_part('Do it.')],
                              metadata=rec.start_metadata(session_settings=given))
        record = rec.request_record('agent', target=rec.target('a41d', 'one'))
        task = self.command_client.send(rec.send_params(message, record))
        self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(self.engine.get_session({'contextId': task['contextId']})['settings'], given)
        settings = self.request(task['id'])['settings']
        self.assertEqual(settings['approval.read'], {'value': 'never', 'layer': 'session'})
        marked = test_tool_run.ToolCase.client_of(self, 'command', marked=True)
        again = rec.message(str(uuid.uuid4()), rec.ROLE_USER, [rec.text_part('Do it.')],
                            metadata=rec.start_metadata(session_settings=given))
        with self.assertRaises(ClientNotPermittedError):
            marked.send(rec.send_params(again, record))


class FolderTests(Case):
    """Without `--folder` an agent's tools for files and commands are left out, and said; with one they are its."""

    def setUp(self):
        super().setUp()
        self.root = os.path.realpath(tempfile.mkdtemp(dir=BASES[0]))
        self.home, self.work = (os.path.join(self.root, name) for name in ('home', 'work'))
        for path in (self.home, self.work):
            os.makedirs(path)
        self.db.folders.environ = {'HOME': self.home}
        self.runtime.engine.containment = contain.Check(contain.ASK_BY_RULE, contain.SWITCHED_OFF, 'Not contained.')
        self.put({'format': 1, 'name': 'Editor', 'target': LOCAL, 'tools': ['kit_read', 'read', 'edit']})

    def test_without_folder_they_are_left_out_and_said_and_one_named_is_refused(self):
        titles = {tool['name']: tool['title'] for tool in self.command_client.list_tools({'preset': 'agent'})['tools']}
        self.replies([piece('Done.'), done()])
        status, out, err = self.ask('--agent', 'Editor', 'Do it.')
        self.assertEqual((status, out), (statuses.OK, 'Done.\n'), err)
        self.assertEqual(err.splitlines()[0], 'tureen: Without --folder, the agent’s tools for files and commands are '
                                              f"left out: {titles['read']}, {titles['edit']}")
        self.assertEqual(self.request()['tools'], ['kit_read'])
        self.assertNotIn('folder', self.request())
        self.assertEqual(presets.requested(self.session()['settings']), {'tools': ['kit_read']})
        count = len(self.tasks())
        status, out, err = self.ask('--agent', 'Editor', '--tools', 'kit_read,read', 'Do it.')
        self.assertEqual((status, out, err), (statuses.USAGE, '', 'tureen: A run with tools for files and commands '
                                                                  'works in a folder, and none was chosen. Choose one '
                                                                  'of the granted folders as its working folder.\n'))
        self.assertEqual(len(self.tasks()), count)

    def test_with_a_folder_they_are_the_run_s_and_nothing_is_said(self):
        self.db.folders.add(self.work, trust='ask')
        self.replies([piece('Done.'), done()])
        status, out, err = self.ask('--agent', 'Editor', '--folder', self.work, 'Do it.')
        self.assertEqual((status, out, err), (statuses.OK, 'Done.\n', 'tureen: Turn 1\n'))
        self.assertEqual((self.request()['tools'], self.request()['folder']), (['kit_read', 'read', 'edit'], self.work))
        # The session keeps the tools it was sent and no folder, as a plain run's keeps none.
        self.assertEqual(presets.requested(self.session()['settings']), {'tools': ['kit_read', 'read', 'edit']})
