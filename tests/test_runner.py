"""The command runner (step 7, WP-175), with a command of the tests' own (`command_script.py`) run in the plain form in
folders the test made under a temporary folder: output on both streams, a long output cut and kept, bad bytes, the
time limit and a call's longer one capped, a cancel, a command that ignores SIGTERM, a child left behind and one that
holds the output open, the environment held to its list, a folder's own and secret values (from a keyring in memory)
given and the secret replaced in the output, also when split across two reads, one command at a time in a folder, and
the latest output told to the run at most twice a second and then more slowly, and to it alone. A command in a
session and a group of its own, a fault in either of the runner's threads, the time limit counted from the start after
a wait for the folder, a variable that may not be given, and what is kept bounded as text. The engine's folder calls
keep a folder's secret values in the keyring alone, refuse a name on the deny-list and a secret value too short or on
two lines, and clear what the keyring keeps under a folder's id.

Every command ends by itself at its own deadline (`command_script.LIFE`) whatever happens, and every child of one at
its own; the time limits here are short, the waits generous. Each test looks at the end that no process it started is
still running, by their numbers, and waits for a child left behind to end by itself; none is ever signalled here."""
import json
import os
import shlex
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

import test_engine
from engine_kind import until
from host_kit import MemoryKeys
from src.engine import events as ev
from src.engine import reaper
from src.engine.errors import CredentialRefusedError, InvalidParamsError
from src.runtime import Runtime
from src.settings_registry import COMMAND_SECONDS, COMMAND_SECONDS_MAX
from src.tools import executor, mcp, runner
from src.tools.types import ToolContext

ROOT = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(ROOT, 'command_script.py')
# How long a test waits for what a loaded machine may be slow to do: a command's start, a child's end.
WAIT = 20.0
TOKEN = 'tok-5f1c9e-77ab'


class Stop:
    """A call's stop, as the executor's `Gio.Cancellable` is to the runner."""

    def __init__(self):
        self.event = threading.Event()

    def cancel(self):
        self.event.set()

    def is_cancelled(self) -> bool:
        return self.event.is_set()


def ended(pid: int) -> bool:
    """Whether process `pid` has ended: gone, or a zombie (taken here if it is this process's own orphan)."""
    try:
        with open(f'/proc/{pid}/stat', encoding='utf-8', errors='replace') as file:
            fields = file.read().rsplit(')', 1)[1].split()
    except (OSError, IndexError):
        return True
    if fields[0] not in ('Z', 'X'):
        return False
    if int(fields[1]) == os.getpid() and pid not in reaper._owned:
        try:
            os.waitpid(pid, os.WNOHANG)
        except ChildProcessError:
            pass
    return True


class RunnerCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='tureen-runner-')
        self.addCleanup(temp.cleanup)
        self.root = os.path.realpath(temp.name)
        self.work = self.place('work')
        self.numbers = 0
        self.started: list = []  # the files the commands and their children write their numbers to
        self.kept: list = []
        self.addCleanup(self.nothing_left)

    def place(self, *parts) -> str:
        path = os.path.join(self.root, *parts)
        os.makedirs(path, exist_ok=True)
        return path

    def pidfile(self) -> str:
        self.numbers += 1
        path = os.path.join(self.root, f'pid-{self.numbers}')
        self.started.append(path)
        return path

    def line(self, what: str, *arguments: str, pidfile=None) -> str:
        """The command line that runs the tests' command, as the command itself (`exec`), so that the runner's one
        child is it."""
        return shlex.join(['exec', sys.executable, SCRIPT, pidfile or self.pidfile(), what, *arguments])

    def store(self, kind: str, *, text: str) -> str:
        self.kept.append((kind, text))
        return f'text#{len(self.kept)}'

    def run_line(self, line: str, folder=None, **options) -> runner.Ran:
        options.setdefault('store', self.store)
        options.setdefault('seconds', WAIT)
        return runner.run(line, folder or self.work, **options)

    def number(self, path: str) -> int:
        return int(until(lambda: os.path.exists(path) and open(path).read(), WAIT, f'{path} was not written'))

    def nothing_left(self):
        """Every process a test started has ended, waited for by its own number until a deadline."""
        pids = [self.number(path) for path in self.started if os.path.exists(path) and open(path).read()]
        deadline = time.monotonic() + WAIT
        while time.monotonic() < deadline and not all(ended(pid) for pid in pids):
            time.sleep(0.05)
        self.assertEqual([pid for pid in pids if not ended(pid)], [], 'Processes left running')
        self.assertEqual([pid for pid in pids if pid in reaper._owned], [], 'Children the reaper still holds')


