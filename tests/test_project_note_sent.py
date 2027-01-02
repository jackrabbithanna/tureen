"""The note of a project's plan as it is sent (step 25, WP-467: `agent.loop.AgentKind._give_note`, `events.PROJECT_NOTE`, `chat_run.context_of`): where it stands in each request of the
run it was made for, over a wait, a restart and a second message, also where the run waited or was paused before its first request (what becomes of it in later runs and after a summary is
`test_project_note_later`'s); the room it is made for, by each figure; what is trimmed and summarised for it; a run with no room; what it gives counts as seen; the version it names is kept; Is Sent goes with the run; the one
sentence of a run that is told of no plans; who is given none; and what a program an agent started reads of it.
Scripted models only. No host and no display."""
import json
import sqlite3
import unittest
import uuid
from dataclasses import replace
from unittest.mock import Mock, patch

import test_engine
from src import database
from src.agent import context as contexts
from src.agent import loop, plan_first
from src.agent import plan as plans
from src.agent.request import send_params
from src.chat_run import send_params as chat_params
from src.engine import events as ev
from src.engine import plan_work
from src.engine import records as rec
from src.settings_policy import PLAN_FIRST
from src.providers import LOCAL_SERVER, OllamaProvider
from src.settings_registry import AUTOCOMPACT, MAX_OUTPUT, NEAR_FULL
from src.tools import host_search
from src.tools import project_plan_changes as changing
from src.tools.types import PLAN_GIVEN, PROJECT_PLANS, READ_RESULT
from engine_kind import WAIT, until
from test_agent_cost import CAPABLE, MOST
from test_agent_subagents import spawn, wait
from test_agent_summary import SummaryCase, reading, summary
from test_chat_run import ChatCase, answering, call, done, piece
from test_mcp_door import DoorCase
from test_project_plan_changes import END, ONCE, TEXT, see, tasks, write
from test_project_plan_seen import SeenCase
from test_project_plan_store import PlanCase
from test_project_plans_tool import Plans
from test_recipe_agent import Case as RecipeAgentCase, for_agent
from test_tool_run import in_process
from test_trimming import Big, keys

BEGINS = 'This run is given a plan of this project: '
ON = (PROJECT_PLANS, 'kit_read', 'kit_write')
FIRST = [{'step': 'Look', 'status': 'pending'}]
# A plan's name full of marks.
NAME = 'Heron "one" <b>two</b> & ----- end of the text of plan 1 -----'


def words(size, name='word'):
    line = f'Some {name} of a plan that says what is to be done here.\n'
    return line * max(1, size // len(line))


class NoteCase(SummaryCase, SeenCase):
    def setUp(self):
        super().setUp()
        self.db.settings.clear(MAX_OUTPUT)
        self.kept(131072)
        self.fresh()

    def on(self, purpose='plan', task=None, sent=None):
        """A session of the project's that works on its plan."""
        context = str(uuid.uuid4())
        self.db.runs.create_session(context, 'agent', 'A')
        self.works(context, purpose, task, sent)
        return context

    def works(self, context, purpose='plan', task=None, sent=None, plan=None):
        self.engine.update_session({'contextId': context, 'projectId': self.project, 'planId': plan or self.one,
                                    **({'planSent': sent} if sent else {}), **({'planWork': {'for': purpose, 'task': task}} if task else {})})

    def run_on(self, context, *replies, prompt='Do it.', tools=ON, model='small', parts=(), **fields):
        self.script += [each if callable(each) else answering(*each) for each in replies]
        self.calls.clear()
        params = send_params(prompt, rec.target('a41d', model), tools=list(tools), context_id=context, **fields)
        params['message']['parts'] += parts
        task = self.sent(params)
        return self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)

    def notes(self, task):
        """The values of the run's events, in their order: one more after each summary."""
        return [event['value'] for event in self.stored_of(task['id'], ev.CUSTOM) if event['name'] == ev.PROJECT_NOTE]

    def noted(self, task):
        """The value of the run's one event; None for none."""
        found = self.notes(task)
        self.assertLessEqual(len(found), 1)
        return found[0] if found else None

    def is_done(self, task):
        self.assertEqual(task['status']['state'], rec.COMPLETED, task['status'])
        return task

    def users(self, index=0):
        return [message['content'] for message in self.calls[index]['messages'] if message['role'] == 'user']

    def assertSent(self, task, calls=None, prompt='Do it.', value=None, earlier=0):
        """Every request of the run has the note's words after its first message, and once, beside so many `earlier` notes; the value."""
        value = value or self.noted(task)
        for asked in self.calls if calls is None else calls:
            said = [message['content'] for message in asked['messages'] if message['role'] == 'user']
            first = next(each for each in said if each.startswith(prompt))
            self.assertEqual(first, f'{prompt}\n\n{value["content"]}')
            self.assertEqual(sum(each.count(BEGINS) for each in said), 1 + earlier)
        return value


