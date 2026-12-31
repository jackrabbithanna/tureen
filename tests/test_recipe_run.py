"""A recipe's run (WP-114): the kind `recipe` with the chat's scripted host and the kit's tools. Fixed steps replayed
with no model, filled in one pass and sent through the executor as a model's calls are; a prompt run by the agent's
loop under the recipe's layer and tools; the result checked; nobody there to ask; a restart; the request's checks."""
import base64
import json
import threading
import unittest
from unittest.mock import patch

import engine_modes
import test_engine
import test_tool_run
from src.agent import player, request, saving
from src.engine import events as ev
from src.engine import records as rec
from pdf_kit import TWO_PAGES, encoded, locked
from provider_fixture import READING
from src.providers import PROVIDERS
from src.engine.errors import ClientNotPermittedError, InvalidParamsError, UnsupportedOperationError
from src.tools.executor import LIMIT_FINISH, LIMIT_RAISE
from test_agent_loop import AgentCase
from test_agent_stuck import gated
from test_chat_run import GIF, answering, call, done, piece
from tool_kit import Roled

NETWORK = 'https://example.org'


def steps(*made, **more):
    """A steps recipe's document: each step (tool, args)."""
    return {'format': 1, 'name': 'Replay', 'steps': [{'tool': tool, 'args': args} for tool, args in made], **more}


def prompted(prompt, **more):
    return {'format': 1, 'name': 'Asked', 'prompt': prompt, **more}


class RecipeCase(AgentCase):
    """The application's recipe kind beside the agent's, the kit's tools on (Conductor's default here), and the
    role tool `kit_roled`."""
    leave_out = ('chat', 'agent', 'recipe')

    def open(self):
        self.kit['kit_roled'] = self.__dict__.setdefault('roled', Roled())
        return super().open()

    def play(self, document=None, recipe_id=None, name=None, values=None, files=(), profile='tab', context_id=None,
             session_settings=None, states=(*rec.TERMINAL, *rec.WAITING), **fields):
        """A recipe's run started from `profile` (`fields` added to its record, as a command sends them); the task
        once it reaches one of `states`: by default, once it waits or ends."""
        params = request.recipe_params(recipe_id, name, document, values, files, context_id, session_settings)
        params['metadata'][rec.EXT].update(fields)
        task = self.sent(params, profile)
        return self.reach(task['id'], *states)

    def said(self, task):
        return ''.join(part.get('text', '') for part in task['status'].get('message', {}).get('parts', []))

    def failure(self, task_id):
        """(message, code) of the run's RUN_ERROR."""
        closing = self.closing(task_id)
        self.assertEqual(closing['type'], ev.RUN_ERROR)
        return closing['message'], closing.get('code')

    def answered(self, task_id):
        return ''.join(part['text'] for part in self.answer_text(task_id))

    def record(self, task_id):
        return self.db.runs.get_run(task_id)['request']

    def stored_recipe(self, document):
        return self.engine.put_recipe({'document': document})['recipe']


