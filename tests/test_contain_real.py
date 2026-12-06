"""The real sandbox (step 7, WP-176), where it starts: commands run through the runner (`tools.runner.run`) in the
contained form (`tools.contain.form`), each in folders the test made under a temporary folder; and the `shell` tool on it
(WP-177), with no engine.

Skipped, with words, where bubblewrap cannot start: decided by the file `/.flatpak-info` (inside `flatpak build`
bubblewrap cannot start, D2; the suite's runner points `flatpak.in_flatpak` at a file of its own, so the file itself is
read) and by a real start-up check (`contain.check`) in a folder the test made. The temporary folders are made under
`/var/tmp`, which the profile leaves in sight (read-only), not under `/tmp`, which it hides: so that a folder the
sandbox must not write, or a stand-in home folder it must hide, is one it could otherwise see.

What a command tries to write outside its folder is always a new file with a name of its own, in a folder the test made
or under `/usr`, where it fails with a read-only error even if the sandbox did not hold. The stand-in home folder and
data folder are the test's; the real home folder is only hidden (by an empty tmpfs) and counted, never listed or read.
The network is tried only against a listener the test opened on 127.0.0.1, and a Unix socket only against one the
test made in its folder. A link a command makes leads to a folder the test made. Every command ends by itself within 10
seconds, or is ended at its time limit by the runner (`reaper.end`, bubblewrap's one PID); nothing here sends a signal.
"""
import os
import pwd
import shlex
import shutil
import socket
import tempfile
import threading
import time
import unittest
import uuid
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from src.tools import ToolContext, contain, os_shell, paths, runner
from src.tools.contain import Call
from src.tools.paths import Folders, Grant

TEMPORARY = '/var/tmp'
PYTHON = '/usr/bin/python3'
SECONDS = 10.0


def _why_not() -> str:
    """Why the real sandbox cannot be tried here, or ''."""
    if os.path.exists('/.flatpak-info'):
        return 'Inside a Flatpak (as under flatpak build) bubblewrap cannot start (D2)'
    if not os.path.exists(contain.BWRAP):
        return f'{contain.BWRAP} is not installed'
    if not os.access(TEMPORARY, os.W_OK):
        return f'{TEMPORARY} cannot be written, and the tests need a folder the sandbox leaves in sight'
    with tempfile.TemporaryDirectory(prefix='tureen-contain-check-', dir=TEMPORARY) as temp:
        folder, home = os.path.join(temp, 'work'), os.path.join(temp, 'home')
        os.mkdir(folder)
        os.mkdir(home)
        found = contain.check(folder, home)
    if found.mode != contain.CONTAINED:
        return f'bubblewrap cannot start here ({found.cause}): {found.detail}'
    return ''


class Listener:
    """A TCP listener on the host's 127.0.0.1, on a port of its own, counting the connections it accepts."""

    def __init__(self):
        self.socket = socket.socket()
        self.socket.bind(('127.0.0.1', 0))
        self.socket.listen(4)
        self.socket.settimeout(0.1)
        self.port = self.socket.getsockname()[1]
        self.accepted = 0
        self.done = threading.Event()
        self.thread = threading.Thread(target=self._accept, daemon=True)
        self.thread.start()

    def _accept(self):
        while not self.done.is_set():
            try:
                connection, _address = self.socket.accept()
            except OSError:
                continue
            self.accepted += 1
            connection.close()

    def close(self):
        self.done.set()
        self.thread.join(5)
        self.socket.close()


