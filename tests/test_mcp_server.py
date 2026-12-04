"""Tureen's MCP server, first form (step 5's WP-132), driven by a scripted client (`mcp_client`) through the door: a
connection opened with `tureen mcp`'s line to a real socket (`Server` and `EngineService` of an engine in this
process, the kit's tools registered beside the product's). Every message the server writes is checked against the
specification's schema for revision 2025-11-25 (`mcp_schema`) before a test reads it. The run behind each call is
read from the store, to show what the client's answer stands for. Every wait has a deadline."""
import base64
import hashlib
import json
import uuid
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import jsonschema

import mcp_schema
from engine_kind import WAIT, until
from mcp_client import McpClient
from src import tool_run
from src.artifact_ids import artifact_url, parse_artifact_url
from src.engine import records as rec
from src.engine.calls import EngineService
from src.engine.errors import UnsupportedOperationError
from src.engine.server import Server
from src.mcp import jsonrpc, server as mcp_server
from src.tools import executor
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


def words(answered: dict) -> str:
    return ''.join(part['text'] for part in answered['result']['content'] if part['type'] == 'text')


class McpCase(ToolCase):
    """The engine of `ToolCase` with the handle tools as well, served on a socket; `marked` marks what connects."""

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

    def client(self, marked=False, initialize=True) -> McpClient:
        self.marked = marked
        try:
            made = McpClient(self.path)
        finally:
            self.marked = False
        self.addCleanup(made.close)
        self.assertEqual(made.accepted['tureen'], 'accepted')
        if initialize:
            made.initialize()
        return made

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
        self.assertEqual(words({'result': result}),
                         'Too many calls of this connection are waiting (1); wait for one to end and call again.')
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
        self.assertEqual(refused, refusal.to_error())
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
        self.assertEqual(refused, {'code': -32050, 'message': mcp_server.MARKED_WORDS, 'data': {'reason': 'marked'}})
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

    def asking(self):
        """The `mcp` profile with somebody to ask, as WP-136 will give it, so a window can answer here."""
        approvers = patch.dict(executor.APPROVERS, {'mcp': True})
        approvers.start()
        self.addCleanup(approvers.stop)

    def answered(self, given, code) -> str:
        self.asking()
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
        self.assertEqual(client.result('ping'), {})
        self.assertNotIn(asked, client.answers)
        # A cancel of an id unknown, answered or malformed is ignored.
        done = client.request('tools/call', {'name': 'kit_read', 'arguments': {'key': 'a'}})
        self.assertFalse(client.answer(done)['result']['isError'])
        for params in ({'requestId': done}, {'requestId': 'never'}, {'requestId': None}, {}, None):
            client.notify('notifications/cancelled', params)
        client.quiet()
        self.assertEqual(client.result('ping'), {})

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
            self.assertEqual(client.result('ping'), {})  # the cancel, read before it, has been taken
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
        self.assertEqual(client.result('ping'), {})  # both calls have been taken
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
        self.assertEqual(client.result('ping'), {})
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
        client.send({'jsonrpc': '2.0', 'id': 'same', 'method': 'tools/call',
                     'params': {'name': 'kit_read', 'arguments': {'key': 'a'}}})
        refused = client.read()
        self.assertEqual((refused['id'], refused['error']['code']), ('same', -32600))
        client.send({'jsonrpc': '2.0', 'id': 'same', 'method': 'tools/call', 'params': {'name': 'kit_read'}})
        refused = client.read()
        self.assertEqual((refused['id'], refused['error']['code']), ('same', -32600))
        waiting.release()
        self.assertEqual(words(client.answer('same')), 'released')
        self.assertEqual(self.kit['kit_read'].calls, [])


class SessionTests(McpCase):
    """A connection is one Tureen session, made by its first call: each call a run in it."""

    def session_of(self, task_id) -> dict:
        return self.db.runs.get_session(self.db.runs.get_run(task_id)['session_id'])

    def test_a_connection_s_calls_are_runs_of_one_session_of_origin_mcp_titled_by_its_client_cleaned(self):
        client = self.client(initialize=False)
        client.initialize(name='Edi\x1btor\u202e  of\nmine\x00')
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
        other = self.client(initialize=False)
        other.initialize(name='y' * 500)
        self.assertFalse(other.tool('kit_read', {'key': 'c'})['result']['isError'])
        self.assertEqual(self.session_of(self.newest()['id'])['title'], 'MCP: ' + 'y' * 75)
        # The connection's end leaves its session and runs in the record; the window's history does not list it.
        self.assertEqual(self.db.runs.list_runs(session_id=session['id'])[1], 2)
        def listed(origin):
            return {row['contextId'] for row in self.engine.list_sessions({'origin': origin})['sessions']}
        self.assertIn(session['id'], listed('mcp'))
        self.assertNotIn(session['id'], listed('window'))

    def test_two_connections_each_have_a_session_of_their_own(self):
        one, two = self.client(), self.client()
        self.assertFalse(one.tool('kit_read', {'key': 'a'})['result']['isError'])
        first = self.newest()['session_id']
        self.assertFalse(two.tool('kit_read', {'key': 'b'})['result']['isError'])
        second = self.newest()['session_id']
        self.assertFalse(one.tool('kit_read', {'key': 'c'})['result']['isError'])
        self.assertNotEqual(first, second)
        self.assertEqual(self.newest()['session_id'], first)

    def test_a_handle_resolves_in_a_later_call_of_the_same_connection_and_not_from_another(self):
        one, two = self.client(), self.client()
        self.assertIn('stored text#1', words(one.tool('kit_store', {'kind': 'text', 'text': 'kept'})))
        taken = one.tool('kit_take', {'prompt': 'p', 'image': {'ref': 'text#1'}})['result']
        self.assertFalse(taken['isError'], taken)
        self.assertEqual(self.handles['kit_take'].read, [('text#1', b'kept', 'text/plain')])
        refused = two.tool('kit_take', {'prompt': 'p', 'image': {'ref': 'text#1'}})['result']
        self.assertTrue(refused['isError'])
        self.assertIn('There is no artifact text#1 in this session.', words({'result': refused}))
        self.assertEqual(len(self.handles['kit_take'].read), 1)


