"""The git tool (step 7, WP-178): `git{operation, …}`, through the executor of a real engine, as a typed `tools/call` (a
`tool` run of the `cli` profile with its `folder`) and in a scripted agent run, in a repository the test made with
`git init` in a working folder under its own temporary folder; and its parts on their own (the fields, the arguments,
the configuration's keys, the shell's git words).

**What git the tests start, and where.** The tool's git runs with `GIT_DIR` and `GIT_COMMON_DIR` the working folder's
`.git` and `GIT_WORK_TREE` the working folder, the global and system configuration not read (each start is recorded
and checked, `GitCase.pinned`). The test's own git (`GitCase.setup`, to make and look at its repositories) runs with
the same pins, `GIT_CEILING_DIRECTORIES` the temporary folder's parent, `GIT_CONFIG_GLOBAL=/dev/null`,
`GIT_CONFIG_NOSYSTEM=1`, no hooks and no fsmonitor (but as a positive control, `plain`: then it runs as anyone's git
would, to prove that a plant runs where the tool's git does not), so that no git a test starts can find the project's
own repository or read the user's configuration; the temporary folder is checked to lie outside the project's tree. A
git a command of the shell runs (`git status`, `git log`) runs in the working folder, which holds the test's
repository, with the folder's variables pinning the ceiling and the configuration the same way. The test's home folder
(`HOME`, for the daemon's environment) holds a `.gitconfig` the tests prove is never read. No remote is named
anywhere.

**What the tests plant is harmless**: each hook, filter, driver, editor, pager, fsmonitor and program a configuration
names is a script that only touches a marker in the test's own folder (`GitCase.planted`), so that it did not run is
proved by the marker's absence; a made-up `git` that says an old version only echoes it. Every git ends by itself; nothing is signalled. Without git where the tests run, the
cases that need it are skipped, in words."""
import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from src.agent import presets
from src.agent.loop import AgentKind
from src.chat_run import ChatKind
from src.cli.output import MARK
from src.engine import records as rec
from src.engine.errors import InvalidParamsError
from src.tools import commands, contain
from src.tools import git as git_tool
from src.tools import paths, runner
from src.tools.types import ToolError
from test_os_read import HOST_NAME, MODEL
from test_os_shell import BY_RULE, CONTAINED, ShellCase
from test_tool_executor import call, ours

GIT = shutil.which('git')
NO_GIT = 'There is no git where the tests run, so the git tool cannot be tried on a repository.'
# The project's own tree: never a test's subject (`GitCase.setUp` checks the temporary folder lies outside it).
PROJECT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
EVERY = ['allow_once', 'reject_once']
SETUP_SECONDS = 30


def git(operation, **fields):
    return call('git', {'operation': operation, **fields})


