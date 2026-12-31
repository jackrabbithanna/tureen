"""An agent's run without widgets (WP-100): the request, the system prompt, the loop through the engine with a scripted
host and the kit's tools, its turns and their limit, the small-model rules, a stop, a failure, an approval across a
restart, the profile a run starts from, and each request sending the one before it whole (WP-251)."""
import json
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import engine_modes
import test_engine
import test_tool_run
from engine_kind import WAIT
from pdf_kit import TWO_PAGES, encoded
from provider_fixture import READING, provider_patch
from src.agent import loop, presets, request
from src.agent.loop import AgentKind, NUDGE, request_record, send_params, system_prompt
from src.engine import engine as engine_module
from src.engine import events as ev
from src.engine import records as rec
from src.engine.errors import InvalidParamsError
from src.runtime import APP_KINDS
from src.settings_registry import AGENT_PROMPT, DEFAULT_AGENT_PROMPT
from test_chat_run import (DECLINED, DECLINED_PLAIN, LoopCase, answering, bare, broken, call, carrying, declined, done,
                           piece, waiting, wire_checked)
from src.providers import PROVIDERS, REFUSAL
from src.tools import READ, Risk, RoleUnbound
from src.tools.executor import Executor
from tool_kit import Roled

ROOT = Path(__file__).resolve().parents[1]
TARGET = rec.target('a41d', 'one')
TURNS = 'limits.max_turns'
MINUTES = 'limits.max_minutes'


class AgentCase(LoopCase):
    """The application's agent kind with the chat's scripted host and the kit's tools, which the one default has on
    beside the product's (the kit is a source of its own), with none of the loop's own; the scripted kinds under every
    other name but the chat's."""
    leave_out = ('chat', 'agent')

    def setUp(self):
        agent = presets.PRESETS[presets.AGENT]
        kit = presets.Preset(agent.name, (*agent.sources, 'kit'), agent.prompt)
        preset = patch.dict(presets.PRESETS, {presets.AGENT: kit})
        preset.start()
        self.addCleanup(preset.stop)
        # The models the host has loaded, which a run asks the context of (`agent.context`): none, unless a test says.
        running = provider_patch('running', return_value=[])
        self.running = running.start()
        self.addCleanup(running.stop)
        super().setUp()

    def run_agent(self, *replies, prompt='Do it.', target=TARGET, profile='tab', **fields):
        """An agent's run whose model gives `replies` in order (each a list of chunks), started from `profile`; the
        task once it waits or ends."""
        self.script += [answering(*chunks) for chunks in replies]
        task = self.sent(send_params(prompt, target, **fields), profile)
        return self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)

    def sent(self, params, profile='tab'):
        """Send from `profile`: in process the engine is told it; over the socket, on a connection of the kind that
        starts runs from it."""
        if profile == 'tab':
            return self.engine.send(params)
        if getattr(self, 'mode', None) == 'socket' and profile in test_tool_run.CLIENT_KIND:
            return test_tool_run.ToolCase.client_of(self, test_tool_run.CLIENT_KIND[profile]).send(params)
        return test_tool_run.in_process(self.engine).send(params, profile)

    def steps(self, task_id):
        return [(event['type'], event['stepName']) for _s, event in self.stored(task_id)
                if event['type'] in (ev.STEP_STARTED, ev.STEP_FINISHED)]

    def answer_text(self, task_id):
        artifact, = [item['artifactUpdate']['artifact'] for item in self.changes(task_id) if 'artifactUpdate' in item]
        return artifact['parts']

    def asked(self, task_id):
        item, = self.closing(task_id)['outcome']['interrupts']
        return item


class RequestTests(unittest.TestCase):
    def test_the_record_and_the_message(self):
        record = request_record(TARGET, system='Be brief.', thinking=True)
        self.assertEqual(record, {'kind': 'agent', 'target': TARGET, 'system': 'Be brief.', 'thinking': True})
        self.assertEqual(request_record(), {'kind': 'agent'})
        params = send_params('Tidy the notes.', TARGET, context_id='c1')
        self.assertEqual(params['metadata'][rec.EXT], {'kind': 'agent', 'target': TARGET})
        self.assertEqual((params['message']['contextId'], params['message']['parts']),
                         ('c1', [rec.text_part('Tidy the notes.')]))
        with self.assertRaises(rec.InvalidRequest):
            rec.request_record('agent', target={'hostId': 'a41d'})

    def test_the_system_prompt_has_the_fixed_part_then_the_editable_one(self):
        made = system_prompt('  Be brief.  ', [('writer', 'chat', ('Local', 'one')), ('judge', 'decision', None)],
                             [(None, None), ('Local', None), ('OpenRouter', 'two')])
        self.assertTrue(made.startswith(loop.RULES))
        self.assertIn('{{text#1}}', made)
        self.assertIn('{{=text#1}}', made)
        self.assertIn('{"ref": "image#2"}', made)
        self.assertIn('- writer (chat): one on Local\n- judge (decision): bound to no model', made)
        self.assertIn('You may name any model on any host, any model on Local, two on OpenRouter.', made)
        self.assertTrue(made.endswith('\n\nBe brief.'))
        self.assertIn('You may name no model.', system_prompt('', [], []))
        self.assertFalse(system_prompt('', [], []).endswith('\n'))

    def test_the_request_is_light_enough_for_the_window(self):
        made = subprocess.run([sys.executable, '-c', 'import json, sys; import src.agent.request; '
                               'print(json.dumps(sorted(sys.modules)))'], cwd=ROOT, capture_output=True, text=True,
                              timeout=60)
        self.assertEqual(made.returncode, 0, made.stderr)
        loaded = set(json.loads(made.stdout))
        for name in ('src.agent.loop', 'src.tools.executor', 'src.chat_run', 'src.providers', 'src.storage'):
            self.assertNotIn(name, loaded)
        self.assertIs(loop.send_params, request.send_params)

    def test_the_kind_is_the_applications(self):
        self.assertIn(AgentKind, APP_KINDS)
        self.assertEqual((AgentKind.name, AgentKind.steerable, AgentKind.pausable), ('agent', True, True))
        self.assertEqual((loop.turn_of('turn 3'), loop.turn_of('turn'), loop.turn_of('plan 2'), loop.turn_of(None)),
                         (3, 0, 0, 0))


