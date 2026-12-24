"""The door (step 5's WP-131): an MCP client reaches the daemon only through `tureen mcp`'s opening, and the daemon
gives that connection the `mcp` profile itself (decision 5). Over a real socket (`Server` and `EngineService` of an
engine in this process): the engine's handshake refuses `kind: 'mcp'` in words; a bridged connection is refused every
engine call as unknown, and nothing changes; a marked one may initialize and list the tools and is refused `tools/call`
in words, while an unmarked one's call reaches the tools (WP-132's server). A session's own settings (decision 8): a
command changes a command's session's by each route and is refused a window's, with the reason a command says in its
words; a window changes both. The `mcp` caller in process still runs. Every wait has a deadline."""
import io
import json
import os
import shutil
import socket
import tempfile
import unittest
import uuid

from engine_kind import WAIT
from src.cli import bridge, statuses
from src.cli.output import Output
from src.cli.service import Service, not_commands, not_commands_words
from src.engine import events as ev
from src.engine import names
from src.engine import records as rec
from src.engine.calls import EngineService
from src.engine.client import EngineClient
from src.engine.connection import Connection, hello
from src.engine.errors import ClientNotPermittedError, InvalidParamsError
from src.engine.server import Server
from src.mcp.server import MARKED_WORDS, MarkedConnectionError
from test_engine import TOOL, EngineCase, answer, asking, finishing, user

ANY = {'hostId': None, 'model': None}
SETTINGS = {'overrides': {'limits.max_tool_calls': 40}}
INITIALIZE = {'protocolVersion': '2025-11-25', 'capabilities': {}, 'clientInfo': {'name': 'test', 'version': '1'}}


class Door:
    """A connection as `tureen mcp` opens it: the bridge's opening line, its acceptance, then JSON-RPC lines."""

    def __init__(self, case, path):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        case.addCleanup(self.close)
        self.sock.settimeout(WAIT)
        self.sock.connect(path)
        self.sock.sendall(bridge.opening_line('0.0-test'))
        self.reader = self.sock.makefile('rb')
        self.accepted = json.loads(self.reader.readline())
        self.ids = 0

    def ask(self, method, params=None) -> dict:
        self.ids += 1
        message = {'jsonrpc': '2.0', 'id': self.ids, 'method': method}
        if params is not None:
            message['params'] = params
        self.sock.sendall(json.dumps(message).encode() + b'\n')
        answered = json.loads(self.reader.readline())
        assert answered['id'] == self.ids, answered
        return answered

    def close(self):
        self.reader.close()
        self.sock.close()


class DoorCase(EngineCase):
    def setUp(self):
        self.marked = False
        super().setUp()
        folder = tempfile.mkdtemp(prefix='td')
        self.addCleanup(shutil.rmtree, folder, True)
        self.path = os.path.join(folder, 's')
        server = Server(self.path, EngineService(self.engine, f'unix:{self.path}', '0.0-test'),
                        marks=lambda _sock: self.marked).start()
        self.addCleanup(server.stop)

    def client(self, kind) -> EngineClient:
        made = EngineClient(Connection.open(self.path, hello('test', '0', kind)), profile=names.CLIENT_KINDS[kind])
        self.addCleanup(made.close)
        return made

    def door(self, marked=False) -> Door:
        self.marked = marked
        try:
            made = Door(self, self.path)
        finally:
            self.marked = False
        self.assertEqual(made.accepted['tureen'], names.ACCEPTED)
        return made

    def session(self, origin) -> str:
        context_id = str(uuid.uuid4())
        self.db.runs.create_session(context_id, 'agent', 'Agent', origin=origin)
        return context_id

    def settings_of(self, context_id) -> dict:
        return self.db.runs.get_session(context_id)['settings']


class HandshakeTests(DoorCase):
    def test_the_engine_s_handshake_refuses_mcp_in_words_and_takes_the_other_kinds(self):
        with self.assertRaises(InvalidParamsError) as refused:
            Connection.open(self.path, hello('outside', '1', names.MCP))
        self.assertIn('tureen mcp', refused.exception.message)
        self.assertEqual(refused.exception.data, {'path': ['clientInfo', 'kind']})
        self.assertNotIn(names.MCP, names.CLIENT_KINDS)
        for kind in names.CLIENT_KINDS:
            with self.subTest(kind=kind):
                self.client(kind).list_sessions({})

    def test_the_door_gives_the_mcp_profile(self):
        service = EngineService(self.engine, 'unix:x', '0.0-test')
        caller, _result, ends = service.bridge({'tureen': 'mcp', 'bridge': 1, 'version': '1'}, False, 0)
        self.assertEqual((caller.kind, caller.profile, ends), (names.MCP, names.MCP, None))


