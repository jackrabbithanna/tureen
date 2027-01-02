"""`tureen daemon`: the lock, starting on demand, its life, and what it holds, with real daemons in processes of
their own (`daemon_child`, which serves `socket_daemon`'s scripted kinds). No host, no model.

Every daemon a test starts ends: it ends itself after `daemon_child.LIFE`, it exits after its grace, and the
test kills it by its own process id, checked against its command line, if it is still there at the end. Nothing
here signals a group, and the folders are temporary ones, never the user's.
"""
import json
import os
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

import notify_service
import socket_daemon
from engine_kind import until
from mcp_client import McpClient
from src.agent.request import send_params
from src.attach_failure import explain
from src.engine import attach as attaching
from src.engine import events as ev
from src.engine import lock as locks
from src.engine import records as rec
from src import daemon as daemons
from src.engine import own
from src.engine.connection import Connection, hello
from src.cli import bridge
from src.engine.errors import EngineError, InvalidParamsError
from src.engine.lock import FolderInUse
from src.runtime import Runtime
from src.window_context import OtherVersion, engine_of
from test_sockets import Bare

ROOT = Path(__file__).resolve().parents[1]
CHILD = ROOT / 'tests' / 'daemon_child.py'
GRACE = 0.5
# Starting a daemon (Python, the engine's imports, the stores) takes a second or two on a slow machine.
START = 20.0
WAIT = 15.0
TOOL = {'kind': 'tool', 'name': 'echo'}
# The folders a daemon finds by itself, each made the test's own where a test names them.
FOLDERS = ('XDG_RUNTIME_DIR', 'XDG_DATA_HOME', 'XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'HOME')
# Every temporary base folder this module made: at its end no process may name one.
BASES: list = []


def started(script, request=TOOL):
    message = rec.message(str(uuid.uuid4()), rec.ROLE_USER, [rec.text_part('Go')],
                          context_id=f'{script}:{uuid.uuid4()}')
    return rec.send_params(message, request)


def settled(client, task) -> list:
    """The run's stored events, once they stay the same a while: a gated run then waits at its gate."""
    rows: list = []

    def same():
        nonlocal rows
        before, rows = rows, client.call('events/read', {'taskId': task['id']}, WAIT)
        time.sleep(0.2)
        return rows and rows == before
    until(same, WAIT, 'The run did not settle')
    return rows


def without_text(rows) -> list:
    """Stored events without the text a message has so far, which is whole once it ends."""
    return [{key: value for key, value in row.items() if key != 'content'} for row in rows]


def cmdline(pid) -> str:
    try:
        return Path(f'/proc/{pid}/cmdline').read_bytes().replace(b'\0', b' ').decode(errors='replace')
    except OSError:
        return ''


def is_daemon(pid) -> bool:
    """Whether the process runs `daemon_child.py` or the launcher this module writes, as its program."""
    try:
        argv = Path(f'/proc/{pid}/cmdline').read_bytes().split(b'\0')
    except OSError:
        return False
    return len(argv) > 1 and argv[1].decode(errors='replace').endswith(('/daemon_child.py', '/tureen-launcher/launch'))


def gone(pid) -> bool:
    """The process has exited: a zombie counts as gone, whoever is to reap it."""
    try:
        return Path(f'/proc/{pid}/stat').read_text().rsplit(')', 1)[1].split()[0] in ('X', 'Z')
    except OSError:
        return True


def ours(base):
    """The processes whose command line names `base`: only those this module started do."""
    return [int(name) for name in os.listdir('/proc') if name.isdigit() and base in cmdline(name)
            and int(name) != os.getpid()]


def signal_exactly(pid, base, number=signal.SIGKILL) -> bool:
    """Signal one process this module started: a number above 1 whose command line names its folder and the
    daemon. False, and nothing sent, when no such process is there."""
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 1:
        raise ValueError(f'Not a process to signal: {pid!r}')
    if base not in cmdline(pid) or not is_daemon(pid):
        return False
    os.kill(pid, number)
    return True


def tearDownModule():
    # A daemon's grace may still be running out when the last test ends.
    end = time.monotonic() + WAIT
    while any(ours(base) for base in BASES) and time.monotonic() < end:
        time.sleep(0.1)
    left = [(pid, cmdline(pid)) for base in BASES for pid in ours(base)]
    for pid, line in left:
        base = next(base for base in BASES if base in line)
        signal_exactly(pid, base)
    for base in BASES:
        shutil.rmtree(base, True)
    if left:
        raise AssertionError(f'Processes were left: {left}')


class DaemonCase(unittest.TestCase):
    def setUp(self):
        self.base = tempfile.mkdtemp(prefix='tdm')
        BASES.append(self.base)
        self.runtime = os.path.join(self.base, 'r')
        self.data = os.path.join(self.base, 'd')
        self.path = attaching.socket_path(self.runtime)
        self.addCleanup(self.cleanup)
        self.pids: list = []
        self.processes: list = []

    def cleanup(self):
        for process in self.processes:
            if process.poll() is None:
                signal_exactly(process.pid, self.base)
            process.wait(WAIT)
        for pid in self.pids:
            signal_exactly(pid, self.base)
        for pid in self.pids:
            until(lambda: gone(pid), WAIT, f'Daemon {pid} did not end')

    def command(self, grace=GRACE, *extra):
        return [sys.executable, str(CHILD), *extra, '--grace', str(grace)]

    def attach(self, grace=GRACE, runtime=None, data=None, extra=(), deadline=START, kind='command'):
        # A window says the daemon's own version, as one that would not take it over.
        made = attaching.attach(hello('test', '0.0-test' if kind == 'window' else '0', kind), runtime or self.runtime,
                                data or self.data, self.command(grace, *extra), deadline=deadline)
        self.addCleanup(made.close)
        self.state(made)  # its process is known, to be ended if the test fails
        return made

    def notified(self, **services):
        """A bus of the test's own (`self.bus`), with fake notification services on it."""
        if not notify_service.available():
            self.skipTest('dbus-daemon is not installed')
        if getattr(self, 'bus', None) is None:
            self.bus = notify_service.PrivateBus().start()
            self.addCleanup(self.bus.stop)
        made = notify_service.FakeServices(self.bus.address, **services).start()
        self.addCleanup(made.stop)
        return made

    def state(self, client):
        found = client.call('test/state', {}, WAIT)
        pid = found['pid']
        self.assertIn(self.base, cmdline(pid))
        if pid not in self.pids:
            self.pids.append(pid)
        return found

    def spawn(self, *extra, grace=GRACE, runtime=None, data=None, env=None, **options):
        """A daemon this test starts itself, not through `attach`, with its output in files."""
        out = open(os.path.join(self.base, f'out-{len(self.processes)}'), 'w+')
        self.addCleanup(out.close)
        process = subprocess.Popen([*self.command(grace, *extra), '--runtime', runtime or self.runtime,
                                    '--data', data or self.data], stdin=subprocess.DEVNULL, stdout=out, stderr=out,
                                   cwd=ROOT, env=env, **options)
        process.out = out
        self.processes.append(process)
        return process

    def said(self, process):
        process.out.seek(0)
        return process.out.read()

    def connect(self):
        """A connection to a daemon this test started, without starting one."""
        end = time.monotonic() + START
        while True:
            try:
                made = Connection.open(self.path, hello('test', '0', 'command'))
                self.addCleanup(made.close)
                return made
            except OSError:
                if time.monotonic() > end:
                    raise
                time.sleep(0.05)

    def run_to_end(self, client, script='reply'):
        task = client.call('SendMessage', started(script), WAIT)['task']
        stream = client.stream('events/subscribe', {'taskId': task['id']})
        stream.wait(WAIT)
        self.assertEqual(stream.result, {'reason': 'finished'})
        return client.call('GetTask', {'id': task['id']}, WAIT)

    def working(self, client, script):
        task = client.call('SendMessage', started(script), WAIT)['task']
        until(lambda: client.call('events/read', {'taskId': task['id']}, WAIT), WAIT)
        return task

    def ends(self, pid, within):
        until(lambda: gone(pid), within, f'The daemon {pid} did not exit')

    def asked(self, client, wait, script='asks'):
        client.call('test/setting', {'key': 'approval.wait_seconds', 'value': wait}, WAIT)
        task = client.call('SendMessage', started(script), WAIT)['task']
        return until(lambda: (found := client.call('GetTask', {'id': task['id']}, WAIT))['status']['state']
                     == rec.INPUT_REQUIRED and found, WAIT, 'The run did not come to wait')

    def said_by(self, task_id, ended=rec.COMPLETED):
        again = self.attach()
        found = again.call('GetTask', {'id': task_id}, WAIT)
        self.assertEqual(found['status']['state'], ended)
        return json.dumps(again.call('events/read', {'taskId': task_id}, WAIT), ensure_ascii=False)

    def assertLeftNothing(self):
        self.assertFalse(os.path.exists(self.path), 'The socket was left')
        self.assertFalse(locks.held(attaching.lock_path(self.runtime)))
        self.assertFalse(locks.held(os.path.join(self.data, locks.DATA_LOCK)))

    def assertAlive(self, pid):
        self.assertFalse(gone(pid), f'The daemon {pid} exited')


class StartAndLifeTests(DaemonCase):
    def test_a_client_starts_it_runs_to_the_end_disconnects_and_it_exits(self):
        client = self.attach()
        found = self.state(client)
        done = self.run_to_end(client)
        self.assertEqual(done['status']['state'], rec.COMPLETED)
        self.assertEqual(done['artifacts'][0]['parts'], [{'text': 'The sky is blue.'}])
        self.assertEqual(found['attached'], 1)
        self.assertTrue(found['adopts'])
        client.close()
        self.ends(found['pid'], GRACE + WAIT)
        self.assertLeftNothing()
        self.assertEqual(found['log'], os.path.join(self.data, 'daemon.log'))
        mode = os.stat(found['log']).st_mode
        self.assertEqual(stat.S_IMODE(mode), 0o600)
        self.assertIn('Serving', Path(found['log']).read_text())
        self.assertEqual(stat.S_IMODE(os.stat(self.runtime).st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(os.stat(attaching.lock_path(self.runtime)).st_mode), 0o600)

    def test_it_decides_the_mode_of_commands_as_it_starts_and_again_when_containing_is_switched(self):
        """The start-up check of WP-176: whatever this machine answers (contained on a host where bubblewrap starts,
        "ask by rule" inside `flatpak build`), the mode is known once it serves; switched off, it is "ask by rule",
        said so, with nothing started."""
        client = self.attach(kind='window')
        found = client.call('folders/list', {}, WAIT)['containment']
        self.assertIn(found['mode'], ('contained', 'ask_by_rule'))
        self.assertGreaterEqual(found['landlock'], 0)
        client.call('settings/set', {'key': 'agent.contain', 'value': False}, WAIT)
        found = until(lambda: (mode := client.call('folders/list', {}, WAIT)['containment'])['cause'] ==
                      'switched_off' and mode, WAIT, 'The mode was not decided again')
        self.assertEqual(found['mode'], 'ask_by_rule')
        self.assertIn('switched off', found['sentence'])

    def test_a_daemon_nobody_attaches_to_exits_after_its_grace(self):
        process = self.spawn()
        self.assertEqual(process.wait(START), 0, self.said(process))
        self.assertIn('Serving', Path(self.data, 'daemon.log').read_text())
        self.assertLeftNothing()

    def test_a_connection_that_never_initializes_is_no_client(self):
        process = self.spawn(grace=1.0)
        end = time.monotonic() + START
        silent = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(silent.close)
        while True:
            try:
                silent.connect(self.path)
                break
            except OSError:
                self.assertLess(time.monotonic(), end, 'It did not bind')
                time.sleep(0.05)
        # Well before the server would close it for its silence (10 s).
        self.assertEqual(process.wait(6.0), 0, self.said(process))

    def test_something_the_daemon_started_does_not_keep_it(self):
        client = self.attach(1.0)
        held = client.call('test/hold', {}, WAIT)
        self.assertEqual(held['said'], 'held')
        found = self.state(client)
        self.assertEqual((found['connections'], found['attached']), (2, 1))
        client.close()
        self.ends(found['pid'], 1.0 + WAIT)
        until(lambda: gone(held['pid']), WAIT, 'The holder was not let go')

    def test_a_process_umask_is_left_and_its_own_files_are_private(self):
        process = self.spawn(grace=30.0, umask=0)
        client = self.connect()
        found = self.state(client)
        self.assertEqual(found['umask'], 0)
        for path, mode in ((self.runtime, 0o700), (self.path, 0o600), (attaching.lock_path(self.runtime), 0o600),
                           (os.path.join(self.data, 'daemon.log'), 0o600)):
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), mode, path)
        self.assertTrue(signal_exactly(process.pid, self.base, signal.SIGTERM))
        self.assertEqual(process.wait(WAIT), 0, self.said(process))

    def test_a_client_waits_for_a_daemon_whose_stores_take_long_to_open(self):
        client = self.attach(extra=('--start-delay', '3'), deadline=0.5)
        self.assertEqual(self.run_to_end(client)['status']['state'], rec.COMPLETED)

    def test_a_client_starts_no_daemon_when_one_is_there_but_does_not_answer(self):
        os.makedirs(self.runtime, 0o700)
        mute = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(mute.close)
        mute.bind(self.path)
        mute.listen(8)
        marker = os.path.join(self.base, 'started')
        with self.assertRaises(TimeoutError):
            attaching.attach(hello('test', '0', 'command'), self.runtime, self.data,
                             [sys.executable, '-c', f'open({marker!r}, "w")'], deadline=1.0)
        time.sleep(2.0)  # time enough for a spare start to have made its mark
        self.assertFalse(os.path.exists(marker))

    def test_a_daemon_of_another_data_folder_is_refused(self):
        self.attach(5.0)
        with self.assertRaises(attaching.WrongDataFolder):
            attaching.attach(hello('test', '0', 'command'), self.runtime, os.path.join(self.base, 'other'),
                             self.command(), deadline=START)

    def test_a_client_within_the_grace_keeps_it(self):
        grace = 4.0
        first = self.attach(grace)
        pid = self.state(first)['pid']
        first.close()
        time.sleep(0.5)
        second = self.attach(grace)
        self.assertEqual(self.state(second)['pid'], pid)
        time.sleep(grace)  # past the end of the first grace
        self.assertAlive(pid)
        self.assertEqual(self.run_to_end(second)['status']['state'], rec.COMPLETED)
        second.close()
        self.ends(pid, grace + WAIT)

    def test_a_run_in_progress_keeps_it_after_the_last_client_until_it_ends(self):
        client = self.attach()
        pid = self.state(client)['pid']
        task = self.working(client, 'gated')
        client.close()
        time.sleep(GRACE + 1.5)
        self.assertAlive(pid)
        Path(self.data, 'open').touch()
        self.ends(pid, WAIT)
        self.assertLeftNothing()
        again = self.attach()
        self.assertNotEqual(self.state(again)['pid'], pid)
        self.assertEqual(again.call('GetTask', {'id': task['id']}, WAIT)['status']['state'], rec.COMPLETED)

    def test_an_open_question_keeps_it_past_its_grace_and_at_its_expiry_it_finishes_the_run_and_exits(self):
        # A person was told, by a notification on the test's own bus (NotificationTests has the rest).
        wait = 4
        fake = self.notified(portal=True)
        client = self.attach(extra=('--bus', self.bus.address), kind='window')
        pid = self.state(client)['pid']
        before = time.time()
        task = self.asked(client, wait)
        client.close()
        fake.wait_for(lambda calls: calls, WAIT)
        time.sleep(GRACE + 1.5)  # past its grace, before the expiry
        self.assertAlive(pid)
        self.ends(pid, wait + WAIT)
        self.assertGreaterEqual(time.time(), before + wait)
        self.assertLeftNothing()
        said = self.said_by(task['id'])
        self.assertIn('unanswered', said)
        self.assertNotIn('unattended', said)
        self.assertEqual([name for _service, name, _arguments in fake.calls], ['AddNotification', 'RemoveNotification'])

    def test_with_nobody_to_tell_the_question_is_closed_at_once_and_it_exits_after_its_grace(self):
        client = self.attach()
        pid = self.state(client)['pid']
        client.call('test/setting', {'key': 'approval.wait_seconds', 'value': 60}, WAIT)
        task = client.call('SendMessage', started('asks'), WAIT)['task']
        until(lambda: client.call('GetTask', {'id': task['id']}, WAIT)['status']['state'] == rec.COMPLETED, WAIT,
              'The question was not closed at once')
        client.close()
        self.ends(pid, GRACE + WAIT)
        self.assertIn('unanswered unattended', self.said_by(task['id']))

    def test_a_question_with_no_expiry_keeps_it_for_the_wait_and_then_waits_stored(self):
        wait = 3
        client = self.attach()
        pid = self.state(client)['pid']
        task = self.asked(client, wait, 'pauses')
        client.close()
        left = time.time()
        time.sleep(GRACE + 1.0)  # past its grace, before the wait
        self.assertAlive(pid)
        self.ends(pid, wait + WAIT)
        self.assertGreaterEqual(time.time() - left, wait - 0.5)
        self.assertLeftNothing()
        self.said_by(task['id'], rec.INPUT_REQUIRED)

    def test_two_clients_starting_it_at_once_end_with_one_daemon(self):
        code = ('import sys\n'
                'sys.path[:0] = [sys.argv[1], sys.argv[1] + "/tests"]\n'
                'from src.engine.attach import attach\n'
                'from src.engine.connection import hello\n'
                'client = attach(hello("racer", "0", "command"), sys.argv[2], sys.argv[3], sys.argv[4:], deadline=20)\n'
                'print(client.call("test/state", {}, 10)["pid"], flush=True)\n'
                'sys.stdin.read()\n')
        for round_ in range(3):
            with self.subTest(round=round_):
                runtime = os.path.join(self.base, f'r{round_}')
                racers = [subprocess.Popen([sys.executable, '-c', code, str(ROOT), runtime, self.data,
                                            *self.command(GRACE)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                           cwd=ROOT) for _racer in range(3)]
                try:
                    pids = {int(racer.stdout.readline() or 0) for racer in racers}
                    self.assertEqual(len(pids), 1, pids)
                    pid, = pids
                    self.assertIn(self.base, cmdline(pid))
                    self.pids.append(pid)
                    # Those that lost the race find the lock held and exit.
                    until(lambda: [daemon for daemon in ours(runtime) if is_daemon(daemon)] == [pid], WAIT,
                          f'More than one daemon: {[daemon for daemon in ours(runtime) if is_daemon(daemon)]}')
                finally:
                    for racer in racers:
                        racer.stdin.close()
                        racer.wait(WAIT)
                        racer.stdout.close()
                self.ends(pid, GRACE + WAIT)

    def test_it_outlives_its_starter_whose_output_ends_with_it_and_inherits_nothing(self):
        code = ('import sys\n'
                'sys.path[:0] = [sys.argv[1], sys.argv[1] + "/tests"]\n'
                'from src.engine.attach import attach\n'
                'from src.engine.connection import hello\n'
                'client = attach(hello("starter", "0", "command"), sys.argv[2], sys.argv[3], sys.argv[4:], deadline=20)\n'
                'print(client.call("test/state", {}, 10)["pid"], flush=True)\n')
        starter = subprocess.Popen([sys.executable, '-c', code, str(ROOT), self.runtime, self.data,
                                    *self.command(5.0)], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, cwd=ROOT)
        self.processes.append(starter)
        pipe = os.fstat(starter.stdout.fileno()).st_ino
        output: list = []
        reader = threading.Thread(target=lambda: output.append(starter.stdout.read()), daemon=True)
        reader.start()
        reader.join(START)
        self.assertFalse(reader.is_alive(), 'The starter\'s output did not end: the daemon holds it')
        starter.stdout.close()
        self.assertEqual(starter.wait(WAIT), 0)
        pid = int(output[0])
        self.assertAlive(pid)
        client = self.attach(5.0)
        found = self.state(client)
        self.assertEqual(found['pid'], pid)
        fds = {each['fd']: each for each in found['fds']}
        for number in (0, 1, 2):
            self.assertEqual(fds[number]['target'], '/dev/null')
        for each in found['fds']:
            target = each['target']
            self.assertNotEqual(target, f'pipe:[{pipe}]')
            # By kind: its own files, sockets, anonymous inodes and memfds, and files it maps (libffi keeps one
            # open for ctypes) or that belong to Python or the repository.
            self.assertTrue(target == '/dev/null' or target.startswith(('socket:', 'anon_inode:', '/memfd:'))
                            or each['mapped'] or target.startswith(tuple(os.path.join(folder, '') for folder in
                                                                         (self.base, sys.prefix, sys.base_prefix,
                                                                          str(ROOT)))), found['fds'])
            if each['fd'] > 2:
                self.assertTrue(each['cloexec'], each)
        locked = [each['target'] for each in found['fds'] if each['target'].endswith('.lock')]
        self.assertEqual(sorted(locked), sorted([attaching.lock_path(self.runtime),
                                                 os.path.join(self.data, locks.DATA_LOCK)]))


class NotificationTests(DaemonCase):
    """The daemon's notifications (WP-109), sent only while no window is attached, to fake services on a bus of the
    test's own: a question nobody sees, told once and withdrawn once closed; a run that finished alone; and none at
    all, the question closed at once, with no service, no bus or the switch off."""

    def asks(self, extra=(), wait=60):
        """A window that started a run which waits on a question; the window's client, the run."""
        client = self.attach(extra=extra, kind='window')
        task = self.asked(client, wait)
        return client, task

    def question(self, client, task):
        """The id the question's notice has: its run's and the event that asked it."""
        row = client.call('runs/get', {'taskId': task['id']}, WAIT)
        return f"question-{task['id']}-{row['last_sequence']}"

    def answer(self, client, task):
        asked = client.call('events/read', {'taskId': task['id']}, WAIT)[-1]['event']['outcome']['interrupts']
        return client.call('SendMessage', rec.send_params(rec.resume_message(
            str(uuid.uuid4()), task['id'], [ev.resume_entry(item['id'], payload={'answer': 'This'})
                                             for item in asked])), WAIT)

    def state_of(self, task):
        """The run's state, read by a command that connects for it and leaves."""
        other = self.attach()
        found = other.call('GetTask', {'id': task['id']}, WAIT)['status']['state']
        other.close()
        return found

    def closed_at_once(self, task, within):
        """The question was closed unanswered, nobody to tell of it, within `within` seconds of now."""
        start = time.monotonic()
        again = self.attach()
        until(lambda: again.call('GetTask', {'id': task['id']}, WAIT)['status']['state'] == rec.COMPLETED, within,
              'The question was not closed at once')
        self.assertLess(time.monotonic() - start, within)
        self.assertIn('unanswered unattended', self.said_by(task['id']))

    def test_a_question_is_told_once_whoever_leaves_and_withdrawn_once_answered(self):
        fake = self.notified(portal=True)
        bus = ('--bus', self.bus.address)
        window, task = self.asks(bus)
        command = self.attach(extra=bus)
        # A window is attached: it tells of its questions itself.
        time.sleep(0.5)
        self.assertEqual(fake.calls, [])
        identifier = self.question(window, task)
        window.close()
        fake.wait_for(lambda calls: calls, WAIT)
        (named, given), = fake.named('portal', 'AddNotification')
        self.assertEqual((named, given['title'], given['body'], given['default-action'],
                          given['default-action-target']),
                         (identifier, 'A Run Waits for an Answer', 'Which?', 'app.open-session', task['contextId']))
        self.assertEqual([button['label'] for button in given['buttons']], ['Open'])
        # Each connection that closes asks again whether anyone can be told: it was, and is not told twice.
        command.close()
        for _round in range(2):
            other = self.attach(extra=bus)
            other.close()
        self.assertEqual(self.state_of(task), rec.INPUT_REQUIRED)
        time.sleep(0.5)  # time for a second notice to have come; none must
        self.assertEqual(len(fake.named('portal', 'AddNotification')), 1)
        # Opened from the notice, a window answers: the notice goes.
        again = self.attach(extra=bus, kind='window')
        self.answer(again, task)
        fake.wait_for(lambda calls: ('portal', 'RemoveNotification', (identifier,)) in calls, WAIT)
        until(lambda: 'answered' in json.dumps(again.call('events/read', {'taskId': task['id']}, WAIT)), WAIT,
              'The run did not take the answer')

    def test_with_no_portal_the_classic_service_tells_and_its_open_opens_the_session(self):
        fake = self.notified(classic=True, application=True)
        window, task = self.asks(('--bus', self.bus.address))
        window.close()
        fake.wait_for(lambda calls: fake.named('classic', 'Notify'), WAIT)
        (sent,) = fake.named('classic', 'Notify')
        self.assertEqual(sent[3:6], ('A Run Waits for an Answer', 'Which?', ['default', 'Open', 'open', 'Open']))
        fake.invoke(1, 'default')
        fake.wait_for(lambda calls: fake.named('application', 'ActivateAction'), WAIT)
        self.assertEqual(fake.named('application', 'ActivateAction'), [('open-session', [task['contextId']], {})])

    def test_with_no_service_on_the_bus_the_question_is_closed_at_once(self):
        self.notified()
        window, task = self.asks(('--bus', self.bus.address))
        window.close()
        self.closed_at_once(task, WAIT)

    def test_with_no_bus_at_all_the_question_is_closed_at_once(self):
        window, task = self.asks()
        window.close()
        self.closed_at_once(task, WAIT)

    def test_switched_off_a_question_is_closed_at_once_and_nothing_is_sent(self):
        fake = self.notified(portal=True)
        window, task = self.asks(('--bus', self.bus.address))
        window.call('test/setting', {'key': 'notify.approval', 'value': False}, WAIT)
        window.close()
        self.closed_at_once(task, WAIT)
        self.assertEqual(fake.calls, [])

    def outside(self, *extra):
        """A daemon of the application's kinds and the kit's tools, started by a command (no window attached), and
        a scripted MCP client of it through its door; the command's client and the MCP client."""
        command = self.attach(extra=('--app', '--kit', *extra))
        client = McpClient(self.path)
        self.addCleanup(client.close)
        client.initialize(name='Editor')
        return command, client

    def test_an_outside_client_s_call_with_no_window_and_no_service_is_refused_at_once(self):
        self.notified()
        _command, client = self.outside('--bus', self.bus.address)
        start = time.monotonic()
        result = client.tool('kit_network', {'url': 'https://example.org'})['result']
        self.assertLess(time.monotonic() - start, WAIT)
        self.assertEqual(result['content'][0]['text'],
                         'The call to kit_network needs approval, and nobody is there to approve it.')
        self.assertTrue(result['isError'])

    def test_an_outside_client_s_call_is_told_of_and_waits_for_a_window_which_answers_it(self):
        fake = self.notified(portal=True)
        bus = ('--bus', self.bus.address)
        _command, client = self.outside(*bus)
        asked = client.request('tools/call', {'name': 'kit_network', 'arguments': {'url': 'https://example.org'},
                                              '_meta': {'progressToken': 'w'}})
        fake.wait_for(lambda calls: fake.named('portal', 'AddNotification'), WAIT)
        (identifier, given), = fake.named('portal', 'AddNotification')
        self.assertEqual((given['title'], [button['label'] for button in given['buttons']], given['default-action']),
                         ('A Run Waits for an Answer', ['Open'], 'app.open-session'))
        window = self.attach(extra=('--app', '--kit', *bus), kind='window')
        task, = window.call('ListTasks', {'status': rec.AUTH_REQUIRED}, WAIT)['tasks']
        self.assertEqual(identifier, self.question(window, task))
        self.assertEqual(given['default-action-target'], task['contextId'])
        asked_items = window.call('events/read', {'taskId': task['id']}, WAIT)[-1]['event']['outcome']['interrupts']
        window.call('SendMessage', rec.send_params(rec.resume_message(str(uuid.uuid4()), task['id'], [
            ev.resume_entry(asked_items[0]['id'], payload={'optionId': 'allow_once'})])), WAIT)
        result = client.answer(asked)['result']
        self.assertFalse(result['isError'], result)
        self.assertIn('Waiting for approval in Tureen', [notice['message'] for notice in client.progress('w')])
        fake.wait_for(lambda calls: ('portal', 'RemoveNotification', (identifier,)) in calls, WAIT)

    def agent_run(self, client, message):
        """A run of the application's agent whose scripted model calls `notify` once, then ends; its ended task, what the
        model was told and its session."""
        def said(content='', **more):
            return {'message': {'role': 'assistant', 'content': content, **more}, 'done': False}
        window = self.attach(kind='window')
        host = window.call('hosts/add', {'name': 'Local', 'url': 'http://local.test:11434', 'provider': 'ollama'}, WAIT)
        window.close()
        time.sleep(0.5)  # the daemon has seen it close: a command alone is attached
        ended = {'message': {'role': 'assistant', 'content': ''}, 'done': True, 'done_reason': 'stop'}
        call = {'function': {'name': 'notify', 'arguments': {'message': message, 'title': 'Tests'}}}
        Path(self.data, 'chat.json').write_text(json.dumps([[said(tool_calls=[call]), ended], [said('Carried on.'), ended]]))
        task = client.call('SendMessage', send_params('Run the tests.', rec.target(host['id'], 'test')), WAIT)['task']
        until(lambda: client.call('GetTask', {'id': task['id']}, WAIT)['status']['state'] in rec.TERMINAL, WAIT,
              'The run did not end')
        events = [row['event'] for row in client.call('events/read', {'taskId': task['id']}, WAIT)]
        self.assertEqual(events[-1]['type'], ev.RUN_FINISHED, events[-1])
        given, = [event['content'] for event in events if event['type'] == ev.TOOL_CALL_RESULT]
        return task, given

    def test_with_no_window_a_message_of_an_agent_is_sent_by_the_daemon_and_its_open_opens_the_session(self):
        fake = self.notified(classic=True, application=True)
        client = self.attach(extra=('--app', '--models', '--bus', self.bus.address))
        task, given = self.agent_run(client, 'The tests pass.')
        self.assertEqual(given, 'The notification was sent. Whether the user has read it is not known.')
        (sent,) = fake.named('classic', 'Notify')
        self.assertEqual(sent[3:6], ('Run the tests.: Tests', 'The tests pass.', ['default', 'Open', 'open', 'Open']))
        fake.invoke(1, 'open')
        fake.wait_for(lambda calls: fake.named('application', 'ActivateAction'), WAIT)
        self.assertEqual(fake.named('application', 'ActivateAction'), [('open-session', [task['contextId']], {})])
        self.assertEqual(fake.named('classic', 'CloseNotification'), [])  # the run ended: it stays

    def test_with_no_window_the_portal_takes_a_message_of_an_agent(self):
        fake = self.notified(portal=True)
        client = self.attach(extra=('--app', '--models', '--bus', self.bus.address))
        task, _given = self.agent_run(client, 'The tests pass.')
        (named, given), = fake.named('portal', 'AddNotification')
        self.assertEqual((named, given['title'], given['body'], given['default-action'], given['default-action-target'],
                          [button['label'] for button in given['buttons']]),
                         (f"message-{task['id']}-1", 'Run the tests.: Tests', 'The tests pass.', 'app.open-session',
                          task['contextId'], ['Open']))
        self.assertEqual(fake.named('portal', 'RemoveNotification'), [])

    def test_with_no_window_and_no_service_the_agent_is_told_that_no_message_was_sent(self):
        self.notified()
        client = self.attach(extra=('--app', '--models', '--bus', self.bus.address))
        self.assertEqual(self.agent_run(client, 'The tests pass.')[1],
                         'No notification was sent: this computer has no notification service Tureen can use.')

    def test_a_run_of_a_window_that_finishes_with_nobody_attached_is_told(self):
        fake = self.notified(portal=True)
        window = self.attach(extra=('--bus', self.bus.address), kind='window')
        pid = self.state(window)['pid']
        task = window.call('SendMessage', started('gated', {'kind': 'agent'}), WAIT)['task']
        until(lambda: window.call('events/read', {'taskId': task['id']}, WAIT), WAIT)
        window.close()
        time.sleep(0.5)
        self.assertEqual(fake.calls, [])
        Path(self.data, 'open').touch()
        fake.wait_for(lambda calls: calls, WAIT)
        self.ends(pid, WAIT)
        (named, given), = fake.named('portal', 'AddNotification')
        self.assertEqual((named, given['title'], given['default-action-target']),
                         (f"finished-{task['id']}", 'A Run Finished in the Background', task['contextId']))
        self.assertNotIn('buttons', given)

    def test_outside_a_flatpak_a_daemon_that_is_not_dumpable_tells_through_the_desktop_s_own_service(self):
        # The portal cannot identify a process that is not dumpable (WP-204a); the Shell's service is asked first.
        fake = self.notified(gtk=True, portal=True)
        window = self.attach(extra=('--bus', self.bus.address), kind='window')  # the child is outside a Flatpak
        found = self.state(window)
        self.assertFalse(found['dumpable'])
        task = window.call('SendMessage', started('gated', {'kind': 'agent'}), WAIT)['task']
        until(lambda: window.call('events/read', {'taskId': task['id']}, WAIT), WAIT)
        window.close()
        Path(self.data, 'open').touch()
        fake.wait_for(lambda calls: fake.named('gtk', 'AddNotification'), WAIT)
        self.ends(found['pid'], WAIT)
        (app_id, named, given), = fake.named('gtk', 'AddNotification')
        self.assertEqual((app_id, named, given['title'], given['default-action'], given['default-action-target']),
                         (notify_service.APP_ID, f"finished-{task['id']}", 'A Run Finished in the Background',
                          'app.open-session', task['contextId']))
        self.assertEqual(fake.named('portal', 'AddNotification'), [])

    def test_the_switch_keeps_a_run_that_finished_alone_untold(self):
        fake = self.notified(portal=True)
        window = self.attach(extra=('--bus', self.bus.address), kind='window')
        pid = self.state(window)['pid']
        window.call('test/setting', {'key': 'notify.run_finished', 'value': False}, WAIT)
        task = window.call('SendMessage', started('gated', {'kind': 'agent'}), WAIT)['task']
        until(lambda: window.call('events/read', {'taskId': task['id']}, WAIT), WAIT)
        window.close()
        Path(self.data, 'open').touch()
        self.ends(pid, WAIT)
        self.assertEqual(fake.calls, [])

    def test_a_run_the_daemon_closes_as_it_is_told_to_end_is_not_told(self):
        # As a session goes away (WP-237): the run is closed as interrupted, and no notice says it failed.
        fake = self.notified(portal=True)
        window = self.attach(extra=('--bus', self.bus.address), kind='window')
        pid = self.state(window)['pid']
        task = window.call('SendMessage', started('gated', {'kind': 'agent'}), WAIT)['task']
        until(lambda: window.call('events/read', {'taskId': task['id']}, WAIT), WAIT)
        window.close()
        time.sleep(0.5)  # the window has left: the run goes on with nobody attached
        self.assertEqual(fake.calls, [])
        self.assertTrue(signal_exactly(pid, self.base, signal.SIGTERM))
        self.ends(pid, WAIT)
        again = self.attach()
        found = again.call('GetTask', {'id': task['id']}, WAIT)
        self.assertEqual(found['status']['state'], rec.FAILED)
        self.assertEqual(found['status']['message']['parts'], [{'text': daemons.ended_words()}])
        self.assertEqual(again.call('events/read', {'taskId': task['id']}, WAIT)[-1]['event']['code'], 'interrupted')
        self.assertEqual(fake.named('portal', 'AddNotification'), [])
        self.assertEqual(fake.calls, [])


class LockTests(DaemonCase):
    def test_a_second_daemon_refuses_and_leaves_the_first_alone(self):
        client = self.attach(5.0)
        pid = self.state(client)['pid']
        inode = os.stat(self.path).st_ino
        second = self.spawn()
        self.assertEqual(second.wait(WAIT), 4, self.said(second))
        self.assertIn('already running', self.said(second))
        self.assertEqual(os.stat(self.path).st_ino, inode)
        self.assertTrue(locks.held(attaching.lock_path(self.runtime)))
        other = self.connect()
        self.assertEqual(self.state(other)['pid'], pid)
        self.assertEqual(self.run_to_end(other)['status']['state'], rec.COMPLETED)
        # A refused daemon makes no data folder and opens no log.
        fresh = os.path.join(self.base, 'fresh')
        third = self.spawn(data=fresh)
        self.assertEqual(third.wait(WAIT), 4, self.said(third))
        self.assertFalse(os.path.exists(fresh))

    def test_a_second_engine_on_the_data_folder_refuses(self):
        client = self.attach(5.0)
        self.state(client)
        elsewhere = self.spawn(runtime=os.path.join(self.base, 'elsewhere'))
        self.assertEqual(elsewhere.wait(WAIT), 5, self.said(elsewhere))
        self.assertIn('data folder', self.said(elsewhere))
        # It said so on its standard error, and never wrote in the live daemon's log.
        self.assertNotIn(f' {elsewhere.pid} ', Path(self.data, 'daemon.log').read_text())
        self.assertFalse(os.path.exists(os.path.join(self.base, 'elsewhere', attaching.SOCKET)))
        # The window's runtime, which still opens its own engine, refuses too.
        with self.assertRaises(FolderInUse):
            Runtime(self.data, kinds=socket_daemon.kinds()).start()
        self.assertEqual(self.run_to_end(client)['status']['state'], rec.COMPLETED)

    def test_a_stale_socket_is_replaced(self):
        os.makedirs(self.runtime, 0o700)
        stale = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        stale.bind(self.path)
        stale.close()
        Path(attaching.lock_path(self.runtime)).touch(0o600)
        inode = os.stat(self.path).st_ino
        client = self.attach()
        self.state(client)
        self.assertNotEqual(os.stat(self.path).st_ino, inode)
        self.assertEqual(self.run_to_end(client)['status']['state'], rec.COMPLETED)

    def test_a_socket_something_listens_on_is_not_taken(self):
        os.makedirs(self.runtime, 0o700)
        listening = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(listening.close)
        listening.bind(self.path)
        listening.listen(1)
        inode = os.stat(self.path).st_ino
        process = self.spawn()
        self.assertEqual(process.wait(WAIT), 6, self.said(process))
        self.assertEqual(os.stat(self.path).st_ino, inode)

    def test_with_no_runtime_folder_it_refuses_and_a_client_starts_nothing(self):
        # The user's folder looked in is the test's own, and missing: never the real `/run/user`.
        users = os.path.join(self.base, 'run-user')
        env = {key: value for key, value in os.environ.items() if key not in ('XDG_RUNTIME_DIR', 'FLATPAK_ID')}
        process = subprocess.Popen([*self.command(), '--run-user', users, '--data', self.data],
                                   stdin=subprocess.DEVNULL, stderr=subprocess.PIPE, cwd=ROOT, env=env)
        self.processes.append(process)
        _out, said = process.communicate(timeout=START)
        self.assertEqual(process.returncode, 3)
        self.assertIn(b'XDG_RUNTIME_DIR', said)
        self.assertIn(os.path.join(users, str(os.getuid())).encode(), said)
        with patch.object(attaching, 'RUN_USER', users), self.assertRaises(attaching.NoRuntimeFolder):
            attaching.attach(hello('test', '0', 'command'), environ={'HOME': self.base}, command=['false'])
        self.assertFalse(os.path.exists(self.data))

    def test_the_folders_are_found_as_the_window_finds_its_own(self):
        self.assertEqual(attaching.runtime_folder({'XDG_RUNTIME_DIR': '/run/user/7'}), '/run/user/7/tureen')
        self.assertEqual(attaching.runtime_folder({'XDG_RUNTIME_DIR': '/run/user/7', 'FLATPAK_ID': attaching.APP_ID}),
                         f'/run/user/7/app/{attaching.APP_ID}')
        # With none set, the user's own folder under the base given (the test's, never the real `/run/user`),
        # when it is a folder of the user's alone: mode 700, no link, not a file.
        users = os.path.join(self.base, 'run-user')
        mine = os.path.join(users, str(os.getuid()))
        for environ in ({}, {'XDG_RUNTIME_DIR': ''}, {'XDG_RUNTIME_DIR': 'run/user/7'}):
            with self.assertRaises(attaching.NoRuntimeFolder) as missing:
                attaching.runtime_folder(environ, users)
            self.assertEqual(missing.exception.looked, mine)
        os.makedirs(mine, 0o700)
        os.chmod(mine, 0o700)
        self.assertEqual(attaching.runtime_folder({}, users), os.path.join(mine, 'tureen'))
        self.assertEqual(attaching.runtime_folder({'XDG_RUNTIME_DIR': 'run/user/7'}, users),
                         os.path.join(mine, 'tureen'))
        self.assertEqual(attaching.runtime_folder({'FLATPAK_ID': attaching.APP_ID}, users),
                         os.path.join(mine, 'app', attaching.APP_ID))
        # A set XDG_RUNTIME_DIR is taken as it is, as before.
        self.assertEqual(attaching.runtime_folder({'XDG_RUNTIME_DIR': '/run/user/7'}, users), '/run/user/7/tureen')
        with patch.object(attaching, 'RUN_USER', users):
            self.assertEqual(attaching.runtime_folder({}), os.path.join(mine, 'tureen'))
        for mode in (0o750, 0o755, 0o701, 0o1700, 0o500):
            os.chmod(mine, mode)
            with self.subTest(mode=oct(mode)), self.assertRaises(attaching.NoRuntimeFolder):
                attaching.runtime_folder({}, users)
        os.chmod(mine, 0o700)
        # Another user's: this process said to be another uid, whose folder this user made.
        other = os.getuid() + 1
        os.makedirs(os.path.join(users, str(other)), 0o700)
        os.chmod(os.path.join(users, str(other)), 0o700)
        with patch.object(attaching.os, 'getuid', return_value=other), self.assertRaises(attaching.NoRuntimeFolder):
            attaching.runtime_folder({}, users)
        os.rename(mine, mine + '.real')
        os.symlink(mine + '.real', mine)  # a link to a folder that would do is not taken
        with self.assertRaises(attaching.NoRuntimeFolder):
            attaching.runtime_folder({}, users)
        os.remove(mine)
        Path(mine).write_text('')
        os.chmod(mine, 0o700)
        with self.assertRaises(attaching.NoRuntimeFolder):
            attaching.runtime_folder({}, users)
        self.assertEqual(attaching.data_folder({'XDG_DATA_HOME': '/x', 'HOME': '/h'}), '/x/tureen')
        self.assertEqual(attaching.data_folder({'XDG_DATA_HOME': '', 'HOME': '/h'}), '/h/.local/share/tureen')
        # GLib takes a relative XDG_DATA_HOME as it is (2.90, measured), and so does the client; `attach` makes
        # it absolute before it hands it to a daemon.
        for environ in ({'HOME': self.base}, {'HOME': self.base, 'XDG_DATA_HOME': os.path.join(self.base, 'x')},
                        {'HOME': self.base, 'XDG_DATA_HOME': 'relative/x'}):
            glib = subprocess.run([sys.executable, '-c', 'from gi.repository import GLib\n'
                                   'print(GLib.get_user_data_dir())'], env={**environ, 'PATH': os.environ['PATH']},
                                  capture_output=True, text=True, timeout=WAIT, check=True).stdout.strip()
            self.assertEqual(attaching.data_folder(environ), os.path.join(glib, 'tureen'))


    def test_a_socket_path_too_long_is_refused_before_anything_is_made(self):
        runtime = os.path.join(self.base, 'r' * 120)
        process = self.spawn(runtime=runtime)
        self.assertEqual(process.wait(WAIT), 1, self.said(process))
        self.assertIn('socket path', self.said(process))
        self.assertFalse(os.path.exists(runtime))
        self.assertFalse(os.path.exists(self.data))

    def test_an_unreadable_table_of_sockets_leaves_the_socket_and_a_bad_line_is_passed_over(self):
        from src import daemon
        self.assertTrue(daemon.listened_on(self.path, os.path.join(self.base, 'none')))
        table = os.path.join(self.base, 'unix')
        Path(table).write_text('Num RefCount Protocol Flags Type St Inode Path\n'
                               'x: 1 0 zz 1 1 1 /elsewhere\n'
                               f'0: 2 0 00010000 1 1 9 {self.path}\n')
        self.assertTrue(daemon.listened_on(self.path, table))
        self.assertFalse(daemon.listened_on(self.path + 'x', table))


class StoppingTests(unittest.TestCase):
    """A daemon about to exit refuses `initialize` as stopping, and a client tries again."""

    def test_an_ending_daemon_refuses_every_client_and_counts_none_that_is_marked(self):
        from src.daemon import Counted, Life
        from src.engine.errors import UnsupportedOperationError
        from src.engine.server import Caller, Methods

        class Inner:
            methods = Methods()

            def initialize(self, params, marked, pid):
                return Caller('command', 'cli', marked, pid), {}

            def attached(self, caller, notify, close):
                return None
        life = Life(lambda: True, 30.0)
        counted = Counted(Inner(), life, {'device': 1, 'inode': 2})
        caller, result = counted.initialize({}, True, 5)
        self.assertEqual((life.attached, result), (0, {'dataFolder': {'device': 1, 'inode': 2}}))
        counted.attached(caller, None, None)()
        self.assertEqual(life.attached, 0)
        caller, _result = counted.initialize({}, False, 5)
        self.assertEqual(life.attached, 1)
        counted.attached(caller, None, None)()
        self.assertEqual(life.attached, 0)
        life.end()
        for marked in (False, True):
            with self.assertRaises(UnsupportedOperationError) as refused:
                counted.initialize({}, marked, 5)
            self.assertEqual(refused.exception.data, {'reason': attaching.STOPPING})

    def test_a_client_refused_as_stopping_tries_again(self):
        from src.engine.errors import UnsupportedOperationError
        from src.engine.server import Caller, Methods, Server, Service
        base = tempfile.mkdtemp(prefix='tdm')
        BASES.append(base)
        runtime, data = os.path.join(base, 'r'), os.path.join(base, 'd')
        lock = locks.data_lock(data)
        lock.take()
        lock.release()
        tries = []

        class Stopping(Service):
            methods = Methods()

            def initialize(self, params, marked, pid):
                tries.append(pid)
                if len(tries) == 1:
                    raise UnsupportedOperationError('The engine is stopping', {'reason': attaching.STOPPING})
                return Caller('command', 'cli', marked, pid), {'dataFolder': attaching.folder_identity(data)}
        server = Server(attaching.socket_path(runtime), Stopping(), marks=lambda sock: False).start()
        self.addCleanup(server.stop)
        made = attaching.attach(hello('test', '0', 'command'), runtime, data, ['false'], deadline=WAIT)
        self.addCleanup(made.close)
        self.assertEqual(len(tries), 2)


class StopTests(DaemonCase):
    def test_a_second_sigterm_while_it_stops_does_not_cut_the_stop_short(self):
        process = self.spawn('--stop-delay', '2', grace=30.0)
        client = self.connect()
        self.assertEqual(self.state(client)['pid'], process.pid)
        self.assertTrue(signal_exactly(process.pid, self.base, signal.SIGTERM))
        until(lambda: not os.path.exists(self.path), WAIT, 'The stop did not begin')
        time.sleep(0.3)
        self.assertTrue(signal_exactly(process.pid, self.base, signal.SIGTERM))
        self.assertEqual(process.wait(WAIT), 0, self.said(process))
        self.assertLeftNothing()

    def test_sigterm_while_the_stores_open_stops_it_cleanly(self):
        process = self.spawn('--start-delay', '3', grace=30.0)
        until(lambda: locks.held(os.path.join(self.data, locks.DATA_LOCK)), START, 'It did not start')
        self.assertTrue(signal_exactly(process.pid, self.base, signal.SIGTERM))
        self.assertEqual(process.wait(WAIT), 0, self.said(process))
        self.assertLeftNothing()

    def assertInterruptedByTheEnd(self, client, task_id):
        """The run `task_id` was closed by the daemon told to end (WP-237): failed, the code `interrupted`, its
        message the service's end, once."""
        reason = 'Interrupted: Tureen’s background service was ended, as at a logout or a shutdown'
        self.assertEqual(daemons.ended_words(), reason)
        found = client.call('GetTask', {'id': task_id}, WAIT)
        self.assertEqual(found['status']['state'], rec.FAILED)
        self.assertEqual(found['status']['message']['parts'], [{'text': reason}])
        rows = client.call('events/read', {'taskId': task_id}, WAIT)
        last = rows[-1]['event']
        self.assertEqual((last['type'], last['code'], last['message']), (ev.RUN_ERROR, 'interrupted', reason))
        self.assertEqual([row['event']['type'] for row in rows].count(ev.RUN_ERROR), 1)

    def test_sigterm_with_a_run_in_progress_closes_it_as_interrupted_by_the_end(self):
        process = self.spawn(grace=30.0)
        client = self.connect()
        pid = self.state(client)['pid']
        self.assertEqual(pid, process.pid)
        task = self.working(client, 'waits')
        stream = client.stream('events/subscribe', {'taskId': task['id']})
        stream.next(WAIT)
        self.assertTrue(signal_exactly(pid, self.base, signal.SIGTERM))
        self.assertEqual(process.wait(WAIT), 0, self.said(process))
        self.assertLeftNothing()
        # The run was closed, and its stream with it: the stream's reader takes the last line on its own thread.
        until(lambda: stream.reason is not None, WAIT, 'The stream did not close')
        self.assertEqual(stream.reason, 'finished')
        self.assertInterruptedByTheEnd(self.attach(), task['id'])

    def test_sigint_stops_it_too_and_closes_a_working_run_the_same_while_a_waiting_one_waits_on(self):
        process = self.spawn(grace=30.0)
        client = self.connect()
        self.assertEqual(self.state(client)['pid'], process.pid)
        task = self.working(client, 'waits')
        waits = client.call('SendMessage', started('pauses'), WAIT)['task']
        until(lambda: client.call('GetTask', {'id': waits['id']}, WAIT)['status']['state'] == rec.INPUT_REQUIRED,
              WAIT, 'The run did not come to wait')
        self.assertTrue(signal_exactly(process.pid, self.base, signal.SIGINT))
        self.assertEqual(process.wait(WAIT), 0, self.said(process))
        self.assertLeftNothing()
        again = self.attach()
        self.assertInterruptedByTheEnd(again, task['id'])
        self.assertEqual(again.call('GetTask', {'id': waits['id']}, WAIT)['status']['state'], rec.INPUT_REQUIRED)

    def test_a_run_its_person_stopped_stays_cancelled_through_the_end(self):
        process = self.spawn(grace=30.0)
        client = self.connect()
        self.assertEqual(self.state(client)['pid'], process.pid)
        task = self.working(client, 'waits')
        client.call('CancelTask', {'id': task['id']}, WAIT)
        until(lambda: client.call('GetTask', {'id': task['id']}, WAIT)['status']['state'] == rec.CANCELED, WAIT,
              'The run was not stopped')
        self.assertTrue(signal_exactly(process.pid, self.base, signal.SIGTERM))
        self.assertEqual(process.wait(WAIT), 0, self.said(process))
        again = self.attach()
        self.assertEqual(again.call('GetTask', {'id': task['id']}, WAIT)['status']['state'], rec.CANCELED)
        rows = again.call('events/read', {'taskId': task['id']}, WAIT)
        self.assertNotIn(ev.RUN_ERROR, [row['event']['type'] for row in rows])

    def test_a_daemon_a_command_starts_is_in_a_session_of_its_own(self):
        # So a terminal's Ctrl+C, sent to its foreground process group, reaches the command alone, which cancels its
        # own run through its connection (`test_cli_run`): never the daemon's end, which interrupts every run.
        pid = self.state(self.attach())['pid']
        self.assertEqual(os.getsid(pid), pid)
        self.assertNotEqual(os.getsid(pid), os.getsid(0))
        self.assertEqual(os.getpgid(pid), pid)

    def test_after_sigkill_mid_run_a_new_daemon_starts_and_reads_the_run_as_failed(self):
        process = self.spawn(grace=30.0)
        client = self.connect()
        self.assertEqual(self.state(client)['pid'], process.pid)
        task = self.working(client, 'waits')
        self.assertTrue(signal_exactly(process.pid, self.base))
        process.wait(WAIT)
        self.assertTrue(os.path.exists(self.path))  # left behind, and stale
        self.assertFalse(locks.held(attaching.lock_path(self.runtime)))
        again = self.attach()
        self.assertNotEqual(self.state(again)['pid'], process.pid)
        found = again.call('GetTask', {'id': task['id']}, WAIT)
        self.assertEqual(found['status']['state'], rec.FAILED)
        events = [item['event'] for item in again.call('events/read', {'taskId': task['id']}, WAIT)]
        self.assertEqual(events[-1]['type'], ev.RUN_ERROR)
        self.assertEqual(events[-1]['code'], 'interrupted')


class Versions(DaemonCase):
    """There is no earlier release with a daemon: the earlier one is `daemon_child` started with an earlier
    `--version`. Every folder the children could find by themselves is the test's."""
    OLD, NEW = '0.0-test', '0.1-test'

    def setUp(self):
        super().setUp()
        folders = {name: os.path.join(self.base, name.lower()) for name in FOLDERS}
        for folder in folders.values():
            os.makedirs(folder, 0o700)
        patcher = patch.dict(os.environ, folders)
        patcher.start()
        self.addCleanup(patcher.stop)

    def old(self, *extra, version=OLD):
        """The earlier daemon, started by the test, with a client of its own."""
        process = self.spawn('--version', version, *extra, grace=30.0)
        client = self.connect()
        self.assertEqual(self.state(client)['pid'], process.pid)
        return process, client


class TakeOverTests(Versions):
    """A window of a later version takes an earlier daemon over (PM7, C41): the later window is
    `window_context.engine_of` at a later version, whose new daemon is the same child at that version."""

    def new(self, version=Versions.NEW, **options):
        """A window's engine at `version`, the later daemon its own version's: (engine, what the take-over said)."""
        engine, took_over = engine_of(version, runtime=self.runtime, data=self.data,
                                      command=self.command(GRACE, '--version', version), deadline=START, **options)
        self.addCleanup(engine.close)
        self.state(engine.connection)
        return engine, took_over

    def test_a_later_window_takes_over_and_the_working_run_reads_as_interrupted_by_the_update(self):
        process, client = self.old()
        # A window of the earlier version still attached, told why its daemon goes.
        watcher = Connection.open(self.path, hello('old window', self.OLD, 'window'))
        self.addCleanup(watcher.close)
        told = []
        watcher.on(attaching.EXITING, told.append)
        task = self.working(client, 'waits')
        waits = client.call('SendMessage', started('pauses'), WAIT)['task']
        until(lambda: client.call('GetTask', {'id': waits['id']}, WAIT)['status']['state'] == rec.INPUT_REQUIRED,
              WAIT, 'The run did not come to wait')
        progress: list = []
        engine, took_over = self.new(progress=progress.append)
        # The earlier daemon exited by itself, as asked, with the take-over's code, and nothing of it is left.
        self.assertEqual(process.wait(WAIT), daemons.TAKEN_OVER, self.said(process))
        self.assertEqual(took_over, {'exiting': True, 'version': self.OLD, 'working': 1})
        own.result(attaching.EXIT, took_over)
        self.assertIn('Tureen was updated: closing the background service of version 0.0-test…', progress)
        self.assertNotEqual(self.state(engine.connection)['pid'], process.pid)
        self.assertEqual(engine.connection.server['serverInfo']['version'], self.NEW)
        until(lambda: watcher.closed.is_set(), WAIT, 'The earlier window was not let go')
        self.assertEqual(told, [{'reason': attaching.UPDATE, 'version': self.NEW}])
        own.validator(attaching.EXITING).validate(told[0])
        log = Path(self.data, 'daemon.log').read_text()
        self.assertIn('Tureen 0.1-test (tureen) takes this daemon over: exiting, 1 runs in progress', log)
        # The working run was closed by the earlier daemon as a restart would close it, saying the update did it.
        reason = 'Interrupted by the update to Tureen 0.1-test'
        found = engine.get_task({'id': task['id']})
        self.assertEqual(found['status']['state'], rec.FAILED)
        self.assertEqual(found['status']['message']['parts'], [{'text': reason}])
        rows = engine.read_events({'taskId': task['id']})
        last = rows[-1]['event']
        self.assertEqual((last['type'], last['code'], last['message']), (ev.RUN_ERROR, 'interrupted', reason))
        self.assertIn('Working', [row.get('content') for row in rows])  # what it had said stays readable
        # Once only: the new daemon's restart rule found nothing left to close.
        self.assertEqual([row['event']['type'] for row in rows].count(ev.RUN_ERROR), 1)
        # A run waiting for an answer waits on, stored, as across any restart (walk-through 9).
        self.assertEqual(engine.get_task({'id': waits['id']})['status']['state'], rec.INPUT_REQUIRED)

    def test_two_later_windows_take_an_idle_daemon_over_once_and_attach_to_one_new_daemon(self):
        process, client = self.old()
        client.close()
        found: dict = {}

        def take(name):
            engine, took_over = engine_of(self.NEW, runtime=self.runtime, data=self.data,
                                          command=self.command(GRACE, '--version', self.NEW), deadline=START)
            found[name] = (engine, took_over, engine.connection.call('test/state', {}, WAIT)['pid'])
        began = time.monotonic()
        takers = [threading.Thread(target=take, args=(name,)) for name in 'ab']
        for taker in takers:
            taker.start()
        for taker in takers:
            taker.join(START + WAIT)
        for engine, _took, pid in found.values():
            self.addCleanup(engine.close)
            if pid not in self.pids:
                self.pids.append(pid)
        self.assertEqual(sorted(found), ['a', 'b'])
        self.assertEqual(process.wait(WAIT), daemons.TAKEN_OVER, self.said(process))
        pids = {pid for _engine, _took, pid in found.values()}
        self.assertEqual(len(pids), 1, pids)
        self.assertNotIn(process.pid, pids)
        self.assertLess(time.monotonic() - began, START)
        # A daemon one of them started as the other did finds the lock held, and exits.
        until(lambda: [daemon for daemon in ours(self.runtime) if is_daemon(daemon)] == list(pids), WAIT,
              f'More than one daemon: {[daemon for daemon in ours(self.runtime) if is_daemon(daemon)]}')
        # Each was answered, or found it going; none of its runs was in progress.
        for _engine, took, _pid in found.values():
            self.assertIn(took, ({'exiting': True, 'version': self.OLD, 'working': 0}, {}, None))

    def test_none_but_an_unmarked_window_of_a_later_version_takes_it_over_and_a_later_daemon_is_left(self):
        process, client = self.old(version='0.2-test')
        refusals = []
        for name, version, kind in (('earlier', '0.1-test', 'window'), ('same', '0.2-test', 'window'),
                                    ('unordered', '0.2-test-dev', 'window'), ('command', '0.3-test', 'command')):
            asker = Connection.open(self.path, hello(name, version, kind))
            try:
                with self.assertRaises(EngineError) as refused:
                    asker.call(attaching.EXIT, {'version': version, 'reason': attaching.UPDATE}, WAIT)
            finally:
                asker.close()
            refusals.append((name, refused.exception.code))
        # A command of a later version may ask (step 3), and is refused here: the test's own client is attached.
        self.assertEqual(refusals, [('earlier', -32004), ('same', -32004), ('unordered', -32004),
                                    ('command', -32004)])
        # An MCP client cannot say it is one to the engine's handshake; through the door it has no engine call, so
        # `daemon/exit` is unknown to it.
        with self.assertRaises(InvalidParamsError):
            Connection.open(self.path, hello('mcp', '0.3-test', 'mcp'))
        door = bridge.opening('0.3-test')(self.path, WAIT)[0]
        try:
            door.sock.settimeout(WAIT)
            door.sock.sendall(json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': attaching.EXIT,
                                          'params': {'version': '0.3-test', 'reason': attaching.UPDATE}}).encode()
                              + b'\n')
            with door.sock.makefile('rb') as reader:
                self.assertEqual(json.loads(reader.readline())['error']['code'], -32601)
        finally:
            door.close()
        # Something the daemon started may never ask, whatever it says it is.
        self.assertEqual(client.call('test/askExit', {}, WAIT), {'said': '-32050'})
        self.assertEqual(client.call('test/askExit', {'kind': 'command'}, WAIT), {'said': '-32050'})
        # A window of an earlier version: told the daemon is later, which is left serving and not counted.
        with self.assertRaises(OtherVersion) as other:
            engine_of('0.1-test', runtime=self.runtime, data=self.data, command=['false'], deadline=START)
        self.assertTrue(other.exception.newer)
        self.assertEqual(other.exception.version, '0.2-test')
        until(lambda: self.state(client)['attached'] == 1, WAIT, 'A client of another version was counted')
        self.assertAlive(process.pid)

    def test_a_daemon_that_does_not_go_within_the_bound_is_said_and_left_untouched(self):
        process, client = self.old('--ignore-exit')
        with patch.object(attaching, 'TAKE_OVER_SECONDS', 1.0), self.assertRaises(attaching.TakeOverFailed) as failed:
            engine_of(self.NEW, runtime=self.runtime, data=self.data, command=['false'], deadline=START)
        self.assertEqual((failed.exception.version, failed.exception.refused), (self.OLD, False))
        self.assertAlive(process.pid)
        self.assertEqual(self.state(client)['pid'], process.pid)  # still serving, as it was
        self.assertEqual([daemon for daemon in ours(self.runtime) if is_daemon(daemon)], [process.pid])


