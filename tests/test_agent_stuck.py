"""An agent's run that is stuck, steered or paused (WP-101), without widgets: the four rules read from the log, each
stopping a run and none stopping one just under it; the warning given once, across a restart; a message sent to a
working run taken at the next safe point; a pause taken at the end of a step, and carried on across a restart."""
import json
import threading
import unittest
import uuid

import engine_modes
import test_engine
from engine_kind import WAIT
from src.agent import stuck, subagents
from src.agent.loop import AgentKind, send_params
from src.engine import events as ev
from src.engine import records as rec
from test_agent_loop import TARGET, TURNS, AgentCase
from test_chat_run import answering, bare, call, done, piece


def gated(entered, go, *chunks):
    """A reply that says it has been asked, waits to be let go, then gives `chunks`."""
    def chat(kwargs):
        entered.set()
        if not go.wait(WAIT):
            raise AssertionError('The reply was never let go')
        yield from chunks
    return chat


def reasoned():
    return [piece(thinking='Hmm.'), done()]


def empty():
    return [done()]


def calling(*calls, text=''):
    return [piece(text, calls=list(calls)), done()]


class StuckCase(AgentCase):
    def figures(self, task_id):
        return self.ours(self.closing(task_id))

    def warned(self, index):
        """Whether request `index` was sent the warning."""
        return stuck.WARNING in json.dumps(self.calls[index]['messages'])

    def steer(self, task_id, text):
        message = rec.message(str(uuid.uuid4()), rec.ROLE_USER, [rec.text_part(text)], task_id=task_id)
        return self.engine.send(rec.send_params(message))

    def carry_on(self, task_id, status=ev.RESOLVED):
        """Answer the run's pause."""
        item, = self.closing(task_id)['outcome']['interrupts']
        self.assertEqual(item['reason'], ev.PAUSED)
        self.engine.send(test_engine.answer(task_id, [ev.resume_entry(item['id'], status)],
                                            int(self.task(task_id)['generation'])))
        return self.reach(task_id, *rec.TERMINAL, *rec.WAITING)

    def started_steps(self, task_id):
        return [name for kind, name in self.steps(task_id) if kind == ev.STEP_STARTED]


