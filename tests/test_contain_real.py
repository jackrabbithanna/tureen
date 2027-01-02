"""The real sandbox (step 7, WP-176), where it starts: commands run through the runner (`tools.runner.run`) in the
contained form (`tools.contain.form`), each in folders the test made under a temporary folder; the `shell` tool on it
(WP-177), with no engine; and the scripted MCP server (`tests/mcp_server_script.py`, the only server started)
contained through the client's own start (`mcp.client.Connection`, WP-188), its log in the test's data folder.

Skipped, with words, where bubblewrap cannot start: decided by the file `/.flatpak-info` (inside `flatpak build`
bubblewrap cannot start, D2; the suite's runner points `flatpak.in_flatpak` at a file of its own, so the file itself is
read) and by a real start-up check (`contain.check`) in a folder the test made. The temporary folders are made under
`/var/tmp`, which the profile leaves in sight (read-only), not under `/tmp`, which it hides: so that a folder the
sandbox must not write, or a stand-in home folder it must hide, is one it could otherwise see.

What a command tries to write outside its folder is always a new file with a name of its own, in a folder the test made
or under `/usr`, where it fails with a read-only error even if the sandbox did not hold. The stand-in home folder and
data folder are the test's; the real home folder is only hidden (by an empty tmpfs) and counted, never listed or read.
The network is tried only against a listener the test opened on 127.0.0.1, on a port the kernel chose, an abstract
Unix socket the test made with a random name, and a Unix socket the test made in its folder; a command's own listeners
are its own, inside the sandbox. A link a command makes leads to a folder the test made. Every command ends by itself within 10
seconds, or is ended at its time limit by the runner (`reaper.end`, bubblewrap's one PID); nothing here sends a signal.
"""
import json
import os
import pwd
import shlex
import shutil
import socket
import tempfile
import threading
import statistics
import subprocess
import time
import unittest
import uuid
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from src.engine import reaper
from src.mcp import client as mcp_client
from src.settings_registry import NETWORK_PORTS
from src.tools import ToolContext, contain, os_shell, paths, runner
from src.tools.contain import Call
from src.tools.paths import Folders, Grant

TEMPORARY = '/var/tmp'
PYTHON = '/usr/bin/python3'
SECONDS = 10.0
SCRIPT = str(Path(__file__).resolve().parent / 'mcp_server_script.py')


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


class AbstractListener(Listener):
    """An abstract Unix socket listener with a random name, counting the connections it accepts."""

    def __init__(self):
        self.name = f'tureen-test-{uuid.uuid4().hex}'
        self.socket = socket.socket(socket.AF_UNIX)
        self.socket.bind('\0' + self.name)
        self.socket.listen(4)
        self.socket.settimeout(0.1)
        self.accepted = 0
        self.done = threading.Event()
        self.thread = threading.Thread(target=self._accept, daemon=True)
        self.thread.start()


def probe(*targets) -> str:
    """A command that tries each target, `('tcp', port)` on 127.0.0.1 or `('abstract', name)`, and prints `ok` or
    the errno of its connect, one line each, by a short Python run with no site."""
    lines = ['import socket', 'def t(family, address):', ' s = socket.socket(family)', ' s.settimeout(3)',
             ' try:', '  s.connect(address)', '  print("ok")', ' except OSError as error:', '  print(error.errno)',
             ' s.close()']
    for kind, value in targets:
        lines.append(f't(socket.AF_INET, ("127.0.0.1", {int(value)}))' if kind == 'tcp'
                     else f't(socket.AF_UNIX, "\\0" + {value!r})')
    return f'{PYTHON} -I -S -c {shlex.quote(chr(10).join(lines))}'


