"""A run from a command (`cli.runner`), through `tureen tools call`: each of a `tool` run's seven endings with its exit
status, what reaches standard output and standard error, `--json` line by line against AG-UI's schema and the stored
events, `--trace`, the forms of `--args`, `--yes`, a stop by signal, a standard output that closes, the daemon going
mid-run, the seam an approver plugs into, and the real launcher.

Most tests call `cli.main(argv)` in this process with its output caught, against `daemon_child.py --app --kit` (the
application's kinds with the kit's test tools) started by the command's own attach in the test's folders. The tests of
signals and of a closed standard output run the command as a child of the test, which signals it by its own process
id only. Every folder a daemon or a command finds by itself is the module's own, temporary; every process a test
starts is ended by its exact process id at a deadline."""
import errno
import io
import json
import logging
import os
import re
import select
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from engine_kind import until
from src.cli import main as cli
from src.cli import options as run_options
from src.cli import runner, statuses
from src.cli.output import Output, prepare
from src.cli.service import Failed, Service
from src.engine import attach as attaching
from src.engine import events as ev
from src.engine import names
from src.engine import records as rec
from src.engine.client import EngineClient, attached
from src.engine.errors import TaskGenerationMismatchError
from src.engine.ordering import StreamOrder
from src.engine.schema import validate_event
from test_daemon import cmdline, ours, signal_exactly

