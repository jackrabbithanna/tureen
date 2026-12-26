"""The engine's records: AG-UI events and their envelope, A2A's records, the request record, the vendored schema,
and the nine walk-throughs of the protocol built with them, checked, and written through the real store."""
import base64
import json
import re
import tempfile
import time
import unittest
from pathlib import Path

import walkthroughs as walks
from src import skill_choice
from src.agent import request as agent_request
from src.artifact_ids import artifact_url, parse_artifact_url
from src.database import DatabaseManager
from src.engine import events as ev
from src.engine import records as rec
from src.engine import schema
from src.engine.ordering import OrderViolation, StreamOrder
from src.engine.schema import InvalidEvent, SchemaViolation, validate_event
from src.run_store import RunChange, StaleGeneration, replay
from src.settings_policy import SKIPPABLE

ROOT = Path(__file__).resolve().parents[1]
SPECIFICATION = ROOT / 'docs' / 'new-features' / 'engine-protocol.md'
AGUI_CHECKOUT = Path.home() / 'repos/ag-ui/spec/1.0/schema.json'


def types(walk):
    return [(sequence, event['type']) for sequence, event in walk.events]


class WalkThroughTests(unittest.TestCase):
    """The done test: each walk-through, built whole, passes the schema and the writer's rules."""

    def setUp(self):
        self.walks = walks.all_walks(artifact_url)

    def test_every_walk_passes_the_schema_and_the_rules_for_the_writer(self):
        for walk in self.walks:
            with self.subTest(walk=walk.name):
                for _sequence, event in walk.events:
                    validate_event(event)
                StreamOrder(walk.thread_id).check_all(walk.stream())
                numbered = [sequence for sequence, _e in walk.events if sequence is not None]
                self.assertEqual(numbered, list(range(1, len(numbered) + 1)))
                for _sequence, event in walk.events:
                    # A stored event has a number; a passing one, a piece of what is being written, has none.
                    self.assertEqual(_sequence is None, event['type'] in ev.PASSING, event)
                    self.assertNotIn(None, event.values())
                runs = [run_id for _s, run_id in walk.stretches]
                self.assertEqual(len(runs), len(set(runs)))
                for _s, event in walk.events:
                    if event['type'] == ev.RUN_STARTED:
                        task_id, request = ev.read_forwarded(event['input'])
                        self.assertEqual((task_id, request), (walk.task_id, walk.request))
                        rec.check_request(request)
                self.assertEqual([rec.item_generation(item) for item in walk.changes],
                                 list(range(1, len(walk.changes) + 1)))
                for params in walk.sent:
                    rec.read_send(json.loads(json.dumps(params)))

    def test_the_walks_hold_the_events_the_specification_shows(self):
        chat, tool, decision, image, compared, failed, conversation, approval, late, restart = self.walks
        stored = {walk.name: [(s, t) for s, t in types(walk) if s is not None] for walk in self.walks}
        self.assertEqual(stored[chat.name], [
            (1, 'RUN_STARTED'), (2, 'REASONING_START'), (3, 'REASONING_MESSAGE_START'), (4, 'REASONING_MESSAGE_END'),
            (5, 'REASONING_END'), (6, 'TEXT_MESSAGE_START'), (7, 'TEXT_MESSAGE_END'), (8, 'RUN_FINISHED')])
        self.assertIn((None, 'REASONING_MESSAGE_CONTENT'), types(chat))
        self.assertEqual(chat.events[0][1]['protocolVersion'], '1.0')
        self.assertEqual(chat.states, [(1, rec.SUBMITTED), (3, rec.WORKING), (5, rec.COMPLETED)])
        self.assertIn('artifactUpdate', chat.changes[3])
        self.assertEqual(chat.events[-1][1]['outcome'], {'type': 'success'})

        self.assertEqual([t for _s, t in stored[tool.name]], [
            'RUN_STARTED', 'TEXT_MESSAGE_START', 'TEXT_MESSAGE_END', 'TOOL_CALL_START', 'TOOL_CALL_END', 'RUN_FINISHED',
            'RUN_STARTED', 'TOOL_CALL_RESULT', 'TEXT_MESSAGE_START', 'TEXT_MESSAGE_END', 'RUN_FINISHED'])
        first = dict(tool.stored_events())
        self.assertEqual(first[1]['input']['tools'][0]['name'], 'get_weather')
        self.assertEqual((first[4]['toolCallId'], first[4]['toolCallName'], first[4]['parentMessageId']),
                         ('c1', 'get_weather', first[2]['messageId']))
        self.assertEqual(first[6]['outcome'], {'type': 'success', 'pendingToolCallIds': ['c1']})
        self.assertEqual(first[7]['input']['messages'][0]['role'], 'tool')
        self.assertEqual((first[8]['toolCallId'], first[8]['content']), ('c1', '14°C, rain'))
        self.assertEqual([state for _g, state in tool.states],
                         [rec.SUBMITTED, rec.WORKING, rec.INPUT_REQUIRED, rec.WORKING, rec.COMPLETED])
        answer = tool.sent[1]
        self.assertEqual(answer['message']['parts'][0]['mediaType'], rec.TOOL_RESULTS)
        self.assertIn('ifGenerationMatch', answer['configuration'])

        self.assertEqual([t for _s, t in stored[decision.name]], [
            'RUN_STARTED', 'TOOL_CALL_START', 'TOOL_CALL_END', 'TOOL_CALL_RESULT', 'RUN_FINISHED'])
        finished = decision.events[-1][1]
        self.assertIn('cost', finished['metadata'][ev.TUREEN])
        self.assertIn('data', decision.changes[-2]['artifactUpdate']['artifact']['parts'][0])

        result = dict(image.stored_events())[4]
        self.assertEqual(result['content'][1]['source'],
                         {'type': 'url', 'value': artifact_url(walks.IMAGE_ARTIFACT), 'mimeType': 'image/png'})
        self.assertEqual(image.changes[-2]['artifactUpdate']['artifact']['name'], 'image#1')

        self.assertEqual(stored[compared.name], [
            (1, 'RUN_STARTED'), (2, 'SUBAGENT_STARTED'), (3, 'SUBAGENT_STARTED'), (4, 'TEXT_MESSAGE_START'),
            (5, 'TEXT_MESSAGE_START'), (6, 'TEXT_MESSAGE_END'), (7, 'SUBAGENT_FINISHED'), (8, 'TEXT_MESSAGE_END'),
            (9, 'SUBAGENT_ERROR'), (10, 'RUN_FINISHED')])
        events = dict(compared.stored_events())
        # Each message starts with its first piece: `mb` (b's) before `ma` (a's).
        self.assertEqual([events[n]['subagentRunId'] for n in (2, 3, 4, 5, 6, 7, 8, 9)],
                         [walks.ident(name) for name in 'abba' 'bbaa'])
        self.assertEqual(len(events[10]['usage']), 1)
        self.assertEqual([t for _s, t in stored[failed.name]][-1], 'RUN_ERROR')
        self.assertEqual(failed.states[-1][1], rec.FAILED)

        steps = [(s, e.get('stepName')) for s, e in conversation.stored_events() if e['type'] == ev.STEP_STARTED]
        self.assertEqual(steps[:3], [(2, 'turn-1'), (6, 'turn-2'), (12, 'turn-3')])
        events = dict(conversation.stored_events())
        self.assertEqual(events[10]['outcome'], {'type': 'interrupt', 'interrupts': [{'id': 'i1', 'reason': 'tureen:paused'}]})
        self.assertEqual(events[11]['input']['resume'], [{'interruptId': 'i1', 'status': 'resolved'}])
        self.assertEqual((events[3]['name'], events[7]['name']), ('A', 'B'))

        events = dict(approval.stored_events())
        self.assertEqual((events[6]['type'], events[6]['toolCallId']), ('TOOL_CALL_END', 'c4'))
        asked = events[7]['outcome']['interrupts'][0]
        self.assertEqual((asked['id'], asked['toolCallId'], asked['reason']), ('i1', 'c4', ev.APPROVAL))
        self.assertEqual([o['kind'] for o in asked['metadata'][ev.TUREEN]['options']],
                         ['allow_once', 'allow_always', 'allow_always', 'reject_once'])
        self.assertEqual(events[8]['input']['resume'],
                         [{'interruptId': 'i1', 'status': 'resolved', 'payload': {'optionId': 'allow_once'}}])
        self.assertEqual((events[9]['messageId'], events[9]['toolCallId'], events[9]['content']),
                         (walks.ident('t4'), 'c4', 'Everything up-to-date'))
        waiting = next(g for g, state in approval.states if state == rec.AUTH_REQUIRED)
        self.assertEqual([p['configuration'].get('ifGenerationMatch') for p in approval.sent[1:]], [str(waiting)] * 2)
        self.assertEqual([s for g, s in approval.states if g > waiting][:1], [rec.WORKING])
        self.assertEqual(rec.item_generation(approval.changes[waiting]), waiting + 1)  # the message taken

        self.assertEqual(types(late)[-3:], [(None, 'TEXT_MESSAGE_CONTENT'), (None, 'TEXT_MESSAGE_CONTENT'),
                                            (7, 'TEXT_MESSAGE_END')])
        self.assertEqual(types(late)[2:4], [(3, 'REASONING_MESSAGE_START'), (None, 'REASONING_MESSAGE_CONTENT')])
        self.assertEqual(types(late)[6], (6, 'TEXT_MESSAGE_START'))
        # A reader that lost its connection at 6 gets the same two lines after it.
        self.assertEqual(late.after(6), late.events[-3:])

        self.assertEqual(restart.task_seen['status']['state'], rec.AUTH_REQUIRED)
        self.assertEqual(restart.sent[-1]['configuration']['ifGenerationMatch'], restart.task_seen['generation'])
        self.assertEqual(dict(restart.stored_events())[8]['runId'], walks.ident('S2'))

    def test_the_comparison_as_written_leaves_a_message_open_at_run_finished(self):
        # The walk-through has SUBAGENT_ERROR end message `ma`; AG-UI ends only the invocation.
        stream = [e for e in walks.comparison().stream()
                  if not (e['type'] == ev.TEXT_MESSAGE_END and e.get('subagentRunId') == walks.ident('a'))]
        with self.assertRaisesRegex(OrderViolation, 'still open'):
            StreamOrder().check_all(stream)

    def test_the_late_joiner_reads_the_same_text(self):
        whole = walks.chat_turn()
        start = next(s for s, e in whole.events if e['type'] == ev.TEXT_MESSAGE_START)

        def text(events):
            return ''.join(e['delta'] for _s, e in events if e['type'] == ev.TEXT_MESSAGE_CONTENT)
        self.assertEqual(text(walks.late_joiner().events), text(whole.after(start - 1)))
        self.assertEqual(text(walks.late_joiner().events), 'Sunlight is scattered by the air.')