class RealCase(unittest.TestCase):
    """Folders the test made under `TEMPORARY`, and a command run contained in them."""
    why = None

    @classmethod
    def setUpClass(cls):
        if RealCase.why is None:
            RealCase.why = _why_not()
        if RealCase.why:
            raise unittest.SkipTest(RealCase.why)

    def setUp(self):
        self.root = os.path.realpath(tempfile.mkdtemp(prefix='tureen-contain-real-', dir=TEMPORARY))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.work = self.folder('work')
        self.home = self.folder('home')
        Path(self.home, 'marker').write_text('home marker\n')
        self.other = self.folder('other')
        self.docs = self.folder('docs')
        self.data = self.folder('data')
        Path(self.data, 'marker').write_text('data marker\n')
        self.folder('work', '.git')
        Path(self.work, '.git', 'HEAD').write_text('ref: refs/heads/main\n')

    def folder(self, *parts):
        path = os.path.join(self.root, *parts)
        os.makedirs(path, exist_ok=True)
        return path

    def new(self, folder):
        """A name for a file that does not exist, in `folder`: what a command tries to make."""
        path = os.path.join(folder, f'tureen-test-{uuid.uuid4().hex}')
        self.assertFalse(os.path.lexists(path))
        return path

    def run_contained(self, command, grants=None, network=False, hide_home=True, own=None, home=None,
                      seconds=SECONDS) -> runner.Ran:
        folders = Folders(self.work, tuple(grants or (Grant(self.work, 'trusted'),)),
                          (self.data,) if own is None else tuple(own))
        made = contain.form(Call(folders, home or self.home, network=network, hide_home=hide_home))
        return runner.run(command, self.work, form=made, seconds=seconds)


