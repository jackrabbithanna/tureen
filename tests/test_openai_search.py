"""The web search an OpenAI host runs as its model answers (WP-318), against a loopback server that answers with the
replies kept when it was measured (WP-317): the entry of a request's tools as OpenAI's tool, its cap and what is asked
for beside it, and a request without it the same bytes; which models can; each shape of reply read into its searches,
its sources and the count OpenAI charges; what is carried to the next request; and a chat, an agent's run and an
outside client's call through the engine. No GTK."""
import copy
import json
import threading
import unittest
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from src.engine import events as ev
from src.engine import records as rec
from src.providers import OpenAICompatibleProvider, ProviderError, carried_for, supports
from src.providers import openai_platform as platform
from src.providers.base import WEB_SEARCH, forget_refused
from src.providers.openai_platform import MODELS, OpenAIProvider, describe, input_items, responses_body
from src.records import WireOptions
from src.tools import host_search
from test_agent_loop import AgentCase
from test_host_search import SearchCase
from test_mcp_server import McpCase

# The kept replies of WP-317 (`openai-search-<name>.json`), each cut down to the lines read here: no summary of the
# reasoning, a search's first addresses with those the reply cites or opens, and of the end its status, usage and
# count; ids and encrypted values made up again.
#   alone       alone-gpt-5.4-nano-low         a search, then a page opened that it had found
#   open        open-gpt-5.4-nano-low          two searches with a page opened between them, three citations
#   capped      capped-gpt-5.4-nano-low        `max_tool_calls` 1: a second search begun and cut off
#   mini        alone-gpt-4.1-mini-None        a model that does not reason
#   call        then-call-1-gpt-5.4-nano-low   a search, then a function call
#   unsearched  beside-1-gpt-5.4-nano-low      the search offered, a function called instead
REPLIES = {name: [line.encode() for line in lines] for name, lines in json.loads(
    (Path(__file__).parent / 'fixtures' / 'openai_search.json').read_text(encoding='utf-8')).items()}
NANO, MINI, UNABLE = 'gpt-5.4-nano', 'gpt-4.1-mini', 'gpt-4.1-nano'
USER = [{'role': 'user', 'content': 'hello'}]
ENTRY = host_search.entry(3, 2)
TOOL = {'type': 'function', 'function': {'name': 'get_weather', 'description': 'The weather in a city.', 'parameters': {
    'type': 'object', 'properties': {'city': {'type': 'string'}}, 'required': ['city']}}}
SOURCES = 'web_search_call.action.sources'
PYTHON = 'https://www.python.org/downloads/release/python-3153/'
PYTHON_TITLE = 'Python Release Python 3.15.3 | Python.org'
NEWS, NEWS_PA = 'https://docs.python.org/3.15/whatsnew/3.15.html', 'https://docs.python.org/pa/3/whatsnew/3.15.html'


def event(kind, **fields):
    return b'data: ' + json.dumps(dict(type=kind, **fields)).encode()


def item(index, **fields):
    return event('response.output_item.done', output_index=index, item=fields)


def search(index, action=None, status='completed', **fields):
    return item(index, type='web_search_call', id=f'ws_test_{index}', status=status,
                **({} if action is None else {'action': action}), **fields)


def found(query, *urls, **fields):
    return dict({'type': 'search', 'query': query, 'sources': [{'type': 'url', 'url': url} for url in urls]}, **fields)


def page(url, kind='open_page'):
    return {'type': kind, 'url': url}


def said(index, text='Yes.', *cited):
    """A message: its text, then its item with a citation of each (address, title) of `cited`."""
    notes = [{'type': 'url_citation', 'start_index': 0, 'end_index': 1, 'url': url, 'title': title}
             for url, title in cited]
    return [event('response.output_text.delta', output_index=index, delta=text),
            item(index, type='message', role='assistant', content=[
                {'type': 'output_text', 'text': text, 'annotations': notes}])]


def ended(charged=...):
    response = {'status': 'completed', 'usage': {'input_tokens': 7, 'output_tokens': 2}}
    if charged is not ...:
        response['tool_usage'] = {'web_search': {'num_requests': charged}}
    return event('response.completed', response=response)


