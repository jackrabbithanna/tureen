"""The OS tool that runs commands (step 7, WP-177): `shell`, through the executor of a real engine with a scripted agent
run whose working folder is a folder the test made under a temporary folder (granted at `ask`; the folder store's home
folder is the test's own), and as a typed `tools/call` (a `tool` run of the `cli` profile with its `folder`).

The mode is set on the engine as the daemon would (`Engine.containment`); none is decided in an engine with no daemon.
Contained, the bubblewrap form is faked (`contain.prepared` gives `/bin/sh -c` with the sandbox's words, and what the walk
covered as the test says) so that the policy's
paths are proved where bubblewrap cannot start (inside `flatpak build`); `RealSandboxTests` runs the real form where it
starts. Every command a test runs is harmless and short (`echo`, `ls` of the test's folder, `seq`, `sleep` of a few
seconds, a script the test wrote that echoes), in the test's folder, and ends by itself; an agent's run with a working
folder lists it where commands can run, and no other list, run or chat does (WP-180, WP-270); a command on the
blocked list is only ever refused, the runner and the form patched to record any start, and found never started. A
question about any other command is answered no. The keys are in memory (`host_kit.MemoryKeys`); no model is called,
nothing is sent."""
import os
import shlex
import shutil
import stat
import tempfile
import threading
import unittest
from unittest.mock import patch

from engine_kind import until
from host_kit import MemoryKeys
from src.agent import plan_first, presets
from src.agent.loop import AgentKind
from src.agent_folders import SECRET as FOLDER_SECRET
from src.chat_run import ChatKind
from src.engine import reaper
from src.engine import records as rec
from src.settings_descriptors import SettingRefused
from src.settings_registry import COMMAND_SECONDS, HIDE_HOME, NETWORK_PORTS, SECRET_PATTERNS
from src import flatpak
from src.tools import contain, os_shell, paths, portal, runner, workspace
from src.tools import os as os_tools
from test_contain_real import TEMPORARY, _why_not
from test_mcp_server import McpCase
from test_os_read import HOST_NAME, MODEL, OsCase
from test_tool_executor import call, ours

EVERY = ['allow_once', 'reject_once']
CONTAINED = contain.Check(contain.CONTAINED)
BY_RULE = contain.Check(contain.ASK_BY_RULE, contain.SWITCHED_OFF, 'Commands are not contained.')
NO_SHELL = contain.Check(contain.NO_SHELL, contain.FLATPAK, 'Tureen runs as a Flatpak.')
SAY = '#!/bin/sh\necho said "$@"\n'


def shell(command, **more):
    return call('shell', {'command': command, **more})


class ShellCase(OsCase):
    """A scripted agent run in a working folder the test made, with `shell` and `read`; the keys in memory; the forms
    a call asks for and the commands the runner starts recorded."""

    def setUp(self):
        super().setUp()
        self.keys = MemoryKeys()
        self.runtime.context.storage.credentials = self.keys
        self.folder_id = self.db.folders.folders()[0]['id']
        self.forms: list = []  # each `contain.Call` a contained command asked a form for
        self.covers = contain.Scan()  # what the faked form says the walk covered
        self.started: list = []  # each command line the runner was given
        self.ran_with: list = []  # what each `runner.run` was given beside the line, and how it went
        real_run = runner.run

        def recorded(command, folder, **given):
            self.started.append(command)
            made = real_run(command, folder, **given)
            self.ran_with.append((given, made))
            return made
        patcher = patch.object(runner, 'run', side_effect=recorded)
        patcher.start()
        self.addCleanup(patcher.stop)

    def open(self):
        self.kit.pop('shell', None)  # the walk-throughs' stand-in leaves Tureen's own in place
        return super().open()

    def mode(self, check):
        self.runtime.engine.containment = check

    def faked(self):
        """`contain.prepared` as the sandbox would give it, but `/bin/sh -c` on this computer: the words are the
        sandbox's, and what was covered is `covers`."""
        def form(made, system=None, cancel=None, budget=contain.MOST_BINDS):
            self.forms.append(made)
            return (runner.Form(('/bin/sh', '-c'),
                                contain.network_where(made.rules) if made.network else contain.NO_NETWORK),
                    self.covers)
        return patch.object(contain, 'prepared', side_effect=form)

    def no_form(self):
        """`contain.prepared` that must not be reached."""
        def form(made, **_given):
            self.forms.append(made)
            raise AssertionError('A form was asked for')
        return patch.object(contain, 'prepared', side_effect=form)

    def tools(self):
        return self.runtime.context.tools.tool_set(['shell', 'read', 'read_result'])

    def network(self, on=True):
        self.db.folders.update(self.folder_id, {'network': on})

    def script(self, name='say.sh', content=SAY):
        path = self.write(name, content)
        os.chmod(path, stat.S_IRWXU)
        return path

    def asking(self, *calls, record=None):
        """The calls of one reply asked about: (the run, its questions)."""
        task_id = self.run_script([[self.calling(list(calls))], [self.resuming()]], record or self.record(),
                                  state=rec.AUTH_REQUIRED)
        return task_id, self.asked(task_id)

    def refused_all(self, task_id, count):
        self.respond(task_id, *(['reject_once'] * count))
        self.reach(task_id, rec.COMPLETED)
        return [found for _id, _content, found in self.results(task_id)]

    def typed(self, command, folder=True, **more):
        arguments = {'command': command, **more}
        record = {'kind': 'tool', 'name': 'shell', 'arguments': arguments}
        if folder:
            record['folder'] = self.work
        settled, = self.one([call('shell', arguments)], record, 'cli')[0]
        return settled


