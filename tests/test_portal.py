"""Commands in the Flatpak's own sandbox (step 7, WP-185, `tools.portal`), against a fake portal connection: nothing
is started and nothing is signalled. What `Spawn` is given for each case; the ending exactly as the trial settled it
(at the limit the group's SIGKILL alone; after `SpawnExited` one SIGKILL to the sandbox's first process only where it
is still the `bwrap` it was, under process 1; none before `SpawnExited`; a sandbox that never says it started given up,
in words); output read until `SpawnExited` while the pipe stays open; a lost connection; the start-up check's causes,
their words and the mode it gives, and `contain.decide` in the Flatpak (`flatpak.FLATPAK_INFO` faked)."""
import os
import signal
import tempfile
import threading
import time
import unittest
from unittest import mock

from src import flatpak
from src.tools import contain, portal, runner

WAIT = 10.0


class FakeBus:
    """The portal's connection, as `portal.Bus` is used: each `Spawn` and `SpawnSignal` is kept, and what the portal
    would say is said by `told`, from another thread, as the real one is. `started(bus, pid, fds)` is the case's: what
    the 'sandbox' does once spawned (it may keep a copy of the output's descriptor); `signalled(bus, pid, number,
    group)` what a signal does."""

    def __init__(self, told, started=None, signalled=None, properties=(7, 1)):
        self.told, self.on_start, self.on_signal = told, started, signalled
        self.props = properties
        self.spawned: list = []
        self.signals: list = []
        self.lost = False
        self.closes = 0
        self.next = 100

    def say(self, name, *values, after=0.0):
        timer = threading.Timer(after, self.told, (name, values))
        timer.daemon = True
        timer.start()

    def closed(self):
        return self.lost

    def properties(self):
        if isinstance(self.props, BaseException):
            raise self.props
        return self.props

    def spawn(self, cwd, argv, fds, env, flags, options):
        self.next += 1
        self.spawned.append({'cwd': cwd, 'argv': argv, 'fds': sorted(fds), 'env': env, 'flags': flags,
                             'options': {key: [os.readlink(f'/proc/self/fd/{fd}') for fd in given]
                                         for key, given in options.items() if given}})
        if self.on_start is not None:
            self.on_start(self, self.next, {number: os.dup(fd) for number, fd in fds.items()})
        return self.next

    def signal(self, pid, number, group):
        self.signals.append((pid, number, group))
        if self.on_signal is not None:
            self.on_signal(self, pid, number, group)

    def close(self):
        self.closes += 1
        self.lost = True


class Stop:
    """A stop, as a run's cancel token is read."""

    def __init__(self):
        self.stopped = threading.Event()

    def stop(self):
        self.stopped.set()

    def is_cancelled(self):
        return self.stopped.is_set()


def writes(text, status=0, relpid=7, close=True, start=True, exit_after=0.05):
    """A sandbox that says it started (with `relpid`), writes `text` and ends with the wait status `status`; its copy
    of the output kept open where `close` is false (as a process it left behind would)."""
    kept: list = []

    def started(bus, pid, fds):
        os.write(fds[1], text.encode())
        for number, fd in fds.items():
            if close or number == 0:
                os.close(fd)
            else:
                kept.append(fd)
        if start:
            bus.say('SpawnStarted', pid, relpid)
        if status is not None:
            bus.say('SpawnExited', pid, status, after=exit_after)
    started.kept = kept  # type: ignore[attr-defined]
    return started


def until_signalled(relpid=7):
    """A sandbox that says it started and ends only when its group is signalled, with that signal."""
    def started(bus, pid, fds):
        for fd in fds.values():
            os.close(fd)
        bus.say('SpawnStarted', pid, relpid)

    def signalled(bus, pid, number, group):
        bus.say('SpawnExited', pid, number, after=0.05)  # a wait status of a process ended by `number`
    return started, signalled