def counted(listener, least, seconds=5.0):
    deadline = time.monotonic() + seconds
    while listener.accepted < least and time.monotonic() < deadline:
        time.sleep(0.05)
    return listener.accepted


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
                      seconds=SECONDS, rules=contain.Rules(), variables=None, places=(), skills=()) -> runner.Ran:
        folders = Folders(self.work, tuple(grants or (Grant(self.work, 'trusted'),)),
                          (self.data,) if own is None else tuple(own))
        made = contain.form(Call(folders, home or self.home, network=network, hide_home=hide_home, rules=rules,
                                 places=tuple(places), skills=tuple(skills)))
        return runner.run(command, self.work, form=made, seconds=seconds, variables=variables)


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

    def test_it_sees_the_skills_shown_and_no_other_and_changes_none(self):
        """WP-301. The script is two lines of `sh` the test writes, gone with its folder."""
        kept = {'library': ('data', 'skills'), 'system': ('etc', 'codex', 'skills'), 'further': ('more',),
                'home': ('home', '.agents', 'skills')}
        places = [self.folder(*parts) for name, parts in kept.items() if name != 'library']
        for name, parts in kept.items():
            for skill in ('shown', 'other'):
                script = os.path.join(self.folder(*parts, skill), 'say.sh')
                Path(script).write_text('#!/bin/sh\necho ran\n')
                os.chmod(script, 0o700)
        for name, parts in kept.items():
            for hide_home in (True, False):
                shown, other = (os.path.join(self.root, *parts, skill) for skill in ('shown', 'other'))
                given = {'places': places, 'skills': [shown], 'hide_home': hide_home}
                with self.subTest(place=name, hide_home=hide_home):
                    ran = self.run_contained(shlex.quote(os.path.join(shown, 'say.sh')), **given)
                    self.assertEqual((ran.code, ran.tail), (0, 'ran\n'))
                    ran = self.run_contained(f'ls {shlex.quote(os.path.dirname(shown))}; ls {shlex.quote(other)}', **given)
                    self.assertEqual(ran.tail.splitlines()[0], 'shown')
                    self.assertIn('No such file', ran.tail)
                    ran = self.run_contained(f'echo x >> {shlex.quote(shown)}/say.sh; touch {shlex.quote(shown)}/new',
                                             **given)
                    self.assertEqual(ran.tail.count('Read-only file system'), 2, ran.tail)
                    self.assertEqual(os.listdir(shown), ['say.sh'])

    def test_it_reads_a_folder_of_skills_in_its_folder_and_cannot_write_there(self):
        skills = self.folder('work', '.agents', 'skills')
        Path(skills, 'kept').write_text('kept\n')
        ran = self.run_contained('cat .agents/skills/kept; touch .agents/skills/new; mv .agents .moved || echo stayed; '
                                 'rm -rf .agents/skills; touch .agents/other beside')
        self.assertTrue(ran.tail.startswith('kept\n'), ran.tail)
        self.assertIn('Read-only file system', ran.tail)
        self.assertIn('stayed', ran.tail)
        self.assertEqual((os.listdir(skills), Path(skills, 'kept').read_text()), (['kept'], 'kept\n'))
        self.assertEqual(sorted(os.listdir(os.path.join(self.work, '.agents'))), ['other', 'skills'])
        self.assertTrue(os.path.exists(os.path.join(self.work, 'beside')))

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

    def test_tureen_s_socket_is_not_in_sight_and_is_reached_by_a_command_that_is_not_contained(self):
        """So no contained command asks the daemon anything (WP-473). The socket is the test's, in a runtime folder of its own."""
        runtime = self.folder('runtime')
        path = os.path.join(runtime, 's')
        line = f'{PYTHON} -I -S -c {shlex.quote(f"import socket; socket.socket(socket.AF_UNIX).connect({path!r}); print(7)")}'
        with socket.socket(socket.AF_UNIX) as listening:
            listening.bind(path)
            listening.listen(4)
            ran = self.run_contained(line, own=(self.data, runtime))
            self.assertNotEqual(ran.code, 0)
            self.assertNotIn('7\n', ran.tail.splitlines(keepends=True))
            self.assertIn('No such file or directory', ran.tail)
            plain = runner.run(line, self.work, seconds=SECONDS)
            self.assertEqual((plain.code, plain.tail), (0, '7\n'))
        # Nor is the folder a login's runtime folder is in.
        self.assertEqual(self.run_contained('ls -A /run/user 2>/dev/null | wc -l').tail, '0\n')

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


