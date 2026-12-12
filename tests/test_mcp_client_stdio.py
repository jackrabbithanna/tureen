"""Tureen's connection to an outside MCP server over stdio (step 6, WP-151), against the scripted server
(`mcp_server_script.py`): its start and its time limit, a command not found, a crash with calls waiting, each stage of
the ending, the environment a server is given, its log, a close during a start, a write stuck on a server that does not
read, a flood of a server's requests, and, in a daemon of the tests' own, a server's own child left to be reaped and
every server ended as the daemon stops.

The waits are generous where a slow machine must start Python in time, and short only where they are meant to run
out. Every server a test starts ends by itself at its script's `life`, and every child of one at its own; the tests end
their connections, and look at the end that no process of theirs is left.
"""
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path

import mcp_schema
import test_daemon
from engine_kind import until
from host_kit import MemoryKeys
from src import mcp_servers
from src.engine import attach as attaching
from src.engine import reaper, wire
from src.engine.connection import Connection, hello
from src.mcp import client, jsonrpc

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'tests' / 'mcp_server_script.py'
LIFE = 30.0
WAIT = 20.0
START = 20.0
# The ending's waits where a server is expected to go at the first stage: generous, and not waited out when it goes.
ENDING = (5.0, 5.0)
STARTED: list = []  # every server's process and child, to be seen gone at the end


def gone(pid) -> bool:
    """Ended and reaped: no such process at all (a zombie is not gone)."""
    return not os.path.exists(f'/proc/{pid}')


def tearDownModule():
    end = time.monotonic() + LIFE + 5
    while time.monotonic() < end and not all(gone(pid) for pid in STARTED):
        time.sleep(0.1)
    left = [pid for pid in STARTED if not gone(pid)]
    assert not left, f'Processes left running: {left}'


class StdioCase(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix='tmcp')
        self.addCleanup(shutil.rmtree, self.folder, True)

    def path(self, name: str) -> str:
        return os.path.join(self.folder, name)

    def row(self, script: dict, **fields) -> dict:
        script = dict({'life': LIFE, 'record': self.path('record')}, **script)
        # The first form remembered (WP-152), so that a start is the one exchange `initialize`.
        return dict({'id': str(uuid.uuid4()), 'name': 'scripted', 'transport': 'stdio', 'command': sys.executable,
                     'arguments': [str(SCRIPT), json.dumps(script)], 'working_folder': None, 'environment': {},
                     'start_seconds': None, 'protocol_form': jsonrpc.LATEST, 'protocol_probed_at': time.time()},
                    **fields)

    def connection(self, script: dict, row=None, **options) -> client.Connection:
        options = dict({'ending': ENDING, 'kill_seconds': 5.0, 'start_seconds': START}, **options)
        made = client.Connection(row or self.row(script), self.folder, version='0.0-test', **options)
        self.addCleanup(self.ended, made)
        return made

    def start(self, script: dict, **options) -> client.Connection:
        made = self.connection(script, **options).start()
        STARTED.append(made.pid)
        return made

    def ended(self, made: client.Connection):
        made.close()
        if made.pid is not None:
            until(lambda: gone(made.pid), WAIT, 'The server was left running')
        for thread in made._threads:
            self.assertFalse(thread.is_alive(), thread.name)

    def holder(self, **options) -> client.Servers:
        servers = client.Servers(self.folder, version='0.0-test', **dict({'ending': ENDING, 'kill_seconds': 5.0},
                                                                          **options))
        self.addCleanup(servers.end_all)
        return servers

    def recorded(self) -> list:
        try:
            with open(self.path('record'), encoding='utf-8') as file:
                return [json.loads(line) for line in file if line.strip()]
        except FileNotFoundError:
            return []

    def logged(self, made: client.Connection) -> str:
        with open(client.log_path(self.folder, made.id), encoding='utf-8', errors='replace') as file:
            return file.read()