class PortalCase(unittest.TestCase):
    def setUp(self):
        made = tempfile.TemporaryDirectory()
        self.addCleanup(made.cleanup)
        self.root = os.path.realpath(made.name)
        self.work = os.path.join(self.root, 'data', 'workspaces', 'default')
        os.makedirs(os.path.join(self.work, '.git'))
        info = os.path.join(self.root, 'flatpak-info')
        with open(info, 'w') as file:
            file.write('[Application]\nname=io.github.jackrabbithanna.Tureen\n')
        patched = mock.patch.object(flatpak, 'FLATPAK_INFO', info)
        patched.start()
        self.addCleanup(patched.stop)
        self.kills: list = []
        self.order: list = []
        self.handles: dict = {}
        for module, name, fake in ((portal.os, 'pidfd_open', self._pidfd),
                                   (portal.signal, 'pidfd_send_signal', self._kill)):
            patched = mock.patch.object(module, name, fake)
            patched.start()
            self.addCleanup(patched.stop)
        portal._unended.clear()
        self.addCleanup(portal._unended.clear)
        self.processes: dict = {}
        stat = mock.patch.object(portal, '_stat', lambda pid: self.processes.get(pid))
        stat.start()
        self.addCleanup(stat.stop)
        below = mock.patch.object(portal, '_below', lambda pid: [41, 42] if pid in self.processes else [])
        below.start()
        self.addCleanup(below.stop)
        self.bus = None

    def _pidfd(self, pid):
        """A pidfd as the real one is held: a descriptor of the test's own (of /dev/null), standing for `pid`."""
        handle = os.open(os.devnull, os.O_RDONLY)
        self.handles[handle] = pid
        if pid not in self.processes:
            os.close(handle)
            raise ProcessLookupError(3, 'No such process')
        return handle

    def _kill(self, handle, number):
        pid = self.handles[handle]
        self.kills.append((pid, number))
        self.order.append(('kill', pid))
        self.processes.pop(pid, None)

    def portal(self, started=None, signalled=None, properties=(7, 1)):
        def opener(told):
            def heard(name, values):
                self.order.append((name, values))
                told(name, values)
            self.bus = FakeBus(heard, started, signalled, properties)
            return self.bus
        found = portal.Portal(opener)
        self.addCleanup(found.close)
        return found

    def run_command(self, made, command='echo hi', **given):
        given.setdefault('writable', [self.work])
        given.setdefault('variables', portal.environment(None, None, '/home/someone')[0])
        return portal.run(command, self.work, where=portal.NO_NETWORK_WHERE, portal=made, **given)


class SpawnTests(PortalCase):
    def test_spawn_is_given_the_sandbox_the_folders_and_the_command_as_env_i_and_sh(self):
        made = self.portal(writes('hi\n'))
        ran = self.run_command(made, read_only=[os.path.join(self.work, '.git')], seconds=5)
        self.assertEqual((ran.code, ran.tail), (0, 'hi\n'))
        given = self.bus.spawned[0]
        print('\nSpawn, network off:', given)
        self.assertEqual(given['cwd'], self.work.encode())
        self.assertEqual(given['flags'], portal.SANDBOX | portal.EXPOSE_PIDS | portal.NOTIFY_START | portal.NO_NETWORK)
        self.assertEqual(given['flags'], 4 | 32 | 64 | 8)
        self.assertEqual(given['fds'], [0, 1, 2])
        self.assertEqual(given['env'], {})  # never the flag that clears it: `env -i` does
        self.assertEqual(given['options'], {portal.EXPOSE: [self.work],
                                            portal.EXPOSE_RO: [os.path.join(self.work, '.git')]})
        argv = [word.decode() for word in given['argv']]
        self.assertEqual(argv[:2], ['/usr/bin/env', '-i'])
        self.assertEqual(argv[-3:], ['/bin/sh', '-c', 'echo hi'])
        self.assertIn('PATH=/app/bin:/usr/bin', argv)
        self.assertIn('HOME=/home/someone', argv)
        self.assertIn('LANG=C.UTF-8', argv)
        self.assertFalse([word for word in argv if word.startswith(('DBUS_', 'XDG_', 'FLATPAK', 'WAYLAND', 'DISPLAY'))])

    def test_with_the_network_on_the_flag_that_takes_it_away_is_not_given(self):
        made = self.portal(writes(''))
        self.run_command(made, network=True, seconds=5)
        self.assertEqual(self.bus.spawned[0]['flags'], portal.SANDBOX | portal.EXPOSE_PIDS | portal.NOTIFY_START)
        self.assertNotIn(portal.EXPOSE_RO, self.bus.spawned[0]['options'])

    def test_a_folder_s_own_values_are_given_after_the_fixed_ones(self):
        made = self.portal(writes(''))
        variables, _hidden = portal.environment({'id': 1, 'environment': {'PROJECT': 'x'}}, None, '/h')
        self.run_command(made, variables=variables, seconds=5)
        argv = [word.decode() for word in self.bus.spawned[0]['argv']]
        self.assertLess(argv.index('LANG=C.UTF-8'), argv.index('PROJECT=x'))
        # A command's Python writes no bytecode into the folder.
        self.assertLess(argv.index('PYTHONDONTWRITEBYTECODE=1'), argv.index('PROJECT=x'))