class CommandTakeOverTests(Versions):
    """A command of a later version takes an earlier daemon over only while nothing is in use (decision 7 of step
    3): no other client, no run working or waiting, no job. Refused, the daemon serves on and nothing of it moves.
    The asking command is attached as any command is, and is no other client."""

    def asker(self, version=Versions.NEW):
        made = Connection.open(self.path, hello('asker', version, 'command'))
        self.addCleanup(made.close)
        made.version = version
        return made

    def ask(self, asker):
        return asker.call(attaching.EXIT, {'version': asker.version, 'reason': attaching.UPDATE}, WAIT)

    def alone(self, asker):
        until(lambda: asker.call('test/state', {}, WAIT)['attached'] == 1, WAIT, 'Another client was still counted')

    def refused(self, asker, held, clients=None):
        with self.assertRaises(EngineError) as refused:
            self.ask(asker)
        self.assertEqual(refused.exception.code, -32004)
        found = refused.exception.data
        own.validator(f'{attaching.EXIT}#refused').validate(found)
        self.assertEqual(found, {'reason': attaching.IN_USE, 'version': self.OLD, 'held': held,
                                 'clients': clients or {}})
        return found

    def unchanged(self, asker, task, state):
        """The run is as it was before the refusal: its state, and every event of it."""
        rows = asker.call('events/read', {'taskId': task['id']}, WAIT)
        self.assertEqual(asker.call('GetTask', {'id': task['id']}, WAIT)['status']['state'], state)
        return rows

    def test_an_idle_daemon_is_taken_over_by_a_later_command(self):
        process, client = self.old()
        client.close()
        asker = self.asker()
        self.alone(asker)
        answer = self.ask(asker)
        self.assertEqual(answer, {'exiting': True, 'version': self.OLD, 'working': 0})
        own.result(attaching.EXIT, answer)
        self.assertEqual(process.wait(WAIT), daemons.TAKEN_OVER, self.said(process))
        self.assertLeftNothing()
        self.assertIn('Tureen 0.1-test (asker) takes this daemon over: exiting, 0 runs in progress',
                      Path(self.data, 'daemon.log').read_text())

    def test_every_other_client_is_in_the_way_whatever_its_kind(self):
        process, client = self.old()  # the test's own client: a command, of no version this one orders
        asker = self.asker()
        self.refused(asker, [attaching.CLIENTS], {'command': 1})
        window = Connection.open(self.path, hello('window', self.OLD, 'window'))
        self.addCleanup(window.close)
        outside = bridge.opening(self.OLD)(self.path, WAIT)[0]  # an MCP client, through the door
        self.addCleanup(outside.close)
        self.refused(asker, [attaching.CLIENTS], {'command': 1, 'window': 1, 'mcp': 1})
        # Another command of a later version is not in the way: it is taking the daemon over too.
        other = self.asker('0.3-test')
        self.refused(other, [attaching.CLIENTS], {'command': 1, 'window': 1, 'mcp': 1})
        self.assertIn('Tureen 0.1-test (asker, a command) may not take this daemon over: clients',
                      Path(self.data, 'daemon.log').read_text())
        for made in (client, window):
            self.assertEqual(made.call('test/state', {}, WAIT)['pid'], process.pid)
        self.assertAlive(process.pid)

    def test_a_working_run_is_in_the_way_and_goes_on_to_finish(self):
        process, client = self.old()
        task = self.working(client, 'gated')
        before = settled(client, task)
        client.close()
        asker = self.asker()
        self.alone(asker)
        self.refused(asker, [attaching.WORKING])
        self.assertEqual(self.unchanged(asker, task, rec.WORKING), before)
        self.assertEqual(asker.call('test/state', {}, WAIT)['pid'], process.pid)
        asker.close()
        Path(self.data, 'open').touch()
        # The run finishes with nobody attached, and the daemon then exits as it does, not taken over.
        self.assertEqual(process.wait(WAIT), daemons.OK, self.said(process))
        again = self.attach()
        found = again.call('GetTask', {'id': task['id']}, WAIT)
        self.assertEqual(found['status']['state'], rec.COMPLETED)
        rows = again.call('events/read', {'taskId': task['id']}, WAIT)
        # What it had said is kept, its text now whole; nothing of it was taken back.
        self.assertEqual(without_text(rows[:len(before)]), without_text(before))
        self.assertEqual(rows[-1]['event']['type'], ev.RUN_FINISHED)

    def test_a_run_waiting_for_an_answer_is_in_the_way_and_waits_on(self):
        process, client = self.old()
        task = client.call('SendMessage', started('pauses'), WAIT)['task']
        until(lambda: client.call('GetTask', {'id': task['id']}, WAIT)['status']['state'] == rec.INPUT_REQUIRED,
              WAIT, 'The run did not come to wait')
        before = client.call('events/read', {'taskId': task['id']}, WAIT)
        client.close()
        asker = self.asker()
        self.alone(asker)
        self.refused(asker, [attaching.WAITING])
        self.assertEqual(self.unchanged(asker, task, rec.INPUT_REQUIRED), before)
        self.assertEqual(asker.call('test/state', {}, WAIT)['pid'], process.pid)
        self.assertAlive(process.pid)

    def test_a_job_is_in_the_way_until_it_ends(self):
        process, client = self.old()
        job = client.call('test/job', {}, WAIT)['id']
        client.close()
        asker = self.asker()
        self.alone(asker)
        self.refused(asker, [attaching.JOBS])
        self.assertEqual(asker.call('jobs/get', {'id': job}, WAIT)['state'], 'working')
        Path(self.data, 'job-open').touch()
        until(lambda: asker.call('jobs/get', {'id': job}, WAIT)['state'] == 'completed', WAIT, 'The job did not end')
        # Once nothing is in use, the same command is granted it.
        self.assertEqual(self.ask(asker)['exiting'], True)
        self.assertEqual(process.wait(WAIT), daemons.TAKEN_OVER, self.said(process))

    def test_every_reason_is_said_at_once(self):
        process, client = self.old()
        task = self.working(client, 'gated')
        waits = client.call('SendMessage', started('pauses'), WAIT)['task']
        until(lambda: client.call('GetTask', {'id': waits['id']}, WAIT)['status']['state'] == rec.INPUT_REQUIRED,
              WAIT, 'The run did not come to wait')
        client.call('test/job', {}, WAIT)
        self.refused(self.asker(), list(attaching.HELD), {'command': 1})
        self.assertEqual(client.call('GetTask', {'id': task['id']}, WAIT)['status']['state'], rec.WORKING)
        Path(self.data, 'open').touch()
        Path(self.data, 'job-open').touch()
        until(lambda: client.call('GetTask', {'id': task['id']}, WAIT)['status']['state'] == rec.COMPLETED, WAIT,
              'The working run did not finish')