class ContainedTests(ShellCase):
    def setUp(self):
        super().setUp()
        self.mode(CONTAINED)

    def test_a_contained_command_with_the_network_off_runs_unasked_in_its_folder(self):
        with self.faked():
            found, = self.ran(shell('echo inside; pwd'))
        self.assertEqual((found.ending, found.metadata.get('allowedBy')), ('ok', 'contained'), found.content)
        self.assertTrue(found.content.startswith(f'Exit code 0. It ran {contain.NO_NETWORK}, in {self.work}'),
                        found.content)
        self.assertEqual(found.content.splitlines()[-2:], ['inside', self.work])
        self.assertNotIn(os_shell.NOT_STOPPABLE, found.content)
        facts = found.metadata['facts']
        self.assertEqual({key: facts[key] for key in ('where', 'contained', 'network', 'exitCode', 'timedOut',
                                                      'cancelled', 'stoppable')},
                         {'where': contain.NO_NETWORK, 'contained': True, 'network': False, 'exitCode': 0,
                          'timedOut': False, 'cancelled': False, 'stoppable': True})
        made, = self.forms
        self.assertEqual((made.cwd, made.network, made.hide_home, made.binds, made.folders.working),
                         (self.work, False, True, (), self.work))

    def test_with_the_network_on_a_command_asks_and_its_question_says_where(self):
        self.network()
        self.script()
        with self.faked():
            task_id, (item,) = self.asking(shell('./say.sh hi'))
            facts = ours(item)
            self.assertEqual({key: facts.get(key) for key in ('command', 'contained', 'network', 'where', 'stoppable',
                                                              'prefix')},
                             {'command': './say.sh hi', 'contained': True, 'network': True,
                              'where': contain.NETWORK, 'stoppable': True, 'prefix': ['./say.sh']})
            self.assertIn('allow_always', [option['optionId'] for option in facts['options']])
            self.assertIn('It would run in a sandbox with the network on.', item['message'])
            self.assertIn(contain.local_services(), item['message'])
            # With the network on, where it runs is a warning; the time limit is the run's.
            self.assertEqual([note['kind'] for note in facts['notes']], ['warning'])
            self.assertGreater(facts['seconds'], 0)
            ending, = self.refused_all(task_id, 1)
        self.assertEqual((ending['ending'], ending['code']), ('refused', 'rejected'))
        self.assertEqual((self.started, self.forms), ([], []))
        # The unasked list still lets a reading command through with the network on (WP-172's order).
        with self.faked():
            listed, = self.ran(shell('ls'))
        self.assertEqual((listed.metadata.get('allowedBy'), listed.metadata['facts']['network']), ('unasked', True))

    def test_with_the_network_on_the_landlock_rules_reach_the_form_the_result_and_the_question(self):
        """WP-192: the run's `agent.network_ports` and the ABI the daemon found give the rules; the result names the
        ports once, the question says what holds in the engine's sentence; with the ABI low, the old words."""
        self.network()
        self.script()
        self.db.settings.set(NETWORK_PORTS, [8443, 443])
        for abi, scoped, ports in ((8, True, (443, 8443)), (6, True, (443, 8443)), (5, False, (443, 8443)),
                                   (4, False, (443, 8443)), (3, False, None), (0, False, None)):
            with self.subTest(abi=abi):
                self.mode(contain.Check(contain.CONTAINED, landlock=abi))
                self.forms.clear()
                with self.faked():
                    found = self.typed('echo hi')
                made, = self.forms
                self.assertEqual((made.rules.scoped, made.rules.ports, made.rules.active), (scoped, ports, abi >= 4))
                where = contain.network_where(made.rules)
                self.assertIn(f'It ran {where}, in {self.work}', found.content)
                self.assertEqual(found.metadata['facts']['where'], where)
                if abi >= 4:
                    self.assertEqual(found.content.count('443, 8443'), 1)
                    self.assertIn('(to any other it fails with "Permission denied")', found.content)
                else:
                    self.assertEqual(where, contain.NETWORK)
                with self.faked():
                    task_id, (item,) = self.asking(shell('./say.sh hi'))
                    facts = ours(item)
                    self.assertEqual(facts['where'], where)
                    self.assertIn(contain.local_services(made.rules), item['message'])
                    self.assertEqual(facts['notes'][0]['text'], 'It would run in a sandbox with the network on. '
                                                               + contain.local_services(made.rules))
                    self.refused_all(task_id, 1)
                if abi >= 6:
                    self.assertIn('on TCP ports 443, 8443 only, and cannot reach this computer’s abstract sockets',
                                  item['message'])
                elif abi >= 4:
                    self.assertIn('so are this computer’s abstract sockets', item['message'])
                else:
                    self.assertIn(contain.local_services(), item['message'])
        # The network off: no rules, whatever the ABI.
        self.network(False)
        self.forms.clear()
        with self.faked():
            self.typed('echo hi')
        made, = self.forms
        self.assertEqual(made.rules, contain.Rules())

    def test_where_the_rules_cannot_be_put_on_the_result_says_nothing_ran(self):
        self.network()
        self.mode(contain.Check(contain.CONTAINED, landlock=8))
        marker = os.path.join(self.work, 'ran')
        line = contain.LAUNCHER_MARK + ', so the command was not run: [Errno 22] landlock_add_rule: Invalid argument'
        with self.faked():
            found = self.typed(f'echo {shlex.quote(line)}; exit {contain.LAUNCHER_FAILED}')
        self.assertEqual((found.ending, found.metadata.get('code')), ('error', os_shell.NO_RULES), found.content)
        self.assertEqual(found.content, 'The network rules (Landlock) could not be put on in the sandbox, so the '
                                        'command was not run: [Errno 22] landlock_add_rule: Invalid argument. Nothing '
                                        'of it ran; running it again will likely fail the same way.')
        self.assertFalse(os.path.lexists(marker))
        # With no rules in force, an exit 125 is the command's own.
        self.mode(contain.Check(contain.CONTAINED, landlock=3))
        with self.faked():
            found = self.typed(f'echo {shlex.quote(line)}; exit {contain.LAUNCHER_FAILED}')
        self.assertEqual(found.metadata.get('code'), 'exit')

    def test_what_was_covered_is_told_to_the_model_by_name_and_counted_in_the_facts(self):
        """WP-191: the faked form says what its walk covered; the result says how many, that opening one fails, that
        read asks, and names the first few from the working folder."""
        names = ['.env', 'a.key', 'b.key', 'c.key', 'keys/d.pem', 'keys/e.pem']
        self.covers = contain.Scan(guarded=tuple(os.path.join(self.work, name) for name in names),
                                   guarded_folders=(os.path.join(self.work, '.ssh'),))
        with self.faked():
            found, = self.ran(shell('echo ran'))
        self.assertEqual(found.ending, 'ok', found.content)
        said = found.content.splitlines()[-1]
        self.assertEqual(said, os_shell.covered_words(self.covers, self.work))
        self.assertEqual(said, '7 files that may hold secrets were hidden from the command: opening one fails with '
                               '"Permission denied", and a folder of them is empty. read gives such a file, after '
                               'asking the user. Hidden: .env, a.key, b.key, c.key, keys/d.pem and 2 more.')
        self.assertEqual(found.metadata['facts']['covered'], 7)
        made, = self.forms
        self.assertEqual(made.guarded, ())
        # The user's patterns reach the form; with nothing covered nothing is said.
        self.db.settings.set(SECRET_PATTERNS, ['*.private'])
        self.covers = contain.Scan()
        with self.faked():
            found, = self.ran(shell('echo ran'))
        self.assertEqual(self.forms[-1].guarded, ('*.private',))
        self.assertNotIn('may hold secrets', found.content)
        self.assertEqual(found.metadata['facts']['covered'], 0)
        one = contain.Scan(guarded=(os.path.join(self.work, '.env'),))
        self.assertTrue(os_shell.covered_words(one, self.work).startswith('1 file that may hold secrets was hidden'))

    def test_the_question_says_how_many_files_its_folders_hide(self):
        self.network()
        self.write('.env', 'MADE_UP=1\n')
        self.write('deploy/server.key', 'made up\n')
        self.script()
        with self.faked():
            task_id, (item,) = self.asking(shell('./say.sh hi'))
            facts = ours(item)
            self.assertEqual([note['kind'] for note in facts['notes']], ['warning', 'info'])
            self.assertEqual(facts['notes'][1]['text'], '2 files in its folders that may hold secrets are hidden from '
                                                        'it.')
            self.refused_all(task_id, 1)
        # The folder's switch on: nothing is hidden, and nothing said.
        self.db.folders.update(self.folder_id, {'show_secrets': True})
        with self.faked():
            task_id, (item,) = self.asking(shell('./say.sh hi'))
            self.assertEqual([note['kind'] for note in ours(item)['notes']], ['warning'])
            self.refused_all(task_id, 1)

    def test_the_global_hide_home_and_the_folder_s_bind_backs_reach_the_form(self):
        bound = self.place('home/.cargo/bin')
        self.db.folders.update(self.folder_id, {'binds': [bound]})
        self.db.settings.set(HIDE_HOME, False)
        with self.faked():
            self.content(shell('true'))
        made, = self.forms
        self.assertEqual((made.hide_home, made.binds), (False, (bound,)))
        # The setting is global alone: no request, session or recipe may set it, so no run carries a copy of its own.
        with self.assertRaises(SettingRefused):
            self.db.settings.resolve(HIDE_HOME, 'agent', request={HIDE_HOME: True})

    def test_a_folder_the_sandbox_cannot_hold_is_refused_in_its_words(self):
        words = f'Commands cannot run in {self.work}: it is too large to check. Use a smaller folder.'
        with patch.object(contain, 'prepared', side_effect=contain.Refused(words, contain.TOO_LARGE)):
            found, = self.ran(shell('echo never'))
        self.assertEqual((found.ending, found.content, found.metadata.get('code')),
                         ('error', words, 'uncontainable'))
        self.assertEqual(self.started, [])

    def test_a_folder_s_values_are_given_and_its_secret_one_hidden_in_all_it_prints(self):
        value = 'made-up-value-7341'
        self.db.folders.update(self.folder_id, {'environment': {'TOKEN': FOLDER_SECRET, 'PLAIN': 'shown'}})
        self.keys.folder_secrets[(str(self.folder_id), 'TOKEN')] = value
        with self.faked():
            found, = self.ran(shell('echo "$TOKEN" "$PLAIN"; echo "x$TOKEN" | tr x y'))
        self.assertEqual(found.ending, 'ok', found.content)
        self.assertEqual(found.content.splitlines()[-2:], ['[hidden] shown', 'y[hidden]'])
        for row in self.db.runs.list_runs()[0]:
            self.assertNotIn(value, str(self.db.runs.read_events(row['id'])))
        self.keys.unavailable = True
        with self.faked():
            locked, = self.ran(shell('echo "$TOKEN"'))
        self.assertEqual((locked.ending, locked.metadata.get('code')), ('error', 'unread'))
        self.assertIn('keyring is locked', locked.content)

    def test_a_long_output_is_cut_and_kept_whole_for_read_result_and_a_failure_is_an_error_with_its_code(self):
        offset = len(''.join(f'{number}\n' for number in range(1, 2999)))  # in characters, where 2999 begins
        with self.faked():
            self.run_script([[self.calling([shell('seq 1 3000')]),
                              self.calling([call('read_result', {'result': {'ref': 'text#1'}, 'offset': offset})])]],
                            self.record())
            failed, = self.ran(shell('echo oops; exit 3'))
        (long,), (paged,) = self.settled[:2]
        self.assertEqual((long.ending, long.metadata['artifact']), ('ok', 'text#1'))
        self.assertIn('The whole is kept as text#1. read_result {"result": {"ref": "text#1"}} reads it a page at a time',
                      long.content)
        self.assertEqual(long.content.splitlines()[-1], '3000')
        self.assertNotIn('\n1\n', long.content)
        self.assertEqual(paged.content.split('\n\n')[1].splitlines(), ['2999', '3000'])
        self.assertEqual((failed.ending, failed.metadata.get('code'), failed.metadata['facts']['exitCode']),
                         ('error', 'exit', 3))
        self.assertTrue(failed.content.startswith('Exit code 3.'), failed.content)
        self.assertIn('oops', failed.content)