ROOT = Path(__file__).resolve().parents[1]
CHILD = ROOT / 'tests' / 'daemon_child.py'
VERSION = '0.0-test'
WAIT = 30.0
FOLDERS = ('XDG_RUNTIME_DIR', 'XDG_DATA_HOME', 'XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'HOME')
BASES: list = []
saved: dict = {}
READ_ARGS = '{"key": "a"}'
READ_TEXT = 'kit_read ran\n{"tool":"kit_read","arguments":{"key":"a"}}\n'
# A call the kit's `kit_site` marks always-ask: a private address.
PRIVATE = {'url': 'http://10.0.0.5/'}
RUN_ID = re.compile(r'^tureen: run ([0-9a-f-]+)$', re.MULTILINE)
# A command as a child of the test: `cli.main` with the options given as JSON, its status the process's.
# With `slow` in the options, the daemon is slow to stop the run: the cancel is sent that many seconds late; with
# `refuse`, every cancel is refused; with `slow_start`, the follower's start (which hands over the stored log) begins
# that many seconds late.
COMMAND = ('import json, sys, time\n'
           'sys.path[:0] = [sys.argv[1], sys.argv[1] + "/tests"]\n'
           'from src.cli import main as cli\n'
           'from src.engine.client import EngineClient\n'
           'from src.engine.errors import EngineError\n'
           'options = json.loads(sys.argv[2])\n'
           'slow = options.pop("slow", 0)\n'
           'refuse = options.pop("refuse", False)\n'
           'cancel = EngineClient.cancel_task\n'
           'def late(self, *args, **named):\n'
           '    time.sleep(slow)\n'
           '    if refuse:\n'
           '        raise EngineError("The cancel was refused on purpose")\n'
           '    return cancel(self, *args, **named)\n'
           'if slow or refuse:\n'
           '    EngineClient.cancel_task = late\n'
           'slow_start = options.pop("slow_start", 0)\n'
           'if slow_start:\n'
           '    from src.cli import runner\n'
           '    start = runner.Following.start\n'
           '    def late_start(self, *args, **named):\n'
           '        time.sleep(slow_start)\n'
           '        return start(self, *args, **named)\n'
           '    runner.Following.start = late_start\n'
           'sys.exit(cli.main(sys.argv[3:], "0.0-test", **options))\n')


def setUpModule():
    base = tempfile.mkdtemp(prefix='tcr')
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
    BASES.clear()  # another test file runs these two as its own: its base is then the first again
    if left:
        raise AssertionError(f'Processes were left: {left}')


def run(argv, **options):
    """`cli.main(argv)` in this process: (status, standard output, standard error)."""
    out, err = io.StringIO(), io.StringIO()
    with patch.object(sys, 'stdout', out), patch.object(sys, 'stderr', err):
        status = cli.main(argv, VERSION, **options)
    return status, out.getvalue(), err.getvalue()


def run_id(err) -> str:
    found = RUN_ID.findall(err)
    assert len(found) == 1, err
    return found[0]


def expanded(rows) -> list:
    """A run's stored events as a reader joining from the start is given them: each event, then a start's text so far
    as one piece."""
    made = []
    for row in rows:
        event = row['event']
        made.append(event)
        if row.get('content') and event['type'] in ev.CONTENT:
            kind, key = ev.CONTENT[event['type']]
            made.append({'type': kind, key: event[key], 'delta': row['content'],
                         **({'subagentRunId': event['subagentRunId']} if 'subagentRunId' in event else {})})
    return made


def merged(events) -> list:
    """`events` with each run of pieces of one thing given as one piece, as a replay gives them."""
    made: list = []
    for event in events:
        if event['type'] in ev.PASSING and made and made[-1]['type'] == event['type']:
            key = {piece: name for piece, name in ev.CONTENT.values()}[event['type']]
            if made[-1].get(key) == event.get(key):
                made[-1] = {**made[-1], 'delta': made[-1]['delta'] + event['delta']}
                continue
        made.append(dict(event))
    return made


class Daemon(unittest.TestCase):
    """A test's own folders, a daemon of the application's kinds with the kit's tools started there by the first
    command or client, and every process that names the folders ended by the end of the test."""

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
        return [sys.executable, str(CHILD), '--app', '--kit', '--grace', '2']

    def options(self):
        return {'runtime': self.runtime, 'data': self.data, 'command': self.command()}

    def client(self, kind='window'):
        """The test's own client of `kind`, made once (it keeps the daemon serving until the test ends)."""
        made = self.__dict__.setdefault('clients', {}).get(kind)
        if made is None or made.stopped:
            made = self.clients[kind] = attached(VERSION, self.runtime, self.data, self.command(), kind=kind)
            self.addCleanup(made.close)
        return made

    def call(self, *argv):
        return run(['tools', 'call', *argv], **self.options())

    def tasks(self) -> list:
        return self.client().list_tasks({})['tasks']

    def state(self, task_id) -> str:
        return self.client().get_task({'id': task_id})['status']['state']

    def last_task(self) -> dict:
        tasks = self.tasks()
        self.assertTrue(tasks)
        return tasks[0]


class EndingTests(Daemon):
    """`tools call` of a kit tool for each of a `tool` run's endings, with its exit status. `rejected` and
    `unanswered` need an answer, and so a run that can be asked: they are reached through the runner's seam in
    `ApproverTests`. `invalid` as a code needs a tool that goes away between the run's start and its call, which no
    command can arrange: a call the daemon finds unfit before the run starts is refused (`REJECTED`), the same status,
    tested here; the code's own mapping is in `StatusTests`."""

    def test_a_call_that_runs_prints_its_result_on_standard_output_and_nothing_else(self):
        status, out, err = self.call('kit_read', '--args', READ_ARGS)
        self.assertEqual((status, out, err), (statuses.OK, READ_TEXT, ''))
        task = self.last_task()
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        request = self.client().get_run({'taskId': task['id']})['request']
        self.assertEqual((request['profile'], request['typed'], 'canAnswer' in request), ('cli', True, False))

    def test_a_deny_rule_refuses_with_status_3(self):
        self.client().connection.call('test/rule', {'args': ['tool', 'deny'], 'named': {'tool': 'kit_read'}}, WAIT)
        status, out, err = self.call('kit_read', '--args', READ_ARGS)
        self.assertEqual((status, out, err),
                         (statuses.REFUSED, '', 'tureen: A rule the user set refuses this call to kit_read.\n'))
        self.assertEqual(self.last_task()['status']['state'], rec.FAILED)

    def test_a_call_that_would_ask_with_nobody_to_ask_is_refused_with_status_3(self):
        status, out, err = self.call('kit_site', '--args', json.dumps(PRIVATE))
        self.assertEqual((status, out), (statuses.REFUSED, ''))
        # The run's words, then what would have allowed it (`approver.explain`): two lines.
        self.assertTrue(err.startswith('tureen: ') and 'kit_site' in err and err.count('\n') == 2, err)
        events = self.client().read_events({'taskId': self.last_task()['id']})
        self.assertEqual((events[-1]['event']['type'], events[-1]['event']['code']), (ev.RUN_ERROR, names.NOBODY))

    def test_a_limit_ends_with_status_4(self):
        self.client().set_setting({'key': 'limits.max_tool_calls', 'value': 0})
        status, out, err = self.call('kit_read', '--args', READ_ARGS)
        self.assertEqual((status, out, err), (statuses.LIMIT, '', 'tureen: The run has reached its limit of tool '
                                                                   'calls, so kit_read was not run.\n'))

    def test_an_unknown_tool_and_unfit_arguments_are_bad_arguments_with_status_2(self):
        status, out, err = self.call('kit_none')
        self.assertEqual((status, out, err), (statuses.USAGE, '', 'tureen: There is no tool named kit_none.\n'))
        self.assertEqual(self.last_task()['status']['state'], rec.REJECTED)
        status, out, err = self.call('kit_read', '--args', '{"key": 3}', '--json')
        self.assertEqual((status, out), (statuses.USAGE, ''))  # refused before it started: no event
        self.assertIn('tureen: The arguments do not fit kit_read: ', err)
        self.assertEqual(err.splitlines()[0], f'tureen: run {self.last_task()["id"]}')

    def test_a_tool_that_raises_fails_with_status_1(self):
        status, out, err = self.call('kit_raise')
        self.assertEqual((status, out, err),
                         (statuses.FAILED, '', 'tureen: The tool kit_raise failed: The kit tool failed on purpose\n'))


class YesTests(Daemon):
    def test_a_typed_write_runs_unasked_and_yes_is_kept_and_refused_for_execute_and_any_other_word(self):
        # Typing is the approval, whatever the call's class (step 7, decision 6): `--yes` adds nothing to a typed call
        # and is still read, checked and kept in the request.
        write = json.dumps({'key': 'k', 'lines': ['x']})
        status, out, err = self.call('kit_write', '--args', write)
        self.assertEqual((status, err), (statuses.OK, ''))
        self.assertTrue(out.startswith('kit_write ran\n'), out)
        status, out, err = self.call('kit_write', '--args', write, '--yes', 'write', '--yes', 'write')
        self.assertEqual((status, err), (statuses.OK, ''))
        self.assertTrue(out.startswith('kit_write ran\n'), out)
        task = self.last_task()
        self.assertEqual(self.client().get_run({'taskId': task['id']})['request']['yes'], ['write'])
        before = len(self.tasks())
        for word, words in (('execute', 'tureen: --yes execute is not allowed: a call that runs a program is always '
                                         'asked about.\n'),
                            ('everything', 'tureen: --yes takes paid, read, write or network, not “everything”.\n')):
            with self.subTest(word=word):
                self.assertEqual(self.call('kit_write', '--args', write, '--yes', word), (statuses.USAGE, '', words))
        self.assertEqual(len(self.tasks()), before)  # nothing was sent


class ArgumentsTests(Daemon):
    def test_the_arguments_as_text_from_a_file_and_from_standard_input(self):
        path = os.path.join(self.base, 'arguments.json')
        Path(path).write_text(READ_ARGS)
        self.assertEqual(self.call('kit_read', '--args', READ_ARGS), (statuses.OK, READ_TEXT, ''))
        self.assertEqual(self.call('kit_read', '--args', '@' + path), (statuses.OK, READ_TEXT, ''))
        with patch.object(sys, 'stdin', io.StringIO(READ_ARGS)):
            self.assertEqual(self.call('kit_read', '--args', '-'), (statuses.OK, READ_TEXT, ''))
        # None given: the empty object.
        self.assertEqual(self.call('kit_raise')[0], statuses.FAILED)
        self.assertEqual(self.client().get_run({'taskId': self.last_task()['id']})['request']['arguments'], {})

    def test_arguments_that_are_not_one_json_object_are_refused_before_anything_is_sent(self):
        before = len(self.tasks())
        missing = os.path.join(self.base, 'missing.json')
        for given, words in (('{"key": ', 'tureen: The arguments are not JSON: '),
                             ('[1, 2]', 'tureen: The arguments are not a JSON object.\n'),
                             ('"a"', 'tureen: The arguments are not a JSON object.\n'),
                             ('@' + missing, f'tureen: The arguments could not be read from {missing}: ')):
            with self.subTest(given=given):
                status, out, err = self.call('kit_read', '--args', given)
                self.assertEqual((status, out), (statuses.USAGE, ''))
                self.assertTrue(err.startswith(words), err)
                self.assertEqual(err.count('\n'), 1)
        self.assertEqual(len(self.tasks()), before)


class JsonTests(Daemon):
    def lines(self, out) -> list:
        events = [json.loads(line) for line in out.splitlines()]
        for event in events:
            validate_event(event)
            self.assertNotIn('sequence', event)
        StreamOrder().check_all(events)
        return events

    def test_the_events_are_printed_bare_a_line_each_as_stored_ending_with_the_closing_event(self):
        for name, arguments, status, closing in (('kit_read', READ_ARGS, statuses.OK, ev.RUN_FINISHED),
                                                  ('kit_raise', '{}', statuses.FAILED, ev.RUN_ERROR)):
            with self.subTest(name=name):
                code, out, err = self.call(name, '--args', arguments, '--json')
                self.assertEqual(code, status)
                task_id = run_id(err)
                self.assertTrue(err.startswith(f'tureen: run {task_id}\n'))
                events = self.lines(out)
                self.assertEqual(events[0]['type'], ev.RUN_STARTED)
                self.assertEqual(events[-1]['type'], closing)
                self.assertEqual(merged(events), expanded(self.client().read_events({'taskId': task_id})))
                if status == statuses.OK:
                    self.assertEqual(err, f'tureen: run {task_id}\n')  # nothing else: the answer is in the events
                    self.assertEqual(events[-1]['result']['text'], READ_TEXT[:-1])

    def test_trace_prints_the_call_and_its_result_on_standard_error_and_only_the_answer_on_standard_output(self):
        status, out, err = self.call('kit_read', '--args', READ_ARGS, '--trace', '--no-stream')
        self.assertEqual((status, out), (statuses.OK, READ_TEXT))
        lines = err.splitlines()
        self.assertEqual(lines[0], f'tureen: run {self.last_task()["id"]}')
        self.assertTrue(lines[1].startswith('tureen: Calls kit_read with '), lines)
        self.assertEqual(json.loads(lines[1][len('tureen: Calls kit_read with '):]), {'key': 'a'})
        # The result is one item: its later lines indented, so that none starts as the program's own.
        self.assertEqual('\n'.join(lines[2:]), 'tureen: kit_read answered: ' + READ_TEXT[:-1].replace('\n', '\n  '))


class Recorded:
    """An approver that answers with `given(asked)` and keeps what it was asked."""

    def __init__(self, given):
        self.given, self.asked = given, []

    def answer(self, asked):
        self.asked.append(asked)
        return self.given(asked)


class ApproverTests(Daemon):
    """The seam WP-84's terminal plugs into: a run started with `canAnswer`, which asks, answered by an approver given
    to the runner, or by another client of the test while the approver waits."""

    def ran(self, approver, arguments=None, options=None, prepare=None):
        """`kit_site` run through `runner.Runner` with `approver`: (status, out, err), and the runner is
        `self.made`. `prepare(service)` is called once the service is attached."""
        out, err = io.StringIO(), io.StringIO()
        service = Service(VERSION, Output(out, err), self.options())
        try:
            if prepare is not None:
                prepare(service)
            record = rec.request_record('tool', name='kit_site', arguments=arguments or PRIVATE, can_answer=True)
            self.made = runner.Runner(service, options or run_options.Options(), approver,
                                      lambda result: result.get('text'))
            status = self.made.run(record, [rec.text_part('kit_site')])
        finally:
            service.close()
        return status, out.getvalue(), err.getvalue()

    @staticmethod
    def entries(asked, option):
        return [ev.resume_entry(interrupt['id'], payload={'optionId': option}) for interrupt in asked.interrupts]

    def check_asked(self, approver):
        asked, = approver.asked
        interrupt, = asked.interrupts
        self.assertEqual(interrupt['reason'], ev.APPROVAL)
        self.assertGreater(asked.generation, 1)
        self.assertIn(self.state(asked.task_id), rec.TERMINAL)
        return asked

    def test_an_answer_of_no_is_rejected_with_status_3(self):
        approver = Recorded(lambda asked: self.entries(asked, 'reject_once'))
        status, out, err = self.ran(approver)
        self.assertEqual((status, out, err), (statuses.REFUSED, '', 'tureen: The user did not allow the call to '
                                                                     'kit_site, so it was not run.\n'))
        asked = self.check_asked(approver)
        self.assertEqual(self.client().read_events({'taskId': asked.task_id})[-1]['event']['code'], names.REJECTED)

    def test_walking_away_is_unanswered_with_status_3(self):
        approver = Recorded(lambda asked: None)
        status, out, err = self.ran(approver)
        self.assertEqual((status, out, err), (statuses.REFUSED, '', 'tureen: Nobody answered the request to run '
                                                                     'kit_site, so it was not run.\n'))
        asked = self.check_asked(approver)
        self.assertEqual(self.client().read_events({'taskId': asked.task_id})[-1]['event']['code'], names.UNANSWERED)

    def test_allowed_it_runs_and_prints_its_result(self):
        status, out, err = self.ran(Recorded(lambda asked: self.entries(asked, 'allow_once')))
        self.assertEqual((status, err), (statuses.OK, ''))
        self.assertTrue(out.startswith('kit_site ran\n'), out)

    def test_another_clients_answer_comes_first_and_the_approvers_is_dropped(self):
        def elsewhere(asked):
            # A window answers walking away, with the generation the approver was given; the approver then says no,
            # too late.
            self.client().send(rec.send_params(rec.resume_message('elsewhere', asked.task_id, [
                ev.resume_entry(asked.interrupts[0]['id'], ev.CANCELLED)]), if_generation_match=asked.generation))
            self.assertTrue(asked.over.wait(WAIT))
            return self.entries(asked, 'reject_once')
        status, out, err = self.ran(Recorded(elsewhere))
        self.assertEqual((status, out, err), (statuses.REFUSED, '', 'tureen: Nobody answered the request to run '
                                                                     'kit_site, so it was not run.\n'))

    def test_the_refused_call_is_kept_for_the_caller(self):
        self.ran(Recorded(lambda asked: self.entries(asked, 'reject_once')))
        refusal = self.made.refusal
        self.assertEqual((refusal.tool, json.loads(refusal.arguments), refusal.code), ('kit_site', PRIVATE,
                                                                                      names.REJECTED))
        self.assertEqual((refusal.facts['ending'], refusal.facts['risk'], refusal.facts['site']),
                         (ev.ENDED_REFUSED, 'network', '10.0.0.5'))

    def test_the_approver_is_given_the_call_asked_about_and_a_poll_that_says_when_it_is_over(self):
        def answer(asked):
            self.assertEqual(asked.calls, {asked.interrupts[0]['toolCallId']: {'name': 'kit_site',
                                                                                'arguments': json.dumps(PRIVATE)}})
            self.assertFalse(asked.poll(0.0))
            self.assertIsInstance(asked.wake, int)
            return self.entries(asked, 'allow_once')
        self.assertEqual(self.ran(Recorded(answer))[0], statuses.OK)

    def test_json_over_two_stretches_gives_each_stored_event_once(self):
        status, out, err = self.ran(Recorded(lambda asked: self.entries(asked, 'allow_once')),
                                    options=run_options.Options(json=True))
        self.assertEqual(status, statuses.OK)
        lines = [json.loads(line) for line in out.splitlines()]
        for event in lines:
            validate_event(event)
        self.assertEqual([event['type'] for event in lines].count(ev.RUN_STARTED), 2)
        self.assertEqual(merged(lines), expanded(self.client().read_events({'taskId': run_id(err)})))

    def test_a_subscription_dropped_as_slow_is_joined_again_and_nothing_is_given_twice(self):
        made: list = []

        class Counted(runner.Following):
            def __init__(self, *args, **named):
                super().__init__(*args, **named)
                made.append(self)

        take = runner.Printer.take

        def slowly(printer, sequence, event):
            if printer.question is not None:
                time.sleep(0.2)  # the answer's stretch: its live items wait, and overflow
            take(printer, sequence, event)

        def small(service):
            service.engine().queue_limit = 1
        with patch.object(runner, 'Following', Counted), patch.object(runner.Printer, 'take', slowly):
            status, out, err = self.ran(Recorded(lambda asked: self.entries(asked, 'allow_once')),
                                        options=run_options.Options(json=True), prepare=small)
        self.assertEqual(status, statuses.OK, err)
        self.assertGreater(made[0].joins, 1)
        lines = [json.loads(line) for line in out.splitlines()]
        self.assertEqual(merged(lines), expanded(self.client().read_events({'taskId': run_id(err)})))

    def test_an_answer_that_another_change_came_before_is_asked_again_while_the_question_stands(self):
        send = EngineClient.send
        refused: list = []

        def once(engine, params, *args, **named):
            if params['message'].get('taskId') and not refused:
                refused.append(params)
                raise TaskGenerationMismatchError('Another change came first')
            return send(engine, params, *args, **named)
        approver = Recorded(lambda asked: self.entries(asked, 'allow_once'))
        with patch.object(EngineClient, 'send', once):
            status, out, _err = self.ran(approver)
        self.assertEqual(status, statuses.OK)
        self.assertTrue(out.startswith('kit_site ran\n'), out)
        self.assertEqual((len(refused), len(approver.asked)), (1, 2))

    def test_a_question_that_changes_under_every_answer_stops_the_run(self):
        send = EngineClient.send
        refused: list = []

        def never(engine, params, *args, **named):
            if params['message'].get('taskId'):
                refused.append(params)
                raise TaskGenerationMismatchError('Another change came first')
            return send(engine, params, *args, **named)
        approver = Recorded(lambda asked: self.entries(asked, 'allow_once'))
        with patch.object(EngineClient, 'send', never):
            status, out, err = self.ran(approver)
        self.assertEqual((status, out, err), (statuses.FAILED, '', f'tureen: The run’s question changed under each of '
                                                                   f'{runner.ANSWERS} answers, so the run was '
                                                                   f'stopped.\n'))
        self.assertEqual((len(refused), len(approver.asked)), (runner.ANSWERS, runner.ANSWERS))
        self.assertEqual(self.last_task()['status']['state'], rec.CANCELED)

    def test_the_daemon_going_while_the_approver_waits_ends_its_wait_and_the_command_with_5(self):
        polled: list = []

        def answer(asked):
            pid = self.client().connection.call('test/state', {}, WAIT)['pid']
            self.assertTrue(signal_exactly(pid, self.base))  # this test's daemon, by its own process id
            end = time.monotonic() + WAIT
            while not asked.poll(0.1):
                polled.append(1)
                self.assertLess(time.monotonic(), end, 'poll never said the answer was not wanted')
            return None
        status, out, err = self.ran(Recorded(answer))
        self.assertEqual((status, out, err), (statuses.NO_SERVICE, '', 'tureen: The connection to Tureen’s background '
                                                                       'service was lost before the run ended. The run '
                                                                       'may have stopped with it.\n'))

    def test_a_run_that_asks_with_no_approver_is_stopped_with_status_3(self):
        status, out, err = self.ran(None)
        self.assertEqual((status, out), (statuses.REFUSED, ''))
        self.assertEqual(err, 'tureen: The run stopped to ask a question, and nobody here can answer it, so it was '
                              'stopped.\n')
        self.assertEqual(self.last_task()['status']['state'], rec.CANCELED)


class Child:
    """A command run as a child of the test, its output in pipes; signalled by its own process id only."""

    def __init__(self, test, argv, close_stdout=False, slow=0, refuse=False, slow_start=0):
        self.process = subprocess.Popen(
            [sys.executable, '-c', COMMAND, str(ROOT),
             json.dumps({**test.options(), 'slow': slow, 'refuse': refuse, 'slow_start': slow_start}), *argv],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=ROOT,
            env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'})
        test.addCleanup(self.end)
        if close_stdout:
            self.process.stdout.close()
        self.err = b''

    def line(self) -> str:
        """The next line on its standard error, within the deadline."""
        end = time.monotonic() + WAIT
        fd = self.process.stderr.fileno()
        while b'\n' not in self.err:
            left = end - time.monotonic()
            if left <= 0:
                raise AssertionError(f'No line came: {self.err!r}')
            ready, _w, _x = select.select([fd], [], [], left)
            if ready:
                piece = os.read(fd, 4096)
                if not piece:
                    raise AssertionError(f'Standard error closed: {self.err!r}')
                self.err += piece
        line, self.err = self.err.split(b'\n', 1)
        return line.decode()

    def signal(self, number):
        self.process.send_signal(number)  # this test's own child, by its process id

    def wait(self):
        """(status, standard output, the rest of standard error), within the deadline; the pipes are read while
        it is waited for, so that a full one never holds the child."""
        out, err = self.process.communicate(timeout=WAIT)
        return self.process.returncode, (out or b'').decode(), (self.err + (err or b'')).decode()

    def end(self):
        if self.process.poll() is None:
            self.process.kill()  # this test's own child, by its process id
        self.process.wait(WAIT)
        for stream in (self.process.stdout, self.process.stderr):
            if not stream.closed:
                stream.close()


class StopTests(Daemon):
    def started(self, name, *extra, close_stdout=False, slow=0, refuse=False, text=False):
        """A child calling `name`, with `--json` unless `text`, once its call is under way: (child, task id)."""
        child = Child(self, ['tools', 'call', name, *([] if text else ['--json']), *extra], close_stdout, slow, refuse)
        client = self.client()
        if text:
            until(lambda: self.tasks(), WAIT, 'No run started')
            task_id = self.last_task()['id']
        else:
            task_id = RUN_ID.match(child.line()).group(1)
        until(lambda: any(row['event']['type'] == ev.TOOL_CALL_END
                          for row in client.read_events({'taskId': task_id})), WAIT, 'The call did not start')
        return child, task_id

    def test_ctrl_c_stops_the_run_and_ends_with_130(self):
        child, task_id = self.started('kit_wait')
        child.signal(signal.SIGINT)
        status, out, err = child.wait()
        self.assertEqual(status, statuses.INTERRUPTED, err)
        self.assertEqual(err, 'tureen: Stopped\n')
        self.assertEqual(self.state(task_id), rec.CANCELED)
        events = [json.loads(line) for line in out.splitlines()]
        self.assertEqual((events[-1]['type'], events[-1]['outcome']['type']), (ev.RUN_FINISHED, 'cancelled'))

    def test_sigterm_stops_the_run_and_ends_with_143(self):
        child, task_id = self.started('kit_wait')
        child.signal(signal.SIGTERM)
        status, _out, err = child.wait()
        self.assertEqual((status, err), (128 + signal.SIGTERM, 'tureen: Stopped\n'))
        self.assertEqual(self.state(task_id), rec.CANCELED)

    def test_a_second_ctrl_c_ends_the_command_at_once(self):
        # A daemon slow to stop the run: the cancel reaches it 5 s late.
        child, task_id = self.started('kit_wait', slow=5)
        child.signal(signal.SIGINT)
        time.sleep(0.5)
        self.assertIsNone(child.process.poll(), 'The first Ctrl+C ended the command before the run had stopped')
        child.signal(signal.SIGINT)
        at = time.monotonic()
        status, _out, err = child.wait()
        self.assertLess(time.monotonic() - at, 4.0)  # well under the 5 s the cancel takes: it was not waited for
        self.assertEqual(status, statuses.INTERRUPTED)
        self.assertNotIn('Stopped', err)  # it did not wait to say so
        # The cancel never reached the daemon here: the run ends by itself, the kit's tool giving up.
        until(lambda: self.state(task_id) in rec.TERMINAL, WAIT, 'The run did not end')

    def test_ctrl_c_in_text_mode_leaves_standard_output_as_it_was_and_ends_with_130(self):
        child, task_id = self.started('kit_wait', text=True)
        child.signal(signal.SIGINT)
        self.assertEqual(child.wait(), (statuses.INTERRUPTED, '', 'tureen: Stopped\n'))
        self.assertEqual(self.state(task_id), rec.CANCELED)

    def test_sighup_stops_the_run_and_ends_with_129(self):
        child, task_id = self.started('kit_wait')
        child.signal(signal.SIGHUP)
        status, _out, err = child.wait()
        self.assertEqual((status, err), (128 + signal.SIGHUP, 'tureen: Stopped\n'))
        self.assertEqual(self.state(task_id), rec.CANCELED)

    def test_two_ctrl_c_a_few_milliseconds_apart_still_stop_the_run(self):
        child, task_id = self.started('kit_wait')
        child.signal(signal.SIGINT)
        time.sleep(0.005)
        child.signal(signal.SIGINT)
        status, out, _err = child.wait()
        # 130 when both came while the run was being stopped; ended by the second itself (-2, which a shell also
        # reports as 130) when the first had already stopped the run and the command was on its way out.
        self.assertIn(status, (statuses.INTERRUPTED, -signal.SIGINT))
        for line in out.splitlines():
            json.loads(line)  # never half a line
        until(lambda: self.state(task_id) == rec.CANCELED, WAIT, 'The run was left going')

    def test_a_signal_ends_a_command_stuck_writing_to_an_output_nobody_reads(self):
        # Arguments far larger than a pipe holds, printed as the call's (`--json` on standard output, `--trace` on
        # standard error), to a pipe the test never reads: the follower's thread is stuck writing them. (A tool's
        # result as large is kept as an artifact, and its text stays small: no kit tool makes the main thread's own
        # write of the answer stick.)
        path = os.path.join(self.base, 'large.json')
        Path(path).write_text(json.dumps({'key': 'x' * 400_000}))
        for mode in (['--trace'], ['--json']):
            with self.subTest(mode=mode):
                child = Child(self, ['tools', 'call', 'kit_read', '--args', '@' + path, *mode])
                until(lambda: self.tasks() and self.last_task()['status']['state'] == rec.COMPLETED, WAIT,
                      'The run did not end')
                time.sleep(1.0)  # the command is writing, and stuck
                self.assertIsNone(child.process.poll())
                at = time.monotonic()
                child.signal(signal.SIGTERM)
                # The run had completed: 0 when the command learns so (its start given up, the task read), else 143,
                # the end it saw being held by the stuck thread.
                self.assertIn(child.process.wait(15), (128 + signal.SIGTERM, statuses.OK))
                self.assertLess(time.monotonic() - at, 13.0)
                client = self.client()
                for task in client.list_tasks({})['tasks']:
                    client.delete_session({'contextId': task['contextId']})  # the next round finds its own

    def test_a_signal_during_a_slow_start_says_how_the_stop_went_and_a_completed_run_ends_with_0(self):
        # The follower's start begins 8 s late (slow, not stuck): it is given up `CLOSE_SECONDS` after the signal, and
        # the stop is waited for and said; a run that had completed as the signal came ends with 0.
        for name, extra, status, said in (
                ('kit_wait', [], 128 + signal.SIGTERM, 'tureen: The run {0} was stopped.\n'),
                ('kit_read', ['--args', READ_ARGS], statuses.OK, 'tureen: The run {0} had already ended.\n')):
            with self.subTest(name=name):
                child = Child(self, ['tools', 'call', name, '--json', *extra], slow_start=8)
                task_id = RUN_ID.match(child.line()).group(1)
                client = self.client()
                if name == 'kit_read':
                    until(lambda: self.state(task_id) == rec.COMPLETED, WAIT, 'The run did not end')
                else:
                    until(lambda: any(row['event']['type'] == ev.TOOL_CALL_END
                                      for row in client.read_events({'taskId': task_id})), WAIT,
                          'The call did not start')
                at = time.monotonic()
                child.signal(signal.SIGTERM)
                self.assertEqual(child.wait()[0::2], (status, said.format(task_id)))
                self.assertLess(time.monotonic() - at, 7.0)  # before the start began: it was not waited for
                until(lambda: self.state(task_id) in rec.TERMINAL, WAIT, 'The run was left going')
                self.assertEqual(self.state(task_id), rec.COMPLETED if name == 'kit_read' else rec.CANCELED)

    def test_a_cancel_that_is_refused_is_said_at_once_with_the_runs_id(self):
        child, task_id = self.started('kit_wait', refuse=True)
        child.signal(signal.SIGINT)
        at = time.monotonic()
        status, _out, err = child.wait()
        self.assertLess(time.monotonic() - at, 5.0)
        self.assertEqual((status, err), (statuses.INTERRUPTED, f'tureen: The run {task_id} could not be stopped, and '
                                                                f'may still be under way: The cancel was refused on '
                                                                f'purpose\n'))
        self.assertEqual(self.state(task_id), rec.WORKING)
        self.client().cancel_task({'id': task_id})  # the test's own run, stopped by the test

    def test_a_standard_output_that_closes_stops_the_run_and_ends_quietly(self):
        child, task_id = self.started('kit_wait', close_stdout=True)
        status, _out, err = child.wait()
        self.assertEqual((status, err), (statuses.FAILED, ''))
        until(lambda: self.state(task_id) == rec.CANCELED, WAIT, 'The run was not stopped')


class LostTests(Daemon):
    def meanwhile(self, act):
        """Run `tools call kit_wait` here while another thread, once the call is under way, does `act(client,
        task)` with a window of the test's own: (status, out, err). What the thread raised fails the test."""
        failures: list = []

        def other():
            try:
                until(lambda: os.path.exists(attaching.socket_path(self.runtime)), WAIT)
                client = attached(VERSION, self.runtime, self.data, self.command(), kind='window')
                try:
                    until(lambda: any(row['event']['type'] == ev.TOOL_CALL_END
                                      for task in client.list_tasks({})['tasks']
                                      for row in client.read_events({'taskId': task['id']})), WAIT)
                    act(client, client.list_tasks({})['tasks'][0])
                finally:
                    client.close()
            except BaseException as error:
                failures.append(error)
        thread = threading.Thread(target=other)
        thread.start()
        try:
            done = self.call('kit_wait')
        finally:
            thread.join(WAIT)
        self.assertFalse(thread.is_alive(), 'The other thread did not end')
        if failures:
            raise failures[0]
        return done

    def test_the_daemon_going_mid_run_is_said_and_ends_with_status_5(self):
        def end_the_daemon(client, _task):
            # This test's daemon, ended by its own process id.
            pid = client.connection.call('test/state', {}, WAIT)['pid']
            self.assertTrue(signal_exactly(pid, self.base))
        self.assertEqual(self.meanwhile(end_the_daemon), (
            statuses.NO_SERVICE, '', 'tureen: The connection to Tureen’s background service was lost before the run '
                                     'ended. The run may have stopped with it.\n'))

    def test_a_run_cancelled_by_another_client_ends_with_130_and_says_stopped(self):
        status, out, err = self.meanwhile(lambda client, task: client.cancel_task({'id': task['id']}))
        self.assertEqual((status, out, err), (statuses.INTERRUPTED, '', 'tureen: Stopped\n'))

    def test_a_session_deleted_mid_run_stops_the_run_first(self):
        # The engine stops a session's runs before it deletes it: the command sees its run cancelled.
        status, out, err = self.meanwhile(
            lambda client, task: client.delete_session({'contextId': task['contextId']}))
        self.assertEqual((status, out, err), (statuses.INTERRUPTED, '', 'tureen: Stopped\n'))

    def test_a_follower_closed_by_its_session_going_is_said_and_is_a_failure(self):
        # A feed ended `deleted` with no closing event before it (`Follower.CLOSED`): no daemon arranges it on demand.
        err = io.StringIO()
        made = runner.Runner(type('S', (), {'output': Output(io.StringIO(), err)})(), run_options.Options())
        closed = type('F', (), {'state': runner.Follower.CLOSED})()
        self.assertEqual(made._end(closed), statuses.FAILED)
        self.assertEqual(err.getvalue(), 'tureen: The run’s session was deleted before the run ended.\n')

    def test_a_daemon_taken_over_says_by_which_version(self):
        class Gone:
            exiting = {'reason': 'update', 'version': '9.9'}
        err = io.StringIO()
        made = runner.Runner(type('S', (), {'output': Output(io.StringIO(), err)})(), run_options.Options())
        made.engine = Gone()
        self.assertEqual(made._lost(), statuses.NO_SERVICE)
        self.assertEqual(err.getvalue(), 'tureen: Tureen 9.9 took over Tureen’s background service before the run '
                                         'ended. The run may have stopped with it.\n')


GIT = shutil.which('git')
# The project's own tree, which no test's git may reach (`FolderCallTests.git`).
PROJECT = str(ROOT)


class FolderCallTests(Daemon):
    """`tools call --folder` (step 7, WP-184): each OS tool typed in a folder the test granted under its own temporary
    folder, nothing asked (typing the call is its approval); commands in "ask by rule", harmless and short."""

    def setUp(self):
        super().setUp()
        # The daemon inherits this: an SSH agent's socket that is not there, in the test's folder.
        agent = patch.dict(os.environ, {'SSH_AUTH_SOCK': os.path.join(self.base, 'no-agent.sock')})
        agent.start()
        self.addCleanup(agent.stop)
        self.work = os.path.realpath(os.path.join(self.base, 'work'))
        self.other = os.path.realpath(os.path.join(self.base, 'other'))
        for path in (self.work, self.other):
            os.makedirs(path)
        self.assertFalse(self.work.startswith(PROJECT + '/'))
        Path(self.work, 'notes.txt').write_text('one\ntwo\nthree\n')
        self.client().set_setting({'key': 'agent.contain', 'value': False})
        self.client().add_folder({'path': self.work, 'trust': 'ask'})

    def typed(self, tool, *extra, **arguments):
        return self.call(tool, '--folder', self.work, *extra, '--args', json.dumps(arguments))

    def git(self, *args, bare=None):
        """The test's own git, pinned to the repository it made in the working folder (or to the bare repository
        `bare`), as `test_os_git` pins it."""
        place = {'GIT_DIR': bare} if bare else {'GIT_DIR': os.path.join(self.work, '.git'), 'GIT_WORK_TREE': self.work}
        variables = {'PATH': os.environ.get('PATH', os.defpath), 'HOME': os.environ['HOME'], 'LANG': 'C', **place,
                     'GIT_CEILING_DIRECTORIES': os.path.dirname(self.base), 'GIT_CONFIG_GLOBAL': '/dev/null',
                     'GIT_CONFIG_NOSYSTEM': '1', 'GIT_TERMINAL_PROMPT': '0'}
        return subprocess.run([GIT, '-c', 'core.hooksPath=/dev/null', '-c', 'core.fsmonitor=false', *args],
                              cwd=self.work, env=variables, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                              timeout=WAIT, check=True).stdout

    def test_the_reading_tools_in_a_granted_folder(self):
        for tool, arguments, found in (('read', {'path': 'notes.txt'}, 'two'), ('ls', {'path': '.'}, 'notes.txt'),
                                       ('grep', {'pattern': 'thr', 'paths': ['.']}, 'three'),
                                       ('find', {'path': '.', 'name': '*.txt'}, 'notes.txt')):
            with self.subTest(tool=tool):
                status, out, err = self.typed(tool, **arguments)
                self.assertEqual(status, statuses.OK, err)
                self.assertIn(found, out)

    def test_a_write_and_an_edit_typed_run_unasked(self):
        status, out, err = self.typed('write', path='new.txt', content='made\n')
        self.assertEqual(status, statuses.OK, err)
        self.assertEqual(Path(self.work, 'new.txt').read_text(), 'made\n')
        status, out, err = self.typed('edit', '--allow-folder', self.work, path='notes.txt', old_text='two',
                                      new_text='TWO')
        self.assertEqual(status, statuses.OK, err)
        self.assertEqual(Path(self.work, 'notes.txt').read_text(), 'one\nTWO\nthree\n')

    def test_a_typed_shell_runs_in_its_folder_and_needs_one(self):
        status, out, err = self.typed('shell', command='cat notes.txt')
        self.assertEqual(status, statuses.OK, err)
        self.assertIn('one\ntwo\nthree', out)
        count = len(self.tasks())
        status, out, err = self.call('shell', '--args', json.dumps({'command': 'cat notes.txt'}))
        self.assertEqual((status, out), (statuses.USAGE, ''))
        self.assertIn('A typed shell call needs --folder', err)
        self.assertEqual(len(self.tasks()), count)

    @unittest.skipUnless(GIT, 'There is no git where the tests run, so the git tool cannot be tried on a repository.')
    def test_a_typed_git_call_in_a_repository_of_the_folder(self):
        self.git('init', '-q')
        folder = next(found for found in self.client().list_folders()['folders'] if found['path'] == self.work)
        self.client().update_folder({'id': folder['id'], 'repositories': 'rescan'})
        status, out, err = self.typed('git', operation='status')
        self.assertEqual(status, statuses.OK, err)
        self.assertIn('notes.txt', out)

    @unittest.skipUnless(GIT, 'There is no git where the tests run, so the git tool cannot be tried on a repository.')
    def test_a_typed_push_to_a_bare_repository_of_the_folder_runs_unasked(self):
        bare = os.path.join(self.work, 'remote.git')
        os.makedirs(bare)
        self.git('init', '-q', '--bare', bare=bare)
        self.git('init', '-q', '-b', 'main')
        signed = ('-c', 'user.name=Test', '-c', 'user.email=test@example.invalid')
        self.git('add', 'notes.txt')
        self.git(*signed, 'commit', '-q', '-m', 'one')
        self.git('remote', 'add', 'origin', bare)
        self.git('push', '-q', '-u', 'origin', 'main')
        Path(self.work, 'more.txt').write_text('more\n')
        self.git('add', 'more.txt')
        self.git(*signed, 'commit', '-q', '-m', 'two')
        made = self.git('rev-parse', 'HEAD').strip()
        folder = next(found for found in self.client().list_folders()['folders'] if found['path'] == self.work)
        self.client().update_folder({'id': folder['id'], 'repositories': 'rescan'})
        status, out, err = self.typed('git', operation='push')
        self.assertEqual(status, statuses.OK, err + out)
        self.assertEqual(self.git('rev-parse', 'refs/heads/main', bare=bare).strip(), made)
        self.assertIn(f'Remote origin, {bare}.', out)
        self.assertIn('1 commit to send', out)
        self.assertIn('refs/heads/main:refs/heads/main', out)

    def test_a_folder_no_grant_holds_is_refused_with_how_to_grant_it_and_nothing_asked(self):
        for argv in (('--folder', self.other), ('--folder', self.work, '--allow-folder', self.other)):
            with self.subTest(argv=argv):
                status, out, err = self.call('read', *argv, '--args', json.dumps({'path': 'notes.txt'}))
                self.assertEqual((status, out), (statuses.REFUSED, ''))
                self.assertEqual(err, f'tureen: {self.other} is not a granted folder. Grant it in Tureen’s window, '
                                      'under Folders in Preferences.\n')
        status, _out, err = self.call('read', '--allow-folder', self.work, '--args', '{"path": "x"}')
        self.assertEqual(status, statuses.USAGE)
        self.assertIn('--allow-folder needs --folder', err)


class LauncherTests(Daemon):
    """The real launcher, built from `tureen.in` as the build writes it, against a daemon the test started."""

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
        self.env = {**os.environ, 'SSH_AUTH_SOCK': os.path.join(self.base, 'no-agent.sock')}
        for name in FOLDERS:
            self.env[name] = os.path.join(self.base, name.lower())
            os.makedirs(self.env[name], 0o700)
        self.runtime = attaching.runtime_folder(self.env)
        self.data = attaching.data_folder(self.env)
        out = open(os.path.join(self.base, 'daemon.out'), 'w+')
        self.addCleanup(out.close)
        process = subprocess.Popen([sys.executable, str(CHILD), '--app', '--kit', '--runtime', self.runtime,
                                    '--data', self.data, '--grace', '5'], stdin=subprocess.DEVNULL, stdout=out,
                                   stderr=out, cwd=ROOT, env=self.env)
        self.addCleanup(lambda: process.poll() is None and signal_exactly(process.pid, self.base))
        self.addCleanup(process.wait, WAIT)
        self.tasks()  # attaches, and so serves

    def launch(self, *argv):
        return subprocess.run([sys.executable, self.launcher, *argv], stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, cwd=self.base, env=self.env, timeout=WAIT)

    def test_a_call_through_the_launcher_prints_its_result(self):
        done = self.launch('tools', 'call', 'kit_read', '--args', READ_ARGS)
        self.assertEqual((done.returncode, done.stdout, done.stderr), (statuses.OK, READ_TEXT, ''))

    def test_a_command_a_typed_shell_runs_may_only_read_the_launcher_it_calls_is_refused_a_run(self):
        # The daemon marks a connection whose process descends from it (C38): the shell's command calls the real
        # launcher, its folders the test's own, given on the command itself so that no other daemon is ever reached.
        work = os.path.join(self.base, 'work')
        os.makedirs(work)
        self.client().set_setting({'key': 'agent.contain', 'value': False})
        self.client().add_folder({'path': os.path.realpath(work), 'trust': 'ask'})
        folders = ' '.join(f'{name}={shlex.quote(self.env[name])}' for name in FOLDERS)
        inner = (f'{folders} {shlex.quote(sys.executable)} {shlex.quote(self.launcher)} tools call kit_read --args '
                 f'{shlex.quote(READ_ARGS)}; echo "status $?"')
        done = self.launch('tools', 'call', 'shell', '--folder', work, '--args', json.dumps({'command': inner}))
        said = done.stdout + done.stderr
        self.assertIn('This command was started by Tureen’s agent, and such a command may only read', said)
        self.assertIn(f'status {statuses.REFUSED}', said)
        # The shell's run alone: no kit_read was started.
        self.assertEqual(len(self.tasks()), 1)

    @unittest.skipUnless(GIT, 'There is no git where the tests run, so the git tool cannot be tried on a repository.')
    def test_a_push_typed_through_the_launcher_runs_unasked(self):
        # A push asks every time, but a typed call is its own approval: the real launcher, no terminal, no --yes.
        self.work = os.path.realpath(os.path.join(self.base, 'work'))
        bare = os.path.join(self.work, 'remote.git')
        os.makedirs(bare)
        Path(self.work, 'notes.txt').write_text('one\n')
        git = FolderCallTests.git
        git(self, 'init', '-q', '--bare', bare=bare)
        git(self, 'init', '-q', '-b', 'main')
        signed = ('-c', 'user.name=Test', '-c', 'user.email=test@example.invalid')
        git(self, 'add', 'notes.txt')
        git(self, *signed, 'commit', '-q', '-m', 'one')
        git(self, 'remote', 'add', 'origin', bare)
        git(self, 'push', '-q', '-u', 'origin', 'main')
        Path(self.work, 'more.txt').write_text('more\n')
        git(self, 'add', 'more.txt')
        git(self, *signed, 'commit', '-q', '-m', 'two')
        made = git(self, 'rev-parse', 'HEAD').strip()
        self.client().set_setting({'key': 'agent.contain', 'value': False})
        self.client().add_folder({'path': self.work, 'trust': 'ask'})
        done = self.launch('tools', 'call', 'git', '--folder', self.work, '--args', json.dumps({'operation': 'push'}))
        self.assertEqual(done.returncode, statuses.OK, done.stdout + done.stderr)
        self.assertIn(f'Remote origin, {bare}.', done.stdout)
        self.assertIn('1 commit to send', done.stdout)
        self.assertEqual(git(self, 'rev-parse', 'refs/heads/main', bare=bare).strip(), made)

    def test_a_failing_call_through_the_launcher_says_why_with_its_status(self):
        done = self.launch('tools', 'call', 'kit_raise')
        self.assertEqual((done.returncode, done.stdout, done.stderr),
                         (statuses.FAILED, '', 'tureen: The tool kit_raise failed: The kit tool failed on purpose\n'))
        done = self.launch('tools', 'call', 'kit_read', '--args', '[]')
        self.assertEqual((done.returncode, done.stdout), (statuses.USAGE, ''))


class Terminal(io.StringIO):
    """A stream that says it is a terminal."""

    def isatty(self):
        return True


# What a model, a tool or a host might send to work a terminal: OSC 52 (set the clipboard), a carriage return that
# rubs a line out and moves up, a bell, the C1 control CSI, and a right-to-left override.
HOSTILE = '\x1b]52;c;aGVsbG8=\x07' + '\r\x1b[2K\x1b[1A' + '\x9b' + '\u202eevil'
CLEANED = '\ufffd]52;c;aGVsbG8=\ufffd' + '\ufffd\ufffd[2K\ufffd[1A' + '\ufffd' + '\ufffdevil'


class OutputTests(unittest.TestCase):
    """What reaches a terminal, a pipe and a stream of another encoding (`output`, the printer)."""

    def printer(self, out=None, err=None, **options):
        self.out, self.err = out if out is not None else io.StringIO(), err if err is not None else io.StringIO()
        return runner.Printer(Output(self.out, self.err), run_options.Options(**options), True)

    def message(self, printer, text):
        printer.take(1, {'type': ev.TEXT_MESSAGE_START, 'messageId': 'm', 'role': 'assistant'})
        printer.take(None, {'type': ev.TEXT_MESSAGE_CONTENT, 'messageId': 'm', 'delta': text})
        printer.take(2, {'type': ev.TEXT_MESSAGE_END, 'messageId': 'm'})
        printer.finish_answer(None)

    def test_the_answer_is_cleaned_for_a_terminal_and_byte_exact_for_a_pipe(self):
        self.message(self.printer(Terminal()), HOSTILE)
        self.assertEqual(self.out.getvalue(), CLEANED + '\n')
        self.message(self.printer(), HOSTILE)
        self.assertEqual(self.out.getvalue(), HOSTILE + '\n')

    def test_standard_error_is_cleaned_always_and_text_from_outside_never_starts_a_line_of_its_own(self):
        for err in (io.StringIO(), Terminal()):
            printer = self.printer(err=err, trace=True)
            printer.take(1, {'type': ev.TOOL_CALL_START, 'toolCallId': 'c', 'toolCallName': 'kit\x1b[31m'})
            printer.take(2, {'type': ev.TOOL_CALL_END, 'toolCallId': 'c'})
            printer.take(3, {'type': ev.TOOL_CALL_RESULT, 'messageId': 'r', 'toolCallId': 'c',
                             'content': 'x\ntureen: forged\r' + HOSTILE})
            printer.take(4, {'type': ev.REASONING_MESSAGE_START, 'messageId': 'z', 'role': 'reasoning'})
            printer.take(None, {'type': ev.REASONING_MESSAGE_CONTENT, 'messageId': 'z',
                                'delta': 'think\ntureen: forged too\x1b[1A\n'})
            printer.take(5, {'type': ev.REASONING_MESSAGE_END, 'messageId': 'z'})
            printer.say('The tool failed: \x1b]0;title\x07\ntureen: forged as well')
            text = self.err.getvalue()
            self.assertEqual(text, 'tureen: Calls kit\ufffd[31m with {}\n'
                                   'tureen: kit\ufffd[31m answered: x\n  tureen: forged\ufffd' + CLEANED + '\n'
                                   '  think\n  tureen: forged too\ufffd[1A\n'
                                   'tureen: The tool failed: \ufffd]0;title\ufffd\n  tureen: forged as well\n')
            self.assertEqual([line for line in text.splitlines() if 'forged' in line and line.startswith('tureen:')],
                             [])

    def test_a_json_line_holds_no_raw_control_and_reads_back_as_the_event(self):
        event = {'type': ev.TEXT_MESSAGE_CONTENT, 'messageId': 'm',
                 'delta': HOSTILE + '\x7f\x85\u2028\u2029\u2066\ud800 → done'}
        for out in (io.StringIO(), Terminal()):
            printer = self.printer(out, json=True)
            printer.take(1, {'type': ev.TEXT_MESSAGE_START, 'messageId': 'm', 'role': 'assistant'})
            printer.take(None, event)
            line = out.getvalue().splitlines()[1]
            self.assertIsNone(re.search('[\x00-\x1f\x7f-\x9f\u2028\u2029\u202a-\u202e\u2066-\u2069\ud800-\udfff]',
                                        line), line)
            self.assertIn('→', line)  # what is no control is written as it is
            self.assertEqual(json.loads(line), event)

    def test_a_character_the_streams_encoding_cannot_hold_is_written_as_an_escape(self):
        for json_mode in (False, True):
            raw = io.BytesIO()
            stream = io.TextIOWrapper(raw, encoding='iso-8859-1', write_through=True)
            prepare(stream)
            printer = self.printer(stream, json=json_mode)
            self.message(printer, 'a → b \ud800')
            self.assertFalse(printer.broken)
            if json_mode:
                lines = raw.getvalue().decode('iso-8859-1').splitlines()
                self.assertEqual(json.loads(lines[1])['delta'], 'a → b \ud800')
            else:
                self.assertEqual(raw.getvalue(), b'a \\u2192 b \\ud800\n')

    def test_a_closed_output_and_an_output_that_fails_otherwise_are_told_apart(self):
        stream = io.StringIO()
        printer = self.printer(stream)
        stream.close()
        self.message(printer, 'Hello')
        self.assertTrue(printer.broken)

        class Failing(io.StringIO):
            def write(self, text):
                raise OSError(errno.ENOSPC, 'No space left on device')
        printer = self.printer(Failing())
        printer.take(1, {'type': ev.TEXT_MESSAGE_START, 'messageId': 'm', 'role': 'assistant'})
        printer.take(None, {'type': ev.TEXT_MESSAGE_CONTENT, 'messageId': 'm', 'delta': 'x'})
        self.assertFalse(printer.broken)
        self.assertIsInstance(printer.fault, OSError)

    def test_the_cost_is_written_in_decimals(self):
        self.assertEqual([runner.amount(value) for value in (0.00005, 1.5, 0, 2, 1e-9, 0.1 + 0.2)],
                         ['0.00005', '1.5', '0', '2', '0', '0.3'])


class FullDiskTests(Daemon):
    def test_a_write_to_standard_output_that_fails_is_said_and_is_a_failure(self):
        class Full(io.StringIO):
            def write(self, text):
                if '"RUN_FINISHED"' in text:
                    raise OSError(errno.ENOSPC, 'No space left on device')
                return super().write(text)
        out, err = Full(), io.StringIO()
        service = Service(VERSION, Output(out, err), self.options())
        try:
            record = rec.request_record('tool', name='kit_read', arguments={'key': 'a'})
            status = runner.run(service, record, [rec.text_part('kit_read')], run_options.Options(json=True),
                                answer=lambda result: result.get('text'))
        finally:
            service.close()
        self.assertEqual(status, statuses.FAILED)
        self.assertEqual(err.getvalue().splitlines()[1:], ['tureen: Standard output could not be written: No space '
                                                           'left on device'])
        self.assertNotIn('RUN_FINISHED', out.getvalue())


class SignalTests(unittest.TestCase):
    def test_a_signal_its_starter_ignored_stays_ignored(self):
        made = runner.Runner(type('S', (), {'output': Output(io.StringIO(), io.StringIO())})(), run_options.Options())
        before = signal.signal(signal.SIGHUP, signal.SIG_IGN)
        try:
            made._install()
            try:
                self.assertIs(signal.getsignal(signal.SIGHUP), signal.SIG_IGN)
                self.assertEqual(signal.getsignal(signal.SIGINT), made._signal)
            finally:
                made._restore()
            self.assertIs(signal.getsignal(signal.SIGHUP), signal.SIG_IGN)
        finally:
            signal.signal(signal.SIGHUP, before)

    def test_a_runner_runs_once(self):
        made = runner.Runner(type('S', (), {'output': Output(io.StringIO(), io.StringIO())})(), run_options.Options())
        made._used = True
        with self.assertRaises(RuntimeError):
            made.run({}, [])

    def test_a_success_with_calls_left_to_the_client_is_not_completed(self):
        self.assertEqual(runner.Runner._state_of({'type': ev.RUN_FINISHED, 'outcome': {
            'type': 'success', 'pendingToolCallIds': ['c']}}), rec.INPUT_REQUIRED)


class EncodingTests(Daemon):
    def test_a_command_writing_to_an_iso_8859_1_stream_escapes_what_it_cannot_hold(self):
        out, err = io.BytesIO(), io.BytesIO()
        with patch.object(sys, 'stdout', io.TextIOWrapper(out, encoding='iso-8859-1', write_through=True)), \
                patch.object(sys, 'stderr', io.TextIOWrapper(err, encoding='iso-8859-1', write_through=True)):
            status = cli.main(['tools', 'call', 'kit_read', '--args', '{"key": "→ \\ud800"}'], VERSION,
                              **self.options())
        self.assertEqual(status, statuses.USAGE)  # a lone surrogate is refused before anything is sent
        self.assertEqual(err.getvalue().decode('iso-8859-1').count('tureen: The arguments are not UTF-8 text'), 1)
        # A buffer of its own: the first wrapper closes the buffer it wrapped when it is collected.
        out = io.BytesIO()
        wrapped = io.TextIOWrapper(out, encoding='iso-8859-1', write_through=True)
        with patch.object(sys, 'stdout', wrapped):
            status = cli.main(['tools', 'call', 'kit_read', '--args', '{"key": "→"}'], VERSION, **self.options())
        self.assertEqual(status, statuses.OK)
        self.assertTrue(out.getvalue().startswith(b'kit_read ran\n'), out.getvalue())
        self.assertNotIn('→'.encode('utf-8'), out.getvalue())


class BadInputTests(unittest.TestCase):
    """Odd input gives words and a status, never a traceback, and nothing is sent: no daemon is reached (none is
    named, and a command that tried to reach one would fail with the status for no service)."""

    def call(self, *argv, stdin=None):
        with patch.object(sys, 'stdin', stdin if stdin is not None else io.StringIO('')):
            return run(['tools', 'call', *argv], runtime=os.path.join(BASES[0], 'no-runtime'),
                       data=os.path.join(BASES[0], 'no-data'), command=['false'])

    def check(self, done, words):
        status, out, err = done
        self.assertEqual((status, out), (statuses.USAGE, ''), err)
        self.assertTrue(err.startswith(words), err)
        self.assertNotIn('Traceback', err)

    def test_an_empty_name_is_bad_arguments(self):
        self.check(self.call(''), 'tureen: The call cannot be made: name: ')

    def test_nan_and_infinity_are_not_json_here(self):
        for given in ('{"a": NaN}', '{"a": Infinity}', '{"a": -Infinity}'):
            with self.subTest(given=given):
                self.check(self.call('kit_read', '--args', given), 'tureen: The arguments are not JSON: ')

    def test_arguments_over_the_wires_limit_are_refused_naming_it(self):
        path = os.path.join(BASES[0], 'large.json')
        Path(path).write_bytes(b'{"a": "' + b'x' * 200 + b'"}')
        with patch('src.engine.wire.LINE_LIMIT', 100):
            self.check(self.call('kit_read', '--args', '@' + path),
                       f'tureen: The arguments in {path} are more than 100 bytes, the most a call can carry.\n')
            stdin = io.TextIOWrapper(io.BytesIO(b'{"a": "' + b'x' * 200 + b'"}'))
            self.check(self.call('kit_read', '--args', '-', stdin=stdin),
                       'tureen: The arguments in standard input are more than 100 bytes')

    def test_text_that_is_not_utf_8_is_refused(self):
        path = os.path.join(BASES[0], 'latin.json')
        Path(path).write_bytes(b'{"a": "\xff"}')
        self.check(self.call('kit_read', '--args', '@' + path), 'tureen: The arguments are not UTF-8 text: ')
        for given in ('{"a": "\udcff"}', '{"a": "\\ud800"}', '{"\\udc00": 1}'):
            with self.subTest(given=given):
                self.check(self.call('kit_read', '--args', given), 'tureen: The arguments are not UTF-8 text: ')

    def test_arguments_nested_too_deep_are_refused(self):
        deep = '{"a": ' * 40 + '1' + '}' * 40
        self.check(self.call('kit_read', '--args', deep), 'tureen: The arguments nest more than 32 deep.\n')
        self.check(self.call('kit_read', '--args', '{"a": ' + '[' * 100000 + ']' * 100000 + '}'),
                   'tureen: The arguments nest more than 32 deep.\n')

    def test_args_given_twice_is_bad_arguments(self):
        status, out, err = self.call('kit_read', '--args', '{}', '--args', '{}')
        self.assertEqual((status, out), (statuses.USAGE, ''))
        self.assertTrue(err.endswith('tureen: --args may be given only once.\n'), err)

    def test_standard_input_is_not_read_when_the_options_are_wrong(self):
        class Unread(io.StringIO):
            def read(self, *args):
                raise AssertionError('standard input was read')
        self.check(self.call('kit_read', '--args', '-', '--yes', 'execute', stdin=Unread()),
                   'tureen: --yes execute is not allowed')

    def test_a_call_that_cannot_be_written_fails_with_words(self):
        err = io.StringIO()
        service = Service(VERSION, Output(io.StringIO(), err))
        service._engine = object()

        def make(_engine):
            raise ValueError('A message of 20000000 bytes is over the limit of 16777216')
        with self.assertRaises(Failed) as caught:
            service.call(make)
        self.assertEqual(caught.exception.status, statuses.FAILED)
        self.assertEqual(err.getvalue(), 'tureen: The request could not be sent: A message of 20000000 bytes is over '
                                         'the limit of 16777216\n')

    def test_an_error_nothing_caught_is_one_line_and_the_traceback_only_when_asked_for(self):
        def boom(_arguments, _service):
            logging.getLogger('src.engine.reader').warning('Run x: the reader stops: %s', 'why')
            raise RuntimeError('boom')
        with patch('src.cli.tools.list_tools', boom):
            self.assertEqual(run(['tools', 'list']), (statuses.FAILED, '', 'tureen: Something went wrong that Tureen '
                                                                           'did not expect: RuntimeError: boom\n'))
            with patch.dict(os.environ, {'TUREEN_DEBUG': '1'}):
                status, out, err = run(['tools', 'list'])
        self.assertEqual((status, out), (statuses.FAILED, ''))
        lines = err.splitlines()
        self.assertEqual(lines[0], 'tureen: warning: src.engine.reader: Run x: the reader stops: why')
        self.assertEqual(lines[1], 'tureen: Something went wrong that Tureen did not expect: RuntimeError: boom')
        self.assertEqual(lines[2], 'Traceback (most recent call last):')


class StatusTests(unittest.TestCase):
    def test_each_ending_has_the_status_of_the_command_lines_table(self):
        table = {(rec.COMPLETED, None): 0, (rec.CANCELED, None): 130, (rec.REJECTED, None): 2,
                 (rec.FAILED, names.REFUSED): 3, (rec.FAILED, names.NOBODY): 3, (rec.FAILED, names.REJECTED): 3,
                 (rec.FAILED, names.UNANSWERED): 3, (rec.FAILED, names.LIMIT): 4, (rec.FAILED, names.INVALID): 2,
                 (rec.FAILED, names.ERROR): 1, (rec.FAILED, None): 1, (rec.FAILED, 'a-later-code'): 1,
                 (rec.AUTH_REQUIRED, None): 3, (rec.INPUT_REQUIRED, None): 3, (rec.WORKING, None): 5, (None, None): 5}
        for (state, code), status in table.items():
            with self.subTest(state=state, code=code):
                self.assertEqual(runner.status_of(state, code), status)
        self.assertEqual(set(names.CODES), {code for _state, code in table if code in names.CODES})

    def test_the_codes_are_the_tool_runs(self):
        from src import tool_run
        self.assertEqual((tool_run.REFUSED, tool_run.NOBODY, tool_run.REJECTED, tool_run.UNANSWERED, tool_run.LIMIT,
                          tool_run.INVALID, tool_run.ERROR), names.CODES)


class PrinterTests(unittest.TestCase):
    """What the runner prints of events, given them as the reader hands them over."""

    def printer(self, **options):
        self.out, self.err = io.StringIO(), io.StringIO()
        return runner.Printer(Output(self.out, self.err), run_options.Options(**options), True)

    def message(self, printer, *pieces, role='assistant', message_id='m1'):
        printer.take(1, {'type': ev.TEXT_MESSAGE_START, 'messageId': message_id, 'role': role})
        for piece in pieces:
            if piece is None:
                printer.rejoining()
                continue
            printer.take(None, {'type': ev.TEXT_MESSAGE_CONTENT, 'messageId': message_id, 'delta': piece})
        printer.take(2, {'type': ev.TEXT_MESSAGE_END, 'messageId': message_id})

    def test_the_agents_text_streams_and_ends_with_a_line_break(self):
        printer = self.printer()
        self.message(printer, 'Hel', 'lo')
        self.assertEqual(self.out.getvalue(), 'Hello')
        printer.finish_answer(None)
        self.assertEqual((self.out.getvalue(), self.err.getvalue()), ('Hello\n', ''))

    def test_joined_again_an_open_message_gives_only_what_is_new(self):
        printer = self.printer()
        self.message(printer, 'Hel', None, 'Hello', ' there', None)
        printer.finish_answer(None)
        self.assertEqual(self.out.getvalue(), 'Hello there\n')
        printer = self.printer(json=True)
        self.message(printer, 'Hel', None, 'Hel', 'lo')
        pieces = [json.loads(line).get('delta') for line in self.out.getvalue().splitlines()]
        self.assertEqual(pieces, [None, 'Hel', 'lo', None])

    def test_without_streaming_the_answer_comes_whole_at_the_end_and_a_users_message_never(self):
        printer = self.printer(stream=False)
        self.message(printer, 'Said by the user', role='user', message_id='u1')
        self.message(printer, 'One', message_id='m1')
        self.message(printer, 'Two\n', message_id='m2')
        self.assertEqual(self.out.getvalue(), '')
        printer.finish_answer(None)
        self.assertEqual(self.out.getvalue(), 'One\nTwo\n')

    def test_trace_prints_reasoning_and_calls_on_standard_error(self):
        printer = self.printer(trace=True)
        printer.take(1, {'type': ev.REASONING_MESSAGE_START, 'messageId': 'r1', 'role': 'reasoning'})
        printer.take(None, {'type': ev.REASONING_MESSAGE_CONTENT, 'messageId': 'r1', 'delta': 'Thinking it over'})
        printer.take(2, {'type': ev.REASONING_MESSAGE_END, 'messageId': 'r1'})
        printer.take(3, {'type': ev.TOOL_CALL_START, 'toolCallId': 'c1', 'toolCallName': 'kit_read'})
        printer.take(None, {'type': ev.TOOL_CALL_ARGS, 'toolCallId': 'c1', 'delta': '{"key": "a"}'})
        printer.take(4, {'type': ev.TOOL_CALL_END, 'toolCallId': 'c1'})
        printer.take(5, {'type': ev.TOOL_CALL_RESULT, 'messageId': 'r', 'toolCallId': 'c1',
                         'content': [{'type': 'text', 'text': 'found'}]})
        self.message(printer, 'Done')
        self.assertEqual(self.out.getvalue(), 'Done')
        self.assertEqual(self.err.getvalue(), '  Thinking it over\ntureen: Calls kit_read with {"key": "a"}\n'
                                              'tureen: kit_read answered: found\n')
        quiet = self.printer()
        quiet.take(1, {'type': ev.REASONING_MESSAGE_START, 'messageId': 'r1', 'role': 'reasoning'})
        quiet.take(None, {'type': ev.REASONING_MESSAGE_CONTENT, 'messageId': 'r1', 'delta': 'Thinking'})
        self.assertEqual(self.err.getvalue(), '')

    def test_a_closed_standard_output_is_noticed_and_written_to_no_more(self):
        class Closed(io.StringIO):
            def write(self, text):
                raise BrokenPipeError()
        printer = runner.Printer(Output(Closed(), io.StringIO()), run_options.Options(), True)
        self.message(printer, 'Hello')
        self.assertTrue(printer.broken)


if __name__ == '__main__':
    unittest.main()