class StepsTests(RecipeCase):
    def test_a_recipe_saved_from_a_scripted_run_replays_its_calls_and_no_model_is_asked(self):
        task = self.run_agent([piece(calls=[call('kit_read', key='sky'), call('kit_priced', cost=0.25)]), done()],
                              [piece(calls=[call('kit_store', kind='text', text='blue')]), done()],
                              [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        made = []
        for start in self.stored_of(task['id'], ev.TOOL_CALL_START):
            function = self.ours(start)['call']['function']
            arguments = function['arguments']
            made.append((function['name'], json.loads(arguments) if isinstance(arguments, str) else arguments))
        before = {name: list(tool.calls) for name, tool in self.kit.items() if hasattr(tool, 'calls')}
        for tool in self.kit.values():
            if hasattr(tool, 'calls'):
                tool.calls.clear()
        asked = self.chat.call_count
        played = self.play(steps(*made))
        self.assertEqual(played['status']['state'], rec.COMPLETED, self.said(played))
        self.assertEqual(self.chat.call_count, asked)
        self.assertEqual({name: calls for name, calls in before.items() if calls},
                         {name: tool.calls for name, tool in self.kit.items() if getattr(tool, 'calls', None)})
        self.assertEqual(self.ended(played['id']), [('kit_read', 'ok', None), ('kit_priced', 'ok', None),
                                                    ('kit_store', 'ok', None)])
        self.assertEqual(self.steps(played['id']), [
            (ev.STEP_STARTED, 'step 1: Look'), (ev.STEP_FINISHED, 'step 1: Look'),
            (ev.STEP_STARTED, 'step 2: Priced'), (ev.STEP_FINISHED, 'step 2: Priced'),
            (ev.STEP_STARTED, 'step 3: Keep'), (ev.STEP_FINISHED, 'step 3: Keep')])
        # The answer is the last step's text: what the artifact it stored holds.
        self.assertEqual(self.answered(played['id']), 'blue')
        self.assertTrue(all(self.ours(start)['filled'] for start in self.stored_of(played['id'], ev.TOOL_CALL_START)))
        self.assertWellFormed(played['id'])

    def test_a_variable_changes_an_argument_and_a_number_keeps_its_type(self):
        document = steps(('kit_priced', {'cost': '{{cost}}'}), ('kit_read', {'key': 'the {{key}}'}),
                         variables=[{'name': 'cost', 'type': 'number', 'default': 2},
                                    {'name': 'key', 'type': 'text'}])
        task = self.play(document, values={'key': 'sea'})
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.said(task))
        self.assertEqual(self.kit['kit_priced'].calls, [{'cost': 2}])
        self.assertIs(type(self.kit['kit_priced'].calls[0]['cost']), int)
        self.assertEqual(self.kit['kit_read'].calls, [{'key': 'the sea'}])
        task = self.play(document, values={'key': 'sky', 'cost': 0.5})
        self.assertEqual(self.kit['kit_priced'].calls[-1], {'cost': 0.5})
        self.assertEqual(self.record(task['id'])['values'], {'key': 'sky', 'cost': 0.5})

    def test_a_handle_to_an_earlier_step_s_result_reaches_the_next_step_as_the_recipe_counts_it(self):
        # The session holds text#1 already (an earlier run's): the recipe's text#1 is its own first step's.
        first = self.play(steps(('kit_store', {'kind': 'text', 'text': 'red'})))
        document = steps(('kit_store', {'kind': 'text', 'text': 'blue'}),
                         ('kit_read', {'key': 'colour {{text#1}}'}),
                         ('kit_take', {'prompt': '{{text#1}}', 'image': {'ref': 'text#1'}}))
        task = self.play(document, context_id=first['contextId'])
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.said(task))
        self.assertEqual(self.kit['kit_read'].calls, [{'key': 'colour blue'}])
        taken, = self.kit['kit_take'].calls
        self.assertEqual(taken['prompt'], 'blue')
        handle, data, _media = self.kit['kit_take'].read[0]
        self.assertEqual(data, b'blue')
        self.assertEqual(handle, 'text#2')  # the session's own handle of it

    def test_a_variable_s_value_that_looks_like_a_handle_arrives_as_text(self):
        document = steps(('kit_store', {'kind': 'text', 'text': 'blue'}),
                         ('kit_read', {'key': '{{key}}'}), ('kit_read', {'key': 'say {{key}}'}),
                         variables=[{'name': 'key', 'type': 'text'}])
        task = self.play(document, values={'key': '{{text#1}}'})
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.said(task))
        self.assertEqual(self.kit['kit_read'].calls, [{'key': '{{text#1}}'}, {'key': 'say {{text#1}}'}])

    def test_an_approval_pauses_a_step_and_its_answer_carries_on_across_a_restart(self):
        document = steps(('kit_read', {'key': 'a'}), ('kit_network', {'url': NETWORK}), ('kit_read', {'key': 'b'}))
        task = self.play(document)
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        self.assertEqual(self.asked(task['id'])['reason'], ev.APPROVAL)
        self.restart()
        task = self.respond(task['id'], 'allow_once')
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.said(task))
        self.assertEqual(self.kit['kit_network'].calls, [{'url': NETWORK}])
        self.assertEqual(self.kit['kit_read'].calls, [{'key': 'a'}, {'key': 'b'}])
        names = [name for kind, name in self.steps(task['id']) if kind == ev.STEP_STARTED]
        self.assertEqual(names, ['step 1: Look', 'step 2: Fetch', 'step 2: Fetch', 'step 3: Look'])
        self.assertEqual(self.chat.call_count, 0)
        self.assertWellFormed(task['id'])

    def test_a_rejected_step_ends_the_run_failed_naming_it(self):
        task = self.play(steps(('kit_network', {'url': NETWORK}), ('kit_read', {'key': 'b'})))
        task = self.respond(task['id'], 'reject_once')
        self.assertEqual(task['status']['state'], rec.FAILED)
        message, code = self.failure(task['id'])
        self.assertTrue(message.startswith('Step 1 (Fetch) failed: '), message)
        self.assertEqual(code, 'rejected')
        self.assertEqual(self.kit['kit_read'].calls, [])

    def test_a_recipe_changed_while_its_run_waits_does_not_change_it(self):
        document = steps(('kit_network', {'url': '{{url}}'}), ('kit_read', {'key': 'before'}),
                         variables=[{'name': 'url', 'type': 'text', 'default': NETWORK}])
        stored = self.stored_recipe(document)
        task = self.play(recipe_id=stored['id'])
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        changed = steps(('kit_network', {'url': 'https://example.com'}), ('kit_read', {'key': 'after'}))
        self.engine.put_recipe({'document': changed, 'id': stored['id']})
        task = self.respond(task['id'], 'allow_once')
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.said(task))
        self.assertEqual(self.kit['kit_network'].calls, [{'url': NETWORK}])
        self.assertEqual(self.kit['kit_read'].calls, [{'key': 'before'}])

    def test_a_limit_applies_between_steps(self):
        document = steps(('kit_read', {'key': 'a'}), ('kit_read', {'key': 'b'}), ('kit_read', {'key': 'c'}),
                         settings={'limits.max_tool_calls': 1})
        task = self.play(document)
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        task = self.respond(task['id'], LIMIT_FINISH)
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.said(task))
        self.assertEqual(self.kit['kit_read'].calls, [{'key': 'a'}])
        self.assertEqual(self.ours(self.closing(task['id']))['limit']['key'], 'limits.max_tool_calls')

    def test_a_failing_step_ends_the_run_naming_it_and_no_later_step_runs(self):
        task = self.play(steps(('kit_read', {'key': 'a'}), ('kit_raise', {}), ('kit_read', {'key': 'b'})))
        self.assertEqual(task['status']['state'], rec.FAILED)
        message, code = self.failure(task['id'])
        self.assertTrue(message.startswith('Step 2 (Raise) failed: '), message)
        self.assertEqual(code, 'error')
        self.assertEqual(self.kit['kit_read'].calls, [{'key': 'a'}])
        self.assertEqual(self.ours(self.closing(task['id']))['step'], 2)

    def test_a_step_that_cannot_be_filled_or_does_not_fit_fails_before_its_call(self):
        # kit_read's results are text, but it stores none: the handle names nothing when the step is filled.
        task = self.play(steps(('kit_read', {'key': 'a'}), ('kit_read', {'key': '{{text#1}}'})))
        self.assertEqual(task['status']['state'], rec.FAILED)
        message, code = self.failure(task['id'])
        self.assertEqual(message, 'Step 2 (Look) failed: steps[2].args: text#1 names no result of a step before this '
                                  'one.')
        self.assertEqual(code, 'invalid')
        document = steps(('kit_take', {'prompt': '{{words}}'}), variables=[{'name': 'words', 'type': 'text'}])
        task = self.play(document, values={'words': 'x' * 41})
        message, code = self.failure(task['id'])
        self.assertTrue(message.startswith('Step 1 (Take) failed: '), message)
        self.assertEqual((code, self.kit['kit_take'].calls), ('invalid', []))
        self.assertEqual(self.stored_of(task['id'], ev.TOOL_CALL_START), [])

    def test_a_step_whose_tool_is_not_among_the_run_s_tools_fails_the_run_before_any_step(self):
        task = self.play(steps(('kit_read', {'key': 'a'}), ('kit_write', {'key': 'a', 'lines': ['x']})),
                         session_settings={'request': {'tools': ['kit_read']}})
        self.assertEqual(task['status']['state'], rec.FAILED)
        message, code = self.failure(task['id'])
        self.assertEqual(message, 'Step 2 (kit_write) cannot run: its tool is not among the tools this run may use.')
        self.assertEqual(code, 'refused')
        self.assertEqual(self.kit['kit_read'].calls, [])
        # The run's tools are the session's and the recipe's both: a tool the recipe names and the session has
        # switched off is not among them.
        task = self.play(steps(('kit_read', {'key': 'a'}), ('kit_priced', {}), tools=['kit_priced', 'kit_read']),
                         session_settings={'request': {'tools': ['kit_read', 'kit_write']}})
        self.assertEqual(self.failure(task['id'])[0], 'Step 2 (kit_priced) cannot run: its tool is not among the '
                                                      'tools this run may use.')
        self.assertEqual(self.record(task['id'])['tools'], ['kit_read'])
        # A recipe whose step names a tool it does not list does not pass its check.
        task = self.play(steps(('kit_read', {'key': 'a'}), ('kit_priced', {}), tools=['kit_read']))
        self.assertEqual(task['status']['state'], rec.REJECTED)
        self.assertEqual(self.kit['kit_priced'].calls, [])

    def test_a_stop_during_a_step_ends_the_run_and_no_later_step_runs(self):
        held = self.kit['kit_wait']
        params = request.recipe_params(document=steps(('kit_wait', {}), ('kit_read', {'key': 'a'})))
        task = self.sent(params)
        self.assertTrue(held.reached.wait(10))
        self.engine.cancel_task({'id': task['id']})
        self.reach(task['id'], rec.CANCELED)
        self.assertTrue(held.stopped.wait(10))
        self.assertEqual(self.kit['kit_read'].calls, [])

    def test_a_message_to_a_steps_recipe_s_run_is_refused(self):
        held = self.kit['kit_wait']
        task = self.sent(request.recipe_params(document=steps(('kit_wait', {}))))
        self.assertTrue(held.reached.wait(10))
        try:
            with self.assertRaises(UnsupportedOperationError):
                self.engine.send(request.steer_params(task['id'], task['contextId'], 'Faster.'))
        finally:
            held.release()
        self.assertEqual(self.reach(task['id'], *rec.TERMINAL)['status']['state'], rec.COMPLETED)