class StandsTests(NoteCase):
    def test_it_follows_the_first_message_in_every_request_for_each_of_the_three(self):
        self.change(self.one, 2, status='done', result='Did it.')
        for purpose, number in (('plan', None), ('task', 1), ('review', 2)):
            with self.subTest(purpose=purpose):
                task = self.is_done(self.run_on(self.on(purpose, number), reading(1), reading(2), END))
                self.assertEqual(len(self.calls), 3)
                value = self.assertSent(task)
                self.assertEqual((value['planId'], value['projectId'], value['number'], value['version'], value['purpose'], value['task'], value['short']),
                                 (self.one, self.project, 1, 1, purpose, number, False))
                self.assertNotIn('text', value)
                self.assertNotIn(loop.HELD, value)
                self.change(self.one, 1, status='pending')

    def test_it_follows_the_session_s_own_plan(self):
        context = self.on()
        self.is_done(self.run_on(context, [piece(calls=[call(plans.NAME, plan=FIRST)]), done()], END, tools=(*ON, plans.NAME)))
        task = self.is_done(self.run_on(context, END, tools=(*ON, plans.NAME)))
        said = self.users()[-1]
        self.assertLess(0, said.index(plans.GIVEN))
        self.assertTrue(said.endswith('\n\n' + self.noted(task)['content']))
        own = next(event['value'] for event in self.stored_of(task['id'], ev.CUSTOM) if event['name'] == ev.PLAN_GIVEN)
        self.assertEqual(said, f'Do it.\n\n{own["content"]}\n\n{self.noted(task)["content"]}')
        room = self.noted(task)['room']
        self.assertEqual((room['both'], room['ownPlan'] > 0), (room['context'] * 3 // 16 - room['ownPlan'], True))

    def test_it_stands_over_a_wait_a_restart_and_a_second_message(self):
        for restarts in (False, True):
            with self.subTest(restarts=restarts):
                self.fresh()
                self.db.settings.set('approval.write', 'always')
                task = self.run_on(self.on(), see(), [piece(calls=[call('kit_write', key='k', lines=['x'])]), done()])
                self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
                before = self.noted(task)
                self.put_text(self.one, TEXT + '\nMore.\n')  # the plan goes on without it
                if restarts:
                    self.restart()

                def more(_kwargs, task=task):
                    self.steer(task['id'], 'And this.')
                    return iter(reading(1))
                self.script += [more, answering(*END)]
                task = self.is_done(self.respond(task['id'], ONCE))
                self.assertEqual(self.noted(task), before)
                self.assertIn('And this.', self.users(-1))
                self.assertSent(task)

    def asks_first(self):
        """A run that waits before its first request: for the word on the host's own search."""
        self.db.settings.set('approval.host_search', 'always')
        with patch.object(OllamaProvider, 'capabilities', replace(LOCAL_SERVER, web_search=True)):
            task = self.run_on(self.on(), tools=(*ON, host_search.NAME))
        self.assertEqual((task['status']['state'], self.calls, self.noted(task)), (rec.AUTH_REQUIRED, [], None))
        return task

    def test_a_run_that_waited_and_was_paused_before_its_first_request_is_given_it_then(self):
        """The answer to what it waited for opened the step of its first turn; a pause ended that stretch before a note was made."""
        due = loop.AgentKind._note_due

        def paused(kind, context):
            self.engine.pause({'taskId': context.task_id})
            return due(kind, context)
        for restarts in (False, True):
            with self.subTest(restarts=restarts), patch.object(OllamaProvider, 'capabilities', replace(LOCAL_SERVER, web_search=True)):
                self.fresh()
                task = self.asks_first()
                with patch.object(loop.AgentKind, '_note_due', paused):
                    task = self.respond(task['id'], 'allow_run')
                self.assertEqual((task['status']['state'], self.calls, self.noted(task)), (rec.INPUT_REQUIRED, [], None))
                self.assertEqual(self.step_names(task['id']), ['turn 1'])
                if restarts:
                    self.restart()
                item, = self.closing(task['id'])['outcome']['interrupts']
                self.assertEqual(item['reason'], ev.PAUSED)
                self.script += [answering(*reading(1)), answering(*END)]
                self.engine.send(test_engine.answer(task['id'], [ev.resume_entry(item['id'])], int(task['generation'])))
                task = self.is_done(self.reach(task['id'], *rec.TERMINAL))
                self.assertEqual(len(self.calls), 2)
                self.assertSent(task)

    def test_a_run_that_is_stopped_before_its_first_request_has_none(self):
        task = self.asks_first()
        self.engine.cancel_task({'id': task['id']})
        task = self.reach(task['id'], *rec.TERMINAL)
        self.assertEqual((task['status']['state'], self.calls, self.noted(task)), (rec.CANCELED, [], None))

    def test_a_summary_in_the_middle_takes_it_a_whole_one_is_made_anew_and_the_writer_is_given_none(self):
        self.db.settings.set(MAX_OUTPUT, 100)
        probe = self.is_done(self.run_on(self.on(), reading(1, size=4000), reading(2, size=4000), reading(3, size=4000), END))
        self.kept(self.between([ours[loop.CONTEXT]['tokens'] for ours in self.ends(probe['id'])], 3))
        task = self.is_done(self.run_on(self.on(), reading(1, size=4000), reading(2, size=4000), reading(3, size=4000), summary(), END))
        self.assertEqual(len(self.summaries(task['id'])), 1)
        at, = [index for index, asked in enumerate(self.calls) if not asked.get('tools')]
        self.assertNotIn(BEGINS, json.dumps(self.calls[at]['messages']))
        first, second = self.notes(task)
        self.assertSent(task, self.calls[:at], value=first)
        self.assertSent(task, self.calls[at + 1:], value=second)
        self.assertEqual((first['whole'], second['whole'], first['version'], second['version']), (True, True, 1, 1))

    def test_a_later_run_is_given_its_own_beside_the_first_s(self):
        context = self.on()
        first = self.noted(self.is_done(self.run_on(context, END)))
        self.put_text(self.one, TEXT.replace('Tables.', 'Views.'))
        task = self.is_done(self.run_on(context, END, prompt='Go on.'))
        second = self.assertSent(task, prompt='Go on.', earlier=1)
        self.assertEqual((first['version'], second['version']), (1, 2))
        self.assertIn(f'Do it.\n\n{first["content"]}', self.users())
        self.assertNotIn('Tables.', second['content'])

    def test_it_is_in_no_estimate_of_a_next_turn(self):
        context = self.on()
        self.is_done(self.run_on(context, END))
        self.assertNotIn(BEGINS, json.dumps(self.engine.session_context({'contextId': context})))


class RoomTests(NoteCase):
    def assertSums(self, room):
        """The four figures are the sums of their parts."""
        self.assertEqual(room['used'], sum(room[key] for key in ('instructions', 'tools', 'conversation', 'notes', 'message', 'ownPlan')))
        limit = room['context']
        self.assertEqual(room['own'], room['result'])
        self.assertEqual(room['both'], max(0, limit * 3 // 16 - room['ownPlan']))
        self.assertEqual(room['left'], limit * room['mark'] // 100 - room['output'] - room['used'] - room['result'])
        self.assertEqual(room['short'], limit - room['output'] - room['used'] - 256)

    def note_of(self, context=None, *replies, **fields):
        value = self.noted(self.is_done(self.run_on(context or self.on(), *(replies or (END,)), **fields)))
        self.assertSums(value['room'])
        return value

    def test_each_of_the_figures_as_the_one_that_holds(self):
        self.put_text(self.one, '# Big\n\n' + ''.join(f'## Part {n}\n\n{words(3000, n)}\n' for n in range(12)))
        self.db.settings.set(AUTOCOMPACT, False)
        self.kept(16384)
        value = self.note_of()
        self.assertEqual(min(('own', 'both', 'left'), key=lambda each: value['room'][each]), 'own')
        self.assertLessEqual(value['tokens'], value['room']['own'])
        # A long message, which the conversation's figure does not have.
        value = self.note_of(prompt='Do it. ' + words(26000))
        room = value['room']
        self.assertGreater(room['message'], 6000)
        self.assertLess(room['conversation'], 50)
        self.assertEqual(min(('own', 'both', 'left'), key=lambda each: room[each]), 'left')
        # A large attachment.
        room = self.note_of(parts=[rec.raw_part(words(26000).encode(), 'text/plain', 'draft.txt')])['room']
        self.assertGreater(room['message'], 6000)
        self.assertLess(room['left'], room['own'])
        # A long conversation.
        context = self.on()
        self.is_done(self.run_on(context, reading(1, size=13000), reading(2, size=13000), END))
        room = self.note_of(context)['room']
        self.assertGreater(room['conversation'], 6000)
        self.assertLess(room['message'], 100)
        self.assertLess(room['left'], room['own'])
        # Many tools.
        few = self.note_of()['room']
        many = self.note_of(tools=(*ON, 'kit_network', 'spawn_agent', 'wait_agent', plans.NAME, 'ask_user'))['room']
        self.assertGreater(many['tools'], few['tools'] + 500)
        self.assertEqual(many['left'] - few['left'], few['tools'] - many['tools'] + few['instructions'] - many['instructions'])

    def test_the_share_of_both_plans_as_the_one_that_holds(self):
        self.fresh(f'# Big\n\n## Part\n\n{words(30000)}', ())
        self.db.project_tasks.change(self.one, [{'text': 'Do the part.', 'section': {'version': 1, 'name': 'part'}}])
        self.kept(32768)
        context, steps = self.on('task', 1), [{'step': words(450, number).strip(), 'status': 'pending'} for number in range(26)]
        self.is_done(self.run_on(context, [piece(calls=[call(plans.NAME, plan=steps)]), done()], END, tools=('kit_read', plans.NAME)))
        value = self.note_of(context, tools=(*ON, plans.NAME))
        room = value['room']
        self.assertEqual(min(('own', 'both', 'left'), key=lambda each: room[each]), 'both')
        self.assertLess(room['both'], room['own'] - 200)
        self.assertEqual((value['short'], value['tokens'] <= room['both']), (False, True))
        self.assertGreater(value['tokens'], room['both'] - 300)

    def test_the_parts_sum_where_the_host_counted_less_than_the_estimate(self):
        system, tools, own, message = 400, 300, 200, 90
        kind, context, stretch = Mock(), Mock(settings={}), Mock()
        kind._note_window.return_value = (contexts.Window(32768, None, contexts.HOST), 1000, loop.STRETCH)
        stretch.wire.tools, context.history.return_value = ['tool'], []
        counts = {'system': system, 'user': message + own}

        def estimate(messages, tools_sent=None, _pages=None):
            return sum(counts[each['role']] for each in messages) + (tools if tools_sent else 0)
        for used in (2000, 950, 800, 650, 390):
            request = Mock(size=contexts.Fullness(used, 32768, 1000, 1000), messages=[{'role': 'user', 'content': 'x'}], found=None)
            with self.subTest(used=used), patch.object(loop, 'page_figure', lambda *_args: 0), patch.object(loop.contexts, 'estimate', estimate), \
                    patch.object(loop.plans, 'given_in', lambda _history: (1, {'content': 'x' * (4 * own - 4)})):
                room, figures, _measure = loop.AgentKind._note_room(kind, context, stretch, None, request)
                self.assertSums(figures)
                self.assertEqual(figures['instructions'], min(used, system * max(1, used // 1000)))
                self.assertFalse([key for key in ('instructions', 'tools', 'ownPlan', 'message', 'conversation') if figures[key] < 0])
                self.assertEqual(room.left, 32768 * figures['mark'] // 100 - 1000 - used - figures['result'])

    def test_it_is_in_short_and_not_at_all_each_at_its_edge(self):
        """By the cap of the reply, which every figure of the room but the shares has alike."""
        self.db.settings.set(AUTOCOMPACT, False)
        self.kept(8192)
        room = self.note_of()['room']
        used = room['used']
        least = self.least(used)
        found = []
        for left in (least, least - 1):
            self.db.settings.set(MAX_OUTPUT, 8192 - used - 256 - left)
            task = self.run_on(self.on(), END)
            found.append((self.noted(task) or {}).get('short'))
            if found[-1]:
                self.assertSums(self.noted(task)['room'])
                self.assertEqual(self.noted(task)['room']['short'], least)
            self.script.clear()
        self.assertEqual(found, [True, None])

    def least(self, used):
        """What the least of a note needs, from a run's end that says so."""
        self.db.settings.set(MAX_OUTPUT, 8192 - used - 256)
        task = self.run_on(self.on(), END)
        self.assertIsNone(self.noted(task))
        self.script.clear()
        return int(self.end_note(task).split('at least ')[1].split('.')[0])

    def end_note(self, task):
        return self.ours(self.closing(task['id']))['note']

    def test_with_no_room_no_request_is_made_and_the_end_says_what_takes_it(self):
        self.kept(8192)
        room = self.note_of()['room']
        self.db.settings.set(MAX_OUTPUT, 8192 - room['used'] - 300)
        task = self.is_done(self.run_on(self.on('task', 1), END))
        self.assertEqual((self.calls, self.noted(task)), ([], None))
        said = self.end_note(task)
        lines = said.split('\n')
        self.assertEqual(lines[0], 'The run’s first request was not sent: the model’s context has no room for what the agent has to be told of the project’s plan.')
        self.assertRegex(lines[1], f'^Context: 8192 tokens. Instructions: about {room["instructions"]}. Tools: about {room["tools"]}. Earlier conversation: about 0. '
                                   f'Your message with what is attached: about {room["message"]}. Kept for the reply: {8192 - room["used"] - 300}. Kept for a tool’s result: 256. '
                                   r'Needed for the project’s plan: at least \d+\.$')
        self.assertEqual(lines[2], 'What would help: fewer tools, the agent Small Model, or a model with a larger context.')
        self.assertEqual(self.ours(self.closing(task['id']))['contextFull']['limit'], 8192)
        held = self.of(1)
        self.assertEqual((held['status'], held['holder']), ('in_progress', None))
        self.script.clear()

    def long_one(self):
        """A session with a long conversation, and what a request of it holds without its notes."""
        self.db.settings.set(MAX_OUTPUT, 200)
        context = self.on()
        self.is_done(self.run_on(context, reading(1, size=9000), reading(2, size=9000), END))
        self.calls.clear()
        self.is_done(self.run_on(context, END))
        room = self.noted_last['room']
        return context, room['used'] - room['notes']

    def run_on(self, *args, **fields):
        task = super().run_on(*args, **fields)
        self.noted_last = self.noted(task)
        return task

    def test_a_long_conversation_is_made_shorter_first_and_the_note_is_then_longer(self):
        context, used = self.long_one()
        self.kept((used + 200) * 100 // 88)
        value = self.noted(self.is_done(self.run_on(context, END)))  # Autocompact off: as it is
        self.assertTrue(value['short'])
        self.assertSums(value['room'])
        self.assertEqual(len(self.calls), 1)
        self.db.settings.set(AUTOCOMPACT, True)
        task = self.is_done(self.run_on(context, summary(), END))
        self.assertEqual(len(self.summaries(task['id'])), 1)
        self.assertNotIn(BEGINS, json.dumps(self.calls[0]['messages']))
        value = self.assertSent(task, self.calls[1:])
        self.assertFalse(value['short'])
        self.assertLess(value['room']['conversation'], used // 2)
        self.assertSums(value['room'])

    def test_with_no_room_the_conversation_is_summarised_with_autocompact_off_too(self):
        self.db.settings.set(NEAR_FULL, 95)  # so that the request without the note is under the mark
        for automatic in (False, True):
            with self.subTest(automatic=automatic):
                self.db.settings.set(AUTOCOMPACT, False)
                self.kept(131072)
                context, used = self.long_one()
                self.kept(used + 200 + 256 + 150)
                self.db.settings.set(AUTOCOMPACT, automatic)
                task = self.is_done(self.run_on(context, summary(), END))
                made, = self.summaries(task['id'])
                self.assertAlmostEqual(made['tokens']['before'], used, delta=60)  # with one message and one answer more
                self.assertEqual(len(self.calls), 2)
                value = self.assertSent(task, self.calls[1:])
                self.assertSums(value['room'])
                self.assertLess(value['room']['conversation'], used // 2)

    def test_with_no_conversation_a_note_in_short_has_nothing_shortened_for_it(self):
        self.db.settings.set(AUTOCOMPACT, True)
        self.kept(8192)
        room = self.note_of()['room']
        self.db.settings.set(MAX_OUTPUT, 8192 * room['mark'] // 100 - room['used'] - 100)  # below the mark without the note, past it with one
        task = self.is_done(self.run_on(self.on(), reading(1, size=60), reading(2, size=60), END))
        self.assertTrue(self.noted(task)['short'])
        self.assertEqual((len(self.calls), self.summaries(task['id'])), (3, []))
        fixed, = [event['value'] for event in self.stored_of(task['id'], ev.CUSTOM) if event['name'] == ev.COMPACT]  # said once, and no compact is tried at each request
        self.assertEqual(fixed['state'], ev.COMPACT_FIXED)
        self.assertIn('what the agent is told of the project’s plan', fixed['text'])

    def test_an_assumed_context_refuses_no_run(self):
        self.extra['small'] = {'capabilities': CAPABLE}
        window = contexts.Window(4096, None, contexts.ASSUMED)
        self.db.settings.set(MAX_OUTPUT, 3000)
        with patch.object(loop, 'window_of', lambda *_args: window):
            value = self.noted(self.is_done(self.run_on(self.on(), END)))
        self.assertTrue(value['short'])
        self.assertEqual((value['room']['source'], value['room']['short'] < value['tokens']), (contexts.ASSUMED, True))
        self.assertEqual(len(self.calls), 1)

    def test_a_context_not_known_is_one_an_earlier_run_learned_or_none(self):
        self.unknown()
        value = self.noted(self.is_done(self.run_on(self.on(), END)))
        self.assertEqual((value['short'], value['room']['context'], 'own' in value['room']), (True, None, False))
        self.running.side_effect = None
        self.running.return_value = [{'name': 'small', 'context_length': 32768}]
        self.is_done(self.run_on(self.on(), reading(1), END))  # its second request is measured against what is loaded
        value = self.note_of()
        self.assertEqual((value['short'], value['room']['context'], value['room']['of']), (False, 32768, loop.EARLIER))
        self.assertIsNone(self.db.runs.learned_context('a41d', 'big'))
        self.assertIsNone(self.db.runs.learned_context('b52e', 'small'))

    def test_the_smaller_context_of_a_planner_s_model_and_the_one_that_goes_on(self):
        self.extra['plans'] = {'capabilities': CAPABLE, 'context_length': MOST, 'parameters': 'num_ctx                        65536'}
        self.db.settings.bind_role('planner', 'a41d', 'plans')
        self.db.settings.set(PLAN_FIRST, True)
        for length, limit, whose in ((32768, 32768, loop.OTHER), (131072, 65536, loop.STRETCH)):
            with self.subTest(length=length):
                self.kept(length)
                task = self.run_on(self.on(), [piece(calls=[call(plans.NAME, plan=FIRST)]), done()], [piece('The plan.'), done()], tools=(*ON, plans.NAME))
                self.assertEqual((task['status']['state'], self.calls[0]['model']), (rec.INPUT_REQUIRED, 'plans'))
                value = self.noted(task)
                self.assertSums(value['room'])
                self.assertEqual((value['room']['context'], value['room']['of']), (limit, whose))
                self.script.append(answering(*END))
                self.respond_plan(task['id'])
                self.assertEqual(self.calls[-1]['model'], 'small')
                self.assertSent(task)

    def respond_plan(self, task_id):
        return self.is_done(self.respond(task_id, plan_first.APPROVE))

    def test_the_plan_s_table_of_the_room_at_the_defaults(self):
        """Its rows, with the fixed part they come of: by **Small Model**'s tools, and with the plan, the diagrams, git and `read_result` too."""
        rows = ((4096, (None, 560), (None, None)), (8192, (1220, 3630), (None, 1830)), (16384, (4700, 9770), (2900, 7970)), (32768, (11670, 22060), (9870, 20260)))
        for limit, *columns in rows:
            window = contexts.Window(limit, None, contexts.HOST)
            output = contexts.output_cap(None, window, None, True, *contexts.auto_output({}))
            for fixed, (full, short) in zip((2258, 4060), columns):
                kind, context, stretch = Mock(), Mock(settings={}), Mock()
                kind._note_window.return_value = (window, output, loop.STRETCH)
                context.history.return_value = []
                request = Mock(size=contexts.Fullness(fixed, limit, output, fixed), messages=[], found=None)
                with self.subTest(limit=limit, fixed=fixed), patch.object(loop, 'page_figure', lambda *_args: 0), patch.object(loop.contexts, 'estimate', lambda *_args: 0):
                    room, _figures, _measure = loop.AgentKind._note_room(kind, context, stretch, None, request)
                    for found, told in ((room.left, full), (room.short, short)):
                        if told is None:
                            self.assertLess(found, 256)
                        else:
                            self.assertAlmostEqual(found, told, delta=10)

    def test_it_is_as_large_in_the_request_as_it_was_measured(self):
        for text in ('"\\\n' * 900, '\U0001f426 ' * 700, words(3000)):
            with self.subTest(text[:3]):
                self.fresh('# A\n\n## Store\n\n' + text + '\n')
                task = self.is_done(self.run_on(self.on(), END))
                value = self.noted(task)
                self.assertIn(text.strip()[:600], value['content'])
                sent = self.ends(task['id'])[0][loop.CONTEXT]['tokens']
                self.assertAlmostEqual(sent, value['room']['used'] + value['tokens'], delta=1)


class TrimmedTests(NoteCase):
    """Old results are trimmed before a note in short is given."""
    TOOLS = (*ON, 'kit_big', READ_RESULT)

    def open(self):
        self.kit['kit_big'] = Big()
        return super().open()

    def after(self, *replies):
        """A session with these replies behind it, and what the request of its next run holds without a note."""
        self.db.settings.set(AUTOCOMPACT, True)
        self.db.settings.set(MAX_OUTPUT, 200)
        context = self.on()
        self.is_done(self.run_on(context, *replies, END, tools=self.TOOLS))
        room = self.noted(self.is_done(self.run_on(context, END, tools=self.TOOLS)))['room']
        return context, room['used'] - room['notes']

    def trims(self, task):
        return [event['value'] for event in self.stored_of(task['id'], ev.CUSTOM) if event['name'] == ev.TRIMMED]

    def test_where_that_is_enough_the_note_is_in_full_and_no_summary_is_made(self):
        context, used = self.after(*keys(6))
        self.kept((used + 200) * 100 // 78)  # under the mark without the note, and past it with one
        task = self.is_done(self.run_on(context, END, tools=self.TOOLS, prompt='Go on.'))
        trimmed, = self.trims(task)
        self.assertEqual((self.summaries(task['id']), len(self.calls)), ([], 1))
        self.assertLess(trimmed['tokens']['before'] + 200, self.noted(task)['room']['context'] * 80 // 100)
        value = self.assertSent(task, prompt='Go on.')
        self.assertFalse(value['short'])
        self.assertAlmostEqual(value['room']['used'], trimmed['tokens']['after'], delta=100)

    def test_where_it_is_not_a_summary_follows_that_is_told_what_was_trimmed(self):
        context, used = self.after(*keys(1), reading(1, size=9000), reading(2, size=9000))
        self.kept((used + 200) * 100 // 78)
        make, told = loop.summaries.make, []

        def making(*args, **fields):
            told.extend(each.trimmed for each in args if isinstance(each, loop.summaries.Whole))
            return make(*args, **fields)
        with patch.object(loop.summaries, 'make', making):
            task = self.is_done(self.run_on(context, summary(), END, tools=self.TOOLS))
        trimmed, = self.trims(task)
        made, = self.summaries(task['id'])
        self.assertEqual(told, [trimmed['tokens']['before'] - made['tokens']['before']])
        self.assertAlmostEqual(told[0], trimmed['tokens']['before'] - trimmed['tokens']['after'], delta=100)
        self.assertGreater(told[0], 500)
        self.assertFalse(self.assertSent(task, self.calls[1:])['short'])


class SeenTests(NoteCase):
    def answers(self, task):
        self.is_done(task)
        return [event['content'] for event in self.stored_of(task['id'], ev.TOOL_CALL_RESULT)]

    def setUp(self):
        super().setUp()
        self.db.settings.set('approval.project_plans', 'never')

    def test_what_it_gives_whole_is_changed_without_a_read(self):
        said, = self.answers(self.run_on(self.on('task', 1), tasks({'task': 1, 'status': 'done', 'result': 'Did it.'}), END))
        self.assertFalse(said.startswith(changing.NOTHING), said)
        self.assertEqual(self.of(1)['status'], 'done')
        said, = self.answers(self.run_on(self.on(), write(plan=1, content='# A\n\nAll new.\n'), END))
        self.assertFalse(said.startswith(changing.NOTHING), said)
        self.assertIn('All new.', self.text_of(self.one))

    def test_a_section_it_gives_is_changed_and_one_it_only_names_is_not(self):
        self.fresh('# Big\n\n' + ''.join(f'## Part {n}\n\n{words(1500 if n else 300, n)}\n' for n in range(30)), ())
        sections = self.db.project_tasks.reading(self.one).sections
        name = next(each.name for each in sections.all if each.words == 'Part 0')
        self.db.project_tasks.change(self.one, [{'text': 'Do the part.', 'section': {'version': 1, 'name': name}}])
        task = self.run_on(self.on('task', 1), write(plan=1, section='Part 0', content='## Part 0\n\nMine.\n'), write(plan=1, section='Part 1', content='## Part 1\n\nMine.\n'), END)
        mine, other = self.answers(task)
        self.assertIn('Part 0', self.noted(task)['sections'])
        self.assertNotIn(6, self.noted(task)['rows'])
        self.assertFalse(mine.startswith(changing.NOTHING), mine)
        self.assertTrue(other.startswith(changing.NOTHING), other)
        self.assertIn('you have not been given', other)

    def test_a_task_it_gives_by_its_first_words_alone_is_refused_a_mark(self):
        self.fresh(names=('First', 'Long ' * 80))
        task = self.run_on(self.on(), tasks({'task': 2, 'status': 'done'}), tasks({'task': 1, 'status': 'done'}), END)
        self.assertRegex(self.noted(task)['content'], r'\n- 2 [^\n]*"Long Long ')
        long, short = self.answers(task)
        self.assertTrue(long.startswith('Nothing was changed: you have not been given task 2 as it is now. '), long)
        self.assertFalse(short.startswith(changing.NOTHING), short)
        self.assertEqual([self.of(number)['status'] for number in (1, 2)], ['done', 'pending'])

    def test_the_sections_it_gives_for_every_agent_are_marked_in_what_project_plans_lists(self):
        self.fresh('# Big\n\n' + ''.join(f'## Part {n}\n\n{words(3000, n)}\n' for n in range(30)))
        sections = self.db.project_tasks.reading(self.one).sections
        rule = next(each for each in sections.all if each.words == 'Part 7')
        self.db.project_plans.change(self.one, mark=lambda _marks: [sections.keep(rule)])
        task = self.run_on(self.on('task', 1), see(), END)
        self.assertEqual(self.noted(task)['sections'], ['Part 7'])
        said, = self.answers(task)
        self.assertRegex(said, r'\n *- "Part 7": ~\d+ tokens;[^\n]* for every agent')
        self.assertEqual(said.count('for every agent'), 1)

    def test_the_version_it_names_is_kept_while_the_run_is_open(self):
        self.db.settings.set('approval.write', 'always')
        task = self.run_on(self.on(), [piece(calls=[call('kit_write', key='k', lines=['x'])]), done()])
        self.assertIn(task['status']['state'], rec.WAITING)
        self.assertEqual(list(self.db.plan_work.in_use(self.one)), [1])
        for number in range(60):
            self.put_text(self.one, f'# Newer {number}\n', keep=self.db.plan_work.in_use(self.one))
        self.assertIn(1, [each['version'] for each in self.db.project_plans.get(self.one)['versions']])
        self.script.append(answering(*END))
        self.is_done(self.respond(task['id'], ONCE))
        self.assertEqual(list(self.db.plan_work.in_use(self.one)), [])
        self.put_text(self.one, '# Last\n', keep=self.db.plan_work.in_use(self.one))
        self.assertNotIn(1, [each['version'] for each in self.db.project_plans.get(self.one)['versions']])

    def test_is_sent_goes_with_the_run(self):
        self.db.settings.set('approval.write', 'always')
        context = self.on(sent='sections')
        task = self.run_on(context, [piece(calls=[call('kit_write', key='k', lines=['x'])]), done()])
        before = self.noted(task)
        self.assertEqual((before['sent'], before['sentAs'], 6 in before['rows']), ('sections', 'sections', False))
        self.works(context, sent='whole')
        self.assertEqual(self.db.plan_work.of_run(task['id'])['sent'], 'sections')
        self.script.append(answering(*END))
        self.assertEqual(self.noted(self.is_done(self.respond(task['id'], ONCE))), before)
        after = self.noted(self.is_done(self.run_on(context, END)))
        self.assertEqual((after['sent'], after['sentAs'], 6 in after['rows']), ('whole', 'whole', True))


class DoneTests(NoteCase):
    def finished_task(self, tools):
        """A session whose task is marked done after its first run."""
        self.fresh()
        self.db.project_plans.change(self.one, name=NAME)
        context = self.on('task', 1)
        self.is_done(self.run_on(context, END, tools=tools))
        self.change(self.one, 1, status='done')
        return context

    def test_with_the_switch_off_the_sentence_alone_in_that_run_and_no_later_one(self):
        context = self.finished_task(('kit_read',))
        self.assertNotIn(ev.PROJECT_NOTE, json.dumps([event for _s, event in self.stored(self.db.runs.newest_activity(context, 'x')['newest'])]))
        said = 'Task 1 of a plan of this project, which this session worked on, is marked done. This run holds no task.'
        for _number in range(2):
            task = self.is_done(self.run_on(context, reading(1), END, tools=('kit_read',)))
            self.assertEqual(self.noted(task), {'doneAlone': 1, 'content': said})
            for asked in self.calls:
                self.assertEqual(json.dumps(asked['messages']).count('is marked done'), 1)
                self.assertFalse([part for part in ('Heron', '<b>', '-----') for message in asked['messages'] if part in message['content']])
            self.assertIsNone(self.db.plan_work.done_task(task['id']))

    def test_with_the_switch_on_it_is_in_the_project_plan_s_note(self):
        context = self.finished_task((*ON, plans.NAME))
        self.is_done(self.run_on(context, [piece(calls=[call(plans.NAME, plan=FIRST)]), done()], END, tools=(*ON, plans.NAME)))
        task = self.is_done(self.run_on(context, END, tools=(*ON, plans.NAME)))
        value = self.noted(task)
        self.assertIn('Task 1, which this session worked on, is marked done.', value['content'])
        self.assertEqual((value['purpose'], value['task'], value['doneTask']), ('plan', None, 1))
        own = next(event['value'] for event in self.stored_of(task['id'], ev.CUSTOM) if event['name'] == ev.PLAN_GIVEN)
        self.assertNotIn('marked done', own['content'])
        self.assertIsNone(self.db.plan_work.done_task(task['id']))

    def test_with_the_switch_off_a_run_on_a_plan_is_given_nothing_of_it(self):
        task = self.is_done(self.run_on(self.on('task', 1), END, tools=('kit_read',)))
        self.assertIsNone(self.noted(task))
        self.assertEqual(self.users(), ['Do it.'])

    def test_a_note_an_older_build_left_is_sent_as_before(self):
        context = self.on()
        self.is_done(self.run_on(context, END))
        old = 'Task 1 of the project plan named on the line below is marked done.'
        emit = loop.AgentKind._emit_given
        with patch.object(loop.AgentKind, '_emit_given', staticmethod(lambda ctx, _value, held: emit(ctx, {'content': old, ev.PLAN_TASK: {'number': 1, 'start': 0}}, held))):
            self.is_done(self.run_on(context, END, prompt='Old.'))
        self.is_done(self.run_on(context, END, prompt='New.'))
        self.assertTrue(any(each.startswith(f'Old.\n\n{old}\n\n{BEGINS}') for each in self.users()))


class WhoTests(NoteCase):
    def test_a_sub_agent_is_given_none(self):
        self.child('Look.', answering(*see()), answering(*END))
        task = self.is_done(self.run_on(self.on(), [piece(calls=[spawn('Look.', name='a')]), done()], [piece(calls=[wait('a', seconds=30)]), done()], END,
                                        tools=('spawn_agent', 'wait_agent', PROJECT_PLANS)))
        self.assertSent(task)
        self.assertNotIn(BEGINS, json.dumps([asked['messages'] for asked in self.asked['Look.']]))

    def test_an_outside_client_s_run_and_one_on_no_plan_are_given_none(self):
        context = self.on()
        self.db.settings.add_allowed_model('mcp', 'a41d', 'small')
        for profile, there in (('mcp', False), ('tab', True)):
            with self.subTest(profile=profile):
                self.script.append(answering(*END))
                self.calls.clear()
                task = in_process(self.engine).send(send_params('Do it.', rec.target('a41d', 'small'), tools=list(ON), context_id=context), profile)
                task = self.is_done(self.reach(task['id'], *rec.TERMINAL))
                self.assertEqual(self.db.plan_work.of_run(task['id'])['plan_id'], self.one)
                self.assertEqual((self.noted(task) is not None, BEGINS in json.dumps(self.calls[-1]['messages'])), (there, there))
        self.engine.update_session({'contextId': context, 'planId': None})
        self.assertIsNone(self.noted(self.is_done(self.run_on(context, END))))

    def test_a_plan_that_is_deleted_gives_none_and_one_that_is_finished_says_so(self):
        context = self.on()
        self.engine.put_project_plan({'id': self.one, 'finished': True})
        self.assertIn('which is marked finished', self.noted(self.is_done(self.run_on(context, END)))['content'])
        self.db.project_plans.delete(self.one)
        self.assertIsNone(self.noted(self.is_done(self.run_on(context, END))))

    def test_what_a_program_an_agent_started_is_given_of_it(self):
        value = self.noted(self.is_done(self.run_on(self.on('task', 1), END)))
        for key in ('value', 'ours'):
            told = plan_work.untold({'events': [{'event': {'type': ev.CUSTOM, 'name': ev.PROJECT_NOTE, key: value}}]})['events'][0]['event'][key]
            self.assertEqual(told, {name: value[name] for name in ('short', 'rows', 'tokens', 'room')})
            self.assertFalse([part for part in (self.one, self.project, 'Store', 'First') if part in json.dumps(told)])
        self.assertEqual(plan_work.untold(ev.custom(ev.PROJECT_NOTE, {'doneAlone': 1, 'content': 'Task 1'}))['value'], {})


class ServedTests(NoteCase, DoorCase):
    """Each call that serves a run's events, over the daemon's socket."""
    mode = 'in-process'

    def test_a_window_and_a_command_read_the_event_whole_and_a_marked_one_without_the_plan_s_text(self):
        context = self.on('task', 1)
        run = self.is_done(self.run_on(context, END))['id']
        window, command = self.client('window'), self.client('command')
        self.marked = True
        marked = self.client('command')
        self.marked = False
        for client, told in ((window, True), (command, True), (marked, False)):
            items: list = []
            client.subscribe_events({'taskId': run}, items.append, lambda _reason: None)
            self.wait_for(lambda items=items: any(ev.RUN_FINISHED in json.dumps(item) for item in items))
            for number, read in enumerate((client.read_events({'taskId': run}), client.read_session({'contextId': context}), items)):
                with self.subTest(told=told, number=number):
                    said = json.dumps(read)
                    self.assertIn(ev.PROJECT_NOTE, said)
                    self.assertEqual((BEGINS in said, 'What it is for.' in said, '"sections"' in said, PLAN_GIVEN + '"' in said, '"planId"' in said, self.one in said), (told,) * 6)
            self.assertNotIn(BEGINS, json.dumps([client.get_task({'id': run}), client.list_tasks({'contextId': context}), client.get_run({'taskId': run})]))  # no event in them
            self.assertNotIn(BEGINS, json.dumps(client.session_context({'contextId': context})))

    def wait_for(self, condition):
        until(condition, WAIT)


class RecipeTests(Plans, RecipeAgentCase):
    def test_a_recipe_s_run_in_a_session_on_a_plan_is_given_none(self):
        project, context = self.engine.put_project({'name': 'Heron'})['project']['id'], str(uuid.uuid4())
        plan = self.plan(project, 'One', TEXT, ['First'])
        self.run_recipe(for_agent(), [piece('Tidied.'), done()], context_id=context)
        self.engine.update_session({'contextId': context, 'projectId': project, 'planId': plan})
        task = self.run_recipe(for_agent(), [piece('Tidied.'), done()], context_id=context)
        self.assertEqual((task['status']['state'], self.db.plan_work.of_run(task['id'])['plan_id']), (rec.COMPLETED, plan))
        self.assertNotIn(BEGINS, json.dumps(self.calls[-1]['messages']))
        self.assertNotIn(ev.PROJECT_NOTE, json.dumps([event for _s, event in self.stored(task['id'])]))


class ChatTests(Plans, ChatCase):
    def test_a_chat_s_run_is_given_none(self):
        project = self.engine.put_project({'name': 'Heron'})['project']['id']
        plan = self.plan(project, 'One', TEXT, ['First'])
        self.script += [answering(*END), answering(*END)]
        context = self.engine.send(chat_params(self.settings(), 'What is planned?', tool_names=[PROJECT_PLANS], project_id=project))['contextId']
        until(lambda: self.db.runs.get_run(self.db.runs.newest_activity(context, 'x')['newest'])['state'] == rec.COMPLETED)
        self.engine.update_session({'contextId': context, 'planId': plan})
        task = self.engine.send(chat_params(self.settings(), 'And then?', tool_names=[PROJECT_PLANS], context_id=context))
        self.reach(task['id'], rec.COMPLETED)
        self.assertEqual((len(self.calls), self.db.plan_work.of_run(task['id'])['plan_id']), (2, plan))
        self.assertNotIn(BEGINS, json.dumps(self.calls[-1]['messages']))
        self.assertNotIn(ev.PROJECT_NOTE, json.dumps([event for _s, event in self.stored(task['id'])]))


class StoreTests(PlanCase):
    def test_version_70_gives_every_run_automatic(self):
        self.path = self.folder / 'older.db'
        with patch.object(database, 'MIGRATIONS', database.MIGRATIONS[:38]):
            db = database.DatabaseManager(str(self.path))
        with db._get_conn() as conn:
            self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], 69)
            conn.execute("INSERT INTO sessions(id,kind,title,created_at,updated_at) VALUES ('s','agent','A',1,2)")
            conn.execute("INSERT INTO runs(id,session_id,ordinal,kind,state,request,created_at,updated_at) VALUES ('r','s',1,'agent',?,'{}',1,2)", (rec.COMPLETED,))
            conn.commit()
        db.close()
        db = self.open()
        self.assertEqual((db.upgraded_from, self.rows(db, 'PRAGMA user_version'), self.rows(db, 'SELECT plan_sent FROM runs')), (69, [(database.target_version(),)], [('automatic',)]))

    def test_a_fresh_store_keeps_it_as_the_session_had_it(self):
        plan = self.plans.make(self.project, 'One')
        self.runs.create_session('s', 'agent', 'A')
        with self.db._get_conn() as conn:
            conn.execute("UPDATE sessions SET project_id=?, plan_id=?, plan_sent='whole' WHERE id='s'", (self.project, plan))
            conn.commit()
        self.runs.start_run('s', 'r', 'agent', {'kind': 'agent'}, {})
        self.assertEqual(self.db.plan_work.of_run('r')['sent'], 'whole')
        for other in ('all', '', None):
            with self.subTest(other=other), self.db._get_conn() as conn, self.assertRaises(sqlite3.IntegrityError):
                conn.execute("UPDATE runs SET plan_sent=? WHERE id='r'", (other,))
        self.assertEqual(self.db.plan_work.of_run('r')['sent'], 'whole')


if __name__ == '__main__':
    unittest.main()