class RuleTests(unittest.TestCase):
    """The rules on a log made by hand."""

    @staticmethod
    def log(*moves):
        """A run's log: the task, then for each move a reply, and its call and result when it has one: (name,
        arguments, result content, ending)."""
        events = [ev.text_message_start('task', 'user'), ev.text_message_end('task')]
        for number, move in enumerate(moves):
            reply = f'reply{number}'
            events += [ev.text_message_start(reply), ev.text_message_end(reply, metadata=ev.tureen_metadata(status='complete'))]
            if move is None:
                continue
            name, arguments, content, ending = move
            call_id = f'call{number}'
            events += [ev.tool_call_start(call_id, name, reply, metadata=ev.tureen_metadata(
                call={'function': {'name': name, 'arguments': arguments}})), ev.tool_call_end(call_id),
                ev.tool_call_result(f'result{number}', call_id, content, metadata=ev.tureen_metadata(ending=ending))]
        return list(enumerate(events))

    def test_the_same_call_is_its_name_and_its_arguments_in_any_order(self):
        made = [('kit_read', {'a': 1, 'b': 2}, 'x', 'ok'), ('kit_read', '{"b": 2, "a": 1}', 'x', 'ok')] * 2
        self.assertEqual(stuck.stuck(self.log(*made)), stuck.REPEATED_CALL)
        made[3] = ('kit_read', {'a': 1, 'b': 3}, 'x', 'ok')
        self.assertIsNone(stuck.stuck(self.log(*made)))

    def test_a_message_from_the_user_begins_the_moves_again(self):
        same = ('kit_read', {'a': 1}, 'x', 'ok')
        made = self.log(same, same, same)
        made += [(9, ev.text_message_start('steer', 'user')), (10, ev.text_message_end('steer'))]
        made += [(11 + index, event) for index, (_s, event) in enumerate(self.log(same)[2:])]
        self.assertIsNone(stuck.stuck(made))

    def test_a_message_telling_that_a_sub_agent_ended_begins_nothing_again(self):
        """WP-258: the run's words telling the parent a sub-agent ended (`subagents.TOLD`) are no message from the
        user: the moves before it count, and a warning due after it is sent."""
        failing = ('kit_read', {'a': 1}, 'No such key.', 'error')
        for mark, due in ((ev.tureen_metadata(**{subagents.TOLD: 'child'}), 'call2'), (None, None)):
            with self.subTest(told=mark is not None):
                made = self.log(failing, failing, failing)
                made += [(9, ev.text_message_start('between', 'user', metadata=mark)), (10, ev.text_message_end('between'))]
                self.assertEqual(stuck.warning_due(made), due)
                made += [(11 + index, event) for index, (_s, event) in enumerate(self.log(failing)[2:])]
                self.assertEqual(stuck.stuck(made), stuck.REPEATED_ERROR if mark else None)

    def test_only_the_last_twenty_moves_are_looked_at(self):
        # Two calls taking turns, two replies with no call between each: the first call is the twenty-second move
        # back, and out of sight; with one such reply fewer it is the twenty-first, and the six are seen.
        one, other = ('kit_read', {'a': 1}, 'x', 'ok'), ('kit_read', {'b': 1}, 'y', 'ok')
        moves = [one, None, None, other, None, None, one, None, None, other, None, None, one, None, None, other]
        self.assertIsNone(stuck.stuck(self.log(*moves)))
        del moves[1]
        self.assertEqual(stuck.stuck(self.log(*moves)), stuck.ALTERNATING)


    def test_a_recipe_s_check_is_no_move_and_its_answer_is_no_monologue(self):
        """WP-231: the call Tureen makes after an answer, marked `check`, is no call of the model's: four failing
        with the same result are no repeated error, and the answers they follow, each having called it, are no
        replies with no call."""
        events = [ev.text_message_start('task', 'user'), ev.text_message_end('task')]
        for number in range(4):
            reply, call_id = f'reply{number}', f'check{number}'
            events += [ev.text_message_start(reply), ev.text_message_end(reply, metadata=ev.tureen_metadata(
                status='complete')), ev.tool_call_start(call_id, 'shell', reply, metadata=ev.tureen_metadata(check=True)),
                ev.tool_call_end(call_id), ev.tool_call_result(f'result{number}', call_id, 'Exit code 1.',
                                                              metadata=ev.tureen_metadata(ending='error'))]
        self.assertIsNone(stuck.stuck(list(enumerate(events))))
        self.assertIsNone(stuck.warning_due(list(enumerate(events))))

    def test_the_host_s_searches_and_the_permit_are_no_moves(self):
        """WP-254: four searches a model's host made for a reply, the same with the same result, are no repeated call, and
        the run's permit is no call either; unmarked, the same four would be."""
        def made(marked):
            events = [ev.text_message_start('task', 'user'), ev.text_message_end('task'),
                      ev.tool_call_start('permit', 'web_search', None,
                                         metadata=ev.tureen_metadata(permit=True) if marked else None),
                      ev.tool_call_end('permit'),
                      ev.tool_call_result('r-permit', 'permit', 'Found.', metadata=ev.tureen_metadata(ending='ok'))]
            events += [ev.text_message_start('reply'), ev.text_message_end('reply', metadata=ev.tureen_metadata(
                status='complete'))]
            for number in range(4):  # one reply's searches, written after it
                call_id = f'search{number}'
                events += [ev.tool_call_start(call_id, 'web_search', 'reply', metadata=ev.tureen_metadata(
                    hosted=True) if marked else None), ev.tool_call_end(call_id),
                    ev.tool_call_result(f'result{number}', call_id, 'Found.', metadata=ev.tureen_metadata(ending='ok'))]
            return list(enumerate(events))
        self.assertIsNone(stuck.stuck(made(True)))
        self.assertEqual(stuck.stuck(made(False)), stuck.REPEATED_CALL)


