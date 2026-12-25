"""The agent's questions with options (step 12, WP-290), without widgets: `ask_user`, a tool of an agent's loop's own.
A scripted model asks two questions; the run stops on one question that names the call, and the answers, one picked
and one written, are the call's result; with nobody to ask, with no answer in time, and with the question closed
without one, the model is told to take the option it recommended (the first where none) and to say so. The call is
never asked about and not counted toward Maximum tool calls; an engine started again while it waits answers it from
the log; with the tool off it is not offered and the requests are as before; a new session has it, a sub-agent and a
recipe's run never; an outside client can neither list nor call it; while planning it runs and the instructions
have its line. The model is scripted; nothing is sent."""
import json
import unittest
from unittest.mock import patch

import test_engine
from src.agent import ask_user as asks
from src.agent import plan_first, presets, subagents
from src.engine import events as ev
from src.engine import records as rec
from src.settings_policy import PLAN_FIRST
from src.tool_run import send_params as tool_params
from src.tools.executor import Executor
from src.tools.types import ASKED, Asking, ToolContext, ToolError, ToolResult
from test_agent_loop import AgentCase
from test_agent_plan import FIRST, planning
from test_agent_subagents import ON, SubagentCase, spawn
from test_chat_run import answering, call, done, piece

QUESTIONS = [{'question': 'Which database?', 'options': [
                 {'label': 'SQLite', 'description': 'One file, nothing to run.'},
                 {'label': 'Postgres', 'description': 'A server to keep running.'}], 'recommended': 'SQLite'},
             {'question': 'Where does it run?', 'options': [
                 {'label': 'Here', 'description': 'On this computer.'},
                 {'label': 'A server', 'description': 'Somewhere else.'},
                 {'label': 'Both', 'description': 'Both of them.'}]}]


def asking(questions=None):
    return call(asks.NAME, questions=QUESTIONS if questions is None else questions)


class AskCase(AgentCase):
    """The agent's run with the default holding the plan and the question, as the product's does."""

    def setUp(self):
        super().setUp()
        agent = presets.PRESETS[presets.AGENT]
        kept = patch.dict(presets.PRESETS, {presets.AGENT: presets.Preset(
            agent.name, agent.sources, agent.prompt, (presets.PLAN, presets.ASK))})
        kept.start()
        self.addCleanup(kept.stop)

    def respond(self, task_id, payload):
        item = self.asked(task_id)
        entry = ev.resume_entry(item['id'], ev.CANCELLED) if payload is None else \
            ev.resume_entry(item['id'], payload=payload)
        self.engine.send(test_engine.answer(task_id, [entry], int(self.task(task_id)['generation'])))
        return self.reach(task_id, *rec.TERMINAL, *rec.WAITING)

    def result_of(self, task_id):
        """The content and Tureen's metadata of the result of the run's call of `ask_user`."""
        starts = {event['toolCallId']: event['toolCallName'] for event in self.stored_of(task_id, ev.TOOL_CALL_START)}
        found, = [event for event in self.stored_of(task_id, ev.TOOL_CALL_RESULT)
                  if starts[event['toolCallId']] == asks.NAME]
        return found['content'], self.ours(found)

    def offered(self, request):
        return [tool['function']['name'] for tool in request.get('tools') or ()]

    def structured(self, content):
        head, _, rest = content.partition('\n')
        return head, json.loads(rest)


