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
from src import tool_run
from src.artifact_ids import artifact_url, parse_artifact_url
from src.engine import events as ev
from src.engine import records as rec
from src.engine.calls import EngineService
from src.engine.client import EngineClient
from src.engine.errors import (ClientNotPermittedError, EngineError, InvalidParamsError, SessionNotFoundError,
                               UnsupportedOperationError)
from src.engine.server import Server
from src.mcp import jsonrpc, server as mcp_server
from src.settings_registry import MCP_TOOLS
from test_tool_run import NETWORK_CALL, PRIVATE_CALL, PRODUCT, ToolCase
from tool_kit import handle_tools

ROOT = Path(__file__).resolve().parents[1]
PNG = base64.b64decode(json.loads((ROOT / 'tests' / 'fixtures' / 'images_openrouter.json').read_text())
                       ['answer']['data'][0]['b64_json'])
# The product's tools whose risk is `read` for every call, and so marked read-only for a client.
READ_ONLY = ['search_collection', 'list_models', 'view_image']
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


def words(answered: dict) -> str:
    return ''.join(part['text'] for part in answered['result']['content'] if part['type'] == 'text')


class McpCase(ToolCase):
    """The engine of `ToolCase` with the handle tools as well, served on a socket; `marked` marks what connects. Its
    clients speak `FORM`, the first form unless a `SecondForm` says otherwise."""
    FORM = FIRST

    def setUp(self):
        self.marked = False
        self.handles = {tool.name: tool for tool in handle_tools()}
        super().setUp()
        folder = tempfile.mkdtemp(prefix='tm')
        self.addCleanup(shutil.rmtree, folder, True)
        self.path = os.path.join(folder, 's')
        server = Server(self.path, EngineService(self.engine, f'unix:{self.path}', '0.0-test'),
                        marks=lambda _sock: self.marked).start()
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
        self.assertEqual(mcp_server.SERVED, ('2025-11-25', '2025-06-18', '2025-03-26', '2024-11-05'))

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
        self.assertEqual([tool['name'] for tool in tools], [*PRODUCT, *kit])
        for tool in tools:
            with self.subTest(tool=tool['name']):
                self.assertIsInstance(tool['title'], str)
                self.assertIsInstance(tool['description'], str)
                self.assertEqual(tool.get('annotations'), {'readOnlyHint': True} if tool['name'] in READ_ONLY else None)
                if tool['name'] in kit:
                    self.assertEqual((tool['title'], tool['inputSchema'], tool.get('outputSchema')),
                                     (kit[tool['name']].title, kit[tool['name']].input_schema,
                                      kit[tool['name']].output_schema))
        self.assertEqual(tools, self.engine.list_tools()['tools'])

    def test_a_tool_switched_off_is_not_listed_and_is_refused_as_unknown_until_switched_on_again(self):
        client = self.client()
        self.db.settings.set(MCP_TOOLS, ['kit_read', 'generate_text', 'gone_tool'])
        names = [tool['name'] for tool in client.result('tools/list')['tools']]
        self.assertEqual(names, [name for name in [*PRODUCT, *self.kit, *self.handles]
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
            'structuredContent': {'tool': 'kit_read', 'arguments': {'key': 'a'}}, 'isError': False})

    def test_a_structured_value_fits_the_tool_s_output_schema(self):
        self.db.rules.add('tool', 'allow', profile='mcp', tool='kit_paid')
        result = self.client().tool('kit_paid', {'prompt': 'Hi'})['result']
        self.assertFalse(result['isError'])
        jsonschema.validate(result['structuredContent'], self.kit['kit_paid'].output_schema)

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
        self.assertEqual(listed['structuredContent'], {'kind': 'chat', 'models': []})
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

    def test_the_lists_are_empty_and_a_text_artifact_reads_back_as_text(self):
        client = self.client()
        self.assertEqual(client.result('resources/list'), {'resources': []})
        self.assertEqual(client.result('resources/templates/list', {'cursor': 'x'}), {'resourceTemplates': []})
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
        self.assertEqual(client.answer(asked)['result'], {'supportedVersions': ['2026-07-28'],
                                                          'capabilities': {'tools': {'listChanged': False},
                                                                           'resources': {}}})
        self.assertEqual(client.envelopes[asked], self.envelope(3_600_000, 'public'))
        # The engine is not asked anything: a server with an engine that answers nothing answers it the same.
        engine, sent = Mock(), []
        server = mcp_server.Connection(engine, types.SimpleNamespace(kind='mcp', profile='mcp', marked=False),
                                       sent.append, '0.0-test')
        line = {'jsonrpc': '2.0', 'id': 1, 'method': 'server/discover', 'params': {'_meta': client.meta()}}
        server.take(json.dumps(line).encode())
        self.assertEqual(sent[0]['result']['supportedVersions'], ['2026-07-28'])
        self.assertEqual(engine.mock_calls, [mock_call.holder('mcp')])
        self.assertEqual(self.runs(), 0)

    def test_each_result_carries_the_fields_this_form_requires(self):
        client = self.client()
        for method, params, ttl, scope in (('tools/list', None, 60_000, 'public'),
                                           ('resources/list', None, 3_600_000, 'public'),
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
                                           'data': {'supported': ['2026-07-28'], 'requested': asked}})
        self.assertEqual((self.runs(), self.kit['kit_read'].calls), (0, []))

    def test_methods_this_revision_does_not_have_are_unknown(self):
        client = self.client()
        for method in ('ping', 'prompts/list', 'resources/subscribe', 'logging/setLevel', 'SendMessage'):
            with self.subTest(method=method):
                self.assertEqual(client.call(method, {})['error'], {'code': -32601, 'message': f'No method {method}'})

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