class Handler(BaseHTTPRequestHandler):
    """Lists the models, and answers a request for a response with the next of the server's `replies`. A request to have
    one counted (WP-349) is not found here, as on a host that knows no such call, and is none of what was `received`: the
    engine asks for a count unasked where a first request holds a picture or a PDF, and goes on without one."""

    def log_message(self, *args):
        pass

    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps({'data': [{'id': name} for name in (NANO, MINI, UNABLE)]}).encode())

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get('Content-Length', 0))))
        if self.path.endswith('/input_tokens'):
            self.send_response(404)
            self.end_headers()
            self.wfile.write(b'{"error": {"message": "Not found"}}')
            return
        self.server.received.append((self.path, body))
        self.send_response(200)
        self.end_headers()
        for line in self.server.replies.pop(0):
            self.wfile.write(line + b'\n\n')


class Host:
    """The one address the type accepts, moved to a loopback server."""

    def setUp(self):
        self.server = server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        server.received, server.replies = [], []
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def close():
            server.shutdown()
            server.server_close()
            thread.join()
        self.addCleanup(close)
        self.url = f'http://127.0.0.1:{server.server_port}'
        moved = patch.object(OpenAIProvider, 'fixed_url', self.url)
        moved.start()
        self.addCleanup(moved.stop)
        forget_refused()
        self.addCleanup(forget_refused)
        super().setUp()

    def bodies(self):
        """The body of each request made, in order."""
        self.assertEqual({path for path, _body in self.server.received} - {'/v1/responses'}, set())
        return [body for _path, body in self.server.received]


class WhoTests(unittest.TestCase):
    """Which models can search: every chat model but those the table names."""

    def able(self, name):
        details = describe({'id': name})
        able = OpenAIProvider(platform.URL).model_capabilities(details).web_search
        self.assertIs(supports(details, WEB_SEARCH), able)
        return able

    def test_every_chat_model_but_those_of_the_table(self):
        self.assertTrue(OpenAIProvider.capabilities.web_search)
        self.assertEqual(platform.NO_SEARCH, (UNABLE,))
        self.assertEqual([name for name in MODELS if not self.able(name)], [UNABLE])
        for name in (UNABLE + '-2025-04-14', f'ft:{UNABLE}:acme::abc123'):
            self.assertFalse(self.able(name), name)
        # One newer than the table can: more likely than not.
        for name in ('gpt-7-nova', 'gpt-6.2-sol-healthcare', NANO + '-2026-03-17'):
            self.assertTrue(self.able(name), name)

    def test_a_model_that_embeds_or_makes_images_never_can(self):
        provider = OpenAIProvider(platform.URL)
        for details in (platform.describe_embedding({'id': 'text-embedding-3-small'}),
                        platform.describe_image({'id': 'gpt-image-2'})):
            self.assertFalse(provider.model_capabilities(details).web_search)

    def test_a_request_that_offers_it_to_a_model_that_cannot_is_refused_before_it_is_sent(self):
        provider, wire = OpenAIProvider(platform.URL), WireOptions(tools=[ENTRY, TOOL])
        provider.check(wire, {'name': 'OpenAI'}, NANO, describe({'id': NANO}))
        with self.assertRaisesRegex(ValueError, 'Web search by the host'):
            provider.check(wire, {'name': 'OpenAI'}, UNABLE, describe({'id': UNABLE}))

    def test_no_other_type_that_speaks_as_openai_does_searches(self):
        others = [kind for kind in every_subclass(OpenAICompatibleProvider) if not issubclass(kind, OpenAIProvider)]
        self.assertGreaterEqual(len(others), 3)
        for kind in [OpenAICompatibleProvider, *others]:
            self.assertFalse(kind.capabilities.web_search, kind)

    def test_no_model_is_ever_sent_the_effort_the_search_refuses(self):
        """OpenAI refuses the search beside the effort `minimal` alone: no thinking setting sends it."""
        efforts = set()
        for name in MODELS:
            levels = describe({'id': name}).get('thinking_levels', [])
            for thinking in (None, False, True, 'minimal', 'low', 'medium', 'high', 'max'):
                with self.subTest(model=name, thinking=thinking):
                    try:
                        body = responses_body(name, USER, thinking=thinking, tools=[ENTRY])
                    except ProviderError:
                        self.assertNotIn(thinking, levels)
                        continue
                    efforts.add(body.get('reasoning', {}).get('effort'))
                    self.assertNotIn('minimal', json.dumps(body))
        self.assertEqual(efforts, {None, 'none', 'low', 'medium', 'high', 'xhigh', 'max'})