class MoreStepsTests(RecipeCase):
    """Pauses, stops, limits, handles in what a step stored, and the answer a result is checked against."""

    def test_a_pause_is_taken_between_steps_and_its_answer_carries_on_at_the_next(self):
        held = self.kit['kit_wait']
        task = self.sent(request.recipe_params(document=steps(('kit_wait', {}), ('kit_read', {'key': 'a'}))))
        self.assertTrue(held.reached.wait(10))
        self.assertEqual(self.engine.pause({'taskId': task['id']}), {})
        held.release()
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        item = self.asked(task['id'])
        self.assertEqual(item['reason'], ev.PAUSED)
        self.assertEqual(self.kit['kit_read'].calls, [])
        self.engine.send(test_engine.answer(task['id'], [ev.resume_entry(item['id'], ev.RESOLVED)],
                                            int(self.task(task['id'])['generation'])))
        task = self.reach(task['id'], *rec.TERMINAL)
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.said(task))
        self.assertEqual(self.kit['kit_read'].calls, [{'key': 'a'}])
        self.assertEqual([name for kind, name in self.steps(task['id']) if kind == ev.STEP_STARTED],
                         ['step 1: Wait', 'step 2: Look'])
        self.assertWellFormed(task['id'])

    def test_a_pause_walked_away_from_stops_the_run_before_the_next_step(self):
        held = self.kit['kit_wait']
        task = self.sent(request.recipe_params(document=steps(('kit_wait', {}), ('kit_read', {'key': 'a'}))))
        self.assertTrue(held.reached.wait(10))
        self.engine.pause({'taskId': task['id']})
        held.release()
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        item = self.asked(task['id'])
        self.engine.send(test_engine.answer(task['id'], [ev.resume_entry(item['id'], ev.CANCELLED)],
                                            int(self.task(task['id'])['generation'])))
        self.assertEqual(self.reach(task['id'], *rec.TERMINAL)['status']['state'], rec.CANCELED)
        self.assertEqual(self.kit['kit_read'].calls, [])

    def test_a_stop_while_a_step_finishes_ends_the_run_before_the_next(self):
        # The stubborn tool takes no notice of the stop: its step ends, and the stop is taken before the next.
        held = self.kit['kit_stubborn']
        task = self.sent(request.recipe_params(document=steps(('kit_stubborn', {}), ('kit_read', {'key': 'a'}))))
        self.assertTrue(held.reached.wait(10))
        self.engine.cancel_task({'id': task['id']})
        held.release()
        self.assertTrue(held.ended.wait(10))
        self.assertEqual(self.reach(task['id'], *rec.TERMINAL)['status']['state'], rec.CANCELED)
        self.assertEqual(self.kit['kit_read'].calls, [])

    def test_allow_more_at_the_calls_limit_carries_on_at_the_same_step(self):
        document = steps(('kit_read', {'key': 'a'}), ('kit_read', {'key': 'b'}), ('kit_read', {'key': 'c'}),
                         settings={'limits.max_tool_calls': 1})
        task = self.play(document)
        for _ in range(4):
            if task['status']['state'] != rec.INPUT_REQUIRED:
                break
            task = self.respond(task['id'], LIMIT_RAISE)
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.said(task))
        self.assertEqual(self.kit['kit_read'].calls, [{'key': 'a'}, {'key': 'b'}, {'key': 'c'}])
        names = [name for kind, name in self.steps(task['id']) if kind == ev.STEP_STARTED]
        self.assertEqual(names[:3], ['step 1: Look', 'step 2: Look', 'step 2: Look'])
        self.assertEqual(names[-1], 'step 3: Look')

    def test_a_limit_nobody_can_raise_completes_the_run_or_fails_it_as_the_recipe_says(self):
        schema = {'type': 'string'}
        document = steps(('kit_read', {'key': 'a'}), ('kit_read', {'key': 'b'}),
                         settings={'limits.max_tool_calls': 1}, result=schema)
        task = self.play(document, profile='cli')
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.said(task))
        figures = self.ours(self.closing(task['id']))
        self.assertEqual((figures['limit']['key'], figures['resultChecked']), ('limits.max_tool_calls', False))
        task = self.play(dict(document, whenUnattended='fail'), profile='cli')
        self.assertEqual(self.failure(task['id']), (
            'Step 2 (Look) reached the limit limits.max_tool_calls, nobody could raise it, and the recipe says to '
            'fail then.', 'limit'))
        self.assertEqual(self.kit['kit_read'].calls, [{'key': 'a'}, {'key': 'a'}])
        # A person who chose to finish there is somebody: the run completes.
        task = self.play(dict(document, whenUnattended='fail'))
        task = self.respond(task['id'], LIMIT_FINISH)
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.said(task))

    def test_the_budget_limit_applies_to_the_steps(self):
        document = steps(('kit_priced', {'cost': 0.5}), ('kit_priced', {'cost': 0.5}),
                         settings={'limits.cost_budget': 0.4})
        task = self.play(document, profile='cli')
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.said(task))
        self.assertEqual(self.ours(self.closing(task['id']))['limit']['key'], 'limits.cost_budget')
        self.assertEqual(self.kit['kit_priced'].calls, [{'cost': 0.5}])
        task = self.play(dict(document, whenUnattended='fail'), profile='cli')
        self.assertEqual(self.failure(task['id'])[1], 'limit')

    def test_what_a_step_stored_is_put_in_as_text_and_never_read_again(self):
        document = steps(('kit_store', {'kind': 'text', 'text': '{{held}}'}), ('kit_read', {'key': '{{text#1}}'}),
                         ('kit_read', {'key': 'it said {{text#1}}'}), variables=[{'name': 'held', 'type': 'text'}])
        task = self.play(document, values={'held': '{{held}} and {{text#1}}'})
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.said(task))
        self.assertEqual(self.kit['kit_read'].calls, [{'key': '{{held}} and {{text#1}}'},
                                                      {'key': 'it said {{held}} and {{text#1}}'}])

    def test_a_run_whose_calls_kept_their_braces_is_saved_and_played_with_the_same_text(self):
        class AsWritten(type(self.kit['kit_read'])):
            name, title, as_written = 'kit_own_words', 'Own words', True
        own = self.kit['kit_own_words'] = AsWritten()
        self.restart()  # the kit's tools are registered again, this one among them
        read = self.kit['kit_read']
        task = self.run_agent([piece(calls=[call('kit_store', kind='text', text='blue {{=text#1}}')]), done()],
                              [piece(calls=[call('kit_read', key='{{=text#1}} {{==text#8.a}} {{text#1}}'),
                                            call('kit_read', key='{{=text#1}}'),
                                            call('kit_own_words', key='{{text#1}} {{=text#1}}')]), done()],
                              [piece('Done.'), done()], tools=['kit_store', 'kit_read', 'kit_own_words'])
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.said(task))
        sent = [{'key': '{{text#1}} {{=text#8.a}} blue {{text#1}}'}, {'key': '{{text#1}}'}]
        self.assertEqual((read.calls, own.calls), (sent, [{'key': '{{text#1}} {{=text#1}}'}]))
        results = {event['toolCallId']: self.ours(event) for event in self.stored_of(task['id'], ev.TOOL_CALL_RESULT)}
        made = []
        for start in self.stored_of(task['id'], ev.TOOL_CALL_START):
            function = self.ours(start)['call']['function']
            arguments = function['arguments']
            made.append(saving.Call(function['name'], function['name'],
                                    json.loads(arguments) if isinstance(arguments, str) else arguments,
                                    *saving.made_by(results[start['toolCallId']])))
        for marks in ({}, {(2, 'key'): {'name': 'key', 'label': 'Key'}}):
            with self.subTest(marks=marks), patch.object(saving, 'AS_WRITTEN', ('kit_own_words',)):
                saved = saving.steps_document('Saved', '', made, marks)
                self.assertIsNone(saved.unsaved)
                read.calls.clear()
                own.calls.clear()
                played = self.play(saved.document)
                self.assertEqual(played['status']['state'], rec.COMPLETED, self.said(played))
                self.assertEqual((read.calls, own.calls), (sent, [{'key': '{{text#1}} {{=text#1}}'}]))

    def test_a_file_variable_in_text_is_put_in_as_its_handle(self):
        document = steps(('kit_read', {'key': 'file {{photo}}'}), variables=[{'name': 'photo', 'type': 'file'}])
        task = self.play(document, values={'photo': 'attachment#1'}, files=[rec.raw_part(b'x', 'text/plain', 'a.txt')])
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.said(task))
        self.assertEqual(self.kit['kit_read'].calls, [{'key': 'file {"ref":"attachment#1"}'}])

    def test_a_model_cannot_mark_its_own_call_filled(self):
        stored = call('kit_store', kind='text', text='blue')
        marked = call('kit_read', key='{{text#1}}')
        marked['filled'] = True
        marked['function']['filled'] = True
        task = self.run_agent([piece(calls=[stored]), done()], [piece(calls=[marked]), done()],
                              [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.kit['kit_read'].calls, [{'key': 'blue'}])
        self.assertFalse(any(self.ours(start).get('filled') for start in self.stored_of(task['id'], ev.TOOL_CALL_START)))

    def test_the_result_of_a_last_step_that_stores_no_text_and_of_an_empty_answer(self):
        schema = {'type': 'object'}
        task = self.play(steps(('kit_read', {'key': 'a'}), result=schema))
        message, code = self.failure(task['id'])
        result, = self.stored_of(task['id'], ev.TOOL_CALL_RESULT)
        self.assertEqual((code, self.ours(self.closing(task['id']))['answer']), ('result', result['content']))
        task = self.play(steps(('kit_store', {'kind': 'text', 'text': ''}), result=schema))
        self.assertEqual(self.failure(task['id'])[1], 'result')
        self.assertEqual(self.ours(self.closing(task['id']))['answer'], '')
        task = self.play(steps(('kit_store', {'kind': 'text', 'text': '{}'}), result=schema))
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.said(task))
        self.assertIs(self.ours(self.closing(task['id']))['resultChecked'], True)