class OutputTests(RunnerCase):
    def test_output_on_both_streams_comes_in_the_order_it_was_written(self):
        ran = self.run_line(self.line('both'))
        self.assertEqual((ran.code, ran.signal, ran.timed_out, ran.cancelled, ran.stage), (0, None, False, False, None))
        self.assertEqual(ran.tail, 'out 0\nerr 0\nout 1\nerr 1\nout 2\n')
        self.assertFalse(ran.cut)
        self.assertEqual((ran.artifact, self.kept), ('text#1', [('text', ran.tail)]))
        self.assertEqual((ran.where, ran.folder, ran.left, ran.held_open), (runner.PLAIN.where, self.work, (), False))
        self.assertIn('Exit code 0.', ran.words())
        self.assertIn('out 2', ran.words())

    def test_a_command_with_no_output_keeps_nothing(self):
        ran = self.run_line('true')
        self.assertEqual((ran.code, ran.size, ran.artifact, ran.tail), (0, 0, None, ''))
        self.assertEqual(self.kept, [])
        self.assertIn('It printed nothing.', ran.words())

    def test_a_long_output_is_cut_for_the_model_and_kept_with_its_middle_counted(self):
        size = runner.KEPT_BYTES + 1024 * 1024
        ran = self.run_line(self.line('lots', str(size)))
        self.assertEqual((ran.code, ran.size), (0, size))
        self.assertGreaterEqual(ran.left_out, size - runner.KEPT_BYTES)
        self.assertTrue(ran.cut)
        lines = ran.tail.splitlines()
        self.assertLessEqual(len(lines), runner.TAIL_LINES)
        self.assertLessEqual(len(ran.tail.encode()), runner.TAIL_BYTES)
        self.assertTrue(lines[-1].startswith('line '))
        (kind, text), = self.kept
        self.assertEqual((kind, ran.artifact), ('text', 'text#1'))
        self.assertTrue(text.startswith('line 000000000 '))
        self.assertTrue(text.endswith(ran.tail))
        self.assertIn(f'\n[{ran.left_out} bytes left out here]\n', text)
        self.assertLessEqual(len(text.encode()), runner.KEPT_BYTES)
        self.assertIn(f'The whole is kept as {ran.artifact}.', ran.words())

    def test_the_tail_a_model_reads_follows_its_figure_and_is_as_before_where_its_context_is_not_known(self):
        # WP-279: the tail is cut from the end the result holds, by the call's figure; today's bounds otherwise.
        ran = self.run_line(self.line('lots', str(1024 * 1024)))
        self.assertTrue(ran.cut)
        self.assertEqual(len(ran.end), 1024 * 1024)
        before = ran.words()
        for ctx in (None, ToolContext(), ToolContext(result_bytes=16384, context_known=True),
                    ToolContext(result_bytes=16384)):
            with self.subTest(ctx=ctx):
                self.assertEqual(ran.words(ctx), before)
                self.assertEqual(ran.shown(ctx), (ran.tail, True))
        for figure, count in ((4096, 50), (65536, 800)):
            with self.subTest(figure=figure):
                ctx = ToolContext(result_bytes=figure, context_known=True)
                tail, cut = ran.shown(ctx)
                self.assertTrue(cut)
                self.assertEqual(len(tail.splitlines()), count)
                self.assertLessEqual(len(tail.encode()), figure)
                self.assertTrue(ran.end.decode().endswith(tail))
                self.assertTrue(ran.words(ctx).endswith('\n' + tail.rstrip('\n')))
        # Where the person set a ceiling under the fixed figure, a model whose context is not known has it.
        self.assertLessEqual(len(ran.shown(ToolContext(result_bytes=2048))[0].encode()), 2048)

    def test_the_memory_held_stays_bounded_whatever_is_printed(self):
        output = runner._Output(kept=1000)
        for _number in range(100):
            output.feed(b'y' * 300)
        head, tail, left_out = output.whole()
        self.assertEqual((len(head), len(tail), left_out, output.size), (500, 500, 29000, 30000))
        self.assertLessEqual(len(output.tail), 1000 + 300)
        self.assertEqual(output.last(10), b'y' * 10)

    def test_what_is_kept_is_bounded_as_text_and_whole_characters_meet_across_the_head_and_tail(self):
        # Every byte that is not UTF-8 becomes three as text: the bound is on the text.
        text, left_out = runner._kept(b'\xff' * 1000, b'\xfe' * 1000, 0, most=1000)
        self.assertLessEqual(len(text.encode()), 1000)
        self.assertIn(f'\n[{left_out} bytes left out here]\n', text)
        self.assertGreater(left_out, 0)
        text, left_out = runner._kept(b'\xff' * 1000, b'\xfe' * 1000, 500, most=1000)
        self.assertLessEqual(len(text.encode()), 1000)
        self.assertGreater(left_out, 500)
        # Nothing left out: a character the head and the tail share is decoded whole.
        output = runner._Output(kept=10)
        output.feed('aéééé'.encode())  # 9 bytes: the head holds 5, ending inside the third é
        head, tail, left_out = output.whole()
        self.assertEqual((len(head), left_out), (5, 0))
        self.assertEqual(runner._kept(head, tail, left_out), ('aéééé', 0))

    def test_bad_bytes_are_replaced_and_the_text_cleaned(self):
        ran = self.run_line(self.line('bad'))
        self.assertEqual(ran.code, 0)
        self.assertIn('before\n', ran.tail)
        self.assertIn('�', ran.tail)
        self.assertIn('bytes', ran.tail)
        self.assertNotIn('\x1b', ran.tail)
        self.assertNotIn('\x1b', self.kept[0][1])


