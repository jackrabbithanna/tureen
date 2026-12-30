"""Plan operations over isolated window, bridge and HTTP connections. All transports are scripted."""
import json
import queue
import threading
import time
from concurrent.futures import Future
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import gi

gi.require_version('Soup', '3.0')
from gi.repository import Gio, Soup

from engine_kind import WAIT, until
from host_kit import MemoryKeys
from src import chat_run
from src.agent import request, subagents, summary
from src.chatgpt_oauth import PLAN, Tokens
from src.chatgpt_records import READ, Records, Registration
from src.chatgpt_sessions import Sessions
from src.engine import names, own, plans
from src.engine import records as rec
from src.engine.artifacts import read_whole
from src.engine.calls import EngineService
from src.engine.client import EngineClient
from src.engine.connection import Connection, hello
from src.engine.errors import ClientNotPermittedError, EngineError, InvalidParamsError
from src.engine.server import Server
from src.mcp import agent_runs
from src.providers import PROVIDERS
from src.providers.chatgpt import ChatGPTProvider
from src.records import ModelTarget, RequestSettings, ViewState, WireOptions
from src.services import ModelCatalog
from src.settings_registry import AUTOCOMPACT, SUMMARY_MODEL
from test_agent_stuck import gated
from test_agent_subagents import spawn, wait
from test_agent_summary import reading
from test_chat_run import answering, call, done, piece
from test_chatgpt_provider import DELTA, FINISH, SECRET, SLUG, URL
from test_chatgpt_tools import HOST, TARGET, Script, call as plan_call, events
from test_compact_now import NowCase
from test_mcp_agent_runs import Case
from test_recipe_run import prompted, steps

LOCAL = rec.target('a41d', 'one')
MODEL = {'host': HOST, 'name': SLUG}
PROMPT = 'Private question.'


def answer(item, decision='allow', **fields):
    return dict(operationId=item['operationId'], decision=decision, **fields)


class Fixture:
    def setUp(self):
        self.enterContext(patch.dict(PROVIDERS, chatgpt=ChatGPTProvider))
        # Every reply over HTTP, which `Script` answers; the WebSockets are `test_chatgpt_lines`'.
        self.enterContext(patch.object(plans.Access, '_seat', return_value=None))
        super().setUp()
        self.keys = MemoryKeys()
        self.db.hosts.add_host(HOST, 'Personal', URL, False, 'chatgpt')
        self.db.hosts.add_host('second', 'Other', URL, False, 'chatgpt')
        self.plan = RequestSettings(target=ModelTarget(HOST, None, SLUG), wire=WireOptions(), view=ViewState())
        self.renew = self.enterContext(patch('src.chatgpt_sessions.oauth.renew', side_effect=AssertionError('renewal')))
        self.enterContext(patch('src.chatgpt_sessions.oauth.revoke', return_value=True))
        self.transport = Script(self)
        self.sent_http = self.enterContext(patch.object(self.transport, 'response', wraps=self.transport.response))
        self.register(HOST)
        self.register('second')
        self.connect()
        self.read = self.enterContext(patch.object(self.keys, 'chatgpt_record', wraps=self.keys.chatgpt_record))

    def register(self, host, scopes=(PLAN,)):
        records = Records(Path(self.folder), self.keys, host)
        tokens = Tokens('test-id', SECRET, 'test-refresh', scopes, time.time(), 3600, None)
        records.save(records.slot, Registration(subject='test-subject', client_id='client-' + host, tokens=tokens))
        records.mark('signedIn')

    def connect(self):
        self.context.providers.transport = self.transport
        self.storage.credentials = self.keys
        self.sessions = self.context.chatgpt = Sessions(Path(self.folder), self.keys, self.storage.get_host)
        self.addCleanup(self.sessions.close)
        self.assertTrue(self.sessions.state(HOST).plan)
        self.assertTrue(self.sessions.state('second').plan)
        catalog = self.context.services.catalog
        other = catalog.models.side_effect
        catalog.models.side_effect = lambda connection, *args, **kw: (
            ModelCatalog.models(catalog, connection, *args, **kw) if connection.kind == 'chatgpt'
            else other(connection, *args, **kw))

    def cold(self):
        """The daemon started again on markers of an earlier build, which do not say whether plan use was granted."""
        for marker in Path(self.folder).glob('chatgpt-session-*'):
            marker.write_bytes(marker.read_bytes()[:READ])
        self.sessions = self.context.chatgpt = Sessions(Path(self.folder), self.keys, self.storage.get_host)
        self.addCleanup(self.sessions.close)
        self.assertEqual(self.sessions.snapshot(HOST).status, 'unchecked')
        self.clear()

    def clear(self):
        self.read.reset_mock()
        self.renew.reset_mock()
        self.sent_http.reset_mock()
        self.transport.posts.clear()

    def silent(self):
        self.read.assert_not_called()
        self.renew.assert_not_called()
        self.sent_http.assert_not_called()
        self.assertFalse(self.transport.posts)


