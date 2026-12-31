"""`tureen history changes` and `tureen revert` (step 17, WP-377), run in this process against an engine reached over a socket by
a client of kind `command`, the changes made by a scripted run's file tools in a folder of the test's (`test_change_diff`): what
each prints on a terminal and in a pipe, each option, the questions a terminal is asked (`test_cli_approval.Screen`), what is put
back and what is left, and the exit codes. Through the real launcher (`test_cli_run.LauncherTests`), both as a child of a run's
shell: putting back is refused whatever the child passes, and a guarded file shows its name alone. Headless."""
import json
import os
import re
import shlex
from pathlib import Path
from unittest.mock import patch

import test_change_diff
import test_cli_chat
import test_cli_run
import test_tool_run
from src.change_words import revert_words
from src.cli import statuses
from src.engine import changes as engine_changes
from src.engine.client import CallTimedOut
from test_cli_approval import Screen
from test_cli_chat import Terminal
from test_os_write import edit, read_call, write

ASKED = '[y/N] '


def setUpModule():
    test_cli_chat.setUpModule()
    test_cli_run.setUpModule()


def tearDownModule():
    test_cli_run.tearDownModule()
    test_cli_chat.tearDownModule()


class ChangesCase(test_change_diff.DiffCase):
    tureen = test_cli_chat.Case.tureen

    def setUp(self):
        super().setUp()
        self.command_client = test_tool_run.ToolCase.client_of(self, 'command')
        prompt = patch.object(test_cli_chat, 'AT_PROMPT', ASKED)
        prompt.start()
        self.addCleanup(prompt.stop)

    def two_runs(self):
        """A session whose first run changed a.txt and made b.txt, and whose second made c.txt."""
        self.write('a.txt', 'one\ntwo\n')
        self.first = self.run_calls([edit('a.txt', 'two', 'TWO')], [write('b.txt', 'b\nb\n')])
        self.session = self.session_of(self.first)
        self.second = self.run_calls([write('c.txt', 'c\n')], context_id=self.session)

    def text(self, name):
        path = self.path(name)
        return Path(path).read_text() if os.path.exists(path) else None

    def ok(self, *argv, **kwargs):
        status, out, err = self.tureen(*argv, **kwargs)
        self.assertEqual((status, err), (statuses.OK, ''))
        return out