class EndingTests(RunnerCase):
    def test_a_command_is_ended_at_its_time_limit_and_the_result_says_so(self):
        pidfile = self.pidfile()
        ran = self.run_line(self.line('hang', '8', pidfile=pidfile), seconds=1.0)
        self.assertTrue(ran.timed_out)
        self.assertFalse(ran.cancelled)
        self.assertEqual((ran.code, ran.signal, ran.stage), (None, 15, reaper.TERMINATE))
        self.assertGreaterEqual(ran.seconds, 1.0)
        self.assertIn('waiting', ran.tail)
        self.assertIn('stopped at its time limit of 1 seconds (it ended on SIGTERM)', ran.words())
        self.assertTrue(ended(self.number(pidfile)))

    def test_the_time_limit_is_the_setting_s_unless_the_call_asks_for_longer_up_to_the_most(self):
        settings = {COMMAND_SECONDS: 5, COMMAND_SECONDS_MAX: 30}
        self.assertEqual(runner.limit(None), runner.COMMAND_SECONDS)
        self.assertEqual(runner.limit({}, 500), 500)
        self.assertEqual(runner.limit({}, 5000), runner.COMMAND_SECONDS_MAX)
        self.assertEqual(runner.limit(settings), 5)
        self.assertEqual(runner.limit(settings, 2), 5)
        self.assertEqual(runner.limit(settings, 12), 12)
        self.assertEqual(runner.limit(settings, 300), 30)
        for asked in (float('nan'), float('inf'), -1, 0, True, '60', None):
            with self.subTest(asked=asked):
                self.assertEqual(runner.limit(settings, asked), 5)
        for seconds in (0, -1, float('nan'), float('inf'), True, '5'):
            with self.subTest(seconds=seconds), self.assertRaises(ValueError):
                self.run_line('true', seconds=seconds)
        self.assertEqual(runner._turns.locks, {})

    def test_a_command_has_a_session_and_a_process_group_of_its_own(self):
        pidfile = self.pidfile()
        ran = self.run_line(self.line('ids', pidfile=pidfile))
        found = json.loads(ran.tail)
        self.assertEqual(found['pid'], self.number(pidfile))
        self.assertEqual((found['sid'], found['pgid']), (found['pid'], found['pid']))
        self.assertNotEqual(found['sid'], os.getsid(0))
        self.assertNotEqual(found['pgid'], os.getpgrp())

    def test_a_fault_in_the_watching_thread_ends_the_command_and_says_so(self):
        pidfile = self.pidfile()
        with mock.patch.object(reaper, 'children_of', side_effect=RuntimeError('a fault')), \
                self.assertLogs('src.tools.runner', 'ERROR'):
            ran = self.run_line(self.line('hang', '8', pidfile=pidfile))
        self.assertTrue(ran.failed)
        self.assertEqual(ran.stage, reaper.TERMINATE)
        self.assertIn('could not watch the command, so it was ended', ran.words())
        self.assertNotIn('Exit code', ran.words())  # ended at the first look, perhaps before it wrote its number

    def test_a_fault_in_the_reading_thread_is_not_taken_for_output_held_open(self):
        with mock.patch.object(runner._Hidden, 'feed', side_effect=RuntimeError('a fault')), \
                self.assertLogs('src.tools.runner', 'ERROR'):
            ran = self.run_line(self.line('both'))
        self.assertFalse(ran.held_open)
        self.assertFalse(ran.failed)
        self.assertNotIn('held its output open', ran.words())

    def test_a_cancel_ends_the_command(self):
        pidfile, stop = self.pidfile(), Stop()

        def cancel_once_started():
            self.number(pidfile)
            stop.cancel()
        threading.Thread(target=cancel_once_started, daemon=True).start()
        ran = self.run_line(self.line('hang', '8', pidfile=pidfile), cancel=stop)
        self.assertTrue(ran.cancelled)
        self.assertFalse(ran.timed_out)
        self.assertEqual((ran.signal, ran.stage), (15, reaper.TERMINATE))
        self.assertIn('It was stopped before it finished', ran.words())

    def test_a_command_that_ignores_sigterm_is_ended_at_the_kill_stage(self):
        pidfile = self.pidfile()
        ran = self.run_line(self.line('deaf', '8', pidfile=pidfile), seconds=1.0)
        self.assertTrue(ran.timed_out)
        self.assertEqual((ran.code, ran.signal, ran.stage), (None, 9, reaper.KILL))
        self.assertGreaterEqual(ran.seconds, 1.0 + runner.ENDING_SECONDS[1])
        self.assertIn('did not end on SIGTERM and was killed', ran.words())

    def test_a_child_left_behind_is_reported_and_not_signalled(self):
        if not os.path.exists(f'/proc/{os.getpid()}/task/{os.getpid()}/children'):
            self.skipTest('This kernel keeps no list of a process\'s children, so none is seen')
        childfile = os.path.join(self.root, 'child')
        self.started.append(childfile)
        ran = self.run_line(self.line('parent', '4', childfile), seconds=1.5)
        child = self.number(childfile)
        self.assertTrue(ran.timed_out)
        self.assertEqual((ran.stage, ran.left), (reaper.TERMINATE, (child,)))
        self.assertIn(f'still running as it ended ({child}); they may stay', ran.words())
        self.assertFalse(ended(child))  # it ends by itself; `nothing_left` waits for it

    def test_a_child_that_holds_the_output_open_is_not_waited_for(self):
        childfile = os.path.join(self.root, 'child')
        self.started.append(childfile)
        ran = self.run_line(self.line('child', '4', childfile))
        child = self.number(childfile)
        self.assertEqual((ran.code, ran.timed_out, ran.held_open), (3, False, True))
        self.assertLessEqual(set(ran.left), {child})  # seen, if it was, as the command ran
        self.assertIn('held its output open', ran.words())