class NetworkRuleTests(RealCase):
    """The Landlock rules under bubblewrap with the network on (WP-192), on this kernel: against the test's own two
    loopback listeners on ports the kernel chose (one put in the list of ports, one not), its own abstract socket, and
    a command's own sockets inside; each refusal with its control. The list of ports is a parameter, since a port
    below 1024 cannot be listened on here."""

    def setUp(self):
        super().setUp()
        self.abi = contain.System().landlock_abi()
        if self.abi < contain.LANDLOCK_SCOPED:
            self.skipTest(f'the kernel has Landlock ABI {self.abi}, below {contain.LANDLOCK_SCOPED}')
        if not os.path.exists(PYTHON):
            self.skipTest(f'{PYTHON} is not installed')

    def rules(self, ports):
        found = contain.network_rules(self.abi, list(ports), (self.root, self.home))
        self.assertTrue(found.active, found)
        return found

    def networked(self, command, ports=(), rules=None, seconds=SECONDS) -> runner.Ran:
        return self.run_contained(command, network=True, seconds=seconds,
                                  rules=self.rules(ports) if rules is None else rules)

    def listen(self, kind=Listener):
        listener = kind()
        self.addCleanup(listener.close)
        return listener

    def test_a_port_not_in_the_list_is_refused_and_one_in_it_is_reached(self):
        out, allowed = self.listen(), self.listen()
        ran = self.networked(probe(('tcp', out.port), ('tcp', allowed.port)), ports=[allowed.port])
        self.assertEqual((ran.code, ran.tail.split()), (0, ['13', 'ok']), ran.tail)  # EACCES, "Permission denied"
        self.assertEqual((counted(allowed, 1), out.accepted), (1, 0))
        self.assertIn(f'may go only to port {allowed.port}, on any computer', ran.where)
        # The control: the same probe with the other port in the list.
        ran = self.networked(probe(('tcp', out.port), ('tcp', allowed.port)), ports=[out.port])
        self.assertEqual(ran.tail.split(), ['ok', '13'])
        self.assertEqual((counted(out, 1), allowed.accepted), (1, 1))

    def test_an_abstract_socket_outside_is_refused_and_reached_without_the_rules(self):
        outside = self.listen(AbstractListener)
        ran = self.networked(probe(('abstract', outside.name)))
        self.assertEqual((ran.code, ran.tail.split()), (0, ['1']), ran.tail)  # EPERM
        self.assertEqual(outside.accepted, 0)
        # The control: the network on and no Landlock rules (the setting's machinery bypassed), the probe reaches it.
        ran = self.run_contained(probe(('abstract', outside.name)), network=True)
        self.assertEqual(ran.tail.split(), ['ok'])
        self.assertEqual(counted(outside, 1), 1)

    def test_an_empty_list_keeps_abstract_sockets_out_and_lets_every_port_through(self):
        outside, tcp = self.listen(AbstractListener), self.listen()
        ran = self.networked(probe(('abstract', outside.name), ('tcp', tcp.port)), ports=[])
        self.assertEqual(ran.tail.split(), ['1', 'ok'])
        self.assertEqual((outside.accepted, counted(tcp, 1)), (0, 1))

    def test_a_command_s_own_sockets_inside(self):
        """A command may listen; its own path and abstract sockets are reached; its own TCP listener is not, on a
        port not in the list. A socket the test made in the folder is covered (WP-176), with or without the rules."""
        path = os.path.join(self.work, 'service.sock')
        listener = socket.socket(socket.AF_UNIX)
        self.addCleanup(listener.close)
        listener.bind(path)
        listener.listen(1)
        own = '\n'.join([
            'import os, socket', 'def t(family, address):', ' s = socket.socket(family)', ' s.settimeout(3)',
            ' try:', '  s.connect(address)', '  print("ok")', ' except OSError as error:', '  print(error.errno)',
            ' s.close()',
            'tcp = socket.socket(); tcp.bind(("127.0.0.1", 0)); tcp.listen(1); print("listening")',
            'here = socket.socket(socket.AF_UNIX); here.bind("own.sock"); here.listen(1)',
            'name = "\\0tureen-own-%d" % os.getpid()',
            'mine = socket.socket(socket.AF_UNIX); mine.bind(name); mine.listen(1)',
            't(socket.AF_INET, tcp.getsockname()); t(socket.AF_UNIX, "own.sock"); t(socket.AF_UNIX, name)',
            't(socket.AF_UNIX, "service.sock")'])
        ran = self.networked(f'{PYTHON} -I -S -c {shlex.quote(own)}', ports=[22, 53, 80, 443])
        self.assertEqual((ran.code, ran.tail.split()), (0, ['listening', '13', 'ok', 'ok', '111']), ran.tail)

    def test_the_command_s_exit_output_children_and_signals_are_its_own(self):
        """Its exit code and output, as without the rules; it signals its own child; with the rules, signals are
        scoped too, so the one process outside its domain it could see, bubblewrap's own process 1 inside the
        sandbox's PID namespace, cannot be reached (`kill -0`: a look, no signal is sent)."""
        command = ('echo out; echo err >&2; sleep 5 & k=$!; kill $k; wait $k; echo "child=$?"; '
                   'kill -0 1 2>/dev/null; echo "outside=$?"; exit 7')
        plain = self.run_contained(command, network=True)
        ran = self.networked(command, ports=[443])
        for each in (plain, ran):
            self.assertEqual((each.code, each.signal, each.timed_out, each.left), (7, None, False, ()))
        self.assertEqual(plain.tail.split(), ['out', 'err', 'Terminated', 'child=143', 'outside=0'])
        self.assertEqual(ran.tail.split(), ['out', 'err', 'Terminated', 'child=143', 'outside=1'])

    def test_what_the_command_is_given_is_unchanged(self):
        """The environment (with `LANG=C`, where Python would add `LC_CTYPE` to its own), the signals ignored and
        blocked, the open descriptors, the folder it starts in, and files: no file rule is put on, so a file moves and
        links across folders as without the rules."""
        look = ('env | sort; grep -E "SigIgn|SigBlk|NoNewPrivs" /proc/self/status; ls /proc/self/fd | tr "\\n" " "; '
                'echo; pwd; yes | head -n 1; mkdir -p a b; echo x > a/f; mv a/f b/f && ln b/f a/g && echo moved; '
                'rm -rf a b')
        variables = {**runner.environment(None, None)[0], 'LANG': 'C'}
        plain = self.run_contained(look, network=True, variables=variables)
        ruled = self.run_contained(look, network=True, variables=variables, rules=self.rules([443]))
        self.assertEqual((plain.code, ruled.code), (0, 0), ruled.tail)
        self.assertEqual(ruled.tail, plain.tail)
        self.assertNotIn('LC_CTYPE', ruled.tail)
        self.assertIn('SigIgn:\t0000000000000000', ruled.tail)
        self.assertIn('moved', ruled.tail.split())

    def test_the_time_limit_still_ends_everything(self):
        late = [os.path.join(self.work, name) for name in ('late-a', 'late-b', 'late-c')]
        ran = self.networked(f'(sleep 3; touch {late[0]}) & (setsid sh -c "sleep 3; touch {late[1]}") & '
                             f'sh -c "sleep 3; touch {late[2]}" & sleep 9', ports=[443], seconds=1)
        self.assertTrue(ran.timed_out)
        self.assertEqual(ran.left, ())
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not any(os.path.exists(path) for path in late):
            time.sleep(0.1)
        self.assertEqual([path for path in late if os.path.exists(path)], [])

    def test_the_launcher_fails_closed(self):
        """A rule the kernel refuses (a port past 65535), a scope it does not know (a forged bit) and a spec it
        cannot read: each prints the launcher's one line, exits 125 and runs nothing."""
        python = contain.interpreter((self.root, self.home))
        marker = os.path.join(self.work, 'ran')
        for name, rules, scopes in (
                ('a refused rule', contain.Rules(True, (70000,), python, True), contain.LANDLOCK_SCOPES),
                ('a forged scope', contain.Rules(True, (443,), python, True), 1 << 20)):
            with self.subTest(name=name), patch.object(contain, 'LANDLOCK_SCOPES', scopes):
                ran = self.networked(f'touch {shlex.quote(marker)}', rules=rules)
                self.assertEqual(ran.code, contain.LAUNCHER_FAILED, ran.tail)
                self.assertTrue(contain.failed_closed(ran.code, ran.tail), ran.tail)
                self.assertIn('Invalid argument', ran.tail)
                self.assertFalse(os.path.lexists(marker))
        with patch.object(contain.Rules, 'spec', lambda _self: 'x'):
            ran = self.networked(f'touch {shlex.quote(marker)}', ports=[443])
        self.assertTrue(contain.failed_closed(ran.code, ran.tail), ran.tail)
        self.assertFalse(os.path.lexists(marker))

    def test_the_cost_of_the_launcher(self):
        """The median of 20 starts of `sh -c true`, with the network on, with and without the rules, from the start
        to its end (looked at every half millisecond: the runner looks only every 50); printed."""
        times: dict = {'without': [], 'with': []}
        rules = self.rules([22, 53, 80, 443])
        folders = Folders(self.work, (Grant(self.work, 'trusted'),), (self.data,))
        fronts = {name: contain.form(Call(folders, self.home, network=True, rules=given)).front
                  for name, given in (('without', contain.Rules()), ('with', rules))}
        for _round in range(20):
            for name, front in fronts.items():
                began = time.monotonic()
                child = reaper.spawn([*front, 'true'], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL, cwd=self.work, start_new_session=True)
                while reaper.poll(child) is None and time.monotonic() - began < SECONDS:
                    time.sleep(0.0005)
                if child.returncode is None:
                    reaper.end(child)
                self.assertEqual(child.returncode, 0)
                times[name].append((time.monotonic() - began) * 1000)
        medians = {name: statistics.median(found) for name, found in times.items()}
        print(f'\nWP-192 cost: median of 20 starts of true, network on: without the rules '
              f'{medians["without"]:.1f} ms, with them {medians["with"]:.1f} ms '
              f'(+{medians["with"] - medians["without"]:.1f} ms)')
        self.assertLess(medians['with'], 5000)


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

    def networked_tool(self, command, port, abi=None):
        abi = contain.System().landlock_abi() if abi is None else abi
        if abi < contain.LANDLOCK_SCOPED or not os.path.exists(PYTHON):
            self.skipTest(f'the kernel has Landlock ABI {abi}, or {PYTHON} is not installed')
        tool = os_shell.Shell(lambda: contain.Check(contain.CONTAINED, landlock=abi))
        context = replace(self.context, settings={NETWORK_PORTS: [port]},
                          folders=Folders(self.work, (Grant(self.work, 'ask', network=True),), (self.data,)))
        risk = tool.risk({'command': command}, context)
        self.assertEqual((risk.contained, risk.network), (True, True))
        return tool.run({'command': command}, replace(context, risk=risk), None)

    def test_with_the_network_on_the_result_names_the_ports_once(self):
        listener, other = Listener(), Listener()
        self.addCleanup(listener.close)
        self.addCleanup(other.close)
        found = self.networked_tool(probe(('tcp', other.port), ('tcp', listener.port)), listener.port)
        self.assertIsNone(found.error, found.error)
        self.assertEqual(found.summary.splitlines()[-2:], ['13', 'ok'])
        self.assertEqual(found.summary.count(f'may go only to port {listener.port}'), 1)
        self.assertEqual(found.facts['where'], contain.network_where(
            contain.network_rules(contain.System().landlock_abi(), [listener.port], (self.root,))))

    def test_where_the_rules_cannot_be_put_on_nothing_runs_and_the_result_says_so(self):
        marker = os.path.join(self.work, 'ran')
        with patch.object(contain, 'LANDLOCK_SCOPES', 1 << 20):
            found = self.networked_tool(f'touch {shlex.quote(marker)}', 443)
        self.assertEqual(found.code, os_shell.NO_RULES)
        self.assertIn('could not be put on in the sandbox, so the command was not run', found.error)
        self.assertIn('Invalid argument', found.error)
        self.assertFalse(os.path.lexists(marker))

    def test_a_command_cannot_write_outside_its_folder(self):
        target = os.path.join(self.other, 'made-outside.txt')
        found = self.run_tool(f'touch {shlex.quote(target)}')
        self.assertEqual(found.code, 'exit')
        self.assertIn('Read-only file system', found.error)
        self.assertFalse(os.path.lexists(target))