class OperationTests(Fixture, Case):
    leave_out = ('chat', 'agent', 'tool', 'recipe')

    def setUp(self):
        super().setUp()
        self.watch()

    def watch(self):
        self.first, self.second = self.window(), self.window()
        self.notices, self.elsewhere = queue.Queue(), []
        self.first.listen_changes(lambda event: self.notices.put(event['params']) if event['method'] == names.PLAN_ASK else None)
        self.second.listen_changes(lambda event: self.elsewhere.append(event) if event['method'] == names.PLAN_ASK else None)

    def question(self, task, action):
        item = self.notices.get(timeout=WAIT)
        self.assertIsNone(own.violation(names.PLAN_ASK, item))
        self.assertEqual((item['taskId'], item['action'], item['model']), (task['id'], action, SLUG))
        self.assertNotIn(PROMPT, str(item))
        return item

    def catalogues(self):
        yield 'cold'
        item = self.first.prepare_plan(dict(hostId=HOST, action='list'))
        listed = self.first.answer_plan(answer(item))
        self.assertEqual(listed['models'][0]['name'], SLUG)
        self.assertGreater(self.read.call_count, 0)
        self.clear()
        yield 'warm'

    def test_only_the_requesting_window_may_finish_or_cancel_a_host_attempt(self):
        given = dict(id=HOST, generation=0, consent=False)
        made = own.result('hosts/signIn', self.first.sign_in_host(given))
        self.assertIn('state=', made['opens'])
        attempt = dict(id=HOST, attemptId=made['attemptId'])
        self.assertRaises(EngineError, self.second.finish_host_sign_in, attempt)
        self.assertRaises(EngineError, self.second.give_up_host_sign_in, attempt)
        self.assertEqual(self.second.host_status(dict(id=HOST))['status'], 'waiting')
        self.assertEqual(self.first.give_up_host_sign_in(attempt), {})
        self.assertRaises(EngineError, self.first.finish_host_sign_in, attempt)
        self.first.sign_in_host(given)
        self.first.close()
        until(lambda: self.second.host_status(dict(id=HOST))['plan'])
        self.assertRaises(EngineError, self.second.sign_out_host, dict(id=HOST, generation=4))
        self.assertTrue(self.second.host_status(dict(id=HOST))['plan'])

    def test_fixed_plan_host_and_api_key_share_no_credentials(self):
        saved = self.first.add_host(dict(name='API', provider='openai_official', url=URL, apiKey='only-this-key'))
        before = dict(self.keys.saved)
        self.assertIn('only-this-key', before.values())
        for fields in (dict(apiKey='only-this-key'), dict(sessionOnly=True), dict(clearKey=True),
                       dict(url=URL + '/other'), dict(provider='openai_official', apiKey='only-this-key')):
            self.assertRaises(EngineError, self.first.update_host, dict(id=HOST, **fields))
        self.assertRaises(EngineError, self.first.update_host, dict(id=saved['id'], provider='chatgpt'))
        self.assertRaises(EngineError, self.first.test_host, dict(provider='chatgpt', url=URL, apiKey='only-this-key'))
        self.assertRaises(EngineError, self.first.add_host, dict(provider='chatgpt', name='x', url=URL, apiKey='x'))
        self.assertRaises(ValueError, self.storage.update_host, HOST, 'x', URL + '/other')
        for key, provider in ((HOST, 'openai_official'), (saved['id'], 'chatgpt'), (HOST, 'chatgpt')):
            self.assertRaises(ValueError, self.storage.save_host, 'x', URL, host_id=key, provider=provider, api_key='x')
        made = own.result('hosts/update', self.first.update_host(dict(id=HOST, paid=False)))
        self.assertTrue(made['paid'])
        self.assertFalse(made['hasKey'])
        self.assertEqual(self.keys.saved, before)
        self.silent()

    def test_signed_in_exports_and_existing_api_key_call(self):
        self.context.providers.credentials = self.keys
        saved = self.first.add_host(dict(name='API', provider='openai_official', url=URL, apiKey='only-this-key'))
        self.first.update_host(dict(id=HOST, name='Work'))
        self.first.update_host(dict(id=saved['id'], name='API renamed'))
        provider = self.context.providers.connection(self.storage.get_host(saved['id']))

        def listed(address, data, method, timeout, cancel, prepare, **kwargs):
            message = Soup.Message.new(method, address())
            prepare(message, cancel)
            self.assertEqual(message.get_request_headers().get_one('Authorization'), 'Bearer only-this-key')
            return dict(data=[dict(id='gpt-4o')])

        with patch.object(self.transport, 'request', listed, create=True):
            self.assertEqual(provider.list_models(cancellable=Gio.Cancellable())[0]['name'], 'gpt-4o')
        self.silent()
        self.transport.replies = [[DELTA, FINISH]]
        task = self.first.send(chat_run.send_params(self.plan, PROMPT))
        self.first.answer_plan(answer(self.question(task, 'chat')))
        self.reach(task['id'], rec.COMPLETED)
        settings, _ = read_whole(self.first, self.first.export_settings()['artifactId'])
        export = self.first.export_session(dict(contextId=task['contextId'], format='json'))
        history, _ = read_whole(self.first, export['artifactId'])
        self.assertIn(PROMPT.encode(), history)
        self.assertIn(b'Work', settings)
        for secret in ('only-this-key', SECRET, self.sessions.snapshot(HOST).label, 'test-subject',
                       self.sessions.history_tag(HOST, 0), 'client-' + HOST, 'test-refresh', 'sessionGeneration'):
            self.assertNotIn(secret.encode(), settings + history)

    def test_private_discovery_and_no_ambient_traffic(self):
        for cache in self.catalogues():
            with self.subTest(cache=cache):
                args = dict(action='list', hostId=HOST)
                item = own.result('plans/prepare', self.first.prepare_plan(args))
                self.assertRaises(ClientNotPermittedError, self.second.answer_plan, answer(item))
                self.assertRaises(InvalidParamsError, self.first.answer_plan, answer(item, hostId='second'))
                self.assertRaises(InvalidParamsError, self.first.prepare_plan, dict(args, approved=True))
                self.assertEqual(self.first.answer_plan(answer(item, 'decline')), {})
                self.assertRaises(ClientNotPermittedError, self.first.answer_plan, answer(item))
                self.assertRaises(EngineError, self.first.list_models, dict(hostId=HOST, kind='chat'))
                self.assertRaises(EngineError, self.first.get_model, TARGET)
                self.assertFalse(self.first.test_host(dict(id=HOST))['ok'])
                self.silent()
        for action, fields, key in [('get', dict(model=SLUG), 'details'), ('test', {}, 'ok')]:
            item = self.first.prepare_plan(dict(action=action, hostId=HOST, **fields))
            result = own.result('plans/answer', self.first.answer_plan(answer(item)))
            self.assertTrue(result[key])
            self.assertRaises(ClientNotPermittedError, self.first.answer_plan, answer(item))
        self.assertEqual(self.sent_http.call_count, 2)

    def test_out_of_scope_callers_and_claimed_window(self):
        for cache in self.catalogues():
            with self.subTest(cache=cache):
                for kind in ('command', 'notification', 'search', 'window'):
                    self.marked = kind == 'window'
                    client = EngineClient(Connection.open(self.path, hello('test', '0', kind)))
                    self.addCleanup(client.close)
                    self.assertRaises(ClientNotPermittedError, client.prepare_plan, dict(hostId=HOST, action='list'))
                    params = chat_run.send_params(self.plan, PROMPT)
                    if self.marked:
                        self.assertRaises(ClientNotPermittedError, client.send, params)
                    else:
                        self.assertEqual(client.send(params)['status']['state'], rec.REJECTED)
                self.marked = False
                for record in [dict(kind='generate', target=TARGET), dict(kind='comparison', targets=[TARGET, LOCAL]),
                               dict(kind='conversation', participants=[dict(target=TARGET), dict(target=LOCAL)], rounds=1)]:
                    params = rec.send_params(request.request_message(PROMPT), record)
                    self.assertEqual(self.first.send(params)['status']['state'], rec.REJECTED)
                self.assertEqual(self.first.send(chat_run.send_params(self.plan, PROMPT, quick=True))['status']['state'],
                                 rec.REJECTED)
                self.assertEqual(self.engine.send(params)['status']['state'], rec.REJECTED)
                task = self.first.send(request.send_params(PROMPT, TARGET, tools=[]))
                item = self.question(task, 'agent')
                self.assertRaises(ClientNotPermittedError, self.second.answer_plan, answer(item))
                self.assertRaises(ClientNotPermittedError, self.second.send,
                                  request.steer_params(task['id'], task['contextId'], 'Injected'))
                self.first.answer_plan(answer(item, 'decline'))
                self.reach(task['id'], rec.FAILED)
                self.assertRaises(ClientNotPermittedError, self.first.answer_plan, answer(item))
                self.assertNotIn(item['operationId'], str(self.stored(task['id'])) + str(self.db.runs.get_run(task['id'])))
                self.assertFalse(self.elsewhere)
                self.silent()
                self.assertFalse(self.calls)

    def test_decline_and_stop_leave_the_whole_unsent_turn_out(self):
        for stop in (False, True):
            self.clear()
            params = chat_run.send_params(self.plan, PROMPT)
            params['message']['parts'].append(rec.raw_part(b'Private file', 'text/plain', 'draft.txt'))
            task = self.first.send(params)
            item = self.question(task, 'chat')
            if stop:
                self.first.cancel_task(dict(id=task['id']))
                self.reach(task['id'], rec.CANCELED)
            else:
                self.first.answer_plan(answer(item, 'decline'))
                self.reach(task['id'], rec.FAILED)
            self.silent()
            self.transport.replies = [[DELTA, FINISH]]
            later = self.first.send(chat_run.send_params(self.plan, 'Only this.', context_id=task['contextId']))
            self.first.answer_plan(answer(self.question(later, 'chat')))
            self.reach(later['id'], rec.COMPLETED)
            self.assertEqual(self.transport.posts[-1]['input'], [dict(role='user', content='Only this.')])

    def test_detach_cancels_only_its_own_discovery(self):
        def start(client, item):
            replied = Future()

            def work():
                try:
                    replied.set_result(client.answer_plan(answer(item)))
                except Exception as exc:
                    replied.set_exception(exc)
            threading.Thread(target=work, daemon=True).start()
            return replied

        for action in ('test', 'list'):
            self.watch()
            entered, other, release = threading.Event(), threading.Event(), threading.Event()
            original = self.transport.response
            blocked = []

            @contextmanager
            def wait_here(*args, **kwargs):
                if not blocked:
                    blocked.append(args[4])
                    entered.set()
                else:
                    other.set()
                self.assertTrue(release.wait(WAIT))
                with original(*args, **kwargs) as out:
                    yield out
            with patch.object(self.transport, 'response', wait_here):
                first = start(self.first, self.first.prepare_plan(dict(hostId=HOST, action=action)))
                try:
                    self.assertTrue(entered.wait(WAIT))
                    if action == 'list':
                        second = start(self.second, self.second.prepare_plan(dict(hostId=HOST, action=action)))
                        # Hold both responses. A fast second request could finish between polls.
                        self.assertTrue(other.wait(WAIT))
                    self.first.close()
                    until(blocked[0].is_cancelled)
                finally:
                    release.set()
                self.assertIsNotNone(first.exception(WAIT))
                if action == 'list':
                    self.assertEqual(second.result(WAIT)['models'][0]['name'], SLUG)

    def test_answering_a_search_run_does_not_promote_it(self):
        self.db.settings.set('approval.paid', 'never')
        search = EngineClient(Connection.open(self.path, hello('test', '0', 'search')))
        self.addCleanup(search.close)
        entered, release = threading.Event(), threading.Event()
        self.script.append(gated(entered, release, piece(calls=[call('generate_text', model=MODEL, prompt='One')]), done()))
        task = search.send(request.send_params(PROMPT, LOCAL, tools=['generate_text']))
        try:
            self.assertTrue(entered.wait(WAIT))
            self.first.pause(dict(taskId=task['id']))
        finally:
            release.set()
        waiting = self.reach(task['id'], *rec.WAITING)
        self.assertTrue(self.db.runs.get_run(task['id'])['request']['noPlan'])
        self.script += [answering(piece(calls=[call('generate_text', model=MODEL, prompt='Two')]), done()),
                        answering(piece('Finished'), done())]
        self.first.send(request.pause_answer_params(task['id'], self.asked(task['id'])['id'], waiting['generation']))
        self.reach(task['id'], rec.COMPLETED)
        self.assertTrue(self.notices.empty())
        self.silent()

    def test_expiry_stop_stale_host_and_quota(self):
        with patch.object(plans, 'SECONDS', .05):
            task = self.first.send(chat_run.send_params(self.plan, PROMPT))
            item = self.question(task, 'chat')
            self.reach(task['id'], rec.FAILED)
            self.assertRaises(ClientNotPermittedError, self.first.answer_plan, answer(item))
        task = self.first.send(chat_run.send_params(self.plan, PROMPT))
        item = self.question(task, 'chat')
        self.first.cancel_task(dict(id=task['id']))
        self.assertRaises(ClientNotPermittedError, self.first.answer_plan, answer(item))
        self.reach(task['id'], rec.CANCELED)
        item = self.first.prepare_plan(dict(hostId=HOST, action='list'))
        self.db.hosts.update_host(HOST, 'Renamed', URL, False, 'chatgpt')
        self.assertRaises(ClientNotPermittedError, self.first.answer_plan, answer(item))
        self.sessions.usage_limit(HOST, 0)
        with self.assertRaises(ClientNotPermittedError) as error:
            self.first.prepare_plan(dict(hostId=HOST, action='test'))
        self.assertEqual(error.exception.data['recovery'], 'usage')
        self.silent()

    def test_role_prompt_and_steps(self):
        self.db.settings.bind_role('orchestrator', HOST, SLUG)
        self.db.settings.bind_role('writer', HOST, SLUG)
        for cache in self.catalogues():
            with self.subTest(cache=cache):
                made = self.first.send(request.recipe_params(document=steps(('generate_text', dict(prompt='Hi')))))
                self.reach(made['id'], *rec.TERMINAL)
                for action, params in [('agent', request.send_params(PROMPT, tools=[])),
                                       ('recipe', request.recipe_params(document=prompted(PROMPT)))]:
                    task = self.first.send(params)
                    self.first.answer_plan(answer(self.question(task, action), 'decline'))
                    self.reach(task['id'], rec.FAILED)
                self.silent()
        self.transport.replies = [[DELTA, FINISH]]
        task = self.first.send(request.recipe_params(document=prompted(PROMPT)))
        self.first.answer_plan(answer(self.question(task, 'recipe')))
        self.reach(task['id'], rec.COMPLETED)
        self.assertEqual(len(self.transport.posts), 1)

    def test_background_is_per_run_and_stop_wins(self):
        for background, stop in ((False, False), (True, False), (True, True)):
            self.watch()
            self.clear()
            entered, release = threading.Event(), threading.Event()
            self.transport.replies = [[DELTA, FINISH]]
            original = self.transport.response

            @contextmanager
            def wait_here(*args, **kwargs):
                entered.set()
                self.assertTrue(release.wait(WAIT))
                with original(*args, **kwargs) as out:
                    yield out
            with patch.object(self.transport, 'response', wait_here):
                task = self.first.send(chat_run.send_params(self.plan, PROMPT))
                item = self.question(task, 'chat')
                self.first.answer_plan(answer(item, **({'afterClose': True} if background else {})))
                try:
                    self.assertTrue(entered.wait(WAIT))
                    owner = self.engine._runs[task['id']].plan_access.holder
                    self.first.close()
                    until(lambda: owner.gone)
                    if stop:
                        self.second.cancel_task(dict(id=task['id']))
                finally:
                    release.set()
                if background and not stop:
                    self.reach(task['id'], rec.COMPLETED)
                    self.assertEqual(len(self.transport.posts), 1)
                else:
                    self.reach(task['id'], rec.CANCELED)
                    self.read.assert_not_called()
                    self.assertFalse(self.transport.posts)

    def test_sign_out_while_queued_and_plan_off(self):
        gate = self.sessions._entry(HOST)
        gate.lane.acquire()
        try:
            task = self.first.send(chat_run.send_params(self.plan, PROMPT))
            item = self.question(task, 'chat')
            self.first.answer_plan(answer(item))
            until(lambda: self.sent_http.called)
            ended = threading.Thread(target=self.sessions.sign_out, args=(HOST,), daemon=True)
            ended.start()
            until(lambda: gate.ending)
        finally:
            gate.lane.release()
        ended.join(WAIT)
        self.assertFalse(ended.is_alive())
        self.reach(task['id'], rec.FAILED, rec.CANCELED)
        self.assertEqual(self.read.call_count, 2)  # sign-out reads the old record and verifies its replacement
        self.renew.assert_not_called()
        self.assertFalse(self.transport.posts)
        self.register('second', ())
        self.assertFalse(self.sessions.state('second').plan)
        self.clear()
        self.assertRaises(ClientNotPermittedError, self.first.prepare_plan, dict(hostId='second', action='list'))
        self.silent()

    def test_a_remembered_grant_asks_as_before_and_a_check_that_finds_it_gone_tells_the_window(self):
        self.sessions = self.context.chatgpt = Sessions(Path(self.folder), self.keys, self.storage.get_host)
        self.addCleanup(self.sessions.close)
        self.context.chatgpt.changed = self.storage.hosts_changed
        self.clear()
        shown = self.first.host_status(dict(id=HOST))
        self.assertEqual((shown['status'], shown['plan']), ('signedIn', True))
        task = self.first.send(chat_run.send_params(self.plan, PROMPT))
        item = self.question(task, 'chat')
        self.silent()
        self.first.answer_plan(answer(item, 'decline'))
        self.reach(task['id'], rec.FAILED)
        self.silent()
        told = queue.Queue()
        self.first.listen_changes(lambda event: told.put(event['params']) if event['method'] == own.HOSTS_CHANGED else None)
        self.assertTrue(self.first.host_status(dict(id=HOST, check=True))['plan'])
        records = self.sessions._entry(HOST).records
        saved = records.read()
        records.save(records.slot, replace(saved, tokens=replace(saved.tokens, scopes=())))
        self.assertTrue(told.empty())
        self.assertFalse(self.first.host_status(dict(id=HOST, check=True))['plan'])
        self.assertEqual(told.get(timeout=WAIT), {'hostIds': [HOST]})
        self.assertFalse(self.first.host_status(dict(id=HOST))['plan'])

    def test_pause_restart_needs_a_fresh_operation(self):
        task = self.first.send(request.send_params(PROMPT, TARGET, tools=[]))
        item = self.question(task, 'agent')
        self.first.pause(dict(taskId=task['id']))
        self.first.answer_plan(answer(item))
        waiting = self.reach(task['id'], *rec.WAITING)
        params = request.pause_answer_params(task['id'], self.asked(task['id'])['id'], waiting['generation'])
        self.assertRaises(ClientNotPermittedError, self.second.send, params)
        self.first.close()
        self.second.close()
        self.restart()
        self.connect()
        self.path += '2'
        server = Server(self.path, EngineService(self.engine, 'unix:' + self.path, '0'), marks=lambda sock: False).start()
        self.addCleanup(server.stop)
        self.watch()
        self.clear()
        self.assertRaises(ClientNotPermittedError, self.first.answer_plan, answer(item))
        self.first.send(params)
        fresh = self.question(task, 'agent')
        self.assertNotEqual(item['operationId'], fresh['operationId'])
        self.silent()
        self.transport.replies = [[DELTA, FINISH]]
        self.first.answer_plan(answer(fresh))
        self.reach(task['id'], rec.COMPLETED)
        self.assertEqual(len(self.transport.posts), 1)

    def test_both_mcp_doors_hide_plan_hosts_and_saved_agents(self):
        self.db.settings.add_allowed_model('mcp')
        self.db.settings.bind_role('writer', HOST, SLUG)
        self.assertFalse(self.db.settings.is_allowed('mcp', HOST, SLUG))
        self.assertIsNone(self.db.settings.resolve_role('writer', 'mcp').value)
        direct = self.agent('PersonalAgent', target=TARGET)
        bound = self.agent('RoleAgent', target=None, roles=dict(orchestrator=TARGET))
        self.allow(direct, bound, self.agent('Ordinary', tools=['generate_text']))
        self.assertRaises(agent_runs.Refused, agent_runs.request_of, self.engine,
                          agent_runs.Entry(self.engine.get_agent({'id': direct['id']}), self.work, []), 'mcp', 'outside')
        self.assertEqual(self.engine.send(request.send_params(PROMPT, TARGET), 'mcp')['status']['state'], rec.REJECTED)
        catalog = self.context.services.catalog
        original = catalog.request_models
        asked = []

        def listed(connection, cancel, *args, **kw):
            if connection.kind == 'chatgpt':
                if self.inspecting:
                    asked.append(connection.host_id)
                return original(connection, cancel, *args, **kw)
            future = Future()
            future.set_result([dict(name='one')])
            return future
        self.inspecting = False
        with patch.object(catalog, 'request_models', listed):
            for cache in self.catalogues():
                self.inspecting = True
                for http in (False, True):
                    with self.subTest(cache=cache, http=http):
                        client = self.client(http=http)
                        description = str(client.result('tools/list'))
                        self.assertIn('Ordinary', description)
                        for agent in ('PersonalAgent', 'RoleAgent'):
                            self.assertNotIn(agent, description)
                            self.refused(self.run_it(client, agent=agent), 'No agent named')
                        models = json.dumps(client.tool('list_models', {})['result'])
                        self.assertIn('Local', models)
                        self.assertNotIn('Personal', models)
                        self.assertNotIn(HOST, models)
                        result = client.tool('generate_text', dict(prompt='Do it', model=MODEL))['result']
                        self.assertTrue(result['isError'])
                        missing = client.tool('generate_text', dict(prompt='Do it', model=dict(MODEL, host='x')))
                        self.assertNotIn('Personal', str(missing))
                        self.script += [answering(piece(calls=[call('generate_text', model=MODEL, prompt='Ask')]), done()),
                                        answering(piece('Refused.'), done())]
                        found = self.run_it(client, agent='Ordinary')['structuredContent']
                        self.assertEqual(found['answer'], 'Refused.')
                        self.assertEqual([name for name, ending, code in self.ended(found['runId']) if ending != 'ok'],
                                         ['generate_text'])
                        self.assertFalse(asked)
                        self.silent()
                self.inspecting = False

    def test_already_selected_registration_can_follow_up_after_close(self):
        self.db.settings.set('approval.paid', 'never')
        self.transport.replies = [events(plan_call('generate_text', args=dict(prompt='Follow-up', model=MODEL))),
                                  [DELTA, FINISH], [DELTA, FINISH]]
        task = self.first.send(request.send_params(PROMPT, TARGET, tools=['generate_text']))
        self.first.answer_plan(answer(self.question(task, 'agent'), afterClose=True))
        self.first.close()
        self.reach(task['id'], rec.COMPLETED)
        self.assertEqual(len(self.transport.posts), 3)
        self.assertIn('Follow-up', str(self.transport.posts[1]))

    def test_other_registration_and_usage_scope(self):
        self.db.settings.set('approval.paid', 'never')
        self.transport.replies = [events(plan_call('generate_text', args=dict(prompt='Other', model=dict(MODEL, host='second')))),
                                  [DELTA, FINISH]]
        task = self.first.send(request.send_params(PROMPT, TARGET, tools=['generate_text']))
        item = self.question(task, 'agent')
        self.first.answer_plan(answer(item))
        extra = self.question(task, 'tool')
        self.assertEqual(extra['hostId'], 'second')
        self.assertRaises(ClientNotPermittedError, self.first.answer_plan, answer(item))
        self.first.answer_plan(answer(extra, 'decline'))
        self.reach(task['id'], rec.COMPLETED)
        self.assertEqual(len(self.transport.posts), 2)
        self.assertEqual({call.args[0] for call in self.read.call_args_list}, {HOST})
        self.assertNotIn(extra['operationId'], str(self.stored(task['id'])))

    def test_nested_role_on_a_cold_registration(self):
        self.cold()
        self.db.settings.set('approval.paid', 'never')
        self.db.rules.add('tool', tool='generate_text', host_id=HOST, model=SLUG)
        self.db.settings.bind_role('writer', HOST, SLUG)
        self.transport.replies = [[DELTA, FINISH]]
        for decision in ('decline', 'stale', 'allow'):
            self.script += [answering(piece(calls=[call('generate_text', prompt='By role', role='writer')]), done()),
                            answering(piece('Done'), done())]
            task = self.first.send(request.send_params(PROMPT, LOCAL, tools=['generate_text']))
            question = self.question(task, 'tool')
            self.silent()
            if decision == 'stale':
                self.db.hosts.update_host(HOST, 'Renamed', URL, False, 'chatgpt')
                self.assertRaises(ClientNotPermittedError, self.first.answer_plan, answer(question))
            else:
                self.first.answer_plan(answer(question, decision))
            self.reach(task['id'], *rec.TERMINAL)
            if decision != 'allow':
                self.silent()
        self.assertEqual(len(self.transport.posts), 1)

    def test_indirect_tool_and_subagent_are_separate_actions(self):
        self.db.settings.set_paid(HOST, False)
        self.assertTrue(self.db.settings.is_paid(HOST))
        self.db.settings.set('approval.paid', 'never')
        self.db.rules.add('tool', tool='generate_text', host_id=HOST, model=SLUG)
        self.db.settings.bind_role('writer', HOST, SLUG)
        for cache in self.catalogues():
            for operation, action in ((call('generate_text', prompt='Say something', model=MODEL), 'tool'),
                                      (call('generate_text', prompt='By role', role='writer'), 'tool'),
                                      (spawn('Child.', name='a', model=MODEL), 'subagent')):
                with self.subTest(cache=cache, action=action):
                    self.script.append(answering(piece(calls=[operation]), done()))
                    if action == 'subagent':
                        self.script.append(answering(piece(calls=[wait('a', seconds=2)]), done()))
                    self.script.append(answering(piece('Done'), done()))
                    task = self.first.send(request.send_params(PROMPT, LOCAL, tools=['generate_text', *subagents.NAMES]))
                    item = self.question(task, action)
                    self.silent()
                    self.assertRaises(ClientNotPermittedError, self.second.answer_plan, answer(item))
                    self.first.answer_plan(answer(item, 'decline'))
                    self.reach(task['id'], *rec.TERMINAL)
                    self.assertRaises(ClientNotPermittedError, self.first.answer_plan, answer(item))
                    self.silent()
        self.transport.replies = [[DELTA, FINISH]]
        self.script += [answering(piece(calls=[call('generate_text', prompt='By role', role='writer')]), done()),
                        answering(piece('Done'), done())]
        task = self.first.send(request.send_params(PROMPT, LOCAL, tools=['generate_text']))
        self.first.answer_plan(answer(self.question(task, 'tool')))
        self.reach(task['id'], rec.COMPLETED)
        self.assertEqual(len(self.transport.posts), 1)