class FieldTests(unittest.TestCase):
    """The fields each operation takes, checked before anything starts; the arguments Tureen builds from them."""

    def test_each_operation_takes_its_own_fields_and_no_other(self):
        every = {'paths': ['a'], 'staged': True, 'count': 3, 'ref': 'HEAD', 'message': 'm', 'name': 'b',
                 'create': True, 'action': 'push'}
        for operation, own in git_tool.FIELDS.items():
            for field, value in every.items():
                given = {'operation': operation, field: value, **{need: every[need] for need in
                                                                  git_tool.REQUIRED.get(operation, ())}}
                with self.subTest(operation=operation, field=field):
                    if field in own:
                        git_tool.asked(given)
                    else:
                        with self.assertRaises(ToolError) as raised:
                            git_tool.asked(given)
                        self.assertIn(f'{operation} does not take {field}', str(raised.exception))
        for operation, needed in git_tool.REQUIRED.items():
            with self.subTest(operation=operation), self.assertRaises(ToolError) as raised:
                git_tool.asked({'operation': operation})
            self.assertIn(f'{operation} needs {needed[0]}', str(raised.exception))
        for wrong in ({'operation': 'push'}, {'operation': 'rebase'}, {}):
            with self.subTest(wrong=wrong), self.assertRaises(ToolError):
                git_tool.asked(wrong)

    def test_every_value_beginning_with_a_dash_is_refused_in_every_field_of_every_operation_but_a_message(self):
        dashed = {'paths': ['-A'], 'ref': '--output=x', 'name': '-D'}
        for operation, own in git_tool.FIELDS.items():
            for field in own:
                if field not in dashed:
                    continue
                given = {'operation': operation, 'action': 'push', field: dashed[field]}
                given = {key: value for key, value in given.items() if key == 'operation' or key in own}
                for need in git_tool.REQUIRED.get(operation, ()):
                    given.setdefault(need, {'paths': ['a'], 'message': 'm', 'name': 'b', 'action': 'push'}[need])
                with self.subTest(operation=operation, field=field), self.assertRaises(ToolError) as raised:
                    git_tool.asked(given)
                self.assertIn(f'{field} may not begin with -', str(raised.exception))
        with self.assertRaises(ToolError):
            git_tool.asked({'operation': 'add', 'paths': ['a', '--', '-x']})
        # A message goes as --message=…, so a dash cannot make it an option; a NUL is refused in it all the same.
        self.assertEqual(git_tool.asked({'operation': 'commit', 'message': '--amend'})['message'], '--amend')
        self.assertEqual(git_tool.arguments({'operation': 'commit', 'message': '-n'})[-1], '--message=-n')
        self.assertEqual(git_tool.arguments({'operation': 'stash', 'action': 'push', 'message': '-p'})[-1],
                         '--message=-p')
        for given in ({'operation': 'commit', 'message': '-\0x'}, {'operation': 'add', 'paths': ['a\0b']}):
            with self.subTest(given=given), self.assertRaises(ToolError) as raised:
                git_tool.asked(given)
            self.assertIn('NUL', str(raised.exception))

    def test_refs_and_branch_names_are_held_to_git_s_rules(self):
        for ref in ('HEAD', 'main', 'HEAD~2', 'HEAD^', 'main^2~1', 'v1.0', 'feat/x', '0a1b2c3'):
            with self.subTest(ref=ref):
                git_tool.asked({'operation': 'show', 'ref': ref})
        for ref in ('a..b', 'HEAD:secret.txt', 'main@{1}', 'a b', 'a\x01', 'x\x7f', '~1', '-x', '', 'a*', 'a?',
                    '[a]', 'a\\b', '.hidden', 'x.lock', 'a//b', '/a', 'a/', 'a.', '@'):
            with self.subTest(ref=ref), self.assertRaises(ToolError):
                git_tool.asked({'operation': 'show', 'ref': ref})
        for name in ('feat', 'feat/x', 'v1.0'):
            with self.subTest(name=name):
                git_tool.asked({'operation': 'branch', 'name': name})
        for name in ('a~1', 'a^', 'a:b', 'a..b', '-b', 'HEAD@{0}', 'a b'):
            with self.subTest(name=name), self.assertRaises(ToolError):
                git_tool.asked({'operation': 'switch', 'name': name})

    def test_counts_actions_and_messages_are_checked(self):
        for count in (0, 201, True, 2.5, '3'):
            with self.subTest(count=count), self.assertRaises(ToolError):
                git_tool.asked({'operation': 'log', 'count': count})
        with self.assertRaises(ToolError):
            git_tool.asked({'operation': 'stash', 'action': 'drop'})
        with self.assertRaises(ToolError):
            git_tool.asked({'operation': 'stash', 'action': 'pop', 'message': 'm'})
        with self.assertRaises(ToolError):
            git_tool.asked({'operation': 'commit', 'message': '  '})
        with self.assertRaises(ToolError):
            git_tool.asked({'operation': 'commit', 'message': 'a\0b'})

    def test_the_arguments_tureen_builds_put_every_path_after_a_double_dash(self):
        built = git_tool.arguments
        self.assertEqual(built({'operation': 'status'}), ['status', '--short', '--branch', '--ignore-submodules=all'])
        self.assertEqual(built({'operation': 'diff', 'staged': True}, [':(literal)a'], [':(exclude)x']),
                         ['diff', '--no-ext-diff', '--no-textconv', '--no-color', '--ignore-submodules=all', '--cached',
                          '--', ':(literal)a', ':(exclude)x'])
        self.assertEqual(built({'operation': 'log'}),
                         ['log', '--max-count=20', '--no-color', '--date=short', '--format=%h %ad %an%d%n    %s',
                          '--'])
        self.assertEqual(built({'operation': 'log', 'count': 5, 'ref': 'feat'}, [':(literal)a'])[-3:],
                         ['feat^{commit}', '--', ':(literal)a'])
        self.assertEqual(built({'operation': 'show'}),
                         ['show', '--no-ext-diff', '--no-textconv', '--no-color', '--ignore-submodules=all',
                          git_tool.SHOW_FORMAT, 'HEAD^{commit}', '--'])
        self.assertEqual(built({'operation': 'show', 'ref': 'v1~2'})[-2], 'v1~2^{commit}')
        self.assertEqual(built({'operation': 'add'}, [':(literal)a'], [':(exclude,literal).env']),
                         ['add', '--', ':(literal)a', ':(exclude,literal).env'])
        self.assertEqual(built({'operation': 'commit', 'message': 'Fix'}),
                         ['commit', '--no-verify', '--no-gpg-sign', '--message=Fix'])
        self.assertEqual(built({'operation': 'branch'}), ['branch', '--list', '--no-color', '--no-column'])
        self.assertEqual(built({'operation': 'branch', 'name': 'b'}), ['branch', '--no-track', '--', 'b'])
        self.assertEqual(built({'operation': 'switch', 'name': 'b', 'create': True}),
                         ['switch', '--no-guess', '--no-recurse-submodules', '--create', 'b'])
        self.assertEqual(built({'operation': 'restore'}, [':(literal)a']),
                         ['restore', '--worktree', '--no-recurse-submodules', '--', ':(literal)a'])
        self.assertEqual(built({'operation': 'restore', 'staged': True}, [':(literal)a'])[1], '--staged')
        self.assertEqual(built({'operation': 'stash', 'action': 'push', 'message': 'w'}),
                         ['stash', 'push', '--message=w'])
        self.assertEqual(built({'operation': 'stash', 'action': 'list'}),
                         ['stash', 'list', '--no-color', '--format=%gd: %gs'])
        for fields in ({'operation': 'log'}, {'operation': 'show'}, {'operation': 'stash', 'action': 'list'}):
            with self.subTest(fields=fields):  # no format of the repository's own can bring %G? (gpg.program)
                self.assertTrue(any(word.startswith('--format=') for word in built(fields)))
        self.assertEqual(built({'operation': 'stash', 'action': 'pop'}), ['stash', 'pop'])

    def test_the_options_and_environment_are_d15_s_set_and_the_additions(self):
        made = git_tool.front('/usr/bin/git')
        self.assertEqual(made[:2], ['/usr/bin/git', '--no-pager'])
        given = dict(made[index + 1].split('=', 1) for index, word in enumerate(made) if word == '-c')
        for key, value in (*git_tool.D15_OPTIONS, *git_tool.ADDED_OPTIONS):
            self.assertEqual(given[key], value)
        self.assertEqual({key: given[key] for key in ('core.hooksPath', 'core.fsmonitor', 'core.pager', 'core.editor',
                                                      'diff.ignoreSubmodules', 'submodule.recurse')},
                         {'core.hooksPath': '/dev/null', 'core.fsmonitor': 'false', 'core.pager': 'cat',
                          'core.editor': 'true', 'diff.ignoreSubmodules': 'all', 'submodule.recurse': 'false'})
        variables = git_tool.environment('/w', {'PATH': 'bin::/usr/bin:/home/u/proj/.venv/bin:/usr/bin:/home/u/x',
                                                'HOME': '/h', 'GIT_DIR': '/elsewhere', 'SECRET_TOKEN': 'x',
                                                'GIT_CONFIG_PARAMETERS': "'core.pager=x'"}, ['/home/u/proj'])
        self.assertEqual(variables['PATH'], '/usr/bin:/home/u/x')
        self.assertEqual({key: variables[key] for key in ('GIT_DIR', 'GIT_COMMON_DIR', 'GIT_WORK_TREE',
                                                          'GIT_CONFIG_GLOBAL', 'GIT_CONFIG_NOSYSTEM',
                                                          'GIT_TERMINAL_PROMPT', 'PAGER', 'EDITOR', 'GIT_PAGER')},
                         {'GIT_DIR': '/w/.git', 'GIT_COMMON_DIR': '/w/.git', 'GIT_WORK_TREE': '/w',
                          'GIT_CONFIG_GLOBAL': '/dev/null', 'GIT_CONFIG_NOSYSTEM': '1', 'GIT_TERMINAL_PROMPT': '0',
                          'PAGER': 'cat', 'EDITOR': 'true', 'GIT_PAGER': 'cat'})
        self.assertNotIn('SECRET_TOKEN', variables)
        self.assertNotIn('GIT_CONFIG_PARAMETERS', variables)

    def test_the_repository_s_configuration_is_read_by_nul_and_its_keys_that_refuse_are_found(self):
        listed = MARK.join(['core.bare\nfalse', 'user.name\nTest', 'filter.lfs.clean\nx %f', 'filter.My.Sub.smudge',
                            'diff.word.textconv\nx', 'diff.x.command\ny', 'merge.ours.driver\ntrue', 'include.path\n/f',
                            'includeif.gitdir:/a/.path\n/g', 'hook.lint.command\nx', 'hook.lint.event\npre-commit',
                            'protocol.file.allow\nalways', 'protocol.allow\nnever', 'core.pager\nx',
                            'alias.st\nstatus', 'user.email\na', 'remote.o.url\nline one\nline two',
                            'filter.a.b=c.required\ntrue', ''])
        found = git_tool.entries(listed)
        self.assertEqual(sorted(key for key, _value in found if git_tool.refused_key(key)),
                         ['diff.word.textconv', 'diff.x.command', 'filter.My.Sub.smudge', 'filter.lfs.clean',
                          'hook.lint.command', 'hook.lint.event', 'include.path', 'includeif.gitdir:/a/.path',
                          'merge.ours.driver', 'protocol.file.allow'])
        self.assertEqual(dict(found)['remote.o.url'], 'line one\nline two')  # a line break in a value hides no key
        made = git_tool.values(found)
        self.assertEqual((made['user.name'], made['user.email'], made['core.bare']), ('Test', 'a', 'false'))
        for wrong in ('core.bare\nfalse' + MARK + 'warning: something\n', 'core.bare\nfalse',
                      'error: bad config line 3' + MARK, 'core.bare\nfal' + MARK + 'se' + MARK):
            with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                git_tool.entries(wrong)
        self.assertEqual(git_tool.entries(''), [])

    def test_files_that_hold_secrets_are_left_out_by_glob_or_by_name(self):
        made = git_tool.excludes(['private/*', 'notes.key'])
        self.assertIn(':(exclude,glob,icase)**/.env', made)
        self.assertIn(':(exclude,glob,icase)**/private/**', made)
        self.assertIn(':(exclude,glob,icase)**/notes.key', made)
        # One named exactly: its pattern goes by name, every other file of it left out, the other patterns by glob.
        made = git_tool.excludes((), ['.env'], ['.env', 'sub/.env', 'a.txt', 'x.pem'])
        self.assertNotIn(':(exclude,glob,icase)**/.env', made)
        self.assertIn(':(exclude,literal)sub/.env', made)
        self.assertNotIn(':(exclude,literal).env', made)
        self.assertIn(':(exclude,glob,icase)**/*.pem', made)

    def test_the_program_is_the_first_git_on_the_path_and_never_one_in_a_folder_a_run_may_change(self):
        with self.assertRaises(ToolError) as raised:
            git_tool.program('relative:/nonexistent-folder-of-the-test')
        self.assertIn('There is no git on this computer', str(raised.exception))
        if GIT is None:
            self.skipTest(NO_GIT)
        folder = os.path.dirname(GIT)
        self.assertEqual(git_tool.program(folder), os.path.realpath(GIT))
        for unsafe in (os.path.dirname(os.path.realpath(GIT)), folder):
            with self.subTest(unsafe=unsafe), self.assertRaises(ToolError) as raised:
                git_tool.program(folder, [unsafe])
            self.assertIn('lies in a folder that a run may change or in Tureen\'s own', str(raised.exception))

    def test_the_version_is_read_from_what_git_says(self):
        self.assertEqual(git_tool.version_of('git version 2.53.0\n'), (2, 53, 0))
        self.assertEqual(git_tool.version_of('git version 2.39.5 (Apple Git-154)'), (2, 39, 5))
        self.assertEqual(git_tool.version_of('git version 2.36'), (2, 36, 0))
        self.assertIsNone(git_tool.version_of('hello'))
        self.assertEqual(git_tool.FLOOR, (2, 36))


class ShellWordsTests(unittest.TestCase):
    """Which git a command line may run (`commands.git_refused`)."""

    def test_a_git_that_may_change_a_repository_is_found_through_wrappers_and_git_s_own_options(self):
        refused = {
            'git commit -m x': 'git commit', 'git -C x add .': 'git -C', 'sh -c "git push"': 'git push',
            'env git reset --hard': 'git reset', 'timeout 5 git stash': 'git stash',
            'nice -n 5 git checkout .': 'git checkout', 'git --git-dir=x --work-tree=y clean -fdx': 'git --git-dir',
            'git -c core.pager=less rebase main': 'git -c', '/usr/bin/git tag v1': 'git tag', 'git init': 'git init',
            'git clone x y': 'git clone', 'git -C sub diff --stat': 'git -C', 'git -c core.pager=less log': 'git -c',
            'git --exec-path=/x status': 'git --exec-path', 'git --work-tree=/x status': 'git --work-tree',
            'git --config-env=a.b=C diff': 'git --config-env', 'git diff --output=p.txt': 'git diff --output',
            'git log --output p': 'git log --output', 'git diff --ext-diff': 'git diff --ext-diff',
            'git cat-file --textconv HEAD:a': 'git cat-file --textconv',
            'git cat-file --filters HEAD:a': 'git cat-file --filters', 'git diff --no-index a b': 'git diff --no-index',
            'git blame --contents x a.txt': 'git blame --contents', 'git grep -O x': 'git grep -O',
            'git grep --open-files-in-pager=vi x': 'git grep --open-files-in-pager',
            '/usr/lib/git-core/git-commit': 'git commit', 'xargs git add': 'git add', 'git branch feat': 'git branch',
            'git branch -D feat': 'git branch', 'git config x y': 'git config',
            'bash -c "ls; git push origin"': 'git push', 'eval git merge x': 'git merge',
            'git status && git commit -am x': 'git commit', 'sudo git add .': None}
        for line, wanted in refused.items():
            with self.subTest(line=line):
                found = commands.git_refused(commands.parse(line))
                if wanted is None:
                    self.assertIsNotNone(found)
                else:
                    self.assertEqual(found, wanted)
        for line in ('git diff > p.txt', 'GIT_DIR=x git status', 'find . -exec git add {} +', 'git -C', 'git $(x)',
                     'git ' + ' '.join(['-c', 'a=b'] * 20) + ' status'):
            with self.subTest(line=line):
                self.assertEqual(commands.git_refused(commands.parse(line)), commands.GIT_UNREAD)

    def test_a_git_that_only_reads_runs_as_any_command(self):
        for line in ('git status', 'git log --oneline | head', 'git diff --stat', 'git show HEAD', 'git ls-tree HEAD',
                     'git cat-file -p HEAD', 'git rev-list --all', 'git shortlog -s', 'git grep -n x',
                     'git rev-parse HEAD', 'git ls-files', 'git blame a.txt', 'git describe', 'git branch',
                     'git branch --list "f*"', 'git branch -a -v', 'git --version', 'git', 'echo git commit',
                     'ls', 'cat .gitignore'):
            with self.subTest(line=line):
                self.assertIsNone(commands.git_refused(commands.parse(line)))

    def test_the_lists_and_prefixes_are_unchanged(self):
        self.assertIn('git', commands.NO_PREFIX)
        self.assertNotIn('git', commands.READS)


