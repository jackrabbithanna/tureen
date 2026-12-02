"""A run of kind `tool`: one tool call through the executor under the caller's profile, in process and over the
socket; and `tools/list`, Tureen's tools in MCP's shape. Every runtime registers the product's own tools as it starts
(`tools.tureen`); these tests register the kit's tools beside them in every runtime they open (`ToolCase.open`), a
restart's included."""
import json
import os
import shutil
import tempfile
import threading
import unittest
import uuid

import jsonschema

import engine_modes
import test_engine
from engine_kind import WAIT, until
from src import tool_run
from src.engine import events as ev
from src.engine import reader as rd
from src.engine import records as rec
from src.engine.calls import EngineService
from src.engine.client import EngineClient
from src.engine.connection import Connection, hello
from src.engine.errors import InvalidParamsError, SessionNotFoundError, UnsupportedOperationError
from src.engine.server import Server
from src.history import is_listed
from src.runtime import APP_KINDS, Runtime
from src.tools import READ, RISKS, ToolResult
from tool_kit import KitTool, _object, kit_tools

TUREEN = ev.TUREEN
NETWORK_CALL = {'url': 'https://example.org'}
# The product's own tools, which every runtime registers as it starts.
PRODUCT = ['search_collection', 'list_models', 'view_image', 'generate_text', 'decide', 'generate_image',
           'fetch_url']
# The client kind a connection says it is, for the profile a run it starts begins from (`calls.CLIENT_KINDS`).
CLIENT_KIND = {'cli': 'command', 'mcp': 'mcp'}

# MCP's `Tool` definition, written by hand from the specification's revision 2025-06-18 (schema.ts, "Tool"): a name,
# an optional title and description, an input schema that is an object schema, an optional output schema likewise.
# Nothing may be fetched, so no copy of the published schema is used. `annotations` and `_meta` are allowed there;
# Tureen sends neither, which the test checks apart.
MCP_TOOL = {
    'type': 'object',
    'required': ['name', 'inputSchema'],
    'properties': {
        'name': {'type': 'string'},
        'title': {'type': 'string'},
        'description': {'type': 'string'},
        'inputSchema': {'type': 'object', 'required': ['type'],
                        'properties': {'type': {'const': 'object'}, 'properties': {'type': 'object'},
                                       'required': {'type': 'array', 'items': {'type': 'string'}}}},
        'outputSchema': {'type': 'object', 'required': ['type'],
                         'properties': {'type': {'const': 'object'}, 'properties': {'type': 'object'},
                                        'required': {'type': 'array', 'items': {'type': 'string'}}}},
        'annotations': {'type': 'object'},
        '_meta': {'type': 'object'},
    },
}
# `tools/list`'s result (MCP's `ListToolsResult`, its paging left out: Tureen sends every tool at once).
MCP_LIST = {'type': 'object', 'required': ['tools'],
            'properties': {'tools': {'type': 'array', 'items': MCP_TOOL}, 'nextCursor': {'type': 'string'}}}


class Tags(KitTool):
    """A read whose one argument is a list: the lone value a small model sends is wrapped into one."""
    name, title, risk_class = 'kit_tags', 'Tags', READ
    description = 'Look up pages by their tags.'
    input_schema = _object({'tags': {'type': 'array', 'items': {'type': 'string'}}}, ['tags'])


class Failing(KitTool):
    """A read that gives an error result, as a tool that could not do its work does."""
    name, title, risk_class = 'kit_fail', 'Fail', READ
    description = 'Give an error every time.'
    input_schema = _object({})

    def run(self, args, ctx, cancel):
        self.calls.append(args)
        return ToolResult(error='The page could not be read.')


def ours(event):
    return (event.get('metadata') or {}).get(TUREEN) or {}


