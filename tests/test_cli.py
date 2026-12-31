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
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from engine_kind import until
from src.attach_failure import COMMAND, explain
from src.cli import main as cli
from src.cli import bridge, names, output, statuses
from src.cli.service import Failed, Service
from src.engine import attach as attaching
from src.engine import lock as locks
from src.engine.client import attached
from src.engine.connection import Connection, hello
from test_daemon import cmdline, ours, settled, signal_exactly, started, without_text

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


def run(argv, out=None, version=VERSION, **options):
    """`cli.main(argv)` in this process: (status, standard output, standard error)."""
    out = out if out is not None else io.StringIO()
    err = io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        status = cli.main(argv, version, **options)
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
                 # The window takes no word and no bare path: these are the command line's to refuse.
                 ('why is the sky blue',): names.COMMAND, ('tols',): names.COMMAND, ('-',): names.COMMAND,
                 ('notes.txt',): names.COMMAND, ('tureen',): names.COMMAND, ('tureens://x',): names.COMMAND,
                 # A link is the window's, which opens it or says what is wrong with it (test_session_links.py).
                 ('tureen://session/3f0c9a2e-0000-4000-8000-000000000000',): names.WINDOW,
                 ('TUREEN://session/x',): names.WINDOW, ('tureen:',): names.WINDOW, ('tureen://history',): names.WINDOW,
                 # A file as the desktop hands it over (`tureen %U`), with whatever follows it, is the window's,
                 # which attaches it or says why not (test_open_files.py).
                 ('file:///home/someone/a.png',): names.WINDOW, ('FILE:///a.png', 'file:///b.png'): names.WINDOW,
                 ('file:///a.png', 'tureen://session/x'): names.WINDOW, ('a.png',): names.COMMAND,
                 ('/home/someone/a.png',): names.COMMAND, ('files',): names.COMMAND, ('file',): names.COMMAND,
                 # The hidden helper of the shells' completion is the command line's.
                 ('complete', 'hosts'): names.COMMAND,
                 # An MCP client's bridge has a branch of its own (`cli.bridge`).
                 ('mcp',): names.BRIDGE,
                 # So has the desktop search's provider, which the bus starts (`search_provider`); its hidden option.
                 ('search-provider',): names.PROVIDER, ('search-provider', '--idle', '1'): names.PROVIDER,
                 ('search-providers',): names.COMMAND, ('SEARCH-PROVIDER',): names.COMMAND,
                 # The one word the window takes (WP-210), alone; with anything after it, the command line's to refuse.
                 ('quick-ask',): names.WINDOW, ('quick-ask', 'something'): names.COMMAND,
                 ('quick-ask', '--help'): names.COMMAND, ('quick-ask', 'tureen://session/x'): names.COMMAND,
                 ('quick-ask', ''): names.COMMAND, ('QUICK-ASK',): names.COMMAND, ('quick-asks',): names.COMMAND,
                 ('quick',): names.COMMAND}
        for arguments, branch in cases.items():
            with self.subTest(arguments=arguments):
                self.assertEqual(names.branch(list(arguments)), branch)

    def test_the_launcher_reads_the_branch_before_gi(self):
        text = (ROOT / 'src' / 'tureen.in').read_text()
        main = text[text.index("if __name__ == '__main__':"):]
        self.assertLess(main.index('names.branch('), main.index('import gi'))
        self.assertLess(main.index('command.main('), main.index('import gi'))
        self.assertLess(main.index('search_provider.main('), main.index('import gi'))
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

    def test_quick_ask_is_no_command_of_the_parser_and_is_in_the_help(self):
        self.assertNotIn(names.QUICK_ASK, names.COMMANDS)
        status, out, err = run(['--help'])
        self.assertEqual((status, err), (statuses.OK, ''))
        self.assertIn('tureen quick-ask opens quick ask alone: a small window to ask a model a question.',
                      ' '.join(out.split()))

    def test_the_search_provider_is_no_listed_command(self):
        self.assertNotIn(names.SEARCH_PROVIDER, names.COMMANDS)
        status, out, err = run(['--help'])
        self.assertEqual(status, statuses.OK)
        self.assertNotIn(names.SEARCH_PROVIDER, out + err)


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
            self.assertNotIn(names.COMPLETE, out)  # hidden: the shells' completion's alone
        status, out, err = run(['tools', 'list', '--help'])
        self.assertEqual((status, err), (statuses.OK, ''))
        self.assertIn('--json', out)

    def test_the_settings_file_s_commands_are_in_the_help(self):
        status, out, err = run(['settings', '--help'])
        self.assertEqual((status, err), (statuses.OK, ''))
        for line in ('export', 'Write the settings out as a JSON file', 'import', 'Import settings from a file'):
            self.assertIn(line, out)
        status, out, err = run(['settings', 'export', '--help'])
        self.assertEqual((status, err), (statuses.OK, ''))
        self.assertIn('no key or other secret', ' '.join(out.split()))
        # Python 3.13 says `-o, --output PATH` where 3.11 says `-o PATH, --output PATH`: what both say is held.
        self.assertIn('--output PATH', out)
        self.assertIn('-o', out)
        status, out, err = run(['settings', 'import', '--help'])
        self.assertEqual((status, err), (statuses.OK, ''))
        self.assertIn('waits to be confirmed in Tureen’s window', ' '.join(out.split()))
        self.assertIn('--json', out)

    def test_a_model_s_context_size_and_fallbacks_are_said_to_be_all_that_is_set_here(self):
        status, out, err = run(['settings', '--help'])
        self.assertEqual((status, err), (statuses.OK, ''))
        self.assertIn('changed in Tureen’s window, but for a model’s context size and its fallback models', ' '.join(out.split()))
        status, out, err = run(['settings', 'model', '--help'])
        self.assertEqual((status, err), (statuses.OK, ''))
        self.assertIn('--context-size N', out)
        self.assertIn('--fallback NAME', out)
        self.assertIn('not looked for on its host, which may be off', ' '.join(out.split()))

    def test_tools_call_s_help_says_a_typed_call_is_not_asked_about(self):
        # The call typed runs unasked whatever its class (`policy.check`, `BY_TYPED`); only an always-ask call, an
        # address on this computer or the local network, is asked; `--yes` is read after the typed call's allow.
        status, out, err = run(['tools', 'call', '--help'])
        self.assertEqual((status, err), (statuses.OK, ''))
        said = ' '.join(out.split())
        self.assertIn('The call you type is not asked about, whatever it does, and --yes changes nothing for it; a '
                      'call to an address on this computer or the local network is asked about all the same.', said)
        for gone in ('is asked about on the terminal', 'unless --yes allows its class'):
            self.assertNotIn(gone, said)

    def test_an_unknown_command_is_a_usage_error_naming_help(self):
        for argv in (['tols'], ['ask', 'why is the sky blue'], ['tols', 'list']):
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

    def test_quick_ask_with_anything_after_it_is_refused_in_words(self):
        for argv in (['quick-ask', 'something'], ['quick-ask', '--help'], ['quick-ask', '-h'], ['quick-ask', ''],
                     ['quick-ask', 'tureen://session/x'], ['quick-ask', 'a', 'b']):
            with self.subTest(argv=argv):
                status, out, err = run(argv)
                self.assertEqual((status, out, err), (statuses.USAGE, '', 'tureen: tureen quick-ask takes no arguments.\n'))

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


