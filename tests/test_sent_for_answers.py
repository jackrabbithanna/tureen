"""The question as the person answers a run that waits, where the host of one of its models has changed since (step 23, WP-445b): what the
engine refuses, what an answer with a yes keeps, and that the run goes on waiting. In both forms of the engine (`engine_modes`), with the
scripted hosts of `test_project_models`: nothing leaves the process. The window's part is `test_sent_for_window`'s."""
import json
import threading
import unittest
from unittest.mock import patch

import engine_modes
import test_engine
import test_tool_run
from engine_kind import WAIT
from src import project_models
from src.agent import plan_first
from src.agent.request import recipe_params, send_params as agent_params
from src.chat_run import KEEP, RETRY, WITHOUT, search_answer_params, send_params as chat_params, tool_results_params
from src.engine import events as ev
from src.engine import project_models as models_led
from src.engine import records as rec
from src.engine.engine import Holder
from src.engine.errors import (ClientNotPermittedError, EngineError, InvalidParamsError, ProjectModelsError,
                               TaskGenerationMismatchError)
from src.model_conversation import continue_params
from src.records import ViewState
from test_agent_loop import AgentCase, Roled
from test_agent_stuck import gated
from test_agent_subagents import ON, SubagentCase, spawn, wait
from test_ask_user import AskCase, asking
from test_chat_run import KNOWLEDGE, WEATHER, LoopCase, answering, bare, call as weather, done, piece
from test_model_conversation_run import ConversationCase
from test_plan_approval import ApprovalCase
from test_project_models import AWAY, FAR, KEPT, NEAR, ONE, TWO, part, picked, says
from test_recipe_run import RecipeCase, steps
from test_sent_for import AWAY_NOW, THIRD, Moved

CALL = {'function': {'name': 'kit_read', 'arguments': {'key': 'a'}}}
LAST = 'The run still waits. Answer it in Tureen’s window to be asked.'


class Answered(Moved):
    """What a case of any kind shares: an answer to a run that waits, refused while a host of it is another, and taken with a yes."""

    def answer_params(self, task_id, given='allow_once', agreed=None):
        """The answer as the window sends it: an option's id, a payload, or None to walk away from the question."""
        interrupts = self.stored(task_id)[-1][1]['outcome']['interrupts']
        payload = {'optionId': given} if isinstance(given, str) else given
        entries = [ev.resume_entry(item['id'], *((ev.CANCELLED,) if given is None else (ev.RESOLVED, payload or None))) for item in interrupts]
        return says(test_engine.answer(task_id, entries, int(self.task(task_id)['generation'])), agreed=agreed)

    def as_it_was(self, task_id):
        """What an answer refused may change nothing of."""
        with self.db._get_conn() as conn:
            changes = conn.execute('SELECT count(*) FROM run_changes WHERE run_id=?', (task_id,)).fetchone()[0]
        return (self.task(task_id), len(self.stored(task_id)), changes, self.sent_for({'id': task_id}), list(getattr(self, 'hosts', self.calls)), list(self.left))

    def held(self, params, *asked):
        """The answer refused, with these (role, host id, model) asked about, the run waiting as it was and nothing sent; what was asked."""
        task_id = params['message']['taskId']
        before = self.as_it_was(task_id)
        self.assertIn(before[0]['status']['state'], rec.WAITING)
        with self.assertRaises(ProjectModelsError) as caught:
            self.engine.send(params)
        models = caught.exception.data['models']
        self.assertEqual([(item['role'], item['hostId'], item['model']) for item in models], list(asked))
        self.assertEqual(self.as_it_was(task_id), before)
        self.words = str(caught.exception)
        return models

    def taken(self, params):
        self.engine.send(params)
        return self.reach(params['message']['taskId'], *rec.TERMINAL, *rec.WAITING)