class EngineCallTests(DoorCase):
    def test_a_bridged_connection_is_refused_every_engine_call_and_nothing_changes(self):
        window = self.client('window')
        context_id = str(uuid.uuid4())
        self.kinds['tool'].script(context_id, [[asking((ev.QUESTION, 'Which?'))], [finishing]])
        task = window.send(rec.send_params(user(context_id=context_id), TOOL))
        task = self.reach(task['id'], *rec.WAITING)
        asked = self.stored(task['id'])[-1][1]['outcome']['interrupts']
        wait = self.db.settings.resolve('approval.wait_seconds', 'tab')
        runs = self.db.runs.list_runs()[1]
        door = self.door()
        new = str(uuid.uuid4())
        for method, params in (
                ('sessions/list', {}),
                ('settings/set', {'key': 'approval.wait_seconds', 'value': 60}),
                ('sessions/update', {'contextId': context_id, 'settings': SETTINGS, 'title': 'Taken'}),
                ('roles/set', {'name': 'writer', 'hostId': 'a41d', 'model': 'one', 'contextId': context_id}),
                ('SendMessage', answer(task['id'], [ev.resume_entry(asked[0]['id'])], int(task['generation']))),
                ('SendMessage', rec.send_params(user(context_id=new), TOOL)),
                ('CancelTask', {'id': task['id']}),
                ('skills/list', {}),
                ('skills/update', {'place': 'agents', 'name': 'sums', 'on': True}),
                ('skills/remove', {'place': 'library', 'name': 'sums', 'folder': '/nowhere/sums'}),
                ('skills/unpack', {'artifact': '00000000-0000-4000-8000-000000000000', 'name': 'x.zip'}),
                ('skills/fetch', {'address': 'owner/repo'}),
                ('skills/check', {}),
                ('skills/preview', {'id': 'x', 'name': 'sums'}),
                ('skills/install', {'id': 'x', 'skills': [{'name': 'sums', 'scripts': True}]}),
                ('skills/discard', {'id': 'x'}),
                ('skillsmp/status', {}),
                ('skillsmp/setToken', {'clear': True}),
                ('skillsmp/search', {'q': 'sums'}),
                ('daemon/exit', {'version': '9.9', 'reason': 'update'})):
            with self.subTest(method=method):
                self.assertEqual(door.ask(method, params)['error'], {'code': -32601, 'message': f'No method {method}'})
        # The run waits as it did, at its generation; no setting, session or run was made or changed.
        self.assertEqual(self.task(task['id'])['generation'], task['generation'])
        self.assertIn(self.state(task['id']), rec.WAITING)
        self.assertEqual(self.db.settings.resolve('approval.wait_seconds', 'tab'), wait)
        session = self.db.runs.get_session(context_id)
        self.assertEqual(session['settings'], {})
        self.assertNotEqual(session['title'], 'Taken')
        self.assertIsNone(self.db.runs.get_session(new))
        self.assertEqual(self.db.runs.list_runs()[1], runs)
        self.assertEqual(self.db.skills.rows(), [])
        # The window still answers it.
        window.send(answer(task['id'], [ev.resume_entry(asked[0]['id'])], int(task['generation'])))
        self.reach(task['id'], rec.COMPLETED)


class MarkedTests(DoorCase):
    def test_a_marked_bridge_may_initialize_and_list_and_is_refused_a_tool_call_in_words(self):
        marked = self.door(marked=True)
        self.assertIn('protocolVersion', marked.ask('initialize', INITIALIZE)['result'])
        self.assertIn('tools', marked.ask('tools/list')['result'])
        call = {'name': 'echo', 'arguments': {}}
        refused = marked.ask('tools/call', call)['error']
        self.assertEqual(refused, {'code': MarkedConnectionError.code, 'message': MARKED_WORDS,
                                   'data': {'reason': names.MARKED}})
        self.assertEqual(refused['code'], -31050)  # outside JSON-RPC's reserved range, as 2026-07-28 asks
        # An unmarked one's call reaches the tools, where there is none of that name.
        door = self.door()
        door.ask('initialize', INITIALIZE)
        self.assertEqual(door.ask('tools/call', call)['error'], {'code': -32602, 'message': 'Unknown tool: echo'})


