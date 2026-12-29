"""Local tool rounds on a plan, from a real in-process engine to an in-memory Responses stream."""
import json
import tempfile
import time
from contextlib import contextmanager
from functools import partial
from pathlib import Path
from unittest.mock import patch

from gi.repository import Gio

from host_kit import MemoryKeys
from src.agent import presets, subagents
from src.chatgpt_oauth import PLAN, Tokens
from src.chatgpt_records import Records, Registration
from src.chatgpt_sessions import Sessions
from src.engine import events as ev
from src.engine import plans
from src.engine import records as rec
from src.providers import PROVIDERS, ProviderError, RequestCancelled, Transport, carried_for
from src.providers import chatgpt, openai_platform
from src.providers.transport import Soup
from src.records import ModelTarget, RequestSettings, ViewState, WireOptions
from src.settings_registry import MAX_OUTPUT
from src.tools import host_search
from test_agent_loop import AgentCase
from test_chatgpt_provider import DELTA, FINISH, LIST, SECRET, SLUG, URL, USER

HOST = 'b7d1'
DEFAULT = presets.PRESETS[presets.AGENT]
TARGET = rec.target(HOST, SLUG)
READ = dict(path='notes.txt')
EDIT = dict(path='notes.txt', old_text='one', new_text='two')
TOOLS = [dict(type='function', function=dict(name='read', parameters=dict(type='object')))]
PHASE = dict(type='message', id='msg', role='assistant', phase='commentary', status='completed')
REASON = dict(type='reasoning', id='rs', encrypted_content='opaque', summary=[])
SOURCE = dict(url='https://example.org/hello', title='Greetings')
SEARCH = dict(type='web_search_call', id='ws', status='completed',
              action=dict(type='search', queries=['greeting', 'hello'], sources=[dict(url=SOURCE['url'])]))
CITED = dict(PHASE, id='answer', phase='final_answer', content=[dict(type='output_text', text='hello',
             annotations=[dict(type='url_citation', start_index=0, end_index=5, **SOURCE)])])


def call(name='read', key='read1', args=READ):
    return dict(type='function_call', id='fc_' + key, call_id=key, name=name, namespace='tureen',
                arguments=json.dumps(args), status='completed')


def events(*output):
    result = []
    for index, item in enumerate(output):
        first = dict(item, arguments='', status='in_progress') if item['type'] == 'function_call' else item
        result.append(dict(type='response.output_item.added', item=first, output_index=index))
        fields = dict(item_id=item['id'], output_index=index)
        if item['type'] == 'function_call':
            args = item['arguments']
            for delta in (args[:3], args[3:]):
                result.append(dict(type='response.function_call_arguments.delta', delta=delta, **fields))
            result.append(dict(type='response.function_call_arguments.done', arguments=args, name=item['name'], **fields))
        elif item['type'] == 'message':
            result.append(dict(DELTA, **fields))
        result.append(dict(type='response.output_item.done', item=item, output_index=index))
    result.append(dict(type='response.completed', response=dict(status='completed', output=list(output))))
    return result


def unlisted(stream):
    """The same stream as a plan sends it: its final response lists no items."""
    return [*stream[:-1], dict(stream[-1], response=dict(stream[-1]['response'], output=[]))]


class Script(Transport):
    def __init__(self, case):
        super().__init__()
        self.case = case
        self.lists = 0
        self.posts = []
        self.replies = []
        self.child = []

    @contextmanager
    def response(self, url, data, method, timeout, cancellable, prepare=None, **kwargs):
        self.case.assertEqual(url, URL + {'GET': '/v1/models', 'POST': '/v1/responses'}[method])
        message = Soup.Message.new(method, url)
        prepare(message, cancellable)
        self.case.assertEqual(message.get_request_headers().get_one('Authorization'), 'Bearer ' + SECRET)
        if method == 'GET':
            self.lists += 1
            raw = json.dumps(LIST)
        else:
            self.posts.append(data)
            replies = self.child if dict(role='user', content='Child.') in data['input'] else self.replies
            raw = ''.join('data: ' + json.dumps(item) + '\n\n' for item in replies.pop(0))
        yield Gio.MemoryInputStream.new_from_data(raw.encode(), None), cancellable