class ChatAnswerTests(Answered, LoopCase):
    def waits(self, kept=None, **more):
        """A chat whose tool waits to be approved, its host near."""
        self.host_is(NEAR)
        self.hosts.clear()
        self.kit['kit_read'].calls.clear()
        self.engine.set_setting({'key': 'approval.read', 'value': 'always'})
        self.script = [answering(piece(calls=[CALL]), done()), answering(piece('Done.'), done())]
        task = self.ends(says(chat_params(self.settings(), 'Look.', tool_names=['kit_read']), kept, **more))
        self.assertIn(task['status']['state'], rec.WAITING)
        return task

    def test_the_person_is_asked_before_the_tool_runs_and_the_run_goes_on_waiting(self):
        """The user's second scenario: a chat with a tool waits for an approval, its host's address becomes a remote one, and the person
        approves. In a project's session and in one of none."""
        for named, kept in (('project', part()), ('none', None)):
            with self.subTest(session=named):
                task = self.waits(kept)
                self.host_is()
                with self.assertRaises(ProjectModelsError) as caught:
                    self.respond(task['id'], 'allow_once')
                asked, = caught.exception.data['models']
                self.assertEqual((asked['hostId'], asked['model'], asked['address'], asked['was']['address']), ('a41d', 'one', FAR, NEAR))
                self.assertEqual((self.task(task['id'])['status']['state'], self.kit['kit_read'].calls, self.hosts),
                                 (task['status']['state'], [], [NEAR]))
                self.assertEqual(caught.exception.data['project'], 'p1' if kept else None)
                self.assertEqual(str(caught.exception).split('\n\n')[1:], [
                    f'The model of this session: one on Local, at {FAR}\nIn place of the same model at {NEAR}.\n{AWAY}', LAST])

    def test_with_a_yes_the_tool_runs_the_run_keeps_the_host_as_it_was_agreed_to_and_the_next_message_asks_nothing(self):
        for named, kept in (('project', part()), ('none', None)):
            with self.subTest(session=named):
                task = self.waits(kept)
                self.host_is()
                asked = self.held(self.answer_params(task['id']), (None, 'a41d', 'one'))
                self.assertEqual(self.sent_for(task), [KEPT])
                ended = self.taken(self.answer_params(task['id'], agreed=asked))
                self.assertEqual((ended['status']['state'], self.kit['kit_read'].calls, self.hosts, self.sent_for(task)),
                                 (rec.COMPLETED, [{'key': 'a'}], [NEAR, FAR], [{**ONE, **AWAY_NOW}]))
                self.assertEqual(self.kept(task['contextId']),
                                 {'project': 'p1', 'target': {**ONE, **AWAY_NOW, 'yes': True}} if kept else None)
                echoed = self.stored_of(task['id'], ev.RUN_STARTED)[-1]['input']['forwardedProps']
                self.assertNotIn(project_models.SENT, echoed[ev.TUREEN]['request'])
                self.what_it_kept_is_a_window_s_alone(task)
                self.assertNotIn(project_models.AGREED, json.dumps(self.stored(task['id'])) + json.dumps(self.task(task['id'])))
                self.script = [answering(piece('Again.'), done())]
                self.assertEqual(self.ends(chat_params(self.settings(), 'And?', [], task['contextId']))['status']['state'], rec.COMPLETED)

    def nothing_asked(self, params, state):
        """An answer after which no model is asked is taken with no question, and nothing is sent; what the run kept stays."""
        task_id = params['message']['taskId']
        kept, sent = self.sent_for({'id': task_id}), len(self.calls)
        self.assertEqual(self.taken(params)['status']['state'], state)
        self.assertEqual((len(self.calls), self.sent_for({'id': task_id})), (sent, kept))
        self.assertNotIn(FAR, getattr(self, 'hosts', ()))

    def test_a_refusal_of_the_tool_goes_on_to_the_model_and_is_asked_about_and_a_question_walked_away_from_is_not(self):
        task = self.waits()
        self.host_is()
        asked = self.held(self.answer_params(task['id'], 'reject_once'), (None, 'a41d', 'one'))
        self.taken(self.answer_params(task['id'], 'reject_once', agreed=asked))
        self.assertEqual((self.kit['kit_read'].calls, self.hosts), ([], [NEAR, FAR]))
        task = self.waits()
        self.host_is()
        self.nothing_asked(self.answer_params(task['id'], None), rec.COMPLETED)
        self.assertEqual(self.kit['kit_read'].calls, [])

    def by_hand(self):
        self.host_is(NEAR)
        self.hosts.clear()
        self.script = [answering(piece('Looking.', calls=[weather()]), done())]
        task = self.ends(chat_params(self.settings(tools=[WEATHER]), 'Weather?'))
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        self.host_is()
        pending = self.stored(task['id'])[-1][1]['outcome']['pendingToolCallIds']
        return task, pending, self.task(task['id'])['generation']

    def test_results_typed_by_hand_are_asked_about_before_they_go_to_the_model_and_a_round_given_up_is_not(self):
        task, (pending,), generation = self.by_hand()

        def results():
            return tool_results_params(task['id'], [(pending, 'Mild.')], generation)
        asked = self.held(results(), (None, 'a41d', 'one'))
        self.script = [answering(piece('It is mild.'), done())]
        self.assertEqual(self.taken(says(results(), agreed=asked))['status']['state'], rec.COMPLETED)
        self.assertEqual((self.hosts, self.given()[-1]['content'], self.sent_for(task)), ([NEAR, FAR], 'Mild.', [{**ONE, **AWAY_NOW}]))
        task, pending, generation = self.by_hand()
        self.nothing_asked(tool_results_params(task['id'], [], generation, cancel_rest=pending), rec.CANCELED)

    def test_a_failed_search_is_asked_about_where_the_message_is_sent_and_not_where_the_draft_is_kept(self):
        settings = self.settings(view=ViewState(knowledge=KNOWLEDGE))
        with patch.object(self.context.knowledge, 'retrieve', side_effect=ValueError('index is missing')) as search:
            for choice in (RETRY, WITHOUT, KEEP):
                with self.subTest(choice=choice):
                    self.host_is(NEAR)
                    self.hosts.clear()
                    self.script = []
                    task = self.ends(chat_params(settings, 'Weather today?'))
                    self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
                    item, = self.stored(task['id'])[-1][1]['outcome']['interrupts']
                    self.host_is()
                    params, searches = search_answer_params(task['id'], item['id'], choice, self.task(task['id'])['generation']), search.call_count
                    if choice == KEEP:
                        self.nothing_asked(params, rec.CANCELED)
                        continue
                    asked = self.held(params, (None, 'a41d', 'one'))
                    self.assertEqual(search.call_count, searches)
                    self.script = [answering(piece('Rain.'), done())]
                    self.taken(says(params, agreed=asked))
                    self.assertEqual(self.hosts, [FAR] if choice == WITHOUT else [])  # Retry searched again, and failed again

    def test_a_second_change_while_the_question_is_open_is_asked_again(self):
        task = self.waits()
        self.host_is()
        asked = self.held(self.answer_params(task['id']), (None, 'a41d', 'one'))
        self.host_is(THIRD)
        again = self.held(self.answer_params(task['id'], agreed=asked), (None, 'a41d', 'one'))
        self.assertEqual((again[0]['address'], again[0]['was']['address']), (THIRD, NEAR))
        self.host_is(THIRD, paid=True)
        last = self.held(self.answer_params(task['id'], agreed=again), (None, 'a41d', 'one'))
        self.host_is(NEAR)  # come back: nothing is asked, and the yes is of nothing
        self.taken(self.answer_params(task['id'], agreed=last))
        self.assertEqual((self.hosts, self.sent_for(task)), ([NEAR, NEAR], [KEPT]))

    def test_a_host_changed_once_the_yes_is_taken_is_sent_nothing(self):
        task = self.waits()
        self.host_is()
        asked = self.held(self.answer_params(task['id']), (None, 'a41d', 'one'))
        with self.moving(THIRD):
            self.failed(self.taken(self.answer_params(task['id'], agreed=asked)))
        self.assertEqual((self.hosts, self.sent_for(task)), ([NEAR], [{**ONE, **AWAY_NOW}]))

    def test_with_no_yes_the_run_can_be_stopped(self):
        task = self.waits()
        self.host_is()
        self.held(self.answer_params(task['id']), (None, 'a41d', 'one'))
        self.engine.cancel_task({'id': task['id']})
        self.reach(task['id'], rec.CANCELED)
        self.assertEqual((self.kit['kit_read'].calls, self.hosts, self.sent_for(task)), ([], [NEAR], [KEPT]))

    def test_a_yes_that_could_not_be_written_leaves_the_run_as_it_was(self):
        task = self.waits(part())
        self.host_is()
        asked = self.held(self.answer_params(task['id']), (None, 'a41d', 'one'))
        before = self.as_it_was(task['id'])
        inner = getattr(self.engine, 'inner', self.engine)
        with patch.object(inner.run_store, 'append_event', side_effect=OSError('No space')), self.assertRaises(EngineError):
            self.engine.send(self.answer_params(task['id'], agreed=asked))
        self.assertEqual(self.as_it_was(task['id']), before)
        self.held(self.answer_params(task['id']), (None, 'a41d', 'one'))  # what the run holds in memory is as it was too
        self.assertEqual(self.kept(task['contextId']), part())
        self.taken(self.answer_params(task['id'], agreed=asked))
        self.assertEqual(self.hosts, [NEAR, FAR])

    def test_only_a_window_answers_with_a_yes(self):
        """The command that started the run may answer it, and is refused in words; no other can say yes."""
        engine = test_tool_run.in_process(self.engine)
        for kind, profile in (('command', 'cli'), ('notification', 'tab'), ('search', 'tab')):
            with self.subTest(kind=kind):
                self.host_is(NEAR)
                self.db.settings.set_allowed_models('cli', [('a41d', 'one')])
                self.engine.set_setting({'key': 'approval.read', 'value': 'always'})
                self.script, holder = [answering(piece(calls=[CALL]), done()), answering(piece('Done.'), done())], Holder(kind)
                self.kit['kit_read'].calls.clear()
                params = chat_params(self.settings(), 'Look.', tool_names=['kit_read'])
                if kind == 'command':
                    params['metadata'][rec.EXT]['canAnswer'] = True
                task = engine.send(params, profile, holder=holder)
                task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
                self.assertIn(task['status']['state'], rec.WAITING)
                self.host_is()
                with self.assertRaises(ProjectModelsError) as caught:
                    engine.send(self.answer_params(task['id']), profile, holder=holder)
                self.assertTrue(str(caught.exception).endswith(LAST))
                asked = caught.exception.data['models']
                with self.assertRaisesRegex(InvalidParamsError, 'only the window may send modelsAgreed'):
                    engine.send(self.answer_params(task['id'], agreed=asked), profile, holder=holder)
                with self.assertRaises(ClientNotPermittedError):  # another connection answers it not at all
                    engine.send(self.answer_params(task['id'], agreed=asked), profile, holder=Holder(kind))
                self.assertEqual((self.task(task['id'])['status']['state'], self.kit['kit_read'].calls), (task['status']['state'], []))
                self.assertEqual(self.taken(self.answer_params(task['id'], agreed=asked))['status']['state'], rec.COMPLETED)  # the window's

    def test_what_an_answer_may_say_of_its_models(self):
        task = self.waits()
        self.host_is()
        asked = self.held(self.answer_params(task['id']), (None, 'a41d', 'one'))
        for more in ({'chosen': picked()}, {'chosen': [picked()], 'agreed': asked}, {'chosen': [{**picked(), 'role': 'writer'}]}):
            with self.subTest(more=more), self.assertRaises(InvalidParamsError):
                self.engine.send(says(self.answer_params(task['id']), **more))
        with self.assertRaises(InvalidParamsError):
            self.engine.send(project_models.with_metadata(self.answer_params(task['id']), rec.EXT, named=True))
        for wrong in ([ONE], True, [{**ONE, **AWAY_NOW}]):
            params = self.answer_params(task['id'], agreed=asked)
            params['message']['metadata'][rec.EXT][project_models.AGREED] = wrong
            with self.subTest(wrong=wrong), self.assertRaises(InvalidParamsError):
                self.engine.send(params)
        for other in ({'model': 'two'}, {'hostId': 'b52e'}, {'address': NEAR}, {'role': 'writer'}):
            self.held(self.answer_params(task['id'], agreed=[{**asked[0], **other}]), (None, 'a41d', 'one'))
        message = rec.message('m-steer', rec.ROLE_USER, [rec.text_part('Hi')], task_id=task['id'])
        with self.assertRaises(InvalidParamsError):  # a message to a run that works is no answer
            self.engine.send(says(rec.send_params(message), agreed=asked))

    def test_an_answer_too_late_says_so_and_not_that_a_host_changed(self):
        task = self.waits()
        self.host_is()
        params = self.answer_params(task['id'])
        params['configuration']['ifGenerationMatch'] = '1'
        with self.assertRaises(TaskGenerationMismatchError):
            self.engine.send(params)

    def test_after_a_restart_the_question_comes_by_what_the_run_kept(self):
        for named, kept in (('project', part()), ('none', None)):
            with self.subTest(session=named):
                task = self.waits(kept)
                self.host_is()
                self.restart()
                asked = self.held(self.answer_params(task['id']), (None, 'a41d', 'one'))
                self.assertTrue(asked[0]['sent'])
                self.restart()
                self.taken(self.answer_params(task['id'], agreed=asked))
                self.assertEqual((self.hosts, self.sent_for(task)), ([NEAR, FAR], [{**ONE, **AWAY_NOW}]))

    def test_a_run_from_before_is_asked_only_by_its_project_s_default(self):
        for named, kept in (('project', part()), ('none', None)):
            with self.subTest(session=named):
                task = self.waits(kept)
                request = self.db.runs.get_run(task['id'])['request']
                self.assertTrue(request.pop(project_models.SENT))
                with self.db._get_conn() as conn:
                    conn.execute('UPDATE runs SET request=? WHERE id=?', (json.dumps(request), task['id']))
                    conn.commit()
                self.restart()
                self.host_is()
                asked = None
                if kept is not None:
                    asked = self.held(self.answer_params(task['id']), (None, 'a41d', 'one'))
                    self.assertNotIn('sent', asked[0])
                self.taken(self.answer_params(task['id'], agreed=asked))
                self.assertEqual((self.hosts, self.sent_for(task)), ([NEAR, FAR], [{**ONE, **AWAY_NOW}] if kept else None))

    def test_a_question_nobody_answered_ends_the_run_and_sends_nothing(self):
        task = self.waits()
        self.host_is()
        inner = getattr(self.engine, 'inner', self.engine)
        inner._expire(task['id'], self.stored(task['id'])[-1][0], True)
        self.assertEqual(self.reach(task['id'], *rec.TERMINAL)['status']['state'], rec.COMPLETED)
        self.assertEqual((self.kit['kit_read'].calls, self.hosts), ([], [NEAR]))

    def test_a_host_that_did_not_change_or_only_got_another_name_is_not_asked_about(self):
        task = self.waits()
        self.host_is('http://localhost:9', name='Renamed')
        self.assertEqual(self.taken(self.answer_params(task['id']))['status']['state'], rec.COMPLETED)

    def test_a_quick_ask_is_not_judged(self):
        params = chat_params(self.settings(), 'Look.')
        params['metadata'][rec.EXT]['quick'] = True
        with patch.object(models_led.Asking, 'waiting', side_effect=AssertionError('looked')):
            self.assertEqual(self.ends(params)['status']['state'], rec.COMPLETED)