class LoopTests(AgentCase):
    def test_a_run_calls_two_tools_and_answers_a_turn_a_step(self):
        task = self.run_agent([piece('Reading.', calls=[call('kit_read', key='a')]), done(10, 2)],
                              [piece(calls=[bare('kit_counted')]), done(12, 3)],
                              [piece('All done.'), done(20, 4)])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.kit['kit_read'].calls, [{'key': 'a'}])
        self.assertEqual(self.kit['kit_counted'].calls, [{}])
        self.assertEqual(self.answer_text(task['id']), [rec.text_part('All done.')])
        self.assertEqual(self.ended(task['id']), [('kit_read', 'ok', None), ('kit_counted', 'ok', None)])
        # Every tool of the preset's sources is offered, the product's and the kit's.
        offered = {tool['function']['name'] for tool in self.calls[0]['tools']}
        self.assertLessEqual({'kit_read', 'kit_counted', 'generate_text', 'decide', 'fetch_url'}, offered)
        # The system prompt first: Tureen's part, then the setting's default.
        system = self.given()[0]
        self.assertEqual(system['role'], 'system')
        self.assertTrue(system['content'].startswith(loop.RULES))
        self.assertTrue(system['content'].endswith(DEFAULT_AGENT_PROMPT))
        self.assertIn('- orchestrator (chat): bound to no model', system['content'])
        self.assertEqual([message['role'] for message in self.given()[1:]],
                         ['user', 'assistant', 'tool', 'assistant', 'tool'])
        wire_checked(self, self.given()[1:])
        # A step for each turn, each closed before the next.
        self.assertEqual(self.steps(task['id']), [(kind, f'turn {number}') for number in (1, 2, 3)
                                                 for kind in (ev.STEP_STARTED, ev.STEP_FINISHED)])
        # One stretch; its closing says what the three replies and the counted tool used.
        self.assertEqual(len(self.stored_of(task['id'], ev.RUN_STARTED)), 1)
        one = [[ev.token_usage('ollama', 'one', prompt, output)] for prompt, output in ((10, 2), (12, 3), (20, 4))]
        self.assertEqual(self.closing(task['id'])['usage'],
                         ev.add_usage(one[0], one[1], [ev.token_usage('ollama', 'other', 3, 4)], one[2]))
        self.assertEqual(self.ours(self.closing(task['id']))['cost'], ev.cost(0.25))
        self.assertWellFormed(task['id'])

    def test_a_refused_call_is_read_by_the_model_which_recovers(self):
        self.db.rules.add('tool', 'deny', tool='kit_write')
        task = self.run_agent([piece(calls=[call('kit_write', key='a', lines=['x'])]), done()],
                              [piece(calls=[call('kit_read', key='a')]), done()],
                              [piece('Read it instead.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.ended(task['id']), [('kit_write', 'refused', 'deny'), ('kit_read', 'ok', None)])
        refusal = self.stored_of(task['id'], ev.TOOL_CALL_RESULT)[0]['content']
        self.assertEqual(self.calls[1]['messages'][-1], {'role': 'tool', 'content': refusal, 'tool_name': 'kit_write'})
        self.assertEqual(self.kit['kit_write'].calls, [])
        self.assertEqual(self.kit['kit_read'].calls, [{'key': 'a'}])

    def test_a_malformed_call_goes_back_as_an_error_and_counts_as_a_turn(self):
        self.db.settings.set(TURNS, 2)
        bad = {'function': {'name': 'kit_read', 'arguments': 'not an object'}}
        task = self.run_agent([piece(calls=[bad]), done()], [piece(calls=[call('nothing_of_the_kind')]), done()])
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        self.assertEqual(len(self.calls), 2)  # the third turn is asked about, not made
        self.assertEqual(self.ended(task['id']), [('kit_read', 'invalid', 'malformed'),
                                                  ('nothing_of_the_kind', 'invalid', 'unknown')])
        note = self.calls[1]['messages'][-1]
        self.assertEqual(note['role'], 'user')
        self.assertIn('could not be read', note['content'])
        item = self.asked(task['id'])
        self.assertEqual((item['reason'], self.ours(item)['limit']['key'], self.ours(item)['limit']['value']),
                         (ev.LIMIT, TURNS, 2))
        self.assertEqual(self.kit['kit_read'].calls, [])
        self.assertWellFormed(task['id'])

    def test_a_pdf_goes_apart_from_the_images_to_a_model_that_reads_one_its_pages_counted_in_the_fullness(self):
        """WP-253: the split (`documents`, not `images`), `reads_documents` by the model's details, and `fullness`
        given the type's page figure, or none where the model reads none."""
        registered = patch.dict(PROVIDERS, READING)
        registered.start()
        self.addCleanup(registered.stop)
        self.db.hosts.add_host('c63f', 'Reading', 'http://127.0.0.1:9', False, provider='reading')
        listed = self.context.services.catalog.models.side_effect
        catalog = patch.object(self.context.services.catalog, 'models', side_effect=lambda connection, cancel=None,
                               refresh=False: [*listed(connection, cancel, refresh),
                                               ('reader', {'capabilities': ['completion', 'tools', 'documents']})])
        catalog.start()
        self.addCleanup(catalog.stop)
        self.script.append(answering(piece('A heron.'), done()))
        params = send_params('Read it.', rec.target('c63f', 'reader'))
        params['message']['parts'].append(rec.raw_part(TWO_PAGES, 'application/pdf', 'birds.pdf'))
        with patch.object(loop, 'fullness', wraps=loop.fullness) as measured:
            task = self.reach(self.sent(params)['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        asked = self.calls[-1]['messages'][-1]
        self.assertEqual((asked['content'], asked['documents'], 'images' in asked),
                         ('Read it.', [{'data': encoded(), 'pages': 2}], False))
        self.assertEqual(measured.call_args.args[-1], 100)
        # A later turn on a model that reads none: left out, and no page counted.
        self.script.append(answering(piece('Fine.'), done()))
        with patch.object(loop, 'fullness', wraps=loop.fullness) as measured:
            later = self.run_agent(prompt='And now?', context_id=task['contextId'])
        self.assertEqual(later['status']['state'], rec.COMPLETED)
        self.assertFalse(any('documents' in message for message in self.calls[-1]['messages']))
        self.assertEqual(measured.call_args.args[-1], 0)


def serialised(request):
    """A request as its bytes: the tools offered, the system prompt, and each message, in order."""
    return (json.dumps(request.get('tools')), json.dumps(request['messages'][0]),
            [json.dumps(message) for message in request['messages'][1:]])


class SameBytesTests(AgentCase):
    """What an agent sends is the same from one request to the next up to what is new (WP-251), so that a host's prompt
    cache reads all that came before: the tools, the system prompt and every message the request before sent are
    sent again, the same bytes in the same order, by each request of a stretch and by the first of the next turn."""

    def assertPrefix(self, before, after):
        tools, system, messages = serialised(before)
        later_tools, later_system, later = serialised(after)
        self.assertEqual(later_tools, tools)
        self.assertEqual(later_system, system)
        self.assertGreater(len(later), len(messages))
        self.assertEqual(later[:len(messages)], messages)

    def test_each_request_sends_the_one_before_it_whole_and_so_does_the_next_turn(self):
        task = self.run_agent([piece('Reading.', calls=[call('kit_read', key='a')]), done(10, 2)],
                              [piece(calls=[bare('kit_counted')]), done(12, 3)],
                              [piece('One more.', calls=[call('kit_read', key='b'), bare('kit_counted')]), done(14, 3)],
                              [piece('All done.'), done(20, 4)])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.calls), 4)
        for before, after in zip(self.calls, self.calls[1:]):
            with self.subTest(request=self.calls.index(after)):
                self.assertPrefix(before, after)
        # The next turn of the session: its first request sends the last one of the turn before whole.
        later = self.run_agent([piece(calls=[call('kit_read', key='c')]), done(30, 2)], [piece('Done.'), done(31, 2)],
                               prompt='And c?', context_id=task['contextId'])
        self.assertEqual(later['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.calls), 6)
        self.assertPrefix(self.calls[3], self.calls[4])
        self.assertPrefix(self.calls[4], self.calls[5])
        # What came between: the last reply of the first turn and the new message, nothing else.
        self.assertEqual([message['role'] for message in self.calls[4]['messages'][len(self.calls[3]['messages']):]],
                         ['assistant', 'user'])
        self.assertWellFormed(later['id'])


class LimitTests(AgentCase):
    def test_the_turn_limit_asks_and_a_raise_allows_as_many_again(self):
        self.db.settings.set(TURNS, 1)
        task = self.run_agent([piece(calls=[call('kit_read', key='a')]), done()])
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        item = self.asked(task['id'])
        self.assertEqual(item['message'], 'This run has reached its limit of turns: 1. Allow 1 more?')
        self.assertEqual([option['optionId'] for option in self.ours(item)['options']], ['limit_raise', 'limit_finish'])
        self.assertEqual(self.ours(item)['calls'], [])
        self.script += [answering(piece(calls=[call('kit_read', key='b')]), done())]
        task = self.respond(task['id'], 'limit_raise')
        # One more turn was allowed: it ran its call, and the next is asked about again.
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        self.assertEqual(self.kit['kit_read'].calls, [{'key': 'a'}, {'key': 'b'}])
        self.assertEqual(self.ours(self.asked(task['id']))['limit']['raised'], 1)
        # Asked again with the limit as it now stands, and what a raise adds.
        self.assertEqual(self.asked(task['id'])['message'], 'This run has reached its limit of turns: 2. Allow 1 more?')
        self.script += [answering(piece('Both read.'), done())]
        task = self.respond(task['id'], 'limit_raise')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.answer_text(task['id']), [rec.text_part('Both read.')])
        self.assertEqual(len(self.calls), 3)
        self.assertEqual([name for kind, name in self.steps(task['id']) if kind == ev.STEP_STARTED],
                         ['turn 1', 'turn 2', 'turn 3'])
        self.assertWellFormed(task['id'])

    def test_finish_here_completes_with_the_limit_named(self):
        self.db.settings.set(TURNS, 1)
        task = self.run_agent([piece('Looking.', calls=[call('kit_read', key='a')]), done()])
        task = self.respond(task['id'], 'limit_finish')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.calls), 1)
        figures = self.ours(self.closing(task['id']))
        self.assertEqual((figures['limit'], figures['note']), ({'key': TURNS, 'value': 1}, 'Limit reached'))
        self.assertEqual(self.answer_text(task['id']), [rec.text_part('Looking.')])
        self.assertWellFormed(task['id'])

    def test_with_nobody_to_ask_the_run_completes_at_the_limit(self):
        self.db.settings.set(TURNS, 1)
        task = self.run_agent([piece('Looking.', calls=[call('kit_read', key='a')]), done()], profile='cli')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.ours(self.closing(task['id']))['limit'], {'key': TURNS, 'value': 1})


    def test_a_limit_after_replies_that_only_called_ends_with_the_last_reply_that_said_something(self):
        self.db.settings.set(TURNS, 2)
        task = self.run_agent([piece('Looking.', calls=[call('kit_read', key='a')]), done()],
                              [piece(calls=[call('kit_read', key='b')]), done()])
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        for answer in ('limit_finish', None):
            with self.subTest(answer=answer):
                if answer is None:
                    task = self.run_agent([piece('Looking.', calls=[call('kit_read', key='a')]), done()],
                                          [piece(calls=[call('kit_read', key='b')]), done()])
                task = self.respond(task['id'], answer)
                self.assertEqual(task['status']['state'], rec.COMPLETED)
                self.assertEqual(self.ours(self.closing(task['id']))['limit'], {'key': TURNS, 'value': 2})
                self.assertEqual(self.answer_text(task['id']), [rec.text_part('Looking.')])
                self.assertWellFormed(task['id'])


class TimeLimitTests(AgentCase):
    """The run's time limit (WP-263): the executor's clock is moved ahead of the log's own times, with no sleep."""

    def setUp(self):
        super().setUp()
        self.db.settings.set(MINUTES, 1)

    def ahead(self, seconds):
        """The executor's present `seconds` ahead of the times the engine writes, from now on."""
        self.context.executor.clock = lambda: time.time() + seconds

    def in_flight(self, seconds, *chunks):
        """A reply whose request moves the clock ahead while it is in flight: the request is not cut, its calls run,
        and the limit is met at the next request."""
        def chat(kwargs):
            self.ahead(seconds)
            yield from chunks
        return chat

    def test_reached_before_a_request_it_asks_and_a_raise_is_read_back_in_the_next_stretch(self):
        self.ahead(3600)
        task = self.run_agent([piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        self.assertEqual(self.calls, [])  # asked before the first request
        item = self.asked(task['id'])
        self.assertEqual(item['message'], 'This run has reached its time limit of 1 minute. Allow 1 more?')
        self.assertEqual(self.ours(item)['limit']['key'], MINUTES)
        # A raise gives the setting's minute of further work from where the run stands: here an hour past it.
        raised = self.ours(item)['limit']['raise']
        self.assertAlmostEqual(raised, 60, delta=1)
        self.assertEqual([option['optionId'] for option in self.ours(item)['options']], ['limit_raise', 'limit_finish'])
        # Ninety seconds into the next stretch: past the setting, within the raise, read back from the log.
        self.ahead(90)
        task = self.respond(task['id'], 'limit_raise')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.answer_text(task['id']), [rec.text_part('Done.')])
        self.assertEqual(Executor._fold(self.db.runs.read_events(task['id'])).raised_minutes, raised)
        self.assertWellFormed(task['id'])

    def test_a_request_in_flight_is_not_cut_and_finish_here_completes_with_the_limit_named(self):
        self.script.append(self.in_flight(3600, piece('Looking.', calls=[call('kit_read', key='a')]), done()))
        task = self.run_agent()
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        self.assertEqual((len(self.calls), self.kit['kit_read'].calls), (1, [{'key': 'a'}]))
        task = self.respond(task['id'], 'limit_finish')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        figures = self.ours(self.closing(task['id']))
        self.assertEqual((figures['limit'], figures['note']), ({'key': MINUTES, 'value': 1}, 'Limit reached'))
        self.assertEqual(self.answer_text(task['id']), [rec.text_part('Looking.')])
        self.assertWellFormed(task['id'])

    def test_a_raise_after_a_request_that_ran_far_past_the_limit_gives_the_setting_s_minutes_of_further_work(self):
        # The engine's times and the executor's clock moved ahead together, as one clock of the test's: what a
        # request in flight worked past the limit is in the log, and the raise covers it.
        shift = [0.0]
        moved = SimpleNamespace(time=lambda: time.time() + shift[0], monotonic=time.monotonic)
        kept = patch.object(engine_module, 'time', moved)
        kept.start()
        self.addCleanup(kept.stop)
        self.context.executor.clock = moved.time

        def worked(seconds, *chunks):
            def chat(kwargs):
                shift[0] += seconds
                yield from chunks
            return chat
        self.script.append(worked(3600, piece('Looking.', calls=[call('kit_read', key='a')]), done()))
        task = self.run_agent()
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        item = self.asked(task['id'])
        self.assertEqual(item['message'], 'This run has reached its time limit of 1 minute. Allow 1 more?')
        first = self.ours(item)['limit']['raise']
        # Raised: the next request is made, and the run is not asked again at once; thirty seconds of further work
        # leave it going on, and past the setting's minute more it is asked again.
        self.script += [worked(30, piece('More.', calls=[call('kit_read', key='b')]), done()),
                        worked(40, piece('Again.', calls=[call('kit_read', key='c')]), done())]
        task = self.respond(task['id'], 'limit_raise')
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        self.assertEqual(len(self.calls), 3)
        self.assertEqual(self.kit['kit_read'].calls, [{'key': 'a'}, {'key': 'b'}, {'key': 'c'}])
        item = self.asked(task['id'])
        self.assertEqual(self.ours(item)['limit']['key'], MINUTES)
        self.assertGreater(self.ours(item)['limit']['raised'], 59)
        self.assertEqual(item['message'], 'This run has reached its time limit of 61 minutes. Allow 1 more?')
        self.assertGreater(first, 59)  # the first raise: the setting's minute and the hour worked past it
        self.assertWellFormed(task['id'])

    def test_with_nobody_to_ask_the_run_fails_in_words(self):
        self.db.settings.set(MINUTES, 2, profile='cli')
        self.script.append(self.in_flight(3600, piece('Looking.', calls=[call('kit_read', key='a')]), done()))
        task = self.run_agent(profile='cli')
        self.assertEqual(task['status']['state'], rec.FAILED)
        self.assertEqual(self.kit['kit_read'].calls, [{'key': 'a'}])
        closing = self.closing(task['id'])
        self.assertEqual((closing['type'], closing['code'], closing['message']),
                         (ev.RUN_ERROR, 'limit', 'This run reached its time limit of 2 minutes.'))
        self.assertEqual(len(self.calls), 1)
        self.assertWellFormed(task['id'])


class StopTests(AgentCase):
    def test_a_stop_during_a_request(self):
        entered = threading.Event()
        self.script.append(waiting(entered, [piece('Thinking about')]))
        task = self.sent(send_params('Do it.', TARGET))
        self.assertTrue(entered.wait(WAIT))
        self.engine.cancel_task({'id': task['id']})
        self.reach(task['id'], rec.CANCELED)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual([fields.get('text') for fields in self.messages(task['id'])], ['Do it.', 'Thinking about'])
        self.assertEqual(self.steps(task['id']), [(ev.STEP_STARTED, 'turn 1'), (ev.STEP_FINISHED, 'turn 1')])
        self.assertWellFormed(task['id'])

    def test_a_stop_during_a_tool(self):
        held = self.kit['kit_wait']
        self.script.append(answering(piece('Waiting.', calls=[bare('kit_wait')]), done(5, 1)))
        task = self.sent(send_params('Do it.', TARGET))
        self.assertTrue(held.reached.wait(WAIT))
        self.engine.cancel_task({'id': task['id']})
        self.reach(task['id'], rec.CANCELED)
        self.assertTrue(held.stopped.wait(WAIT))
        self.assertEqual(self.ended(task['id']), [('kit_wait', 'cancelled', None)])
        self.assertEqual(self.closing(task['id'])['usage'], [ev.token_usage('ollama', 'one', 5, 1)])
        self.assertEqual(len(self.calls), 1)
        self.assertWellFormed(task['id'])


def usage(*counts):
    return ev.add_usage(*[[ev.token_usage('ollama', 'one', prompt, output)] for prompt, output in counts])


class FailureTests(AgentCase):
    def test_a_request_failing_twice_running_fails_the_run_with_what_it_had_spent(self):
        self.script += [answering(piece('Reading.', calls=[call('kit_read', key='a')]), done(10, 2)),
                        broken(), broken(message='Still down.')]
        task = self.sent(send_params('Do it.', TARGET))
        task = self.reach(task['id'], *rec.TERMINAL)
        self.assertEqual(task['status']['state'], rec.FAILED)
        self.assertEqual(len(self.calls), 3)
        closing = self.closing(task['id'])
        self.assertEqual((closing['type'], closing['message']), (ev.RUN_ERROR, 'Still down.'))
        self.assertEqual(closing['usage'], usage((10, 2)))
        # What `asking` told: asked, and for how long; not the figures of the reply before.
        figures = self.ours(closing)
        self.assertIs(figures['asked'], True)
        self.assertIn('elapsedSeconds', figures)
        self.assertNotIn('doneReason', figures)
        self.assertEqual([name for kind, name in self.steps(task['id']) if kind == ev.STEP_STARTED],
                         ['turn 1', 'turn 2', 'turn 3'])
        self.assertWellFormed(task['id'])

    def test_a_request_the_model_declined_fails_the_run_at_once_with_its_code(self):
        # WP-245: not asked again, as a failed request is, and nothing told the model; before any output and after a
        # round of calls, mid-stream, what it said kept and nothing carried.
        for first, before, text, words in (
                ([], (), '', DECLINED),
                ([[piece('Reading.', calls=[call('kit_read', key='a')]), done(10, 2)]],
                 (carrying('', 'Hmm.'), carrying('Part')), 'Part', DECLINED_PLAIN)):
            with self.subTest(words=words):
                asked = len(self.calls)
                self.script += [answering(*chunks) for chunks in first] + [declined(*before, message=words)]
                task = self.reach(self.sent(send_params('Do it.', TARGET))['id'], *rec.TERMINAL)
                self.assertEqual(task['status']['state'], rec.FAILED)
                self.assertEqual(len(self.calls), asked + len(first) + 1)
                closing = self.closing(task['id'])
                self.assertEqual((closing['type'], closing['code'], closing['message']), (ev.RUN_ERROR, REFUSAL, words))
                self.assertEqual(self.messages(task['id'])[-1]['text'], text)
                self.assertEqual([event for _s, event in self.stored(task['id'])
                                  if event['type'] == ev.REASONING_ENCRYPTED_VALUE], [])
                self.assertEqual([name for kind, name in self.steps(task['id']) if kind == ev.STEP_STARTED],
                                 [f'turn {number}' for number in range(1, len(first) + 2)])
                self.assertWellFormed(task['id'])
        self.assertEqual(self.script, [])

    def test_a_failed_request_is_asked_again_as_a_turn_of_its_own_and_its_half_reply_never_sent(self):
        self.script.append(broken(piece('Half')))
        task = self.run_agent([piece(calls=[call('kit_read', key='a')]), done(10, 2)], [piece('Fine now.'), done(20, 3)])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.calls), 3)
        self.assertEqual(self.calls[1]['messages'], self.calls[0]['messages'])
        self.assertNotIn('Half', json.dumps(self.calls[2]['messages']))
        wire_checked(self, self.calls[2]['messages'][1:])
        self.assertEqual(self.answer_text(task['id']), [rec.text_part('Fine now.')])
        self.assertEqual(self.closing(task['id'])['usage'], usage((10, 2), (20, 3)))
        self.assertEqual([name for kind, name in self.steps(task['id']) if kind == ev.STEP_STARTED],
                         ['turn 1', 'turn 2', 'turn 3'])
        # The half reply is kept in the log, ended failed.
        self.assertIn('Half', [fields.get('text') for fields in self.messages(task['id'])])

    def test_a_retry_is_a_turn_and_the_limit_is_asked_before_it(self):
        self.db.settings.set(TURNS, 2)
        self.script.append(broken())
        task = self.run_agent([piece(calls=[call('kit_read', key='a')]), done()])
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.ours(self.asked(task['id']))['limit']['key'], TURNS)
        self.assertEqual(self.kit['kit_read'].calls, [{'key': 'a'}])

    def test_failures_running_are_read_from_the_log_across_the_limit_s_question(self):
        self.db.settings.set(TURNS, 1)
        self.script.append(broken())
        task = self.sent(send_params('Do it.', TARGET))
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        self.restart()
        self.script.append(broken(message='Still down.'))
        task = self.respond(task['id'], 'limit_raise')
        self.assertEqual(task['status']['state'], rec.FAILED)
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.closing(task['id'])['message'], 'Still down.')

    def test_no_target_and_no_orchestrator_bound_fails_in_words_and_asks_nothing(self):
        task = self.run_agent(target=None)
        self.assertEqual(task['status']['state'], rec.FAILED)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.closing(task['id'])['message'],
                         'No model is bound to the role orchestrator. Bind one, or name a host and a model.')

    def test_an_orchestrator_bound_to_a_model_not_allowed_says_so(self):
        self.db.settings.bind_role('orchestrator', 'b52e', 'two')
        self.db.settings.remove_allowed_model('agent')
        self.db.settings.add_allowed_model('agent', 'a41d')
        task = self.run_agent(target=None)
        self.assertEqual(task['status']['state'], rec.FAILED)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.closing(task['id'])['message'],
                         'The model bound to the role orchestrator is not allowed here. Bind an allowed one, or name a '
                         'host and a model.')

    def test_the_orchestrator_role_names_the_model(self):
        self.db.settings.bind_role('orchestrator', 'b52e', 'two')
        task = self.run_agent([piece('Bound.'), done()], target=None)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.calls[0]['model'], 'two')
        self.assertIn('- orchestrator (chat): two on OpenRouter', self.given()[0]['content'])