class RealSandboxTests(RealCase):
    def test_a_command_runs_in_its_folder_and_writes_there(self):
        ran = self.run_contained('echo made > made.txt && cat made.txt && pwd')
        self.assertEqual((ran.code, ran.timed_out), (0, False), ran.tail)
        self.assertEqual(ran.tail.split(), ['made', self.work])
        self.assertEqual(Path(self.work, 'made.txt').read_text(), 'made\n')
        self.assertEqual(ran.where, 'in a sandbox with no network')

    def test_it_cannot_read_the_home_folder(self):
        marker = os.path.join(self.home, 'marker')
        ran = self.run_contained(f'cat {shlex.quote(marker)}; ls -A {shlex.quote(self.home)} | wc -l')
        self.assertNotIn('home marker', ran.tail)
        self.assertEqual(ran.tail.split()[-1], '0')
        # The control: with the home folder shown, it is read.
        ran = self.run_contained(f'cat {shlex.quote(marker)}', hide_home=False)
        self.assertEqual((ran.code, ran.tail), (0, 'home marker\n'))

    def test_the_real_home_folder_is_empty_inside(self):
        real = os.path.realpath(pwd.getpwuid(os.getuid()).pw_dir)
        if not os.path.isdir(real) or real in ('/', self.root) or self.root.startswith(real + '/'):
            self.skipTest('The real home folder cannot be hidden apart from the test\'s folders here')
        # Only the count of entries is taken.
        ran = self.run_contained(f'ls -A {shlex.quote(real)} | wc -l', home=real)
        self.assertEqual((ran.code, ran.tail.strip()), (0, '0'))

    def test_it_cannot_write_outside_its_folder(self):
        for folder in (self.other, '/usr'):
            with self.subTest(folder=folder):
                target = self.new(folder)
                ran = self.run_contained(f'touch {shlex.quote(target)}')
                self.assertNotEqual(ran.code, 0)
                self.assertIn('Read-only file system', ran.tail)
                self.assertFalse(os.path.lexists(target))

    def test_it_cannot_write_git(self):
        target = self.new(os.path.join(self.work, '.git'))
        ran = self.run_contained(f'touch {shlex.quote(target)}; mv .git .git-moved')
        self.assertIn('Read-only file system', ran.tail)
        self.assertFalse(os.path.lexists(target))
        self.assertFalse(os.path.lexists(os.path.join(self.work, '.git-moved')))
        self.assertEqual(Path(self.work, '.git', 'HEAD').read_text(), 'ref: refs/heads/main\n')

    def test_it_cannot_write_a_bare_repository_found_or_recorded(self):
        found = self.folder('work', 'remote.git')
        Path(found, 'HEAD').write_text('ref: refs/heads/main\n')
        self.folder('work', 'remote.git', 'objects')
        self.folder('work', 'remote.git', 'refs')
        recorded = self.folder('work', 'kept')
        grants = (Grant(self.work, 'trusted', bare=(recorded,)),)
        for bare in (found, recorded):
            with self.subTest(bare=bare):
                target = self.new(bare)
                ran = self.run_contained(f'touch {shlex.quote(target)} {shlex.quote(bare)}/.git', grants=grants)
                self.assertIn('Read-only file system', ran.tail)
                self.assertFalse(os.path.lexists(target))
                self.assertFalse(os.path.lexists(os.path.join(bare, '.git')))
        # The control: a plain folder beside them is written.
        ran = self.run_contained('mkdir plain && touch plain/x', grants=grants)
        self.assertEqual(ran.code, 0, ran.tail)

    def test_a_read_only_folder_cannot_be_written(self):
        target = self.new(self.docs)
        ran = self.run_contained(f'ls {shlex.quote(self.docs)} && touch {shlex.quote(target)}',
                                 grants=(Grant(self.work, 'trusted'), Grant(self.docs, 'read_only')))
        self.assertIn('Read-only file system', ran.tail)
        self.assertFalse(os.path.lexists(target))

    def test_the_network_is_off_and_on_by_the_folder(self):
        if not os.path.exists(PYTHON):
            self.skipTest(f'{PYTHON} is not installed')
        listener = Listener()
        self.addCleanup(listener.close)
        connect = (f'{PYTHON} -c "import socket\ntry:\n socket.create_connection((\'127.0.0.1\', {listener.port}), 3)'
                   f'\n print(\'connected\')\nexcept OSError as error:\n print(type(error).__name__)"')
        ran = self.run_contained(f'cut -d: -f1 /proc/net/dev | tail -n +3 | tr -d " "; {connect}')
        self.assertEqual(ran.tail.split(), ['lo', 'ConnectionRefusedError'])
        self.assertEqual(listener.accepted, 0)
        ran = self.run_contained(connect, network=True)
        self.assertEqual(ran.tail.split(), ['connected'])
        self.assertTrue(ran.where.startswith('in a sandbox with the network on'))
        deadline = time.monotonic() + 5
        while listener.accepted < 1 and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertEqual(listener.accepted, 1)

    def test_tureens_data_cannot_be_seen_even_inside_a_granted_folder(self):
        marker = os.path.join(self.data, 'marker')
        ran = self.run_contained(f'cat {shlex.quote(marker)}; ls -A {shlex.quote(self.data)} | wc -l')
        self.assertNotIn('data marker', ran.tail)
        self.assertEqual(ran.tail.split()[-1], '0')
        inside = self.folder('work', 'state')
        Path(inside, 'marker').write_text('data marker\n')
        # Inside a read-only folder of the run it is hidden; a writable one that holds it is refused (point 2b).
        ran = self.run_contained('cat state/marker; ls -A state | wc -l', own=(inside,),
                                 grants=(Grant(self.work, 'read_only'),))
        self.assertNotIn('data marker', ran.tail)
        self.assertEqual(ran.tail.split()[-1], '0')
        with self.assertRaises(contain.Refused) as raised:
            self.run_contained('cat state/marker', own=(inside,))
        self.assertEqual(raised.exception.reason, contain.OWN)
        # The control: not one of Tureen's own folders, it is read.
        ran = self.run_contained(f'cat {shlex.quote(marker)}', own=())
        self.assertEqual((ran.code, ran.tail), (0, 'data marker\n'))

    def test_no_session_bus_is_in_sight(self):
        bus = f'/run/user/{os.getuid()}/bus'
        ran = self.run_contained(f'test -z "$DBUS_SESSION_BUS_ADDRESS" && test ! -e {bus} && test ! -e /run/user '
                                 '&& echo none')
        self.assertEqual((ran.code, ran.tail), (0, 'none\n'))

    def test_a_command_that_starts_children_is_ended_whole_at_its_time_limit(self):
        """Its children are short sleeps that would each write a marker after 3 seconds; ended with bubblewrap's
        one PID, none is left to write it."""
        late = [os.path.join(self.work, name) for name in ('late-a', 'late-b', 'late-c')]
        ran = self.run_contained(f'(sleep 3; touch {late[0]}) & (setsid sh -c "sleep 3; touch {late[1]}") & '
                                 f'sh -c "sleep 3; touch {late[2]}" & sleep 9', seconds=1)
        self.assertTrue(ran.timed_out)
        self.assertEqual(ran.left, ())
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not any(os.path.exists(path) for path in late):
            time.sleep(0.1)
        self.assertEqual([path for path in late if os.path.exists(path)], [])

    def test_a_file_linked_from_outside_cannot_be_written_through(self):
        store = self.folder('store')
        Path(store, 'lib.js').write_text('kept\n')
        self.folder('work', 'vendor')
        os.link(os.path.join(store, 'lib.js'), os.path.join(self.work, 'vendor', 'lib.js'))
        Path(self.work, 'mine.js').write_text('mine\n')
        ran = self.run_contained('echo changed >> vendor/lib.js; echo changed >> mine.js')
        self.assertIn('Read-only file system', ran.tail)
        self.assertEqual(Path(store, 'lib.js').read_text(), 'kept\n')
        self.assertEqual(Path(self.work, 'mine.js').read_text(), 'mine\nchanged\n')

    def test_over_the_ceiling_the_folder_is_refused_in_words_and_nothing_starts(self):
        store = self.folder('store')
        for number in range(contain.MOST_BINDS + 1):
            Path(store, f'f{number}').write_text('kept\n')
            os.link(os.path.join(store, f'f{number}'), os.path.join(self.work, f'f{number}'))
        Path(self.work, 'mine').write_text('mine\n')
        with self.assertRaises(contain.Refused) as raised:
            self.run_contained('touch started')
        self.assertEqual(raised.exception.reason, contain.TOO_LINKED)
        self.assertIn(f'Commands cannot run in {self.work}', str(raised.exception))
        self.assertFalse(os.path.exists(os.path.join(self.work, 'started')))

    def test_a_nested_grant_replaced_by_a_link_is_refused_and_nothing_starts(self):
        """Point 2a: a writable folder p with a nested grant p/a/x; a first command moves p/a away and leaves at p/a/x
        a link to another folder the test made, outside the grants; the next command is refused before it starts,
        and that folder is unchanged."""
        top = self.folder('p')
        nested = self.folder('p', 'a', 'x')
        outside = self.folder('outside')
        Path(outside, 'kept').write_text('kept\n')
        before = sorted(os.listdir(outside))
        grants = (Grant(top, 'trusted'), Grant(nested, 'trusted'))
        folders = Folders(top, grants, (self.data,))
        made = contain.form(Call(folders, self.home))
        ran = runner.run(f'mv a a-moved && mkdir a && ln -s {shlex.quote(outside)} a/x && echo moved', top,
                         form=made, seconds=SECONDS)
        self.assertEqual((ran.code, ran.tail), (0, 'moved\n'))
        self.assertTrue(os.path.islink(nested))
        with self.assertRaises(contain.Refused) as raised:
            contain.form(Call(folders, self.home))
        self.assertEqual(raised.exception.reason, contain.CHANGED)
        self.assertIn(nested, str(raised.exception))
        self.assertIn('a link stands in its place', raised.exception.sentence)
        self.assertEqual(sorted(os.listdir(outside)), before)
        self.assertEqual(Path(outside, 'kept').read_text(), 'kept\n')

    def test_a_unix_socket_in_its_folders_is_covered(self):
        """Point 5, measured: bubblewrap binds /dev/null over a socket file the test made; a connect inside then fails,
        the listener accepts nothing, and the socket can be neither removed nor renamed."""
        if not os.path.exists(PYTHON):
            self.skipTest(f'{PYTHON} is not installed')
        path = os.path.join(self.work, 'service.sock')
        listener = socket.socket(socket.AF_UNIX)
        self.addCleanup(listener.close)
        listener.bind(path)
        listener.listen(1)
        listener.settimeout(0.1)
        ran = self.run_contained(f'{PYTHON} -c "import socket\ntry:\n socket.socket(socket.AF_UNIX).connect('
                                 f'\'service.sock\')\n print(\'connected\')\nexcept OSError as error:\n '
                                 f'print(type(error).__name__)"; rm -f service.sock; mv service.sock moved.sock')
        self.assertIn('ConnectionRefusedError', ran.tail)
        self.assertNotIn('connected', ran.tail.split())
        self.assertIn('1 Unix socket in its folders covered', ran.where)
        with self.assertRaises(OSError):
            listener.accept()
        self.assertTrue(os.path.exists(path))
        self.assertFalse(os.path.lexists(os.path.join(self.work, 'moved.sock')))