class LayerTests(RecipeCase):
    """A recipe's layer holds for the whole run: after an approval, and after a restart."""
    ALLOWED = [{'hostId': 'a41d', 'model': 'one'}, {'hostId': 'b52e', 'model': 'two'}]
    ROLES = {'orchestrator': {'hostId': 'a41d', 'model': 'one'}, 'writer': {'hostId': 'b52e', 'model': 'two'}}
    LAYER = {'tools': ['kit_network', 'generate_text'], 'allowedModels': ALLOWED, 'roles': ROLES,
             'settings': {'limits.max_tool_calls': 5}}

    def assertLayer(self, task_id):
        record = self.record(task_id)
        self.assertEqual(sorted(record['tools']), ['generate_text', 'kit_network'])
        self.assertEqual(record['recipeLayer']['allowedModels'], self.ALLOWED)
        self.assertEqual(record['settings']['limits.max_tool_calls']['value'], 5)

    def test_steps(self):
        document = steps(('kit_network', {'url': NETWORK}), ('generate_text', {'prompt': 'Hi', 'role': 'writer'}),
                         ('generate_text', {'prompt': 'Hi', 'model': {'host': '{{host}}', 'name': 'two'}}),
                         variables=[{'name': 'host', 'type': 'text', 'default': 'a41d'}], **self.LAYER)
        task = self.play(document)
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        self.restart()
        task = self.respond(task['id'], 'allow_once')
        self.assertEqual(task['status']['state'], rec.FAILED)
        message, code = self.failure(task['id'])
        self.assertTrue(message.startswith('Step 3 (Generate Text) failed: '), message)
        self.assertEqual(code, 'refused')
        self.assertEqual([one['model'] for one in self.calls], ['two'])  # the writer the recipe binds
        self.assertLayer(task['id'])

    def test_prompt(self):
        self.script.append(answering(piece(calls=[call('kit_network', url=NETWORK)]), done()))
        task = self.play(prompted('Fetch and write.', **self.LAYER))
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        self.restart()
        self.script += [answering(piece(calls=[call('generate_text', prompt='Hi', model={'host': 'a41d', 'name': 'two'}),
                                               call('generate_text', prompt='Hi', role='writer')]), done()),
                        answering(piece('Written.'), done()), answering(piece('Done.'), done())]
        task = self.respond(task['id'], 'allow_once')
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.said(task))
        self.assertEqual([ending for _name, ending, _code in self.ended(task['id'])], ['ok', 'refused', 'ok'])
        self.assertEqual([one['model'] for one in self.calls], ['one', 'one', 'two', 'one'])
        self.assertEqual(sorted(tool['function']['name'] for tool in self.calls[-1]['tools']),
                         ['generate_text', 'kit_network'])
        self.assertEqual(self.answered(task['id']), 'Done.')
        self.assertLayer(task['id'])


