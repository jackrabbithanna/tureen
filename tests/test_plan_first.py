"""A plan approved first (step 12, WP-285), without widgets: with Plan first on, an agent's run plans until the person
approves its plan. Its system prompt holds the planning instructions while it plans and not after; a write and a paid
call are refused in words whatever would allow them, a read runs; the answer that ends planning with a step not
completed asks the plan's question, and one with no plan ends as any run; approved, the session is marked with the
answer's text, the model told in a note sent after that answer the same bytes in every later request, and a later run
of the session plans no more and is given the text with the plan; sent back with words, those are the person's
message, without, a note says so; stopped, the run is cancelled; not answered, or with nobody to ask, the run ends
with the answer and says why; Plan Again plans again, as `--plan-first` does in a session already approved. The
model is scripted; nothing is sent."""
import json
from dataclasses import replace
import re
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import test_engine
from src.agent import loop, plan_first, presets
from src.agent.loop import HELD
from src.agent import plan as plans
from src.agent import plan_document as documents
from src.agent import summary as summaries
from src.cli import history
from src.engine import events as ev
from src.engine import reader as rd
from src.engine import records as rec
from src.settings_policy import PLAN_FIRST
from src.settings_registry import MAX_RESULT
from src.tools.types import READ_RESULT
from src.tools.policy import PLANNING, PLANNING_DOCUMENT_WORDS, PLANNING_WORDS
from test_agent_plan import FIRST, SECOND, THIRD, SessionCase, given_of, planning, times
from test_agent_subagents import ON, SubagentCase, spawn, wait
from test_agent_summary import OUT, TOOLS, SummaryCase, long, reading, summary
from test_agent_cost import CAPABLE, MOST
from test_chat_run import answering, call, done, piece
from src import run_words
from src.cli.runner import note_text
from src.engine.artifacts import read_whole
from src.engine.reader import RunReader
from src.providers import LOCAL_SERVER, OllamaProvider
from src.providers.base import THOUGHT_BY

ANSWER = 'The plan: read the notes, then write the answer. Nothing else changes.'


def begun_of(case, task_id):
    """The run's `events.PLANNING_BEGUN` events."""
    return [event for event in case.stored_of(task_id, ev.CUSTOM) if event['name'] == ev.PLANNING_BEGUN]


def answered_of(case, task_id):
    """The values of the run's `events.PLAN_ANSWERED`."""
    return [event['value'] for event in case.stored_of(task_id, ev.CUSTOM) if event['name'] == ev.PLAN_ANSWERED]


class PlanFirstCase(SessionCase):
    """An agent's run with the plan on and Plan first switched on for every run of the tab's profile."""

    def setUp(self):
        super().setUp()
        self.db.settings.set(PLAN_FIRST, True)
        self.db.settings.set('approval.write', 'never')  # a write runs unasked once the plan is approved

    def planned(self, *more, prompt='Do it.', **fields):
        """A run that plans FIRST and answers with ANSWER, then whatever `more` scripts: its task, waiting."""
        return self.run_agent([piece('Planning.', calls=[planning(*FIRST)]), done()], [piece(ANSWER), done()], *more,
                              prompt=prompt, **fields)

    def respond(self, task_id, given):
        item = self.asked(task_id)
        if given is None:
            entry = ev.resume_entry(item['id'], ev.CANCELLED)
        else:
            option, message = given if isinstance(given, tuple) else (given, None)
            entry = ev.resume_entry(item['id'], payload={'optionId': option,
                                                         **({'message': message} if message is not None else {})})
        self.engine.send(test_engine.answer(task_id, [entry], int(self.task(task_id)['generation'])))
        return self.reach(task_id, *rec.TERMINAL, *rec.WAITING)

    def system(self, request):
        return request['messages'][0]['content']