class WriterRuleTests(unittest.TestCase):
    """The writer's guard refuses what AG-UI's rules, and Tureen's tightenings, forbid."""

    def started(self, order=None, run_id='s1', **fields):
        order = order or StreamOrder()
        order.check(ev.run_started('t', run_id, ev.run_input('t', run_id, 'task', {'kind': 'chat'}, **fields)))
        return order

    def refused(self, order, event, words):
        with self.assertRaisesRegex(OrderViolation, words):
            order.check(event)

    def test_a_stream_begins_with_a_start_or_an_error(self):
        self.refused(StreamOrder(), ev.text_message_start('m'), 'begins with')
        StreamOrder().check(ev.run_error('No model'))
        order = StreamOrder().check_all([ev.run_error('No model')])
        self.refused(order, ev.run_error('again'), 'after RUN_ERROR')

    def test_what_a_stretch_opens_it_closes(self):
        for opened, words in ((ev.text_message_start('m'), 'message m'), (ev.tool_call_start('c', 'x'), 'call c'),
                              (ev.reasoning_start('r'), 'span r'), (ev.reasoning_message_start('r'), 'reasoning r'),
                              (ev.step_started('one'), 'step one'), (ev.subagent_started('a', 'A'), 'subagent a')):
            with self.subTest(opened=opened['type']):
                order = self.started()
                order.check(opened)
                self.refused(order, ev.run_finished('t', 's1', ev.success()), words)

    def test_ids_open_close_and_agree_with_their_owner(self):
        order = self.started()
        self.refused(order, ev.text_message_content('m', 'x'), 'not open')
        order.check(ev.subagent_started('a', 'A'))
        order.check(ev.text_message_start('m', subagent_run_id='a'))
        self.refused(order, ev.text_message_start('m'), 'which is open')
        self.refused(order, ev.text_message_content('m', 'x', 'b'), 'another owner')
        order.check(ev.text_message_content('m', 'x'))  # an untagged piece continues what its start owns
        self.refused(order, ev.tool_call_start('c', 'x', parent_message_id='m'), 'another owner')
        self.refused(order, ev.subagent_started('a', 'A'), 'twice')
        self.refused(order, ev.subagent_finished('b'), 'not active')
        self.refused(order, ev.step_finished('one'), 'not opened')

    def test_a_result_follows_its_call_once(self):
        order = self.started()
        self.refused(order, ev.tool_call_result('t1', 'c', 'ok'), 'never started')
        order.check(ev.tool_call_start('c', 'x'))
        self.refused(order, ev.tool_call_result('t1', 'c', 'ok'), 'which is open')
        order.check(ev.tool_call_end('c'))
        order.check(ev.tool_call_result('t1', 'c', 'ok'))
        self.refused(order, ev.tool_call_result('t2', 'c', 'ok'), 'answered')
        self.refused(order, ev.text_message_start('t1'), 'used twice')

    def test_the_run_finishes_as_it_started_and_says_how(self):
        order = self.started()
        self.refused(order, ev.run_finished('t', 's2', ev.success()), 'another thread or run')
        self.refused(order, {'type': 'RUN_FINISHED', 'threadId': 't', 'runId': 's1'}, 'without an outcome')
        order.check(ev.tool_call_start('c', 'x'))
        order.check(ev.tool_call_end('c'))
        self.refused(order, ev.run_finished('t', 's1', ev.success()), r"pendingToolCallIds must be \['c'\]")
        order.check(ev.run_finished('t', 's1', ev.success(['c'])))
        self.refused(order, ev.text_message_start('m'), 'after RUN_FINISHED')
        self.refused(StreamOrder(run_ids=['s1']).check_all([]), ev.run_started(
            't', 's1', ev.run_input('t', 's1', 'task', {'kind': 'chat'})), 'used twice')

    def test_a_resumed_stretch_answers_every_interrupt_and_no_other(self):
        order = self.started()
        order.check(ev.run_finished('t', 's1', ev.interrupted([ev.interrupt('i1', ev.PAUSED), ev.interrupt('i2', ev.LIMIT)])))
        with self.assertRaisesRegex(OrderViolation, r"\['i2'\] unanswered"):
            self.started(order, 's2', resume=[ev.resume_entry('i1')])
        with self.assertRaisesRegex(OrderViolation, r"name \['i3'\]"):
            self.started(order, 's2', resume=[ev.resume_entry('i1'), ev.resume_entry('i2', ev.CANCELLED),
                                              ev.resume_entry('i3')])
        self.started(order, 's2', resume=[ev.resume_entry('i1'), ev.resume_entry('i2', ev.CANCELLED)])
        order.check(ev.run_finished('t', 's2', ev.cancelled()))
        with self.assertRaisesRegex(OrderViolation, 'continues no interrupt'):
            self.started(order, 's3', resume=[ev.resume_entry('i1')])

    def test_only_what_tureen_emits(self):
        order = self.started()
        self.refused(order, {'type': 'TEXT_MESSAGE_CHUNK', 'messageId': 'm', 'delta': 'x'}, 'does not emit')
        self.refused(order, {'type': 'STATE_SNAPSHOT', 'snapshot': {}}, 'does not emit')
        with self.assertRaises(InvalidEvent):
            order.check({'type': 'TEXT_MESSAGE_START'})
        self.refused(StreamOrder(), {'type': 'RUN_STARTED', 'threadId': 't', 'runId': 'r'}, 'protocolVersion and input')