class SmallModelTests(AgentCase):
    def test_an_empty_reply_is_nudged_once_in_a_turn_of_its_own(self):
        task = self.run_agent([done(3, 0)], [piece('Here it is.'), done(5, 1)])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.calls[0]['messages'][-1], {'role': 'user', 'content': 'Do it.'})
        self.assertEqual(self.calls[1]['messages'][-1], {'role': 'user', 'content': f'Do it.\n\n{NUDGE}'})
        self.assertEqual(self.answer_text(task['id']), [rec.text_part('Here it is.')])
        self.assertEqual(self.closing(task['id'])['usage'], usage((3, 0), (5, 1)))
        self.assertEqual([name for kind, name in self.steps(task['id']) if kind == ev.STEP_STARTED],
                         ['turn 1', 'turn 2'])

    def test_a_nudge_after_tool_results_follows_them(self):
        task = self.run_agent([piece(calls=[call('kit_read', key='a')]), done()], [done()], [piece('Read.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.calls[1]['messages'][-1]['role'], 'tool')
        self.assertEqual(self.calls[2]['messages'][-2:], [self.calls[1]['messages'][-1],
                                                           {'role': 'user', 'content': NUDGE}])
        wire_checked(self, self.calls[2]['messages'][1:])

    def test_the_nudge_is_read_from_the_log_across_the_limit_s_question(self):
        self.db.settings.set(TURNS, 1)
        task = self.run_agent([done()])
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        self.script.append(answering(piece('Answered.'), done()))
        task = self.respond(task['id'], 'limit_raise')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.calls[1]['messages'][-1], {'role': 'user', 'content': f'Do it.\n\n{NUDGE}'})

    def test_a_second_empty_reply_fails(self):
        task = self.run_agent([done(4, 0)], [done(4, 0)])
        self.assertEqual(task['status']['state'], rec.FAILED)
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.closing(task['id'])['message'],
                         'The model gave no answer and called no tool, even when told to.')

    def test_a_second_empty_reply_with_tokens_counted_names_the_host(self):
        task = self.run_agent([done(4, 3)], [done(4, 3)])
        self.assertEqual(task['status']['state'], rec.FAILED)
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.closing(task['id'])['message'], 'Local sent an empty reply, though it counted 3 output tokens.')

    def test_a_reply_of_reasoning_alone_is_asked_again_once(self):
        task = self.run_agent([piece(thinking='Hmm.'), done()], [piece('Answered.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.calls[1]['messages'], self.calls[0]['messages'])
        task = self.run_agent([piece(thinking='Hmm.'), done()], [piece(thinking='Hmm again.'), done()])
        self.assertEqual(task['status']['state'], rec.FAILED)
        self.assertEqual(len(self.calls), 4)
        self.assertEqual(self.closing(task['id'])['message'],
                         'The model gave only its reasoning, and no answer when asked again.')


class ApprovalTests(AgentCase):
    def assertResultsInTheirTurnsSteps(self, task_id):
        """Every result lies inside a step of the turn its call was made in, and no step is empty."""
        open_step, made_in, inside = None, {}, 0
        for _s, event in self.stored(task_id):
            if event['type'] == ev.STEP_STARTED:
                open_step, inside = event['stepName'], 0
            elif event['type'] == ev.STEP_FINISHED:
                self.assertGreater(inside, 0, f'step {open_step} is empty')
                open_step = None
            elif open_step is not None:
                inside += 1
            if event['type'] == ev.TOOL_CALL_START:
                made_in[event['toolCallId']] = open_step
            elif event['type'] == ev.TOOL_CALL_RESULT:
                self.assertIsNotNone(open_step, event)
                self.assertEqual(open_step, made_in[event['toolCallId']])

    def test_an_approval_answered_after_a_restart_is_walk_nine_and_the_model_reads_it_from_the_log(self):
        fetch = call('kit_network', url='https://example.org')
        task = self.run_agent([piece('Fetching.', calls=[fetch]), done()])
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        self.assertEqual(self.asked(task['id'])['reason'], ev.APPROVAL)
        self.restart()
        self.script += [answering(piece(calls=[call('kit_network', url='https://example.com')]), done()),
                        answering(piece('One fetched, one not.'), done())]
        task = self.respond(task['id'], 'allow_once')
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        self.assertEqual(self.kit['kit_network'].calls, [{'url': 'https://example.org'}])
        # The later stretch's request is built from the log: the approved call's result is in it.
        result = self.stored_of(task['id'], ev.TOOL_CALL_RESULT)[0]['content']
        self.assertEqual(self.calls[-1]['messages'][-2:], [
            {'role': 'assistant', 'content': 'Fetching.', 'tool_calls': [fetch]},
            {'role': 'tool', 'content': result, 'tool_name': 'kit_network'}])
        task = self.respond(task['id'], 'reject_once')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.kit['kit_network'].calls, [{'url': 'https://example.org'}])
        self.assertEqual([ending for _name, ending, _code in self.ended(task['id'])], ['ok', 'refused'])
        refusal = self.stored_of(task['id'], ev.TOOL_CALL_RESULT)[1]['content']
        self.assertEqual(self.calls[-1]['messages'][-1], {'role': 'tool', 'content': refusal, 'tool_name': 'kit_network'})
        self.assertEqual(self.answer_text(task['id']), [rec.text_part('One fetched, one not.')])
        # A resumed round's results are in the step of the turn that made its calls, in the stretch that took it up.
        self.assertResultsInTheirTurnsSteps(task['id'])
        self.assertEqual(len({name for kind, name in self.steps(task['id']) if kind == ev.STEP_STARTED}), 3)
        self.assertWellFormed(task['id'])

    def test_an_approval_walked_away_from_ends_the_run_with_the_last_reply(self):
        task = self.run_agent([piece('Fetching.', calls=[call('kit_network', url='https://example.org')]), done()])
        task = self.respond(task['id'], None)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.calls), 1)
        figures = self.ours(self.closing(task['id']))
        self.assertEqual((figures['unanswered'], figures['note']),
                         (True, 'Stopped: a question about a tool call was not answered.'))
        self.assertEqual(self.answer_text(task['id']), [rec.text_part('Fetching.')])
        self.assertEqual(self.ended(task['id']), [('kit_network', 'refused', 'unanswered')])
        self.assertResultsInTheirTurnsSteps(task['id'])
        self.assertWellFormed(task['id'])

    def test_the_turn_limit_left_unanswered_completes_with_the_last_reply(self):
        self.db.settings.set(TURNS, 1)
        task = self.run_agent([piece('Looking.', calls=[call('kit_read', key='a')]), done()])
        task = self.respond(task['id'], None)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.ours(self.closing(task['id']))['limit'], {'key': TURNS, 'value': 1})
        self.assertEqual(self.answer_text(task['id']), [rec.text_part('Looking.')])
        self.assertEqual([name for kind, name in self.steps(task['id']) if kind == ev.STEP_STARTED], ['turn 1'])
        self.assertWellFormed(task['id'])


