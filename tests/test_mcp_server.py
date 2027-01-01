"""Tureen's MCP server in both its forms (step 5's WP-132 to WP-134), driven by a scripted client (`mcp_client`)
through the door: a connection opened with `tureen mcp`'s line to a real socket (`Server` and `EngineService` of an
engine in this process, the kit's tools registered beside the product's). Every message the server writes is checked
against the specification's schema of the revision it was written in (`mcp_schema`) before a test reads it. The run
behind each call is read from the store, to show what the client's answer stands for. Every wait has a deadline.

The exchanges both forms share are written once and run in each: a class of them is the first form's, and its twin of
the second form's is the same class with `SecondForm` before it (`FORM`). What differs between the forms is said by
the case (`other`, `not_found`, `as_sent`, `too_many`); what one form alone has is in a class of its own."""
import base64
import hashlib
import json
import uuid
import os
import types
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, call as mock_call, patch

import jsonschema

import mcp_schema
import test_engine
from engine_kind import WAIT, until
from mcp_client import FIRST, SECOND, McpClient
from src import notifications, tool_run
from src.artifact_ids import artifact_url, parse_artifact_url
from src.engine import events as ev
from src.engine import records as rec
from src.engine.calls import EngineService
from src.engine.client import EngineClient
from src.engine.errors import (ClientNotPermittedError, EngineError, InvalidParamsError, SessionNotFoundError,
                               UnsupportedOperationError)
from src.engine.server import Caller, Server
from src.mcp import jsonrpc, resources, server as mcp_server
from src.settings_registry import MCP_TOOLS
from src.tools import ToolResult, executor
from src.tools.types import CARRIED, CARRIED_SCHEMA
from provider_fixture import provider_patch
from test_tool_run import NETWORK_CALL, PRIVATE_CALL, PRODUCT, ToolCase
from tool_kit import KitTool, handle_tools

ROOT = Path(__file__).resolve().parents[1]
PNG = base64.b64decode(json.loads((ROOT / 'tests' / 'fixtures' / 'images_openrouter.json').read_text())
                       ['answer']['data'][0]['b64_json'])
# The product's tools whose risk is `read` for every call, and so marked read-only for a client.
READ_ONLY = ['search_collection', 'list_models', 'view_image', 'read_result', 'read_document', 'render_diagram']
# What a client is offered of the product: the tools anyone is, and the one for outside clients alone (WP-400).
OFFERED = [*PRODUCT, 'render_diagram']
# A call of each of the kit's tools under the `mcp` profile, and whether it is answered as a failure: the classes
# that would ask are refused, there being nobody to ask.
KIT_CALLS = {
    'kit_read': ({'key': 'a'}, False), 'kit_write': ({'key': 'k', 'lines': ['x']}, True),
    'kit_execute': ({'argv': ['ls']}, True), 'kit_network': (NETWORK_CALL, True), 'kit_paid': ({'prompt': 'Hi'}, True),
    'kit_raise': ({}, True), 'kit_wait': ({}, False), 'kit_choose': ({'prompt': 'p'}, False),
    'kit_site': (PRIVATE_CALL, True), 'kit_stubborn': ({}, False), 'kit_priced': ({}, False),
    'kit_tags': ({'tags': 'one'}, False), 'kit_fail': ({}, True),
}


def padded(size: int) -> bytes:
    """A PNG of `size` bytes: what follows a PNG's end is not read as the picture."""
    return PNG + bytes(size - len(PNG))


class Bare(KitTool):
    """Answers with its arguments as a structured value alone: no summary, no text of its own."""
    name, title = 'kit_bare', 'Bare'
    description = 'Answer with a structured value alone.'
    input_schema = {'type': 'object', 'properties': {'key': {'type': 'string'}}}

    def run(self, args, ctx, cancel):
        self.calls.append(args)
        return ToolResult(structured={'tool': self.name, 'arguments': args})


class Shaped(KitTool):
    """Says more than its object, which its output schema holds to `a`, a number; what it answers is the call's."""
    name, title = 'kit_shaped', 'Shaped'
    description = 'Answer with the object given.'
    input_schema = {'type': 'object', 'properties': {'made': {'type': 'object'}}}
    output_schema = {'type': 'object', 'properties': {'a': {'type': 'integer'}}, 'additionalProperties': False}

    def run(self, args, ctx, cancel):
        return ToolResult(structured=args['made'], summary='Made.')


class Outside(KitTool):
    """Another MCP server's tool, as `tools.mcp` registers one."""
    name, title, server_id = 'other__look', 'Look elsewhere', 'other'
    server_name, real_name, read_only_hint = 'other', 'look', True
    description = 'Read a value by its key, elsewhere.'
    input_schema = {'type': 'object', 'properties': {'key': {'type': 'string'}}}

    def chat_use(self):
        return 'marked'


def words(answered: dict) -> str:
    return ''.join(part['text'] for part in answered['result']['content'] if part['type'] == 'text')


class McpCase(ToolCase):
    """The engine of `ToolCase` with the handle tools as well, served on a socket; `marked` marks what connects. Its
    clients speak `FORM`, the first form unless a `SecondForm` says otherwise."""
    FORM = FIRST

    def setUp(self):
        self.marked = False
        self.handles = {tool.name: tool for tool in [*handle_tools(), Bare()]}
        super().setUp()
        folder = tempfile.mkdtemp(prefix='tm')
        self.addCleanup(shutil.rmtree, folder, True)
        self.path = os.path.join(folder, 's')
        self.service = EngineService(self.engine, f'unix:{self.path}', '0.0-test')
        server = Server(self.path, self.service, marks=lambda _sock: self.marked).start()
        self.addCleanup(server.stop)

    def open(self):
        runtime = super().open()
        runtime.context.tools.register('handles', self.handles.values())
        return runtime

    @property
    def modern(self) -> bool:
        return self.FORM == SECOND

    def client(self, marked=False, initialize=True, name='scripted') -> McpClient:
        """A client of the case's form named `name`: in the first form opened with `initialize` unless told not to."""
        self.marked = marked
        try:
            made = McpClient(self.path, self.FORM, name=name)
        finally:
            self.marked = False
        self.addCleanup(made.close)
        self.assertEqual(made.accepted['tureen'], 'accepted')
        if initialize and not self.modern:
            made.initialize(name=name)
        return made

    def other(self) -> McpClient:
        """A client whose calls are kept in a session of their own: in the first form another connection, in the
        second another client's name."""
        return self.client(name='another') if self.modern else self.client()

    def not_found(self, uri: str) -> dict:
        """The error a resource not found is answered with, in the case's form."""
        return {'code': -32602 if self.modern else -32002, 'message': 'Resource not found', 'data': {'uri': uri}}

    def as_sent(self, error: EngineError) -> dict:
        """The engine's own error as the case's form sends it."""
        return (mcp_server.modern_error(error) if self.modern else error).to_error()

    @property
    def too_many(self) -> str:
        return mcp_server.TOO_MANY_NAMED if self.modern else mcp_server.TOO_MANY

    def newest(self) -> dict:
        """The run started last."""
        rows, _total = self.db.runs.list_runs(limit=1)
        return rows[0]

    def runs(self) -> int:
        return self.db.runs.list_runs()[1]


class LifecycleTests(McpCase):
    def test_initialize_agrees_the_client_s_revision_when_served_and_the_latest_otherwise(self):
        for asked, agreed in (('2025-11-25', '2025-11-25'), ('2025-06-18', '2025-06-18'), ('2025-03-26', '2025-03-26'),
                              ('2024-11-05', '2024-11-05'), ('2026-07-28', '2025-11-25'), ('1.0', '2025-11-25')):
            with self.subTest(asked=asked):
                client = self.client(initialize=False)
                result = client.initialize(asked, {'elicitation': {}}, name='Editor')
                self.assertEqual(result, {'protocolVersion': agreed,
                                          'capabilities': {'tools': {'listChanged': False}, 'resources': {}},
                                          'serverInfo': {'name': 'tureen', 'title': 'Tureen', 'version': '0.0-test'}})
                self.assertIn('tools', client.result('tools/list'))
        self.assertEqual(jsonrpc.FIRST_FORM, ('2025-11-25', '2025-06-18', '2025-03-26', '2024-11-05'))

    def test_the_client_s_name_and_capabilities_are_kept(self):
        made = []
        real = mcp_server.Connection

        def keep(*args):
            made.append(real(*args))
            return made[-1]
        with patch.object(mcp_server, 'Connection', keep):
            client = self.client(initialize=False)
            client.initialize(capabilities={'elicitation': {'form': {}}}, name='Editor')
        self.assertEqual((made[0].client, made[0].client_capabilities, made[0].agreed),
                         ({'name': 'Editor', 'version': '1.0'}, {'elicitation': {'form': {}}}, '2025-11-25'))
        until(lambda: made[0].initialized, WAIT, 'notifications/initialized was not taken')

    def test_a_request_before_initialize_is_refused_but_ping_and_a_second_initialize_is_refused(self):
        client = self.client(initialize=False)
        self.assertEqual(client.result('ping'), {})
        for method, params in (('tools/list', None), ('tools/call', {'name': 'kit_read', 'arguments': {'key': 'a'}})):
            with self.subTest(method=method):
                refused = client.call(method, params)['error']
                self.assertEqual(refused, {'code': -32600, 'message': 'initialize comes first'})
        self.assertEqual((self.kit['kit_read'].calls, self.runs()), ([], 0))
        client.initialize()
        self.assertEqual(client.call('initialize', {'protocolVersion': '2025-11-25', 'capabilities': {},
                                                    'clientInfo': {'name': 'x', 'version': '1'}})['error']['code'],
                         -32600)
        self.assertEqual(client.result('ping'), {})

    def test_an_initialize_that_does_not_fit_is_refused_as_invalid_params(self):
        for params in (None, {}, {'protocolVersion': 3, 'capabilities': {}, 'clientInfo': {'name': 'a', 'version': '1'}},
                       {'protocolVersion': '2025-11-25', 'clientInfo': {'name': 'a', 'version': '1'}},
                       {'protocolVersion': '2025-11-25', 'capabilities': {}, 'clientInfo': {'name': 'a'}},
                       [1, 2]):
            with self.subTest(params=params):
                client = self.client(initialize=False)
                self.assertEqual(client.call('initialize', params)['error']['code'], -32602)
                client.initialize()  # the connection is still not initialized, and may be

    def test_lines_that_are_not_a_request_are_answered_with_no_id_and_other_members_are_ignored(self):
        client = self.client()
        client.send_line(b'{"not": json')
        client.send_line(b'[{"jsonrpc": "2.0", "id": 9, "method": "ping"}]')
        client.send_line(b'{"jsonrpc": "2.0", "id": null, "method": "ping"}')
        for code in (-32700, -32600, -32600):
            refused = client.read()
            self.assertNotIn('id', refused)
            self.assertEqual(refused['error']['code'], code)
        client.methods[5] = 'ping'
        client.send({'jsonrpc': '2.0', 'id': 5, 'method': 'ping', 'extra': True})
        self.assertEqual(client.answer(5)['result'], {})
        self.assertEqual(client.call('prompts/list')['error'], {'code': -32601, 'message': 'No method prompts/list'})
        self.assertEqual(client.call('resources/subscribe', {'uri': 'tureen:x'})['error']['code'], -32601)
        self.assertEqual(client.call('SendMessage', {})['error']['code'], -32601)  # no engine call here
        # A notification or a response the server does not know is not answered.
        client.notify('notifications/roots/list_changed')
        client.send({'jsonrpc': '2.0', 'id': 99, 'result': {}})
        client.quiet()


class ListTests(McpCase):
    def test_every_tool_is_listed_with_its_title_schemas_and_whether_it_only_looks_things_up(self):
        tools = self.client().result('tools/list')['tools']
        kit = {**self.kit, **self.handles}
        self.assertEqual([tool['name'] for tool in tools], [*OFFERED, *kit])
        for tool in tools:
            with self.subTest(tool=tool['name']):
                self.assertIsInstance(tool['title'], str)
                self.assertIsInstance(tool['description'], str)
                self.assertEqual(tool.get('annotations'), {'readOnlyHint': True} if tool['name'] in READ_ONLY else None)
                if tool['name'] in kit:
                    self.assertEqual((tool['title'], tool['inputSchema'], tool.get('outputSchema')),
                                     (kit[tool['name']].title, kit[tool['name']].input_schema,
                                      kit[tool['name']].output_schema))
        self.assertEqual(tools, self.engine.list_tools({'clients': True})['tools'])
        self.assertEqual([tool for tool in tools if tool['name'] != 'render_diagram'], self.engine.list_tools()['tools'])

    def test_another_mcp_server_s_tool_is_never_listed_nor_called(self):
        # An outside server's tool (step 6, `tools.mcp`), in the registry beside Tureen's own.
        other = Outside()
        self.runtime.context.tools.replace('mcp:other', [other])
        self.addCleanup(self.runtime.context.tools.remove, 'mcp:other')
        client = self.client()
        self.assertIn('other__look', [tool['name'] for tool in self.engine.list_tools()['tools']])
        self.assertNotIn('other__look', [tool['name'] for tool in client.result('tools/list')['tools']])
        self.assertEqual(client.tool('other__look', {'key': 'a'})['error'],
                         {'code': -32602, 'message': 'Unknown tool: other__look'})
        # A run of the `mcp` profile started another way is refused it too, as switched off.
        task = self.engine.send(tool_run.send_params('other__look', {'key': 'a'}), 'mcp')
        self.reach(task['id'], rec.FAILED)
        self.assertEqual(self.failed(task['id'])[0], 'The tool other__look is switched off.')
        self.assertEqual(other.calls, [])

    def test_an_agent_loop_s_own_tools_are_never_listed_nor_called(self):
        # `spawn_agent`, `wait_agent` (WP-257), `send_input`, `close_agent`, `list_agents` (WP-258), `update_plan`
        # (WP-265), `write_plan` (WP-330), `draw_diagram` (WP-401), `ask_user` (WP-290) and `create_skill` (WP-312) are registered as placeholders, under a source of their own.
        # `notify` (WP-372) those of an agent's notes (WP-374) and those of a project's plans (WP-466) and diagrams (WP-468) have sources of their own too, and are a client's no
        # more than they are.
        client = self.client()
        listed = [tool['name'] for tool in client.result('tools/list')['tools']]
        for name in ('spawn_agent', 'wait_agent', 'send_input', 'close_agent', 'list_agents', 'update_plan',
                     'write_plan', 'draw_diagram', 'ask_user', 'create_skill', 'notify', 'remember', 'recall', 'forget', 'project_plans',
                     'write_project_plan', 'update_project_tasks', 'draw_project_diagram'):
            with self.subTest(tool=name):
                self.assertIsNotNone(self.runtime.context.tools.get(name))
                self.assertNotIn(name, listed)
                self.assertEqual(client.tool(name, {})['error'], {'code': -32602, 'message': f'Unknown tool: {name}'})

    def test_a_tool_switched_off_is_not_listed_and_is_refused_as_unknown_until_switched_on_again(self):
        client = self.client()
        self.db.settings.set(MCP_TOOLS, ['kit_read', 'generate_text', 'gone_tool'])
        names = [tool['name'] for tool in client.result('tools/list')['tools']]
        self.assertEqual(names, [name for name in [*OFFERED, *self.kit, *self.handles]
                                 if name not in ('kit_read', 'generate_text')])
        for name, arguments in (('kit_read', {'key': 'a'}), ('generate_text', {'prompt': 'Hi'})):
            with self.subTest(tool=name):
                self.assertEqual(client.tool(name, arguments)['error'],
                                 {'code': -32602, 'message': f'Unknown tool: {name}'})
        self.assertEqual((self.runs(), self.kit['kit_read'].calls), (0, []))
        # The engine's own list, which other profiles read, is every tool still.
        self.assertIn('kit_read', [tool['name'] for tool in self.engine.list_tools()['tools']])
        # Switched on again: the next list and call of the same connection have it, with no restart.
        self.db.settings.set(MCP_TOOLS, ['generate_text'])
        self.assertIn('kit_read', [tool['name'] for tool in client.result('tools/list')['tools']])
        self.assertFalse(client.tool('kit_read', {'key': 'a'})['result']['isError'])