class StartTests(StdioCase):
    def test_a_start_makes_the_first_exchange_and_requests_are_answered(self):
        made = self.start({})
        self.assertEqual(made.result['protocolVersion'], jsonrpc.LATEST)
        self.assertEqual(made.request('ping', seconds=WAIT), {})
        self.assertEqual(made.close(), reaper.Ended(0, reaper.INPUT))
        first, initialized, ping = self.recorded()
        mcp_schema.check(first, 'InitializeRequest')
        mcp_schema.check(initialized, 'InitializedNotification')
        mcp_schema.check(ping, 'PingRequest')
        self.assertEqual(first['params']['clientInfo'], {'name': 'tureen', 'version': '0.0-test'})

    def test_a_start_that_runs_out_of_time_fails_and_its_process_is_ended(self):
        made = self.connection({'answers': {'initialize': {'hang': True}}}, start_seconds=3.0)
        began = time.monotonic()
        with self.assertRaises(client.StartFailed) as raised:
            made.start()
        STARTED.append(made.pid)
        self.assertGreaterEqual(time.monotonic() - began, 3.0)
        self.assertLess(time.monotonic() - began, 3.0 + ENDING[0] + 3.0)
        self.assertEqual(str(raised.exception), 'The server scripted did not finish starting within 3 seconds.')
        self.assertEqual(made.ended.stage, reaper.INPUT)
        until(lambda: gone(made.pid), WAIT, 'The server was left running')
        self.assertFalse(made.alive)

    def test_a_command_not_found_names_the_path_searched(self):
        searched = f'{self.folder}/nothing:{self.folder}/nor-here'
        made = self.connection({}, row=self.row({}, command='tureen-no-such-server'),
                               environ={'PATH': searched, 'HOME': self.folder})
        with self.assertRaises(client.StartFailed) as raised:
            made.start()
        self.assertEqual(str(raised.exception),
                         f'The command tureen-no-such-server was not found. The PATH searched was {searched}.')
        self.assertIsNone(made.pid)

    def test_an_empty_or_relative_entry_of_the_path_is_not_searched(self):
        # A program in the daemon's own folder, which an empty entry or `.` would find.
        here = self.path('here')
        os.makedirs(here)
        program = os.path.join(here, 'tureen-here')
        Path(program).write_text('#!/bin/sh\nexit 0\n')
        os.chmod(program, 0o755)
        was = os.getcwd()
        os.chdir(here)
        self.addCleanup(os.chdir, was)
        for searched in ('', ':', '.', f'.:{self.folder}/nothing', 'here'):
            with self.subTest(path=searched):
                made = self.connection({}, row=self.row({}, command='tureen-here'), environ={'PATH': searched})
                with self.assertRaises(client.StartFailed):
                    made.start()
                self.assertIsNone(made.pid)

    def test_a_folder_that_is_not_there_is_said(self):
        made = self.connection({}, row=self.row({}, working_folder=self.path('missing')))
        with self.assertRaises(client.StartFailed) as raised:
            made.start()
        self.assertIn(self.path('missing'), str(raised.exception))

    def test_a_server_that_writes_only_lines_that_are_not_messages_fails_its_start(self):
        made = self.connection({'stdout': ['Server ready on stdio', '{"not": "rpc"'], 'long': 4096,
                                'answers': {'initialize': {'hang': True}}}, start_seconds=3.0, line_limit=1024)
        with self.assertRaises(client.StartFailed) as raised:
            made.start()
        STARTED.append(made.pid)
        self.assertIn('wrote only lines that are not JSON-RPC messages', str(raised.exception))
        self.assertEqual(made.bad_lines, 3)
        logged = self.logged(made)
        self.assertIn("is not a JSON-RPC message: b'Server ready on stdio'", logged)
        self.assertIn('a line over the limit of 1024 bytes', logged)

    def test_lines_that_are_not_messages_are_counted_and_the_server_still_answered(self):
        made = self.start({'stdout': ['banner'], 'long': 4096}, line_limit=1024)
        self.assertEqual(made.request('ping', seconds=WAIT), {})
        self.assertEqual(made.bad_lines, 2)

    def test_a_secret_value_comes_from_the_keyring_and_none_starts_without_it(self):
        keys = MemoryKeys()
        row = self.row({'environ': self.path('environ')}, environment={'TOKEN': {'secret': True}})
        for refusing, words in (('locked', 'The keyring is locked or could not be reached, so the secret value '
                                           'TOKEN of the server scripted could not be read; the server was not '
                                           'started.'),
                                (None, 'The secret value TOKEN of the server scripted is not in the keyring; the '
                                       'server was not started.')):
            with self.subTest(refusing=refusing):
                keys.refusing = refusing
                with self.assertRaises(client.StartFailed) as raised:
                    self.connection({}, row=row, secrets=keys).start()
                self.assertEqual(str(raised.exception), words)
        keys.server_secrets[(row['id'], 'environment', 'TOKEN')] = 'kept-secret'
        made = self.connection({}, row=row, secrets=keys).start()
        STARTED.append(made.pid)
        with open(self.path('environ'), encoding='utf-8') as file:
            self.assertEqual(json.load(file)['TOKEN'], 'kept-secret')
        made.close()
        self.assertNotIn('kept-secret', self.logged(made))