class BuildTakeOverTests(Versions):
    """Another build of one version (WP-383), told by the stamps of the daemon and of who asks: the daemon of another
    build is `daemon_child` with another `--build` at the same `--version`, and this process's is `attach.BUILD`."""
    HERE, THERE = 'aaaa1111', 'bbbb2222'

    def built(self, stamp):
        """This process of the build `stamp`, for the test."""
        patcher = patch.object(attaching, 'BUILD', stamp)
        patcher.start()
        self.addCleanup(patcher.stop)

    def new(self, stamp=THERE, **options):
        """A window's engine of this process, the daemon it would start of the build `stamp`."""
        engine, took_over = engine_of(self.OLD, runtime=self.runtime, data=self.data, deadline=START,
                                      command=self.command(GRACE, '--version', self.OLD, '--build', stamp), **options)
        self.addCleanup(engine.close)
        self.state(engine.connection)
        return engine, took_over

    def asker(self, kind='command', version=None):
        made = Connection.open(self.path, hello('asker', version or self.OLD, kind))
        self.addCleanup(made.close)
        return made

    def ask(self, asker, version=None, **build):
        return asker.call(attaching.EXIT, {'version': version or self.OLD, 'reason': attaching.UPDATE, **build}, WAIT)

    def refusal(self, asker, version=None, **build):
        with self.assertRaises(EngineError) as refused:
            self.ask(asker, version, **build)
        self.assertEqual(refused.exception.code, -32004)
        own.validator(f'{attaching.EXIT}#refused').validate(refused.exception.data)
        return refused.exception.data

    def waits(self, client):
        task = client.call('SendMessage', started('pauses'), WAIT)['task']
        until(lambda: client.call('GetTask', {'id': task['id']}, WAIT)['status']['state'] == rec.INPUT_REQUIRED,
              WAIT, 'The run did not come to wait')
        return task

    def test_the_daemon_says_its_stamp_and_goes_for_another_or_a_later_version_alone(self):
        process, client = self.old('--build', self.HERE)
        self.assertEqual(client.server['build'], self.HERE)
        not_later = {'reason': attaching.NOT_LATER, 'version': self.OLD}
        window = self.asker('window')
        self.assertEqual(self.refusal(window, build=self.HERE), not_later)
        self.assertEqual(self.refusal(window), not_later)
        self.assertEqual(self.refusal(window, version='0.0', build=self.THERE), not_later)  # one of no order
        self.assertAlive(process.pid)
        # A later version is granted it whatever its stamp: the same, or one of another form.
        self.assertEqual(self.ask(window, version=self.NEW, build='v2:' + self.HERE)['exiting'], True)
        self.assertEqual(process.wait(WAIT), daemons.TAKEN_OVER, self.said(process))

    def test_an_earlier_version_of_another_build_is_refused(self):
        process, _client = self.old('--build', self.HERE, version='0.2-test')
        self.assertEqual(self.refusal(self.asker('window'), version='0.1-test', build=self.THERE),
                         {'reason': attaching.NOT_LATER, 'version': '0.2-test'})
        self.assertAlive(process.pid)

    def test_a_daemon_with_no_stamp_says_none_and_goes_for_no_build(self):
        process, client = self.old()
        self.assertEqual(set(client.server), {'protocolVersion', 'serverInfo', 'serviceParameters',
                                              'agUiProtocolVersion', 'agentCard', 'dataFolder'})
        self.assertEqual(self.refusal(self.asker('window'), build=self.THERE),
                         {'reason': attaching.NOT_LATER, 'version': self.OLD})
        self.assertAlive(process.pid)

    def test_a_window_of_another_build_takes_over_and_the_working_run_is_interrupted_by_it(self):
        process, client = self.old('--build', self.HERE)
        watcher = self.asker('window')
        told: list = []
        watcher.on(attaching.EXITING, told.append)
        task, waiting = self.working(client, 'waits'), self.waits(client)
        self.built(self.THERE)
        progress: list = []
        engine, took_over = self.new(progress=progress.append)
        self.assertEqual(process.wait(WAIT), daemons.TAKEN_OVER, self.said(process))
        self.assertEqual(took_over, {'exiting': True, 'version': self.OLD, 'working': 1})
        self.assertIn('Another build of Tureen 0.0-test is running: closing its background service…', progress)
        self.assertNotEqual(self.state(engine.connection)['pid'], process.pid)
        self.assertEqual(engine.connection.server['build'], self.THERE)
        until(watcher.closed.is_set, WAIT, 'The window of the other build was not let go')
        self.assertEqual(told, [{'reason': attaching.UPDATE, 'version': self.OLD}])
        own.validator(attaching.EXITING).validate(told[0])
        log = Path(self.data, 'daemon.log').read_text()
        self.assertIn('Another build of Tureen 0.0-test (tureen) takes this daemon over: exiting, 1 runs in progress. '
                      f'Its build is {self.THERE}, this one {self.HERE}', log)
        reason = 'Interrupted by another build of Tureen 0.0-test'
        found = engine.get_task({'id': task['id']})
        self.assertEqual((found['status']['state'], found['status']['message']['parts']),
                         (rec.FAILED, [{'text': reason}]))
        ended = [row['event'] for row in engine.read_events({'taskId': task['id']})
                 if row['event']['type'] == ev.RUN_ERROR]
        self.assertEqual([(event['code'], event['message']) for event in ended], [('interrupted', reason)])
        self.assertEqual(engine.get_task({'id': waiting['id']})['status']['state'], rec.INPUT_REQUIRED)

    def test_a_chatgpt_connection_at_rest_does_not_hold_the_take_over(self):
        """Its server never answers a close, for which the sockets wait three seconds while Tureen goes on."""
        closed, ended = [], []

        def script(stream):
            until_ = time.monotonic() + WAIT * 3
            try:
                while time.monotonic() < until_:
                    try:
                        if Bare.frame(stream) == 8:
                            closed.append(time.monotonic())
                    except TimeoutError:
                        pass
            except (EOFError, OSError):
                ended.append(time.monotonic())
        bare = Bare(script)
        self.addCleanup(bare.end)
        process, client = self.old('--build', self.HERE)
        self.assertEqual(client.call('test/keptLine', {'url': bare.address}, WAIT), {'kept': ['']})
        self.built(self.THERE)
        self.new()
        self.assertEqual(process.wait(WAIT), daemons.TAKEN_OVER, self.said(process))
        until(lambda: ended, WAIT, 'The connection was left open')
        self.assertEqual(len(closed), 1)
        self.assertLess(ended[0] - closed[0], 2)
        log = Path(self.data, 'daemon.log').read_text()
        self.assertIn('ChatGPT connection closed for run one: Tureen ends; ', log)

    def test_the_same_stamp_or_none_on_a_side_takes_nothing_over(self):
        for there, here in ((self.HERE, self.HERE), (self.HERE, None), (None, self.HERE)):
            with self.subTest(daemon=there, window=here):
                process, client = self.old(*(('--build', there) if there else ()))
                with patch.object(attaching, 'BUILD', here):
                    engine, took_over = self.new()
                self.assertIsNone(took_over)
                self.assertEqual(self.state(engine.connection)['pid'], process.pid)
                self.assertNotIn('take this daemon over', Path(self.data, 'daemon.log').read_text())
                self.assertNotIn('takes this daemon over', Path(self.data, 'daemon.log').read_text())
                engine.close()
                client.close()
                self.assertTrue(signal_exactly(process.pid, self.base, signal.SIGTERM))
                self.assertEqual(process.wait(WAIT), daemons.OK, self.said(process))

    def test_attaching_again_another_build_is_left_and_not_asked(self):
        process, client = self.old('--build', self.HERE)
        self.built(self.THERE)
        with self.assertRaises(attaching.OtherBuild) as other:
            engine_of(self.OLD, again=True, runtime=self.runtime, data=self.data, command=['false'], deadline=START)
        self.assertEqual(other.exception.version, self.OLD)
        self.assertEqual(self.state(client)['pid'], process.pid)
        self.assertNotIn('takes this daemon over', Path(self.data, 'daemon.log').read_text())

    def test_another_build_that_stays_or_comes_again_is_said_as_an_earlier_version_is(self):
        process, client = self.old('--build', self.HERE, '--ignore-exit')
        self.built(self.THERE)
        with patch.object(attaching, 'TAKE_OVER_SECONDS', 1.0), self.assertRaises(attaching.TakeOverFailed) as failed:
            engine_of(self.OLD, runtime=self.runtime, data=self.data, command=['false'], deadline=START)
        self.assertIn('did not exit to make way', explain(failed.exception, self.data)[1])
        self.assertEqual(self.state(client)['pid'], process.pid)
        self.assertTrue(signal_exactly(process.pid, self.base, signal.SIGTERM))
        process.wait(WAIT)
        _process, client = self.old('--build', self.HERE)
        client.close()
        with self.assertRaises(OtherVersion) as other:
            self.new('cccc3333')
        self.assertNotIsInstance(other.exception, attaching.OtherBuild)
        self.assertIn('Tureen 0.0-test is still running in the background', explain(other.exception, self.data)[1])

    def test_an_idle_daemon_goes_for_a_command_of_another_build(self):
        process, client = self.old('--build', self.HERE)
        client.close()
        asker = self.asker()
        until(lambda: self.state(asker)['attached'] == 1, WAIT, 'Another client was still counted')
        self.assertEqual(self.ask(asker, build=self.THERE), {'exiting': True, 'version': self.OLD, 'working': 0})
        self.assertEqual(process.wait(WAIT), daemons.TAKEN_OVER, self.said(process))
        self.assertLeftNothing()

    def test_whatever_is_in_use_keeps_it_from_a_command_a_second_of_the_same_build_too(self):
        process, client = self.old('--build', self.HERE)
        asker = self.asker()

        def held(what, **clients):
            self.assertEqual(self.refusal(asker, build=self.THERE),
                             {'reason': attaching.IN_USE, 'version': self.OLD, 'held': what, 'clients': clients})
        job = client.call('test/job', {}, WAIT)['id']
        task = self.working(client, 'gated')
        client.close()
        until(lambda: self.state(asker)['attached'] == 1, WAIT, 'Another client was still counted')
        held([attaching.WORKING, attaching.JOBS])
        Path(self.data, 'job-open').touch()
        until(lambda: asker.call('jobs/get', {'id': job}, WAIT)['state'] == 'completed', WAIT, 'The job did not end')
        held([attaching.WORKING])
        Path(self.data, 'open').touch()
        until(lambda: asker.call('GetTask', {'id': task['id']}, WAIT)['status']['state'] == rec.COMPLETED, WAIT,
              'The working run did not finish')
        # Nothing runs: another command of the asker's build, refused before and working on, is in the way.
        second = self.asker()
        held([attaching.CLIENTS], command=1)
        window = self.asker('window')
        outside = bridge.opening(self.OLD)(self.path, WAIT)[0]
        self.addCleanup(outside.close)
        held([attaching.CLIENTS], command=1, window=1, mcp=1)
        for made in (second, window):
            made.close()
        outside.close()
        until(lambda: self.state(asker)['attached'] == 1, WAIT, 'Another client was still counted')
        self.waits(asker)
        held([attaching.WAITING])
        self.assertAlive(process.pid)


