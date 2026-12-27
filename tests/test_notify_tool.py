"""`notify` (`tools.notify`, WP-372): what a message's notice says and that it can be no other notice; how often a run may send
one, across a restart too; what the agent is told of each; who sends it, a window or the daemon, and who has the tool. No
notification is sent and no bus is reached: the windows and the daemon's sender are the test's own functions. The window's
part is in test_window_notices.py, the daemon's on a private bus in test_daemon.py."""
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import test_agent_loop as loop_tests
import test_mcp_agent_runs
from mcp_client import FIRST, SECOND
from src import notifications, tool_run
from src.engine import events as ev
from src.engine import messages, own
from src.engine import records as rec
from src.engine.calls import _change
from src.engine.names import CLIENT_KINDS
from src.settings_registry import (NOTIFY_AGENT_MESSAGE, NOTIFY_APPROVAL, NOTIFY_REPLY_FINISHED, NOTIFY_RUN_FINISHED,
                                   default_registry)
from src.tools import notify
from src.tools.types import NOTIFY
from test_agent_subagents import SubagentCase, spawn, wait
from test_chat_run import LoopCase, call, done, piece

WAIT = 15


def offered(kwargs) -> list:
    return [tool['function']['name'] for tool in kwargs.get('tools') or ()]


def told(message='The tests pass.', **more) -> list:
    """A reply that calls `notify`."""
    return [piece(calls=[call(NOTIFY, message=message, **more)]), done()]


class WordTests(unittest.TestCase):
    def made(self, *args, **named):
        return notifications.message_notice('run', 1, 'session', *args, **named)

    def test_the_title_names_the_agent_and_the_body_is_the_message_cleaned_and_cut(self):
        notice = self.made('Reviewer', 'The tests pass.', 'Tests')
        self.assertEqual((notice.id, notice.title, notice.body, notice.session_id, notice.button),
                         ('message-run-1', 'Reviewer: Tests', 'The tests pass.', 'session', True))
        for title in (None, '', ' \n '):
            self.assertEqual(self.made('Reviewer', 'x', title).title, 'Message from Reviewer')
        self.assertEqual(self.made('', 'x').title, 'Message from An Agent')
        cleaned = self.made('A\u202eB', 'one\n\ttwo \x07' + 'x' * 300, 'T\u2066\nU')
        self.assertEqual(cleaned.title, 'A\ufffdB: T\ufffd U')
        self.assertTrue(cleaned.body.startswith('one two \ufffdxxx'))
        self.assertEqual((len(cleaned.body), cleaned.body[-1]), (notifications.BODY, '…'))

    def test_no_message_equals_a_question_s_or_a_finished_run_s_notice_in_title_or_id(self):
        def question(client=None):
            return notifications.question_notice(notifications.Question('run', 'session', 1, 'Q', 'tab', False,
                                                                        started_for=client))
        others = [question()]
        for kind in ('agent', 'chat'):
            for state in (rec.COMPLETED, rec.FAILED):
                row = {'id': 'run', 'state': state, 'kind': kind, 'session_id': 'session'}
                others += [notifications.finished_notice(row, 'T', alone) for alone in (False, True)]
        titles = {notice.title for notice in others}
        self.assertEqual(len(titles), 7)
        words = [*titles, 'asks', 'Reviewer asks', 'Reviewer: Writer asks', 'x\nasks']
        for agent in ('Claude', 'Claude: Reviewer', *titles):
            for word in words:
                notice = self.made(agent, word, word)
                self.assertNotIn(notice.title, titles)
                self.assertNotIn(notice.id, {other.id for other in others})
                # The question asked for a client is `{client}: {agent} asks`, whatever the two are called.
                for at in range(len(notice.title)):
                    if notice.title[at:at + 2] == ': ' and notice.title.endswith(' asks'):
                        client, agent_ = notice.title[:at], notice.title[at + 2:-len(' asks')]
                        self.assertNotEqual(question((client, agent_)).title, notice.title)
        self.assertEqual(self.made('Claude', 'x', 'Reviewer asks').title, 'Message from Claude')
        self.assertEqual(self.made('Claude', 'x', 'Nobody asks why').title, 'Claude: Nobody asks why')

    def test_the_engine_waits_for_a_window_as_long_as_it_waits_to_learn_that_a_question_was_told(self):
        self.assertEqual(messages.TELL_SECONDS, notifications.TOLD_SECONDS)

    def test_a_message_is_told_to_a_window_s_connections_alone(self):
        item = {'method': own.MESSAGE, 'params': {'noticeId': 'message-run-1', 'title': 'T', 'body': 'B', 'contextId': 'c'}}
        heard = []
        for kind in CLIENT_KINDS:
            _change(SimpleNamespace(kind=kind, marked=False), lambda method, _params, kind=kind: heard.append((kind, method)), item)
        self.assertEqual(heard, [('window', own.MESSAGE)])

    def test_the_switch_is_on_to_begin_with_and_an_import_sets_it_at_once(self):
        found = default_registry().get(NOTIFY_AGENT_MESSAGE)
        self.assertEqual((found.key, found.default, found.imports, found.shown, found.group.id),
                         ('notify.agent_message', True, 'apply', True, 'notifications'))