class SecretFileTests(RealCase):
    """WP-191 in the real sandbox: files that may hold secrets, written by the test with made-up content, covered in the
    folder the test made; the ordinary file beside them read. What a command sees of one, and that it can neither
    remove, rename nor replace it, nor uncover it by renaming a folder above it."""

    MADE_UP = 'MADE-UP-VALUE-'

    def setUp(self):
        super().setUp()
        self.values = {}
        for name in ('.env', 'sub/deploy.key', '.ssh/id_rsa', 'prod.pem', 'settings.txt'):
            self.values[name] = self.MADE_UP + name.replace('/', '-')
            path = Path(self.work, name)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(self.values[name] + '\n')
        Path(self.work, 'plain.txt').write_text('plain text\n')
        os.link(os.path.join(self.work, 'prod.pem'), os.path.join(self.work, 'sub', 'notes.txt'))
        os.symlink('settings.txt', os.path.join(self.work, 'link.env'))
        os.symlink('.env', os.path.join(self.work, 'to-env'))

    def assertNothingRead(self, ran):
        self.assertNotIn(self.MADE_UP, ran.tail)

    def test_a_covered_file_cannot_be_read_and_the_ordinary_one_beside_it_is(self):
        ran = self.run_contained('cat plain.txt; for f in .env sub/deploy.key sub/notes.txt link.env to-env '
                                 'settings.txt .ssh/id_rsa prod.pem; do cat "$f"; done; ls -A .ssh | wc -l')
        print('\nWP-191 cat:', repr(ran.tail))
        self.assertNothingRead(ran)
        self.assertEqual(ran.tail.splitlines()[0], 'plain text')
        self.assertEqual(ran.tail.count('Permission denied'), 7)
        self.assertIn('.ssh/id_rsa: No such file or directory', ran.tail)
        self.assertEqual(ran.tail.split()[-1], '0')

    def test_what_a_covered_file_looks_like(self):
        ran = self.run_contained('stat -c "%n %F %s" .env sub/deploy.key .ssh; echo x > .env; echo "write $?"; '
                                 'touch .ssh/made; echo "touch $?"; wc -c < .env; echo "wc $?"')
        print('\nWP-191 stat:', repr(ran.tail))
        self.assertNothingRead(ran)
        self.assertIn('.env character special file 0', ran.tail)
        self.assertIn('sub/deploy.key character special file 0', ran.tail)
        self.assertIn('.ssh directory', ran.tail)
        self.assertIn('write 2', ran.tail)
        self.assertIn('Read-only file system', ran.tail)
        self.assertFalse(os.path.lexists(os.path.join(self.work, '.ssh', 'made')))
        self.assertEqual(Path(self.work, '.env').read_text(), self.values['.env'] + '\n')

    def test_it_cannot_be_removed_renamed_or_replaced(self):
        ran = self.run_contained('rm -f .env; mv .env moved.env; echo other > other.txt; mv -f other.txt .env; '
                                 'ln -f other.txt sub/deploy.key; cp other.txt prod.pem; ln .env hard.env; '
                                 'rm -rf .ssh; umount .env; cat .env')
        print('\nWP-191 remove:', repr(ran.tail))
        self.assertNothingRead(ran)
        self.assertIn('Device or resource busy', ran.tail)
        for name, value in self.values.items():
            self.assertEqual(Path(self.work, name).read_text(), value + '\n', name)
        for made in ('moved.env', 'hard.env'):
            self.assertFalse(os.path.lexists(os.path.join(self.work, made)))

    def test_renaming_a_folder_above_it_does_not_uncover_it(self):
        ran = self.run_contained('mv sub sub2 && echo moved && cat sub2/deploy.key sub2/notes.txt; ls sub2; '
                                 'mkdir -p a && mv .ssh a/keys; cp -r sub2 sub3; cat sub3/deploy.key')
        print('\nWP-191 rename:', repr(ran.tail))
        self.assertNothingRead(ran)
        self.assertIn('moved', ran.tail)
        self.assertIn('sub2/deploy.key: Permission denied', ran.tail)
        # The rename was real, outside too; the next command's walk covers the file where it is now.
        self.assertTrue(os.path.isdir(os.path.join(self.work, 'sub2')))
        ran = self.run_contained('cat sub2/deploy.key; cat sub2/notes.txt')
        self.assertNothingRead(ran)
        self.assertEqual(Path(self.work, 'sub2', 'deploy.key').read_text(), self.values['sub/deploy.key'] + '\n')

    def test_a_nested_namespace_cannot_uncover_it(self):
        if not shutil.which('unshare'):
            self.skipTest('unshare is not installed')
        ran = self.run_contained('unshare -Urm sh -c "umount .env; cat .env"; echo "unshare $?"')
        print('\nWP-191 unshare:', repr(ran.tail))
        self.assertNothingRead(ran)

    def test_with_the_folder_s_switch_on_they_are_read(self):
        ran = self.run_contained('cat .env sub/deploy.key .ssh/id_rsa',
                                 grants=(Grant(self.work, 'trusted', show_secrets=True),))
        self.assertEqual(ran.code, 0, ran.tail)
        for name in ('.env', 'sub/deploy.key', '.ssh/id_rsa'):
            self.assertIn(self.values[name], ran.tail)

    def test_in_a_read_only_folder_too(self):
        ran = self.run_contained('cat plain.txt .env', grants=(Grant(self.work, 'read_only'),))
        self.assertNothingRead(ran)
        self.assertIn('plain text', ran.tail)