class AskByRuleTests(ShellCase):
    def setUp(self):
        super().setUp()
        self.mode(BY_RULE)

    def test_a_listed_command_runs_unasked_on_this_computer_and_says_it_may_not_be_stoppable(self):
        self.write('a.txt', 'here')
        with self.no_form():
            found, = self.ran(shell('ls'))
        self.assertEqual((found.ending, found.metadata.get('allowedBy')), ('ok', 'unasked'), found.content)
        self.assertIn(f'It ran {runner.PLAIN.where}, in {self.work}', found.content)
        self.assertIn('a.txt', found.content)
        self.assertTrue(found.content.endswith(os_shell.NOT_STOPPABLE), found.content)
        facts = found.metadata['facts']
        self.assertEqual(facts['covered'], 0)  # not contained, nothing can be covered (WP-191)
        self.assertEqual((facts['where'], facts['contained'], facts['network'], facts['stoppable']),
                         (runner.PLAIN.where, False, True, False))
        self.assertEqual(self.forms, [])

    def test_a_prefix_rule_covers_a_command(self):
        self.script()
        self.db.rules.add('command', 'allow', prefix=['./say.sh'])
        with self.no_form():
            found, = self.ran(shell('./say.sh hi'))
        self.assertEqual((found.ending, found.metadata.get('allowedBy')), ('ok', 'rule'), found.content)
        self.assertEqual(found.content.splitlines()[-2], 'said hi')

    def test_another_asks_and_its_question_says_it_runs_here_and_may_not_be_fully_stoppable(self):
        self.script()
        task_id, (item,) = self.asking(shell('./say.sh hi'))
        facts = ours(item)
        self.assertEqual({key: facts.get(key) for key in ('contained', 'network', 'where', 'stoppable', 'askEvery')},
                         {'contained': False, 'network': True, 'where': runner.PLAIN.where, 'stoppable': False,
                          'askEvery': None})
        self.assertIn('It would run on this computer, not contained', item['message'])
        self.assertIn('programs it started may keep running', item['message'])
        self.assertEqual([note['kind'] for note in facts['notes']], ['warning'])
        ending, = self.refused_all(task_id, 1)
        self.assertEqual(ending['code'], 'rejected')
        self.assertEqual(self.started, [])

    def test_an_unasked_command_naming_a_path_outside_in_git_or_secret_asks_every_time(self):
        self.write('a.txt', 'inside')
        self.write('x.txt', 'far', self.elsewhere)
        self.write('.git/config', '[core]\n')
        self.write('.env', 'KEY=made-up\n')
        os.symlink(self.elsewhere, os.path.join(self.work, 'out'))
        self.script()
        self.db.rules.add('command', 'allow', prefix=['./say.sh'])
        outside = os.path.join(self.elsewhere, 'x.txt')
        commands = [f'cat {outside}', 'cat out/x.txt', 'cat .git/config', 'cat .env', f'./say.sh {outside}',
                    f'wc --files0-from={outside}', 'cat ~nobody/x', 'grep -f/etc/x a.txt']
        task_id, asked = self.asking(*(shell(command) for command in commands))
        self.assertEqual([(ours(one)['command'], ours(one).get('askEvery'), [o['optionId'] for o in ours(one)['options']])
                          for one in asked], [(command, True, EVERY) for command in commands])
        messages = [one['message'] for one in asked]
        self.assertIn(f'It names {outside}, which is outside the folders this run may use.', messages[0])
        self.assertIn(f'It names {outside}, which is outside the folders this run may use.', messages[1])
        self.assertIn('which is protected', messages[2])
        self.assertIn('.env matches a pattern of files that hold secrets.', messages[3])
        self.assertIn(f'What it holds will be sent to {MODEL} on {HOST_NAME}.', messages[3])
        self.assertIn(f'It names {outside}', messages[4])
        self.assertIn(f'It names {outside}', messages[5])
        self.assertIn('which Tureen cannot check', messages[6])
        self.assertIn('which Tureen cannot check', messages[7])
        self.assertEqual({found['code'] for found in self.refused_all(task_id, len(commands))}, {'rejected'})
        self.assertEqual(self.started, [])
        # The same commands naming only what is inside run unasked.
        inside, = self.ran(shell('cat a.txt'))
        self.assertEqual((inside.metadata.get('allowedBy'), inside.content.splitlines()[-2]), ('unasked', 'inside'))

    def test_a_blocked_command_is_refused_and_never_starts_in_any_mode_typed_or_not(self):
        for check in (BY_RULE, CONTAINED):
            self.mode(check)
            for command in ('sudo true', 'reboot', 'systemctl poweroff', 'echo x | sudo tee y'):
                with self.subTest(mode=check.mode, command=command), self.no_form():
                    found, = self.ran(shell(command))
                    self.assertEqual((found.ending, found.metadata.get('code')), ('refused', 'blocked'))
                    typed = self.typed(command)
                    self.assertEqual((typed.ending, typed.metadata.get('code')), ('refused', 'blocked'))
        self.assertEqual((self.started, self.forms), ([], []))