class SessionSettingsTests(DoorCase):
    """Decision 8: a window, any session's; a command, a command's session's."""

    ROUTES = (
        ('update_session', lambda context_id: {'contextId': context_id, 'settings': SETTINGS}),
        ('update_session', lambda context_id: {'contextId': context_id, 'settingsChange': {'allowedModels': [ANY]}}),
        ('set_role', lambda context_id: {'name': 'writer', 'hostId': 'a41d', 'model': 'one', 'contextId': context_id}),
        ('clear_role', lambda context_id: {'name': 'writer', 'contextId': context_id}),
        ('set_allowed_models', lambda context_id: {'models': [ANY], 'contextId': context_id}),
    )

    def test_a_command_changes_a_command_s_session_s_settings_and_is_refused_a_window_s(self):
        command = self.client('command')
        cli, window = self.session('cli'), self.session(names.WINDOW)
        self.db.runs.change_session_settings(window, lambda settings: dict(settings, **SETTINGS))
        for call, params in self.ROUTES:
            with self.subTest(call=call, params=sorted(params(cli))):
                getattr(command, call)(params(cli))
                with self.assertRaises(ClientNotPermittedError) as refused:
                    getattr(command, call)(params(window))
                self.assertEqual(refused.exception.data, {'reason': names.NOT_COMMANDS})
                self.assertTrue(not_commands(refused.exception))
        self.assertEqual(self.settings_of(cli), {**SETTINGS, 'allowedModels': [ANY]})
        self.assertEqual(self.settings_of(window), SETTINGS)
        # Nothing else of the update is made when its settings are refused.
        with self.assertRaises(ClientNotPermittedError):
            command.update_session({'contextId': window, 'title': 'Renamed', 'settings': {}})
        self.assertEqual(self.db.runs.get_session(window)['title'], 'Agent')
        # A command may still rename a window's session, as before.
        self.assertEqual(command.update_session({'contextId': window, 'title': 'Renamed'})['title'], 'Renamed')

    def test_a_command_s_starting_message_gives_the_session_it_makes_its_settings(self):
        command = self.client('command')
        context_id = str(uuid.uuid4())
        self.kinds['tool'].script(context_id, [[finishing]])
        message = user(context_id=context_id)
        message['metadata'] = rec.start_metadata(session_settings=SETTINGS)
        self.reach(command.send(rec.send_params(message, TOOL))['id'], rec.COMPLETED)
        self.assertEqual(self.db.runs.get_session(context_id)['origin'], 'cli')
        self.assertEqual(self.settings_of(context_id), SETTINGS)
        command.update_session({'contextId': context_id, 'settings': {}})
        self.assertEqual(self.settings_of(context_id), {})

    def test_a_window_changes_both(self):
        window = self.client('window')
        for origin in ('cli', names.WINDOW):
            context_id = self.session(origin)
            for call, params in self.ROUTES:
                with self.subTest(origin=origin, call=call):
                    getattr(window, call)(params(context_id))
            self.assertEqual(self.settings_of(context_id), {**SETTINGS, 'allowedModels': [ANY]})

    def test_in_process_there_is_no_caller_and_the_engine_is_the_window_s(self):
        context_id = self.session('cli')
        window = self.session(names.WINDOW)
        for call, params in self.ROUTES:
            for each in (context_id, window):
                getattr(self.engine, call)(params(each))
        self.assertEqual(self.settings_of(window), {**SETTINGS, 'allowedModels': [ANY]})

    def test_a_command_says_the_refusal_in_its_own_words(self):
        err = io.StringIO()
        error = ClientNotPermittedError('Refused', {'reason': names.NOT_COMMANDS})
        failed = Service('0', Output(io.StringIO(), err)).failure(error)
        self.assertEqual((failed.status, err.getvalue()), (statuses.REFUSED, f'tureen: {not_commands_words()}\n'))


class InProcessTests(DoorCase):
    def test_a_caller_of_the_mcp_profile_in_process_still_runs(self):
        context_id = str(uuid.uuid4())
        self.kinds['tool'].script(context_id, [[finishing]])
        task = self.engine.send(rec.send_params(user(context_id=context_id), TOOL), names.MCP)
        self.reach(task['id'], rec.COMPLETED)
        self.assertEqual(self.db.runs.get_run(task['id'])['request']['profile'], names.MCP)
        self.assertEqual(names.IN_PROCESS_KINDS[names.MCP], names.MCP)


if __name__ == '__main__':
    unittest.main()