class ToolCase(test_engine.EngineCase):
    """A runtime with the application's kinds, the scripted kinds under the others' names, and the kit's tools."""
    leave_out = ('tool',)

    def setUp(self):
        self.kit = {tool.name: tool for tool in [*kit_tools(), Tags(), Failing()]}
        super().setUp()

    def open(self):
        runtime = Runtime(self.folder, kinds=[*self.kinds.values(), *APP_KINDS]).start()
        self.addCleanup(runtime.stop)
        self.engine = runtime.engine
        self.db = runtime.context.storage.db
        for host_id, name in test_engine.HOSTS:
            if self.db.hosts.get_host(host_id) is None:
                self.db.hosts.add_host(host_id, name, 'http://127.0.0.1:9', False)
        # The kit's tools, the same ones, beside the product's in every runtime this test opens.
        runtime.context.tools.register('kit', self.kit.values())
        return runtime

    def client_of(self, kind, marked=False):
        """A client of the engine over a socket of its own, saying it is `kind`; `marked`, as a command the agent
        started would be."""
        engine = getattr(self.engine, 'inner', self.engine)
        folder = tempfile.mkdtemp(prefix='tc')
        self.addCleanup(shutil.rmtree, folder, True)
        path = os.path.join(folder, 's')
        server = Server(path, EngineService(engine, f'unix:{path}', '0.0-test'), marks=lambda _sock: marked).start()
        self.addCleanup(server.stop)
        made = EngineClient(Connection.open(path, hello('test', '0', kind)),
                            profile=calls_profile(kind))
        self.addCleanup(made.close)
        return made

    def call(self, name, arguments=None, profile='tab', text=None):
        """Start a `tool` run from `profile`: in process, the engine is told it; over the socket, the run is sent on a
        connection whose client kind starts runs from that profile."""
        params = tool_run.send_params(name, arguments, text)
        if profile == 'tab':
            return self.engine.send(params)
        if getattr(self, 'mode', None) == 'socket':
            return self.client_of(CLIENT_KIND[profile]).send(params)
        return self.engine.send(params, profile)

    def ran(self, name, arguments=None, profile='tab', state=rec.COMPLETED):
        task = self.call(name, arguments, profile)
        return self.reach(task['id'], state)

    def tree(self, task_id):
        """The run as a reader folds the log the engine's call reads back."""
        reader = rd.RunReader(task_id)
        reader.feed_rows(self.engine.read_events({'taskId': task_id}))
        self.assertIsNone(reader.fault)
        return reader.tree()

    def tool_calls(self, task_id):
        return rd.find_all(self.tree(task_id), rd.TOOL_CALL)

    def last(self, task_id):
        return self.stored(task_id)[-1][1]

    def asked(self, task_id):
        return self.last(task_id)['outcome']['interrupts']

    def respond(self, task_id, given):
        """Answer the run's one question: an option id, (option id, message), or None to walk away."""
        item, = self.asked(task_id)
        if given is None:
            entry = ev.resume_entry(item['id'], ev.CANCELLED)
        else:
            option, message = given if isinstance(given, tuple) else (given, None)
            entry = ev.resume_entry(item['id'], payload={'optionId': option, **({'message': message} if message else {})})
        return self.engine.send(test_engine.answer(task_id, [entry]))

    def failed(self, task_id):
        """(message, code, metadata) of the run's RUN_ERROR."""
        event = self.last(task_id)
        self.assertEqual(event['type'], ev.RUN_ERROR)
        return event['message'], event.get('code'), ours(event)

    def said(self, task):
        return ''.join(part.get('text', '') for part in task['status']['message']['parts'])


def calls_profile(kind):
    return {'command': 'cli', 'mcp': 'mcp'}.get(kind, 'tab')