class SpecificationExampleTests(unittest.TestCase):
    """The specification's own JSON examples: AG-UI events against the schema, A2A ones against the records."""

    def examples(self, mark):
        if not SPECIFICATION.exists():
            self.skipTest(f'{SPECIFICATION.relative_to(ROOT)} is not in this checkout')
        text = SPECIFICATION.read_text(encoding='utf-8')
        return [json.loads(body) for body in re.findall(r'^```json ' + mark + r'\n(.*?)^```', text, re.M | re.S)]

    def test_every_agui_example_passes_the_schema_and_its_rules(self):
        found = self.examples('agui')
        self.assertGreaterEqual(len(found), 2)
        for event in found:
            with self.subTest(event=event['type']):
                validate_event(event)
                order = StreamOrder()
                order.check(ev.run_started(event['threadId'], event['runId'], ev.run_input(
                    event['threadId'], event['runId'], 'task', {'kind': 'chat'})))
                # A call an approval concerns was written in full before it.
                for asked in event['outcome'].get('interrupts', []):
                    order.check(ev.tool_call_start(asked['toolCallId'], 'shell'))
                    order.check(ev.tool_call_end(asked['toolCallId']))
                order.check(event)

    def test_every_a2a_example_has_the_records_field_names(self):
        found = self.examples('a2a')
        methods = [example['method'] for example in found]
        self.assertEqual(sorted(set(methods)), ['SendMessage', 'initialize', 'notifications/event'])
        for example in found:
            with self.subTest(method=example['method']):
                if example['method'] == 'SendMessage':
                    sent = rec.read_send(example['params'])
                    self.assertIn(sent.use, ('start', 'answer'))
                elif example['method'] == 'notifications/event':
                    validate_event(ev.parse_envelope(example['params']).event)
                # `initialize` is the binding's, built with the socket (step 1b).


class ConstructorTests(unittest.TestCase):
    """Every constructor builds an event the schema takes, and refuses a field that is missing or wrong."""

    CASES = [
        (ev.run_started, ('t', 'r', {'threadId': 't', 'runId': 'r', 'messages': []}), 'threadId'),
        (ev.run_finished, ('t', 'r', {'type': 'success'}), 'runId'),
        (ev.run_error, ('It failed',), 'message'),
        (ev.step_started, ('one',), 'stepName'),
        (ev.step_finished, ('one',), 'stepName'),
        (ev.text_message_start, ('m',), 'messageId'),
        (ev.text_message_content, ('m', 'x'), 'messageId'),
        (ev.text_message_end, ('m',), 'messageId'),
        (ev.reasoning_start, ('r',), 'messageId'),
        (ev.reasoning_message_start, ('r',), 'messageId'),
        (ev.reasoning_message_content, ('r', 'x'), 'messageId'),
        (ev.reasoning_message_end, ('r',), 'messageId'),
        (ev.reasoning_end, ('r',), 'messageId'),
        (ev.reasoning_encrypted_value, ('message', 'r', 'opaque'), 'subtype'),
        (ev.tool_call_start, ('c', 'search'), 'toolCallId'),
        (ev.tool_call_args, ('c', '{}'), 'toolCallId'),
        (ev.tool_call_end, ('c',), 'toolCallId'),
        (ev.tool_call_result, ('t', 'c', 'ok'), 'messageId'),
        (ev.subagent_started, ('a', 'Model A'), 'subagentRunId'),
        (ev.subagent_finished, ('a',), 'subagentRunId'),
        (ev.subagent_error, ('a', 'It failed'), 'subagentRunId'),
        (ev.activity_snapshot, ('p', 'plan', {'steps': []}), 'messageId'),
        (ev.activity_delta, ('p', 'plan', [{'op': 'add', 'path': '/steps/0', 'value': 'x'}]), 'messageId'),
        (ev.custom, (ev.TUREEN + '.note', {'x': 1}), 'value'),
    ]

    def test_each_builds_a_valid_event_and_refuses_a_wrong_field(self):
        built = set()
        for constructor, args, field in self.CASES:
            with self.subTest(constructor=constructor.__name__):
                event = constructor(*args)
                validate_event(event)
                built.add(event['type'])
                with self.assertRaises(TypeError):
                    constructor()
                wrong = list(args)
                if field == 'value':
                    with self.assertRaises(InvalidEvent):
                        validate_event({**event, 'value': None, 'name': 7})
                    continue
                index = 0 if field != 'runId' else 1
                wrong[index] = 7
                with self.assertRaises(InvalidEvent) as caught:
                    constructor(*wrong)
                self.assertEqual(caught.exception.path, (field,) if field != 'runId' else ('runId',))
        self.assertEqual(built, ev.EMITTED)

    def test_optional_fields_are_left_out_and_tureen_s_marks_are_in_place(self):
        self.assertEqual(ev.text_message_start('m'), {'type': 'TEXT_MESSAGE_START', 'messageId': 'm', 'role': 'assistant'})
        self.assertEqual(ev.run_finished('t', 'r', ev.success(), usage=[]),
                         {'type': 'RUN_FINISHED', 'threadId': 't', 'runId': 'r', 'outcome': {'type': 'success'}})
        searched = ev.tool_call_start('c', 'search_collection', origin=ev.ENGINE)
        self.assertEqual(searched['metadata'], {ev.TUREEN: {'origin': 'engine'}})
        self.assertEqual(ev.subagent_finished('a')['outcome'], {'type': 'success'})
        with self.assertRaises(InvalidEvent):
            ev.custom('note', 1)
        with self.assertRaises(InvalidEvent):
            ev.reasoning_encrypted_value('thought', 'r', 'x')
        with self.assertRaises(InvalidEvent):
            ev.run_finished('t', 'r', {'type': 'done'})
        with self.assertRaises(InvalidEvent):
            ev.step_started('one', subagent_run_id=None) and ev.run_error('x', code=3)

    def test_messages_parts_interrupts_and_resume_entries(self):
        self.assertEqual(ev.media_part('image', 'tureen:artifact/x', 'image/png'),
                         {'type': 'image', 'source': {'type': 'url', 'value': 'tureen:artifact/x', 'mimeType': 'image/png'}})
        with self.assertRaises(SchemaViolation):
            ev.media_part('picture', 'tureen:artifact/x')
        with self.assertRaises(SchemaViolation):
            ev.user_message('u', 7)
        with self.assertRaises(SchemaViolation):
            ev.tool_message('t', None, 'ok')
        with self.assertRaises(SchemaViolation):
            ev.tool('get_weather', None)
        options = [ev.permission_option('yes', 'Yes', ev.ALLOW_ONCE), ev.permission_option('no', 'No', ev.REJECT_ALWAYS)]
        asked = ev.interrupt('i1', ev.APPROVAL, 'May I?', 'c1', ev.approval_schema(options), '2026-11-27T18:30:00Z',
                             options, 'network')
        self.assertEqual(asked['metadata'], {ev.TUREEN: {'risk': 'network', 'options': options}})
        self.assertEqual(asked['responseSchema']['properties']['optionId'], {'enum': ['yes', 'no']})
        self.assertEqual(ev.interrupt('i2', ev.PAUSED), {'id': 'i2', 'reason': 'tureen:paused'})
        kept = ev.interrupt('i4', ev.APPROVAL, 'May I?', 'c1', None, None, options, 'network', metadata={'tool': 'x'})
        self.assertEqual(kept['metadata'], {ev.TUREEN: {'tool': 'x', 'risk': 'network', 'options': options}})
        for name in ('risk', 'options'):  # the interrupt's own, never the caller's metadata
            with self.subTest(name=name), self.assertRaises(ValueError):
                ev.interrupt('i5', ev.APPROVAL, 'May I?', 'c1', None, None, options, 'network', metadata={name: 'x'})
        with self.assertRaises(ValueError):
            ev.permission_option('maybe', 'Maybe', 'allow_sometimes')
        self.assertEqual(ev.resume_entry('i1', payload={'optionId': 'yes'}),
                         {'interruptId': 'i1', 'status': 'resolved', 'payload': {'optionId': 'yes'}})
        with self.assertRaises(SchemaViolation):
            ev.resume_entry('i1', 'declined')
        self.assertEqual(ev.uncovered([ev.resume_entry('i1'), ev.resume_entry('i9')], [asked, ev.interrupt('i3', ev.LIMIT)]),
                         (['i3'], ['i9']))

    def test_the_request_echoed_holds_the_record_and_the_run(self):
        request = rec.request_record('chat', target=rec.target('h', 'm'))
        given = ev.run_input('t', 'r', 'task', request, [ev.user_message('u', 'Hi')])
        self.assertEqual(given['forwardedProps'], {ev.TUREEN: {'taskId': 'task', 'request': request}})
        self.assertEqual(ev.read_forwarded(given), ('task', request))
        self.assertEqual(ev.read_forwarded({'threadId': 't'}), (None, None))
        self.assertNotIn('tools', given)
        with self.assertRaises(SchemaViolation):
            ev.run_input('t', 'r', 'task', request, [{'id': 'u', 'role': 'user'}])

    def test_token_usage_and_figures(self):
        self.assertEqual(ev.token_usage('ollama', 'm', 412, 96),
                         {'provider': 'ollama', 'model': 'm', 'inputTokens': 412, 'outputTokens': 96, 'totalTokens': 508})
        # A count not reported is absent, never zero.
        self.assertEqual(ev.token_usage('ollama', 'm', output_tokens=5), {'provider': 'ollama', 'model': 'm', 'outputTokens': 5})
        with self.assertRaises(SchemaViolation):
            ev.token_usage('ollama', 'm', 10, 5, cached_input_tokens=11)
        with self.assertRaises(SchemaViolation):
            ev.token_usage('ollama', 'm', -1)
        self.assertEqual(ev.figures(0.41, 3.2, 'stop', ev.cost(0.01)), {ev.TUREEN: {
            'firstTokenSeconds': 0.41, 'elapsedSeconds': 3.2, 'doneReason': 'stop',
            'cost': {'amount': 0.01, 'currency': 'USD'}}})
        with self.assertRaises(ValueError):
            ev.cost(-1)