class StuckTests(StuckCase):
    def test_the_same_call_and_result_four_times_stops_the_run_with_the_last_reply(self):
        task = self.run_agent(*[calling(call('kit_read', key='a'), text=f'Looking {n}.') for n in range(1, 5)])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.calls), 4)
        figures = self.figures(task['id'])
        self.assertEqual((figures['stuck'], figures['note']),
                         ('repeated_call', 'Stopped: the same tool call gave the same result four times running.'))
        self.assertNotIn('limit', figures)
        self.assertEqual(self.answer_text(task['id']), [rec.text_part('Looking 4.')])
        self.assertEqual(self.started_steps(task['id']), ['turn 1', 'turn 2', 'turn 3', 'turn 4'])
        self.assertWellFormed(task['id'])

    def test_three_times_or_a_fourth_that_differs_is_not_stuck(self):
        same, answer = calling(call('kit_read', key='a')), [piece('Done.'), done()]
        for replies in ([same, same, same, answer], [same, same, same, calling(call('kit_read', key='b')), answer]):
            with self.subTest(replies=len(replies)):
                self.calls.clear()
                task = self.run_agent(*replies)
                self.assertEqual(len(self.calls), len(replies))
                self.assertEqual(task['status']['state'], rec.COMPLETED)
                self.assertNotIn('stuck', self.figures(task['id']))
                self.assertEqual(self.answer_text(task['id']), [rec.text_part('Done.')])

    def test_the_same_error_is_warned_of_once_at_the_third_and_stops_at_the_fourth(self):
        failing = calling(bare('kit_raise'))
        task = self.run_agent(failing, failing, failing, failing)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.calls), 4)
        self.assertEqual([self.warned(index) for index in range(4)], [False, False, False, True])
        figures = self.figures(task['id'])
        self.assertEqual((figures['stuck'], figures['note']),
                         ('repeated_error', 'Stopped: the same tool call failed the same way four times running.'))
        # Sent as the nudge is: a note after the third result, which the log marks on the reply it was sent for.
        self.assertEqual(self.calls[3]['messages'][-1], {'role': 'user', 'content': stuck.WARNING})
        marks = [self.ours(event).get(stuck.WARNED) for event in self.stored_of(task['id'], ev.TEXT_MESSAGE_END)]
        self.assertEqual([mark is not None for mark in marks], [False, False, False, True])
        self.assertWellFormed(task['id'])

    def test_three_errors_warn_once_and_do_not_stop(self):
        failing = calling(bare('kit_raise'))
        task = self.run_agent(failing, failing, failing, reasoned(), [piece('I give up.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.calls), 5)
        # Given once, and kept in its place in every later request (WP-243): after the third result.
        self.assertEqual([self.warned(index) for index in range(5)], [False, False, False, True, True])
        self.assertEqual(self.calls[4]['messages'][:len(self.calls[3]['messages'])], self.calls[3]['messages'])
        marks = [self.ours(event).get(stuck.WARNED) for event in self.stored_of(task['id'], ev.TEXT_MESSAGE_END)]
        self.assertEqual([mark is not None for mark in marks], [False, False, False, True, False])
        self.assertNotIn('stuck', self.figures(task['id']))

    def test_the_warning_is_not_given_again_after_a_restart(self):
        self.db.settings.set(TURNS, 4)
        failing = calling(bare('kit_raise'))
        task = self.run_agent(failing, failing, failing, reasoned())
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        self.assertEqual([self.warned(index) for index in range(4)], [False, False, False, True])
        self.restart()
        self.script.append(answering(piece('I give up.'), done()))
        task = self.respond(task['id'], 'limit_raise')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.calls), 5)
        # Not given again, and still in its place, read from the log after the restart (WP-243).
        self.assertEqual(self.calls[4]['messages'][:len(self.calls[3]['messages'])], self.calls[3]['messages'])
        marks = [self.ours(event).get(stuck.WARNED) for event in self.stored_of(task['id'], ev.TEXT_MESSAGE_END)]
        self.assertEqual([mark is not None for mark in marks], [False, False, False, True, False])
        self.assertEqual(self.answer_text(task['id']), [rec.text_part('I give up.')])

    def test_three_replies_with_no_call_stop_the_run(self):
        # Reasoning alone, then nothing, then reasoning alone: each asked again once by the small-model rules.
        task = self.run_agent(reasoned(), empty(), reasoned())
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.calls), 3)
        figures = self.figures(task['id'])
        self.assertEqual((figures['stuck'], figures['note']),
                         ('monologue', 'Stopped: three replies in a row called no tool and gave no answer.'))
        self.assertWellFormed(task['id'])

    def test_two_replies_with_no_call_then_an_answer_is_not_stuck(self):
        task = self.run_agent(reasoned(), empty(), [piece('Answered.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertNotIn('stuck', self.figures(task['id']))
        self.assertEqual(self.answer_text(task['id']), [rec.text_part('Answered.')])

    def test_a_message_from_the_user_begins_the_count_again(self):
        entered, go = threading.Event(), threading.Event()
        self.script += [answering(*reasoned()), answering(*empty()), gated(entered, go, *reasoned()),
                        answering(*empty()), answering(piece('Answered, about winter.'), done())]
        task = self.sent(send_params('Do it.', TARGET))
        self.assertTrue(entered.wait(WAIT))
        self.steer(task['id'], 'Think about winter.')
        go.set()
        task = self.reach(task['id'], *rec.TERMINAL)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.calls), 5)
        self.assertNotIn('stuck', self.figures(task['id']))
        self.assertIn({'role': 'user', 'content': 'Think about winter.'}, self.calls[3]['messages'])
        self.assertEqual(self.answer_text(task['id']), [rec.text_part('Answered, about winter.')])

    def test_two_calls_taking_turns_six_times_stop_the_run(self):
        one, other = calling(call('kit_read', key='a')), calling(call('kit_read', key='b'))
        task = self.run_agent(one, other, one, other, one, other)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.calls), 6)
        figures = self.figures(task['id'])
        self.assertEqual((figures['stuck'], figures['note']),
                         ('alternating', 'Stopped: two tool calls took turns six times, with the same results.'))
        self.assertWellFormed(task['id'])

    def test_a_stuck_run_whose_last_replies_only_called_answers_with_the_last_that_said_something(self):
        one, other = calling(call('kit_read', key='a')), calling(call('kit_read', key='b'))
        task = self.run_agent(calling(call('kit_read', key='a'), text='Reading both.'), other, one, other, one, other)
        self.assertEqual(self.figures(task['id'])['stuck'], 'alternating')
        self.assertEqual(self.answer_text(task['id']), [rec.text_part('Reading both.')])

    def test_a_stuck_run_in_which_no_reply_said_anything_answers_empty(self):
        one, other = calling(call('kit_read', key='a')), calling(call('kit_read', key='b'))
        task = self.run_agent(one, other, one, other, one, other)
        self.assertEqual(self.figures(task['id'])['stuck'], 'alternating')
        self.assertEqual(self.answer_text(task['id']), [rec.text_part('')])

    def test_five_turns_taken_is_not_stuck(self):
        one, other = calling(call('kit_read', key='a')), calling(call('kit_read', key='b'))
        task = self.run_agent(one, other, one, other, one, [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.calls), 6)
        self.assertNotIn('stuck', self.figures(task['id']))

    def test_a_stuck_run_is_found_from_the_log_across_a_restart(self):
        self.db.settings.set(TURNS, 3)
        same = calling(call('kit_read', key='a'))
        task = self.run_agent(same, same, same)
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        self.restart()
        self.script.append(answering(*same))
        task = self.respond(task['id'], 'limit_raise')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.calls), 4)
        self.assertEqual(self.figures(task['id'])['stuck'], 'repeated_call')