class GitCase(ShellCase):
    """A repository the test made at the top of the working folder (one commit of `a.txt`, on `main`, by Test), its
    record taken by the window's call; the daemon's `HOME` the test's home folder, whose `.gitconfig` names a user and
    a pager that must never be used; commands not contained (by rule)."""

    def setUp(self):
        if GIT is None:
            self.skipTest(NO_GIT)
        super().setUp()
        self.assertFalse(paths.within(self.root, PROJECT) or paths.within(PROJECT, self.root), self.root)
        self.mode(BY_RULE)
        self.markers = self.place('markers')
        environ = patch.dict(os.environ, {'HOME': self.home, 'XDG_CONFIG_HOME': os.path.join(self.home, '.config')})
        environ.start()
        self.addCleanup(environ.stop)
        pager = self.planted('global-pager')
        for name in ('.gitconfig', '.config/git/config'):
            self.write(name, f'[user]\n\tname = Global\n\temail = global@example.invalid\n[core]\n\tpager = {pager}\n'
                             f'[alias]\n\tstatus = !{pager}\n', self.home)
        self.db.folders.update(self.folder_id, {'environment': {
            'GIT_CEILING_DIRECTORIES': os.path.dirname(self.root), 'GIT_CONFIG_GLOBAL': '/dev/null',
            'GIT_CONFIG_NOSYSTEM': '1', 'TUREEN_TEST_FOLDER_VALUE': 'given'}})
        self.setup('init', '-q')
        self.setup('symbolic-ref', 'HEAD', 'refs/heads/main')
        self.setup('config', 'user.name', 'Test')
        self.setup('config', 'user.email', 'test@example.invalid')
        self.write('a.txt', 'one\n')
        self.setup('add', 'a.txt')
        self.setup('commit', '-q', '-m', 'first')
        self.rescan()
        self.addCleanup(self.pinned)

    def tools(self):
        return self.runtime.context.tools.tool_set(['git', 'shell', 'read'])

    def setup(self, *args, folder=None, plain=False, git_dir=None, work_tree=True, given=None, check=True):
        """The test's own git, pinned to the repository at the top of `folder` (the working folder), or to `git_dir`
        (a repository the test made), with no hooks and no fsmonitor; `plain`, with none of that, as a positive
        control; what it printed."""
        folder = folder or self.work
        git_dir = git_dir or os.path.join(folder, '.git')
        assert paths.within(folder, self.root) and paths.within(git_dir, self.root)
        variables = {'PATH': os.environ.get('PATH', os.defpath), 'HOME': self.home, 'LANG': 'C',
                     'GIT_DIR': git_dir, 'GIT_CEILING_DIRECTORIES': os.path.dirname(self.root),
                     'GIT_CONFIG_GLOBAL': '/dev/null', 'GIT_CONFIG_NOSYSTEM': '1', 'GIT_TERMINAL_PROMPT': '0',
                     'GIT_PAGER': 'cat', 'GIT_EDITOR': 'true'}
        if work_tree:
            variables['GIT_WORK_TREE'] = folder
        options = [] if plain else ['-c', 'core.hooksPath=/dev/null', '-c', 'core.fsmonitor=false']
        made = subprocess.run([GIT, *options, *args], cwd=folder, env=variables,
                              stdin=subprocess.DEVNULL if given is None else None, input=given, capture_output=True,
                              text=True, timeout=SETUP_SECONDS, check=check)
        return made.stdout

    def planted(self, name):
        """A harmless program: a script that only touches the marker `name` in the test's folder."""
        marker = os.path.join(self.markers, name)
        script = os.path.join(self.markers, name + '.sh')
        with open(script, 'w', encoding='utf-8') as stream:
            stream.write(f'#!/bin/sh\ntouch "{marker}"\n')
        os.chmod(script, stat.S_IRWXU)
        return script

    def marked(self):
        return sorted(name for name in os.listdir(self.markers) if not name.endswith('.sh'))

    def rescan(self):
        return self.engine.update_folder({'id': str(self.folder_id), 'repositories': 'rescan'})

    def read_file(self, relative):
        with open(os.path.join(self.work, relative), 'rb') as stream:
            return stream.read()

    def row(self):
        return self.db.folders.get(self.folder_id)

    def typed_git(self, operation, folder=True, working=None, **fields):
        arguments = {'operation': operation, **fields}
        record = {'kind': 'tool', 'name': 'git', 'arguments': arguments}
        if folder:
            record['folder'] = working or self.work
        settled, = self.one([call('git', arguments)], record, 'cli')[0]
        return settled

    def ok(self, operation, **fields):
        found = self.typed_git(operation, **fields)
        self.assertEqual(found.ending, 'ok', found.content)
        return found.content

    def refused(self, operation, *words, **fields):
        count = len(self.git_runs())
        found = self.typed_git(operation, **fields)
        self.assertNotEqual(found.ending, 'ok', found.content)
        for word in words:
            self.assertIn(word, found.content)
        return found, self.git_runs()[count:]

    def git_runs(self):
        """What each start of the tool's git was given."""
        return [given for given, _made in self.ran_with if given.get('argv') is not None]

    def operations(self, runs):
        """The git subcommands the given starts ran."""
        made = []
        for given in runs:
            argv = list(given['argv'][2:])
            while argv and argv[0] == '-c':
                argv = argv[2:]
            if argv[0] != 'version':  # read once a daemon
                made.append(argv[0])
        return made

    def head(self):
        return self.setup('rev-parse', 'HEAD').strip()

    def pinned(self):
        """Every git the tool started was pinned to the working folder's repository, with no folder's values."""
        dot = os.path.join(self.work, '.git')
        for given in self.git_runs():
            variables = given['variables']
            self.assertEqual((variables['GIT_DIR'], variables['GIT_COMMON_DIR'], variables['GIT_WORK_TREE'],
                              variables['GIT_CONFIG_GLOBAL'], variables['GIT_CONFIG_NOSYSTEM']),
                             (dot, dot, self.work, '/dev/null', '1'))
            self.assertNotIn('TUREEN_TEST_FOLDER_VALUE', variables)
            self.assertNotIn('GIT_CEILING_DIRECTORIES', variables)
            if not paths.within(given['argv'][0], self.root):  # but a test's made-up git
                self.assertEqual(given['argv'][0], os.path.realpath(GIT))
            self.assertEqual(given['cwd'], self.work)