class LimitTests(McpCase):
    """The `mcp` profile's limits count across a connection's calls, each of which is a run."""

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
        # Another connection's session has its own count.
        self.assertFalse(self.client().tool('kit_read', {'key': 'other'})['result']['isError'])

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
        self.assertFalse(self.client().tool('kit_priced', {'cost': 0.5})['result']['isError'])


class ImageTests(McpCase):
    """An image the tool stored is inline up to `INLINE_MOST` bytes (C14), and a link the client reads back above."""

    def store(self, client, data: bytes) -> dict:
        result = client.tool('kit_store', {'kind': 'image', 'data': base64.b64encode(data).decode('ascii'),
                                           'media_type': 'image/png'})['result']
        self.assertFalse(result['isError'], result)
        return result

    def image(self, size: int) -> bytes:
        return PNG + bytes(size - len(PNG))  # what follows a PNG's end is not read as the picture

    def test_an_image_of_the_size_is_inline_and_one_byte_more_is_a_link_that_reads_back_whole(self):
        client = self.client()
        under = self.image(mcp_server.INLINE_MOST)
        image, = [part for part in self.store(client, under)['content'] if part['type'] != 'text']
        self.assertEqual((image['type'], base64.b64decode(image['data']), image['mimeType']),
                         ('image', under, 'image/png'))
        over = self.image(mcp_server.INLINE_MOST + 1)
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
        line = len(json.dumps(inline, ensure_ascii=False, separators=(',', ':')).encode()) + 1
        self.assertIn('image', [part['type'] for part in inline['result']['content']])
        with patch.object(mcp_server, 'LINE_MOST', line - 10):
            linked = self.store(client, PNG)
        self.assertEqual([part['type'] for part in linked['content']], ['text', 'resource_link'])
        self.assertEqual(base64.b64decode(client.result('resources/read', {'uri': linked['content'][1]['uri']})
                                          ['contents'][0]['blob']), PNG)


class ResourceTests(McpCase):
    """`resources/read` gives back artifacts of the connection's own session, and nothing else."""

    def test_the_lists_are_empty_and_a_text_artifact_reads_back_as_text(self):
        client = self.client()
        self.assertEqual(client.result('resources/list'), {'resources': []})
        self.assertEqual(client.result('resources/templates/list', {'cursor': 'x'}), {'resourceTemplates': []})
        client.tool('kit_store', {'kind': 'text', 'text': 'kept'})
        row = self.db.artifacts.find(self.newest()['session_id'], 'text#1')
        uri = artifact_url(row['id'])
        self.assertEqual(client.result('resources/read', {'uri': uri}),
                         {'contents': [{'uri': uri, 'mimeType': 'text/plain', 'text': 'kept'}]})

    def test_another_connection_s_artifact_an_unknown_one_and_any_other_uri_are_not_found(self):
        one, two = self.client(), self.client()
        before = artifact_url(str(uuid.uuid4()))
        self.assertEqual(one.call('resources/read', {'uri': before})['error'],
                         {'code': -32002, 'message': 'Resource not found', 'data': {'uri': before}})  # no session yet
        one.tool('kit_store', {'kind': 'text', 'text': 'kept'})
        uri = artifact_url(self.db.artifacts.find(self.newest()['session_id'], 'text#1')['id'])
        two.tool('kit_read', {'key': 'a'})  # the second has a session of its own
        for client, asked in ((two, uri), (one, artifact_url(str(uuid.uuid4()))), (one, 'tureen:artifact/x'),
                              (one, 'file:///etc/hostname')):
            with self.subTest(asked=asked):
                self.assertEqual(client.call('resources/read', {'uri': asked})['error'],
                                 {'code': -32002, 'message': 'Resource not found', 'data': {'uri': asked}})
        for params in ({}, {'uri': 3}, {'uri': ''}):
            with self.subTest(params=params):
                self.assertEqual(one.call('resources/read', params)['error']['code'], -32602)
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
        self.assertIn('tests/fixtures/mcp/2025-11-25/schema.json', notices)
        with self.assertRaises(jsonschema.ValidationError):
            mcp_schema.check({'content': 'not a list'}, 'CallToolResult')


if __name__ == '__main__':
    unittest.main()