class Sending:
    """The daemon's sender is `self.shown`, which takes every notice; `self.clock` is what the tool reads the time from."""

    def setUp(self):
        super().setUp()
        self.shown: list = []
        self.answers = True
        self.hook()
        self.clock = 1_000_000.0
        clock = patch.object(notify, 'time', SimpleNamespace(time=lambda: self.clock))
        clock.start()
        self.addCleanup(clock.stop)

    def hook(self):
        self.runtime.engine.messenger = lambda notice: self.shown.append(notice) or self.answers

    def given(self, task) -> list:
        """What the model read of each call of `notify`."""
        starts = self.starts(task['id'])
        return [event['content'] for event in self.stored_of(task['id'], ev.TOOL_CALL_RESULT)
                if starts[event['toolCallId']]['toolCallName'] == NOTIFY]


class AgentTests(Sending, loop_tests.AgentCase):
    def after(self, seconds, *chunks):
        """A reply given once the tool's clock has gone on by `seconds`."""
        def reply(kwargs):
            self.clock += seconds
            return iter(chunks)
        return reply

    def go(self, *replies, **fields):
        self.script += list(replies)
        return self.run_agent([piece('Done.'), done()], **fields)

    def test_with_no_window_the_daemon_sends_it_and_the_agent_is_told_so_and_goes_on(self):
        for key in (NOTIFY_APPROVAL, NOTIFY_RUN_FINISHED, NOTIFY_REPLY_FINISHED):
            self.db.settings.set(key, False)  # the other switches mean what they mean
        task = self.run_agent(told(title='Tests'), [piece('Done.'), done()], prompt='Run the tests.')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertIn(NOTIFY, offered(self.calls[0]))
        notice, = self.shown
        self.assertEqual((notice.id, notice.title, notice.body, notice.session_id, notice.button),
                         (f'message-{task["id"]}-1', 'Run the tests.: Tests', 'The tests pass.', task['contextId'], True))
        self.assertEqual(self.given(task), ['The notification was sent. Whether the user has read it is not known.'])
        self.assertEqual(self.calls[-1]['messages'][-1]['content'], notify.WAS_SENT)
        self.assertEqual(self.ended(task['id']), [(NOTIFY, 'ok', None)])

    def test_it_goes_by_the_saved_agent_s_name(self):
        first = self.run_agent([piece('Hello.'), done()])
        self.engine.update_session({'contextId': first['contextId'], 'settingsChange': {
            'agent': {'id': 'a1', 'name': 'Reviewer', 'updatedAt': '2026-01-01T00:00:00Z'}}})
        self.run_agent(told(), [piece('Done.'), done()], context_id=first['contextId'])
        self.assertEqual(self.shown[0].title, 'Message from Reviewer')

    def test_with_no_service_the_agent_is_told_and_it_counts_as_none_sent(self):
        self.answers = False
        task = self.run_agent(told(), told(), [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.given(task), [
            'No notification was sent: this computer has no notification service Tureen can use.'] * 2)
        self.runtime.engine.messenger = None  # no daemon around the engine
        self.assertEqual(self.given(self.run_agent(told(), [piece('Done.'), done()])), [notify.NO_SERVICE])

    def test_one_within_thirty_seconds_is_refused_in_one_reply_and_in_the_next(self):
        both = [piece(calls=[call(NOTIFY, message='One.'), call(NOTIFY, message='Two.')]), done()]
        task = self.go(self.after(0, *both), self.after(29, *told('Three.')), self.after(1, *told('Four.')))
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        soon = 'No notification was sent: one was sent less than 30 seconds ago. Go on with the work.'
        self.assertEqual(self.given(task), [notify.WAS_SENT, soon, soon, notify.WAS_SENT])
        self.assertEqual([notice.body for notice in self.shown], ['One.', 'Four.'])
        self.assertEqual([notice.id[-2:] for notice in self.shown], ['-1', '-2'])

    def test_the_eleventh_is_refused_and_the_run_still_ends_well(self):
        task = self.go(*(self.after(31, *told(f'Number {number}.')) for number in range(1, 12)))
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.given(task), [notify.WAS_SENT] * 10 + [
            'No notification was sent: this run has sent its ten. Go on with the work.'])
        self.assertEqual(len(self.shown), 10)

    def test_the_count_goes_on_in_a_run_taken_up_after_a_restart(self):
        with patch.object(notify, 'MOST', 2):
            task = self.run_agent(told('One.'), [piece(calls=[call('kit_network', url='https://example.org')]), done()])
            self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
            self.restart()
            self.hook()
            self.script += [self.after(1, *told('Soon.')), self.after(31, *told('Two.')), self.after(31, *told('Three.')),
                            self.after(0, piece('Done.'), done())]
            task = self.respond(task['id'], 'allow_once')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.given(task), [notify.WAS_SENT, notify.TOO_SOON, notify.WAS_SENT, notify.TOO_MANY])
        self.assertEqual([notice.id[-2:] for notice in self.shown], ['-1', '-2'])

    def test_switched_off_it_is_in_no_request_and_a_call_of_it_is_of_an_unknown_tool(self):
        self.db.settings.set(NOTIFY_AGENT_MESSAGE, False)
        for tools in (None, [NOTIFY, 'kit_read']):
            task = self.run_agent(told(), [piece('Done.'), done()], **({'tools': tools} if tools else {}))
            self.assertEqual(task['status']['state'], rec.COMPLETED)
            self.assertNotIn(NOTIFY, offered(self.calls[-1]))
            self.assertEqual(self.ended(task['id']), [(NOTIFY, 'invalid', 'unknown')])
        self.assertEqual(self.shown, [])

    def test_switched_off_as_the_run_works_the_next_call_is_refused(self):
        def off(kwargs):
            self.db.settings.set(NOTIFY_AGENT_MESSAGE, False)
            return iter(told())
        task = self.go(off)
        self.assertEqual((task['status']['state'], self.given(task), self.shown),
                         (rec.COMPLETED, ['Unknown tool: notify.'], []))

    def test_an_empty_message_is_refused_in_words(self):
        task = self.run_agent(told(' \n '), [piece('Done.'), done()])
        self.assertEqual((task['status']['state'], self.given(task), self.shown),
                         (rec.COMPLETED, ['The message is empty.'], []))

    def test_an_agent_that_names_its_tools_has_it_only_where_it_names_it(self):
        self.run_agent([piece('Done.'), done()], tools=['kit_read'])
        self.assertEqual(offered(self.calls[-1]), ['kit_read'])
        self.run_agent([piece('Done.'), done()], tools=['kit_read', NOTIFY])
        self.assertIn(NOTIFY, offered(self.calls[-1]))

    def test_a_command_s_agent_has_it_and_a_tool_called_by_itself_does_not(self):
        task = self.run_agent(told(), [piece('Done.'), done()], profile='cli')
        self.assertEqual((task['status']['state'], self.given(task)), (rec.COMPLETED, [notify.WAS_SENT]))
        task = self.sent(tool_run.send_params(NOTIFY, {'message': 'x'}), 'cli')
        task = self.reach(task['id'], *rec.TERMINAL)
        self.assertEqual(task['status']['state'], rec.FAILED)
        self.assertEqual(len(self.shown), 1)