class SteeringTests(StuckCase):
    def test_the_kind_takes_messages_and_pauses(self):
        self.assertEqual((AgentKind.steerable, AgentKind.pausable), (True, True))

    def test_a_message_sent_during_a_turn_is_in_the_next_request_after_the_results(self):
        entered, go = threading.Event(), threading.Event()
        self.script += [gated(entered, go, *calling(call('kit_read', key='a'))), answering(piece('Read both.'), done())]
        task = self.sent(send_params('Do it.', TARGET))
        self.assertTrue(entered.wait(WAIT))
        self.steer(task['id'], 'Read b as well.')
        go.set()
        task = self.reach(task['id'], *rec.TERMINAL)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual([message['role'] for message in self.calls[1]['messages'][1:]],
                         ['user', 'assistant', 'tool', 'user'])
        self.assertEqual(self.calls[1]['messages'][-1], {'role': 'user', 'content': 'Read b as well.'})
        # Written where it was taken: after the round's result, before the next turn's step, in no step.
        events = [event for _s, event in self.stored(task['id'])]
        taken = next(index for index, event in enumerate(events)
                     if event['type'] == ev.TEXT_MESSAGE_START and event['role'] == 'user' and index > 0)
        result = next(index for index, event in enumerate(events) if event['type'] == ev.TOOL_CALL_RESULT)
        second = next(index for index, event in enumerate(events)
                      if event['type'] == ev.STEP_STARTED and event['stepName'] == 'turn 2')
        self.assertLess(result, taken)
        self.assertLess(taken, second)
        self.assertEqual((events[taken - 1]['type'], events[taken - 1]['stepName']), (ev.STEP_FINISHED, 'turn 1'))
        self.assertWellFormed(task['id'])

    def test_a_message_sent_as_the_answer_is_said_gets_another_turn(self):
        entered, go = threading.Event(), threading.Event()
        self.script += [gated(entered, go, piece('Done.'), done()), answering(piece('Done, in French too.'), done())]
        task = self.sent(send_params('Do it.', TARGET))
        self.assertTrue(entered.wait(WAIT))
        self.steer(task['id'], 'In French too.')
        go.set()
        task = self.reach(task['id'], *rec.TERMINAL)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.calls[1]['messages'][-2:], [{'role': 'assistant', 'content': 'Done.'},
                                                           {'role': 'user', 'content': 'In French too.'}])
        self.assertEqual(self.answer_text(task['id']), [rec.text_part('Done, in French too.')])
        self.assertEqual(self.started_steps(task['id']), ['turn 1', 'turn 2'])

    def test_a_message_sent_as_a_round_asks_is_in_the_log_and_the_next_stretch_has_it(self):
        entered, go = threading.Event(), threading.Event()
        self.script.append(gated(entered, go, *calling(call('kit_network', url='https://example.org'))))
        task = self.sent(send_params('Do it.', TARGET))
        self.assertTrue(entered.wait(WAIT))
        self.steer(task['id'], 'Only that page.')
        go.set()
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        self.assertIn('Only that page.', [fields.get('text') for fields in self.messages(task['id'])])
        self.script.append(answering(piece('Fetched.'), done()))
        task = self.respond(task['id'], 'allow_once')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.calls[1]['messages'][-1], {'role': 'user', 'content': 'Only that page.'})