class PlanAnswerTests(Answered, ApprovalCase):
    def test_a_plan_stopped_or_closed_with_no_choice_ends_with_no_question(self):
        for given in (plan_first.STOP, None):
            with self.subTest(given=given):
                self.host_is(NEAR)
                self.hosts.clear()
                task = self.documented()
                asks = len(self.calls)
                self.host_is()
                self.assertIn(self.taken(self.answer_params(task['id'], given))['status']['state'], rec.TERMINAL)
                self.assertEqual(len(self.calls), asks)
                self.assertNotIn(FAR, self.hosts)

    def test_a_plan_is_approved_or_sent_back_once_the_person_said_yes(self):
        for option, more in ((plan_first.APPROVE, {}), (plan_first.REVISE, {'message': 'Shorter.'})):
            with self.subTest(option=option):
                self.host_is(NEAR)
                self.hosts.clear()
                task = self.documented()
                asks = len(self.calls)
                self.host_is()
                given = {'optionId': option, **more}
                host = self.sent_for(task)[0]
                asked = self.held(self.answer_params(task['id'], given), (None, host['hostId'], host['model']))
                self.assertIsNone(self.mark(task['contextId']))
                self.assertEqual(len(self.calls), asks)
                self.script.append(answering(piece('Written.'), done()))
                self.taken(self.answer_params(task['id'], given, agreed=asked))
                self.assertEqual(bool(self.mark(task['contextId'])), option == plan_first.APPROVE)
                self.assertEqual(len(self.calls), asks + 1)
                self.assertEqual(self.hosts[-1], FAR)
                self.script.clear()