class EndingTests(PortalCase):
    def test_at_the_limit_the_group_is_sent_sigkill_and_nothing_else_is_signalled(self):
        started, signalled = until_signalled()
        self.processes[7] = None  # gone with its group: nothing to end after
        made = self.portal(started, signalled)
        ran = self.run_command(made, 'sleep 30', seconds=0.3)
        self.assertEqual(self.bus.signals, [(101, signal.SIGKILL, True)])
        self.assertEqual(self.kills, [])
        self.assertTrue(ran.timed_out)
        self.assertEqual((ran.signal, ran.stage), (signal.SIGKILL, runner.KILLED))
        self.assertIn('it was killed with everything it started', ran.words())

    def test_a_stop_sends_the_same_signal(self):
        started, signalled = until_signalled()
        made = self.portal(started, signalled)
        stop = Stop()
        threading.Timer(0.2, stop.stop).start()
        ran = self.run_command(made, 'sleep 30', seconds=20, cancel=stop)
        self.assertTrue(ran.cancelled)
        self.assertEqual(self.bus.signals, [(101, signal.SIGKILL, True)])

    def test_ended_by_itself_with_its_bwrap_still_under_process_1_that_bwrap_gets_one_kill_after_spawn_exited(self):
        self.processes[7] = ('bwrap', 1, '500')
        self.processes[41], self.processes[42] = ('sleep', 7, '501'), ('bwrap', 7, '502')
        made = self.portal(writes('done\n'))
        ran = self.run_command(made, 'sleep 40 & echo done', seconds=5)
        self.assertEqual(self.kills, [(7, signal.SIGKILL)])
        self.assertEqual(self.bus.signals, [])
        exited = next(i for i, item in enumerate(self.order) if item[0] == 'SpawnExited')
        self.assertLess(exited, self.order.index(('kill', 7)))
        self.assertEqual((ran.code, ran.left, ran.left_ended), (0, (41,), True))
        self.assertIn('they were ended with its sandbox', ran.words())

    def test_no_kill_where_the_first_process_is_not_a_bwrap_under_process_1_or_not_the_one_it_was(self):
        for case in (('sh', 1, '500'), ('bwrap', 99, '500')):
            with self.subTest(case=case):
                self.kills.clear()
                self.processes.clear()
                made = self.portal(writes('', relpid=7))
                with mock.patch.object(portal, '_stat', lambda pid, case=case: case):
                    ran = self.run_command(made, seconds=5)
                self.assertEqual(self.kills, [])
                self.assertFalse(ran.left_ended)
        # The same number, now another process (it started later): not it.
        stats = iter([('bwrap', 1, '500'), ('bwrap', 1, '900')])
        made = self.portal(writes(''))
        with mock.patch.object(portal, '_stat', lambda pid: next(stats, None)):
            self.run_command(made, seconds=5)
        self.assertEqual(self.kills, [])

    def test_a_first_process_already_gone_is_left_alone(self):
        made = self.portal(writes('x'))
        ran = self.run_command(made, seconds=5)
        self.assertEqual((self.kills, self.bus.signals, ran.left), ([], [], ()))

    def test_never_signalled_before_spawn_exited_even_at_the_limit(self):
        self.processes[7] = ('bwrap', 1, '500')
        started, signalled = until_signalled()
        made = self.portal(started, signalled)
        self.run_command(made, 'sleep 30', seconds=0.3)
        exited = next(i for i, item in enumerate(self.order) if item[0] == 'SpawnExited')
        kills = [i for i, item in enumerate(self.order) if item[0] == 'kill']
        self.assertTrue(all(i > exited for i in kills))

    def test_a_sandbox_that_never_says_it_started_is_given_up_in_words_and_signalled(self):
        _started, signalled = until_signalled()
        made = self.portal(writes('bwrap: oops\n', status=None, start=False), signalled)
        with mock.patch.object(portal, 'START_SECONDS', 0.3), mock.patch.object(portal, 'KILL_SECONDS', 0.5), \
                self.assertRaises(runner.NotRun) as given_up:
            self.run_command(made, seconds=5)
        self.assertEqual(given_up.exception.reason, runner.UNSTARTED)
        self.assertIn('did not say the command had started within 0.3 seconds, so it was ended',
                      str(given_up.exception))
        self.assertIn('bwrap: oops', str(given_up.exception))
        self.assertEqual(self.bus.signals, [(101, signal.SIGKILL, True)])
        self.assertEqual(self.kills, [])

    def test_a_folder_the_portal_dropped_is_refused_in_words_never_run_outside(self):
        """WP-186: bubblewrap could not enter the working folder the portal did not give it (D3): no command ran, and
        the refusal has the check's cause, whether the portal said it ended or never said it started."""
        line = 'bwrap: Can\'t chdir to /run/flatpak/doc/AB/proj: No such file or directory\n'
        _started, signalled = until_signalled()
        for made in (self.portal(writes(line, status=256, start=False)),
                     self.portal(writes(line, status=None, start=False), signalled)):
            with self.subTest(made=made), mock.patch.object(portal, 'START_SECONDS', 0.3), \
                    mock.patch.object(portal, 'KILL_SECONDS', 0.5), self.assertRaises(runner.NotRun) as refused:
                self.run_command(made, seconds=5)
            self.assertEqual(refused.exception.reason, portal.DROPPED)
            self.assertIn('the Flatpak portal did not give it to the sandbox for commands', str(refused.exception))
            self.assertIn('it is not run outside the sandbox', str(refused.exception))
        self.assertEqual(self.kills, [])
        # A command of the person's that says so, in a sandbox that started, is its own output.
        ran = self.run_command(self.portal(writes(line, status=256)), seconds=5)
        self.assertEqual(ran.code, 1)

    def test_given_up_and_not_seen_to_end_it_is_said_unended_and_its_folder_held(self):
        made = self.portal(writes('', status=None, start=False))
        with mock.patch.object(portal, 'START_SECONDS', 0.3), mock.patch.object(portal, 'KILL_SECONDS', 0.2):
            ran = self.run_command(made, seconds=5)
        self.assertIn('it may still be running in the Flatpak\'s sandbox', ran.words())
        self.assertNotIn('ended', ran.status().split('(')[0].replace('seen to have ended', ''))
        with self.assertRaises(runner.NotRun) as refused:
            self.run_command(made, seconds=5)
        self.assertEqual(refused.exception.reason, runner.BUSY)
        self.assertIn('may still be running', str(refused.exception))

    def test_the_start_wait_heeds_a_stop_and_a_shorter_limit(self):
        _started, signalled = until_signalled()
        for given in ({'seconds': 0.3}, {'seconds': 20, 'cancel': Stop()}):
            with self.subTest(given=list(given)):
                portal._unended.clear()
                made = self.portal(writes('', status=None, start=False), signalled)
                if 'cancel' in given:
                    threading.Timer(0.2, given['cancel'].stop).start()
                began = time.monotonic()
                ran = self.run_command(made, **given)
                self.assertLess(time.monotonic() - began, 3)
                self.assertEqual(ran.stage, runner.KILLED)
                self.assertTrue(ran.timed_out if 'cancel' not in given else ran.cancelled)

    def test_a_signal_the_portal_refuses_is_never_said_an_ending(self):
        # It ended by itself just at the limit: the portal no longer knows the number, then says it exited.
        def refuses_then_ends(bus, pid, number, group):
            bus.say('SpawnExited', pid, 0, after=0.05)
            raise OSError('No such pid')
        started, _signalled = until_signalled()
        made = self.portal(started, refuses_then_ends)
        ran = self.run_command(made, 'sleep 30', seconds=0.3)
        self.assertEqual((ran.code, ran.stage, ran.timed_out), (0, None, False))
        self.assertNotIn('SIGKILL', ran.words())
        # Refused, and no end seen: possibly still running, in words.
        def refuses(bus, pid, number, group):
            raise OSError('Access denied')
        made = self.portal(started, refuses)
        with mock.patch.object(portal, 'KILL_SECONDS', 0.2):
            ran = self.run_command(made, 'sleep 30', seconds=0.3)
        self.assertIn('did not take the signal that ends the command (Access denied)', ran.words())
        self.assertNotIn('did not end even on SIGKILL', ran.words())

    def test_a_fault_while_it_is_watched_ends_it_and_comes_back_in_words(self):
        started, signalled = until_signalled()
        made = self.portal(started, signalled)
        with mock.patch.object(portal._Command, '_tell', side_effect=RuntimeError('boom')), \
                mock.patch.object(runner, 'ACTIVITY_SECONDS', 0.0):
            def chatty(bus, pid, fds):
                os.write(fds[1], b'x')
                started(bus, pid, fds)
            made = self.portal(chatty, signalled)
            ran = self.run_command(made, seconds=20, progress=lambda _found: None)
        self.assertTrue(ran.failed)
        self.assertEqual(self.bus.signals, [(101, signal.SIGKILL, True)])
        self.assertIn('could not watch the command, so it was ended', ran.words())
        self.assertNotIn(101, made.events)

    def test_output_is_read_until_spawn_exited_while_the_pipe_stays_open(self):
        sandbox = writes('first\nlast\n', close=False)
        made = self.portal(sandbox)
        began = time.monotonic()
        ran = self.run_command(made, seconds=20)
        took = time.monotonic() - began
        for fd in sandbox.kept:
            os.close(fd)
        self.assertEqual((ran.code, ran.tail), (0, 'first\nlast\n'))
        self.assertTrue(ran.held_open)
        self.assertLess(took, 5)