class CallTests(McpCase):
    def test_a_call_of_each_kit_tool_is_one_tool_run_of_the_mcp_profile(self):
        client = self.client()
        self.kit['kit_wait'].release()
        self.kit['kit_stubborn'].release()
        for name, (arguments, failing) in KIT_CALLS.items():
            with self.subTest(tool=name):
                result = client.tool(name, arguments)['result']
                self.assertEqual(result['isError'], failing, result)
                run = self.newest()
                self.assertEqual((run['kind'], run['request']['name'], run['request']['profile']),
                                 ('tool', name, 'mcp'))
                self.assertEqual(run['state'], rec.FAILED if failing else rec.COMPLETED)
        self.assertEqual(self.db.runs.get_session(self.newest()['session_id'])['origin'], 'mcp')

    def test_a_result_is_its_text_the_tool_s_own_text_and_its_structured_value(self):
        result = self.client().tool('kit_read', {'key': 'a'})['result']
        self.assertEqual(result, {
            'content': [{'type': 'text', 'text': 'kit_read ran\n{"tool":"kit_read","arguments":{"key":"a"}}'},
                        {'type': 'text', 'text': "kit_read [('key', 'a')]"}],
            'structuredContent': {'tool': 'kit_read', 'arguments': {'key': 'a'},
                                  '_tureen': {'note': "kit_read ran\nkit_read [('key', 'a')]"}}, 'isError': False})

    def test_a_handle_stored_and_the_words_reach_a_client_that_reads_the_structured_value_alone(self):
        # As fetch_url: the tool's object, and a handle the next call needs named in the summary alone.
        result = self.client().tool('kit_store', {'kind': 'decision', 'structured': {'a': 1}})['result']
        self.assertEqual(result, {
            'content': [{'type': 'text', 'text': 'stored decision#1\n{"a":1}'}],
            'structuredContent': {'a': 1, '_tureen': {'note': 'stored decision#1', 'handle': 'decision#1'}},
            'isError': False})

    def test_a_result_whose_text_is_its_json_alone_is_unchanged(self):
        result = self.client().tool('kit_bare', {'key': 'a'})['result']
        self.assertEqual(result, {
            'content': [{'type': 'text', 'text': '{"tool":"kit_bare","arguments":{"key":"a"}}'}],
            'structuredContent': {'tool': 'kit_bare', 'arguments': {'key': 'a'}}, 'isError': False})

    def test_a_structured_value_fits_the_tool_s_output_schema(self):
        self.db.rules.add('tool', 'allow', profile='mcp', tool='kit_paid')
        result = self.client().tool('kit_paid', {'prompt': 'Hi'})['result']
        self.assertFalse(result['isError'])
        jsonschema.validate(result['structuredContent'], self.kit['kit_paid'].output_schema)
        # Its text says more than the JSON, but a schema with no room for `_tureen` is fitted as it is.
        self.assertNotIn('_tureen', result['structuredContent'])

    def test_what_the_text_adds_is_carried_where_the_output_schema_has_room_for_it(self):
        shaped = Shaped()
        self.runtime.context.tools.register('shaped', [shaped])
        client, note = self.client(), {'_tureen': {'note': 'Made.'}}
        roomy = {**Shaped.output_schema, 'properties': {**Shaped.output_schema['properties'], CARRIED: CARRIED_SCHEMA}}
        for schema, carried in ((Shaped.output_schema, {}), (roomy, note), ({'type': 'object'}, {}), (None, note)):
            shaped.output_schema = schema
            # The second does not fit the schema: nothing checks what a tool gives, and it is sent as it is.
            for made in ({'a': 1}, {'a': 'one'}):
                with self.subTest(schema=schema, made=made):
                    result = client.tool('kit_shaped', {'made': made})['result']
                    self.assertEqual((result['structuredContent'], result['isError']), ({**made, **carried}, False))

    def test_an_image_the_tool_stored_comes_inline(self):
        data = base64.b64encode(PNG).decode('ascii')
        result = self.client().tool('kit_store', {'kind': 'image', 'data': data, 'media_type': 'image/png'})['result']
        self.assertFalse(result['isError'])
        image, = [part for part in result['content'] if part['type'] == 'image']
        self.assertEqual((image['data'], image['mimeType']), (data, 'image/png'))
        self.assertIn('stored image#1', words({'result': result}))
        # Text the tool stored is not an image: only its words come.
        result = self.client().tool('kit_store', {'kind': 'text', 'text': 'kept'})['result']
        self.assertEqual([part['type'] for part in result['content']], ['text'])

    def test_an_unknown_tool_and_a_malformed_call_are_protocol_errors_and_start_nothing(self):
        client = self.client()
        self.assertEqual(client.tool('nope', {})['error'], {'code': -32602, 'message': 'Unknown tool: nope'})
        for params in ({}, {'name': ''}, {'name': 3}, {'name': 'kit_read', 'arguments': ['a']},
                       {'name': 'kit_read', 'arguments': {'key': 'a'}, '_meta': {'progressToken': None}},
                       {'name': 'kit_read', 'arguments': {'key': 'a'}, '_meta': {'progressToken': 1.5}}):
            with self.subTest(params=params):
                self.assertEqual(client.call('tools/call', params)['error']['code'], -32602)
        self.assertEqual((self.runs(), self.kit['kit_read'].calls), (0, []))

    def test_with_no_model_allowed_generate_text_is_refused_in_words_that_say_where_to_allow_one(self):
        self.assertEqual(self.db.settings.allowed_models('mcp'), [])
        client = self.client()
        for arguments in ({'prompt': 'Hi'}, {'prompt': 'Hi', 'model': {'host': 'a41d', 'name': 'one'}}):
            with self.subTest(arguments=arguments):
                result = client.tool('generate_text', arguments)['result']
                self.assertTrue(result['isError'])
                self.assertTrue(words({'result': result}).endswith(
                    'The user allows the models outside clients may use in Tureen’s Preferences, on the MCP Clients '
                    'page.'), result)
        listed = client.tool('list_models', {})['result']
        self.assertEqual(listed['structuredContent'], {'kind': 'chat', 'count': 0, 'listed': 0, 'hosts': [], '_tureen': {
            'note': 'No models are allowed for this run. The user allows the models outside clients may use in '
                    'Tureen’s Preferences, on the MCP Clients page.'}})
        self.assertIn('on the MCP Clients page', words({'result': listed}))

    def test_a_call_s_task_is_ignored_and_it_runs_as_any(self):
        # 2025-11-25, basic/utilities/tasks, "Task Support and Handling": a receiver that does not declare the
        # capability processes the request normally, ignoring the task metadata.
        result = self.client().tool('kit_read', {'key': 'a'}, task={'ttl': 1000})['result']
        self.assertFalse(result['isError'])
        self.assertEqual((self.newest()['state'], self.kit['kit_read'].calls), (rec.COMPLETED, [{'key': 'a'}]))

    def test_calls_past_the_most_that_may_wait_are_answered_as_a_limit(self):
        client = self.client()
        waiting = self.kit['kit_wait']
        with patch.object(mcp_server, 'MOST_CALLS', 1):
            held = client.request('tools/call', {'name': 'kit_wait', 'arguments': {}})
            self.assertTrue(waiting.reached.wait(WAIT))
            queued = client.request('tools/call', {'name': 'kit_read', 'arguments': {'key': 'a'}})
            result = client.tool('kit_read', {'key': 'b'})['result']
        self.assertTrue(result['isError'])
        self.assertEqual(words({'result': result}), self.too_many.format(1))
        self.assertEqual((self.runs(), self.kit['kit_read'].calls), (1, []))
        waiting.release()
        self.assertEqual(words(client.answer(held)), 'released')
        self.assertFalse(client.answer(queued)['result']['isError'])
        self.assertEqual(self.kit['kit_read'].calls, [{'key': 'a'}])

    def test_an_engine_that_refuses_the_run_is_answered_with_its_own_error(self):
        client = self.client()
        refusal = UnsupportedOperationError('The engine is not running', {'reason': 'test'})
        with patch.object(self.engine, 'send', side_effect=refusal):
            refused = client.tool('kit_read', {'key': 'a'})['error']
        self.assertEqual(refused, self.as_sent(refusal))
        self.assertEqual(self.kit['kit_read'].calls, [])

    def test_a_run_that_cannot_be_followed_is_stopped_and_the_call_refused(self):
        client = self.client()
        waiting = self.kit['kit_wait']
        real = self.engine.send

        def sent(*args, **kwargs):
            task = real(*args, **kwargs)
            waiting.reached.wait(WAIT)  # the run is in the tool before the stream is refused
            return task
        with patch.object(self.engine, 'send', sent), \
                patch.object(self.engine, 'subscribe_events', side_effect=UnsupportedOperationError('No stream')):
            refused = client.tool('kit_wait', {})['error']
        self.assertEqual(refused['message'], 'No stream')
        self.assertTrue(waiting.stopped.wait(WAIT))
        self.reach(self.newest()['id'], rec.CANCELED)

    def test_arguments_that_do_not_fit_are_a_result_with_is_error_and_start_nothing(self):
        # The specification (2025-11-25, server/tools, "Error Handling") makes an input validation error a tool
        # execution error: a result the model reads, not a protocol error.
        client = self.client()
        for arguments, said in (({}, "'key' is a required property"), ({'key': 3}, "3 is not of type 'string'"),
                                ({'key': 'a', 'more': 1}, 'Additional properties are not allowed')):
            with self.subTest(arguments=arguments):
                result = client.tool('kit_read', arguments)['result']
                self.assertTrue(result['isError'])
                self.assertTrue(words({'result': result}).startswith('The arguments do not fit kit_read: '))
                self.assertIn(said, words({'result': result}))
        self.assertEqual((self.runs(), self.kit['kit_read'].calls), (0, []))
        # The small-model repair still applies: a lone value for a list is taken.
        self.assertFalse(client.tool('kit_tags', {'tags': 'one'})['result']['isError'])
        self.assertEqual(self.kit['kit_tags'].calls, [{'tags': ['one']}])

    def test_a_marked_connection_may_initialize_and_list_and_is_refused_a_call_in_words(self):
        client = self.client(marked=True)
        self.assertTrue(client.result('tools/list')['tools'])
        refused = client.tool('kit_read', {'key': 'a'})['error']
        # Tureen's own code, outside JSON-RPC's reserved range, in both forms.
        self.assertEqual(refused, {'code': -31050, 'message': mcp_server.MARKED_WORDS, 'data': {'reason': 'marked'}})
        self.assertEqual((self.runs(), self.kit['kit_read'].calls), (0, []))


class EndingTests(McpCase):
    """Each way a `tool` run ends, and what the client is answered."""

    def failure(self, client, name, arguments, code) -> str:
        """Call `name`, which must fail its run with `code`: the result's words, which are the run's."""
        result = client.tool(name, arguments)['result']
        self.assertTrue(result['isError'], result)
        run = self.newest()
        message, found, _metadata = self.failed(run['id'])
        self.assertEqual(found, code)
        self.assertEqual(words({'result': result}), message)
        self.assertEqual(result['content'], [{'type': 'text', 'text': message}])
        return message

    def test_completed(self):
        result = self.client().tool('kit_read', {'key': 'a'})['result']
        self.assertFalse(result['isError'])
        self.assertEqual(self.newest()['state'], rec.COMPLETED)

    def test_refused_by_a_rule(self):
        self.db.rules.add('tool', 'deny', profile='mcp', tool='kit_read')
        said = self.failure(self.client(), 'kit_read', {'key': 'a'}, tool_run.REFUSED)
        self.assertEqual(said, 'A rule the user set refuses this call to kit_read.')

    def test_nobody_to_ask(self):
        said = self.failure(self.client(), 'kit_network', NETWORK_CALL, tool_run.NOBODY)
        self.assertIn('kit_network', said)
        self.assertEqual(self.kit['kit_network'].calls, [])

    def answered(self, given, code) -> str:
        self.client_of('window')  # a window attached: the `mcp` profile has somebody to ask (WP-136)
        client = self.client()
        asked = client.request('tools/call', {'name': 'kit_network', 'arguments': NETWORK_CALL})
        task_id = until(lambda: self.runs() and self.newest()['id'], WAIT, 'no run was started')
        self.reach(task_id, rec.AUTH_REQUIRED)
        self.respond(task_id, given)
        result = client.answer(asked)['result']
        self.assertTrue(result['isError'])
        message, found, _metadata = self.failed(task_id)
        self.assertEqual((found, words({'result': result})), (code, message))
        return message

    def test_rejected_by_a_person(self):
        self.assertIn('did not allow', self.answered('reject_once', tool_run.REJECTED))

    def test_unanswered(self):
        self.assertIn('Nobody answered', self.answered(None, tool_run.UNANSWERED))

    def test_a_limit(self):
        self.db.settings.set('limits.max_tool_calls', 0)
        self.failure(self.client(), 'kit_read', {'key': 'a'}, tool_run.LIMIT)
        self.assertEqual(self.kit['kit_read'].calls, [])

    def test_invalid(self):
        said = self.failure(self.client(), 'kit_take', {'prompt': '{{text#4}}'}, tool_run.INVALID)
        self.assertIn('There is no artifact text#4 in this session.', said)

    def test_an_error_raised_and_one_given(self):
        client = self.client()
        self.failure(client, 'kit_raise', {}, tool_run.ERROR)
        self.assertEqual(self.failure(client, 'kit_fail', {}, tool_run.ERROR), 'The page could not be read.')

    def test_stopped_by_another_is_a_result_and_cancelled_by_the_client_is_not_answered(self):
        client = self.client()
        waiting = self.kit['kit_wait']
        asked = client.request('tools/call', {'name': 'kit_wait', 'arguments': {}})
        self.assertTrue(waiting.reached.wait(WAIT))
        self.engine.cancel_task({'id': self.newest()['id']})
        result = client.answer(asked)['result']
        self.assertEqual(result, mcp_server.failed(mcp_server.STOPPED))
        self.assertEqual(self.newest()['state'], rec.CANCELED)