def every_subclass(kind):
    return [found for each in kind.__subclasses__() for found in (each, *every_subclass(each))]


class BodyTests(unittest.TestCase):
    def test_the_entry_adds_three_things_and_changes_nothing_else(self):
        for model, asked in ((NANO, ['reasoning.encrypted_content']), (MINI, [])):
            with self.subTest(model=model):
                bare = responses_body(model, USER, tools=[TOOL])
                body = responses_body(model, USER, tools=[TOOL, ENTRY])
                self.assertEqual(body['tools'], [*bare['tools'], {'type': 'web_search'}])
                self.assertEqual(body['max_tool_calls'], 3)
                self.assertEqual(body['include'], [*asked, SOURCES])
                self.assertEqual({key for key in body if body[key] != bare.get(key)},
                                 {'tools', 'max_tool_calls', 'include'})
                self.assertIs(body['store'], False)
                # Where it is given before the functions they are at the same place all the same.
                self.assertEqual(json.dumps(responses_body(model, USER, tools=[ENTRY, TOOL])), json.dumps(body))
                # What was left of the run's count is never sent.
                self.assertNotIn('"left"', json.dumps(body))

    def test_a_request_without_it_is_the_same_bytes_as_before(self):
        self.assertEqual(json.dumps(responses_body(NANO, USER, thinking='low', tools=[TOOL])), json.dumps({
            'model': NANO, 'input': USER, 'stream': True, 'store': False,
            'reasoning': {'summary': 'auto', 'effort': 'low'}, 'include': ['reasoning.encrypted_content'],
            'tools': [{'type': 'function', 'strict': False, **TOOL['function']}]}))
        self.assertEqual(json.dumps(responses_body(MINI, USER)),
                         json.dumps({'model': MINI, 'input': USER, 'stream': True, 'store': False}))

    def test_the_search_alone_and_beside_logprobs(self):
        body = responses_body(MINI, USER, logprobs=True, tools=[ENTRY])
        self.assertEqual(body['tools'], [{'type': 'web_search'}])
        self.assertEqual(body['include'], ['message.output_text.logprobs', SOURCES])

    def test_the_cap_is_the_run_s_one_number_and_at_least_one(self):
        for given, most in ((5, 5), (1, 1), (0, 1), (-2, 1), ('5', 1), (None, 1), (True, 1)):
            with self.subTest(given=given):
                body = responses_body(NANO, USER, tools=[dict(ENTRY, max_uses=given)])
                self.assertEqual(json.dumps(body['max_tool_calls']), str(most))

    def test_any_other_tool_that_is_no_function_is_still_refused(self):
        with self.assertRaisesRegex(ProviderError, r'This server does not accept: file_search\.'):
            responses_body(NANO, USER, tools=[ENTRY, {'type': 'file_search'}])


