"""`tureen mcp`: the bridge from an MCP client's standard input and output to the daemon's socket (`cli.bridge`),
run through the real launcher built from `tureen.in` (`test_cli.Launcher`), and the daemon's side of it
(`server._Connection`'s opening, `Counted.bridge`, `EngineService.bridge`).

A stand-in listener the test makes at the launcher's socket answers the opening and echoes every byte back, to show
the relay passes lines both ways unchanged; a real daemon (`daemon_child.py --app --kit`) shows MCP spoken end to end
(each message it writes checked against the specification's schema, `mcp_schema`), the count and the endings. Folders are `test_cli`'s: temporary, and never `/run/user`; every process is ended by its own
process id."""
import json
import os
import queue
import signal
import socket
import subprocess
import sys
import threading
import time
import unittest

import test_cli
from engine_kind import until
from src.cli import bridge, names, statuses
from src.engine import attach as attaching
from src.engine import lock as locks
from src.engine.connection import Connection, hello
from src.engine.names import SETTINGS_CHANGED
import mcp_schema
from src.engine.server import Caller, Methods, Server, Service
from test_cli import ROOT, VERSION, WAIT, Launcher
from test_daemon import signal_exactly


def setUpModule():
    test_cli.BASES.clear()  # a base `test_cli` removed, when it ran first
    test_cli.setUpModule()


def tearDownModule():
    try:
        test_cli.tearDownModule()
    finally:
        test_cli.BASES.clear()


# What the bridge loads of Tureen, through the launcher: itself, the words for a failure, the output, and `attach`
# with the socket's client half it imports; no command, no client, no `gi`.
BRIDGE_MODULES = sorted([
    'tureen', 'tureen.attach_failure', 'tureen.cli', 'tureen.cli.bridge', 'tureen.cli.names', 'tureen.cli.output',
    'tureen.cli.statuses', 'tureen.engine', 'tureen.engine.attach', 'tureen.engine.connection',
    'tureen.engine.errors', 'tureen.engine.events', 'tureen.engine.lock', 'tureen.engine.names', 'tureen.engine.peer',
    'tureen.engine.records', 'tureen.engine.schema', 'tureen.engine.server', 'tureen.engine.wire',
    'tureen.project_models', 'tureen.project_words', 'tureen.settings_descriptors', 'tureen.settings_policy',
    'tureen.skill_choice'])  # the form of a request's `skills` (WP-303), for the records; it loads nothing
NEVER = ('gi', 'gi.repository.GLib', 'gi.repository.Gio', 'jsonschema', 'asyncio', 'argparse', 'tureen.engine.client',
         'tureen.engine.feed', 'tureen.cli.main', 'tureen.cli.service')
INITIALIZE = {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize',
              'params': {'protocolVersion': '2025-11-25', 'capabilities': {},
                         'clientInfo': {'name': 'test', 'version': '1'}}}


def line(message) -> bytes:
    return (json.dumps(message, ensure_ascii=False) + '\n').encode()


class Bridge:
    """`tureen mcp` started as an MCP client starts it: pipes on its three streams. Its standard output is read
    as it comes (`take`), so a long line never fills a pipe."""

    def __init__(self, case: Launcher, *argv):
        self.process = subprocess.Popen([sys.executable, case.launcher, 'mcp', *argv], stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=case.base, env=case.env)
        case.addCleanup(self.end)
        self.out: queue.Queue = queue.Queue()
        self.got = bytearray()
        self.err = b''
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        assert self.process.stdout is not None
        while True:
            data = self.process.stdout.read1(65536)
            if not data:
                self.out.put(None)
                return
            self.out.put(data)

    def send(self, data: bytes):
        assert self.process.stdin is not None
        self.process.stdin.write(data)
        self.process.stdin.flush()

    def take(self, size: int) -> bytes:
        """At least `size` bytes of standard output in all, waited for."""
        end = time.monotonic() + WAIT
        while len(self.got) < size:
            data = self.out.get(timeout=max(0.0, end - time.monotonic()))
            if data is None:
                break
            self.got += data
        return bytes(self.got)

    def lines(self, count: int) -> list:
        end = time.monotonic() + WAIT
        while self.got.count(b'\n') < count:
            data = self.out.get(timeout=max(0.0, end - time.monotonic()))
            if data is None:
                break
            self.got += data
        return [json.loads(each) for each in bytes(self.got).split(b'\n')[:count]]

    def close_input(self):
        assert self.process.stdin is not None
        self.process.stdin.close()

    def ended(self) -> int:
        """The bridge's status once it has ended by itself; everything it wrote is then in `got` and `err`."""
        status = self.process.wait(WAIT)
        while True:
            data = self.out.get(timeout=WAIT)
            if data is None:
                break
            self.got += data
        assert self.process.stderr is not None
        self.err = self.process.stderr.read()
        return status

    def end(self):
        if self.process.poll() is None:
            self.process.kill()  # this test's own child, by its own process id
        self.process.wait(WAIT)
        for stream in (self.process.stdin, self.process.stdout, self.process.stderr):
            if stream is not None:
                try:
                    stream.close()
                except OSError:
                    pass


