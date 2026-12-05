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
from unittest.mock import patch

import engine_modes
import mcp_schema
import test_engine
from engine_kind import WAIT, until
from mcp_client import McpClient
from src import tool_run
from src.engine import events as ev
from src.engine import reader as rd
from src.engine import records as rec
from src.engine.calls import EngineService
from src.engine.client import EngineClient
from src.engine.connection import Connection, hello
from src.engine.errors import (ClientNotPermittedError, InvalidParamsError, SessionNotFoundError,
                               UnsupportedOperationError)
from src.engine.server import Server
from src.history import is_listed
from src.runtime import APP_KINDS, Runtime
from src.settings_policy import SKIPPABLE
from src.tools import READ, RISKS, ToolResult
from tool_kit import KitTool, _object, kit_tools

TUREEN = ev.TUREEN
NETWORK_CALL = {'url': 'https://example.org'}
# A call the kit's `kit_site` marks always-ask: a private address.
PRIVATE_CALL = {'url': 'http://10.0.0.5/'}
# The product's own tools, which every runtime registers as it starts.
PRODUCT = ['search_collection', 'list_models', 'view_image', 'generate_text', 'decide', 'generate_image',
           'fetch_url']
# The client kind a connection says it is, for the profile a run it starts begins from (`calls.CLIENT_KINDS`). The
# `mcp` profile has no client kind: only the daemon gives it, through the door (`tureen mcp`). Over the socket its
# runs are MCP's `tools/call` on a bridged connection (`through_door`); in process the engine is told the profile.
CLIENT_KIND = {'cli': 'command'}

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

    credentials = None  # a case that keeps secret values gives a store of its own (`host_kit.MemoryKeys`)

    def open(self):
        runtime = Runtime(self.folder, credentials=self.credentials,
                          kinds=[*self.kinds.values(), *APP_KINDS]).start()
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
        if getattr(self, 'mode', None) == 'socket' and profile in CLIENT_KIND:
            return self.client_of(CLIENT_KIND[profile]).send(params)
        if getattr(self, 'mode', None) == 'socket' and profile == 'mcp':
            return self.through_door(name, arguments)
        return in_process(self.engine).send(params, profile)

    def through_door(self, name, arguments=None):
        """MCP's `tools/call` of `name` on a bridged connection (`tureen mcp`'s opening) to a server of the engine as
        it now is, answered once its run has ended: the task the call started."""
        engine = in_process(self.engine)
        held = getattr(self, '_door', None)
        if held is None or held[0] is not engine:
            folder = tempfile.mkdtemp(prefix='td')
            self.addCleanup(shutil.rmtree, folder, True)
            path = os.path.join(folder, 's')
            server = Server(path, EngineService(engine, f'unix:{path}', '0.0-test'), marks=lambda _sock: False).start()
            self.addCleanup(server.stop)
            door = McpClient(path)
            self.addCleanup(door.close)
            door.initialize()
            held = self._door = (engine, door)
        before = {row['id'] for row in self.db.runs.list_runs()[0]}
        answered = held[1].tool(name, arguments)
        self.assertIn('result', answered)
        made, = [row['id'] for row in self.db.runs.list_runs()[0] if row['id'] not in before]
        return engine.get_task({'id': made})

    def params(self, name, arguments=None, **fields):
        """`SendMessage` params of a `tool` run as a command makes them, with the light builders
        (`records.request_record`, `send_params`): `fields` in snake case (`can_answer`, `yes`, …)."""
        record = rec.request_record('tool', name=name, arguments={} if arguments is None else arguments, **fields)
        return rec.send_params(tool_run.request_message(name), record)

    def send_command(self, params):
        """Send as the command: over the socket on one connection of its own for the engine as it now is, which
        started the runs it answers (only a window, or the connection that started a run, may answer it)."""
        if getattr(self, 'mode', None) == 'socket':
            engine = getattr(self.engine, 'inner', self.engine)
            held = getattr(self, '_command', None)
            if held is None or held[0] is not engine:
                held = self._command = (engine, self.client_of('command'))
            return held[1].send(params)
        return self.engine.send(params, 'cli')

    def command(self, name, arguments=None, state=rec.COMPLETED, **fields):
        """A `tool` run a command starts, `fields` (`can_answer`, `yes`, …) in its record, reached `state`."""
        return self.reach(self.send_command(self.params(name, arguments, **fields))['id'], state)

    def answered(self, task_id, option, window=False):
        """The command that started the run answers its one question; with `window`, the window does (after a
        restart, only a window may)."""
        item, = self.asked(task_id)
        params = test_engine.answer(task_id, [ev.resume_entry(item['id'], payload={'optionId': option})])
        return self.engine.send(params) if window else self.send_command(params)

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
    return {'command': 'cli'}.get(kind, 'tab')