class ReplyTests(Host, unittest.TestCase):
    """Each shape of reply, read into the last chunk's searches, sources, count and calls."""

    def chunks(self, lines, model=NANO, messages=USER, tools=(TOOL, ENTRY)):
        self.server.replies = [lines]
        return list(OpenAIProvider(self.url, 'host').chat(model, messages, tools=list(tools)))

    def last(self, lines, **kwargs):
        return self.chunks(lines, **kwargs)[-1]

    def read(self, *lines):
        """What the last chunk says of searches: (the searches, the sources, the count), None for each left out."""
        last = self.last([*lines])
        return last['message'].get('searches'), last['message'].get('sources'), last.get('web_search_count')

    def test_one_search_and_a_page_opened(self):
        chunks = self.chunks(REPLIES['alone'])
        last = chunks[-1]
        # A search made of several queries has them all; a title is the citation's of the same address.
        self.assertEqual(last['message']['searches'], [{
            'query': 'latest stable release of Python programming language release date; '
                     'Python 3 latest stable version release date 2026',
            'results': [{'title': '', 'url': NEWS_PA}, {'title': '', 'url': NEWS},
                        {'title': PYTHON_TITLE, 'url': PYTHON}]}])
        self.assertEqual(last['message']['sources'], [{'url': PYTHON, 'title': PYTHON_TITLE}])
        self.assertEqual((last['web_search_count'], last['done_reason']), (1, 'stop'))
        # The text is as the model wrote it, its citation the Markdown link it made.
        self.assertEqual(''.join(chunk['message']['content'] for chunk in chunks),
                         'The latest stable release of Python is **Python 3.15.3**. It was released on '
                         f'**December 8, 2026**. ([python.org]({PYTHON}))')
        self.assertEqual(self.bodies()[-1]['max_tool_calls'], 3)

    def test_two_searches_and_a_page_opened_are_two(self):
        searches, sources, count = self.read(*REPLIES['open'])
        self.assertEqual([(made['query'], len(made['results'])) for made in searches], [
            ('Python official site latest stable release version date; Ruby official site latest stable release '
             'version date; PHP official site latest stable release version date', 4),
            ('site:python.org Python 3.15.3 Release date', 2)])
        self.assertEqual(count, 2)
        # Each address as OpenAI wrote it, in the order cited.
        self.assertEqual(sources, [
            {'url': PYTHON + '?utm_source=openai', 'title': PYTHON_TITLE},
            {'url': 'https://www.ruby-lang.org/en/downloads/releases/', 'title': 'Ruby Releases | Ruby'},
            {'url': 'https://www.php.net/downloads.php?source=Y', 'title': 'PHP: Downloads'}])
        self.assertEqual([place['title'] for place in searches[0]['results']],
                         ['', 'Ruby Releases | Ruby', '', 'PHP: Downloads'])
        # The same page cited with another address is another address: no title is guessed.
        self.assertEqual(searches[1]['results'][0], {'title': '', 'url': PYTHON})

    def test_a_search_the_cap_cut_off_is_none(self):
        searches, sources, count = self.read(*REPLIES['capped'])
        self.assertEqual((len(searches), len(sources), count), (1, 3, 1))
        self.assertNotIn('3.15.3 released on', json.dumps(searches))
        for status in ('searching', 'in_progress', 'incomplete', None):
            with self.subTest(status=status):
                self.assertEqual(self.read(search(0, found('q', NEWS), status=status), *said(1), ended()),
                                 (None, None, None))

    def test_a_model_that_does_not_reason(self):
        last = self.last(REPLIES['mini'], model=MINI)
        made, = last['message']['searches']
        self.assertEqual((made['query'], len(made['results'])),
                         ('latest stable release of Python programming language', 3))
        self.assertEqual(made['results'][2], {'title': PYTHON_TITLE, 'url': PYTHON + '?utm_source=openai'})
        self.assertEqual(last['message']['sources'], [{'url': PYTHON + '?utm_source=openai', 'title': PYTHON_TITLE}])
        self.assertEqual(last['web_search_count'], 1)
        self.assertNotIn('carried', last['message'])

    def test_no_search_though_it_was_offered(self):
        last = self.last(REPLIES['unsearched'])
        self.assertEqual([made['function']['name'] for made in last['message']['tool_calls']], ['get_weather'])
        self.assertEqual({'searches', 'sources'} & set(last['message']), set())
        self.assertNotIn('web_search_count', last)

    def test_a_failed_search_is_a_search_with_its_error(self):
        failed = {'type': 'search', 'query': 'q'}
        for fields, error in (({}, 'failed'), ({'error': {'code': 'rate_limited'}}, 'rate_limited'),
                              ({'error': None}, 'failed'), ({'error': 'words'}, 'failed')):
            with self.subTest(fields=fields):
                searches, sources, count = self.read(search(0, failed, 'failed', **fields), *said(1), ended(0))
                self.assertEqual(searches, [{'query': 'q', 'results': [], 'error': error}])
                self.assertEqual((sources, count), (None, None))  # OpenAI charged none
        self.assertEqual(self.read(search(0, None, 'failed'), *said(1), ended(0))[0],
                         [{'query': '', 'results': [], 'error': 'failed'}])

    def test_a_page_opened_joins_the_search_before_it_once_and_is_none_itself(self):
        a, b, c = 'https://a.example/', 'https://b.example/', 'https://c.example/'
        place = {'title': '', 'url': a}
        searches, sources, count = self.read(
            search(0, found('q', a)), search(1, page(b)), search(2, page(a)), search(3, page(b, 'find_in_page')),
            search(4, found('r')), search(5, page(c)), search(6, page(a), 'failed'), *said(7, 'Yes.', (b, 'B')),
            ended(2))
        self.assertEqual(searches, [{'query': 'q', 'results': [place, {'title': 'B', 'url': b}]},
                                    {'query': 'r', 'results': [{'title': '', 'url': c}]}])
        self.assertEqual((sources, count), ([{'url': b, 'title': 'B'}], 2))
        # A failed search found nothing for a page to join: it goes to the one before.
        searches = self.read(search(0, found('q', a)), search(1, {'type': 'search'}, 'failed'), search(2, page(b)),
                             *said(3), ended(1))[0]
        self.assertEqual([len(made['results']) for made in searches], [2, 0])

    def test_a_page_opened_with_no_search_before_it_is_in_the_sources_alone(self):
        a, b = 'https://a.example/', 'https://b.example/'
        self.assertEqual(self.read(search(0, page(a)), search(1, page(b)), search(2, page(a)),
                                   *said(3, 'Yes.', (b, 'B')), ended(0)),
                         (None, [{'url': b, 'title': 'B'}, {'url': a, 'title': ''}], None))

    def test_a_source_cited_again_is_given_once_where_it_was_first(self):
        a, b = 'https://a.example/', 'https://b.example/'
        sources = self.read(search(0, found('q')), *said(1, 'Yes.', (a, ''), (b, 'B'), (a, 'A')), ended(1))[1]
        self.assertEqual(sources, [{'url': a, 'title': 'A'}, {'url': b, 'title': 'B'}])

    def test_the_count_is_what_openai_charged_else_the_searches_read(self):
        two = [search(0, found('q')), search(1, found('r')), *said(2)]
        for charged, count in ((3, 3), (1, 1), (0, None), (..., 2), (None, 2), ('3', 2), (True, 2)):
            with self.subTest(charged=charged):
                self.assertEqual(self.read(*two, ended(charged))[2], count)

    def test_shapes_no_reply_had_break_nothing(self):
        odd = [search(0, 'x'), search(1, {'type': 'other'}), search(2, page(None)),
               search(3, {'type': 'search', 'query': 7, 'queries': 'x', 'sources': [None, {'url': 7}, {}]}),
               search(4, {'type': 'search', 'queries': ['only'], 'sources': None}),
               item(5, type='message', content=[None, {'annotations': 'x'}, {'annotations': [
                   None, {'type': 'file_citation', 'url': 'x'}, {'type': 'url_citation', 'url': None}]}]),
               item(6, type='message', content='x')]
        self.assertEqual(self.read(*odd, ended()), (
            [{'query': '', 'results': []}, {'query': 'only', 'results': []}], None, 2))
        # A reply that ended early says nothing of its searches.
        self.assertEqual(self.read(search(0, found('q')), event('response.output_text.delta', delta='Hi')),
                         (None, None, None))

    def history(self, last, *more):
        """A turn whose reply made `last`, as a chat keeps it, sent to the host and model that made it."""
        made = {'provider': 'openai_official', 'hostId': 'host', 'model': NANO, 'summarised': False}
        reply = {'role': 'assistant', 'content': '', **copy.deepcopy(last['message'])}
        reply['carried'] = [dict(made, **part) for part in reply['carried']]
        for name in ('searches', 'sources', 'thinking'):
            reply.pop(name, None)
        return input_items(carried_for([USER[0], reply, *more], OpenAIProvider.capabilities, 'host',
                                       'openai_official', NANO))

    def reasoning(self, value):
        return {'type': 'reasoning', 'encrypted_content': value, 'summary': []}

    def test_a_search_then_a_call_sends_back_the_reasoning_before_the_call_and_no_search(self):
        last = self.last(REPLIES['call'])
        self.assertEqual((len(last['message']['searches']), last['web_search_count'], last['done_reason']),
                         (1, 1, 'tool_calls'))
        made, = last['message']['tool_calls']
        self.assertEqual([(part['type'], part['call']) for part in last['message']['carried']], [('reasoning', 0)])
        sent = self.history(last, {'role': 'tool', 'content': 'Snow', 'tool_call_id': made['id']})
        self.assertEqual(sent, [
            USER[0], self.reasoning('enc-call-2'),
            {'type': 'function_call', 'call_id': made['id'], 'name': 'get_weather', 'arguments': '{"city": "Oslo"}'},
            {'type': 'function_call_output', 'call_id': made['id'], 'output': 'Snow'}])

    def test_a_reply_that_searched_sends_back_its_reasoning_and_its_text_as_any_other(self):
        last = self.last(REPLIES['alone'])
        last['message']['content'] = 'Python 3.15.3.'  # not the text it said, so its phase is not sent with it
        expected = [USER[0], *map(self.reasoning, ('enc-alone-2', 'enc-alone-4', 'enc-alone-6')),
                    {'role': 'assistant', 'content': 'Python 3.15.3.'}, {'role': 'user', 'content': 'When?'}]
        self.assertEqual(self.history(last, expected[-1]), expected)
        # The same as for the reply without the search's items.
        bare = self.last([line for line in REPLIES['alone'] if b'web_search_call' not in line])
        self.assertEqual(bare['message']['carried'], last['message']['carried'])

    def test_what_is_carried_after_every_other_reply(self):
        for name, carried in (('open', ['reasoning'] * 4 + ['phase']), ('capped', ['reasoning'] * 3 + ['phase']),
                              ('mini', []), ('unsearched', ['reasoning'])):
            with self.subTest(reply=name):
                last = self.last(REPLIES[name])
                self.assertEqual([part['type'] for part in last['message'].get('carried', ())], carried)

    def test_the_fixture_holds_no_id_and_no_encrypted_content_of_openai_s(self):
        raw = b'\n'.join(line for lines in REPLIES.values() for line in lines).decode()
        self.assertNotRegex(raw, r'\b(?:rs|ws|fc|call|msg|resp)_[0-9a-zA-Z]{8,}')
        self.assertNotIn('gAAAA', raw)