class HistoryChangesTests(ChangesCase):
    def test_the_newest_run_s_files_or_another_s_or_the_session_s(self):
        self.two_runs()
        a, b, c = (self.path(name) for name in ('a.txt', 'b.txt', 'c.txt'))
        head, *lines = self.ok('history', 'changes', self.session).splitlines()
        self.assertRegex(head, rf'^Run {self.second}, started \d{{4}}-\d\d-\d\d \d\d:\d\d$')
        self.assertEqual(lines, [f'Made\t+1 −0\t{c}', '1 file changed, 1 line added'])
        head, *lines = self.ok('history', 'changes', self.session, '--run', self.first).splitlines()
        self.assertIn(self.first, head)
        self.assertEqual(lines, [f'Changed\t+1 −1\t{a}', f'Made\t+2 −0\t{b}', '2 files changed, 3 lines added, 1 removed'])
        self.write('a.txt', 'someone else\n')
        self.assertEqual(self.ok('history', 'changes', self.session, '--session').splitlines(), [
            f'Changed\t+1 −1\t{a}\tChanged since', f'Made\t+2 −0\t{b}', f'Made\t+1 −0\t{c}',
            '3 files changed, 4 lines added, 1 removed'])
        # On a terminal, in columns, a path whole however long.
        shown = self.ok('history', 'changes', self.session, '--session', out=Terminal())
        self.assertIn('Changed  +1 −1  ', shown)
        self.assertIn('Made     +2 −0  ', shown)
        self.assertIn(b, re.sub(r'\n +', '', shown))

    def test_json_is_the_call_s_result_and_diff_prints_each_file_s(self):
        self.two_runs()
        self.assertEqual(json.loads(self.ok('history', 'changes', self.session, '--json')), self.diff(self.second))
        out = self.ok('history', 'changes', self.session, '--run', self.first, '--diff')
        a, b = self.path('a.txt'), self.path('b.txt')
        self.assertTrue(out.endswith(f'\n{a}\n--- {a}\n+++ {a}\n@@ -1,2 +1,2 @@\n one\n-two\n+TWO\n'
                                     f'\n{b}\n--- {b}\n+++ {b}\n@@ -0,0 +1,2 @@\n+b\n+b\n'), out)
        # One left out of a long answer is asked for by its path, and each other says why it is not shown.
        with patch.object(engine_changes, 'ANSWER_BYTES', 1):
            self.assertEqual(self.ok('history', 'changes', self.session, '--run', self.first, '--diff'), out)
        with patch.object(engine_changes, 'COMPARED_BYTES', 1):
            self.assertIn(f'\n{b}\nNot shown: larger than 1 MiB\n',
                          self.ok('history', 'changes', self.session, '--run', self.first, '--diff'))

    def test_a_file_that_may_hold_secrets_and_a_name_that_works_a_terminal(self):
        self.write('.env', 'KEY=old\n')
        run_id = self.run_calls([write('odd\u202ename.txt', 'x\u200fy\n')])
        with self.db._get_conn() as conn:
            conn.execute('UPDATE file_changes SET guarded=1')
            conn.commit()
        out = self.ok('history', 'changes', self.session_of(run_id), '--diff')
        self.assertIn('odd⟨U+202E⟩name.txt', out)
        self.assertIn('Not shown: the file may hold secrets', out)
        self.assertNotIn('+x', out)

    def test_what_commands_changed_is_said_and_a_session_with_nothing(self):
        self.two_runs()
        for outside, said in (({'paths': [self.path('x.txt')], 'more': 3, 'words': 'by'},
                               ['1 file changed, 1 line added, 4 more by commands or git',
                                'Changed by a command, by git or by something else:', f'  {self.path("x.txt")}', '  3 more',
                                'Tureen cannot tell who changed these files.']),
                              ({'followed': False}, ['1 file changed, 1 line added',
                                                     'Commands ran in this run. What they changed is not followed.'])):
            with self.subTest(outside=outside), patch.object(engine_changes.ChangeCalls, '_outside',
                                                             lambda *_args, outside=outside: outside):
                self.assertEqual(self.ok('history', 'changes', self.session).splitlines()[2:], said)
        # A session whose file tool changed one of them too is said under it, by its title now, and none where it is gone.
        outside = {'paths': [self.path('x.txt'), self.path('y.txt')], 'more': 0, 'words': 'by', 'changedBy': [
            {'path': self.path('x.txt'), 'contextId': self.session, 'runId': self.first},
            {'path': self.path('y.txt'), 'contextId': 'gone', 'runId': 'gone'}]}
        self.engine.update_session({'contextId': self.session, 'title': 'Odd \u202e<b>'})
        with patch.object(engine_changes.ChangeCalls, '_outside', lambda *_args: outside):
            self.assertEqual(self.ok('history', 'changes', self.session).splitlines()[3:], [
                'Changed by a command, by git or by something else:', f'  {self.path("x.txt")}',
                '    Also changed by “Odd ⟨U+202E⟩<b>”', f'  {self.path("y.txt")}', '    Also changed by another session'])
        quiet = self.session_of(self.run_script([[self.calling([])]], self.record()))
        self.assertEqual(self.ok('history', 'changes', quiet), 'This session has no changes of files.\n')

    def test_a_title_that_cannot_be_read_leaves_the_print_whole_and_each_is_read_once(self):
        self.write('a.txt', 'one\n')
        others = []

        def another(_context):
            others.append(self.session_of(self.run_calls([write('a.txt', 'theirs\n')])))
        run_id = self.run_script([[self.calling([read_call('a.txt')]), another, self.calling([write('a.txt', 'mine\n')]),
                                   self.calling([write('b.txt', 'b\n')])]], self.record())
        session, other = self.session_of(run_id), others[0]
        outside = {'paths': [self.path('x.txt'), self.path('y.txt')], 'more': 0, 'words': 'by', 'changedBy': [
            {'path': self.path(name), 'contextId': other, 'runId': 'r'} for name in ('x.txt', 'y.txt')]}
        real, asked = self.command_client.get_session, []

        def late(params, timeout=None):
            if params['contextId'] != other:
                return real(params, timeout)
            asked.append(params['contextId'])
            raise CallTimedOut('sessions/get', timeout)
        step = 'Step: Another session changed the file since this agent read it. Nothing was written.'
        whole = self.ok('history', 'show', session)
        self.assertNotIn(step, whole)
        with patch.object(self.command_client, 'get_session', late), \
                patch.object(engine_changes.ChangeCalls, '_outside', lambda *_args: outside):
            shown = self.ok('history', 'show', session)
            self.assertIn(step, shown)
            self.assertEqual(shown.splitlines()[-1], whole.splitlines()[-1])
            self.assertEqual(len(shown.splitlines()), len(whole.splitlines()))
            self.assertEqual(asked, [other])
            self.assertEqual(self.ok('history', 'changes', session).splitlines()[-4:], [
                f'  {self.path("x.txt")}', '    Also changed by another session',
                f'  {self.path("y.txt")}', '    Also changed by another session'])
            self.assertEqual(asked, [other, other])  # once a print

    def test_a_session_or_a_run_there_is_none_of_is_bad_arguments(self):
        self.two_runs()
        for argv in (('history', 'changes', 'none'), ('history', 'changes', self.session, '--run', 'none'),
                     ('history', 'changes', self.session, '--run', self.first, '--session'),
                     ('revert', 'none'), ('revert', self.session, '--run', 'none', '--yes')):
            with self.subTest(argv=argv):
                self.assertEqual(self.tureen(*argv)[0], statuses.USAGE)