class SlowKeys(MemoryKeys):
    """A keyring that answers only once `opened` is set, saying when it was asked (`asked`)."""

    def __init__(self):
        super().__init__()
        self.asked, self.opened = threading.Event(), threading.Event()

    def server_secret(self, server_id, part, name, cancellable=None):
        self.asked.set()
        self.opened.wait(WAIT)
        return 'a value'


class EndedWhileStartingTests(StdioCase):
    def starting(self, servers, row):
        raised: list = []

        def start():
            try:
                servers.connection(row)
            except client.ClientError as error:
                raised.append(error)
        thread = threading.Thread(target=start)
        thread.start()
        self.addCleanup(thread.join, WAIT)
        return thread, raised

    def test_a_server_ended_before_its_launch_is_never_launched(self):
        keys = SlowKeys()
        servers = self.holder()
        servers.secrets = keys
        row = self.row({}, environment={'TOKEN': {'secret': True}})
        thread, raised = self.starting(servers, row)
        self.assertTrue(keys.asked.wait(WAIT))
        connection = servers._live[row['id']]
        self.assertEqual(servers.end_all(), {row['id']: None})
        keys.opened.set()
        thread.join(WAIT)
        self.assertEqual([str(error) for error in raised], ['The connection to the server scripted was closed.'])
        self.assertIsNone(connection.pid, 'A server was launched after it was ended')
        self.assertEqual(self.recorded(), [])

    def test_a_server_ended_during_its_handshake_is_ended_and_its_threads_stop(self):
        servers = self.holder()
        row = self.row({'answers': {'initialize': {'hang': True}}})
        thread, raised = self.starting(servers, row)
        until(lambda: self.recorded(), WAIT, 'The handshake was not sent')
        connection = servers._live[row['id']]
        STARTED.append(connection.pid)
        self.assertEqual(servers.end(row['id']), reaper.Ended(0, reaper.INPUT))
        thread.join(WAIT)
        self.assertEqual([str(error) for error in raised], ['The connection to the server scripted was closed.'])
        until(lambda: gone(connection.pid), WAIT, 'The server was left running')
        until(lambda: not any(thread.is_alive() for thread in connection._threads), WAIT, 'Its threads were left')