class AskTests(AskCase):
    def test_two_questions_stop_on_one_question_and_one_picked_one_written_are_the_call_s_result(self):
        task = self.run_agent([piece('Asking.', calls=[asking()]), done()])
        task_id = task['id']
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        self.assertIn(asks.NAME, self.offered(self.calls[0]))
        item = self.asked(task_id)
        start, = [event for event in self.stored_of(task_id, ev.TOOL_CALL_START)]
        self.assertEqual((item['reason'], item['toolCallId']), (ev.QUESTION, start['toolCallId']))
        ours = self.ours(item)
        self.assertEqual((ours['asker'], ours['question'], ours['tool']), ('executor', 'call', asks.NAME))
        kept = ours[asks.KEY]['questions']
        self.assertEqual([one['question'] for one in kept], ['Which database?', 'Where does it run?'])
        self.assertEqual(kept[0]['recommended'], 0)
        self.assertNotIn('recommended', kept[1])
        self.assertEqual(item['responseSchema'], asks.response_schema(kept))
        self.assertIn('expiresAt', item)
        # No result yet: the call waits.
        self.assertEqual(self.stored_of(task_id, ev.TOOL_CALL_RESULT), [])
        self.script.append(answering(piece('Using Postgres, on both.'), done()))
        ended = self.respond(task_id, {'answers': [{'label': 'Postgres'}, {'words': '  Both, please.  '}]})
        self.assertEqual(ended['status']['state'], rec.COMPLETED)
        content, meta = self.result_of(task_id)
        head, value = self.structured(content)
        self.assertEqual(head, asks.ANSWERED)
        self.assertEqual(value, {'answers': [{'question': 'Which database?', 'picked': 'Postgres'},
                                             {'question': 'Where does it run?', 'written': 'Both, please.'}]})
        self.assertEqual((meta['ending'], meta['facts']), ('ok', {ASKED: True}))
        self.assertEqual(self.calls[-1]['messages'][-1], {'role': 'tool', 'content': content, 'tool_name': asks.NAME})
        # Never counted toward Maximum tool calls.
        self.assertEqual(Executor._fold(self.db.runs.read_events(task_id)).made, 0)
        self.assertWellFormed(task_id)

    def test_an_answer_that_does_not_fit_its_question_is_refused_and_the_question_still_waits(self):
        task = self.run_agent([piece(calls=[asking()]), done()])
        item = self.asked(task['id'])
        for payload in ({'answers': [{'label': 'Oracle'}, {'label': 'Here'}]}, {'answers': [{'label': 'SQLite'}]},
                        {'answers': [{'label': 'SQLite'}, {'words': ''}]}):
            with self.subTest(payload=payload):
                entry = ev.resume_entry(item['id'], payload=payload)
                with self.assertRaises(Exception):
                    self.engine.send(test_engine.answer(task['id'], [entry], int(self.task(task['id'])['generation'])))
                self.assertEqual(self.task(task['id'])['status']['state'], rec.INPUT_REQUIRED)
        self.engine.cancel_task({'id': task['id']})
        self.reach(task['id'], *rec.TERMINAL)

    def test_closed_without_an_answer_the_model_takes_the_recommended_or_the_first_and_says_so(self):
        task = self.run_agent([piece(calls=[asking()]), done()])
        self.script.append(answering(piece('Took SQLite, here.'), done()))
        ended = self.respond(task['id'], None)
        self.assertEqual(ended['status']['state'], rec.COMPLETED)
        content, meta = self.result_of(task['id'])
        head, value = self.structured(content)
        self.assertEqual(head, f'{asks.UNANSWERED_WORDS} {asks.TAKE}')
        self.assertEqual(value, {'answers': [{'question': 'Which database?', 'take': 'SQLite'},
                                             {'question': 'Where does it run?', 'take': 'Here'}]})
        self.assertEqual(meta['ending'], 'ok')

    def test_not_answered_within_the_wait_the_model_is_told_so(self):
        self.db.settings.set('approval.wait_seconds', 1)
        task = self.run_agent([piece(calls=[asking()]), done()])
        self.script.append(answering(piece('Took SQLite.'), done()))
        ended = self.reach(task['id'], *rec.TERMINAL)  # the engine's expiry
        self.assertEqual(ended['status']['state'], rec.COMPLETED)
        content, _meta = self.result_of(task['id'])
        self.assertTrue(content.startswith(f'{asks.LATE_WORDS} {asks.TAKE}\n'))

    def test_with_nobody_to_ask_nothing_is_asked_and_the_model_is_told_to_take_the_recommended(self):
        # A command's run with no terminal and no window.
        task = self.run_agent([piece(calls=[asking()]), done()], [piece('Took SQLite, here.'), done()],
                              profile='cli')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertFalse([event for _s, event in self.stored(task['id']) if event['type'] == ev.RUN_FINISHED
                          and (event.get('outcome') or {}).get('type') == 'interrupt'])
        content, _meta = self.result_of(task['id'])
        head, value = self.structured(content)
        self.assertEqual(head, f'{asks.NOBODY_WORDS} {asks.TAKE}')
        self.assertEqual([one['take'] for one in value['answers']], ['SQLite', 'Here'])

    def test_an_engine_started_again_while_it_waits_answers_the_call_from_the_log(self):
        task = self.run_agent([piece('Asking.', calls=[asking()]), done()])
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        self.restart()
        self.script.append(answering(piece('Fine.'), done()))
        ended = self.respond(task['id'], {'answers': [{'label': 'SQLite'}, {'label': 'A server'}]})
        self.assertEqual(ended['status']['state'], rec.COMPLETED)
        content, _meta = self.result_of(task['id'])
        self.assertEqual(self.structured(content)[1]['answers'][1], {'question': 'Where does it run?',
                                                                      'picked': 'A server'})
        self.assertWellFormed(task['id'])

    def test_never_asked_about_and_not_counted_with_a_limit_of_one_call(self):
        for risk in ('read', 'write', 'execute', 'network', 'paid'):
            self.db.settings.set(f'approval.{risk}', 'always')
        self.db.settings.set('limits.max_tool_calls', 0)
        task = self.run_agent([piece(calls=[asking()]), done()])
        item = self.asked(task['id'])
        self.assertEqual((item['reason'], self.ours(item)['question']), (ev.QUESTION, 'call'))
        self.script.append(answering(piece('Fine.'), done()))
        ended = self.respond(task['id'], {'answers': [{'label': 'SQLite'}, {'label': 'Here'}]})
        self.assertEqual(ended['status']['state'], rec.COMPLETED)
        _content, meta = self.result_of(task['id'])
        self.assertEqual((meta['ending'], meta['allowedBy']), ('ok', 'own'))
        self.assertEqual(Executor._fold(self.db.runs.read_events(task['id'])).made, 0)

    def test_a_call_that_does_not_fit_is_its_error_in_words_and_nothing_is_asked(self):
        five = [QUESTIONS[0]] * 5
        one = [{'question': 'Which?', 'options': [{'label': 'A', 'description': 'a'}]}]
        task = self.run_agent([piece(calls=[asking(five)]), done()], [piece(calls=[asking(one)]), done()],
                              [piece('Gave up.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        starts = {event['toolCallId'] for event in self.stored_of(task['id'], ev.TOOL_CALL_START)}
        said = [event['content'] for event in self.stored_of(task['id'], ev.TOOL_CALL_RESULT)
                if event['toolCallId'] in starts]
        self.assertEqual(said, ['There are 5 questions; ask at most 4.',
                                'Question 1 has 1 option; give it 2 to 4.'])

    def test_switched_off_it_is_not_offered_and_the_requests_are_as_before(self):
        self.run_agent([piece('Fine.'), done()], tools=['kit_read', presets.PLAN])
        without = self.calls[-1]
        self.assertNotIn(asks.NAME, self.offered(without))
        self.run_agent([piece('Fine.'), done()], tools=['kit_read', presets.PLAN, presets.ASK])
        offered = self.offered(self.calls[-1])
        self.assertIn(asks.NAME, offered)
        # The one difference: the tool itself.
        self.assertEqual([tool for tool in self.calls[-1]['tools'] if tool['function']['name'] != asks.NAME],
                         without['tools'])
        self.assertEqual(self.calls[-1]['messages'][0], without['messages'][0])

    def test_a_tool_run_of_it_ends_in_the_placeholder_s_words(self):
        task = self.engine.send(tool_params(asks.NAME, {'questions': QUESTIONS}))
        self.reach(task['id'], *rec.TERMINAL)
        self.assertIn(asks.placeholder(), json.dumps(self.stored(task['id'])))


class PlanningTests(AskCase):
    def setUp(self):
        super().setUp()
        self.db.settings.set(PLAN_FIRST, True)

    def system(self, request):
        return request['messages'][0]['content']

    def test_while_planning_it_runs_and_the_instructions_have_its_line(self):
        task = self.run_agent([piece(calls=[planning(*FIRST), asking()]), done()])
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        self.assertEqual(self.ours(self.asked(task['id']))['question'], 'call')
        self.assertIn(f'\n\n{plan_first.DOCUMENT_INSTRUCTIONS}\n{plan_first.ASKING}', self.system(self.calls[0]))
        self.engine.cancel_task({'id': task['id']})
        self.reach(task['id'], *rec.TERMINAL)

    def test_a_planning_run_without_it_has_the_instructions_as_they_were(self):
        task = self.run_agent([piece('Nothing to plan.'), done()], tools=['kit_read', presets.PLAN])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertIn(f'\n\n{plan_first.DOCUMENT_INSTRUCTIONS}', self.system(self.calls[0]))
        self.assertNotIn(plan_first.ASKING, self.system(self.calls[0]))


class SubagentTests(SubagentCase):
    def test_a_sub_agent_never_has_it_and_cannot_be_given_it(self):
        task = self.go([piece(calls=[spawn('Look around.', name='child', tools=[asks.NAME])]), done()],
                       [piece(calls=[spawn('Look around.', name='child')]), done()],
                       [piece('Done.'), done()], tools=[*ON, presets.ASK])
        self.child('Look around.', answering(piece('Looked.'), done()))
        self.reach(task['id'], *rec.TERMINAL)
        results = self.results_of(task['id'], subagents.SPAWN)
        self.assertTrue(str(results[0]).startswith(f'{asks.NAME} is not among your tools'))
        self.assertIn(asks.NAME, [tool['function']['name'] for tool in self.calls[0]['tools']])
        for request in self.asked.get('Look around.', []):
            self.assertNotIn(asks.NAME, [tool['function']['name'] for tool in request.get('tools') or ()])


class DefaultTests(AgentCase):
    def test_a_new_session_has_it_and_a_recipe_s_run_never(self):
        registry = self.context.tools
        self.assertEqual(presets.OWN_TOOLS[:2], (presets.PLAN, presets.ASK))
        real = presets.Preset(presets.AGENT, ('tureen',), '', presets.OWN_TOOLS)
        self.assertIn(asks.NAME, presets.default_tools(real, registry, agents=True))
        self.assertNotIn(asks.NAME, presets.default_tools(real, registry, agents=False))
        self.assertNotIn(asks.NAME, presets.listed(registry))
        # Conductor's default, read where old data names it, keeps the plan alone.
        self.assertEqual(presets.PRESETS[presets.CONDUCTOR].own, (presets.PLAN,))


class CheckedTests(unittest.TestCase):
    def test_the_bounds_are_said_in_words(self):
        option = {'label': 'A', 'description': 'a'}
        cases = [({'questions': []}, 'questions is a list of one to 4 questions.'),
                 ({'questions': [{'question': ' ', 'options': [option, {**option, 'label': 'B'}]}]},
                  'Question 1 has no text.'),
                 ({'questions': [{'question': 'x' * 301, 'options': [option, {**option, 'label': 'B'}]}]},
                  'Question 1 is 301 characters long; it may have at most 300.'),
                 ({'questions': [{'question': 'Q?', 'options': [option] * 5}]},
                  'Question 1 has 5 options; give it 2 to 4.'),
                 ({'questions': [{'question': 'Q?', 'options': [option, option]}]},
                  "Question 1 has two options labelled 'A'; give each its own label."),
                 ({'questions': [{'question': 'Q?', 'options': [option, {'label': 'x' * 61, 'description': 'b'}]}]},
                  'The label of option 2 of question 1 is 61 characters long; it may have at most 60.'),
                 ({'questions': [{'question': 'Q?', 'options': [option, {'label': 'B', 'description': ''}]}]},
                  'The description of option 2 of question 1 has no text.'),
                 ({'questions': [{'question': 'Q?', 'options': [option, {**option, 'label': 'B'}],
                                  'recommended': 'C'}]},
                  "Question 1 recommends 'C', which is not the label of one of its options.")]
        for args, words in cases:
            with self.subTest(words=words):
                with self.assertRaises(ToolError) as raised:
                    asks.checked(args)
                self.assertEqual(str(raised.exception), words)

    def test_the_live_tool_asks_then_reads_the_answer_and_the_placeholder_refuses(self):
        tool = asks.AskUser(object())
        first = tool.run({'questions': QUESTIONS}, ToolContext(), None)
        self.assertIsInstance(first, Asking)
        self.assertEqual(first.message, 'The agent asks 2 questions.')
        item = {'id': 'i', 'reason': ev.QUESTION}
        entry = ev.resume_entry('i', payload={'answers': [{'label': 'Postgres'}, {'words': 'Both.'}]})
        done_ = tool.run({'questions': QUESTIONS}, ToolContext(reply={'asked': item, 'entry': entry}), None)
        self.assertIsInstance(done_, ToolResult)
        self.assertEqual(done_.summary, asks.ANSWERED)
        nobody = tool.run({'questions': QUESTIONS}, ToolContext(reply={'asked': None, 'entry': None}), None)
        self.assertEqual(nobody.summary, f'{asks.NOBODY_WORDS} {asks.TAKE}')
        placeholder = asks.AskUser().run({'questions': QUESTIONS}, ToolContext(), None)
        self.assertEqual(placeholder.error, asks.placeholder())
        self.assertTrue(asks.AskUser.unasked and asks.AskUser.read_only)
        self.assertEqual(asks.DESCRIPTION, (
            'Ask the person one to four questions when a choice is theirs to make and reading cannot answer it. Give '
            'each two to four options, each a few words and a line on what follows from it, and mark the one you '
            'recommend. The person picks one or writes an answer of their own. If nobody answers, take the option '
            'you recommended and say in your answer that you did.'))

    def test_a_sub_agent_s_tools_leave_it_out(self):
        hub = subagents.Agents.__new__(subagents.Agents)
        hub.offered(['kit_read', presets.PLAN, presets.ASK, *subagents.NAMES])
        self.assertEqual(hub.parent_tools, ['kit_read', presets.PLAN])


if __name__ == '__main__':
    unittest.main()