class StandIn:
    """A listener at the launcher's socket, where a daemon would be: for each connection in turn it reads the
    opening, answers with the next of `answers` (`ACCEPT` for an acceptance naming the data folder, followed by
    `extra`), and, after an acceptance, echoes every byte until the bridge closes its end (`closed`)."""
    ACCEPT = b''

    def __init__(self, case: Launcher, answers: list, extra: bytes = b''):
        os.makedirs(case.runtime, 0o700, exist_ok=True)
        os.makedirs(case.data, 0o700, exist_ok=True)
        open(os.path.join(case.data, locks.DATA_LOCK), 'w').close()
        self.folder = attaching.folder_identity(case.data)
        self.listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.listener.bind(attaching.socket_path(case.runtime))
        self.listener.listen(4)
        self.listener.settimeout(WAIT)
        case.addCleanup(self.listener.close)
        accepted = line({'tureen': 'accepted', 'bridge': 1, 'version': VERSION, 'dataFolder': self.folder}) + extra
        self.answers = [accepted if answer == self.ACCEPT else answer for answer in answers]
        self.openings: list = []
        self.closed = threading.Event()
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()
        case.addCleanup(self.thread.join, WAIT)

    def _serve(self):
        for answer in self.answers:
            try:
                connection = self.listener.accept()[0]
            except OSError:
                return
            with connection:
                connection.settimeout(WAIT)
                held = b''
                while b'\n' not in held:
                    data = connection.recv(65536)
                    if not data:
                        break
                    held += data
                self.openings.append(held)
                connection.sendall(answer)
                if b'"accepted"' not in answer:
                    continue
                try:
                    while data := connection.recv(65536):
                        connection.sendall(data)
                except OSError:
                    return
                self.closed.set()


class RelayTests(Launcher):
    """Against the stand-in: what the bridge sends first, and every byte passed both ways unchanged."""

    def test_lines_go_both_ways_unchanged_and_standard_output_carries_nothing_else(self):
        early = line({'jsonrpc': '2.0', 'method': 'notifications/message', 'params': {'data': 'early'}})
        stand_in = StandIn(self, [StandIn.ACCEPT], early)
        process = Bridge(self)
        sent = [line(INITIALIZE),
                line({'jsonrpc': '2.0', 'id': 'long', 'method': 'tools/call', 'params': {'text': 'x' * 300_000}}),
                line({'jsonrpc': '2.0', 'id': 3, 'method': 'tools/call',
                      'params': {'text': 'Grüße, ハロー, привіт, مرحبا, 🍲   \\n'}}),
                b'not json at all \xc3\xa9\n']
        writer = threading.Thread(target=lambda: [process.send(each) for each in sent], daemon=True)
        writer.start()
        expected = early + b''.join(sent)
        self.assertEqual(process.take(len(expected)), expected)
        writer.join(WAIT)
        process.close_input()
        self.assertEqual(process.ended(), statuses.OK)
        self.assertEqual((bytes(process.got), process.err), (expected, b''))
        self.assertTrue(stand_in.closed.wait(WAIT), 'the bridge did not close its socket')
        self.assertEqual([json.loads(each) for each in stand_in.openings],
                         [{'tureen': 'mcp', 'bridge': 1, 'version': VERSION}])

    def test_a_stopping_daemon_is_tried_again(self):
        stand_in = StandIn(self, [line({'tureen': 'refused', 'reason': attaching.STOPPING, 'message': 'stopping'}),
                                  StandIn.ACCEPT])
        process = Bridge(self)
        process.send(b'{"a": 1}\n')
        self.assertEqual(process.take(9), b'{"a": 1}\n')
        process.close_input()
        self.assertEqual(process.ended(), statuses.OK)
        self.assertEqual(len(stand_in.openings), 2)

    def test_a_daemon_that_does_not_know_the_opening_is_said_and_left_alone(self):
        # An earlier daemon reads the opening as JSON-RPC and refuses it with no id.
        StandIn(self, [line({'jsonrpc': '2.0', 'id': None, 'error': {'code': -32600,
                                                                     'message': 'jsonrpc must be "2.0"'}})])
        process = Bridge(self)
        self.assertEqual(process.ended(), statuses.NO_SERVICE)
        self.assertEqual(bytes(process.got), b'')
        self.assertIn(b'did not take this connection for an MCP client', process.err)
        self.assertNotIn(b'Traceback', process.err)

    def test_an_argument_after_mcp_is_refused(self):
        process = Bridge(self, '--stdio')
        self.assertEqual(process.ended(), statuses.USAGE)
        self.assertEqual(bytes(process.got), b'')
        self.assertIn(b'tureen mcp takes no arguments.', process.err)