class LostTests(PortalCase):
    def test_no_connection_refuses_the_command_in_words(self):
        def opener(_told):
            raise OSError('no bus')
        with self.assertRaises(runner.NotRun) as refused:
            self.run_command(portal.Portal(opener), seconds=5)
        self.assertEqual(str(refused.exception), portal.LOST)

    def test_a_connection_lost_while_it_runs_says_so_and_holds_its_folder_until_it_is_seen_gone(self):
        started, _signalled = until_signalled()
        self.processes[7] = ('bwrap', 1, '500')

        def losing(bus, pid, fds):
            started(bus, pid, fds)
            threading.Timer(0.2, setattr, (bus, 'lost', True)).start()
        made = self.portal(losing)
        ran = self.run_command(made, seconds=20)
        self.assertEqual(ran.status(), portal.LOST_RUNNING.format(folder=self.work))
        self.assertNotIn('so it was ended', ran.words())
        self.assertEqual((self.bus.signals, self.kills), ([], []))
        first = self.bus
        made.opener = lambda told: FakeBus(told, writes('again\n'))
        with self.assertRaises(runner.NotRun) as refused:
            self.run_command(made, seconds=5)
        self.assertEqual(refused.exception.reason, runner.BUSY)
        del self.processes[7]  # its sandbox is seen gone: the folder is given back
        again = self.run_command(made, seconds=5)
        self.assertIsNot(made.bus, first)
        self.assertEqual(first.closes, 1)  # the lost one closed, not dropped
        self.assertEqual(again.tail, 'again\n')

    def test_lost_before_it_said_it_started_it_is_not_said_given_up_and_ended(self):
        def losing(bus, pid, fds):
            for fd in fds.values():
                os.close(fd)
            threading.Timer(0.2, setattr, (bus, 'lost', True)).start()
        made = self.portal(losing)
        ran = self.run_command(made, seconds=20)
        self.assertEqual(ran.status(), portal.LOST_RUNNING.format(folder=self.work))
        made.opener = lambda told: FakeBus(told, writes('again\n'))
        with self.assertRaises(runner.NotRun):  # nothing can show it ended
            self.run_command(made, seconds=5)

    def test_a_command_is_watched_on_the_connection_that_started_it(self):
        started, signalled = until_signalled()
        made = self.portal(started, signalled)
        first = made.connected()
        second = FakeBus(made._told)
        threading.Timer(0.1, setattr, (made, 'bus', second)).start()  # another made meanwhile
        ran = self.run_command(made, 'sleep 30', seconds=0.4)
        self.assertEqual((first.signals, second.signals), ([(101, signal.SIGKILL, True)], []))
        self.assertEqual(ran.stage, runner.KILLED)