class CardTests(McpCase):
    """A call that would ask waits for Tureen's card while a person at a window can be asked (WP-136): a window
    attached, or a notification that can be sent (the daemon's `teller`, here a stand-in), found as the call would
    ask. A window answers it, and each answer does what it says."""

    def window(self) -> EngineClient:
        """A window attached to the engine, as the application's is: a client of kind `window` on a socket."""
        return self.client_of('window')

    def waits(self, client, token=None, arguments=None) -> tuple:
        """`client` calls kit_network, which asks: the request's id and its run, once the run waits for the card."""
        before = self.runs()
        params = {'name': 'kit_network', 'arguments': arguments or NETWORK_CALL}
        if token is not None:
            params['_meta'] = {'progressToken': token}
        asked = client.request('tools/call', params)
        task_id = until(lambda: self.runs() > before and self.newest()['id'], WAIT, 'no run was started')
        self.reach(task_id, rec.AUTH_REQUIRED)
        return asked, task_id

    def options(self, task_id) -> list:
        item, = self.asked(task_id)
        return [(option['optionId'], option['name']) for option in
                item['metadata'][ev.TUREEN]['options']]

    def answer_from(self, window, task_id, option):
        item, = self.asked(task_id)
        task = self.task(task_id)
        window.send(test_engine.answer(task_id, [ev.resume_entry(item['id'], payload={'optionId': option})],
                                       int(task['generation'])))

    def test_with_nobody_to_ask_the_call_is_refused_at_once_and_with_a_window_it_waits(self):
        client = self.client()
        refused = client.tool('kit_network', NETWORK_CALL)['result']
        self.assertEqual(words({'result': refused}),
                         'The call to kit_network needs approval, and nobody is there to approve it.')
        self.assertEqual(self.failed(self.newest()['id'])[1], tool_run.NOBODY)
        # Who is there is found as the call would ask, not as the client connected: a window attached since.
        window = self.window()
        asked, task_id = self.waits(client)
        self.assertEqual(self.options(task_id), [('allow_once', 'Allow Once'), ('allow_run', 'Allow for This Session'),
                                                 ('allow_always', 'Always Allow'), ('reject_once', 'No'),
                                                 ('reject_always', 'Never Allow')])
        self.answer_from(window, task_id, 'allow_once')
        self.assertFalse(client.answer(asked)['result']['isError'])
        self.assertEqual(self.kit['kit_network'].calls, [NETWORK_CALL])
        # The window gone, nobody is there again.
        window.close()
        until(lambda: not self.engine.window_reachable(), WAIT, 'the window is still attached')
        refused = client.tool('kit_network', NETWORK_CALL)['result']
        self.assertEqual(self.failed(self.newest()['id'])[1], tool_run.NOBODY)
        self.assertTrue(refused['isError'])

    def test_a_notification_that_can_be_sent_is_somebody_to_ask(self):
        client = self.client()
        self.engine.teller = lambda: False
        client.tool('kit_network', NETWORK_CALL)
        self.assertEqual(self.failed(self.newest()['id'])[1], tool_run.NOBODY)
        self.engine.teller = lambda: True
        asked, task_id = self.waits(client)
        self.respond(task_id, 'allow_once')
        self.assertFalse(client.answer(asked)['result']['isError'])

    def test_once_runs_this_call_and_asks_the_next(self):
        window, client = self.window(), self.client()
        asked, task_id = self.waits(client)
        self.answer_from(window, task_id, 'allow_once')
        self.assertFalse(client.answer(asked)['result']['isError'])
        asked, task_id = self.waits(client)
        self.answer_from(window, task_id, 'reject_once')
        result = client.answer(asked)['result']
        self.assertTrue(result['isError'])
        self.assertIn('did not allow', words({'result': result}))
        self.assertEqual(self.failed(task_id)[1], tool_run.REJECTED)
        self.assertEqual(self.kit['kit_network'].calls, [NETWORK_CALL])
        self.assertEqual(self.db.rules.rules(), [])

    def test_for_this_session_lets_the_session_s_next_such_call_through_and_no_other_session_s(self):
        window, client = self.window(), self.client()
        asked, task_id = self.waits(client)
        self.answer_from(window, task_id, 'allow_run')
        self.assertFalse(client.answer(asked)['result']['isError'])
        result = client.tool('kit_network', NETWORK_CALL)['result']  # not asked: the answer covers it
        self.assertFalse(result['isError'])
        self.assertEqual(self.failed_or_none(self.newest()['id']), None)
        self.assertEqual(len(self.kit['kit_network'].calls), 2)
        self.assertEqual(self.db.rules.rules(), [])
        # Another session (another connection; in the second form another name) is asked.
        asked, task_id = self.waits(self.other())
        self.answer_from(window, task_id, 'reject_once')

    def failed_or_none(self, task_id):
        event = self.last(task_id)
        return event.get('code') if event['type'] == ev.RUN_ERROR else None

    def test_always_writes_a_rule_for_mcp_clients_alone_and_the_next_call_is_not_asked(self):
        window, client = self.window(), self.client()
        asked, task_id = self.waits(client)
        self.answer_from(window, task_id, 'allow_always')
        self.assertFalse(client.answer(asked)['result']['isError'])
        listed = window.list_rules({'profile': 'mcp'})['rules']  # what Preferences' MCP Clients page lists
        self.assertEqual([(rule['kind'], rule['effect'], rule['tool'], rule['profile']) for rule in listed],
                         [('tool', 'allow', 'kit_network', 'mcp')])
        self.assertEqual(window.list_rules({'profile': ''})['rules'], [])
        # The next such call, from any outside client, runs unasked, allowed by the rule.
        self.assertFalse(self.other().tool('kit_network', NETWORK_CALL)['result']['isError'])
        self.assertEqual(len(self.kit['kit_network'].calls), 2)
        # A tab's call is not covered: it is asked.
        tab = self.call('kit_network', NETWORK_CALL)
        self.reach(tab['id'], rec.AUTH_REQUIRED)
        self.engine.cancel_task({'id': tab['id']})

    def test_never_writes_a_deny_rule_for_mcp_clients_alone(self):
        window, client = self.window(), self.client()
        asked, task_id = self.waits(client)
        self.answer_from(window, task_id, 'reject_always')
        self.assertTrue(client.answer(asked)['result']['isError'])
        self.assertEqual(self.failed(task_id)[1], tool_run.REJECTED)
        listed = window.list_rules({'profile': 'mcp'})['rules']
        self.assertEqual([(rule['effect'], rule['tool']) for rule in listed], [('deny', 'kit_network')])
        result = client.tool('kit_network', NETWORK_CALL)['result']  # refused unasked
        self.assertEqual(words({'result': result}), 'A rule the user set refuses this call to kit_network.')
        tab = self.call('kit_network', NETWORK_CALL)
        self.reach(tab['id'], rec.AUTH_REQUIRED)
        self.engine.cancel_task({'id': tab['id']})
        self.assertEqual(self.kit['kit_network'].calls, [])

    def test_the_question_expires_at_the_wait_and_the_call_is_refused_as_unanswered(self):
        self.db.settings.set('approval.wait_seconds', 1)
        self.window()
        client = self.client()
        asked, task_id = self.waits(client)
        result = client.answer(asked, WAIT)['result']
        self.assertIn('Nobody answered', words({'result': result}))
        self.assertEqual(self.failed(task_id)[1], tool_run.UNANSWERED)

    def test_another_mcp_connection_cannot_answer_nor_can_a_command(self):
        self.window()
        client = self.client()
        asked, task_id = self.waits(client)
        item, = self.asked(task_id)
        task = self.task(task_id)
        params = test_engine.answer(task_id, [ev.resume_entry(item['id'], payload={'optionId': 'allow_once'})],
                                    int(task['generation']))
        for each in (self.other(), client):
            refused = each.call('SendMessage', params)
            self.assertEqual(refused['error']['code'], -32601)
        with self.assertRaises(ClientNotPermittedError):
            self.client_of('command').send(params)
        self.assertEqual(self.task(task_id)['generation'], task['generation'])
        self.assertEqual(self.state(task_id), rec.AUTH_REQUIRED)
        self.respond(task_id, 'reject_once')
        self.assertTrue(client.answer(asked)['result']['isError'])

    def test_while_it_waits_the_client_is_told_so_and_again_until_it_is_answered(self):
        self.window()
        client = self.client()
        with patch.object(mcp_server, 'WAITING_SECONDS', 0.2):
            asked, task_id = self.waits(client, token='w')
            until(lambda: [notice['message'] for notice in self.told(client, 'w')].count(
                mcp_server.WAITS_FOR_APPROVAL) >= 3, WAIT, 'the client was not told it still waits')
            self.respond(task_id, 'allow_once')
            self.assertFalse(client.answer(asked)['result']['isError'])
        told = client.progress('w')
        self.assertEqual([notice['progress'] for notice in told], list(range(1, len(told) + 1)))
        said = [notice['message'] for notice in told]
        self.assertEqual(said[:3], ['Started', 'Calling kit_network', mcp_server.WAITS_FOR_APPROVAL])
        self.assertEqual(said[-2:], ['Started', 'kit_network answered'])
        self.assertEqual(set(said[2:-2]), {mcp_server.WAITS_FOR_APPROVAL})
        client.quiet()  # nothing after the answer

    def told(self, client, token) -> list:
        """The progress read so far for `token`, reading what has come meanwhile."""
        try:
            while True:
                message = client.read(0.05)
                if 'method' in message:
                    client.notices.append(message)
                else:
                    client.answers[message.get('id')] = message
        except AssertionError:
            pass
        return client.progress(token)

    def test_a_call_that_waits_holds_its_session_s_later_calls_and_no_other_session_s(self):
        window, client = self.window(), self.client()
        asked, task_id = self.waits(client)
        queued = client.request('tools/call', {'name': 'kit_read', 'arguments': {'key': 'a'}})
        client.barrier()
        client.quiet(0.5)
        self.assertEqual(self.kit['kit_read'].calls, [])  # held behind the call that waits
        self.assertFalse(self.other().tool('kit_read', {'key': 'b'})['result']['isError'])  # not held
        self.answer_from(window, task_id, 'allow_once')
        self.assertFalse(client.answer(asked)['result']['isError'])
        self.assertFalse(client.answer(queued)['result']['isError'])
        self.assertEqual(self.kit['kit_read'].calls, [{'key': 'b'}, {'key': 'a'}])

    def test_a_client_that_gives_up_cancels_the_call_which_closes_the_question_and_the_queue_moves_on(self):
        self.window()
        client = self.client()
        asked, task_id = self.waits(client)
        queued = client.request('tools/call', {'name': 'kit_read', 'arguments': {'key': 'a'}})
        client.notify('notifications/cancelled', {'requestId': asked, 'reason': 'Timed out'})
        self.reach(task_id, rec.CANCELED)
        self.assertFalse(client.answer(queued)['result']['isError'])
        client.quiet(0.5)
        self.assertNotIn(asked, client.answers)
        self.assertEqual(self.kit['kit_network'].calls, [])


class Eliciting(McpCase):
    """A client that may be asked by a form is asked itself (WP-137): in the first form by `elicitation/create` while
    its call waits, in the second by an `InputRequiredResult` and a retry that gives back its `requestState` with the
    answer."""

    def asking(self, name='scripted', capabilities=None) -> McpClient:
        """A client of the case's form that may be asked by a form (`elicitation: {}`, which is form mode)."""
        capabilities = {'elicitation': {}} if capabilities is None else capabilities
        made = self.client(initialize=False, name=name)
        if self.modern:
            made.capabilities = capabilities
        else:
            made.initialize(capabilities=capabilities, name=name)
        return made

    def put(self, client, name='kit_network', arguments=None, token=None) -> tuple:
        """`client` calls `name`, which asks: (what the answer goes back by, the question's params, the run's id), once
        the run waits for the client. In the first form the question is the server's request; in the second the
        call's result, which needs input."""
        params: dict = {'name': name, 'arguments': NETWORK_CALL if arguments is None else arguments}
        if token is not None:
            params['_meta'] = {'progressToken': token}
        before = self.runs()
        sent = client.request('tools/call', params)
        if self.modern:
            result = client.answer(sent)['result']
            self.assertEqual(client.envelopes[sent]['resultType'], 'input_required')
            (key, request), = result['inputRequests'].items()
            pending: tuple = (params, key, result['requestState'])
        else:
            request = client.question()
            pending = (sent, request['id'])
        self.assertEqual(request['method'], 'elicitation/create')
        task_id = until(lambda: self.runs() > before and self.newest()['id'], WAIT, 'no run was started')
        self.reach(task_id, rec.AUTH_REQUIRED)
        return pending, request['params'], task_id

    def reply(self, client, pending, answered) -> dict:
        """The client's user answers the question with `answered` (an `ElicitResult`, or what stands for one): the
        call's whole response."""
        if self.modern:
            params, key, state = pending
            return client.call('tools/call', {**params, 'inputResponses': {key: answered}, 'requestState': state})
        sent, asked = pending
        client.respond(asked, answered)
        return client.answer(sent)

    def options(self, task_id) -> list:
        item, = self.asked(task_id)
        return [option['optionId'] for option in item['metadata'][ev.TUREEN]['options']]

    def answered_by(self, task_id) -> tuple:
        """Who answered the run's one question, as its stored resume entry says: (answeredBy, action, status)."""
        entry, = [entry for _sequence, event in self.stored(task_id) if event['type'] == ev.RUN_STARTED
                  for entry in (event.get('input') or {}).get('resume') or ()]
        ours = (entry.get('metadata') or {}).get(ev.TUREEN) or {}
        return ours.get('answeredBy'), ours.get('action'), entry['status']