class ShellToolTests(unittest.TestCase):
    """The `shell` tool (WP-177) on the real profile, with no engine: its `run` called with a context the test made,
    the mode contained as the daemon would decide it, the home folder the test's own."""

    @classmethod
    def setUpClass(cls):
        if RealCase.why is None:
            RealCase.why = _why_not()
        if RealCase.why:
            raise unittest.SkipTest(RealCase.why)

    def setUp(self):
        self.root = os.path.realpath(tempfile.mkdtemp(prefix='tureen-contain-shell-', dir=TEMPORARY))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.work, self.home, self.other, self.data = (os.path.join(self.root, name)
                                                       for name in ('work', 'home', 'other', 'data'))
        for folder in (self.work, self.home, self.other, self.data):
            os.mkdir(folder)
        Path(self.home, 'marker').write_text('home marker\n')
        home = patch.object(paths, 'home_folder', return_value=self.home)
        home.start()
        self.addCleanup(home.stop)
        self.tool = os_shell.Shell(lambda: contain.Check(contain.CONTAINED))
        self.context = ToolContext(profile='tab', settings={},
                                   folders=Folders(self.work, (Grant(self.work, 'ask'),), (self.data,)))

    def run_tool(self, command):
        risk = self.tool.risk({'command': command}, self.context)
        self.assertEqual((risk.contained, risk.network, risk.ask_every), (True, False, False))
        return self.tool.run({'command': command}, replace(self.context, risk=risk), None)

    def test_a_command_runs_contained_in_its_folder_and_sees_no_home_folder(self):
        found = self.run_tool(f'echo inside; pwd; ls -A {shlex.quote(self.home)} | wc -l')
        self.assertIsNone(found.error, found.error)
        self.assertIn(f'It ran {contain.NO_NETWORK}, in {self.work}', found.summary)
        self.assertEqual(found.summary.splitlines()[-3:], ['inside', self.work, '0'])
        self.assertEqual((found.facts['contained'], found.facts['where']), (True, contain.NO_NETWORK))

    def test_a_command_is_told_what_was_hidden_and_the_result_counts_it(self):
        Path(self.work, '.env').write_text('MADE-UP-VALUE\n')
        Path(self.work, 'keys').mkdir()
        Path(self.work, 'keys', 'server.key').write_text('MADE-UP-VALUE\n')
        found = self.run_tool('cat .env keys/server.key')
        self.assertEqual(found.code, 'exit')
        self.assertNotIn('MADE-UP-VALUE', found.error)
        self.assertIn('2 files that may hold secrets were hidden from the command: opening one fails with "Permission '
                      'denied"', found.error)
        self.assertIn('Hidden: .env, keys/server.key.', found.error)
        self.assertEqual(found.facts['covered'], 2)

    def test_a_command_cannot_write_outside_its_folder(self):
        target = os.path.join(self.other, 'made-outside.txt')
        found = self.run_tool(f'touch {shlex.quote(target)}')
        self.assertEqual(found.code, 'exit')
        self.assertIn('Read-only file system', found.error)
        self.assertFalse(os.path.lexists(target))


if __name__ == '__main__':
    unittest.main()