class EventTests(PortalCase):
    def test_what_a_number_given_up_says_later_is_dropped_up_to_its_exit(self):
        made = portal.Portal(lambda told: FakeBus(told))
        made.watching(5)
        made.forget(5)  # given up before its end
        made._told('SpawnStarted', (5, 9))
        made._told('SpawnExited', (5, 0))
        self.assertNotIn(5, made.events)
        made._told('SpawnStarted', (5, 11))  # the number given again, to a later command
        self.assertEqual(made.events[5], {'started': 11})

    def test_the_bound_never_drops_a_live_command_s(self):
        made = portal.Portal(lambda told: FakeBus(told))
        made.watching(1)
        made._told('SpawnStarted', (1, 2))
        for number in range(100, 100 + portal.MOST_EVENTS + 10):
            made._told('SpawnStarted', (number, 3))
        self.assertEqual(made.events[1], {'started': 2})
        self.assertEqual(len(made.events), portal.MOST_EVENTS + 1)


class RefusedTests(PortalCase):
    def test_too_many_folders_for_one_message_are_refused_in_words(self):
        made = self.portal(writes(''))
        many = []
        for number in range(portal.MOST_EXPOSED):
            many.append(os.path.join(self.work, f'r{number}', '.git'))
            os.makedirs(many[-1])
        with self.assertRaises(runner.NotRun) as refused:
            self.run_command(made, read_only=many, seconds=5)
        self.assertIn(f'{portal.MOST_EXPOSED + 1} folders (1 writable, {portal.MOST_EXPOSED} read-only',
                      str(refused.exception))
        self.assertIsNone(self.bus)  # nothing was asked of the portal
        self.run_command(made, read_only=many[:-1], seconds=5)
        self.assertEqual(len(self.bus.spawned), 1)

    def test_a_nul_in_the_command_or_a_value_is_refused_not_cut(self):
        made = self.portal(writes(''))
        for given in ({'command': 'echo a\0b'}, {'variables': {'PATH': portal.PATH, 'X': 'a\0b'}}):
            with self.subTest(given=list(given)), self.assertRaises(runner.NotRun) as refused:
                self.run_command(made, seconds=5, **given)
            self.assertEqual(refused.exception.reason, runner.UNFIT)
            self.assertIn('NUL', str(refused.exception))
        self.assertIsNone(self.bus)

    def test_an_expose_that_is_no_longer_the_one_checked_is_refused(self):
        made = self.portal(writes(''))
        checked = os.stat(self.work)
        moved = self.work + '-real'
        os.rename(self.work, moved)
        os.symlink(moved, self.work)  # a link swapped in after the check
        with self.assertRaises(runner.NotRun) as refused:
            portal.run('true', moved, where='x', portal=made, writable=[self.work],
                       expected={self.work: (checked.st_dev, checked.st_ino)}, seconds=5)
        self.assertIn('no longer the folder or file that was checked', str(refused.exception))
        self.assertEqual(self.bus.spawned, [])