class QuestionWordsTests(unittest.TestCase):
    def test_what_is_put_in_for_a_handle_is_said_before_the_arguments_and_never_where_it_is_kept(self):
        facts = {'tool': 'kit_network', 'risk': 'network', 'putInMore': 2, 'putIn': [
            {'handle': 'text#3', 'characters': 7744, 'count': 1, 'artifactUrl': 'tureen:artifact/a'},
            {'handle': 'decision#1', 'path': '.a', 'characters': 1, 'count': 2, 'artifactUrl': 'tureen:artifact/b'}]}
        said = mcp_server.question_words('kit_network', {'url': '{{text#3}}'}, facts, None)
        self.assertEqual(said.split('\n')[3:7], [
            'Puts in text#3 (7,744 characters)', 'Puts in decision#1.a (1 character), 2 times', 'Puts in 2 more texts',
            'Arguments: {"url": "{{text#3}}"}'])
        self.assertNotIn('tureen:artifact', said)


class ElicitationTests(Eliciting):
    """A yes runs the one call; a no, a cancel, an answer that does not fit and no answer refuse it; what the user of
    Tureen did not allow is refused before anything is asked; and the stored run says who answered."""

    def test_yes_runs_the_call_once_and_a_second_like_it_is_asked_again(self):
        client = self.asking()
        pending, question, task_id = self.put(client)
        self.assertEqual((question['mode'], question['requestedSchema']), ('form', {'type': 'object', 'properties': {}}))
        said = question['message'].split('\n')
        self.assertEqual(said[:3], ['Tureen asks whether this call to its tool kit_network may run, this once.',
                                    'Tool: kit_network', 'What it does: reaches the network'])
        self.assertEqual(said[-2:], ['Arguments: ' + json.dumps(NETWORK_CALL),
                                     'Accept to let this one call run; decline to refuse it.'])
        # Only a yes for this call and a no are offered: nothing a client says makes a rule or covers the session.
        self.assertEqual(self.options(task_id), ['allow_once', 'reject_once'])
        result = self.reply(client, pending, {'action': 'accept', 'content': {}})['result']
        self.assertFalse(result['isError'])
        self.assertEqual(self.state(task_id), rec.COMPLETED)
        self.assertEqual(self.answered_by(task_id), ('client', 'accept', ev.RESOLVED))
        pending, _question, second = self.put(client)  # asked again
        result = self.reply(client, pending, {'action': 'decline'})['result']
        self.assertIn('did not allow', words({'result': result}))
        self.assertEqual(self.failed(second)[1], tool_run.REJECTED)
        self.assertEqual(self.answered_by(second), ('client', 'decline', ev.RESOLVED))
        self.assertEqual(self.kit['kit_network'].calls, [NETWORK_CALL])
        self.assertEqual(self.db.rules.rules(), [])

    def test_no_cancel_and_an_answer_that_does_not_fit_each_refuse_the_call(self):
        client = self.asking()
        for answered, code, action in (({'action': 'decline'}, tool_run.REJECTED, 'decline'),
                                       ({'action': 'cancel'}, tool_run.UNANSWERED, 'cancel'),
                                       ({'action': 'maybe'}, tool_run.UNANSWERED, 'misfit'),
                                       ({'action': 'accept', 'content': 'yes'}, tool_run.UNANSWERED, 'misfit'),
                                       ('accept', tool_run.UNANSWERED, 'misfit')):
            with self.subTest(answered=answered):
                pending, _question, task_id = self.put(client)
                result = self.reply(client, pending, answered)['result']
                self.assertTrue(result['isError'])
                self.assertEqual(self.failed(task_id)[1], code)
                self.assertEqual(self.answered_by(task_id)[:2], ('client', action))
        self.assertEqual(self.kit['kit_network'].calls, [])

    def test_no_answer_by_the_wait_refuses_the_call_as_unanswered(self):
        self.db.settings.set('approval.wait_seconds', 1)
        client = self.asking()
        pending, _question, task_id = self.put(client)
        if self.modern:
            self.reach(task_id, rec.FAILED)
            refused = client.call('tools/call', {**pending[0], 'inputResponses': {pending[1]: {'action': 'accept'}},
                                                 'requestState': pending[2]})
            self.assertEqual(refused['error'], {'code': -32602, 'message': mcp_server.STATE_WORDS})
        else:
            result = client.answer(pending[0])['result']
            self.assertIn('Nobody answered', words({'result': result}))
            # The question is withdrawn, and an answer that comes after is not taken.
            withdrawn = [notice['params'] for notice in client.notices
                         if notice['method'] == 'notifications/cancelled']
            self.assertEqual(withdrawn, [{'requestId': pending[1], 'reason': mcp_server.GONE_WORDS}])
            client.respond(pending[1], {'action': 'accept'})
            client.barrier()
        self.assertEqual(self.failed(task_id)[1], tool_run.UNANSWERED)
        self.assertEqual(self.answered_by(task_id)[0], None)  # nobody's: it expired
        self.assertEqual(self.kit['kit_network'].calls, [])

    def test_a_client_that_cannot_be_asked_by_a_form_gets_tureen_s_card(self):
        window = self.client_of('window')
        for capabilities in ({}, {'elicitation': {'url': {}}}):
            with self.subTest(capabilities=capabilities):
                client = self.asking(capabilities=capabilities)
                before = self.runs()
                asked = client.request('tools/call', {'name': 'kit_network', 'arguments': NETWORK_CALL})
                task_id = until(lambda: self.runs() > before and self.newest()['id'], WAIT, 'no run was started')
                self.reach(task_id, rec.AUTH_REQUIRED)
                self.assertIn('allow_run', self.options(task_id))
                item, = self.asked(task_id)
                window.send(test_engine.answer(task_id, [ev.resume_entry(item['id'],
                                                                         payload={'optionId': 'allow_once'})]))
                self.assertFalse(client.answer(asked)['result']['isError'])
                self.assertEqual(client.asked, [])
                self.assertEqual(self.answered_by(task_id)[0], None)

    def test_the_question_goes_to_the_client_alone(self):
        window = self.client_of('window')
        self.engine.notifier = Mock(return_value=False)  # as the daemon's, which would tell a person
        client = self.asking()
        pending, _question, task_id = self.put(client)
        self.assertFalse(notifications.told_of(notifications.waiting_question(self.engine, task_id)))
        self.assertTrue(self.engine.reachable(task_id))
        window.close()
        until(lambda: not self.engine.window_reachable(), WAIT, 'the window is still attached')
        self.assertTrue(self.engine.reachable(task_id))
        self.engine.notifier.assert_not_called()
        window = self.client_of('window')
        item, = self.asked(task_id)
        params = test_engine.answer(task_id, [ev.resume_entry(item['id'], payload={'optionId': 'allow_once'})])
        for answering in (window, self.client_of('command')):
            with self.assertRaises(ClientNotPermittedError):
                answering.send(params)
        self.assertEqual(self.state(task_id), rec.AUTH_REQUIRED)
        self.assertFalse(self.reply(client, pending, {'action': 'accept'})['result']['isError'])
        # Only the daemon's MCP server sends that a client asks, and only for an outside client's run.
        with self.assertRaisesRegex(EngineError, 'askClient'):
            self.engine.send(tool_run.send_params('kit_read', {'key': 'a'}, ask_client=True))
        tab = self.call('kit_network', NETWORK_CALL)
        self.reach(tab['id'], rec.AUTH_REQUIRED)
        with self.assertRaises(ClientNotPermittedError):
            self.engine.answer_as_client(tab['id'], [])
        self.engine.cancel_task({'id': tab['id']})

    def test_a_model_the_user_did_not_allow_is_refused_with_no_question(self):
        client = self.asking()
        arguments = {'prompt': 'p', 'paid': True, 'host': 'a41d', 'model': 'one'}
        result = client.tool('kit_choose', arguments)['result']
        self.assertTrue(words({'result': result}).endswith('on the MCP Clients page.'), result)
        self.assertEqual(self.failed(self.newest()['id'])[1], tool_run.REFUSED)
        self.assertEqual(client.asked, [])
        # Allowed, it is asked, the question naming the model, its host and that it is paid.
        self.db.settings.add_allowed_model('mcp', 'a41d', 'one')
        pending, question, task_id = self.put(client, 'kit_choose', arguments)
        for line in ('What it does: uses a paid host, which may cost money', 'Model: one', 'Host: Local',
                     'Paid: yes, it may cost money'):
            self.assertIn(line, question['message'].split('\n'))
        self.reply(client, pending, {'action': 'decline'})
        self.assertEqual(self.kit['kit_choose'].calls, [])

    def test_a_limit_is_refused_with_no_question_of_the_client_or_a_window(self):
        self.client_of('window')
        self.db.settings.set('limits.max_tool_calls', 1, profile='mcp')
        client = self.asking()
        self.assertFalse(client.tool('kit_read', {'key': 'a'})['result']['isError'])
        result = client.tool('kit_network', NETWORK_CALL)['result']
        self.assertEqual(words({'result': result}),
                         'The run has reached its limit of tool calls, so kit_network was not run.')
        task_id = self.newest()['id']
        self.assertEqual(self.failed(task_id)[1], tool_run.LIMIT)
        self.assertNotIn(ev.RUN_STARTED, self.types(task_id)[1:])  # it never waited
        self.assertEqual(client.asked, [])

    def test_a_tool_switched_off_is_refused_with_no_question(self):
        self.db.settings.set(MCP_TOOLS, ['kit_network'])
        client = self.asking()
        self.assertEqual(client.tool('kit_network', NETWORK_CALL)['error']['code'], -32602)
        self.assertEqual((client.asked, self.runs()), ([], 0))

    def test_while_it_waits_the_client_is_told_it_waits_for_its_user(self):
        client = self.asking()
        pending, _question, task_id = self.put(client, token='w')
        self.assertFalse(self.reply(client, pending, {'action': 'accept'})['result']['isError'])
        said = [notice['message'] for notice in client.progress('w')]
        self.assertEqual(said[:3], ['Started', 'Calling kit_network', mcp_server.WAITS_FOR_CLIENT])
        self.assertEqual(said[-2:], ['Started', 'kit_network answered'])
        client.quiet()


class FirstFormElicitationTests(Eliciting):
    """What the first form's question, a request of the server's, alone has."""

    def test_a_cancel_of_the_call_while_it_waits_ends_it_and_nothing_more_is_sent(self):
        client = self.asking()
        (sent, asked), _question, task_id = self.put(client)
        client.notify('notifications/cancelled', {'requestId': sent, 'reason': 'The user stopped it'})
        self.reach(task_id, rec.CANCELED)
        client.quiet(0.5)  # no answer to the call, and the question is not withdrawn: the client gave it up
        client.respond(asked, {'action': 'accept'})  # too late: ignored
        client.barrier()
        self.assertNotIn(sent, client.answers)
        self.assertEqual(client.notices, [])
        self.assertEqual(self.kit['kit_network'].calls, [])

    def test_an_error_in_place_of_an_answer_refuses_the_call_and_an_answer_is_taken_once(self):
        client = self.asking()
        (sent, asked), _question, task_id = self.put(client)
        client.respond(asked, error={'code': -32602, 'message': 'Not supported'})
        client.respond(asked, {'action': 'accept'})  # a second answer to the same question: ignored
        self.assertTrue(client.answer(sent)['result']['isError'])
        self.assertEqual(self.failed(task_id)[1], tool_run.UNANSWERED)
        self.assertEqual(self.answered_by(task_id)[:2], ('client', 'misfit'))
        self.assertEqual(self.kit['kit_network'].calls, [])

    def test_the_server_s_requests_are_numbered_apart_from_the_client_s(self):
        client = self.asking()
        (sent, asked), _question, task_id = self.put(client)
        self.assertEqual(asked, 1)
        # The client's own request of the same id is its own, answered as any, and the question still waits.
        self.assertEqual(client.call('ping', request_id=asked), {'jsonrpc': '2.0', 'id': asked, 'result': {}})
        self.assertEqual(self.state(task_id), rec.AUTH_REQUIRED)
        client.respond(asked, {'action': 'accept'})
        self.assertFalse(client.answer(sent)['result']['isError'])
        (sent, asked), _question, _task_id = self.put(client)
        self.assertEqual(asked, 2)
        client.respond(asked, {'action': 'cancel'})
        self.assertTrue(client.answer(sent)['result']['isError'])

    def test_a_window_s_cancel_while_it_waits_withdraws_the_question(self):
        client = self.asking()
        (sent, asked), _question, task_id = self.put(client)
        self.engine.cancel_task({'id': task_id})
        self.assertEqual(client.answer(sent)['result'], mcp_server.failed(mcp_server.STOPPED))
        withdrawn = [notice['params'] for notice in client.notices if notice['method'] == 'notifications/cancelled']
        self.assertEqual(withdrawn, [{'requestId': asked, 'reason': mcp_server.GONE_WORDS}])

    def test_an_older_revision_s_question_has_no_mode(self):
        client = self.client(initialize=False)
        client.result('initialize', {'protocolVersion': '2025-06-18', 'capabilities': {'elicitation': {}},
                                     'clientInfo': {'name': 'old', 'version': '1.0'}})
        client.notify('notifications/initialized')
        sent = client.request('tools/call', {'name': 'kit_network', 'arguments': NETWORK_CALL})
        request = client.question()
        self.assertNotIn('mode', request['params'])
        client.respond(request['id'], {'action': 'decline'})
        self.assertTrue(client.answer(sent)['result']['isError'])

    def test_the_connection_s_end_while_it_waits_stops_the_run(self):
        client = self.asking()
        _pending, _question, task_id = self.put(client)
        client.close()
        self.reach(task_id, rec.CANCELED)