class EnvironmentTests(StdioCase):
    def test_a_server_is_given_the_six_names_and_its_rows_values_and_nothing_else(self):
        # The row's PATH, unlike the daemon's, holds a folder with the program in it: it is searched, and it wins.
        own = self.path('bin')
        os.makedirs(own)
        program = os.path.join(own, 'tureen-scripted')
        Path(program).write_text(f'#!{sys.executable}\nimport runpy\nrunpy.run_path({str(SCRIPT)!r}, run_name="__main__")\n')
        os.chmod(program, 0o755)
        daemons = {'HOME': self.folder, 'PATH': os.environ.get('PATH', os.defpath), 'SHELL': '/bin/sh',
                   'TERM': 'dumb', 'USER': 'someone', 'LOGNAME': 'someone', 'OPENAI_API_KEY': 'a provider key',
                   'XDG_RUNTIME_DIR': self.folder, 'LD_PRELOAD': '', 'PYTHONPATH': str(ROOT)}
        rows = f'{own}:{daemons["PATH"]}'
        row = self.row({'environ': self.path('environ')}, command='tureen-scripted',
                       environment={'NOTES_MODE': 'read', 'PATH': rows})
        row['arguments'] = row['arguments'][1:]  # the program is the script
        with self.assertRaises(client.StartFailed):  # not in the daemon's own PATH
            self.connection({}, row=dict(row, environment={}), environ=daemons).start()
        made = self.connection({}, row=row, environ=daemons).start()
        STARTED.append(made.pid)
        with open(self.path('environ'), encoding='utf-8') as file:
            found = json.load(file)
        # Python itself sets LC_CTYPE in a C locale (PEP 538); it is not the daemon's.
        found.pop('LC_CTYPE', None)
        expected = {name: daemons[name] for name in client.PASSED}
        expected.update(NOTES_MODE='read', PATH=rows)
        self.assertEqual(found, expected)

    def test_a_row_may_not_set_what_changes_the_program_and_may_set_its_path(self):
        for name in ('LD_PRELOAD', 'PYTHONPATH', 'NODE_OPTIONS', 'LD_LIBRARY_PATH', 'BASH_ENV'):
            with self.subTest(name=name):
                with self.assertRaises(mcp_servers.ServerRefused) as raised:
                    mcp_servers.check({'name': 'web', 'transport': 'stdio', 'command': 'x',
                                       'environment': {name: '/tmp/x'}})
                self.assertEqual(raised.exception.field, 'environment')
                self.assertEqual(str(raised.exception),
                                 f'{name} changes which program a server runs, so a server may not be given it.')
        made = mcp_servers.check({'name': 'web', 'transport': 'stdio', 'command': 'x',
                                  'environment': {'PATH': '/opt/bin', 'NOTES_MODE': 'read'}})
        self.assertEqual(made['environment'], {'PATH': '/opt/bin', 'NOTES_MODE': 'read'})