class RunTests(ToolCase):
    def test_a_read_tool_runs_and_reads_back_as_one_tool_call_with_the_result_on_the_task(self):
        task = self.ran('kit_read', {'key': 'a'})
        task_id = task['id']
        self.assertEqual(self.kit['kit_read'].calls, [{'key': 'a'}])
        text = 'kit_read ran\n{"tool":"kit_read","arguments":{"key":"a"}}'
        finished = self.last(task_id)
        result = finished['result']
        self.assertGreater(result.pop('elapsedSeconds'), 0)
        self.assertEqual(result, {'tool': 'kit_read', 'text': text,
                                  'content': [{'type': 'text', 'text': "kit_read [('key', 'a')]"}],
                                  'structured': {'tool': 'kit_read', 'arguments': {'key': 'a'}}})
        artifact, = task['artifacts']
        part, = artifact['parts']
        self.assertEqual({key: value for key, value in part['data'].items() if key != 'elapsedSeconds'}, result)
        self.assertNotIn('name', artifact)
        self.assertIsNone(ours(finished).get('cost'))
        # One tool call, answered, its result what a model would read.
        tree = self.tree(task_id)
        item, = rd.find_all(tree, rd.TOOL_CALL)
        fields = item['fields']
        self.assertEqual((fields['name'], json.loads(fields['arguments']), fields['state'], fields['ending'],
                          fields['result']), ('kit_read', {'key': 'a'}, rd.CALL_ANSWERED, 'ok', text))
        self.assertEqual(tree['fields']['state'], rd.FINISHED_STATE)
        self.assertEqual(rd.find(tree, rd.STRETCH)['fields']['result']['tool'], 'kit_read')
        # The record as kept: the call, with the settings and the profile the engine wrote.
        request = self.db.runs.get_run(task_id)['request']
        self.assertEqual((request['kind'], request['name'], request['arguments'], request['profile']),
                         ('tool', 'kit_read', {'key': 'a'}, 'tab'))

    def test_the_session_is_titled_with_the_tool_s_title_and_listed_nowhere(self):
        task = self.ran('kit_read', {'key': 'a'})
        context_id = task['contextId']
        session = self.engine.get_session({'contextId': context_id})
        self.assertEqual((session['kind'], session['title']), ('tool', 'Look'))
        self.assertFalse(is_listed(session))  # the window opens no tab for it
        overview = self.engine.sessions_overview({'query': ''})
        self.assertNotIn(context_id, json.dumps(overview))
        self.assertEqual(self.engine.list_sessions({})['sessions'], [])
        self.assertEqual(self.engine.search_sessions({'query': 'Look'})['hits'], [])
        with self.assertRaises(SessionNotFoundError):
            self.engine.export_session({'contextId': context_id, 'format': 'json'})
        self.assertEqual(self.engine.delete_all_sessions({})['deleted'], 0)
        self.assertIsNotNone(self.engine.get_session({'contextId': context_id}))
        # A tool with no title is titled with its name.
        self.kit['kit_tags'].title = ''
        task = self.ran('kit_tags', {'tags': ['x']})
        self.assertEqual(self.engine.get_session({'contextId': task['contextId']})['title'], 'kit_tags')

    def test_a_lone_value_is_wrapped_into_a_list_before_the_tool_runs(self):
        task = self.ran('kit_tags', {'tags': 'blue'})
        self.assertEqual(self.kit['kit_tags'].calls, [{'tags': ['blue']}])
        self.assertEqual(self.db.runs.get_run(task['id'])['request']['arguments'], {'tags': 'blue'})
        self.assertEqual(self.last(task['id'])['result']['structured']['arguments'], {'tags': ['blue']})

    def test_an_unknown_tool_and_unfit_arguments_are_rejected_before_the_run_starts(self):
        for name, arguments, words in (
                ('kit_none', {}, 'There is no tool named kit_none.'),
                ('kit_read', {'key': 3}, 'The arguments do not fit kit_read: '),
                ('kit_read', {}, 'The arguments do not fit kit_read: ')):
            with self.subTest(name=name, arguments=arguments):
                task = self.call(name, arguments)
                done = self.reach(task['id'], rec.REJECTED)
                self.assertTrue(self.said(done).startswith(words), self.said(done))
                self.assertEqual(self.stored(task['id']), [])  # a rejected run writes no event
                self.assertEqual(self.db.runs.get_run(task['id'])['request'].get('settings'), None)
        self.assertEqual(self.kit['kit_read'].calls, [])

    def test_a_malformed_record_is_refused_as_invalid_params(self):
        made = tool_run.send_params('kit_read', {'key': 'a'})
        for record, field in (({'kind': 'tool', 'name': ''}, 'name'), ({'kind': 'tool', 'name': 3}, 'name'),
                              ({'kind': 'tool', 'name': 'kit_read', 'arguments': []}, 'arguments'),
                              ({'kind': 'tool', 'name': 'kit_read', 'arguments': 'key=a'}, 'arguments'),
                              ({'kind': 'tool', 'arguments': {}}, 'name')):
            sent = dict(made, message=dict(made['message'], messageId=str(uuid.uuid4())), metadata={rec.EXT: record})
            with self.subTest(record=record):
                with self.assertRaises(InvalidParamsError) as raised:
                    self.engine.send(json.loads(json.dumps(sent)))
                self.assertIn(field, raised.exception.message)
        self.assertEqual(self.db.runs.list_runs()[1], 0)
        with self.assertRaises(rec.InvalidRequest):
            tool_run.ToolKind(None).check({'kind': 'tool', 'name': 'x', 'arguments': [1]})

    def test_the_request_functions_make_the_record_and_the_message(self):
        self.assertEqual(tool_run.request_record('kit_read', {'key': 'a'}),
                         {'kind': 'tool', 'name': 'kit_read', 'arguments': {'key': 'a'}})
        self.assertEqual(tool_run.request_record('kit_raise'), {'kind': 'tool', 'name': 'kit_raise', 'arguments': {}})
        params = tool_run.send_params('kit_read', {'key': 'a'}, 'Look it up', context_id='c')
        self.assertEqual((params['message']['parts'], params['message']['contextId'], params['metadata'][rec.EXT]),
                         ([{'text': 'Look it up'}], 'c', {'kind': 'tool', 'name': 'kit_read', 'arguments': {'key': 'a'}}))
        self.assertEqual(tool_run.send_params('kit_read')['message']['parts'], [{'text': 'kit_read'}])

    def test_a_cost_is_on_the_closing_event_and_in_the_result(self):
        task = self.ran('kit_priced', {'cost': 0.25})
        finished = self.last(task['id'])
        self.assertEqual(ours(finished)['cost'], {'amount': 0.25, 'currency': 'USD'})
        self.assertEqual(finished['result']['cost'], {'amount': 0.25, 'currency': 'USD'})