class CancelTests(McpCase):
    def test_a_cancelled_call_s_run_is_stopped_and_it_is_never_answered(self):
        client = self.client()
        waiting = self.kit['kit_wait']
        asked = client.request('tools/call', {'name': 'kit_wait', 'arguments': {}})
        self.assertTrue(waiting.reached.wait(WAIT))
        client.notify('notifications/cancelled', {'requestId': asked, 'reason': 'The user stopped it'})
        self.assertTrue(waiting.stopped.wait(WAIT))
        self.reach(self.newest()['id'], rec.CANCELED)
        client.quiet(0.5)
        client.barrier()
        self.assertNotIn(asked, client.answers)
        # A cancel of an id unknown, answered or malformed is ignored.
        done = client.request('tools/call', {'name': 'kit_read', 'arguments': {'key': 'a'}})
        self.assertFalse(client.answer(done)['result']['isError'])
        for params in ({'requestId': done}, {'requestId': 'never'}, {'requestId': None}, {}, None):
            client.notify('notifications/cancelled', params)
        client.quiet()
        client.barrier()

    def test_a_cancel_that_comes_before_the_run_is_started_stops_it_once_started(self):
        client = self.client()
        entered, go = threading.Event(), threading.Event()
        real = self.engine.send

        def held(*args, **kwargs):
            entered.set()
            go.wait(WAIT)
            return real(*args, **kwargs)
        with patch.object(self.engine, 'send', held):
            asked = client.request('tools/call', {'name': 'kit_wait', 'arguments': {}})
            self.assertTrue(entered.wait(WAIT))
            client.notify('notifications/cancelled', {'requestId': asked})
            client.barrier()  # the cancel, read before it, has been taken
            go.set()
            task_id = until(lambda: self.runs() and self.newest()['id'], WAIT, 'no run was started')
        self.reach(task_id, rec.CANCELED)
        client.quiet(0.5)
        self.assertNotIn(asked, client.answers)

    def test_a_stream_that_ends_before_its_run_stops_the_run_and_refuses_the_call(self):
        client = self.client()
        waiting = self.kit['kit_wait']
        streams = []
        real = self.engine.subscribe_events

        def subscribe(*args, **kwargs):
            streams.append(real(*args, **kwargs))
            return streams[-1]
        with patch.object(self.engine, 'subscribe_events', subscribe):
            asked = client.request('tools/call', {'name': 'kit_wait', 'arguments': {}})
            self.assertTrue(waiting.reached.wait(WAIT))
            until(lambda: streams, WAIT, 'the run was not followed')
        self.engine.unsubscribe(streams[0])  # the stream ends before the run: `unsubscribed`, as `slow` would
        refused = client.answer(asked)['error']
        self.assertEqual((refused['code'], refused['message']),
                         (-32603, 'The call could not be followed to its end (unsubscribed)'))
        self.assertTrue(waiting.stopped.wait(WAIT))
        self.reach(self.newest()['id'], rec.CANCELED)

    def test_the_connection_s_end_stops_its_calls(self):
        client = self.client()
        waiting = self.kit['kit_wait']
        client.request('tools/call', {'name': 'kit_wait', 'arguments': {}})
        self.assertTrue(waiting.reached.wait(WAIT))
        client.close()
        self.assertTrue(waiting.stopped.wait(WAIT))
        self.reach(self.newest()['id'], rec.CANCELED)


class ProgressTests(McpCase):
    def test_a_call_with_a_progress_token_is_told_a_count_and_a_status_before_its_answer(self):
        client = self.client()
        asked = client.request('tools/call', {'name': 'kit_read', 'arguments': {'key': 'a'},
                                              '_meta': {'progressToken': 'p1'}})
        self.assertFalse(client.answer(asked)['result']['isError'])
        told = client.progress('p1')
        self.assertEqual(told, [{'progressToken': 'p1', 'progress': 1, 'message': 'Started'},
                                {'progressToken': 'p1', 'progress': 2, 'message': 'Calling kit_read'},
                                {'progressToken': 'p1', 'progress': 3, 'message': 'kit_read answered'}])
        client.quiet()  # nothing after the answer
        # Without a token, nothing is told.
        client.notices.clear()
        self.assertFalse(client.tool('kit_read', {'key': 'b'})['result']['isError'])
        self.assertEqual(client.notices, [])

    def test_progress_comes_while_the_call_runs_and_a_whole_number_token_is_kept(self):
        client = self.client()
        waiting = self.kit['kit_wait']
        asked = client.request('tools/call', {'name': 'kit_wait', 'arguments': {}, '_meta': {'progressToken': 7}})
        self.assertTrue(waiting.reached.wait(WAIT))
        first, second = client.read(), client.read()
        self.assertEqual([(notice['params']['progressToken'], notice['params']['progress']) for notice in (first, second)],
                         [(7, 1), (7, 2)])
        waiting.release()
        self.assertFalse(client.answer(asked)['result']['isError'])
        self.assertEqual([notice['params']['progress'] for notice in client.notices], [3])

    def test_a_model_s_reply_as_a_call_reads_it_is_told_to_no_client(self):
        self.db.settings.add_allowed_model('mcp', 'a41d', 'one')

        def chat(**kwargs):
            for content, thinking in (('', 'ponderosa'), ('sequoia ', ''), ('sequoia larch', '')):
                yield {'message': {'content': content, 'thinking': thinking}, 'done': False}
            yield {'message': {'content': ''}, 'done': True, 'done_reason': 'stop'}
        client = self.client()
        with provider_patch('chat', side_effect=chat), patch.object(executor, 'OUTPUT_SECONDS', 0.0), \
                patch.object(executor, 'PROGRESS_SECONDS', 0.0), \
                patch.object(self.runtime.context.services.catalog, 'models',
                             return_value=[('one', {'capabilities': ['completion']})]):
            asked = client.request('tools/call', {'name': 'generate_text', '_meta': {'progressToken': 'p1'},
                                                  'arguments': {'prompt': 'Hi', 'model': {'host': 'a41d', 'name': 'one'}}})
            result = client.answer(asked)['result']
        self.assertFalse(result['isError'], result)
        self.assertIn('sequoia larch', words({'result': result}))
        # The run's log has the reply as it came, and the client a count and the run's steps alone.
        outputs = [event['content'].get('output') for _s, event in self.stored(self.newest()['id'])
                   if event['type'] == ev.ACTIVITY_SNAPSHOT]
        self.assertEqual(outputs, [None, 'sequoia ', 'sequoia sequoia larch'])
        self.assertEqual(client.progress('p1'), [
            {'progressToken': 'p1', 'progress': count, 'message': said}
            for count, said in enumerate(('Started', 'Calling generate_text', 'generate_text answered'), 1)])
        for word in ('sequoia', 'larch', 'ponderosa'):
            self.assertNotIn(word, json.dumps(client.notices))


class TogetherTests(McpCase):
    def test_calls_made_together_run_one_after_another_in_order_each_answered_as_it_ends(self):
        client = self.client()
        waiting = self.kit['kit_wait']
        held = client.request('tools/call', {'name': 'kit_wait', 'arguments': {}}, request_id='held')
        self.assertTrue(waiting.reached.wait(WAIT))
        first = client.request('tools/call', {'name': 'kit_read', 'arguments': {'key': 'a'}}, request_id='first')
        second = client.request('tools/call', {'name': 'kit_read', 'arguments': {'key': 'b'}, '_meta':
                                               {'progressToken': 'second'}}, request_id='second')
        client.barrier()  # both calls have been taken
        client.quiet(0.5)  # they wait: neither is started, and nothing is told of them
        self.assertEqual((self.runs(), self.kit['kit_read'].calls), (1, []))
        waiting.release()
        self.assertEqual(words(client.answer(held)), 'released')
        self.assertFalse(client.answer(first)['result']['isError'])
        self.assertFalse(client.answer(second)['result']['isError'])
        self.assertEqual(self.kit['kit_read'].calls, [{'key': 'a'}, {'key': 'b'}])
        self.assertEqual(client.progress('second')[0]['message'], 'Started')
        rows, _total = self.db.runs.list_runs()
        self.assertEqual([row['request']['arguments'] for row in reversed(rows)], [{}, {'key': 'a'}, {'key': 'b'}])
        self.assertEqual(len({row['session_id'] for row in rows}), 1)

    def test_a_call_cancelled_while_it_waits_is_never_started_and_never_answered(self):
        client = self.client()
        waiting = self.kit['kit_wait']
        held = client.request('tools/call', {'name': 'kit_wait', 'arguments': {}})
        self.assertTrue(waiting.reached.wait(WAIT))
        dropped = client.request('tools/call', {'name': 'kit_read', 'arguments': {'key': 'a'}})
        kept = client.request('tools/call', {'name': 'kit_read', 'arguments': {'key': 'b'}})
        client.notify('notifications/cancelled', {'requestId': dropped})
        client.barrier()
        waiting.release()
        self.assertEqual(words(client.answer(held)), 'released')
        self.assertFalse(client.answer(kept)['result']['isError'])
        client.quiet(0.5)
        self.assertNotIn(dropped, client.answers)
        self.assertEqual((self.runs(), self.kit['kit_read'].calls), (2, [{'key': 'b'}]))

    def test_the_next_call_starts_only_once_a_cancelled_run_has_ended(self):
        # A run that is slow to stop (here its cancel is held back) keeps the next call waiting: two runs of the
        # connection never go on side by side.
        client = self.client()
        waiting = self.kit['kit_wait']
        entered, go = threading.Event(), threading.Event()
        real = self.engine.cancel_task

        def slow(*args, **kwargs):
            entered.set()
            go.wait(WAIT)
            return real(*args, **kwargs)
        with patch.object(self.engine, 'cancel_task', slow):
            stopped = client.request('tools/call', {'name': 'kit_wait', 'arguments': {}})
            self.assertTrue(waiting.reached.wait(WAIT))
            client.notify('notifications/cancelled', {'requestId': stopped})
            self.assertTrue(entered.wait(WAIT))
            following = client.request('tools/call', {'name': 'kit_read', 'arguments': {'key': 'a'}})
            client.quiet(0.5)
            self.assertEqual((self.runs(), self.kit['kit_read'].calls), (1, []))
            go.set()
            self.assertFalse(client.answer(following)['result']['isError'])
        self.assertNotIn(stopped, client.answers)
        rows, _total = self.db.runs.list_runs()
        self.assertEqual([row['state'] for row in reversed(rows)], [rec.CANCELED, rec.COMPLETED])

    def test_an_id_in_use_by_a_call_running_is_refused(self):
        client = self.client()
        waiting = self.kit['kit_wait']
        client.request('tools/call', {'name': 'kit_wait', 'arguments': {}}, request_id='same')
        self.assertTrue(waiting.reached.wait(WAIT))
        client.request('tools/call', {'name': 'kit_read', 'arguments': {'key': 'a'}}, request_id='same')
        refused = client.read()
        self.assertEqual((refused['id'], refused['error']['code']), ('same', -32600))
        client.request('tools/call', {'name': 'kit_read'}, request_id='same')
        refused = client.read()
        self.assertEqual((refused['id'], refused['error']['code']), ('same', -32600))
        waiting.release()
        self.assertEqual(words(client.answer('same')), 'released')
        self.assertEqual(self.kit['kit_read'].calls, [])


class SessionTests(McpCase):
    """A client's calls are runs of one Tureen session, made by its first call: in the first form the connection's,
    in the second its name's."""

    def session_of(self, task_id) -> dict:
        return self.db.runs.get_session(self.db.runs.get_run(task_id)['session_id'])

    def test_a_client_s_calls_are_runs_of_one_session_of_origin_mcp_titled_by_its_name_cleaned(self):
        client = self.client(name='Edi\x1btor\u202e  of\nmine\x00')
        self.assertFalse(client.tool('kit_read', {'key': 'a'})['result']['isError'])
        first = self.newest()
        self.assertFalse(client.tool('kit_read', {'key': 'b'})['result']['isError'])
        second = self.newest()
        self.assertEqual(first['session_id'], second['session_id'])
        session = self.session_of(second['id'])
        self.assertEqual((session['origin'], session['kind'], session['title']),
                         ('mcp', 'tool', 'MCP: Edi\ufffdtor\ufffd of mine\ufffd'))
        self.assertEqual(mcp_server.session_title('Editor'), 'MCP: Editor')
        self.assertEqual(len(mcp_server.session_title('x' * 500)), 505)
        # The engine cuts a title to a session title's length.
        client.close()
        other = self.client(name='y' * 500)
        self.assertFalse(other.tool('kit_read', {'key': 'c'})['result']['isError'])
        self.assertEqual(self.session_of(self.newest()['id'])['title'], 'MCP: ' + 'y' * 75)
        # The connection's end leaves its session and runs in the record; the window's history does not list it.
        self.assertEqual(self.db.runs.list_runs(session_id=session['id'])[1], 2)
        def listed(origin):
            return {row['contextId'] for row in self.engine.list_sessions({'origin': origin})['sessions']}
        self.assertIn(session['id'], listed('mcp'))
        self.assertNotIn(session['id'], listed('window'))

    def test_another_client_has_a_session_of_its_own(self):
        one, two = self.client(), self.other()
        self.assertFalse(one.tool('kit_read', {'key': 'a'})['result']['isError'])
        first = self.newest()['session_id']
        self.assertFalse(two.tool('kit_read', {'key': 'b'})['result']['isError'])
        second = self.newest()['session_id']
        self.assertFalse(one.tool('kit_read', {'key': 'c'})['result']['isError'])
        self.assertNotEqual(first, second)
        self.assertEqual(self.newest()['session_id'], first)

    def test_a_handle_resolves_in_a_later_call_of_the_same_session_and_not_from_another(self):
        one, two = self.client(), self.other()
        self.assertIn('stored text#1', words(one.tool('kit_store', {'kind': 'text', 'text': 'kept'})))
        taken = one.tool('kit_take', {'prompt': 'p', 'image': {'ref': 'text#1'}})['result']
        self.assertFalse(taken['isError'], taken)
        self.assertEqual(self.handles['kit_take'].read, [('text#1', b'kept', 'text/plain')])
        refused = two.tool('kit_take', {'prompt': 'p', 'image': {'ref': 'text#1'}})['result']
        self.assertTrue(refused['isError'])
        self.assertIn('There is no artifact text#1 in this session.', words({'result': refused}))
        self.assertEqual(len(self.handles['kit_take'].read), 1)

    def test_a_stored_result_is_read_a_page_at_a_time_with_read_result(self):
        # WP-277: read_result (listed as read only: `READ_ONLY`) reads its own session's results a page at a time.
        one = self.client()
        text = ''.join(f'line {number}\n' for number in range(4000))
        self.assertIn('stored text#1', words(one.tool('kit_store', {'kind': 'text', 'text': text})))
        first = one.tool('read_result', {'result': {'ref': 'text#1'}})['result']
        self.assertFalse(first['isError'], first)
        said = words({'result': first})
        self.assertTrue(said.startswith('text#1 — characters 0 to '), said[:80])
        offset = int(said.rsplit('offset ', 1)[1].split()[0])
        self.assertTrue(text.startswith(said.split('\n\n', 1)[1].rsplit('\n\n[', 1)[0]))
        last = words(one.tool('read_result', {'result': {'ref': 'text#1'}, 'offset': offset, 'limit': 20}))
        self.assertIn(text[offset:offset + 20], last)


    def moved_to_the_history(self, session_id):
        """The session moved out of the activity, as a keep in the history would move it: written in the store, since
        `sessions/update` moves a command's session alone."""
        with self.db.runs._get_conn() as conn:
            conn.execute("UPDATE sessions SET origin='window' WHERE id=?", (session_id,))
            conn.commit()

    def test_a_session_deleted_or_moved_out_of_the_activity_takes_no_more_calls(self):
        client = self.client(name='Editor')
        self.assertFalse(client.tool('kit_read', {'key': 'a'})['result']['isError'])
        first = self.newest()['session_id']
        self.engine.delete_session({'contextId': first})
        self.assertFalse(client.tool('kit_read', {'key': 'b'})['result']['isError'])
        second = self.newest()['session_id']
        self.assertNotEqual(second, first)
        self.assertEqual(self.session_of(self.newest()['id'])['title'], 'MCP: Editor')
        self.assertIsNone(self.db.runs.get_session(first))
        self.moved_to_the_history(second)
        self.assertFalse(client.tool('kit_read', {'key': 'c'})['result']['isError'])
        third = self.newest()['session_id']
        self.assertNotIn(third, (first, second))
        self.assertEqual(self.session_of(self.newest()['id'])['origin'], 'mcp')
        self.assertEqual(self.session_of(self.newest()['id'])['title'], 'MCP: Editor')
        # The kept session is left as it was: its one run, and no other.
        self.assertEqual(self.db.runs.list_runs(session_id=second)[1], 1)
        self.assertFalse(client.tool('kit_read', {'key': 'd'})['result']['isError'])
        self.assertEqual(self.newest()['session_id'], third)

    def test_a_call_running_as_its_session_leaves_the_activity_ends_in_it_and_the_next_starts_another(self):
        client = self.client(name='Editor')
        waiting = self.kit['kit_wait']
        held = client.request('tools/call', {'name': 'kit_wait', 'arguments': {}})
        self.assertTrue(waiting.reached.wait(WAIT))
        later = client.request('tools/call', {'name': 'kit_read', 'arguments': {'key': 'a'}})
        client.barrier()
        running = self.newest()
        self.moved_to_the_history(running['session_id'])
        waiting.release()
        self.assertEqual(words(client.answer(held)), 'released')
        self.assertFalse(client.answer(later)['result']['isError'])
        self.assertEqual(self.db.runs.get_run(running['id'])['session_id'], running['session_id'])
        self.assertEqual(self.db.runs.get_run(running['id'])['state'], rec.COMPLETED)
        self.assertNotEqual(self.newest()['session_id'], running['session_id'])
        self.assertEqual(self.db.runs.list_runs(session_id=running['session_id'])[1], 1)