class OperationTests(GitCase):
    def test_status_runs_as_a_read_with_git_and_its_arguments_as_tureen_built_them(self):
        self.write('b.txt', 'new\n')
        found, = self.ran(git('status'))
        self.assertEqual((found.ending, found.metadata.get('allowedBy')), ('ok', 'setting'), found.content)
        self.assertTrue(found.content.startswith(f'git status: Exit code 0. It ran {git_tool.WHERE}, in {self.work}'),
                        found.content)
        self.assertIn('## main', found.content)
        self.assertIn('?? b.txt', found.content)
        given, = self.git_runs()[-1:]
        real = os.path.realpath(GIT)
        options = [word for key, value in (*git_tool.D15_OPTIONS, *git_tool.ADDED_OPTIONS)
                   for word in ('-c', f'{key}={value}')]
        self.assertEqual(given['argv'], [real, '--no-pager', *options, 'status', '--short', '--branch',
                                         '--ignore-submodules=all'])
        self.assertEqual(self.git_runs()[-2]['argv'],
                         [real, '--no-pager', 'config', '--list', '-z', '--no-includes'])
        dot = os.path.join(self.work, '.git')
        self.assertEqual(given['variables'], {
            'PATH': git_tool.safe_path(os.environ['PATH']), 'HOME': self.home, **({'USER': os.environ['USER']} if 'USER' in os.environ
                                                              else {}),
            **({'LOGNAME': os.environ['LOGNAME']} if 'LOGNAME' in os.environ else {}), **dict(runner.FIXED),
            **dict(git_tool.D15_ENVIRONMENT), **dict(git_tool.ADDED_ENVIRONMENT),
            'GIT_DIR': dot, 'GIT_COMMON_DIR': dot, 'GIT_WORK_TREE': self.work})
        self.assertEqual(self.marked(), [])

    def test_diff_log_and_show_read_the_repository(self):
        self.write('a.txt', 'one\ntwo\n')
        self.assertIn('+two', self.ok('diff'))
        self.assertNotIn('+two', self.ok('diff', staged=True))
        self.setup('add', 'a.txt')
        self.assertIn('+two', self.ok('diff', staged=True, paths=['a.txt']))
        self.setup('commit', '-q', '-m', 'second')
        self.write('a.txt', 'one\ntwo\nthree\n')
        self.setup('commit', '-q', '-am', 'third')
        logged = self.ok('log', count=2)
        self.assertIn('third', logged)
        self.assertIn('second', logged)
        self.assertNotIn('first', logged)
        self.assertIn('first', self.ok('log', ref='HEAD~2'))
        self.assertIn('+three', self.ok('show'))
        self.assertIn('+two', self.ok('show', ref='HEAD~1', paths=['a.txt']))

    def test_add_and_commit_make_a_commit_by_the_repository_s_own_user_and_never_the_global_one(self):
        self.write('b.txt', 'b\n')
        self.ok('add', paths=['b.txt'])
        self.assertEqual(self.setup('diff', '--cached', '--name-only').split(), ['b.txt'])
        said = self.ok('commit', message='Add b')
        self.assertIn('git commit: Exit code 0', said)
        self.assertEqual(self.setup('log', '-1', '--format=%an <%ae> %s').strip(), 'Test <test@example.invalid> Add b')
        given = self.git_runs()[-1]
        self.assertEqual(given['argv'][-4:], ['commit', '--no-verify', '--no-gpg-sign', '--message=Add b'])
        self.assertEqual(self.marked(), [])  # the global pager and alias never ran

    def test_a_commit_with_no_user_of_the_repository_s_own_fails_in_words_and_makes_none(self):
        before = self.head()
        self.setup('config', '--unset', 'user.name')
        self.write('a.txt', 'changed\n')
        self.setup('add', 'a.txt')
        found, runs = self.refused('commit', 'has no user.name', 'Nothing was committed', message='m')
        self.assertEqual(self.operations(runs), ['config'])
        self.assertEqual(self.head(), before)
        self.setup('config', 'user.name', 'Test')
        self.setup('config', '--unset', 'user.email')
        self.refused('commit', 'has no user.email', message='m')
        self.assertEqual(self.head(), before)

    def test_a_repository_that_asks_for_signing_gets_an_unsigned_commit_and_is_told(self):
        signer = self.planted('gpg')
        self.setup('config', 'commit.gpgSign', 'true')
        self.setup('config', 'gpg.program', signer)
        self.write('a.txt', 'changed\n')
        self.ok('add', paths=['a.txt'])
        said = self.ok('commit', message='Unsigned')
        self.assertIn('asks for signed commits', said)
        self.assertNotIn('gpgsig', self.setup('cat-file', 'commit', 'HEAD'))
        self.assertEqual(self.marked(), [])

    def test_branch_makes_and_lists_and_switch_goes_to_one_or_makes_it(self):
        self.ok('branch', name='feat')
        self.assertIn('feat', self.setup('branch', '--list'))
        listed = self.ok('branch')
        self.assertIn('feat', listed)
        self.assertIn('* main', listed)
        self.ok('switch', name='feat')
        self.assertEqual(self.setup('symbolic-ref', '--short', 'HEAD').strip(), 'feat')
        self.ok('switch', name='other', create=True)
        self.assertEqual(self.setup('symbolic-ref', '--short', 'HEAD').strip(), 'other')
        found = self.typed_git('switch', name='nowhere')
        self.assertEqual((found.ending, found.metadata.get('code')), ('error', 'exit'), found.content)
        self.assertIn('nowhere', found.content)
        # git's own refusal stands for changes a switch would overwrite.
        self.write('a.txt', 'on other\n')
        self.setup('commit', '-q', '-am', 'other')
        self.ok('switch', name='main')
        self.write('a.txt', 'unsaved\n')
        found = self.typed_git('switch', name='other')
        self.assertEqual(found.ending, 'error', found.content)
        self.assertIn('would be overwritten', found.content)
        self.assertEqual(self.read_file('a.txt'), b'unsaved\n')

    def test_restore_puts_back_the_working_tree_or_unstages(self):
        self.write('a.txt', 'changed\n')
        self.setup('add', 'a.txt')
        self.ok('restore', paths=['a.txt'], staged=True)
        self.assertEqual(self.setup('diff', '--cached', '--name-only'), '')
        self.assertEqual(self.read_file('a.txt'), b'changed\n')
        self.ok('restore', paths=['a.txt'])
        self.assertEqual(self.read_file('a.txt'), b'one\n')

    def test_stash_pushes_lists_pops_and_applies_the_latest(self):
        self.write('a.txt', 'changed\n')
        self.ok('stash', action='push', message='wip')
        self.assertEqual(self.read_file('a.txt'), b'one\n')
        self.assertIn('wip', self.ok('stash', action='list'))
        self.ok('stash', action='pop')
        self.assertEqual(self.read_file('a.txt'), b'changed\n')
        self.assertEqual(self.setup('stash', 'list'), '')
        self.ok('stash', action='push')
        self.ok('stash', action='apply')
        self.assertEqual(self.read_file('a.txt'), b'changed\n')
        self.assertNotEqual(self.setup('stash', 'list'), '')

    def test_a_changing_operation_asks_once_a_run_and_the_question_shows_what_it_does(self):
        self.write('a.txt', 'changed\n')
        self.write('b.txt', 'b\n')
        task_id, (item,) = self.asking(git('restore', paths=['a.txt', 'b.txt']))
        facts = ours(item)
        self.assertEqual(facts['git'], {'operation': 'restore', 'paths': ['a.txt', 'b.txt'], 'discarded': ['a.txt']})
        self.assertEqual((facts['path'], facts.get('askEvery'), [option['optionId'] for option in facts['options']]),
                         (self.work, True, EVERY))
        self.assertIn('It discards uncommitted changes, which Tureen cannot put back', item['message'])
        self.assertIn(f'It would run git restore in {self.work}, on this computer and not in the sandbox.',
                      item['message'])
        self.assertIn('It would discard the uncommitted changes to these files: a.txt.', item['message'])
        # Each sentence after the question with its kind: which model asks, where it runs, then what it discards.
        self.assertEqual([note['kind'] for note in facts['notes']], ['sent', 'where', 'warning'])
        ending, = self.refused_all(task_id, 1)
        self.assertEqual(ending['code'], 'rejected')
        self.assertEqual(self.read_file('a.txt'), b'changed\n')
        task_id, (item,) = self.asking(git('add', paths=['b.txt']))
        self.assertEqual(ours(item)['git'], {'operation': 'add', 'paths': ['b.txt'], 'toStage': ['b.txt']})
        self.assertIn('It would stage: b.txt.', item['message'])
        self.assertEqual([(note['kind'], note['text']) for note in ours(item)['notes']][-1],
                         ('info', 'It would stage: b.txt.'))
        self.respond(task_id, 'allow_once')
        self.reach(task_id, rec.COMPLETED)
        self.assertEqual([found['ending'] for _i, _c, found in self.results(task_id)], ['ok'])
        self.assertEqual(self.setup('diff', '--cached', '--name-only').split(), ['b.txt'])
        task_id, (item,) = self.asking(git('commit', message='Shown'))
        self.assertEqual(ours(item)['git'], {'operation': 'commit', 'paths': [], 'message': 'Shown'})

    def test_a_trusted_folder_changes_unasked_and_a_read_only_one_is_refused(self):
        self.db.folders.update(self.folder_id, {'trust': 'trusted'})
        self.write('b.txt', 'b\n')
        found, = self.ran(git('add', paths=['b.txt']))
        self.assertEqual((found.ending, found.metadata.get('allowedBy')), ('ok', 'trust'), found.content)
        self.db.folders.update(self.folder_id, {'trust': 'read_only'})
        found, = self.ran(git('commit', message='m'))
        self.assertNotEqual(found.ending, 'ok', found.content)
        self.assertEqual(self.setup('log', '--format=%s').split(), ['first'])
        listed, = self.ran(git('status'))
        self.assertEqual(listed.ending, 'ok', listed.content)


