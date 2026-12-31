"""The WebSockets that runs on a ChatGPT plan keep (`src/chatgpt_lines.py`): the real engine, sign-ins and sockets, and a
server of the test's own on this computer in OpenAI's place. What goes over HTTP is answered by `Script`."""
import json
import logging
import queue
import threading
import time
from functools import partial
from pathlib import Path
from unittest.mock import PropertyMock, patch

import gi

gi.require_version('Soup', '3.0')
from gi.repository import Gio, Soup

from engine_kind import WAIT, until
from host_kit import MemoryKeys
from src import chatgpt_lines
from src import chatgpt_reasons as reasons
from src.agent import loop, plan_first, request, subagents
from src.chat_run import edit_params, regenerate_params
from src.chatgpt_oauth import PLAN, Tokens
from src.chatgpt_records import Records, Registration
from src.engine import events as ev
from src.engine import plans
from src.engine import records as rec
from src.providers import PROVIDERS, ProviderError, RequestCancelled, Transport, chatgpt, openai_platform, sockets
from src.providers.transport import CONNECTION, STATUS, TIMEOUT
from src.records import ModelTarget, RequestSettings, ViewState, WireOptions
from src.settings_policy import PLAN_FIRST
from src.tools import host_search
from src.tools.questions import Question
from test_agent_loop import AgentCase
from test_chat_run import answering, done, piece
from test_chat_run import call as local_call
from test_chatgpt_provider import DELTA, FINISH, SECRET, SLUG, URL, USER
from test_chatgpt_tools import CITED, HOST, PHASE, REASON, SEARCH, TARGET, TOOLS, Script, call, events
from test_engine import answer
from test_recipe_run import prompted
from test_sockets import Bare, Server, threads

LOCAL = rec.target('a41d', 'one')
NEW = [f'opened: {reasons.NEW}']


def said(text):
    return [dict(DELTA, delta=text), FINISH]


def error(status, code, **fields):
    return [dict(type='error', status=status, error=dict(code=code, message='Private ' + SECRET, type='invalid', **fields))]


class Held:
    """A reply that begins with `text`, or with no event at all for None, and goes no further until `release`."""

    def __init__(self, server, text='hello'):
        self.server, self.text, self.begun, self.connection = server, text, threading.Event(), None

    def __call__(self, connection, _body):
        self.connection = connection
        if self.text is not None:
            connection.send_text(json.dumps(dict(DELTA, delta=self.text)))
        self.begun.set()

    def release(self):
        self.server.do(lambda: self.connection.send_text(json.dumps(FINISH)))


class Plan(Server):
    """Answers each `response.create` with the next of `replies` (a sub-agent's, told by its task, of `children`): events, or
    a function of the connection and the body. `seen` is each request with the number of its connection."""

    def __init__(self):
        self.replies, self.children, self.seen = [], {}, []
        super().__init__()
        self.answer = self.reply

    def reply(self, connection, text):
        body = json.loads(text)
        self.seen.append((self.connections.index(connection), body))
        replies = next((replies for task, replies in self.children.items()
                        if dict(role='user', content=task) in body['input']), self.replies)
        if not replies:
            return connection.close(Soup.WebsocketCloseCode.NORMAL, 'the test has no more replies')
        reply = replies.pop(0)
        if callable(reply):
            return reply(connection, body)
        for event in reply:
            connection.send_text(json.dumps(event))


class Told(logging.Handler):
    def __init__(self):
        super().__init__(logging.INFO)
        self.lines = []

    def emit(self, record):
        self.lines.append((record.levelname, record.getMessage()))


class LinesCase(AgentCase):
    leave_out = ('chat', 'agent', 'tool', 'recipe')

    def setUp(self):
        self.enterContext(patch.dict(PROVIDERS, chatgpt=chatgpt.ChatGPTProvider))
        self.server = Plan()
        self.addCleanup(self.server.end)
        self.enterContext(patch.object(chatgpt, 'SOCKET', self.server.address + '/ws'))
        super().setUp()
        self.db.hosts.add_host(HOST, 'Plan', URL, False, 'chatgpt')
        self.lines, self.sessions = self.context.lines, self.context.chatgpt  # as `AppContext` made and joined them
        self.storage.credentials = self.keys = self.sessions._keys = MemoryKeys()
        self.sign(SECRET)
        self.enterContext(patch('src.chatgpt_sessions.oauth.fetch', side_effect=AssertionError('unexpected renewal')))
        self.enterContext(patch('src.chatgpt_sessions.oauth.revoke', return_value=True))
        self.assertTrue(self.sessions.state(HOST).plan)
        self.transport = self.context.providers.transport = Script(self)
        self.context.services.catalog.models.side_effect = lambda connection, *args, **kw: (
            [(SLUG, chatgpt.describe(SLUG))] if connection.kind == 'chatgpt' else
            [('one', {'capabilities': ['completion', 'tools']})])
        self.plan = RequestSettings(target=ModelTarget(HOST, None, SLUG), wire=WireOptions(), view=ViewState())
        self.decision, self.after, self.questions = 'allow', False, []
        self.holder = self.engine.holder('window')
        self.addCleanup(self.engine.let_go, self.holder)
        self.holder.notify = self.approve
        for name in ('send', 'compact_session'):
            self.enterContext(patch.object(self.engine, name, partial(getattr(self.engine, name), holder=self.holder)))
        self.told = Told()
        for name in (chatgpt_lines.log, chatgpt.log):
            level = name.level
            name.addHandler(self.told)
            name.setLevel(logging.INFO)
            self.addCleanup(name.setLevel, level)
            self.addCleanup(name.removeHandler, self.told)

    def tearDown(self):
        self.engine.let_go(self.holder)  # what its runs left at rest closes with the window
        self.nothing_left()
        for _level, line in self.told.lines:
            for private in (SECRET, 'test-subject', 'test-client', 'hello', 'Private'):
                self.assertNotIn(private, line)

    def approve(self, _method, ask):
        self.questions.append(ask)
        more = {'afterClose': True} if self.after else {}
        self.engine.answer_plan(dict(operationId=ask['operationId'], decision=self.decision, **more), self.holder)

    def sign(self, secret):
        """The sign-in's record with the access token `secret`."""
        folder = Path(self.sessions._folder)
        records = Records(folder, self.keys, HOST)
        tokens = Tokens('test-id', secret, 'test-refresh', (PLAN,), time.time(), 3600, None)
        records.save(records.slot, Registration(subject='test-subject', client_id='test-client', tokens=tokens))
        records.mark('signedIn')

    def nothing_left(self):
        self.assertEqual(self.lines._table, {})
        self.assertEqual(self.lines._http, set())
        until(lambda: self.server.open == 0, message='The server still has a connection')
        until(lambda: not self.timers(), message='The timer of the rests still runs')

    @staticmethod
    def timers():
        return [thread for thread in threading.enumerate() if thread.name == chatgpt_lines.TIMER]

    def kept(self, count=1):
        """Wait until the connections of `count` ended runs rest, and no other is there."""
        until(lambda: len(self.lines._table) == count and all(not key.task for key in self.lines._table),
              message=f'Not kept: {self.lines._table}')
        until(lambda: self.server.open == count, message=f'The server has {self.server.open} connections')
        self.assertEqual((self.lines._http, len(self.timers())), (set(), 1))

    def turn(self, prompt='Look.', context=None, settings=None, **more):
        """A chat's turn that completes; its task."""
        task = self.made(prompt, context, settings or self.plan, **more)
        self.completed(task)
        return task

    def used(self):
        """The number of the connection each request came on, in order."""
        return [number for number, _body in self.server.seen]

    def reasons(self):
        """Each line of the log about a connection: what happened, and why."""
        found = []
        for level, line in self.told.lines:
            if line.startswith('ChatGPT connection '):
                self.assertEqual(level, 'INFO')
                verb = line.split()[2]
                found.append(f'{verb}: ' + line.split(': ', 1)[1].split(';')[0])
        return found

    def warnings(self):
        return [line for level, line in self.told.lines if level == 'WARNING']

    def completed(self, task):
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.closing(task['id']))


    def other_model(self):
        """Another model of the plan's, listed from now on."""
        other = next(name for name in openai_platform.MODELS if name != SLUG)
        listed = [dict(visibility='list', slug=name, display_name=name) for name in (SLUG, other)]
        self.enterContext(patch('test_chatgpt_tools.LIST', dict(models=listed)))
        self.context.services.catalog.models.side_effect = lambda *args, **kw: [
            (name, chatgpt.describe(name)) for name in (SLUG, other)]
        return other

    def signed_in_again(self):
        """The sign-in put back: a new store of sign-ins over a new record, joined as `AppContext` joins its own."""
        self.sessions.close()
        for marker in Path(self.sessions._folder).glob('chatgpt-session-*'):
            marker.unlink()
        self.sign(SECRET)
        sessions = type(self.sessions)(Path(self.sessions._folder), self.keys, self.storage.get_host)
        sessions.changed, sessions.ended = self.sessions.changed, self.sessions.ended
        self.sessions = self.context.chatgpt = self.storage.chatgpt = sessions
        self.addCleanup(sessions.close)
        self.assertTrue(sessions.state(HOST).plan)

    def another_window(self):
        self.holder.notify, self.holder = None, self.engine.holder('window')
        self.holder.notify = self.approve
        self.addCleanup(self.engine.let_go, self.holder)
        for name in ('send', 'compact_session'):
            self.enterContext(patch.object(self.engine, name, partial(getattr(type(self.engine), name), self.engine,
                                                                      holder=self.holder)))