class PlanningTests(ShellCase):
    """While the run plans first and its plan is not approved (WP-285): a contained command runs with the run's folders
    held read-only and says so; one that cannot be contained is asked about every time, a rule's allow notwithstanding;
    stdin is refused in words; and an approval of the session's plan in this run ends it."""

    def record(self, folder=True):
        return dict(super().record(folder), tools=['shell', 'read', 'update_plan'],
                    overrides={'approval.plan_first': True})

    def calling(self, calls, parent=None):
        """As the agent's loop begins a run that plans first: its log says so before its first calls."""
        action = super().calling(calls, parent)

        def planned(context):
            if not any(plan_first.begun(event) for _s, event in context.history()):
                with context.holding():
                    context.emit(plan_first.began(context.request))
            return action(context)
        return planned

    def test_a_contained_command_holds_the_folders_read_only_and_says_so(self):
        self.mode(CONTAINED)
        with self.faked():
            found, = self.ran(shell('echo inside'))
        self.assertEqual((found.ending, found.metadata.get('allowedBy')), ('ok', 'contained'), found.content)
        self.assertTrue(found.content.endswith(os_shell.READ_ONLY_WHILE_PLANNING), found.content)
        made, = self.forms
        self.assertEqual([grant.trust for grant in made.folders.granted], ['read_only'] * len(made.folders.granted))
        self.assertTrue(made.folders.granted)

    def test_stdin_is_refused_in_words_and_nothing_starts(self):
        self.mode(CONTAINED)
        with self.no_form():
            found, = self.ran(shell('cat', stdin=True))
        self.assertEqual(found.ending, 'error', found.content)
        self.assertIn(os_shell.NOT_KEPT_WHILE_PLANNING, found.content)
        self.assertEqual(self.started, [])

    def test_not_contained_a_command_a_rule_allows_is_asked_every_time(self):
        self.mode(BY_RULE)
        self.script()
        self.db.rules.add('command', 'allow', prefix=['./say.sh'])
        with self.no_form():
            task_id, (item,) = self.asking(shell('./say.sh hi'))
            self.assertEqual([option['optionId'] for option in ours(item)['options']], EVERY)
            self.refused_all(task_id, 1)
        self.assertEqual(self.started, [])
        # On the unasked list, it runs.
        with self.no_form():
            listed, = self.ran(shell('ls'))
        self.assertEqual((listed.ending, listed.metadata.get('allowedBy')), ('ok', 'unasked'), listed.content)

    def test_once_the_plan_is_approved_in_another_run_the_session_s_commands_are_as_ever(self):
        self.mode(BY_RULE)
        self.script()
        self.db.rules.add('command', 'allow', prefix=['./say.sh'])
        context_id = 'planned'
        self.db.runs.create_session(context_id, 'agent', 'Planned',
                                    settings={'overrides': {'approval.plan_first': True}})
        self.db.runs.approve_plan(context_id, {'at': 1.0, 'taskId': 'earlier', 'text': 'The plan.'})
        record = dict(super().record(), tools=['shell', 'read', 'update_plan'])
        with self.no_form():
            # A run of an approved session does not begin by planning: its log says nothing of it.
            task_id = self.run_script([[super().calling([shell('./say.sh hi')])]], record, context_id=context_id)
        found, = [found for _id, _content, found in self.results(task_id)]
        self.assertEqual((found['ending'], found.get('allowedBy')), ('ok', 'rule'), found)