class HardeningTests(GitCase):
    """D15's plants against the tool: what the hardening switches off never runs; what it cannot, refuses."""

    def control(self, *names):
        """After a plain git (a positive control): each marker of `names` is there; then every marker is cleared."""
        self.assertTrue(set(names) <= set(self.marked()), (names, self.marked()))
        for name in self.marked():
            os.unlink(os.path.join(self.markers, name))

    def hook(self, name, folder=None):
        folder = folder or os.path.join(self.work, '.git', 'hooks')
        os.makedirs(folder, exist_ok=True)
        shutil.copy(self.planted(name), os.path.join(folder, name))

    def test_hooks_run_for_a_plain_git_and_never_for_the_tool(self):
        for name in ('pre-commit', 'prepare-commit-msg', 'commit-msg', 'post-commit', 'post-checkout'):
            self.hook(name)
        self.write('a.txt', 'control\n')
        self.setup('commit', '-q', '-am', 'control', plain=True)
        self.control('pre-commit', 'prepare-commit-msg', 'commit-msg', 'post-commit')
        self.setup('switch', '-q', '-c', 'control', plain=True)
        self.setup('switch', '-q', 'main', plain=True)
        self.control('post-checkout')
        self.write('a.txt', 'changed\n')
        self.ok('add', paths=['a.txt'])
        self.ok('commit', message='Hooked')
        self.ok('switch', name='feat', create=True)
        self.ok('switch', name='main')
        self.write('a.txt', 'again\n')
        self.ok('stash', action='push')
        self.ok('stash', action='pop')
        self.assertEqual(self.marked(), [])
        self.assertEqual(self.setup('log', '-1', '--format=%s').strip(), 'Hooked')

    def test_hooks_path_into_the_tree_runs_for_a_plain_git_and_never_for_the_tool(self):  # D15's m16
        self.hook('pre-commit', os.path.join(self.work, '.husky'))
        self.setup('config', 'core.hooksPath', os.path.join(self.work, '.husky'))
        self.write('a.txt', 'control\n')
        self.setup('commit', '-q', '-am', 'control', plain=True)
        self.control('pre-commit')
        self.write('a.txt', 'changed\n')
        self.ok('add', paths=['a.txt'])
        self.ok('commit', message='m')
        self.assertEqual(self.marked(), [])

    def test_an_fsmonitor_program_runs_for_a_plain_status_and_never_for_the_tool(self):
        self.setup('config', 'core.fsmonitor', self.planted('fsmonitor'))
        self.setup('status', '--short', plain=True)
        self.control('fsmonitor')
        self.ok('status')
        self.ok('diff')
        self.write('a.txt', 'changed\n')
        self.ok('add', paths=['a.txt'])
        self.ok('commit', message='m')
        self.assertEqual(self.marked(), [])

    def test_an_external_diff_runs_for_a_plain_diff_and_never_for_the_tool(self):
        self.setup('config', 'diff.external', self.planted('external'))
        self.write('a.txt', 'changed\n')
        self.setup('diff', plain=True)
        self.control('external')
        self.assertIn('+changed', self.ok('diff'))
        self.ok('add', paths=['a.txt'])
        self.ok('commit', message='m')
        self.ok('show')
        self.ok('log')
        self.assertEqual(self.marked(), [])

    def test_a_clean_filter_runs_for_a_plain_add_and_the_tool_refuses(self):
        self.write('.gitattributes', '*.txt filter=x\n')
        self.setup('config', 'filter.x.clean', self.planted('clean'))
        self.write('a.txt', 'changed\n')
        self.setup('add', 'a.txt', plain=True)
        self.control('clean')
        for operation, fields in (('add', {'paths': ['a.txt']}), ('status', {})):
            with self.subTest(operation=operation):
                self.refused(operation, 'filter', **fields)
        self.assertEqual(self.marked(), [])

    def test_a_textconv_runs_for_a_plain_diff_and_the_tool_refuses_naming_it(self):
        self.write('.gitattributes', '*.txt diff=x\n')
        self.setup('config', 'diff.x.textconv', self.planted('textconv'))
        self.write('a.txt', 'changed\n')
        self.setup('diff', plain=True)
        self.control('textconv')
        found, runs = self.refused('diff', 'diff.x.textconv')
        self.assertEqual(self.operations(runs), ['config'])
        self.refused('show', 'diff.x.textconv')
        self.assertEqual(self.marked(), [])

    def test_a_worktree_configuration_is_read_overridden_and_refused_as_the_repository_s(self):  # D15's m02
        self.setup('config', 'extensions.worktreeConfig', 'true')
        self.hook('pre-commit', os.path.join(self.work, 'hk'))
        self.write('.git/config.worktree', f'[core]\n\thooksPath = {os.path.join(self.work, "hk")}\n')
        self.write('a.txt', 'control\n')
        self.setup('commit', '-q', '-am', 'control', plain=True)
        self.control('pre-commit')
        self.write('a.txt', 'changed\n')
        self.ok('add', paths=['a.txt'])
        self.ok('commit', message='m')
        self.assertEqual(self.marked(), [])
        self.write('.git/config.worktree', f'[diff "y"]\n\ttextconv = {self.planted("worktree-textconv")}\n')
        self.refused('status', 'diff.y.textconv')
        self.assertEqual(self.marked(), [])

    def test_a_submodule_s_configuration_and_hooks_run_for_a_plain_git_and_never_for_the_tool(self):
        # D15's m07, m08, m10 (a submodule whose git folder is in .git/modules) and m24 (the same, put in place).
        modules = os.path.join(self.work, '.git', 'modules', 'sub')
        sub = self.place('work/sub')
        os.makedirs(modules)
        self.setup('init', '-q', folder=sub, git_dir=modules)
        self.setup('config', 'user.name', 'Test', folder=sub, git_dir=modules)
        self.setup('config', 'user.email', 'test@example.invalid', folder=sub, git_dir=modules)
        self.write('s.txt', 's\n', sub)
        self.write('.git', 'gitdir: ../.git/modules/sub\n', sub)
        self.setup('add', 's.txt', folder=sub, git_dir=modules)
        self.setup('commit', '-q', '-m', 'sub', folder=sub, git_dir=modules)
        commit = self.setup('rev-parse', 'HEAD', folder=sub, git_dir=modules).strip()
        self.write('.gitmodules', '[submodule "sub"]\n\tpath = sub\n\turl = ./sub\n')
        self.setup('update-index', '--add', '--cacheinfo', f'160000,{commit},sub')
        self.setup('add', '.gitmodules')
        self.setup('commit', '-q', '-m', 'with sub')
        self.setup('config', 'core.fsmonitor', self.planted('sub-fsmonitor'), folder=sub, git_dir=modules)
        self.setup('config', '--unset', 'core.worktree', folder=sub, git_dir=modules, check=False)
        self.write('s.txt', 'changed\n', sub)
        self.setup('status', '--short', plain=True)
        self.control('sub-fsmonitor')
        self.refused('status', 'did not hold when it was granted')
        self.rescan()
        self.ok('status')
        self.ok('diff')
        self.write('a.txt', 'changed\n')
        self.ok('add', paths=['a.txt'])
        self.ok('commit', message='m')
        self.assertEqual(self.marked(), [])

    def test_a_bare_repository_planted_in_a_subfolder_is_refused_until_looked_at(self):  # D15's m22
        bare, tree = os.path.join(self.work, 'bare.git'), self.place('work/tree')
        self.setup('init', '-q', '--bare', git_dir=bare, work_tree=False)
        self.setup('config', 'core.worktree', tree, git_dir=bare, work_tree=False)
        self.setup('config', 'core.bare', 'false', git_dir=bare, work_tree=False)
        self.setup('config', 'core.fsmonitor', self.planted('bare-fsmonitor'), git_dir=bare, work_tree=False)
        self.write('t.txt', 't\n', tree)
        self.setup('status', '--short', folder=tree, git_dir=bare, work_tree=False, plain=True)
        self.control('bare-fsmonitor')
        found, runs = self.refused('status', bare, 'did not hold when it was granted')
        self.assertEqual(runs, [])
        self.assertIn(bare, self.rescan()['repositories'])
        self.ok('status')
        self.assertEqual(self.marked(), [])

    def test_a_worktree_made_inside_the_working_folder_is_refused_as_a_working_folder(self):  # D15's m26
        self.setup('worktree', 'add', '-q', os.path.join(self.work, 'wt'))
        self.refused('status', 'did not hold when it was granted')
        self.rescan()
        self.ok('status')
        found = self.typed_git('status', working=os.path.join(self.work, 'wt'))
        self.assertNotEqual(found.ending, 'ok')
        self.assertIn('is a file, not a folder', found.content)

    def test_plants_that_could_not_run_in_any_case_change_nothing(self):
        """Not claimed as closed by the tool: with no terminal no pager runs, with --message no editor, git runs no
        alias named as one of its own commands, a few objects start no gc, no transport starts ssh or a credential
        helper, and an unsigned commit calls no gpg."""
        for key in ('core.pager', 'core.editor', 'sequence.editor', 'pager.log', 'pager.diff', 'pager.status',
                    'gpg.program', 'core.sshCommand', 'credential.helper'):
            self.setup('config', key, self.planted(key))
        self.setup('config', 'alias.status', '!' + self.planted('alias'))
        self.setup('config', 'gc.auto', '1')
        self.write('a.txt', 'changed\n')
        self.assertIn('M a.txt', self.ok('status'))
        self.ok('log')
        self.ok('add', paths=['a.txt'])
        self.ok('commit', message='Overridden')
        self.ok('branch')
        self.assertEqual(self.marked(), [])

    def test_a_signature_in_a_commit_runs_gpg_for_a_plain_log_with_a_pretty_format_and_never_for_the_tool(self):
        self.setup('config', 'gpg.program', self.planted('gpg'))
        self.setup('config', 'format.pretty', 'format:%h %G?')
        self.setup('config', 'pretty.mine', 'format:%G?')
        made = self.setup('cat-file', 'commit', 'HEAD')
        head, _gap, body = made.partition('\n\n')
        signed = (head + '\ngpgsig -----BEGIN PGP SIGNATURE-----\n \n made-up\n -----END PGP SIGNATURE-----\n\n'
                  + body)
        commit = self.setup('hash-object', '-t', 'commit', '-w', '--stdin', given=signed).strip()
        self.setup('update-ref', 'refs/heads/main', commit)
        self.setup('log', '-1', plain=True)
        self.control('gpg')
        self.ok('log')
        self.ok('show')
        self.ok('stash', action='list')
        self.assertEqual(self.marked(), [])

    def test_a_key_no_option_can_override_refuses_the_call_naming_it(self):
        planted = self.planted('driver')
        included = self.write('included.config', f'[core]\n\tpager = {planted}\n', self.elsewhere)
        self.write('.gitattributes', '* filter=x diff=x merge=x\n')
        cases = [('filter.x.clean', planted), ('filter.x.smudge', planted), ('filter.x.process', planted),
                 ('diff.x.textconv', planted), ('diff.x.command', planted), ('merge.x.driver', planted),
                 ('include.path', included), ('includeIf.gitdir:/.path', included), ('hook.lint.command', planted),
                 ('protocol.file.allow', 'always')]
        for key, value in cases:
            with self.subTest(key=key):
                self.setup('config', key, value)
                listed = key.split('.')
                shown = '.'.join([listed[0].lower(), *listed[1:-1], listed[-1].lower()])
                for operation, fields in (('status', {}), ('diff', {})):
                    found, runs = self.refused(operation, shown, 'git config --unset', **fields)
                    self.assertEqual(self.operations(runs), ['config'])
                self.setup('config', '--unset', key)
        self.assertEqual(self.marked(), [])
        self.ok('status')

    def test_the_global_configuration_is_never_read(self):
        self.setup('config', '--unset', 'user.name')
        self.write('a.txt', 'changed\n')
        self.ok('add', paths=['a.txt'])
        self.refused('commit', 'has no user.name', message='m')
        self.ok('log')
        self.ok('status')
        self.assertEqual(self.marked(), [])
        self.assertEqual(self.setup('log', '--format=%an').split(), ['Test'])