class LimitTests(McpCase):
    """The `mcp` profile's limits count across a session's calls, each of which is a run."""

    def refused_as_a_limit(self, client, name, arguments, what):
        result = client.tool(name, arguments)['result']
        self.assertTrue(result['isError'])
        self.assertEqual(words({'result': result}), f'The run has reached {what}, so {name} was not run.')
        _message, code, _metadata = self.failed(self.newest()['id'])
        self.assertEqual(code, tool_run.LIMIT)

    def test_fifty_calls_and_the_fifty_first_is_refused_as_a_limit(self):
        client = self.client()
        for number in range(50):
            self.assertFalse(client.tool('kit_read', {'key': str(number)})['result']['isError'], number)
        self.refused_as_a_limit(client, 'kit_read', {'key': 'last'}, 'its limit of tool calls')
        self.assertEqual(len(self.kit['kit_read'].calls), 50)
        self.assertEqual(self.runs(), 51)
        # Another session has its own count.
        self.assertFalse(self.other().tool('kit_read', {'key': 'other'})['result']['isError'])

    def test_a_lower_limit_counts_only_the_calls_that_ran(self):
        self.db.settings.set('limits.max_tool_calls', 2, profile='mcp')
        client = self.client()
        self.assertTrue(client.tool('kit_read', {})['result']['isError'])  # no run: arguments that do not fit
        self.db.rules.add('tool', 'deny', profile='mcp', tool='kit_tags')
        self.assertTrue(client.tool('kit_tags', {'tags': 'one'})['result']['isError'])  # refused: not counted
        for key in ('a', 'b'):
            self.assertFalse(client.tool('kit_read', {'key': key})['result']['isError'])
        self.refused_as_a_limit(client, 'kit_read', {'key': 'c'}, 'its limit of tool calls')
        self.refused_as_a_limit(client, 'kit_priced', {}, 'its limit of tool calls')

    def test_the_cost_budget_counts_what_the_connection_s_calls_spent(self):
        self.db.settings.set('limits.cost_budget', 0.9, profile='mcp')
        client = self.client()
        for _turn in range(2):
            self.assertFalse(client.tool('kit_priced', {'cost': 0.5})['result']['isError'])
        self.refused_as_a_limit(client, 'kit_priced', {'cost': 0.5}, 'its cost budget')
        self.assertEqual(len(self.kit['kit_priced'].calls), 2)
        self.assertFalse(self.other().tool('kit_priced', {'cost': 0.5})['result']['isError'])


class ImageTests(McpCase):
    """An image the tool stored is inline up to `INLINE_MOST` bytes (C14), and a link the client reads back above."""

    def store(self, client, data: bytes) -> dict:
        result = client.tool('kit_store', {'kind': 'image', 'data': base64.b64encode(data).decode('ascii'),
                                           'media_type': 'image/png'})['result']
        self.assertFalse(result['isError'], result)
        return result

    def test_an_image_of_the_size_is_inline_and_one_byte_more_is_a_link_that_reads_back_whole(self):
        client = self.client()
        under = padded(mcp_server.INLINE_MOST)
        image, = [part for part in self.store(client, under)['content'] if part['type'] != 'text']
        self.assertEqual((image['type'], base64.b64decode(image['data']), image['mimeType']),
                         ('image', under, 'image/png'))
        over = padded(mcp_server.INLINE_MOST + 1)
        link, = [part for part in self.store(client, over)['content'] if part['type'] != 'text']
        artifact_id = parse_artifact_url(link['uri'])
        self.assertEqual(link, {'type': 'resource_link', 'uri': artifact_url(artifact_id), 'name': 'image#2',
                                'description': mcp_server.LINKED, 'mimeType': 'image/png', 'size': len(over)})
        read = client.result('resources/read', {'uri': link['uri']})
        content, = read['contents']
        self.assertEqual((content['uri'], content['mimeType']), (link['uri'], 'image/png'))
        data = base64.b64decode(content['blob'])
        self.assertEqual(data, over)
        self.assertEqual(hashlib.sha256(data).hexdigest(), self.engine.artifact_held(artifact_id)['sha256'])

    def test_an_image_that_would_take_the_answer_past_its_line_is_a_link(self):
        client = self.client()
        asked = client.request('tools/call', {'name': 'kit_store', 'arguments': {
            'kind': 'image', 'data': base64.b64encode(PNG).decode('ascii'), 'media_type': 'image/png'}})
        inline = client.answer(asked)
        whole = {**inline, 'result': {**inline['result'], **client.envelopes.get(asked, {})}}  # as it was written
        line = len(json.dumps(whole, ensure_ascii=False, separators=(',', ':')).encode()) + 1
        self.assertIn('image', [part['type'] for part in inline['result']['content']])
        with patch.object(mcp_server, 'LINE_MOST', line - 10):
            linked = self.store(client, PNG)
        self.assertEqual([part['type'] for part in linked['content']], ['text', 'resource_link'])
        self.assertEqual(base64.b64decode(client.result('resources/read', {'uri': linked['content'][1]['uri']})
                                          ['contents'][0]['blob']), PNG)


class ResourceTests(McpCase):
    """`resources/read` gives back the artifacts a client may read: in the first form those of the connection's own
    session, in the second those of any MCP session; and nothing else."""

    def stored(self, client) -> str:
        """The URL of a text a call of `client` stored."""
        client.tool('kit_store', {'kind': 'text', 'text': 'kept'})
        return artifact_url(self.db.artifacts.find(self.newest()['session_id'], 'text#1')['id'])

    def test_with_nothing_shared_the_list_is_empty_and_a_text_artifact_reads_back_as_text(self):
        client = self.client()
        self.assertEqual(client.result('resources/list'), {'resources': []})
        self.assertEqual(client.result('resources/templates/list', {'cursor': 'x'}),
                         {'resourceTemplates': resources.TEMPLATES})
        uri = self.stored(client)
        self.assertEqual(client.result('resources/read', {'uri': uri}),
                         {'contents': [{'uri': uri, 'mimeType': 'text/plain', 'text': 'kept'}]})

    def test_an_unknown_artifact_and_any_other_uri_are_not_found(self):
        one = self.client()
        before = artifact_url(str(uuid.uuid4()))
        self.assertEqual(one.call('resources/read', {'uri': before})['error'], self.not_found(before))  # no session
        self.stored(one)
        for asked in (artifact_url(str(uuid.uuid4())), 'tureen:artifact/x', 'file:///etc/hostname'):
            with self.subTest(asked=asked):
                self.assertEqual(one.call('resources/read', {'uri': asked})['error'], self.not_found(asked))
        for params in ({}, {'uri': 3}, {'uri': ''}):
            with self.subTest(params=params):
                self.assertEqual(one.call('resources/read', params)['error']['code'], -32602)

    def test_an_artifact_of_a_window_s_session_or_of_none_is_not_found(self):
        task = self.call('kit_store', {'kind': 'text', 'text': 'the window\'s'})
        self.reach(task['id'], rec.COMPLETED)
        session = self.db.runs.get_session(self.newest()['session_id'])
        self.assertEqual(session['origin'], 'window')
        held = artifact_url(self.db.artifacts.find(session['id'], 'text#1')['id'])
        loose = artifact_url(self.engine.write_artifact({'mediaType': 'text/plain',
                                                         'data': base64.b64encode(b'x').decode('ascii')})['artifactId'])
        client = self.client()
        self.stored(client)
        for uri in (held, loose):
            with self.subTest(uri=uri):
                self.assertEqual(client.call('resources/read', {'uri': uri})['error'], self.not_found(uri))


class FirstFormResourceTests(McpCase):
    def test_another_connection_s_artifact_is_not_found_nor_one_read_before_initialize(self):
        one, two = self.client(), self.client()
        one.tool('kit_store', {'kind': 'text', 'text': 'kept'})
        uri = artifact_url(self.db.artifacts.find(self.newest()['session_id'], 'text#1')['id'])
        two.tool('kit_read', {'key': 'a'})  # the second has a session of its own
        self.assertEqual(two.call('resources/read', {'uri': uri})['error'], self.not_found(uri))
        fresh = self.client(initialize=False)
        self.assertEqual(fresh.call('resources/read', {'uri': uri})['error']['code'], -32600)


class LineLimitTests(McpCase):
    def test_a_bridged_line_over_the_limit_is_answered_with_no_id_and_the_connection_closed(self):
        path = os.path.join(os.path.dirname(self.path), 'small')
        server = Server(path, EngineService(self.engine, f'unix:{path}', '0.0-test'), line_limit=1024).start()
        self.addCleanup(server.stop)
        client = McpClient(path)
        self.addCleanup(client.close)
        client.send({'jsonrpc': '2.0', 'id': 1, 'method': 'ping', 'params': {'pad': 'x' * 2048}})
        refused = client.read()
        self.assertEqual(refused, {'jsonrpc': '2.0', 'error': {'code': -32600, 'message': 'A line is over the limit'}})
        with self.assertRaises(AssertionError):
            client.read(WAIT)  # the connection ended


class SecondForm:
    """Before an `McpCase` class: its tests run again in the second form."""
    FORM = SECOND


class SecondFormListTests(SecondForm, ListTests):
    pass


class SecondFormCallTests(SecondForm, CallTests):
    pass


class SecondFormEndingTests(SecondForm, EndingTests):
    pass


class SecondFormCardTests(SecondForm, CardTests):
    pass


class SecondFormElicitationTests(SecondForm, ElicitationTests):
    pass


class SecondFormStateTests(SecondForm, Eliciting):
    """What the second form's alone has: the `requestState`, which one retry of the same call by the same client
    takes once, on any of its connections, while the run waits."""

    def retry(self, client, pending, answered=None, state=None, **changed) -> dict:
        params, key, given = pending
        sent = {**params, **changed, 'requestState': given if state is None else state}
        if answered is not None:
            sent['inputResponses'] = {key: answered}
        return client.call('tools/call', sent)

    def test_a_state_is_taken_once_by_its_own_client_s_retry_of_the_same_call(self):
        client = self.asking()
        pending, _question, task_id = self.put(client)
        refused = {'code': -32602, 'message': mcp_server.STATE_WORDS}
        accept = {'action': 'accept'}
        self.assertEqual(self.retry(self.asking('another'), pending, accept)['error'], refused)
        self.assertEqual(self.retry(client, pending, accept, state='unknown')['error'], refused)
        self.assertEqual(self.retry(client, pending, accept, arguments={'url': 'http://example.org/other'})['error'],
                         refused)
        self.assertEqual(self.retry(client, pending, accept, name='kit_site')['error'], refused)
        self.assertEqual(self.state(task_id), rec.AUTH_REQUIRED)
        self.assertFalse(self.retry(client, pending, accept)['result']['isError'])
        self.assertEqual(self.retry(client, pending, accept)['error'], refused)  # used
        self.assertEqual(self.kit['kit_network'].calls, [NETWORK_CALL])

    def test_a_call_never_retried_lets_its_session_s_queue_go_at_the_wait(self):
        self.db.settings.set('approval.wait_seconds', 1)
        client = self.asking()
        _pending, _question, task_id = self.put(client)
        queued = client.request('tools/call', {'name': 'kit_read', 'arguments': {'key': 'a'}})
        self.assertFalse(client.answer(queued)['result']['isError'])
        self.assertEqual(self.failed(task_id)[1], tool_run.UNANSWERED)
        self.assertEqual(self.kit['kit_read'].calls, [{'key': 'a'}])

    def test_a_window_s_cancel_while_it_waits_drops_the_state(self):
        client = self.asking()
        pending, _question, task_id = self.put(client)
        self.engine.cancel_task({'id': task_id})
        self.reach(task_id, rec.CANCELED)
        refused = self.retry(client, pending, {'action': 'accept'})
        self.assertEqual(refused['error'], {'code': -32602, 'message': mcp_server.STATE_WORDS})
        self.assertEqual(self.kit['kit_network'].calls, [])

    def test_a_retry_that_does_not_answer_is_asked_again_under_a_new_state(self):
        client = self.asking()
        pending, _question, task_id = self.put(client)
        again = self.retry(client, pending)
        result = again['result']
        self.assertEqual(client.envelopes[again['id']]['resultType'], 'input_required')
        self.assertNotEqual(result['requestState'], pending[2])
        self.assertEqual(list(result['inputRequests']), [pending[1]])
        self.assertEqual(self.retry(client, pending, {'action': 'accept'})['error']['code'], -32602)
        renewed = (pending[0], pending[1], result['requestState'])
        self.assertFalse(self.retry(client, renewed, {'action': 'accept'})['result']['isError'])
        self.assertEqual(self.answered_by(task_id), ('client', 'accept', ev.RESOLVED))

    def test_the_retry_may_come_on_another_connection_and_the_waiting_call_holds_the_queue(self):
        first, second = self.asking(), self.asking()
        pending, _question, task_id = self.put(first)
        queued = second.request('tools/call', {'name': 'kit_read', 'arguments': {'key': 'a'}})
        second.barrier()
        second.quiet(0.5)
        self.assertEqual(self.kit['kit_read'].calls, [])  # held behind the call that waits
        first.close()  # the connection is not the call: the run goes on waiting
        until(lambda: not self.engine.starter_here(task_id), WAIT, 'the server did not see the connection close')
        self.assertEqual(self.state(task_id), rec.AUTH_REQUIRED)
        self.assertFalse(self.retry(second, pending, {'action': 'accept'})['result']['isError'])
        self.assertFalse(second.answer(queued)['result']['isError'])
        self.assertEqual((self.kit['kit_network'].calls, self.kit['kit_read'].calls), ([NETWORK_CALL], [{'key': 'a'}]))