class SettingsTests(RecipeCase):
    def test_a_recipe_looser_than_its_session_is_refused_at_start_in_words(self):
        task = self.play(steps(('kit_read', {'key': 'a'}), settings={'limits.max_tool_calls': 10}),
                         session_settings={'overrides': {'limits.max_tool_calls': 3}})
        self.assertEqual(task['status']['state'], rec.REJECTED)
        self.assertEqual(self.said(task), 'This recipe cannot run here: limits.max_tool_calls can only be made '
                                          'stricter here.')
        self.assertEqual(self.kit['kit_read'].calls, [])

    def test_a_recipe_looser_than_the_cli_profile_is_refused_at_start_in_words(self):
        self.db.settings.set('limits.max_tool_calls', 3, profile='cli')
        document = steps(('kit_read', {'key': 'a'}), settings={'limits.max_tool_calls': 10})
        task = self.play(document, profile='cli')
        self.assertEqual(task['status']['state'], rec.REJECTED)
        self.assertTrue(self.said(task).startswith('This recipe cannot run: '), self.said(task))
        self.assertIn('limits.max_tool_calls', self.said(task))
        # The same recipe tightens the window's profile, and runs there.
        task = self.play(document)
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.said(task))
        self.assertEqual(self.record(task['id'])['settings']['limits.max_tool_calls']['value'], 10)

    def test_a_tighter_recipe_s_settings_are_the_run_s(self):
        task = self.play(steps(('kit_read', {'key': 'a'}), settings={'limits.max_tool_calls': 4}))
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.said(task))
        self.assertEqual(self.record(task['id'])['settings']['limits.max_tool_calls']['value'], 4)

    def test_allowed_models_narrow_a_step_s_model(self):
        allowed = [{'hostId': 'a41d', 'model': 'one'}]
        named = steps(('generate_text', {'prompt': 'Hi', 'model': {'host': 'b52e', 'name': 'two'}}),
                      allowedModels=allowed)
        task = self.play(named)
        self.assertEqual(task['status']['state'], rec.FAILED)
        message, code = self.failure(task['id'])
        self.assertTrue(message.startswith('Step 1 (Generate Text) failed: '), message)
        self.assertEqual(code, 'refused')
        self.assertEqual(self.chat.call_count, 0)
        task = self.play(steps(('generate_text', {'prompt': 'Hi', 'model': {'host': 'a41d', 'name': 'one'}}),
                               allowedModels=allowed))
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.said(task))
        self.assertEqual(self.answered(task['id']), 'answer 1')

    def test_a_role_the_recipe_binds_is_its_step_s_model(self):
        document = steps(('generate_text', {'prompt': 'Hi', 'role': 'writer'}),
                         roles={'writer': {'hostId': 'b52e', 'model': 'two'}})
        task = self.play(document)
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.said(task))
        self.assertEqual(self.calls[-1]['model'], 'two')
        self.assertEqual(self.answered(task['id']), 'answer 1')

    def test_a_role_the_recipe_leaves_unbound_is_asked_about_and_the_step_carries_on(self):
        document = steps(('generate_text', {'prompt': 'Hi', 'role': 'writer'}), roles={'writer': None})
        task = self.play(document)
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        item = self.asked(task['id'])
        self.assertEqual((item['reason'], self.ours(item)['role']), (ev.QUESTION, 'writer'))
        self.engine.send(test_engine.answer(task['id'], [ev.resume_entry(item['id'], payload={
            'hostId': 'a41d', 'model': 'one', 'remember': 'run'})], int(self.task(task['id'])['generation'])))
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.said(task))
        self.assertEqual(self.calls[-1]['model'], 'one')
        # From a command nobody answers: the step fails.
        task = self.play(document, profile='cli')
        self.assertEqual(task['status']['state'], rec.FAILED)
        self.assertTrue(self.failure(task['id'])[0].startswith('Step 1 (Generate Text) failed: '))


class UnattendedTests(RecipeCase):
    """`whenUnattended`, where nobody can be asked: a command that answers nothing."""

    def test_refuse_in_steps_fails_the_run_at_its_refused_step(self):
        task = self.play(steps(('kit_network', {'url': NETWORK}), ('kit_read', {'key': 'a'})), profile='cli')
        self.assertEqual(task['status']['state'], rec.FAILED)
        message, code = self.failure(task['id'])
        self.assertEqual(message, 'Step 1 (Fetch) failed: The call to kit_network needs approval, and nobody is '
                                  'there to approve it.')
        self.assertEqual(code, 'nobody')
        self.assertEqual((self.kit['kit_network'].calls, self.kit['kit_read'].calls), ([], []))

    def test_fail_in_steps_fails_the_run_saying_why(self):
        task = self.play(steps(('kit_network', {'url': NETWORK}), whenUnattended='fail'), profile='cli')
        self.assertEqual(self.failure(task['id']), (
            'Step 1 (Fetch) needed an answer and nobody could give one, and the recipe says to fail then.', 'nobody'))

    def test_refuse_in_a_prompt_refuses_the_call_and_the_model_carries_on(self):
        self.script += [answering(piece(calls=[call('kit_network', url=NETWORK)]), done()),
                        answering(piece('Could not fetch it.'), done())]
        task = self.play(prompted('Fetch it.', roles={'orchestrator': {'hostId': 'a41d', 'model': 'one'}}),
                         profile='cli')
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.said(task))
        self.assertEqual(self.ended(task['id']), [('kit_network', 'refused', 'nobody')])
        self.assertEqual(self.answered(task['id']), 'Could not fetch it.')

    def test_fail_in_a_prompt_fails_the_run_at_once(self):
        self.script += [answering(piece(calls=[call('kit_network', url=NETWORK)]), done())]
        document = prompted('Fetch it.', roles={'orchestrator': {'hostId': 'a41d', 'model': 'one'}},
                            whenUnattended='fail')
        task = self.play(document, profile='cli')
        self.assertEqual(task['status']['state'], rec.FAILED)
        self.assertEqual(self.failure(task['id']), (
            'A call to Fetch needed an answer and nobody could give one, and the recipe says to fail then.', 'nobody'))
        self.assertEqual(self.chat.call_count, 1)