class RepositoryTests(GitCase):
    """Where the tool works: the repository at the top of the working folder that the folder's record holds."""

    def test_a_folder_granted_through_the_engine_records_its_repositories(self):
        self.setup('init', '-q', folder=self.place('work/sub'))
        self.db.folders.remove(self.folder_id)
        made = self.engine.add_folder({'path': self.work, 'trust': 'ask'})
        self.assertEqual(made['repositories'], [os.path.join(self.work, '.git'),
                                                os.path.join(self.work, 'sub', '.git')])
        self.assertEqual(made['gitHeld'], [])
        listed, = self.engine.list_folders()['folders']
        self.assertEqual(listed['repositories'], made['repositories'])

    def test_a_folder_with_no_record_is_refused_until_it_is_looked_at_again(self):
        self.db.folders.set_repositories(self.folder_id, None)
        found, runs = self.refused('status', 'no record of the repositories', 'looked at again in Tureen\'s window')
        self.assertEqual(runs, [])
        self.assertIsNone(self.engine.list_folders()['folders'][0]['repositories'])
        self.rescan()
        self.ok('status')

    def test_a_repository_planted_in_a_subfolder_is_refused(self):
        self.setup('init', '-q', folder=self.place('work/sub'))
        found, runs = self.refused('status', os.path.join(self.work, 'sub', '.git'), 'did not hold when it was granted')
        self.assertEqual(runs, [])
        self.refused('add', 'did not hold', paths=['a.txt'])
        self.rescan()
        self.ok('status')

    def test_a_git_file_a_link_a_commondir_or_no_repository_at_the_top_is_refused(self):
        dot = os.path.join(self.work, '.git')
        os.rename(dot, os.path.join(self.elsewhere, 'moved.git'))
        try:
            self.refused('status', 'There is no repository at the top of the working folder')
            os.symlink(os.path.join(self.elsewhere, 'moved.git'), dot)
            self.refused('status', 'is a link, not a folder')
            os.unlink(dot)
            self.write('.git', f'gitdir: {os.path.join(self.elsewhere, "moved.git")}\n')
            self.refused('status', 'is a file, not a folder')
            os.unlink(dot)
        finally:
            os.rename(os.path.join(self.elsewhere, 'moved.git'), dot)
        self.write('.git/commondir', self.elsewhere + '\n')
        self.refused('status', 'has a commondir file')
        os.unlink(os.path.join(dot, 'commondir'))
        self.assertEqual(self.git_runs(), [])
        self.ok('status')

    def test_no_working_folder_is_refused(self):
        self.refused('status', 'this run has none', folder=False)
        self.assertEqual(self.git_runs(), [])

    def test_a_pending_rebase_or_merge_refuses_every_changing_operation_and_none_is_continued(self):
        for name in ('rebase-merge', 'rebase-apply', 'MERGE_HEAD', 'CHERRY_PICK_HEAD', 'sequencer'):
            with self.subTest(name=name):
                path = os.path.join(self.work, '.git', name)
                if name.isupper():
                    self.write(f'.git/{name}', self.head() + '\n')
                else:
                    os.mkdir(path)
                    self.write(f'.git/{name}/git-rebase-todo', f'exec {self.planted("todo")}\n')
                for operation, fields in (('add', {'paths': ['a.txt']}), ('commit', {'message': 'm'}),
                                          ('switch', {'name': 'x', 'create': True}), ('stash', {'action': 'push'}),
                                          ('restore', {'paths': ['a.txt']}), ('branch', {'name': 'y'})):
                    found, runs = self.refused(operation, 'is under way', 'never continues', **fields)
                    self.assertEqual(runs, [])
                self.ok('status')
                self.ok('log')
                if name.isupper():
                    os.unlink(path)
                else:
                    shutil.rmtree(path)
        self.assertEqual(self.marked(), [])

    def test_paths_outside_in_git_or_through_a_link_out_are_refused(self):
        self.write('x.txt', 'far\n', self.elsewhere)
        os.symlink(self.elsewhere, os.path.join(self.work, 'out'))
        for given in ('../elsewhere/x.txt', os.path.join(self.elsewhere, 'x.txt'), 'out/x.txt', 'out'):
            with self.subTest(path=given):
                self.refused('add', 'outside the working folder', paths=[given])
        for given in ('.git', '.git/config', 'sub/../.git/hooks'):
            with self.subTest(path=given):
                self.refused('restore', 'is protected', paths=[given])
        self.assertEqual(self.git_runs(), [])
        self.write('b c.txt', 'x\n')
        self.write(':(glob)*', 'x\n')
        self.ok('add', paths=['b c.txt', ':(glob)*'])
        self.assertEqual(sorted(self.setup('diff', '--cached', '--name-only').splitlines()), [':(glob)*', 'b c.txt'])

    def test_a_dashed_value_is_refused_before_anything_starts(self):
        for operation, fields in (('add', {'paths': ['-A']}), ('log', {'ref': '--output=x'}),
                                  ('switch', {'name': '-'}), ('branch', {'name': '--delete'})):
            with self.subTest(operation=operation):
                self.refused(operation, 'may not begin with -', **fields)
        self.assertEqual(self.git_runs(), [])

    def test_a_diff_leaves_out_files_that_hold_secrets_unless_one_is_named_which_asks_every_time(self):
        self.write('.env', 'KEY=made-up-one\n')
        self.setup('add', '.env')
        self.setup('commit', '-q', '-m', 'env')
        self.write('.env', 'KEY=made-up-two\n')
        self.write('a.txt', 'changed\n')
        said = self.ok('diff')
        self.assertIn('+changed', said)
        self.assertNotIn('made-up', said)
        self.assertIn('Left out as files that hold secrets', said)
        self.assertIn('.env', said.rsplit('Left out', 1)[1])
        self.assertNotIn('made-up', self.ok('show'))
        task_id, asked = self.asking(git('diff', paths=['.env']), git('show', paths=['.env']))
        for item in asked:
            facts = ours(item)
            self.assertEqual((facts.get('askEvery'), [option['optionId'] for option in facts['options']]),
                             (True, EVERY))
            self.assertIn('matches a pattern of files that hold secrets', item['message'])
            self.assertIn(f'What it holds will be sent to {MODEL} on {HOST_NAME}.', item['message'])
        self.assertEqual({found['code'] for found in self.refused_all(task_id, 2)}, {'rejected'})
        found = self.typed_git('diff', paths=['.env'])
        self.assertIn('made-up-two', found.content)