class ExchangeTests(StdioCase):
    def test_a_crash_fails_every_waiting_call_with_one_error_that_says_so(self):
        made = self.start({'answers': {'slow/one': {'hang': True}, 'slow/two': {'hang': True},
                                       'tools/call': {'exit': 3}}})
        failed: list = []

        def call(method):
            try:
                made.request(method, seconds=WAIT)
            except client.ClientError as error:
                failed.append(error)
        threads = [threading.Thread(target=call, args=(method,)) for method in ('slow/one', 'slow/two')]
        for thread in threads:
            thread.start()
        until(lambda: len(made.requests) == 2, WAIT, 'The calls were not sent')
        until(lambda: len(self.recorded()) == 4, WAIT, 'The calls were not read')
        call('tools/call')
        for thread in threads:
            thread.join(WAIT)
        self.assertEqual(len(failed), 3)
        self.assertTrue(all(error is failed[0] for error in failed))
        self.assertIsInstance(failed[0], client.ConnectionLost)
        self.assertEqual(str(failed[0]), 'The server scripted ended unexpectedly (exit status 3); its waiting calls '
                                         'failed.')
        with self.assertRaises(client.ConnectionLost) as raised:
            made.request('ping', seconds=WAIT)
        self.assertIs(raised.exception, failed[0])
        self.assertFalse(made.alive)
        until(lambda: gone(made.pid), WAIT, 'The server was left running')

    def test_a_request_out_of_time_is_cancelled(self):
        made = self.start({'answers': {'slow': {'hang': True}}})
        with self.assertRaises(client.RequestTimedOut) as raised:
            made.request('slow', seconds=0.5)
        self.assertEqual(str(raised.exception), 'The server scripted did not answer slow within 0.5 seconds.')
        self.assertEqual(made.request('ping', seconds=WAIT), {})
        cancelled = [line for line in self.recorded() if line.get('method') == 'notifications/cancelled']
        self.assertEqual(len(cancelled), 1)
        mcp_schema.check(cancelled[0], 'CancelledNotification')

    def test_a_write_stuck_on_a_server_that_does_not_read_keeps_no_other_call_past_its_time(self):
        made = self.start({'answers': {'block': {'deaf': True}}}, ending=(1.0, 5.0))
        self.assertEqual(made.request('block', seconds=WAIT), {})
        stuck: list = []

        def flood():
            try:
                made.notify('notifications/message', {'data': 'x' * (4 * 1024 * 1024)}, seconds=LIFE)
            except client.ClientError as error:
                stuck.append(error)
        writer = threading.Thread(target=flood)
        writer.start()
        self.addCleanup(writer.join, WAIT)
        until(lambda: made._write_lock.locked(), WAIT, 'The write was not under way')
        time.sleep(0.5)  # the pipe is full and the write waits
        self.assertTrue(writer.is_alive())
        began = time.monotonic()
        with self.assertRaises(client.RequestTimedOut) as raised:
            made.request('ping', seconds=2.0)
        self.assertLess(time.monotonic() - began, 2.0 + 1.5)
        self.assertEqual(str(raised.exception), 'The server scripted did not answer ping within 2 seconds.')
        self.assertEqual(made.close(), reaper.Ended(-signal.SIGTERM, reaper.TERMINATE))
        writer.join(WAIT)
        self.assertEqual([type(error) for error in stuck], [client.ConnectionLost])

    def test_an_error_progress_and_the_servers_own_requests(self):
        made = self.start({'answers': {'tools/call': {'progress': [{'progress': 1}, {'progress': 2, 'total': 2}],
                                                      'result': {'content': []}},
                                       'tools/list': {'error': {'code': -32602, 'message': 'No such cursor'}}},
                           'ask': [{'method': 'ping'}, {'method': 'roots/list'}]})
        seen: list = []
        self.assertEqual(made.request('tools/call', {'name': 'x'}, WAIT, progress=seen.append), {'content': []})
        self.assertEqual([params['progress'] for params in seen], [1, 2])
        with self.assertRaises(client.RemoteError) as raised:
            made.request('tools/list', seconds=WAIT)
        self.assertEqual((raised.exception.code, str(raised.exception)), (-32602, 'No such cursor'))
        until(lambda: len([line for line in self.recorded() if 'method' not in line]) == 2, WAIT, 'Not answered')
        answers = {line['id']: line for line in self.recorded() if 'method' not in line}
        self.assertEqual(answers['asked-0']['result'], {})
        self.assertEqual(answers['asked-1']['error']['code'], -32601)
        mcp_schema.check(answers['asked-0'], 'JSONRPCResultResponse')
        mcp_schema.check(answers['asked-1'], 'JSONRPCErrorResponse')

    def test_a_flood_of_the_servers_requests_starts_no_unbounded_threads(self):
        count = 400
        made = self.start({'ask': [{'method': 'roots/list'} for _number in range(count)]})
        # This connection's own threads alone: those another test left ending in this process are not counted.
        prefix = f'TureenMcp-{made.name}-'
        most = [0]
        sampling = threading.Event()

        def sample():
            while not sampling.is_set():
                most[0] = max(most[0], sum(1 for thread in threading.enumerate() if thread.name.startswith(prefix)))
                time.sleep(0.001)
        sampler = threading.Thread(target=sample)
        sampler.start()
        try:
            until(lambda: len([line for line in self.recorded() if 'method' not in line]) + made.dropped == count,
                  WAIT, 'Not every request was answered, refused or dropped')
        finally:
            sampling.set()
            sampler.join(WAIT)
        # The connection's three threads and the answers it runs at once, each of which may be seen once more as it
        # ends beside the one that took its place: far below the flood, whatever the machine's load.
        self.assertLessEqual(most[0], 3 + 2 * client.INCOMING_MOST)
        self.assertGreater(most[0], 0)
        self.assertTrue(made.alive)