class AgentAnswerTests(Answered, SubagentCase):
    def params(self, roles=None):
        return agent_params('Do it.', ONE, tools=ON, session_settings={'roles': roles} if roles else None)

    def paused(self, roles=None):
        held = self.kit['kit_wait']
        self.script = [answering(piece(calls=[bare('kit_wait')]), done())]
        params = self.params(roles)
        params['metadata'][rec.EXT]['tools'] = [*ON, 'kit_wait']
        task = self.engine.send(params)
        self.assertTrue(held.reached.wait(WAIT))
        self.engine.pause({'taskId': task['id']})
        held.release()
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(self.closing(task['id'])['outcome']['interrupts'][0]['reason'], ev.PAUSED)
        return task

    def test_a_limit_raised_is_asked_about_and_finish_here_is_not(self):
        self.db.settings.set('limits.max_turns', 1)
        for given, ends in (('limit_raise', False), ('limit_finish', True), (None, True)):
            with self.subTest(given=given):
                self.host_is(NEAR)
                self.hosts.clear()
                self.script = [answering(piece('Looking.', calls=[CALL]), done())]
                task = self.ends(self.params())
                self.assertEqual(self.closing(task['id'])['outcome']['interrupts'][0]['reason'], ev.LIMIT)
                self.host_is()
                if ends:
                    self.assertEqual(self.taken(self.answer_params(task['id'], given))['status']['state'], rec.COMPLETED)
                    self.assertEqual((self.hosts, self.sent_for(task)), ([NEAR], [KEPT]))
                    continue
                asked = self.held(self.answer_params(task['id'], given), (None, 'a41d', 'one'))
                self.script = [answering(piece('Read.'), done())]
                self.assertEqual(self.taken(self.answer_params(task['id'], given, agreed=asked))['status']['state'], rec.COMPLETED)
                self.assertEqual(self.hosts, [NEAR, FAR])

    def test_finish_here_with_a_sub_agent_at_work_stops_it_and_is_not_asked_about(self):
        self.db.settings.set('limits.max_turns', 2)
        entered, go = threading.Event(), threading.Event()
        self.child('Task A.', gated(entered, go, piece(calls=[CALL]), done()), answering(piece('A.'), done()))
        task = self.start([piece(calls=[spawn('Task A.', name='a')]), done()], self.after(entered, piece(calls=[CALL]), done()))
        self.assertTrue(entered.wait(WAIT))
        test_engine.until(lambda: self.hubs[-1].suspending)
        go.set()
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(self.closing(task['id'])['outcome']['interrupts'][0]['reason'], ev.LIMIT)
        self.host_is()
        sent = len(self.calls), len(self.asked['Task A.'])
        self.assertEqual(self.taken(self.answer_params(task['id'], 'limit_finish'))['status']['state'], rec.COMPLETED)
        self.assertEqual((len(self.calls), len(self.asked['Task A.'])), sent)

    def test_a_sub_agent_s_question_closed_ends_that_one_and_the_run_goes_on_so_it_is_asked_about(self):
        self.child('Task A.', answering(piece(calls=[weather('kit_write', key='k', lines=['x'])]), done()))
        task = self.start([piece(calls=[spawn('Task A.', name='a')]), done()], [piece(calls=[wait('a', seconds=30)]), done()])
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        item, = self.closing(task['id'])['outcome']['interrupts']
        self.assertEqual((item['reason'], 'subagentRunId' in item), (ev.APPROVAL, True))
        host = self.sent_for(task)[0]
        self.host_is()
        asked = self.held(self.answer_params(task['id'], None), (None, host['hostId'], host['model']))
        sent = len(self.calls)
        self.script = [answering(piece('Done without it.'), done())]
        self.assertEqual(self.taken(self.answer_params(task['id'], None, agreed=asked))['status']['state'], rec.COMPLETED)
        self.assertGreater(len(self.calls), sent)
        self.assertEqual(self.kit['kit_write'].calls, [])

    def test_a_paused_run_is_looked_at_before_it_goes_on_and_a_role_s_model_with_its_own(self):
        task = self.paused({'writer': TWO})
        self.host_is(host_id='b52e', name='OpenRouter')
        asked = self.held(self.answer_params(task['id'], {}), ('writer', 'b52e', 'two'))
        self.assertIn('The role writer: two on OpenRouter', self.words)
        self.host_is()
        both = self.held(self.answer_params(task['id'], {}, agreed=asked), (None, 'a41d', 'one'), ('writer', 'b52e', 'two'))
        self.script = [answering(piece('Done.'), done())]
        ended = self.taken(self.answer_params(task['id'], {}, agreed=both))
        self.assertEqual((ended['status']['state'], self.hosts), (rec.COMPLETED, [NEAR, FAR]))
        self.assertCountEqual(self.sent_for(task), [{**ONE, **AWAY_NOW}, {**TWO, **AWAY_NOW}])

    def test_a_question_nobody_answered_ends_the_run_and_sends_nothing(self):
        """No one could say yes: the run opens its next stretch, which ends it and sends nothing."""
        self.engine.set_setting({'key': 'approval.read', 'value': 'always'})
        self.script = [answering(piece(calls=[CALL]), done())]
        task = self.ends(self.params())
        self.assertIn(task['status']['state'], rec.WAITING)
        self.host_is()
        inner = getattr(self.engine, 'inner', self.engine)
        inner._expire(task['id'], self.stored(task['id'])[-1][0], True)
        self.reach(task['id'], *rec.TERMINAL)
        self.assertEqual((self.kit['kit_read'].calls, self.hosts, self.sent_for(task)), ([], [NEAR], [KEPT]))