class SecondFormCancelTests(SecondForm, CancelTests):
    pass


class SecondFormProgressTests(SecondForm, ProgressTests):
    pass


class SecondFormTogetherTests(SecondForm, TogetherTests):
    pass


class SecondFormSessionTests(SecondForm, SessionTests):
    pass


class SecondFormLimitTests(SecondForm, LimitTests):
    pass


class SecondFormImageTests(SecondForm, ImageTests):
    pass


class SecondFormResourceTests(SecondForm, ResourceTests):
    pass


SERVER_INFO = {'name': 'tureen', 'title': 'Tureen', 'version': '0.0-test'}
# Every revision the server supports, as `server/discover` and an unsupported revision's error list them.
EVERY_REVISION = ['2026-07-28', '2025-11-25', '2025-06-18', '2025-03-26', '2024-11-05']


class ModernTests(SecondForm, McpCase):
    """What the second form alone has: no opening, `server/discover`, each request's own `_meta`, the fields each
    result must carry, and the codes this revision gives."""

    def envelope(self, ttl=None, scope=None) -> dict:
        made: dict = {'resultType': 'complete', '_meta': {jsonrpc.META_SERVER: SERVER_INFO}}
        if ttl is not None:
            made.update(ttlMs=ttl, cacheScope=scope)
        return made

    def test_discover_is_answered_at_once_from_what_the_server_knows(self):
        client = self.client()
        asked = client.request('server/discover')
        self.assertEqual(client.answer(asked)['result'], {'supportedVersions': EVERY_REVISION,
                                                          'capabilities': {
                                                              'tools': {'listChanged': False}, 'resources': {},
                                                              'extensions': {jsonrpc.TASKS: {}}}})
        self.assertEqual(client.envelopes[asked], self.envelope(3_600_000, 'public'))
        # The engine is not asked anything: a server with an engine that answers nothing answers it the same.
        engine, sent = Mock(), []
        server = mcp_server.Connection(engine, types.SimpleNamespace(kind='mcp', profile='mcp', marked=False),
                                       sent.append, '0.0-test')
        line = {'jsonrpc': '2.0', 'id': 1, 'method': 'server/discover', 'params': {'_meta': client.meta()}}
        server.take(json.dumps(line).encode())
        self.assertEqual(sent[0]['result']['supportedVersions'], EVERY_REVISION)
        self.assertEqual(engine.mock_calls, [mock_call.holder('mcp')])
        self.assertEqual(self.runs(), 0)

    def test_each_result_carries_the_fields_this_form_requires(self):
        client = self.client()
        for method, params, ttl, scope in (('tools/list', None, 60_000, 'public'),
                                           ('resources/list', None, 60_000, 'private'),
                                           ('resources/templates/list', None, 3_600_000, 'public'),
                                           ('tools/call', {'name': 'kit_read', 'arguments': {'key': 'a'}}, None, None),
                                           ('tools/call', {'name': 'kit_read', 'arguments': {}}, None, None)):
            with self.subTest(method=method, params=params):
                asked = client.request(method, params)
                self.assertIn('result', client.answer(asked))
                self.assertEqual(client.envelopes[asked], self.envelope(ttl, scope))
        client.tool('kit_store', {'kind': 'text', 'text': 'kept'})
        uri = artifact_url(self.db.artifacts.find(self.newest()['session_id'], 'text#1')['id'])
        asked = client.request('resources/read', {'uri': uri})
        self.assertIn('result', client.answer(asked))
        self.assertEqual(client.envelopes[asked], self.envelope(86_400_000, 'private'))
        # The first form's results carry none of them.
        client.initialize()
        self.assertEqual(set(client.result('tools/list', form=FIRST)), {'tools'})

    def test_a_request_without_its_revision_or_capabilities_is_invalid_params(self):
        client = self.client()
        version, capabilities, info = jsonrpc.META_VERSION, jsonrpc.META_CAPABILITIES, jsonrpc.META_CLIENT
        whole = client.meta()
        for method, meta in (('server/discover', None), ('server/discover', {}),
                             ('tools/list', {info: whole[info]}),
                             ('tools/list', {version: '2026-07-28', info: whole[info]}),
                             ('tools/call', {capabilities: {}, info: whole[info]}),
                             ('tools/list', {**whole, version: 3}),
                             ('tools/list', {**whole, capabilities: []}),
                             ('tools/list', {**whole, info: {'name': 'scripted'}}),
                             ('tools/list', {**whole, info: 'scripted'})):
            with self.subTest(method=method, meta=meta):
                params = {} if meta is None else {'_meta': meta}
                if method == 'tools/call':
                    params.update(name='kit_read', arguments={'key': 'a'})
                refused = client.call(method, params, raw=True)['error']
                self.assertEqual(refused['code'], -32602)
        self.assertEqual((self.runs(), self.kit['kit_read'].calls), (0, []))

    def test_a_revision_not_served_is_refused_with_the_revisions_that_are(self):
        client = self.client()
        for asked in ('2025-11-25', '2099-01-01'):
            with self.subTest(asked=asked):
                refused = client.call('tools/call', {'name': 'kit_read', 'arguments': {'key': 'a'},
                                                     '_meta': {jsonrpc.META_VERSION: asked}})['error']
                self.assertEqual(refused, {'code': -32022, 'message': 'Unsupported protocol version',
                                           'data': {'supported': EVERY_REVISION, 'requested': asked}})
        self.assertEqual((self.runs(), self.kit['kit_read'].calls), (0, []))

    def test_methods_this_revision_does_not_have_are_unknown(self):
        client = self.client()
        for method in ('ping', 'initialize', 'prompts/list', 'resources/subscribe', 'logging/setLevel', 'SendMessage'):
            with self.subTest(method=method):
                self.assertEqual(client.call(method, {})['error'], {'code': -32601, 'message': f'No method {method}'})
        # `initialize` with the second form's `_meta` opened nothing: the first form still waits for its own.
        refused = client.call('tools/list', {}, form=FIRST)['error']
        self.assertEqual(refused, {'code': -32600, 'message': 'initialize comes first'})

    def test_the_engine_s_own_codes_are_sent_as_an_internal_error(self):
        for error in (UnsupportedOperationError('Stopping', {'reason': 'test'}), SessionNotFoundError('Gone'),
                      InvalidParamsError('Bad')):
            with self.subTest(code=error.code):
                sent = mcp_server.modern_error(error)
                if error.code == -32602:
                    self.assertIs(sent, error)
                else:
                    self.assertEqual(sent.to_error(), {'code': -32603, 'message': error.message,
                                                       'data': {'engineError': error.to_error()}})
                mcp_schema.check(jsonrpc.error_response(1, sent), 'JSONRPCErrorResponse', SECOND)

    def test_probe_then_initialize_is_served_in_the_first_form(self):
        client = self.client()
        client.barrier()  # the probe a dual-era client sends first
        client.revision = FIRST
        result = client.initialize(name='Editor')
        self.assertEqual(result['protocolVersion'], '2025-11-25')
        self.assertNotIn('resultType', result)
        self.assertEqual(set(client.result('tools/list')), {'tools'})
        called = client.tool('kit_read', {'key': 'a'})['result']
        self.assertEqual(set(called), {'content', 'structuredContent', 'isError'})
        self.assertEqual(self.db.runs.get_session(self.newest()['session_id'])['title'], 'MCP: Editor')
        self.assertEqual(client.result('ping'), {})

    def test_each_request_on_one_connection_is_served_in_its_own_form(self):
        client = self.client(name='Editor')
        # A first-form request with no initialize yet is refused as that form refuses it; a second-form one is served.
        refused = client.call('tools/call', {'name': 'kit_read', 'arguments': {'key': 'a'}}, form=FIRST)['error']
        self.assertEqual(refused, {'code': -32600, 'message': 'initialize comes first'})
        client.initialize(name='Editor')
        modern = client.request('tools/call', {'name': 'kit_store', 'arguments': {'kind': 'text', 'text': 'new'}})
        self.assertFalse(client.answer(modern)['result']['isError'])
        self.assertEqual(client.envelopes[modern]['resultType'], 'complete')
        named = self.newest()['session_id']
        old = client.request('tools/call', {'name': 'kit_store', 'arguments': {'kind': 'text', 'text': 'old'}},
                             form=FIRST)
        self.assertFalse(client.answer(old)['result']['isError'])
        self.assertNotIn(old, client.envelopes)
        connection = self.newest()['session_id']
        # The connection's session and the name's are two, though the name is the same.
        self.assertNotEqual(named, connection)
        self.assertEqual({self.db.runs.get_session(named)['title'], self.db.runs.get_session(connection)['title']},
                         {'MCP: Editor'})
        new_uri = artifact_url(self.db.artifacts.find(named, 'text#1')['id'])
        old_uri = artifact_url(self.db.artifacts.find(connection, 'text#1')['id'])
        # Each form reads back as it does: the second any MCP session's, the first only the connection's own.
        self.assertEqual(client.result('resources/read', {'uri': old_uri})['contents'][0]['text'], 'old')
        self.assertEqual(client.result('resources/read', {'uri': old_uri}, form=FIRST)['contents'][0]['text'], 'old')
        self.assertEqual(client.call('resources/read', {'uri': new_uri}, form=FIRST)['error']['code'], -32002)
        self.assertEqual(client.result('ping', form=FIRST), {})


class NamedSessionTests(SecondForm, McpCase):
    """The second form's sessions: one for each client's name, whichever connection its calls come on."""

    def session(self) -> dict:
        return self.db.runs.get_session(self.newest()['session_id'])

    def test_two_connections_of_one_name_share_its_session_and_its_limits(self):
        self.db.settings.set('limits.max_tool_calls', 2, profile='mcp')
        one, two = self.client(name='Editor'), self.client(name='Editor')
        self.assertFalse(one.tool('kit_read', {'key': 'a'})['result']['isError'])
        first = self.session()
        self.assertFalse(two.tool('kit_read', {'key': 'b'})['result']['isError'])
        self.assertEqual(self.session()['id'], first['id'])
        self.assertEqual(first['title'], 'MCP: Editor')
        result = one.tool('kit_read', {'key': 'c'})['result']
        self.assertEqual(words({'result': result}),
                         'The run has reached its limit of tool calls, so kit_read was not run.')
        # Another name has a session of its own, with its own count.
        self.assertFalse(self.client(name='Other').tool('kit_read', {'key': 'd'})['result']['isError'])
        self.assertNotEqual(self.session()['id'], first['id'])
        self.assertEqual(self.session()['title'], 'MCP: Other')

    def test_the_daemon_s_log_names_each_client_once_at_its_first_request(self):
        with self.assertLogs('src.mcp.server', 'INFO') as logged:
            one, two = self.client(name='Edi\x1btor'), self.client(name='Edi\x1btor')
            one.result('tools/list')
            self.assertFalse(two.tool('kit_read', {'key': 'a'})['result']['isError'])
            one.barrier()
            unnamed = self.client(name=None)
            unnamed.barrier()
            unnamed.result('tools/list')
        self.assertEqual([line for line in logged.output if 'MCP client' in line],
                         ['INFO:src.mcp.server:MCP client Edi\ufffdtor 1.0, revision 2026-07-28 (second form)',
                          'INFO:src.mcp.server:An unnamed MCP client, revision 2026-07-28 (second form)'])

    def test_a_handle_from_one_connection_resolves_on_another_of_the_same_name(self):
        one, two = self.client(name='Editor'), self.client(name='Editor')
        self.assertIn('stored text#1', words(one.tool('kit_store', {'kind': 'text', 'text': 'kept'})))
        taken = two.tool('kit_take', {'prompt': 'p', 'image': {'ref': 'text#1'}})['result']
        self.assertFalse(taken['isError'], taken)
        self.assertEqual(self.handles['kit_take'].read, [('text#1', b'kept', 'text/plain')])
        refused = self.client(name='Other').tool('kit_take', {'prompt': 'p', 'image': {'ref': 'text#1'}})['result']
        self.assertIn('There is no artifact text#1 in this session.', words({'result': refused}))

    def test_a_name_s_calls_wait_for_each_other_across_connections_and_another_name_s_do_not(self):
        waiting = self.kit['kit_wait']
        one, two, other = self.client(name='Editor'), self.client(name='Editor'), self.client(name='Other')
        held = one.request('tools/call', {'name': 'kit_wait', 'arguments': {}})
        self.assertTrue(waiting.reached.wait(WAIT))
        queued = two.request('tools/call', {'name': 'kit_read', 'arguments': {'key': 'a'}})
        two.barrier()
        two.quiet(0.5)
        self.assertEqual(self.kit['kit_read'].calls, [])
        self.assertFalse(other.tool('kit_read', {'key': 'b'})['result']['isError'])  # not held
        waiting.release()
        self.assertEqual(words(one.answer(held)), 'released')
        self.assertFalse(two.answer(queued)['result']['isError'])
        self.assertEqual(self.kit['kit_read'].calls, [{'key': 'b'}, {'key': 'a'}])

    def test_a_cancel_and_a_connection_s_end_stop_only_that_connection_s_calls(self):
        waiting = self.kit['kit_wait']
        one, two, three = (self.client(name='Editor') for _each in range(3))
        held = one.request('tools/call', {'name': 'kit_wait', 'arguments': {}}, request_id='same')
        self.assertTrue(waiting.reached.wait(WAIT))
        two.request('tools/call', {'name': 'kit_read', 'arguments': {'key': 'two'}}, request_id='same')
        kept = three.request('tools/call', {'name': 'kit_read', 'arguments': {'key': 'three'}})
        three.notify('notifications/cancelled', {'requestId': 'same'})  # names no request of its own
        three.barrier()
        two.close()  # its waiting call goes; the run of the first goes on
        self.assertFalse(waiting.stopped.wait(0.5))
        waiting.release()
        self.assertEqual(words(one.answer(held)), 'released')
        self.assertFalse(three.answer(kept)['result']['isError'])
        self.assertEqual(self.kit['kit_read'].calls, [{'key': 'three'}])
        # The first's end stops its run, and the next of the name's calls then runs.
        waiting.reached.clear()
        waiting.released.clear()
        one.request('tools/call', {'name': 'kit_wait', 'arguments': {}})
        self.assertTrue(waiting.reached.wait(WAIT))
        after = three.request('tools/call', {'name': 'kit_read', 'arguments': {'key': 'after'}})
        one.close()
        self.assertTrue(waiting.stopped.wait(WAIT))
        self.assertFalse(three.answer(after)['result']['isError'])

    def test_a_client_with_no_name_has_the_unnamed_session(self):
        for name in (None, ' \n'):
            with self.subTest(name=name):
                self.assertFalse(self.client(name=name).tool('kit_read', {'key': 'a'})['result']['isError'])
                self.assertEqual(self.session()['title'], 'MCP: an unnamed client')
        rows, _total = self.db.runs.list_runs()
        self.assertEqual(len({row['session_id'] for row in rows}), 1)
        self.assertFalse(self.client(name='unnamed').tool('kit_read', {'key': 'b'})['result']['isError'])
        self.assertEqual(self.session()['title'], 'MCP: unnamed')

    def test_a_link_from_one_connection_reads_back_on_another_of_any_name(self):
        one = self.client(name='Editor')
        data = padded(mcp_server.INLINE_MOST + 1)
        result = one.tool('kit_store', {'kind': 'image', 'data': base64.b64encode(data).decode('ascii'),
                                        'media_type': 'image/png'})['result']
        link, = [part for part in result['content'] if part['type'] == 'resource_link']
        for reader in (self.client(name='Editor'), self.client(name='Other'), self.client(name=None)):
            with self.subTest(name=reader.name):
                content, = reader.result('resources/read', {'uri': link['uri']})['contents']
                self.assertEqual(base64.b64decode(content['blob']), data)

    def test_the_sessions_outlive_their_connections_while_the_daemon_runs(self):
        one = self.client(name='Editor')
        self.assertFalse(one.tool('kit_read', {'key': 'a'})['result']['isError'])
        first = self.session()['id']
        one.close()
        self.assertFalse(self.client(name='Editor').tool('kit_read', {'key': 'b'})['result']['isError'])
        self.assertEqual(self.session()['id'], first)