class EndingTests(StdioCase):
    def test_each_stage_of_the_ending(self):
        for script, ending, ended in (({}, ENDING, reaper.Ended(0, reaper.INPUT)),
                                      ({'ignore_close': True}, (1.0, 5.0),
                                       reaper.Ended(-signal.SIGTERM, reaper.TERMINATE)),
                                      ({'ignore_close': True, 'ignore_term': True}, (1.0, 1.0),
                                       reaper.Ended(-signal.SIGKILL, reaper.KILL))):
            with self.subTest(script=script):
                made = self.start(script, ending=ending)
                began = time.monotonic()
                self.assertEqual(made.close(), ended)
                waited = {reaper.INPUT: 0, reaper.TERMINATE: 1, reaper.KILL: 2}[ended.stage]
                self.assertGreaterEqual(time.monotonic() - began, sum(ending[:waited]))
                until(lambda: gone(made.pid), WAIT, 'The server was left running')
                self.assertIn(f'process {made.pid} ended', self.logged(made))

    def test_its_standard_error_is_in_its_log(self):
        made = self.start({'stderr': ['Starting the notes server', 'Listening on stdio']})
        until(lambda: 'Listening on stdio' in self.logged(made), WAIT, 'Standard error was not logged')
        made.close()
        logged = self.logged(made)
        self.assertIn('Starting the notes server\nListening on stdio\n', logged)
        self.assertEqual(os.stat(client.log_path(self.folder, made.id)).st_mode & 0o777, 0o600)

    def test_a_log_is_bounded(self):
        kept = client.ServerLog(self.path('logs/one.log'), most=100)
        for number in range(5):
            kept.write(f'{number}'.encode() * 60)
        kept.close()
        self.assertLessEqual(os.path.getsize(self.path('logs/one.log')), 100)
        self.assertLessEqual(os.path.getsize(self.path('logs/one.log.1')), 100)
        self.assertEqual(Path(self.path('logs/one.log')).read_bytes(), b'4' * 60)

    def test_the_holder_starts_a_crashed_server_afresh_at_its_next_use(self):
        servers = self.holder()
        row = self.row({'answers': {'tools/call': {'exit': 3}}})
        first = servers.connection(row)
        STARTED.append(first.pid)
        self.assertIs(servers.connection(row), first)
        with self.assertRaises(client.ConnectionLost):
            first.request('tools/call', seconds=WAIT)
        until(lambda: gone(first.pid), WAIT, 'The crashed server was not reaped')
        again = servers.connection(row)
        STARTED.append(again.pid)
        self.assertNotEqual(again.pid, first.pid)
        self.assertEqual(servers._starting, {})
        self.assertEqual(servers.end_all(), {row['id']: reaper.Ended(0, reaper.INPUT)})
        with self.assertRaises(client.ConnectionLost):
            servers.connection(row)

    def test_the_holder_ends_every_server_side_by_side(self):
        # Three servers that stay when their input closes: each takes the whole first wait, so one after another
        # would take three of them.
        first = 2.0
        servers = self.holder(ending=(first, 5.0))
        made = [servers.connection(self.row({'ignore_close': True})) for _number in range(3)]
        STARTED.extend(connection.pid for connection in made)
        began = time.monotonic()
        endings = servers.end_all()
        took = time.monotonic() - began
        self.assertGreaterEqual(took, first)
        self.assertLess(took, 2 * first + 1.0, 'Not ended side by side')
        self.assertEqual({key: value.stage for key, value in endings.items()},
                         {connection.id: reaper.TERMINATE for connection in made})