class AskTests(ToolCase):
    def test_with_the_tab_profile_a_network_tool_asks_and_runs_when_allowed(self):
        task = self.call('kit_network', NETWORK_CALL)
        waiting = self.reach(task['id'], rec.AUTH_REQUIRED)
        item, = self.asked(task['id'])
        self.assertEqual((item['reason'], ours(item)['tool'], ours(item)['risk']), (ev.APPROVAL, 'kit_network', 'network'))
        self.assertEqual(self.said(waiting), 'Allow Fetch to run?')
        call, = self.tool_calls(task['id'])
        start, = [event for _s, event in self.stored(task['id']) if event['type'] == ev.TOOL_CALL_START]
        self.assertEqual((call['fields']['state'], item['toolCallId']), (rd.CALL_APPROVAL, start['toolCallId']))
        self.assertEqual(self.kit['kit_network'].calls, [])
        self.respond(task['id'], 'allow_once')
        self.reach(task['id'], rec.COMPLETED)
        self.assertEqual(self.kit['kit_network'].calls, [NETWORK_CALL])
        call, = self.tool_calls(task['id'])
        self.assertEqual((call['fields']['state'], call['fields']['ending']), (rd.CALL_ANSWERED, 'ok'))
        self.assertEqual(self.last(task['id'])['result']['tool'], 'kit_network')

    def test_an_answer_of_no_fails_the_run_with_the_refusal_s_words(self):
        task = self.call('kit_network', NETWORK_CALL)
        self.reach(task['id'], rec.AUTH_REQUIRED)
        self.respond(task['id'], ('reject_once', 'Not that site'))
        done = self.reach(task['id'], rec.FAILED)
        words = 'The user did not allow the call to kit_network, so it was not run. They said: Not that site'
        self.assertEqual(self.failed(task['id'])[:2], (words, tool_run.REJECTED))
        self.assertEqual(self.said(done), words)
        call, = self.tool_calls(task['id'])
        self.assertEqual((call['fields']['ending'], call['fields']['result']), ('refused', words))
        self.assertEqual(self.kit['kit_network'].calls, [])

    def test_walking_away_fails_the_run(self):
        task = self.call('kit_network', NETWORK_CALL)
        self.reach(task['id'], rec.AUTH_REQUIRED)
        self.respond(task['id'], None)
        self.reach(task['id'], rec.FAILED)
        self.assertEqual(self.failed(task['id'])[:2],
                         ('Nobody answered the request to run kit_network, so it was not run.', tool_run.UNANSWERED))
        self.assertEqual(self.kit['kit_network'].calls, [])

    def test_with_the_cli_profile_it_is_refused_there_being_nobody_to_ask(self):
        task = self.ran('kit_network', NETWORK_CALL, profile='cli', state=rec.FAILED)
        message, code, _metadata = self.failed(task['id'])
        self.assertEqual(code, tool_run.NOBODY)
        call, = self.tool_calls(task['id'])
        self.assertEqual((call['fields']['ending'], call['fields']['result']), ('refused', message))
        self.assertEqual(self.db.runs.get_run(task['id'])['request']['profile'], 'cli')
        self.assertEqual(self.kit['kit_network'].calls, [])
        # A read is not asked about: it runs from the same profile.
        self.ran('kit_read', {'key': 'a'}, profile='cli')

    def test_an_allow_rule_lets_the_cli_run_through_and_a_deny_rule_fails_a_tab_run(self):
        self.db.rules.add('tool', 'allow', tool='kit_network')
        task = self.ran('kit_network', NETWORK_CALL, profile='cli')
        self.assertEqual(self.kit['kit_network'].calls, [NETWORK_CALL])
        self.assertEqual(ours(self.stored(task['id'])[-2][1])['allowedBy'], 'rule')
        self.db.rules.add('tool', 'deny', tool='kit_read')
        task = self.ran('kit_read', {'key': 'a'}, state=rec.FAILED)
        self.assertEqual(self.failed(task['id'])[:2],
                         ('A rule the user set refuses this call to kit_read.', tool_run.REFUSED))
        self.assertEqual(self.kit['kit_read'].calls, [])

    def test_a_limit_of_no_calls_fails_the_run_naming_the_limit(self):
        self.db.settings.set('limits.max_tool_calls', 0)
        task = self.ran('kit_read', {'key': 'a'}, state=rec.FAILED)
        message, code, metadata = self.failed(task['id'])
        self.assertEqual((message, code), ('The run has reached its limit of tool calls, so kit_read was not run.',
                                           tool_run.LIMIT))
        self.assertEqual(metadata['limit'], {'key': 'limits.max_tool_calls', 'value': 0})
        self.assertEqual(self.kit['kit_read'].calls, [])

    def test_a_restart_while_the_approval_waits_then_the_answer_runs_the_tool_once(self):
        task = self.call('kit_network', NETWORK_CALL)
        self.reach(task['id'], rec.AUTH_REQUIRED)
        self.restart()  # its registry is filled again in `open`
        self.respond(task['id'], 'allow_once')
        self.reach(task['id'], rec.COMPLETED)
        self.assertEqual(self.kit['kit_network'].calls, [NETWORK_CALL])
        call, = self.tool_calls(task['id'])
        self.assertEqual((call['fields']['state'], call['fields']['ending']), (rd.CALL_ANSWERED, 'ok'))
        starts = [event for _s, event in self.stored(task['id']) if event['type'] == ev.TOOL_CALL_START]
        self.assertEqual(len(starts), 1)  # not written again