class JsonRpcTests(unittest.TestCase):
    """The shared reading and writing (`mcp.jsonrpc`), which step 6's client will use too."""

    def test_it_imports_nothing_of_gi(self):
        code = ('import sys; import src.mcp.jsonrpc; '
                'print(sorted(m for m in sys.modules if m == "gi" or m.startswith(("gi.", "src.engine.feed"))))')
        found = subprocess.run([sys.executable, '-c', code], cwd=ROOT, capture_output=True, text=True, timeout=WAIT)
        self.assertEqual((found.returncode, found.stdout.strip()), (0, '[]'), found.stderr)

    def test_an_error_whose_id_is_unknown_has_none_and_the_engine_s_keeps_null(self):
        from src.engine import wire
        from src.engine.errors import ParseError
        self.assertEqual(jsonrpc.error_response(None, ParseError('x')),
                         {'jsonrpc': '2.0', 'error': {'code': -32700, 'message': 'x'}})
        self.assertIsNone(wire.error_response(None, ParseError('x'))['id'])
        mcp_schema.check(jsonrpc.error_response(None, ParseError('x')), 'JSONRPCErrorResponse')
        with self.assertRaises(jsonschema.ValidationError):
            mcp_schema.check(wire.error_response(None, ParseError('x')), 'JSONRPCErrorResponse')

    def test_mcp_reads_what_the_engine_s_protocol_refuses_and_nothing_more(self):
        from src.engine import wire
        from src.engine.errors import InvalidRequestError
        extra = b'{"jsonrpc": "2.0", "id": 1, "method": "ping", "extra": 1}'
        no_id = b'{"jsonrpc": "2.0", "error": {"code": -32700, "message": "x"}}'
        for line in (extra, no_id):
            with self.subTest(line=line), self.assertRaises(InvalidRequestError):
                wire.parse(line)
        self.assertEqual(jsonrpc.parse(extra), wire.Message(wire.REQUEST, 1, 'ping'))
        self.assertEqual(jsonrpc.parse(no_id), wire.Message(wire.RESPONSE, None, error={'code': -32700, 'message': 'x'}))
        for line in (b'{"jsonrpc": "2.0", "id": null, "method": "ping"}', b'[]', b'{"id": 1, "method": "ping"}'):
            with self.subTest(line=line), self.assertRaises(InvalidRequestError):
                jsonrpc.parse(line)

    def test_requests_this_side_sends_are_numbered_answered_once_and_cancelled(self):
        requests = jsonrpc.Requests()
        got = []
        first = requests.make('ping', None, got.append)
        second = requests.make('tools/list', {}, got.append)
        self.assertEqual((first['id'], second['id']), (1, 2))
        answer = jsonrpc.parse(json.dumps(jsonrpc.response(1, {})).encode())
        self.assertTrue(requests.answered(answer))
        self.assertFalse(requests.answered(answer))
        self.assertEqual(got, [answer])
        cancel = requests.cancel(2, 'Too slow')
        self.assertEqual(cancel, {'jsonrpc': '2.0', 'method': 'notifications/cancelled',
                                  'params': {'requestId': 2, 'reason': 'Too slow'}})
        mcp_schema.check(cancel, 'CancelledNotification')
        self.assertIsNone(requests.cancel(2))

    def test_incoming_requests_are_stopped_once_and_not_answered_after(self):
        incoming = jsonrpc.Incoming()
        stopped = []
        self.assertTrue(incoming.begin('a', lambda: stopped.append('a')))
        self.assertFalse(incoming.begin('a', lambda: None))
        self.assertTrue(incoming.cancel({'requestId': 'a'}))
        self.assertFalse(incoming.cancel({'requestId': 'a'}))
        self.assertFalse(incoming.end('a'))
        self.assertTrue(incoming.begin('b', lambda: stopped.append('b')))
        self.assertTrue(incoming.end('b'))
        self.assertFalse(incoming.cancel({'requestId': 'b'}))
        self.assertEqual(stopped, ['a'])


class ClosedConnectionTests(McpCase):
    """A request taken as its connection closes (over HTTP, a session ended or the listener stopped between the
    request's lookup and its taking) starts no run: nothing could stop it, nor see its end."""

    def connection(self) -> tuple:
        sent: list = []
        made = mcp_server.Connection(self.engine, Caller('mcp', 'mcp', False, 0, 'test', ''), sent.append, '0.0-test',
                                     self.service.mcp_sessions)
        self.addCleanup(made.close)
        return made, sent

    def take(self, connection, request_id, method, params):
        connection.take(json.dumps({'jsonrpc': '2.0', 'id': request_id, 'method': method, 'params': params}).encode())

    def modern(self, params) -> dict:
        return {**params, '_meta': {jsonrpc.META_VERSION: SECOND, jsonrpc.META_CAPABILITIES: {},
                                    jsonrpc.META_CLIENT: {'name': 'closing', 'version': '1'}}}

    def test_a_call_or_a_retry_taken_once_closed_is_refused_and_starts_nothing(self):
        first, sent = self.connection()
        self.take(first, 1, 'initialize', {'protocolVersion': FIRST, 'capabilities': {},
                                           'clientInfo': {'name': 'closing', 'version': '1'}})
        first.close()
        self.take(first, 2, 'tools/call', {'name': 'kit_read', 'arguments': {'key': 'a'}})
        self.assertEqual(sent[-1]['error'], {'code': -32600, 'message': mcp_server.CLOSED_WORDS})
        second, told = self.connection()
        second.close()
        self.take(second, 3, 'tools/call', self.modern({'name': 'kit_read', 'arguments': {'key': 'a'}}))
        self.take(second, 4, 'tools/call', self.modern({'name': 'kit_read', 'arguments': {'key': 'a'},
                                                         'requestState': 'some state'}))
        self.assertEqual([answer['error']['message'] for answer in told], [mcp_server.CLOSED_WORDS] * 2)
        self.assertEqual((self.runs(), self.kit['kit_read'].calls), (0, []))
        self.assertEqual((len(first.calls), len(second.calls)), (0, 0))

    def test_a_call_whose_connection_closes_before_its_run_is_sent_is_never_started(self):
        connection, _sent = self.connection()
        self.take(connection, 1, 'initialize', {'protocolVersion': FIRST, 'capabilities': {},
                                                'clientInfo': {'name': 'closing', 'version': '1'}})
        real = mcp_server.Lane.session

        def closing(lane, engine):
            connection.close()  # as its session is found, between the call's taking and its run's sending
            return real(lane, engine)
        with patch.object(mcp_server.Lane, 'session', closing):
            self.take(connection, 2, 'tools/call', {'name': 'kit_read', 'arguments': {'key': 'a'}})
            until(lambda: connection.own is not None and not connection.own.working, WAIT, 'the call was not served')
        self.assertEqual((self.runs(), self.kit['kit_read'].calls), (0, []))


class InputRequiredRaceTests(unittest.TestCase):
    """A retry that asks again while its run moves on (WP-137): nothing is held and nothing answers the request
    but the run's own ending."""

    def call(self):
        sent: list = []
        connection = mcp_server.Connection(Mock(), Mock(marked=True), sent.append, '0.0-test')
        made = mcp_server._Call(7, 'kit_network', {}, None, connection, mcp_server.Lane('t', 'x'), True, True)
        connection.calls.begin(7, lambda: None)
        return connection, made, sent

    def test_a_question_moved_on_is_not_asked_again_and_holds_no_state(self):
        for moved in ('asked', 'over', 'finished', 'cancelled'):
            with self.subTest(moved=moved):
                connection, made, sent = self.call()
                made.asked = {'id': 'i', 'reason': ev.APPROVAL}
                if moved == 'asked':
                    connection._moved_on(made)
                elif moved == 'over':
                    made.over.set()
                else:
                    setattr(made, moved, True)
                connection._input_required(made)
                self.assertEqual((sent, connection.sessions._states, made.state), ([], {}, None))
                self.assertIn(7, connection.calls)  # left to the run's own ending

    def test_a_state_dropped_before_the_answer_goes_leaves_the_request_to_the_ending(self):
        connection, made, sent = self.call()
        made.asked = {'id': 'i', 'reason': ev.APPROVAL}
        with patch.object(connection, '_finish', wraps=connection._finish) as finish:
            def dropped(*args, **kwargs):
                connection._moved_on(made)  # the run moved on between the hold and the answer
                return mcp_server.Connection._finish(connection, *args, **kwargs)
            finish.side_effect = dropped
            connection._input_required(made)
        self.assertEqual((sent, connection.sessions._states), ([], {}))
        self.assertIn(7, connection.calls)


class ElicitsTests(unittest.TestCase):
    def test_a_client_may_be_asked_by_a_form_when_it_says_form_or_gives_an_empty_object(self):
        for capabilities, asked in (({'elicitation': {}}, True), ({'elicitation': {'form': {}}}, True),
                                    ({'elicitation': {'form': {}, 'url': {}}}, True),
                                    ({'elicitation': {'url': {}}}, False), ({'elicitation': True}, False),
                                    ({'elicitation': {'form': True}}, False), ({}, False), (None, False)):
            with self.subTest(capabilities=capabilities):
                self.assertIs(mcp_server.elicits(capabilities), asked)

    def test_each_answer_makes_its_resume_entry(self):
        entry = mcp_server.answer_entry
        self.assertEqual(entry('i', {'action': 'accept', 'content': {}}),
                         ev.resume_entry('i', payload={'optionId': 'allow_once'},
                                         metadata=ev.tureen_metadata(action='accept')))
        self.assertEqual(entry('i', {'action': 'decline'})['payload'], {'optionId': 'reject_once'})
        for answered, action in (({'action': 'cancel'}, 'cancel'), ({'action': 'no'}, 'misfit'), (None, 'misfit'),
                                 ({'action': 'accept', 'content': []}, 'misfit'), ([], 'misfit')):
            with self.subTest(answered=answered):
                made = entry('i', answered)
                self.assertEqual((made['status'], made['metadata'][ev.TUREEN]), (ev.CANCELLED, {'action': action}))


class SchemaTests(unittest.TestCase):
    def test_the_schema_is_the_specification_s_own_with_its_licence(self):
        self.assertEqual(mcp_schema.schema()['$schema'], 'https://json-schema.org/draft/2020-12/schema')
        licence = (mcp_schema.FOLDER / 'LICENSE').read_text()
        self.assertIn('Apache License', licence)
        self.assertIn('MIT License', licence)
        notices = (ROOT / 'THIRD-PARTY-NOTICES').read_text(encoding='utf-8')
        for revision in mcp_schema.REVISIONS:
            self.assertEqual(mcp_schema.schema(revision)['$schema'], 'https://json-schema.org/draft/2020-12/schema')
            self.assertIn(f'tests/fixtures/mcp/{revision}/schema.json', notices)
        # 2026-07-28 requires what 2025-11-25 did not, and holds a server to its codes.
        with self.assertRaises(jsonschema.ValidationError):
            mcp_schema.check({'content': []}, 'CallToolResult', SECOND)
        mcp_schema.check({'content': []}, 'CallToolResult')
        for code in (-32002, -32050):
            with self.assertRaises(jsonschema.ValidationError):
                mcp_schema.check_answer({'jsonrpc': '2.0', 'id': 1, 'error': {'code': code, 'message': 'x'}},
                                        'tools/call', SECOND)
        with self.assertRaises(jsonschema.ValidationError):
            mcp_schema.check({'content': 'not a list'}, 'CallToolResult')


if __name__ == '__main__':
    unittest.main()