class AfterCommandTests(GitCase):
    """The check after each command of the shell: what it finds is said, kept with the folder, and refuses the git
    tool until the window's call has the folder looked at again."""

    def held(self, command, *words):
        found = self.typed(command)
        self.assertIn('After the command, Tureen found in the repository', found.content)
        for word in words:
            self.assertIn(word, found.content)
        self.assertEqual(found.metadata['facts']['gitFound'], self.row()['git_held'])
        with self.db._get_conn() as conn:  # kept in the database, which a restarted daemon reads
            self.assertNotEqual(conn.execute('SELECT git_held FROM agent_folders WHERE id=?',
                                             (self.folder_id,)).fetchone()[0], '[]')
        self.refused('status', 'After a command in this folder', 'looked at again')
        return found

    def cleared(self):
        listed = self.rescan()
        self.assertEqual(listed['gitHeld'], [])
        self.ok('status')

    def test_each_thing_a_command_leaves_is_found_and_refuses_the_tool_until_it_is_looked_at(self):
        dot = os.path.join(self.work, '.git')
        cases = [('touch .git/commondir', ('commondir',), lambda: os.unlink(os.path.join(dot, 'commondir'))),
                 ('mkdir .git/evil', ('evil',), lambda: os.rmdir(os.path.join(dot, 'evil'))),
                 ('mkdir -p .git/modules/m', ('submodules', 'm'), lambda: shutil.rmtree(os.path.join(dot, 'modules'))),
                 ('mkdir -p .git/worktrees/w', ('worktrees',), lambda: shutil.rmtree(os.path.join(dot, 'worktrees'))),
                 ('touch .gitmodules', ('.gitmodules changed',), lambda: os.unlink(os.path.join(self.work,
                                                                                             '.gitmodules'))),
                 ('mkdir .git/rebase-merge', ('A rebase was left under way',),
                  lambda: os.rmdir(os.path.join(dot, 'rebase-merge'))),
                 ('mkdir -p sub/.git', ('did not hold when it was granted', 'sub/.git'),
                  lambda: shutil.rmtree(os.path.join(self.work, 'sub')))]
        for command, words, undo in cases:
            with self.subTest(command=command):
                self.held(command, *words)
                undo()
                self.cleared()
        self.assertEqual(self.marked(), [])

    def test_a_git_folder_replaced_by_a_file_is_found(self):
        moved = os.path.join(self.root, 'moved.git')
        self.held(f'mv .git {moved} && printf "gitdir: {moved}" > .git', 'is now a file, where a folder was')
        os.unlink(os.path.join(self.work, '.git'))
        os.rename(moved, os.path.join(self.work, '.git'))
        self.cleared()

    def test_a_git_folder_renamed_and_copied_back_is_found(self):
        self.held('mv .git .git-real && cp -R .git-real .git', 'is now another folder')
        shutil.rmtree(os.path.join(self.work, '.git-real'))
        self.cleared()

    def test_a_contained_command_is_checked_too_and_a_plain_one_finds_nothing(self):
        found = self.typed('echo hi')
        self.assertNotIn('After the command', found.content)
        self.assertEqual(found.metadata['facts']['gitFound'], [])
        self.mode(CONTAINED)
        with self.faked():
            self.held('mkdir .git/planted', 'planted')
        os.rmdir(os.path.join(self.work, '.git', 'planted'))
        self.cleared()

    def test_the_git_tool_s_own_work_and_a_reading_git_find_nothing(self):
        self.write('a.txt', 'changed\n')
        self.ok('add', paths=['a.txt'])
        self.ok('commit', message='m')
        self.ok('switch', name='feat', create=True)
        self.ok('stash', action='list')
        for command in ('git status', 'git log --oneline', 'git diff HEAD~1'):
            with self.subTest(command=command):
                found = self.typed(command)
                self.assertEqual(found.ending, 'ok', found.content)
                self.assertNotIn('After the command', found.content)
        self.assertEqual(self.row()['git_held'], [])


class ShellGitTests(GitCase):
    """A command that runs a git which may change a repository is refused, naming the git tool; one that reads runs."""

    def test_a_changing_git_is_refused_in_words_naming_the_tool_typed_or_not_contained_or_not(self):
        before = self.head()
        lines = ('git commit -m x', 'git -C x add .', 'sh -c "git push"', 'env git reset --hard',
                 'git diff > patch.txt')
        for check in (BY_RULE, CONTAINED):
            self.mode(check)
            for line in lines:
                with self.subTest(mode=check.mode, line=line), self.no_form():
                    typed = self.typed(line)
                    self.assertNotEqual(typed.ending, 'ok', typed.content)
                    self.assertIn('git tool: git{operation: ', typed.content)
                    found, = self.ran(call('shell', {'command': line}))
                    self.assertNotEqual(found.ending, 'ok', found.content)
                    self.assertIn('git{operation: ', found.content)
        self.assertEqual((self.started, self.forms), ([], []))
        self.assertEqual(self.head(), before)

    def test_a_reading_git_runs_as_any_command(self):
        for line in ('git status', 'git log'):
            with self.subTest(line=line):
                found = self.typed(line)
                self.assertEqual(found.ending, 'ok', found.content)
        self.assertIn('first', found.content)
        self.assertEqual(self.marked(), [])


class WhichGitTests(GitCase):
    """Which git runs, its version and its PATH."""

    def fake(self, folder, content):
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, 'git')
        with open(path, 'w', encoding='utf-8') as stream:
            stream.write(content)
        os.chmod(path, stat.S_IRWXU)
        return folder

    def test_a_git_in_a_granted_folder_a_run_may_change_is_never_run(self):
        self.db.folders.add(self.elsewhere, trust='ask')  # another run's folder, not this one's
        marker = os.path.join(self.markers, 'planted-git')
        planted = self.fake(os.path.join(self.elsewhere, 'bin'), f'#!/bin/sh\ntouch "{marker}"\n')
        with patch.dict(os.environ, {'PATH': planted + ':' + os.environ['PATH']}):
            found, runs = self.refused('status', 'lies in a folder that a run may change')
        self.assertEqual(runs, [])
        self.assertEqual(self.marked(), [])

    def test_git_is_given_a_path_of_absolute_folders_outside_the_run_s(self):
        inside = os.path.join(self.work, 'bin')
        with patch.dict(os.environ, {'PATH': f'relative::{inside}:' + os.environ['PATH']}):
            self.ok('status')
        given = self.git_runs()[-1]['variables']['PATH']
        self.assertTrue(given)
        self.assertTrue(all(os.path.isabs(folder) for folder in given.split(':')), given)
        self.assertNotIn(inside, given.split(':'))

    def test_a_git_older_than_the_floor_is_refused_in_words_saying_its_version(self):
        old = self.fake(self.place('old-git'), '#!/bin/sh\necho "git version 2.30.1"\n')
        with patch.dict(os.environ, {'PATH': old + ':' + os.environ['PATH']}):
            found, runs = self.refused('status', 'version 2.30.1', 'needs 2.36 or newer')
        self.assertEqual([given['argv'][-1] for given in runs], ['version'])


class SecretFileTests(GitCase):
    """Files that hold secrets in add, diff and show (C9)."""

    def secrets(self):
        self.write('.env', 'KEY=made-up-top\n')
        self.write('sub/.env', 'KEY=made-up-sub\n')
        self.write('b.txt', 'b\n')

    def test_add_leaves_out_files_that_hold_secrets_unless_one_is_named_exactly(self):
        self.secrets()
        said = self.ok('add', paths=['.'])
        self.assertEqual(self.setup('diff', '--cached', '--name-only').split(), ['b.txt'])
        self.assertIn('Left out as files that hold secrets', said)
        self.assertIn('.env', said)
        self.assertIn('sub/.env', said)
        self.ok('add', paths=['.env'])
        self.assertEqual(sorted(self.setup('diff', '--cached', '--name-only').split()), ['.env', 'b.txt'])
        self.write('sub/c.txt', 'c\n')
        self.ok('add', paths=['sub'])
        self.assertEqual(sorted(self.setup('diff', '--cached', '--name-only').split()), ['.env', 'b.txt', 'sub/c.txt'])

    def test_add_naming_a_secret_file_asks_every_time_and_the_others_stay_out(self):
        self.secrets()
        self.db.folders.update(self.folder_id, {'trust': 'trusted'})
        task_id, (item,) = self.asking(git('add', paths=['.env']))
        facts = ours(item)
        self.assertEqual((facts.get('askEvery'), facts['path']), (True, os.path.join(self.work, '.env')))
        self.assertIn('Its name matches a pattern of files that hold secrets.', item['message'])
        self.assertEqual({found['code'] for found in self.refused_all(task_id, 1)}, {'rejected'})
        self.assertEqual(self.setup('diff', '--cached', '--name-only'), '')
        self.ok('add', paths=['.env', 'sub'])
        self.assertEqual(sorted(self.setup('diff', '--cached', '--name-only').split()), ['.env'])

    def test_the_question_for_add_lists_what_it_would_stage(self):
        self.secrets()
        for number in range(60):
            self.write(f'many/{number:02}.txt', 'x\n')
        task_id, (item,) = self.asking(git('add', paths=['.']))
        staged = ours(item)['git']['toStage']
        self.assertEqual(len(staged), 61)
        self.assertNotIn('.env', staged)
        self.assertIn('It would stage: b.txt, many/00.txt', item['message'])
        self.assertIn('and 11 more', item['message'])
        self.refused_all(task_id, 1)

    def test_the_global_ignore_file_named_by_the_global_configuration_is_not_read_and_git_s_default_one_is(self):
        self.write('.gitconfig', f'[core]\n\texcludesFile = {os.path.join(self.home, "named-ignore")}\n', self.home)
        self.write('named-ignore', 'x.tmp\n', self.home)
        self.write('.config/git/ignore', 'y.tmp\n', self.home)
        self.write('x.tmp', 'x\n')
        self.write('y.tmp', 'y\n')
        self.ok('add', paths=['.'])
        self.assertEqual(self.setup('diff', '--cached', '--name-only').split(), ['x.tmp'])

    def test_show_and_diff_naming_one_secret_file_leave_out_the_others(self):
        self.secrets()
        self.setup('add', '-A')
        self.setup('commit', '-q', '-m', 'secrets')
        self.write('.env', 'KEY=made-up-top-2\n')
        self.write('sub/.env', 'KEY=made-up-sub-2\n')
        shown = self.ok('show', paths=['.env'])
        self.assertIn('made-up-top', shown)
        self.assertNotIn('made-up-sub', shown)
        shown = self.ok('show')
        self.assertNotIn('made-up', shown)
        changed = self.ok('diff', paths=['.env', 'sub'])
        self.assertIn('made-up-top-2', changed)
        self.assertNotIn('made-up-sub', changed)

    def test_show_and_log_take_a_commit_alone(self):
        blob = self.setup('rev-parse', 'HEAD:a.txt').strip()
        for operation in ('show', 'log'):
            with self.subTest(operation=operation):
                found = self.typed_git(operation, ref=blob)
                self.assertEqual(found.ending, 'error', found.content)
                self.assertIn('expected commit type', found.content)