def in_process(engine):
    """The engine itself, in either mode: an `mcp` caller's way to what MCP cannot carry (an answer, a raw record)."""
    return getattr(engine, 'inner', engine)


def no_window(engine):
    """Nobody at a window to ask, in either mode (the socket mode's client is a window's), a patch to enter: an
    outside client's call that would ask is refused at once with `nobody` (WP-136)."""
    return patch.object(in_process(engine), 'window_reachable', lambda: False)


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

    def test_with_the_cli_profile_the_typed_call_runs_and_one_that_must_ask_is_refused_with_nobody_to_ask(self):
        # The call a command typed is not asked about: it runs, and its result says why.
        task = self.ran('kit_network', NETWORK_CALL, profile='cli')
        self.assertEqual(self.kit['kit_network'].calls, [NETWORK_CALL])
        self.assertEqual(ours(self.stored(task['id'])[-2][1])['allowedBy'], 'typed')
        request = self.db.runs.get_run(task['id'])['request']
        self.assertEqual((request['profile'], request['typed']), ('cli', True))
        # A call that must always ask (a private address) still asks, and with nobody to ask it is refused.
        task = self.ran('kit_site', PRIVATE_CALL, profile='cli', state=rec.FAILED)
        message, code, _metadata = self.failed(task['id'])
        self.assertEqual(code, tool_run.NOBODY)
        call, = self.tool_calls(task['id'])
        self.assertEqual((call['fields']['ending'], call['fields']['result']), ('refused', message))
        self.assertEqual(self.kit['kit_site'].calls, [])
        # A read is not asked about either way.
        self.ran('kit_read', {'key': 'a'}, profile='cli')

    def test_an_allow_rule_lets_the_mcp_run_through_and_a_deny_rule_fails_a_tab_run(self):
        self.db.rules.add('tool', 'allow', profile='mcp', tool='kit_network')  # rules for `mcp` are its own
        task = self.ran('kit_network', NETWORK_CALL, profile='mcp')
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
        mcp_schema.check(found, 'ListToolsResult')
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
        with self.assertRaises(SessionNotFoundError):
            self.engine.list_tools({'contextId': 'any'})  # a session there is not

    def test_bad_params_are_refused(self):
        for params in ({'contextId': 3}, {'contextId': ''}, {'more': 1}):
            with self.subTest(params=params), self.assertRaises(InvalidParamsError):
                self.engine.list_tools(params)


class ProductListTests(test_engine.EngineCase):
    """A plain runtime: the product's own tools, registered as it starts, and nothing else."""

    def test_the_product_s_registry_lists_tureen_s_lookup_model_and_web_tools(self):
        found = self.engine.list_tools()
        mcp_schema.check(found, 'ListToolsResult')
        self.assertEqual([(tool['name'], tool['title']) for tool in found['tools']],
                         [('search_collection', 'Search Collection'), ('list_models', 'List Models'),
                          ('view_image', 'View Image'), ('generate_text', 'Generate Text'), ('decide', 'Decide'),
                          ('generate_image', 'Generate Image'), ('fetch_url', 'Fetch Web Page')])
        self.assertEqual(self.engine.list_tools({}), found)
        self.assertEqual(self.runtime.context.tools.names('tureen'), PRODUCT)