class FailureTests(ToolCase):
    def test_a_tool_that_raises_fails_the_run_as_an_error(self):
        task = self.ran('kit_raise', {}, state=rec.FAILED)
        self.assertEqual(self.failed(task['id'])[:2],
                         ('The tool kit_raise failed: The kit tool failed on purpose', tool_run.ERROR))
        call, = self.tool_calls(task['id'])
        self.assertEqual(call['fields']['ending'], 'error')

    def test_a_tool_that_gives_an_error_fails_the_run_with_its_words(self):
        task = self.ran('kit_fail', {}, state=rec.FAILED)
        self.assertEqual(self.failed(task['id'])[:2], ('The page could not be read.', tool_run.ERROR))
        self.assertEqual(len(self.kit['kit_fail'].calls), 1)

    def test_a_stop_during_the_call_ends_the_run_cancelled_with_nothing_left_running(self):
        waiting = self.kit['kit_wait']
        task = self.call('kit_wait', {})
        self.assertTrue(waiting.reached.wait(WAIT))
        self.engine.cancel_task({'id': task['id']})
        self.reach(task['id'], rec.CANCELED)
        self.assertTrue(waiting.stopped.wait(WAIT))
        until(lambda: not [thread for thread in threading.enumerate() if thread.name == 'TureenTool kit_wait'])
        call, = self.tool_calls(task['id'])
        self.assertEqual(call['fields']['state'], rd.CALL_ANSWERED)
        self.assertEqual(self.tree(task['id'])['fields']['state'], rd.CANCELLED)

    def test_the_run_takes_no_steering_and_no_pause(self):
        waiting = self.kit['kit_wait']
        task = self.call('kit_wait', {})
        self.assertTrue(waiting.reached.wait(WAIT))
        steer = rec.send_params(rec.message(str(uuid.uuid4()), rec.ROLE_USER, [rec.text_part('Faster')],
                                            task_id=task['id']))
        with self.assertRaises(UnsupportedOperationError) as raised:
            self.engine.send(steer)
        self.assertEqual(raised.exception.message, 'This kind of run takes no message while it works')
        with self.assertRaises(UnsupportedOperationError) as raised:
            self.engine.pause({'taskId': task['id']})
        self.assertEqual(raised.exception.message, 'This kind of run has no point where it can pause')
        waiting.release()
        self.reach(task['id'], rec.COMPLETED)