class TypedTests(ShellCase):
    def test_a_typed_call_runs_unasked_and_contained_where_the_mode_is_contained(self):
        self.mode(CONTAINED)
        self.network()  # which would ask, were it not typed
        with self.faked():
            found = self.typed('echo typed')
        self.assertEqual((found.ending, found.metadata.get('allowedBy')), ('ok', 'typed'), found.content)
        self.assertEqual((found.metadata['facts']['contained'], found.metadata['facts']['where']),
                         (True, contain.NETWORK))
        made, = self.forms
        self.assertEqual((made.cwd, made.network), (self.work, True))

    def test_a_typed_call_in_ask_by_rule_runs_unasked_on_this_computer(self):
        self.mode(BY_RULE)
        self.script()
        with self.no_form():
            found = self.typed('./say.sh typed')
        self.assertEqual((found.ending, found.metadata.get('allowedBy')), ('ok', 'typed'), found.content)
        self.assertIn('said typed', found.content)
        self.assertFalse(found.metadata['facts']['contained'])

    def test_no_working_folder_no_command(self):
        self.mode(CONTAINED)
        with self.no_form():
            found, = self.ran(shell('echo x'), folder=False)
            typed = self.typed('echo x', folder=False)
        for one in (found, typed):
            self.assertEqual(one.ending, 'error')
            self.assertIn('this run has none, so no command can run', one.content)
        self.assertEqual(self.started, [])