class EnvelopeTests(unittest.TestCase):
    def test_with_and_without_a_sequence(self):
        stored = ev.envelope(8, 'e93c', ev.text_message_start('m-2'), 14)
        self.assertEqual(stored, {'requestId': 8, 'taskId': 'e93c', 'sequence': 14,
                                  'event': {'type': 'TEXT_MESSAGE_START', 'messageId': 'm-2', 'role': 'assistant'}})
        self.assertEqual(ev.parse_envelope(stored), ev.Envelope(8, 'e93c', 14, stored['event']))
        passing = ev.envelope('sub-1', 'e93c', ev.text_message_content('m-2', 'x'))
        self.assertNotIn('sequence', passing)
        self.assertIsNone(ev.parse_envelope(json.loads(json.dumps(passing))).sequence)

    def test_a_malformed_envelope_is_refused(self):
        good = ev.envelope(8, 'e93c', ev.run_error('x'), 1)
        for broken in ([], {**good, 'generation': '3'}, {**good, 'requestId': True}, {**good, 'requestId': None},
                       {**good, 'taskId': ''}, {**good, 'event': 'RUN_ERROR'}, {**good, 'event': {}},
                       {**good, 'sequence': 0}, {**good, 'sequence': '1'}, {k: v for k, v in good.items() if k != 'sequence'},
                       {**ev.envelope(8, 'e93c', ev.tool_call_args('c', '{}')), 'sequence': 2}):
            with self.subTest(broken=broken), self.assertRaises(ev.MalformedEnvelope):
                ev.parse_envelope(broken)
        # The event inside is not checked: a reader is tolerant of what it does not know.
        self.assertEqual(ev.parse_envelope({**good, 'event': {'type': 'FUTURE_EVENT'}}).event['type'], 'FUTURE_EVENT')