class DaemonTests(Launcher):
    """Against a real daemon of the application's kinds, which `Launcher.serve` starts and attaches to."""

    def probe(self) -> Connection:
        """A window of another version, which the daemon does not count, to read its state."""
        made = Connection.open(attaching.socket_path(self.runtime), hello('probe', '9.9-test', 'window'), WAIT)
        self.addCleanup(made.close)
        return made

    def test_the_daemon_speaks_mcp_through_the_launcher_and_the_bridge_is_counted(self):
        self.serve('--kit')
        probe = self.probe()
        self.assertEqual(probe.call('test/state', {}, WAIT)['attached'], 1)
        process = Bridge(self)
        notices: queue.Queue = queue.Queue()
        probe.on(SETTINGS_CHANGED, notices.put)
        process.send(line(INITIALIZE))
        process.send(line({'jsonrpc': '2.0', 'method': 'notifications/initialized'}))
        process.send(b'{"not": json\n')
        process.send(line({'jsonrpc': '2.0', 'id': 'two', 'method': 'tools/list', 'params': {'q': 'Grüße 🍲'}}))
        process.send(line({'jsonrpc': '2.0', 'id': 3, 'method': 'tools/call',
                           'params': {'name': 'kit_read', 'arguments': {'key': 'Grüße 🍲'}}}))
        first, parse, second, third = process.lines(4)
        for message, method in ((first, 'initialize'), (parse, None), (second, 'tools/list'), (third, 'tools/call')):
            mcp_schema.check_answer(message, method)
        self.assertEqual(first['result']['protocolVersion'], '2025-11-25')
        self.assertEqual((first['result']['serverInfo']['name'], first['result']['serverInfo']['version']),
                         ('tureen', VERSION))
        self.assertNotIn('id', parse)
        self.assertEqual(parse['error']['code'], -32700)
        self.assertIn('kit_read', [tool['name'] for tool in second['result']['tools']])
        self.assertEqual((third['id'], third['result']['isError'], third['result']['structuredContent']),
                         (3, False, {'tool': 'kit_read', 'arguments': {'key': 'Grüße 🍲'},
                                     '_tureen': {'note': "kit_read ran\nkit_read [('key', 'Grüße 🍲')]"}}))
        until(lambda: probe.call('test/state', {}, WAIT)['attached'] == 2, WAIT, 'the bridge was not counted')
        # Told nothing of the engine's: a change every other connection hears of does not reach it.
        probe.call('settings/set', {'key': 'approval.wait_seconds', 'value': 60}, WAIT)
        notices.get(timeout=WAIT)
        process.send(line({'jsonrpc': '2.0', 'id': 4, 'method': 'ping'}))
        self.assertEqual(process.lines(5)[4], {'jsonrpc': '2.0', 'id': 4, 'result': {}})
        log = open(os.path.join(self.data, 'daemon.log'), encoding='utf-8').read()
        self.assertIn(f'is a bridge (mcp) of tureen mcp {VERSION}', log)
        # Standard input closed: the bridge ends with 0, and the daemon lets it go.
        process.close_input()
        self.assertEqual(process.ended(), statuses.OK)
        self.assertEqual(process.err, b'')
        until(lambda: probe.call('test/state', {}, WAIT)['attached'] == 1, WAIT, 'the bridge was not let go')

    def test_the_daemon_gone_is_said_with_the_status_for_no_service(self):
        daemon = self.serve()
        process = Bridge(self)
        process.send(line(INITIALIZE))
        process.lines(1)
        signal_exactly(daemon.pid, self.base, signal.SIGTERM)
        self.assertEqual(process.ended(), statuses.NO_SERVICE)
        self.assertEqual(process.err.decode().strip(), 'tureen: The connection to Tureen’s background service was lost.')
        self.assertEqual(bytes(process.got).count(b'\n'), 1)

    def test_with_no_daemon_and_none_to_start_the_failure_is_said_and_nothing_printed(self):
        # The launcher's `@bindir@` holds no launcher, so no daemon can be started.
        process = Bridge(self)
        self.assertEqual(process.ended(), statuses.NO_SERVICE)
        self.assertEqual(bytes(process.got), b'')
        self.assertIn('Tureen’s background service cannot be started'.encode(), process.err)
        self.assertNotIn(b'Traceback', process.err)

    def test_the_bridge_loads_no_gi_and_nothing_of_a_commands_client(self):
        self.serve()
        found = subprocess.run([sys.executable, '-X', 'importtime', self.launcher, 'mcp'], stdin=subprocess.DEVNULL,
                               capture_output=True, text=True, cwd=self.base, env=self.env, timeout=WAIT)
        self.assertEqual(found.returncode, statuses.OK, found.stderr)
        imported = {each.rsplit('|', 1)[1].strip() for each in found.stderr.splitlines() if '|' in each}
        self.assertEqual(sorted(name for name in imported if name == 'tureen' or name.startswith('tureen.')),
                         BRIDGE_MODULES)
        for name in NEVER:
            self.assertNotIn(name, imported)