class RealVariantTests(unittest.TestCase):
    def test_spawn_s_parameters_are_built_with_glib_as_the_portal_takes_them(self):
        read, write = os.pipe()
        null = os.open(os.devnull, os.O_RDONLY)
        folder = tempfile.mkdtemp()
        given = os.open(folder, os.O_PATH)
        try:
            params, listed = portal.spawn_params(folder.encode(), [b'/usr/bin/env', b'-i', b'/bin/sh', b'-c', b'true'],
                                                 {0: null, 1: write, 2: write}, {}, 108,
                                                 {portal.EXPOSE: [given], portal.EXPOSE_RO: []})
            self.assertEqual(params.get_type_string(), '(ayaaya{uh}a{ss}ua{sv})')
            self.assertEqual(listed.get_length(), 4)  # a handle for each stream: the portal hands each on once
            unpacked = params.unpack()
            self.assertEqual(unpacked[2], {0: 0, 1: 1, 2: 2})
            self.assertEqual(unpacked[5], {portal.EXPOSE: [3]})
            self.assertEqual(bytes(unpacked[0]), folder.encode() + b'\0')
        finally:
            for fd in (read, write, null, given):
                os.close(fd)
            os.rmdir(folder)

    def test_making_the_connection_is_bounded_and_fails_in_words(self):
        import socket
        folder = tempfile.mkdtemp()
        self.addCleanup(os.rmdir, folder)
        path = os.path.join(folder, 'bus')
        silent = socket.socket(socket.AF_UNIX)
        silent.bind(path)
        silent.listen(1)  # takes the connection, never answers
        self.addCleanup(os.unlink, path)
        self.addCleanup(silent.close)
        began = time.monotonic()
        with self.assertRaises(TimeoutError):
            portal.Bus(lambda *_: None, address=f'unix:path={path}', seconds=0.5)
        self.assertLess(time.monotonic() - began, 3)
        found = portal.check('/nowhere', portal=portal.Portal(
            lambda told: portal.Bus(told, address=f'unix:path={path}', seconds=0.3)))
        self.assertEqual(found.cause, portal.NO_BUS)