class RunTests(LinesCase):
    def test_five_replies_with_a_card_between_them_go_on_one_connection(self):
        self.server.replies = [events(call('kit_read', 'a', dict(key='a'))), events(call('kit_read', 'b', dict(key='b'))),
                               events(call('kit_write', 'c', dict(key='c', lines=['x']))),
                               events(call('kit_read', 'd', dict(key='d'))), said('Done.')]
        task = self.run_agent(target=TARGET, tools=['kit_read', 'kit_write'])
        self.assertIn(task['status']['state'], rec.WAITING)
        self.assertEqual((self.used(), self.server.open, len(self.lines._table)), ([0, 0, 0], 1, 1))
        self.completed(self.respond(task['id'], 'allow_once'))
        self.kept()
        self.engine.let_go(self.holder)
        self.nothing_left()
        self.assertEqual((self.used(), len(self.server.connections)), ([0] * 5, 1))
        self.assertFalse(self.transport.posts)
        self.assertEqual(self.server.headers, ['Bearer ' + SECRET])
        self.assertEqual(self.reasons(), [*NEW, 'closed: ' + reasons.LEFT])
        self.assertRegex(self.told.lines[-1][1], rf'^ChatGPT connection closed for run {task["id"]}: {reasons.LEFT}; '
                                                 r'\d+ seconds old, 5 requests$')

    def test_a_chats_turn_with_tools_and_its_next_turn_have_one(self):
        self.server.replies = [events(call('kit_read', 'a', dict(key='a'))), said('One.'), said('Two.')]
        task = self.made('Look.', None, self.plan, tool_names=['kit_read'])
        self.completed(task)
        self.kept()
        self.completed(self.made('Again.', task['contextId'], self.plan))
        self.assertEqual(self.used(), [0, 0, 0])
        self.assertFalse(self.transport.posts)

    def test_two_sub_agents_have_one_each_closed_as_each_ends(self):
        first, second = Held(self.server, 'Words of the first.'), Held(self.server, 'Words of the second.')
        self.db.settings.set('approval.paid', 'never')
        self.server.children = {'First child.': [first], 'Second child.': [second]}
        self.server.replies = [events(call(subagents.SPAWN, 's', dict(task='First child.', name='a')),
                                      call(subagents.SPAWN, 't', dict(task='Second child.', name='b'))),
                               events(call(subagents.WAIT, 'w', dict(agents=['a', 'b'], seconds=9))),
                               events(call(subagents.WAIT, 'v', dict(agents=['a', 'b'], seconds=9))), said('Done.')]
        task = self.sent_plan('Spawn two.')
        def both():
            if self.state(task['id']) in rec.WAITING:
                self.engine.send(answer(task['id'], [ev.resume_entry(item['id'], payload={'optionId': 'allow_once'})
                                                     for item in self.closing(task['id'])['outcome']['interrupts']]))
            return first.begun.is_set() and second.begun.is_set()
        until(both, message='The sub-agents did not begin')
        self.assertEqual((self.server.open, len(self.lines._table)), (3, 3))
        first.release()
        until(lambda: self.server.open == 2)
        self.assertEqual(sorted(str(key.agent is not None) for key in self.lines._table), ['False', 'True'])

        def waited():
            """Whether the first wait has been answered: the second is held until then, or the wait may find both ended."""
            return any(item.get('type') == 'function_call_output' and item['call_id'] == 'w'
                       for _number, body in list(self.server.seen) for item in body['input'])
        until(waited, message='The first wait was not answered')
        second.release()
        self.completed(self.reach(task['id'], *rec.TERMINAL))
        self.kept()  # the first agent's alone
        self.assertEqual(len(self.server.connections), 3)
        told = {}
        for body in (body for _number, body in self.server.seen):
            for item in body['input']:
                if item.get('type') == 'function_call_output' and item['call_id'] in 'wv':
                    told[item['call_id']] = item['output']
        self.assertIn('Words of the first.', told['w'])
        self.assertNotIn('Words of the second.', told['w'])
        self.assertRegex(told['v'], r'(?s)\ba\b.*Words of the first\..*\bb\b.*Words of the second\.')
        parents = {number for number, body in self.server.seen if dict(role='user', content='Spawn two.') in body['input']}
        self.assertEqual(len(parents), 1)
        self.assertEqual(self.reasons()[3:], ['closed: ' + reasons.AGENT_ENDED] * 2)

    def sent_plan(self, prompt='Do it.', tools=('kit_read', 'kit_write', 'kit_wait', subagents.SPAWN, subagents.WAIT)):
        return self.sent(loop.send_params(prompt, TARGET, tools=list(tools)))

    def test_a_planner_s_requests_go_on_the_run_s_connection(self):
        planner = self.other_model()
        self.db.settings.bind_role('planner', HOST, planner)
        self.db.settings.set(PLAN_FIRST, True)
        plan = dict(plan=[dict(step='Look.', status='in_progress')])
        self.server.replies = [events(call('update_plan', 'p', plan)), said('A plan.'),
                               events(call('kit_read', 'a', dict(key='a'))), said('Done.')]
        actions, connection = [], plans.Access.connection

        def noted(access, row, model, action, *args):
            actions.append(action)
            return connection(access, row, model, action, *args)
        self.enterContext(patch.object(plans.Access, 'connection', noted))
        task = self.run_agent(target=TARGET, tools=['update_plan', 'kit_read'])
        self.assertIn(task['status']['state'], rec.WAITING, self.closing(task['id']))
        self.assertEqual(actions[-1], 'planner')
        self.assertEqual((self.used(), len(self.lines._table)), ([0, 0], 1))
        self.completed(self.respond(task['id'], plan_first.APPROVE))
        self.assertIsNone(actions[-1])  # the run's own
        self.assertEqual((self.used(), len(self.server.connections)), ([0] * 4, 1))
        self.assertEqual([body['model'] for _number, body in self.server.seen], [planner, planner, SLUG, SLUG])
        self.assertFalse(self.transport.posts)

    def test_a_prompt_recipe_s_run_has_one(self):
        self.db.settings.bind_role('orchestrator', HOST, SLUG)
        self.server.replies = [events(call('kit_read', 'a', dict(key='a'))), said('Done.')]
        task = self.sent(request.recipe_params(None, None, prompted('Look.', tools=['kit_read'])))
        self.completed(self.reach(task['id'], *rec.TERMINAL, *rec.WAITING))
        self.assertEqual((self.used(), len(self.server.connections)), ([0, 0], 1))
        self.assertFalse(self.transport.posts)

    def test_an_answer_to_a_server_s_question_goes_over_http(self):
        made, answerer = [], loop.questions.answerer

        def kept(*args):
            made.append(answerer(*args))
            return made[-1]
        with patch.object(loop.questions, 'answerer', kept):
            task, go = self.begin('tool')
        self.transport.replies = [said('{"action": "decline"}')]
        asked = Question('server', 'Server', 'tool', dict(message='Which?', requestedSchema=dict(
            type='object', properties=dict(which=dict(type='string')))))
        self.assertEqual(made[-1](asked), dict(action='decline'))  # while the tool works and the connection rests
        self.assertEqual((self.used(), len(self.transport.posts), len(self.server.connections)), ([0], 1, 1))
        go()
        self.completed(self.reach(task['id'], *rec.TERMINAL))
        self.assertEqual((self.used(), len(self.transport.posts), len(self.server.connections)), ([0, 0], 1, 1))

    def test_stop_while_a_sub_agent_reads(self):
        held = Held(self.server)
        self.db.settings.set('approval.paid', 'never')
        self.server.children = {'Child.': [held]}
        self.server.replies = [events(call(subagents.SPAWN, 's', dict(task='Child.', name='a'))),
                               events(call(subagents.WAIT, 'w', dict(agents=['a'], seconds=9)))]
        task = self.sent_plan()
        now = self.reach(task['id'], *rec.WAITING, rec.WORKING)
        until(lambda: held.begun.is_set() or self.state(task['id']) in rec.WAITING)
        if not held.begun.is_set():
            now = self.engine.send(answer(task['id'], [ev.resume_entry(
                self.asked(task['id'])['id'], payload={'optionId': 'allow_once'})]))
            self.assertTrue(held.begun.wait(WAIT), now)
        until(lambda: len(self.server.seen) == 3)
        self.assertEqual((self.server.open, len(self.lines._table)), (2, 2))
        self.engine.cancel_task({'id': task['id']})
        self.reach(task['id'], rec.CANCELED)
        until(lambda: not self.lines._table)
        self.nothing_left()
        self.assertEqual(len(self.server.seen), 3)

    def test_a_declined_question_opens_nothing(self):
        self.decision = 'decline'
        self.assertEqual(self.run_agent(target=TARGET)['status']['state'], rec.FAILED)
        self.assertEqual(len(self.questions), 1)
        self.assertEqual((self.server.headers, self.transport.posts), ([], []))

    # Each way of ending.

    def begin(self, when):
        """A run whose connection reads a reply, or rests while a tool works or a card waits; (the run's task, what
        lets it go on)."""
        self.server.seen.clear()
        if when in ('reply', 'silent reply'):
            held = Held(self.server, 'hello' if when == 'reply' else None)
            self.server.replies = [held]
            task = self.sent_plan()
            self.assertTrue(held.begun.wait(WAIT))
            return task, held.release
        if when == 'tool':
            tool = self.kit['kit_wait']
            tool.reached.clear(), tool.released.clear()
            self.server.replies = [events(call('kit_wait', 'w', {})), said('Done.')]
            task = self.sent_plan()
            self.assertTrue(tool.reached.wait(WAIT))
            return task, tool.release
        self.server.replies = [events(call('kit_write', 'c', dict(key='c', lines=['x']))), said('Done.')]
        task = self.sent_plan()
        self.reach(task['id'], *rec.WAITING)
        return task, lambda: self.respond(task['id'], 'allow_once')

    def ended_by(self, end, reason, states, whens=('reply', 'tool', 'card')):
        """After `end`, with nothing let go, no connection is left and the run comes to `states` by `whens`; a run that
        still waits for its card is then stopped."""
        for when, state in zip(whens, states):
            with self.subTest(when=when):
                self.told.lines.clear()
                task, _go = self.begin(when)
                self.assertEqual((self.server.open, len(self.lines._table)), (1, 1))
                end(task)
                until(lambda: self.server.open == 0 and not self.lines._table, message=f'Left open: {self.reasons()}')
                self.assertEqual(self.reasons(), [*NEW, 'closed: ' + reason])
                self.kit['kit_wait'].release()
                if state is None:
                    continue
                now = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
                self.assertEqual(now['status']['state'], state, self.closing(task['id']))
                if now['status']['state'] in rec.WAITING:
                    self.engine.cancel_task({'id': task['id']})
                self.assertEqual(len(self.server.seen), 1)
                self.nothing_left()

    def test_stop(self):
        self.ended_by(lambda task: self.engine.cancel_task({'id': task['id']}), 'Stop', [rec.CANCELED] * 3)

    def test_a_deleted_session(self):
        self.ended_by(lambda task: self.engine.delete_session({'contextId': task['contextId']}),
                      'the session was deleted', [None] * 3)

    # The end of a sign-in first makes it no good and then cancels the reply. An event read between the two is refused by
    # the guard, and the run fails; with none, the reply is cancelled. So the server sends none here.

    def test_sign_out(self):
        def out(_task):
            self.engine.sign_out_host(dict(id=HOST, generation=self.sessions.snapshot(HOST).generation))
        for when, state in (('silent reply', rec.CANCELED), ('tool', rec.FAILED), ('card', rec.AUTH_REQUIRED)):
            self.ended_by(out, reasons.SIGNED_OUT, [state], [when])
            self.signed_in_again()

    def test_a_deleted_host(self):
        for when, state in (('silent reply', rec.CANCELED), ('tool', rec.FAILED), ('card', rec.AUTH_REQUIRED)):
            self.ended_by(lambda task: self.engine.delete_host(dict(id=HOST)), reasons.HOST_DELETED, [state], [when])
            self.db.hosts.add_host(HOST, 'Plan', URL, False, 'chatgpt')
            self.signed_in_again()

    def test_a_changed_host(self):
        names = iter(('One', 'Two', 'Three'))

        def change(_task):
            self.engine.update_host(dict(id=HOST, name=next(names)))
        self.ended_by(change, reasons.HOST_CHANGED, [None, rec.AUTH_REQUIRED], ['tool', 'card'])
        # A reply under way is not cut by the change, but by its own next event; its connection closes with it.
        self.told.lines.clear()
        task, go = self.begin('reply')
        change(task)
        line, = self.lines._table.values()
        self.assertEqual((line.busy, line.ending, line.cancel.is_cancelled()), (True, reasons.HOST_CHANGED, False))
        go()  # the change cancelled nothing: the guard refuses the event that comes next, and the run fails
        ended = self.closing(self.reach(task['id'], *rec.TERMINAL)['id'])
        self.assertEqual((self.state(task['id']), ended['message']), (rec.FAILED, str(chatgpt._session())))
        self.assertEqual((self.used(), len(self.server.connections)), ([2], 3))
        self.nothing_left()
        self.assertEqual(self.reasons(), [*NEW, 'closed: ' + reasons.HOST_CHANGED])

    def test_a_closed_window(self):
        def leave(_task):
            self.engine.let_go(self.holder)
        for when in ('reply', 'tool', 'card'):
            self.ended_by(leave, reasons.LEFT, [rec.AUTH_REQUIRED if when == 'card' else rec.CANCELED], [when])
            self.another_window()

    def test_a_closed_window_whose_run_goes_on(self):
        self.after = True
        for when in ('reply', 'tool', 'card'):
            with self.subTest(when=when):
                self.told.lines.clear()
                task, go = self.begin(when)
                self.engine.let_go(self.holder)
                self.assertEqual((self.server.open, len(self.lines._table)), (1, 1))
                if when == 'card':
                    self.engine.cancel_task({'id': task['id']})
                    self.reach(task['id'], rec.CANCELED)
                else:
                    go()
                    self.completed(self.reach(task['id'], *rec.TERMINAL))
                self.nothing_left()
                self.assertEqual(self.reasons(), [*NEW, 'closed: ' + ('Stop' if when == 'card' else 'the run ended')])
                self.another_window()

    # HTTP.

    def test_where_none_opens_the_run_and_its_sub_agent_go_over_http_with_one_warning(self):
        for address in (self.server.address + '/status/403', 'ws://127.0.0.1:1/ws'):
            with self.subTest(address=address), patch.object(chatgpt, 'SOCKET', address):
                self.told.lines.clear(), self.transport.posts.clear(), self.server.headers.clear()
                self.transport.replies = [events(call(subagents.SPAWN, 's', dict(task='Child.', name='a'))),
                                          events(call(subagents.WAIT, 'w', dict(agents=['a'], seconds=5))), said('Done.')]
                self.transport.child = [said('Child answer.')]
                self.db.settings.set('approval.paid', 'never')
                task = self.run_agent(target=TARGET, tools=[subagents.SPAWN, subagents.WAIT])
                if task['status']['state'] in rec.WAITING:
                    task = self.respond(task['id'], 'allow_once')
                self.completed(task)
                self.assertEqual(len(self.transport.posts), 4)
                self.assertFalse(self.server.seen)
                warning, = self.warnings()
                self.assertIn(f'({STATUS}, status 403)' if 'status' in address else f'({CONNECTION}, status None)', warning)
                self.assertEqual(len(self.server.headers), int('status' in address))
                self.nothing_left()

    def test_what_stays_on_http_opens_nothing(self):
        # A tool's text.
        self.db.settings.set('approval.paid', 'never')
        self.script += [answering(piece(calls=[local_call('generate_text', prompt='Say.', model=dict(host=HOST, name=SLUG))]),
                                  done()), answering(piece('Done.'), done())]
        self.transport.replies = [said('Said.')]
        self.completed(self.run_agent(target=LOCAL, tools=['generate_text']))
        self.assertEqual(len(self.transport.posts), 1)
        # Quick Ask, and the model list.
        self.engine.set_setting(dict(key='quick_ask.model', value=dict(hostId=HOST, model=SLUG)))
        chosen = RequestSettings(target=ModelTarget(HOST, URL, SLUG, 'Plan'))
        self.transport.replies = [said('Quick.')]
        generation = self.sessions.snapshot(HOST).generation
        self.completed(self.made('Quick?', None, chosen, quick=True,
                                 quick_host=dict(provider='chatgpt', session_generation=generation)))
        self.assertEqual(len(self.transport.posts), 2)
        self.assertGreater(self.transport.lists, 0)
        self.assertFalse(self.server.headers)

    def test_a_compact_and_a_summary_in_a_run_go_over_http(self):
        long = dict(PHASE, content=[])

        def reading(key):
            made = events(long, call('kit_read', key, dict(key=key)))
            return [dict(event, delta='lorem ipsum ' * 400) if event['type'] == DELTA['type'] else event for event in made]
        self.server.replies = [reading('a'), reading('b'), reading('c'), events(call('kit_wait', 'w', {})), said('Done.')]
        self.transport.replies = [said('A summary.'), said('Another.')]
        task = self.sent_plan()
        self.assertTrue(self.kit['kit_wait'].reached.wait(WAIT))
        self.engine.compact_session(dict(contextId=task['contextId']))  # by the run's own model, before its next turn
        self.kit['kit_wait'].release()
        self.completed(self.reach(task['id'], *rec.TERMINAL))
        self.assertEqual((self.used(), len(self.transport.posts)), ([0] * 5, 1))
        self.server.replies = [reading('d'), reading('e'), reading('f'), said('Done.')]
        self.completed(self.run_agent(target=TARGET, context_id=task['contextId'], tools=['kit_read']))
        made = self.engine.compact_session(dict(contextId=task['contextId']))
        self.assertEqual(made['state'], 'started', made)
        self.completed(self.reach(made['taskId'], *rec.TERMINAL))
        self.assertEqual((len(self.server.seen), len(self.transport.posts), len(self.server.connections)), (9, 2, 1))