class QuestionAnswerTests(Answered, AskCase):
    def test_a_question_of_the_agent_s_is_answered_once_the_person_said_yes(self):
        task = self.run_agent([piece('Asking.', calls=[asking()]), done()])
        self.assertIn(task['status']['state'], rec.WAITING)
        self.host_is()
        host = self.sent_for(task)[0]
        given = {'answers': [{'label': 'Postgres'}, {'words': 'Both, please.'}]}
        asked = self.held(self.answer_params(task['id'], given), (None, host['hostId'], host['model']))
        self.script.append(answering(piece('Using Postgres.'), done()))
        self.assertEqual(self.taken(self.answer_params(task['id'], given, agreed=asked))['status']['state'], rec.COMPLETED)
        self.assertEqual(self.hosts, [NEAR, FAR])


class ConversationAnswerTests(Answered, ConversationCase):
    def test_a_turn_is_tried_again_only_once_the_person_said_yes(self):
        """A failed turn waits to be tried again, as a paused one waits to go on. A comparison has no such test: it has no tools, and never
        waits for an answer."""
        def broken(_kwargs):
            raise RuntimeError('The host fell over.')
        self.answers['two'] = broken
        task = self.send()
        self.reach(task['id'], rec.INPUT_REQUIRED)
        self.host_is(host_id='b52e', name='OpenRouter')
        sent = len(self.calls)
        asked = self.held(self.answer_params(task['id'], {}), (None, 'b52e', 'two'))
        self.assertIn('A model of this session: two on OpenRouter', self.words)
        self.assertEqual(len(self.calls), sent)
        self.answers.clear()
        self.assertEqual(self.taken(self.answer_params(task['id'], {}, agreed=asked))['status']['state'], rec.COMPLETED)
        self.assertGreater(len(self.calls), sent)
        self.assertCountEqual(self.sent_for(task), [KEPT, {**TWO, **AWAY_NOW}])
        self.ends(continue_params(self.db.runs.get_run(task['id'])['request'], task['id'], task['contextId'], 'Continue'))