class PlanningTests(PlanFirstCase):
    def test_the_answer_asks_the_question_with_the_plan_and_the_answer_and_refuses_writes_meanwhile(self):
        task = self.run_agent([piece(calls=[planning(*FIRST), call('kit_read', key='a'),
                                            call('kit_write', key='k', lines=['x']), call('kit_paid', prompt='p')]),
                               done()], [piece(ANSWER), done()])
        task_id = task['id']
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        item = self.asked(task_id)
        self.assertEqual(item['reason'], ev.QUESTION)
        facts = item['metadata'][ev.TUREEN][plan_first.KEY]
        self.assertEqual(facts['plan'], {'steps': [{'step': text, 'status': status} for text, status in FIRST]})
        self.assertEqual(facts['answer'], ANSWER)
        self.assertIsInstance(facts['messageId'], str)
        self.assertEqual([option['optionId'] for option in item['metadata'][ev.TUREEN]['options']],
                         list(plan_first.OPTIONS))
        # A read ran; the write and the paid call were refused in words, never run.
        results = {event['toolCallId']: event for event in self.stored_of(task_id, ev.TOOL_CALL_RESULT)}
        starts = {event['toolCallName']: event['toolCallId'] for event in self.stored_of(task_id, ev.TOOL_CALL_START)}
        self.assertEqual(self.kit['kit_read'].calls, [{'key': 'a'}])
        self.assertEqual((self.kit['kit_write'].calls, self.kit['kit_paid'].calls), ([], []))
        for name in ('kit_write', 'kit_paid'):
            with self.subTest(name=name):
                result = results[starts[name]]
                self.assertEqual(result['metadata'][ev.TUREEN]['code'], PLANNING)
                self.assertIn(PLANNING_DOCUMENT_WORDS, result['content'])
                self.assertNotIn(PLANNING_WORDS, result['content'])
        # The instructions are in the system prompt of every request while it plans.
        for request in self.calls:
            self.assertIn(plan_first.DOCUMENT_INSTRUCTIONS, self.system(request))
        self.assertIsNone(self.db.runs.get_session(task['contextId'])['plan_approval'])
        self.assertWellFormed(task_id)

    def test_with_write_plan_refused_by_a_rule_a_refused_call_reads_the_words_without_it(self):
        self.db.rules.add('tool', 'deny', tool=documents.NAME)
        task = self.run_agent([piece(calls=[planning(*FIRST), call('kit_write', key='k', lines=['x']),
                                            call('kit_paid', prompt='p')]), done()], [piece(ANSWER), done()])
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        self.assertEqual((self.kit['kit_write'].calls, self.kit['kit_paid'].calls), ([], []))
        refused = [event['content'] for event in self.stored_of(task['id'], ev.TOOL_CALL_RESULT)
                   if event['metadata'][ev.TUREEN].get('code') == PLANNING]
        self.assertEqual(len(refused), 2)
        for content in refused:
            self.assertIn(PLANNING_WORDS, content)
            self.assertNotIn(PLANNING_DOCUMENT_WORDS, content)
        for request in self.calls:  # the same fact as its instructions
            self.assertIn(plan_first.INSTRUCTIONS, self.system(request))

    def test_approved_the_session_is_marked_the_model_told_and_the_rest_as_before(self):
        task = self.planned()
        task_id, context_id = task['id'], task['contextId']
        before = len(self.calls)
        self.script += [answering(piece(calls=[call('kit_write', key='k', lines=['x'])]), done()),
                        answering(piece('Written.'), done())]
        ended = self.respond(task_id, plan_first.APPROVE)
        self.assertEqual(ended['status']['state'], rec.COMPLETED)
        mark = self.db.runs.get_session(context_id)['plan_approval']
        self.assertEqual((mark['taskId'], mark['text']), (task_id, ANSWER))
        self.assertEqual(self.kit['kit_write'].calls, [{'key': 'k', 'lines': ['x']}])
        value, = answered_of(self, task_id)
        self.assertEqual((value['choice'], value['content']), (plan_first.APPROVED, plan_first.APPROVED_NOTE))
        after = self.calls[before:]
        self.assertEqual(len(after), 2)
        # The instructions are gone: the one change of the system prompt; the note follows the answer, the same
        # bytes in each later request.
        for request in after:
            self.assertNotIn(plan_first.DOCUMENT_INSTRUCTIONS, self.system(request))
            self.assertEqual(times(request['messages'], plan_first.APPROVED_NOTE), 1)
        said = [message['content'] for message in after[0]['messages']]
        self.assertEqual(said[said.index(ANSWER) + 1], plan_first.APPROVED_NOTE)
        self.assertEqual(after[1]['messages'][:len(after[0]['messages'])], after[0]['messages'])
        self.assertEqual(self.system(after[0]), self.system(after[1]))
        # Read by a reader: the session's approval, its text with the plan.
        found = self.engine.session_plan({'contextId': context_id})
        self.assertEqual(found['text'], ANSWER)
        self.assertEqual(found['approval']['taskId'], task_id)
        self.assertEqual(self.engine.get_session({'contextId': context_id})['planApproval']['taskId'], task_id)
        self.assertWellFormed(task_id)

    def test_a_later_run_plans_no_more_and_is_given_the_text_with_the_plan_until_plan_again(self):
        task = self.planned()
        self.script.append(answering(piece('Halfway.', calls=[planning(*SECOND)]), done()))
        self.script.append(answering(piece('Stopping here.'), done()))
        self.respond(task['id'], plan_first.APPROVE)
        context_id = task['contextId']
        second, sent = self.later(context_id, [piece(calls=[call('kit_write', key='k', lines=['y'])]), done()],
                                  [piece('Done.'), done()])
        self.assertEqual(second['status']['state'], rec.COMPLETED)
        self.assertEqual(self.kit['kit_write'].calls, [{'key': 'k', 'lines': ['y']}])
        given, = given_of(self, second['id'])
        self.assertEqual(given['content'], '\n\n'.join((
            plans.note_words(given['plan']),
            f'The session\'s plan document, version 1, written in an earlier run, approved by the person:\n{ANSWER}',
            documents.NOT_THIS)))
        for request in sent:
            self.assertNotIn(plan_first.DOCUMENT_INSTRUCTIONS, self.system(request))
        # Plan Again: the mark is gone, and the next run plans first.
        self.engine.update_session({'contextId': context_id, 'planAgain': True})
        self.assertIsNone(self.db.runs.get_session(context_id)['plan_approval'])
        third, sent = self.later(context_id, [piece(calls=[call('kit_write', key='k', lines=['z'])]), done()],
                                 [piece('Planned.'), done()])
        self.assertIn(plan_first.DOCUMENT_INSTRUCTIONS, self.system(sent[0]))
        self.assertEqual(self.kit['kit_write'].calls, [{'key': 'k', 'lines': ['y']}])
        # Given SECOND, still with a step not completed, as the plan as it stands: its answer asks again.
        self.assertEqual(third['status']['state'], rec.INPUT_REQUIRED)
        self.assertEqual(self.asked(third['id'])['metadata'][ev.TUREEN][plan_first.KEY]['plan']['steps'][1]['status'],
                         'in_progress')
        # A plan whose every step is completed is not given, whatever its text.
        found = plans.SessionPlan(plans.written({'steps': [{'step': 'a', 'status': 'completed'}]}), 'x', True, ANSWER)
        self.assertIsNone(plans.given(found, 'y'))

    def test_a_request_that_switches_it_on_plans_again_in_a_session_already_approved(self):
        task = self.planned()
        self.script.append(answering(piece('Done.'), done()))
        self.respond(task['id'], plan_first.APPROVE)
        context_id = task['contextId']
        self.assertTrue(plan_first.again({'overrides': {PLAN_FIRST: True}}))
        self.assertFalse(plan_first.again({'overrides': {PLAN_FIRST: False}}))
        self.assertFalse(plan_first.again({}))
        approval = self.db.runs.get_session(context_id)['plan_approval']
        on = {PLAN_FIRST: True}
        self.assertTrue(plan_first.starts(on, {'overrides': on}, 'agent', approval, True))
        self.assertFalse(plan_first.starts(on, {}, 'agent', approval, True))
        self.assertTrue(plan_first.starts(on, {}, 'agent', None, True))
        self.assertFalse(plan_first.starts(on, {}, 'recipe', None, True))
        self.assertFalse(plan_first.starts(on, {}, 'agent', None, False))  # not offered, or denied
        self.assertFalse(plan_first.starts({PLAN_FIRST: False}, {}, 'agent', None, True))
        # Planning is read from the log alone: the event that it began, and no approval after.
        begun = plan_first.began({'overrides': on})
        self.assertEqual((begun['name'], begun['value']), (ev.PLANNING_BEGUN, {'again': True}))
        approved = {'type': ev.CUSTOM, 'name': ev.PLAN_ANSWERED, 'value': {'choice': plan_first.APPROVED}}
        self.assertTrue(plan_first.planning([begun]))
        self.assertFalse(plan_first.planning([begun, approved]))
        self.assertFalse(plan_first.planning([]))
        self.assertFalse(plan_first.planning([{**begun, 'subagentRunId': 'child'}]))  # the run's first agent's alone
        # The approved first run began by planning, once; the run that planned again too.
        self.assertEqual(len(begun_of(self, task['id'])), 1)

    def test_sent_back_with_words_they_are_the_person_s_message_without_a_note_says_so(self):
        task = self.planned()
        self.script.append(answering(piece('Another plan.', calls=[planning(*SECOND)]), done()))
        self.script.append(answering(piece('Plan two.'), done()))
        before = len(self.calls)
        again = self.respond(task['id'], (plan_first.REVISE, '  Use the other notes.  '))
        self.assertEqual(again['status']['state'], rec.INPUT_REQUIRED)  # the plan written again asks again
        request = self.calls[before]
        self.assertIn(plan_first.DOCUMENT_INSTRUCTIONS, self.system(request))
        said = [message['content'] for message in request['messages']]
        self.assertEqual(said[said.index(ANSWER) + 1], 'Use the other notes.')
        value, = answered_of(self, task['id'])
        self.assertEqual((value['choice'], value['content']), (plan_first.SENT_BACK, ''))
        self.assertIsNone(self.db.runs.get_session(task['contextId'])['plan_approval'])
        # Shown in the timeline as the person's message.
        users = [item for item in rd.find_all(self.tree(task['id']), rd.MESSAGE)
                 if item['fields'].get('role') == 'user' and item['fields'].get('text') == 'Use the other notes.']
        self.assertEqual(len(users), 1)
        # `tureen history show` says the answer and the words.
        shown = history.Shown({'kind': 'agent'}, lambda artifact: artifact).lines(
            [(self.db.runs.get_run(task['id']), self.tree(task['id']))])
        asked = [line.strip() for line in shown if 'Approve the plan?' in line or line.strip().startswith(
            ('Answer: ', 'Words: '))]
        self.assertEqual(asked[:3], ['Asked: Approve the plan?', 'Answer: Send Back With Words',
                                     'Words: Use the other notes.'])
        # Without words: the note.
        self.script.append(answering(piece('Plan three.'), done()))
        before = len(self.calls)
        third = self.respond(task['id'], (plan_first.REVISE, ''))
        self.assertEqual(third['status']['state'], rec.INPUT_REQUIRED)
        said = [message['content'] for message in self.calls[before]['messages']]
        self.assertEqual(said[said.index('Plan two.') + 1], plan_first.SENT_BACK_NOTE)
        self.assertWellFormed(task['id'])

    def test_stopped_it_is_cancelled_and_not_answered_it_ends_with_the_answer_and_says_why(self):
        task = self.planned()
        stopped = self.respond(task['id'], plan_first.STOP)
        self.assertEqual(stopped['status']['state'], rec.CANCELED)
        self.assertIsNone(self.db.runs.get_session(task['contextId'])['plan_approval'])
        # Walked away from before its time (a terminal's end of input): not answered.
        other = self.planned(prompt='Again.')
        ended = self.respond(other['id'], None)
        self.assertEqual(ended['status']['state'], rec.COMPLETED)
        ours = self.closing(other['id'])['metadata'][ev.TUREEN]
        self.assertEqual((ours.get('note'), ours.get(plan_first.NOT_APPROVED)),
                         ('The plan was not answered, so it was not approved.', plan_first.UNANSWERED))
        self.assertEqual(self.answer_text(other['id']), [rec.text_part(ANSWER)])

    def test_not_answered_within_the_wait_it_ends_saying_so(self):
        self.db.settings.set('approval.wait_seconds', 1)
        task = self.planned()
        self.assertIn('expiresAt', self.asked(task['id']))
        ended = self.reach(task['id'], *rec.TERMINAL)  # the engine's expiry
        self.assertEqual(ended['status']['state'], rec.COMPLETED)
        ours = self.closing(task['id'])['metadata'][ev.TUREEN]
        self.assertEqual((ours.get('note'), ours.get(plan_first.NOT_APPROVED)),
                         ('The plan was not approved in time.', plan_first.LATE))
        self.assertEqual(self.answer_text(task['id']), [rec.text_part(ANSWER)])

    def test_with_nobody_to_ask_the_run_ends_with_its_plan_and_says_so_never_asking(self):
        # A command's run with no terminal and no window: the loop's own ending, before any question is put.
        task = self.planned(profile='cli')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertFalse([event for _s, event in self.stored(task['id']) if event['type'] == ev.RUN_FINISHED
                          and (event.get('outcome') or {}).get('type') == 'interrupt'])
        ours = self.closing(task['id'])['metadata'][ev.TUREEN]
        self.assertEqual((ours.get('note'), ours.get(plan_first.NOT_APPROVED)),
                         ('The plan was not approved: nobody could be asked.', plan_first.NOBODY))
        self.assertEqual(self.answer_text(task['id']), [rec.text_part(ANSWER)])
        self.assertIn(plan_first.DOCUMENT_INSTRUCTIONS, self.system(self.calls[0]))
        self.assertIsNone(self.db.runs.get_session(task['contextId'])['plan_approval'])
        self.assertEqual(plan_first.unapproved_words(plan_first.NOBODY), ours['note'])

    def test_with_no_plan_or_every_step_completed_the_run_ends_as_any_and_still_plans(self):
        task = self.run_agent([piece('Nothing to plan.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        done_ = self.run_agent([piece(calls=[planning(*THIRD)]), done()], [piece('All done.'), done()])
        self.assertEqual(done_['status']['state'], rec.COMPLETED)
        self.assertIsNone(self.db.runs.get_session(done_['contextId'])['plan_approval'])

    def test_off_nothing_is_refused_and_no_instructions_are_sent(self):
        self.db.settings.set(PLAN_FIRST, False)
        task = self.run_agent([piece(calls=[planning(*FIRST), call('kit_write', key='k', lines=['x'])]), done()],
                              [piece(ANSWER), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.kit['kit_write'].calls, [{'key': 'k', 'lines': ['x']}])
        self.assertNotIn(plan_first.DOCUMENT_INSTRUCTIONS, self.system(self.calls[0]))


class SameInEveryStretchTests(PlanFirstCase):
    """Whether a run plans is decided once, before its first request, and kept in its log (WP-285)."""

    def test_plan_again_pressed_during_a_run_of_an_approved_session_changes_nothing_of_that_run(self):
        task = self.planned()
        self.script.append(answering(piece('Done.'), done()))
        self.respond(task['id'], plan_first.APPROVE)
        context_id = task['contextId']
        self.db.settings.set('approval.read', 'always')  # the read asks: the run waits while Plan Again is pressed
        second, _sent = self.later(context_id, [piece(calls=[call('kit_read', key='a')]), done()])
        self.assertEqual(second['status']['state'], rec.AUTH_REQUIRED)  # the read's approval
        self.assertEqual(begun_of(self, second['id']), [])
        self.engine.update_session({'contextId': context_id, 'planAgain': True})
        before = len(self.calls)
        self.script += [answering(piece(calls=[call('kit_write', key='k', lines=['y'])]), done()),
                        answering(piece('Written.'), done())]
        ended = self.respond(second['id'], 'allow_once')
        self.assertEqual(ended['status']['state'], rec.COMPLETED)
        self.assertEqual(self.kit['kit_write'].calls, [{'key': 'k', 'lines': ['y']}])
        for request in self.calls[before:]:
            self.assertNotIn(plan_first.DOCUMENT_INSTRUCTIONS, self.system(request))
        self.assertEqual(begun_of(self, second['id']), [])
        # The next run plans.
        third, sent = self.later(context_id, [piece('Planned.'), done()])
        self.assertIn(plan_first.DOCUMENT_INSTRUCTIONS, self.system(sent[0]))
        self.assertEqual(len(begun_of(self, third['id'])), 1)

    def test_a_mark_another_run_wrote_does_not_end_this_run_s_planning(self):
        task = self.planned()
        context_id = task['contextId']
        self.db.runs.approve_plan(context_id, {'at': 1.0, 'taskId': 'another-run', 'text': 'Another plan.'})
        before = len(self.calls)
        self.script += [answering(piece(calls=[call('kit_write', key='k', lines=['x'])]), done()),
                        answering(piece('Plan two.'), done())]
        again = self.respond(task['id'], (plan_first.REVISE, 'Shorter.'))
        self.assertEqual(again['status']['state'], rec.INPUT_REQUIRED)  # asked again: it still plans
        self.assertEqual(self.kit['kit_write'].calls, [])
        for request in self.calls[before:]:
            self.assertIn(plan_first.DOCUMENT_INSTRUCTIONS, self.system(request))

    def test_an_engine_started_again_mid_planning_still_plans(self):
        task = self.planned()
        self.restart()
        before = len(self.calls)
        self.script += [answering(piece(calls=[call('kit_write', key='k', lines=['x'])]), done()),
                        answering(piece('Plan two.'), done())]
        again = self.respond(task['id'], (plan_first.REVISE, 'Shorter.'))
        self.assertEqual(again['status']['state'], rec.INPUT_REQUIRED)
        self.assertEqual(self.kit['kit_write'].calls, [])
        refused = [event for event in self.stored_of(task['id'], ev.TOOL_CALL_RESULT)
                   if (event.get('metadata') or {}).get(ev.TUREEN, {}).get('code') == PLANNING]
        self.assertEqual(len(refused), 1)
        for request in self.calls[before:]:
            self.assertIn(plan_first.DOCUMENT_INSTRUCTIONS, self.system(request))
        self.assertEqual(len(begun_of(self, task['id'])), 1)


LONG = 'Read the notes, then write the answer, and change nothing else. ' * 60


class LongTextTests(PlanFirstCase):
    def test_an_approved_text_too_long_for_one_result_is_given_by_its_handle_and_read_with_read_result(self):
        self.db.settings.set(MAX_RESULT, 256)
        task = self.run_agent([piece('Planning.', calls=[planning(*FIRST)]), done()], [piece(LONG), done()])
        self.script.append(answering(piece('Stopping.'), done()))
        self.respond(task['id'], plan_first.APPROVE)
        self.assertEqual(self.db.runs.get_session(task['contextId'])['plan_approval']['text'], LONG)
        tools = ['kit_read', 'kit_write', READ_RESULT, plans.NAME]
        given_text = self._later_reading(task['contextId'], tools)
        self.assertIn(LONG[:40], given_text)

    def _later_reading(self, context_id, tools):
        """A later run that reads the approved text by the handle its note names: what read_result gave."""
        holder = {}

        def reading(_kwargs):
            head = documents.GIVEN.format(1, documents.APPROVED)
            note = next(message['content'] for message in _kwargs['messages'] if head in message['content'])
            self.assertIn('It is too long to give here, and is kept as text#', note)
            self.assertNotIn(LONG, note)
            handle = re.search(r'kept as (text#\d+)\.', note).group(1)
            self.assertIn(f'{READ_RESULT} {{"result": {{"ref": "{handle}"}}}}', note)
            holder['handle'] = handle
            return iter([piece(calls=[{'function': {'name': READ_RESULT, 'arguments': {'result': {'ref': handle}}}}]),
                         done()])
        self.script += [reading, answering(piece('Done.'), done())]
        task = self.run_agent(prompt='Again.', tools=tools, context_id=context_id)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        given, = given_of(self, task['id'])
        self.assertTrue(given['content'].endswith(f'{documents.APPROVED}:\n{given[HELD]["words"]}\n\n{documents.NOT_THIS}'))
        starts = {event['toolCallId']: event['toolCallName'] for event in self.stored_of(task['id'],
                                                                                         ev.TOOL_CALL_START)}
        read, = [event['content'] for event in self.stored_of(task['id'], ev.TOOL_CALL_RESULT)
                 if starts[event['toolCallId']] == READ_RESULT]
        return read


class SubagentTests(SubagentCase):
    """A sub-agent of a run that plans first: its system text says so while the run plans, and its writes are refused;
    once the plan is approved, neither."""

    def setUp(self):
        super().setUp()
        agent = presets.PRESETS[presets.AGENT]
        kept = patch.dict(presets.PRESETS, {presets.AGENT: presets.Preset(
            agent.name, agent.sources, agent.prompt, (presets.PLAN,))})
        kept.start()
        self.addCleanup(kept.stop)
        self.db.settings.set(PLAN_FIRST, True)
        self.db.settings.set('approval.write', 'never')

    def test_a_child_is_told_it_plans_and_its_write_refused_until_the_plan_is_approved(self):
        self.child('Task A.', answering(piece(calls=[call('kit_write', key='a', lines=['x'])]), done()),
                   answering(piece('A planned.'), done()))
        self.child('Task B.', answering(piece(calls=[call('kit_write', key='b', lines=['y'])]), done()),
                   answering(piece('B wrote.'), done()))
        task = self.go([piece(calls=[spawn('Task A.', name='a'), planning(*FIRST)]), done()],
                       [piece(calls=[wait('a', seconds=30)]), done()], [piece(ANSWER), done()],
                       tools=[*ON, plans.NAME])
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        child = self.asked['Task A.']
        self.assertIn(plan_first.CHILD, child[0]['messages'][0]['content'])
        self.assertNotIn(plan_first.DOCUMENT_INSTRUCTIONS, child[0]['messages'][0]['content'])
        self.assertEqual(self.kit['kit_write'].calls, [])
        child_id = self.child_id(task['id'], 'a')
        refused = [event for event in self.stored_of(task['id'], ev.TOOL_CALL_RESULT)
                   if event.get('subagentRunId') == child_id]
        self.assertEqual(refused[0]['metadata'][ev.TUREEN]['code'], PLANNING)
        self.assertIn(PLANNING_WORDS, refused[0]['content'])  # it may not write the document
        self.assertNotIn(PLANNING_DOCUMENT_WORDS, refused[0]['content'])
        # Approved: the next child is not told so, and its write runs.
        self.script += [answering(piece(calls=[spawn('Task B.', name='b')]), done()),
                        answering(piece(calls=[wait('b', seconds=30)]), done()), answering(piece('Done.'), done())]
        item, = self.closing(task['id'])['outcome']['interrupts']
        entry = ev.resume_entry(item['id'], payload={'optionId': plan_first.APPROVE})
        self.engine.send(test_engine.answer(task['id'], [entry], int(self.task(task['id'])['generation'])))
        ended = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(ended['status']['state'], rec.COMPLETED)
        self.assertNotIn(plan_first.CHILD, self.asked['Task B.'][0]['messages'][0]['content'])
        self.assertEqual(self.kit['kit_write'].calls, [{'key': 'b', 'lines': ['y']}])
        self.assertWellFormed(task['id'])


# The model bound to the role planner in these tests, and the run's own (WP-289): two models, priced alike, on two
# hosts. A reply of done(1000, 500) costs 0.002.
PLANNER = ('b52e', 'plans')
WORKER = rec.target('a41d', 'works')
PRICED = {'capabilities': ['completion', 'tools', 'thinking'], 'pricing': {'prompt': '0.000001',
                                                                           'completion': '0.000002'}}


def carrying(content='', thinking='', value='P', calls=None):
    """A piece of a reply that carries a part for its provider, `value`."""
    chunk = piece(content, thinking, calls=calls)
    chunk['message']['carried'] = [{'value': value, 'type': 'thinking'}]
    return chunk


def models_of(case, task_id):
    """The values of the run's `events.STRETCH_MODEL`, (why, host id, model) each."""
    return [(event['value']['why'], event['value']['hostId'], event['value']['model'])
            for event in case.stored_of(task_id, ev.CUSTOM) if event['name'] == ev.STRETCH_MODEL]


class PlannerTests(PlanFirstCase):
    """A model for planning (WP-289): while a run plans first, its first agent's requests go to the model bound to the
    role planner; from the approval on, to the run's own, with one history. The scripted host takes back what a
    reply carried (Ollama made to), so that what each model is sent of the other's reasoning shows."""

    def setUp(self):
        super().setUp()
        carry = patch.object(OllamaProvider, 'capabilities', replace(LOCAL_SERVER, carries_reasoning=True))
        carry.start()
        self.addCleanup(carry.stop)

    def open(self):
        runtime = super().open()
        listed = runtime.context.services.catalog.models.side_effect
        runtime.context.services.catalog.models.side_effect = lambda connection, cancel=None, refresh=False: [
            *listed(connection, cancel, refresh), ('plans', dict(PRICED)), ('works', dict(PRICED))]
        return runtime

    def planned_by(self, *more, **fields):
        """A run that plans FIRST, thinking and carrying as it does, and answers with ANSWER: its task, waiting."""
        return self.run_agent([carrying('Planning.', 'Thought A.', 'PA', calls=[planning(*FIRST)]), done(1000, 500)],
                              [carrying(ANSWER, 'Thought B.', 'PB'), done(1000, 500)], *more, target=WORKER,
                              **fields)

    def test_the_planner_s_model_plans_and_the_run_s_own_goes_on_from_the_approval_with_one_history(self):
        self.db.settings.bind_role('planner', *PLANNER)
        task = self.planned_by()
        task_id = task['id']
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        self.assertEqual([request['model'] for request in self.calls], ['plans', 'plans'])
        # The planner's own reasoning goes back to it, as it would to any model that made it.
        said = [message for message in self.calls[1]['messages'] if message['role'] == 'assistant']
        self.assertEqual((said[0]['thinking'], said[0]['carried']), ('Thought A.', [{'value': 'PA', 'type': 'thinking'}]))
        self.assertFalse(any(THOUGHT_BY in message for request in self.calls for message in request['messages']))
        self.assertEqual(models_of(self, task_id), [(run_words.BY_PLANNER, *PLANNER)])
        facts = self.asked(task_id)['metadata'][ev.TUREEN][plan_first.KEY]
        self.assertEqual(facts['models'], {'planner': {'hostId': 'b52e', 'model': 'plans'},
                                           'orchestrator': {'hostId': 'a41d', 'model': 'works'}})
        self.assertEqual(run_words.planned_by_words(facts['models']), 'Planned by plans. works does the work.')
        last = self.calls[-1]
        self.script += [answering(piece(calls=[call('kit_write', key='k', lines=['x'])]), done(1000, 500)),
                        answering(piece('Written.'), done(1000, 500))]
        ended = self.respond(task_id, plan_first.APPROVE)
        self.assertEqual(ended['status']['state'], rec.COMPLETED)
        after = self.calls[2:]
        self.assertEqual([request['model'] for request in after], ['works', 'works'])
        # One history: the orchestrator's first request holds the planner's turns as they were sent, then its answer
        # and the note; none of the planner's reasoning, carried or thought, goes to another model.
        self.assertEqual(after[0]['messages'][1:len(last['messages'])], [
            {key: value for key, value in message.items() if key not in ('thinking', 'carried')}
            for message in last['messages'][1:]])
        said = [message['content'] for message in after[0]['messages']]
        self.assertEqual(said[said.index(ANSWER) + 1], plan_first.APPROVED_NOTE)
        for request in after:
            for message in request['messages']:
                self.assertNotIn('carried', message)
                self.assertNotIn('thinking', message)
                self.assertNotIn(THOUGHT_BY, message)
        self.assertEqual(models_of(self, task_id), [(run_words.BY_PLANNER, *PLANNER),
                                                    (run_words.AT_APPROVAL, 'a41d', 'works')])
        # The cost names both: each stretch's usage its model's, every reply's cost counted.
        used = sorted({(entry['model'], entry['inputTokens']) for _s, event in self.stored(task_id)
                       if event['type'] == ev.RUN_FINISHED for entry in event.get('usage') or ()})
        self.assertEqual([model for model, _tokens in used], ['plans', 'works'])
        reader = RunReader(task_id)
        reader.feed_rows(self.db.runs.read_events(task_id))
        known, unknown = run_words.spending(reader)
        self.assertAlmostEqual(known, 4 * 0.002)
        self.assertFalse(unknown)
        # Each reply under its own model, read from the log: the window's, the command line's and the export's.
        replies = [item for item in run_words.walk(reader.root)
                   if item.kind == rd.MESSAGE and item.fields.get('role') == 'assistant']
        self.assertEqual([(run_words.model_at(reader.root, item.id) or {}).get('model') for item in replies],
                         ['plans', 'plans', 'works', 'works'])
        self.assertEqual(run_words.first_model(reader.root)['model'], 'plans')
        took = next(event for event in self.stored_of(task_id, ev.CUSTOM) if event['name'] == ev.STRETCH_MODEL
                    and event['value']['why'] == run_words.AT_APPROVAL)
        words = 'The plan was approved. works goes on from here.'
        self.assertEqual(note_text(took), words)
        self.assertIsNone(note_text(next(event for event in self.stored_of(task_id, ev.CUSTOM)
                                         if event['name'] == ev.STRETCH_MODEL)))
        shown = history.Shown({'kind': 'agent'}, lambda artifact: artifact).lines(
            [(self.db.runs.get_run(task_id), self.tree(task_id))])
        self.assertIn('  Model: plans on OpenRouter', shown)
        self.assertIn(f'  Note: {words}', shown)
        made = self.engine.export_session({'contextId': task['contextId'], 'format': 'json'})
        messages = json.loads(read_whole(self.engine, made['artifactId'])[0])['conversation']['messages']
        self.assertEqual([message.get('model') for message in messages if message['role'] == 'assistant'],
                         ['plans', 'plans', 'works', 'works'])
        self.assertWellFormed(task_id)

    def test_a_later_run_of_the_session_is_not_sent_the_planner_s_thinking(self):
        self.db.settings.bind_role('planner', *PLANNER)
        task = self.planned_by()
        self.script.append(answering(piece('Done.'), done()))
        self.respond(task['id'], plan_first.APPROVE)
        _later, sent = self.later(task['contextId'], [piece('Again.'), done()], target=WORKER)
        self.assertEqual(sent[0]['model'], 'works')
        self.assertFalse(any('thinking' in message or 'carried' in message for message in sent[0]['messages']))
        # Back on the planner's own model, its thinking is its again.
        _back, sent = self.later(task['contextId'], [piece('Back.'), done()], target=rec.target(*PLANNER))
        thought = [message.get('thinking') for message in sent[0]['messages'] if message['role'] == 'assistant']
        self.assertEqual(thought[:2], ['Thought A.', 'Thought B.'])

    def test_unbound_the_run_s_own_model_plans_and_nothing_is_written(self):
        task = self.planned_by()
        self.assertEqual([request['model'] for request in self.calls], ['works', 'works'])
        self.assertNotIn('models', self.asked(task['id'])['metadata'][ev.TUREEN][plan_first.KEY])
        self.script.append(answering(piece('Done.'), done()))
        self.respond(task['id'], plan_first.APPROVE)
        self.assertEqual([request['model'] for request in self.calls], ['works'] * 3)
        self.assertEqual(models_of(self, task['id']), [])
        # Its thinking goes as it always went: the same model asks.
        self.assertEqual([message.get('thinking') for message in self.calls[-1]['messages']
                          if message['role'] == 'assistant'], ['Thought A.', 'Thought B.'])
        self.assertWellFormed(task['id'])

    def test_bound_to_the_run_s_own_model_it_plans_with_it_and_no_note_is_written(self):
        self.db.settings.bind_role('planner', 'a41d', 'works')
        task = self.planned_by()
        self.assertNotIn('models', self.asked(task['id'])['metadata'][ev.TUREEN][plan_first.KEY])
        self.script.append(answering(piece('Done.'), done()))
        self.respond(task['id'], plan_first.APPROVE)
        self.assertEqual([request['model'] for request in self.calls], ['works'] * 3)
        self.assertEqual(models_of(self, task['id']), [(run_words.BY_PLANNER, 'a41d', 'works')])
        self.assertFalse([event for event in self.stored_of(task['id'], ev.CUSTOM) if note_text(event)])

    def test_a_run_that_does_not_plan_first_never_resolves_the_planner(self):
        self.db.settings.bind_role('planner', *PLANNER)
        self.db.settings.set(PLAN_FIRST, False)
        with patch.object(loop.AgentKind, '_planner') as planner:
            task = self.planned_by()
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(planner.call_count, 0)
        self.assertEqual([request['model'] for request in self.calls], ['works', 'works'])
        self.assertEqual(models_of(self, task['id']), [])

    def test_a_planner_s_model_the_run_may_not_use_fails_in_words_and_asks_nothing(self):
        self.db.settings.bind_role('planner', *PLANNER)
        self.db.settings.remove_allowed_model('agent')
        self.db.settings.add_allowed_model('agent', 'a41d')
        task = self.planned_by()
        self.assertEqual(task['status']['state'], rec.FAILED)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.closing(task['id'])['message'],
                         'The model bound to the role planner is not allowed here. Bind an allowed one, or clear the '
                         'role.')

    def test_a_session_s_own_binding_is_the_nearest(self):
        self.db.settings.bind_role('planner', 'a41d', 'works')
        task = self.planned_by()
        self.respond(task['id'], plan_first.STOP)
        self.engine.set_role({'name': 'planner', 'hostId': PLANNER[0], 'model': PLANNER[1],
                              'contextId': task['contextId']})
        again, sent = self.later(task['contextId'], [piece('Plan.', calls=[planning(*FIRST)]), done()],
                                 [piece(ANSWER), done()], target=WORKER)
        self.assertEqual(again['status']['state'], rec.INPUT_REQUIRED)
        self.assertEqual([request['model'] for request in sent], ['plans', 'plans'])


class PlannerChildTests(SubagentCase):
    """A sub-agent started while the run plans with the planner's model (WP-289): one whose spawn names no model has its
    parent's of that stretch, the planner's, as any child has its parent's; once the plan is approved, the run's
    own."""

    def setUp(self):
        super().setUp()
        agent = presets.PRESETS[presets.AGENT]
        kept = patch.dict(presets.PRESETS, {presets.AGENT: presets.Preset(
            agent.name, agent.sources, agent.prompt, (presets.PLAN,))})
        kept.start()
        self.addCleanup(kept.stop)
        self.db.settings.set(PLAN_FIRST, True)

    def test_a_child_started_while_planning_has_the_planner_s_model_and_one_after_the_run_s_own(self):
        self.db.settings.bind_role('planner', 'b52e', 'two')
        self.child('Task A.', answering(piece('A planned.'), done()))
        self.child('Task B.', answering(piece('B done.'), done()))
        task = self.go([piece(calls=[spawn('Task A.', name='a'), planning(*FIRST)]), done()],
                       [piece(calls=[wait('a', seconds=30)]), done()], [piece(ANSWER), done()],
                       tools=[*ON, plans.NAME])
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        self.assertEqual([request['model'] for request in self.asked['Task A.']], ['two'])
        self.assertEqual({request['model'] for request in self.calls}, {'two'})
        self.script += [answering(piece(calls=[spawn('Task B.', name='b')]), done()),
                        answering(piece(calls=[wait('b', seconds=30)]), done()), answering(piece('Done.'), done())]
        item, = self.closing(task['id'])['outcome']['interrupts']
        entry = ev.resume_entry(item['id'], payload={'optionId': plan_first.APPROVE})
        self.engine.send(test_engine.answer(task['id'], [entry], int(self.task(task['id'])['generation'])))
        ended = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(ended['status']['state'], rec.COMPLETED)
        self.assertEqual([request['model'] for request in self.asked['Task B.']], ['one'])
        self.assertWellFormed(task['id'])


class SmallerOrchestratorTests(SummaryCase):
    """What the run's own model reads first after the approval (WP-289): the history measured against its own context;
    one the planner's context held and its own does not is summarised before it is sent, by the run's own model, as a
    history too large for a later run's model is."""

    def setUp(self):
        super().setUp()
        agent = presets.PRESETS[presets.AGENT]
        kept = patch.dict(presets.PRESETS, {presets.AGENT: presets.Preset(
            agent.name, agent.sources, agent.prompt, (presets.PLAN,))})
        kept.start()
        self.addCleanup(kept.stop)
        self.db.settings.set(PLAN_FIRST, True)
        self.extra['big'] = {'capabilities': CAPABLE, 'context_length': MOST}

    def planning_run(self, *after):
        """A run on `small` that plans in three requests, the last answering long; then `after`, once approved: its
        task, and the requests from the approval on."""
        task = self.agent('small', [piece('Planning.', calls=[planning(*FIRST), call('kit_read', key='k1')]), done()],
                          reading(2), [piece(long(3)), done()], tools=[*TOOLS, plans.NAME])
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        start = len(self.calls)
        self.script += [answering(*chunks) for chunks in after]
        ended = self.respond(task['id'], plan_first.APPROVE)
        return ended, self.calls[start:]

    def test_a_history_the_planner_s_context_holds_and_the_run_s_own_does_not_is_summarised_by_the_run_s_own(self):
        # The probe: the run's own model plans, its context not known; each request's size as the run measured it.
        self.unknown()
        probe, _sent = self.planning_run([piece('Done.'), done()])
        sizes = [ours[loop.CONTEXT]['tokens'] for ours in self.ends(probe['id'])]
        self.assertEqual(len(sizes), 4)
        # The run's own model holds the three planning requests and not the first after the approval; the planner's
        # holds them all.
        self.kept(self.between(sizes, 3))
        self.db.settings.bind_role('planner', 'a41d', 'big')
        start = len(self.calls)
        ended, after = self.planning_run(summary(), [piece('Done.'), done()])
        self.assertEqual(ended['status']['state'], rec.COMPLETED)
        self.assertEqual([request['model'] for request in self.calls[start:start + 3]], ['big'] * 3)
        self.assertEqual([request['model'] for request in after], ['small', 'small'])
        self.assertEqual(after[0]['messages'][0]['content'], summaries.OUTLINE)  # the summary's request first
        made, = [event['value'] for event in self.stored_of(ended['id'], ev.CUSTOM) if event['name'] == ev.SUMMARY]
        self.assertEqual(made['reason'], summaries.FULL)
        self.assertLessEqual(self.ends(ended['id'])[-1][loop.CONTEXT]['tokens'] + OUT, self.between(sizes, 3))
        self.assertWellFormed(ended['id'])


class HeldTextTests(unittest.TestCase):
    """The approved text a note or a summary gives, held to what the model reads of one result (WP-285)."""

    def parts(self, context_tokens):
        stored = []
        events = []

        class Context:
            settings: dict = {}

            def history(self):
                return list(enumerate(events))

            def store_artifact(self, data, media, kind):
                stored.append(data)
                return {'name': f'text#{len(stored)}'}

        class Tools:
            def names(self):
                return [READ_RESULT]

            def is_off(self, _name):
                return False
        stretch = SimpleNamespace(caller=SimpleNamespace(context=context_tokens), tools=Tools())
        return Context(), stretch, stored, events

    def test_whole_where_it_fits_else_one_handle_for_the_same_text(self):
        context, stretch, stored, events = self.parts(200_000)
        self.assertEqual(loop.AgentKind._held_text(context, stretch, ANSWER), (ANSWER, None))
        context, stretch, stored, events = self.parts(2_048)
        long = 'x' * 100_000
        words, held = loop.AgentKind._held_text(context, stretch, long)
        self.assertEqual(len(stored), 1)
        self.assertTrue(words.startswith('It is too long to give here, and is kept as text#1. '))
        self.assertIn(f'{READ_RESULT} {{"result": {{"ref": "text#1"}}}}', words)
        self.assertEqual(held['words'], words)
        # A later note of the run, a summary's, names the same handle and stores nothing more.
        events.append({'type': ev.CUSTOM, 'name': ev.SUMMARY, 'value': {HELD: held}})
        self.assertEqual(loop.AgentKind._held_text(context, stretch, long), (words, held))
        self.assertEqual(len(stored), 1)
        # The summary's note keeps those words, never the text.
        kept = documents.kept({'version': 1, 'text': long}, words, None)
        note = summaries.note('Earlier.', document=kept)
        self.assertLess(len(note['content']), 1_000)


class NotesTests(unittest.TestCase):
    def test_the_answer_s_note_follows_the_reply_it_answers(self):
        self.assertEqual(json.loads(json.dumps(plan_first.RESPONSE_SCHEMA))['properties']['optionId']['enum'],
                         ['plan_approve', 'plan_revise', 'plan_stop'])
        self.assertEqual(loop.system_prompt('', [], [], planning='P').split('\n')[-1], 'P')

    def test_a_summary_of_before_is_sent_with_the_approved_text_it_kept_after_its_plan(self):
        plan = {'plan': [{'step': 'Count', 'status': 'pending'}]}
        said = summaries.note('Earlier.', plan=plan, plan_text=ANSWER)['content']
        self.assertTrue(said.endswith('\n\n' + plans.APPROVED + '\n' + ANSWER))
        self.assertNotIn(plans.APPROVED, summaries.note('Earlier.', plan=None, plan_text=ANSWER)['content'])
        kept = summaries.Summary('t', 1, {'text': 'x', 'plan': plan, 'planText': ANSWER})
        self.assertEqual(kept.plan_text, ANSWER)
        self.assertIsNone(summaries.Summary('t', 1, {'text': 'x', 'planText': ANSWER}).plan_text)


if __name__ == '__main__':
    unittest.main()
