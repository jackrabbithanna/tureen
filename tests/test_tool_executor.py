"""The executor inside real runs: the scripted kind hands it a model reply's calls with the kit's tools, through the
engine, in process and over the socket. Every wait is on a gate or a condition; nothing waits on a sleep."""
import json
import os
import shutil
import tempfile
import threading
import time
import unittest
import uuid
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import Mock, patch

import engine_kind as kit
import engine_modes
import walkthroughs as walks
from engine_kind import WAIT, Emit, Gate, Reader, normal, until
from src.engine import events as ev
from src.engine import reader as rd
from src.engine import records as rec
from src.engine.calls import EngineService
from src.engine.client import EngineClient
from src.engine.connection import Connection, hello
from src.engine.errors import (ClientNotPermittedError, EngineError, InvalidParamsError, TaskGenerationMismatchError,
                               UnsupportedOperationError)
from src.engine.server import Server
from src.run_store import RunStoreError
from src.settings_registry import MCP_TOOLS
from src.tools import NETWORK, PAID, READ, Risk, Tool, ToolContext, ToolError, ToolResult
from src.tools import executor as executor_module
from src.tools import policy
from src.tools.executor import APPROVERS, LIMIT_FINISH, LIMIT_RAISE, Executor
from src.tools.types import RESULT_BYTES
from test_engine import TOOL, EngineCase, answer, answering, asking, user
from tool_kit import KitTool, Roled, _object, asks, kit_tools

TUREEN = ev.TUREEN


class Wrong(Tool):
    """Returns something that is not a result."""
    name, title, description, kind = 'kit_wrong', 'Wrong', 'Return a string.', None
    input_schema = _object({})

    def risk(self, args, ctx):
        return READ

    def run(self, args, ctx, cancel):
        return 'not a result'


class Unsure(Tool):
    """Cannot say a call's risk: it raises for `raise`, and gives an unknown class otherwise."""
    name, title, description, kind = 'kit_unsure', 'Unsure', 'Say nothing of the risk.', None
    input_schema = _object({'raise': {'type': 'boolean'}})

    def __init__(self):
        self.calls = []

    def risk(self, args, ctx):
        if args.get('raise'):
            raise RuntimeError('no idea')
        return 'dangerous'

    def run(self, args, ctx, cancel):
        self.calls.append(args)
        return ToolResult(summary='ran')


class Odd(Tool):
    """Returns a result with one field of the wrong kind, named by `what`."""
    name, title, description, kind = 'kit_odd', 'Odd', 'Return an odd result.', None
    input_schema = _object({'what': {'type': 'string'}}, ['what'])
    ODD = {'summary': {'summary': 3}, 'error': {'error': 5}, 'content': {'content': 'x'},
           'content item': {'content': [1]}, 'text': {'content': [{'type': 'text', 'text': 3}]},
           'content not JSON': {'content': [{'type': 'thing', 'value': object()}]},
           'structured': {'structured': [1]}, 'structured NaN': {'structured': {'x': float('nan')}},
           'cost bool': {'cost': True}, 'cost negative': {'cost': -1.0}, 'cost NaN': {'cost': float('nan')},
           'cost infinite': {'cost': float('inf')}, 'elapsed': {'elapsed_seconds': '1'}, 'host': {'host': None},
           'usage': {'usage': {'provider': 'p'}}, 'usage list': {'usage': [1]}}

    def risk(self, args, ctx):
        return READ

    def run(self, args, ctx, cancel):
        result = ToolResult(summary='odd')
        for key, value in self.ODD[args['what']].items():
            setattr(result, key, value)
        return result


class Certain(Tool):
    """Names a host and model in its risk, or cannot be made as it stands (`refuse`); keeps the risk each run is
    handed, and reports the tokens its model used."""
    name, title, description, kind = 'kit_certain', 'Certain', 'Use a model.', None
    input_schema = _object({'refuse': {'type': 'boolean'}})

    def __init__(self):
        self.given = []

    def risk(self, args, ctx):
        if args.get('refuse'):
            raise ToolError('The role writer is not bound to a model.')
        return Risk(READ, host_id='a41d', model='m')

    def run(self, args, ctx, cancel):
        self.given.append(ctx.risk)
        return ToolResult(summary='ran', usage=ev.token_usage('ollama', 'm', 1, 2))


class Held(Tool):
    """Each call holds until the test releases its `key`, so the test sees which calls are in flight together."""
    name, title, description, kind = 'kit_held', 'Held', 'Hold until released.', 'text'
    input_schema = _object({'key': {'type': 'string'}}, ['key'])

    def __init__(self, keys):
        self.lock = threading.Lock()
        self.entered = {key: threading.Event() for key in keys}
        self.released = {key: threading.Event() for key in keys}
        self.journal: list = []
        self.in_flight = self.most = 0

    def risk(self, args, ctx):
        return READ

    def run(self, args, ctx, cancel):
        key = args['key']
        with self.lock:
            self.in_flight += 1
            self.most = max(self.most, self.in_flight)
            self.journal.append(('enter', key))
        self.entered[key].set()
        for _ in range(int(WAIT / 0.02)):
            if cancel.is_cancelled():
                with self.lock:
                    self.in_flight -= 1
                    self.journal.append(('stopped', key))
                return ToolResult(error='stopped')
            if self.released[key].wait(0.02):
                break
        else:
            raise AssertionError(f'{key} was never released')
        with self.lock:
            self.in_flight -= 1
            self.journal.append(('leave', key))
        return ToolResult(summary=f'done {key}', structured={'key': key})


class Push(KitTool):
    """The walk-throughs' `shell` call, as a tool the executor runs: a `network` call that answers as `git push` did."""
    name, title, risk_class, kind = 'shell', 'Shell', NETWORK, None
    description = 'Run a command.'
    input_schema = _object({'command': {'type': 'string'}}, ['command'])

    def run(self, args, ctx, cancel):
        self.calls.append(args)
        return ToolResult(summary='Everything up-to-date')


def call(name, arguments=None, call_id=None):
    made = {'function': {'name': name, 'arguments': {} if arguments is None else arguments}}
    if call_id is not None:
        made['id'] = call_id
    return made


def ours(event):
    return (event.get('metadata') or {}).get(TUREEN) or {}


class ExecutorCase(EngineCase):
    """A runtime whose registry holds the kit's tools, and the means to run calls through its executor."""

    def setUp(self):
        self.kit = {tool.name: tool for tool in [*kit_tools(), Wrong(), Unsure(), Odd(), Held(['a', 'b', 'c']), Push(),
                                                 Certain(), Roled()]}
        self.settled: list = []  # what each reply handed over settled at once
        self.rounds: list = []  # each `Round`, from `run_calls` and `resume` alike
        self.resumed: list = []  # what each `resume` gave, None included
        super().setUp()
        asks(self.db.settings)

    def open(self):
        runtime = super().open()
        registry = runtime.context.tools
        if 'shell' in self.kit:  # the walk-throughs' `shell` (`Push`) stands in for Tureen's own (`test_os_shell`)
            registry.replace('os', [registry.get(name) for name in registry.names('os') if name != 'shell'])
        registry.register('kit', self.kit.values())
        return runtime

    @property
    def executor(self) -> Executor:
        return self.runtime.context.executor

    def calling(self, calls, parent=None):
        """An action that hands `calls` to the executor with every kit tool, keeps what it settled, and ends the
        stretch to ask when the round asks."""
        def action(context):
            tools = self.runtime.context.tools.tool_set(self.kit)
            made = self.executor.run_calls(context, tools, calls, parent)
            self.rounds.append(made)
            self.settled.append(made.settled)
            return made.ask
        return action

    def resuming(self):
        """An action that has the executor take up what waits on it, and asks again when it does."""
        def action(context):
            made = self.executor.resume(context, self.runtime.context.tools.tool_set(self.kit))
            self.resumed.append(made)
            if made is not None:
                self.rounds.append(made)
            return made.ask if made is not None else None
        return action

    def asking_script(self, calls):
        """A reply's calls, then every later stretch taking up what waits: as many askings as it takes."""
        return [[self.calling(calls)], [self.resuming()]]

    def asked(self, task_id):
        """The interrupts the run's last stretch ended with."""
        return self.stored(task_id)[-1][1]['outcome']['interrupts']

    def respond(self, task_id, *answers, generation=None):
        """Answer every open interrupt, in order: an option id, (option id, message), or None to walk away."""
        entries = []
        for item, given in zip(self.asked(task_id), answers):
            if given is None:
                entries.append(ev.resume_entry(item['id'], ev.CANCELLED))
                continue
            option, message = given if isinstance(given, tuple) else (given, None)
            payload = {'optionId': option, **({'message': message} if message else {})}
            entries.append(ev.resume_entry(item['id'], payload=payload))
        return self.engine.send(answer(task_id, entries, generation))

    def interrupts(self, task_id):
        """The run's interrupt items as the reader folds the stored log."""
        reader = rd.RunReader(task_id)
        reader.feed_rows(self.db.runs.read_events(task_id))
        return rd.find_all(reader.tree(), rd.INTERRUPT)

    def rule_rows(self):
        """Every rule, without its id and times. Each is one for everywhere, which its row says by no project and no folders."""
        rows = [{key: value for key, value in rule.items() if key not in ('id', 'added_at', 'last_used_at')}
                for rule in self.db.rules.rules()]
        for row in rows:
            self.assertEqual([row.pop(key) for key in ('project_id', 'folders', 'holds_in')], [None, None, None])
        return rows

    def run_script(self, stretches, record=None, profile='tab', state=rec.COMPLETED, context_id=None):
        """Start a run of the scripted kind from `profile`, wait for `state`, and return its id."""
        context_id = context_id or str(uuid.uuid4())
        record = record or TOOL
        self.kinds[record['kind']].script(context_id, stretches)
        engine = self.engine if profile == 'tab' else getattr(self.engine, 'inner', self.engine)
        task = engine.send(rec.send_params(user('Go', context_id), record), profile=profile)
        self.reach(task['id'], state)
        return task['id']

    def starts(self, task_id):
        return [event for event in self.assertWellFormed(task_id) if event['type'] == ev.TOOL_CALL_START]

    def results(self, task_id):
        """The run's results as stored: (call id, content, Tureen's metadata), in order."""
        return [(event['toolCallId'], event['content'], ours(event))
                for event in self.assertWellFormed(task_id) if event['type'] == ev.TOOL_CALL_RESULT]

    def items(self, task_id):
        """The run's tool-call items as the reader folds the stored log."""
        reader = rd.RunReader(task_id)
        reader.feed_rows(self.db.runs.read_events(task_id))
        self.assertIsNone(reader.fault)
        return rd.find_all(reader.tree(), rd.TOOL_CALL)

    def window(self):
        """A window attached to the engine, as a window client's connection makes one (in the socket mode one is
        already): an outside client's run has somebody to ask."""
        inner = getattr(self.engine, 'inner', self.engine)
        holder = inner.holder('window')
        self.addCleanup(inner.let_go, holder)
        return holder

    def no_window(self):
        """Nobody at a window to ask, in either mode (the socket mode's client is a window's): a patch, to enter."""
        return patch.object(getattr(self.engine, 'inner', self.engine), 'window_reachable', lambda: False)

    def one(self, calls, record=None, profile='tab'):
        """Run one reply's calls; the settled list, the stored results and the folded items."""
        task_id = self.run_script([[self.calling(calls)]], record, profile)
        return self.settled[-1], self.results(task_id), self.items(task_id)


class AllowedTests(ExecutorCase):
    def test_an_allowed_call_runs_and_its_result_is_what_the_model_reads(self):
        made = call('kit_read', {'key': 'a'}, 'call-1')
        (settled,), (stored,), (item,) = self.one([made])
        content = 'kit_read ran\n{"tool":"kit_read","arguments":{"key":"a"}}'
        self.assertEqual((settled.model_id, settled.ending, settled.content), ('call-1', ev.ENDED_OK, content))
        self.assertNotEqual(settled.call_id, 'call-1')
        self.assertEqual(self.kit['kit_read'].calls, [{'key': 'a'}])
        call_id, words, metadata = stored
        self.assertEqual((call_id, words), (settled.call_id, content))
        # The model's call is kept on the start, as the chat keeps one.
        self.assertEqual(item['fields']['metadata'][TUREEN]['call'], made)
        self.assertEqual({key: metadata[key] for key in ('ending', 'allowedBy', 'risk', 'structured')},
                         {'ending': 'ok', 'allowedBy': 'setting', 'risk': 'read',
                          'structured': {'tool': 'kit_read', 'arguments': {'key': 'a'}}})
        self.assertEqual(metadata['content'], [{'type': 'text', 'text': "kit_read [('key', 'a')]"}])
        self.assertGreater(metadata['elapsedSeconds'], 0)
        self.assertNotIn('code', metadata)
        self.assertEqual((item['fields']['state'], item['fields']['ending'], item['fields']['name'],
                          json.loads(item['fields']['arguments'])), (rd.CALL_ANSWERED, 'ok', 'kit_read', {'key': 'a'}))
        self.assertEqual(item['fields']['result'], content)
        self.assertEqual(settled.metadata, metadata)

    def test_an_allow_rule_lets_a_call_through_and_is_marked_used(self):
        rule = self.db.rules.add('tool', 'allow', tool='kit_network')
        (settled,), (stored,), (item,) = self.one([call('kit_network', {'url': 'https://example.org'})])
        self.assertEqual((settled.ending, stored[2]['allowedBy'], item['fields']['ending']), ('ok', 'rule', 'ok'))
        self.assertIsNotNone(self.db.rules.get(rule)['last_used_at'])
        self.assertEqual(len(self.kit['kit_network'].calls), 1)

    def test_an_allow_rule_that_did_not_decide_is_not_marked_used(self):
        rule = self.db.rules.add('tool', 'allow', tool='kit_read')  # `approval.read` is `never`: the setting decides
        (settled,), (stored,), _items = self.one([call('kit_read', {'key': 'a'})])
        self.assertEqual((settled.ending, stored[2]['allowedBy']), ('ok', 'setting'))
        self.assertIsNone(self.db.rules.get(rule)['last_used_at'])

    def test_marking_a_rule_used_that_fails_does_not_fail_the_run(self):
        rule = self.db.rules.add('tool', 'allow', tool='kit_network')

        def refused(ids):
            raise RunStoreError('the writer is in error')
        with patch.object(self.runtime.context.storage.db.rules, 'mark_used', refused), \
                self.assertLogs('src.tools.executor', 'WARNING') as logged:
            (settled,), _stored, _items = self.one([call('kit_network', {'url': 'https://example.org'})])
        self.assertEqual(settled.ending, 'ok')
        self.assertIn('could not be marked used', logged.output[0])
        self.assertIsNone(self.db.rules.get(rule)['last_used_at'])

    def test_a_rule_names_the_host_and_model_the_call_uses(self):
        rule = self.db.rules.add('tool', 'allow', tool='kit_choose', host_id='a41d', model='m')
        task_id = self.run_script([[self.calling([
            call('kit_choose', {'prompt': 'p', 'paid': True, 'host': 'a41d'}),
            call('kit_choose', {'prompt': 'p', 'paid': True, 'host': 'a41d', 'model': 'other'}, 'other')])]],
            state=rec.AUTH_REQUIRED)
        (made,) = self.rounds
        self.assertEqual([(one.ending, one.code) for one in made.settled], [('ok', None)])
        self.assertEqual([one.model_id for one in made.waiting], ['other'])  # no rule covers it: it is asked about
        self.assertEqual(self.results(task_id)[0][2]['allowedBy'], 'rule')
        self.assertIsNotNone(self.db.rules.get(rule)['last_used_at'])