class CommandTests(ToolCase):
    """What the engine takes from a client of kind `command` (the `cli` profile), and from nobody else: `canAnswer`,
    `yes`, and the mark of the call the user typed, which it sets itself. A command's request is made by the light
    builders (`records.request_record`, `send_params`), as WP-83's runner makes it. In process the engine is told the
    sender's profile; over the socket each sender is a connection saying its kind, marked or not (the server refuses
    a marked one every call that writes, so it starts no run)."""

    def raw(self, record):
        """Params carrying `record` as it stands, unchecked: what any client could put on the wire."""
        return {'message': tool_run.request_message('x'), 'configuration': {'returnImmediately': True},
                'metadata': {rec.EXT: record}}

    def senders(self):
        """(name, send, refusal) for every sender that is not an unmarked command: each must refuse a command's
        fields and the typed mark."""
        if getattr(self, 'mode', None) != 'socket':
            engine = self.engine
            return [('tab', engine.send, InvalidParamsError),
                    ('mcp', lambda p: engine.send(p, 'mcp'), InvalidParamsError),
                    ('agent', lambda p: engine.send(p, 'agent'), InvalidParamsError)]
        # No connection says `mcp` (the handshake refuses it), and MCP's `tools/call` makes its record itself, so no
        # client of the door can put a command's field in one: that profile's raw records are sent in process.
        engine = in_process(self.engine)
        made = [(kind, self.client_of(kind).send, InvalidParamsError)
                for kind in ('window', 'notification', 'search')]
        made.append(('mcp', lambda p: engine.send(p, 'mcp'), InvalidParamsError))
        return made + [(f'marked {kind}', self.client_of(kind, marked=True).send, ClientNotPermittedError)
                       for kind in ('command', 'window')]

    def result_of(self, task_id):
        return ours(self.stored(task_id)[-2][1])

    def runs(self):
        return self.db.runs.list_runs()[1]

    def test_a_typed_call_of_the_classes_decision_3_covers_runs_unasked_and_its_result_says_why(self):
        for name, arguments in (('kit_network', NETWORK_CALL), ('kit_paid', {'prompt': 'Hi'}), ('kit_read', {'key': 'a'})):
            with self.subTest(name=name):
                task = self.command(name, arguments)
                self.assertEqual(self.kit[name].calls, [arguments])
                self.assertEqual(self.result_of(task['id'])['allowedBy'], 'typed')
                request = self.db.runs.get_run(task['id'])['request']
                self.assertEqual((request['profile'], request['typed']), ('cli', True))
                self.assertNotIn('canAnswer', request)
        # The same call from a window asks.
        self.reach(self.call('kit_paid', {'prompt': 'Hi'})['id'], rec.AUTH_REQUIRED)
        self.assertEqual(len(self.kit['kit_paid'].calls), 1)

    def test_a_typed_write_or_execute_is_checked_as_any_call(self):
        write, execute = {'key': 'k', 'lines': ['x']}, {'argv': ['ls']}
        for name, arguments in (('kit_write', write), ('kit_execute', execute)):
            with self.subTest(name=name):
                # Refused with nobody to ask; asked, with the terminal's options, of a command that can answer.
                task = self.command(name, arguments, rec.FAILED)
                self.assertEqual(self.failed(task['id'])[1], tool_run.NOBODY)
                task = self.command(name, arguments, rec.AUTH_REQUIRED, can_answer=True)
                item, = self.asked(task['id'])
                self.assertEqual([option['optionId'] for option in ours(item)['options']],
                                 ['allow_once', 'allow_run', 'reject_once'])
                self.answered(task['id'], 'reject_once')
                self.reach(task['id'], rec.FAILED)
        # `--yes write` lets the write run; nothing lets an execute run unasked.
        task = self.command('kit_write', write, yes=['write'])
        self.assertEqual(self.result_of(task['id'])['allowedBy'], 'yes')
        self.assertEqual((self.kit['kit_write'].calls, self.kit['kit_execute'].calls), ([write], []))

    def test_an_answer_the_terminal_was_not_offered_writes_no_rule_and_runs_nothing(self):
        write = {'key': 'k', 'lines': ['x']}
        # The interrupt's schema names the options offered: an answer naming another is refused before it is taken,
        # and the run still waits.
        task = self.command('kit_write', write, rec.AUTH_REQUIRED, can_answer=True)
        for option in ('allow_always', 'allow_site', 'reject_always'):
            with self.subTest(option=option), self.assertRaises(InvalidParamsError) as raised:
                self.answered(task['id'], option)
            self.assertIn(f"'{option}' is not one of ['allow_once', 'allow_run', 'reject_once']",
                          raised.exception.message)
        self.assertEqual(self.state(task['id']), rec.AUTH_REQUIRED)
        self.assertEqual((self.db.rules.rules(), self.kit['kit_write'].calls), ([], []))
        self.answered(task['id'], 'allow_once')
        self.reach(task['id'], rec.COMPLETED)
        self.assertEqual((self.db.rules.rules(), self.kit['kit_write'].calls), ([], [write]))

    def test_a_typed_call_is_refused_by_a_deny_rule_a_model_not_allowed_and_a_limit(self):
        self.db.rules.add('tool', 'deny', tool='kit_network')
        task = self.command('kit_network', NETWORK_CALL, state=rec.FAILED)
        self.assertEqual(self.failed(task['id'])[:2],
                         ('A rule the user set refuses this call to kit_network.', tool_run.REFUSED))
        # The request narrows the allowed models, as any client's may: a model left out is refused, one kept runs.
        narrowed = [{'hostId': 'b52e', 'model': 'other'}]
        task = self.command('kit_choose', {'prompt': 'p', 'paid': True, 'host': 'a41d'}, rec.FAILED,
                            allowed_models=narrowed)
        self.assertEqual(self.failed(task['id'])[:2],
                         ('The model m is not among the allowed models, so kit_choose may not use it. list_models lists '
                          'the models this run may use.', tool_run.REFUSED))
        task = self.command('kit_choose', {'prompt': 'p', 'paid': True, 'host': 'b52e', 'model': 'other'},
                            allowed_models=narrowed)
        self.assertEqual(self.result_of(task['id'])['allowedBy'], 'typed')
        self.db.settings.set('limits.max_tool_calls', 0)
        task = self.command('kit_read', {'key': 'a'}, state=rec.FAILED)
        self.assertEqual(self.failed(task['id'])[1], tool_run.LIMIT)
        self.assertEqual((self.kit['kit_network'].calls, len(self.kit['kit_choose'].calls), self.kit['kit_read'].calls),
                         ([], 1, []))

    def test_a_typed_call_that_must_always_ask_asks_a_command_that_can_answer_and_no_other(self):
        task = self.command('kit_site', PRIVATE_CALL, state=rec.FAILED)
        self.assertEqual(self.failed(task['id'])[1], tool_run.NOBODY)
        task = self.command('kit_site', PRIVATE_CALL, state=rec.AUTH_REQUIRED, can_answer=True)
        item, = self.asked(task['id'])
        self.assertEqual((ours(item)['alwaysAsk'], [option['optionId'] for option in ours(item)['options']]),
                         (True, ['allow_once', 'reject_once']))
        self.answered(task['id'], 'allow_once')
        self.reach(task['id'], rec.COMPLETED)
        self.assertEqual({key: self.result_of(task['id'])[key] for key in ('allowedBy', 'answer')},
                         {'allowedBy': 'answer', 'answer': 'allow_once'})
        self.assertEqual(self.kit['kit_site'].calls, [PRIVATE_CALL])
        # `--yes network` does not cover it, nor does an allow rule for the site.
        self.db.rules.add('site', 'allow', tool='kit_site', site='10.0.0.5')
        task = self.command('kit_site', PRIVATE_CALL, state=rec.FAILED, yes=['network'])
        self.assertEqual(self.failed(task['id'])[1], tool_run.NOBODY)
        task = self.command('kit_site', PRIVATE_CALL, state=rec.AUTH_REQUIRED, can_answer=True, yes=['network'])
        self.answered(task['id'], 'reject_once')
        self.reach(task['id'], rec.FAILED)
        self.assertEqual(self.failed(task['id'])[1], tool_run.REJECTED)
        self.assertEqual(len(self.kit['kit_site'].calls), 1)

    def test_can_answer_and_the_mark_survive_a_restart_while_the_call_waits(self):
        task = self.command('kit_site', PRIVATE_CALL, state=rec.AUTH_REQUIRED, can_answer=True)
        self.restart()
        request = self.db.runs.get_run(task['id'])['request']
        self.assertEqual((request['canAnswer'], request['typed'], request['profile']), (True, True, 'cli'))
        with self.assertRaises(ClientNotPermittedError):  # its command is no longer there: only a window may answer
            self.answered(task['id'], 'allow_once')
        self.answered(task['id'], 'allow_once', window=True)
        self.reach(task['id'], rec.COMPLETED)
        self.assertEqual(self.kit['kit_site'].calls, [PRIVATE_CALL])

    def test_yes_is_resolved_into_the_run_s_settings_and_refused_for_execute_and_junk(self):
        for name in SKIPPABLE:
            with self.subTest(yes=name):
                task = self.command('kit_read', {'key': 'a'}, yes=[name])
                request = self.db.runs.get_run(task['id'])['request']
                self.assertEqual((request['yes'], request['settings'][f'approval.{name}']),
                                 ([name], {'value': 'never', 'layer': 'request'}))
        task = self.command('kit_read', {'key': 'a'}, yes=list(SKIPPABLE))
        settings = self.db.runs.get_run(task['id'])['request']['settings']
        self.assertEqual({name: settings[f'approval.{name}']['value'] for name in (*SKIPPABLE, 'execute')},
                         {'paid': 'never', 'read': 'never', 'write': 'never', 'network': 'never',
                          'execute': 'always'})
        before = self.runs()
        for value in (['execute'], ['paid', 'execute'], ['paid', 'paid'], 'paid', ['everything'], [3], {}):
            with self.subTest(yes=value), self.assertRaises(InvalidParamsError) as raised:
                self.send_command(self.raw({'kind': 'tool', 'name': 'kit_read', 'arguments': {'key': 'a'},
                                            'yes': value}))
            self.assertIn('yes: ', raised.exception.message)
        for value in (1, 'true', []):
            with self.subTest(canAnswer=value), self.assertRaises(InvalidParamsError):
                self.send_command(self.raw({'kind': 'tool', 'name': 'kit_read', 'canAnswer': value}))
        self.assertEqual(self.runs(), before)

    def test_the_fields_are_refused_from_any_other_sender_and_the_mark_from_every_sender(self):
        record = {'kind': 'tool', 'name': 'kit_read', 'arguments': {'key': 'a'}}
        for name, send, refusal in self.senders():
            for field, value in (('canAnswer', True), ('canAnswer', False), ('yes', ['paid']), ('yes', [])):
                with self.subTest(sender=name, field=field, value=value), self.assertRaises(refusal) as raised:
                    send(self.raw({**record, field: value}))
                if refusal is InvalidParamsError:
                    self.assertEqual(raised.exception.message, f'{field}: only a command may send {field}')
        # The typed mark is written by the engine alone: from every sender, a command included, it rejects the
        # request, whatever its value and whatever the kind of run.
        senders = [*self.senders(), ('command', self.send_command, InvalidParamsError)]
        for name, send, refusal in senders:
            for value in (True, False, 'yes'):
                for forged in ({**record, 'typed': value},
                               {'kind': 'chat', 'target': rec.target('a41d', 'one'), 'typed': value}):
                    with self.subTest(sender=name, typed=value, kind=forged['kind']), \
                            self.assertRaises(refusal) as raised:
                        send(self.raw(forged))
                    if refusal is InvalidParamsError and value is True:
                        self.assertIn('typed: the daemon writes', raised.exception.message)
        self.assertEqual((self.runs(), self.kit['kit_read'].calls), (0, []))
        # Without them, the same senders that may write start a run with no mark.
        for name, send, refusal in self.senders():
            if refusal is InvalidParamsError:
                task = self.reach(send(self.params('kit_read', {'key': 'a'}))['id'], rec.COMPLETED)
                self.assertNotIn('typed', self.db.runs.get_run(task['id'])['request'], name)

    def test_the_mcp_profile_with_no_window_to_ask_is_as_before(self):
        self.enterContext(no_window(self.engine))
        task = self.ran('kit_network', NETWORK_CALL, profile='mcp', state=rec.FAILED)
        self.assertEqual(self.failed(task['id'])[1], tool_run.NOBODY)
        request = self.db.runs.get_run(task['id'])['request']
        self.assertEqual(request['profile'], 'mcp')
        self.assertNotIn('typed', request)
        task = self.ran('kit_read', {'key': 'a'}, profile='mcp')
        self.assertEqual(self.result_of(task['id'])['allowedBy'], 'setting')
        task = self.ran('kit_site', PRIVATE_CALL, profile='mcp', state=rec.FAILED)
        self.assertEqual(self.failed(task['id'])[1], tool_run.NOBODY)
        self.assertEqual((self.kit['kit_network'].calls, self.kit['kit_site'].calls), ([], []))


engine_modes.over_socket(globals(), test_engine.EngineCase, {})


class ListAccessTests(ToolCase):
    """Over the socket alone: `tools/list` is a Read call, which any client may make."""

    def test_a_marked_client_and_one_that_is_no_window_may_list_the_tools(self):
        # An `mcp` connection lists through the door (WP-132), not by the engine's call.
        found = self.engine.list_tools()
        for kind, marked in (('window', True), ('command', False), ('command', True), ('search', False)):
            with self.subTest(kind=kind, marked=marked):
                self.assertEqual(self.client_of(kind, marked).list_tools({}), found)


if __name__ == '__main__':
    unittest.main()