class ToolsTests(AgentCase):
    def setUp(self):
        self.enterContext(patch.dict(PROVIDERS, chatgpt=chatgpt.ChatGPTProvider))
        super().setUp()
        self.db.hosts.add_host(HOST, 'Plan', URL, False, 'chatgpt')
        self.storage.credentials = keys = MemoryKeys()
        folder = Path(self.folder)
        records = Records(folder, keys, HOST)
        tokens = Tokens('test-id', SECRET, 'test-refresh', (PLAN,), time.time(), 3600, None)
        records.save(records.slot, Registration(subject='test-subject', client_id='test-client', tokens=tokens))
        records.mark('signedIn')
        sessions = Sessions(folder, keys, self.storage.get_host)
        self.addCleanup(sessions.close)
        self.enterContext(patch('src.chatgpt_sessions.oauth.fetch', side_effect=AssertionError('unexpected renewal')))
        self.transport = Script(self)
        self.posts = self.transport.posts
        self.provider = chatgpt.ChatGPTProvider(URL, HOST, sessions=sessions, generation=0, transport=self.transport,
                                               allows=lambda host, generation, model: host == HOST and generation == 0)
        self.context.chatgpt = sessions
        self.assertTrue(sessions.state(HOST).plan)
        self.context.providers.transport = self.transport
        # Every reply over HTTP, which `Script` answers; the WebSockets are `test_chatgpt_lines`'.
        self.enterContext(patch.object(plans.Access, '_seat', return_value=None))
        holder = self.engine.holder('window')
        self.addCleanup(self.engine.let_go, holder)
        self.questions = []

        def approve(method, ask):
            self.questions.append(ask)
            self.engine.answer_plan(dict(operationId=ask['operationId'], decision='allow'), holder)
        holder.notify = approve
        for name in ('send', 'compact_session'):
            self.enterContext(patch.object(self.engine, name, partial(getattr(self.engine, name), holder=holder)))
        self.context.services.catalog.models.side_effect = lambda *args, **kw: [(SLUG, chatgpt.describe(SLUG))]
        self.plan = RequestSettings(target=ModelTarget(HOST, None, SLUG), wire=WireOptions(), view=ViewState())

    def completed(self, task):
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.closing(task['id']))

    def coding(self, allow, target=TARGET):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        work = root / 'project'
        work.mkdir()
        self.db.folders.environ = {'HOME': str(root)}
        self.db.folders.add(str(work))
        path = work / 'notes.txt'
        path.write_text('one')
        self.transport.replies = [events(PHASE, REASON, call()), events(call('edit', 'edit1', EDIT)), [DELTA, FINISH]]
        task = self.run_agent(target=target, tools=['read', 'edit'], folder=str(work))
        key = task['id']
        self.assertIn(task['status']['state'], rec.WAITING, self.closing(key))
        self.assertEqual(path.read_text(), 'one')
        self.assertEqual(len(self.posts), 2)
        run = self.engine._runs[key]
        self.completed(self.respond(key, 'allow_once' if allow else 'reject_once'))
        self.assertEqual(path.read_text(), 'two' if allow else 'one')
        self.assertEqual([ask['taskId'] for ask in self.questions], [key])
        first, second, third = self.posts
        self.assertEqual(set(first), {'model', 'input', 'stream', 'store', 'tools', 'prompt_cache_key'})
        self.assertEqual(self.transport.lists, 1)  # for the three replies
        self.assertEqual([row['role'] for row in first['input']], ['developer', 'user'])
        group, = first['tools']
        self.assertEqual((group['type'], group['name']), ('namespace', 'tureen'))
        self.assertEqual([entry['name'] for entry in group['tools']], ['read', 'edit'])
        results = self.stored_of(key, ev.TOOL_CALL_RESULT)
        self.assertIn('one', results[0]['content'])
        self.assertEqual(self.ours(results[1])['ending'], 'ok' if allow else 'refused')
        more = [dict(role='assistant', phase='commentary', content='hello'),
                dict(type='reasoning', encrypted_content='opaque', summary=[])]
        for body, item, result in zip((second, third), (call(), call('edit', 'edit1', EDIT)), results):
            more += [{k: v for k, v in item.items() if k not in ('id', 'status')},
                     dict(type='function_call_output', call_id=item['call_id'], output=result['content'])]
            self.assertEqual(body, dict(first, input=first['input'] + more))
        self.assertNotIn(SECRET, str(self.stored(key)))
        self.assertNotIn('test-client', str(self.stored(key)))
        self.assertWellFormed(key)
        return run

    def test_role_coding_approval(self):
        self.db.settings.bind_role('orchestrator', HOST, SLUG)
        run = self.coding(True, None)
        self.assertNotIn('target', run.request)
        self.assertTrue(run.plan_access.bound)

    def test_coding_refusal(self):
        self.coding(False)

    def test_coding_approval(self):
        self.coding(True)

    def test_parallel_calls(self):
        first, second = call('kit_read', 'a', dict(key='a')), call('kit_read', 'b', dict(key='b'))
        reply = events(first, second)
        self.transport.replies = [[reply[i] for i in (0, 5, 1, 6, 7, 8, 9, 2, 3, 4, 10)], [DELTA, FINISH]]
        task = self.run_agent(target=TARGET, tools=['kit_read'])
        self.completed(task)
        self.assertEqual([item['call_id'] for item in self.posts[-1]['input'][-4:]], ['a', 'b', 'a', 'b'])
        self.assertEqual(len(self.ended(task['id'])), 2)

    def test_invalid_round_is_atomic(self):
        bad = [events(call(), dict(call(key='b'), **change)) for change in (
            dict(call_id='read1'), dict(namespace='other'), dict(name='missing'), dict(id='fc_read1'),
            dict(call_id=''), dict(arguments='{'), dict(arguments='[]'), dict(arguments='{"a":0,"a":1}'),
            dict(arguments='{"a":NaN}'), dict(status='incomplete'), dict(arguments=json.dumps(dict(x=SECRET))),
            dict(arguments='{"a":"\\u0061' + SECRET[1:] + '"}'), dict(call_id=SECRET))]
        for field in ('name', 'namespace', 'call_id', 'id', 'status'):
            stream = events(call())
            del stream[0]['item'][field]
            bad.append(stream)
        for missing in (0, 1, 3, 4):
            stream = events(call())
            del stream[missing]
            bad.append(stream)
        for index, change in ((0, dict(output_index=True)), (2, dict(item_id='other')), (3, dict(arguments='{}')),
                              (1, dict(output_index=1)), (3, dict(name='other')), (2, dict(delta='}')),
                              (4, dict(item=dict(call(), name='other'))), (4, dict(item_id='other')),
                              (0, dict(namespace='other'))):
            stream = events(call())
            stream[index].update(change)
            bad.append(stream)
        bad.extend([unlisted(stream) for stream in bad])
        bad.append(events(call())[-1:])
        for response in (dict(output=[dict(call(), arguments='{}')]), dict(status='in_progress'),
                         dict(output=[dict(call(), namespace='other')])):
            stream = events(call())
            stream[-1]['response'].update(response)
            bad.append(stream)
        bad.extend((events(call())[:-1], events(call())[:2] + [FINISH]))
        for index, stream in enumerate(bad):
            with self.subTest(index=index):
                self.transport.replies = [stream]
                sent = []
                with self.assertRaises(ProviderError) as raised:
                    sent.extend(self.provider.chat(SLUG, USER, tools=TOOLS))
                self.assertFalse(sent)
                self.assertNotIn(SECRET, str(raised.exception) + str(vars(raised.exception)))
                self.assertEqual(len(self.posts), index + 1)

    def test_malformed_second_call_never_runs_the_first_or_retries(self):
        valid = call('kit_read', 'a', dict(key='a'))
        self.transport.replies = [events(valid, dict(valid, id='fc_b', call_id='b', arguments='{'))]
        task = self.run_agent(target=TARGET, tools=['kit_read'])
        self.assertEqual(task['status']['state'], rec.FAILED)
        self.assertFalse(self.starts(task['id']))
        self.assertEqual(len(self.posts), 1)

    def test_cancel_before_completion(self):
        self.transport.replies = [events(call(), PHASE)]
        cancel = Gio.Cancellable()
        chunks = self.provider.chat(SLUG, USER, tools=TOOLS, cancellable=cancel)
        self.assertEqual(next(chunks), dict(message=dict(content='hello')))
        cancel.cancel()
        self.assertRaises(RequestCancelled, next, chunks)
        self.assertEqual(len(self.posts), 1)

    def test_chat_defaults_and_compaction(self):
        self.transport.replies = [events(PHASE, REASON) for _i in range(4)] + [[DELTA, FINISH], [DELTA, FINISH]]
        self.db.settings.set('approval.host_search', 'always')
        session = None
        for i in range(4):
            task = self.made(str(i) + ' hello' * 1200, session, self.plan, tool_names=['fetch_url', 'web_search'])
            if not i:
                self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
                task = self.respond(task['id'], 'reject_once')
            self.completed(task)
            session = task['contextId']
        group, = self.posts[0]['tools']
        self.assertEqual([entry['name'] for entry in group['tools']], ['fetch_url'])
        self.assertIn('opaque', str(self.posts[1]))
        made = self.engine.compact_session(dict(contextId=session))
        self.assertEqual(made['state'], 'started')
        self.completed(self.reach(made['taskId'], *rec.TERMINAL))
        self.assertNotIn('tools', self.posts[-1])
        self.assertNotIn('max_output_tokens', self.posts[-1])
        self.assertNotIn('opaque', str(self.posts[-1]))
        self.completed(self.made('Again?', session, self.plan))
        self.assertNotIn('opaque', str(self.posts[-1]))
        self.assertNotIn('phase', str(self.posts[-1]))

    def test_subagent_and_default_tools(self):
        self.enterContext(patch.dict(presets.PRESETS, {presets.AGENT: DEFAULT}))
        self.db.settings.set('approval.host_search', 'always')
        self.transport.replies = [events(call(subagents.SPAWN, 's', dict(task='Child.', name='a'))),
                                  events(call(subagents.WAIT, 'w', dict(agents=['a'], seconds=5))), [DELTA, FINISH]]
        self.transport.child = [[dict(DELTA, delta='Child answer.'), FINISH]]
        task = self.run_agent(target=TARGET)
        self.assertEqual(self.ours(self.asked(task['id']))['tool'], 'web_search')
        task = self.respond(task['id'], 'reject_once')
        self.assertEqual(self.ours(self.asked(task['id']))['tool'], subagents.SPAWN)
        self.assertEqual(len(self.posts), 1)
        self.completed(self.respond(task['id'], 'allow_once'))
        self.assertEqual(len(self.posts), 4)
        child, = [body for body in self.posts if dict(role='user', content='Child.') in body['input']]
        self.assertNotIn(subagents.SPAWN, [entry['name'] for entry in child['tools'][0]['tools']])
        self.assertIn('Child answer.', str(self.posts[-1]))
        self.assertTrue(all('max_output_tokens' not in body for body in self.posts))
        # The run's replies share a cache key, the sub-agent's has its own, and neither holds an id of Tureen's.
        key, = {body['prompt_cache_key'] for body in self.posts if body is not child}
        self.assertNotEqual(child['prompt_cache_key'], key)
        self.assertFalse({key, child['prompt_cache_key']} & {task['id'], task['contextId'], HOST})
        self.assertEqual(self.transport.lists, 1)

    def test_configured_reply_cap(self):
        self.db.settings.set('approval.network', 'never')
        self.db.settings.set(MAX_OUTPUT, 77)
        task = self.run_agent(target=TARGET)
        self.assertEqual(task['status']['state'], rec.FAILED)
        self.assertIn('Maximum output tokens', str(self.closing(task['id'])))
        self.assertFalse(self.posts)
        self.db.settings.set(MAX_OUTPUT, 0)
        self.transport.replies = [[DELTA, FINISH]]
        self.completed(self.run_agent(target=TARGET))
        self.assertNotIn('max_output_tokens', self.posts[0])

    def test_plan_search_counts_once_and_exhausts_run(self):
        self.db.settings.set('limits.max_tool_calls', 1)
        self.db.settings.set('limits.host_searches', 1)
        self.db.settings.set('approval.host_search', 'always')
        opened = dict(SEARCH, id='opened', action=dict(type='open_page', url='https://example.org/more'))
        failed = dict(SEARCH, id='failed', status='failed', action=dict(type='search', query='other'),
                      error=dict(code=SECRET))
        # update_plan is uncounted, so the follow-up can still go ahead after the two hosted calls.
        stream = events(PHASE, SEARCH, opened, failed, CITED, call('update_plan', 'p', dict(plan=[])))
        stream[5:5] = [*stream[3:5], dict(type='response.web_search_call.completed', item_id='ws', output_index=1)]
        self.transport.replies = [stream, [DELTA, FINISH]]
        task = self.run_agent(target=TARGET, tools=['update_plan', 'web_search'])
        key = task['id']
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        self.assertFalse(self.posts)
        self.assertIn(host_search.plan_notice(), self.asked(key)['message'])
        self.completed(self.respond(key, 'allow_once'))
        first, second = self.posts
        namespace, search = first['tools']
        self.assertEqual(search, {'type': 'web_search'})
        self.assertEqual(second['tools'], [namespace])
        self.assertNotIn('include', second)
        self.assertNotIn('web_search_call', str(second))
        self.assertEqual([part.get('call_id') for part in second['input'][-2:]], ['p', 'p'])
        results = [self.ours(event) for event in self.stored_of(key, ev.TOOL_CALL_RESULT)]
        hosted = [row for row in results if row.get('hosted')]
        self.assertEqual([row['ending'] for row in hosted], [ev.ENDED_OK, ev.ENDED_ERROR])
        self.assertEqual([row['structured']['query'] for row in hosted], ['greeting; hello', 'other'])
        self.assertEqual(hosted[0]['structured']['results'], [SOURCE, dict(title='', url=opened['action']['url'])])
        end = self.ours(self.stored_of(key, ev.TEXT_MESSAGE_END)[0])
        self.assertEqual(end['metrics']['web_search_count'], 2)
        self.assertEqual(end['webSources'], [SOURCE])
        self.assertEqual(end['citations'], [dict(web=True, start=5, end=10, text='', **SOURCE)])
        self.assertNotIn(SECRET, str(self.stored(key)))

    def test_final_response_may_encrypt_reasoning_anew_and_name_more_sources(self):
        """As OpenAI streams most replies where a search is offered, which were refused as failed."""
        offered = [*TOOLS, host_search.entry(None)]
        anew = dict(REASON, encrypted_content='opaque anew')
        more = dict(SEARCH, action=dict(SEARCH['action'], sources=[
            *SEARCH['action']['sources'], dict(type='url', url='https://example.org/more')]))
        for streamed, last in (((REASON, call()), (anew, call())), ((REASON, SEARCH, CITED), (anew, more, CITED))):
            with self.subTest(last=[item['type'] for item in last]):
                stream = events(*streamed)
                stream[-1]['response']['output'] = list(last)
                self.transport.replies = [stream]
                end = list(self.provider.chat(SLUG, USER, tools=offered))[-1]
                self.assertTrue(end['done'])
                kept = [part['value'] for part in end['message']['carried'] if part['type'] == 'reasoning']
                self.assertEqual(kept, ['opaque anew'])  # what is sent back is the final response's
                if last[-1]['type'] == 'function_call':
                    self.assertEqual(end['message']['tool_calls'], [
                        dict(id='read1', function=dict(name='read', arguments=READ))])
                else:
                    search, = end['message']['searches']
                    self.assertEqual([found['url'] for found in search['results']],
                                     [SOURCE['url'], 'https://example.org/more'])
        # Another item at its place, or a call that is not the one streamed, is refused as before.
        for last in ((dict(anew, id='other'), call()), (SEARCH, call()), (call(), anew), (anew,),
                     (anew, dict(call(), arguments='{}'))):
            with self.subTest(refused=[item['type'] for item in last]):
                stream = events(REASON, call())
                stream[-1]['response']['output'] = list(last)
                self.transport.replies = [stream]
                self.assertRaises(ProviderError, lambda: list(self.provider.chat(SLUG, USER, tools=offered)))

    def test_final_response_may_list_no_items(self):
        """As a plan ends every reply, which refused all of them as failed."""
        offered = [*TOOLS, host_search.entry(None)]
        for output in ((call(),), (REASON, call(), call(key='b')), (PHASE, call()), (REASON, SEARCH, CITED),
                       (PHASE, dict(PHASE, id='msg2', phase='final_answer'))):
            with self.subTest(output=[item['type'] for item in output]):
                self.transport.replies = [events(*output), unlisted(events(*output))]
                listed, plan = (list(self.provider.chat(SLUG, USER, tools=offered)) for _i in range(2))
                self.assertTrue(plan[-1]['done'])
                self.assertEqual(plan, listed)

    def test_a_plan_s_run_with_no_items_listed_calls_its_tools_and_ends(self):
        first, second = call('kit_read', 'a', dict(key='a')), call('kit_read', 'b', dict(key='b'))
        self.transport.replies = [unlisted(events(first, second)), unlisted(events(CITED))]
        task = self.run_agent(target=TARGET, tools=['kit_read'])
        self.completed(task)
        self.assertEqual([item['call_id'] for item in self.posts[-1]['input'][-4:]], ['a', 'b', 'a', 'b'])
        self.assertEqual(len(self.ended(task['id'])), 2)

    def test_a_reply_refused_says_which_check_it_did_not_pass(self):
        other = events(dict(call(), namespace='other'))
        final = events(REASON, call())
        final[-1]['response']['output'] = [REASON, dict(call(), arguments=json.dumps(dict(path=SECRET)), added=SECRET)]
        cut = unlisted(events(call()))
        del cut[-2]
        item = dict(type='function_call', name='read', namespace='other', status='in_progress')
        both = ['reasoning', 'function_call']
        for stream, place, expected in (
                (other, 'take', dict(event='response.output_item.added', item=item, streamed=['function_call'], final=[])),
                (final, 'finish', dict(event='response.completed', streamed=both, final=both,
                                       differ={'1': ['added', 'arguments']})),
                (cut, 'finish', dict(event='response.completed', streamed=['function_call'], final=[]))):
            with self.subTest(place=place, expected=expected):
                self.transport.replies = [stream]
                with self.assertRaises(ProviderError) as raised:
                    list(self.provider.chat(SLUG, USER, tools=TOOLS))
                found = dict(raised.exception.diagnostics['check'])
                self.assertRegex(found.pop('at'), f'^{place}:[0-9]+$')
                self.assertEqual(found, expected)
                for private in (SECRET, 'notes.txt', 'read1', 'opaque'):
                    self.assertNotIn(private, str(raised.exception.diagnostics))
        # It is kept with the run.
        self.transport.replies = [events(dict(call('kit_read', 'a', dict(key='a')), namespace='other'))]
        task = self.run_agent(target=TARGET, tools=['kit_read'])
        self.assertEqual(task['status']['state'], rec.FAILED)
        end = self.ours(self.stored_of(task['id'], ev.TEXT_MESSAGE_END)[0])
        self.assertEqual(end['providerError']['check']['item'], dict(item, name='kit_read'))

    def test_plan_search_needs_a_separate_answer(self):
        self.db.settings.set('approval.host_search', 'always')
        self.transport.replies = [[DELTA, FINISH], [DELTA, FINISH]]
        self.completed(self.made('Off', None, self.plan))
        task = self.made('No answer', None, self.plan, tool_names=['web_search'])
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        self.assertEqual(len(self.posts), 1)
        self.completed(self.respond(task['id'], None))
        for post in self.posts:
            self.assertNotIn('tools', post)
            self.assertNotIn('include', post)

    def test_plan_search_rejects_unoffered_calls_and_echoes(self):
        offered = [host_search.entry(None)]
        for stream, tools in [(events(SEARCH), TOOLS), (events(SEARCH)[-1:], TOOLS),
                              (events(call()), offered), (events(call('web_search')), offered + TOOLS),
                              (events(dict(SEARCH, action=dict(type='search', query=SECRET))), offered),
                              (events(dict(SEARCH, action=dict(type='search', sources=[dict(url=SECRET)]))), offered)]:
            self.transport.replies = [stream]
            with self.assertRaises(ProviderError) as error:
                list(self.provider.chat(SLUG, USER, tools=tools))
            self.assertNotIn(SECRET, str(vars(error.exception)))

    def test_phase_boundaries_with_held_prefix(self):
        stream = events(PHASE, dict(PHASE, id='msg2', phase='final_answer'))
        stream[1]['delta'], stream[4]['delta'] = 'alpha', 'beta'
        self.transport.replies = [stream]
        chunks = list(self.provider.chat(SLUG, USER))
        message = dict(role='assistant', content=''.join(chunk['message']['content'] for chunk in chunks),
                       carried=chunks[-1]['message']['carried'])
        self.assertEqual(chatgpt.responses_body(SLUG, [message])['input'], [
            dict(role='assistant', phase='commentary', content='alpha'),
            dict(role='assistant', phase='final_answer', content='beta')])

    def test_registration_and_history(self):
        self.transport.replies = [events(PHASE, REASON)]
        result = list(self.provider.chat(SLUG, USER))[-1]['message']['carried']
        tagged = [dict(item, hostId=HOST, provider='chatgpt', model=SLUG) for item in result]
        message = dict(role='assistant', content='hello', carried=tagged)
        scope = self.provider.registration
        for host, kind, model, tag in ((HOST, 'chatgpt', SLUG, scope), ('other', 'chatgpt', SLUG, scope),
                                       (HOST, 'chatgpt', 'other', scope), (HOST, 'chatgpt', SLUG, 'other'),
                                       (HOST, 'chatgpt', SLUG, None), (HOST, 'openai_official', SLUG, scope)):
            sent = carried_for([message], self.provider.capabilities, host, kind, model, tag)
            body = chatgpt.responses_body(SLUG, sent)
            self.assertNotIn(scope, str(body))
            expected = (host, kind, model, tag) == (HOST, 'chatgpt', SLUG, scope)
            self.assertEqual('opaque' in str(body), expected)
            self.assertEqual('commentary' in str(body), expected)

    def test_only_local_functions_and_explicit_history(self):
        self.assertEqual(openai_platform.flat_tools(TOOLS), [dict(type='function', name='read',
                                                                 strict=False, parameters=dict(type='object'))])
        for tools in ([dict(type='web_search')], [dict(type='mcp')], TOOLS * 2, True):
            self.assertRaises(ProviderError, chatgpt.responses_body, SLUG, USER, tools=tools)
        offered = [dict(TOOLS[0], function=dict(TOOLS[0]['function'], headers={'Authorization': 'private'}))]
        self.assertNotIn('private', str(chatgpt.responses_body(SLUG, USER, tools=offered)))
        assistant = dict(role='assistant', content='', tool_calls=[dict(id='x', function=dict(name='read', arguments={}))])
        for result in ({}, dict(tool_call_id='y'), dict(tool_call_id='x', tool_name='other')):
            history = [assistant, dict(role='tool', content='ok', **result)]
            self.assertRaises(ProviderError, chatgpt.responses_body, SLUG, history)