class RefusedTests(ExecutorCase):
    def test_a_deny_rule_refuses_and_is_marked_used(self):
        rule = self.db.rules.add('tool', 'deny', tool='kit_read')
        (settled,), (stored,), (item,) = self.one([call('kit_read', {'key': 'a'})])
        self.assertEqual((settled.ending, settled.code), ('refused', 'deny'))
        self.assertEqual(stored[1], 'A rule the user set refuses this call to kit_read.')
        self.assertEqual((stored[2]['ending'], stored[2]['code']), ('refused', 'deny'))
        self.assertNotIn('allowedBy', stored[2])
        self.assertEqual((item['fields']['state'], item['fields']['ending']), (rd.CALL_ANSWERED, 'refused'))
        self.assertEqual(self.kit['kit_read'].calls, [])
        self.assertIsNotNone(self.db.rules.get(rule)['last_used_at'])

    def test_a_call_the_policy_asks_about_waits_and_is_not_refused(self):
        task_id = self.run_script([[self.calling([call('kit_network', {'url': 'https://example.org'})])]],
                                  state=rec.AUTH_REQUIRED)
        (made,) = self.rounds
        self.assertEqual((made.settled, len(made.waiting)), ([], 1))
        self.assertEqual(self.results(task_id), [])
        (item,) = self.items(task_id)
        self.assertEqual((item['fields']['state'], item['fields']['ending']), (rd.CALL_APPROVAL, None))
        self.assertEqual(self.kit['kit_network'].calls, [])

    def test_a_chat_runs_no_write_tool(self):
        record = {'kind': 'chat', 'target': rec.target('a41d', 'one')}
        self.db.rules.add('tool', 'allow', tool='kit_write')
        settled, stored, _items = self.one([call('kit_write', {'key': 'k', 'lines': ['x']}),
                                            call('kit_read', {'key': 'a'})], record)
        self.assertEqual([(one.ending, one.code) for one in settled], [('refused', 'chat'), ('ok', None)])
        self.assertIn('Agents section', stored[0][1])
        self.assertEqual(self.kit['kit_write'].calls, [])

    def test_a_model_not_allowed_is_refused(self):
        record = {**TOOL, 'allowedModels': [{'hostId': 'b52e', 'model': 'other'}]}
        settled, stored, _items = self.one([call('kit_choose', {'prompt': 'p', 'host': 'a41d'}),
                                            call('kit_choose', {'prompt': 'p', 'host': 'b52e', 'model': 'other'})],
                                           record)
        self.assertEqual([(one.ending, one.code) for one in settled], [('refused', 'model'), ('ok', None)])
        self.assertEqual(stored[0][1], 'The model m is not among the allowed models, so kit_choose may not use it. '
                                         'list_models lists the models this run may use.')
        self.assertEqual(len(self.kit['kit_choose'].calls), 1)

    def test_an_outside_client_is_told_where_its_models_are_allowed(self):
        record = {**TOOL, 'allowedModels': [{'hostId': 'b52e', 'model': 'other'}]}
        (settled,), stored, _items = self.one([call('kit_choose', {'prompt': 'p', 'host': 'a41d'})], record, 'mcp')
        self.assertEqual((settled.ending, settled.code), ('refused', 'model'))
        self.assertEqual(stored[0][1], 'The model m is not among the allowed models, so kit_choose may not use it. '
                                       'list_models lists the models this run may use. The user allows the models '
                                       'outside clients may use in Tureen’s Preferences, on the MCP Clients page.')

    def test_a_tool_switched_off_for_outside_clients_is_refused_to_them_alone(self):
        self.db.settings.set(MCP_TOOLS, ['kit_read'])
        (settled,), stored, _items = self.one([call('kit_read', {'key': 'a'})], profile='mcp')
        self.assertEqual((settled.ending, settled.code), ('refused', 'switched_off'))
        self.assertEqual(stored[0][1], 'The tool kit_read is switched off.')
        self.assertEqual(self.kit['kit_read'].calls, [])
        for profile in ('tab', 'cli', 'agent'):
            with self.subTest(profile=profile):
                (settled,), _stored, _items = self.one([call('kit_read', {'key': profile})], profile=profile)
                self.assertEqual(settled.ending, 'ok')
        # Read as each run starts: switched on again, the next run's call runs.
        self.db.settings.set(MCP_TOOLS, [])
        (settled,), _stored, _items = self.one([call('kit_read', {'key': 'b'})], profile='mcp')
        self.assertEqual(settled.ending, 'ok')

    def test_with_nobody_to_ask_the_refusal_says_so(self):
        self.assertEqual(APPROVERS, {'tab': True, 'agent': True, 'cli': False, 'mcp': False})
        (settled,), _stored, _items = self.one([call('kit_network', {'url': 'https://example.org'})], profile='cli')
        self.assertEqual((settled.ending, settled.code), ('refused', 'nobody'))