class LifeTests(unittest.TestCase):
    """`Life.end_if`: the look at what is in use and the decision to end are one step, which no client attaching
    comes between."""

    def test_a_client_that_attaches_while_it_looks_waits_and_is_then_refused(self):
        from src.daemon import Life
        life = Life(lambda: True, 30.0)
        self.assertTrue(life.attach(('window', '1')))
        self.assertEqual(life.end_if(lambda clients: {'held': ['clients'], 'clients': clients}),
                         {'held': ['clients'], 'clients': {('window', '1'): 1}})
        self.assertFalse(life.ending)
        life.leave(('window', '1'))
        looking, attached = threading.Event(), []
        late = threading.Thread(target=lambda: attached.append(life.attach(('command', '1'))))

        def held(clients):
            looking.set()
            late.start()
            late.join(0.3)  # it cannot attach while the look is under way
            self.assertTrue(late.is_alive())
            self.assertEqual(clients, {})
            return None
        self.assertIsNone(life.end_if(held))
        late.join(WAIT)
        self.assertEqual(attached, [False])
        self.assertTrue(life.ending)
        # Ending already: granted again, nothing looked at.
        self.assertIsNone(life.end_if(lambda clients: self.fail('looked again')))


class ContainTests(unittest.TestCase):
    """`Daemon._contain` (WP-176, fix point 8): decisions one at a time, the setting read again under the lock just
    before the mode is kept, so the mode kept is that of the setting's last value. `contain.decide` is faked: nothing
    is started."""

    def test_decisions_are_one_at_a_time_and_the_last_value_of_the_setting_wins(self):
        from unittest import mock
        from src.settings_registry import CONTAIN
        from src.tools import contain
        setting = {'value': True}
        engine = types.SimpleNamespace(containment=None, get_settings=lambda params: {
            'values': {CONTAIN: {'value': setting['value']}}})
        engine.mode_decided = lambda found: setattr(engine, 'containment', found)
        daemon = daemons.Daemon('/nonexistent-runtime', '/nonexistent-data', '1', 1.0, (), 1.0)
        daemon.runtime = types.SimpleNamespace(engine=engine)  # type: ignore[assignment]
        inside, overlapped, decided = [0], [], []
        first_in, let_go = threading.Event(), threading.Event()

        def decide(enabled, own=(), **_given):
            inside[0] += 1
            overlapped.append(inside[0] > 1)
            decided.append(enabled)
            if len(decided) == 1:
                first_in.set()
                let_go.wait(WAIT)
            inside[0] -= 1
            return contain.Check(contain.CONTAINED if enabled else contain.ASK_BY_RULE)
        with mock.patch.object(daemons.contain, 'decide', decide):
            first = threading.Thread(target=daemon._contain)
            first.start()
            self.assertTrue(first_in.wait(WAIT))
            setting['value'] = False  # switched off while the first decision runs
            second = threading.Thread(target=daemon._contain)
            second.start()
            second.join(0.3)
            self.assertTrue(second.is_alive())  # it waits for the first
            let_go.set()
            first.join(WAIT)
            second.join(WAIT)
        self.assertEqual(overlapped, [False] * len(decided))
        # The first saw the change before keeping its mode and decided again; the second agrees.
        self.assertEqual(decided, [True, False, False])
        self.assertEqual(engine.containment.mode, contain.ASK_BY_RULE)