class EnvironmentTests(RunnerCase):
    environ = {'PATH': os.environ.get('PATH', os.defpath), 'HOME': '/home/someone', 'USER': 'someone',
               'LOGNAME': 'someone', 'SHELL': '/bin/zsh', 'LANG': 'fr_FR.UTF-8', 'MADE_UP_EXTRA': 'leaked',
               'LD_PRELOAD': '/nowhere.so'}
    # What a shell adds of its own, whatever it is given; and what Python adds to its own environment where the
    # locale it is given is not installed (it falls back to C and coerces `LC_CTYPE`, PEP 538).
    SHELL_MADE = {'PWD', 'OLDPWD', 'SHLVL', '_', 'LC_CTYPE'}

    def given(self, variables: dict, hidden=()) -> dict:
        ran = self.run_line(self.line('environ'), variables=variables, hidden=hidden)
        self.assertEqual(ran.code, 0)
        return json.loads(ran.tail)

    def test_a_command_is_given_the_fixed_list_and_the_folder_s_own_values(self):
        folder = {'id': 4, 'environment': {'MODE': 'fast', 'LANG': 'en_GB.UTF-8'}}
        variables, hidden = runner.environment(folder, MemoryKeys(), self.environ)
        self.assertEqual(hidden, ())
        found = self.given(variables)
        self.assertNotIn('MADE_UP_EXTRA', found)
        self.assertNotIn('SHELL', found)
        self.assertNotIn('LD_PRELOAD', found)
        self.assertEqual(set(found) - self.SHELL_MADE,
                         {'PATH', 'HOME', 'USER', 'LOGNAME', 'LANG', 'TERM', 'PAGER', 'NO_COLOR', 'GIT_EDITOR',
                          'PYTHONDONTWRITEBYTECODE', 'MODE'})
        self.assertEqual({name: found[name] for name in ('PATH', 'HOME', 'USER', 'LOGNAME')},
                         {name: self.environ[name] for name in ('PATH', 'HOME', 'USER', 'LOGNAME')})
        self.assertEqual((found['TERM'], found['PAGER'], found['NO_COLOR'], found['GIT_EDITOR'],
                          found['PYTHONDONTWRITEBYTECODE'], found['MODE'], found['LANG']),
                         ('dumb', 'cat', '1', 'true', '1', 'fast', 'en_GB.UTF-8'))
        # With no folder, the fixed list alone.
        found = self.given(runner.environment(None, None, self.environ)[0])
        self.assertEqual(found['LANG'], 'C.UTF-8')
        self.assertNotIn('MODE', found)

    def test_a_secret_value_is_given_from_the_keyring_and_replaced_in_the_output(self):
        keys = MemoryKeys()
        keys.folder_secrets[('4', 'TOKEN')] = TOKEN
        folder = {'id': 4, 'environment': {'TOKEN': {'secret': True}}}
        variables, hidden = runner.environment(folder, keys, self.environ)
        self.assertEqual((variables['TOKEN'], hidden), (TOKEN, (TOKEN,)))
        told: list = []
        # Written in two halves with a pause between: the reader takes them in two reads.
        ran = self.run_line(self.line('say', 'TOKEN'), variables=variables, hidden=hidden, progress=told.append)
        self.assertEqual(ran.tail, f'value: {runner.HIDDEN} end\n')
        self.assertEqual(self.kept[0][1], ran.tail)
        half = TOKEN[:len(TOKEN) // 2]
        for shown in [ran.words(), self.kept[0][1], *(notice['output'] for notice in told)]:
            self.assertNotIn(TOKEN, shown)
            self.assertNotIn(half, shown)

    def test_a_value_split_anywhere_across_reads_is_replaced(self):
        data = b'a' + TOKEN.encode() + b'b' + TOKEN.encode() + b'c' + TOKEN.encode()[:5]
        for cut in range(1, len(data)):
            for second in (cut, len(data)):
                with self.subTest(cut=cut, second=second):
                    hidden = runner._Hidden([TOKEN, 'abc'])
                    made = hidden.feed(data[:cut]) + hidden.feed(data[cut:second]) + hidden.feed(data[second:])
                    made += hidden.flush()
                    self.assertEqual(made, b'a[hidden]b[hidden]c' + TOKEN.encode()[:5])

    def test_a_secret_that_cannot_be_read_runs_no_command(self):
        folder = {'id': 4, 'environment': {'TOKEN': {'secret': True}}}
        keys = MemoryKeys()
        for secrets, words in ((None, 'keyring is locked'), (keys, 'is not in the keyring')):
            with self.subTest(words=words), self.assertRaises(runner.NotRun) as raised:
                runner.environment(folder, secrets, self.environ)
            self.assertEqual(raised.exception.reason, runner.UNREAD)
            self.assertIn(words, str(raised.exception))
        keys.unavailable = True
        with self.assertRaises(runner.NotRun):
            runner.environment(folder, keys, self.environ)

    def test_values_that_may_not_be_given_run_no_command_and_name_the_variable(self):
        keys = MemoryKeys()
        keys.folder_secrets[('4', 'NULLED')] = 'ab\0cd'
        for environment, name in (({'LD_PRELOAD': '/x.so'}, 'LD_PRELOAD'), ({'1A': 'x'}, '1A'),
                                  ({'COUNT': 3}, 'COUNT'), ({'HELD': 'a\0b'}, 'HELD'),
                                  ({'NULLED': {'secret': True}}, 'NULLED')):
            with self.subTest(name=name), self.assertRaises(runner.NotRun) as raised:
                runner.environment({'id': 4, 'environment': environment}, keys, self.environ)
            self.assertEqual(raised.exception.reason, runner.UNFIT)
            self.assertIn(name, str(raised.exception))
        # A value that is not text, given straight to `run`, is a command that could not start.
        with self.assertRaises(runner.NotRun) as raised:
            self.run_line('true', variables={'COUNT': 3})
        self.assertEqual(raised.exception.reason, runner.UNSTARTED)

    def test_values_one_a_prefix_of_another_and_one_inside_it_are_replaced_split_anywhere(self):
        longer, prefix, inside = 'key-12345678', 'key-1234', 'y-1234567'
        data = ('<' + longer + '|' + prefix + '|' + inside + '>').encode()
        for cut in range(1, len(data)):
            for second in (cut, len(data)):
                with self.subTest(cut=cut, second=second):
                    hidden = runner._Hidden([prefix, inside, longer])
                    made = hidden.feed(data[:cut]) + hidden.feed(data[cut:second]) + hidden.feed(data[second:])
                    made += hidden.flush()
                    self.assertEqual(made, b'<[hidden]|[hidden]|[hidden]>')

    def test_a_secret_shorter_than_the_floor_is_given_and_not_looked_for(self):
        variables = dict(runner.environment(None, None, self.environ)[0], PIN='abc')
        ran = self.run_line(self.line('say', 'PIN'), variables=variables, hidden=['abc'])
        self.assertEqual(ran.tail, 'value: abc end\n')


class TurnTests(RunnerCase):
    def test_one_command_at_a_time_in_a_folder(self):
        first = self.pidfile()
        results: dict = {}

        def hang():
            results['first'] = self.run_line(self.line('hang', '3', pidfile=first))
        thread = threading.Thread(target=hang, daemon=True)
        thread.start()
        self.number(first)
        # Another folder does not wait.
        other = self.run_line('true', self.place('other'))
        self.assertLess(other.waited, 1.0)
        # In the same folder, one waits for the first; one whose limit runs out first is not run.
        with self.assertRaises(runner.NotRun) as raised:
            self.run_line('true', os.path.join(self.work, '.'), seconds=0.5)
        self.assertEqual(raised.exception.reason, runner.BUSY)
        second = self.run_line(self.line('both'))
        thread.join(WAIT)
        self.assertEqual((results['first'].code, second.code), (0, 0))
        self.assertGreater(second.waited, 0.5)
        self.assertEqual(runner._turns.locks, {})

    def test_a_command_stopped_while_it_waits_is_not_run(self):
        first, stop = self.pidfile(), Stop()
        thread = threading.Thread(target=lambda: self.run_line(self.line('hang', '2', pidfile=first)), daemon=True)
        thread.start()
        self.number(first)
        threading.Timer(0.3, stop.cancel).start()
        with self.assertRaises(runner.NotRun) as raised:
            self.run_line('true', cancel=stop)
        self.assertEqual(raised.exception.reason, runner.STOPPED)
        thread.join(WAIT)
        # One stopped already is not started at all.
        with self.assertRaises(runner.NotRun) as raised:
            self.run_line('true', cancel=stop)
        self.assertEqual(raised.exception.reason, runner.STOPPED)

    def test_the_time_limit_counts_from_the_start_and_the_wait_is_said(self):
        first = self.pidfile()
        thread = threading.Thread(target=lambda: self.run_line(self.line('hang', '2', pidfile=first)), daemon=True)
        thread.start()
        self.number(first)
        ran = self.run_line(self.line('hang', '8'), seconds=3.0)
        thread.join(WAIT)
        self.assertTrue(ran.timed_out)
        self.assertGreater(ran.waited, 1.0)
        self.assertGreaterEqual(ran.seconds, 3.0)  # its whole limit, after the wait
        self.assertIn(f'It first waited {ran.waited:.1f} seconds for another command', ran.words())

    def test_the_working_folder_is_the_lock_and_cwd_where_the_command_starts(self):
        first, inner = self.pidfile(), self.place('work', 'inner')
        ran = self.run_line(self.line('where'), cwd=inner)
        self.assertEqual((ran.tail, ran.folder), (inner, self.work))
        thread = threading.Thread(target=lambda: self.run_line(self.line('hang', '2', pidfile=first)), daemon=True)
        thread.start()
        self.number(first)
        with self.assertRaises(runner.NotRun) as raised:
            self.run_line('true', cwd=self.place('other'), seconds=0.5)
        self.assertEqual(raised.exception.reason, runner.BUSY)
        thread.join(WAIT)

    def test_a_command_that_cannot_start_says_so(self):
        with self.assertRaises(runner.NotRun) as raised:
            self.run_line('true', os.path.join(self.root, 'missing'))
        self.assertEqual(raised.exception.reason, runner.UNSTARTED)
        self.assertEqual(runner._turns.locks, {})


class ActivityTests(RunnerCase):
    def test_the_latest_output_is_told_twice_a_second_at_most_then_more_slowly(self):
        told: list = []
        # The first second at the quick rate, then one each 1.5 seconds (10 and 5 as shipped).
        with mock.patch.object(runner, 'ACTIVITY_FAST_SECONDS', 1.0), \
                mock.patch.object(runner, 'ACTIVITY_SLOW_SECONDS', 1.5):
            ran = self.run_line(self.line('chatter', '4'), progress=told.append)
        self.assertEqual(ran.code, 0)
        self.assertGreaterEqual(len(told), 2)
        # No more than the rates allow over the time it ran, and one more for each.
        allowed = (1.0 / runner.ACTIVITY_SECONDS + 1) + (max(0.0, ran.seconds - 1.0) / 1.5 + 1)
        self.assertLessEqual(len(told), allowed)
        sizes = [params['progress'] for params in told]
        self.assertEqual(sizes, sorted(set(sizes)))
        for params in told:
            self.assertIn('tick ', params['output'])
            self.assertLessEqual(params['output'].count('\n'), runner.ACTIVITY_LINES)
            self.assertLessEqual(len(params['output'].encode()), runner.ACTIVITY_BYTES)

    def test_the_activity_s_output_is_bounded_as_text(self):
        shown, cut = runner._lines((('é' * 300 + '\n') * 30 + '\x01' * 2000).encode(), runner.ACTIVITY_LINES,
                                   runner.ACTIVITY_BYTES)
        self.assertTrue(cut)
        self.assertLessEqual(len(shown.encode()), runner.ACTIVITY_BYTES)
        self.assertLessEqual(shown.count('\n'), runner.ACTIVITY_LINES)

    def test_the_run_keeps_the_latest_output_in_one_activity_at_most_twice_a_second(self):
        emitted: list = []

        class Context:
            def emit(self, event):
                emitted.append(event)
        progress = executor._progress(Context(), 'call-1', True)
        progress({'progress': 10, 'output': 'one\n\x1b[1mtwo\n'})
        progress({'progress': 20, 'output': 'three\n'})  # within the half second: thinned
        until(lambda: (progress({'progress': 30, 'output': 'four\n'}) or len(emitted) == 2), 5.0,
              'A later output was not told')
        first, second = emitted
        self.assertEqual((first['type'], first['activityType'], first['messageId']),
                         (ev.ACTIVITY_SNAPSHOT, executor.PROGRESS, 'call-1-progress'))
        self.assertEqual(first['content'], {'toolCallId': 'call-1', 'progress': 10, 'output': 'one\n�[1mtwo\n'})
        self.assertEqual((second['messageId'], second['content']['output']), ('call-1-progress', 'four\n'))
        # Bounded as text.
        until(lambda: (progress({'progress': 40, 'output': 'é' * 5000}) or len(emitted) == 3), 5.0,
              'A later output was not told')
        self.assertLessEqual(len(emitted[2]['content']['output'].encode()), executor.OUTPUT_BYTES)

    def test_no_other_tool_s_progress_carries_output(self):
        emitted: list = []

        class Context:
            def emit(self, event):
                emitted.append(event)
        # The executor leaves it out for a tool of any source but `os`, thinned and cut as before.
        progress = executor._progress(Context(), 'call-2')
        progress({'progress': 1, 'total': 2, 'message': 'm' * 500, 'output': 'not this'})
        progress({'progress': 2, 'output': 'nor this'})  # within the second: thinned
        content, = [event['content'] for event in emitted]
        self.assertEqual(content, {'toolCallId': 'call-2', 'progress': 1, 'total': 2,
                                   'message': 'm' * executor.PROGRESS_WORDS})
        # And an outside server's notice reaches the run with its progress, total and message alone.
        passed: list = []
        told = mcp._progress(ToolContext(progress=passed.append))
        told({'progress': 1, 'total': 2, 'message': 'half', 'output': 'not this', 'other': 1})
        self.assertEqual(passed, [{'progress': 1, 'total': 2, 'message': 'half'}])


class FolderSecretTests(test_engine.EngineCase):
    """The engine's folder calls with a keyring in memory: a secret value kept there alone, never listed, removed
    with the folder; a name on the deny-list refused."""

    def setUp(self):
        places = tempfile.TemporaryDirectory(prefix='tureen-runner-folders-')  # outside the data folder
        self.addCleanup(places.cleanup)
        self.places = os.path.realpath(places.name)
        super().setUp()

    def open(self):
        if not hasattr(self, 'keys'):
            self.keys = MemoryKeys()
        runtime = Runtime(self.folder, credentials=self.keys, kinds=self.kinds.values()).start()
        self.addCleanup(runtime.stop)
        self.engine = runtime.engine
        self.db = runtime.context.storage.db
        home = os.path.join(self.places, 'home')
        os.makedirs(home, exist_ok=True)
        self.db.folders.environ = {'HOME': home}
        return runtime

    def work(self, name='work') -> str:
        path = os.path.join(self.places, name)
        os.makedirs(path, exist_ok=True)
        return path

    def test_a_secret_value_is_kept_in_the_keyring_alone_and_removed_with_the_folder(self):
        made = self.engine.add_folder({'path': self.work(), 'environment': {'MODE': 'x', 'TOKEN': {'secret': TOKEN}}})
        self.assertEqual(made['environment'], {'MODE': 'x', 'TOKEN': {'secret': True}})
        self.assertEqual(self.keys.folder_secrets, {(made['id'], 'TOKEN'): TOKEN})
        listed = self.engine.list_folders()
        self.assertNotIn(TOKEN, json.dumps(listed))
        self.assertEqual(listed['folders'][0]['environment'], {'MODE': 'x', 'TOKEN': {'secret': True}})
        row = self.db.folders.get(int(made['id']))
        self.assertNotIn(TOKEN, json.dumps(row))
        # The runner reads it from there.
        variables, hidden = runner.environment(row, self.keys, {})
        self.assertEqual((variables['TOKEN'], hidden), (TOKEN, (TOKEN,)))
        # Kept as it is; one more kept; one made plain leaves the keyring.
        self.engine.update_folder({'id': made['id'], 'environment': {'TOKEN': {'secret': True}, 'KEY': {'secret': 'k-22'}}})
        self.assertEqual(self.keys.folder_secrets, {(made['id'], 'TOKEN'): TOKEN, (made['id'], 'KEY'): 'k-22'})
        changed = self.engine.update_folder({'id': made['id'], 'environment': {'TOKEN': 'plain', 'KEY': {'secret': True}}})
        self.assertEqual(changed['environment'], {'TOKEN': 'plain', 'KEY': {'secret': True}})
        self.assertEqual(self.keys.folder_secrets, {(made['id'], 'KEY'): 'k-22'})
        # `{"secret": true}` for a name with none kept is refused.
        with self.assertRaises(InvalidParamsError):
            self.engine.update_folder({'id': made['id'], 'environment': {'OTHER': {'secret': True}}})
        self.assertEqual(self.engine.remove_folder({'id': made['id']}), {'removed': True})
        self.assertEqual(self.keys.folder_secrets, {})

    def test_a_name_on_the_deny_list_is_refused_for_a_folder(self):
        for name in ('LD_PRELOAD', 'PYTHONPATH', 'BASH_ENV'):
            with self.subTest(name=name), self.assertRaises(InvalidParamsError) as raised:
                self.engine.add_folder({'path': self.work(), 'environment': {name: '/x'}})
            self.assertIn('changes which program a command runs', raised.exception.message)
        self.assertEqual(self.engine.list_folders(), {'folders': []})
        made = self.engine.add_folder({'path': self.work(), 'environment': {'PATH': '/usr/bin'}})
        with self.assertRaises(InvalidParamsError):
            self.engine.update_folder({'id': made['id'], 'environment': {'NODE_OPTIONS': {'secret': 'x-123'}}})
        self.assertEqual(self.keys.folder_secrets, {})

    def test_a_secret_value_too_short_or_on_more_than_one_line_is_refused(self):
        for value in ('abc', 'ab\ncd', 'abcd\r', 'ab\0cd'):
            with self.subTest(value=value), self.assertRaises(InvalidParamsError) as raised:
                self.engine.add_folder({'path': self.work(), 'environment': {'TOKEN': {'secret': value}}})
            self.assertEqual(raised.exception.message,
                             'The secret value of TOKEN is at least 4 bytes long, on one line.')
        self.assertEqual((self.engine.list_folders(), self.keys.folder_secrets), ({'folders': []}, {}))
        made = self.engine.add_folder({'path': self.work(), 'environment': {'MODE': 'x'}})
        with self.assertRaises(InvalidParamsError):
            self.engine.update_folder({'id': made['id'], 'environment': {'TOKEN': {'secret': 'abc'}}})
        self.assertEqual(self.keys.folder_secrets, {})

    def test_what_the_keyring_kept_under_a_folder_s_id_goes_with_it_and_before_a_new_one(self):
        made = self.engine.add_folder({'path': self.work(), 'environment': {'TOKEN': {'secret': TOKEN}}})
        self.keys.folder_secrets[(made['id'], 'STALE')] = 'left-over'  # a value no row names
        self.engine.remove_folder({'id': made['id']})
        self.assertEqual(self.keys.folder_secrets, {})
        # A new folder that may take a forgotten folder's id starts with nothing else kept under it.
        self.keys.folder_secrets[(made['id'], 'STALE')] = 'left-over'
        again = self.engine.add_folder({'path': self.work('again'), 'environment': {'TOKEN': {'secret': TOKEN}}})
        self.assertEqual(again['id'], made['id'])
        self.assertEqual(self.keys.folder_secrets, {(again['id'], 'TOKEN'): TOKEN})

    def test_with_no_keyring_a_secret_is_refused_and_nothing_kept(self):
        self.keys.unavailable = True
        with self.assertRaises(CredentialRefusedError):
            self.engine.add_folder({'path': self.work(), 'environment': {'TOKEN': {'secret': TOKEN}}})
        self.assertEqual(self.engine.list_folders(), {'folders': []})
        made = self.engine.add_folder({'path': self.work(), 'environment': {'MODE': 'x'}})
        with self.assertRaises(CredentialRefusedError):
            self.engine.update_folder({'id': made['id'], 'environment': {'TOKEN': {'secret': TOKEN}}})
        self.assertEqual(self.engine.list_folders()['folders'][0]['environment'], {'MODE': 'x'})
        self.assertEqual(self.keys.folder_secrets, {})


if __name__ == '__main__':
    unittest.main()