class PromptLimitTests(RecipeCase):
    ORCHESTRATOR = {'orchestrator': {'hostId': 'a41d', 'model': 'one'}}

    def test_a_turn_limit_nobody_can_raise_completes_unchecked_or_fails_as_the_recipe_says(self):
        self.script += [answering(piece('Partial.', calls=[call('kit_read', key='a')]), done())]
        document = prompted('Look.', settings={'limits.max_turns': 1}, roles=self.ORCHESTRATOR,
                            result={'type': 'object'})
        task = self.play(document, profile='cli')
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.said(task))
        figures = self.ours(self.closing(task['id']))
        self.assertEqual((figures['limit']['key'], figures['resultChecked']), ('limits.max_turns', False))
        self.script += [answering(piece('Partial.', calls=[call('kit_read', key='a')]), done())]
        task = self.play(dict(document, whenUnattended='fail'), profile='cli')
        self.assertEqual(self.failure(task['id']), (
            'The run reached the limit limits.max_turns, nobody could raise it, and the recipe says to fail then.',
            'limit'))

    def test_a_calls_limit_nobody_can_raise_fails_a_prompt_recipe_that_says_so(self):
        self.script += [answering(piece(calls=[call('kit_read', key='a'), call('kit_read', key='b')]), done())]
        document = prompted('Look.', settings={'limits.max_tool_calls': 1}, roles=self.ORCHESTRATOR)
        task = self.play(document, profile='cli')
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.said(task))
        self.assertEqual(self.ours(self.closing(task['id']))['limit']['key'], 'limits.max_tool_calls')
        self.script += [answering(piece(calls=[call('kit_read', key='a'), call('kit_read', key='b')]), done())]
        task = self.play(dict(document, whenUnattended='fail'), profile='cli')
        self.assertEqual(self.failure(task['id'])[1], 'limit')

    def test_a_person_who_finishes_at_the_turn_limit_is_somebody(self):
        self.script += [answering(piece('Partial.', calls=[call('kit_read', key='a')]), done())]
        document = prompted('Look.', settings={'limits.max_turns': 1}, roles=self.ORCHESTRATOR, whenUnattended='fail')
        task = self.play(document)
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        task = self.respond(task['id'], LIMIT_FINISH)
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.said(task))


class ClosedAtOnceTests(RecipeCase):
    """A question the engine closes at once, nobody there to be told of it (a daemon's notifier says no one): in
    process only, since over the socket the test's own client is a window, which is somebody."""

    def setUp(self):
        super().setUp()
        self.engine.notifier = lambda task_id: False

    def test_refuse_in_steps_fails_at_the_step_and_fail_says_why(self):
        document = steps(('kit_network', {'url': NETWORK}), ('kit_read', {'key': 'a'}))
        task = self.play(document, profile='cli', askWindow=True, states=rec.TERMINAL)
        self.assertEqual(task['status']['state'], rec.FAILED)
        message, code = self.failure(task['id'])
        self.assertTrue(message.startswith('Step 1 (Fetch) failed: '), message)
        self.assertEqual(code, 'unanswered')
        task = self.play(dict(document, whenUnattended='fail'), profile='cli', askWindow=True, states=rec.TERMINAL)
        self.assertEqual(self.failure(task['id'])[1], 'nobody')
        self.assertEqual(self.kit['kit_read'].calls, [])

    def test_refuse_in_a_prompt_lets_the_model_carry_on(self):
        self.script += [answering(piece(calls=[call('kit_network', url=NETWORK)]), done()),
                        answering(piece('Not fetched.'), done())]
        document = prompted('Fetch it.', roles={'orchestrator': {'hostId': 'a41d', 'model': 'one'}})
        task = self.play(document, profile='cli', askWindow=True, states=rec.TERMINAL)
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.said(task))
        self.assertEqual(self.ended(task['id']), [('kit_network', 'refused', 'unanswered')])
        self.assertEqual(self.answered(task['id']), 'Not fetched.')
        self.assertNotIn('unanswered', self.ours(self.closing(task['id'])))