class RevertTests(ChangesCase):
    def test_a_terminal_is_asked_first_and_the_newest_run_s_changes_are_put_back(self):
        self.two_runs()
        status, out, err = self.tureen('revert', self.session, screen=Screen(self), steps=(b'\n',))
        self.assertEqual((status, out, self.text('c.txt')), (statuses.FAILED, '', 'c\n'))
        self.assertIn('Nothing was put back.', err)
        screen = Screen(self)
        status, out, _err = self.tureen('revert', self.session, screen=screen, steps=(b'y\n',))
        self.assertEqual((status, out), (statuses.OK, f'Put back: {self.path("c.txt")}\n'))
        asked = ' '.join(screen.text().split())
        for words in (f'Run {self.second}, started', '1 file is put back as it was before the run.', revert_words(),
                      'Put back? [y/N]'):
            self.assertIn(words, asked)
        self.assertEqual((self.text('c.txt'), self.text('b.txt')), (None, 'b\nb\n'))

    def test_an_older_run_or_one_file_and_nobody_to_ask(self):
        self.two_runs()
        status, out, err = self.tureen('revert', self.session, '--run', self.first)
        self.assertEqual((status, out), (statuses.REFUSED, ''))
        self.assertIn('There is nobody to ask: say --yes to put the changes back without asking.', err)
        self.assertEqual(self.text('b.txt'), 'b\nb\n')
        self.assertEqual(self.ok('revert', self.session, '--run', self.first, '--file', self.path('b.txt'), '--yes'),
                         f'Put back: {self.path("b.txt")}\n')
        self.assertEqual((self.text('a.txt'), self.text('b.txt'), self.text('c.txt')), ('one\nTWO\n', None, 'c\n'))
        status, _out, err = self.tureen('revert', self.session, '--run', self.first, '--file', self.path('b.txt'), '--yes')
        self.assertEqual(status, statuses.USAGE)
        self.assertIn('The run has no change of', err)
        self.assertEqual(self.tureen('revert', self.session, '--run', self.first, '--yes')[0], statuses.OK)
        self.assertEqual((self.text('a.txt'), self.text('c.txt')), ('one\ntwo\n', 'c\n'))
        status, _out, err = self.tureen('revert', self.session, '--run', self.first, '--yes')
        self.assertEqual((status, err), (statuses.FAILED, 'tureen: This run has no change to put back.\n'))

    def test_a_file_changed_since_is_named_and_left_unless_anyway_which_asks_again(self):
        self.two_runs()
        self.write('a.txt', 'someone else\n')
        run = ('revert', self.session, '--run', self.first)
        status, out, err = self.tureen(*run, '--yes')
        self.assertEqual((status, out), (statuses.FAILED, f'Put back: {self.path("b.txt")}\n'))
        self.assertIn(f'{self.path("a.txt")} changed after the run changed it, and is left as it is.', err)
        self.assertEqual((self.text('a.txt'), self.text('b.txt')), ('someone else\n', None))
        # It alone left, without --anyway nothing is done.
        self.assertEqual(self.tureen(*run, '--yes')[0], statuses.FAILED)
        screen = Screen(self)
        self.assertEqual(self.tureen(*run, '--anyway', screen=screen, steps=(b'n\n',))[0], statuses.FAILED)
        self.assertIn('Put back anyway, and lose what changed since? [y/N]', ' '.join(screen.text().split()))
        self.assertEqual(self.text('a.txt'), 'someone else\n')
        self.assertEqual(self.tureen(*run, '--anyway', screen=Screen(self), steps=(b'y\n',))[0], statuses.OK)
        self.assertEqual(self.text('a.txt'), 'one\ntwo\n')

    def test_anyway_is_asked_apart_and_a_no_to_it_leaves_that_file_alone(self):
        self.two_runs()
        self.write('a.txt', 'someone else\n')
        run = ('revert', self.session, '--run', self.first, '--anyway')
        status, out, err = self.tureen(*run, screen=Screen(self), steps=(b'y\n', b'n\n'))
        self.assertEqual((status, out), (statuses.FAILED, f'Put back: {self.path("b.txt")}\n'))
        self.assertIn('is left as it is.', err)
        self.assertEqual(self.text('a.txt'), 'someone else\n')
        self.assertEqual(self.tureen(*run, '--yes')[0], statuses.OK)
        self.assertEqual(self.text('a.txt'), 'one\ntwo\n')
        # A file the run made, changed since, is never removed.
        self.write('c.txt', 'mine now\n')
        status, _out, err = self.tureen('revert', self.session, '--yes', '--anyway')
        self.assertEqual((status, self.text('c.txt')), (statuses.FAILED, 'mine now\n'))
        self.assertIn('Not removed: the run made this file', err)

    def test_nothing_is_put_back_while_a_run_of_the_session_is_not_over(self):
        self.two_runs()
        real = getattr(self.engine, 'inner', self.engine)
        tasks = real.list_tasks

        def working(params):
            found = tasks(params)
            found['tasks'][0]['status']['state'] = 'TASK_STATE_WORKING'
            return found
        with patch.object(real, 'list_tasks', working):
            status, _out, err = self.tureen('revert', self.session, '--yes')
        self.assertEqual((status, self.text('c.txt')), (statuses.REFUSED, 'c\n'))
        self.assertIn('A run of this session is working or waiting for an answer.', err)