class ProfileTests(AgentCase):
    def test_a_window_s_run_is_the_agent_s_and_a_command_s_is_the_command_s(self):
        task = self.run_agent([piece('From the window.'), done()])
        self.assertEqual(self.db.runs.get_run(task['id'])['request']['profile'], 'agent')
        self.assertEqual(self.db.runs.get_session(task['contextId'])['origin'], 'window')
        task = self.run_agent([piece('From a command.'), done()], profile='cli')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.db.runs.get_run(task['id'])['request']['profile'], 'cli')

    def test_the_agent_profile_s_settings_are_the_run_s(self):
        self.db.settings.set(TURNS, 1, profile='agent')
        task = self.run_agent([piece(calls=[call('kit_read', key='a')]), done()])
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        task = self.run_agent([piece(calls=[call('kit_read', key='a')]), done()], [piece('Read.'), done()],
                              profile='cli')
        self.assertEqual(task['status']['state'], rec.COMPLETED)

    def test_a_client_that_sends_a_profile_is_not_believed(self):
        for profile in ('agent', 'tab', 'cli'):
            params = send_params('Do it.', TARGET)
            params['metadata'][rec.EXT] = dict(params['metadata'][rec.EXT], profile=profile)
            with self.subTest(profile=profile), self.assertRaises(InvalidParamsError):
                self.engine.send(json.loads(json.dumps(params)))
        self.assertEqual(self.calls, [])

    def test_the_editable_part_is_the_setting_or_the_request_s(self):
        self.db.settings.set(AGENT_PROMPT, 'Answer in French.')
        self.run_agent([piece('Oui.'), done()])
        self.assertTrue(self.given()[0]['content'].endswith('\n\nAnswer in French.'))
        self.run_agent([piece('Yes.'), done()], system='Answer in English.')
        self.assertTrue(self.given()[0]['content'].endswith('\n\nAnswer in English.'))
        self.assertNotIn('French', self.given()[0]['content'])