class RoleAnswerTests(Answered, AgentCase):
    def open(self):
        self.kit['kit_roled'] = self.__dict__.setdefault('roled', Roled())
        return super().open()

    def test_a_role_s_model_chosen_is_asked_about_and_the_question_closed_is_not(self):
        for given in ({**TWO, 'remember': 'run'}, None):
            with self.subTest(given=given):
                self.host_is(NEAR)
                self.script = []
                task = self.run_agent([piece('Writing.', calls=[bare('kit_roled')]), done()])
                self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
                self.host_is()
                sent = len(self.calls)
                if given is None:
                    self.assertIn(self.taken(self.answer_params(task['id'], None))['status']['state'], rec.TERMINAL)
                    self.assertEqual(len(self.calls), sent)
                    continue
                host = self.sent_for(task)[0]
                asked = self.held(self.answer_params(task['id'], given), (None, host['hostId'], host['model']))
                self.script = [answering(piece('Written.'), done())]
                self.assertEqual(self.taken(self.answer_params(task['id'], given, agreed=asked))['status']['state'], rec.COMPLETED)
                self.assertEqual(len(self.calls), sent + 1)


class RecipeAnswerTests(Answered, RecipeCase):
    def test_a_refused_step_ends_the_recipe_with_no_question(self):
        self.engine.set_setting({'key': 'approval.read', 'value': 'always'})
        document = steps(('kit_read', {'key': 'a'}), ('generate_text', {'prompt': 'Hi', 'model': {'host': 'OpenRouter', 'name': 'two'}}))
        for given in ('reject_once', None):
            with self.subTest(given=given):
                self.host_is(NEAR, host_id='b52e', name='OpenRouter')
                task = self.ends(recipe_params(document=document))
                self.assertIn(task['status']['state'], rec.WAITING)
                self.host_is(host_id='b52e', name='OpenRouter')
                self.assertIn(self.taken(self.answer_params(task['id'], given))['status']['state'], rec.TERMINAL)
                self.assertEqual((self.hosts, self.kit['kit_read'].calls), ([], []))

    def test_a_model_a_later_step_names_is_asked_about_before_the_step_that_waits_runs(self):
        self.engine.set_setting({'key': 'approval.read', 'value': 'always'})
        document = steps(('kit_read', {'key': 'a'}), ('generate_text', {'prompt': 'Hi', 'model': {'host': 'OpenRouter', 'name': 'two'}}))
        task = self.ends(recipe_params(document=document))
        self.assertIn(task['status']['state'], rec.WAITING)
        self.host_is(host_id='b52e', name='OpenRouter')
        asked = self.held(self.answer_params(task['id']), (None, 'b52e', 'two'))
        self.assertIn('A model the recipe names: two on OpenRouter', self.words)
        self.assertEqual(self.kit['kit_read'].calls, [])
        self.script = [answering(piece('Hello.'), done())]
        self.assertIn(self.taken(self.answer_params(task['id'], agreed=asked))['status']['state'], rec.WAITING)  # for the step that asks it
        self.assertEqual(self.taken(self.answer_params(task['id']))['status']['state'], rec.COMPLETED)
        self.assertEqual((self.hosts, len(self.kit['kit_read'].calls)), ([FAR], 1))


engine_modes.over_socket(globals(), test_engine.EngineCase, {})

if __name__ == '__main__':
    unittest.main()
