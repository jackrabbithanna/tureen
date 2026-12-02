"""`tureen COMMAND`: the launcher's choice of branch, the parser, the exit statuses, the output, the words for a
service not reached, and `tureen tools list` against a daemon of the test's own.

Most tests call `cli.main(argv)` in this process with its output caught, against `daemon_child.py --app` started by
the command's own attach; a few run the real launcher, built from `tureen.in` as `test_daemon` builds it, against a
daemon the test started. The module makes every folder a daemon or a command finds by itself temporary (runtime,
data, config, cache, home), and the user's folder looked in with `XDG_RUNTIME_DIR` unset is always the test's own,
never `/run/user`. Every daemon ends itself after its grace; the module ends any left by its exact process id."""
import argparse
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from src.cli import main as cli
from src.cli import names, output, statuses
from src.cli.service import Failed, Service
from src.engine import attach as attaching
from src.engine.client import attached
from test_daemon import cmdline, ours, signal_exactly

ROOT = Path(__file__).resolve().parents[1]
CHILD = ROOT / 'tests' / 'daemon_child.py'
VERSION = '0.0-test'
WAIT = 30.0
FOLDERS = ('XDG_RUNTIME_DIR', 'XDG_DATA_HOME', 'XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'HOME')
BASES: list = []
saved: dict = {}


def setUpModule():
    base = tempfile.mkdtemp(prefix='tcl')
    BASES.append(base)
    for name in FOLDERS + ('FLATPAK_ID',):
        saved[name] = os.environ.get(name)
    os.environ.pop('FLATPAK_ID', None)
    for name in FOLDERS:
        folder = os.path.join(base, name.lower())
        os.makedirs(folder, 0o700)
        os.environ[name] = folder


def tearDownModule():
    end = time.monotonic() + WAIT
    while any(ours(base) for base in BASES) and time.monotonic() < end:
        time.sleep(0.1)
    left = [(pid, cmdline(pid)) for base in BASES for pid in ours(base)]
    for pid, _line in left:
        signal_exactly(pid, BASES[0])
    for name, value in saved.items():
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value
    for base in BASES:
        shutil.rmtree(base, True)
    if left:
        raise AssertionError(f'Processes were left: {left}')


class Terminal(io.StringIO):
    """Standard output as a terminal: its width is `COLUMNS`."""

    def isatty(self):
        return True


def run(argv, out=None, **options):
    """`cli.main(argv)` in this process: (status, standard output, standard error)."""
    out = out if out is not None else io.StringIO()
    err = io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        status = cli.main(argv, VERSION, **options)
    return status, out.getvalue(), err.getvalue()


class BranchTests(unittest.TestCase):
    """Where the launcher sends its arguments, read before anything loads `gi`."""

    def test_each_first_argument_goes_where_it_belongs(self):
        cases = {(): names.WINDOW, ('daemon',): names.DAEMON, ('daemon', '--grace', '1'): names.DAEMON,
                 ('tools',): names.COMMAND, ('tools', 'list', '--json'): names.COMMAND,
                 ('--help',): names.COMMAND, ('-h',): names.COMMAND, ('--version',): names.COMMAND,
                 # GApplication's own options stay the window's.
                 ('--help-all',): names.WINDOW, ('--help-gapplication',): names.WINDOW,
                 ('--gapplication-service',): names.WINDOW, ('--unknown',): names.WINDOW,
                 # The window opens no file and takes no word: these are the command line's to refuse.
                 ('why is the sky blue',): names.COMMAND, ('tols',): names.COMMAND, ('-',): names.COMMAND,
                 ('notes.txt',): names.COMMAND}
        for arguments, branch in cases.items():
            with self.subTest(arguments=arguments):
                self.assertEqual(names.branch(list(arguments)), branch)

    def test_the_launcher_reads_the_branch_before_gi(self):
        text = (ROOT / 'src' / 'tureen.in').read_text()
        main = text[text.index("if __name__ == '__main__':"):]
        self.assertLess(main.index('names.branch('), main.index('import gi'))
        self.assertLess(main.index('command.main('), main.index('import gi'))
        self.assertIn("launcher=os.path.join('@bindir@', 'tureen')", main[main.index('command.main('):])
        # Given to the command, which starts its daemon with it, as the window's branch does.
        with patch.object(attaching, 'LAUNCHER', None):
            service = Service(VERSION, output.Output(io.StringIO(), io.StringIO()),
                              {'runtime': '/nonexistent/r', 'data': '/nonexistent/d', 'deadline': 0.1},
                              launcher='/nonexistent/bin/tureen')
            with self.assertRaises(Failed):
                service.engine()
            self.assertEqual(attaching.LAUNCHER, '/nonexistent/bin/tureen')

    def test_the_parser_registers_exactly_the_commands_named(self):
        made = cli.parser(VERSION)
        commands = next(action for action in made._actions if isinstance(action, argparse._SubParsersAction))
        self.assertEqual(tuple(commands.choices), names.COMMANDS)


class ParserTests(unittest.TestCase):
    def test_the_version_is_the_launchers(self):
        self.assertEqual(run(['--version']), (statuses.OK, f'tureen {VERSION}\n', ''))

    def test_help_is_the_command_lines_and_says_the_window_opens_with_no_arguments(self):
        for option in ('--help', '-h'):
            status, out, err = run([option])
            self.assertEqual((status, err), (statuses.OK, ''))
            self.assertIn('With no arguments, tureen opens its window.', ' '.join(out.split()))
            for command in names.COMMANDS:
                self.assertIn(command, out)
        status, out, err = run(['tools', 'list', '--help'])
        self.assertEqual((status, err), (statuses.OK, ''))
        self.assertIn('--json', out)

    def test_an_unknown_command_is_a_usage_error_naming_help(self):
        for argv in (['tols'], ['chat', 'why is the sky blue'], ['tols', 'list']):
            with self.subTest(argv=argv):
                status, out, err = run(argv)
                self.assertEqual((status, out), (statuses.USAGE, ''))
                self.assertIn(f'There is no command “{argv[0]}”', err)
                self.assertIn('tureen --help', err)

    def test_a_bare_question_is_a_usage_error_naming_chat(self):
        for argv in (['why is the sky blue'], ['Why?'], ['-'], ['42']):
            with self.subTest(argv=argv):
                status, out, err = run(argv)
                self.assertEqual((status, out), (statuses.USAGE, ''))
                self.assertIn('tureen chat', err)

    def test_bad_arguments_to_a_command_are_usage_errors_on_standard_error(self):
        for argv in (['tools'], ['tools', 'frob'], ['tools', 'list', 'extra'], ['tools', 'list', '--frob'], []):
            with self.subTest(argv=argv):
                status, out, err = run(argv)
                self.assertEqual((status, out), (statuses.USAGE, ''))
                self.assertIn('Usage: tureen', err)

    def test_the_statuses_are_the_tables(self):
        self.assertEqual((statuses.OK, statuses.FAILED, statuses.USAGE, statuses.REFUSED, statuses.LIMIT,
                          statuses.NO_SERVICE, statuses.INTERRUPTED), (0, 1, 2, 3, 4, 5, 130))


class OutputTests(unittest.TestCase):
    ROWS = [['fetch_url', 'Fetch a web page', 'Reads a page from the web and gives its text, its links and its title.'],
            ['search_collection', 'Search a collection', 'Finds passages in a collection of documents.'],
            ['宽字符', '标题', '一个很长的描述' * 4]]

    def table(self, columns=None, out=None):
        out = out if out is not None else Terminal()
        with patch.dict(os.environ, {'COLUMNS': str(columns)} if columns else {}):
            output.Output(out, io.StringIO()).table(['Name', 'Title', 'Description'], self.ROWS)
        return out.getvalue()

    def test_a_pipe_gets_a_row_a_line_with_tabs_and_nothing_cut(self):
        text = self.table(30, io.StringIO())
        self.assertEqual(text.splitlines(), ['\t'.join(row) for row in self.ROWS])

    def test_a_terminal_gets_columns_fitted_to_its_width(self):
        for columns in (100, 60, 30, 12):
            with self.subTest(columns=columns):
                text = self.table(columns)
                for line in text.splitlines():
                    self.assertLessEqual(output.width_of(line), columns, line)
                words = ' '.join(text.split())
                for row in self.ROWS[:2]:
                    for word in row[2].split():
                        self.assertIn(word.rstrip('.'), words)
        wide = self.table(100).splitlines()
        self.assertTrue(wide[0].startswith('Name'))
        self.assertIn('Fetch a web page', wide[1])
        narrow = self.table(30).splitlines()
        self.assertEqual(narrow[0], 'fetch_url')  # a row a block, no headings
        self.assertEqual(narrow[1], '  Fetch a web page')


class Folders(unittest.TestCase):
    """A test's own folders, and every process that names them ended by the end of the test."""

    def setUp(self):
        self.base = tempfile.mkdtemp(dir=BASES[0])
        self.runtime = os.path.join(self.base, 'r')
        self.data = os.path.join(self.base, 'd')
        self.addCleanup(self.end_processes)

    def end_processes(self):
        end = time.monotonic() + WAIT
        while ours(self.base) and time.monotonic() < end:
            time.sleep(0.1)
        left = ours(self.base)
        for pid in left:
            signal_exactly(pid, self.base)
        self.assertEqual(left, [], 'processes were left')

    def command(self, *extra):
        return [sys.executable, str(CHILD), '--app', *extra, '--grace', '0.5']

    def options(self, *extra):
        return {'runtime': self.runtime, 'data': self.data, 'command': self.command(*extra)}

    def listed(self):
        """`tools/list` as a client of the daemon gets it."""
        engine = attached(VERSION, self.runtime, self.data, self.command(), kind='command')
        try:
            return engine.list_tools()
        finally:
            engine.close()


class ToolsListTests(Folders):
    def test_the_tools_are_listed_in_words_to_a_pipe(self):
        status, out, err = run(['tools', 'list'], **self.options())
        self.assertEqual((status, err), (statuses.OK, ''))
        tools = self.listed()['tools']
        self.assertTrue(tools)
        self.assertEqual([line.split('\t')[0] for line in out.splitlines()], [tool['name'] for tool in tools])
        self.assertEqual(out.splitlines()[0].split('\t')[1], tools[0]['title'])

    def test_the_tools_are_listed_as_the_calls_result_in_json(self):
        status, out, err = run(['tools', 'list', '--json'], **self.options())
        self.assertEqual((status, err), (statuses.OK, ''))
        self.assertTrue(out.endswith('\n'))
        self.assertEqual(len(out.splitlines()), 1)
        self.assertEqual(json.loads(out), self.listed())

    def test_on_a_narrow_terminal_each_line_fits(self):
        for columns in (120, 40):
            with self.subTest(columns=columns), patch.dict(os.environ, {'COLUMNS': str(columns)}):
                status, out, err = run(['tools', 'list'], Terminal(), **self.options())
                self.assertEqual((status, err), (statuses.OK, ''))
                for line in out.splitlines():
                    self.assertLessEqual(output.width_of(line), columns, line)
                self.assertEqual(out.startswith('Name'), columns == 120)

    def test_a_daemon_that_fails_to_start_is_said_with_the_status_for_no_service(self):
        status, out, err = run(['tools', 'list'], **self.options('--fail-open'))
        self.assertEqual((status, out), (statuses.NO_SERVICE, ''))
        self.assertIn('The database could not be upgraded.', err)
        self.assertIn('Database backup: ' + os.path.join(self.data, 'tureen.db.bak'), err)
        self.assertNotIn('Traceback', err)


class RuntimeFolderTests(Folders):
    """No `XDG_RUNTIME_DIR`: the user's folder under a base of the test's own, never `/run/user`."""

    def setUp(self):
        super().setUp()
        self.users = os.path.join(self.base, 'users')
        self.mine = os.path.join(self.users, str(os.getuid()))
        unset = patch.dict(os.environ)
        unset.start()
        self.addCleanup(unset.stop)
        os.environ.pop('XDG_RUNTIME_DIR')
        users = patch.object(attaching, 'RUN_USER', self.users)
        users.start()
        self.addCleanup(users.stop)

    def test_with_no_runtime_folder_the_command_says_how_to_get_one_and_starts_nothing(self):
        status, out, err = run(['tools', 'list'], data=self.data, command=self.command())
        self.assertEqual((status, out), (statuses.NO_SERVICE, ''))
        self.assertIn('XDG_RUNTIME_DIR', err)
        self.assertIn(self.mine, err)
        self.assertIn('loginctl enable-linger', err)
        self.assertFalse(os.path.exists(self.data))
        self.assertEqual(ours(self.base), [])

    def test_a_folder_not_the_users_alone_is_not_taken(self):
        os.makedirs(self.mine)
        os.chmod(self.mine, 0o755)
        status, _out, err = run(['tools', 'list'], data=self.data, command=self.command())
        self.assertEqual(status, statuses.NO_SERVICE)
        self.assertIn(self.mine, err)

    def test_with_the_users_folder_the_command_reaches_a_daemon_there(self):
        os.makedirs(self.mine, 0o700)
        os.chmod(self.mine, 0o700)
        status, out, err = run(['tools', 'list', '--json'], data=self.data, command=self.command())
        self.assertEqual((status, err), (statuses.OK, ''))
        self.assertTrue(json.loads(out)['tools'])
        self.runtime = os.path.join(self.mine, 'tureen')
        self.assertTrue(os.path.exists(attaching.lock_path(self.runtime)))


class LauncherTests(Folders):
    """The real launcher, built from `tureen.in` as the build writes it. It cannot start a daemon (its `@bindir@` is
    a folder with no launcher): each test starts its own and the launcher attaches to it."""

    def setUp(self):
        super().setUp()
        package = os.path.join(self.base, 'tureen-launcher')
        os.makedirs(package)
        os.symlink(ROOT / 'src', os.path.join(package, 'tureen'))
        text = (ROOT / 'src' / 'tureen.in').read_text()
        for key, value in (('@PYTHON@', sys.executable), ('@VERSION@', VERSION), ('@pkgdatadir@', package),
                           ('@localedir@', os.path.join(package, 'locale')),
                           ('@bindir@', os.path.join(self.base, 'no-bin'))):
            text = text.replace(key, value)
        self.launcher = os.path.join(package, 'launch')
        Path(self.launcher).write_text(text)
        self.env = {**os.environ}
        for name in FOLDERS:
            self.env[name] = os.path.join(self.base, name.lower())
            os.makedirs(self.env[name], 0o700)
        self.runtime = attaching.runtime_folder(self.env)
        self.data = attaching.data_folder(self.env)

    def launch(self, *argv, python=()):
        return subprocess.run([sys.executable, *python, self.launcher, *argv], stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, cwd=self.base, env=self.env, timeout=WAIT)

    def serve(self):
        """A daemon of the application's kinds for the launcher's folders, which ends itself once nobody is attached
        for a few seconds; it is serving when this returns."""
        out = open(os.path.join(self.base, 'daemon.out'), 'w+')
        self.addCleanup(out.close)
        process = subprocess.Popen([sys.executable, str(CHILD), '--app', '--runtime', self.runtime, '--data',
                                    self.data, '--grace', '5'], stdin=subprocess.DEVNULL, stdout=out, stderr=out,
                                   cwd=ROOT, env=self.env)
        self.addCleanup(lambda: process.poll() is None and signal_exactly(process.pid, self.base))
        self.addCleanup(process.wait, WAIT)
        self.listed()  # attaches, and so serves
        return process

    def test_tools_list_through_the_launcher_in_words_and_in_json(self):
        self.serve()
        words = self.launch('tools', 'list')
        self.assertEqual((words.returncode, words.stderr), (0, ''))
        listed = self.listed()
        self.assertEqual([line.split('\t')[0] for line in words.stdout.splitlines()],
                         [tool['name'] for tool in listed['tools']])
        as_json = self.launch('tools', 'list', '--json')
        self.assertEqual((as_json.returncode, as_json.stderr), (0, ''))
        self.assertEqual(json.loads(as_json.stdout), listed)

    def test_a_command_loads_no_toolkit_and_no_gio(self):
        self.serve()
        for argv in (('--version',), ('tools', 'list')):
            with self.subTest(argv=argv):
                found = self.launch(*argv, python=('-X', 'importtime'))
                self.assertEqual(found.returncode, 0, found.stderr)
                imported = {line.rsplit('|', 1)[1].strip() for line in found.stderr.splitlines() if '|' in line}
                for name in ('gi.repository.Gtk', 'gi.repository.Adw', 'gi.repository.Gio', 'jsonschema'):
                    self.assertNotIn(name, imported)
                self.assertEqual('gi' in imported, argv != ('--version',))
                self.assertEqual('tureen.engine.attach' in imported, argv != ('--version',))

    def test_the_version_help_and_a_bare_question_through_the_launcher(self):
        version = self.launch('--version')
        self.assertEqual((version.returncode, version.stdout, version.stderr), (0, f'tureen {VERSION}\n', ''))
        helped = self.launch('--help')
        self.assertEqual(helped.returncode, 0)
        self.assertIn('tools', helped.stdout)
        question = self.launch('why is the sky blue')
        self.assertEqual((question.returncode, question.stdout), (statuses.USAGE, ''))
        self.assertIn('tureen chat', question.stderr)
        unknown = self.launch('tols')
        self.assertEqual((unknown.returncode, unknown.stdout), (statuses.USAGE, ''))
        self.assertIn('tureen --help', unknown.stderr)


# What `import src.cli.main` may load of the application: the parser and the output, nothing of the engine.
PARSER_MODULES = ['src', 'src.cli', 'src.cli.main', 'src.cli.names', 'src.cli.output', 'src.cli.statuses']
# What a command that calls the daemon loads besides: its command, the client and the words for a failure.
COMMAND_MODULES = sorted(PARSER_MODULES + [
    'src.attach_failure', 'src.cli.service', 'src.cli.tools', 'src.engine', 'src.engine.attach',
    'src.engine.client', 'src.engine.connection', 'src.engine.errors', 'src.engine.events', 'src.engine.feed',
    'src.engine.lock', 'src.engine.names', 'src.engine.peer', 'src.engine.records', 'src.engine.schema',
    'src.engine.server', 'src.engine.wire', 'src.settings_descriptors'])
# Never loaded by a command.
NEVER = ('gi.repository.Gio', 'gi.repository.Gtk', 'gi.repository.Adw', 'gi.repository.Gdk', 'jsonschema',
         'referencing', 'src.knowledge', 'src.history', 'src.runtime', 'src.engine.engine', 'src.engine.calls')


class ImportTests(unittest.TestCase):
    def loaded(self, *modules):
        script = ('import json, sys\n' + ''.join(f'import {name}\n' for name in modules)
                  + 'print(json.dumps(sorted(sys.modules)))')
        result = subprocess.run([sys.executable, '-c', script], cwd=ROOT, capture_output=True, text=True,
                                timeout=60, env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'})
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout.splitlines()[-1])

    def check(self, found, allowed):
        self.assertEqual(sorted(name for name in found if name == 'src' or name.startswith('src.')), allowed)
        for name in NEVER:
            self.assertNotIn(name, found)
        self.assertEqual([name for name in found if name.startswith('src.providers')], [])

    def test_the_parser_imports_nothing_of_the_engine_and_no_gi(self):
        found = self.loaded('src.cli.main')
        self.check(found, PARSER_MODULES)
        self.assertNotIn('gi', found)

    def test_a_command_imports_the_client_and_no_more(self):
        self.check(self.loaded('src.cli.main', 'src.cli.service', 'src.cli.tools'), COMMAND_MODULES)


if __name__ == '__main__':
    unittest.main()