class ChildTests(test_cli_run.LauncherTests):
    # Its own module's.
    test_a_call_through_the_launcher_prints_its_result = None
    test_a_command_a_typed_shell_runs_may_only_read_the_launcher_it_calls_is_refused_a_run = None
    test_a_push_typed_through_the_launcher_runs_unasked = None
    test_a_failing_call_through_the_launcher_says_why_with_its_status = None

    def test_a_command_a_run_s_shell_runs_may_list_the_changes_and_never_put_them_back(self):
        work = os.path.realpath(os.path.join(self.base, 'work'))
        os.makedirs(work)
        self.client().set_setting({'key': 'agent.contain', 'value': False})
        self.client().add_folder({'path': work, 'trust': 'trusted'})
        done = self.launch('tools', 'call', 'write', '--folder', work, '--args',
                           json.dumps({'path': '.env', 'content': 'TOKEN=hidden\n'}))
        self.assertEqual(done.returncode, statuses.OK, done.stdout + done.stderr)
        task = self.tasks()[0]
        session, run_id, path = task['contextId'], task['id'], os.path.join(work, '.env')
        folders = ' '.join(f'{name}={shlex.quote(self.env[name])}' for name in test_cli_run.FOLDERS)
        tureen = f'{folders} {shlex.quote(test_cli_run.sys.executable)} {shlex.quote(self.launcher)}'
        inner = '; '.join([
            *(f'{tureen} revert {session} {options} </dev/null; echo "status $?"' for options in (
                '--yes', f'--yes --anyway --run {run_id}', f'--yes --file {shlex.quote(path)}', '')),
            f'{tureen} history changes {session} --diff; echo "listed $?"'])
        done = self.launch('tools', 'call', 'shell', '--folder', work, '--args', json.dumps({'command': inner}))
        said = done.stdout + done.stderr
        self.assertEqual(said.count(f'status {statuses.REFUSED}'), 4, said)
        self.assertEqual(said.count('This command was started by Tureen’s agent, and such a command may only read'), 4, said)
        self.assertIn('listed 0', said)
        self.assertIn(path, said)
        self.assertIn('Not shown: the file may hold secrets', said)
        self.assertNotIn('hidden', said)
        self.assertTrue(os.path.exists(path))
        # The person's own terminal puts it back.
        done = self.launch('revert', session, '--yes')
        self.assertEqual((done.returncode, done.stdout, done.stderr), (statuses.OK, f'Put back: {path}\n', ''))
        self.assertFalse(os.path.exists(path))


if __name__ == '__main__':
    import unittest
    unittest.main()
