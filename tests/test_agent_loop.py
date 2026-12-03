"""An agent's run without widgets (WP-100): the request, the system prompt, the loop through the engine with a scripted
host and the kit's tools, its turns and their limit, the small-model rules, a stop, a failure, an approval across a
restart, and the profile a run starts from."""
import json
import subprocess
import sys
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import engine_modes
import test_engine
import test_tool_run
from engine_kind import WAIT
from src.agent import loop, presets, request
from src.agent.loop import AgentKind, NUDGE, request_record, send_params, system_prompt
from src.engine import events as ev
from src.engine import records as rec
from src.engine.errors import InvalidParamsError
from src.runtime import APP_KINDS
from src.settings_registry import AGENT_PROMPT, DEFAULT_AGENT_PROMPT
from test_chat_run import LoopCase, answering, bare, broken, call, done, piece, waiting, wire_checked

ROOT = Path(__file__).resolve().parents[1]
TARGET = rec.target('a41d', 'one')
TURNS = 'limits.max_turns'


class AgentCase(LoopCase):
    """The application's agent kind with the chat's scripted host and the kit's tools, which Conductor has on by
    default beside the product's (the kit is a source of its own); the scripted kinds under every other name but the
    chat's."""
    leave_out = ('chat', 'agent')

    def setUp(self):
        conductor = presets.PRESETS[presets.CONDUCTOR]
        kit = presets.Preset(conductor.name, (*conductor.sources, 'kit'), conductor.prompt)
        preset = patch.dict(presets.PRESETS, {presets.CONDUCTOR: kit})
        preset.start()
        self.addCleanup(preset.stop)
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
        if getattr(self, 'mode', None) == 'socket':
            return test_tool_run.ToolCase.client_of(self, test_tool_run.CLIENT_KIND[profile]).send(params)
        return self.engine.send(params, profile)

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


# The tests that cannot apply over the socket: the mark in each one's source, and why (see `engine_modes`).
EXCLUDED: dict = {}
engine_modes.over_socket(globals(), test_engine.EngineCase, EXCLUDED)


if __name__ == '__main__':
    unittest.main()
