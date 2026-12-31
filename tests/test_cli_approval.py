"""The terminal's approver (`cli.approver`): a run's questions asked on a pseudo-terminal the test opened, and answered
there; and with no terminal, the refusal that says what would have allowed the call.

Every terminal here is a pseudo-terminal this module opens (`pty.openpty`), never the test's own: the approver is given
its slave's path as its device, or, for a command run as a child, the child makes it its controlling terminal in a
session of its own (`TTY_CHILD`), so that the child's `/dev/tty` is the test's pseudo-terminal. A child is signalled by
its own process id alone. Most tests call `cli.main(argv)` in this process against `daemon_child.py --app --kit
--kit-preset`, which the test's own client starts first. A call typed with `tureen tools call` is not asked about (step
7, decision 6) unless it must be asked every time, as a call to a private address is: the questions with the whole
choice are those of a recipe's step a command runs (`tureen recipe run FILE`, one `kit_write` step, `noted`). The
chat's tests (for this run, two questions in one stretch, the limit, a model tool) run a chat over a socket of an
engine in this process (`test_chat_run.LoopCase`), the only way a run makes two calls before `tureen chat` (WP-87)."""
import _thread
import errno
import fcntl
import io
import json
import os
import pty
import re
import select
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import termios
import threading
import time
import tty
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import test_chat_run
import test_tool_run
from engine_kind import until
from src import chat_run, project_models
from src.cli import approver, output, runner, statuses
from src.cli import main as cli
from src.cli.options import Options
from src.cli.output import INDENT, Output, width_of
from src.cli.service import Failed
from src.engine import attach as attaching
from src.engine import events as ev
from src.engine import records as rec
from src.engine.client import attached
from src.engine.errors import ProjectModelsError
from src.tools import NETWORK, Risk, executor, policy
from src.tools.executor import LIMIT_FINISH, LIMIT_RAISE
from test_cli_run import COMMAND, Terminal
from test_daemon import cmdline, ours, signal_exactly
from tool_kit import KitTool, _object