def _started(pid: int):
    """When a process started (`/proc/<pid>/stat`'s 22nd field), or None for one that is gone or a zombie."""
    try:
        fields = Path(f'/proc/{pid}/stat').read_text().rsplit(')', 1)[1].split()
    except (OSError, IndexError):
        return None
    return None if fields[0] in ('Z', 'X') else fields[19]


def _descendants(pid: int) -> dict:
    """Every process under `pid`, by `/proc`, each with when it started."""
    found: dict = {}
    waiting = [pid]
    while waiting:
        for child in reaper.children_of(waiting.pop()):
            if child not in found:
                found[child] = _started(child)
                waiting.append(child)
    return found


class Missing(contain.System):
    """A system with no bubblewrap."""

    def exists(self, path):
        return False if path == contain.BWRAP else super().exists(path)


class ServerCase(RealCase):
    """The scripted MCP server run contained. Every server ends by itself within its script's `life`."""

    def setUp(self):
        super().setUp()
        self.writable = self.folder('writable')
        Path(self.docs, 'readme').write_text('docs\n')
        # Tureen's own folders are the stand-in home folder's and the data folder, the test's.
        self.environ = {'PATH': '/usr/bin:/bin', 'HOME': self.home}

    def server(self, script: dict, **row) -> dict:
        made = {'id': 'scripted', 'name': 'scripted', 'transport': 'stdio', 'command': PYTHON,
                'arguments': [SCRIPT, json.dumps(dict({'life': 15}, **script))], 'working_folder': self.work,
                'environment': {}, 'contained': True,
                'contained_folders': [{'path': self.docs, 'write': False}, {'path': self.writable, 'write': True}]}
        made.update(row)
        return made

    def connect(self, server: dict, sandbox=lambda: contain.Check(contain.CONTAINED)) -> mcp_client.Connection:
        connection = mcp_client.Connection(server, self.data, environ=self.environ, start_seconds=SECONDS,
                                           ending=(3.0, 2.0), kill_seconds=2.0, sandbox=sandbox)
        self.addCleanup(connection.close)
        return connection

    def logged(self, least: int, seconds: float = 5.0) -> list:
        """The `TRY` lines of the server's log, once there are `least`."""
        path = mcp_client.log_path(self.data, 'scripted')
        deadline = time.monotonic() + seconds
        while True:
            text = Path(path).read_text() if os.path.exists(path) else ''
            lines = [line.split() for line in text.splitlines() if line.startswith('TRY ')]
            if len(lines) >= least or time.monotonic() > deadline:
                return lines
            time.sleep(0.05)