class ListTests(ToolCase):
    def test_every_tool_is_listed_in_mcp_s_shape_in_order_with_no_risk(self):
        found = self.engine.list_tools()
        jsonschema.validate(found, MCP_LIST)
        tools = found['tools']
        self.assertEqual([tool['name'] for tool in tools], [*PRODUCT, *self.kit])
        tools = tools[len(PRODUCT):]
        for tool in tools:
            kit = self.kit[tool['name']]
            with self.subTest(tool=kit.name):
                expected = {'name': kit.name, 'title': kit.title, 'description': kit.description,
                            'inputSchema': kit.input_schema}
                if kit.output_schema is not None:
                    expected['outputSchema'] = kit.output_schema
                self.assertEqual(tool, expected)
        self.assertEqual([tool['name'] for tool in tools if 'outputSchema' in tool], ['kit_paid'])
        self.assertNotIn('risk', json.dumps(found).lower())
        self.assertFalse(set(RISKS) & {value for tool in tools for value in tool.values() if isinstance(value, str)})
        self.assertEqual(self.engine.list_tools({'contextId': 'any'}), found)  # taken, and no effect yet

    def test_bad_params_are_refused(self):
        for params in ({'contextId': 3}, {'contextId': ''}, {'more': 1}):
            with self.subTest(params=params), self.assertRaises(InvalidParamsError):
                self.engine.list_tools(params)


class ProductListTests(test_engine.EngineCase):
    """A plain runtime: the product's own tools, registered as it starts, and nothing else."""

    def test_the_product_s_registry_lists_tureen_s_lookup_model_and_web_tools(self):
        found = self.engine.list_tools()
        jsonschema.validate(found, MCP_LIST)
        self.assertEqual([(tool['name'], tool['title']) for tool in found['tools']],
                         [('search_collection', 'Search Collection'), ('list_models', 'List Models'),
                          ('view_image', 'View Image'), ('generate_text', 'Generate Text'), ('decide', 'Decide'),
                          ('generate_image', 'Generate Image'), ('fetch_url', 'Fetch Web Page')])
        self.assertEqual(self.engine.list_tools({}), found)
        self.assertEqual(self.runtime.context.tools.names('tureen'), PRODUCT)


engine_modes.over_socket(globals(), test_engine.EngineCase, {})


class ListAccessTests(ToolCase):
    """Over the socket alone: `tools/list` is a Read call, which any client may make."""

    def test_a_marked_client_and_one_that_is_no_window_may_list_the_tools(self):
        found = self.engine.list_tools()
        for kind, marked in (('window', True), ('command', False), ('command', True), ('mcp', False)):
            with self.subTest(kind=kind, marked=marked):
                self.assertEqual(self.client_of(kind, marked).list_tools({}), found)


if __name__ == '__main__':
    unittest.main()
