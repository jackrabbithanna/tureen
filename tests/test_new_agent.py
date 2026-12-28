"""An agent's run with a working folder (step 7, WP-180; step 11, WP-270): the one rule, a file tool needs a working
folder, through a real engine with the chat's scripted host (no model is called), in folders the test made under a
temporary folder (the folder store's home folder is the test's own; the keys are in memory).

A scripted run with a working folder reads, edits and runs a command there: contained, with the bubblewrap form faked
as `test_os_shell` fakes it (so the path is proved where bubblewrap cannot start), and in "ask by rule"; with the real
sandbox where it starts (skipped with words where it cannot, as under `flatpak build`). The folder's rules are in its
system prompt, in each mode, and in no run's without a folder. A run that names a file tool with no folder, or in one
not granted, does not start. Where no command can run, `shell` is not offered at all. A run with a folder has the OS
tools and one without has none, whatever its session switched on or its default; no run's record keeps a preset, and
an old client's preset is read where nothing names the tools. Then where the OS tools are not: a run with no folder
(listing and calling: a call of `shell` is an unknown tool's, and no command starts), `--tools all`, a chat, a recipe
naming one with no folder (one with a folder has them: `test_recipe_agent`) and Tureen's MCP server; and what
`tools/list` shows to whom. A folder granted for one command's run alone (WP-184's `runGrants`) is checked as the
run starts, used at `ask` and kept nowhere but in the run's record. A tool that asks a model, the only kind of
sub-agent there is, asks it with no tools. In the Flatpak (`flatpak.FLATPAK_INFO` faked, the portal's `run` faked
to run the command here; WP-185): a run in the workspace, granted in the window or on the terminal, runs its command
through the portal with the workspace writable and its `.git` read-only, offers no git, and has the Flatpak's rules
in its prompt; a command in a folder seen through a permission runs there too (WP-186); nothing else of the data
folder can be a run's folder, and natively the workspace is Tureen's own like the rest. Every command is harmless
(`cat` of a test file) and ends by itself."""
import os
import shutil
import tempfile
import unittest
import uuid
from unittest.mock import patch

import test_tool_run
from host_kit import MemoryKeys
from src.agent import loop, presets
from src.agent.loop import AgentKind, folder_rules
from src.agent.request import recipe_params
from src.chat_run import ChatKind
from src.cli import run as cli_run
from src.engine import events as ev
from src.engine import records as rec
from src import flatpak
from src.engine.errors import FolderRefusedError, InvalidParamsError
from src.tools import contain, paths, portal, runner, workspace
from test_agent_loop import TARGET, AgentCase
from test_chat_run import answering, call, done, piece
from test_contain_real import TEMPORARY, _why_not
from test_mcp_server import McpCase

OS_TOOLS = ['ls', 'find', 'grep', 'read', 'write', 'edit', 'export_diagram', 'shell', 'command', 'git']
CONTAINED = contain.Check(contain.CONTAINED)
BY_RULE = contain.Check(contain.ASK_BY_RULE, contain.SWITCHED_OFF, 'Commands are not contained.')
NO_SHELL = contain.Check(contain.NO_SHELL, contain.FLATPAK, 'Tureen runs as a Flatpak.')
FLATPAK_MODE = contain.Check(contain.CONTAINED, sentence='In the Flatpak.', kind=contain.FLATPAK_SANDBOX)
NOTES = 'one\ntwo\nthree\n'


