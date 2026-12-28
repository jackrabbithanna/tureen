"""Scripted ChatGPT requests, with the fixed destinations checked before routing to loopback."""
import json
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from gi.repository import Gio

from host_kit import MemoryKeys
from src.chatgpt_oauth import PLAN, Tokens
from src.chatgpt_records import Records, Registration
from src.chatgpt_sessions import Learned, Sessions
from src.agent import loop, summary
from src.chat_run import Spent, ask_model, check_target, reply_cost, usage_of
from src.directory import Directory
from src.engine import own
from src.engine.events import TUREEN
from src.engine.hosts import HostCalls
from src.engine.run import Fail
from src.providers import ProviderError, RequestCancelled, Transport, too_long
from src.providers.chatgpt import ChatGPTProvider, LIMIT, OFFERED_SECONDS, USAGE, cache_key
from src.records import WireOptions
from src.sent_files import FILE_NAME
from src.services import Services
from src.tools.host_search import entry

URL = 'https://api.openai.com'
SLUG = 'gpt-5.4'
VISIBLE = dict(visibility='list', slug=SLUG, display_name='Visible')
LIST = dict(models=[VISIBLE, dict(visibility='list', slug='alpha', display_name='Other'),
                    dict(visibility='hide', slug='hidden'), dict(slug='absent')], data=[dict(id='key')])
USER = [dict(role='user', content='hello')]
DELTA = dict(type='response.output_text.delta', delta='hello')
FINISH = dict(type='response.completed', response=dict(status='completed', usage=dict(
    input_tokens=9, output_tokens=7, input_tokens_details=dict(cached_tokens=3, cache_write_tokens=1),
    output_tokens_details=dict(reasoning_tokens=4))))
SECRET = 'access-distinctive'


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        case = self.server.case
        raw = self.rfile.read(int(self.headers.get('Content-Length', 0)))
        case.calls.append((self.command, self.path, self.headers.get('Authorization'), json.loads(raw) if raw else None))
        if self.command == 'GET':
            status, content = case.lists.pop(0) if case.lists else (200, LIST)
            case.started.set()
            case.release.wait(5)
        else:
            status, content = case.answer(case.calls[-1][-1]) if callable(case.answer) else case.answer
        self.send_response(status)
        self.send_header('x-request-id', case.request_id)
        if status == 307:
            self.send_header('Location', '/wrong')
        self.end_headers()
        body = ''.join('data: ' + json.dumps(item) + '\n\n' for item in content) if isinstance(content, list) else (
            json.dumps(content))
        try:
            self.wfile.write(body.encode())
        except (BrokenPipeError, ConnectionResetError):
            pass

    do_POST = do_GET


class Loopback(Transport):
    def __init__(self, server):
        super().__init__()
        self.server = server

    def response(self, url, data, method, *args, **kwargs):
        path = {'GET': '/v1/models', 'POST': '/v1/responses'}[method]
        self.server.case.assertEqual(url, URL + path)
        return super().response(f'http://127.0.0.1:{self.server.server_port}{path}', data, method, *args, **kwargs)