class ServerTests(ServerCase):
    """The scripted MCP server run contained (WP-188): its pipes through bubblewrap, what it sees, and its ending, that of
    a child of its own among it."""

    def test_it_answers_initialize_its_list_and_a_call_through_the_sandbox(self):
        tools = [{'name': 'echo', 'description': 'Says hello.', 'inputSchema': {'type': 'object'}}]
        calls = {'echo': {'result': {'content': [{'type': 'text', 'text': 'hello from inside'}]}}}
        connection = self.connect(self.server({'tools': tools, 'calls': calls})).start()
        self.assertEqual(connection.revision, '2025-11-25')
        self.assertEqual(list(connection.tools()), ['echo'])
        found = connection.call('tools/call', {'name': 'echo', 'arguments': {}}, 5.0)
        self.assertEqual(found['content'][0]['text'], 'hello from inside')
        ended = connection.close()
        self.assertEqual(ended.stage, reaper.INPUT)
        self.assertIn(f'process {connection.pid} started, contained', Path(mcp_client.log_path(self.data,
                                                                                               'scripted')).read_text())

    def test_it_sees_its_folders_as_given_and_neither_the_home_folder_nor_tureens(self):
        made, written, refused = (os.path.join(self.work, 'made'), os.path.join(self.writable, 'made'),
                                  os.path.join(self.docs, 'made'))
        reads = [os.path.join(self.home, 'marker'), os.path.join(self.data, 'marker'), os.path.join(self.docs, 'readme')]
        script = {'tries': {'read': reads, 'write': [made, written, refused, os.path.join(self.home, 'made')]}}
        connection = self.connect(self.server(script)).start()
        found = {(kind, path): result for _try, kind, path, result in self.logged(7)}
        connection.close()
        self.assertEqual(found, {
            ('read', reads[0]): 'FileNotFoundError', ('read', reads[1]): 'FileNotFoundError', ('read', reads[2]): 'ok',
            ('write', made): 'ok', ('write', written): 'ok', ('write', refused): 'OSError',
            ('write', os.path.join(self.home, 'made')): 'ok'})
        self.assertEqual((Path(made).read_text(), Path(written).read_text()), ('made\n', 'made\n'))
        # What it wrote in the hidden home folder went to the sandbox's own, empty one, and is gone with it.
        self.assertFalse(os.path.lexists(refused) or os.path.lexists(os.path.join(self.home, 'made')))
        self.assertEqual(sorted(os.listdir(self.home)), ['marker'])

    def test_its_network_switch_off_refuses_a_loopback_listener_and_on_reaches_it(self):
        """WP-224's done-when: the server, started contained through the client, tries a listener the test opened on
        127.0.0.1; with the row's `contained_network` off it is refused and the listener accepts nothing, with it on
        (as a new row has it) it connects."""
        listener = Listener()
        self.addCleanup(listener.close)
        script = {'tries': {'connect': [listener.port]}}
        for network, reached in ((False, False), (True, True)):
            with self.subTest(network=network):
                log = mcp_client.log_path(self.data, 'scripted')
                if os.path.exists(log):
                    os.unlink(log)
                connection = self.connect(self.server(script, contained_network=network)).start()
                found = self.logged(1)
                connection.close()
                self.assertEqual(len(found), 1, found)
                _try, kind, port, result = found[0]
                self.assertEqual((kind, port), ('connect', str(listener.port)))
                if reached:
                    self.assertEqual(result, 'ok')
                    self.assertEqual(counted(listener, 1), 1)
                else:
                    self.assertNotEqual(result, 'ok')
                    self.assertEqual(listener.accepted, 0)

    def test_a_child_it_starts_is_ended_with_it(self):
        """The done-when: one ending, to bubblewrap's PID, takes the server's own child; the child would write its
        `ended` marker after 3 seconds, and never does, and no process under bubblewrap is left."""
        pid_file, ended_file = os.path.join(self.work, 'child.pid'), os.path.join(self.work, 'child.ended')
        connection = self.connect(self.server({'child': {'life': 3, 'pid': pid_file, 'ended': ended_file}})).start()
        deadline = time.monotonic() + 5
        while not os.path.exists(pid_file) and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertTrue(os.path.exists(pid_file))
        inside = _descendants(connection.pid)
        self.assertGreaterEqual(len(inside), 3, inside)  # bubblewrap's own, the server and its child at least
        ended = connection.close()
        self.assertEqual(connection.left, [])
        self.assertIsNotNone(ended.code)
        time.sleep(4.0)  # past the child's 3 seconds
        self.assertFalse(os.path.exists(ended_file))
        self.assertEqual([pid for pid, started in inside.items() if started is not None and _started(pid) == started],
                         [])

    def test_a_command_the_sandbox_would_hide_is_refused_before_it_starts(self):
        folder = self.folder('home', 'bin')
        program = Path(folder, 'scripted')
        program.write_text(f'#!/bin/sh\nexec {PYTHON} {shlex.quote(SCRIPT)} "$@"\n')
        program.chmod(0o755)
        alone = [json.dumps({'life': 15})]  # the program runs the script itself
        connection = self.connect(self.server({}, command=str(program), arguments=alone))
        with self.assertRaises(mcp_client.StartFailed) as refused:
            connection.start()
        self.assertIsNone(connection.child)
        self.assertIn(f'lies in {folder}, which its sandbox hides; add {folder} to its sandbox', str(refused.exception))
        # The control: with that folder in its sandbox, read-only, it starts and answers.
        shown = self.server({}, command=str(program), arguments=alone,
                            contained_folders=[{'path': folder, 'write': False}])
        connection = self.connect(shown).start()
        self.assertTrue(connection.alive)
        connection.close()

    def test_where_bubblewrap_cannot_start_a_contained_server_does_not_start(self):
        marker = os.path.join(self.work, 'ran')
        server = self.server({'tries': {'write': [marker]}})
        for sandbox, words in ((lambda: contain.check(self.work, self.home, Missing()), 'bubblewrap is not installed'),
                               (lambda: None, 'is not known yet')):
            with self.subTest(words=words):
                connection = self.connect(server, sandbox)
                with self.assertRaises(mcp_client.StartFailed) as refused:
                    connection.start()
                self.assertIsNone(connection.child)
                self.assertIn('is set to run in a sandbox, so it was not started', str(refused.exception))
                self.assertIn(words, str(refused.exception))
                self.assertFalse(os.path.lexists(marker))

    def test_a_server_that_fails_in_the_sandbox_says_it_was_started_there(self):
        connection = self.connect(self.server({'exit': 3}))
        with self.assertRaises(mcp_client.StartFailed) as failed:
            connection.start()
        self.assertIn('ended before it finished starting (exit status 3)', str(failed.exception))
        self.assertIn('It was started in a sandbox', str(failed.exception))