class ModeTests(ShellCase):
    def test_no_mode_decided_and_the_flatpak_s_refuse_in_words_never_as_contained(self):
        self.assertIsNone(self.runtime.engine.containment)  # an engine with no daemon decides none
        for check, words in ((None, 'has not been decided'), (NO_SHELL, 'Tureen runs as a Flatpak')):
            self.mode(check)
            with self.subTest(mode=check), self.no_form():
                found, = self.ran(shell('echo x'))
                typed = self.typed('echo x')
                for one in (found, typed):
                    self.assertEqual(one.ending, 'error')
                    self.assertIn(words, one.content)
        self.assertEqual((self.started, self.forms), ([], []))

    def test_a_folder_not_granted_runs_no_command(self):
        self.mode(CONTAINED)
        self.db.folders.remove(self.folder_id)
        with self.no_form():
            found, = self.ran(shell('echo x'))
        self.assertEqual(found.ending, 'error')
        self.assertIn('is not a granted folder', found.content)


class TimeTests(ShellCase):
    def setUp(self):
        super().setUp()
        self.mode(BY_RULE)

    def test_the_time_limit_the_stop_the_progress_and_the_store_reach_the_runner(self):
        for asked, setting, seconds in ((None, None, 120.0), (300, None, 300.0), (2, 5, 5.0), (99999, None, 3600.0)):
            if setting is not None:
                self.db.settings.set(COMMAND_SECONDS, setting)
            with self.subTest(asked=asked, setting=setting):
                found, = self.ran(shell('true', **({'timeout': asked} if asked else {})))
                self.assertEqual(found.ending, 'ok', found.content)
                given, _made = self.ran_with[-1]
                self.assertEqual(given['seconds'], seconds)
                self.assertTrue(all(given[key] is not None for key in ('cancel', 'progress', 'store')))
                self.assertEqual(self.db.runs.get_run(given['for_run'].id)['kind'], 'agent')  # for which run it was started
                self.assertEqual((given['cwd'], given['form']), (self.work, runner.PLAIN))

    def test_a_command_is_ended_at_its_time_limit(self):
        self.db.settings.set(COMMAND_SECONDS, 1)
        found, = self.ran(shell('sleep 4'))
        self.assertEqual((found.ending, found.metadata.get('code')), ('error', 'timed_out'))
        self.assertTrue(found.metadata['facts']['timedOut'])
        self.assertIn('stopped at its time limit of 1 seconds', found.content)

    def test_a_stop_of_the_run_ends_the_command(self):
        spawned, children = threading.Event(), []
        real_spawn = reaper.spawn

        def seen(args, **options):
            child = real_spawn(args, **options)
            children.append(child)
            spawned.set()
            return child
        with patch.object(reaper, 'spawn', side_effect=seen):
            task = self.start([[self.calling([shell('sleep 4')])]], self.record())
            self.assertTrue(spawned.wait(10))
            self.engine.cancel_task({'id': task['id']})
            self.reach(task['id'], rec.CANCELED)
            until(lambda: self.ran_with, message='The runner did not return after the stop')
        _given, made = self.ran_with[-1]
        self.assertTrue(made.cancelled)
        child, = children
        self.assertIsNotNone(child.returncode)  # waited for by the runner's ending


class WhereItIsTests(ShellCase):
    def test_a_run_in_a_folder_has_it_where_commands_run_and_no_other_list_no_run_without_one_and_no_chat(self):
        registry = self.runtime.context.tools
        self.assertEqual(registry.names(os_tools.SOURCE),
                         ['ls', 'find', 'grep', 'read', 'write', 'edit', 'export_diagram', 'shell', 'command', 'git'])
        self.assertEqual(registry.source('shell'), 'os')
        for params in ({}, {'preset': presets.CONDUCTOR}):
            self.assertNotIn('shell', [tool['name'] for tool in self.engine.list_tools(params)['tools']])
        agent = AgentKind(self.runtime.context)
        for check, offered in ((None, False), (NO_SHELL, False), (BY_RULE, True), (CONTAINED, True)):
            self.mode(check)
            listed = [tool['name'] for tool in self.engine.list_tools({'preset': presets.AGENT})['tools']]
            self.assertEqual(('shell' in listed, 'shell' in agent.tool_set({'folder': self.work})), (offered,) * 2)
        self.assertNotIn('shell', agent.tool_set({'preset': presets.AGENT}).every())
        self.assertEqual(agent.refuse({'tools': ['shell']}, {}), agent._unfoldered({}))
        self.assertEqual(ChatKind(self.runtime.context).refuse({'toolNames': ['shell']}, {}),
                         'There is no tool named shell.')