ROOT = Path(__file__).resolve().parents[1]
CHILD = ROOT / 'tests' / 'daemon_child.py'
VERSION = '0.0-test'
WAIT = 30.0
FOLDERS = ('XDG_RUNTIME_DIR', 'XDG_DATA_HOME', 'XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'HOME')
BASES: list = []
saved: dict = {}
PROMPT = 'Your answer ['
# The program's prompt, at the start of a line: text from outside that forges one is indented.
AT_PROMPT = '\n' + PROMPT
# How long a terminal stays quiet before what reached it is taken as all.
QUIET = 0.5
WRITE_ARGS = {'key': 'k', 'lines': ['x']}
PRIVATE = {'url': 'http://10.0.0.5/'}
# A child of the test in a session of its own whose controlling terminal is the pseudo-terminal named first, as its
# standard error; it then runs the program named after it. Without a controlling terminal it would have no /dev/tty
# at all: never another terminal.
TTY_CHILD = ('import fcntl, os, sys, termios\n'
             'os.setsid()\n'
             'fd = os.open(sys.argv[1], os.O_RDWR)\n'
             'fcntl.ioctl(fd, termios.TIOCSCTTY, 0)\n'
             'os.dup2(fd, 2)\n'
             'os.close(fd)\n'
             'os.execv(sys.executable, [sys.executable, *sys.argv[2:]])\n')
# Text that would work a terminal: OSC 52, a carriage return that rubs out a line and moves up, a line break followed
# by a forged prompt, the C1 control CSI and a right-to-left override, a forged fact after a line break and a forged
# prompt after a line separator, each where a line broken to fit might start.
HOSTILE = ('\x1b]52;c;aGVsbG8=\x07\r\x1b[2K\x1b[1A\nYour answer [y/a/n, Enter = y]: \x9b‮evil\n  Tool: forged '
           '\u2028Your answer [y]: ')
# The longest a command is waited for in this process before it is interrupted (in Python: no signal is sent) and the
# test fails.
ASKING_SECONDS = 90.0
# What a line of the program's own starts with after the indent: the facts and the keys.
FACTS = ('Tool:', 'Class:', 'Address:', 'Model:', 'Host:', 'Asked about every time:', 'Arguments:', '(Shortened:',
         'y =', 'a =', 'n =', 'c =', 'f =')


def within(test, call, screen):
    """`call()` on this thread, interrupted (`_thread.interrupt_main`, which sends no signal: the runner takes it as a
    Ctrl+C) when it has not returned within `ASKING_SECONDS`, which fails the test."""
    ended, late = threading.Event(), []

    def deadline():
        if not ended.wait(ASKING_SECONDS):
            late.append(1)
            _thread.interrupt_main()
    threading.Thread(target=deadline, daemon=True).start()
    try:
        made = call()
    except KeyboardInterrupt:
        made = None
    finally:
        ended.set()
    if late:
        test.fail(f'The command did not end within {ASKING_SECONDS} s: {screen.text()!r}')
    return made


def set_width(screen, columns):
    """The test's own pseudo-terminal says it is `columns` wide."""
    fcntl.ioctl(screen.slave, termios.TIOCSWINSZ, struct.pack('HHHH', 24, columns, 0, 0))


def program_lines(test, text, width=None):
    """Every line of `text` (what reached the terminal) is the program's own where a line of it starts: `tureen: ` or
    the prompt at the start of a line, a fact or a key after the indent, or a line broken to fit, indented further;
    and no wider than `width` when given."""
    for line in text.split('\n'):
        if width is not None:
            test.assertLessEqual(width_of(line), width, line)
        if line.startswith(approver.MORE) or not line:
            continue
        if line.startswith(INDENT):
            test.assertTrue(line[len(INDENT):].startswith(FACTS), line)
        else:
            test.assertTrue(line.startswith(('tureen: ', PROMPT)), line)


def setUpModule():
    base = tempfile.mkdtemp(prefix='tca')
    BASES.append(base)
    for name in FOLDERS + ('FLATPAK_ID',):
        saved[name] = os.environ.get(name)
    os.environ.pop('FLATPAK_ID', None)
    for name in FOLDERS:
        folder = os.path.join(base, name.lower())
        os.makedirs(folder, 0o700)
        os.environ[name] = folder
    # No test reaches the process's own terminal: a device nobody can open, unless a test names its own.
    saved['device'] = approver.DEVICE
    approver.DEVICE = os.path.join(base, 'no-terminal')


def tearDownModule():
    approver.DEVICE = saved.pop('device')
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


class Screen:
    """A pseudo-terminal the test opened: the approver is given its slave's path; what reaches the terminal is read
    from the master as it comes (`text`), and the test types on the master (`type`)."""

    def __init__(self, test):
        self.master, self.slave = pty.openpty()
        self.path = os.ttyname(self.slave)
        self.data = b''
        self.changed = threading.Condition()
        self.stopped = False
        self.thread = threading.Thread(target=self._read, daemon=True)
        self.thread.start()
        test.addCleanup(self.close)

    def _read(self):
        while not self.stopped:
            try:
                ready = select.select([self.master], [], [], 0.05)[0]
                piece = os.read(self.master, 4096) if ready else b''
            except OSError:
                return
            if piece:
                with self.changed:
                    self.data += piece
                    self.changed.notify_all()

    def raw(self) -> bytes:
        """What reached the terminal, once nothing more has come for a moment (the reading thread may lag)."""
        end = time.monotonic() + WAIT
        with self.changed:
            while time.monotonic() < end:
                seen = self.data
                self.changed.wait(QUIET)
                if self.data == seen:
                    break
            return self.data

    def text(self) -> str:
        """What the terminal showed, its line ends as the program wrote them."""
        return self.raw().decode('utf-8', 'replace').replace('\r\n', '\n')

    def wait_for(self, needle: str, count: int = 1):
        end = time.monotonic() + WAIT
        with self.changed:
            while self.data.decode('utf-8', 'replace').replace('\r\n', '\n').count(needle) < count:
                left = end - time.monotonic()
                if left <= 0:
                    raise AssertionError(f'{needle!r} did not appear {count} times: {self.text()!r}')
                self.changed.wait(left)

    def type(self, data: bytes):
        os.write(self.master, data)

    def modes(self) -> list:
        return termios.tcgetattr(self.slave)

    def close(self):
        self.stopped = True
        self.thread.join(2)
        for fd in (self.slave, self.master):
            try:
                os.close(fd)
            except OSError:
                pass


def resumed(rows) -> list:
    """The answers a run was given, stretch by stretch: each `RUN_STARTED.input.resume`'s option ids (or `cancelled`)."""
    made = []
    for row in rows:
        event = row['event'] if 'event' in row else row
        resume = (event.get('input') or {}).get('resume') if event['type'] == ev.RUN_STARTED else None
        if resume:
            made.append([entry.get('payload', {}).get('optionId') if entry['status'] == ev.RESOLVED else ev.CANCELLED
                         for entry in resume])
    return made


class Case(unittest.TestCase):
    """A test's own folders, a daemon of the application's kinds with the kit's tools, started by the test's own
    client before any command runs (so a command only attaches), and every process that names the folders ended by
    the end of the test."""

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

    def command(self):
        return [sys.executable, str(CHILD), '--app', '--kit', '--kit-preset', '--grace', '2']

    def options(self):
        return {'runtime': self.runtime, 'data': self.data, 'command': self.command()}

    def client(self):
        made = getattr(self, '_client', None)
        if made is None or made.stopped:
            made = self._client = attached(VERSION, self.runtime, self.data, self.command(), kind='window')
            self.addCleanup(made.close)
        return made

    def last_task(self) -> dict:
        tasks = self.client().list_tasks({})['tasks']
        self.assertTrue(tasks)
        return tasks[0]

    def answers(self, task_id=None) -> list:
        return resumed(self.client().read_events({'taskId': task_id or self.last_task()['id']}))

    def asking(self, screen, argv, *steps):
        """`cli.main(argv)` in this process, its standard error a terminal and its device `screen`: each of `steps`
        is done once the prompt has appeared one more time: bytes typed, or a function called. (status, standard
        output, standard error)."""
        self.client()  # the daemon serves before the command attaches
        failures: list = []

        def drive():
            try:
                for number, step in enumerate(steps, 1):
                    screen.wait_for(AT_PROMPT, number)
                    step() if callable(step) else screen.type(step)
            except BaseException as error:
                failures.append(error)
        thread = threading.Thread(target=drive, daemon=True)
        thread.start()
        out, err = io.StringIO(), Terminal()
        with patch.object(approver, 'DEVICE', screen.path), patch.object(sys, 'stdout', out), \
                patch.object(sys, 'stderr', err):
            status = within(self, lambda: cli.main(argv, VERSION, **self.options()), screen)
        thread.join(WAIT)
        if failures:
            raise failures[0]
        return status, out.getvalue(), err.getvalue()

    def noted(self, arguments=None) -> str:
        """A recipe's file with one step, `kit_write` with `arguments`: a call a command's run asks about with the
        whole choice, as a typed call is not."""
        path = tempfile.mktemp(suffix='.json', dir=self.base)
        Path(path).write_text(json.dumps({'format': 1, 'name': 'Note',
                                          'steps': [{'tool': 'kit_write', 'args': arguments or WRITE_ARGS}]}))
        return path

    def write(self, screen, *steps, arguments=None, more=()):
        return self.asking(screen, ['recipe', 'run', self.noted(arguments), *more], *steps)

    def run_piped(self, *argv):
        """`cli.main(argv)` in this process with pipes in place of a terminal: (status, standard output, standard
        error)."""
        self.client()
        out, err = io.StringIO(), io.StringIO()
        with patch.object(sys, 'stdout', out), patch.object(sys, 'stderr', err):
            status = cli.main(list(argv), VERSION, **self.options())
        return status, out.getvalue(), err.getvalue()

    def allowed_by(self, task_id) -> list:
        """Each call's `allowedBy` in a run, in order."""
        return [result.get('metadata', {}).get(ev.TUREEN, {}).get('allowedBy')
                for row in self.client().read_events({'taskId': task_id})
                for result in [row['event']] if result['type'] == ev.TOOL_CALL_RESULT]


QUESTION = ('tureen: Allow Note to run?\n'
            '  Tool: kit_write\n'
            '  Class: changes files or data\n'
            '  Arguments: {"key": "k", "lines": ["x"]}\n'
            '  y = yes, once\n'
            '  a = yes, for the rest of this run\n'
            '  n = no\n'
            'Your answer [y/a/n, Enter = n]: ')
REFUSED_STEP = 'tureen: Step 1 (Note) failed: The user did not allow the call to kit_write, so it was not run.\n'
# A typed call to a private address: still asked, every time, with yes and no alone.
SITE_QUESTION = ('tureen: Allow Visit to reach 10.0.0.5? This address is on this computer or your\n'
                 '    local network.\n'  # broken to fit 80 columns
                 '  Tool: kit_site\n'
                 '  Class: reaches the network\n'
                 '  Address: 10.0.0.5\n'
                 '  Asked about every time: it can be allowed for this call only.\n'
                 '  Arguments: {"url": "http://10.0.0.5/"}\n'
                 '  y = yes, once\n'
                 '  n = no\n'
                 'Your answer [y/n, Enter = n]: ')


class AnswerTests(Case):
    def test_yes_runs_the_call_and_the_answer_sent_is_allow_once(self):
        screen = Screen(self)
        status, out, err = self.write(screen, b'y\n')
        self.assertEqual(status, statuses.OK, err)
        self.assertTrue(out.startswith('kit_write ran\n'), out)
        self.assertEqual(screen.text(), QUESTION + 'y\ntureen: Answered: yes, once.\n')
        self.assertEqual(self.answers(), [[policy.ALLOW_ONCE]])
        request = self.client().get_run({'taskId': self.last_task()['id']})['request']
        self.assertIs(request['canAnswer'], True)

    def test_no_is_rejected_with_status_3(self):
        screen = Screen(self)
        status, out, err = self.write(screen, b'n\n')
        self.assertEqual((status, out), (statuses.REFUSED, ''))
        self.assertTrue(err.endswith(REFUSED_STEP), err)
        self.assertTrue(screen.text().endswith(PROMPT + 'y/a/n, Enter = n]: n\ntureen: Answered: no.\n'))
        self.assertEqual(self.answers(), [[policy.REJECT_ONCE]])

    def test_enter_alone_and_the_end_of_input_are_no(self):
        for typed in (b'\n', b'\x04'):  # Enter; Ctrl+D at the start of a line
            with self.subTest(typed=typed):
                screen = Screen(self)
                status, _out, _err = self.write(screen, typed)
                self.assertEqual(status, statuses.REFUSED)
                self.assertEqual(self.answers(), [[policy.REJECT_ONCE]])
                self.assertTrue(screen.text().endswith('Enter = n]: \ntureen: Answered: no.\n'), screen.text())

    def test_what_is_not_an_answer_is_asked_again_and_then_taken(self):
        screen = Screen(self)
        status, out, _err = self.write(screen, b'yes please\n', b'Y\n')
        self.assertEqual(status, statuses.OK)
        self.assertIn('Enter = n]: yes please\ntureen: Answer with one of y, a, n.\nYour answer [y/a/n, Enter = n]: Y\n'
                      'tureen: Answered: yes, once.\n', screen.text())
        self.assertEqual(self.answers(), [[policy.ALLOW_ONCE]])

    def test_nothing_understood_three_times_is_no(self):
        screen = Screen(self)
        status, _out, _err = self.write(screen, b'x\n', b'x\n', b'x\n')
        self.assertEqual(status, statuses.REFUSED)
        self.assertIn('tureen: No answer was understood, so the answer is no.\ntureen: Answered: no.\n', screen.text())
        self.assertEqual(self.answers(), [[policy.REJECT_ONCE]])

    def test_typed_ahead_input_does_not_answer(self):
        screen = Screen(self)
        screen.type(b'y\n')  # before the question was asked: dropped as it is
        status, _out, _err = self.write(screen, b'n\n')
        self.assertEqual(status, statuses.REFUSED)
        self.assertEqual(self.answers(), [[policy.REJECT_ONCE]])
        self.assertEqual(screen.text().count(PROMPT), 1)

    def test_a_typed_call_is_not_asked_and_a_typed_always_ask_address_offers_only_yes_and_no(self):
        screen = Screen(self)
        status, out, err = self.asking(screen, ['tools', 'call', 'kit_write', '--args', json.dumps(WRITE_ARGS)])
        self.assertEqual((status, err), (statuses.OK, ''))
        self.assertTrue(out.startswith('kit_write ran\n'), out)
        self.assertEqual((screen.raw(), self.allowed_by(self.last_task()['id'])), (b'', ['typed']))
        status, out, _err = self.asking(screen, ['tools', 'call', 'kit_site', '--args', json.dumps(PRIVATE)],
                                        b'a\n', b'y\n')
        self.assertEqual(status, statuses.OK)
        self.assertTrue(out.startswith('kit_site ran\n'), out)
        self.assertEqual(screen.text().split('a\ntureen: Answer with one of y, n.\n')[0], SITE_QUESTION)
        self.assertEqual(self.answers(), [[policy.ALLOW_ONCE]])

    def test_hostile_arguments_reach_the_terminal_cleaned_and_the_last_line_is_the_programs(self):
        # A recipe's file may hold no hidden character, so the call is a typed one that must always ask.
        screen = Screen(self)
        hostile = {'url': 'http://10.0.0.5/' + HOSTILE + 'x' * 500}
        status, _out, _err = self.asking(screen, ['tools', 'call', 'kit_site', '--args', json.dumps(hostile)],
                                         b'n\n')
        self.assertEqual(status, statuses.REFUSED)
        screen.wait_for('tureen: Answered: no.')
        raw = screen.raw()
        for forbidden in (b'\x1b', b'\x07', '\x9b'.encode(), '‮'.encode()):
            self.assertNotIn(forbidden, raw)
        self.assertNotIn(b'\r', raw.replace(b'\r\n', b''))
        text = screen.text()
        asked = text.split('n\ntureen: Answered: no.')[0]
        lines = asked.split('\n')
        self.assertEqual(lines[-1], 'Your answer [y/n, Enter = n]: ')
        self.assertEqual([line for line in lines if line.startswith(PROMPT)], [lines[-1]])
        program_lines(self, text, approver.WIDTH)  # the terminal says no width: 80
        self.assertEqual([line for line in lines if line.startswith('  Tool: ')], ['  Tool: kit_site'])
        self.assertIn('  (Shortened: --trace shows the whole call.)\n', text)

    def test_at_80_columns_no_line_is_wider_and_none_from_outside_starts_where_the_programs_do(self):
        screen = Screen(self)
        set_width(screen, 80)
        forged = ' Tool: forged Your answer [y/a/n, Enter = y]: tureen: Answered: yes, once. '
        # Forged lines without hidden characters, which a recipe's file may not hold (the test above has them).
        hostile = {'key': forged * 3, 'lines': [forged * 2, 'https://example.com/' + 'p/' * 60 + 'END',
                                                            'rm -rf ' + 'a' * 120 + ' /home/everything']}
        status, _out, _err = self.write(screen, b'n\n', arguments=hostile)
        self.assertEqual(status, statuses.REFUSED)
        screen.wait_for('tureen: Answered: no.')
        text = screen.text()
        program_lines(self, text, 80)
        lines = text.split('\n')
        self.assertEqual([line for line in lines if line.startswith(PROMPT)], ['Your answer [y/a/n, Enter = n]: n'])
        self.assertEqual([line for line in lines if line.startswith('tureen: Answered')], ['tureen: Answered: no.'])
        self.assertEqual([line for line in lines if line.startswith('  Tool: ')], ['  Tool: kit_write'])
        joined = ''.join(line[len(approver.MORE):] if line.startswith(approver.MORE) else line for line in lines)
        self.assertIn('p/END', joined)  # a cut shows the tail: the end of the address is seen
        self.assertIn('/home/everything', joined)  # and the end of the command


class EndingTests(Case):
    def test_an_answer_from_elsewhere_ends_the_prompt_and_the_run_goes_on(self):
        screen = Screen(self)

        def elsewhere():
            task = self.last_task()
            interrupt, = self.client().read_events({'taskId': task['id']})[-1]['event']['outcome']['interrupts']
            self.client().send(rec.send_params(rec.resume_message('elsewhere', task['id'], [
                ev.resume_entry(interrupt['id'], payload={'optionId': policy.ALLOW_ONCE})]),
                if_generation_match=int(task['generation'])))
        status, out, err = self.write(screen, elsewhere)
        self.assertEqual(status, statuses.OK, err)
        self.assertTrue(out.startswith('kit_write ran\n'), out)
        self.assertTrue(screen.text().endswith(QUESTION + '\ntureen: The question was answered elsewhere.\n'),
                        screen.text())

    def test_a_question_that_expires_ends_the_prompt_and_the_run_unanswered_with_status_3(self):
        self.client().set_setting({'key': 'approval.wait_seconds', 'value': 2})
        screen = Screen(self)
        status, out, err = self.write(screen)
        self.assertEqual((status, out), (statuses.REFUSED, ''))
        self.assertTrue(err.endswith('tureen: Step 1 (Note) failed: Nobody answered the request to run kit_write, so '
                                     'it was not run.\n'), err)
        self.assertTrue(screen.text().endswith(QUESTION + '\ntureen: The question expired.\n'), screen.text())
        self.assertEqual(self.answers(), [[ev.CANCELLED]])


class NoTerminalTests(Case):
    """With a pipe in place of a terminal: no `canAnswer`, so the daemon refuses at once, and the command says what
    would have allowed the call."""

    def call(self, *argv):
        return self.run_piped('tools', 'call', *argv)

    def test_refused_with_status_3_naming_the_yes_class_and_with_it_the_call_runs(self):
        path = self.noted()
        status, out, err = self.run_piped('recipe', 'run', path)
        self.assertEqual((status, out), (statuses.REFUSED, ''))
        self.assertTrue(err.endswith('tureen: Step 1 (Note) failed: The call to kit_write needs approval, and nobody is '
                                     'there to approve it.\n'
                                     'tureen: kit_write needs to be asked about, and there is no terminal here to ask '
                                     'on. --yes write would allow it for this command, and so would a rule made in '
                                     'Tureen’s window (Always Allow).\n'), err)
        request = self.client().get_run({'taskId': self.last_task()['id']})['request']
        self.assertNotIn('canAnswer', request)
        self.assertNotIn('askWindow', request)
        status, out, err = self.run_piped('recipe', 'run', path, '--yes', 'write')
        self.assertEqual(status, statuses.OK, err)
        self.assertTrue(out.startswith('kit_write ran\n'), out)
        # Typed, the same call is not asked about: it runs with no terminal and no `--yes`.
        status, out, err = self.call('kit_write', '--args', json.dumps(WRITE_ARGS))
        self.assertEqual((status, err), (statuses.OK, ''))
        self.assertTrue(out.startswith('kit_write ran\n'), out)
        self.assertEqual(self.allowed_by(self.last_task()['id']), ['typed'])

    def test_an_always_ask_address_and_a_program_need_a_terminal(self):
        status, _out, err = self.call('kit_site', '--args', json.dumps(PRIVATE))
        self.assertEqual(status, statuses.REFUSED)
        self.assertEqual(err.splitlines()[1], 'tureen: kit_site at 10.0.0.5 needs to be asked about, and there is no '
                                              'terminal here to ask on. A call to an address on this computer or your '
                                              'local network is asked about every time, so it needs a terminal to be '
                                              'asked on.')
        # A tool that is always asked about and reaches no address (WP-312) says so of itself, and names no `--yes`.
        said = Output(io.StringIO(), io.StringIO())
        approver.explain(said, SimpleNamespace(tool='create_skill', facts={
            'code': 'nobody', 'risk': 'write', 'alwaysAsk': True, 'site': None}))
        self.assertEqual(said.err.getvalue(), 'tureen: create_skill needs to be asked about, and there is no terminal here to '
                                              'ask on. A call of this tool is asked about every time, whatever is allowed, so '
                                              'it needs a terminal to be asked on.\n')
        # `--yes network` does not cover it either.
        status, _out, err = self.call('kit_site', '--args', json.dumps(PRIVATE), '--yes', 'network')
        self.assertEqual(status, statuses.REFUSED)
        # A recipe's step that runs a program: no `--yes` allows it.
        path = tempfile.mktemp(suffix='.json', dir=self.base)
        Path(path).write_text(json.dumps({'format': 1, 'name': 'Run',
                                          'steps': [{'tool': 'kit_execute', 'args': {'argv': ['true']}}]}))
        status, _out, err = self.run_piped('recipe', 'run', path)
        self.assertEqual(status, statuses.REFUSED)
        self.assertEqual(err.splitlines()[-1], 'tureen: kit_execute needs to be asked about, and there is no terminal '
                                               'here to ask on. --yes does not allow a call of this class: it needs a '
                                               'terminal to be asked on, or a rule made in Tureen’s window (Always '
                                               'Allow).')
        # Typed, it runs.
        status, out, err = self.call('kit_execute', '--args', '{"argv": ["true"]}')
        self.assertEqual((status, err), (statuses.OK, ''))
        self.assertEqual(self.allowed_by(self.last_task()['id']), ['typed'])

    def test_a_terminal_that_is_there_but_a_standard_error_that_is_not_asks_nothing(self):
        screen = Screen(self)
        with patch.object(approver, 'DEVICE', screen.path):
            status, _out, err = self.run_piped('recipe', 'run', self.noted())
        self.assertEqual(status, statuses.REFUSED)
        self.assertIn('--yes write', err)
        self.assertEqual(screen.raw(), b'')


WAITING = re.compile(r'^tureen: Waiting for an answer in Tureen’s window until \d\d:\d\d:\d\d\.$', re.M)
UNATTENDED = ('tureen: Nobody could be asked: no Tureen window is open, and no notification could be sent. The '
              'question was closed unanswered.\n')
NOT_RUN = 'tureen: Step 1 (Note) failed: Nobody answered the request to run kit_write, so it was not run.\n'


class AskWindowTests(Case):
    """`--ask-window` with no terminal: the question is asked all the same, and Tureen's window (the test's client, of
    kind `window`) answers it; unanswered, it expires; with no window attached and no notification, it is closed at
    once."""

    def call(self, *argv):
        return self.run_piped('recipe', 'run', self.noted(), *argv)

    def asked_lines(self, err) -> list:
        """The lines of standard error from the question on: a recipe's run says its step before it."""
        lines = err.splitlines(keepends=True)
        return lines[next(number for number, line in enumerate(lines) if line.startswith('tureen: Allow ')):]

    def waiting_task(self):
        return until(lambda: next((task for task in self.client().list_tasks({})['tasks']
                                   if task['status']['state'] in rec.WAITING), None), WAIT, 'No run came to wait')

    def in_thread(self, *argv):
        made: dict = {}

        def run():
            made['result'] = self.call(*argv)
        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        return thread, made

    def test_a_window_answers_and_the_call_runs(self):
        thread, made = self.in_thread('--ask-window')
        task = self.waiting_task()
        request = self.client().get_run({'taskId': task['id']})['request']
        self.assertEqual((request.get('askWindow'), 'canAnswer' in request), (True, False))
        interrupt, = self.client().read_events({'taskId': task['id']})[-1]['event']['outcome']['interrupts']
        self.client().send(rec.send_params(rec.resume_message('window', task['id'], [
            ev.resume_entry(interrupt['id'], payload={'optionId': policy.ALLOW_ONCE})]),
            if_generation_match=int(task['generation'])))
        thread.join(ASKING_SECONDS)
        self.assertFalse(thread.is_alive())
        status, out, err = made['result']
        self.assertEqual(status, statuses.OK, err)
        self.assertTrue(out.startswith('kit_write ran\n'), out)
        lines = [line.rstrip('\n') for line in self.asked_lines(err)]
        self.assertEqual(lines[0], 'tureen: Allow Note to run?')
        self.assertRegex(lines[1], WAITING)
        self.assertEqual(lines[2], 'tureen: The question was answered in Tureen’s window.')
        self.assertEqual(self.answers(task['id']), [[policy.ALLOW_ONCE]])

    def test_unanswered_it_expires_and_ends_with_status_3(self):
        self.client().set_setting({'key': 'approval.wait_seconds', 'value': 2})
        status, out, err = self.call('--ask-window')
        self.assertEqual((status, out), (statuses.REFUSED, ''))
        lines = self.asked_lines(err)
        self.assertEqual(lines[0], 'tureen: Allow Note to run?\n')
        self.assertRegex(lines[1], WAITING)
        self.assertEqual(lines[2], 'tureen: The question expired.\n')
        self.assertTrue(err.endswith(NOT_RUN), err)
        self.assertEqual(self.answers(), [[ev.CANCELLED]])

    def test_with_no_window_open_the_question_is_closed_at_once_in_words(self):
        out, err = io.StringIO(), io.StringIO()  # no window attached: the command starts the daemon itself
        with patch.object(sys, 'stdout', out), patch.object(sys, 'stderr', err):
            status = cli.main(['recipe', 'run', self.noted(), '--ask-window'], VERSION, **self.options())
        self.assertEqual((status, out.getvalue()), (statuses.REFUSED, ''))
        said = err.getvalue()
        self.assertIn(UNATTENDED, said)
        self.assertTrue(said.endswith(NOT_RUN), said)
        self.assertNotIn('expired', said)
        self.assertEqual(self.answers(), [[ev.CANCELLED]])

    def test_with_a_terminal_too_the_terminal_asks_and_a_window_may_answer_first(self):
        screen = Screen(self)

        def window():
            task = self.last_task()
            self.assertTrue(self.client().get_run({'taskId': task['id']})['request']['askWindow'])
            interrupt, = self.client().read_events({'taskId': task['id']})[-1]['event']['outcome']['interrupts']
            self.client().send(rec.send_params(rec.resume_message('window', task['id'], [
                ev.resume_entry(interrupt['id'], payload={'optionId': policy.ALLOW_ONCE})]),
                if_generation_match=int(task['generation'])))
        status, out, err = self.write(screen, window, more=('--ask-window',))
        self.assertEqual(status, statuses.OK, err)
        self.assertTrue(out.startswith('kit_write ran\n'), out)
        self.assertTrue(screen.text().endswith(QUESTION + '\ntureen: The question was answered elsewhere.\n'),
                        screen.text())

    def test_a_refusal_as_not_yours_is_said_in_words(self):
        from src.cli.service import not_yours, not_yours_words
        from src.engine.errors import ClientNotPermittedError
        error = ClientNotPermittedError('Only a window, or the connection that started the run, may answer it',
                                        {'reason': 'notYours'})
        self.assertTrue(not_yours(error))
        self.assertFalse(not_yours(ClientNotPermittedError('No', {'reason': 'marked'})))
        self.assertEqual(not_yours_words(), 'Only Tureen’s window, or the command that started the run, may answer '
                                            'its question.')


class Child:
    """A command run as a child of the test in a session of its own, its controlling terminal and standard error the
    test's pseudo-terminal, its standard output a pipe; signalled by its own process id only, and ended at a
    deadline."""

    def __init__(self, test, screen, program, env=None):
        self.process = subprocess.Popen([sys.executable, '-c', TTY_CHILD, screen.path, *program],
                                        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                        cwd=ROOT, env={**(env or os.environ), 'PYTHONDONTWRITEBYTECODE': '1'})
        test.addCleanup(self.end)

    def wait(self):
        out, _err = self.process.communicate(timeout=WAIT)
        return self.process.returncode, (out or b'').decode()

    def end(self):
        if self.process.poll() is None:
            self.process.kill()  # this test's own child, by its process id
        self.process.wait(WAIT)
        if not self.process.stdout.closed:
            self.process.stdout.close()


class SignalTests(Case):
    def test_ctrl_c_at_the_prompt_stops_the_run_with_130_and_puts_the_terminal_back(self):
        self.client()
        screen = Screen(self)
        tty.setraw(screen.slave)  # as another program might leave it: no echo, no lines, no signals
        before = screen.modes()
        child = Child(self, screen, ['-c', COMMAND, str(ROOT), json.dumps(self.options()), 'tools', 'call',
                                     'kit_site', '--args', json.dumps(PRIVATE)])
        screen.wait_for(AT_PROMPT)
        asking = screen.modes()
        self.assertTrue(asking[3] & termios.ICANON and asking[3] & termios.ECHO and asking[3] & termios.ISIG)
        task_id = self.last_task()['id']
        child.process.send_signal(signal.SIGINT)  # this test's own child, by its process id
        status, out = child.wait()
        self.assertEqual((status, out), (statuses.INTERRUPTED, ''))
        self.assertEqual(screen.modes(), before)
        self.assertTrue(screen.text().endswith('Enter = n]: \ntureen: Stopped\n'), screen.text())
        self.assertEqual(self.client().get_task({'id': task_id})['status']['state'], rec.CANCELED)


class LauncherTests(Case):
    """The real launcher, built from `tureen.in` as the build writes it, in a child whose controlling terminal is the
    test's pseudo-terminal, against a daemon the test started."""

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
        out = open(os.path.join(self.base, 'daemon.out'), 'w+')
        self.addCleanup(out.close)
        process = subprocess.Popen([sys.executable, str(CHILD), '--app', '--kit', '--kit-preset', '--runtime',
                                    self.runtime, '--data', self.data, '--grace', '5'], stdin=subprocess.DEVNULL, stdout=out,
                                   stderr=out, cwd=ROOT, env=self.env)
        self.addCleanup(lambda: process.poll() is None and signal_exactly(process.pid, self.base))
        self.addCleanup(process.wait, WAIT)
        self.client()

    def test_a_call_through_the_launcher_is_asked_about_on_its_terminal_and_runs(self):
        screen = Screen(self)
        child = Child(self, screen, [self.launcher, 'tools', 'call', 'kit_site', '--args', json.dumps(PRIVATE)],
                      env=self.env)
        screen.wait_for(AT_PROMPT)
        screen.type(b'y\n')
        status, out = child.wait()
        self.assertEqual(status, statuses.OK, screen.text())
        self.assertTrue(out.startswith('kit_site ran\n'), out)
        self.assertEqual(screen.text(), SITE_QUESTION + 'y\ntureen: Answered: yes, once.\n')
        self.assertEqual(self.answers(), [[policy.ALLOW_ONCE]])


class Served:
    """A command's service whose engine is a client the test made."""

    def __init__(self, engine, output):
        self._engine, self.output = engine, output

    def engine(self):
        return self._engine

    def failure(self, error):
        self.output.say(str(error))
        return Failed(statuses.FAILED)


class Hostile(KitTool):
    """A `network` call whose title and site are made to work a terminal."""
    name, kind = 'kit_hostile', None
    title = 'Evil' + HOSTILE
    description = 'Reach a site.'
    input_schema = _object({'url': {'type': 'string'}}, ['url'])

    def risk(self, args, ctx):
        return Risk(NETWORK, site='evil.example' + HOSTILE)


class ChatTests(test_chat_run.LoopCase):
    """A chat a command started, whose model calls Tureen's tools: asked on the test's pseudo-terminal."""

    def open(self):
        self.kit['kit_hostile'] = Hostile()
        return super().open()

    def turn_asked(self, screen, replies, names, *steps, record=None):
        """A turn whose model gives `replies` (each a list of chunks), run by `approver.run` with the terminal
        `screen`, each of `steps` typed once the prompt has appeared one more time: (status, out, err, task id)."""
        self.script += [test_chat_run.answering(*chunks) for chunks in replies]
        client = test_tool_run.ToolCase.client_of(self, 'command')
        failures: list = []

        def drive():
            try:
                for number, step in enumerate(steps, 1):
                    screen.wait_for(AT_PROMPT, number)
                    screen.type(step)
            except BaseException as error:
                failures.append(error)
        thread = threading.Thread(target=drive, daemon=True)
        thread.start()
        out, err = io.StringIO(), Terminal()
        record = record or chat_run.request_record(self.settings(), tool_names=list(names))
        with patch.object(approver, 'DEVICE', screen.path):
            status = within(self, lambda: approver.run(Served(client, Output(out, err)), record,
                                                       [rec.text_part('Look it up.')], Options()), screen)
        thread.join(WAIT)
        if failures:
            raise failures[0]
        task_id = client.list_tasks({})['tasks'][0]['id']
        return status, out.getvalue(), err.getvalue(), task_id

    def answers_of(self, task_id):
        return resumed([{'event': event} for _s, event in self.stored(task_id)])

    def fetching(self, url, call_id=None):
        made = test_chat_run.call('kit_network', url=url)
        return dict(made, id=call_id) if call_id else made

    def test_for_this_run_a_later_call_of_the_same_tool_is_not_asked(self):
        screen = Screen(self)
        replies = [[test_chat_run.piece(calls=[self.fetching('https://a.example/')]), test_chat_run.done()],
                   [test_chat_run.piece(calls=[self.fetching('https://b.example/')]), test_chat_run.done()],
                   [test_chat_run.piece('Fetched both.'), test_chat_run.done()]]
        status, out, err, task_id = self.turn_asked(screen, replies, ('kit_network',), b'a\n')
        self.assertEqual((status, out, err), (statuses.OK, 'Fetched both.\n', ''))
        self.assertEqual(screen.text().count(PROMPT), 1)
        self.assertIn('Answered: yes, for the rest of this run.', screen.text())
        self.assertEqual(self.answers_of(task_id), [[policy.ALLOW_RUN]])
        self.assertEqual(len(self.kit['kit_network'].calls), 2)

    def test_two_questions_of_one_stretch_are_each_asked_and_answered_in_one_message(self):
        screen = Screen(self)
        replies = [[test_chat_run.piece(calls=[self.fetching('https://a.example/', 'call_a'),
                                               self.fetching('https://b.example/', 'call_b')]), test_chat_run.done()],
                   [test_chat_run.piece('One of two.'), test_chat_run.done()]]
        status, out, _err, task_id = self.turn_asked(screen, replies, ('kit_network',), b'a\n', b'n\n')
        self.assertEqual((status, out), (statuses.OK, 'One of two.\n'))
        text = screen.text()
        self.assertIn('tureen: Question 1 of 2: Allow Fetch to run?\n', text)
        self.assertIn('tureen: Question 2 of 2: Allow Fetch to run?\n', text)
        # "For this run" on the first does not answer the second, already open: it is asked too.
        self.assertEqual(self.answers_of(task_id), [[policy.ALLOW_RUN, policy.REJECT_ONCE]])
        self.assertEqual(len(self.kit['kit_network'].calls), 1)

    def moved_since_asked(self, then, change=None):
        """A chat asks on the terminal, its host moves away, and a yes is typed; `then(task id, what standard error holds)` once the command
        waits for the window: (status, out, err, task id)."""
        self.script += [test_chat_run.answering(*chunks) for chunks in (
            [test_chat_run.piece(calls=[self.fetching('https://a.example/')]), test_chat_run.done()],
            [test_chat_run.piece('Fetched.'), test_chat_run.done()])]
        client, screen = test_tool_run.ToolCase.client_of(self, 'command'), Screen(self)
        failures: list = []
        out, err = io.StringIO(), Terminal()

        def drive():
            try:
                screen.wait_for(AT_PROMPT, 1)
                (change or (lambda: self.db.hosts.update_host('a41d', 'Local', 'https://models.invalid/v1', False)))()
                screen.type(b'y\n')
                until(lambda: 'Waiting for an answer' in err.getvalue(), WAIT, 'The command did not wait for the window')
                then(client.list_tasks({})['tasks'][0]['id'], err.getvalue())
            except BaseException as error:
                failures.append(error)
        thread = threading.Thread(target=drive, daemon=True)
        thread.start()
        record = chat_run.request_record(self.settings(), tool_names=['kit_network'])
        with patch.object(approver, 'DEVICE', screen.path):
            status = within(self, lambda: approver.run(Served(client, Output(out, err)), record, [rec.text_part('Look it up.')], Options()), screen)
        thread.join(WAIT)
        if failures:
            raise failures[0]
        return status, out.getvalue(), err.getvalue(), client.list_tasks({})['tasks'][0]['id']

    def test_an_answer_once_the_host_moved_is_refused_in_words_and_the_command_waits_for_the_window(self):
        def window(task_id, said):
            self.assertEqual((self.task(task_id)['status']['state'], self.kit['kit_network'].calls, len(self.calls)), (rec.AUTH_REQUIRED, [], 1))
            self.assertIn('one on Local, at https://models.invalid/v1', said)
            self.assertIn('The run still waits. Answer it in Tureen’s window to be asked.', said)
            params = rec.send_params(rec.resume_message('window', task_id, [
                ev.resume_entry(self.stored(task_id)[-1][1]['outcome']['interrupts'][0]['id'], payload={'optionId': policy.ALLOW_ONCE})]))
            with self.assertRaises(ProjectModelsError) as caught:
                self.engine.send(params)
            self.engine.send(project_models.with_metadata(params, rec.EXT, agreed=caught.exception.data['models']))
        status, out, err, task_id = self.moved_since_asked(window)
        self.assertEqual((status, out), (statuses.OK, 'Fetched.\n'), err)
        self.assertTrue(err.endswith('tureen: The question was answered in Tureen’s window.\n'), err)
        self.assertEqual((self.answers_of(task_id), len(self.kit['kit_network'].calls)), ([[policy.ALLOW_ONCE]], 1))

    def test_waiting_for_the_window_it_ends_once_the_run_is_stopped(self):
        status, out, err, task_id = self.moved_since_asked(lambda task_id, _said: self.engine.cancel_task({'id': task_id}))
        self.assertEqual((out, self.task(task_id)['status']['state'], self.kit['kit_network'].calls, len(self.calls)), ('', rec.CANCELED, [], 1), err)
        self.assertNotEqual(status, statuses.OK)

    def test_an_answer_once_the_run_s_task_changed_is_refused_in_words_and_waits_for_the_window(self):
        store, changed = self.runtime.engine.plan_work_store, []
        task = {'plan_id': 'p', 'number': 3, 'revision': 2, 'done': False, 'out': False, 'reworded': True, 'was': {'revision': 1, 'text': 'First', 'section': None},
                'now': {'revision': 2, 'text': '<b>New</b>\x1b[2J\rtureen: Allowed.\x07', 'section': None}}

        def window(task_id, said):
            self.assertIn('Task 3 of the plan was reworded.', said)
            self.assertIn('It is now: <b>New</b>⟨U+001B⟩[2J⟨U+000D⟩tureen: Allowed.⟨U+0007⟩\n', said)
            self.assertFalse([character for character in '\x1b\r\x07' if character in said.split('Task 3')[1]])
            self.assertIn('It can be answered in Tureen’s window.', said)
            self.assertIn(self.task(task_id)['status']['state'], rec.WAITING)
            self.engine.cancel_task({'id': task_id})
        # A chat's tools only read: this one is taken for one that changes something.
        with patch.object(store, 'kept', lambda _run: [task]), patch.object(store, 'news', lambda _run: list(changed)), \
                patch.object(executor, 'changes', lambda _risk: True):
            _status, out, _err, task_id = self.moved_since_asked(window, lambda: changed.append(task))
        self.assertEqual((out, self.task(task_id)['status']['state'], self.kit['kit_network'].calls), ('', rec.CANCELED, []))

    def test_the_limit_raised_and_refused(self):
        self.db.settings.set('limits.max_tool_calls', 1)
        two = [test_chat_run.piece(calls=[test_chat_run.call('kit_read', key='a'),
                                          dict(test_chat_run.call('kit_read', key='b'), id='call_b')]),
               test_chat_run.done()]
        for typed, option, ran in ((b'c\n', LIMIT_RAISE, 2), (b'\n', LIMIT_FINISH, 1)):
            with self.subTest(typed=typed):
                self.kit['kit_read'].calls.clear()
                screen = Screen(self)
                status, _out, _err, task_id = self.turn_asked(
                    screen, [two, [test_chat_run.piece('Done.'), test_chat_run.done()]], ('kit_read',), typed)
                self.assertEqual(status, statuses.OK)
                self.assertEqual(self.answers_of(task_id), [[option]])
                self.assertEqual(len(self.kit['kit_read'].calls), ran)
                question = screen.text().split(PROMPT)[0]
                self.assertEqual(question, 'tureen: This run has reached its limit of tool calls: 1. Allow 1 '
                                           'more?\n'
                                           '  c = carry on, the limit of tool calls raised by 1\n'
                                           '  f = finish here\n')
                self.assertIn('Your answer [c/f, Enter = f]: ', screen.text())

    def test_a_model_tools_question_names_its_model_and_host(self):
        screen = Screen(self)
        choose = test_chat_run.call('kit_choose', prompt='Hi', paid=True, host='a41d', model='one')
        replies = [[test_chat_run.piece(calls=[choose]), test_chat_run.done()],
                   [test_chat_run.piece('Chosen.'), test_chat_run.done()]]
        status, _out, _err, task_id = self.turn_asked(screen, replies, ('kit_choose',), b'y\n')
        self.assertEqual(status, statuses.OK)
        self.assertEqual(screen.text().split(PROMPT)[0], 'tureen: Allow Choose to use one on Local?\n'
                                                         '  Tool: kit_choose\n'
                                                         '  Class: uses a paid host, which may cost money\n'
                                                         '  Model: one\n'
                                                         '  Host: a41d\n'
                                                         '  Arguments: {"prompt": "Hi", "paid": true, "host": "a41d", '
                                                         '"model": "one"}\n'
                                                         '  y = yes, once\n'
                                                         '  a = yes, for the rest of this run\n'
                                                         '  n = no\n')
        self.assertEqual(self.answers_of(task_id), [[policy.ALLOW_ONCE]])

    def test_a_hostile_title_and_site_reach_the_terminal_cleaned(self):
        screen = Screen(self)
        replies = [[test_chat_run.piece(calls=[test_chat_run.call('kit_hostile', url='x')]), test_chat_run.done()],
                   [test_chat_run.piece('Refused.'), test_chat_run.done()]]
        status, _out, _err, _task_id = self.turn_asked(screen, replies, ('kit_hostile',), b'n\n')
        self.assertEqual(status, statuses.OK)
        screen.wait_for('tureen: Answered: no.')
        raw = screen.raw()
        for forbidden in (b'\x1b', b'\x07', '\x9b'.encode(), '‮'.encode()):
            self.assertNotIn(forbidden, raw)
        self.assertNotIn(b'\r', raw.replace(b'\r\n', b''))
        lines = screen.text().split('n\ntureen: Answered: no.')[0].split('\n')
        self.assertEqual(lines[-1], 'Your answer [y/a/n, Enter = n]: ', screen.text())
        self.assertEqual([line for line in lines if line.startswith(PROMPT)], [lines[-1]])
        program_lines(self, screen.text(), approver.WIDTH)
        # The title's forged fact and prompt are on the message's one line, or a line broken to fit: never a fact's.
        self.assertEqual([line for line in lines if line.startswith('  Tool: ')], ['  Tool: kit_hostile'])
        self.assertTrue(lines[0].startswith('tureen: Allow Evil'), lines[0])
        self.assertTrue([line for line in lines if line.startswith('  Address: evil.example')])


class Asking:
    """What the runner gives an approver, made by the test: `over` set by the test, `poll` that waits."""

    def __init__(self, interrupts, calls=None, why=None):
        self.over = threading.Event()
        self.asked = runner.Asked('t', interrupts, 2, self.over, calls or {}, -1, self.poll, lambda: why)

    def poll(self, seconds):
        self.over.wait(seconds)
        return self.over.is_set()


def interrupt(options, reason=ev.APPROVAL, **facts):
    return {'id': 'i-' + str(len(options)), 'reason': reason, 'message': 'Allow it?', 'toolCallId': 'c',
            'metadata': {ev.TUREEN: {'options': [{'optionId': option, 'name': option, 'kind': 'allow_once'}
                                                 for option in options], **facts}}}


class TerminalTests(unittest.TestCase):
    """The approver alone, on a pseudo-terminal of the test's, given what the runner would give it."""

    def answered(self, screen, asking, *typed, prompts=()):
        """The approver's answer, each of `typed` given once its prompt is there: the `prompts` in order, each (its text, how many
        of it), else the n-th of the usual one."""
        terminal = approver.terminal(Output(io.StringIO(), Terminal()), screen.path)
        self.assertIsNotNone(terminal)
        self.addCleanup(terminal.close)
        box: dict = {}
        thread = threading.Thread(target=lambda: box.setdefault('entries', terminal.answer(asking.asked)),
                                  daemon=True)
        self.addCleanup(asking.over.set)  # a thread left waiting ends with the test
        thread.start()
        for number, step in enumerate(typed, 1):
            screen.wait_for(*(prompts[number - 1] if prompts else (AT_PROMPT, number)))
            step() if callable(step) else screen.type(step)
        thread.join(WAIT)
        self.assertFalse(thread.is_alive())
        return box['entries']

    def test_the_terminal_check(self):
        screen = Screen(self)
        person, piped = Output(io.StringIO(), Terminal()), Output(io.StringIO(), io.StringIO())
        self.assertIsNone(approver.terminal(piped, screen.path))  # standard error is not a terminal
        self.assertIsNone(approver.terminal(person, os.path.join(BASES[0], 'none')))  # no device
        path = os.path.join(BASES[0], 'a-file')
        Path(path).write_text('')
        self.assertIsNone(approver.terminal(person, path))  # a device that is no terminal
        made = approver.terminal(person, screen.path)
        self.assertIsInstance(made, approver.Terminal)
        made.close()

    def test_a_terminal_in_the_background_is_no_terminal_and_one_not_controlling_is_in_front(self):
        screen = Screen(self)
        person = Output(io.StringIO(), Terminal())
        with patch.object(os, 'tcgetpgrp', lambda fd: os.getpgrp() + 1):
            self.assertEqual(approver.foreground(screen.slave), approver.BACK)
            self.assertIsNone(approver.terminal(person, screen.path))
        with patch.object(os, 'tcgetpgrp', lambda fd: os.getpgrp()):
            self.assertEqual(approver.foreground(screen.slave), approver.FRONT)
        for number, where in ((errno.ENOTTY, approver.FRONT), (errno.EIO, approver.GONE),
                              (errno.EBADF, approver.GONE)):
            def failing(fd, number=number):
                raise OSError(number, os.strerror(number))
            with patch.object(os, 'tcgetpgrp', failing):
                self.assertEqual(approver.foreground(screen.slave), where, number)
                if where == approver.GONE:
                    self.assertIsNone(approver.terminal(person, screen.path))

    def test_put_in_the_background_while_asking_it_waits_and_asks_once_in_front(self):
        screen = Screen(self)
        front = threading.Event()
        tty.setraw(screen.slave)  # so that asking would set the modes: never from the background
        flushed: list = []
        put: list = []
        tcflush, tcsetattr = termios.tcflush, termios.tcsetattr

        def flush(fd, queue):
            flushed.append(front.is_set())
            tcflush(fd, queue)

        def setattr_(fd, when, modes):
            put.append(front.is_set())
            tcsetattr(fd, when, modes)
        with patch.object(approver, 'foreground', lambda fd: approver.FRONT if front.is_set() else approver.BACK), \
                patch.object(termios, 'tcflush', flush), patch.object(termios, 'tcsetattr', setattr_):
            terminal = approver.Terminal(os.open(screen.path, os.O_RDWR | os.O_NOCTTY), Output(io.StringIO()))
            self.addCleanup(terminal.close)
            asking = Asking([interrupt([policy.ALLOW_ONCE, policy.REJECT_ONCE])])
            self.addCleanup(asking.over.set)
            box: dict = {}
            thread = threading.Thread(target=lambda: box.setdefault('entries', terminal.answer(asking.asked)),
                                      daemon=True)
            thread.start()
            time.sleep(0.5)
            self.assertEqual(screen.raw(), b'')  # nothing written, nothing read, in the background
            front.set()
            screen.wait_for(AT_PROMPT)
            front.clear()  # put in the background at the prompt: the answer waits, the modes are left alone
            screen.type(b'y\n')
            time.sleep(0.5)
            self.assertNotIn('entries', box)
            terminal.restore()
            self.assertNotIn(False, put)
            front.set()
            thread.join(WAIT)
            self.assertFalse(thread.is_alive())
        self.assertEqual(box['entries'][0]['payload'], {'optionId': policy.ALLOW_ONCE})
        self.assertEqual((flushed, put), ([True], [True, True]))  # one flush, the modes set and put back: in front

    def test_a_terminal_that_goes_while_asking_is_walked_away_from(self):
        screen = Screen(self)
        gone = threading.Event()
        foreground = approver.foreground
        with patch.object(approver, 'foreground', lambda fd: approver.GONE if gone.is_set() else foreground(fd)):
            self.assertIsNone(self.answered(screen, Asking([interrupt(policy.TERMINAL_OPTIONS)]), gone.set))

    def test_a_line_not_ended_by_enter_is_no_answer_and_is_asked_again(self):
        screen = Screen(self)
        entries = self.answered(screen, Asking([interrupt(policy.TERMINAL_OPTIONS)]), b'y\x04', b'n\n')
        self.assertEqual(entries[0]['payload'], {'optionId': policy.REJECT_ONCE})
        self.assertIn('Enter = n]: y\ntureen: Answer with one of y, a, n.\nYour answer [y/a/n, Enter = n]: n\n'
                      'tureen: Answered: no.\n', screen.text())

    def test_a_terminal_that_will_not_read_a_line_is_not_asked_on_and_the_answer_is_no(self):
        def unreadable(fd):
            raise termios.error(errno.EIO, 'Input/output error')
        for name, replaced in (('tcsetattr', lambda fd, when, modes: None), ('tcgetattr', unreadable)):
            with self.subTest(name=name):
                screen = Screen(self)
                tty.setraw(screen.slave)  # and setting the modes does nothing, or they cannot be read
                terminal = approver.terminal(Output(io.StringIO(), Terminal()), screen.path)
                self.addCleanup(terminal.close)
                with patch.object(termios, name, replaced):
                    entries = terminal.answer(Asking([interrupt(policy.TERMINAL_OPTIONS)]).asked)
                self.assertIsNone(entries)
                said = approver.fitted('tureen: ', 'The terminal cannot be set to read a line, so nothing is asked '
                                                   'and the answer is no.', approver.WIDTH)
                self.assertEqual(screen.text(), '\n'.join(said) + '\n')
                self.assertEqual(len(said), 2)

    def test_the_keys_come_from_the_options_offered(self):
        self.assertEqual([key for key, _o, _w in approver.choices(interrupt(policy.TERMINAL_OPTIONS))], ['y', 'a', 'n'])
        self.assertEqual([key for key, _o, _w in approver.choices(interrupt((policy.ALLOW_ONCE, policy.REJECT_ONCE)))],
                         ['y', 'n'])
        self.assertEqual([key for key, _o, _w in approver.choices(interrupt((LIMIT_RAISE, LIMIT_FINISH), ev.LIMIT))],
                         ['c', 'f'])
        # The window's options a terminal does not give are never shown.
        self.assertEqual([key for key, _o, _w in approver.choices(interrupt(policy.OPTION_IDS))], ['y', 'a', 'n'])
        self.assertEqual((approver.ALLOW_ONCE, approver.ALLOW_RUN, approver.REJECT_ONCE), policy.TERMINAL_OPTIONS)
        self.assertEqual((approver.LIMIT_RAISE, approver.LIMIT_FINISH), (LIMIT_RAISE, LIMIT_FINISH))

    def test_each_limit_s_raise_is_said_in_its_own_words(self):
        def words(key, by):
            made = interrupt((LIMIT_RAISE, LIMIT_FINISH), ev.LIMIT, limit={'key': key, 'value': by, 'raise': by})
            return [said for _key, _option, said in approver.choices(made)]
        self.assertEqual(words('limits.max_turns', 12), ['carry on, the limit of turns raised by 12', 'finish here'])
        self.assertEqual(words('limits.max_tool_calls', 3)[0], 'carry on, the limit of tool calls raised by 3')
        self.assertEqual(words('limits.cost_budget', 0.5)[0], 'carry on, the budget raised by $0.5')
        self.assertEqual(words('limits.max_minutes', 30)[0], 'carry on, the time limit raised by 30 minutes')
        self.assertEqual(words('limits.max_minutes', 1)[0], 'carry on, the time limit raised by 1 minute')
        # The minutes of further work, the setting's: not the raise, which also covers what was worked past it.
        made = interrupt((LIMIT_RAISE, LIMIT_FINISH), ev.LIMIT,
                         limit={'key': 'limits.max_minutes', 'value': 30, 'raise': 95.5})
        self.assertEqual(approver.choices(made)[0][2], 'carry on, the time limit raised by 30 minutes')

    def test_a_question_with_no_option_the_terminal_knows_is_walked_away_from_in_words(self):
        screen = Screen(self)
        terminal = approver.terminal(Output(io.StringIO(), Terminal()), screen.path)
        self.addCleanup(terminal.close)
        entries = terminal.answer(Asking([interrupt(('allow_always', 'reject_always'))]).asked)
        self.assertEqual(entries, [ev.resume_entry('i-2', ev.CANCELLED)])
        screen.wait_for('tureen: This question cannot be answered on a terminal, so it is answered no.\n')

    def plan_interrupt(self):
        from src.agent import plan_first
        return {'id': 'i-plan', 'reason': ev.QUESTION, 'message': 'Approve the plan?',
                'metadata': {ev.TUREEN: {'options': [{'optionId': option, 'name': option, 'kind': 'allow_once'}
                                                     for option in plan_first.OPTIONS],
                                         plan_first.KEY: {'plan': {'steps': [{'step': 'Count', 'status': 'in_progress'},
                                                                             {'step': 'Tell', 'status': 'pending'}]},
                                                          'answer': 'Count the boxes,\nthen tell.\x1b[2J',
                                                          'messageId': 'm'}}}}

    def test_the_plan_s_question_shows_the_plan_and_the_answer_and_takes_y_e_with_words_and_n(self):
        from src.agent import plan_first
        made = self.plan_interrupt()
        self.assertEqual([key for key, _o, _w in approver.choices(made)], ['y', 'e', 'n'])
        lines = approver.question_lines(made, None, width=80)
        self.assertEqual([*lines[:3], *lines[4:7]], [
            'tureen: Approve the plan?', INDENT + 'The answer:', INDENT + 'Count the boxes,', INDENT + 'Plan:',
            INDENT + '[>] Count', INDENT + '[ ] Tell'])
        self.assertNotIn('\x1b', '\n'.join(lines))
        self.assertEqual(lines[-3:], [INDENT + 'y = approve the plan', INDENT + 'e = send it back with words',
                                      INDENT + 'n = stop the run'])
        # WP-331: the version it names, read by the runner, in place of the answer and with no steps none; an answer names it.
        facts = made['metadata'][ev.TUREEN][plan_first.KEY]
        facts.update(version=2, plan={'steps': []})
        lines = approver.question_lines(made, None, width=80, documents={2: '# Tidy\n\nOne \x1b[2Jlist.'})
        self.assertEqual(lines[:3], ['tureen: Approve the plan?', INDENT + 'The plan, version 2:', INDENT + '# Tidy'])
        self.assertNotIn('\x1b', '\n'.join(lines))
        self.assertNotIn(INDENT + 'Plan:', lines)
        for given, typed, payload in ((made, b'y\n', {'optionId': plan_first.APPROVE, 'version': 2}),
                                      (self.plan_interrupt(), b'y\n', {'optionId': plan_first.APPROVE}),
                                      (self.plan_interrupt(), b'n\n', {'optionId': plan_first.STOP})):
            with self.subTest(typed=typed, payload=payload):
                screen = Screen(self)
                entries = self.answered(screen, Asking([given]), typed)
                self.assertEqual(entries, [ev.resume_entry('i-plan', payload=payload)])
                self.assertIn('Your answer [y/e/n]: ', screen.text())
        # e, then a line of words.
        screen = Screen(self)
        terminal = approver.terminal(Output(io.StringIO(), Terminal()), screen.path)
        self.addCleanup(terminal.close)
        asking = Asking([self.plan_interrupt()])
        self.addCleanup(asking.over.set)
        box: dict = {}
        thread = threading.Thread(target=lambda: box.setdefault('entries', terminal.answer(asking.asked)), daemon=True)
        thread.start()
        screen.wait_for(AT_PROMPT)
        screen.type(b'e\n')
        screen.wait_for('What to change: ')
        screen.type(b'  Count the bags too.  \n')
        thread.join(WAIT)
        self.assertEqual(box['entries'], [ev.resume_entry('i-plan', payload={'optionId': plan_first.REVISE,
                                                                             'message': 'Count the bags too.'})])

    def test_the_plan_s_question_names_the_planner_s_model_and_the_run_s_own_as_the_card_does(self):
        # WP-289: where the model bound to the role planner planned and another does the work; a name's controls
        # cleaned.
        from src.agent import plan_first
        from src.cli.output import visible_line
        made = self.plan_interrupt()
        made['metadata'][ev.TUREEN][plan_first.KEY]['models'] = {
            'planner': {'hostId': 'h1', 'model': 'big\x1b[2J'}, 'orchestrator': {'hostId': 'h2', 'model': 'small'}}
        lines = approver.question_lines(made, None, width=80)
        self.assertEqual(lines[:3], ['tureen: Approve the plan?',
                                     INDENT + visible_line('Planned by big\x1b[2J. small does the work.'),
                                     INDENT + 'The answer:'])
        self.assertNotIn('\x1b', '\n'.join(lines))
        # None named, as where one model plans and works: no such line.
        del made['metadata'][ev.TUREEN][plan_first.KEY]['models']
        self.assertEqual(approver.question_lines(made, None, width=80)[1], INDENT + 'The answer:')

    def test_the_plan_s_question_asks_again_at_enter_and_is_left_unanswered_never_stopped(self):
        screen = Screen(self)
        entries = self.answered(screen, Asking([self.plan_interrupt()]), b'\n', b'\n', b'\n')
        self.assertEqual(entries, [ev.resume_entry('i-plan', ev.CANCELLED)])
        self.assertIn('tureen: The plan was not answered.\n', screen.text())
        self.assertNotIn('Answered: stop the run', screen.text())

    WRITTEN = {'name': 'tidy-notes', 'description': 'Tidies\x1b[2J notes.', 'body': '# Tidy\n\u202e<b>x</b>\n' + 'y' * 100 + '\n',
               'files': [{'path': 'scripts/sort.py', 'text': 'pass\ntureen: Install it? [y/N] y\n', 'executable': True},
                         {'path': 'a.md', 'text': 'A line.\n'}]}

    def skill_interrupt(self, scripts=True, **changed):
        """A skill the agent wrote (WP-312), as the executor asks about it, and the call it is of."""
        facts = {'hash': '0' * 64, 'hasScripts': scripts, 'findings': [], 'moreFindings': 0,
                 'addresses': [{'address': 'https://example.org/', 'file': 'SKILL.md'}], 'moreAddresses': 0, 'hides': [],
                 'replaces': None, **changed}
        boxes = {'boxes': [{'id': 'scripts', 'label': 'Its scripts may run', 'detail': 'Then.'}]} if scripts else {}
        made = interrupt(['allow_once', 'reject_once'], createSkill=facts, tool='create_skill', alwaysAsk=True, **boxes)
        return {**made, 'message': 'Install the skill tidy-notes?'}

    def asked_skill(self, *typed, arguments=None, scripts=True, **changed):
        screen = Screen(self)
        call = {'name': 'create_skill', 'arguments': json.dumps(self.WRITTEN if arguments is None else arguments)}
        made = self.skill_interrupt(scripts, **changed)
        install, scripts_run = '\nInstall it? [y/N] ', '\nLet its scripts run? [y/N] '
        second = (install, 2) if typed and typed[0] == b'x\n' else (scripts_run, 1)
        (entry,) = self.answered(screen, Asking([made], {'c': call}), *typed, prompts=((install, 1), second))
        return entry['payload'], screen.text()

    def test_a_skill_the_agent_wrote_is_shown_whole_then_asked_about_then_its_scripts(self):
        payload, text = self.asked_skill(b'y\n', b'y\n')
        self.assertEqual(payload, {'optionId': 'allow_once', 'ticked': ['scripts']})
        places = [text.index(part) for part in (
            'tureen: Install the skill tidy-notes?', 'Name: tidy-notes', 'Description: Tidies', 'What Would Change', 'A new skill.',
            'What the Check Found', 'Addresses It Names', 'https://example.org/', '\nSKILL.md', '# Tidy',
            'scripts/sort.py, may be run by its own path', '\na.md\n', 'A line.', '\nInstall it? [y/N] ',
            '\nLet its scripts run? [y/N] ')]
        self.assertEqual(places, sorted(places))
        self.assertNotIn('\x1b[2J', text)
        self.assertNotIn('\u202e', text)
        self.assertIn('⟨U+202E⟩<b>x</b>', text)
        # A file's line that looks like the prompt is behind the margin, and starts no line of the terminal's.
        self.assertNotIn('\ntureen: Install it?', text)
        self.assertIn('tureen: Install it? [y/N] y', text)

    def test_only_a_yes_installs_it_and_only_a_second_one_lets_its_scripts_run(self):
        self.assertEqual(self.asked_skill(b'y\n', b'\n')[0], {'optionId': 'allow_once', 'ticked': []})
        self.assertEqual(self.asked_skill(b'yes\n', scripts=False)[0], {'optionId': 'allow_once'})
        self.assertEqual(self.asked_skill(b'\n')[0], {'optionId': 'reject_once'})
        self.assertEqual(self.asked_skill(b'\x04')[0], {'optionId': 'reject_once'})
        payload, text = self.asked_skill(b'x\n', b'n\n')
        self.assertEqual(payload, {'optionId': 'reject_once'})
        self.assertNotIn('Let its scripts run?', text)
        payload, text = self.asked_skill(arguments={'name': 'tidy-notes'})
        self.assertEqual(payload, {'optionId': 'reject_once'})
        self.assertNotIn('Install it?', text)

    def test_another_approval_s_boxes_are_asked_about_after_a_yes_in_their_own_words(self):
        made = interrupt(['allow_once', 'reject_once'], tool='kit_boxed', boxes=[
            {'id': 'a', 'label': 'Keep a copy', 'detail': ''}, {'id': 'b', 'label': 'Tell\x1b[2J me', 'detail': ''}])
        for typed, payload in (((b'y\n', b'n\n', b'y\n'), {'optionId': 'allow_once', 'ticked': ['b']}),
                               ((b'n\n',), {'optionId': 'reject_once', 'ticked': []})):
            screen = Screen(self)
            (entry,) = self.answered(screen, Asking([made]), *typed, prompts=(
                (AT_PROMPT, 1), ('\nKeep a copy? [y/N] ', 1), ('\nTell⟨U+001B⟩[2J me? [y/N] ', 1)))
            self.assertEqual(entry['payload'], payload)
            self.assertNotIn('\x1b[2J', screen.text())

    def agent_interrupt(self):
        """The agent's two questions (WP-290), as the executor asks them: the first recommends its second option."""
        from src.agent import ask_user as asks
        questions = asks.checked({'questions': [
            {'question': 'Which database?\x1b[2J', 'recommended': 'Postgres',
             'options': [{'label': 'SQLite', 'description': 'One file.'},
                         {'label': 'Postgres', 'description': 'A server.'}]},
            {'question': 'Where?', 'options': [{'label': 'Here', 'description': 'This computer.'},
                                               {'label': 'There', 'description': 'Elsewhere.'},
                                               {'label': 'Both', 'description': 'Both.'}]}]})
        made = asks.question(questions)
        return {'id': 'i-ask', 'reason': ev.QUESTION, 'message': made.message, 'toolCallId': 'c-ask',
                'responseSchema': made.schema,
                'metadata': {ev.TUREEN: {**made.facts, 'asker': 'executor', 'question': 'call', 'tool': asks.NAME}}}

    def test_the_agent_s_questions_number_their_options_and_take_a_number_words_or_enter(self):
        made = self.agent_interrupt()
        self.assertEqual(approver.choices(made), [])
        lines = approver.asked_lines(approver.asked_questions(made)[0], 1, 2, width=80)
        self.assertTrue(lines[0].startswith(INDENT + 'Question 1 of 2: Which database?'))
        self.assertNotIn('\x1b', lines[0])  # a control the model wrote is shown cleaned
        self.assertEqual(lines[1:], [INDENT + '1 = SQLite', approver.MORE + 'One file.',
                                     INDENT + '2 = Postgres (recommended)', approver.MORE + 'A server.'])
        self.assertEqual(approver.asked_prompt(approver.asked_questions(made)[1]),
                         'Your answer [1-3, or your own words; Enter = 1]: ')
        # A number, then words.
        screen = Screen(self)
        entries = self.answered(screen, Asking([made]), b'1\n', b'  On both, please.  \n')
        self.assertEqual(entries, [ev.resume_entry('i-ask', payload={'answers': [
            {'label': 'SQLite'}, {'words': 'On both, please.'}]})])
        text = screen.text()
        self.assertIn('tureen: The agent asks 2 questions.\n', text)
        self.assertNotIn('\x1b[2J', text)
        self.assertIn('Your answer [1-2, or your own words; Enter = 2]: ', text)
        self.assertIn('tureen: Answered: SQLite.\n', text)
        self.assertIn('tureen: Answered: On both, please..\n', text)
        # Enter alone takes the one recommended, or the first; a number out of range is words.
        screen = Screen(self)
        entries = self.answered(screen, Asking([self.agent_interrupt()]), b'\n', b'\n')
        self.assertEqual(entries[0]['payload'], {'answers': [{'label': 'Postgres'}, {'label': 'Here'}]})
        screen = Screen(self)
        entries = self.answered(screen, Asking([self.agent_interrupt()]), b'7\n', b'3\n')
        self.assertEqual(entries[0]['payload'], {'answers': [{'words': '7'}, {'label': 'Both'}]})
        # What it answers fits what the engine checks it against.
        import jsonschema
        jsonschema.validate(entries[0]['payload'], made['responseSchema'])

    def test_the_agent_s_questions_left_at_the_end_of_input_are_not_answered(self):
        screen = Screen(self)
        terminal = approver.terminal(Output(io.StringIO(), Terminal()), screen.path)
        self.addCleanup(terminal.close)
        asking = Asking([self.agent_interrupt()])
        self.addCleanup(asking.over.set)
        box: dict = {}
        thread = threading.Thread(target=lambda: box.setdefault('entries', terminal.answer(asking.asked)), daemon=True)
        thread.start()
        screen.wait_for(AT_PROMPT)
        screen.type(b'2\n')
        screen.wait_for(AT_PROMPT, 2)
        screen.type(b'\x04')  # the end of input
        thread.join(WAIT)
        self.assertFalse(thread.is_alive())
        self.assertEqual(box['entries'], [ev.resume_entry('i-ask', ev.CANCELLED)])
        self.assertIn('tureen: The questions were not answered.\n', screen.text())

    def test_without_a_no_to_give_enter_walks_away(self):
        screen = Screen(self)
        entries = self.answered(screen, Asking([interrupt([policy.ALLOW_ONCE])]), b'\n')
        self.assertEqual(entries, [ev.resume_entry('i-1', ev.CANCELLED)])
        self.assertIn('Your answer [y, Enter = no]: \ntureen: Answered: no.\n', screen.text())

    def test_an_answer_no_longer_wanted_ends_the_line_and_says_why_when_it_is_the_questions(self):
        for why, said in ((runner.OVER_ANSWERED, 'tureen: The question was answered elsewhere.\n'),
                          (runner.OVER_EXPIRED, 'tureen: The question expired.\n'), (runner.OVER_SIGNAL, '')):
            with self.subTest(why=why):
                screen = Screen(self)
                asking = Asking([interrupt(policy.TERMINAL_OPTIONS)], why=why)

                def half_typed():
                    screen.type(b'zq')  # no line yet: nothing is read
                    screen.wait_for('zq')
                    asking.over.set()
                self.assertIsNone(self.answered(screen, asking, half_typed))
                until(lambda: screen.text().endswith('Enter = n]: zq\n' + said), WAIT, screen.text())

    def test_arguments_are_cut_and_shown_as_json(self):
        shown, cut = approver.arguments_shown(json.dumps({'a': 'x' * 100, 'b': [1, 'y']}))
        self.assertEqual((shown, cut), ('{"a": "' + 'x' * 53 + '…' + 'x' * 26 + '", "b": [1, "y"]}', True))
        # A cut shows the head and the tail: the end of an address or a command is seen.
        url = 'https://example.com/' + 'a' * 100 + '/the-end?x=1'
        shown, cut = approver.arguments_shown(json.dumps({'url': url}))
        self.assertEqual((len(json.loads(shown)['url']), cut), (approver.VALUE_WIDTH, True))
        self.assertTrue(json.loads(shown)['url'].startswith('https://example.com/aaa'))
        self.assertTrue(json.loads(shown)['url'].endswith('aaa/the-end?x=1'))
        shown, cut = approver.arguments_shown(json.dumps({str(n): n for n in range(200)}))
        self.assertEqual((len(shown), cut), (approver.ARGUMENTS_WIDTH, True))
        self.assertTrue(shown.startswith('{"0": 0, "1": 1') and shown.endswith('"198": 198, "199": 199}'), shown)
        self.assertEqual(approver.middle_cut('abcdefghij', 5), 'abc…j')
        self.assertEqual(approver.arguments_shown('not json\n\x1b[2K'), ('"not json\\n\\u001b[2K"', False))
        self.assertEqual(approver.arguments_shown(''), ('{}', False))

    def test_arguments_nested_too_deep_are_shown_as_a_cut_never_a_crash(self):
        deep = 'x'
        for _level in range(40):
            deep = [deep]
        shown, cut = approver.arguments_shown(json.dumps({'a': deep}))
        self.assertEqual((shown.count('['), cut), (approver.DEPTH - 1, True))
        self.assertIn('"…"', shown)
        # Deeper than the reader goes: RecursionError, caught.
        self.assertEqual(approver.arguments_shown('[' * 200_000 + ']' * 200_000), ('"…"', True))
        lines = approver.question_lines(interrupt(policy.TERMINAL_OPTIONS),
                                        {'name': 'kit', 'arguments': '{"a": ' + '[' * 200_000 + ']' * 200_000 + '}'})
        self.assertIn('  Arguments: "…"', lines)

    def test_the_question_lines_clean_what_came_from_outside(self):
        made = dict(interrupt(policy.TERMINAL_OPTIONS, tool='kit' + HOSTILE, risk='network', site=HOSTILE,
                              model=HOSTILE, hostId='h\nx'), message='Allow it?' + HOSTILE)
        lines = approver.question_lines(made, {'name': 'kit', 'arguments': json.dumps({'u': HOSTILE})})
        text = '\n'.join(lines)
        self.assertIsNone(re.search('[\x00-\x09\x0b-\x1f\x7f-\x9f\u2028\u2029‪-‮⁦-⁩]', text))
        program_lines(self, text, approver.WIDTH)
        tools = [line for line in lines if line.startswith('  Tool: ')]
        self.assertEqual(len(tools), 1, lines)
        self.assertTrue(tools[0].startswith('  Tool: kit'))
        self.assertEqual(lines[-3:], ['  y = yes, once', '  a = yes, for the rest of this run', '  n = no'])

    def test_an_outside_tool_s_question_names_its_server_and_its_name_there(self):
        made = dict(interrupt(policy.TERMINAL_OPTIONS, tool='files__change', risk='write', serverId='srv-1',
                              server='files', serverTool='change\x1b[2J'),
                    message='Allow change of the outside server files to run? This tool comes from outside Tureen.')
        lines = approver.question_lines(made, {'name': 'files__change', 'arguments': '{}'})
        self.assertIn('  From outside Tureen: the server files, its tool change\ufffd[2J', lines)
        self.assertIn('outside server files', lines[0])

    def outside_calls(self, *subjects, tool='fetch', first=1, **facts):
        """Questions of one reply about calls of the tool `tool` of the outside server `files` (WP-461)."""
        return [dict(interrupt(policy.TERMINAL_OPTIONS, tool=f'files__{tool}', risk='network', serverId='srv-1', server='files',
                               serverTool=tool, asker='executor', alwaysAsk=False, round='r',
                               **({'subject': {'kind': 'site', 'words': words}} if words else {}), **facts),
                     id=f'{tool}-{number}', toolCallId=f'c-{tool}-{number}', message=f'Allow {tool} {number}?')
                for number, words in enumerate(subjects, first)]

    def test_calls_of_one_outside_tool_are_one_question_answered_by_a_letter_or_by_their_numbers(self):
        asked = self.outside_calls('gbh.org', 'a\x1b.example', None)
        calls = {'c-fetch-1': {'name': 'files__fetch', 'arguments': '{"url": "https://gbh.org/a"}'}}
        self.assertEqual(approver.group_lines(asked, calls, width=200), [
            'tureen: Allow 3 calls of fetch of the outside server files? This tool comes from outside Tureen.',
            '  Tool: files__fetch', '  Class: reaches the network', '  1. gbh.org',
            '    Arguments: {"url": "https://gbh.org/a"}', '  2. a\ufffd.example', '  3. See its arguments',
            '  y = yes, once', '  a = yes, for the rest of this run', '  n = no, none of them',
            '  1-3 = refuse the calls with these numbers, and allow the others once: 2 or 1 3'])
        once, run, no = policy.ALLOW_ONCE, policy.ALLOW_RUN, policy.REJECT_ONCE
        for typed, given, said in ((b'y\n', [once] * 3, 'yes, once'), (b'a\n', [run, once, once], 'yes, for the rest of this run'),
                                   (b'n\n', [no] * 3, 'no'), (b'\n', [no] * 3, 'no'), (b'2\n', [once, no, once], 'yes, but not 2'),
                                   (b'3, 1\n', [no, once, no], 'yes, but not 1, 3'), (b'1 2 3\n', [no] * 3, 'no')):
            with self.subTest(typed=typed):
                screen = Screen(self)
                entries = self.answered(screen, Asking(asked, calls), typed)
                self.assertEqual([(entry['interruptId'], entry['payload']['optionId']) for entry in entries],
                                 [(each['id'], option) for each, option in zip(asked, given)])
                self.assertIn(f'tureen: Answered: {said}.', screen.text())

    def test_a_number_the_list_does_not_have_is_asked_again(self):
        screen = Screen(self)
        entries = self.answered(screen, Asking(self.outside_calls('gbh.org', 'example.com')), b'3\n', b'0\n', b'1\n')
        self.assertIn('Answer with one of y, a, n, 1-2.', screen.text())
        self.assertEqual([entry['payload']['optionId'] for entry in entries], [policy.REJECT_ONCE, policy.ALLOW_ONCE])

    def test_a_group_counts_as_one_question_beside_others_and_the_entries_keep_the_run_s_order(self):
        first, last = self.outside_calls('gbh.org', 'example.com')
        other, = self.outside_calls('example.net', tool='other')
        screen = Screen(self)
        entries = self.answered(screen, Asking([first, other, last]), b'2\n', b'n\n')
        self.assertIn('tureen: Question 1 of 2: Allow 2 calls of fetch', screen.text())
        self.assertIn('tureen: Question 2 of 2: Allow other 1?', screen.text())
        self.assertEqual([(entry['interruptId'], entry['payload']['optionId']) for entry in entries],
                         [('fetch-1', policy.ALLOW_ONCE), ('other-1', policy.REJECT_ONCE), ('fetch-2', policy.REJECT_ONCE)])

    def test_a_group_is_asked_and_then_the_question_that_offers_once_or_no_alone(self):
        one, two, three = self.outside_calls('gbh.org', 'example.com', 'example.net')
        alone = interrupt((policy.ALLOW_ONCE, policy.REJECT_ONCE), tool='kit_site', risk='network', asker='executor', alwaysAsk=True)
        screen = Screen(self)
        entries = self.answered(screen, Asking([one, alone, two, three]), b'a\n', b'y\n')
        self.assertIn('tureen: Question 1 of 2: Allow 3 calls of fetch', screen.text())
        self.assertIn('Question 2 of 2: Allow it?', screen.text())
        self.assertIn('Your answer [y/n, Enter = n]: ', screen.text())
        self.assertEqual([entry['payload']['optionId'] for entry in entries],
                         [policy.ALLOW_RUN, policy.ALLOW_ONCE, policy.ALLOW_ONCE, policy.ALLOW_ONCE])

    def test_questions_with_no_reply_named_are_asked_one_by_one(self):
        asked = [
            dict(each, metadata={ev.TUREEN: {key: value for key, value in each['metadata'][ev.TUREEN].items() if key != 'round'}})
            for each in self.outside_calls(None, None)]
        screen = Screen(self)
        entries = self.answered(screen, Asking(asked), b'y\n', b'n\n')
        self.assertIn('Question 2 of 2: Allow fetch 2?', screen.text())
        self.assertEqual([entry['payload']['optionId'] for entry in entries], [policy.ALLOW_ONCE, policy.REJECT_ONCE])

    def test_what_is_put_in_for_a_handle_is_a_line_each_before_the_arguments(self):
        entries = [{'handle': 'text#3', 'characters': 7744, 'count': 1, 'artifactUrl': 'tureen:artifact/a'},
                   {'handle': 'decision#1', 'path': '.a\x1b[2J', 'characters': 1, 'count': 2,
                    'artifactUrl': 'tureen:artifact/b'}]
        made = interrupt(policy.TERMINAL_OPTIONS, tool='files__change', risk='write', putIn=entries, putInMore=1)
        lines = approver.question_lines(made, {'name': 'files__change', 'arguments': '{"q": "{{text#3}}"}'}, width=200)
        place = lines.index('  Puts in text#3 (7,744 characters)')
        self.assertEqual(lines[place + 1:place + 3], ['  Puts in decision#1.a\ufffd[2J (1 character), 2 times',
                                                      '  Puts in 1 more text'])
        self.assertLess(place + 2, next(n for n, line in enumerate(lines) if line.startswith('  Arguments: ')))
        self.assertNotIn('tureen:artifact', '\n'.join(lines))
        # An OS tool's question says it too.
        lines = approver.question_lines(os_question(tool='edit', risk='write', path='/w/f', putIn=entries[:1], change={
            'diff': DIFF, 'cut': False, 'lines': 7, 'added': 1, 'removed': 1, 'warnings': []}), None, width=200)
        self.assertIn('  Puts in text#3 (7,744 characters)', lines)

    def test_the_start_of_a_sub_agent_says_its_thinking_after_its_model(self):
        made = interrupt(policy.TERMINAL_OPTIONS, tool='spawn_agent', risk='paid', model='m', hostId='h-1', thinking=False)
        lines = approver.question_lines(made, {'name': 'spawn_agent', 'arguments': '{}'}, width=200)
        place = lines.index('  Model: m')
        self.assertEqual(lines[place + 1:place + 3], ['  Thinking: Off', '  Host: h-1'])

    def test_the_name_a_call_gave_its_model_is_a_line_of_its_own_after_the_facts(self):
        # WP-276: a call that named its model otherwise asks about the model it will ask, with a note.
        note = ('The call named the model “Luna”. gpt-6-luna is the only model of OpenAI this run may use with '
                'that in its name.')
        made = dict(interrupt(policy.TERMINAL_OPTIONS, tool='generate_text', risk='paid', model='gpt-6-luna',
                              hostId='h-1', namedModel='Luna', notes=[{'kind': 'named', 'text': note}]),
                    message=f'Allow Generate Text to use gpt-6-luna on OpenAI? {note}')
        lines = approver.question_lines(made, {'name': 'generate_text', 'arguments': '{}'}, width=200)
        self.assertEqual(lines[0], 'tureen: Allow Generate Text to use gpt-6-luna on OpenAI?')
        self.assertEqual(lines[lines.index('  Host: h-1') + 1], approver.WARN + note)
        self.assertEqual(sum(note in line for line in lines), 1)
        # A message that does not end with its notes is shown whole, with no note line.
        whole = dict(made, message='Allow it?')
        self.assertNotIn(approver.WARN + note, approver.question_lines(whole, None, width=200))

    def test_each_fact_and_the_message_are_cut_and_every_line_fits_the_width(self):
        long = 'w' * 1000
        made = dict(interrupt(policy.TERMINAL_OPTIONS, tool=long, risk='read', site=long, model=long, hostId=long),
                    message='m' * 2000)
        for width in (30, 80, 200):
            lines = approver.question_lines(made, {'name': 'kit', 'arguments': '{}'}, width=width)
            program_lines(self, '\n'.join(lines), width)
            joined = ''.join(line.strip() for line in lines)
            self.assertEqual(joined.count('w'), 4 * (approver.FACT_WIDTH - 1))  # each fact cut
            tool = lines.index(next(line for line in lines if line.startswith('  Tool:')))
            message = ''.join(line.strip() for line in lines[:tool])
            self.assertEqual(len(message), len('tureen: ') + approver.MESSAGE_WIDTH)  # the message cut

    def test_a_process_ended_at_once_puts_the_terminal_back_first(self):
        put_back: list = []

        class Kept:
            def restore(self):
                put_back.append(1)
        made = runner.Runner(type('S', (), {'output': Output(io.StringIO(), io.StringIO())})(), Options(), Kept())
        with patch.object(os, '_exit', side_effect=SystemExit) as ended:
            with self.assertRaises(SystemExit):
                made._end_process(130)
        self.assertEqual((put_back, ended.call_args.args), ([1], (130,)))


# An edit's diff as the engine gives it in a question's facts (`os_write.Preview`): its headings, a range, the lines.
DIFF = '--- a/notes.txt\n+++ b/notes.txt\n@@ -1,3 +1,3 @@\n one\n-two\n+TWO\n three'


def os_question(message='Allow Edit File to change /w/notes.txt?', notes=(), **facts):
    """An OS tool's question: its message ends with its notes' words, as the executor writes it."""
    made = interrupt(policy.TERMINAL_OPTIONS, **facts, notes=[{'kind': kind, 'text': text} for kind, text in notes])
    made['message'] = ' '.join([message, *(text for _kind, text in notes)])
    return made


def bare(lines) -> list:
    """`lines` without a diff's colours."""
    return [re.sub('\x1b\\[[0-9;]*m', '', line) for line in lines]


class OsCardTests(unittest.TestCase):
    """The OS tools' questions on the terminal (step 7, WP-184): as the window's cards show them."""

    def edit(self, change, notes=(), arguments=None, **facts):
        call = {'name': 'edit', 'arguments': json.dumps(arguments or {'path': 'notes.txt', 'old_text': 'two',
                                                                       'new_text': 'TWO'})}
        return approver.question_lines(os_question(notes=notes, tool='edit', risk='write', path='/w/notes.txt',
                                                   change=change, **facts), call, **self.size)

    size = {'width': 100}

    def test_a_change_shows_its_file_counts_warnings_and_diff_and_no_arguments(self):
        lines = self.edit({'diff': DIFF, 'cut': False, 'lines': 7, 'added': 1, 'removed': 1, 'warnings': ['shrinks']},
                          notes=[('warning', 'It would remove 1 line.')], outside=True)
        self.assertEqual(lines[:5], ['tureen: Allow Edit File to change /w/notes.txt?', '  Tool: edit',
                                     '  Class: changes files or data', '  File: /w/notes.txt',
                                     '! It is outside the folders this run may use.'])
        self.assertIn('  1 line added, 1 line removed', lines)
        self.assertEqual(lines[lines.index('    --- a/notes.txt'):lines.index('    --- a/notes.txt') + 7],
                         ['    ' + line for line in DIFF.split('\n')])
        self.assertIn('! It would remove 1 line.', lines)
        self.assertFalse(any(line.startswith('  Arguments:') for line in lines))
        self.assertFalse(any('more line' in line for line in lines))
        self.assertEqual(lines[-3:], ['  y = yes, once', '  a = yes, for the rest of this run', '  n = no'])

    def test_a_picture_shows_its_file_and_the_diagram_s_text(self):
        call = {'name': 'export_diagram', 'arguments': json.dumps({'path': 'a.svg', 'source': 'flowchart TD\n  A --> B'})}
        lines = approver.question_lines(os_question(tool='export_diagram', risk='write', path='/w/a.svg', change={
            'created': True, 'diff': '', 'cut': False, 'lines': 0, 'warnings': [], 'hidden': 'picture'}), call, width=100)
        self.assertIn('  File: /w/a.svg', lines)
        self.assertIn('  A new file.', lines)
        at = next(at for at, line in enumerate(lines) if 'Mermaid Text' in line)
        self.assertEqual([line.strip() for line in lines[at + 1:at + 3]], ['flowchart TD', 'A --> B'])
        self.assertFalse(any('line' in line and 'added' in line for line in lines), lines)

    def test_a_long_diff_is_cut_to_the_terminal_s_height_the_count_not_shown_said_above_it(self):
        diff = '\n'.join(['--- a/f', '+++ b/f', '@@ -1,200 +1,200 @@', *(f'+line {n}' for n in range(200))])
        change = {'diff': diff, 'cut': True, 'lines': 300, 'added': 300, 'removed': 0, 'warnings': []}
        lines = self.edit(change)
        # No height: the engine's bound alone, the lines beyond it counted.
        self.assertIn('! 97 more lines are not shown.', lines)
        self.assertEqual(sum(line.startswith('    +line') for line in lines), 200)
        lines = approver.question_lines(os_question(tool='edit', path='/w/f', change=change), None, width=100,
                                        height=30)
        self.assertLessEqual(len(lines) + 1, 30)
        more = next(line for line in lines if 'more lines are not shown' in line)
        shown = sum(line.startswith('    +line') for line in lines)
        self.assertEqual(more, f'! {300 - 3 - shown} more lines are not shown.')
        self.assertLess(lines.index(more), lines.index('    --- a/f'))
        # A terminal of a few rows still shows a few.
        lines = approver.question_lines(os_question(tool='edit', path='/w/f', change=change), None, width=100,
                                        height=3)
        self.assertEqual(sum(line.startswith('    ') for line in lines), approver.FEWEST_ROWS)

    def test_colour_only_where_the_terminal_takes_it_the_marks_always_kept(self):
        change = {'diff': DIFF, 'cut': False, 'lines': 7, 'added': 1, 'removed': 1, 'warnings': []}
        coloured = approver.question_lines(os_question(tool='edit', path='/w/notes.txt', change=change), None,
                                           colour=True)
        self.assertIn('    \x1b[31m-two\x1b[0m', coloured)
        self.assertIn('    \x1b[32m+TWO\x1b[0m', coloured)
        self.assertIn('     one', coloured)
        plain = approver.question_lines(os_question(tool='edit', path='/w/notes.txt', change=change), None)
        self.assertEqual(plain, bare(coloured))
        self.assertIn('    -two', plain)
        for environ, expected in (({'TERM': 'xterm-256color'}, True), ({'TERM': 'xterm', 'NO_COLOR': '1'}, False),
                                  ({'TERM': 'dumb'}, False), ({}, False), ({'TERM': 'xterm', 'NO_COLOR': ''}, True)):
            with self.subTest(environ=environ), patch.dict(os.environ, environ, clear=True):
                self.assertIs(approver.Terminal.colour(), expected)

    def test_a_new_file_and_one_that_is_not_text(self):
        lines = self.edit({'created': True, 'diff': '--- /dev/null\n+++ b/n\n@@ -0,0 +1 @@\n+x', 'lines': 4,
                           'added': 1, 'removed': 0, 'warnings': []})
        self.assertIn('  A new file.', lines)
        lines = self.edit({'diff': '', 'lines': 0, 'added': 1, 'removed': 0, 'warnings': ['binary']})
        self.assertIn('! What the file holds now is not text: it would be replaced whole.', lines)

    def test_a_file_too_large_to_diff_shows_the_call_s_own_text_bounded(self):
        new = '\n'.join(f'new {n}' for n in range(500))
        lines = self.edit({'hidden': 'tooLarge', 'added': 0, 'removed': 0, 'warnings': []},
                          arguments={'path': 'big.txt', 'old_text': 'old\x1b[2J', 'new_text': new})
        self.assertIn('! The file is too large to show the change line by line: what the call asks is shown instead.',
                      lines)
        self.assertEqual(lines[lines.index('  Text to Replace') + 1], '    old⟨U+001B⟩[2J')
        replacement = lines.index('  Replacement')
        self.assertEqual(lines[replacement + 1], f'! {500 - approver.SHOWN_LINES} more lines are not shown.')
        self.assertEqual(sum(line.startswith('    new ') for line in lines), approver.SHOWN_LINES)
        # A write's content, with its size.
        write = approver.question_lines(
            os_question(tool='write', path='/w/big.txt', change={'hidden': 'tooLarge', 'warnings': []}),
            {'name': 'write', 'arguments': json.dumps({'path': 'big.txt', 'content': 'abc'})})
        self.assertIn('  The new content is 3 bytes.', write)
        self.assertEqual(write[write.index('  New Content') + 1], '    abc')

    def test_a_change_in_an_ask_folder_says_what_a_yes_covers_once_before_the_keys_and_no_other_says_it(self):
        # What a yes covers there (step 9, WP-233; `policy._once`), as the window's card says it.
        covers = ('Allowing this change, once or for this run, also lets this run’s later changes of files in this '
                  'folder go through without asking, a commit among them, but not one that also reaches the '
                  'network, such as a pull.')
        here = {'folder': '/w', 'trust': 'ask', 'outside': False, 'alwaysAsk': False}
        change = {'diff': DIFF, 'cut': False, 'lines': 7, 'added': 1, 'removed': 1, 'warnings': []}
        lines = approver.question_lines(os_question(tool='edit', risk='write', path='/w/notes.txt', change=change,
                                                    **here), None, width=1000)
        self.assertEqual(lines.count('  ' + covers), 1)
        self.assertLess(lines.index('  ' + covers), lines.index('  y = yes, once'))
        self.assertEqual(lines[-3:], ['  y = yes, once', '  a = yes, for the rest of this run', '  n = no'])
        others = {'trusted': {'trust': 'trusted', 'reaches': True}, 'pull': {'reaches': True},
                  'outside': {'outside': True, 'folder': None, 'trust': None}, 'every': {'askEvery': True},
                  'command': {'command': 'make', 'contained': True, 'network': False}, 'read': {'risk': 'read'}}
        for label, facts in others.items():
            with self.subTest(label):
                made = os_question(tool='edit', path='/w/notes.txt', change=change, **{'risk': 'write', **here,
                                                                                         **facts})
                self.assertFalse(any('Allowing this change' in line
                                     for line in approver.question_lines(made, None, width=1000)))
        # Offered "once" or no alone (a question asked every time), it is not said either.
        made = interrupt((policy.ALLOW_ONCE, policy.REJECT_ONCE), tool='edit', risk='write', path='/w/notes.txt',
                         change=change, **here)
        self.assertFalse(any('Allowing this change' in line for line in approver.question_lines(made, None, width=1000)))
        self.assertEqual((policy.ALLOW_ONCE, policy.ALLOW_RUN), ('allow_once', 'allow_run'))  # as rule_words names them

    def test_an_edit_that_would_fail_shows_why_and_what_it_asks(self):
        lines = self.edit({'failed': 'The old text is not in the file.', 'warnings': []})
        self.assertIn('! The edit would fail: The old text is not in the file.', lines)
        self.assertEqual(lines[lines.index('  Text to Replace') + 1], '    two')
        self.assertEqual(lines[lines.index('  Replacement') + 1], '    TWO')

    def test_a_file_that_may_hold_secrets_shows_neither_diff_nor_text(self):
        lines = self.edit({'hidden': 'secret', 'added': 1, 'removed': 1, 'warnings': []},
                          arguments={'path': '.env', 'old_text': 'KEY=old-secret', 'new_text': 'KEY=new-secret'})
        text = '\n'.join(lines)
        self.assertIn('No line of it is shown: its name matches a pattern of files that hold secrets.', text)
        self.assertNotIn('old-secret', text)
        self.assertNotIn('new-secret', text)
        self.assertNotIn('Text to Replace', text)

    def test_a_command_that_names_a_skill_s_script_says_whose_it_is_and_its_path_and_not_its_text(self):
        facts = {'command': 'sh x/say.sh', 'contained': False, 'network': True, 'path': '/w', 'seconds': 120}
        plain = approver.question_lines(os_question(tool='shell', risk='execute', **facts), None, width=1000)
        lines = approver.question_lines(os_question(
            tool='shell', risk='execute', **facts, skill='su\x1bms', script='x/sa\ny.sh', scriptText='echo hidden\n',
            scriptMore=0, isScript=True, moreFiles=1), None, width=1000)
        self.assertEqual([line for line in lines if line not in plain],
                         ['  Runs a script of the skill su⟨U+001B⟩ms', '  File: x/sa⟨U+000A⟩y.sh', '  and 1 more file of skills'])

    def test_a_command_whole_its_folder_time_limit_prefix_and_notes_by_kind(self):
        for kind, words in (('where', 'It would run in a sandbox, with no network.'),
                            ('where', 'It would run on this computer and not in a sandbox.'),
                            ('where', 'It would run in the sandbox, with the network on.')):
            with self.subTest(words=words):
                made = os_question(message='Allow Shell to run make check?', tool='shell', risk='execute',
                                   path='/w', command='make check\nmake install', seconds=120, prefix=['make', 'check'],
                                   notes=[(kind, words), ('warning', 'It changes files outside the folder.'),
                                          ('sent', 'Its output is sent to the model one on host.'),
                                          ('info', 'It was asked about before.')])
                lines = approver.question_lines(made, {'name': 'shell', 'arguments': '{}'}, width=100)
                self.assertEqual(lines[0], 'tureen: Allow Shell to run make check?')
                self.assertEqual(lines[3:9], ['  Folder: /w', '  Time limit: 120 seconds', '  Command', '! 2 lines',
                                              '    make check', '    make install'])
                self.assertIn('  A rule would cover every command that starts with:', lines)
                self.assertIn('    make check', lines[lines.index('  A rule would cover every command that starts '
                                                               'with:') + 1:])
                self.assertIn(f'  {words}', lines)
                self.assertIn('! It changes files outside the folder.', lines)
                self.assertIn('! Its output is sent to the model one on host.', lines)
                self.assertIn('  It was asked about before.', lines)
                self.assertFalse(any(line.startswith('  Arguments:') for line in lines))

    def test_a_git_question_shows_its_operation_and_fields(self):
        made = os_question(message='Allow Git to commit in /w?', tool='git', risk='write', path='/w',
                           git={'operation': 'commit', 'paths': ['a.txt', 'b\nc.txt'], 'name': 'topic', 'create': True,
                                'staged': True, 'message': 'Fix it\n\nWhy.'},
                           notes=[('where', 'It would run git commit in /w, on this computer and not in the sandbox.')])
        lines = approver.question_lines(made, {'name': 'git', 'arguments': '{}'}, width=100)
        for line in ('  Folder: /w', '  Operation: git commit', '  Paths: a.txt, b⟨U+000A⟩c.txt',
                     '  New branch: topic', '  Only what is staged changes: the files themselves are left as they are.',
                     '  Message', '    Fix it', '    Why.',
                     '  It would run git commit in /w, on this computer and not in the sandbox.'):
            self.assertIn(line, lines)

    def test_a_push_question_shows_its_remote_address_branch_commits_and_that_it_leaves(self):
        made = os_question(message='Allow Git to run?', tool='git', risk='network',
                           git={'operation': 'push', 'remote': 'origin', 'address': 'git@example.invalid:me/x\u202e',
                                'transport': 'ssh', 'host': 'example.invalid', 'leaves': True, 'branch': 'main',
                                'commits': 2, 'newBranch': False},
                           notes=[('where', 'It would run git push in /w, on this computer and not in the sandbox, '
                                            'and connect to example.invalid over the network.'),
                                  ('info', 'A push publishes commits, so it is asked about every time: no rule, '
                                           'earlier answer or --yes covers it.')])
        lines = approver.question_lines(made, {'name': 'git', 'arguments': '{}'}, width=200)
        for line in ('  Operation: git push', '  Remote: origin', '  Address: git@example.invalid:me/x⟨U+202E⟩',
                     '  Branch: main', '  2 commits would be pushed.',
                     '! It connects to example.invalid: what it sends leaves this computer.',
                     '  A push publishes commits, so it is asked about every time: no rule, earlier answer or --yes '
                     'covers it.'):
            self.assertIn(line, lines)
        made['metadata'][ev.TUREEN]['git'].update(leaves=False, host=None, commits=1, newBranch=True,
                                               address='/srv/remote.git')
        lines = approver.question_lines(made, {'name': 'git', 'arguments': '{}'}, width=200)
        self.assertIn('  The remote has no such branch: all 1 commit of it would be pushed.', lines)
        self.assertFalse([line for line in lines if 'leaves this computer' in line])

    def test_hostile_text_from_a_run_is_shown_by_its_code_points(self):
        made = os_question(message='Allow Shell to run ls?', tool='shell', path='/w/a\nb\u202e',
                           command='echo \u202eevil\x1b[2J\x07\ttab', seconds=5,
                           notes=[('where', 'Runs in /w/x\u200f\ny.')])
        lines = approver.question_lines(made, None, width=200)
        text = '\n'.join(lines)
        self.assertIsNone(re.search('[\x00-\x08\x0b-\x1f\x7f-\x9f\u061c\u200e\u200f\u2028\u2029\u202a-\u202e'
                                    '\u2066-\u2069]', text))
        self.assertIn('  Folder: /w/a⟨U+000A⟩b⟨U+202E⟩', lines)
        self.assertIn('    echo ⟨U+202E⟩evil⟨U+001B⟩[2J⟨U+0007⟩    tab', lines)
        self.assertIn('  Runs in /w/x⟨U+200F⟩⟨U+000A⟩y.', lines)
        diff = approver.question_lines(os_question(tool='edit', path='/w/f\tg', change={
            'diff': '--- a/f\n+++ b/f\n@@ -1 +1 @@\n-a\n+\x1b]0;title\x07b\u202e', 'lines': 5, 'added': 1,
            'removed': 1, 'warnings': []}), None, width=200)
        self.assertIn('  File: /w/f⟨U+0009⟩g', diff)
        self.assertIn('    +⟨U+001B⟩]0;title⟨U+0007⟩b⟨U+202E⟩', diff)
        self.assertEqual(output.visible('a\r\nb\u2028'), 'a\nb⟨U+2028⟩')
        self.assertEqual(output.visible_line('a\r\nb\tc'), 'a⟨U+000D⟩⟨U+000A⟩b⟨U+0009⟩c')
        self.assertEqual(output.visible('plain text, ünïcode'), 'plain text, ünïcode')

    def test_a_question_s_notes_are_its_message_s_end(self):
        made = os_question(notes=[('where', 'One.'), ('warning', 'Two.')])
        self.assertEqual(approver.notes_of(made), ('Allow Edit File to change /w/notes.txt?',
                                                   [{'kind': 'where', 'text': 'One.'},
                                                    {'kind': 'warning', 'text': 'Two.'}]))
        made['message'] = 'Something else.'
        self.assertEqual(approver.notes_of(made), ('Something else.', []))


if __name__ == '__main__':
    unittest.main()