class PauseTests(StuckCase):
    def test_a_pause_during_a_round_stops_after_its_step_and_carries_on_after_a_restart(self):
        held = self.kit['kit_wait']
        self.script.append(answering(*calling(bare('kit_wait'), text='Waiting.')))
        task = self.sent(send_params('Do it.', TARGET))
        self.assertTrue(held.reached.wait(WAIT))
        self.assertEqual(self.engine.pause({'taskId': task['id']}), {})
        held.release()
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        self.assertEqual(task['status']['message']['parts'][0]['text'], 'Paused')
        # The round was finished, and its step: the call has its result, and no second turn began.
        self.assertEqual(self.ended(task['id']), [('kit_wait', 'ok', None)])
        self.assertEqual(self.steps(task['id']), [(ev.STEP_STARTED, 'turn 1'), (ev.STEP_FINISHED, 'turn 1')])
        self.assertEqual(len(self.calls), 1)
        item, = self.closing(task['id'])['outcome']['interrupts']
        self.assertEqual((item['reason'], item.get('expiresAt')), (ev.PAUSED, None))
        self.restart()
        self.assertEqual(self.state(task['id']), rec.INPUT_REQUIRED)
        self.script.append(answering(piece('Done waiting.'), done()))
        task = self.carry_on(task['id'])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.calls[1]['messages'][-1]['role'], 'tool')
        self.assertEqual(self.calls[1]['messages'][1:-1], self.calls[0]['messages'][1:] + [
            {'role': 'assistant', 'content': 'Waiting.', 'tool_calls': [bare('kit_wait')]}])
        self.assertEqual(self.started_steps(task['id']), ['turn 1', 'turn 2'])
        self.assertEqual(self.answer_text(task['id']), [rec.text_part('Done waiting.')])
        self.assertWellFormed(task['id'])

    def test_a_pause_during_a_request_waits_for_the_turn_and_a_message_sent_with_it_is_kept(self):
        entered, go = threading.Event(), threading.Event()
        self.script.append(gated(entered, go, *calling(call('kit_read', key='a'))))
        task = self.sent(send_params('Do it.', TARGET))
        self.assertTrue(entered.wait(WAIT))
        self.steer(task['id'], 'Then read b.')
        self.engine.pause({'taskId': task['id']})
        go.set()
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        self.assertEqual(self.kit['kit_read'].calls, [{'key': 'a'}])
        self.assertIn('Then read b.', [fields.get('text') for fields in self.messages(task['id'])])
        self.script.append(answering(piece('Both.'), done()))
        task = self.carry_on(task['id'])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.calls[1]['messages'][-1], {'role': 'user', 'content': 'Then read b.'})

    def test_an_answer_that_walks_away_from_a_pause_stops_the_run(self):
        entered, go = threading.Event(), threading.Event()
        self.script.append(gated(entered, go, *calling(call('kit_read', key='a'))))
        task = self.sent(send_params('Do it.', TARGET))
        self.assertTrue(entered.wait(WAIT))
        self.engine.pause({'taskId': task['id']})
        go.set()
        self.reach(task['id'], rec.INPUT_REQUIRED)
        task = self.carry_on(task['id'], ev.CANCELLED)
        self.assertEqual(task['status']['state'], rec.CANCELED)
        self.assertEqual(len(self.calls), 1)
        self.assertWellFormed(task['id'])


# The tests that cannot apply over the socket: the mark in each one's source, and why (see `engine_modes`).
EXCLUDED: dict = {}
engine_modes.over_socket(globals(), test_engine.EngineCase, EXCLUDED)


if __name__ == '__main__':
    unittest.main()