class RecordTests(unittest.TestCase):
    """A2A's records in ProtoJSON, read and written, and Tureen's request record."""

    def message(self):
        return rec.message('0c1f', rec.ROLE_USER, [rec.text_part('What is in this picture?'),
                                                    rec.raw_part(b'\x89PNG\r\n', 'image/png', 'photo.png')],
                           context_id='5b2e', reference_task_ids=['old'], metadata={'x': 1})

    def test_each_record_goes_to_json_and_back(self):
        said = self.message()
        made = rec.artifact('a-1', [rec.data_part({'answers': [True]}), rec.url_part('tureen:artifact/x', 'image/png')],
                            name='decision#1')
        whole = rec.task('e93c', '5b2e', rec.status(rec.WORKING), 3, [made], rec.timestamp(1.5), rec.timestamp(2))
        for name, record in (('Message', said), ('Artifact', made), ('Task', whole), ('TaskStatus', rec.status(rec.FAILED, said)),
                             ('StreamResponse', rec.task_item(whole)),
                             ('StreamResponse', rec.status_update('e93c', '5b2e', rec.status(rec.WORKING), 4, rec.timestamp(3))),
                             ('StreamResponse', rec.artifact_update('e93c', '5b2e', made, 5, append=True)),
                             ('StreamResponse', rec.message_update('e93c', '5b2e', said, 6)),
                             ('SendMessageRequest', rec.send_params(said, rec.request_record('chat', target=walks.TARGET), 9))):
            with self.subTest(record=name):
                text = rec.to_json(name, record)
                self.assertEqual(rec.from_json(name, text), record)
                self.assertNotIn('null', text)
        self.assertEqual(whole['generation'], '3')
        self.assertEqual(whole['createdAt'], '1970-01-01T00:00:01.500Z')
        self.assertNotIn('append', rec.artifact_update('e93c', '5b2e', made)['artifactUpdate'])

    def test_records_that_are_not_as_the_proto_gives_them(self):
        said = self.message()
        for name, broken, path in (
                ('Message', {**said, 'role': 'user'}, ('role',)),
                ('Message', {**said, 'parts': []}, ('parts',)),
                ('Message', {k: v for k, v in said.items() if k != 'messageId'}, ('messageId',)),
                ('Message', {**said, 'message_id': 'x'}, ('message_id',)),
                ('Message', {**said, 'taskId': None}, ('taskId',)),
                ('Part', {'text': 'a', 'url': 'b'}, ()),
                ('Part', {'mediaType': 'image/png'}, ()),
                ('Part', {'raw': 'not base64!'}, ('raw',)),
                ('TaskStatus', {'state': 'TASK_STATE_DONE'}, ('state',)),
                ('TaskStatus', {'state': 3}, ('state',)),
                ('Task', {'id': 't', 'status': {'state': rec.WORKING}, 'generation': '7.5'}, ('generation',)),
                ('Task', {'id': 't', 'status': {'state': rec.WORKING}, 'createdAt': '27 Nov'}, ('createdAt',)),
                ('StreamResponse', {'error': {'code': 'x'}}, ('error',)),
                ('StreamResponse', {}, ()),
                ('SendMessageRequest', {'message': said, 'artifactUpdates': []}, ('artifactUpdates',))):
            with self.subTest(name=name, broken=broken), self.assertRaises(rec.InvalidRecord) as caught:
                rec.check(name, broken)
            self.assertEqual(caught.exception.path, path)
        with self.assertRaises(rec.InvalidRecord):
            rec.from_json('Message', '{"messageId": ')

    def test_states(self):
        self.assertEqual(set(rec.OPEN) | set(rec.TERMINAL), set(rec.STATES))
        self.assertFalse(set(rec.OPEN) & set(rec.TERMINAL))
        self.assertEqual(len(rec.STATES), 8)
        self.assertEqual(set(rec.WAITING), {rec.INPUT_REQUIRED, rec.AUTH_REQUIRED})
        from src import run_store
        self.assertIs(run_store.OPEN, rec.OPEN)
        self.assertIs(run_store.TERMINAL, rec.TERMINAL)
        self.assertEqual(set(run_store.UNFINISHED), {rec.WORKING, rec.SUBMITTED})

    def test_generation_is_a_64_bit_number_written_as_a_string(self):
        self.assertEqual(rec.int64(7), '7')
        self.assertEqual((rec.read_int64('7'), rec.read_int64(7), rec.read_int64('-2')), (7, 7, -2))
        for bad in ('7.5', 7.5, True, None, 'seven', str(2 ** 63), 2 ** 63):
            with self.subTest(bad=bad), self.assertRaises(rec.InvalidRecord):
                rec.read_int64(bad)
        with self.assertRaises(rec.InvalidRecord):
            rec.int64('7')
        stamped = rec.stamp(rec.status_update('t', 'c', rec.status(rec.WORKING)), 3, 1000.0)
        self.assertEqual(stamped['statusUpdate']['generation'], '3')
        self.assertEqual(stamped['statusUpdate']['timestamp'], '1970-01-01T00:16:40.000Z')
        self.assertEqual(rec.item_generation(stamped), 3)
        kept = rec.stamp(rec.status_update('t', 'c', rec.status(rec.WORKING), timestamp='2026-01-01T00:00:00Z'), 4, 0.0)
        self.assertEqual(kept['statusUpdate']['timestamp'], '2026-01-01T00:00:00Z')
        made = rec.stamp(rec.artifact_update('t', 'c', rec.artifact('a', [rec.text_part('x')])), 5, 0.0)
        self.assertNotIn('timestamp', made['artifactUpdate'])  # the proto gives an artifact update no time
        self.assertEqual(rec.stamp({'message': {}}, 2, 0.0), {'message': {}})

    def test_parts_a2a_in_agui_out_and_back(self):
        stored = []

        def store(part):
            stored.append(base64.b64decode(part['raw']))
            return artifact_url('2a5bd9d6-0b67-4a91-9b0d-1fd34f87fd1c')
        parts = [rec.text_part('Look'), rec.raw_part(b'PNG', 'image/png', 'photo.png'),
                 rec.url_part('tureen:artifact/x', 'audio/ogg'), rec.url_part('https://example.org/a.pdf', 'application/pdf'),
                 rec.url_part('https://example.org/clip', 'video/webm'), rec.data_part({'n': 1}),
                 rec.data_part([ev.resume_entry('i1')], rec.RESUME)]
        content = rec.agui_content(parts, store)
        self.assertEqual(stored, [b'PNG'])
        self.assertEqual([part['type'] for part in content], ['text', 'image', 'audio', 'document', 'video', 'text'])
        self.assertEqual(content[1], {'type': 'image', 'source': {
            'type': 'url', 'value': artifact_url('2a5bd9d6-0b67-4a91-9b0d-1fd34f87fd1c'), 'mimeType': 'image/png'},
            'metadata': {'filename': 'photo.png'}})
        self.assertEqual(json.loads(content[5]['text']), {'n': 1})
        self.assertEqual(parse_artifact_url(content[1]['source']['value']), '2a5bd9d6-0b67-4a91-9b0d-1fd34f87fd1c')
        with self.assertRaises(rec.InvalidRecord):
            rec.agui_part(rec.raw_part(b'PNG', 'image/png'))
        back = [rec.a2a_part(part) for part in content]
        self.assertEqual(back[0], parts[0])
        self.assertEqual(back[1], rec.url_part(content[1]['source']['value'], 'image/png', 'photo.png'))
        self.assertEqual(back[2:5], parts[2:5])
        inline = rec.a2a_part({'type': 'image', 'source': {'type': 'data', 'value': 'UE5H', 'mimeType': 'image/png'}})
        self.assertEqual(inline, {'raw': 'UE5H', 'mediaType': 'image/png'})
        with self.assertRaises(rec.InvalidRecord):
            rec.a2a_part({'type': 'document', 'source': {'type': 'file', 'value': 'file-123', 'provider': 'openai'}})
        given = rec.user_message_from(self.message(), store)
        self.assertEqual((given['id'], given['role'], given['content'][0]), ('0c1f', 'user', {'type': 'text', 'text':
                                                                                             'What is in this picture?'}))
        with self.assertRaises(rec.InvalidRecord):
            rec.user_message_from(rec.message('m', rec.ROLE_AGENT, [rec.text_part('x')]))

    def test_sending_starts_steers_and_answers(self):
        request = rec.request_record('chat', target=walks.TARGET)
        start = rec.read_send(rec.send_params(rec.message('m', rec.ROLE_USER, [rec.text_part('Hi')]), request))
        self.assertEqual((start.use, start.request, start.if_generation_match), ('start', request, None))
        steer = rec.read_send(rec.send_params(rec.message('n', rec.ROLE_USER, [rec.text_part('Also')], task_id='t')))
        self.assertEqual(steer.use, 'steer')
        entries = [ev.resume_entry('i1')]
        answer = rec.read_send(rec.send_params(rec.resume_message('o', 't', entries), if_generation_match=9))
        self.assertEqual((answer.use, answer.if_generation_match, answer.answers), ('answer', 9, {rec.RESUME: entries}))
        results = [ev.tool_message('t1', 'c1', '14°C')]
        self.assertEqual(rec.read_send(rec.send_params(rec.tool_results_message('p', 't', results))).answers,
                         {rec.TOOL_RESULTS: results})
        for broken in ({'message': rec.message('m', rec.ROLE_USER, [rec.text_part('Hi')])},
                       {'message': rec.message('m', rec.ROLE_USER, [rec.text_part('Hi')], task_id='t'),
                        'metadata': {rec.EXT: request}},
                       {'message': rec.message('m', rec.ROLE_USER, [rec.data_part([{'interruptId': 'i'}], rec.RESUME)],
                                               task_id='t')},
                       {'message': rec.message('m', rec.ROLE_USER, [rec.data_part({'not': 'a list'}, rec.TOOL_RESULTS)],
                                               task_id='t')},
                       {'message': rec.message('m', rec.ROLE_USER, [rec.text_part('Hi')]),
                        'metadata': {rec.EXT: {'kind': 'chat'}}}):
            with self.subTest(broken=broken), self.assertRaises(rec.InvalidRequest):
                rec.read_send(broken)

    def test_the_request_record_and_its_refusals(self):
        target = walks.TARGET
        made = {
            'chat': rec.request_record('chat', target=target, system='Be brief.', thinking='high', options={'seed': 1},
                                       format='json', tools=[walks.WEATHER], knowledge={'collection_ids': ['c']},
                                       supersedes=['m1'], overrides={'limits.max_tool_calls': 4},
                                       allowed_models=[{'hostId': 'h', 'model': None}], roles={'writer': target}),
            'comparison': rec.request_record('comparison', targets=[target, target], thinking=False, keep_alive='5m',
                                             logprobs=True, top_logprobs=3, editor={'showStats': False}),
            'conversation': rec.request_record('conversation', rounds=100, continues='task-1', participants=[
                {'target': target, 'name': 'A', 'system': 'Argue for spring.'}, {'target': target}]),
            'decision': rec.request_record('decision', target=target, questions={'questions': []}, state_mode='json'),
            'image': rec.request_record('image', target=target, options={'resolution': '1K'}),
            'generate': rec.request_record('generate', target=target, system='Be brief.', thinking=True,
                                           options={'seed': 1}, format={'type': 'object'}, keep_alive='5m',
                                           logprobs=True, top_logprobs=2),
            'agent': rec.request_record('agent', tools=['shell'], folder='~/site', environment={'LANG': 'C'}),
            'recipe': rec.request_record('recipe', recipe_name='weekly-report', values={'week': 48}),
            'tool': rec.request_record('tool', name='search_collection', arguments={'query': 'x'}),
        }
        # A compact is the engine's to start: a client's record of one is refused, whatever it holds.
        self.assertEqual(set(made), set(rec.KINDS) - {rec.COMPACT})
        compact = rec.request_record('compact', target=target, outline='Short.', share=25, reason='asked',
                                     keep_words='x' * rec.KEEP_WORDS, rebuild=True)
        self.assertEqual(rec.check_request(json.loads(json.dumps(compact)), from_client=False), compact)
        with self.assertRaisesRegex(rec.InvalidRequest, 'kind: a compact is started by the engine'):
            rec.check_request(compact)
        for wrong in ({'keep_words': 'x' * (rec.KEEP_WORDS + 1)}, {'keep_words': ''}, {'share': 101}, {'share': True},
                      {'rebuild': False}):
            with self.assertRaises(rec.InvalidRequest):
                rec.request_record('compact', target=target, **wrong)
        self.assertEqual(made['decision']['stateMode'], 'json')
        self.assertEqual({key: made['comparison'][key] for key in ('keepAlive', 'logprobs', 'topLogprobs')},
                         {'keepAlive': '5m', 'logprobs': True, 'topLogprobs': 3})
        self.assertEqual(rec.request_record('chat', target=target, keep_alive=-1)['keepAlive'], -1)
        self.assertEqual(rec.supersedes(made['chat']), ['m1'])
        self.assertEqual(rec.supersedes({'kind': 'chat'}), [])
        for record in made.values():
            self.assertEqual(rec.check_request(json.loads(json.dumps(record))), record)
        resolved = {'limits.max_tool_calls': {'value': 4, 'layer': 'request'}, 'default_model': {'value': None, 'layer': 'default'}}
        kept = rec.with_settings(made['chat'], resolved)
        self.assertEqual(kept['settings'], resolved)
        for broken in (None, [], {}, {'kind': 'poem'}, {'kind': 'chat'}, {'kind': 'chat', 'target': {'hostId': 'h'}},
                       {'kind': 'chat', 'target': target, 'temperature': 1}, {'kind': 'chat', 'target': target, 'system': None},
                       {'kind': 'chat', 'target': target, 'format': 'yaml'},
                       {'kind': 'chat', 'target': target, 'tools': [{'name': 'x'}]},
                       {'kind': 'chat', 'target': target, 'supersedes': 'm1'},
                       {'kind': 'chat', 'target': target, 'keepAlive': True}, {'kind': 'chat', 'target': target, 'keepAlive': ''},
                       {'kind': 'chat', 'target': target, 'topLogprobs': 21}, {'kind': 'chat', 'target': target, 'logprobs': 1},
                       {'kind': 'chat', 'target': target, 'editor': []},
                       {'kind': 'comparison', 'targets': [target]}, {'kind': 'comparison', 'targets': [target] * 5},
                       {'kind': 'comparison', 'target': target, 'targets': [target, target]},
                       {'kind': 'conversation', 'participants': [{'target': target}] * 2, 'rounds': 101},
                       {'kind': 'conversation', 'participants': [{'target': target}, {'name': 'B'}], 'rounds': 2},
                       {'kind': 'conversation', 'participants': [{'target': target}] * 2, 'rounds': 2, 'continues': ''},
                       {'kind': 'decision', 'target': target, 'questions': {}, 'stateMode': 'yaml'},
                       {'kind': 'decision', 'target': target},
                       {'kind': 'generate'}, {'kind': 'generate', 'target': target, 'tools': [walks.WEATHER]},
                       {'kind': 'generate', 'target': target, 'knowledge': {}},
                       {'kind': 'generate', 'target': target, 'editor': []},
                       {'kind': 'chat', 'target': {**target, 'hostName': 7}},
                       {'kind': 'chat', 'target': {**target, 'port': '11434'}},
                       {'kind': 'agent', 'environment': {'LANG': 1}}, {'kind': 'tool'},
                       {**made['chat'], 'settings': resolved},
                       {**made['chat'], 'settings': {'x': {'value': 1, 'layer': 'moon'}}}):
            with self.subTest(broken=broken), self.assertRaises(rec.InvalidRequest):
                rec.check_request(broken)
        with self.assertRaises(rec.InvalidRequest):
            rec.with_settings(made['chat'], {'x': {'value': 1}})
        # What a host was called and where it was, when the request was made: kept to be shown, never used to reach it.
        named = rec.target('a41d', 'one', 'Study box', 'http://127.0.0.1:11434')
        self.assertEqual(named, {'hostId': 'a41d', 'model': 'one', 'hostName': 'Study box',
                                 'hostUrl': 'http://127.0.0.1:11434'})
        self.assertEqual(rec.target('a41d', 'one'), {'hostId': 'a41d', 'model': 'one'})
        for kind in ('chat', 'generate', 'decision', 'image'):
            record = {'kind': kind, 'target': named, **({'questions': {}} if kind == 'decision' else {})}
            self.assertEqual(rec.check_request(json.loads(json.dumps(record)))['target'], named)
        self.assertEqual(rec.check_request({'kind': 'chat', 'target': rec.target('a41d', 'one', '')})['target']['hostName'], '')
        # A comparison's editor, client state, holds at most EDITOR_BYTES as JSON.
        pair = [target, rec.target('b52e', 'two')]
        def size(record):
            return len(json.dumps(record['editor'], ensure_ascii=False).encode())

        def editor(wanted):
            # Counted in UTF-8 bytes: each é is two.
            record = {'kind': 'comparison', 'targets': pair, 'editor': {'settings': {'panel': {'schema_text': ''}}}}
            panel = record['editor']['settings']['panel']
            panel['schema_text'] = 'é' * ((wanted - size(record)) // 2)
            panel['schema_text'] += 'x' * (wanted - size(record))
            return record
        largest = editor(rec.EDITOR_BYTES)
        self.assertEqual(size(largest), rec.EDITOR_BYTES)
        self.assertIs(rec.check_request(largest), largest)
        largest['editor']['settings']['panel']['schema_text'] += 'x'
        with self.assertRaisesRegex(rec.InvalidRequest, f'^editor: {rec.EDITOR_BYTES + 1} bytes'):
            rec.check_request(largest)
        # A conversation's too.
        talk = {'kind': 'conversation', 'participants': [{'target': target}, {'target': pair[1]}], 'rounds': 2,
                'editor': largest['editor']}
        with self.assertRaisesRegex(rec.InvalidRequest, f'^editor: {rec.EDITOR_BYTES + 1} bytes'):
            rec.check_request(talk)
        self.assertEqual(rec.check_request(dict(talk, editor={'rounds': 2}))['editor'], {'rounds': 2})
        with self.assertRaises(rec.InvalidRequest):
            rec.check_request(dict(talk, editor=[]))
        # And a chat's (WP-34): the panel's state, kept per turn.
        chat = {'kind': 'chat', 'target': target, 'editor': largest['editor']}
        with self.assertRaisesRegex(rec.InvalidRequest, f'^editor: {rec.EDITOR_BYTES + 1} bytes'):
            rec.check_request(chat)
        self.assertEqual(rec.check_request(dict(chat, editor={'showStats': False}))['editor'], {'showStats': False})
        # A participant of a conversation keeps no editor of its own.
        with self.assertRaises(rec.InvalidRequest):
            rec.check_request(dict(talk, participants=[{'target': target, 'editor': {}}, {'target': pair[1]}],
                                   editor={}))

    def test_an_agent_s_recipes_for_its_sub_agents(self):
        # `agentRecipes` (WP-261): the ids of the saved prompt recipes an agent's run's sub-agents may run; an agent's
        # alone, a list of ids.
        made = rec.request_record('agent', agent_recipes=['r1', 'r2'])
        self.assertEqual(made['agentRecipes'], ['r1', 'r2'])
        self.assertEqual(agent_request.request_record(agent_recipes=['r1'])['agentRecipes'], ['r1'])
        self.assertEqual(agent_request.send_params('Go.', agent_recipes=('r1',))['metadata'][rec.EXT]['agentRecipes'],
                         ['r1'])
        for value in ('r1', [1], [''], {'r1': True}):
            with self.subTest(agentRecipes=value), self.assertRaises(rec.InvalidRequest):
                rec.check_request({'kind': 'agent', 'agentRecipes': value})
        for kind in ({'kind': 'recipe', 'recipeName': 'x'}, {'kind': 'chat', 'target': walks.TARGET}):
            with self.subTest(kind=kind['kind']), self.assertRaises(rec.InvalidRequest):
                rec.check_request({**kind, 'agentRecipes': ['r1']})

    def test_the_skills_an_agent_s_request_loads_for_its_run_alone(self):
        # `loadSkills` (WP-304): names, each once; one more than a client may name, which the engine adds.
        names = [f's{n}' for n in range(skill_choice.MOST_LOADS + 1)]
        for value in (['a.b-c_1'], names):
            with self.subTest(loadSkills=value):
                self.assertEqual(rec.request_record('agent', load_skills=value)['loadSkills'], value)
                self.assertEqual(agent_request.send_params('Go.', load_skills=value)['metadata'][rec.EXT]['loadSkills'],
                                 value)
        self.assertNotIn('loadSkills', agent_request.request_record(load_skills=[]))
        self.assertEqual((skill_choice.loads({}), skill_choice.loads({'loadSkills': ['a']})), ([], ['a']))
        for value in ('a', None, {'a': True}, [1], [''], ['a b'], ['.a'], ['a/b'], ['a', 'a'], ['x' * 65], [*names, 'z']):
            with self.subTest(loadSkills=value), self.assertRaisesRegex(
                    rec.InvalidRequest, '^loadSkills: .* is not what a agent request takes'):
                rec.check_request({'kind': 'agent', 'loadSkills': value})
        with self.assertRaises(rec.InvalidRequest):
            rec.check_request({'kind': 'recipe', 'recipeName': 'x', 'loadSkills': ['a']})

    def test_what_an_agent_s_request_chooses_of_skills(self):
        # `skills` (WP-303, `skill_choice`): an agent's alone; `{}` says something, None nothing.
        for value in ({}, {'on': False}, {'on': True, 'choices': {'a.b-c_1': 'off', 'x' * 64: 'choose', 'é': 'always'}},
                      {'choices': {f's{n}': 'off' for n in range(500)}}):
            with self.subTest(skills=str(value)[:60]):
                self.assertEqual(rec.request_record('agent', skills=value)['skills'], value)
                self.assertEqual(agent_request.send_params('Go.', skills=value)['metadata'][rec.EXT]['skills'], value)
        self.assertNotIn('skills', agent_request.request_record())
        for value in (None, True, ['a'], {'on': None}, {'on': 1}, {'names': []}, {'choices': ['a']}, {'choices': {'a': 'on'}},
                      {'choices': {'a': ['off']}}, {'choices': {'': 'off'}}, {'choices': {'.a': 'off'}},
                      {'choices': {'a b': 'off'}}, {'choices': {'x' * 65: 'off'}},
                      {'choices': {f's{n}': 'off' for n in range(501)}}):
            with self.subTest(skills=str(value)[:60]), self.assertRaisesRegex(
                    rec.InvalidRequest, '^skills: .* is not what a agent request takes'):
                rec.check_request({'kind': 'agent', 'skills': value})
        for kind in ({'kind': 'recipe', 'recipeName': 'x'}, {'kind': 'chat', 'target': walks.TARGET}):
            with self.subTest(kind=kind['kind']), self.assertRaises(rec.InvalidRequest):
                rec.check_request({**kind, 'skills': {}})

    def test_a_command_s_fields_and_the_typed_mark(self):
        # `canAnswer`, `askWindow`, `yes` and `keep` are any kind's (whether the sender may send them is the engine's
        # to say), built by the light builders; `yes` takes the four classes of `SKIPPABLE`, each once; `keep` one of
        # `KEEPS`.
        self.assertEqual(rec.COMMAND_FIELDS, ('canAnswer', 'askWindow', 'yes', 'keep', 'runGrants'))
        self.assertEqual(rec.KEEPS, ('none', 'activity', 'history'))
        # `runGrants` (WP-184), an agent's run's and a recipe's (for the New Agent, WP-230): one or more folders, each
        # a path and whether it was confirmed as holding the home folder.
        grants = [{'path': '/w'}, {'path': '/home/me', 'homeConfirmed': True}]
        agent = rec.request_record('agent', folder='/w', run_grants=grants)
        self.assertEqual(agent['runGrants'], grants)
        recipe = rec.request_record('recipe', document={'format': 1}, folder='/w', run_grants=grants)
        self.assertEqual(recipe['runGrants'], grants)
        for value in ([], [{}], [{'path': 1}], [{'path': '/w', 'homeConfirmed': 'yes'}], [{'path': '/w', 'trust': 'ask'}],
                      {'path': '/w'}, ['/w']):
            with self.subTest(runGrants=value), self.assertRaises(rec.InvalidRequest):
                rec.check_request({'kind': 'agent', 'runGrants': value})
        with self.assertRaises(rec.InvalidRequest):
            rec.check_request({'kind': 'tool', 'name': 'x', 'runGrants': [{'path': '/w'}]})
        for keep in rec.KEEPS:
            made = rec.request_record('chat', target=walks.TARGET, keep=keep)
            self.assertEqual((made['keep'], rec.keep_of(made)), (keep, keep))
        self.assertIsNone(rec.keep_of({'kind': 'tool', 'name': 'x'}))
        for value in (False, True, None, 'None', 'saved', ['none']):
            with self.subTest(keep=value), self.assertRaises(rec.InvalidRequest):
                rec.check_request({'kind': 'tool', 'name': 'x', 'keep': value})
        self.assertEqual(SKIPPABLE, ('paid', 'read', 'write', 'network'))
        tool = rec.request_record('tool', name='kit_read', arguments={}, can_answer=True, yes=list(SKIPPABLE))
        self.assertEqual(tool, {'kind': 'tool', 'name': 'kit_read', 'arguments': {}, 'canAnswer': True,
                                'yes': ['paid', 'read', 'write', 'network']})
        chat = rec.request_record('chat', target=walks.TARGET, can_answer=False, yes=['paid'])
        params = rec.send_params(rec.message('m', rec.ROLE_USER, [rec.text_part('Hi')]), chat)
        self.assertEqual(rec.read_send(json.loads(json.dumps(params))).request, chat)
        self.assertEqual(rec.check_request({'kind': 'tool', 'name': 'x', 'yes': []})['yes'], [])
        for value in (['execute'], ['paid', 'paid'], 'paid', ['Paid'], [None], [1], {'paid': True}, ['all']):
            with self.subTest(yes=value), self.assertRaisesRegex(
                    rec.InvalidRequest, r'^yes: .* is not a list of paid, read, write, network, each at most once'):
                rec.check_request({'kind': 'tool', 'name': 'x', 'yes': value})
        for value in (1, 'true', None, []):
            for field in ('canAnswer', 'askWindow'):
                with self.subTest(field=field, value=value), self.assertRaises(rec.InvalidRequest):
                    rec.check_request({'kind': 'tool', 'name': 'x', field: value})
        self.assertIs(rec.check_request({'kind': 'tool', 'name': 'x', 'askWindow': True})['askWindow'], True)
        # The typed mark is the daemon's: refused from a client whatever its value, written by `with_settings`.
        self.assertIn('typed', rec.DAEMON_FIELDS)
        for value in (True, False, 1, 'yes'):
            with self.subTest(typed=value), self.assertRaises(rec.InvalidRequest):
                rec.check_request({'kind': 'tool', 'name': 'x', 'typed': value})
        with self.assertRaisesRegex(rec.InvalidRequest, '^typed: the daemon writes'):
            rec.check_request({'kind': 'tool', 'name': 'x', 'typed': True})
        kept = rec.with_settings({'kind': 'tool', 'name': 'x'}, {}, 'cli', typed=True)
        self.assertEqual((kept['typed'], kept['profile']), (True, 'cli'))
        self.assertNotIn('typed', rec.with_settings({'kind': 'tool', 'name': 'x'}, {}, 'cli'))
        with self.assertRaises(rec.InvalidRequest):
            rec.check_request({'kind': 'tool', 'name': 'x', 'typed': False}, from_client=False)


class StoreAgreementTests(unittest.TestCase):
    """An event built here goes through the real store, replay and the derived rows and comes back as expected."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = DatabaseManager(str(Path(temp.name) / 'tureen.db'))
        self.addCleanup(self.db.close)
        self.runs = self.db.runs

    def write(self, walk):
        """Write a walk as the engine would: in its order, a stretch's opening state in its RUN_STARTED's
        transaction, and the text of what streams kept on the event that opened it."""
        self.runs.create_session(walk.thread_id, walk.request['kind'], 'A walk', at=walks.AT)
        starts, text, held = {}, {}, None
        for index, (what, first, second) in enumerate(walk.timeline):
            at = walks.AT + index
            if what == 'change':
                item, state = first, second
                said = item.get('statusUpdate', {}).get('status', {}).get('message')
                following = walk.timeline[index + 1] if index + 1 < len(walk.timeline) else ('none', None, None)
                if index == 0:
                    self.runs.start_run(walk.thread_id, walk.task_id, walk.request['kind'], walk.request, item, at=at)
                elif state == rec.WORKING and following[0] == 'event' and following[2]['type'] == ev.RUN_STARTED:
                    held = RunChange(item, state, said)
                else:
                    self.runs.record_change(walk.task_id, RunChange(item, state, said), at=at)
                continue
            sequence, event = first, second
            if sequence is None:
                key = event.get('messageId') or event['toolCallId']
                text[key] = text.get(key, '') + event['delta']
                self.runs.set_content(walk.task_id, starts[key], text[key])
                continue
            stretch = [run for begun, run in walk.stretches if begun <= sequence][-1]
            self.runs.append_event(walk.task_id, stretch, event, at=at, change=held)
            held = None
            if event['type'] in ev.CONTENT:
                starts[event.get('messageId') or event['toolCallId']] = sequence
                text.pop(event.get('messageId') or event['toolCallId'], None)

    def test_a_chat_turn_goes_through_the_store_and_comes_back(self):
        walk = walks.chat_turn()
        self.write(walk)
        run = self.runs.get_run(walk.task_id)
        self.assertEqual((run['state'], run['generation'], run['last_sequence'], run['request']),
                         (rec.COMPLETED, len(walk.changes), walk.sequence, walk.request))
        log = self.runs.read_events(walk.task_id)
        self.assertEqual([(row['sequence'], row['event']) for row in log], walk.stored_events())
        sent = replay(log)
        for _s, event in sent:
            validate_event(event)
        StreamOrder(walk.thread_id).check_all(event for _s, event in sent)
        # Replay gives the same content in fewer pieces: one passing event for each start that had any.
        joined = {e['messageId']: e['delta'] for s, e in sent if s is None}
        self.assertEqual(joined, {'r1': 'The user asks why the sky is blue.',
                                  walks.ident('m1'): 'Sunlight is scattered by the air.'})
        for (generation, _at, record), item in zip(self.runs.read_changes(walk.task_id), walk.changes):
            self.assertEqual(rec.item_generation(record), generation)
            self.assertEqual({k: v for k, v in next(iter(record.values())).items() if k != 'timestamp'},
                             {k: v for k, v in next(iter(item.values())).items() if k != 'timestamp'})
        messages = self.runs.context_messages(walk.thread_id)
        self.assertEqual([(m['uid'], m['role'], m['content']) for m in messages],
                         [(walks.ident('u1'), 'user', 'Why is the sky blue?'),
                          (walks.ident('m1'), 'assistant', 'Sunlight is scattered by the air.')])

    def test_the_second_answer_is_refused_by_number(self):
        walk = walks.approval()
        self.write(walk.cut(8))  # the window's answer taken, the stretch not yet open
        waiting = next(g for g, state in walk.states if state == rec.AUTH_REQUIRED)
        self.assertEqual(self.runs.get_run(walk.task_id)['generation'], waiting + 2)
        late = rec.read_send(walk.sent[2])
        self.assertEqual(late.if_generation_match, waiting)
        with self.assertRaises(StaleGeneration):
            self.runs.record_change(walk.task_id, RunChange(rec.message_update(walk.task_id, walk.thread_id, late.message)),
                                    expected_generation=late.if_generation_match)
        self.assertEqual(self.runs.get_run(walk.task_id)['generation'], waiting + 2)

    def test_an_approval_s_two_stretches_go_through_the_store(self):
        walk = walks.approval()
        self.write(walk)
        self.assertEqual(self.runs.get_run(walk.task_id)['state'], rec.COMPLETED)
        sent = replay(self.runs.read_events(walk.task_id))
        StreamOrder(walk.thread_id).check_all(event for _s, event in sent)
        tool = [m for m in self.runs.context_messages(walk.thread_id) if m['role'] == 'tool']
        self.assertEqual([(m['uid'], m['tool_call_id'], m['content']) for m in tool],
                         [(walks.ident('t4'), 'c4', 'Everything up-to-date')])
        calls = [m['tool_calls'] for m in self.runs.context_messages(walk.thread_id) if m['tool_calls']]
        self.assertEqual([[(c['id'], c['function']['name']) for c in held] for held in calls], [[('c4', 'shell')]])

    def test_the_restart_rule_writes_valid_events_and_a_stamped_change(self):
        walk = walks.chat_turn()
        self.write(walk.cut(7))  # the daemon stopped while the reply was being written
        [closed] = self.runs.close_interrupted(at=walks.AT + 500)
        self.assertEqual(closed['state'], rec.FAILED)
        log = self.runs.read_events(walk.task_id)
        order = StreamOrder(walk.thread_id)
        for _s, event in replay(log):
            order.check(event)
        self.assertEqual(log[-1]['event'], ev.run_error('Interrupted', 'interrupted'))
        generation, _at, record = self.runs.read_changes(walk.task_id)[-1]
        rec.check('StreamResponse', record)
        self.assertEqual(rec.item_generation(record), generation)
        self.assertEqual(record['statusUpdate']['timestamp'], rec.timestamp(walks.AT + 500))


class SchemaTests(unittest.TestCase):
    def test_the_vendored_schema_is_agui_s_own_with_its_licence(self):
        loaded = schema.schema()
        self.assertEqual(loaded['$schema'], 'https://json-schema.org/draft/2020-12/schema')
        self.assertEqual(loaded['$id'], 'https://ag-ui.com/spec/1.0/schema.json')
        self.assertEqual(len(schema.event_definitions()), 31)
        self.assertIn('MIT License', schema.LICENSE.read_text())
        notices = (ROOT / 'THIRD-PARTY-NOTICES').read_text()
        self.assertIn('src/engine/schema/schema.json', notices)
        self.assertIn('ed94ca4a3240527d3ef20fd0f0cc63501f44e469', notices)
        if AGUI_CHECKOUT.exists():
            self.assertEqual(schema.PATH.read_bytes(), AGUI_CHECKOUT.read_bytes())

    def test_the_inlined_check_gives_the_verdicts_of_the_schema_s_own(self):
        fixtures = AGUI_CHECKOUT.parent / 'fixtures'
        streams = AGUI_CHECKOUT.parent / 'conformance' / 'streams'
        samples = [(schema.event_definitions().get(e.get('type')), e)
                   for walk in walks.all_walks(artifact_url) for e in walk.stream()]
        if fixtures.exists():
            # AG-UI's own fixtures: each document of a definition, valid or invalid.
            for path in sorted(fixtures.glob('*/*/*.json')):
                if path.name.endswith('.expect.json'):
                    continue
                definition, verdict = path.parent.parent.name, path.parent.name
                document = json.loads(path.read_text())
                with self.subTest(fixture=str(path.relative_to(fixtures))):
                    self.assertEqual(schema.validator(definition).is_valid(document), verdict == 'valid')
                samples.append((definition, document))
            for path in sorted(streams.glob('*.json')):
                samples += [(schema.event_definitions().get(e.get('type')), e)
                            for e in json.loads(path.read_text())['stream'] if isinstance(e, dict)]
        for definition, document in samples:
            if definition is None:
                continue
            with self.subTest(definition=definition, document=document):
                self.assertEqual(schema.validator(definition).is_valid(document),
                                 schema.reference_validator(definition).is_valid(document))
        self.assertGreater(len(samples), 100 if fixtures.exists() else 50)

    def test_the_build_installs_the_engine_with_its_schema_and_licence(self):
        build = (ROOT / 'src' / 'meson.build').read_text()
        engine = ROOT / 'src' / 'engine'
        for path in sorted(engine.rglob('*')):
            if path.is_file() and '__pycache__' not in path.parts:
                with self.subTest(path=str(path.relative_to(engine))):
                    self.assertIn(f"'{path.relative_to(ROOT / 'src').as_posix()}'", build)
        self.assertIn("install_dir: moduledir / 'engine' / 'schema'", build)
        self.assertRegex(build, r"(?s)tureen_engine_schema = \[[^]]*'engine/schema/schema\.json'[^]]*'engine/schema/LICENSE'")

    def test_a_fault_is_named_with_its_path(self):
        with self.assertRaises(InvalidEvent) as caught:
            validate_event({'type': 'RUN_FINISHED', 'threadId': 't', 'runId': 'r',
                            'usage': [{'provider': 'p', 'inputTokens': -1}]})
        self.assertEqual(caught.exception.path, ('usage', 0, 'inputTokens'))
        self.assertIn('usage/0/inputTokens', str(caught.exception))
        for broken in (None, [], {'type': 'NOT_AN_EVENT'}, {'type': 'RUN_ERROR'}):
            with self.subTest(broken=broken), self.assertRaises(InvalidEvent):
                validate_event(broken)

    def test_validation_is_fast_enough_for_thousands_of_events(self):
        sample = [event for walk in walks.all_walks(artifact_url) for event in walk.stream()]
        for event in sample:
            validate_event(event)  # validators built once
        began = time.perf_counter()
        rounds = max(1, 2000 // len(sample))
        for _ in range(rounds):
            for event in sample:
                validate_event(event)
        each = (time.perf_counter() - began) / (rounds * len(sample))
        piece = ev.text_message_content('m', 'x')
        began = time.perf_counter()
        for _ in range(1000):
            validate_event(piece)
        small = (time.perf_counter() - began) / 1000
        print(f'\nAG-UI schema check: {each * 1e6:.0f} µs an event over the walks ({rounds * len(sample)} checked); '
              f'{small * 1e6:.0f} µs a TEXT_MESSAGE_CONTENT')
        self.assertLess(each, 0.005)


if __name__ == '__main__':
    unittest.main()