class VersionTests(unittest.TestCase):
    def test_versions_are_compared_by_their_numbers(self):
        for first, second, order in (('0.21.0', '0.21.0', 0), ('0.21.0', '0.22.0', -1), ('0.22.0', '0.21.0', 1),
                                     ('0.9.0', '0.10.0', -1), ('1.0', '0.99.99', 1), ('0.21', '0.21.1', -1),
                                     ('0.0-test', '0.1-test', -1), ('0.21.0-dev', '0.22.0', -1),
                                     ('0.21', '0.21.0', None), ('0.21.0-dev', '0.21.0', None),
                                     ('tureen', '0.21.0', None), ('', '0.21.0', None), ('0.21.0', None, None),
                                     ('v1.0', '1.0', None), ('1..0', '1.0', None)):
            with self.subTest(first=first, second=second):
                self.assertEqual(attaching.compare_versions(first, second), order)
        self.assertTrue(OtherVersion('0.22.0', '0.21.0').newer)
        self.assertFalse(OtherVersion('0.20.0', '0.21.0').newer)
        self.assertTrue(OtherVersion('0.21.0-dev', '0.21.0').unordered)


class ProcessTests(DaemonCase):
    def test_it_is_not_dumpable_and_loads_no_toolkit(self):
        client = self.attach()
        found = self.state(client)
        self.assertFalse(found['dumpable'])
        self.assertEqual(found['toolkit'], [])
        if os.geteuid() != 0:  # root reads any process's environment
            with self.assertRaises(PermissionError):
                Path(f'/proc/{found["pid"]}/environ').read_bytes()
        self.assertIn('not dumpable', Path(found['log']).read_text())

    def test_it_reaps_an_orphan_it_adopted_and_leaves_its_own_children_to_their_owner(self):
        client = self.attach(5.0)
        pid = self.state(client)['pid']
        found = client.call('test/orphan', {}, WAIT)
        self.assertEqual(found['code'], 7, 'The reaper took the status of a child the daemon waits for')
        orphan = found['orphan']
        parent = Path(f'/proc/{orphan}/stat').read_text().rsplit(')', 1)[1].split()[1]
        self.assertEqual(int(parent), pid, 'The orphan was not adopted')
        until(lambda: not os.path.exists(f'/proc/{orphan}'), WAIT, 'The orphan was left a zombie')
        self.assertGreaterEqual(self.state(client)['reaped'], 1)

    def test_a_socket_handed_to_it_is_served_and_left_to_its_owner(self):
        os.makedirs(self.runtime, 0o700)
        listening = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(listening.close)
        listening.bind(self.path)
        listening.listen(8)
        inode = os.stat(self.path).st_ino
        fd = listening.fileno()
        process = self.spawn('--listen-fd', str(fd), pass_fds=(fd,))
        client = self.connect()
        found = self.state(client)
        self.assertTrue(found['passed'])
        self.assertEqual(self.run_to_end(client)['status']['state'], rec.COMPLETED)
        client.close()
        self.assertEqual(process.wait(GRACE + WAIT), 0, self.said(process))
        self.assertEqual(os.stat(self.path).st_ino, inode)
        probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        probe.connect(self.path)  # still listening, for its owner
        probe.close()
        not_ours = self.spawn('--listen-fd', str(fd), '--listen-pid', 'other', pass_fds=(fd,))
        self.assertEqual(not_ours.wait(WAIT), 6, self.said(not_ours))
        self.assertEqual(os.stat(self.path).st_ino, inode)

    def test_the_launcher_starts_the_daemon_with_the_applications_kinds_and_no_toolkit(self):
        package = os.path.join(self.base, 'tureen-launcher')
        os.makedirs(package)
        os.symlink(ROOT / 'src', os.path.join(package, 'tureen'))
        text = (ROOT / 'src' / 'tureen.in').read_text()
        for key, value in (('@PYTHON@', sys.executable), ('@VERSION@', '0.0-launcher'), ('@pkgdatadir@', package),
                           ('@localedir@', os.path.join(package, 'locale'))):
            text = text.replace(key, value)
        script = os.path.join(package, 'launch')
        Path(script).write_text(text)
        env = {**os.environ, 'TUREEN_DAEMON_DUMPABLE': '1'}
        process = subprocess.Popen([sys.executable, script, 'daemon', '--runtime', self.runtime, '--data', self.data,
                                    '--grace', str(GRACE)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, cwd='/', env=env)
        self.processes.append(process)
        client = self.connect()
        card = client.server['agentCard']
        self.assertEqual(client.server['serverInfo']['version'], '0.0-launcher')
        self.assertEqual({skill['id'] for skill in card['skills']},
                         {'decision', 'image', 'comparison', 'conversation', 'chat', 'generate', 'tool', 'agent',
                          'recipe'})
        maps = Path(f'/proc/{process.pid}/maps').read_text()
        for library in ('libgtk-4', 'libadwaita'):
            self.assertNotIn(library, maps)
        client.close()
        self.assertEqual(process.wait(GRACE + WAIT), 0)
        self.assertLeftNothing()


class SignalWatchTests(unittest.TestCase):
    """GLib has had its signal watch under two names; the daemon must find it under either."""

    def test_the_watch_is_found_under_the_newer_name_and_under_the_older_one(self):
        import gi
        from gi.repository import GLib
        calls = []

        def older(*args):
            calls.append(args)
            return 7
        seen = []
        source = daemons._signal_add(GLib.PRIORITY_HIGH, signal.SIGUSR2, lambda *a: seen.append(a) or False, 1)
        self.addCleanup(GLib.source_remove, source)
        self.assertGreater(source, 0)
        with patch.object(gi, 'require_version', side_effect=ValueError('Namespace GLibUnix not available')), \
                patch.object(GLib, 'unix_signal_add', older, create=True):
            self.assertEqual(daemons._signal_add(1, 2, 3, 4), 7)
        self.assertEqual(calls, [(1, 2, 3, 4)])


class UnitFileTests(unittest.TestCase):
    def test_the_systemd_units_name_the_socket_the_daemon_serves(self):
        unit = (ROOT / 'data' / 'tureen.socket').read_text()
        self.assertIn(f'ListenStream=%t/tureen/{attaching.SOCKET}\n', unit)
        self.assertIn('SocketMode=0600\n', unit)
        service = (ROOT / 'data' / 'tureen.service.in').read_text()
        self.assertIn('ExecStart=@bindir@/tureen daemon\n', service)
        self.assertEqual(attaching.socket_path(attaching.runtime_folder({'XDG_RUNTIME_DIR': '/run/user/7'})),
                         f'/run/user/7/tureen/{attaching.SOCKET}')


if __name__ == '__main__':
    unittest.main()