class Judged(Roled):
    """Asks the model the role judge, a decision role, is bound to."""
    name, title = 'kit_judged', 'Judged'

    def risk(self, args, ctx):
        bound = ctx.resolve_role('judge') if ctx.resolve_role is not None else None
        if bound is None:
            raise RoleUnbound('The role judge is not bound to a model this run may use.', 'judge', 'decision')
        return Risk(READ, host_id=bound[0], model=bound[1])


class RoleQuestionTests(AgentCase):
    """A call whose role has no model asks which, from the run's log alone: kept for the run, or for the session."""

    def open(self):
        self.kit['kit_roled'] = self.__dict__.setdefault('roled', Roled())
        self.kit['kit_judged'] = self.__dict__.setdefault('judged', Judged())
        return super().open()

    def interrupts(self, task_id):
        """The questions the run's last stretch ended with: (reason, tool call's name, role or None)."""
        starts = self.starts(task_id)
        return [(item['reason'], starts[item['toolCallId']]['toolCallName'], self.ours(item).get('role'))
                for item in self.closing(task_id)['outcome']['interrupts']]

    def test_a_call_switched_off_or_denied_is_refused_unasked_though_its_role_is_unbound(self):
        self.db.rules.add('tool', 'deny', tool='kit_judged')
        task = self.run_agent([piece(calls=[bare('kit_roled'), bare('kit_judged')]), done()],
                              [piece('Neither.'), done()], tools=['kit_read', 'kit_judged'])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.ended(task['id']), [('kit_roled', 'refused', 'switched_off'),
                                                  ('kit_judged', 'refused', 'deny')])
        self.assertEqual(self.stored_of(task['id'], ev.RUN_FINISHED)[0]['outcome'].get('interrupts'), None)

    def test_a_role_question_and_an_approval_and_two_roles_are_asked_in_one_round(self):
        task = self.run_agent([piece(calls=[bare('kit_roled'), call('kit_network', url='https://example.org'),
                                            bare('kit_judged')]), done()])
        self.assertIn(task['status']['state'], rec.WAITING)
        self.assertEqual(sorted(self.interrupts(task['id'])),
                         sorted([(ev.QUESTION, 'kit_roled', 'writer'), (ev.APPROVAL, 'kit_network', None),
                                 (ev.QUESTION, 'kit_judged', 'judge')]))
        self.assertEqual(self.roled.models, [])

    def choose(self, task_id, host_id, model, remember='run'):
        item = self.asked(task_id)
        payload = {'hostId': host_id, 'model': model, 'remember': remember}
        self.engine.send(test_engine.answer(task_id, [ev.resume_entry(item['id'], payload=payload)],
                                            int(self.task(task_id)['generation'])))
        return self.reach(task_id, *rec.TERMINAL, *rec.WAITING)

    def test_an_unbound_role_pauses_is_answered_and_the_choice_holds_for_the_run_alone(self):
        task = self.run_agent([piece('Writing.', calls=[bare('kit_roled')]), done()])
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        item = self.asked(task['id'])
        self.assertEqual((item['reason'], self.ours(item)['role'], self.ours(item)['tool']),
                         (ev.QUESTION, 'writer', 'kit_roled'))
        self.assertEqual(self.roled.models, [])
        self.script += [answering(piece(calls=[bare('kit_roled')]), done()), answering(piece('Written twice.'), done())]
        task = self.choose(task['id'], 'b52e', 'two')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        # The second call of the run is not asked about: the run's choice is read from its log.
        self.assertEqual(self.roled.models, [('b52e', 'two'), ('b52e', 'two')])
        self.assertEqual(self.ended(task['id']), [('kit_roled', 'ok', None), ('kit_roled', 'ok', None)])
        # The orchestrator's prompt names it for the run's later turns too.
        self.assertIn('- writer (chat): two on OpenRouter', self.calls[-1]['messages'][0]['content'])
        context_id = task['contextId']
        self.assertNotIn('roles', self.db.runs.get_session(context_id)['settings'])
        # Not kept for the next run.
        task = self.run_agent([piece(calls=[bare('kit_roled')]), done()], context_id=context_id)
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)

    def test_a_choice_for_the_session_is_stored_and_the_next_run_uses_it(self):
        task = self.run_agent([piece(calls=[bare('kit_roled')]), done()])
        self.script.append(answering(piece('Done.'), done()))
        task = self.choose(task['id'], 'a41d', 'one', 'session')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        context_id = task['contextId']
        self.assertEqual(self.db.runs.get_session(context_id)['settings']['roles'],
                         {'writer': {'hostId': 'a41d', 'model': 'one'}})
        task = self.run_agent([piece(calls=[bare('kit_roled')]), done()], [piece('Again.'), done()],
                              context_id=context_id)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.roled.models, [('a41d', 'one'), ('a41d', 'one')])

    def test_a_choice_for_the_run_survives_a_restart(self):
        task = self.run_agent([piece(calls=[bare('kit_roled')]), done()])
        self.script.append(answering(piece(calls=[call('kit_network', url='https://example.org')]), done()))
        task = self.choose(task['id'], 'b52e', 'two')
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        self.restart()
        self.script += [answering(piece(calls=[bare('kit_roled')]), done()), answering(piece('Done.'), done())]
        task = self.respond(task['id'], 'allow_once')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.roled.models, [('b52e', 'two'), ('b52e', 'two')])

    def test_a_model_not_allowed_is_refused_as_an_answer_and_the_model_reads_why(self):
        self.db.settings.remove_allowed_model('agent')
        self.db.settings.add_allowed_model('agent', 'a41d')
        task = self.run_agent([piece(calls=[bare('kit_roled')]), done()])
        self.script.append(answering(piece('Could not.'), done()))
        task = self.choose(task['id'], 'b52e', 'two')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.ended(task['id']), [('kit_roled', 'refused', 'model')])
        self.assertEqual(self.calls[-1]['messages'][-1]['content'],
                         'two on OpenRouter, chosen for the role writer, is not among the models this run may use. '
                         'So kit_roled was not run.')
        self.assertEqual(self.roled.models, [])

    def test_a_refused_answer_is_no_choice_and_a_binding_made_for_the_session_since_is_used_unasked(self):
        self.db.settings.remove_allowed_model('agent')
        self.db.settings.add_allowed_model('agent', 'a41d')
        task = self.run_agent([piece(calls=[bare('kit_roled')]), done()])
        context_id = task['contextId']
        # While the question waits, the session is given a binding the run may use.
        self.engine.set_role({'name': 'writer', 'hostId': 'a41d', 'model': 'one', 'contextId': context_id})
        self.script += [answering(piece(calls=[bare('kit_roled')]), done()), answering(piece('Done.'), done())]
        task = self.choose(task['id'], 'b52e', 'two')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        # The answer's call is refused; the run's next call is not asked about and runs on the session's binding.
        self.assertEqual(self.ended(task['id']), [('kit_roled', 'refused', 'model'), ('kit_roled', 'ok', None)])
        self.assertEqual(self.roled.models, [('a41d', 'one')])
        self.assertEqual(len([event for event in self.stored_of(task['id'], ev.RUN_FINISHED)
                              if event.get('outcome', {}).get('interrupts')]), 1)

    def test_a_question_left_unanswered_ends_the_run_as_an_unanswered_approval_does(self):
        task = self.run_agent([piece('Writing.', calls=[bare('kit_roled')]), done()])
        task = self.respond(task['id'], None)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        figures = self.ours(self.closing(task['id']))
        self.assertEqual((figures['unanswered'], figures['note']),
                         (True, 'Stopped: a question about a tool call was not answered.'))
        self.assertEqual(self.ended(task['id']), [('kit_roled', 'refused', 'unanswered')])

    def test_with_nobody_to_ask_it_stays_the_error(self):
        task = self.run_agent([piece(calls=[bare('kit_roled')]), done()], [piece('No writer.'), done()],
                              profile='cli')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.ended(task['id']), [('kit_roled', 'error', 'risk')])

    def test_the_prompt_lists_the_allowed_models_the_session_and_the_request_narrow_to(self):
        self.db.settings.remove_allowed_model('agent')
        self.db.settings.add_allowed_model('agent', 'a41d')
        self.db.settings.add_allowed_model('agent', 'b52e', 'two')
        task = self.run_agent([piece('Hi.'), done()])
        self.assertIn('You may name any model on Local, two on OpenRouter.', self.given()[0]['content'])
        context_id = task['contextId']
        self.db.runs.set_session_settings(context_id, {'allowedModels': [{'hostId': 'a41d', 'model': 'one'},
                                                                         {'hostId': 'b52e', 'model': None}]})
        self.run_agent([piece('Hi.'), done()], context_id=context_id)
        self.assertIn('You may name one on Local, two on OpenRouter.', self.given()[0]['content'])
        # The request's own layer, which a client may send in its record.
        params = send_params('Do it.', TARGET, context_id=context_id)
        params['metadata'][rec.EXT]['allowedModels'] = [{'hostId': 'a41d', 'model': None}]
        self.script.append(answering(piece('Hi.'), done()))
        task = self.reach(self.sent(params, 'tab')['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertIn('You may name one on Local.', self.given()[0]['content'])


# The tests that cannot apply over the socket: the mark in each one's source, and why (see `engine_modes`).
EXCLUDED: dict = {}
engine_modes.over_socket(globals(), test_engine.EngineCase, EXCLUDED)


if __name__ == '__main__':
    unittest.main()