class EngineHost(Host):
    """An OpenAI host saved beside the scripted ones, its models' details the type's own."""
    HOST = 'f0a1'

    def open(self):
        runtime = super().open()
        if self.db.hosts.get_host(self.HOST) is None:
            self.db.hosts.add_host(self.HOST, 'OpenAI', self.url, False, provider='openai_official')
        catalog = patch.object(runtime.context.services.catalog, 'models',
                               side_effect=lambda connection, cancel=None, refresh=False: [
                                   (name, describe({'id': name})) for name in (NANO, MINI, UNABLE)])
        catalog.start()
        self.addCleanup(catalog.stop)
        return runtime


# The kept search then call, its function one of the kit's.
SEARCH_THEN_CALL = [line.replace(b'get_weather', b'kit_read').replace(b'{\\"city\\":\\"Oslo\\"}', b'{\\"key\\":\\"sky\\"}')
                    for line in REPLIES['call']]


class ChatTests(EngineHost, SearchCase):
    def turn_of(self, *replies, model=NANO, names=('web_search',)):
        self.server.replies = list(replies)
        settings = self.settings(model)
        settings = replace(settings, target=replace(settings.target, host_id=self.HOST))
        return self.made('Which Python is the latest?', None, settings, tool_names=list(names))

    def test_asked_once_sent_written_and_kept(self):
        task = self.turn_of(REPLIES['open'])
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        self.assertEqual(self.bodies(), [])
        task = self.respond(task['id'], 'allow_once')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        body, = self.bodies()
        self.assertEqual((body['tools'], body['max_tool_calls'], body['include'][-1]),
                         ([{'type': 'web_search'}], 5, SOURCES))
        self.assertEqual(len(self.permits(task['id'])), 1)
        # Two searches written, each with its query and what it found; the page opened is none.
        written = self.searches(task['id'])
        self.assertEqual([self.ours(result)['ending'] for _start, result in written], [ev.ENDED_OK] * 2)
        second = self.ours(written[1][1])['structured']
        self.assertEqual((second['query'], second['results'][0]),
                         ('site:python.org Python 3.15.3 Release date', {'title': '', 'url': PYTHON}))
        self.assertIn(PYTHON, written[1][1]['content'])
        self.assertTrue(written[1][1]['content'].endswith(host_search.OUTSIDE))
        end = self.end_of(task['id'])
        self.assertEqual([source['title'] for source in end['webSources']],
                         [PYTHON_TITLE, 'Ruby Releases | Ruby', 'PHP: Downloads'])
        self.assertEqual(end['metrics']['web_search_count'], 2)
        self.assertNotIn('searchSuggestions', end)

    def test_a_model_that_cannot_is_never_sent_it_nor_asked_about(self):
        task = self.turn_of([*said(0), ended(0)], model=UNABLE)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.permits(task['id']), [])
        body, = self.bodies()
        self.assertEqual({'tools', 'max_tool_calls', 'include'} & set(body), set())

    def test_refused_it_is_not_sent(self):
        task = self.turn_of([*said(0), ended(0)])
        task = self.respond(task['id'], 'reject_once')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual({'tools', 'max_tool_calls'} & set(self.bodies()[0]), set())