class PlanTests(unittest.TestCase):
    def setUp(self):
        self.calls, self.lists = [], []
        self.answer = 200, [DELTA, FINISH]
        self.request_id = 'req_123'
        self.started, self.release = threading.Event(), threading.Event()
        self.release.set()
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        server.case = self
        thread = threading.Thread(target=server.serve_forever, args=(.02,), daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.services = Services()
        self.addCleanup(self.services.shutdown)
        self.addCleanup(self.release.set)
        self.keys = MemoryKeys()
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.sessions = Sessions(self.folder, self.keys, lambda host: dict(provider='chatgpt'))
        self.addCleanup(self.sessions.close)
        self.enterContext(patch('src.chatgpt_sessions.oauth.fetch', side_effect=AssertionError('unexpected renewal')))
        self.register('one', SECRET)
        self.register('two', 'other-access')
        self.provider = ChatGPTProvider(URL, 'one', transport=Loopback(server), sessions=self.sessions,
                                        generation=0, allows=lambda host, generation, model: True)
        self.read = self.enterContext(patch.object(self.keys, 'chatgpt_record', wraps=self.keys.chatgpt_record))

    def register(self, host, access, scopes=(PLAN,)):
        records = Records(self.folder, self.keys, host)
        tokens = Tokens('secret-id', access, 'secret-refresh', scopes, time.time(), 3600, None)
        records.save(records.slot, Registration(subject='secret-user', client_id='secret-client', tokens=tokens))
        records.mark('signedIn')

    def chat(self, model=SLUG, messages=USER, **kwargs):
        return list(self.provider.chat(model, messages, **kwargs))

    def pass_time(self, seconds=OFFERED_SECONDS):
        seen = self.sessions.learned('one', 0).models
        for model in seen:
            seen[model] -= seconds

    def asked(self):
        """The methods of the requests since it was last called."""
        methods = [call[0] for call in self.calls]
        self.calls.clear()
        return methods

    def test_one_model_list_serves_the_replies_that_follow(self):
        for _turn in range(3):
            self.chat()
        self.chat('alpha')  # in the same list
        self.assertEqual(self.asked(), ['GET'] + ['POST'] * 4)
        # Each reply shows the model again, however long the run goes on.
        for _turn in range(3):
            self.pass_time(OFFERED_SECONDS - 10)
            self.chat()
        self.assertEqual(self.asked(), ['POST'] * 3)
        self.pass_time()
        self.chat()
        self.assertEqual(self.asked(), ['GET', 'POST'])
        # A list read for the window serves too, and what a newer one leaves out is refused at once.
        self.pass_time()
        self.provider.list_models()
        self.chat()
        self.assertEqual(self.asked(), ['GET', 'POST'])
        self.lists = [(200, dict(models=[dict(VISIBLE, slug='new')]))] * 2
        self.provider.list_models()
        self.assertRaisesRegex(ProviderError, 'no longer available', self.chat)
        self.assertEqual(self.asked(), ['GET', 'GET'])

    def test_model_list_is_read_again_after_a_failure_or_a_new_sign_in(self):
        self.chat()
        self.answer = 404, dict(error=dict(code='model_not_found', param='model'))
        self.assertRaises(ProviderError, self.chat)
        self.assertEqual(self.asked(), ['GET', 'POST', 'POST'])
        self.lists = [(200, dict(models=[]))]
        self.assertRaisesRegex(ProviderError, 'no longer available', self.chat)
        self.assertEqual(self.asked(), ['GET'])
        self.answer = 200, [DELTA, FINISH]
        self.chat()
        list(replace(self.provider, host_id='two').chat(SLUG, USER))
        self.assertEqual(self.asked(), ['GET', 'POST'] * 2)
        late = self.sessions.learned('one', 0)
        entry = self.sessions._entry('one')
        with entry.lock:
            entry.generation += 1
        self.assertRaises(ProviderError, self.chat)
        self.assertFalse(self.calls)
        list(replace(self.provider, generation=1).chat(SLUG, USER))
        self.assertEqual(self.asked(), ['GET', 'POST'])
        self.assertIsNot(self.sessions.learned('one', 1), late)

    def test_kept_model_list_grants_nothing(self):
        self.chat()
        self.asked()
        self.read.reset_mock()
        for denied in (None, lambda host, generation, model: model is None):
            self.assertRaises(ProviderError, list, replace(self.provider, allows=denied).chat(SLUG, USER))
        self.assertFalse(self.calls)
        self.read.assert_not_called()

    def test_cache_key_is_one_for_a_conversation(self):
        brief = [dict(role='system', content='brief')]
        more = [dict(role='assistant', content='hello'), dict(role='user', content='again')]
        for messages in (brief + USER, brief + USER + more, brief + more[1:], USER):
            self.chat(messages=messages)
        first, second, other, bare = [call[-1]['prompt_cache_key'] for call in self.calls if call[0] == 'POST']
        self.assertEqual(first, second)
        self.assertEqual(len({first, other, bare}), 3)
        for key in (first, other, bare):
            self.assertRegex(key, '^[0-9a-f]{32}$')

    def test_refused_cache_key_is_left_out_from_then_on(self):
        code = 'subscription_sharing_unsupported_capability'
        for refusal in (dict(error=dict(code=code, param='prompt_cache_key')),
                        dict(detail='Unsupported parameter: prompt_cache_key')):
            with self.subTest(refusal=refusal):
                self.answer = lambda body, no=refusal: (
                    (400, no) if 'prompt_cache_key' in body else (200, [DELTA, FINISH]))
                with self.assertLogs('src.providers.chatgpt', 'WARNING') as logged:
                    self.assertEqual(self.chat()[0], dict(message=dict(content='hello')))
                self.assertNotIn(SECRET, str(logged.output))
                self.chat()
                sent = [call[-1] for call in self.calls if call[0] == 'POST']
                self.assertEqual(['prompt_cache_key' in body for body in sent], [True, False, False])
                self.assertEqual({**sent[0], 'prompt_cache_key': None}, {**sent[1], 'prompt_cache_key': None})
                self.assertEqual(self.asked()[0], 'GET')
                self.sessions._entry('one').learned = Learned(0)

    def test_only_a_refusal_of_the_cache_key_is_sent_again(self):
        named = dict(code='subscription_sharing_unsupported_capability', param='prompt_cache_key')
        for answer, posts in (((400, dict(error=dict(named, param='input'))), 1), ((400, dict(detail='No.')), 1),
                              ((200, [DELTA, dict(type='error', status=400, **named)]), 1),
                              ((400, dict(error=named)), 2)):
            with self.subTest(answer=answer):
                self.answer = answer
                self.assertRaises(ProviderError, self.chat)
                self.assertEqual(self.asked(), ['GET'] + ['POST'] * posts)

    def test_probe_and_two_turns(self):
        self.assertIn('2', self.provider.probe())
        self.assertEqual(self.calls, [('GET', '/v1/models', 'Bearer ' + SECRET, None)])
        self.assertEqual(self.provider.list_models(), [dict(name=SLUG, display_name='Visible'),
                                                       dict(name='alpha', display_name='Other')])
        messages = [dict(role='system', content='brief'), *USER]
        first = self.chat(messages=messages)
        self.assertEqual(first[0], dict(message=dict(content='hello')))
        self.assertEqual(first[-1], dict(done=True, done_reason='stop', message=dict(content=''), prompt_eval_count=9,
                                         eval_count=7, prompt_eval_cached_count=3, prompt_eval_cache_write_count=1,
                                         eval_reasoning_count=4))
        details = self.provider.show_model(SLUG)
        self.assertIsNone(reply_cost(details, usage_of('chatgpt', SLUG, first[-1]), first[-1]))
        extra = [dict(role='assistant', content='hello'), dict(role='user', content='again')]
        self.chat(messages=messages + extra, thinking='medium')
        items = [dict(role='developer', content='brief'), *USER]
        body = dict(model=SLUG, input=items, store=False, stream=True, prompt_cache_key=cache_key(items))
        self.assertEqual([call for call in self.calls if call[0] == 'POST'], [
            ('POST', '/v1/responses', 'Bearer ' + SECRET, body),
            ('POST', '/v1/responses', 'Bearer ' + SECRET, dict(body, input=items + extra, reasoning=dict(effort='medium')))])
        self.assertFalse(self.sessions._entry('one').active)

    def test_disappeared_or_unlisted_slug_has_no_post(self):
        self.services.catalog.request_models(self.provider).result(5)
        self.pass_time()
        self.lists = [(200, dict(models=[], data=[dict(id=SLUG)]))]
        for model in (SLUG, 'hidden', 'absent', 'key'):
            self.assertRaisesRegex(ProviderError, 'no longer available', self.chat, model)
        self.assertEqual([item[0] for item in self.calls], ['GET'] * 5)

    def test_inputs_and_options_are_allowlisted(self):
        known, unknown = (self.provider.show_model(name) for name in (SLUG, 'alpha'))
        self.assertEqual(unknown, dict(capabilities=['completion'], thinking_levels=[]))
        self.assertIn('medium', known['thinking_levels'])
        self.assertTrue(self.provider.model_capabilities(known).documents)
        self.assertFalse(self.provider.model_capabilities(unknown).documents)
        self.assertFalse(self.provider.capabilities.exact_count)
        self.assertTrue(self.provider.model_capabilities(known).web_search)
        self.assertFalse(self.provider.model_capabilities(unknown).web_search)
        self.assertIn('num_predict', self.provider.capabilities.left_out)
        self.chat(messages=[dict(USER[0], images=['YQ=='], documents=[{'data': 'Yg=='}])])
        self.assertEqual(self.calls[-1][-1]['input'], [dict(role='user', content=[
            dict(type='input_file', filename=FILE_NAME, file_data='data:application/pdf;base64,Yg=='),
            dict(type='input_text', text='hello'), dict(type='input_image', image_url='data:image/png;base64,YQ==')])])
        self.calls.clear()
        for name in ('previous_response_id', 'conversation', 'background', 'max_output_tokens', 'max_tool_calls',
                     'service_tier', 'speed', 'verbosity', 'tools', 'format', 'logprobs', 'top_logprobs',
                     'keep_alive', 'temperature', 'top_p', 'seed', 'stop', 'num_predict', 'future'):
            for given in ({name: True}, {'options': {name: True}}):
                self.assertRaises(ProviderError, self.chat, **given)
        for options in (dict(thinking='high'), dict(images=['YQ==']), dict(messages=[dict(USER[0], documents=[
                {'data': 'Yg=='}])])):
            self.assertRaises(ProviderError, self.chat, 'alpha', **options)
        self.assertRaises(ProviderError, self.chat, images=['data:text/plain;base64,YQ=='])
        self.assertRaises(ProviderError, self.chat, messages=[dict(role='user', content=[dict(type='input_image')])])
        self.assertFalse(self.calls)

    def test_plan_search_alone_and_unavailable_models(self):
        tools = [entry(7, 1)]
        for model in ('alpha', 'gpt-4.1-nano', SLUG + '-future'):
            self.assertRaisesRegex(ProviderError, 'Turn off web search', self.chat, model, tools=tools)
        self.assertRaises(ProviderError, self.chat, tools=[entry(1, 0)])
        self.assertRaises(ProviderError, self.chat, tools=tools * 2)
        self.assertFalse(self.calls)
        self.chat(tools=tools)
        self.assertEqual(self.calls[-1][-1], dict(input=USER, model=SLUG, store=False, stream=True,
                                                 prompt_cache_key=cache_key(USER), tools=[dict(type='web_search')],
                                                 include=['web_search_call.action.sources']))

    def test_plan_search_errors_do_not_replay(self):
        tools = [entry(None)]
        refused = dict(error=dict(code='subscription_sharing_unsupported_capability', param='tools[0]', message=SECRET))
        denied = dict(type='response.failed', response=dict(error=dict(code='workspace_policy', message=SECRET)))
        limit = dict(type='error', code=LIMIT, message=SECRET)
        for status, response, words in ((400, refused, 'Turn off web search'), (200, [denied], 'Turn off web search'),
                                        (200, [DELTA], 'before completion'), (200, [DELTA, limit], 'Manage usage')):
            self.calls.clear()
            self.answer = status, response
            chunks = []
            with self.assertRaisesRegex(ProviderError, words) as caught:
                chunks.extend(self.provider.chat(SLUG, USER, tools=tools))
            self.assertNotIn(SECRET, str(vars(caught.exception)))
            self.assertEqual([row[0] for row in self.calls], ['GET', 'POST'])
            self.assertEqual(chunks, [dict(message=dict(content='hello'))] if status == 200 and DELTA in response else [])
        self.assertTrue(self.sessions.usage_paused('one', 0))

    def test_plan_search_mixed_namespace_refusal(self):
        parameter = 'tools[0].tools[0].parameters'
        self.answer = 400, dict(error=dict(code='subscription_sharing_unsupported_capability', param=parameter))
        local = dict(type='function', function=dict(name='read', parameters=dict(type='object')))
        with self.assertRaises(ProviderError) as caught:
            self.chat(tools=[entry(3), local])
        self.assertIn(parameter, str(caught.exception))
        self.assertEqual(caught.exception.diagnostics['recovery'], 'unsupported')

    def test_refused_before_cache_and_token_and_again_at_transport(self):
        catalog = self.services.catalog
        denied = replace(self.provider, allows=None)
        for warm in (False, True):
            if warm:
                catalog.request_models(self.provider).result(5)
                catalog.details(self.provider, SLUG)
                self.calls.clear()
                self.read.reset_mock()
            for connection in (denied, replace(self.provider, url=URL + '/other'), replace(self.provider, generation=9)):
                self.assertRaises(ProviderError, catalog.request_models(connection).result, 5)
                self.assertRaises(ProviderError, catalog.cached_list, connection, 'models')
                self.assertRaises(ProviderError, catalog.cached_details, connection, SLUG)
                self.assertRaises(ProviderError, list, connection.chat(SLUG, USER))
            self.assertFalse(self.calls)
            self.read.assert_not_called()
        late = replace(self.provider, allows=lambda *args: not self.read.called)
        self.assertRaises(ProviderError, late.list_models)
        self.assertTrue(self.read.called)
        self.assertFalse(self.calls)
        self.assertFalse(self.sessions._entry('one').active)
        self.register('one', SECRET, ())
        self.assertRaises(ProviderError, self.chat)
        self.assertFalse(self.calls)

    def test_registration_change_during_discovery(self):
        self.release.clear()
        catalog = self.services.catalog
        waiting = catalog.request_models(self.provider)
        self.assertTrue(self.started.wait(4))
        entry = self.sessions._entry('one')
        with entry.lock:
            entry.generation += 1
        self.register('one', 'replacement')
        self.lists = [(200, dict(models=[dict(VISIBLE, slug='new')]))]
        new = replace(self.provider, generation=1)
        fresh = catalog.request_models(new)
        self.release.set()
        self.assertRaises(RequestCancelled, waiting.result, 5)
        self.assertEqual(fresh.result(5)[0]['name'], 'new')
        self.assertEqual(catalog.cached_list(new, 'models'), ['new'])
        self.assertEqual(self.calls[1][2], 'Bearer replacement')
        self.assertEqual(catalog.request_models(replace(new, host_id='two', generation=0)).result(5)[0]['name'], SLUG)
        self.assertEqual(self.calls[2][2], 'Bearer other-access')

    def test_window_drops_answers_after_a_change(self):
        directory = Directory(None, self.services)
        host = dict(id='one', provider='chatgpt', hostname=URL, session_generation=0)
        directory.hosts = [host]
        generation = directory.model_generation(host)
        directory.remember_model('one', SLUG, {'old': True}, generation)
        self.assertEqual(directory.model('one', SLUG), {'old': True})
        self.release.clear()

        def old():
            self.started.set()
            self.release.wait(4)
            return 'old'
        waiting = directory.shared(host, 'models', old)
        self.assertTrue(self.started.wait(4))
        updated = dict(host, session_generation=1)
        directory.hosts = [updated]
        self.assertEqual(directory.shared(updated, 'models', lambda: 'new').result(4), 'new')
        self.release.set()
        self.assertRaises(RequestCancelled, waiting.result, 4)
        directory.remember_model('one', SLUG, {'late': True}, generation)
        self.assertIsNone(directory.model('one', SLUG))
        generation = directory.model_generation(updated)
        directory.forget_models()
        self.assertTrue(directory.current_models(updated, generation))
        directory.forget_models('one', registration=True)
        directory.remember_model('one', SLUG, {'late': True}, generation)
        self.assertIsNone(directory.model('one', SLUG))

    def test_redirects_and_safe_retry_only_on_discovery(self):
        self.lists = [(307, {})]
        self.assertRaises(ProviderError, self.provider.probe)
        self.answer = 307, {}
        self.assertRaises(ProviderError, self.chat)
        self.assertEqual([call[1] for call in self.calls], ['/v1/models', '/v1/models', '/v1/responses'])
        self.lists = [(503, dict(detail='later')), (503, dict(detail='later'))]
        with patch('src.providers.chatgpt.time.sleep') as sleep:
            self.assertRaises(ProviderError, self.provider.list_models)
            sleep.assert_called_once_with(.25)
        self.assertEqual(len(self.calls), 5)
        self.assertTrue(self.sessions.state('one').plan)

    def test_http_and_stream_recovery(self):
        cases = [(LIMIT, 429, 'usage'), ('subscription_sharing_user_not_eligible', 403, 'restricted'),
                 ('chatpass_v2_scope_not_authorized', 403, 'restricted'), ('policy_violation', 400, 'restricted'),
                 ('chatpass_v2_invalid_authorization_context', 400, 'session'),
                 ('subscription_sharing_invalid_user', 400, 'session'), ('unknown', 401, 'session'),
                 ('subscription_sharing_usage_unavailable', 503, 'temporary'),
                 ('subscription_sharing_user_unavailable', 400, 'temporary'), ('other', 503, 'temporary'),
                 ('subscription_sharing_unsupported_capability', 400, 'unsupported'),
                 ('subscription_sharing_route_not_supported', 404, 'unsupported')]
        for code, status, remedy in cases:
            for streamed in (False, True):
                with self.subTest(code=code, streamed=streamed):
                    self.calls.clear()
                    error = dict(message='secret-refresh ' + SECRET, code=code, param='temperature', type='invalid')
                    self.answer = (200, [DELTA, dict(type='response.failed', response=dict(error=error),
                                                     status=status), FINISH]) if streamed else (status, dict(error=error))
                    result = []
                    with self.assertRaises(ProviderError) as raised:
                        result.extend(self.provider.chat(SLUG, USER))
                    exc = raised.exception
                    self.assertEqual(result, [dict(message=dict(content='hello'))] if streamed else [])
                    self.assertEqual((exc.status, exc.code), (status, code))
                    info = exc.diagnostics
                    self.assertEqual((info['param'], info['shape'], info['requestId'], info['type'], info['recovery']),
                                     ('temperature', 'error', 'req_123', 'invalid', remedy))
                    self.assertNotIn('secret-refresh', str(exc) + str(vars(exc)))
                    self.assertNotIn(SECRET, str(exc) + str(vars(exc)))
                    if remedy == 'session':
                        self.assertEqual((info['plan'], info['session']), (True, 'signedIn'))
                    if remedy == 'usage':
                        self.assertIn(USAGE, str(exc))
                        self.read.reset_mock()
                        self.assertRaises(ProviderError, self.chat)
                        self.read.assert_not_called()
                        self.sessions.usage_limit('one', 0, reviewed=True)
                    self.assertEqual([call[0] for call in self.calls], ['GET', 'POST'])

    def test_plain_detail_is_never_a_code_or_secret_and_event_error_cannot_retry(self):
        self.request_id = SECRET
        self.answer = 400, dict(detail=LIMIT)
        with self.assertRaises(ProviderError) as raised:
            self.chat()
        self.assertIsNone(raised.exception.code)
        self.assertEqual(raised.exception.diagnostics['shape'], 'detail')
        self.assertIsNone(raised.exception.diagnostics['requestId'])
        self.answer = 200, [DELTA, dict(type='error', code='context_length_exceeded', param=SECRET, message=SECRET)]
        with self.assertRaises(ProviderError) as raised:
            self.chat()
        self.assertFalse(too_long(raised.exception, 'chatgpt'))
        self.assertNotIn(SECRET, str(vars(raised.exception)) + str(raised.exception))

    def test_nested_detail_and_bad_catalogue_or_token_echo(self):
        for body in ({}, {'models': {}}, {'models': [None]}, {'models': [dict(VISIBLE, slug=SECRET)]},
                     {'models': [dict(VISIBLE, display_name=SECRET)]}):
            self.lists = [(200, body)]
            self.assertRaises(ProviderError, self.provider.probe)
        self.answer = 200, [dict(DELTA, delta=SECRET), FINISH]
        self.assertRaises(ProviderError, next, self.provider.chat(SLUG, USER))
        self.answer = 200, [dict(type='response.failed', response=dict(status='failed', detail=dict(
            error=dict(code='denied', status_code=403, param='p'))))]
        with self.assertRaises(ProviderError) as raised:
            self.chat()
        exc = raised.exception
        self.assertEqual((exc.status, exc.code, exc.diagnostics['shape']), (403, 'denied', 'detail.error'))

    def test_partial_messages_are_closed_as_failed_or_stopped_without_calls(self):
        call = dict(type='response.output_item.added', item=dict(type='function_call', arguments='{'))
        for last in (None, 'response.incomplete', 'response.failed', 'error', 'cancel'):
            with self.subTest(last=last):
                self.calls.clear()
                end = dict(type=last, response=dict(usage=dict(output_tokens=7)))
                self.answer = 200, [DELTA, call] + ([end, FINISH] if last else [])
                cancel = Gio.Cancellable()
                context = Mock()
                message = context.text.return_value
                if last == 'cancel':
                    message.write.side_effect = lambda *args: cancel.cancel()
                ask_model(self, context, self.provider, SLUG, USER, WireOptions(), cancel, {})
                message.write.assert_called_once_with('hello', [])
                metadata = message.end.call_args.kwargs['metadata'][TUREEN]
                self.assertEqual(metadata['status'], 'stopped' if last == 'cancel' else 'failed')
                if last and last != 'cancel':
                    self.assertEqual(metadata['metrics'], dict(eval_count=7))
                self.assertNotIn('toolRound', metadata)
                self.assertEqual([call[0] for call in self.calls], ['GET', 'POST'])
                self.assertFalse(self.sessions._entry('one').active)

    def test_split_echo_does_not_reach_history(self):
        self.answer = 200, [dict(DELTA, delta='hello ' + SECRET[:4]), dict(DELTA, delta=SECRET[4:]), FINISH]
        chunks = []
        with self.assertRaises(ProviderError):
            chunks.extend(self.provider.chat(SLUG, USER))
        self.assertEqual(chunks, [dict(message=dict(content='hello '))])
        self.answer = 200, [dict(DELTA, delta='a'), dict(DELTA, delta='ca'), FINISH]
        self.assertEqual(''.join(chunk['message']['content'] for chunk in self.chat()), 'aca')

    def test_host_results_and_policy_during_detail_lookup(self):
        row = dict(id='one', name='One', hostname=URL, provider='chatgpt', credential_id=None, default=False)
        storage = Mock(credentials=self.keys)
        storage.get_host.return_value = row
        storage.get_all_hosts.return_value = [row]
        app = SimpleNamespace(storage=storage, services=self.services, chatgpt=self.sessions,
                              connection=lambda host: self.provider)
        calls = HostCalls()
        calls.context, calls.storage, calls.settings_store = app, storage, Mock()
        calls.settings_store.short_name.return_value = None
        calls.settings_store.is_paid.return_value = True
        calls._in = calls._out = lambda value: value
        record = own.result('hosts/get', calls.get_host({'id': 'one'}))
        self.assertEqual(record['sessionGeneration'], 0)
        self.assertEqual(own.result('hosts/list', calls.list_hosts())['hosts'][0]['sessionGeneration'], 0)
        self.read.assert_not_called()
        denied = 403, dict(error=dict(code='policy_violation', message=SECRET))
        self.lists = [denied, (200, LIST), denied]
        failed = own.result('hosts/test', calls.test_host({'id': 'one'}))
        self.assertEqual(failed['providerError']['recovery'], 'restricted')
        self.assertNotIn(SECRET, str(failed))
        with self.assertRaises(ProviderError):
            check_target(app, dict(hostId='one', model=SLUG), WireOptions())
        self.assertEqual([call[0] for call in self.calls], ['GET'] * 3)

    def test_agent_and_summary_do_not_retry_partial_stream(self):
        self.answer = 200, [DELTA]
        context = Mock()
        context.fail.side_effect = Fail
        writer = summary.Writer(self.provider, SLUG, {}, WireOptions(), None, Spent(), None)
        result = summary._written(self, context, writer, (USER, {}, 50), Gio.Cancellable())
        self.assertIsInstance(result, summary.Unmade)
        self.assertFalse(result.fallback)
        self.assertEqual([call[0] for call in self.calls], ['GET', 'POST'])
        self.calls.clear()
        agent = loop.AgentKind(Mock(services=self.services))
        request = SimpleNamespace(messages=USER, base={'historyImagesOmitted': None}, failed=0, again=None)
        result = agent._turn(context, writer, Gio.Cancellable(), None, request)
        self.assertIsInstance(result, Fail)
        self.assertEqual([call[0] for call in self.calls], ['GET', 'POST'])