class NewAgentCase(AgentCase):
    """A scripted agent's run, with a working folder the test made granted `trusted` (so its edits run unasked), an
    `elsewhere` folder not granted, the keys in memory, the mode set on the engine as the daemon would set it, and
    every command the runner is given recorded."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='tureen-new-agent-')
        self.addCleanup(temp.cleanup)
        self.root = os.path.realpath(temp.name)
        self.home, self.work, self.elsewhere = (self.place(name) for name in ('home', 'work', 'elsewhere'))
        super().setUp()
        self.storage.credentials = MemoryKeys()
        self.db.folders.environ = {'HOME': self.home}
        self.db.folders.add(self.work, trust='trusted')
        self.write('notes.txt', NOTES)
        self.started: list = []
        real_run = runner.run

        def recorded(command, folder, **given):
            self.started.append(command)
            return real_run(command, folder, **given)
        patcher = patch.object(runner, 'run', side_effect=recorded)
        patcher.start()
        self.addCleanup(patcher.stop)

    def place(self, name):
        path = os.path.join(self.root, name)
        os.makedirs(path, exist_ok=True)
        return path

    def write(self, relative, content):
        with open(os.path.join(self.work, relative), 'w', encoding='utf-8') as stream:
            stream.write(content)

    def mode(self, check):
        self.runtime.engine.containment = check

    def faked(self):
        """`contain.prepared` as the sandbox would give it, but `/bin/sh -c` on this computer: the words are the
        sandbox's, nothing covered (`test_os_shell.ShellCase.faked`)."""
        def form(made, system=None, cancel=None, budget=contain.MOST_BINDS):
            return (runner.Form(('/bin/sh', '-c'), contain.NETWORK if made.network else contain.NO_NETWORK),
                    contain.Scan())
        return patch.object(contain, 'prepared', side_effect=form)

    def new_agent(self, *replies, folder=True, **fields):
        """An agent's run in the working folder (`folder` True), in another (a path), or in none (False)."""
        if folder is not False:
            fields['folder'] = self.work if folder is True else folder
        return self.run_agent(*replies, **fields)

    def offered(self, index=0):
        return [tool['function']['name'] for tool in self.calls[index].get('tools') or []]

    def system(self, index=0):
        return self.given(index)[0]['content']

    def results(self, task_id):
        return [event['content'] for event in self.stored_of(task_id, ev.TOOL_CALL_RESULT)]

    def read_edit_and_run(self):
        """A run that reads notes.txt, edits it and shows it with a command: (the task, its results)."""
        task = self.new_agent([piece(calls=[call('read', path='notes.txt')]), done()],
                              [piece(calls=[call('edit', path='notes.txt', old_text='two', new_text='TWO')]), done()],
                              [piece(calls=[call('shell', command='cat notes.txt')]), done()],
                              [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.results(task['id']))
        self.assertEqual(self.ended(task['id']), [('read', 'ok', None), ('edit', 'ok', None), ('shell', 'ok', None)])
        with open(os.path.join(self.work, 'notes.txt'), encoding='utf-8') as stream:
            self.assertEqual(stream.read(), 'one\nTWO\nthree\n')
        found = self.results(task['id'])
        self.assertIn('two', found[0])
        self.assertIn('one\nTWO\nthree', found[2])
        self.assertEqual(self.started, ['cat notes.txt'])
        self.assertLessEqual(set(OS_TOOLS), set(self.offered()))
        self.assertLessEqual({'generate_text', 'view_image'}, set(self.offered()))
        self.assertEqual(self.db.runs.get_run(task['id'])['request']['folder'], self.work)
        return task, found


class RunTests(NewAgentCase):
    def test_a_new_agent_run_reads_edits_and_runs_a_contained_command_in_its_folder(self):
        self.mode(CONTAINED)
        with self.faked():
            _task, found = self.read_edit_and_run()
        self.assertIn(contain.NO_NETWORK, found[2])
        system = self.system()
        self.assertIn(f'Your working folder is {self.work};', system)
        self.assertIn(loop.EDIT_FORMAT, system)
        self.assertIn('in a sandbox where nothing outside these folders can be changed. There is no network.', system)
        self.assertIn(loop.GIT, system)
        self.assertIn(loop.GUARDED_HIDDEN, system)
        # Tureen's rules and the roles, then the folder's rules, then the editable part, as for Conductor.
        self.assertTrue(system.startswith(loop.RULES))
        self.assertLess(system.index('Roles:'), system.index('Your working folder'))
        self.assertTrue(system.endswith(loop.DEFAULT_AGENT_PROMPT))

    def test_in_ask_by_rule_a_listed_command_runs_on_this_computer_and_the_prompt_says_each_may_be_asked(self):
        self.mode(BY_RULE)
        _task, found = self.read_edit_and_run()
        self.assertIn(runner.PLAIN.where, found[2])
        self.assertIn('on this computer and not in a sandbox, with the network on, so each command may be asked '
                      'about before it runs.', self.system())

    def test_naming_a_file_tool_without_a_folder_or_in_one_not_granted_the_run_does_not_start(self):
        self.mode(CONTAINED)
        for folder, tools, words in (
                (False, ['read'], 'A run with tools for files and commands works in a folder, and none was chosen. '
                                  'Choose one of the granted folders as its working folder.'),
                (False, ['kit_read', 'shell'], cli_run.file_tool_words()),
                ('relative/path', None, 'relative/path is not a granted folder, so a run cannot work in it.'),
                (None, None, f'{self.root}/elsewhere is not a granted folder, so a run cannot work in it.')):
            with self.subTest(folder=folder, tools=tools):
                task = self.new_agent(folder=self.elsewhere if folder is None else folder,
                                      **({'tools': tools} if tools else {}))
                self.assertEqual(task['status']['state'], rec.REJECTED)
                self.assertEqual(task['status']['message']['parts'], [rec.text_part(words)])
        self.assertEqual((self.calls, self.started), ([], []))
        # A run that names none needs no folder: it has none of them.
        task = self.run_agent([piece('Hello.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertFalse(set(OS_TOOLS) & set(self.offered()))

    def test_a_session_s_folder_is_its_next_run_s(self):
        self.mode(CONTAINED)
        first = self.new_agent([piece('Hello.'), done()])
        self.engine.update_session({'contextId': first['contextId'], 'settings': {'request': {
            'kind': 'agent', 'folder': self.work}}})
        task = self.run_agent([piece('Again.'), done()], context_id=first['contextId'])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.db.runs.get_run(task['id'])['request']['folder'], self.work)
        self.assertLessEqual(set(OS_TOOLS), set(self.offered(1)))

    def test_where_no_command_can_run_shell_is_not_offered_and_a_call_of_it_is_unknown(self):
        for check in (None, NO_SHELL):
            with self.subTest(mode=check and check.mode):
                self.calls.clear()
                self.mode(check)
                task = self.new_agent([piece(calls=[call('shell', command='cat notes.txt')]), done()],
                                      [piece('No shell.'), done()])
                self.assertEqual(task['status']['state'], rec.COMPLETED)
                self.assertNotIn('shell', self.offered())
                self.assertIn('read', self.offered())
                self.assertIn('Unknown tool: shell.', self.results(task['id'])[0])
                self.assertIn('There is no shell here, so no command can run', self.system())
                self.assertEqual(self.started, [])
                self.assertNotIn('shell', [tool['name'] for tool in self.engine.list_tools(
                    {'preset': presets.AGENT})['tools']])

    def test_a_tool_that_asks_a_model_asks_it_with_no_tools_and_no_folder(self):
        self.mode(CONTAINED)
        task = self.new_agent([piece(calls=[call('generate_text', prompt='Say hi.',
                                                  model={'host': 'Local', 'name': 'one'})]), done()],
                              [piece('Hi.'), done()], [piece('Said.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.ended(task['id']), [('generate_text', 'ok', None)])
        self.assertIn('shell', self.offered(0))
        asked = self.calls[1]
        self.assertFalse(asked.get('tools'))
        self.assertNotIn(self.work, str(asked.get('messages')))


class RunGrantTests(NewAgentCase):
    """A folder granted for one command's run alone (WP-184, the request's `runGrants`): checked as the run starts,
    used at `ask`, kept in the run's record and never in the store."""

    def command_run(self, *replies, folder=None, grants=None, allowed=None):
        """An agent's run a command sends (profile `cli`), in `folder` (the `elsewhere` folder, not granted)."""
        folder = folder or self.elsewhere
        record = rec.request_record('agent', target=TARGET, folder=folder,
                                    allowed_folders=allowed, run_grants=grants if grants is not None else [
                                        {'path': folder}])
        self.script += [answering(*chunks) for chunks in replies]
        params = rec.send_params(rec.message(str(uuid.uuid4()), rec.ROLE_USER, [rec.text_part('Do it.')]), record)
        task = test_tool_run.in_process(self.engine).send(params, 'cli')
        return self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)

    def test_a_folder_granted_for_the_run_is_used_at_ask_and_is_in_no_list(self):
        self.mode(BY_RULE)
        with open(os.path.join(self.elsewhere, 'notes.txt'), 'w', encoding='utf-8') as stream:
            stream.write(NOTES)
        task = self.command_run([piece(calls=[call('read', path='notes.txt')]), done()], [piece('Read.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.results(task['id']))
        self.assertEqual(self.ended(task['id']), [('read', 'ok', None)])
        self.assertIn('two', self.results(task['id'])[0])
        self.assertEqual(self.db.runs.get_run(task['id'])['request']['runGrants'], [{'path': self.elsewhere}])
        self.assertEqual([row['path'] for row in self.db.folders.folders()], [self.work])
        self.assertIn(f'Your working folder is {self.elsewhere};', self.system())
        # At `ask`: an edit there is asked about, and with nobody to ask, refused.
        task = self.command_run([piece(calls=[call('edit', path='notes.txt', old_text='two', new_text='2')]), done()],
                                [piece('Asked.'), done()])
        self.assertEqual(self.ended(task['id'])[0][:2], ('edit', 'refused'))
        with open(os.path.join(self.elsewhere, 'notes.txt'), encoding='utf-8') as stream:
            self.assertEqual(stream.read(), NOTES)

    def test_a_granted_folder_s_own_trust_wins_over_the_run_s_grant(self):
        made = paths.with_run_grants([paths.Grant(self.work, 'trusted', 1)], [{'path': self.work},
                                                                            {'path': self.elsewhere}, {'path': 'x'}])
        self.assertEqual(made, [paths.Grant(self.work, 'trusted', 1), paths.Grant(self.elsewhere, 'ask')])
        self.assertEqual(paths.with_run_grants([], None), [])

    def test_only_a_command_sends_it_only_for_the_run_s_folders_and_each_checked(self):
        self.mode(BY_RULE)
        record = rec.request_record('agent', target=TARGET, folder=self.elsewhere,
                                    run_grants=[{'path': self.elsewhere}])
        params = rec.send_params(rec.message('m-tab', rec.ROLE_USER, [rec.text_part('Do it.')]), record)
        with self.assertRaisesRegex(InvalidParamsError, 'runGrants: only a command may send runGrants'):
            self.engine.send(params)
        with self.assertRaisesRegex(InvalidParamsError, 'is not a folder of this run'):
            self.command_run(grants=[{'path': self.home}])
        with self.assertRaises(FolderRefusedError) as refused:
            self.command_run(folder=self.home)
        self.assertEqual(refused.exception.data, {'reason': 'home', 'path': self.home})
        self.assertIn('holds your whole home folder', str(refused.exception))
        for folder, reason in (('/', 'root'), (os.path.join(self.home, '.config', 'tureen'), 'own')):
            os.makedirs(folder, exist_ok=True)
            with self.subTest(folder=folder), self.assertRaises(FolderRefusedError) as refused:
                self.command_run(folder=folder)
            self.assertEqual(refused.exception.data['reason'], reason)
        self.assertEqual((self.engine.list_tasks({})['tasks'], self.calls), ([], []))
        # Confirmed, the home folder starts.
        task = self.command_run([piece('Hello.'), done()], folder=self.home,
                                grants=[{'path': self.home, 'homeConfirmed': True}])
        self.assertEqual(task['status']['state'], rec.COMPLETED)


class PromptTests(unittest.TestCase):
    """The folder's rules, from the folders and the mode alone."""

    def folders(self, network=False, working='ask', other='read_only'):
        return paths.Folders('/w/project', (paths.Grant('/w/project', working, 1, network),
                                            paths.Grant('/w/docs', other, 2, False)), ())

    def test_each_mode_and_each_switch(self):
        made = folder_rules(self.folders(), CONTAINED)
        self.assertTrue(made.startswith('Your working folder is /w/project; a relative path is taken from there.\n'
                                        'You may also use /w/docs (read-only).\n'))
        self.assertIn('There is no network.', made)
        self.assertIn('read reads one. Read a file before you edit it', made)
        self.assertIn(loop.EDIT_FORMAT, made)
        on = folder_rules(self.folders(network=True), CONTAINED)
        self.assertIn('The network is on for this folder, so each command is asked about first.', on)
        self.assertIn('each command may be asked about before it runs', folder_rules(self.folders(), BY_RULE))
        for check in (None, NO_SHELL):
            gone = folder_rules(self.folders(), check)
            self.assertIn('There is no shell here', gone)
            self.assertNotIn('shell runs', gone)
        read_only = folder_rules(self.folders(working='read_only', other='trusted'), CONTAINED)
        self.assertIn('It is read-only: its files can be read, not changed.', read_only)
        self.assertIn('You may also use /w/docs.', read_only)
        alone = folder_rules(paths.Folders('/w/project', (paths.Grant('/w/project', 'ask', 1),), ()), CONTAINED)
        self.assertNotIn('You may also use', alone)
        self.assertIn('Edit it thus.', folder_rules(self.folders(), CONTAINED, edit='Edit it thus.'))

    def test_files_that_may_hold_secrets_are_said_hidden_from_contained_commands_unless_the_folder_shows_them(self):
        """WP-191: the rule on such files says they are hidden from commands, where commands are contained and the
        working folder's switch is off; not where they are not contained, nor where the folder shows them."""
        self.assertIn(loop.GUARDED_HIDDEN, folder_rules(self.folders(), CONTAINED))
        self.assertNotIn(loop.GUARDED, folder_rules(self.folders(), CONTAINED))
        shown = paths.Folders('/w/project', (paths.Grant('/w/project', 'ask', 1, show_secrets=True),), ())
        for made in (folder_rules(shown, CONTAINED), folder_rules(self.folders(), BY_RULE),
                     folder_rules(self.folders(), NO_SHELL)):
            self.assertIn(loop.GUARDED, made)
            self.assertNotIn(loop.GUARDED_HIDDEN, made)

    def test_about_three_hundred_tokens_and_no_word_the_leak_tests_forbid(self):
        from src.context import estimate_tokens
        made = folder_rules(self.folders(network=True), CONTAINED)
        self.assertLess(estimate_tokens(made), 330)
        for word in ('secret', 'credential', 'api_key', 'hostname', 'http://'):
            self.assertNotIn(word, made.lower())

    def test_the_flatpak_s_rules_say_its_sandbox_its_tools_and_no_git_within_the_limit(self):
        """WP-185: in the Flatpak, the runtime's tools alone, no git, and no word that such files are hidden."""
        from src.context import estimate_tokens
        with flatpak_faked(self):
            for network in (False, True):
                made = folder_rules(self.folders(network=network), FLATPAK_MODE)
                self.assertLess(estimate_tokens(made), 330)
                self.assertIn('in the Flatpak\'s sandbox, which has only sh, coreutils', made)
                self.assertIn(loop.NO_GIT, made)
                self.assertNotIn(loop.GIT, made)
                self.assertIn(loop.GUARDED_FLATPAK, made)
                self.assertNotIn(loop.GUARDED_HIDDEN, made)
                self.assertNotIn(loop.GUARDED, made)
                print(f'\nFlatpak rules, network {network}: {estimate_tokens(made)} tokens')
                for word in ('secret', 'credential', 'api_key', 'hostname', 'http://'):
                    self.assertNotIn(word, made.lower())
            self.assertIn('There is no network.', folder_rules(self.folders(), FLATPAK_MODE))
            self.assertIn('work with the file tools.', folder_rules(self.folders(), NO_SHELL))
        self.assertIn(loop.GIT, folder_rules(self.folders(), CONTAINED))  # natively, as it was


def flatpak_faked(case):
    """`flatpak.FLATPAK_INFO` faked to a file of the test's own, so that Tureen takes itself to be the Flatpak."""
    folder = tempfile.mkdtemp(prefix='tureen-flatpak-')
    case.addCleanup(shutil.rmtree, folder, True)
    info = os.path.join(folder, 'flatpak-info')
    with open(info, 'w', encoding='utf-8') as file:
        file.write('[Application]\nname=io.github.jackrabbithanna.Tureen\n')
    return patch.object(flatpak, 'FLATPAK_INFO', info)


class WorkspaceTests(NewAgentCase):
    command_run = RunGrantTests.command_run

    """The Flatpak's workspace as a run's folder (see the module)."""

    def setUp(self):
        super().setUp()
        faked = flatpak_faked(self)
        faked.start()
        self.addCleanup(faked.stop)
        self.data = self.db.folders.data
        self.space = workspace.make(self.data)
        os.makedirs(os.path.join(self.space, '.git'))
        with open(os.path.join(self.space, 'notes.txt'), 'w', encoding='utf-8') as stream:
            stream.write(NOTES)
        self.ported: list = []

        def ported(command, folder, **given):
            self.ported.append({'command': command, 'folder': folder, 'writable': list(given['writable']),
                                'read_only': list(given['read_only']), 'network': given['network'],
                                'where': given['where']})
            return runner.run(command, folder, cwd=given['cwd'], form=runner.Form(('/bin/sh', '-c'), given['where']),
                              seconds=given['seconds'],
                              variables=given['variables'], hidden=given['hidden'], cancel=given['cancel'],
                              progress=given['progress'], store=given['store'], started=given['started'])
        patcher = patch.object(portal, 'run', side_effect=ported)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.mode(FLATPAK_MODE)

    def test_a_command_runs_in_the_workspace_through_the_portal_with_its_git_read_only_and_no_git_offered(self):
        self.db.folders.add(self.space, trust='trusted')
        task = self.new_agent([piece(calls=[call('shell', command='cat notes.txt')]), done()],
                              [piece('Ran.'), done()], folder=self.space)
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.results(task['id']))
        self.assertEqual(self.ended(task['id']), [('shell', 'ok', None)])
        self.assertIn('two', self.results(task['id'])[0])
        self.assertEqual(self.ported, [{'command': 'cat notes.txt', 'folder': self.space, 'writable': [self.space],
                                        'read_only': [os.path.join(self.space, '.git')], 'network': False,
                                        'where': portal.NO_NETWORK_WHERE}])
        self.assertNotIn('git', self.offered())
        self.assertIn('shell', self.offered())
        self.assertIn(loop.NO_GIT, self.system())
        self.assertIn('in the Flatpak\'s sandbox', self.system())

    def test_a_command_in_a_folder_seen_through_a_permission_runs_there_too(self):
        """WP-186: a folder the Flatpak sees at its real path (not the document portal's) is given to its sandbox as
        the workspace is; a folder of the file dialog is refused (`test_flatpak_folders`)."""
        task = self.new_agent([piece(calls=[call('shell', command='cat notes.txt'),
                                            call('read', path='notes.txt')]), done()], [piece('Ran.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.results(task['id']))
        results = self.results(task['id'])
        self.assertIn('two', results[0])
        self.assertIn('two', results[1])
        self.assertEqual([(found['folder'], found['writable']) for found in self.ported], [(self.work, [self.work])])

    def test_a_run_granted_on_the_terminal_in_the_workspace_starts_and_natively_it_is_tureen_s_own(self):
        task = self.command_run([piece('Hello.'), done()], folder=self.space)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        for folder in (self.data, os.path.join(self.data, paths.WORKSPACES), os.path.join(self.space, '.git')):
            with self.subTest(folder=folder), self.assertRaises(FolderRefusedError) as refused:
                self.command_run(folder=folder)
            self.assertEqual(refused.exception.data['reason'], 'own')
        with patch.object(flatpak, 'FLATPAK_INFO', os.path.join(self.root, 'none')), \
                self.assertRaises(FolderRefusedError) as refused:
            self.command_run(folder=self.space)
        self.assertEqual(refused.exception.data['reason'], 'own')

    def test_an_edit_in_the_workspace_can_be_reverted_and_nothing_else_of_the_data_folder_can(self):
        from src.file_changes import protected
        self.db.folders.add(self.space, trust='trusted')
        task = self.new_agent([piece(calls=[call('edit', path='notes.txt', old_text='two', new_text='TWO')]), done()],
                              [piece('Edited.'), done()], folder=self.space)
        self.assertEqual(self.ended(task['id']), [('edit', 'ok', None)])
        listed = self.engine.list_changes({'runId': task['id']})['changes']
        self.assertEqual([item['canRevert'] for item in listed], [True])
        self.assertEqual(self.engine.revert_changes({'runId': task['id']})['reverted'], [listed[0]['id']])
        with open(os.path.join(self.space, 'notes.txt'), encoding='utf-8') as stream:
            self.assertEqual(stream.read(), NOTES)
        own = paths.own_folders(self.db.folders.environ, self.data)
        for path in (os.path.join(self.data, 'tureen.db'), os.path.join(self.data, paths.WORKSPACES, 'other', 'f'),
                     os.path.join(self.space, '.git', 'config')):
            self.assertTrue(protected(path, own, self.space), path)
        self.assertFalse(protected(os.path.join(self.space, 'notes.txt'), own, self.space))
        self.assertTrue(protected(os.path.join(self.space, 'notes.txt'), own))  # natively, Tureen's own

    def test_nothing_else_of_the_data_folder_is_reached_from_the_workspace(self):
        own = paths.own_folders(self.db.folders.environ, self.data)
        made = paths.run_folders(self.space, [], [paths.Grant(self.space, 'trusted', 1)], own, self.space)
        self.assertNotEqual(made.where(os.path.join(self.space, 'notes.txt')).protected, paths.TUREEN)
        for path in (os.path.join(self.data, 'tureen.db'), os.path.join(self.data, paths.WORKSPACES, 'other'),
                     os.path.join(self.space, '..', '..', 'tureen.db')):
            with self.subTest(path=path):
                self.assertEqual(made.where(path).protected, paths.TUREEN)
        self.assertEqual(self.db.folders.workspace(), self.space)
        with patch.object(flatpak, 'FLATPAK_INFO', os.path.join(self.root, 'none')):
            self.assertIsNone(self.db.folders.workspace())


class OneRuleTests(NewAgentCase):
    """WP-270: a file tool needs a working folder, and nothing else decides it; no run's record keeps a preset."""

    def record(self, task):
        return self.db.runs.get_run(task['id'])['request']

    def test_the_file_tools_are_the_os_source_s(self):
        self.assertEqual(set(presets.FILE_TOOLS), set(self.runtime.context.tools.names(presets.OS)))
        self.assertEqual(set(presets.FILE_TOOLS), set(OS_TOOLS))

    def test_with_a_folder_the_file_tools_and_without_none_whatever_is_switched_on_or_defaulted(self):
        self.mode(CONTAINED)
        chosen = ['kit_read', 'read', 'shell']
        for folder, settings, has in (
                (True, None, True), (False, None, False),
                (True, {'tools': chosen}, True), (False, {'tools': chosen}, False),
                (False, {'tools': chosen, 'folder': self.work}, True),
                (True, {'preset': presets.AGENT}, True), (False, {'preset': presets.AGENT}, False),
                (True, {'preset': presets.CONDUCTOR}, False), (False, {'preset': presets.CONDUCTOR}, False)):
            with self.subTest(folder=folder, settings=settings):
                self.calls.clear()
                first = self.run_agent([piece('First.'), done()])
                if settings is not None:
                    self.engine.update_session({'contextId': first['contextId'], 'settings': {'request': {
                        'kind': 'agent', **settings}}})
                self.calls.clear()
                task = self.new_agent([piece('Hello.'), done()], folder=folder, context_id=first['contextId'])
                self.assertEqual(task['status']['state'], rec.COMPLETED)
                record = self.record(task)
                files = set(OS_TOOLS) & set(record['tools'])
                self.assertEqual(bool(files), has, record['tools'])
                self.assertEqual(set(OS_TOOLS) & set(self.offered()), files)
                self.assertNotIn('preset', record)
                if settings and 'tools' in settings:
                    self.assertIn('kit_read', record['tools'])

    def test_no_further_folder_named_and_no_working_folder_is_a_run_in_none_whatever_the_session_keeps(self):
        # The window sends `allowedFolders: []` where its run has no working folder: the folders go together, so the
        # session's, which the person may have just cleared, are not taken (`AgentKind.fill`).
        self.mode(CONTAINED)
        further = os.path.join(self.work, 'more')
        os.makedirs(further)
        first = self.new_agent([piece('First.'), done()])
        self.engine.update_session({'contextId': first['contextId'], 'settings': {'request': {
            'kind': 'agent', 'folder': self.work, 'allowedFolders': [further]}}})
        self.calls.clear()
        task = self.run_agent([piece(calls=[call('read', path='notes.txt')]), done()], [piece('Could not.'), done()],
                              context_id=first['contextId'], allowed_folders=[])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        record = self.record(task)
        self.assertEqual(('folder' in record, record['allowedFolders']), (False, []))
        self.assertFalse(set(OS_TOOLS) & set(record['tools']))
        self.assertFalse(set(OS_TOOLS) & set(self.offered()))
        self.assertIn('Unknown tool: read.', self.results(task['id'])[0])
        self.assertNotIn('working folder', self.system())
        self.assertEqual(self.started, [])
        # How the loop and the executor read such a record: no folder, so nothing to refuse and none to work in.
        agent = AgentKind(self.runtime.context)
        self.assertIsNone(agent.refuse(record, {}))
        self.assertFalse(presets.works_in_folders(record))
        self.assertEqual(agent.refuse({**record, 'tools': ['read']}, {}), cli_run.file_tool_words())
        # Without it, the session's folders are the run's.
        self.calls.clear()
        task = self.run_agent([piece('Here.'), done()], context_id=first['contextId'])
        self.assertEqual((self.record(task)['folder'], self.record(task)['allowedFolders']), (self.work, [further]))
        self.assertIn('read', self.offered())

    def test_an_old_client_s_preset_is_read_where_nothing_names_the_tools_and_not_kept(self):
        self.mode(CONTAINED)
        registry = self.runtime.context.tools
        conductor = presets.default_tools(presets.PRESETS[presets.CONDUCTOR], registry, containment=CONTAINED,
                                          agents=True)
        params = loop.send_params('Do it.', TARGET)
        params['metadata'][rec.EXT]['preset'] = presets.CONDUCTOR
        self.script.append(answering(piece('Hello.'), done()))
        task = self.reach(self.engine.send(params)['id'], *rec.TERMINAL)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual((self.record(task)['tools'], 'preset' in self.record(task)), (conductor, False))
        self.assertIn(presets.PLAN, conductor)
        self.assertFalse(set(OS_TOOLS) & set(conductor))
        params['metadata'][rec.EXT]['preset'] = 'nobody'
        with self.assertRaises(InvalidParamsError):
            self.engine.send(params)


class WhereTheyAreNotTests(NewAgentCase):
    def test_a_run_without_a_folder_lists_none_and_a_call_of_shell_is_unknown_and_starts_nothing(self):
        self.mode(CONTAINED)
        task = self.run_agent([piece(calls=[call('shell', command='cat notes.txt'),
                                            call('read', path=os.path.join(self.work, 'notes.txt'))]), done()],
                              [piece('Could not.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertFalse(set(OS_TOOLS) & set(self.offered()))
        shell, read = self.results(task['id'])
        self.assertIn('Unknown tool: shell.', shell)
        self.assertIn('Unknown tool: read.', read)
        self.assertEqual(self.started, [])
        self.assertNotIn('working folder', self.system())
        agent = AgentKind(self.runtime.context)
        self.assertFalse(set(OS_TOOLS) & set(agent.tool_set({'tools': ['read', 'kit_read']}).every()))
        self.assertEqual(agent.refuse({'tools': ['shell']}, {}), cli_run.file_tool_words())
        self.assertEqual(agent.refuse({'tools': ['nothing']}, {}), 'There is no tool named nothing.')
        refused = self.run_agent(tools=['read'])
        self.assertEqual(refused['status']['message']['parts'], [rec.text_part(cli_run.file_tool_words())])

    def test_tools_all_takes_none_of_them(self):
        self.mode(CONTAINED)
        listed = [tool['name'] for tool in self.engine.list_tools()['tools']]  # what `tureen run` reads
        output = type('Output', (), {'said': [], 'say': lambda self, words: self.said.append(words)})()
        ok, tools = cli_run.tools_of(cli_run.ALL, listed, output)
        self.assertTrue(ok)
        self.assertFalse(set(OS_TOOLS) & set(tools))
        self.assertIn('generate_text', tools)
        self.assertEqual(cli_run.tools_of('shell', listed, output), (False, None))
        # Named with no folder, said in the engine's words before anything is sent.
        self.assertEqual(cli_run.tools_of('kit_read,read', listed, output, cli_run.FILE_TOOLS), (False, None))
        self.assertEqual(output.said[-1], cli_run.file_tool_words())
        self.assertEqual(cli_run.FILE_TOOLS, presets.FILE_TOOLS)
        task = self.run_agent([piece('Hello.'), done()], tools=tools)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertFalse(set(OS_TOOLS) & set(self.offered()))

    def test_a_chat_has_none_and_a_recipe_naming_one_needs_a_folder(self):
        chat = ChatKind(self.runtime.context)
        for name in OS_TOOLS:
            self.assertEqual(chat.refuse({'toolNames': [name]}, {}), f'There is no tool named {name}.')
            self.assertIsNone(chat._tool_set({'toolNames': [name]}).get(name))
        for document, words in (
                ({'format': 1, 'name': 'Replay', 'steps': [{'tool': 'ls', 'args': {'path': self.work}}]},
                 'steps: a recipe that works in a folder, with tools for files and commands, has a prompt, not '
                 'steps: a recipe’s fixed steps write no file and run no command.'),
                ({'format': 1, 'name': 'Asked', 'prompt': 'Look.', 'tools': ['read']}, cli_run.file_tool_words())):
            with self.subTest(document=document['name']):
                task = self.engine.send(recipe_params(document=document))
                task = self.reach(task['id'], *rec.TERMINAL)
                self.assertEqual(task['status']['state'], rec.REJECTED)
                self.assertIn(words, task['status']['message']['parts'][0]['text'])
        self.assertEqual((self.calls, self.started), ([], []))

    def test_tools_list_shows_them_for_the_default_and_sessions_with_a_folder_alone(self):
        def listed(**params):
            return [tool['name'] for tool in self.engine.list_tools(params)['tools']]
        self.mode(CONTAINED)
        self.assertFalse(set(OS_TOOLS) & set(listed()))
        self.assertFalse(set(OS_TOOLS) & set(listed(preset=presets.CONDUCTOR)))
        self.assertLessEqual(set(OS_TOOLS), set(listed(preset=presets.AGENT)))
        agent = self.new_agent([piece('Hello.'), done()])
        self.engine.update_session({'contextId': agent['contextId'], 'settings': {'request': {
            'kind': 'agent', 'folder': self.work}}})
        self.assertLessEqual(set(OS_TOOLS), set(listed(contextId=agent['contextId'])))
        # Its tools switched on, a file tool among them, and its folder gone: none of them.
        self.engine.update_session({'contextId': agent['contextId'], 'settings': {'request': {
            'kind': 'agent', 'tools': ['kit_read', 'read']}}})
        self.assertEqual(listed(contextId=agent['contextId']), ['kit_read'])
        unfoldered = self.run_agent([piece('Hello.'), done()])
        self.assertFalse(set(OS_TOOLS) & set(listed(contextId=unfoldered['contextId'])))
        self.mode(BY_RULE)
        self.assertIn('shell', listed(preset=presets.AGENT))


class McpTests(McpCase):
    def test_tureen_s_mcp_server_lists_none_and_calls_none(self):
        folder = tempfile.mkdtemp(prefix='tureen-new-agent-mcp-')
        self.addCleanup(shutil.rmtree, folder, True)
        self.engine.containment = CONTAINED
        client = self.client()
        listed = [tool['name'] for tool in client.result('tools/list')['tools']]
        self.assertFalse(set(OS_TOOLS) & set(listed))
        with patch.object(runner, 'run', side_effect=AssertionError('started')):
            for name, arguments in (('shell', {'command': 'echo x'}), ('read', {'path': os.path.join(folder, 'a')}),
                                    ('write', {'path': os.path.join(folder, 'a'), 'content': 'x'}),
                                    ('git', {'operation': 'status'})):
                with self.subTest(tool=name):
                    self.assertEqual(client.tool(name, arguments)['error'],
                                     {'code': -32602, 'message': f'Unknown tool: {name}'})
        self.assertEqual(self.runs(), 0)
        self.assertEqual(os.listdir(folder), [])


class RealSandboxTests(NewAgentCase):
    """The real profile, where bubblewrap starts, in folders the test made under `/var/tmp`, which the profile leaves
    in sight (`test_os_shell.RealSandboxTests`)."""
    why = None

    @classmethod
    def setUpClass(cls):
        if RealSandboxTests.why is None:
            RealSandboxTests.why = _why_not()
        if RealSandboxTests.why:
            raise unittest.SkipTest(RealSandboxTests.why)

    def setUp(self):
        root = os.path.realpath(tempfile.mkdtemp(prefix='tureen-new-agent-', dir=TEMPORARY))
        self.addCleanup(shutil.rmtree, root, True)
        with patch.object(tempfile, 'tempdir', root):
            super().setUp()
        self.mode(CONTAINED)
        home = patch.object(paths, 'home_folder', return_value=self.home)
        home.start()
        self.addCleanup(home.stop)

    def test_a_new_agent_run_reads_edits_and_runs_a_command_in_the_sandbox(self):
        _task, found = self.read_edit_and_run()
        self.assertIn(f'It ran {contain.NO_NETWORK}, in {self.work}', found[2])


if __name__ == '__main__':
    unittest.main()