class Launcher(Folders):
    """The real launcher, built from `tureen.in` as the build writes it, at `VERSION`."""
    VERSION = VERSION

    def setUp(self):
        super().setUp()
        package = os.path.join(self.base, 'tureen-launcher')
        os.makedirs(package)
        os.symlink(ROOT / 'src', os.path.join(package, 'tureen'))
        text = (ROOT / 'src' / 'tureen.in').read_text()
        for key, value in (('@PYTHON@', sys.executable), ('@VERSION@', self.VERSION), ('@pkgdatadir@', package),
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

    def serve(self, *options):
        """A daemon of the application's kinds for the launcher's folders, serving when this returns, and attached
        to until the test ends; then it ends itself once nobody is attached for a few seconds. `options` are more of
        `daemon_child.py`'s (`--kit`).

        It is attached to only once it holds the lock: attaching earlier finds nothing there and starts a daemon of
        its own (`command`, which ends half a second after the last client goes), and this one then finds the lock
        held and exits. The attachment is held so that no launch's timing decides whether the daemon is still there."""
        out = open(os.path.join(self.base, 'daemon.out'), 'w+')
        self.addCleanup(out.close)
        process = subprocess.Popen([sys.executable, str(CHILD), '--app', '--runtime', self.runtime, '--data',
                                    self.data, '--grace', '5', *options], stdin=subprocess.DEVNULL, stdout=out,
                                   stderr=out, cwd=ROOT, env=self.env)
        self.addCleanup(lambda: process.poll() is None and signal_exactly(process.pid, self.base))
        self.addCleanup(process.wait, WAIT)
        held = attaching.lock_path(self.runtime)
        until(lambda: process.poll() is not None or (os.path.exists(held) and locks.held(held)),
              message='The daemon never took its lock')
        out.seek(0)
        self.assertIsNone(process.poll(), out.read())
        engine = attached(VERSION, self.runtime, self.data, self.command(), kind='command')
        self.addCleanup(engine.close)
        self.assertIsNone(process.poll())  # the client is this daemon's, not one it started
        return process


class LauncherTests(Launcher):
    """The launcher cannot start a daemon (its `@bindir@` is a folder with no launcher): each test starts its own and
    the launcher attaches to it."""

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

    def test_quick_ask_with_an_argument_is_refused_before_gi_is_loaded(self):
        # Sent nowhere: a bus that is not there, which the window's branch would have failed to reach.
        self.env['DBUS_SESSION_BUS_ADDRESS'] = 'unix:path=' + os.path.join(self.base, 'no-bus')
        for argv in (('quick-ask', 'something'), ('quick-ask', '--help')):
            with self.subTest(argv=argv):
                found = self.launch(*argv, python=('-X', 'importtime'))
                self.assertEqual((found.returncode, found.stdout), (statuses.USAGE, ''))
                imported = {line.rsplit('|', 1)[1].strip() for line in found.stderr.splitlines() if '|' in line}
                said = [line for line in found.stderr.splitlines() if not line.startswith('import time:')]
                self.assertEqual(said, ['tureen: tureen quick-ask takes no arguments.'])
                self.assertNotIn('gi', imported)
                self.assertIn('tureen.cli.main', imported)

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


class OlderDaemonTests(Folders):
    """A command meeting a daemon of another version (WP-81). An earlier one is taken over only while nothing is in
    use; otherwise the command says what is in the way and stops with the status for no service, and the daemon
    serves on with every run as it was. A later one, or one whose order cannot be told, is never asked. The earlier
    daemon is `daemon_child` (the scripted kinds) at an earlier `--version`, started by the test and ended by its
    process id; the command's own daemon is the application's kinds at the command's version."""
    OLD, NEW = '0.1-test', '0.2-test'

    def old(self, version=OLD, *extra):
        """The earlier daemon, serving, and its log's path; `extra` are more of `daemon_child`'s options."""
        out = open(os.path.join(self.base, 'old.out'), 'w+')
        self.addCleanup(out.close)
        process = subprocess.Popen([sys.executable, str(CHILD), '--version', version, '--runtime', self.runtime,
                                    '--data', self.data, '--grace', '30', *extra], stdin=subprocess.DEVNULL, stdout=out,
                                   stderr=out, cwd=ROOT)
        self.addCleanup(process.wait, WAIT)
        self.addCleanup(lambda: process.poll() is None and signal_exactly(process.pid, self.base, signal.SIGTERM))
        self.client(version).close()  # serving
        return process

    def client(self, version=OLD, kind='window'):
        end = time.monotonic() + WAIT
        while True:
            try:
                made = Connection.open(attaching.socket_path(self.runtime), hello('test', version, kind))
                self.addCleanup(made.close)
                return made
            except OSError:
                self.assertLess(time.monotonic(), end, 'The daemon did not serve')
                time.sleep(0.05)

    def command_run(self, version=NEW):
        """`tureen tools list --json` of `version`: (status, out, err)."""
        return run(['tools', 'list', '--json'], version=version, runtime=self.runtime, data=self.data,
                   command=self.command('--version', version))

    def log(self) -> str:
        return Path(self.data, 'daemon.log').read_text()

    def counted(self) -> dict:
        """The daemon's state, read by a window of another version, which the daemon does not count, once every
        client closed has been let go."""
        probe = self.client('9.9')
        try:
            until(lambda: probe.call('test/state', {}, WAIT)['attached'] == 0, WAIT, 'A client closed was counted')
            return probe.call('test/state', {}, WAIT)
        finally:
            probe.close()

    def counted_with(self, attached: int) -> dict:
        """The daemon's state once `attached` clients are counted, read as `counted` reads it."""
        probe = self.client('9.9')
        try:
            until(lambda: probe.call('test/state', {}, WAIT)['attached'] == attached, WAIT, 'Not as many were counted')
            return probe.call('test/state', {}, WAIT)
        finally:
            probe.close()

    def refused(self, process, words):
        self.counted()
        status, out, err = self.command_run()
        self.assertEqual((status, out), (statuses.NO_SERVICE, ''))
        self.assertEqual(err, f'tureen: An earlier version of Tureen, {self.OLD}, is running and is in use ({words}). '
                              'Close it or wait, then try again.\n')
        self.assertIsNone(process.poll())
        self.assertEqual(self.counted()['pid'], process.pid)  # serving still, the command let go

    def test_an_idle_earlier_daemon_is_taken_over_and_the_call_served_by_the_commands_version(self):
        process = self.old()
        status, out, err = self.command_run()
        self.assertEqual((status, err), (statuses.OK, ''))
        self.assertTrue(json.loads(out)['tools'])
        self.assertEqual(process.wait(WAIT), 7)  # the daemon's TAKEN_OVER
        log = self.log()
        took = log.index(f'Tureen {self.NEW} (tureen) takes this daemon over: exiting, 0 runs in progress')
        self.assertIn(f'Tureen {self.NEW} daemon', log[took:])
        self.assertNotIn(f'Tureen {self.OLD} daemon', log[took:])

    def test_another_client_of_any_kind_is_in_the_way(self):
        process = self.old()
        for kind, words in (('window', 'a window is open'), ('command', 'another command is using it'),
                            ('mcp', 'another program is connected to it')):
            with self.subTest(kind=kind):
                # An MCP client comes through the door (`tureen mcp`'s opening), never the engine's handshake.
                held = (bridge.opening(self.OLD)(attaching.socket_path(self.runtime), WAIT)[0] if kind == 'mcp'
                        else self.client(kind=kind))
                status, out, err = self.command_run()
                self.assertEqual((status, out), (statuses.NO_SERVICE, ''))
                self.assertIn(f'is running and is in use ({words}).', err)
                self.assertEqual(self.counted_with(1)['pid'], process.pid)
                held.close()
                self.counted()

    def test_a_working_run_is_in_the_way_and_goes_on_to_finish(self):
        process = self.old()
        client = self.client()
        task = client.call('SendMessage', started('gated'), WAIT)['task']
        before = settled(client, task)
        client.close()
        self.refused(process, 'a run is working')
        watcher = self.client()
        self.assertEqual(watcher.call('events/read', {'taskId': task['id']}, WAIT), before)
        self.assertEqual(watcher.call('GetTask', {'id': task['id']}, WAIT)['status']['state'], 'TASK_STATE_WORKING')
        Path(self.data, 'open').touch()
        until(lambda: watcher.call('GetTask', {'id': task['id']}, WAIT)['status']['state'] == 'TASK_STATE_COMPLETED',
              WAIT, 'The run did not finish')
        self.assertEqual(without_text(watcher.call('events/read', {'taskId': task['id']}, WAIT)[:len(before)]),
                         without_text(before))

    def test_a_run_waiting_for_an_answer_is_in_the_way_and_waits_on(self):
        process = self.old()
        client = self.client()
        task = client.call('SendMessage', started('pauses'), WAIT)['task']
        until(lambda: client.call('GetTask', {'id': task['id']}, WAIT)['status']['state']
              == 'TASK_STATE_INPUT_REQUIRED', WAIT)
        before = client.call('events/read', {'taskId': task['id']}, WAIT)
        client.close()
        self.refused(process, 'a run is waiting for an answer')
        watcher = self.client()
        self.assertEqual(watcher.call('events/read', {'taskId': task['id']}, WAIT), before)
        self.assertEqual(watcher.call('GetTask', {'id': task['id']}, WAIT)['status']['state'],
                         'TASK_STATE_INPUT_REQUIRED')

    def test_a_job_is_in_the_way(self):
        process = self.old()
        client = self.client()
        job = client.call('test/job', {}, WAIT)['id']
        client.close()
        self.refused(process, 'an import or another job is running')
        self.assertEqual(self.client().call('jobs/get', {'id': job}, WAIT)['state'], 'working')
        Path(self.data, 'job-open').touch()

    def test_a_command_tureen_started_is_refused_and_stops(self):
        process = self.old()
        client = self.client()
        found = client.call('test/command', {'version': self.NEW}, WAIT)
        self.assertEqual((found['status'], found['out']), (statuses.NO_SERVICE, ''))
        self.assertEqual(found['err'], f'tureen: An earlier version of Tureen, {self.OLD}, is running, and a command '
                                       'Tureen itself started may not ask it to exit. Wait until it exits, and try '
                                       'again.\n')
        self.assertIsNone(process.poll())
        self.assertNotIn('takes this daemon over', self.log())

    # Another build of the command's own version (WP-383), told by the stamps.

    def built_run(self, build):
        """`tureen tools list --json` of the build `build`, at the daemon's version."""
        with patch.object(attaching, 'BUILD', None):
            return run(['tools', 'list', '--json'], version=self.OLD, runtime=self.runtime, data=self.data, build=build,
                       command=self.command('--version', self.OLD, '--build', build))

    def test_an_idle_daemon_of_another_build_is_taken_over_and_nothing_is_said(self):
        process = self.old(self.OLD, '--app', '--build', 'aaaa1111')
        status, out, err = self.built_run('bbbb2222')
        self.assertEqual((status, err), (statuses.OK, ''))
        self.assertTrue(json.loads(out)['tools'])
        self.assertEqual(process.wait(WAIT), 7)  # the daemon's TAKEN_OVER
        self.assertEqual(self.log().count(f'Tureen {self.OLD} daemon'), 2)  # and its own started after

    def test_a_daemon_of_another_build_in_use_is_gone_on_with_and_said_in_one_line(self):
        process = self.old(self.OLD, '--app', '--build', 'aaaa1111')
        same = self.built_run('aaaa1111')
        self.assertEqual((same[0], same[2]), (statuses.OK, ''))
        held = self.client()
        self.counted_with(1)
        status, out, err = self.built_run('bbbb2222')
        self.assertEqual((status, out), same[:2])
        self.assertEqual(err, f'tureen: Another build of Tureen {self.OLD} is running and is in use (a window is '
                              'open): this command goes on with it.\n')
        self.assertEqual(held.call('test/state', {}, WAIT)['pid'], process.pid)
        self.assertNotIn('takes this daemon over', self.log())

    def test_a_command_tureen_started_goes_on_with_another_build_and_reads(self):
        process = self.old(self.OLD, '--app', '--build', 'aaaa1111')
        client = self.client()
        found = client.call('test/command', {'version': self.OLD, 'build': 'bbbb2222'}, WAIT)
        self.assertEqual(found['status'], statuses.OK)
        self.assertTrue(found['out'])
        self.assertEqual(found['err'], f'tureen: Another build of Tureen {self.OLD} is running: this command goes on '
                                       'with it.\n')
        self.assertEqual(client.call('test/state', {}, WAIT)['pid'], process.pid)
        self.assertNotIn('takes this daemon over', self.log())

    def test_a_later_daemon_is_never_asked(self):
        process = self.old('0.3-test')
        status, out, err = self.command_run()
        self.assertEqual((status, out), (statuses.NO_SERVICE, ''))
        self.assertEqual(err, 'tureen: Tureen 0.3-test is running, which is newer than this command, of Tureen '
                              f'{self.NEW}. This command is the older one, perhaps from an earlier installation or a '
                              'terminal opened before an update: use the newer tureen.\n')
        self.assertIsNone(process.poll())
        self.assertNotIn('take this daemon over', self.log())
        self.assertNotIn('takes this daemon over', self.log())

    def test_a_daemon_whose_order_cannot_be_told_is_never_asked(self):
        process = self.old(f'{self.NEW}-dev')
        status, out, err = self.command_run()
        self.assertEqual((status, out), (statuses.NO_SERVICE, ''))
        self.assertIn(f'Tureen {self.NEW}-dev is running, and which of it and this command, of Tureen {self.NEW}, is '
                      'the later cannot be told.', err)
        self.assertIsNone(process.poll())
        self.assertNotIn('take this daemon over', self.log())
        self.assertNotIn('takes this daemon over', self.log())

    def test_the_words_for_each_way_a_take_over_fails(self):
        def said(error):
            return explain(error, self.data, COMMAND)[1]
        self.assertEqual(said(attaching.TakeOverFailed('0.1', True, held=list(attaching.HELD),
                                                       clients={'window': 2, 'command': 1, 'search': 1})),
                         'An earlier version of Tureen, 0.1, is running and is in use (a window is open; another '
                         'command is using it; another program is connected to it; a run is working; a run is waiting '
                         'for an answer; an import or another job is running). Close it or wait, then try again.')
        self.assertIn('did not make way for this command', said(attaching.TakeOverFailed('0.1', True)))
        self.assertIn('within 40 seconds', said(attaching.TakeOverFailed('0.1', False, 40.0)))
        self.assertEqual(said(attaching.OtherVersion('0.1', '0.2')),
                         'An earlier version of Tureen, 0.1, is still running. Wait until it exits, and try again.')
        # The window's words are as they were.
        self.assertIn('while this window was open', explain(attaching.OtherVersion('0.3', '0.2'), self.data)[1])


class LauncherTakeOverTests(Launcher):
    """Two commands of a later version, through the real launcher, meet one idle earlier daemon at once. Its
    `@bindir@` holds a `tureen` that starts `daemon_child` at the launcher's version, as the installed launcher starts
    `tureen daemon`."""
    VERSION = '0.2-test'

    def setUp(self):
        super().setUp()
        bindir = os.path.join(self.base, 'no-bin')
        os.makedirs(bindir)
        Path(bindir, 'tureen').write_text(
            'import os, sys\n'
            f'os.execv(sys.executable, [sys.executable, {str(CHILD)!r}, "--app", "--version", {self.VERSION!r}, '
            '"--grace", "5", *sys.argv[2:]])\n')

    def test_two_later_commands_race_to_take_over_one_idle_daemon(self):
        out = open(os.path.join(self.base, 'old.out'), 'w+')
        self.addCleanup(out.close)
        old = subprocess.Popen([sys.executable, str(CHILD), '--version', '0.1-test', '--runtime', self.runtime,
                                '--data', self.data, '--grace', '30'], stdin=subprocess.DEVNULL, stdout=out,
                               stderr=out, cwd=ROOT, env=self.env)
        self.addCleanup(old.wait, WAIT)
        self.addCleanup(lambda: old.poll() is None and signal_exactly(old.pid, self.base, signal.SIGTERM))
        until(lambda: os.path.exists(attaching.socket_path(self.runtime)), WAIT, 'The earlier daemon did not serve')
        commands = [subprocess.Popen([sys.executable, self.launcher, 'tools', 'list', '--json'],
                                     stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     text=True, cwd=self.base, env=self.env) for _ in range(2)]
        ended = []
        for command in commands:
            try:
                ended.append((command.wait(WAIT),) + command.communicate(timeout=WAIT))
            finally:
                if command.poll() is None:
                    command.kill()  # this test's own child, by its own process id
                    command.wait(WAIT)
        self.assertEqual(old.wait(WAIT), 7, ended)  # taken over
        for status, out, err in ended:
            self.assertEqual((status, err), (0, ''), ended)
            self.assertTrue(json.loads(out)['tools'])
        # One daemon of the later version served both: a second, started by the other command, found the lock held.
        log = Path(self.data, 'daemon.log').read_text()
        self.assertEqual(log.count(f'Tureen {self.VERSION} daemon'), 1, log)
        # Each asked and was granted, or found it gone already.
        self.assertIn(log.count('takes this daemon over'), (1, 2), log)


# What `import src.cli.main` may load of the application: the parser and the output, nothing of the engine.
PARSER_MODULES = ['src', 'src.cli', 'src.cli.main', 'src.cli.names', 'src.cli.output', 'src.cli.statuses']
# What a command that calls the daemon loads besides: the commands (the parser registers each), the model options,
# the client and the words for a failure.
COMMAND_MODULES = sorted(PARSER_MODULES + [
    'src.attach_failure', 'src.cli.agents', 'src.cli.chat', 'src.cli.collections', 'src.cli.decide', 'src.cli.diagram', 'src.cli.files', 'src.cli.folders',
    'src.cli.history', 'src.cli.hosts',
    'src.cli.image', 'src.cli.in_project', 'src.cli.memory', 'src.cli.model_options', 'src.cli.models', 'src.cli.options', 'src.cli.projects', 'src.cli.recipe', 'src.cli.revert', 'src.cli.rules',
    'src.cli.run', 'src.cli.search', 'src.cli.service', 'src.cli.settings', 'src.cli.skills', 'src.cli.tools', 'src.engine', 'src.engine.attach',
    'src.engine.client', 'src.engine.connection', 'src.engine.errors', 'src.engine.events', 'src.engine.feed',
    'src.engine.lock', 'src.engine.names', 'src.engine.peer', 'src.engine.records', 'src.engine.schema',
    'src.engine.server', 'src.engine.wire', 'src.flatpak',
    'src.hidden_text',  # what `tureen skills` shows by its code point (WP-304); it loads nothing
    'src.project_models', 'src.project_words', 'src.run_words', 'src.sent_files', 'src.settings_descriptors',
    'src.settings_policy',  # `SKIPPABLE`, for a request's `yes` (WP-82); it loads no more than its descriptors
    'src.skill_choice'])  # the form of a request's `skills` (WP-303), for the records; it loads nothing
# What a command that starts a run loads besides (`tools call`): the runner, and the reader it follows the run with.
RUN_MODULES = sorted(COMMAND_MODULES + ['src.artifact_ids', 'src.called', 'src.cli.chatgpt', 'src.cli.runner', 'src.engine.reader'])
# What `tureen complete` loads besides the parser: itself, the socket's client half and the runtime folder's rules
# (`attach`, never its start of a daemon); no command, no client, no reader, so no `gi`.
COMPLETE_MODULES = sorted(PARSER_MODULES + [
    'src.cli.complete', 'src.engine', 'src.engine.attach', 'src.engine.connection', 'src.engine.errors',
    'src.engine.events', 'src.engine.lock', 'src.engine.names', 'src.engine.peer', 'src.engine.records',
    'src.engine.schema', 'src.engine.server', 'src.engine.wire', 'src.project_models', 'src.project_words', 'src.settings_descriptors', 'src.settings_policy',
    'src.skill_choice'])
# Every command's module, and the model options the commands that ask a model share.
COMMANDS = tuple(f'src.cli.{name}' for name in (*names.COMMANDS, 'model_options'))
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
        self.check(self.loaded('src.cli.main', 'src.cli.service', *COMMANDS), COMMAND_MODULES)

    def test_a_command_that_starts_a_run_imports_the_runner_and_the_reader_and_no_more(self):
        self.check(self.loaded('src.cli.main', 'src.cli.service', *COMMANDS, 'src.cli.runner'), RUN_MODULES)

    def test_completion_imports_the_connection_and_no_command_and_no_gi(self):
        # `tureen complete` run whole, its runtime folder one where no daemon is: the lightest path of all.
        with tempfile.TemporaryDirectory(dir=BASES[0]) as base:
            script = ('import io, json, sys\n'
                      'from contextlib import redirect_stdout\n'
                      'from src.cli import main as cli\n'
                      'with redirect_stdout(io.StringIO()):\n'
                      f'    cli.main(["complete", "tools"], "0", runtime={base!r} + "/r", data={base!r} + "/d")\n'
                      'print(json.dumps(sorted(sys.modules)))')
            result = subprocess.run([sys.executable, '-c', script], cwd=ROOT, capture_output=True, text=True,
                                    timeout=60, env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'})
        self.assertEqual(result.returncode, 0, result.stderr)
        found = json.loads(result.stdout.splitlines()[-1])
        self.check(found, COMPLETE_MODULES)
        self.assertNotIn('gi', found)


if __name__ == '__main__':
    unittest.main()