class AgentTests(EngineHost, SearchCase, AgentCase):
    def test_asked_once_for_the_run_counted_and_withheld_once_spent(self):
        self.db.settings.set('limits.max_tool_calls', 4)
        self.server.replies = [SEARCH_THEN_CALL, SEARCH_THEN_CALL, [*said(0, 'Done.'), ended(0)]]
        task = self.run_agent(target=rec.target(self.HOST, NANO), tools=['kit_read', 'web_search'])
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        self.assertEqual(self.bodies(), [])
        task = self.respond(task['id'], 'allow_run')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.permits(task['id'])), 1)
        self.assertEqual(len(self.searches(task['id'])), 2)
        first, second, third = self.bodies()
        # The same tools and the same cap in each request that offers it; two searches and two calls spend the four.
        self.assertEqual(first['tools'][-1], {'type': 'web_search'})
        self.assertEqual(first['max_tool_calls'], 4)
        for name in ('tools', 'max_tool_calls', 'include'):
            self.assertEqual(json.dumps(first[name]), json.dumps(second[name]))
        self.assertEqual(third['tools'], first['tools'][:-1])
        self.assertNotIn('max_tool_calls', third)
        self.assertNotIn(SOURCES, third['include'])
        # What the next request has of the reply: its reasoning, its call and the result, and nothing of the search.
        kinds = [part.get('type', part.get('role')) for part in second['input']]
        self.assertEqual(kinds[-3:], ['reasoning', 'function_call', 'function_call_output'])
        self.assertNotIn('web_search_call', json.dumps([second['input'], third['input']]))


class ClientTests(EngineHost, McpCase):
    def test_an_outside_client_s_request_never_has_it(self):
        self.db.settings.add_allowed_model('mcp', self.HOST, NANO)
        self.db.settings.set('approval.paid', 'never')
        self.server.replies = [[*said(0), ended(0)]]
        client = self.client()
        result = client.tool('generate_text', {'prompt': 'Hi', 'model': {'host': self.HOST, 'name': NANO}})['result']
        self.assertFalse(result['isError'], result)
        body, = self.bodies()
        self.assertEqual({'tools', 'max_tool_calls'} & set(body), set())
        self.assertNotIn('web_search', json.dumps(body))


if __name__ == '__main__':
    unittest.main()