class WindowTests(Sending, loop_tests.AgentCase):
    """`AgentTests`' run with a window attached, whose connection is a holder and whose listener is the test's."""

    def window(self, *outcomes):
        """Attach a window that answers each message with the next of `outcomes` (none for no answer); its holder, and
        the messages it heard."""
        engine, answers, heard = self.runtime.engine, list(outcomes), []
        holder = engine.holder('window')

        def deliver(item):
            if item['method'] != own.MESSAGE:
                return
            heard.append(item['params'])
            outcome = answers.pop(0) if answers else None
            if callable(outcome):
                outcome()
            elif outcome is not None:
                engine.answer_notice({'noticeId': item['params']['noticeId'], 'outcome': outcome})
        engine.listen_changes(deliver)
        return holder, heard

    def one(self):
        task = self.run_agent(told(title='Tests'), [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        said, = self.given(task)
        return task, said

    def test_a_window_attached_sends_it_and_the_daemon_does_not(self):
        _holder, heard = self.window('sent')
        task, said = self.one()
        self.assertEqual(said, notify.WAS_SENT)
        self.assertEqual(heard, [{'noticeId': f'message-{task["id"]}-1', 'title': 'Do it.: Tests',
                                  'body': 'The tests pass.', 'contextId': task['contextId']}])
        self.assertEqual(self.shown, [])

    def test_the_session_in_view_nothing_is_sent_and_none_is_counted(self):
        self.window('inView', 'sent')
        task = self.run_agent(told(), told(), [piece('Done.'), done()])
        self.assertEqual(self.given(task), ['No notification was sent: the user has this session in view and can read '
                                            'what you write here.', notify.WAS_SENT])
        self.assertEqual(self.shown, [])

    def test_a_window_that_can_send_none_leaves_it_to_the_daemon_and_another_window_s_word_stands(self):
        self.window('none')
        self.assertEqual((self.one()[1], len(self.shown)), (notify.WAS_SENT, 1))
        self.shown.clear()
        self.window('sent')  # two attached: the first says nothing this time
        self.assertEqual((self.one()[1], self.shown), (notify.WAS_SENT, []))

    def test_the_last_window_closing_before_it_answered_leaves_it_to_the_daemon(self):
        holders: list = []
        holder, heard = self.window(lambda: self.runtime.engine.let_go(holders[0]))
        holders.append(holder)
        started = time.monotonic()
        self.assertEqual((self.one()[1], len(heard), len(self.shown)), (notify.WAS_SENT, 1, 1))
        self.assertLess(time.monotonic() - started, messages.TELL_SECONDS)

    def test_a_window_that_never_answers_is_as_no_service(self):
        self.window()
        with patch.object(messages, 'TELL_SECONDS', 0.3):
            self.assertEqual((self.one()[1], self.shown), (notify.NO_SERVICE, []))
        self.assertEqual(self.runtime.engine._telling, {})
        # An answer that comes later changes nothing.
        self.assertEqual(self.runtime.engine.answer_notice({'noticeId': 'message-x-1', 'outcome': 'sent'}), {'taken': False})

    def test_a_stop_ends_the_wait(self):
        heard = threading.Event()
        self.window(heard.set)
        self.script += [lambda kwargs: iter(told())]
        task = self.sent(loop_tests.send_params('Go.', loop_tests.TARGET))
        self.assertTrue(heard.wait(WAIT))
        started = time.monotonic()
        self.engine.cancel_task({'id': task['id']})
        self.reach(task['id'], rec.CANCELED)
        self.assertLess(time.monotonic() - started, messages.TELL_SECONDS)
        self.assertEqual(self.shown, [])


class ChildTests(Sending, SubagentCase):
    def test_a_sub_agent_has_it_neither_by_default_nor_by_name(self):
        for number, more in enumerate(({}, {'tools': ['kit_read']}, {'tools': [NOTIFY, 'kit_read']})):
            task = f'Look {number}.'
            self.child(task, lambda kwargs: iter(told()), lambda kwargs: iter([piece('Looked.'), done()]))
            made = self.go([piece(calls=[spawn(task, name=f'a{number}', **more)]), done()],
                           [piece(calls=[wait(f'a{number}', seconds=30)]), done()], [piece('Done.'), done()],
                           tools=[NOTIFY, 'kit_read', 'spawn_agent', 'wait_agent'])
            self.assertEqual(made['status']['state'], rec.COMPLETED)
            self.assertIn(NOTIFY, offered(self.calls[-1]))
            for request in self.asked.get(task, ()):
                self.assertNotIn(NOTIFY, offered(request))
        # One that names it is told that its parent has no such tool to hand down, and is never begun.
        self.assertEqual(set(self.asked), {'Look 0.', 'Look 1.'})
        self.assertEqual(self.shown, [])


class ChatTests(Sending, LoopCase):
    def test_a_chat_is_not_offered_it_and_one_that_names_it_is_refused(self):
        self.assertNotIn(NOTIFY, [tool['name'] for tool in self.engine.list_tools({})['tools']])
        task = self.turn(told(), [piece('No.'), done()], names=[NOTIFY])
        self.assertEqual((task['status']['state'], self.calls, self.shown), (rec.REJECTED, [], []))


class OutsideClient(Sending):
    def test_it_is_neither_a_client_s_nor_its_agent_s(self):
        client = self.client()
        self.assertNotIn(NOTIFY, self.names(client))
        self.allow(self.agent(), self.agent('Named', tools=[NOTIFY, 'list_models']))
        for name in ('Reviewer', 'Named'):
            with self.subTest(agent=name):
                self.script += [lambda kwargs: iter(told()), test_mcp_agent_runs.answers('Done.')]
                self.assertFalse(self.run_it(client, agent=name)['isError'])
                self.assertNotIn(NOTIFY, offered(self.calls[-1]))
                self.assertIn('Unknown tool', self.calls[-1]['messages'][-1]['content'])
        self.assertEqual(self.shown, [])


class FirstClientTests(OutsideClient, test_mcp_agent_runs.Case):
    FORM = FIRST


class SecondClientTests(OutsideClient, test_mcp_agent_runs.Case):
    FORM = SECOND


if __name__ == '__main__':
    unittest.main()