class PromptTests(RecipeCase):
    ORCHESTRATOR = {'orchestrator': {'hostId': 'a41d', 'model': 'one'}}

    def test_a_prompt_recipe_runs_the_agent_s_loop_filled_with_only_its_tools_and_a_lowered_turn_limit(self):
        self.script += [answering(piece(calls=[call('kit_read', key='sea')]), done()),
                        answering(piece('Never asked.'), done())]
        document = prompted('Look up {{what}}.', system='Be {{how}}.', tools=['kit_read', 'kit_priced'],
                            settings={'limits.max_turns': 1}, roles=self.ORCHESTRATOR,
                            variables=[{'name': 'what', 'type': 'text'}, {'name': 'how', 'type': 'text',
                                                                          'default': 'brief'}])
        task = self.play(document, values={'what': 'the sea'}, profile='cli')  # nobody to raise the limit
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.said(task))
        self.assertEqual(self.ours(self.closing(task['id']))['limit']['key'], 'limits.max_turns')
        self.assertEqual(sorted(tool['function']['name'] for tool in self.calls[0]['tools']), ['kit_priced', 'kit_read'])
        self.assertEqual(self.calls[0]['messages'][-1], {'role': 'user', 'content': 'Look up the sea.'})
        self.assertTrue(self.calls[0]['messages'][0]['content'].endswith('\n\nBe brief.'))
        self.assertEqual(self.chat.call_count, 1)
        record = self.record(task['id'])
        self.assertEqual((record['system'], record['settings']['limits.max_turns']['value']), ('Be brief.', 1))
        self.assertEqual(self.kit['kit_read'].calls, [{'key': 'sea'}])

    def test_the_result_is_checked_against_the_recipe_s_schema_in_both_forms(self):
        schema = {'type': 'object', 'properties': {'colour': {'type': 'string'}}, 'required': ['colour']}
        self.script.append(answering(piece('{"colour": "blue"}'), done()))
        task = self.play(prompted('Name a colour.', result=schema, roles=self.ORCHESTRATOR))
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.said(task))
        self.assertEqual(self.answered(task['id']), '{"colour": "blue"}')
        self.script.append(answering(piece('Blue.'), done()))
        task = self.play(prompted('Name a colour.', result=schema, roles=self.ORCHESTRATOR))
        self.assertEqual(task['status']['state'], rec.FAILED)
        message, code = self.failure(task['id'])
        self.assertTrue(message.startswith('The answer does not fit the recipe’s result: '), message)
        self.assertEqual((code, self.ours(self.closing(task['id']))['answer']), ('result', 'Blue.'))
        fits = steps(('kit_store', {'kind': 'text', 'text': '{"colour": "red"}'}), result=schema)
        task = self.play(fits)
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.said(task))
        self.assertEqual(self.answered(task['id']), '{"colour": "red"}')
        task = self.play(steps(('kit_store', {'kind': 'text', 'text': '{"hue": 1}'}), result=schema))
        self.assertEqual(self.failure(task['id'])[1], 'result')
        self.assertEqual(self.ours(self.closing(task['id']))['answer'], '{"hue": 1}')

    def test_a_file_variable_names_a_file_sent_with_the_run(self):
        files = [rec.raw_part(b'a quiet note', 'text/plain', 'note.txt'),
                 rec.raw_part(base64.b64decode(GIF), 'image/gif', 'cat.gif')]
        document = steps(('kit_take', {'prompt': 'Look', 'image': '{{photo}}'}),
                         variables=[{'name': 'photo', 'type': 'file'}])
        task = self.play(document, values={'photo': 'attachment#2'}, files=files)
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.said(task))
        self.assertEqual(self.kit['kit_take'].read, [('attachment#2', base64.b64decode(GIF), 'image/gif')])
        task = self.play(document, values={'photo': 'attachment#3'}, files=files)
        self.assertEqual(task['status']['state'], rec.REJECTED)
        self.assertEqual(self.said(task), 'variables.photo: name one of the files sent with the run, as '
                                          'attachment#1 for the first.')
        # In a prompt, the file goes with the task, and its placeholder reads as its name.
        self.script.append(answering(piece('A cat.'), done()))
        document = prompted('Look at {{photo}}.', roles=self.ORCHESTRATOR,
                            variables=[{'name': 'photo', 'type': 'file'}])
        task = self.play(document, values={'photo': 'attachment#1'}, files=files[1:])
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.said(task))
        self.assertEqual(self.calls[-1]['messages'][-1], {'role': 'user', 'content': 'Look at cat.gif.',
                                                          'images': [GIF]})


    def test_a_pdf_file_variable_goes_to_a_model_that_reads_one_and_is_refused_for_one_that_reads_none(self):
        """WP-253: a PDF sent with a recipe's run, named by a file variable in its prompt."""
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
        variables = [{'name': 'paper', 'type': 'file'}]
        reads = prompted('Read {{paper}}.', roles={'orchestrator': {'hostId': 'c63f', 'model': 'reader'}},
                         variables=variables)
        files = [rec.raw_part(TWO_PAGES, 'application/pdf', 'birds.pdf')]
        self.script.append(answering(piece('A heron.'), done()))
        task = self.play(reads, values={'paper': 'attachment#1'}, files=files)
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.said(task))
        self.assertEqual(self.calls[-1]['messages'][-1], {'role': 'user', 'content': 'Read birds.pdf.',
                                                          'documents': [{'data': encoded(), 'pages': 2}]})
        # Refused before the host is asked: on a model that reads none, and a PDF that cannot be read.
        asked = len(self.calls)
        for document, sent, said in (
                (prompted('Read {{paper}}.', roles=self.ORCHESTRATOR, variables=variables), files,
                 'Remove the PDFs or select a model that reads documents to send.'),
                (reads, [rec.raw_part(locked(), 'application/pdf', 'shut.pdf')],
                 'This PDF has a password. Attach a copy without one.')):
            with self.subTest(said=said):
                task = self.play(document, values={'paper': 'attachment#1'}, files=sent)
                self.assertEqual(task['status']['state'], rec.FAILED)
                self.assertEqual(self.failure(task['id'])[0], said)
                self.assertEqual(len(self.calls), asked)