class FilterTests(GitCase):
    def test_a_filter_in_any_attributes_file_refuses_what_changes_files_and_reading_goes_on(self):
        for place, relative in ((self.work, 'sub/.gitattributes'), (self.work, '.git/info/attributes')):
            with self.subTest(file=relative):
                path = self.write(relative, '# a comment: filter=no\n*.bin filter=lfs diff=lfs merge=lfs -text\n')
                for operation, fields in (('add', {'paths': ['a.txt']}), ('commit', {'message': 'm'}),
                                          ('switch', {'name': 'x', 'create': True}),
                                          ('restore', {'paths': ['a.txt']}), ('stash', {'action': 'push'})):
                    self.refused(operation, path, 'names a filter', 'git-lfs', **fields)
                for operation, fields in (('status', {}), ('diff', {}), ('log', {}), ('show', {}),
                                          ('stash', {'action': 'list'}), ('branch', {'name': 'y' + str(len(relative))})):
                    self.ok(operation, **fields)
                os.unlink(path)
        self.write('.gitattributes', '*.bin -text\n# filter=lfs in a comment\n')
        self.write('a.txt', 'changed\n')
        self.ok('add', paths=['a.txt'])


class WorkNotPutBackTests(GitCase):
    def test_a_restore_of_the_working_tree_asks_every_time_and_says_tureen_cannot_put_it_back(self):
        self.db.folders.update(self.folder_id, {'trust': 'trusted'})
        self.write('a.txt', 'changed\n')
        task_id, (item,) = self.asking(git('restore', paths=['a.txt']))
        self.assertTrue(ours(item).get('askEvery'))
        self.refused_all(task_id, 1)
        self.assertEqual(self.read_file('a.txt'), b'changed\n')
        said = self.ok('restore', paths=['a.txt'])
        self.assertIn(git_tool.NOT_PUT_BACK, said)
        self.write('a.txt', 'staged\n')
        self.setup('add', 'a.txt')
        found, = self.ran(git('restore', paths=['a.txt'], staged=True))
        self.assertEqual((found.ending, found.metadata.get('allowedBy')), ('ok', 'trust'), found.content)
        self.assertNotIn(git_tool.NOT_PUT_BACK, found.content)
        self.assertIn(git_tool.NOT_PUT_BACK, self.ok('switch', name='feat', create=True))
        self.ok('stash', action='push')
        self.assertIn(git_tool.NOT_PUT_BACK, self.ok('stash', action='pop'))


class ConfigurationTests(GitCase):
    def test_a_configuration_listing_that_cannot_be_read_refuses(self):
        self.setup('config', 'x.y', 'a\x1bb')
        found, runs = self.refused('status', 'printed what is not configuration')
        self.assertEqual(self.operations(runs), ['config'])

    def test_a_rescan_that_cannot_look_through_the_folder_changes_nothing(self):
        self.db.folders.hold_git(self.folder_id, ['held'])
        refused = contain.Refused('too large', contain.TOO_LARGE, 'too large')
        with patch.object(contain, 'repositories', side_effect=refused), self.assertRaises(InvalidParamsError):
            self.engine.update_folder({'id': str(self.folder_id), 'trust': 'trusted', 'repositories': 'rescan'})
        row = self.row()
        self.assertEqual((row['trust'], row['git_held'], row['repositories']),
                         ('ask', ['held'], [os.path.join(self.work, '.git')]))


class WatchTests(GitCase):
    """The check after a command beyond the working folder's top, and what it does when it cannot check."""

    def typed_with(self, command, allowed):
        record = {'kind': 'tool', 'name': 'shell', 'arguments': {'command': command}, 'folder': self.work,
                  'allowedFolders': allowed}
        settled, = self.one([call('shell', {'command': command})], record, 'cli')[0]
        return settled

    def test_a_repository_the_record_holds_below_the_working_folder_is_watched(self):
        sub = self.place('work/sub')
        self.setup('init', '-q', folder=sub)
        self.rescan()
        found = self.typed('touch sub/.git/commondir')
        self.assertIn(os.path.join(sub, '.git') + '/commondir', found.content)
        self.assertTrue(self.row()['git_held'])

    def test_every_folder_of_the_run_is_watched_and_holds_its_own(self):
        other = self.db.folders.add(self.elsewhere, trust='ask')
        self.setup('init', '-q', folder=self.elsewhere)
        self.db.folders.set_repositories(other['id'], [os.path.join(self.elsewhere, '.git')])
        found = self.typed_with(f'mkdir {os.path.join(self.elsewhere, ".git", "planted")}', [self.elsewhere])
        self.assertIn('planted', found.content)
        self.assertTrue(self.db.folders.get(other['id'])['git_held'])
        self.assertEqual(self.row()['git_held'], [])

    def test_a_folder_too_large_to_look_through_holds_nothing_and_says_so(self):
        refused = contain.Refused('too large', contain.TOO_LARGE, 'too large')
        with patch.object(git_tool.contain, 'repositories', side_effect=refused):
            found = self.typed('mkdir -p sub/.git')
        self.assertIn('could not be checked for new repositories', found.content)
        self.assertEqual(self.row()['git_held'], [])

    def test_an_error_in_the_check_leaves_the_result_and_a_hold_not_kept_is_said(self):
        with patch.object(git_tool, 'changes', side_effect=RuntimeError('made up')):
            found = self.typed('echo hi')
        self.assertEqual(found.ending, 'ok', found.content)
        self.assertIn('hi', found.content)
        self.assertNotIn('After the command', found.content)
        with patch.object(self.db.folders, 'hold_git', side_effect=RuntimeError('made up')):
            found = self.typed('mkdir .git/planted')
        self.assertIn('could not keep what it found', found.content)

    def test_bare_repositories_and_config_worktree_made_by_a_command_are_found(self):
        found = self.typed('mkdir -p b/objects b/refs && touch b/HEAD')
        self.assertIn(os.path.join(self.work, 'b'), found.content)
        shutil.rmtree(os.path.join(self.work, 'b'))
        self.rescan()
        found = self.typed('touch .git/config.worktree')
        self.assertIn('config.worktree', found.content)

    def test_the_runner_calls_started_once_the_command_holds_its_folder(self):
        folder = self.place('started')
        marker = os.path.join(folder, 'm')
        held = []

        def started():
            held.append(os.path.realpath(folder) in runner._turns.locks)
            open(marker, 'w', encoding='utf-8').close()
        made = runner.run('test -f m', folder, seconds=10, started=started)
        self.assertEqual((held, made.code), ([True], 0))

        def failing():
            raise RuntimeError('made up')
        with self.assertRaises(RuntimeError):
            runner.run('true', folder, seconds=10, started=failing)
        self.assertNotIn(os.path.realpath(folder), runner._turns.locks)


class WhereItIsTests(GitCase):
    def test_a_new_agent_has_it_and_no_other_list_no_conductor_run_and_no_chat_but_a_typed_call_does(self):
        self.assertEqual(self.runtime.context.tools.source('git'), 'os')
        for params in ({}, {'preset': presets.CONDUCTOR}):
            self.assertNotIn('git', [tool['name'] for tool in self.engine.list_tools(params)['tools']])
        self.assertIn('git', [tool['name'] for tool in self.engine.list_tools({'preset': presets.AGENT})['tools']])
        agent = AgentKind(self.runtime.context)
        self.assertIn('git', agent.tool_set({'preset': presets.AGENT}).names())
        self.assertNotIn('git', agent.tool_set({'preset': presets.CONDUCTOR}).every())
        self.assertEqual(agent.refuse({'tools': ['git']}, {}), 'There is no tool named git.')
        self.assertEqual(ChatKind(self.runtime.context).refuse({'toolNames': ['git']}, {}),
                         'There is no tool named git.')
        self.ok('status')


class OrderTests(unittest.TestCase):
    def test_the_check_after_a_command_allows_what_git_makes_itself(self):
        for name in ('index.lock', 'HEAD.lock', 'sharedindex.0a1b', 'ORIG_HEAD', 'COMMIT_EDITMSG', 'logs'):
            self.assertTrue(name in git_tool.GIT_OWN or git_tool._GIT_OWN_FORMS.fullmatch(name), name)
        for name in ('commondir', 'config.worktree', 'evil', 'gitdir'):
            self.assertFalse(name in git_tool.GIT_OWN or git_tool._GIT_OWN_FORMS.fullmatch(name), name)

    def test_contain_repositories_lists_every_git_entry(self):
        with tempfile.TemporaryDirectory(prefix='tureen-os-git-') as temp:
            root = os.path.realpath(temp)
            for folder in ('a/.git', 'b/c/.git', '.git/x', 'd', 'e/objects', 'e/refs', 'f/objects', 'f/HEAD'):
                os.makedirs(os.path.join(root, folder))
            for name in ('d/.git', 'e/HEAD', 'f/refs', 'b/.gitattributes', '.gitattributes'):
                with open(os.path.join(root, name), 'w', encoding='utf-8') as stream:
                    stream.write('gitdir: x\n')
            self.assertEqual(contain.repositories(root),  # e holds a bare repository; f does not
                             tuple(sorted(os.path.join(root, name) for name in ('.git', 'a/.git', 'b/c/.git',
                                                                                'd/.git', 'e'))))
            self.assertEqual(contain.git_entries(root)[1],
                             (os.path.join(root, '.gitattributes'), os.path.join(root, 'b/.gitattributes')))

if __name__ == '__main__':
    unittest.main()