class KeptTests(LinesCase):
    """A connection after its run (WP-407)."""

    def test_an_agent_s_next_run_takes_it(self):
        self.server.replies = [events(call('kit_read', 'a', dict(key='a'))), said('One.'),
                               events(call('kit_read', 'b', dict(key='b'))), said('Two.')]
        first = self.run_agent(target=TARGET, tools=['kit_read'])
        self.completed(first)
        self.kept()
        second = self.run_agent(target=TARGET, tools=['kit_read'], context_id=first['contextId'])
        self.completed(second)
        self.kept()
        self.assertEqual((self.used(), len(self.server.connections)), ([0] * 4, 1))
        self.assertFalse(self.transport.posts)
        self.assertEqual(self.reasons(), [*NEW, f'taken: left by run {first["id"]}'])
        self.assertTrue(self.told.lines[-1][1].startswith(f'ChatGPT connection taken for run {second["id"]}: '))

    def test_none_is_left_once_the_rest_is_over(self):
        self.server.replies = [said('One.'), said('Two.')]
        with patch.object(chatgpt_lines, 'KEPT_REST_SECONDS', .3):
            task = self.turn()
            until(lambda: len(self.reasons()) == 2)
            self.nothing_left()  # with nobody asking
            until(lambda: not threads(), message='The thread of the sockets still runs')
        self.assertEqual(self.reasons(), [*NEW, 'closed: ' + reasons.RESTED])
        self.turn(context=task['contextId'])
        self.assertEqual(self.used(), [0, 1])

    def test_the_computer_s_sleep_counts_as_rest(self):
        self.server.replies = [said('One.')]
        now, slept = chatgpt_lines._now, [0]
        with patch.object(chatgpt_lines, '_now', lambda: now() + slept[0]), patch.object(chatgpt_lines, 'LOOK_SECONDS', .1):
            self.turn()
            self.kept()
            slept[0] = chatgpt_lines.KEPT_REST_SECONDS
            until(lambda: len(self.reasons()) == 2, message='It was not closed')
            self.nothing_left()
        self.assertEqual(self.reasons()[1], 'closed: ' + reasons.RESTED)

    def test_none_past_its_rest_is_taken_though_the_timer_is_late(self):
        self.server.replies = [said('One.'), said('Two.'), said('Three.')]
        held, now, slept = threading.Event(), chatgpt_lines._now, [0]
        self.addCleanup(held.set)
        self.enterContext(patch.object(chatgpt_lines, '_now', lambda: now() + slept[0]))
        time_ = chatgpt_lines.Lines._time
        with patch.object(chatgpt_lines.Lines, '_time', lambda lines: (held.wait(WAIT * 3), time_(lines))):
            task = self.turn()
            self.kept()
            slept[0] += chatgpt_lines.KEPT_REST_SECONDS - 60
            self.turn(context=task['contextId'])
            self.kept()
            self.assertEqual(self.used(), [0, 0])
            slept[0] += chatgpt_lines.KEPT_REST_SECONDS
            self.turn(context=task['contextId'])
        self.assertEqual(self.used(), [0, 0, 1])
        self.assertEqual(self.reasons()[2:], ['closed: ' + reasons.RESTED, 'opened: ' + reasons.RESTED])
        held.set()

    def test_a_declined_question_leaves_it_to_the_next_run(self):
        self.server.replies = [said('One.'), said('Two.')]
        task = self.turn()
        self.kept()
        line, = self.lines._table.values()
        until_then, self.decision = line.until, 'decline'
        self.assertEqual(self.made('No.', task['contextId'], self.plan)['status']['state'], rec.FAILED)
        self.kept()
        self.assertEqual((len(self.questions), self.used(), line.until), (2, [0], until_then))
        self.decision = 'allow'
        self.turn(context=task['contextId'])
        self.assertEqual((self.used(), self.transport.posts), ([0, 0], []))

    def test_another_window_s_run_opens_its_own(self):
        self.server.replies = [said(str(number)) for number in range(3)]
        task, first = self.turn(), self.holder
        self.kept()
        self.another_window()
        self.turn(context=task['contextId'])
        self.kept(2)
        self.assertEqual(self.used(), [0, 1])
        self.engine.let_go(first)
        self.kept()
        self.assertEqual(self.reasons()[-1], 'closed: ' + reasons.LEFT)
        self.turn(context=task['contextId'])
        self.assertEqual(self.used(), [0, 1, 1])

    def test_a_run_on_another_host_leaves_it(self):
        self.server.replies = [said('One.'), said('Three.')]
        task = self.turn()
        self.kept()
        self.script.append(answering(piece('Two.'), done()))
        self.turn(context=task['contextId'], settings=self.settings())
        self.kept()
        self.turn(context=task['contextId'])
        self.assertEqual((self.used(), self.transport.posts), ([0, 0], []))

    def test_run_again_an_edit_and_another_model_go_on_it(self):
        self.server.replies = [said(str(number)) for number in range(4)]
        task = self.turn('First words.')
        context = task['contextId']
        for params in (lambda tree: regenerate_params(self.plan, [tree], context),
                       lambda tree: edit_params(self.plan, [tree], 'Other words.', [], context)):
            self.kept()
            task = self.engine.send(params(self.tree(task['id'])))
            self.completed(self.reach(task['id'], *rec.TERMINAL, *rec.WAITING))
        self.kept()
        other = self.other_model()
        self.turn('More.', context, RequestSettings(target=ModelTarget(HOST, None, other), wire=WireOptions(),
                                                    view=ViewState()))
        self.assertEqual((self.used(), self.transport.posts), ([0] * 4, []))
        asked = [body['input'][-1]['content'] for _number, body in self.server.seen]
        self.assertEqual(asked, ['First words.', 'First words.', 'Other words.', 'More.'])
        self.assertEqual(self.server.seen[-1][1]['model'], other)

    def test_what_closes_one_at_rest(self):
        def out(_task):
            self.engine.sign_out_host(dict(id=HOST, generation=self.sessions.snapshot(HOST).generation))
        cases = ((lambda task: self.engine.delete_session({'contextId': task['contextId']}), reasons.SESSION_DELETED),
                 (lambda task: self.engine.update_host(dict(id=HOST, name='Other')), reasons.HOST_CHANGED),
                 (out, reasons.SIGNED_OUT),
                 (lambda task: self.engine.delete_host(dict(id=HOST)), reasons.HOST_DELETED),
                 (lambda task: self.engine.let_go(self.holder), reasons.LEFT))
        for end, reason in cases:
            with self.subTest(reason=reason):
                self.told.lines.clear()
                self.server.replies = [said('One.')]
                task = self.turn()
                self.kept()
                end(task)
                self.nothing_left()
                self.assertEqual(self.reasons(), [*NEW, 'closed: ' + reason])
            if reason == reasons.HOST_DELETED:
                self.db.hosts.add_host(HOST, 'Plan', URL, False, 'chatgpt')
            if reason in (reasons.SIGNED_OUT, reasons.HOST_DELETED):
                self.signed_in_again()

    def test_the_ninth_closes_the_one_unused_longest(self):
        self.server.replies = [said(str(number)) for number in range(9)]
        tasks = []
        for number in range(9):
            tasks.append(self.turn())
            self.kept(min(number + 1, chatgpt_lines.RESTING))
        self.assertEqual(self.used(), list(range(9)))
        self.assertEqual({key.context for key in self.lines._table}, {task['contextId'] for task in tasks[1:]})
        self.assertEqual(self.reasons()[-1], 'closed: ' + reasons.CROWDED)

    def test_a_card_past_the_rest_of_a_run_closes_it_and_the_answer_opens_another(self):
        self.server.replies = [events(call('kit_write', 'c', dict(key='c', lines=['x']))), said('Done.')]
        with patch.object(chatgpt_lines, 'RUN_REST_SECONDS', .3):
            task = self.run_agent(target=TARGET, tools=['kit_write'])
            self.assertIn(task['status']['state'], rec.WAITING)
            until(lambda: len(self.reasons()) == 2)
            self.nothing_left()
        self.assertEqual(self.reasons(), [*NEW, 'closed: ' + reasons.RESTED])
        self.completed(self.respond(task['id'], 'allow_once'))
        self.assertEqual(self.used(), [0, 1])

    def test_a_terminal_command_s_closes_with_its_run(self):
        command = self.engine.holder('command')
        self.addCleanup(self.engine.let_go, command)
        command.notify = lambda _method, ask: self.engine.answer_plan(
            dict(operationId=ask['operationId'], decision='allow'), command)
        self.server.replies = [events(call('kit_read', 'a', dict(key='a'))), said('Done.')]
        params = loop.send_params('Do it.', TARGET, tools=['kit_read'])
        params['metadata'][rec.EXT]['canAnswer'] = True
        task = type(self.engine).send(self.engine, params, 'cli', holder=command)
        self.completed(self.reach(task['id'], *rec.TERMINAL, *rec.WAITING))
        self.nothing_left()
        self.assertEqual((self.used(), self.reasons()), ([0, 0], [*NEW, 'closed: ' + reasons.RUN_ENDED]))