class RequestTests(RecipeCase):
    DOCUMENT = steps(('kit_read', {'key': 'a'}))

    def test_a_stored_recipe_by_id_and_by_name_and_a_carried_document_and_the_run_s_metadata(self):
        stored = self.stored_recipe(dict(self.DOCUMENT, name='Weekly'))
        task = self.play(recipe_id=stored['id'])
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.said(task))
        record = self.record(task['id'])
        self.assertEqual(record['recipe'], {'id': stored['id'], 'name': 'Weekly', 'format': 1,
                                            'updatedAt': stored['updatedAt']})
        self.assertEqual(record['document'], dict(self.DOCUMENT, name='Weekly'))
        session = self.db.runs.get_session(task['contextId'])
        self.assertEqual((session['kind'], session['title']), ('agent', 'Weekly'))
        self.assertEqual(self.db.runs.get_run(task['id'])['kind'], 'recipe')
        task = self.play(name='weekly')
        self.assertEqual(self.record(task['id'])['recipe']['id'], stored['id'])
        task = self.play(self.DOCUMENT)
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.said(task))
        self.assertEqual(self.record(task['id'])['recipe'], {'name': 'Replay', 'format': 1})
        self.assertEqual(self.kit['kit_read'].calls, [{'key': 'a'}] * 3)

    def test_an_unknown_recipe_and_one_that_does_not_pass_its_check_are_rejected_in_words(self):
        task = self.play(name='Nowhere')
        self.assertEqual((task['status']['state'], self.said(task)), (rec.REJECTED, 'There is no recipe Nowhere.'))
        task = self.play(recipe_id='gone')
        self.assertEqual(self.said(task), 'There is no recipe gone.')
        task = self.play(steps(('no_such_tool', {})))
        self.assertEqual(task['status']['state'], rec.REJECTED)
        self.assertTrue(self.said(task).startswith('This recipe cannot run: '), self.said(task))
        task = self.play(self.DOCUMENT, values={'nothing': 1})
        self.assertEqual(self.said(task), 'variables.nothing: the recipe has no variable of this name.')

    def test_a_malformed_request_is_refused(self):
        for record in ({'recipeName': 'a', 'document': self.DOCUMENT}, {'recipeId': 'a', 'recipeName': 'a'},
                       {'values': {}}, {'document': self.DOCUMENT, 'recipe': {'name': 'x', 'format': 1}},
                       {'document': self.DOCUMENT, 'tools': ['kit_read']}, {'document': self.DOCUMENT, 'thinking': True},
                       {'document': self.DOCUMENT, 'system': 'Be brief.'},
                       {'document': self.DOCUMENT, 'recipeLayer': {}},
                       {'document': self.DOCUMENT, 'namesAttachments': True},
                       {'document': self.DOCUMENT, 'values': {'v': 'x' * player.MOST_VALUES}},
                       {'document': dict(self.DOCUMENT, description='x' * (256 * 1024))}):
            with self.subTest(record=record):
                params = rec.send_params(request.recipe_message(), {'kind': 'recipe', **record})
                with self.assertRaises(InvalidParamsError) as raised:
                    self.engine.send(params)
                if 'x' * 100 in json.dumps(record):
                    field = 'values' if 'values' in record else 'document'
                    self.assertIn(f'{field}: more than', raised.exception.message)
        self.assertEqual(self.db.runs.list_runs()[1], 0)

    def test_a_value_of_the_wrong_type_and_a_file_variable_given_no_handle_are_rejected_in_words(self):
        task = self.play(steps(('kit_priced', {'cost': '{{n}}'}), variables=[{'name': 'n', 'type': 'number'}]),
                         values={'n': 'many'})
        self.assertEqual((task['status']['state'], self.said(task)),
                         (rec.REJECTED, 'variables.n: this does not fit the type number.'))
        document = steps(('kit_take', {'image': '{{photo}}'}), variables=[{'name': 'photo', 'type': 'file'}])
        task = self.play(document, values={'photo': 'cat.gif'}, files=[rec.raw_part(b'x', 'image/gif', 'cat.gif')])
        self.assertEqual(self.said(task), 'variables.photo: name one of the files sent with the run, as attachment#1 '
                                          'for the first.')
        self.assertEqual(self.kit['kit_take'].calls, [])

    def test_a_stored_recipe_deleted_while_its_run_waits_goes_on_from_the_run_s_copy(self):
        stored = self.stored_recipe(steps(('kit_network', {'url': NETWORK}), ('kit_read', {'key': 'kept'})))
        task = self.play(recipe_id=stored['id'])
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        self.assertEqual(self.engine.delete_recipe({'id': stored['id']}), {'deleted': True})
        task = self.respond(task['id'], 'allow_once')
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.said(task))
        self.assertEqual(self.kit['kit_read'].calls, [{'key': 'kept'}])

    def test_an_agent_session_s_tool_switched_off_is_not_the_recipe_s(self):
        first = self.run_agent([piece('Hello.'), done()])
        self.db.runs.set_session_settings(first['contextId'], {'request': {'tools': ['kit_read']}})
        task = self.play(steps(('kit_read', {'key': 'a'}), ('kit_priced', {})), context_id=first['contextId'])
        self.assertEqual(self.failure(task['id'])[0], 'Step 2 (kit_priced) cannot run: its tool is not among the '
                                                      'tools this run may use.')
        self.assertEqual((self.kit['kit_read'].calls, self.kit['kit_priced'].calls), ([], []))

    def test_a_message_to_a_prompt_recipe_s_run_is_taken(self):
        entered, go = threading.Event(), threading.Event()
        self.script += [gated(entered, go, piece('Done.'), done()), answering(piece('Also the moon.'), done())]
        document = prompted('Name the sun.', roles={'orchestrator': {'hostId': 'a41d', 'model': 'one'}})
        task = self.sent(request.recipe_params(document=document))
        self.assertTrue(entered.wait(10))
        try:
            self.engine.send(request.steer_params(task['id'], task['contextId'], 'And the moon.'))
        finally:
            go.set()
        task = self.reach(task['id'], *rec.TERMINAL)
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.said(task))
        self.assertEqual(self.answered(task['id']), 'Also the moon.')
        self.assertIn({'role': 'user', 'content': 'And the moon.'}, self.calls[-1]['messages'])

    def test_a_marked_client_is_refused_the_run(self):
        client = test_tool_run.ToolCase.client_of(self, 'command', marked=True)
        with self.assertRaises(ClientNotPermittedError):
            client.send(request.recipe_params(document=self.DOCUMENT))
        self.assertEqual(self.db.runs.list_runs()[1], 0)

    def test_sessions_read_shows_the_run(self):
        task = self.play(self.DOCUMENT)
        read = self.engine.read_session({'contextId': task['contextId']})
        run, = read['runs']
        self.assertEqual((run['id'], run['kind']), (task['id'], 'recipe'))
        self.assertIn('step 1: Look', json.dumps(run))

    def test_a_command_s_run_ends_as_the_loop_s(self):
        task = self.play(self.DOCUMENT, profile='cli', canAnswer=True)
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.said(task))
        record = self.record(task['id'])
        self.assertEqual((record['profile'], record['canAnswer'], record['recipe']),
                         ('cli', True, {'name': 'Replay', 'format': 1}))
        self.assertEqual(self.db.runs.get_session(task['contextId'])['origin'], 'cli')
        self.assertEqual(self.ended(task['id']), [('kit_read', 'ok', None)])
        result, = self.stored_of(task['id'], ev.TOOL_CALL_RESULT)
        self.assertEqual(self.answered(task['id']), result['content'])
        self.assertEqual(self.steps(task['id']), [(ev.STEP_STARTED, 'step 1: Look'), (ev.STEP_FINISHED, 'step 1: Look')])
        closing = self.closing(task['id'])
        self.assertEqual((closing['type'], closing['outcome']['type']), (ev.RUN_FINISHED, 'success'))
        self.assertEqual(player.step_name(3, 'Look'), 'step 3: Look')
        self.assertWellFormed(task['id'])


# The tests that cannot apply over the socket: the mark in each one's source, and why (see `engine_modes`).
EXCLUDED = {
    'ClosedAtOnceTests.test_refuse_in_steps_fails_at_the_step_and_fail_says_why':
        ('askWindow=True', 'over the socket the test\'s client is a window, so a question is never closed at once'),
    'ClosedAtOnceTests.test_refuse_in_a_prompt_lets_the_model_carry_on':
        ('askWindow=True', 'over the socket the test\'s client is a window, so a question is never closed at once'),
}
engine_modes.over_socket(globals(), test_engine.EngineCase, EXCLUDED)

if __name__ == '__main__':
    unittest.main()
