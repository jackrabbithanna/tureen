"""The executor inside real runs: the scripted kind hands it a model reply's calls with the kit's tools, through the
engine, in process and over the socket. Every wait is on a gate or a condition; nothing waits on a sleep."""
import json
import os
import shutil
import tempfile
import threading
import unittest
import uuid
from unittest.mock import patch

import engine_modes
from engine_kind import WAIT, until
from src.engine import events as ev
from src.engine import reader as rd
from src.engine import records as rec
from src.engine.calls import EngineService
from src.engine.client import EngineClient
from src.engine.connection import Connection, hello
from src.engine.errors import EngineError
from src.engine.server import Server
from src.run_store import RunStoreError
from src.tools import PAID, READ, Risk, Tool, ToolResult
from src.tools import executor as executor_module
from src.tools.executor import APPROVERS, Executor
from test_engine import TOOL, EngineCase, answer, asking, user
from tool_kit import _object, kit_tools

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
           'cost infinite': {'cost': float('inf')}, 'elapsed': {'elapsed_seconds': '1'}, 'host': {'host': None}}

    def risk(self, args, ctx):
        return READ

    def run(self, args, ctx, cancel):
        result = ToolResult(summary='odd')
        for key, value in self.ODD[args['what']].items():
            setattr(result, key, value)
        return result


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
        self.kit = {tool.name: tool for tool in [*kit_tools(), Wrong(), Unsure(), Odd(), Held(['a', 'b', 'c'])]}
        self.settled: list = []
        super().setUp()

    def open(self):
        runtime = super().open()
        runtime.context.tools.register('kit', self.kit.values())
        return runtime

    @property
    def executor(self) -> Executor:
        return self.runtime.context.executor

    def calling(self, calls, parent=None):
        """An action that hands `calls` to the executor with every kit tool, and keeps what it settled."""
        def action(context):
            tools = self.runtime.context.tools.tool_set(self.kit)
            self.settled.append(self.executor.run_calls(context, tools, calls, parent))
        return action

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
        settled, stored, _items = self.one([call('kit_choose', {'prompt': 'p', 'paid': True, 'host': 'a41d'}),
                                            call('kit_choose', {'prompt': 'p', 'paid': True, 'host': 'a41d',
                                                                'model': 'other'})])
        self.assertEqual([(one.ending, one.code) for one in settled], [('ok', None), ('refused', 'approval')])
        self.assertEqual(stored[0][2]['allowedBy'], 'rule')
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

    def test_a_call_that_would_be_asked_about_is_refused_as_needing_approval(self):
        (settled,), (stored,), (item,) = self.one([call('kit_network', {'url': 'https://example.org'})])
        self.assertEqual((settled.ending, settled.code), ('refused', 'approval'))
        self.assertIn('needs the user', stored[1])
        self.assertEqual(item['fields']['ending'], 'refused')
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
        self.assertEqual(stored[0][1], 'The model m is not among the allowed models, so kit_choose may not use it.')
        self.assertEqual(len(self.kit['kit_choose'].calls), 1)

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
        big = {'text': 'x' * (executor_module.CONTENT_BYTES + 1)}
        parts = [{'type': 'text', 'text': 'kept'}, {'type': 'image', 'data': 'AAAA', 'mimeType': 'image/png'},
                 {'type': 'resource_link', 'uri': 'data:image/png;base64,AAAA'},
                 {'type': 'resource', 'resource': {'uri': 'x:/y', 'blob': 'AAAA'}}]
        with patch.object(self.kit['kit_read'], 'run',
                          return_value=ToolResult(summary='s', structured=big, content=parts)):
            (settled,), (stored,), _items = self.one([call('kit_read', {'key': 'a'})])
        self.assertEqual(stored[2]['content'], [{'type': 'text', 'text': 'kept'}])
        self.assertNotIn('structured', stored[2])
        self.assertEqual(settled.content, 's\n' + json.dumps(big, separators=(',', ':')))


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


class LimitTests(ExecutorCase):
    def test_calls_up_to_the_limit_run_and_the_next_is_refused_across_replies(self):
        self.db.settings.set('limits.max_tool_calls', 2)
        reads = [call('kit_read', {'key': str(n)}) for n in range(2)]
        task_id = self.run_script([[self.calling([call('kit_network', {'url': 'https://example.org'}), reads[0]]),
                                    self.calling([reads[1], call('kit_read', {'key': 'x'})])]])
        first, second = self.settled
        self.assertEqual([(one.ending, one.code) for one in first], [('refused', 'approval'), ('ok', None)])
        self.assertEqual([(one.ending, one.code) for one in second], [('ok', None), ('refused', 'limit')])
        self.assertEqual(second[1].content, 'The run has reached its limit of tool calls, so kit_read was not run.')
        self.assertEqual(second[1].metadata['limit'], 'limits.max_tool_calls')
        self.assertEqual(len(self.kit['kit_read'].calls), 2)
        self.assertEqual([m['ending'] for _i, _c, m in self.results(task_id)], ['refused', 'ok', 'ok', 'refused'])

    def test_the_count_of_one_reply_includes_the_calls_before_it(self):
        self.db.settings.set('limits.max_tool_calls', 2)
        settled, _stored, _items = self.one([call('kit_read', {'key': str(n)}) for n in range(3)])
        self.assertEqual([one.ending for one in settled], ['ok', 'ok', 'refused'])

    def test_the_count_carries_across_stretches(self):
        self.db.settings.set('limits.max_tool_calls', 2)
        task_id = self.run_script([[self.calling([call('kit_read', {'key': 'a'}), call('kit_read', {'key': 'b'})]),
                                    asking((ev.QUESTION, 'More?'))],
                                   [self.calling([call('kit_read', {'key': 'c'})])]], state=rec.INPUT_REQUIRED)
        asked = self.stored(task_id)[-1][1]['outcome']['interrupts']
        self.engine.send(answer(task_id, [ev.resume_entry(asked[0]['id'])]))
        self.reach(task_id, rec.COMPLETED)
        self.assertEqual([[one.ending for one in batch] for batch in self.settled], [['ok', 'ok'], ['refused']])
        self.assertEqual(self.settled[1][0].code, 'limit')

    def test_calls_run_until_the_cost_passes_the_budget(self):
        self.db.settings.set('limits.cost_budget', 1.0)
        task_id = self.run_script([[self.calling([call('kit_priced', {'cost': 0.6}), call('kit_priced', {'cost': 0.6})]),
                                    self.calling([call('kit_priced', {'cost': 0.1})])]])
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
            self.settled.append(self.executor.settle(context, tools, found[-1]))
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