class CheckTests(PortalCase):
    def check(self, made, **given):
        return portal.check(os.path.join(self.root, 'data', 'workspaces'), portal=made, **given)

    def test_it_passes_contained_in_the_flatpak_s_kind_without_exposed_pids(self):
        found = self.check(self.portal(writes('', relpid=0)))
        self.assertEqual((found.mode, found.cause, found.kind), (contain.CONTAINED, None, contain.FLATPAK_SANDBOX))
        self.assertEqual(found.sentence, portal.contained_words())
        given = self.bus.spawned[0]
        self.assertEqual(given['flags'], portal.SANDBOX | portal.NO_NETWORK)
        self.assertEqual([word.decode() for word in given['argv']][-3:], ['/bin/sh', '-c', 'true'])
        self.assertEqual(os.listdir(os.path.join(self.root, 'data', 'workspaces')), ['default'])

    def test_each_cause_in_words(self):
        def opener(_told):
            raise OSError('Could not connect')

        class Said(Exception):
            message = 'GDBus.Error:org.freedesktop.DBus.Error.ServiceUnknown: The name is not activatable'
        cases = {
            portal.NO_BUS: (portal.Portal(opener), {}, 'cannot reach the session bus'),
            portal.PORTAL_MISSING: (self.portal(properties=Said()), {}, 'is not running'),
            portal.PORTAL_REFUSED: (self.portal(properties=OSError('Access denied')), {}, 'refused'),
            portal.PORTAL_OLD: (self.portal(properties=(2, 1)), {}, 'too old'),
            'old_no_pids': (self.portal(properties=(7, 0)), {}, 'too old'),
            portal.FOLDER: (self.portal(), {'folder': os.path.join(self.root, 'gone')}, 'could not be given'),
            portal.DROPPED: (self.portal(writes('bwrap: Can\'t chdir to /x: No such file\n', status=1 << 8)), {},
                             'real mount'),
            portal.OTHER: (self.portal(writes('bwrap: something else\n', status=1 << 8)), {}, 'something else'),
        }
        for cause, (made, given, words) in cases.items():
            with self.subTest(cause=cause):
                found = self.check(made, **given)
                self.assertEqual((found.mode, found.kind), (contain.NO_SHELL, contain.FLATPAK_SANDBOX))
                self.assertEqual(found.cause, portal.PORTAL_OLD if cause == 'old_no_pids' else cause)
                self.assertIn(words, found.sentence)
                self.assertTrue(found.sentence.endswith('the file tools still work.'))

    def test_one_that_does_not_end_in_time_is_signalled_and_timed_out(self):
        started, signalled = until_signalled(relpid=0)
        made = self.portal(started, signalled)
        found = self.check(made, seconds=0.3)
        self.assertEqual(found.cause, portal.TIMED_OUT)
        self.assertIn('did not start within 0.3 seconds', found.sentence)
        self.assertEqual(self.bus.signals, [(101, signal.SIGKILL, True)])
        self.assertEqual(self.kills, [])

    def test_a_connection_lost_during_the_check_is_no_bus_not_timed_out(self):
        def losing(bus, pid, fds):
            for fd in fds.values():
                os.close(fd)
            threading.Timer(0.1, setattr, (bus, 'lost', True)).start()
        found = self.check(self.portal(losing), seconds=5)
        self.assertEqual(found.cause, portal.NO_BUS)

    def test_decide_in_the_flatpak_is_the_portal_s_check_whatever_the_switch_says(self):
        passed = contain.Check(contain.CONTAINED, kind=contain.FLATPAK_SANDBOX)
        from src.tools import host
        none = contain.Check(contain.NO_SHELL, host.NO_ACCESS, kind=contain.HOST)  # no host access: never the real bus
        with mock.patch.object(portal, 'check', return_value=passed) as checked, \
                mock.patch.object(host, 'bounded', return_value=none):
            for enabled in (True, False):
                self.assertIs(contain.decide(enabled, workspaces='/w'), passed)
        self.assertEqual(checked.call_count, 2)
        self.assertEqual(contain.decide(True).mode, contain.NO_SHELL)  # no folder to check in: as before

    def test_natively_nothing_changes(self):
        with mock.patch.object(flatpak, 'FLATPAK_INFO', os.path.join(self.root, 'none')), \
                mock.patch.object(portal, 'check') as checked, mock.patch.object(contain, 'check') as native:
            native.return_value = contain.Check(contain.CONTAINED)
            self.assertEqual(contain.decide(True, workspaces='/w').kind, contain.BUBBLEWRAP)
        checked.assert_not_called()


if __name__ == '__main__':
    unittest.main()