class FlatpakTests(ShellCase):
    """WP-185: in the Flatpak (`flatpak.FLATPAK_INFO` faked; the portal's `run` faked to run the command here), a
    command in the workspace says it runs in the Flatpak's sandbox, with the network whole where it is on; a Unix
    socket in the workspace refuses it in words; the git tool is refused in words."""

    def setUp(self):
        super().setUp()
        info = os.path.join(self.root, 'flatpak-info')
        with open(info, 'w', encoding='utf-8') as file:
            file.write('[Application]\nname=io.github.jackrabbithanna.Tureen\n')
        faked = patch.object(flatpak, 'FLATPAK_INFO', info)
        faked.start()
        self.addCleanup(faked.stop)
        self.space = workspace.make(self.db.folders.data)
        self.space_id = self.db.folders.add(self.space, trust='ask')['id']
        self.ported: list = []

        def ported(command, folder, **given):
            self.ported.append((command, given['network'], given['where']))
            return runner.run(command, folder, cwd=given['cwd'], form=runner.Form(('/bin/sh', '-c'), given['where']),
                              seconds=given['seconds'], variables=given['variables'], cancel=given['cancel'],
                              started=given['started'])
        patcher = patch.object(portal, 'run', side_effect=ported)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.mode(contain.Check(contain.CONTAINED, sentence=portal.contained_words(), kind=contain.FLATPAK_SANDBOX))

    def record(self, folder=True):
        return {'kind': 'agent', 'folder': self.space}

    def test_its_question_and_result_say_the_flatpak_s_sandbox_and_the_whole_network(self):
        found, = self.ran(shell('echo hi'))
        self.assertIn(f'It ran {portal.NO_NETWORK_WHERE}, in {self.space}', found.content)
        self.db.folders.update(self.space_id, {'network': True})
        os.chmod(self.write('say.sh', SAY, folder=self.space), stat.S_IRWXU)
        task_id, (item,) = self.asking(shell('./say.sh hi'))
        facts = ours(item)
        print('\nThe Flatpak\'s question:', item['message'])
        self.assertEqual((facts['where'], facts['contained'], facts['network']), (portal.NETWORK_WHERE, True, True))
        self.assertEqual(facts['notes'][0]['text'], 'It would run in the Flatpak’s sandbox with the network on. '
                                                   + portal.network_words())
        self.assertEqual(facts['notes'][1]['text'], portal.readable_words())  # A: nothing is hidden there
        self.refused_all(task_id, 1)
        self.assertEqual(self.ported, [('echo hi', False, portal.NO_NETWORK_WHERE)])

    def test_a_unix_socket_in_the_workspace_refuses_the_command(self):
        import socket
        held = socket.socket(socket.AF_UNIX)
        self.addCleanup(held.close)
        held.bind(os.path.join(self.space, 's.sock'))
        found, = self.ran(shell('echo hi'))
        self.assertIn(f'it holds a Unix socket ({os.path.join(self.space, "s.sock")})', found.content)
        self.assertEqual(self.ported, [])

    def test_a_folder_of_the_file_dialog_is_refused_as_the_working_one_and_unseen_as_a_further_one(self):
        """WP-186: the Flatpak's sandbox cannot be given a folder of the file dialog (a folder of the test's own stands
        for the document portal's mount): as the working folder the command is refused in words before the portal is
        asked; as a further folder it is not given, and the question says the command cannot see it."""
        from test_flatpak_folders import Portal
        faked = Portal(self, self.root)
        seen, real = faked.document('AB', 'proj')
        self.db.folders.add(seen, trust='ask', shown=real)
        (settled,), _stored, _items = self.one([shell('echo hi')], {'kind': 'agent', 'folder': real})
        self.assertIn(f'Commands cannot run in {real}: it was chosen in the file dialog', settled.content)
        self.assertIn(f'--filesystem={real} {flatpak.app_id(os.environ)}', settled.content)
        self.assertNotIn(faked.doc, settled.content)
        self.assertEqual(self.ported, [])
        self.db.folders.update(self.space_id, {'network': True})
        os.chmod(self.write('say.sh', SAY, folder=self.space), stat.S_IRWXU)
        task_id, (item,) = self.asking(shell('./say.sh hi'), record={'kind': 'agent', 'folder': self.space,
                                                                 'allowedFolders': [real]})
        notes = [found['text'] for found in ours(item)['notes']]
        self.assertIn(f'{real} was chosen in the file dialog, so the command cannot see it.', notes)
        self.refused_all(task_id, 1)
        self.db.folders.update(self.space_id, {'network': False})
        found, = self.ran(shell('echo hi'))
        self.assertIn('hi', found.content)
        self.assertEqual(self.ported, [('echo hi', False, portal.NO_NETWORK_WHERE)])

    def test_the_git_tool_is_refused_in_words_and_not_offered(self):
        from src.tools import git as git_tool
        from src.tools.types import ToolError
        for operation in ('status', 'pull'):
            with self.subTest(operation=operation), self.assertRaisesRegex(ToolError,
                                                                           'There is no git tool in the Flatpak'):
                git_tool.Git().risk({'operation': operation}, None)
        self.assertFalse(presets.has_git())
        registry = self.runtime.context.tools
        self.assertNotIn('git', presets.default_tools(presets.PRESETS[presets.AGENT], registry))
        self.assertNotIn('git', presets.listed(registry))