class FaultTests(ExecutorCase):
    def test_arguments_that_do_not_fit_and_the_lone_value_repaired(self):
        self.db.rules.add('tool', 'allow', tool='kit_write')
        settled, stored, items = self.one([call('kit_read', {'key': 3}),
                                           call('kit_write', {'key': 'k', 'lines': 'one'})])
        self.assertEqual([(one.ending, one.code) for one in settled], [('invalid', 'arguments'), ('ok', None)])
        self.assertTrue(stored[0][1].startswith('/key: '))
        self.assertEqual(self.kit['kit_write'].calls, [{'key': 'k', 'lines': ['one']}])
        self.assertEqual(self.kit['kit_read'].calls, [])
        self.assertEqual([item['fields']['ending'] for item in items], ['invalid', 'ok'])

    def test_an_unknown_tool_and_malformed_calls_are_written_and_answered(self):
        calls = [call('kit_nothing', {}, 'u1'), call('kit_read', 'not json', 'm1'), {'id': 'm2', 'function': {}},
                 'junk']
        settled, stored, items = self.one(calls)
        self.assertEqual([(one.ending, one.code) for one in settled],
                         [('invalid', 'unknown'), ('invalid', 'malformed'), ('invalid', 'malformed'),
                          ('invalid', 'malformed')])
        self.assertTrue(stored[0][1].startswith('Unknown tool: kit_nothing. The tools available are: '))
        self.assertEqual([item['fields']['name'] for item in items], ['kit_nothing', 'kit_read', '', ''])
        self.assertEqual(items[1]['fields']['arguments'], 'not json')
        self.assertEqual([one.model_id for one in settled], ['u1', 'm1', 'm2', None])
        self.assertTrue(all(item['fields']['state'] == rd.CALL_ANSWERED for item in items))

    def test_empty_arguments_are_the_empty_object_and_other_text_is_malformed(self):
        with self.assertLogs('src.tools.executor', 'WARNING'):
            settled, _stored, _items = self.one([{'function': {'name': 'kit_raise', 'arguments': None}},
                                                 {'function': {'name': 'kit_raise', 'arguments': ''}},
                                                 {'function': {'name': 'kit_raise'}},
                                                 {'function': {'name': 'kit_raise', 'arguments': '[1]'}},
                                                 {'function': {'name': 'kit_raise', 'arguments': '{"a": '}}])
        self.assertEqual([(one.ending, one.code) for one in settled],
                         [('error', 'raised')] * 3 + [('invalid', 'malformed')] * 2)
        self.assertEqual(len(self.kit['kit_raise'].calls), 3)

    def test_an_ill_typed_result_is_an_error_result(self):
        whats = list(Odd.ODD)
        settled, stored, items = self.one([call('kit_odd', {'what': what}) for what in whats])
        for what, one in zip(whats, settled):
            with self.subTest(what=what):
                self.assertEqual((one.ending, one.code), ('error', 'not_a_result'))
                self.assertIn('is not what a result holds', one.content)
        self.assertEqual([item['fields']['ending'] for item in items], ['error'] * len(whats))

    def test_a_tool_that_raises_or_returns_no_result_does_not_end_the_run(self):
        with self.assertLogs('src.tools.executor', 'WARNING') as logged:
            settled, stored, items = self.one([call('kit_raise'), call('kit_wrong'), call('kit_read', {'key': 'a'})])
        self.assertIn('Traceback', logged.output[0])
        self.assertEqual([(one.ending, one.code) for one in settled],
                         [('error', 'raised'), ('error', 'not_a_result'), ('ok', None)])
        self.assertEqual(stored[0][1], 'The tool kit_raise failed: The kit tool failed on purpose')
        self.assertEqual(stored[1][1], 'The tool kit_wrong did not return a result.')
        self.assertEqual(stored[0][2]['allowedBy'], 'setting')  # it was let run
        self.assertEqual([item['fields']['ending'] for item in items], ['error', 'error', 'ok'])

    def test_an_exception_with_no_words_is_named_by_its_type(self):
        with patch.object(self.kit['kit_raise'], 'run', side_effect=AssertionError()), \
                self.assertLogs('src.tools.executor', 'WARNING'):
            (settled,), _stored, _items = self.one([call('kit_raise')])
        self.assertEqual(settled.content, 'The tool kit_raise failed: AssertionError')

    def test_metadata_keeps_no_bytes_and_no_large_structured_result(self):
        big = {'text': 'x' * (executor_module.LOG_BYTES + 1)}
        parts = [{'type': 'text', 'text': 'kept'}, {'type': 'image', 'data': 'AAAA', 'mimeType': 'image/png'},
                 {'type': 'resource_link', 'uri': 'data:image/png;base64,AAAA'},
                 {'type': 'resource', 'resource': {'uri': 'x:/y', 'blob': 'AAAA'}}]
        with patch.object(self.kit['kit_read'], 'run',
                          return_value=ToolResult(summary='s', structured=big, content=parts)):
            (settled,), (stored,), _items = self.one([call('kit_read', {'key': 'a'})])
        self.assertEqual(stored[2]['content'], [{'type': 'text', 'text': 'kept'}])
        self.assertNotIn('structured', stored[2])
        size = len(json.dumps(big, separators=(',', ':')))
        # Stored by the executor, as the run's tools have no read_result: {{handle}} alone, with a path from the value.
        self.assertEqual(settled.content, f's\nThe structured result ({size} bytes as JSON) is too large to give here. '
                                          'It is stored whole as text#1: write {{text#1}} in a later call to put it '
                                          'into text, or a path such as {{text#1.text}} for one part of it.')
        self.assertEqual(stored[2]['artifact'], 'text#1')

    def test_what_a_model_reads_is_bounded_and_says_where_the_whole_result_is(self):
        bound = RESULT_BYTES
        self.assertEqual(bound, executor_module.LOG_BYTES)  # a run with no calling model reads what the log keeps
        # The structured result at the bound is read whole after the summary, however long the summary; a byte past
        # it, not.
        for extra, whole, summary in ((0, True, 's'), (1, False, 's'), (0, True, 's' * (2 * bound))):
            with self.subTest(extra=extra, summary=len(summary)):
                fill = bound - len('{"text":""}') + extra
                value = {'text': 'é' * (fill // 2) + 'x' * (fill % 2)}  # two bytes each, as UTF-8
                with patch.object(self.kit['kit_read'], 'run', return_value=ToolResult(summary=summary,
                                                                                       structured=value)):
                    (settled,), (stored,), _items = self.one([call('kit_read', {'key': 'a'})])
                compact = json.dumps(value, ensure_ascii=False, separators=(',', ':'))
                self.assertEqual(settled.content == f'{summary}\n{compact}', whole)
                self.assertEqual(stored[1], settled.content)
                if whole:
                    self.assertEqual(stored[2]['structured'], value)  # the log's rule is the same bound
                else:
                    self.assertTrue(settled.content.startswith('s\nThe structured result ('), settled.content[:80])
                    self.assertNotIn('structured', stored[2])
        # With no summary, the note alone; with a handle, how to read it whole or in part.
        value = {'items': ['é' * 9000]}
        text = json.dumps(value, ensure_ascii=False, separators=(',', ':'))
        kept = executor_module._too_large('', 20000, None, None, value, text)
        self.assertTrue(kept.startswith('The structured result (20000 bytes as JSON) could not be kept, and is too long '
                                        'to give whole: its beginning follows.\n{"items":["éé'), kept[:200])
        self.assertLessEqual(len(kept.encode('utf-8')), RESULT_BYTES)
        self.assertEqual(executor_module._too_large('Done.', 20000, 'text#3', None, value, text),
                         'Done.\nThe structured result (20000 bytes as JSON) is too large to give here. It is stored '
                         'whole as text#3: write {{text#3}} in a later call to put it into text, or a path such as '
                         '{{text#3.items}} for one part of it.')
        reads = ToolContext(reads_results=True)
        self.assertEqual(executor_module._too_large('Done.', 20000, 'text#3', reads, [1, 2], '[1,2]'),
                         'Done.\nThe structured result (20000 bytes as JSON) is too large to give here. It is stored '
                         'whole as text#3. read_result {"result": {"ref": "text#3"}} reads it a page at a time, and '
                         '{{text#3}} puts it into a later call\'s text. read_result {"result": {"ref": "text#3"}, '
                         '"path": "[0]"} reads one part of it, and {{text#3[0]}} puts that part into a later call\'s '
                         'text.')

    def test_a_call_that_cannot_be_made_is_an_error_in_the_tool_s_words_and_the_risk_checked_is_handed_to_run(self):
        settled, stored, _items = self.one([call('kit_certain', {'refuse': True}), call('kit_certain')])
        self.assertEqual([(one.ending, one.code) for one in settled], [('error', 'risk'), ('ok', None)])
        self.assertEqual(stored[0][1], 'The role writer is not bound to a model.')
        self.assertEqual(self.kit['kit_certain'].given, [Risk(READ, host_id='a41d', model='m')])
        self.assertEqual(stored[1][2]['usage'], ev.token_usage('ollama', 'm', 1, 2))
        self.assertEqual(executor_module.spent_by(settled), ([ev.token_usage('ollama', 'm', 1, 2)], None))

    def test_a_risk_that_cannot_be_had_is_an_error_and_the_tool_does_not_run(self):
        settled, stored, _items = self.one([call('kit_unsure', {'raise': True}), call('kit_unsure')])
        self.assertEqual([(one.ending, one.code) for one in settled], [('error', 'risk'), ('error', 'risk')])
        self.assertEqual(stored[0][1], 'The tool kit_unsure could not say what this call may do: no idea')
        self.assertEqual(self.kit['kit_unsure'].calls, [])


class CancelTests(ExecutorCase):
    def test_a_stop_during_a_call_stops_the_tool_and_ends_the_run_as_cancelled(self):
        waiting = self.kit['kit_wait']
        self.db.settings.set('limits.parallel_tool_calls', 1)  # the second call waits for the first
        task_id = self.run_script([[self.calling([call('kit_wait', {}, 'w1'), call('kit_read', {'key': 'a'})])]],
                                  state=rec.WORKING)
        self.assertTrue(waiting.reached.wait(WAIT))
        self.engine.cancel_task({'id': task_id})
        self.assertTrue(waiting.stopped.wait(WAIT))
        self.reach(task_id, rec.CANCELED)
        until(lambda: not [t for t in threading.enumerate() if t.name.startswith('TureenTool')],
              message='A tool thread outlived the stop')
        self.assertEqual(self.settled, [])  # the executor raised, as the run was stopped
        results = self.results(task_id)
        self.assertEqual([(metadata['ending'], metadata['origin']) for _call_id, _c, metadata in results],
                         [('cancelled', 'engine')] * 2)
        self.assertEqual([call_id for call_id, _c, _m in results], [event['toolCallId'] for event in self.starts(task_id)])
        self.assertEqual([item['fields']['ending'] for item in self.items(task_id)], ['cancelled', 'cancelled'])
        self.assertEqual(self.kit['kit_read'].calls, [])


    def test_a_stop_during_a_parallel_batch_stops_both_calls(self):
        held = self.kit['kit_held']
        self.db.settings.set('limits.parallel_tool_calls', 2)  # the third call waits for one of the two
        task_id = self.run_script([[self.calling([call('kit_held', {'key': key}) for key in 'abc'])]],
                                  state=rec.WORKING)
        self.assertTrue(held.entered['a'].wait(WAIT) and held.entered['b'].wait(WAIT))
        self.engine.cancel_task({'id': task_id})
        self.reach(task_id, rec.CANCELED)
        until(lambda: not [t for t in threading.enumerate() if t.name.startswith('TureenTool')],
              message='A tool thread outlived the stop')
        self.assertEqual(sorted(entry for entry in held.journal if entry[0] == 'stopped'),
                         [('stopped', 'a'), ('stopped', 'b')])
        self.assertFalse(held.entered['c'].is_set())
        self.assertEqual([m['ending'] for _i, _c, m in self.results(task_id)], ['cancelled'] * 3)

    def test_a_tool_that_takes_no_notice_of_the_stop_is_given_up_on(self):
        stubborn = self.kit['kit_stubborn']
        with patch.object(executor_module, 'STOP_WAIT_SECONDS', 0.2), \
                self.assertLogs('src.tools.executor', 'WARNING') as logged:
            task_id = self.run_script([[self.calling([call('kit_stubborn')])]], state=rec.WORKING)
            self.assertTrue(stubborn.reached.wait(WAIT))
            self.engine.cancel_task({'id': task_id})
            self.reach(task_id, rec.CANCELED)
            until(lambda: any('took no notice of its stop' in line for line in logged.output),
                  message='The executor did not give up on the tool')
        self.assertIn('kit_stubborn', logged.output[-1])
        self.assertFalse(stubborn.ended.is_set())
        stubborn.release()
        self.assertTrue(stubborn.ended.wait(WAIT))
        until(lambda: not [t for t in threading.enumerate() if t.name.startswith('TureenTool')],
              message='The tool thread did not end once released')
        self.assertEqual([m['ending'] for _i, _c, m in self.results(task_id)], ['cancelled'])


class CommandRunTests(ExecutorCase):
    """A command's run (`cli`): who is asked (`canAnswer`), the classes `--yes` names (`yes`), and the call the user
    typed, which is the record's own call of a `tool` run and no other."""
    NETWORK_CALL = {'url': 'https://example.org'}
    CLASSES = {'paid': ('kit_paid', {'prompt': 'p'}), 'read': ('kit_read', {'key': 'a'}),
               'write': ('kit_write', {'key': 'k', 'lines': ['x']}), 'network': ('kit_network', NETWORK_CALL)}

    def test_who_is_asked_is_a_fact_of_the_run(self):
        self.assertEqual(APPROVERS, {'tab': True, 'agent': True, 'cli': False, 'mcp': False})
        for profile, request, expected in (('tab', {}, True), ('agent', {}, True), ('cli', {}, False),
                                           ('cli', {'canAnswer': False}, False), ('cli', {'canAnswer': True}, True),
                                           ('mcp', {}, False), ('mcp', {'canAnswer': True}, False)):
            with self.subTest(profile=profile, request=request):
                self.assertIs(executor_module.answerable(profile, request), expected)
        # A terminal answers while the command that started the run is there; a window, with `askWindow`, always.
        for profile, request, here, expected in (('cli', {'canAnswer': True}, False, False),
                                                 ('cli', {'askWindow': True}, False, True),
                                                 ('cli', {'askWindow': True, 'canAnswer': True}, False, True),
                                                 ('cli', {'askWindow': False}, True, False),
                                                 ('mcp', {'askWindow': True}, True, False),
                                                 ('tab', {}, False, True)):
            with self.subTest(profile=profile, request=request, here=here):
                self.assertIs(executor_module.answerable(profile, request, here), expected)
        # An outside client has somebody while a person at a window can be asked now (WP-136); no other profile
        # is asked by that.
        for profile, window, expected in (('mcp', True, True), ('mcp', False, False), ('cli', True, False),
                                          ('tab', False, True)):
            with self.subTest(profile=profile, window=window):
                self.assertIs(executor_module.answerable(profile, {}, True, window), expected)

    def test_with_can_answer_a_command_s_run_asks_and_runs_on_the_answer(self):
        (settled,), _stored, _items = self.one([call('kit_network', self.NETWORK_CALL)], profile='cli')
        self.assertEqual(settled.code, 'nobody')
        task_id = self.run_script(self.asking_script([call('kit_network', self.NETWORK_CALL)]),
                                  {**TOOL, 'canAnswer': True}, profile='cli', state=rec.AUTH_REQUIRED)
        self.respond(task_id, 'allow_once')
        self.reach(task_id, rec.COMPLETED)
        (_id, _content, metadata), = self.results(task_id)
        self.assertEqual((metadata['ending'], metadata['allowedBy'], metadata['answer']), ('ok', 'answer', 'allow_once'))

    def test_yes_lets_each_of_its_classes_run_unasked_and_says_so(self):
        for name in ('paid', 'write', 'network', 'execute'):  # every class asks, so that `--yes` is seen deciding
            self.db.settings.set(f'approval.{name}', 'always')
        self.db.settings.set('approval.read', 'always')
        for risk, (tool, arguments) in self.CLASSES.items():
            with self.subTest(yes=risk):
                (settled,), _stored, _items = self.one([call(tool, arguments)], {**TOOL, 'yes': [risk]}, 'cli')
                self.assertEqual((settled.ending, settled.metadata['allowedBy']), ('ok', 'yes'))
                # Not for another class: with nobody to ask, refused.
                other = 'paid' if risk != 'paid' else 'read'
                (settled,), _stored, _items = self.one([call(tool, arguments)], {**TOOL, 'yes': [other]}, 'cli')
                self.assertEqual(settled.code, 'nobody')
        with self.assertRaises(rec.InvalidRequest):  # the builder refuses it; the engine does too (test_tool_run)
            self.run_script([[self.calling([call('kit_execute', {'argv': ['ls']})])]], {**TOOL, 'yes': ['execute']},
                            profile='cli')
        self.assertEqual(self.kit['kit_execute'].calls, [])

    def test_yes_does_not_lift_a_deny_rule_or_an_always_ask_address(self):
        self.db.rules.add('tool', 'deny', tool='kit_network')
        (settled,), _stored, _items = self.one([call('kit_network', self.NETWORK_CALL)], {**TOOL, 'yes': ['network']},
                                               'cli')
        self.assertEqual(settled.code, 'deny')
        (settled,), _stored, _items = self.one([call('kit_site', {'url': 'http://127.0.0.1/'})],
                                               {**TOOL, 'yes': ['network']}, 'cli')
        self.assertEqual(settled.code, 'nobody')
        task_id = self.run_script(self.asking_script([call('kit_site', {'url': 'http://127.0.0.1/'})]),
                                  {**TOOL, 'yes': ['network'], 'canAnswer': True}, profile='cli',
                                  state=rec.AUTH_REQUIRED)
        self.assertTrue(self.asked(task_id)[0]['metadata'][TUREEN]['alwaysAsk'])

    def test_the_typed_call_is_the_record_s_own_and_no_other(self):
        # A `tool` run's record names its call; a call the kind makes beside it is not typed, nor is the same tool
        # with other arguments.
        record = {'kind': 'tool', 'name': 'kit_network', 'arguments': self.NETWORK_CALL}
        settled, stored, _items = self.one([call('kit_network', self.NETWORK_CALL),
                                            call('kit_network', {'url': 'https://example.net'}),
                                            call('kit_paid', {'prompt': 'p'})], record, 'cli')
        self.assertEqual([(one.ending, one.code) for one in settled],
                         [('ok', None), ('refused', 'nobody'), ('refused', 'nobody')])
        self.assertEqual(stored[0][2]['allowedBy'], 'typed')
        self.assertEqual(self.db.runs.get_run(self.db.runs.list_runs()[0][0]['id'])['request']['typed'], True)
        # The one call: the same call made again in the run, in the same reply or a later one, is not typed.
        settled, _stored, _items = self.one([call('kit_network', self.NETWORK_CALL)] * 2, record, 'cli')
        self.assertEqual([(one.ending, one.code) for one in settled], [('ok', None), ('refused', 'nobody')])
        self.run_script([[self.calling([call('kit_network', self.NETWORK_CALL)]),
                          self.calling([call('kit_network', self.NETWORK_CALL)])]], record, profile='cli')
        self.assertEqual([[one.code for one in batch] for batch in self.settled[-2:]], [[None], ['nobody']])
        # The same record of another kind, or from another profile, is not marked.
        for profile in ('tab', 'mcp', 'agent'):
            with self.subTest(profile=profile), patch.dict(executor_module.APPROVERS, {profile: False}), \
                    self.no_window():
                (settled,), _stored, _items = self.one([call('kit_network', self.NETWORK_CALL)], record, profile)
                self.assertEqual(settled.code, 'nobody')
        chat = {'kind': 'chat', 'target': rec.target('a41d', 'one')}
        (settled,), _stored, _items = self.one([call('kit_network', self.NETWORK_CALL)], chat, 'cli')
        self.assertEqual(settled.code, 'nobody')

    def test_a_typed_call_still_meets_the_cost_budget(self):
        self.db.settings.set('limits.cost_budget', 1.0)
        record = {'kind': 'tool', 'name': 'kit_priced', 'arguments': {'cost': 0.6}}
        priced = call('kit_priced', {'cost': 0.6})
        self.run_script([[self.calling([priced, priced]), self.calling([priced])]], record, profile='cli')
        first, second = self.settled
        # The first like call is the typed one; the next is a read, which the setting lets run.
        self.assertEqual([(one.ending, one.metadata.get('allowedBy')) for one in first],
                         [('ok', 'typed'), ('ok', 'setting')])
        (over,) = second
        self.assertEqual((over.ending, over.code, over.metadata['limit']), ('refused', 'limit', 'limits.cost_budget'))
        self.assertEqual(len(self.kit['kit_priced'].calls), 2)


class LimitTests(ExecutorCase):
    """The limits with nobody to ask (the `cli` profile): the call that reaches one, and every call after it in its
    reply, is refused at once, and the round tells the kind to finish."""

    def test_calls_up_to_the_limit_run_and_the_next_is_refused_across_replies(self):
        self.db.settings.set('limits.max_tool_calls', 2)
        reads = [call('kit_read', {'key': str(n)}) for n in range(2)]
        task_id = self.run_script([[self.calling([call('kit_network', {'url': 'https://example.org'}), reads[0]]),
                                    self.calling([reads[1], call('kit_read', {'key': 'x'})])]], profile='cli')
        first, second = self.settled
        self.assertEqual([(one.ending, one.code) for one in first], [('refused', 'nobody'), ('ok', None)])
        self.assertEqual([(one.ending, one.code) for one in second], [('ok', None), ('refused', 'limit')])
        self.assertEqual(second[1].content, 'The run has reached its limit of tool calls, so kit_read was not run.')
        self.assertEqual(second[1].metadata['limit'], 'limits.max_tool_calls')
        self.assertEqual([one.limit for one in self.rounds], [None, {'key': 'limits.max_tool_calls', 'value': 2}])
        self.assertEqual(len(self.kit['kit_read'].calls), 2)
        self.assertEqual([m['ending'] for _i, _c, m in self.results(task_id)], ['refused', 'ok', 'ok', 'refused'])

    def test_the_count_of_one_reply_includes_the_calls_before_it(self):
        self.db.settings.set('limits.max_tool_calls', 2)
        settled, _stored, _items = self.one([call('kit_read', {'key': str(n)}) for n in range(4)], profile='cli')
        self.assertEqual([one.ending for one in settled], ['ok', 'ok', 'refused', 'refused'])
        self.assertEqual([one.code for one in settled[2:]], ['limit', 'limit'])

    def test_the_count_carries_across_stretches(self):
        self.db.settings.set('limits.max_tool_calls', 2)
        task_id = self.run_script([[self.calling([call('kit_read', {'key': 'a'}), call('kit_read', {'key': 'b'})]),
                                    asking((ev.QUESTION, 'More?'))],
                                   [self.calling([call('kit_read', {'key': 'c'})])]], state=rec.INPUT_REQUIRED,
                                  profile='cli')
        asked = self.stored(task_id)[-1][1]['outcome']['interrupts']
        self.engine.send(answer(task_id, [ev.resume_entry(asked[0]['id'])]))
        self.reach(task_id, rec.COMPLETED)
        self.assertEqual([[one.ending for one in batch] for batch in self.settled], [['ok', 'ok'], ['refused']])
        self.assertEqual(self.settled[1][0].code, 'limit')

    def test_calls_run_until_the_cost_passes_the_budget(self):
        self.db.settings.set('limits.cost_budget', 1.0)
        task_id = self.run_script([[self.calling([call('kit_priced', {'cost': 0.6}), call('kit_priced', {'cost': 0.6})]),
                                    self.calling([call('kit_priced', {'cost': 0.1})])]], profile='cli')
        first, second = self.settled
        self.assertEqual([one.ending for one in first], ['ok', 'ok'])
        self.assertEqual(first[0].metadata['cost'], {'amount': 0.6, 'currency': 'USD'})
        (over,) = second
        self.assertEqual((over.ending, over.code, over.metadata['limit']), ('refused', 'limit', 'limits.cost_budget'))
        self.assertEqual(over.content, 'The run has reached its cost budget, so kit_priced was not run.')
        self.assertEqual(len(self.kit['kit_priced'].calls), 2)
        self.assertWellFormed(task_id)


class ParallelTests(ExecutorCase):
    def test_two_at_a_time_and_results_in_the_order_of_the_calls(self):
        held = self.kit['kit_held']
        self.db.settings.set('limits.parallel_tool_calls', 2)
        calls = [call('kit_held', {'key': key}, f'h-{key}') for key in 'abc']
        task_id = self.run_script([[self.calling(calls)]], state=rec.WORKING)
        self.assertTrue(held.entered['a'].wait(WAIT) and held.entered['b'].wait(WAIT))
        # The proof is the journal and the order below; these two looks at an instant are extras.
        self.assertFalse(held.entered['c'].is_set())
        held.released['b'].set()  # the later call ends first
        self.assertTrue(held.entered['c'].wait(WAIT))
        held.released['c'].set()
        until(lambda: ('leave', 'c') in held.journal)
        # The first call is still running: no result is in the log, though the two after it have ended.
        self.assertNotIn(ev.TOOL_CALL_RESULT, self.types(task_id))
        held.released['a'].set()
        self.reach(task_id, rec.COMPLETED)
        self.assertEqual(set(held.journal[:2]), {('enter', 'a'), ('enter', 'b')})
        self.assertEqual(held.journal[2:], [('leave', 'b'), ('enter', 'c'), ('leave', 'c'), ('leave', 'a')])
        self.assertEqual(held.most, 2)
        (settled,) = self.settled
        self.assertEqual([one.model_id for one in settled], ['h-a', 'h-b', 'h-c'])
        self.assertEqual([one.content for one in settled], [f'done {k}\n{{"key":"{k}"}}' for k in 'abc'])
        # The log holds the results in the order of the calls, though b and c ended before a.
        self.assertEqual([call_id for call_id, _c, _m in self.results(task_id)], [one.call_id for one in settled])
        self.assertEqual([event['toolCallId'] for event in self.starts(task_id)], [one.call_id for one in settled])


class IdTests(ExecutorCase):
    def test_every_call_gets_an_id_of_the_log_s_own_and_the_model_s_id_is_kept_beside_it(self):
        def reply(message_id):
            def action(context):
                context.emit(ev.text_message_start(message_id))
                context.emit(ev.text_message_end(message_id))
            return action
        context_id = str(uuid.uuid4())
        # Models give `call_0` again in every reply and every turn; that does no harm.
        first_run = self.run_script([[reply('reply-1'), self.calling([call('kit_read', {'key': 'a'}, 'call_0'),
                                                                      call('kit_read', {'key': 'b'}),
                                                                      call('kit_read', {'key': 'c'}, 'call_0')],
                                                                     parent='reply-1'),
                                      reply('reply-2'), self.calling([call('kit_read', {'key': 'd'}, 'call_0')],
                                                                     parent='reply-2')]], context_id=context_id)
        second_run = self.run_script([[reply('reply-3'), self.calling([call('kit_read', {'key': 'e'}, 'call_0')],
                                                                      parent='reply-3')]], context_id=context_id)
        settled = [one for batch in self.settled for one in batch]
        self.assertEqual([one.model_id for one in settled], ['call_0', None, 'call_0', 'call_0', 'call_0'])
        ids = [one.call_id for one in settled]
        self.assertEqual(len(set(ids)), 5)
        self.assertNotIn('call_0', ids)
        logged = [*self.results(first_run), *self.results(second_run)]
        self.assertEqual([call_id for call_id, _c, _m in logged], ids)
        starts = self.starts(first_run) + self.starts(second_run)
        self.assertEqual([ours(event).get('call', {}).get('id') for event in starts],
                         ['call_0', None, 'call_0', 'call_0', 'call_0'])
        # The derived rows: each reply holds its calls under the log's ids, then the results follow.
        rows = self.db.runs.context_messages(context_id)
        held = {row['uid']: [one['id'] for one in row['tool_calls'] or []] for row in rows if row['role'] == 'assistant'}
        self.assertEqual(held, {'reply-1': ids[:3], 'reply-2': ids[3:4], 'reply-3': ids[4:]})
        self.assertEqual([row['tool_call_id'] for row in rows if row['role'] == 'tool'], ids)
        # The chat's context, built from the session, answers the provider with the model's own ids, turn by turn.
        from src.chat_run import context_of
        said, _retrieval = context_of(self.db.runs.context_details(context_id))
        sent = [message for message in said if message['role'] in ('assistant', 'tool')]
        self.assertEqual([[one.get('id') for one in m.get('tool_calls', [])] for m in sent if m['role'] == 'assistant'],
                         [['call_0', None, 'call_0'], ['call_0'], ['call_0']])
        self.assertEqual([m.get('tool_call_id') for m in sent if m['role'] == 'tool'],
                         ['call_0', None, 'call_0', 'call_0', 'call_0'])

    def test_calls_written_in_the_log_are_settled_from_it(self):
        found = []

        def action(context):
            tools = self.runtime.context.tools.tool_set(self.kit)
            self.executor.write_calls(context, [call('kit_read', {'key': 'a'}, 'r1'), call('kit_raise', {}, 'r2')])
            found.append(self.executor.open_calls(context))
            self.settled.append(self.executor.settle(context, tools, found[-1]).settled)
            found.append(self.executor.open_calls(context))
        with self.assertLogs('src.tools.executor', 'WARNING'):
            self.run_script([[action]])
        self.assertEqual([(one.model_id, one.name, one.arguments) for one in found[0]],
                         [('r1', 'kit_read', '{"key": "a"}'), ('r2', 'kit_raise', '{}')])
        self.assertEqual([one.model_id for one in self.settled[0]], ['r1', 'r2'])
        self.assertEqual([one.ending for one in self.settled[0]], ['ok', 'error'])
        self.assertEqual(found[1], [])


class ProfileTests(ExecutorCase):
    def test_the_profile_is_the_sender_s_and_survives_a_restart(self):
        for profile in ('tab', 'cli', 'mcp', 'agent'):
            with self.subTest(profile=profile):
                seen = []
                task_id = self.run_script([[lambda c: seen.append(c.profile), asking((ev.QUESTION, 'More?'))],
                                           [lambda c: seen.append(c.profile)]], profile=profile,
                                          state=rec.INPUT_REQUIRED)
                self.assertEqual(self.db.runs.get_run(task_id)['request']['profile'], profile)
                started = self.stored(task_id)[0][1]
                self.assertEqual(ev.read_forwarded(started['input'])[1]['profile'], profile)
                self.restart()
                asked = self.stored(task_id)[-1][1]['outcome']['interrupts']
                self.engine.send(answer(task_id, [ev.resume_entry(asked[0]['id'])]))
                self.reach(task_id, rec.COMPLETED)
                self.assertEqual(seen, [profile, profile])

    def test_a_command_s_connection_starts_runs_from_the_cli_profile(self):
        engine = getattr(self.engine, 'inner', self.engine)
        folder = tempfile.mkdtemp(prefix='tc')
        self.addCleanup(shutil.rmtree, folder, True)
        path = os.path.join(folder, 's')
        server = Server(path, EngineService(engine, f'unix:{path}', '0.0-test'), marks=lambda _sock: False).start()
        self.addCleanup(server.stop)
        client = EngineClient(Connection.open(path, hello('test', '0', 'command')), profile='cli')
        self.addCleanup(client.close)
        seen, context_id = [], str(uuid.uuid4())
        self.kinds['tool'].script(context_id, [[lambda c: seen.append(c.profile)]])
        task = client.send(rec.send_params(user('Go', context_id), TOOL))
        self.reach(task['id'], rec.COMPLETED)
        self.assertEqual((seen, self.db.runs.get_run(task['id'])['request']['profile']), (['cli'], 'cli'))

    def test_a_client_cannot_set_the_profile(self):
        context_id = str(uuid.uuid4())
        self.kinds['tool'].script(context_id, [[]])
        sent = {'message': user('Go', context_id), 'configuration': {'returnImmediately': True},
                'metadata': {rec.EXT: {**TOOL, 'profile': 'agent'}}}
        with self.assertRaises(EngineError):
            self.engine.send(sent)
        with self.assertRaises(rec.InvalidRequest):
            rec.check_request({**TOOL, 'profile': 'agent'})
        self.assertEqual(rec.profile_of(TOOL), 'tab')  # a run kept before profiles were
        self.assertEqual(rec.check_request({**TOOL, 'profile': 'agent'}, from_client=False)['profile'], 'agent')


NETWORK_CALL = {'url': 'https://example.org'}
OPTIONS = ['allow_once', 'allow_run', 'allow_always', 'reject_once', 'reject_always']


class AskTests(ExecutorCase):
    """A call the policy asks about: the interrupt, each answer, and what the model then reads."""

    def test_a_call_asked_about_waits_with_its_question_and_runs_once_allowed(self):
        task_id = self.run_script(self.asking_script([call('kit_network', NETWORK_CALL, 'n1')]),
                                  state=rec.AUTH_REQUIRED)
        (first,) = self.rounds
        self.assertEqual((first.settled, [one.model_id for one in first.waiting]), ([], ['n1']))
        call_id = first.waiting[0].call_id
        (item,) = self.asked(task_id)
        self.assertEqual((item['reason'], item['toolCallId'], item['message']),
                         (ev.APPROVAL, call_id, 'Allow Fetch to run?'))
        self.assertIn('expiresAt', item)
        ours_ = item['metadata'][TUREEN]
        self.assertEqual([(o['optionId'], o['name'], o['kind']) for o in ours_['options']],
                         [('allow_once', 'Allow Once', 'allow_once'), ('allow_run', 'Allow for This Run', 'allow_always'),
                          ('allow_always', 'Always Allow', 'allow_always'), ('reject_once', 'No', 'reject_once'),
                          ('reject_always', 'Never Allow', 'reject_always')])
        self.assertEqual(item['responseSchema'], ev.approval_schema(ours_['options']))
        # The facts a later stretch takes the answer up by, beside the risk and the options.
        self.assertEqual({key: value for key, value in ours_.items() if key != 'options'},
                         {'asker': 'executor', 'risk': 'network', 'tool': 'kit_network', 'alwaysAsk': False,
                          'source': 'kit'})
        self.assertEqual(self.task(task_id)['status']['message']['parts'][0]['text'], 'Allow Fetch to run?')
        # The reader: the call waits for its approval, and the interrupt is an item of its own.
        (folded,) = self.interrupts(task_id)
        self.assertEqual(folded['fields']['metadata'], ours_)  # the interrupt's metadata whole
        (waiting,) = self.items(task_id)
        self.assertEqual((waiting['fields']['state'], waiting['fields']['interrupt']), (rd.CALL_APPROVAL, folded['id']))
        self.assertEqual((folded['fields']['state'], folded['fields']['toolCallId']), (rd.OPEN, call_id))
        self.assertEqual(self.kit['kit_network'].calls, [])
        self.respond(task_id, 'allow_once')
        self.reach(task_id, rec.COMPLETED)
        self.assertEqual(self.kit['kit_network'].calls, [NETWORK_CALL])
        (result,) = self.results(task_id)
        self.assertEqual(result[0], call_id)  # the original call, not written again
        self.assertEqual(len(self.starts(task_id)), 1)
        self.assertEqual({key: result[2][key] for key in ('ending', 'allowedBy', 'answer', 'risk')},
                         {'ending': 'ok', 'allowedBy': 'answer', 'answer': 'allow_once', 'risk': 'network'})
        (resumed,) = self.resumed
        self.assertEqual(([one.model_id for one in resumed.settled], resumed.waiting, resumed.ask, resumed.limit,
                          resumed.unanswered), (['n1'], [], None, None, False))
        (done,) = self.items(task_id)
        self.assertEqual((done['fields']['state'], done['fields']['ending']), (rd.CALL_ANSWERED, 'ok'))
        self.assertEqual(self.interrupts(task_id)[0]['fields']['state'], ev.RESOLVED)
        self.assertEqual(self.rule_rows(), [])

    def test_allowed_for_this_run_covers_the_same_tool_and_not_another(self):
        later = [call('kit_network', {'url': 'https://example.org/2'}, 'n2'), call('kit_paid', {'prompt': 'p'}, 'p1')]
        task_id = self.run_script([[self.calling([call('kit_network', NETWORK_CALL, 'n1')])],
                                   [self.resuming(), self.calling(later)], [self.resuming()]],
                                  state=rec.AUTH_REQUIRED)
        self.respond(task_id, 'allow_run')
        until(lambda: len(self.rounds) == 3, message='The second reply was not settled')
        self.reach(task_id, rec.AUTH_REQUIRED)
        covered, = self.rounds[2].settled
        self.assertEqual((covered.model_id, covered.metadata['allowedBy']), ('n2', 'answer'))
        (asked,) = self.asked(task_id)
        self.assertEqual(asked['metadata'][TUREEN]['tool'], 'kit_paid')
        self.respond(task_id, 'reject_once')
        self.reach(task_id, rec.COMPLETED)
        self.assertEqual([m.get('allowedBy') for _i, _c, m in self.results(task_id)], ['answer', 'answer', None])
        self.assertEqual(len(self.kit['kit_network'].calls), 2)
        self.assertEqual(self.rule_rows(), [])  # kept in the run's log, never in a table

    def test_always_allow_writes_a_tool_rule_that_lets_the_next_call_through(self):
        choose = call('kit_choose', {'prompt': 'p', 'paid': True, 'host': 'a41d'})
        task_id = self.run_script(self.asking_script([choose]), state=rec.AUTH_REQUIRED)
        (item,) = self.asked(task_id)
        self.assertEqual(item['message'], 'Allow Choose to use m on Local?')
        self.assertEqual({key: item['metadata'][TUREEN].get(key) for key in ('risk', 'hostId', 'model', 'site')},
                         {'risk': 'paid', 'hostId': 'a41d', 'model': 'm', 'site': None})
        self.respond(task_id, 'allow_always')
        self.reach(task_id, rec.COMPLETED)
        self.assertEqual(self.rule_rows(), [{'kind': 'tool', 'effect': 'allow', 'profile': '', 'tool': 'kit_choose',
                                             'host_id': 'a41d', 'model': 'm', 'server_id': None, 'prefix': None,
                                             'site': None, 'added_by': 'approval', 'added_ref': task_id,
                                             'added_profile': 'tab'}])
        (rule,) = self.db.rules.rules()
        self.assertIsNone(rule['last_used_at'])
        self.assertEqual(self.results(task_id)[0][2]['answer'], 'allow_always')
        # The next run's call is let through by the rule, unasked.
        (settled,), _stored, _items = self.one([choose])
        self.assertEqual((settled.ending, settled.metadata['allowedBy']), ('ok', 'rule'))
        self.assertIsNotNone(self.db.rules.get(rule['id'])['last_used_at'])

    def test_always_allow_this_site_writes_a_site_rule(self):
        task_id = self.run_script(self.asking_script([call('kit_site', {'url': 'https://Example.org/x'})]),
                                  state=rec.AUTH_REQUIRED)
        (item,) = self.asked(task_id)
        self.assertEqual(item['message'], 'Allow Visit to reach example.org?')
        options = item['metadata'][TUREEN]['options']
        self.assertEqual([(o['optionId'], o['name']) for o in options],
                         [('allow_once', 'Allow Once'), ('allow_run', 'Allow for This Run'),
                          ('allow_site', 'Always Allow This Site'), ('reject_once', 'No'), ('reject_always', 'Never Allow')])
        self.assertEqual(item['metadata'][TUREEN]['site'], 'example.org')
        self.respond(task_id, 'allow_site')
        self.reach(task_id, rec.COMPLETED)
        self.assertEqual(self.rule_rows(), [{'kind': 'site', 'effect': 'allow', 'profile': '', 'tool': 'kit_site',
                                             'host_id': None, 'model': None, 'server_id': None, 'prefix': None,
                                             'site': 'example.org', 'added_by': 'approval', 'added_ref': task_id,
                                             'added_profile': 'tab'}])
        self.assertEqual(self.results(task_id)[0][2]['site'], 'example.org')
        # The rule covers that site only.
        task_id = self.run_script([[self.calling([call('kit_site', {'url': 'https://example.org/y'}),
                                                  call('kit_site', {'url': 'https://other.org/'})])]],
                                  state=rec.AUTH_REQUIRED)
        self.assertEqual([(one.ending, one.metadata['allowedBy']) for one in self.rounds[-1].settled], [('ok', 'rule')])
        self.assertEqual(self.asked(task_id)[0]['metadata'][TUREEN]['site'], 'other.org')
        self.engine.cancel_task({'id': task_id})

    def test_no_with_a_message_is_a_refusal_the_model_reads(self):
        task_id = self.run_script(self.asking_script([call('kit_network', NETWORK_CALL)]), state=rec.AUTH_REQUIRED)
        self.respond(task_id, ('reject_once', 'Use the cache instead.'))
        self.reach(task_id, rec.COMPLETED)
        ((_call_id, words, metadata),) = self.results(task_id)
        self.assertEqual(words, 'The user did not allow the call to kit_network, so it was not run. They said: '
                                'Use the cache instead.')
        self.assertEqual({key: metadata.get(key) for key in ('ending', 'code', 'answer', 'allowedBy')},
                         {'ending': 'refused', 'code': 'rejected', 'answer': 'reject_once', 'allowedBy': None})
        self.assertEqual(self.kit['kit_network'].calls, [])
        self.assertEqual(self.rule_rows(), [])
        self.assertEqual(self.items(task_id)[0]['fields']['ending'], 'refused')
        # Without a message, the refusal alone.
        task_id = self.run_script(self.asking_script([call('kit_network', NETWORK_CALL)]), state=rec.AUTH_REQUIRED)
        self.respond(task_id, 'reject_once')
        self.reach(task_id, rec.COMPLETED)
        self.assertEqual(self.results(task_id)[0][1], 'The user did not allow the call to kit_network, so it was not '
                                                      'run.')

    def test_never_writes_a_deny_rule_of_the_shape_always_would_have(self):
        cases = {'tool': (call('kit_choose', {'prompt': 'p', 'paid': True, 'host': 'a41d'}),
                          {'kind': 'tool', 'tool': 'kit_choose', 'host_id': 'a41d', 'model': 'm', 'site': None}),
                 'site': (call('kit_site', {'url': 'https://example.org/'}),
                          {'kind': 'site', 'tool': 'kit_site', 'host_id': None, 'model': None, 'site': 'example.org'})}
        for shape, (made, named) in cases.items():
            with self.subTest(shape=shape):
                task_id = self.run_script(self.asking_script([made]), state=rec.AUTH_REQUIRED)
                self.respond(task_id, 'reject_always')
                self.reach(task_id, rec.COMPLETED)
                self.assertEqual(self.results(task_id)[0][2]['code'], 'rejected')
                row = self.rule_rows()[-1]
                self.assertEqual(row, {'effect': 'deny', 'profile': '', 'server_id': None, 'prefix': None,
                                       'added_by': 'approval', 'added_ref': task_id, 'added_profile': 'tab', **named})
                # The next call of the same is refused by the rule, unasked.
                (settled,), _stored, _items = self.one([made])
                self.assertEqual((settled.ending, settled.code), ('refused', 'deny'))
        self.assertEqual(self.kit['kit_choose'].calls + self.kit['kit_site'].calls, [])

    def test_an_answer_in_the_mcp_profile_writes_a_rule_for_mcp_alone(self):
        self.window()
        task_id = self.run_script(self.asking_script([call('kit_network', NETWORK_CALL)]), profile='mcp',
                                  state=rec.AUTH_REQUIRED)
        self.respond(task_id, 'allow_always')
        self.reach(task_id, rec.COMPLETED)
        self.assertEqual(self.rule_rows(), [{'kind': 'tool', 'effect': 'allow', 'profile': 'mcp', 'tool': 'kit_network',
                                             'host_id': None, 'model': None, 'server_id': None, 'prefix': None,
                                             'site': None, 'added_by': 'approval', 'added_ref': task_id,
                                             'added_profile': 'mcp'}])
        # A rule for an outside client never covers the user's own work.
        task_id = self.run_script([[self.calling([call('kit_network', NETWORK_CALL)])]], state=rec.AUTH_REQUIRED)
        self.engine.cancel_task({'id': task_id})

    def test_two_calls_asked_in_one_reply_are_answered_together(self):
        task_id = self.run_script(self.asking_script([call('kit_network', NETWORK_CALL, 'n1'),
                                                      call('kit_paid', {'prompt': 'p'}, 'p1')]),
                                  state=rec.AUTH_REQUIRED)
        (first,) = self.rounds
        asked = self.asked(task_id)
        self.assertEqual([item['toolCallId'] for item in asked], [one.call_id for one in first.waiting])
        self.assertEqual([item['metadata'][TUREEN]['risk'] for item in asked], ['network', 'paid'])
        self.respond(task_id, 'allow_once', 'reject_once')
        self.reach(task_id, rec.COMPLETED)
        results = self.results(task_id)
        self.assertEqual([(call_id, m['ending']) for call_id, _c, m in results],
                         [(first.waiting[0].call_id, 'ok'), (first.waiting[1].call_id, 'refused')])
        (resumed,) = self.resumed
        self.assertEqual([(one.model_id, one.ending) for one in resumed.settled], [('n1', 'ok'), ('p1', 'refused')])
        self.assertEqual((self.kit['kit_network'].calls, self.kit['kit_paid'].calls), ([NETWORK_CALL], []))

    def test_a_call_that_needs_no_answer_runs_before_the_stretch_ends(self):
        task_id = self.run_script(self.asking_script([call('kit_read', {'key': 'a'}, 'r1'),
                                                      call('kit_network', NETWORK_CALL, 'n1')]),
                                  state=rec.AUTH_REQUIRED)
        (first,) = self.rounds
        self.assertEqual(([one.model_id for one in first.settled], [one.model_id for one in first.waiting]),
                         (['r1'], ['n1']))
        types = self.types(task_id)
        self.assertEqual(types[-2:], [ev.TOOL_CALL_RESULT, ev.RUN_FINISHED])  # written before the stretch ended
        self.respond(task_id, 'allow_once')
        self.reach(task_id, rec.COMPLETED)
        # The round comes back whole and in call order, the first read back from the log.
        (resumed,) = self.resumed
        self.assertEqual([one.model_id for one in resumed.settled], ['r1', 'n1'])
        self.assertEqual((resumed.settled[0].content, resumed.settled[0].metadata, resumed.settled[0].message_id),
                         (first.settled[0].content, first.settled[0].metadata, first.settled[0].message_id))
        self.assertEqual([call_id for call_id, _c, _m in self.results(task_id)],
                         [one.call_id for one in resumed.settled])

    def test_once_per_run_is_asked_once_across_stretches_and_a_restart(self):
        self.db.settings.set('approval.network', 'once_per_run')
        task_id = self.run_script([[self.calling([call('kit_network', NETWORK_CALL)])],
                                   [self.resuming(), self.calling([call('kit_network', {'url': 'https://a.org'})]),
                                    asking((ev.QUESTION, 'More?'))],
                                   [self.calling([call('kit_network', {'url': 'https://b.org'})])]],
                                  state=rec.AUTH_REQUIRED)
        self.respond(task_id, 'allow_once')
        self.reach(task_id, rec.INPUT_REQUIRED)
        self.restart()
        question = self.asked(task_id)[0]
        self.engine.send(answer(task_id, [ev.resume_entry(question['id'])]))
        self.reach(task_id, rec.COMPLETED)
        self.assertEqual([m['allowedBy'] for _i, _c, m in self.results(task_id)], ['answer'] * 3)
        approvals = [item for _s, event in self.stored(task_id) if event['type'] == ev.RUN_FINISHED
                     for item in (event['outcome'].get('interrupts') or []) if item['reason'] == ev.APPROVAL]
        self.assertEqual(len(approvals), 1)
        self.assertEqual(len(self.kit['kit_network'].calls), 3)

    def test_an_always_ask_call_is_offered_once_or_no_and_asked_every_time(self):
        self.db.settings.set('approval.network', 'never')
        rule = self.db.rules.add('site', 'allow', tool='kit_site', site='127.0.0.1')
        private = call('kit_site', {'url': 'http://127.0.0.1:8/'})
        task_id = self.run_script([[self.calling([private])], [self.resuming(), self.calling([private])],
                                   [self.resuming()]], state=rec.AUTH_REQUIRED)
        (item,) = self.asked(task_id)
        self.assertEqual([(o['optionId'], o['kind']) for o in item['metadata'][TUREEN]['options']],
                         [('allow_once', 'allow_once'), ('reject_once', 'reject_once')])
        self.assertTrue(item['metadata'][TUREEN]['alwaysAsk'])
        # An option it was not offered is refused by the engine, and changes nothing.
        with self.assertRaises(InvalidParamsError):
            self.respond(task_id, 'allow_always')
        self.respond(task_id, 'allow_once')
        until(lambda: len(self.rounds) == 3, message='The second reply was not settled')
        self.reach(task_id, rec.AUTH_REQUIRED)
        (again,) = self.asked(task_id)  # asked again, though it was allowed once and a site rule names it
        self.assertNotEqual(again['id'], item['id'])
        self.respond(task_id, 'reject_once')
        self.reach(task_id, rec.COMPLETED)
        self.assertEqual([m['ending'] for _i, _c, m in self.results(task_id)], ['ok', 'refused'])
        self.assertIsNone(self.db.rules.get(rule)['last_used_at'])


class OutsideClientTests(ExecutorCase):
    """An outside client's run (`mcp`), which cannot ask its own user (WP-136): it has somebody to ask while a person
    at a window can be asked, found as its calls are checked; its answer "for this run" is its session's."""

    def test_it_has_somebody_while_a_window_is_attached_or_a_notification_can_be_sent(self):
        inner = getattr(self.engine, 'inner', self.engine)
        with self.no_window():
            (settled,), _stored, _items = self.one([call('kit_network', NETWORK_CALL)], profile='mcp')
            self.assertEqual((settled.ending, settled.code), ('refused', 'nobody'))
        if self.engine is inner:  # in the socket mode the client is a window's
            self.assertFalse(inner.window_reachable())
            inner.teller = lambda: False
            self.assertFalse(inner.window_reachable())
            inner.teller = lambda: True
            self.assertTrue(inner.window_reachable())
            inner.teller = Mock(side_effect=RuntimeError('no bus'))
            self.assertFalse(inner.window_reachable())
            inner.teller = None
            self.window()
        self.assertTrue(inner.window_reachable())
        task_id = self.run_script(self.asking_script([call('kit_network', NETWORK_CALL)]), profile='mcp',
                                  state=rec.AUTH_REQUIRED)
        item, = self.asked(task_id)
        self.assertEqual([(option['optionId'], option['name']) for option in item['metadata'][ev.TUREEN]['options']],
                         [('allow_once', 'Allow Once'), ('allow_run', 'Allow for This Session'),
                          ('allow_always', 'Always Allow'), ('reject_once', 'No'), ('reject_always', 'Never Allow')])
        self.respond(task_id, 'allow_once')
        self.reach(task_id, rec.COMPLETED)
        self.assertEqual(self.results(task_id)[0][2]['allowedBy'], 'answer')

    def test_for_this_session_covers_the_session_s_later_runs_and_once_does_not(self):
        self.window()
        session, other = str(uuid.uuid4()), str(uuid.uuid4())
        task_id = self.run_script(self.asking_script([call('kit_network', NETWORK_CALL)]), profile='mcp',
                                  state=rec.AUTH_REQUIRED, context_id=session)
        self.respond(task_id, 'allow_run')
        self.reach(task_id, rec.COMPLETED)
        task_id = self.run_script([[self.calling([call('kit_network', NETWORK_CALL)])]], profile='mcp',
                                  context_id=session)
        self.assertEqual(self.results(task_id)[0][2]['allowedBy'], 'answer')
        # Another session is asked; there "once" covers nothing after.
        task_id = self.run_script(self.asking_script([call('kit_network', NETWORK_CALL)]), profile='mcp',
                                  state=rec.AUTH_REQUIRED, context_id=other)
        self.respond(task_id, 'allow_once')
        self.reach(task_id, rec.COMPLETED)
        task_id = self.run_script(self.asking_script([call('kit_network', NETWORK_CALL)]), profile='mcp',
                                  state=rec.AUTH_REQUIRED, context_id=other)
        self.engine.cancel_task({'id': task_id})
        # A tab's answer for its run stays its run's: a later run of its session is asked.
        tab = str(uuid.uuid4())
        task_id = self.run_script(self.asking_script([call('kit_network', NETWORK_CALL)]), state=rec.AUTH_REQUIRED,
                                  context_id=tab)
        self.respond(task_id, 'allow_run')
        self.reach(task_id, rec.COMPLETED)
        task_id = self.run_script(self.asking_script([call('kit_network', NETWORK_CALL)]), state=rec.AUTH_REQUIRED,
                                  context_id=tab)
        self.engine.cancel_task({'id': task_id})
        self.assertEqual(len(self.kit['kit_network'].calls), 4)
        self.assertEqual(self.rule_rows(), [])

    def test_never_writes_a_deny_rule_for_mcp_alone(self):
        self.window()
        task_id = self.run_script(self.asking_script([call('kit_network', NETWORK_CALL)]), profile='mcp',
                                  state=rec.AUTH_REQUIRED)
        self.respond(task_id, 'reject_always')
        self.reach(task_id, rec.COMPLETED)
        self.assertEqual([(row['effect'], row['profile']) for row in self.rule_rows()], [('deny', 'mcp')])
        (settled,), _stored, _items = self.one([call('kit_network', NETWORK_CALL)], profile='mcp')
        self.assertEqual((settled.ending, settled.code), ('refused', 'deny'))
        task_id = self.run_script([[self.calling([call('kit_network', NETWORK_CALL)])]], state=rec.AUTH_REQUIRED)
        self.engine.cancel_task({'id': task_id})
        self.assertEqual(self.kit['kit_network'].calls, [])

    def test_no_role_s_model_is_asked_of_a_window_for_it(self):
        self.window()
        self.db.settings.add_allowed_model('mcp')
        (settled,), _stored, _items = self.one([call('kit_roled')], profile='mcp')
        self.assertEqual((settled.ending, settled.code), ('error', 'risk'))
        self.assertEqual(self.kit['kit_roled'].models, [])


class RoleQuestionTests(ExecutorCase):
    """A call whose role has no model the run may use: asked which (`tureen:question`), once for the role in a round,
    the answer checked as it arrives and read back from the log for the rest of the run."""

    def choose(self, task_id, host_id, model, remember='run'):
        (item,) = self.asked(task_id)
        payload = {'hostId': host_id, 'model': model, 'remember': remember}
        return self.engine.send(answer(task_id, [ev.resume_entry(item['id'], payload=payload)]))

    def test_the_calls_of_a_role_wait_on_one_question_and_run_once_it_is_answered(self):
        calls = [call('kit_roled', {}, 'r1'), call('kit_read', {'key': 'a'}, 'k1'), call('kit_roled', {}, 'r2')]
        task_id = self.run_script([[self.calling(calls)], [self.resuming(), self.calling([call('kit_roled', {}, 'r3')])]],
                                  state=rec.INPUT_REQUIRED)
        (first,) = self.rounds
        self.assertEqual(([one.model_id for one in first.settled], [one.model_id for one in first.waiting]),
                         (['k1'], ['r1', 'r2']))
        (item,) = self.asked(task_id)
        facts = item['metadata'][TUREEN]
        self.assertEqual((item['reason'], item['toolCallId'], item['message']),
                         (ev.QUESTION, first.waiting[0].call_id, 'The role writer has no model. Choose one for Roled.'))
        self.assertEqual(facts, {'asker': 'executor', 'question': 'role', 'role': 'writer', 'roleKind': 'chat',
                                 'tool': 'kit_roled', 'calls': [one.call_id for one in first.waiting]})
        self.assertEqual(item['responseSchema'], executor_module.ROLE_SCHEMA)
        self.assertEqual(self.kit['kit_roled'].models, [])
        self.choose(task_id, 'a41d', 'm')
        self.reach(task_id, rec.COMPLETED)
        # Both waiting calls ran on the choice, and a later reply's call of the run with no question.
        self.assertEqual(self.kit['kit_roled'].models, [('a41d', 'm')] * 3)
        self.assertEqual([(one.model_id, one.ending) for one in self.rounds[1].settled],
                         [('r1', 'ok'), ('k1', 'ok'), ('r2', 'ok')])
        self.assertEqual([one.ending for one in self.rounds[2].settled], ['ok'])
        self.assertEqual(self.db.runs.get_session(self.task(task_id)['contextId'])['settings'], {})

    def test_a_choice_not_allowed_is_refused_in_words_and_nobody_to_ask_is_the_error(self):
        self.db.settings.remove_allowed_model('tab')
        self.db.settings.add_allowed_model('tab', 'a41d', 'm')
        task_id = self.run_script(self.asking_script([call('kit_roled', {}, 'r1')]), state=rec.INPUT_REQUIRED)
        self.choose(task_id, 'b52e', 'm', 'session')
        self.reach(task_id, rec.COMPLETED)
        (result,) = self.results(task_id)
        self.assertEqual((result[1], result[2]['ending'], result[2]['code']),
                         ('m on OpenRouter, chosen for the role writer, is not among the models this run may use. So '
                          'kit_roled was not run.', 'refused', 'model'))
        self.assertEqual(self.db.runs.get_session(self.task(task_id)['contextId'])['settings'], {})
        for profile in ('mcp', 'cli'):
            with self.subTest(profile=profile):
                self.db.settings.add_allowed_model(profile)
                settled, stored, _items = self.one([call('kit_roled')], profile=profile)
                self.assertEqual((settled[0].ending, settled[0].code, settled[0].content),
                                 ('error', 'risk', 'The role writer is not bound to a model this run may use.'))
        self.assertEqual(self.kit['kit_roled'].models, [])

    def test_a_question_walked_away_from_refuses_every_call_waiting_on_it_as_unanswered(self):
        task_id = self.run_script(self.asking_script([call('kit_roled', {}, 'r1'), call('kit_roled', {}, 'r2')]),
                                  state=rec.INPUT_REQUIRED)
        self.respond(task_id, None)
        self.reach(task_id, rec.COMPLETED)
        self.assertEqual([(one.ending, one.code) for one in self.rounds[-1].settled],
                         [('refused', 'unanswered'), ('refused', 'unanswered')])
        self.assertTrue(self.rounds[-1].unanswered)
        self.assertEqual(self.results(task_id)[0][1], 'Nobody chose a model for the role writer, so kit_roled was '
                                                       'not run.')


class RecheckTests(ExecutorCase):
    """Rules and lists are read live: an answer is taken up after the call is checked again."""

    def test_a_deny_rule_added_while_waiting_refuses_the_call_though_it_was_allowed(self):
        task_id = self.run_script(self.asking_script([call('kit_network', NETWORK_CALL)]), state=rec.AUTH_REQUIRED)
        rule = self.db.rules.add('tool', 'deny', tool='kit_network')
        self.respond(task_id, 'allow_always')
        self.reach(task_id, rec.COMPLETED)
        ((_call_id, _words, metadata),) = self.results(task_id)
        self.assertEqual((metadata['ending'], metadata['code']), ('refused', 'deny'))
        self.assertEqual(self.kit['kit_network'].calls, [])
        # The "always" is not written over the deny.
        self.assertEqual([(row['id'], row['effect']) for row in self.db.rules.rules()], [(rule, 'deny')])
        self.assertIsNotNone(self.db.rules.get(rule)['last_used_at'])

    def test_a_call_whose_risk_changed_while_waiting_is_asked_again(self):
        task_id = self.run_script(self.asking_script([call('kit_network', NETWORK_CALL)]), state=rec.AUTH_REQUIRED)
        (first,) = self.asked(task_id)
        self.kit['kit_network'].risk_class = PAID  # what the call would do is no longer what was asked about
        self.respond(task_id, 'allow_once')
        until(lambda: len(self.resumed) == 1, message='The answer was not taken up')
        self.reach(task_id, rec.AUTH_REQUIRED)
        (again,) = self.asked(task_id)
        self.assertNotEqual(again['id'], first['id'])
        self.assertEqual((again['toolCallId'], again['metadata'][TUREEN]['risk']), (first['toolCallId'], 'paid'))
        self.assertEqual(self.kit['kit_network'].calls, [])
        self.respond(task_id, 'allow_once')
        self.reach(task_id, rec.COMPLETED)
        ((call_id, _words, metadata),) = self.results(task_id)
        self.assertEqual((call_id, metadata['ending'], metadata['risk']), (first['toolCallId'], 'ok', 'paid'))
        self.assertEqual(len(self.starts(task_id)), 1)


class LimitAskTests(ExecutorCase):
    """A limit reached with somebody to ask: raise it, or finish here."""

    def reads(self, *keys):
        return [call('kit_read', {'key': key}, key) for key in keys]

    def test_a_limit_raised_lets_the_waiting_calls_run_and_is_counted_after_a_restart(self):
        self.db.settings.set('limits.max_tool_calls', 2)
        task_id = self.run_script([[self.calling(self.reads('a', 'b', 'c', 'd'))],
                                   [self.resuming(), asking((ev.QUESTION, 'More?'))],
                                   [self.calling(self.reads('e'))], [self.resuming()]], state=rec.INPUT_REQUIRED)
        (first,) = self.rounds
        self.assertEqual(([one.model_id for one in first.settled], [one.model_id for one in first.waiting]),
                         (['a', 'b'], ['c', 'd']))
        (item,) = self.asked(task_id)
        self.assertEqual((item['reason'], item.get('toolCallId'), item['message']),
                         (ev.LIMIT, None, 'This run has reached its limit of tool calls: 2. Allow 2 more?'))
        ours_ = item['metadata'][TUREEN]
        self.assertEqual([(o['optionId'], o['name'], o['kind']) for o in ours_['options']],
                         [(LIMIT_RAISE, 'Allow More', 'allow_once'), (LIMIT_FINISH, 'Finish Here', 'reject_once')])
        self.assertEqual(ours_['limit'], {'key': 'limits.max_tool_calls', 'value': 2, 'raised': 0, 'over': 1,
                                          'raise': 2})
        self.assertEqual(ours_['calls'], [one.call_id for one in first.waiting])
        self.assertEqual(self.task(task_id)['status']['state'], rec.INPUT_REQUIRED)
        # The reader: the limit is an interrupt item; the calls waiting on it wait closed, not for an approval.
        (folded,) = self.interrupts(task_id)
        self.assertEqual((folded['fields']['reason'], folded['fields']['state']), (ev.LIMIT, rd.OPEN))
        self.assertEqual(folded['fields']['metadata'], ours_)
        self.assertEqual([one['fields']['state'] for one in self.items(task_id)],
                         [rd.CALL_ANSWERED, rd.CALL_ANSWERED, rd.CALL_ENDED, rd.CALL_ENDED])
        self.respond(task_id, LIMIT_RAISE)
        self.reach(task_id, rec.INPUT_REQUIRED)
        until(lambda: len(self.resumed) == 1)
        self.assertEqual([one.model_id for one in self.resumed[0].settled], ['a', 'b', 'c', 'd'])
        self.assertIsNone(self.resumed[0].limit)
        self.restart()
        self.engine.send(answer(task_id, [ev.resume_entry(self.asked(task_id)[0]['id'])]))
        self.reach(task_id, rec.INPUT_REQUIRED)
        until(lambda: len(self.rounds) == 3)
        (limit,) = self.asked(task_id)  # the fifth is over the four the raise allows
        self.assertEqual(limit['metadata'][TUREEN]['limit']['raised'], 2)
        self.respond(task_id, LIMIT_FINISH)
        self.reach(task_id, rec.COMPLETED)
        last = self.resumed[-1]
        self.assertEqual(last.limit, {'key': 'limits.max_tool_calls', 'value': 2})
        self.assertEqual([(one.model_id, one.code) for one in last.settled], [('e', 'limit')])
        self.assertEqual([call_id for call_id, _c, _m in self.results(task_id)],
                         [one.call_id for one in self.resumed[0].settled] + [last.settled[0].call_id])
        self.assertEqual(len(self.kit['kit_read'].calls), 4)

    def test_a_limit_nobody_raises_refuses_the_waiting_calls_and_the_kind_is_told_to_finish(self):
        self.db.settings.set('limits.cost_budget', 1.0)
        for answered in (LIMIT_FINISH, None):
            with self.subTest(answered=answered):
                del self.resumed[:]
                # Every call of a reply is checked before any runs: the spend bites from the next reply.
                task_id = self.run_script([[self.calling([call('kit_priced', {'cost': 1.5})]),
                                            self.calling([call('kit_priced', {}, 'x'), call('kit_read', {'key': 'y'},
                                                                                            'y')])],
                                           [self.resuming()]], state=rec.INPUT_REQUIRED)
                (item,) = self.asked(task_id)
                # The raise is the budget again beyond what the run spent over it: 1.0 + 0.5.
                self.assertEqual(item['message'], 'This run has spent its budget of $1. Allow $1.50 more?')
                self.assertEqual(item['metadata'][TUREEN]['limit'], {'key': 'limits.cost_budget', 'value': 1.0,
                                                                      'raised': 0, 'over': 0.5, 'raise': 1.5})
                self.respond(task_id, answered)
                self.reach(task_id, rec.COMPLETED)
                (resumed,) = self.resumed
                self.assertEqual(resumed.limit, {'key': 'limits.cost_budget', 'value': 1.0})
                self.assertEqual([(one.model_id, one.code) for one in resumed.settled],
                                 [('x', 'limit'), ('y', 'limit')])
                self.assertEqual(resumed.settled[0].content, 'The run has reached its cost budget, so kit_priced was '
                                                             'not run.')
        self.assertEqual(len(self.kit['kit_priced'].calls), 2)

    def test_a_limit_with_nobody_to_ask_finishes_at_once(self):
        self.db.settings.set('limits.max_tool_calls', 1)
        settled, _stored, _items = self.one(self.reads('a', 'b', 'c'), profile='cli')
        self.assertEqual([(one.ending, one.code) for one in settled], [('ok', None), ('refused', 'limit'),
                                                                        ('refused', 'limit')])
        (made,) = self.rounds
        self.assertEqual((made.ask, made.waiting, made.limit), (None, [], {'key': 'limits.max_tool_calls', 'value': 1}))

    def test_calls_asked_about_and_a_limit_in_one_reply(self):
        self.db.settings.set('limits.max_tool_calls', 2)
        task_id = self.run_script(self.asking_script([call('kit_network', NETWORK_CALL, 'n'),
                                                      *self.reads('r1', 'r2', 'r3')]), state=rec.AUTH_REQUIRED)
        (first,) = self.rounds
        asked = self.asked(task_id)
        self.assertEqual([item['reason'] for item in asked], [ev.APPROVAL, ev.LIMIT])  # the limit's last
        # The call asked about holds its place: r1 is the second call, and r2 the third.
        self.assertEqual([one.model_id for one in first.waiting], ['n', 'r2', 'r3'])
        self.assertEqual(asked[1]['metadata'][TUREEN]['calls'], [one.call_id for one in first.waiting[1:]])
        self.respond(task_id, 'allow_once', LIMIT_RAISE)
        self.reach(task_id, rec.COMPLETED)
        (resumed,) = self.resumed
        self.assertEqual([(one.model_id, one.ending) for one in resumed.settled],
                         [('n', 'ok'), ('r1', 'ok'), ('r2', 'ok'), ('r3', 'ok')])
        ids = {one.model_id: one.call_id for one in resumed.settled}
        self.assertEqual([call_id for call_id, _c, _m in self.results(task_id)],
                         [ids['r1'], ids['n'], ids['r2'], ids['r3']])

    def test_an_approval_and_a_finish_of_the_limit_in_one_answer(self):
        self.db.settings.set('limits.max_tool_calls', 2)
        task_id = self.run_script(self.asking_script([call('kit_network', NETWORK_CALL, 'n'),
                                                      *self.reads('r1', 'r2')]), state=rec.AUTH_REQUIRED)
        self.respond(task_id, 'allow_once', LIMIT_FINISH)
        self.reach(task_id, rec.COMPLETED)
        (resumed,) = self.resumed
        self.assertEqual([(one.model_id, one.ending, one.code) for one in resumed.settled],
                         [('n', 'ok', None), ('r1', 'ok', None), ('r2', 'refused', 'limit')])
        self.assertEqual(resumed.limit, {'key': 'limits.max_tool_calls', 'value': 2})

    def test_a_limit_of_no_calls_asks_nothing_and_refuses_every_call(self):
        self.db.settings.set('limits.max_tool_calls', 0)
        settled, _stored, _items = self.one([call('kit_read', {'key': 'a'}), call('kit_network', NETWORK_CALL)])
        self.assertEqual([(one.ending, one.code) for one in settled], [('refused', 'limit'), ('refused', 'limit')])
        (made,) = self.rounds
        self.assertEqual((made.ask, made.waiting, made.limit), (None, [], {'key': 'limits.max_tool_calls', 'value': 0}))
        self.assertEqual(self.kit['kit_read'].calls + self.kit['kit_network'].calls, [])


class WaitTests(ExecutorCase):
    """Nobody answers, the person walks away, the run is stopped, and who may answer."""

    def test_an_approval_nobody_answers_is_refused_when_it_expires(self):
        self.db.settings.set('approval.wait_seconds', 1)
        task_id = self.run_script(self.asking_script([call('kit_network', NETWORK_CALL)]), state=rec.AUTH_REQUIRED)
        self.reach(task_id, rec.COMPLETED)
        ((_call_id, words, metadata),) = self.results(task_id)
        self.assertEqual(words, 'Nobody answered the request to run kit_network, so it was not run.')
        self.assertEqual((metadata['ending'], metadata['code']), ('refused', 'unanswered'))
        self.assertTrue(self.resumed[0].unanswered)
        self.assertEqual(self.interrupts(task_id)[0]['fields']['state'], ev.CANCELLED)
        self.assertEqual(self.kit['kit_network'].calls, [])

    def test_walking_away_is_a_refusal_that_says_nobody_answered(self):
        task_id = self.run_script(self.asking_script([call('kit_network', NETWORK_CALL)]), state=rec.AUTH_REQUIRED)
        self.respond(task_id, None)
        self.reach(task_id, rec.COMPLETED)
        self.assertEqual(self.results(task_id)[0][2]['code'], 'unanswered')
        self.assertTrue(self.resumed[0].unanswered)
        self.assertEqual(self.items(task_id)[0]['fields']['ending'], 'refused')

    def test_a_stop_while_waiting_cancels_the_run_and_the_engine_closes_the_call(self):
        task_id = self.run_script(self.asking_script([call('kit_network', NETWORK_CALL)]), state=rec.AUTH_REQUIRED)
        self.engine.cancel_task({'id': task_id})
        self.reach(task_id, rec.CANCELED)
        ((_call_id, _words, metadata),) = self.results(task_id)
        self.assertEqual((metadata['ending'], metadata['origin']), ('cancelled', 'engine'))
        self.assertEqual((self.resumed, self.kit['kit_network'].calls), ([], []))

    def test_a_marked_client_s_answer_is_refused_and_the_run_still_waits(self):
        task_id = self.run_script(self.asking_script([call('kit_network', NETWORK_CALL)]), state=rec.AUTH_REQUIRED)
        folder = tempfile.mkdtemp(prefix='tc')
        self.addCleanup(shutil.rmtree, folder, True)
        path = os.path.join(folder, 's')
        engine = getattr(self.engine, 'inner', self.engine)
        server = Server(path, EngineService(engine, f'unix:{path}', '0.0-test'), marks=lambda _sock: True).start()
        self.addCleanup(server.stop)
        marked = EngineClient(Connection.open(path, hello('test', '0', 'window')))
        self.addCleanup(marked.close)
        (item,) = self.asked(task_id)
        generation = int(self.task(task_id)['generation'])
        with self.assertRaises(ClientNotPermittedError):
            marked.send(answer(task_id, [ev.resume_entry(item['id'], payload={'optionId': 'allow_once'})],
                               generation))
        self.assertEqual((self.state(task_id), int(self.task(task_id)['generation'])), (rec.AUTH_REQUIRED, generation))
        self.respond(task_id, 'reject_once', generation=generation)
        self.reach(task_id, rec.COMPLETED)
        self.assertEqual(self.results(task_id)[0][2]['code'], 'rejected')

    def test_answered_and_abandoned_questions_in_one_answer(self):
        task_id = self.run_script(self.asking_script([call('kit_network', NETWORK_CALL, 'n'),
                                                      call('kit_paid', {'prompt': 'p'}, 'p')]), state=rec.AUTH_REQUIRED)
        self.respond(task_id, 'allow_once', None)
        self.reach(task_id, rec.COMPLETED)
        (resumed,) = self.resumed
        self.assertEqual([(one.model_id, one.ending, one.code) for one in resumed.settled],
                         [('n', 'ok', None), ('p', 'refused', 'unanswered')])
        self.assertTrue(resumed.unanswered)
        self.assertEqual([state for state in (item['fields']['state'] for item in self.interrupts(task_id))],
                         [ev.RESOLVED, ev.CANCELLED])

    def test_a_question_s_time_runs_from_when_it_is_put(self):
        # The approval is made once the round's tools have run, so its `expiresAt` counts from their end.
        self.db.settings.set('approval.wait_seconds', 30)
        held, ended = self.kit['kit_held'], []

        def release():
            held.entered['a'].wait(WAIT)
            threading.Event().wait(0.25)  # the tool runs a quarter of a second
            ended.append(time.time())
            held.released['a'].set()
        threading.Thread(target=release, daemon=True).start()
        task_id = self.run_script(self.asking_script([call('kit_network', NETWORK_CALL), call('kit_held', {'key': 'a'})]),
                                  state=rec.AUTH_REQUIRED)
        (item,) = self.asked(task_id)
        expires = datetime.fromisoformat(item['expiresAt'].replace('Z', '+00:00')).timestamp()
        self.assertGreaterEqual(expires, ended[0] + 30 - 0.01)
        self.engine.cancel_task({'id': task_id})
        self.reach(task_id, rec.CANCELED)


class CountTests(ExecutorCase):
    """A call asked about holds its place in the count of calls, and an answer that does not allow comes first."""

    def asked_with_a_limit(self):
        """18 calls made of 20; then a reply of two paid calls, asked about under once_per_run, and two reads."""
        self.db.settings.set('approval.paid', 'once_per_run')
        self.db.settings.set('limits.max_tool_calls', 20)
        made = [call('kit_read', {'key': str(n)}) for n in range(18)]
        reply = [call('kit_paid', {'prompt': 'a'}, 'A'), call('kit_paid', {'prompt': 'b'}, 'B'),
                 call('kit_read', {'key': 'c'}, 'C'), call('kit_read', {'key': 'd'}, 'D')]
        task_id = self.run_script([[self.calling(made), self.calling(reply)], [self.resuming()]],
                                  state=rec.AUTH_REQUIRED)
        # A and B hold the 19th and 20th places: C and D wait on the limit and do not run.
        self.assertEqual([one.model_id for one in self.rounds[1].waiting], ['A', 'B', 'C', 'D'])
        asked = self.asked(task_id)
        self.assertEqual([item['reason'] for item in asked], [ev.APPROVAL, ev.APPROVAL, ev.LIMIT])
        self.assertEqual(asked[2]['metadata'][TUREEN]['limit']['over'], 1)
        self.assertEqual(len(self.kit['kit_read'].calls), 18)
        return task_id

    def made(self, task_id):
        return sum(1 for _i, _c, metadata in self.results(task_id) if metadata.get('allowedBy'))

    def test_a_no_stands_and_the_count_stays_within_the_limit_when_the_limit_is_finished(self):
        task_id = self.asked_with_a_limit()
        self.restart()  # everything is read from the log
        self.respond(task_id, 'allow_once', 'reject_once', LIMIT_FINISH)
        self.reach(task_id, rec.COMPLETED)
        (resumed,) = self.resumed
        self.assertEqual([(one.model_id, one.ending, one.code) for one in resumed.settled],
                         [('A', 'ok', None), ('B', 'refused', 'rejected'), ('C', 'refused', 'limit'),
                          ('D', 'refused', 'limit')])
        self.assertEqual(self.kit['kit_paid'].calls, [{'prompt': 'a'}])
        self.assertEqual(self.made(task_id), 19)

    def test_a_no_stands_and_the_count_stays_within_the_limit_when_the_limit_is_raised(self):
        task_id = self.asked_with_a_limit()
        self.respond(task_id, 'allow_once', 'reject_once', LIMIT_RAISE)
        self.reach(task_id, rec.COMPLETED)
        (resumed,) = self.resumed
        # B's no is taken first: A's once_per_run answer never lets B through.
        self.assertEqual([(one.model_id, one.ending, one.code) for one in resumed.settled],
                         [('A', 'ok', None), ('B', 'refused', 'rejected'), ('C', 'ok', None), ('D', 'ok', None)])
        self.assertEqual(self.kit['kit_paid'].calls, [{'prompt': 'a'}])
        self.assertEqual(self.made(task_id), 21)  # within the 40 the raise allows

    def test_a_budget_passed_while_a_call_waited_loses_its_answer_and_the_raise_is_read_after_a_restart(self):
        self.db.settings.set('limits.cost_budget', 1.0)
        for asking_ in ('always', 'once_per_run'):
            with self.subTest(asking=asking_):
                self.db.settings.set('approval.network', asking_)
                del self.resumed[:], self.kit['kit_network'].calls[:]
                task_id = self.run_script([[self.calling([call('kit_network', NETWORK_CALL, 'n'),
                                                          call('kit_priced', {'cost': 1.5}, 'p')])],
                                           [self.resuming()]], state=rec.AUTH_REQUIRED)
                (approval,) = self.asked(task_id)
                self.respond(task_id, 'allow_once')
                until(lambda: len(self.resumed) == 1, message='The answer was not taken up')
                self.reach(task_id, rec.INPUT_REQUIRED)
                # The spend passed the budget while the call waited: it waits on the limit, its answer lost.
                (limit,) = self.asked(task_id)
                self.assertEqual((limit['reason'], limit['metadata'][TUREEN]['calls']),
                                 (ev.LIMIT, [approval['toolCallId']]))
                self.assertEqual(self.kit['kit_network'].calls, [])
                self.respond(task_id, LIMIT_RAISE)
                if asking_ == 'always':
                    # Asked again: no answer of the run covers it.
                    until(lambda: len(self.resumed) == 2, message='The raise was not taken up')
                    self.reach(task_id, rec.AUTH_REQUIRED)
                    (again,) = self.asked(task_id)
                    self.assertEqual((again['reason'], again['toolCallId']), (ev.APPROVAL, approval['toolCallId']))
                    self.restart()
                    self.respond(task_id, 'allow_once')
                # Under once_per_run the answer, though its call did not run then, stays an answer of the run.
                self.reach(task_id, rec.COMPLETED)
                last = self.resumed[-1]
                self.assertEqual([(one.model_id, one.ending, one.metadata.get('allowedBy')) for one in last.settled],
                                 [('n', 'ok', 'answer'), ('p', 'ok', 'setting')])
                self.assertIsNone(last.limit)
                self.assertEqual(self.kit['kit_network'].calls, [NETWORK_CALL])


class AnswerTests(ExecutorCase):
    """Several answers in one stretch, the rules they write, and taking them up twice."""

    def test_a_never_in_one_stretch_refuses_every_call_its_rule_matches(self):
        choose = call('kit_choose', {'prompt': 'p', 'paid': True, 'host': 'a41d'})
        expected = {('reject_always', 'allow_once'): [('refused', 'rejected'), ('refused', 'deny')],
                    ('allow_always', 'reject_always'): [('refused', 'deny'), ('refused', 'rejected')]}
        for answers, endings in expected.items():
            with self.subTest(answers=answers):
                for rule in self.db.rules.rules():
                    self.db.rules.remove(rule['id'])
                task_id = self.run_script(self.asking_script([choose, choose]), state=rec.AUTH_REQUIRED)
                self.respond(task_id, *answers)
                self.reach(task_id, rec.COMPLETED)
                self.assertEqual([(m['ending'], m['code']) for _i, _c, m in self.results(task_id)], endings)
                self.assertEqual([(row['kind'], row['effect']) for row in self.rule_rows()], [('tool', 'deny')])
        self.assertEqual(self.kit['kit_choose'].calls, [])

    def test_no_rule_is_written_for_a_call_no_longer_the_one_asked_about(self):
        self.db.settings.set('approval.paid', 'never')
        for option, ending in (('allow_always', 'ok'), ('reject_always', 'refused')):
            with self.subTest(option=option):
                self.kit['kit_network'].risk_class = NETWORK
                task_id = self.run_script(self.asking_script([call('kit_network', NETWORK_CALL)]),
                                          state=rec.AUTH_REQUIRED)
                self.kit['kit_network'].risk_class = PAID  # now a paid call, which the setting lets through
                self.respond(task_id, option)
                self.reach(task_id, rec.COMPLETED)
                self.assertEqual(self.results(task_id)[0][2]['ending'], ending)
                self.assertEqual(self.rule_rows(), [])

    def test_never_replaces_an_allow_and_always_never_replaces_a_deny(self):
        task_id = self.run_script(self.asking_script([call('kit_network', NETWORK_CALL)]), state=rec.AUTH_REQUIRED)
        allow = self.db.rules.add('tool', tool='kit_network')  # given while the call waits
        self.respond(task_id, 'reject_always')
        self.reach(task_id, rec.COMPLETED)
        self.assertEqual(self.results(task_id)[0][2]['code'], 'rejected')
        self.assertEqual([(row['id'], row['effect'], row['added_ref']) for row in self.db.rules.rules()],
                         [(allow, 'deny', task_id)])
        # An "always" whose check did not see the deny (as one written between the check and the rule) leaves it.
        rules = self.executor.rules
        with patch.object(rules, 'matching', return_value=[]), \
                self.assertLogs(type(rules).__module__, 'INFO') as logged:
            second = self.run_script(self.asking_script([call('kit_network', NETWORK_CALL)]),
                                     state=rec.AUTH_REQUIRED)
            self.respond(second, 'allow_always')
            self.reach(second, rec.COMPLETED)
        self.assertTrue(any('is not written' in line for line in logged.output))
        self.assertEqual(self.results(second)[0][2]['ending'], 'ok')
        self.assertEqual([(row['id'], row['effect'], row['added_ref']) for row in self.db.rules.rules()],
                         [(allow, 'deny', task_id)])

    def test_a_second_resume_in_the_same_stretch_runs_nothing_twice(self):
        task_id = self.run_script([[self.calling([call('kit_network', NETWORK_CALL, 'n'),
                                                  call('kit_network', {'url': 'https://a.org'}, 'm')])],
                                   [self.resuming(), self.resuming()]], state=rec.AUTH_REQUIRED)
        self.respond(task_id, 'allow_always', 'allow_once')
        self.reach(task_id, rec.COMPLETED)
        first, second = self.resumed
        self.assertEqual([(one.call_id, one.ending, one.message_id) for one in second.settled],
                         [(one.call_id, one.ending, one.message_id) for one in first.settled])
        self.assertEqual((second.ask, second.waiting), (None, []))
        self.assertEqual((len(self.kit['kit_network'].calls), len(self.results(task_id)), len(self.rule_rows())),
                         (2, 2, 1))


class OwnTests(ExecutorCase):
    """The executor takes up only the calls its own interrupts name."""

    def test_an_interrupt_the_kind_made_itself_is_left_to_the_kind(self):
        tools_set = []

        def both(context):
            own = context.tool_call('shell', {'command': 'ls'})
            made = self.executor.run_calls(context, self.runtime.context.tools.tool_set(self.kit),
                                           [call('kit_network', NETWORK_CALL, 'n1')])
            self.rounds.append(made)
            tools_set.append(own)
            # The kind's own question, though it keeps a tool's name as the executor's do, has not the executor's mark.
            return context.ask([*made.ask.interrupts, context.interrupt(ev.APPROVAL, 'Run ls?', own,
                                                                        metadata={'tool': 'shell'})])

        def after(context):
            made = self.executor.resume(context, self.runtime.context.tools.tool_set(self.kit))
            self.resumed.append(made)
            context.tool_result(tools_set[0], 'The kind answered its own call.')
        task_id = self.run_script([[both], [after]], state=rec.AUTH_REQUIRED)
        self.assertEqual(len(self.asked(task_id)), 2)
        self.respond(task_id, 'allow_once', 'allow_once')
        self.reach(task_id, rec.COMPLETED)
        (resumed,) = self.resumed
        self.assertEqual([one.model_id for one in resumed.settled], ['n1'])
        results = self.results(task_id)
        self.assertEqual([(call_id, words) for call_id, words, _m in results][1],
                         (tools_set[0], 'The kind answered its own call.'))
        self.assertEqual(results[0][2]['allowedBy'], 'answer')

    def test_calls_left_to_the_user_are_not_the_executor_s(self):
        # The engine ends a stretch one way: asking, or leaving calls to the user (`Pending`), never both at once.
        # Such calls are the kind's own: written with `context.tool_call`, never through the executor.
        def left(context):
            return context.pending([context.tool_call('get_weather', '{"city": "Leeds"}')])
        task_id = self.run_script([[left], [self.resuming()]], state=rec.INPUT_REQUIRED)
        (open_call,) = [event['toolCallId'] for event in self.starts(task_id)]
        result = ev.tool_message(str(uuid.uuid4()), open_call, '14°C, rain')
        self.engine.send(rec.send_params(rec.tool_results_message(str(uuid.uuid4()), task_id, [result])))
        self.reach(task_id, rec.COMPLETED)
        self.assertEqual(self.resumed, [None])


class WalkTests(ExecutorCase):
    """Walk-throughs 7 and 9 with the real executor in place of the script's call and answer."""

    def executor_walk(self, walk):
        """The walk's script, its call made by the executor in the first stretch and its result in the second."""
        script = kit.script_from(walk)
        first, second = script[0], script[1]
        index = next(i for i, action in enumerate(first)
                     if isinstance(action, Emit) and action.event['type'] == ev.TOOL_CALL_START)
        start, arguments = first[index].event, first[index + 1].event['delta']
        first[index:] = [self.calling([call(start['toolCallName'], json.loads(arguments), start['toolCallId'])],
                                      parent=start['parentMessageId'])]
        result = next(i for i, action in enumerate(second)
                      if isinstance(action, Emit) and action.event['type'] == ev.TOOL_CALL_RESULT)
        second[result] = self.resuming()
        return script

    @staticmethod
    def plain(events):
        """The events with what the walk leaves to the policy set aside: the question's words and options, and the
        metadata the executor writes on a call and its result."""
        made = json.loads(json.dumps(events))
        for item in made:
            event = item[1]
            if event['type'] in (ev.TOOL_CALL_START, ev.TOOL_CALL_RESULT):
                event.pop('metadata', None)
            if event['type'] == ev.RUN_FINISHED and event['outcome']['type'] == 'interrupt':
                for asked in event['outcome']['interrupts']:
                    asked.update(message='?', responseSchema='?', metadata='?')
        return made

    @staticmethod
    def plain_changes(changes):
        made = json.loads(json.dumps(changes))
        for item in made:
            said = item.get('statusUpdate', {}).get('status', {}).get('message')
            if said is not None:
                said['parts'] = '?'
        return made

    def test_walk_through_seven_with_the_real_executor(self):
        walk = kit.fresh(walks.approval())
        script = self.executor_walk(walk)
        script[0].insert(0, first := Gate())
        self.kinds['agent'].script(walk.thread_id, script)
        task_id = self.engine.send(walk.sent[0])['id']
        first.wait_reached()
        reader = Reader(self.engine, task_id)
        first.open()
        self.reach(task_id, rec.AUTH_REQUIRED)
        window, notification = [answering(self, task_id, params) for params in kit.sends(walk, task_id)]
        self.engine.send(window)
        # The notification answered against the same generation: refused, whichever came first on the wire.
        with self.assertRaises((TaskGenerationMismatchError, UnsupportedOperationError)):
            self.engine.send(notification)
        self.reach(task_id, rec.COMPLETED)
        reader.wait()
        self.assertEqual(normal(self.plain(reader.events())), normal(self.plain(walk.events)))
        self.assertEqual(normal(self.plain(self.stored(task_id))), normal(self.plain(walk.stored_events())))
        self.assertEqual(normal(self.plain_changes(self.changes(task_id))), normal(self.plain_changes(walk.changes)))
        self.assertWellFormed(task_id)
        # The question has every field the walk's has, and the facts beside its risk and options.
        (asked,) = next(event for _s, event in self.stored(task_id)
                        if event['type'] == ev.RUN_FINISHED)['outcome']['interrupts']
        (walked,) = next(event for _s, event in walk.events if event['type'] == ev.RUN_FINISHED)['outcome']['interrupts']
        self.assertEqual(set(asked), set(walked))
        self.assertEqual((asked['message'], asked['metadata'][TUREEN]['risk'], asked['metadata'][TUREEN]['tool']),
                         ('Allow Shell to run?', 'network', 'shell'))
        self.assertEqual(self.kit['shell'].calls, [{'command': 'git push origin main'}])

    def test_walk_through_nine_with_the_real_executor_and_a_real_restart(self):
        walk = kit.fresh(walks.restart_while_waiting())
        self.kinds['agent'].script(walk.thread_id, self.executor_walk(walk))
        task_id = self.engine.send(walk.sent[0])['id']
        self.reach(task_id, rec.AUTH_REQUIRED)
        (start,) = self.starts(task_id)
        self.restart()
        seen = self.task(task_id)
        for key in ('createdAt', 'updatedAt'):
            del seen[key]
        self.assertEqual(normal(self.plain_changes([{'statusUpdate': seen}])),
                         normal(self.plain_changes([{'statusUpdate': walk.task_seen}])))
        reader = Reader(self.engine, task_id, after=7)
        self.engine.send(answering(self, task_id, kit.sends(walk, task_id)[0]))
        self.reach(task_id, rec.COMPLETED)
        reader.wait()
        self.assertEqual(normal(self.plain(reader.events())), normal(self.plain(walk.after(7))))
        self.assertEqual(normal(self.plain(self.stored(task_id))), normal(self.plain(walk.stored_events())))
        self.assertEqual(normal(self.plain_changes(self.changes(task_id))), normal(self.plain_changes(walk.changes)))
        self.assertWellFormed(task_id)
        # The call ran after the restart, its result against the original id, and it was not written again.
        self.assertEqual(self.starts(task_id), [start])
        ((call_id, words, metadata),) = self.results(task_id)
        self.assertEqual((call_id, words, metadata['allowedBy']), (start['toolCallId'], 'Everything up-to-date',
                                                                   'answer'))
        self.assertEqual(self.kit['shell'].calls, [{'command': 'git push origin main'}])
        (resumed,) = self.resumed
        self.assertEqual([(one.call_id, one.model_id) for one in resumed.settled], [(start['toolCallId'], 'c4')])


class WorkedTests(unittest.TestCase):
    """The time a run has worked (WP-263), read from its log's own times, which the test writes: each stretch from
    its first event to its last, the one open now to the executor's clock; the wait between stretches not counted."""

    def rows(self):
        def row(stretch, at, event):
            return {'type': event['type'], 'event': event, 'at': at, 'stretch_id': stretch, 'content': None}
        options = [ev.permission_option(option, option, executor_module.LIMIT_KINDS[option])
                   for option in (LIMIT_RAISE, LIMIT_FINISH)]
        asked = ev.interrupt('l1', ev.LIMIT, 'Over.', options=options,
                             metadata={'asker': executor_module.ASKER, 'calls': [],
                                       'limit': {'key': 'limits.max_minutes', 'value': 1, 'raise': 1}})
        return [
            row('s1', 1000.0, {'type': ev.RUN_STARTED, 'input': {}}),
            row('s1', 1030.0, {'type': ev.STEP_STARTED, 'stepName': 'turn 1'}),
            row('s1', 1060.0, {'type': ev.RUN_FINISHED, 'outcome': {'type': 'interrupt', 'interrupts': [asked]}}),
            # An hour waiting for the person's answer, then the next stretch, open now.
            row('s2', 4660.0, {'type': ev.RUN_STARTED, 'input': {'resume': [
                ev.resume_entry('l1', payload={'optionId': LIMIT_RAISE})]}}),
            row('s2', 4670.0, {'type': ev.STEP_STARTED, 'stepName': 'turn 2'}),
        ]

    def executor(self, now):
        made = Executor.__new__(Executor)
        made.clock = lambda: now
        return made

    def test_two_stretches_are_counted_and_the_wait_between_them_is_not(self):
        found = Executor._fold(self.rows())
        self.assertEqual(found.stretches, {'s1': [1000.0, 1060.0], 's2': [4660.0, 4670.0]})
        self.assertEqual(found.raised_minutes, 1)
        open_now = SimpleNamespace(stretch_id='s2', settings={'limits.max_minutes': 1}, profile='tab')
        # The open stretch to the present: 60 seconds, and 30 more.
        self.assertEqual(self.executor(4690.0)._worked(open_now, found), 90.0)
        # A clock behind the last event counts the stretch to its last event.
        self.assertEqual(self.executor(4600.0)._worked(open_now, found), 70.0)
        # Read once the stretch has ended, from another one: each closed stretch to its last event.
        self.assertEqual(self.executor(9000.0)._worked(SimpleNamespace(stretch_id='s3'), found), 70.0)
        # With the raise, two minutes: reached at 120 seconds worked, due 30 seconds after 4690.
        self.assertIsNone(policy.time_limit(open_now.settings, 'tab', 90.0, found.raised_minutes))
        self.assertEqual(policy.time_limit(open_now.settings, 'tab', 120.0, found.raised_minutes).key,
                         'limits.max_minutes')
        later = self.executor(4690.0)
        later._read = lambda context: found
        self.assertEqual(later.time_due(open_now), 4720.0)
        self.assertIsNone(later.time_due(SimpleNamespace(stretch_id='s2', settings={}, profile='tab')))

    def test_with_no_limit_the_wait_reads_no_log(self):
        unlimited = self.executor(4690.0)
        unlimited._rows = Mock(side_effect=AssertionError('The log was read'))
        unlimited.runs = Mock()
        for settings in ({}, {'limits.max_minutes': None}):
            with self.subTest(settings=settings):
                self.assertIsNone(unlimited.time_due(SimpleNamespace(stretch_id='s2', settings=settings,
                                                                     profile='tab')))
        unlimited._rows.assert_not_called()
        unlimited.runs.read_events.assert_not_called()


class RiskTests(unittest.TestCase):
    def test_a_risk_names_a_host_and_a_model_or_neither(self):
        self.assertEqual(Risk(PAID, host_id='a41d', model='m'), Risk(PAID, False, None, 'a41d', 'm'))
        self.assertEqual((Risk(READ).host_id, Risk(READ).model), (None, None))
        for kwargs in ({'host_id': 'a41d'}, {'model': 'm'}, {'host_id': '', 'model': 'm'}, {'host_id': 'a', 'model': 3}):
            with self.subTest(**kwargs), self.assertRaises(ValueError):
                Risk(READ, **kwargs)


engine_modes.over_socket(globals(), EngineCase, {})


if __name__ == '__main__':
    unittest.main()