class RequestTests(LinesCase):
    """Requests made straight on the provider, with a seat of a run that lives until the test ends it."""

    def setUp(self):
        super().setUp()
        self.alive = set()

    def provider(self, task='run', seated=True, window=None):
        row = self.storage.get_host(HOST)
        generation = self.sessions.snapshot(HOST).generation
        seat = None
        if seated:
            self.alive.add(task)
            key = chatgpt_lines.Key(HOST, generation, 'session', task, None)
            seat = chatgpt_lines.Seat(self.lines, key, row, lambda: task in self.alive, lambda: 'Stop', window)
        return chatgpt.ChatGPTProvider(URL, HOST, sessions=self.sessions, generation=generation, transport=self.transport,
                                       allows=lambda *_args: True, seat=seat)

    def end(self, *tasks):
        for task in tasks or tuple(self.alive):
            self.alive.discard(task)
            self.lines.run_ended(task, 'the run ended')

    def ask(self, provider, timeout=WAIT, **more):
        return ''.join(part.get('message', {}).get('content', '')
                       for part in provider.chat(SLUG, USER, timeout=timeout, **more))

    def fails(self, provider, **more):
        with self.assertRaises(ProviderError) as caught:
            self.ask(provider, **more)
        self.assertNotIsInstance(caught.exception, RequestCancelled)
        self.assertNotIn(SECRET, str(caught.exception) + str(vars(caught.exception)))
        return caught.exception

    def test_the_bodies_are_those_of_http_without_stream(self):
        image = [dict(USER[0], images=['YQ=='])]
        first = events(PHASE, REASON, call())
        kept: list = []
        for part in self.replayed(first, image):
            kept.append(part)
        self.end()
        self.transport.posts.clear(), self.server.seen.clear()
        said_first = {}
        for part in kept:
            said_first.update({name: value for name, value in part.get('message', {}).items() if value})
        told = [*image, dict(role='assistant', **{**said_first, 'content': 'hello'}),
                dict(role='tool', tool_name='read', tool_call_id='read1', content='one')]
        searching = [*TOOLS, host_search.entry(5)]
        for messages, tools in ((image, TOOLS), (told, TOOLS), (told, searching)):
            reply = events(SEARCH, CITED) if tools is searching else said('x')
            self.transport.replies, self.server.replies = [reply], [reply]
            results = [list(self.provider(seated=seated).chat(SLUG, messages, tools=tools, timeout=WAIT))
                       for seated in (False, True)]
            self.assertEqual(*results)
        self.assertEqual(self.used(), [1, 1, 1])
        self.assertEqual(len(self.transport.posts), 3)
        for post, (_number, event) in zip(self.transport.posts, self.server.seen):
            self.assertIs(post.pop('stream'), True)
            self.assertEqual(event, dict(post, type='response.create'))
        self.assertIn('input_image', str(self.server.seen))
        self.assertIn('function_call_output', str(self.server.seen))
        self.assertIn('web_search', str(self.server.seen[-1][1]['tools']))
        self.end()

    def replayed(self, reply, messages):
        self.server.replies = [reply]
        return list(self.provider().chat(SLUG, messages, tools=TOOLS, timeout=WAIT))

    def test_past_55_minutes_and_a_renewed_token_open_another(self):
        provider = self.provider()
        self.server.replies = [said(str(number)) for number in range(4)]
        self.assertEqual(self.ask(provider), '0')
        with patch.object(sockets.Socket, 'age', PropertyMock(return_value=chatgpt_lines.RENEW_SECONDS)):
            self.assertEqual(self.ask(provider), '1')
        self.sign('renewed-' + SECRET)
        self.sessions._entry(HOST)  # the entry reads the record anew for each request
        self.assertEqual(self.ask(provider), '2')
        self.assertEqual(self.ask(provider), '3')
        self.assertEqual(self.used(), [0, 1, 2, 2])
        until(lambda: self.server.open == 1)
        self.assertEqual(self.server.headers[2], 'Bearer renewed-' + SECRET)
        self.end()
        self.assertEqual(self.reasons(), [*NEW, 'closed: past 55 minutes', 'opened: past 55 minutes',
                                          'closed: token renewed', 'opened: token renewed', 'closed: the run ended'])

    def test_a_loss_in_a_reply_fails_it_and_the_request_is_not_sent_twice(self):
        def closes(connection, _body):
            connection.send_text(json.dumps(DELTA))
            connection.close(Soup.WebsocketCloseCode.GOING_AWAY, 'Private words')

        def at_once(connection, _body):
            connection.close(Soup.WebsocketCloseCode.GOING_AWAY, 'Private words')

        def cut(connection, _body):
            connection.get_io_stream().get_property('base-iostream').get_socket().shutdown(True, True)
        for index, loss in enumerate((closes, at_once, cut)):
            with self.subTest(loss=loss.__name__):
                self.server.replies = [loss, said('Next.')]
                self.server.seen.clear(), self.told.lines.clear()
                provider = self.provider()
                self.fails(provider)
                self.assertEqual(len(self.server.seen), 1)
                self.assertEqual(self.lines._table, {})
                self.assertEqual(self.ask(provider), 'Next.')
                self.assertEqual(len(self.server.seen), 2)
                self.assertFalse(self.transport.posts)
                self.assertRegex(self.reasons()[1], r'^closed: (lost|the server closed it with code \d+)$')
                self.end()

    def test_silence_in_a_reply_ends_it_and_the_connection(self):
        provider = self.provider()
        self.server.replies = [Held(self.server), said('Next.')]
        failed = self.fails(provider, timeout=1)
        with self.assertRaises(ProviderError) as over_http:
            next(Transport().stream_lines(self.server.address.replace('ws', 'http', 1) + '/silent', {}, 1))
        self.assertEqual((failed.kind, over_http.exception.kind), (TIMEOUT, TIMEOUT))
        self.assertEqual(str(failed), 'The host did not answer within 1 seconds.')
        self.assertEqual((self.lines._table, self.reasons()[-1]), ({}, 'closed: ' + reasons.SILENT))
        self.assertEqual((self.ask(provider), self.used()), ('Next.', [0, 1]))
        self.end()

    def test_a_run_on_http_reads_the_token_once_for_each_request(self):
        provider = self.provider()
        self.transport.replies = [said('One.'), said('Two.')]
        with patch.object(chatgpt, 'SOCKET', self.server.address + '/status/503'):
            self.assertEqual(self.ask(provider), 'One.')
            with patch.object(self.sessions, 'authorization', wraps=self.sessions.authorization) as read:
                self.assertEqual(self.ask(provider), 'Two.')
        self.assertEqual(read.call_count, 1)
        self.end()

    def test_a_connection_the_server_closed_at_rest_is_replaced(self):
        provider = self.provider()
        self.server.replies = [said('One.'), said('Two.')]
        self.ask(provider)
        line, = self.lines._table.values()
        self.server.do(lambda: self.server.connections[0].close(Soup.WebsocketCloseCode.GOING_AWAY, 'Private'))
        until(lambda: not line.socket.open)
        self.assertEqual(self.ask(provider), 'Two.')
        self.assertEqual(self.used(), [0, 1])
        self.end()
        self.assertEqual(self.reasons()[1:3], ['closed: the server closed it with code 1001', 'opened: found closed'])

    def test_a_request_not_sent_goes_again_once(self):
        provider = self.provider()
        self.server.replies = [said('One.'), said('Two.')]
        self.ask(provider)
        send, left = sockets.Socket.send, [1]

        def refusing(socket, data):
            if left and left.pop():
                raise ProviderError('The connection closed.', kind=CONNECTION)
            return send(socket, data)
        with patch.object(sockets.Socket, 'send', refusing):
            self.assertEqual(self.ask(provider), 'Two.')
            self.assertEqual(self.used(), [0, 1])
        with patch.object(sockets.Socket, 'send', side_effect=ProviderError('Closed.', kind=CONNECTION)) as sent:
            self.assertEqual(self.fails(provider).kind, CONNECTION)
            self.assertEqual(sent.call_count, 2)
        self.assertFalse(self.transport.posts)
        self.end()

    def test_a_connection_past_its_60_minutes_is_replaced_once(self):
        old = error(400, chatgpt.PAST_AGE)
        provider = self.provider()
        self.server.replies = [old, said('Whole.')]
        self.assertEqual(self.ask(provider), 'Whole.')
        self.assertEqual(self.used(), [0, 1])
        self.server.replies = [old, old]
        self.assertEqual(self.fails(provider).code, chatgpt.PAST_AGE)
        self.assertEqual(self.used(), [0, 1, 1, 2])
        self.end()

    def test_errors_keep_their_recovery_and_the_connection(self):
        cases = [(chatgpt.LIMIT, 429, 'usage'), ('unknown', 401, 'session'),
                 ('chatpass_v2_invalid_authorization_context', 400, 'session'),
                 ('subscription_sharing_user_not_eligible', 403, 'restricted'), ('policy_violation', 400, 'restricted'),
                 ('subscription_sharing_usage_unavailable', 503, 'temporary'), ('other', 503, 'temporary'),
                 ('subscription_sharing_unsupported_capability', 400, 'unsupported')]
        provider = self.provider()
        for code, status, remedy in cases:
            with self.subTest(code=code):
                reply = error(status, code, param='temperature')
                self.server.replies = [[dict(reply[0], request_id='req_1')]]
                failed = self.fails(provider)
                info = failed.diagnostics
                self.assertEqual((failed.kind, failed.status, failed.code, info['recovery'], info['requestId']),
                                 (STATUS, status, code, remedy, 'req_1'))
                asked = len(self.server.seen)
                if remedy == 'usage':
                    self.assertIn(chatgpt.USAGE, str(failed))
                    self.assertEqual(self.fails(provider).code, chatgpt.LIMIT)  # the pause
                    self.sessions.usage_limit(HOST, provider.generation, reviewed=True)
                if remedy == 'session':
                    self.assertEqual((info['plan'], info['session']), (True, 'signedIn'))
                self.assertEqual(len(self.server.seen), asked)
        self.server.replies = [error(403, 'web_search_denied', param='tools[1]')]
        failed = self.fails(provider, tools=[*TOOLS, host_search.entry(5)])
        self.assertEqual(failed.diagnostics['recovery'], 'restricted')
        self.assertIn('search', str(failed))
        self.server.replies = [[DELTA, *error(400, 'bad', param=chatgpt.CACHE_KEY)]]
        self.assertNotEqual(self.fails(provider).kind, STATUS)  # in a reply: never asked again
        self.assertEqual(set(self.used()), {0})
        self.assertFalse(self.transport.posts)
        self.end()

    def test_a_refused_cache_key_is_left_out_on_the_same_connection(self):
        provider = self.provider()
        self.server.replies = [error(400, 'unknown_parameter', param=chatgpt.CACHE_KEY), said('One.'), said('Two.')]
        self.assertEqual((self.ask(provider), self.ask(provider)), ('One.', 'Two.'))
        self.assertEqual(self.used(), [0, 0, 0])
        self.assertEqual([chatgpt.CACHE_KEY in body for _number, body in self.server.seen], [True, False, False])
        self.end()

    def test_a_request_too_large_goes_over_http_and_the_next_does_not(self):
        provider = self.provider()
        self.transport.replies = [said('HTTP.'), said('HTTP.')]
        self.server.replies = [lambda connection, _body: connection.close(Soup.WebsocketCloseCode.TOO_BIG, None),
                               said('Socket.')]
        with patch.object(chatgpt, 'MESSAGE_BYTES', 10):
            self.assertEqual(self.ask(provider), 'HTTP.')
        self.assertFalse(self.server.headers)
        self.assertEqual(self.ask(provider), 'HTTP.')
        self.assertEqual(self.ask(provider), 'Socket.')
        self.assertEqual((self.used(), len(self.transport.posts), self.warnings()), ([0, 1], 2, []))
        self.end()

    def test_a_second_request_at_once_goes_over_http(self):
        provider, held = self.provider(), Held(self.server)
        self.server.replies, self.transport.replies = [held], [said('HTTP.')]
        chunks = provider.chat(SLUG, USER, timeout=WAIT)
        self.assertEqual(next(chunks)['message']['content'], 'hello')
        self.assertEqual(self.ask(provider), 'HTTP.')
        self.assertEqual(len(self.warnings()), 1)
        held.release()
        list(chunks)
        self.assertEqual(self.used(), [0])
        self.end()

    def test_the_one_unused_longest_closes_where_too_many_rest(self):
        self.server.replies = [said(str(number)) for number in range(4)]
        with patch.object(chatgpt_lines, 'RESTING', 2):
            for task in ('a', 'b', 'a', 'c'):
                self.ask(self.provider(task))
        self.assertEqual({key.task for key in self.lines._table}, {'a', 'c'})
        until(lambda: self.server.open == 2)
        self.assertEqual(self.reasons()[-1], 'closed: ' + reasons.CROWDED)
        self.end()

    def test_what_a_run_leaves_and_what_closes_with_it(self):
        window = self.engine.holder('window')
        self.addCleanup(self.engine.let_go, window)
        self.server.replies = [said(str(number)) for number in range(4)]
        for task in ('a', 'b'):  # the second began before the first had ended
            self.ask(self.provider(task, window=window))
        self.end('a')
        self.end('b')
        self.kept()
        self.assertEqual([line.task for line in self.lines._table.values()], ['b'])
        self.assertEqual(self.reasons()[-1], 'closed: ' + reasons.REPLACED)
        self.ask(self.provider('c', window=window))
        self.assertEqual(self.used(), [0, 1, 1])
        self.lines.run_ended('c', reasons.STOP)
        self.nothing_left()
        self.ask(self.provider('d', window=window))
        window.gone = True  # and the engine's `window_gone` came before the run's end
        self.end('d')
        self.nothing_left()

    def test_a_run_that_ended_gets_none_and_leaves_no_mark(self):
        provider = self.provider()
        self.end()
        with self.assertRaises(RequestCancelled):
            self.ask(provider)
        self.assertFalse(self.server.headers)

    def test_a_stop_while_one_opens(self):
        with patch.object(chatgpt, 'SOCKET', self.server.address + '/silent'):
            cancel, result = Gio.Cancellable(), queue.Queue()

            def asks():
                try:
                    result.put(self.ask(provider, cancellable=cancel))
                except ProviderError as failed:
                    result.put(failed)
            provider = self.provider()
            worker = threading.Thread(target=asks, daemon=True)
            worker.start()
            until(lambda: self.server.asked)
            cancel.cancel()
            self.assertIsInstance(result.get(timeout=WAIT), RequestCancelled)
            worker.join(WAIT)
        self.assertFalse(self.transport.posts)
        self.assertEqual((self.warnings(), self.reasons()), ([], []))
        self.end()

    def test_the_applications_end_closes_one_reading_and_one_at_rest(self):
        held, result = Held(self.server), queue.Queue()
        self.server.replies = [said('One.'), held]
        self.ask(self.provider('rests'))

        def reads():
            try:
                result.put(self.ask(self.provider('reads')))
            except ProviderError as failed:
                result.put(failed)
        worker = threading.Thread(target=reads, daemon=True)
        worker.start()
        self.assertTrue(held.begun.wait(WAIT))
        self.assertEqual((self.server.open, len(threads())), (2, 1))
        self.context.cancel_requests()
        self.assertIsInstance(result.get(timeout=WAIT), RequestCancelled)
        worker.join(WAIT)
        self.lines.shut_down()
        until(lambda: not threads(), message='The thread of the sockets still runs')
        self.nothing_left()
        self.assertEqual(self.reasons().count('closed: ' + reasons.ENDING), 2)
        self.end()

    def test_the_applications_end_waits_for_no_close(self):
        """Against a server that answers no close: the sockets end the stream themselves, and soon as Tureen ends."""
        closing, ended = threading.Event(), threading.Event()

        def frame(stream):
            first, second = Bare.exactly(stream, 2)
            size = second & 127
            if size > 125:
                size = int.from_bytes(Bare.exactly(stream, 2 if size == 126 else 8), 'big')
            Bare.exactly(stream, 4 + size)
            return first & 15

        def script(stream):
            try:
                frame(stream)
                for event in said('One.'):
                    data = json.dumps(event).encode()
                    size = bytes([len(data)]) if len(data) < 126 else b'\x7e' + len(data).to_bytes(2, 'big')
                    stream.sendall(b'\x81' + size + data)
                while True:
                    if frame(stream) == 8:
                        closing.set()
            except (EOFError, OSError):
                ended.set()
        bare = Bare(script)
        self.addCleanup(bare.end)
        with patch.object(sockets, 'CLOSE_SECONDS', 30), patch.object(chatgpt, 'SOCKET', bare.address):
            self.assertEqual(self.ask(self.provider()), 'One.')
            begun = time.monotonic()
            self.context.cancel_requests()
            self.assertLess(time.monotonic() - begun, 1)
            self.assertFalse(ended.is_set())
            self.assertEqual(self.lines._table, {})
            self.assertTrue(closing.wait(WAIT))
            begun = time.monotonic()
            self.lines.shut_down()
            self.assertLess(time.monotonic() - begun, 10)
        self.assertTrue(ended.wait(WAIT))
        self.assertFalse(threads())
        self.end()