class McpTests(McpCase):
    def test_tureen_s_mcp_server_lists_it_not_and_refuses_a_call_of_it(self):
        client = self.client()
        self.assertNotIn('shell', [tool['name'] for tool in client.result('tools/list')['tools']])
        with patch.object(runner, 'run', side_effect=AssertionError('started')):
            self.assertEqual(client.tool('shell', {'command': 'echo x'})['error'],
                             {'code': -32602, 'message': 'Unknown tool: shell'})
        self.assertEqual(self.runs(), 0)


class ExposedTests(ShellCase):
    """The folders the Flatpak's own sandbox is given (`os_shell._exposed`, `Shell._in_flatpak`)."""

    def folders(self, *grants):
        return paths.Folders(self.work, grants or (paths.Grant(self.work, 'ask'),), ())

    def test_with_no_folder_of_skills_they_are_as_they_were(self):
        """Written before WP-301's second half."""
        for name in ('.git', 'sub/.git', 'skills', '.agents'):
            os.makedirs(os.path.join(self.work, name))
        self.write('mine.txt', 'x')
        os.makedirs(os.path.join(self.work, 'vendor'))
        os.link(self.write('lib.js', 'x', self.elsewhere), os.path.join(self.work, 'vendor', 'lib.js'))
        docs = self.place('docs')
        writable, read_only, known = os_shell._exposed(self.folders(paths.Grant(self.work, 'ask'),
                                                                    paths.Grant(docs, 'read_only')), None)[:3]
        self.assertEqual((writable, read_only), ([self.work], [docs, *(os.path.join(self.work, name)
                                                                       for name in ('.git', 'sub/.git', 'vendor'))]))
        self.assertEqual(known, {path: (os.stat(path).st_dev, os.stat(path).st_ino) for path in (*writable, *read_only)})

    def test_a_folder_of_skills_is_read_only_with_all_it_holds(self):
        skills = os.path.join(self.work, '.agents', 'skills')
        os.makedirs(os.path.join(skills, 'x', '.git'))
        os.makedirs(os.path.join(self.work, '.git'))
        inner, place = os.path.join(skills, 'x'), self.place('work/shared')
        writable, read_only, _known, held = os_shell._exposed(
            self.folders(paths.Grant(self.work, 'ask'), paths.Grant(inner, 'ask')), None, (place,))
        print('\nThe Flatpak is given:', writable, read_only)
        holds = os.path.dirname(skills)
        self.assertEqual((writable, read_only), ([self.work], [os.path.join(self.work, '.git'), holds, place]))
        self.assertEqual(held, (holds, place))
        # Granted itself, `.agents` is a mount already: its folder of skills is given.
        writable, read_only, _known, held = os_shell._exposed(paths.Folders(holds, (paths.Grant(holds, 'ask'),), ()), None)
        self.assertEqual((writable, read_only, held), ([holds], [skills], (skills,)))


class RealSandboxTests(ShellCase):
    """The real profile, where bubblewrap starts (skipped with words where it cannot, as `test_contain_real`), in
    folders the test made under `/var/tmp`, which the profile leaves in sight."""
    why = None

    @classmethod
    def setUpClass(cls):
        if RealSandboxTests.why is None:
            RealSandboxTests.why = _why_not()
        if RealSandboxTests.why:
            raise unittest.SkipTest(RealSandboxTests.why)

    def setUp(self):
        root = os.path.realpath(tempfile.mkdtemp(prefix='tureen-os-shell-', dir=TEMPORARY))
        self.addCleanup(shutil.rmtree, root, True)
        with patch.object(tempfile, 'tempdir', root):
            super().setUp()
        self.mode(CONTAINED)
        self.write('marker', 'home marker\n', self.home)
        home = patch.object(paths, 'home_folder', return_value=self.home)
        home.start()
        self.addCleanup(home.stop)

    def test_a_command_runs_contained_in_its_folder_and_sees_no_home_folder(self):
        found, = self.ran(shell(f'echo inside; pwd; ls -A {shlex.quote(self.home)} | wc -l'))
        self.assertEqual((found.ending, found.metadata.get('allowedBy')), ('ok', 'contained'), found.content)
        self.assertIn(f'It ran {contain.NO_NETWORK}, in {self.work}', found.content)
        self.assertEqual(found.content.splitlines()[-3:], ['inside', self.work, '0'])

    def test_a_command_cannot_write_outside_its_folder(self):
        target = os.path.join(self.elsewhere, 'made-outside.txt')
        found, = self.ran(shell(f'touch {shlex.quote(target)}'))
        self.assertEqual((found.ending, found.metadata.get('code')), ('error', 'exit'))
        self.assertIn('Read-only file system', found.content)
        self.assertFalse(os.path.lexists(target))


if __name__ == '__main__':
    unittest.main()