class SummaryTests(Fixture, NowCase):
    def setUp(self):
        super().setUp()
        self.db.settings.set(SUMMARY_MODEL, TARGET)
        self.holder = self.engine.holder('window')
        self.addCleanup(self.engine.let_go, self.holder)
        self.questions = []
        self.holder.notify = self.decline

    def decline(self, method, item):
        self.questions.append(item)
        self.engine.answer_plan(answer(item, 'decline'), self.holder)

    def test_between_runs_disallowed_and_declined_never_use_the_key(self):
        session = self.begun()
        self.calls.clear()
        self.db.settings.set_allowed_models('agent', [('a41d', None)])
        for allowed in (False, True):
            if allowed:
                self.db.settings.add_allowed_model('agent', HOST)
            made = self.engine.compact_session(dict(contextId=session), self.holder)
            self.reach(made['taskId'], rec.FAILED)
            self.assertEqual(len(self.questions), int(allowed))
            self.assertFalse(self.calls)
            self.silent()

    def test_automatic_compact_asks_and_never_falls_back(self):
        self.kept(3600)
        self.db.settings.set(AUTOCOMPACT, True)
        send = self.engine.send
        with patch.object(self.engine, 'send', lambda params: send(params, holder=self.holder)):
            self.go(*[reading(number) for number in range(1, 5)], [piece('Done.'), done()])
        self.assertEqual({item['action'] for item in self.questions}, {'summary'})
        self.assertFalse(any(row['messages'][0]['content'].startswith(summary.OUTLINE) for row in self.calls))
        self.silent()