class Refusing:
    """An MCP side that refuses every request as unknown, and says when it is closed."""

    def __init__(self, send, closed):
        self.send, self.closed = send, closed

    def take(self, line):
        message = json.loads(line)
        if 'method' in message and 'id' in message:
            self.send({'jsonrpc': '2.0', 'id': message['id'], 'error': {'code': -32601, 'message': 'No'}})

    def close(self):
        self.closed.set()


class Opening(Service):
    """A service that takes every bridge, for the server's own tests."""

    def __init__(self):
        self.methods = Methods()
        self.let_go = threading.Event()
        self.closed = threading.Event()

    def bridge(self, opening, marked, pid):
        return Caller('mcp', 'mcp', marked, pid, 'tureen mcp', str(opening.get('version'))), {'bridge': 1}, \
            self.let_go.set

    def mcp(self, caller, send):
        return Refusing(send, self.closed)


class ServerTests(unittest.TestCase):
    def test_a_bridged_connection_is_not_closed_as_silent_and_is_let_go_as_it_closes(self):
        folder = os.path.join(test_cli.BASES[0], 'server')
        service = Opening()
        server = Server(os.path.join(folder, 's.sock'), service, initialize_seconds=0.3).start()
        self.addCleanup(server.stop)
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(WAIT)
            sock.connect(server.path)
            sock.sendall(bridge.opening_line('1.0'))
            reader = sock.makefile('rb')
            self.assertEqual(json.loads(reader.readline()), {'tureen': 'accepted', 'bridge': 1})
            time.sleep(1.0)  # past `initialize_seconds`
            sock.sendall(line({'jsonrpc': '2.0', 'id': 7, 'method': 'initialize', 'params': {}}))
            self.assertEqual(json.loads(reader.readline())['error']['code'], -32601)
            reader.close()
        self.assertTrue(service.let_go.wait(WAIT))
        self.assertTrue(service.closed.wait(WAIT))

    def test_a_service_with_no_bridge_or_no_mcp_side_refuses_and_closes(self):
        plain = Service()
        plain.methods = Methods()
        unserved = Opening()
        unserved.mcp = Service.mcp.__get__(unserved)  # the base's: no MCP side
        for name, service in (('plain', plain), ('unserved', unserved)):
            with self.subTest(service=name):
                server = Server(os.path.join(test_cli.BASES[0], name, 's.sock'), service).start()
                self.addCleanup(server.stop)
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                    sock.settimeout(WAIT)
                    sock.connect(server.path)
                    sock.sendall(bridge.opening_line('1.0'))
                    reader = sock.makefile('rb')
                    self.assertEqual(json.loads(reader.readline())['tureen'], 'refused')
                    self.assertEqual(reader.readline(), b'')
                    reader.close()
        self.assertTrue(unserved.let_go.wait(WAIT))  # what the bridge took is let go


class OpeningTests(unittest.TestCase):
    def test_a_socket_path_the_kernel_cannot_hold_is_refused_at_once_as_a_connection_refuses_it(self):
        with self.assertRaises(ValueError):
            bridge.opening('1.0')('/' + 'x' * 120 + '/tureen.sock', 1.0)


class BranchTests(unittest.TestCase):
    def test_mcp_has_a_branch_of_its_own_read_before_gi(self):
        self.assertEqual(names.branch(['mcp']), names.BRIDGE)
        self.assertEqual(names.branch(['mcp', 'x']), names.BRIDGE)
        self.assertNotIn(names.MCP, names.COMMANDS)
        text = (ROOT / 'src' / 'tureen.in').read_text()
        main = text[text.index("if __name__ == '__main__':"):]
        self.assertLess(main.index('bridge.main('), main.index('import gi'))
        self.assertLess(main.index('bridge.main('), main.index('command.main('))
        self.assertIn("launcher=os.path.join('@bindir@', 'tureen')", main[main.index('bridge.main('):])


if __name__ == '__main__':
    unittest.main()