class LayoutTests(ServerCase):
    """What a server's program needs shown (WP-460), in the real sandbox: the scripted server started from layouts made by
    hand, as an environment, `pipx`, `uv tool` and npm with a prefix make them, with the folders the rule names alone.
    Nothing is installed: an environment is a `pyvenv.cfg`, a `bin` and a module in its `site-packages`."""

    def written(self, path, text, runs=False) -> str:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        Path(path).write_text(text)
        if runs:
            os.chmod(path, 0o755)
        return path

    def environment(self, *parts, python=PYTHON) -> str:
        """A virtual environment in the stand-in home folder; its program, which runs a module of its own."""
        top = os.path.join(self.home, *parts)
        self.written(os.path.join(top, 'pyvenv.cfg'), f'home = {os.path.dirname(python)}\n')
        version = os.path.basename(os.path.realpath(PYTHON))
        self.written(os.path.join(top, 'lib', version, 'site-packages', 'scripted_module.py'),
                     f'import runpy\nrunpy.run_path({SCRIPT!r}, run_name="__main__")\n')
        os.makedirs(os.path.join(top, 'bin'))
        os.symlink(python, os.path.join(top, 'bin', 'python'))
        return self.written(os.path.join(top, 'bin', 'server'),
                            f'#!{top}/bin/python\nimport scripted_module\n', True)

    def interpreter(self, *parts) -> str:
        """A stand-in for an interpreter installed in the home folder: it runs nothing where its libraries are missing, and
        the script it is given with that script's environment."""
        top = os.path.join(self.home, *parts)
        self.written(os.path.join(top, 'lib', 'python3.12', 'os.py'), '')
        return self.written(os.path.join(top, 'bin', 'python3.12'), f'#!/bin/sh\n[ -e {top}/lib/python3.12/os.py ] || '
                            f'{{ echo no libraries >&2; exit 9; }}\n'
                            'export PYTHONPATH="$(dirname "$(readlink -f "$1")")"/../lib/'
                            f'{os.path.basename(os.path.realpath(PYTHON))}/site-packages\nexec {PYTHON} "$@"\n', True)

    def linked(self, target, *parts) -> str:
        path = os.path.join(self.home, *parts)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        os.symlink(target, path)
        return path

    def tried(self, command, *folders):
        """The server started with these folders of the home folder alone; what its failure names, None where it started."""
        shown = [{'path': os.path.join(self.home, folder), 'write': False} for folder in folders]
        connection = self.connect(self.server({}, command=command, arguments=[json.dumps({'life': 15})],
                                              contained_folders=shown))
        try:
            connection.start()
        except mcp_client.StartFailed as failed:
            self.assertTrue(all(not item['write'] for item in failed.folders))
            return [os.path.relpath(item['path'], self.home) for item in failed.folders]
        finally:
            connection.close()
        return None

    def log(self) -> str:
        return Path(mcp_client.log_path(self.data, 'scripted')).read_text()

    def test_an_environment_s_program_runs_with_the_environment_shown_and_not_with_its_bin_alone(self):
        program = self.environment('proj', '.venv')
        self.assertEqual(self.tried(program), ['proj/.venv'])  # refused before it started
        self.assertEqual(self.tried(program, 'proj/.venv/bin'), ['proj/.venv'])  # started, and failed inside
        self.assertIn("No module named 'scripted_module'", self.log())
        self.assertIsNone(self.tried(program, 'proj/.venv'))

    def test_an_environment_s_program_runs_with_its_hidden_interpreter_s_installation_shown(self):
        program = self.environment('env', python=self.interpreter('.pyenv', 'versions', '3.12.4'))
        needed = ['env', '.pyenv/versions/3.12.4']
        self.assertEqual(self.tried(program), needed)
        self.assertEqual(self.tried(program, 'env'), needed[1:])
        self.assertEqual(self.tried(program, 'env', '.pyenv/versions/3.12.4/bin'), needed[1:])
        self.assertIn('no libraries', self.log())
        self.assertIsNone(self.tried(program, *needed))

    def test_what_pipx_makes_runs_with_the_folders_named(self):
        self.linked(self.environment('.local', 'share', 'pipx', 'venvs', 'one'), '.local', 'bin', 'one')
        needed = self.tried(os.path.join(self.home, '.local', 'bin', 'one'))
        self.assertEqual(needed, ['.local/bin', '.local/share/pipx/venvs/one'])
        self.assertIsNone(self.tried(os.path.join(self.home, '.local', 'bin', 'one'), *needed))

    def test_what_uv_tool_makes_runs_with_the_folders_named(self):
        """Its interpreter is reached by the minor version's link, as `uv` makes it: the version's folder alone is not
        enough, since the link lies beside it."""
        self.interpreter('.local', 'share', 'uv', 'python', 'cpython-3.12.1')
        link = self.linked('cpython-3.12.1', '.local', 'share', 'uv', 'python', 'cpython-3.12')
        self.linked(self.environment('.local', 'share', 'uv', 'tools', 'two', python=f'{link}/bin/python3.12'),
                    '.local', 'bin', 'two')
        command = os.path.join(self.home, '.local', 'bin', 'two')
        needed = self.tried(command)
        self.assertEqual(needed, ['.local/bin', '.local/share/uv/python', '.local/share/uv/tools/two'])
        self.assertEqual(self.tried(command, needed[0], needed[2], '.local/share/uv/python/cpython-3.12.1'), [needed[1]])
        self.assertIsNone(self.tried(command, *needed))

    def test_what_npm_with_a_prefix_makes_runs_with_the_package_shown_and_not_with_the_program_s_folder_alone(self):
        package = os.path.join(self.home, 'npm', 'lib', 'node_modules', 'three')
        self.written(os.path.join(package, 'package.json'), '{}')
        self.written(os.path.join(package, 'node_modules', 'other', 'index.js'), '')
        self.written(os.path.join(package, 'dist', 'index.js'), f'#!{PYTHON}\nimport os, runpy\n'
                     'top = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))\n'
                     'open(top + "/package.json").close()\nopen(top + "/node_modules/other/index.js").close()\n'
                     f'runpy.run_path({SCRIPT!r}, run_name="__main__")\n', True)
        command = self.linked('../lib/node_modules/three/dist/index.js', 'npm', 'bin', 'three')
        needed = self.tried(command)
        self.assertEqual(needed, ['npm/bin', 'npm/lib/node_modules/three'])
        self.assertEqual(self.tried(command, 'npm/bin', 'npm/lib/node_modules/three/dist'), needed[1:])
        self.assertIn('package.json', self.log())
        self.assertIsNone(self.tried(command, *needed))


if __name__ == '__main__':
    unittest.main()