class PiecesTests(unittest.TestCase):
    def test_a_line_over_the_limit_is_left_out_and_the_next_taken(self):
        lines = wire.LineReader(8, skip=True)
        self.assertEqual(lines.feed(b'one\n0123456789'), [b'one'])
        self.assertTrue(lines.partial)
        self.assertEqual(lines.feed(b'abc'), [])
        self.assertEqual(lines.feed(b'def\ntwo\nxxxxxxxxxxxx\nthree\n'), [b'two', b'three'])
        self.assertEqual(lines.skipped, 2)
        self.assertFalse(lines.failed)
        strict = wire.LineReader(8)
        self.assertEqual(strict.feed(b'one\n0123456789\ntwo\n'), [b'one'])
        self.assertTrue(strict.failed)

    def test_the_client_loads_no_glib(self):
        code = ('import sys; import src.mcp.client; '
                'sys.exit(any(name.startswith("gi") for name in sys.modules))')
        result = subprocess.run([sys.executable, '-c', code], cwd=ROOT, capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_the_status_of_a_process_that_did_not_end(self):
        self.assertEqual(client.status_words(None), 'did not end')
        self.assertEqual(client.status_words(3), 'exit status 3')
        self.assertEqual(client.status_words(-9), 'signal 9')


def parent_of(pid):
    try:
        return int(Path(f'/proc/{pid}/stat').read_text().rsplit(')', 1)[1].split()[1])
    except (OSError, IndexError, ValueError):
        return None  # gone already


class DaemonTests(test_daemon.DaemonCase):
    """In a daemon of the tests' own, which adopts orphans: a server's own child is not signalled and is reaped when it
    ends; every server is ended as the daemon stops."""

    def script(self, **script) -> dict:
        return dict({'life': LIFE}, **script)

    def test_a_servers_own_child_is_not_signalled_and_is_reaped_when_it_ends(self):
        daemon = self.attach(grace=5.0)
        found = self.state(daemon)
        pid, reaped = found['pid'], found['reaped']
        marks = {'pid': os.path.join(self.base, 'child.pid'), 'ended': os.path.join(self.base, 'child.ended')}
        server = 'with-child'
        # A server that stays on its input's close and on SIGTERM, so the ending goes to SIGKILL; its child holds its
        # output open, as `npx`'s `node` does, and ends by itself well after.
        started = daemon.call('test/mcpStart', {'id': server, 'ending': [1.0, 1.0], 'script': self.script(
            ignore_close=True, ignore_term=True, child=dict(marks, life=10.0, inherit=True))}, WAIT)
        STARTED.append(started['pid'])
        until(lambda: os.path.exists(marks['pid']) and Path(marks['pid']).read_text(), WAIT, 'No child')
        child = int(Path(marks['pid']).read_text())
        STARTED.append(child)
        ended = daemon.call('test/mcpEnd', {'id': server}, WAIT)
        self.assertEqual(ended, {'code': -signal.SIGKILL, 'stage': reaper.KILL})
        self.assertIn(parent_of(child), (pid, None), 'The child was not adopted by the daemon')
        until(lambda: gone(child), WAIT, 'The child was not reaped as it ended')
        self.assertEqual(Path(marks['ended']).read_text(), 'ended', 'The child was signalled, not left to end')
        until(lambda: self.state(daemon)['reaped'] > reaped, WAIT, 'The daemon did not reap the child')
        self.assertIn(f'process {child}, which the server started, was left running', Path(started['log']).read_text())

    def test_a_stop_ends_every_server(self):
        daemon = self.attach(grace=5.0)
        pid = self.state(daemon)['pid']
        started = [daemon.call('test/mcpStart', {'id': server, 'script': self.script(**script)}, WAIT)
                   for server, script in (('plain', {}), ('deaf', {'ignore_close': True}))]
        for found in started:
            STARTED.append(found['pid'])
        # A window of a later version takes the daemon over: it stops as any stop does.
        taker = Connection.open(self.path, hello('taker', '9.9', 'window'))
        self.addCleanup(taker.close)
        taker.call(attaching.EXIT, {'version': '9.9', 'reason': attaching.UPDATE}, WAIT)
        until(lambda: test_daemon.gone(pid), WAIT + 10, 'The daemon did not stop')
        for found in started:
            until(lambda: gone(found['pid']), WAIT, f'The server {found["pid"]} was left running')
        logged = [Path(found['log']).read_text() for found in started]
        self.assertIn('at input', logged[0])
        self.assertIn('at terminate', logged[1])


if __name__ == '__main__':
    unittest.main()
