"""The Gemini host type (WP-246) against a loopback server that answers as the Interactions API and the model list did
when they were measured (WP-242): the list and its pages and what is not listed, recorded streams of text, of a
thought and of calls, each status, the usage, each error shape, the history as steps with nothing stored, the open
turn's thoughts, the resend that writes the open turn as text, thinking by model from the levels' table, and what is
left out; the embeddings (WP-247): the embedding models of the list, batches of at most 100, an image, the size,
vectors made of length 1, the usage and each error; and the images (WP-248): the image models of the list and each
one's settings, the body, the reply read as the image run reads it, the usage, the wait and each error; and the
decisions (WP-249): the decision model of the list, the body for each kind of question, the reply read to System One's
shape, what is refused before sending and each error. No GTK."""
import base64
import copy
import json
import math
import re
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from gi.repository import Gio
from src import chat_run, decision, image_generation, image_run
from src.providers import (PROVIDERS, GeminiProvider, ProviderError, RequestCancelled, carried_for, supports,
                           thinking_values)
from src.providers import base, gemini
from src.providers.gemini import (CALLED, SKIP, URL, describe, interaction_body, levels_of, steps_of, turns)
from src.providers.transport import ANSWER, STATUS, too_long
from src.records import WireOptions

FIXTURES = Path(__file__).parent / 'fixtures'
MODELS = json.loads((FIXTURES / 'gemini_models.json').read_text())
STREAMS = json.loads((FIXTURES / 'gemini_streams.json').read_text())
ERRORS = STREAMS['errors']
EMBEDDINGS = json.loads((FIXTURES / 'gemini_embeddings.json').read_text())
IMAGES = json.loads((FIXTURES / 'gemini_images.json').read_text())
DECISIONS = json.loads((FIXTURES / 'gemini_decisions.json').read_text())
# A search's stream, cut down by hand from the kept one (WP-242: `out/google-search-stream.json`): ids, signatures and
# the redirect's address made up again, Google's block of HTML cut to its anchor, a style and a logo.
SEARCH = json.loads((FIXTURES / 'gemini_search.json').read_text())
BY_NAME = {model['name'].removeprefix('models/'): model for model in MODELS['models']}
LITE = 'gemini-3.5-flash-lite'  # The model measured for every point but the levels.
USER = [{'role': 'user', 'content': 'hello'}]
PNG = base64.b64encode(b'\x89PNG\r\n\x1a\n' + b'\0' * 16).decode()
TOOLS = [{'type': 'function', 'function': {'name': 'get_weather', 'description': 'The weather in one city.',
                                           'parameters': {'type': 'object', 'properties': {'city': {'type': 'string'}},
                                                          'required': ['city']}}}]
SECRET = 'AIza-test-secret'
HOLD = 'hold'  # In a stream the server sends: wait here until the test lets it go on.
# The chat models of the fixture's list, by hand: every model with generateContent, no live method and no name of
# another kind.
CHAT = ['gemma-4-26b-a4b-it', 'gemma-4-31b-it', 'gemini-flash-latest', 'gemini-flash-lite-latest', 'gemini-pro-latest',
        'gemini-2.5-pro', 'gemini-2.5-flash', 'gemini-2.5-flash-lite', 'gemini-3-flash-preview',
        'gemini-3.1-pro-preview', 'gemini-3.1-pro-preview-customtools', 'gemini-3.1-flash-lite-preview',
        'gemini-3.1-flash-lite', 'gemini-3.5-flash', 'gemini-3.5-flash-lite', 'gemini-3.6-flash', 'gemini-3.7-flash',
        'gemini-3.8-flash', 'gemini-4-argon', 'gemini-4-carbon', 'gemini-4-hydrogen', 'gemini-4-neon']


def event(kind, **fields):
    return 'data: ' + json.dumps(dict(fields, event_type=kind))


def step_start(index, **step):
    return event('step.start', index=index, step=step)


def delta(index, **given):
    return event('step.delta', index=index, delta=given)


def step_stop(index):
    return event('step.stop', index=index)


def completed(status='completed', usage=None, **more):
    return event('interaction.completed', interaction=dict({'status': status, 'usage': usage or {
        'total_input_tokens': 9, 'total_output_tokens': 5, 'total_thought_tokens': 0, 'total_cached_tokens': 0}},
        **more))


def begun():
    return [event('interaction.created', interaction={'object': 'interaction', 'model': LITE}),
            event('interaction.status_update', status='in_progress')]


def thought_step(index, signature='sig', summary=None):
    made = [step_start(index, type='thought')]
    if summary is not None:
        made.append(delta(index, type='thought_summary', content={'type': 'text', 'text': summary}))
    if signature is not None:
        made.append(delta(index, type='thought_signature', signature=signature))
    return made + [step_stop(index)]


def text_step(index, words):
    return [step_start(index, type='model_output'), delta(index, type='text', text=words), step_stop(index)]


def call_step(index, call_id, city, name='get_weather'):
    return [step_start(index, id=call_id, type='function_call', name=name, arguments={}),
            delta(index, type='arguments_delta', arguments=json.dumps({'city': city})), step_stop(index)]


def said(words='Hi.', status='completed', usage=None):
    return begun() + thought_step(0) + text_step(1, words) + [completed(status, usage), 'data: [DONE]']


def embedded(body):
    """A batch's answer where a test gives none: for each text `text N`, a vector whose first two numbers are N + 1
    and 1, of the size asked, so its place can be read back; the usage one token for each."""
    vectors = []
    for request in body['requests']:
        number = int(request['content']['parts'][0]['text'].split()[-1])
        vectors.append({'values': [number + 1.0, 1.0] + [0.0] * (request['outputDimensionality'] - 2)})
    return {'embeddings': vectors, 'usageMetadata': {'promptTokenCount': len(vectors)}}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.do_POST()

    def do_POST(self):
        server = self.server
        raw = self.rfile.read(int(self.headers.get('Content-Length', 0)))
        server.received.append((self.command, self.path, json.loads(raw) if raw else None,
                                {name: self.headers.get(name) for name in ('x-goog-api-key', 'Authorization')}))
        path = self.path.split('?', 1)[0]
        if path == '/v1beta/models':
            status, payload = 200, self.page()
        elif path.endswith(':batchEmbedContents'):
            status, payload = server.replies.pop(0) if server.replies else (200, embedded(json.loads(raw)))
        elif path.startswith('/v1beta/models/'):
            found = BY_NAME.get(path.rsplit('/', 1)[1]) or server.extra.get(path.rsplit('/', 1)[1])
            status, payload = (200, found) if found else (404, ERRORS['unknown_model']['body'])
        elif server.replies:
            status, payload = server.replies.pop(0)
        else:
            status, payload = 200, server.lines
        self.send_response(status)
        if status in (301, 302, 307, 308):
            self.send_header('Location', '/v1beta/elsewhere')
        self.end_headers()
        try:
            if not (isinstance(payload, list) and all(isinstance(line, str) for line in payload)):
                self.wfile.write(json.dumps(payload).encode())
                return
            for line in payload:
                if line == HOLD:
                    self.wfile.flush()
                    server.hold.wait(10)
                    continue
                self.wfile.write(line.encode() + (b'\n\n' if line.startswith('data:') else b'\n'))
        except (BrokenPipeError, ConnectionResetError):
            pass  # The client stopped reading: a test's stop.

    def page(self):
        query = dict(part.split('=', 1) for part in self.path.split('?', 1)[1].split('&'))
        models = MODELS['models']
        begin = int(query.get('pageToken', 0))
        size = self.server.page_size
        page = {'models': models[begin:begin + size]}
        if begin + size < len(models):
            page['nextPageToken'] = str(begin + size)
        return page


class Keys:
    """What the provider asks of a credential store, with no keyring."""
    def __init__(self, key=SECRET):
        self.key = key

    def has_session(self, host_id):
        return False

    def lookup(self, host_id, reference, cancellable=None):
        return self.key


class Loopback(unittest.TestCase):
    """The one address the type accepts, moved to a loopback server."""

    def setUp(self):
        self.server = server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        server.received, server.replies, server.lines, server.page_size, server.extra = [], [], said(), 1000, {}
        server.hold = threading.Event()
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def close():
            server.hold.set()
            server.shutdown()
            server.server_close()
            thread.join()
        self.addCleanup(close)
        self.url = f'http://127.0.0.1:{server.server_port}'
        moved = patch.object(GeminiProvider, 'fixed_url', self.url)
        moved.start()
        self.addCleanup(moved.stop)
        gemini.forget_models()
        self.addCleanup(gemini.forget_models)

    def provider(self, key=SECRET):
        return GeminiProvider(self.url, 'host', 'reference', credentials=Keys(key))

    def chat(self, lines=None, model=LITE, messages=USER, **kwargs):
        if lines is not None:
            self.server.lines = lines
        return list(self.provider().chat(model, messages, **kwargs))

    def asked(self):
        """The requests to the Interactions API: (body, headers) each."""
        return [(request[2], request[3]) for request in self.server.received if request[1] == '/v1beta/interactions']

    def sent(self):
        return self.asked()[-1][0]


class DeclarationTests(unittest.TestCase):
    def test_the_type_says_what_the_host_editor_and_the_views_read(self):
        cls, caps = GeminiProvider, GeminiProvider.capabilities
        self.assertEqual((cls.kind, cls.label, cls.default_name, cls.name_example, cls.url_example, cls.fixed_url),
                         ('gemini', 'Google Gemini', 'Google Gemini', 'Google Gemini', '', URL))
        self.assertEqual(URL, 'https://generativelanguage.googleapis.com')
        self.assertEqual((cls.requires_key, cls.key_optional, cls.is_paid), (True, False, True))
        self.assertEqual(cls.key_url, 'https://aistudio.google.com/apikey')
        offered = {name for name, value in vars(caps).items() if value is True}
        self.assertEqual(offered, {'embeddings', 'thinking_levels', 'structured_output', 'tools', 'thinking_text',
                                   'image_embeddings', 'image_generation', 'image_references', 'carries_reasoning',
                                   'carries_past_summary', 'decisions', 'decision_images', 'web_search', 'documents'})
        # No box questions; the sampling options it takes are all of Tureen's but Top K and Min P.
        self.assertFalse(caps.decision_boxes or caps.refusal_fallback or caps.refuses_long_input)
        self.assertEqual(caps.left_out, ())
        self.assertIs(PROVIDERS['gemini'], cls)
        order = list(PROVIDERS)
        self.assertEqual(order[order.index('anthropic') + 1], 'gemini')
        self.assertEqual(cls(URL)._address('/interactions'),
                         'https://generativelanguage.googleapis.com/v1beta/interactions')
        with self.assertRaisesRegex(ValueError, '^Google Gemini requires https://generativelanguage'):
            cls.check_url('https://example.com')
        cls.check_url(URL)
        with self.assertRaisesRegex(ProviderError, 'Google Gemini requires'):
            cls('https://example.com').list_models()


class ModelTests(Loopback):
    def test_the_list_is_read_page_after_page_and_only_chat_models_are_listed(self):
        self.server.page_size = 20
        models = self.provider().list_models()
        self.assertEqual([model['name'] for model in models], CHAT)
        paths = [request[1] for request in self.server.received]
        self.assertEqual(paths, ['/v1beta/models?pageSize=1000', '/v1beta/models?pageSize=1000&pageToken=20',
                                 '/v1beta/models?pageSize=1000&pageToken=40', '/v1beta/models?pageSize=1000&pageToken=60'])
        for _method, _path, _body, headers in self.server.received:
            self.assertEqual(headers, {'x-goog-api-key': SECRET, 'Authorization': None})
        self.assertEqual(models[0], {'name': 'gemma-4-26b-a4b-it',
                                     'digest': gemini.fingerprint('gemma-4-26b-a4b-it', '001')})
        for word in ('image', 'banana', 'tts', 'lyria', 'transcribe', 'omni', 'robotics', 'computer-use',
                     'antigravity', 'deep-research', 'aqa', 'genie', 'embedding', 'decision', 'live'):
            self.assertFalse([name for name in (model['name'] for model in models) if word in name], word)
        self.assertNotIn(SECRET, repr(self.provider()))
        self.assertEqual(self.provider().probe(), f'Connected\nAvailable models: {len(CHAT)}')
        self.assertEqual(self.provider().model_tag(LITE)['name'], LITE)

    def test_the_list_s_guard_and_an_empty_list(self):
        self.server.page_size = 2
        with patch.object(gemini, 'PAGES', 3):
            self.provider().list_models()
        self.assertEqual(len(self.server.received), 3)
        with patch.object(Handler, 'page', lambda handler: {}):
            self.assertEqual(self.provider().list_models(), [])  # An empty list is left out of the answer.

    def test_details_come_from_the_list_and_the_levels_table(self):
        show = self.provider().show_model
        details = show(LITE)
        self.assertEqual(details, {'supports': {'tools': True, 'structured_output': True, 'thinking': True,
                                                'web_search': True, 'documents': True, 'vision': True},
                                   'thinking_levels': [False, True, 'low', 'medium', 'high'],
                                   'context_length': 1048576, 'max_completion_tokens': 65536})
        self.assertEqual(self.server.received[-1][1], '/v1beta/models/' + LITE)
        levels = {'gemini-4-neon': [None, True, 'low', 'medium', 'high', 'max'],
                  'gemini-4-hydrogen': [None, True, 'low', 'medium', 'high', 'max'],
                  'gemini-4-carbon': [None, True, 'low', 'medium', 'high'],
                  'gemini-3.8-flash': [None, True, 'low', 'medium', 'high'],
                  'gemini-3.1-pro-preview': [None, True, 'low', 'medium', 'high'],  # a -preview name of the family
                  'gemini-3.6-flash': [None, False, True, 'low', 'medium', 'high'],
                  'gemini-3.1-flash-lite-preview': [None, False, True, 'low', 'medium', 'high'],
                  'gemini-3-flash-preview': [None, False, True, 'low', 'medium', 'high'],
                  'gemma-4-31b-it': [None, False, True, 'high'],
                  'gemini-2.5-flash': [None, True],  # not in the table: On alone, as every chat model thinks
                  'gemini-flash-latest': [None, True]}
        for model, values in levels.items():
            with self.subTest(model=model):
                found = show(model)
                self.assertEqual(thinking_values(found), values)
                record = self.provider().model_capabilities(found)
                self.assertTrue(record.thinking_levels and record.structured_output and record.thinking_text)
        # Images are said for a Gemini model, and nothing is said either way for another.
        self.assertIs(supports(show('gemini-4-neon'), 'vision'), True)
        self.assertIsNone(supports(show('gemma-4-31b-it'), 'vision'))
        self.assertEqual((show('gemini-4-carbon')['context_length'], show('gemini-4-carbon')['max_completion_tokens']),
                         (1048576, 32768))
        with self.assertRaisesRegex(ProviderError, "^The host has no such model, or this key may not use it: Model "
                                                   "'gemini-not-a-model' not found"):
            show('gone')

    def test_every_chat_model_thinks_and_the_type_s_record_stands_otherwise(self):
        # Every chat model of the list says it thinks (measured, 2026-12-13): one with no flag is taken to as well.
        other = describe({'name': 'models/gemini-other', 'inputTokenLimit': 1000})
        self.assertEqual(other, {'supports': {'tools': True, 'structured_output': True, 'thinking': True,
                                              'web_search': True, 'documents': True, 'vision': True},
                                 'thinking_levels': [True],
                                 'context_length': 1000})
        self.assertEqual(thinking_values(other), [None, True])
        # Details that say no thinking, from wherever, still narrow the record.
        quiet = {'supports': {'tools': True, 'structured_output': True, 'thinking': False}, 'thinking_levels': []}
        record = GeminiProvider(URL).model_capabilities(quiet)
        self.assertFalse(record.thinking_levels or record.thinking_text)
        self.assertTrue(record.structured_output and record.tools)
        for given in (None, {}, {'supported_parameters': ['temperature']}, 'text'):
            self.assertIs(GeminiProvider(URL).model_capabilities(given), GeminiProvider.capabilities)

    def test_the_longest_name_in_the_table_wins_and_a_name_must_match_at_a_word(self):
        self.assertEqual(levels_of('gemini-3.5-flash-lite'), gemini.FLASH)
        self.assertEqual(levels_of('gemini-3.1-flash-lite-preview'), gemini.FLASH)
        self.assertEqual(levels_of('gemini-3.1-pro-preview-customtools'), gemini.CARBON)
        self.assertEqual(levels_of('gemini-4-neon'), gemini.NEON)
        self.assertEqual(levels_of('gemma-4-26b-a4b-it'), ('minimal', 'high'))
        for name in ('gemini-4-neonx', 'gemini-3', 'gemini-2.5-flash', 'gemma-40', 'gemini-flash-latest'):
            self.assertIsNone(levels_of(name), name)


def config(model=LITE, **kwargs):
    return interaction_body(model, USER, **kwargs).get('generation_config')


class RequestTests(unittest.TestCase):
    def test_thinking_by_model_for_each_of_tureen_s_settings(self):
        refused = 'refused'
        table = {
            'gemini-4-neon': (None, refused, None, 'low', 'medium', 'high', 'xhigh'),
            'gemini-4-carbon': (None, refused, None, 'low', 'medium', 'high', refused),
            'gemini-3.1-pro-preview': (None, refused, None, 'low', 'medium', 'high', refused),
            'gemini-3.5-flash-lite': (None, 'minimal', None, 'low', 'medium', 'high', refused),
            'gemini-3-flash-preview': (None, 'minimal', None, 'low', 'medium', 'high', refused),
            'gemma-4-31b-it': (None, 'minimal', None, refused, refused, 'high', refused),
            'gemini-2.5-flash': (None, refused, None, refused, refused, refused, refused)}  # not in the table
        for model, expected in table.items():
            for setting, level in zip((None, False, True, 'low', 'medium', 'high', 'max'), expected):
                with self.subTest(model=model, setting=setting):
                    if level == refused:
                        with self.assertRaisesRegex(ProviderError, 'Invalid thinking setting'):
                            config(model, thinking=setting)
                        continue
                    # Summaries are asked for every model, as every chat model thinks; a level only where one is sent.
                    self.assertEqual(config(model, thinking=setting),
                                     dict({'thinking_summaries': 'auto'}, **({'thinking_level': level} if level else {})))
        # A model the table does not have: its default or On, with summaries and no level.
        self.assertEqual(config('gemini-quiet'), {'thinking_summaries': 'auto'})
        self.assertEqual(config('gemini-quiet', thinking=True), {'thinking_summaries': 'auto'})
        for setting in (False, 'low', 'max'):
            with self.subTest(setting=setting), self.assertRaisesRegex(ProviderError, 'Invalid thinking setting'):
                config('gemini-quiet', thinking=setting)
        for setting in ('xhigh', 'minimal', 1, 0, 'none'):
            with self.subTest(setting=setting), self.assertRaisesRegex(ProviderError, 'Invalid thinking setting'):
                config(thinking=setting)

    def test_the_options_sent_and_those_left_out(self):
        caps = GeminiProvider.capabilities
        wire = WireOptions(options={'temperature': 0.5, 'top_p': 0.9, 'top_k': 5, 'min_p': 0.1, 'seed': 1,
                                    'stop': ['x'], 'num_predict': 64, 'num_ctx': 4096}, logprobs=True, keep_alive=60)
        self.assertEqual(caps.unsupported(wire), ['Top K', 'Min P', 'Context size (tokens)', 'Model Retention',
                                                  'Return token probabilities (logprobs)'])
        with self.assertRaisesRegex(ValueError, r'^Gem does not support: Top K\.$'):
            GeminiProvider(URL).check(WireOptions(options={'top_k': 5}), {'name': 'Gem'}, 'm', None)
        self.assertEqual(config(options={'temperature': 0.5, 'top_p': 0.9, 'seed': 7, 'stop': ['x', 'y'],
                                         'num_predict': 300}),
                         {'temperature': 0.5, 'top_p': 0.9, 'seed': 7, 'stop_sequences': ['x', 'y'],
                          'max_output_tokens': 300, 'thinking_summaries': 'auto'})
        self.assertEqual(config(options={'stop': 'x', 'num_predict': 512.0})['stop_sequences'], ['x'])
        self.assertEqual(config(options={'num_predict': 512.0})['max_output_tokens'], 512)
        # No cap is sent for 0, a negative number or none: the model's own most stands.
        for options in ({'num_predict': 0}, {'num_predict': -1}, None, {'stop': []}):
            with self.subTest(options=options):
                self.assertEqual(config(options=options), {'thinking_summaries': 'auto'})
        for options in ({'top_k': 5}, {'min_p': 0.1}, {'num_ctx': 4096}, {'presence_penalty': 0.1}):
            with self.subTest(options=options), self.assertRaisesRegex(ProviderError, 'does not accept'):
                config(options=options)
        with self.assertRaisesRegex(ProviderError, r'does not accept: keep_alive, logprobs\.$'):
            config(keep_alive=60, logprobs=True)

    def test_structured_output_with_and_without_a_schema(self):
        schema = {'type': 'object', 'properties': {'name': {'type': 'string', 'minLength': 1},
                                                   'age': {'type': 'integer', 'minimum': 0},
                                                   'tags': {'type': 'array', 'items': {'type': 'string'},
                                                            'maxItems': 3}}, 'required': ['name']}
        data = interaction_body(LITE, USER, format=schema)
        self.assertEqual(data['response_format'], {'type': 'text', 'mime_type': 'application/json', 'schema': schema})
        self.assertIsNot(data['response_format']['schema'], schema)
        self.assertEqual(interaction_body(LITE, USER, format='json')['response_format'],
                         {'type': 'text', 'mime_type': 'application/json'})
        GeminiProvider(URL).check(WireOptions(format='json'), {'name': 'Gem'}, 'm', None)
        with self.assertRaisesRegex(ProviderError, 'Invalid output format'):
            interaction_body(LITE, USER, format='yaml')

    def test_tools_are_sent_whole(self):
        data = interaction_body(LITE, USER, tools=TOOLS + [{'type': 'function', 'function': {'name': 'bare'}}])
        self.assertEqual(data['tools'], [
            {'type': 'function', 'name': 'get_weather', 'description': 'The weather in one city.',
             'parameters': TOOLS[0]['function']['parameters']},
            {'type': 'function', 'name': 'bare', 'parameters': {'type': 'object', 'properties': {}}}])
        self.assertNotIn('tool_choice', data)
        with self.assertRaisesRegex(ProviderError, 'does not accept: google_search'):
            interaction_body(LITE, USER, tools=[{'type': 'google_search'}])  # Tureen's name for it is another.

    def test_nothing_is_stored_by_any_request_the_module_builds(self):
        given = carried_history() + [{'role': 'user', 'content': 'And?', 'images': [PNG]}]
        for written in (False, True):
            for kwargs in ({}, {'tools': TOOLS}, {'format': 'json'}, {'thinking': 'high'},
                           {'options': {'temperature': 0.1, 'num_predict': 9}}, {'images': [PNG]}):
                for messages in (USER, given, carried_history(), [{'role': 'system', 'content': 'S.'}] + USER):
                    with self.subTest(written=written, kwargs=kwargs):
                        data = interaction_body(LITE, messages, written=written, **kwargs)
                        self.assertIs(data['store'], False)
                        self.assertEqual(list(data)[:3], ['model', 'store', 'stream'])
                        self.assertIs(data['stream'], True)

    def test_a_history_of_every_shape(self):
        given = [
            {'role': 'system', 'content': 'Be brief.'},
            {'role': 'assistant', 'content': 'I begin.'},  # a history that begins with a reply
            {'role': 'user', 'content': 'Weather?', 'images': [PNG]},
            {'role': 'user', 'content': 'In three cities.'},  # two in a row stay two
            {'role': 'assistant', 'content': '', 'thinking': 'shown, never sent', 'tool_calls': [
                {'id': 'call_a', 'function': {'name': 'get_weather', 'arguments': {'city': 'Oslo'}}},
                {'function': {'name': 'get_weather', 'arguments': '{"city": "Lima"}'}},
                {'id': 'call_c', 'function': {'name': 'get_weather', 'arguments': 'not json'}}]},
            {'role': 'tool', 'content': '4 degrees', 'tool_call_id': 'call_a', 'images': [PNG]},
            {'role': 'tool', 'content': '12 degrees', 'tool_name': 'get_weather'},  # matched to the id-less call
            {'role': 'tool', 'content': 'orphan', 'tool_call_id': 'call_none'},  # no call asked for it: not sent
            {'role': 'user', 'content': 'A note after the results.'},
            {'role': 'assistant', 'content': ''},  # nothing said
            {'role': 'user', 'content': ''},  # nothing at all: left out
            {'role': 'user', 'content': 'Thanks', 'images': [PNG]}]
        system, made = turns(given)
        self.assertEqual(system, 'Be brief.')
        image = {'type': 'image', 'data': PNG, 'mime_type': 'image/png'}
        self.assertEqual(steps_of(made), [
            {'type': 'model_output', 'content': [{'type': 'text', 'text': 'I begin.'}]},
            {'type': 'user_input', 'content': [{'type': 'text', 'text': 'Weather?'}, image]},
            {'type': 'user_input', 'content': [{'type': 'text', 'text': 'In three cities.'}]},
            {'type': 'function_call', 'id': 'call_a', 'name': 'get_weather', 'arguments': {'city': 'Oslo'}},
            {'type': 'function_call', 'id': 'call00001', 'name': 'get_weather', 'arguments': {'city': 'Lima'}},
            {'type': 'function_call', 'id': 'call_c', 'name': 'get_weather', 'arguments': {}},
            # Each result right after its reply's calls, with its name; a call with none has none written.
            {'type': 'function_result', 'name': 'get_weather', 'call_id': 'call_a',
             'result': [{'type': 'text', 'text': '4 degrees'}, image]},
            {'type': 'function_result', 'name': 'get_weather', 'call_id': 'call00001', 'result': '12 degrees'},
            {'type': 'user_input', 'content': [{'type': 'text', 'text': 'A note after the results.'}]},
            {'type': 'user_input', 'content': [{'type': 'text', 'text': 'Thanks'}, image]}])
        # The system prompt is a string apart, never a step; the images of a request go on its last user message.
        data = interaction_body(LITE, given)
        self.assertEqual((data['system_instruction'], data['input']), ('Be brief.', steps_of(made)))
        self.assertNotIn('system_input', json.dumps(data))
        self.assertEqual(interaction_body(LITE, USER, images=[PNG])['input'],
                         [{'type': 'user_input', 'content': [{'type': 'text', 'text': 'hello'}, image]}])
        self.assertNotIn('system_instruction', interaction_body(LITE, USER))


CALLED_TWICE = {'role': 'assistant', 'content': '', 'tool_calls': [
    {'id': 'call_1', 'function': {'name': 'get_weather', 'arguments': {'city': 'Oslo'}}},
    {'id': 'call_2', 'function': {'name': 'get_weather', 'arguments': {'city': 'Lima'}}}]}
RESULTS = [{'role': 'tool', 'content': '4 degrees', 'tool_call_id': 'call_1'},
           {'role': 'tool', 'content': '20 degrees', 'tool_call_id': 'call_2'}]


def thought(signature='sig', summary='Two cities.'):
    made = {'type': 'thought', 'signature': signature}
    if summary:
        made['summary'] = [{'type': 'text', 'text': summary}]
    return made


def carried_history(signature='sig'):
    """A turn still open: a reply that carried one thought before its two calls, and their results."""
    return [{'role': 'user', 'content': 'Weather in Oslo and Lima?'},
            dict(CALLED_TWICE, carried=[{'value': json.dumps(thought(signature)), 'type': 'thought', 'call': 0}]),
            *RESULTS]


CALLS = [{'type': 'function_call', 'id': 'call_1', 'name': 'get_weather', 'arguments': {'city': 'Oslo'}},
         {'type': 'function_call', 'id': 'call_2', 'name': 'get_weather', 'arguments': {'city': 'Lima'}}]
RESULT_STEPS = [{'type': 'function_result', 'name': 'get_weather', 'call_id': 'call_1', 'result': '4 degrees'},
                {'type': 'function_result', 'name': 'get_weather', 'call_id': 'call_2', 'result': '20 degrees'}]
ASK = {'type': 'user_input', 'content': [{'type': 'text', 'text': 'Weather in Oslo and Lima?'}]}
WORD = {'type': 'thought', 'signature': SKIP}


def sent_steps(messages, written=False):
    return steps_of(turns(messages)[1], written)


class OpenTurnTests(unittest.TestCase):
    """A call of the turn still open needs a thought before it (measured, WP-242)."""

    def test_a_carried_thought_goes_back_before_its_calls_and_two_calls_follow_one_thought(self):
        self.assertEqual(sent_steps(carried_history()), [ASK, thought(), *CALLS, *RESULT_STEPS])

    def test_with_none_the_fixed_word_stands_before_the_first_call(self):
        self.assertEqual(sent_steps([USER[0], CALLED_TWICE, *RESULTS]),
                         [{'type': 'user_input', 'content': [{'type': 'text', 'text': 'hello'}]}, WORD, *CALLS,
                          *RESULT_STEPS])
        # After a reply's text, the word is still before the call.
        reply = dict(CALLED_TWICE, content='Checking.')
        steps = sent_steps([USER[0], reply, *RESULTS])
        self.assertEqual(steps[1:4], [{'type': 'model_output', 'content': [{'type': 'text', 'text': 'Checking.'}]},
                                      WORD, CALLS[0]])
        # A history that begins with a reply that calls: all of it is the open turn.
        self.assertEqual(sent_steps([CALLED_TWICE, *RESULTS])[0], WORD)

    def test_a_call_of_an_earlier_turn_needs_none(self):
        given = [USER[0], CALLED_TWICE, *RESULTS, {'role': 'assistant', 'content': 'Oslo is colder.'},
                 {'role': 'user', 'content': 'Thanks.'}]
        self.assertNotIn('thought', [step['type'] for step in sent_steps(given)])
        # A note after the results ends the turn as a user's message does (measured taken).
        noted = [USER[0], CALLED_TWICE, *RESULTS, {'role': 'user', 'content': 'A note.'}]
        self.assertNotIn('thought', [step['type'] for step in sent_steps(noted)])

    def test_each_reply_of_the_open_turn_is_seen_to(self):
        second = {'role': 'assistant', 'content': '', 'tool_calls': [
            {'id': 'call_3', 'function': {'name': 'get_weather', 'arguments': {'city': 'Rome'}}}]}
        given = carried_history() + [second, {'role': 'tool', 'content': '15', 'tool_call_id': 'call_3'}]
        kinds = [(step['type'], step.get('signature')) for step in sent_steps(given)]
        self.assertEqual(kinds, [('user_input', None), ('thought', 'sig'), ('function_call', None),
                                 ('function_call', None), ('function_result', None), ('function_result', None),
                                 ('thought', SKIP), ('function_call', None), ('function_result', None)])
        # A thought before the second call alone: the first call has none before it, and is given the word.
        later = dict(CALLED_TWICE, carried=[{'value': json.dumps(thought()), 'type': 'thought', 'call': 1}])
        kinds = [(step['type'], step.get('signature')) for step in sent_steps([USER[0], later, *RESULTS])]
        self.assertEqual(kinds[1:5], [('thought', SKIP), ('function_call', None), ('thought', 'sig'),
                                      ('function_call', None)])

    def test_each_reply_of_the_open_turn_with_none_gets_its_own_word(self):
        # Measured: a second reply's call with no thought is refused though the first reply's had one.
        second = {'role': 'assistant', 'content': 'And Rome.', 'tool_calls': [
            {'id': 'call_3', 'function': {'name': 'get_weather', 'arguments': {'city': 'Rome'}}}]}
        given = [USER[0], dict(CALLED_TWICE, content='Checking.'), *RESULTS, second,
                 {'role': 'tool', 'content': '15', 'tool_call_id': 'call_3'}]
        kinds = [(step['type'], step.get('signature')) for step in sent_steps(given)]
        self.assertEqual(kinds, [('user_input', None), ('model_output', None), ('thought', SKIP),
                                 ('function_call', None), ('function_call', None), ('function_result', None),
                                 ('function_result', None), ('model_output', None), ('thought', SKIP),
                                 ('function_call', None), ('function_result', None)])

    def test_a_thought_with_no_signature_is_none_and_the_word_takes_its_place(self):
        for signature in ('', None, 7):
            with self.subTest(signature=signature):
                made = {'type': 'thought', 'summary': [{'type': 'text', 'text': 'Two cities.'}]}
                if signature is not None:
                    made['signature'] = signature
                reply = dict(CALLED_TWICE, carried=[{'value': json.dumps(made), 'type': 'thought', 'call': 0}])
                self.assertEqual(sent_steps([USER[0], reply, *RESULTS])[1:], [WORD, *CALLS, *RESULT_STEPS])
                # In a turn closed, nothing at all.
                closed = [USER[0], reply, *RESULTS, {'role': 'user', 'content': 'And?'}]
                self.assertNotIn('thought', [step['type'] for step in sent_steps(closed)])

    def test_a_summary_s_text_of_nothing_is_never_sent(self):
        for summary, sent in (([{'type': 'text', 'text': ''}], None),
                              ([{'type': 'text', 'text': ''}, {'type': 'text', 'text': 'Kept.'}],
                               [{'type': 'text', 'text': 'Kept.'}]),
                              ([{'type': 'text'}], None), ([], None)):
            with self.subTest(summary=summary):
                made = {'type': 'thought', 'signature': 'sig', 'summary': summary}
                reply = dict(CALLED_TWICE, carried=[{'value': json.dumps(made), 'type': 'thought', 'call': 0}])
                expected = {'type': 'thought', 'signature': 'sig'}
                if sent:
                    expected['summary'] = sent
                self.assertEqual(sent_steps([USER[0], reply, *RESULTS])[1], expected)

    def test_an_id_a_reply_repeats_is_made_unique_and_each_result_goes_to_its_call_in_order(self):
        reply = {'role': 'assistant', 'content': '', 'tool_calls': [
            {'id': 'x', 'function': {'name': 'get_weather', 'arguments': {'city': 'Oslo'}}},
            {'id': 'x', 'function': {'name': 'get_weather', 'arguments': {'city': 'Lima'}}},
            {'id': 'x_2', 'function': {'name': 'get_weather', 'arguments': {'city': 'Rome'}}},
            {'id': 'x', 'function': {'name': 'get_weather', 'arguments': {'city': 'Kyiv'}}}]}
        results = [{'role': 'tool', 'content': content, 'tool_call_id': id}
                   for content, id in (('4', 'x'), ('20', 'x'), ('15', 'x_2'), ('-3', 'x'))]
        steps = sent_steps([USER[0], reply, *results])
        self.assertEqual([(step['id'], step['arguments']['city']) for step in steps if step['type'] == 'function_call'],
                         [('x', 'Oslo'), ('x_3', 'Lima'), ('x_2', 'Rome'), ('x_4', 'Kyiv')])
        self.assertEqual([(step['call_id'], step['result']) for step in steps if step['type'] == 'function_result'],
                         [('x', '4'), ('x_3', '20'), ('x_2', '15'), ('x_4', '-3')])
        # Any other shape is sent as it is, and an id two replies share stays as it is in each.
        odd = 'functions.get weather:0 é'
        again = [USER[0], dict(CALLED_TWICE, tool_calls=[dict(CALLED_TWICE['tool_calls'][0], id=odd)]),
                 dict(RESULTS[0], tool_call_id=odd), {'role': 'user', 'content': 'Again.'},
                 dict(CALLED_TWICE, tool_calls=[dict(CALLED_TWICE['tool_calls'][0], id=odd)]),
                 dict(RESULTS[0], tool_call_id=odd)]
        self.assertEqual([step.get('id') or step.get('call_id') for step in sent_steps(again)
                          if step['type'] in ('function_call', 'function_result')], [odd] * 4)

    def test_a_reply_s_thought_before_its_text_and_what_is_not_a_thought(self):
        reply = {'role': 'assistant', 'content': 'Oslo is cold.', 'carried': [
            {'value': json.dumps(thought('first')), 'type': 'thought'},
            {'value': 'not json', 'type': 'thought'},
            {'value': json.dumps({'type': 'function_call', 'id': 'x'}), 'type': 'thought'}]}
        self.assertEqual(sent_steps([USER[0], reply])[1:], [
            thought('first'), {'type': 'model_output', 'content': [{'type': 'text', 'text': 'Oslo is cold.'}]}])

    def test_written_as_text_no_thought_and_the_open_turn_s_calls_and_results_as_words(self):
        earlier = [USER[0], CALLED_TWICE, *RESULTS, {'role': 'assistant', 'content': 'Done.'},
                   {'role': 'user', 'content': 'And now?'}]
        reply = dict(CALLED_TWICE, content='Checking.',
                     carried=[{'value': json.dumps(thought()), 'type': 'thought', 'call': 0}])
        pictured = [RESULTS[0], dict(RESULTS[1], images=[PNG])]
        steps = sent_steps(earlier + [reply, *pictured], written=True)
        image = {'type': 'image', 'data': PNG, 'mime_type': 'image/png'}
        self.assertNotIn('thought', [step['type'] for step in steps])
        # The earlier turn's calls stay calls: they need no thought.
        self.assertEqual(steps[1:5], [*CALLS, *RESULT_STEPS])
        self.assertEqual(steps[-2:], [
            {'type': 'model_output', 'content': [{'type': 'text', 'text': '\n\n'.join([
                'Checking.', 'I called the tool get_weather with the arguments {"city": "Oslo"}.',
                'I called the tool get_weather with the arguments {"city": "Lima"}.'])}]},
            {'type': 'user_input', 'content': [{'type': 'text', 'text': 'The tool get_weather returned: 4 degrees'},
                                               {'type': 'text', 'text': 'The tool get_weather returned: 20 degrees'},
                                               image]}])
        self.assertEqual(CALLED, 'I called the tool {name} with the arguments {arguments}.')
        # A call with no result has its line alone; a result of nothing says so.
        alone = sent_steps([USER[0], CALLED_TWICE, dict(RESULTS[0], content='')], written=True)
        self.assertEqual(alone[-1], {'type': 'user_input', 'content': [
            {'type': 'text', 'text': 'The tool get_weather returned no text.'}]})


class CarriedTests(Loopback):
    def test_the_type_is_given_what_its_host_and_model_made_also_from_before_a_summary(self):
        made = {'provider': 'gemini', 'hostId': 'host', 'model': LITE, 'summarised': True}
        message = dict(CALLED_TWICE, carried=[dict(made, value='A', type='thought', call=0),
                                              dict(made, value='B', type='thought', model='gemini-4-neon'),
                                              dict(made, value='C', type='thought', provider='anthropic')])
        given = carried_for([message], GeminiProvider.capabilities, 'host', 'gemini', LITE)
        self.assertEqual(given[0]['carried'], [{'value': 'A', 'type': 'thought', 'call': 0}])

    def test_a_stream_s_thought_comes_back_whole_with_its_place(self):
        chunks = self.chat(STREAMS['thought'], thinking='high')
        last = chunks[-1]
        part, = last['message']['carried']
        self.assertEqual(part['type'], 'thought')
        self.assertNotIn('call', part)
        made = json.loads(part['value'])
        self.assertEqual(made['signature'], 'Es8RCswRAVjV-test')
        self.assertEqual(made['summary'], [{'type': 'text', 'text': ''.join(
            chunk['message']['thinking'] for chunk in chunks)}])
        self.assertTrue(made['summary'][0]['text'].startswith('**Solving the sheep word problem**'))
        # Two calls after one thought: it goes with the first.
        last = self.chat(STREAMS['call'], tools=TOOLS)[-1]
        self.assertEqual([(json.loads(part['value']), part.get('call')) for part in last['message']['carried']],
                         [({'type': 'thought', 'signature': 'EqQBCqEBAVjV-test'}, 0)])
        # Sent back: at its place, as it came.
        given = [USER[0], dict({'role': 'assistant', 'content': ''}, **{'tool_calls': last['message']['tool_calls']},
                               carried=last['message']['carried']),
                 {'role': 'tool', 'content': '4', 'tool_call_id': 'call_test_1'},
                 {'role': 'tool', 'content': '20', 'tool_call_id': 'call_test_2'}]
        self.chat(said(), messages=given)
        self.assertEqual([step['type'] for step in self.sent()['input']],
                         ['user_input', 'thought', 'function_call', 'function_call', 'function_result',
                          'function_result'])
        self.assertEqual(self.sent()['input'][1], {'type': 'thought', 'signature': 'EqQBCqEBAVjV-test'})

    def test_a_summary_s_text_of_nothing_is_never_carried(self):
        start = [step_start(0, type='thought', summary=[{'type': 'text', 'text': ''}]),
                 delta(0, type='thought_signature', signature='s0'), step_stop(0)]
        empty_delta = [step_start(0, type='thought'), delta(0, type='thought_summary', content={'type': 'text',
                                                                                              'text': ''}),
                       delta(0, type='thought_signature', signature='s0'), step_stop(0)]
        joined = [step_start(0, type='thought', summary=[{'type': 'text', 'text': ''}]),
                  delta(0, type='thought_summary', content={'type': 'text', 'text': 'Some.'}),
                  delta(0, type='thought_signature', signature='s0'), step_stop(0)]
        for name, steps, expected in (('start', start, {'type': 'thought', 'signature': 's0'}),
                                      ('delta', empty_delta, {'type': 'thought', 'signature': 's0'}),
                                      ('joined', joined, {'type': 'thought', 'signature': 's0',
                                                          'summary': [{'type': 'text', 'text': 'Some.'}]})):
            with self.subTest(name):
                part, = self.chat(begun() + steps + text_step(1, 'T.') + [completed()])[-1]['message']['carried']
                self.assertEqual(json.loads(part['value']), expected)

    def test_a_thought_after_the_text_and_one_cut_with_no_signature_are_not_carried(self):
        lines = begun() + thought_step(0, 's0') + text_step(1, 'T.') + thought_step(2, 's2') + [completed()]
        self.assertEqual([json.loads(part['value'])['signature'] for part in self.chat(lines)[-1]['message']['carried']],
                         ['s0'])
        lines = begun() + thought_step(0, 's0') + text_step(1, 'T.') + thought_step(2, 's2') + call_step(
            3, 'c1', 'Oslo') + [completed('requires_action')]
        self.assertEqual([(json.loads(part['value'])['signature'], part.get('call'))
                          for part in self.chat(lines)[-1]['message']['carried']], [('s0', None), ('s2', 0)])
        cut = begun() + thought_step(0, '', 'Working.') + [completed('incomplete')]
        self.assertNotIn('carried', self.chat(cut)[-1]['message'])

    def test_a_request_refused_for_a_thought_is_sent_once_more_written_as_text(self):
        refused = (400, ERRORS['no_thought']['body'])
        self.server.replies = [refused]
        chunks = self.chat(said('Again.'), messages=carried_history(), tools=TOOLS)
        first, second = [body for body, _headers in self.asked()]
        self.assertEqual(first['input'], [ASK, thought(), *CALLS, *RESULT_STEPS])
        self.assertEqual(second['input'], [ASK, {'type': 'model_output', 'content': [{'type': 'text', 'text': (
            'I called the tool get_weather with the arguments {"city": "Oslo"}.\n\n'
            'I called the tool get_weather with the arguments {"city": "Lima"}.')}]},
            {'type': 'user_input', 'content': [{'type': 'text', 'text': 'The tool get_weather returned: 4 degrees'},
                                               {'type': 'text', 'text': 'The tool get_weather returned: 20 degrees'}]}])
        self.assertEqual((second['store'], second['tools'], second['generation_config']),
                         (False, first['tools'], first['generation_config']))
        self.assertEqual((chunks[-1]['reasoning_resent_count'], chunks[0]['message']['content']), (1, 'Again.'))
        # What was refused is not carried again: the next request of the same history, its turn still open, sends
        # the fixed word in its place, once. A real thought was refused, so the word itself is not taken as refused.
        self.assertFalse(gemini.word_refused())
        self.server.received.clear()
        self.chat(said(), messages=carried_history())
        sent, = self.asked()
        self.assertEqual(sent[0]['input'], [ASK, WORD, *CALLS, *RESULT_STEPS])
        # In a turn closed, nothing stands in its place; a thought made after it is carried as any other.
        self.server.received.clear()
        later = carried_history() + [{'role': 'assistant', 'content': 'Done.', 'carried': [
            {'value': json.dumps(thought('new')), 'type': 'thought'}]}, {'role': 'user', 'content': 'And?'}]
        self.chat(said(), messages=later)
        sent, = self.asked()
        self.assertEqual([(step['type'], step.get('signature')) for step in sent[0]['input']][:3],
                         [('user_input', None), ('function_call', None), ('function_call', None)])
        self.assertIn(thought('new'), sent[0]['input'])
        self.assertTrue(base.refused_before(json.dumps(thought())))
        # Forgotten with the model entries.
        gemini.forget_models()
        self.assertFalse(base.refused_before(json.dumps(thought())))

    def test_a_second_refusal_fails_and_no_resend_is_made_where_none_is_due(self):
        refused = (400, ERRORS['no_thought']['body'])
        self.server.replies = [refused, (400, {'error': {'message': 'Still refused.', 'code': 'invalid_request'}})]
        with self.assertRaisesRegex(ProviderError, '^Still refused.$') as caught:
            self.chat(messages=carried_history())
        self.assertEqual((caught.exception.status, caught.exception.kind), (400, STATUS))
        self.assertEqual(len(self.asked()), 2)
        too = (400, ERRORS['too_long']['body'])
        for replies, messages, says in (
                ([refused], USER, 'Function call is missing'),  # no thought sent: nothing to leave out
                ([too], carried_history(), 'input token count exceeds'),
                ([(429, {'error': {'message': 'Slow down.', 'code': 'rate_limit_exceeded'}})], carried_history(),
                 'usage or rate limit'),
                ([(500, {'error': {'message': 'Internal.', 'code': 'internal'}})], carried_history(), 'busy')):
            with self.subTest(says=says):
                gemini.forget_models()
                self.server.received.clear()
                self.server.replies = list(replies)
                with self.assertRaisesRegex(ProviderError, says):
                    self.chat(said('Never.'), messages=messages)
                self.assertEqual(len(self.asked()), 1)
        # The fixed word alone is a thought the request held: a refusal of it is sent again as text, too.
        gemini.forget_models()
        self.server.received.clear()
        self.server.replies = [refused]
        self.chat(said(), messages=[USER[0], CALLED_TWICE, *RESULTS])
        first, second = [body for body, _headers in self.asked()]
        self.assertIn(WORD, first['input'])
        self.assertNotIn('thought', json.dumps(second['input']))
        # The word alone was refused: remembered, and the next request that would hold it is sent once, as text.
        self.assertTrue(gemini.word_refused())
        self.server.received.clear()
        given = [USER[0], CALLED_TWICE, *RESULTS, {'role': 'assistant', 'content': 'Done.'},
                 {'role': 'user', 'content': 'Rome?'}, dict(CALLED_TWICE, tool_calls=CALLED_TWICE['tool_calls'][:1]),
                 RESULTS[0]]
        last = self.chat(said(), messages=given)[-1]
        sent, = self.asked()
        self.assertEqual(sent[0]['input'], steps_of(turns(given)[1], written=True))
        self.assertNotIn('thought', json.dumps(sent[0]['input']))
        self.assertNotIn('reasoning_resent_count', last)
        # A request that needs no word is sent as before; forgetting the refused parts forgets the word.
        self.server.received.clear()
        self.chat(said(), messages=USER)
        self.assertEqual(self.sent()['input'], [{'type': 'user_input', 'content': [{'type': 'text',
                                                                                    'text': 'hello'}]}])
        gemini.forget_models()
        self.assertFalse(gemini.word_refused())
        self.server.received.clear()
        self.chat(said(), messages=[USER[0], CALLED_TWICE, *RESULTS])
        self.assertIn(WORD, self.sent()['input'])

    def test_no_resend_for_a_wrong_key_or_an_error_inside_the_stream(self):
        wrong = (ERRORS['wrong_key']['status'], ERRORS['wrong_key']['body'])
        for messages in (carried_history(), [USER[0], CALLED_TWICE, *RESULTS]):  # a thought, the word
            with self.subTest(messages=len(messages)):
                self.server.received.clear()
                self.server.replies = [wrong]
                with self.assertRaisesRegex(ProviderError, '^The server rejected the API key'):
                    self.chat(said('Never.'), messages=messages)
                self.assertEqual(len(self.asked()), 1)
                self.assertTrue(holds(self.sent()))
                self.assertFalse(gemini.word_refused())
        # An error event after the stream began: the request was taken, and is not sent again.
        self.server.received.clear()
        lines = said()[:5] + ['event: error', 'data: ' + json.dumps(
            {'error': {'message': 'Bad thing.', 'code': 'invalid_request'}})]
        with self.assertRaisesRegex(ProviderError, '^Bad thing.$'):
            self.chat(lines, messages=carried_history())
        self.assertEqual(len(self.asked()), 1)
        self.assertFalse(base.refused_before(json.dumps(thought())))


def holds(body):
    return any(step['type'] == 'thought' for step in body['input'])


class StreamTests(Loopback):
    def test_recorded_text_with_the_usage(self):
        chunks = self.chat(STREAMS['text'])
        self.assertEqual([chunk['message']['content'] for chunk in chunks[:-1]], ['Red\n', 'Blue\nYellow'])
        self.assertEqual({key: value for key, value in chunks[-1].items() if key != 'message'},
                         {'done': True, 'done_reason': 'stop', 'prompt_eval_count': 10, 'prompt_eval_cached_count': 0,
                          'eval_count': 5, 'eval_reasoning_count': 0})
        # Nothing asked of the list before the request.
        self.assertEqual([request[1] for request in self.server.received], ['/v1beta/interactions'])
        body, headers = self.asked()[-1]
        self.assertEqual(headers, {'x-goog-api-key': SECRET, 'Authorization': None})
        self.assertEqual(body, {'model': LITE, 'store': False, 'stream': True,
                                'input': [{'type': 'user_input', 'content': [{'type': 'text', 'text': 'hello'}]}],
                                'generation_config': {'thinking_summaries': 'auto'}})

    def test_recorded_thought_then_text_with_the_thoughts_counted_as_output(self):
        chunks = self.chat(STREAMS['thought'], thinking='high')
        thinking = ''.join(chunk['message']['thinking'] for chunk in chunks)
        content = ''.join(chunk['message']['content'] for chunk in chunks)
        self.assertTrue(thinking.startswith('**Solving the sheep word problem**'), thinking)
        self.assertTrue(content.endswith('leaves **24** sheep.'), content)
        last = chunks[-1]
        self.assertEqual({key: last[key] for key in ('prompt_eval_count', 'eval_count', 'eval_reasoning_count')},
                         {'prompt_eval_count': 41, 'eval_count': 620, 'eval_reasoning_count': 580})
        self.assertEqual(self.sent()['generation_config'], {'thinking_level': 'high', 'thinking_summaries': 'auto'})

    def test_recorded_calls_one_call_and_malformed_arguments(self):
        last = self.chat(STREAMS['call'], tools=TOOLS)[-1]
        self.assertEqual((last['done'], last['done_reason']), (True, 'tool_calls'))
        self.assertEqual(last['message']['tool_calls'], [
            {'function': {'name': 'get_weather', 'arguments': {'city': 'Oslo'}}, 'id': 'call_test_1'},
            {'function': {'name': 'get_weather', 'arguments': {'city': 'Lima'}}, 'id': 'call_test_2'}])
        self.assertEqual(self.sent()['tools'], [{'type': 'function', 'name': 'get_weather',
                                                 'description': 'The weather in one city.',
                                                 'parameters': TOOLS[0]['function']['parameters']}])
        one = begun() + thought_step(0) + [step_start(1, id='c1', type='function_call', name='get_weather',
                                                      arguments={}),
                                           delta(1, type='arguments_delta', arguments='{"city": '),
                                           delta(1, type='arguments_delta', arguments='"Oslo"}'), step_stop(1),
                                           completed('requires_action')]
        self.assertEqual(self.chat(one)[-1]['message']['tool_calls'],
                         [{'function': {'name': 'get_weather', 'arguments': {'city': 'Oslo'}}, 'id': 'c1'}])
        # Arguments that do not parse are handed on as text, for the loop's malformed-call path; ones given whole at
        # the start are taken.
        broken = begun() + [step_start(0, id='c1', type='function_call', name='get_weather', arguments={}),
                            delta(0, type='arguments_delta', arguments='{"city": "Os'), step_stop(0),
                            step_start(1, id='c2', type='function_call', name='now', arguments={'zone': 'UTC'}),
                            step_stop(1), completed('requires_action')]
        self.assertEqual(self.chat(broken)[-1]['message']['tool_calls'], [
            {'function': {'name': 'get_weather', 'arguments': '{"city": "Os'}, 'id': 'c1'},
            {'function': {'name': 'now', 'arguments': {'zone': 'UTC'}}, 'id': 'c2'}])

    def test_each_status(self):
        for status, done in (('completed', 'stop'), ('requires_action', 'tool_calls'), ('incomplete', 'length'),
                             ('something_new', 'something_new')):
            with self.subTest(status=status):
                self.assertEqual(self.chat(said(status=status))[-1]['done_reason'], done)
        for status in ('failed', 'cancelled'):
            with self.subTest(status=status):
                with self.assertRaisesRegex(ProviderError, r'^The response failed\.$') as caught:
                    self.chat(said(status=status))
                self.assertEqual(caught.exception.kind, ANSWER)
        failed = begun() + [completed('failed', error={'message': 'It broke.', 'code': 'internal'})]
        with self.assertRaisesRegex(ProviderError, '^It broke.$'):
            self.chat(failed)
        updated = begun() + [event('interaction.status_update', status='cancelled')]
        with self.assertRaisesRegex(ProviderError, r'^The response failed\.$'):
            self.chat(updated)

    def test_a_reply_cut_as_it_thought_is_seen_with_and_without_its_summary(self):
        usage = {'total_input_tokens': 34, 'total_output_tokens': 0, 'total_thought_tokens': 37,
                 'total_cached_tokens': 0}
        for summary in ('Working it out.', None):
            with self.subTest(summary=summary):
                lines = begun() + thought_step(0, '', summary) + [completed('incomplete', usage)]
                chunks = self.chat(lines, options={'num_predict': 40})
                last = chunks[-1]
                self.assertEqual((last['done_reason'], last['eval_count'], last['eval_reasoning_count']),
                                 ('length', 37, 37))
                reply = SimpleNamespace(text='', thought=''.join(chunk['message']['thinking'] for chunk in chunks),
                                        calls=[])
                self.assertIs(chat_run.cut_reasoning(reply, last), False)
                self.assertEqual(chat_run.said_nothing(reply, last, False, 'Gemini'), (True, False, None))
                self.assertEqual(self.sent()['generation_config']['max_output_tokens'], 40)

    def test_the_usage_and_what_was_cached(self):
        usage = {'total_tokens': 5612, 'total_input_tokens': 5610, 'total_cached_tokens': 2034,
                 'total_output_tokens': 2, 'total_thought_tokens': 3, 'total_tool_use_tokens': 0}
        last = self.chat(said(usage=usage))[-1]
        self.assertEqual({key: last[key] for key in ('prompt_eval_count', 'prompt_eval_cached_count', 'eval_count',
                                                     'eval_reasoning_count')},
                         {'prompt_eval_count': 5610, 'prompt_eval_cached_count': 2034, 'eval_count': 5,
                          'eval_reasoning_count': 3})
        counted = chat_run.usage_of('gemini', LITE, last)
        self.assertEqual((counted['inputTokens'], counted['cachedInputTokens'], counted['outputTokens']),
                         (5610, 2034, 5))
        self.assertNotIn('reasoning_resent_count', last)
        last = self.chat(said(usage={'total_input_tokens': 4}))[-1]
        self.assertEqual({key: last.get(key) for key in ('prompt_eval_count', 'eval_count')},
                         {'prompt_eval_count': 4, 'eval_count': None})

    def test_what_is_not_known_is_skipped_and_an_early_end_is_left_to_the_caller(self):
        lines = [': comment', 'event: step.start'] + begun() + [
            event('something_new', x=1), step_start(0, type='google_search_call', signature='g'),
            delta(0, type='text', text='never shown'), step_stop(0)] + text_step(1, 'Hi') + [
            delta(1, type='text_annotation_delta', annotations=[]), completed(), 'data: [DONE]']
        chunks = self.chat(lines)
        self.assertEqual([chunk['message']['content'] for chunk in chunks], ['Hi', ''])
        self.assertTrue(chunks[-1]['done'])
        chunks = self.chat(said()[:-2])
        self.assertEqual([chunk['message']['content'] for chunk in chunks], ['Hi.'])
        self.assertNotIn('done', chunks[-1])
        cut = begun() + [step_start(0, id='c1', type='function_call', name='now', arguments={})]
        self.assertEqual(self.chat(cut)[-1], {'message': {'content': '', 'thinking': '', 'tool_calls': [
            {'function': {'name': 'now', 'arguments': {}}, 'id': 'c1'}]}})
        self.assertEqual(self.chat([]), [])

    def test_two_thoughts_are_paragraphs(self):
        lines = begun() + thought_step(0, 's0', 'One.') + thought_step(1, 's1', 'Two.') + text_step(2, 'T') + [
            completed()]
        self.assertEqual(''.join(chunk['message']['thinking'] for chunk in self.chat(lines)), 'One.\n\nTwo.')

    def test_nothing_is_stored_by_any_request_sent(self):
        self.chat(STREAMS['text'])
        self.chat(STREAMS['call'], tools=TOOLS, thinking='low', format='json', options={'seed': 1})
        self.server.replies = [(400, ERRORS['no_thought']['body'])]
        self.chat(said(), messages=carried_history())
        bodies = [body for body, _headers in self.asked()]
        self.assertEqual(len(bodies), 4)
        for body in bodies:
            self.assertIs(body['store'], False)


class ErrorTests(Loopback):
    def test_each_error_in_tureen_s_words(self):
        key = 'The server rejected the API key, or requires one. Edit this host to check its API key.'
        rate = 'The server reported a usage or rate limit. Try again later.'
        busy = 'The host is busy or could not answer. Try again later.'
        missing = 'The host has no such model, or this key may not use it: '
        for status, body, words, long in (
                (ERRORS['wrong_key']['status'], ERRORS['wrong_key']['body'], key, False),  # 400 and a list
                (401, {'error': {'message': 'No key.', 'code': 'unauthenticated'}}, key, False),
                (403, {'error': {'code': 403, 'message': 'Denied.', 'status': 'PERMISSION_DENIED'}}, key, False),
                (404, ERRORS['unknown_model']['body'], missing + ERRORS['unknown_model']['body']['error']['message'],
                 False),
                (404, ERRORS['no_longer']['body'], missing + 'This model models/gemini-4-argon is no longer available '
                 'to new users. Please update your code to use models/gemini-4-carbon for the latest features and '
                 'improvements.', False),
                (429, {'error': {'message': 'Slow.', 'code': 'too_many_requests'}}, rate, False),
                (400, {'error': {'message': 'Quota.', 'code': 'quota_exceeded'}}, rate, False),
                (429, {'error': {'code': 429, 'message': 'Old shape.', 'status': 'RESOURCE_EXHAUSTED'}}, rate, False),
                (500, {'error': {'message': 'Internal.', 'code': 'internal'}}, busy, False),
                (503, {'error': {'code': 503, 'message': 'Overloaded.', 'status': 'UNAVAILABLE'}}, busy, False),
                (400, ERRORS['bad_step']['body'], ERRORS['bad_step']['body']['error']['message'], False),
                (400, ERRORS['top_k']['body'], "Unknown parameter 'top_k' at 'generation_config'.", False),
                (400, {'error': {'code': 400, 'message': 'Old words.', 'status': 'INVALID_ARGUMENT'}}, 'Old words.',
                 False),
                (400, ERRORS['too_long']['body'], 'The input token count exceeds the maximum number of tokens allowed '
                                                  '(1048576).', True)):
            with self.subTest(status=status, words=words):
                self.server.replies = [(status, body)]
                with self.assertRaises(ProviderError) as caught:
                    self.chat()
                self.assertEqual((str(caught.exception), caught.exception.status), (words, status))
                self.assertIs(too_long(caught.exception, 'gemini'), long)
        # A safety block, by its code, in one sentence that names it; not a refusal of the model's.
        for code in ('safety', 'recitation', 'language', 'prohibited_content', 'spii', 'blocklist', 'content_blocked'):
            with self.subTest(code=code):
                self.server.replies = [(400, {'error': {'message': 'Blocked.', 'code': code}})]
                with self.assertRaisesRegex(ProviderError, rf'^The host blocked this request or its reply \({code}\)\.$'):
                    self.chat()

    def test_a_404_with_no_words_of_the_api_s_says_the_status(self):
        for body in (['not json'], {'error': {'code': 'not_found'}}, {}):
            with self.subTest(body=body):
                self.server.replies = [(404, body)]
                with self.assertRaises(ProviderError) as caught:
                    self.chat()
                self.assertEqual((str(caught.exception), caught.exception.status), ('HTTP Error 404: Not Found', 404))
                self.assertNotIn('None', str(caught.exception))

    def test_an_error_inside_a_stream_and_one_from_the_list(self):
        for error, words in (({'message': 'Bad thing.', 'code': 'invalid_request'}, 'Bad thing.'),
                             ({'message': 'Slow.', 'code': 'rate_limit_exceeded'},
                              'The server reported a usage or rate limit. Try again later.'),
                             ({'message': 'No.', 'code': 'safety'}, 'The host blocked this request or its reply '
                                                                    '(safety).')):
            with self.subTest(error=error):
                lines = said()[:5] + ['event: error', 'data: ' + json.dumps({'error': error})]
                with self.assertRaises(ProviderError) as caught:
                    self.chat(lines)
                self.assertEqual((str(caught.exception), caught.exception.kind, caught.exception.code),
                                 (words, ANSWER, error['code']))
        with self.assertRaisesRegex(ProviderError, 'Invalid JSON'):
            self.chat(['data: [1, 2]'])

    def test_the_key_never_shows_and_none_is_explained(self):
        echoed = 'API key ' + SECRET + ' not valid here'
        for name, replies, lines in (
                ('http', [(400, {'error': {'message': echoed, 'code': 'invalid_request'}})], None),
                ('list', [(400, [{'error': {'code': 400, 'message': echoed, 'status': 'INVALID_ARGUMENT'}}])], None),
                ('stream', [], said()[:5] + ['event: error', 'data: ' + json.dumps(
                    {'error': {'message': echoed, 'code': 'invalid_request'}})])):
            with self.subTest(name):
                self.server.replies = replies
                with self.assertRaises(ProviderError) as caught:
                    self.chat(lines)
                self.assertEqual(str(caught.exception), 'API key [redacted] not valid here')
                self.assertNotIn(SECRET, str(caught.exception) + repr(caught.exception.args))
        keyless = GeminiProvider(self.url)
        self.server.replies = [(403, ERRORS['wrong_key']['body'])]
        with self.assertRaisesRegex(ProviderError, 'rejected the API key'):
            list(keyless.chat(LITE, USER))
        self.assertIsNone(self.server.received[-1][3]['x-goog-api-key'])


class LookupTests(Loopback):
    """Nothing is looked up before a chat: every chat model thinks and takes the summaries."""

    def test_no_model_is_looked_up_and_each_is_asked_for_summaries(self):
        for model in (LITE, 'gemini-2.5-flash', 'gemini-flash-latest', 'gemini-not-listed'):
            with self.subTest(model=model):
                self.server.received.clear()
                self.chat(model=model)
                self.assertEqual([request[1] for request in self.server.received], ['/v1beta/interactions'])
                self.assertEqual(self.sent()['generation_config'], {'thinking_summaries': 'auto'})
        self.assertFalse(hasattr(gemini, '_seen') or hasattr(gemini, 'SEEN_SECONDS'))


class EndTests(Loopback):
    def test_a_stop_in_the_middle_of_a_stream(self):
        self.server.lines = said()[:7] + [HOLD] + said()[7:]  # Held after the text: the next chunk needs a read.
        cancel = Gio.Cancellable()
        chunks = self.provider().chat(LITE, USER, cancellable=cancel)
        self.assertEqual(next(chunks)['message']['content'], 'Hi.')
        cancel.cancel()
        with self.assertRaises(RequestCancelled):
            next(chunks)
        self.server.hold.set()

    def test_a_redirect_is_not_followed(self):
        self.server.replies = [(307, {})]
        with self.assertRaises(ProviderError) as caught:
            self.chat()
        self.assertEqual(caught.exception.status, 307)
        self.assertNotIn('/v1beta/elsewhere', [request[1] for request in self.server.received])


def length(vector):
    return math.sqrt(math.fsum(number * number for number in vector))


class EmbeddingTests(Loopback):
    """Embeddings by `batchEmbedContents`, against replies kept from the real API (WP-242)."""
    TWO = 'gemini-embedding-2'
    ONE = 'gemini-embedding-001'
    KEY = 'The server rejected the API key, or requires one. Edit this host to check its API key.'

    def embed(self, model, input, **kwargs):
        return self.provider().embed(model, input, **kwargs)

    def calls(self):
        """The embedding requests: (path, body, headers) each."""
        return [request[1:] for request in self.server.received if request[1].endswith(':batchEmbedContents')]

    def test_the_embedding_models_come_from_the_list_with_their_limits(self):
        provider = self.provider()
        models = provider.list_embedding_models()
        self.assertEqual(models, [
            {'name': self.ONE, 'digest': gemini.fingerprint(self.ONE, '001'), 'capabilities': ['embedding'],
             'context_length': 2048},
            {'name': 'gemini-embedding-2-preview', 'digest': gemini.fingerprint('gemini-embedding-2-preview', '2'),
             'capabilities': ['embedding', 'vision'], 'context_length': 8192},
            {'name': self.TWO, 'digest': gemini.fingerprint(self.TWO, '2'), 'capabilities': ['embedding', 'vision'],
             'context_length': 8192}])
        # A chat model stays out of this list, and an embedding model out of the chat list.
        self.assertFalse({model['name'] for model in models} & set(CHAT))
        self.assertFalse([model for model in provider.list_models() if 'embedding' in model['name']])
        self.assertEqual(provider.show_model(self.TWO), {'capabilities': ['embedding', 'vision'],
                                                         'context_length': 8192})
        self.assertEqual(provider.show_model(self.ONE), {'capabilities': ['embedding'], 'context_length': 2048})
        # The limit is the entry's, never a table's.
        self.assertEqual((provider.embedding_context(self.TWO), provider.embedding_context(self.ONE)), (8192, 2048))
        self.server.extra['gemini-embedding-9'] = {'name': 'models/gemini-embedding-9', 'version': '9',
                                                   'inputTokenLimit': 512,
                                                   'supportedGenerationMethods': ['embedContent']}
        self.assertEqual(provider.embedding_context('gemini-embedding-9'), 512)
        # Which takes an image is by the name; any other is not known.
        self.assertEqual([provider.embeds_images(name) for name in (self.TWO, 'gemini-embedding-2-preview', self.ONE,
                                                                     'gemini-embedding-9', 'gemini-embedding-20')],
                         [True, True, False, None, None])
        # A collection finds its model by the list's entry, digest and all.
        self.assertEqual(provider.model_tag(self.TWO), {'name': self.TWO, 'digest': gemini.fingerprint(self.TWO, '2')})
        self.assertEqual(provider.model_tag(LITE)['name'], LITE)
        self.assertIsNone(provider.model_tag('gemini-not-a-model'))
        self.assertFalse(self.calls())

    def test_a_batch_of_texts_with_its_body_and_its_usage(self):
        kept = EMBEDDINGS['text']
        texts = ['Sentence number 0 about herons.', 'Herons stand in the reeds.', 'A third.']
        self.server.replies = [(200, {'embeddings': [{'values': kept['values']}] * 3,
                                      'usageMetadata': kept['usageMetadata']})]
        result = self.embed(self.TWO, texts, dimensions=4)
        (path, body, headers), = self.calls()
        self.assertEqual(path, '/v1beta/models/gemini-embedding-2:batchEmbedContents')
        self.assertEqual(headers, {'x-goog-api-key': SECRET, 'Authorization': None})
        self.assertEqual(body['requests'][0], dict(kept['request'], outputDimensionality=4))
        # One content of one part for each input; no task, no other field.
        self.assertEqual(body, {'requests': [{'model': 'models/gemini-embedding-2', 'content': {'parts': [{'text': text}]},
                                              'outputDimensionality': 4} for text in texts]})
        scale = length(kept['values'])
        self.assertEqual(result, {'embeddings': [[number / scale for number in kept['values']]] * 3,
                                  'prompt_eval_count': 16})
        # One text alone is a list of one.
        self.server.replies = [(200, {'embeddings': [{'values': kept['values']}]})]
        self.assertEqual(len(self.embed(self.TWO, 'One.', dimensions=4)['embeddings']), 1)
        self.assertEqual(self.calls()[-1][1]['requests'][0]['content'], {'parts': [{'text': 'One.'}]})

    def test_250_texts_go_as_three_calls_in_order_and_the_usage_is_summed(self):
        texts = [f'text {number}' for number in range(250)]
        result = self.embed(self.TWO, texts, dimensions=4)
        self.assertEqual([len(body['requests']) for _path, body, _headers in self.calls()], [100, 100, 50])
        sent = [request['content']['parts'][0]['text'] for _path, body, _headers in self.calls()
                for request in body['requests']]
        self.assertEqual(sent, texts)
        self.assertEqual([round(vector[0] / vector[1]) - 1 for vector in result['embeddings']], list(range(250)))
        self.assertEqual(result['prompt_eval_count'], 250)
        self.assertEqual(gemini.BATCH, 100)

    def test_an_image_with_its_body_and_its_type_from_its_bytes(self):
        kept = EMBEDDINGS['image']
        data = kept['request']['content']['parts'][0]['inline_data']['data']
        self.server.replies = [(200, {'embeddings': [{'values': kept['values']}],
                                      'usageMetadata': kept['usageMetadata']})]
        result = self.embed(self.TWO, [{'image': data}], dimensions=4)
        self.assertEqual(self.calls()[-1][1], {'requests': [dict(kept['request'], outputDimensionality=4)]})
        self.assertEqual(result['prompt_eval_count'], 258)
        self.assertAlmostEqual(length(result['embeddings'][0]), 1, places=9)
        # A text and an image in one call, each its own content; a JPEG named as one.
        jpeg = base64.b64encode(b'\xff\xd8\xff\xe0' + b'\0' * 20).decode()
        self.server.replies = [(200, {'embeddings': [{'values': kept['values']}] * 2})]
        self.embed(self.TWO, ['text 0', {'image': jpeg}], dimensions=4)
        self.assertEqual([request['content'] for request in self.calls()[-1][1]['requests']],
                         [{'parts': [{'text': 'text 0'}]},
                          {'parts': [{'inline_data': {'mime_type': 'image/jpeg', 'data': jpeg}}]}])

    def test_an_image_on_a_model_that_takes_none_fails_in_words(self):
        data = EMBEDDINGS['image']['request']['content']['parts'][0]['inline_data']['data']
        with self.assertRaisesRegex(ProviderError, r'^This model does not accept images\.$'):
            self.embed(self.ONE, ['text', {'image': data}])
        self.assertFalse(self.calls())  # The table says so: nothing is sent.
        # A model the table does not know is sent it, and the API's answer is put in the same words.
        refused = EMBEDDINGS['errors']['image_on_text_model']
        self.server.replies = [(refused['status'], refused['body'])]
        with self.assertRaises(ProviderError) as caught:
            self.embed('gemini-embedding-9', [{'image': data}])
        self.assertEqual((str(caught.exception), caught.exception.status), ('This model does not accept images.', 400))
        # A chat's error of that wording is the API's own.
        self.server.replies = [(refused['status'], refused['body'])]
        with self.assertRaisesRegex(ProviderError, r'^The text content is empty\.$'):
            self.chat()

    def test_the_size_asked_for_and_768_where_none_is(self):
        self.embed(self.TWO, 'text 1', dimensions=128)
        self.assertEqual(self.calls()[-1][1]['requests'][0]['outputDimensionality'], 128)
        result = self.embed(self.TWO, 'text 1')
        self.assertEqual(gemini.EMBEDDING_SIZE, 768)
        self.assertEqual(self.calls()[-1][1]['requests'][0]['outputDimensionality'], 768)
        self.assertEqual(len(result['embeddings'][0]), 768)
        # A size not the one asked for fails, as on the other types.
        self.server.replies = [(200, {'embeddings': [{'values': EMBEDDINGS['whole']['values']}]})]
        with self.assertRaisesRegex(ProviderError, '^The server returned 128 dimensions where 768 were requested'):
            self.embed(self.TWO, 'text 1')
        for wrong in (0, -1, 1.5, '768'):
            with self.subTest(wrong=wrong), self.assertRaisesRegex(ProviderError, 'positive integer'):
                self.embed(self.TWO, 'text 1', dimensions=wrong)

    def test_a_size_refused_in_the_api_s_words(self):
        refused = EMBEDDINGS['errors']['size']
        self.server.replies = [(refused['status'], refused['body'])]
        with self.assertRaises(ProviderError) as caught:
            self.embed(self.TWO, 'text 1', dimensions=4000)
        self.assertEqual((str(caught.exception), caught.exception.status), (refused['body']['error']['message'], 400))
        self.assertIn('outputDimensionality value of 4000', str(caught.exception))
        self.assertEqual(self.calls()[-1][1]['requests'][0]['outputDimensionality'], 4000)

    def test_every_vector_is_made_of_length_1_where_it_is_not(self):
        short, whole = EMBEDDINGS['short'], EMBEDDINGS['whole']
        self.assertAlmostEqual(length(short['values']), 0.587, places=3)  # gemini-embedding-001 at 768, as it came
        self.server.replies = [(200, {'embeddings': [{'values': short['values']}]})]
        vector, = self.embed(short['model'], 'text 1')['embeddings']
        self.assertAlmostEqual(length(vector), 1, places=12)
        scale = length(short['values'])
        self.assertEqual(vector, [number / scale for number in short['values']])
        # One of length 1 already, to the tolerance, is left as it came.
        self.assertNotEqual(length(whole['values']), 1)
        self.server.replies = [(200, {'embeddings': [{'values': whole['values']}]})]
        vector, = self.embed(whole['model'], 'text 1', dimensions=whole['size'])['embeddings']
        self.assertEqual(vector, whole['values'])
        # A zero vector is still an error.
        self.server.replies = [(200, {'embeddings': [{'values': [0.0, 0.0, 0.0, 0.0]}]})]
        with self.assertRaisesRegex(ProviderError, 'a vector is zero'):
            self.embed(self.TWO, 'text 1', dimensions=4)

    def test_a_reply_with_the_wrong_count_fails_in_any_call(self):
        values = EMBEDDINGS['text']['values']
        for reply in ({'embeddings': [{'values': values}]}, {'embeddings': []}, {}, {'embeddings': {'values': values}}):
            with self.subTest(reply=reply):
                self.server.replies = [(200, reply)]
                with self.assertRaisesRegex(ProviderError, '^The server returned an incorrect number of embeddings'):
                    self.embed(self.TWO, ['text 0', 'text 1'], dimensions=4)
        # The second call of a split is checked as the first.
        self.server.replies = [(200, embedded({'requests': [{'content': {'parts': [{'text': f'text {number}'}]},
                                                             'outputDimensionality': 4} for number in range(100)]})),
                               (200, {'embeddings': [{'values': values}]})]
        with self.assertRaisesRegex(ProviderError, 'incorrect number'):
            self.embed(self.TWO, [f'text {number}' for number in range(102)], dimensions=4)
        self.assertEqual(len(self.calls()), 6)

    def test_no_usage_where_the_reply_has_none(self):
        self.server.replies = [(200, {'embeddings': [{'values': EMBEDDINGS['short']['values']}]})]
        result = self.embed(self.ONE, 'text 1')
        self.assertEqual(set(result), {'embeddings'})

    def test_each_error_in_tureen_s_words(self):
        missing = 'The host has no such model, or this key may not use it: '
        rate = 'The server reported a usage or rate limit. Try again later.'
        for status, body, words in (
                (ERRORS['wrong_key']['status'], ERRORS['wrong_key']['body'], self.KEY),
                (403, {'error': {'code': 403, 'message': 'Denied.', 'status': 'PERMISSION_DENIED'}}, self.KEY),
                (404, ERRORS['unknown_model']['body'], missing + ERRORS['unknown_model']['body']['error']['message']),
                (404, {'error': {'code': 404, 'message': 'models/x is not found.', 'status': 'NOT_FOUND'}},
                 missing + 'models/x is not found.'),
                (429, {'error': {'code': 429, 'message': 'Slow.', 'status': 'RESOURCE_EXHAUSTED'}}, rate),
                (EMBEDDINGS['errors']['batch']['status'], EMBEDDINGS['errors']['batch']['body'],
                 '* BatchEmbedContentsRequest.requests: at most 100 requests can be in one batch\n')):
            with self.subTest(status=status, words=words):
                self.server.replies = [(status, body)]
                with self.assertRaises(ProviderError) as caught:
                    self.embed(self.TWO, 'text 1')
                self.assertEqual((str(caught.exception), caught.exception.status), (words, status))
        echoed = {'error': {'code': 400, 'message': 'API key ' + SECRET + ' not valid', 'status': 'INVALID_ARGUMENT'}}
        self.server.replies = [(400, echoed)]
        with self.assertRaisesRegex(ProviderError, r'^API key \[redacted\] not valid$'):
            self.embed(self.TWO, 'text 1')

    def test_what_is_refused_before_anything_is_sent(self):
        with self.assertRaisesRegex(ProviderError, r'^This server does not accept: keep_alive\.$'):
            self.embed(self.TWO, 'text 1', keep_alive='5m')
        for bad in ('', '   ', [], ['text', ''], [{'image': ''}], [{'audio': 'aGk='}]):
            with self.subTest(bad=bad), self.assertRaises(ProviderError):
                self.embed(self.TWO, bad)
        self.assertFalse(self.calls())


# The image models of the fixture's list, by hand, in its order (WP-248).
IMAGERS = ['gemini-2.5-flash-image', 'gemini-3-pro-image-preview', 'gemini-3-pro-image', 'nano-banana-pro-preview',
           'gemini-3.1-flash-image-preview', 'gemini-3.1-flash-image', 'gemini-3.1-flash-lite-image',
           'gemini-nano-banana-2.1', 'gemini-nano-banana-3']
PROMPT = 'A plain red circle on a white ground, flat, no text.'
JPEG = IMAGES['reply']['steps'][1]['content'][0]['data']


def image_reply(*content, usage=None):
    """The kept reply with another output in place of its image."""
    reply = copy.deepcopy(IMAGES['reply'])
    reply['steps'][1]['content'] = list(content)
    if usage is not None:
        reply['usage'] = usage
    return reply


class ImageTests(Loopback):
    """Images by the Interactions API, not streamed, against the reply and the errors kept from the real API."""
    MODEL = 'gemini-3.1-flash-lite-image'

    def generate(self, model=MODEL, options=None, references=None, reply=None, **kwargs):
        self.server.replies = [(200, IMAGES['reply'] if reply is None else reply)]
        return self.provider().generate_image(model, PROMPT, options or {}, references, **kwargs)

    def entries(self):
        return {entry['name']: entry for entry in self.provider().list_image_models()}

    def test_the_image_models_come_from_the_list_and_no_model_is_two_kinds(self):
        provider = self.provider()
        models = provider.list_image_models()
        self.assertEqual([model['name'] for model in models], IMAGERS)
        self.assertEqual(models[-1], {'name': 'gemini-nano-banana-3',
                                      'digest': gemini.fingerprint('gemini-nano-banana-3',
                                                                   BY_NAME['gemini-nano-banana-3']['version']),
                                      'capabilities': ['image', 'vision'],
                                      'image_parameters': gemini.image_settings('gemini-nano-banana-3')})
        # The chat list is as it was, and no model of the list is of two kinds.
        self.assertEqual([model['name'] for model in provider.list_models()], CHAT)
        embedders = [model['name'] for model in provider.list_embedding_models()]
        self.assertFalse(set(IMAGERS) & (set(CHAT) | set(embedders)))
        for model in MODELS['models']:
            with self.subTest(model=model['name']):
                self.assertLessEqual(gemini.is_chat(model) + gemini.is_embedder(model) + gemini.is_imager(model), 1)
        # An image model is never offered in a chat picker, and its details are its list entry's.
        for model in models:
            self.assertFalse(base.generates(model))
            self.assertEqual(provider.show_model(model['name']),
                             {key: value for key, value in model.items() if key not in ('name', 'digest')})
        self.assertFalse(self.asked())

    def test_each_model_s_settings_from_the_table(self):
        provider, entries = self.provider(), self.entries()
        sizes = {'gemini-3.1-flash-lite-image': ('1K',), 'gemini-3.1-flash-image': ('512', '1K', '2K', '4K'),
                 'gemini-3.1-flash-image-preview': ('512', '1K', '2K', '4K'),
                 'gemini-nano-banana-2.1': ('1K', '2K', '4K'), 'gemini-3-pro-image': ('1K', '2K', '4K'),
                 'gemini-3-pro-image-preview': ('1K', '2K', '4K'), 'nano-banana-pro-preview': ('1K', '2K', '4K'),
                 'gemini-nano-banana-3': ('512', '1K', '2K', '4K', '8K'), 'gemini-2.5-flash-image': None}
        self.assertEqual(set(sizes), set(IMAGERS))
        for name, resolutions in sizes.items():
            with self.subTest(model=name):
                parameters = provider.image_parameters(entries[name])
                names = ['aspect_ratio'] + (['resolution'] if resolutions else []) + ['output_format']
                names += ['background'] if name == 'gemini-nano-banana-3' else []
                self.assertEqual([option.name for option in parameters.options], names)
                self.assertEqual(parameters.get('aspect_ratio').values, gemini.RATIOS)
                self.assertEqual(len(gemini.RATIOS), 14)
                self.assertEqual(parameters.get('output_format').values, ('png', 'jpeg'))
                if resolutions:
                    self.assertEqual(parameters.get('resolution').values, resolutions)
                self.assertEqual((parameters.references, parameters.count()), (14, (1, 1)))
                # PNG is chosen where none is, as for every type that offers it.
                self.assertEqual(image_generation.with_defaults({}, parameters), {'output_format': 'png'})
        self.assertEqual(provider.image_parameters(entries['gemini-nano-banana-3']).get('background').values,
                         ('transparent', 'opaque'))
        # A model not in the table is offered the least every model takes.
        self.assertEqual(gemini.image_settings('gemini-9-image')['resolution'], {'type': 'enum', 'values': ['1K']})
        self.assertNotIn('background', gemini.image_settings('gemini-9-image'))

    def test_a_setting_a_model_does_not_take_is_refused_before_sending(self):
        provider, entries = self.provider(), self.entries()
        for model, options, name in ((self.MODEL, {'n': 2}, 'n'), (self.MODEL, {'quality': 'high'}, 'quality'),
                                     (self.MODEL, {'seed': 7}, 'seed'), (self.MODEL, {'background': 'opaque'},
                                                                         'background'),
                                     ('gemini-2.5-flash-image', {'resolution': '1K'}, 'resolution'),
                                     (self.MODEL, {'steps': 20}, 'steps')):
            with self.subTest(model=model, options=options):
                with self.assertRaisesRegex(ProviderError, rf'^This server does not accept: {name}\.$'):
                    provider.generate_image(model, PROMPT, options)
                if name in image_generation.LABELS:
                    self.assertIn('does not take the setting', image_generation.check_request(
                        PROMPT, [], options, provider.capabilities, provider.image_parameters(entries[model])))
        self.assertFalse(self.asked())
        # More references than any model takes are refused before sending too.
        parameters = provider.image_parameters(entries[self.MODEL])
        self.assertEqual(image_generation.check_request(PROMPT, [PNG] * 15, {}, provider.capabilities, parameters),
                         'This model takes at most 14 reference images.')

    def test_the_body_for_a_prompt_each_setting_and_two_references(self):
        self.generate()
        (body, headers), = self.asked()
        self.assertEqual(body, {'model': self.MODEL, 'store': False,
                                'input': [{'type': 'user_input', 'content': [{'type': 'text', 'text': PROMPT}]}],
                                'response_format': {'type': 'image'}})
        self.assertEqual(headers, {'x-goog-api-key': SECRET, 'Authorization': None})
        for options, form in (({'aspect_ratio': '21:9'}, {'aspect_ratio': '21:9'}),
                              ({'resolution': '1K'}, {'image_size': '1K'}),
                              ({'output_format': 'jpeg'}, {'mime_type': 'image/jpeg'}),
                              ({'output_format': 'png'}, {'mime_type': 'image/png'})):
            with self.subTest(options=options):
                self.generate(options=options)
                self.assertEqual(self.sent()['response_format'], dict({'type': 'image'}, **form))
        # Every setting at once, in the order the API documents them, on the model with a background.
        self.generate('gemini-nano-banana-3', {'background': 'transparent', 'output_format': 'png',
                                               'resolution': '8K', 'aspect_ratio': '1:1'})
        self.assertEqual(list(self.sent()['response_format'].items()),
                         [('type', 'image'), ('aspect_ratio', '1:1'), ('image_size', '8K'),
                          ('mime_type', 'image/png'), ('background', 'transparent')])
        # The references first, each with its type from its bytes, bare or as a data URL; then the prompt.
        self.generate(references=[PNG, 'data:image/jpeg;base64,' + JPEG])
        sent = self.sent()
        self.assertEqual(sent['input'], [{'type': 'user_input', 'content': [
            {'type': 'image', 'data': PNG, 'mime_type': 'image/png'},
            {'type': 'image', 'data': JPEG, 'mime_type': 'image/jpeg'},
            {'type': 'text', 'text': PROMPT}]}])
        # Nothing of a chat's: no stream, no config, no tools, no system instruction; nothing stored.
        self.assertEqual(set(sent), {'model', 'store', 'input', 'response_format'})
        self.assertIs(sent['store'], False)
        self.assertTrue(all(body['store'] is False for body, _headers in self.asked()))

    def test_the_kept_reply_reads_to_one_image_with_its_usage(self):
        answer = self.generate()
        # Nothing of the reply's steps is kept: the thought's signature is gone.
        self.assertNotIn('EqQBCqEBAVjV-test', json.dumps(answer))
        result = image_generation.parse_result(answer)
        self.assertEqual(result.images, (image_generation.GeneratedImage(JPEG, 'image/jpeg'),))
        self.assertEqual((result.text, result.cost), ('', None))
        self.assertEqual(result.extra, {'model': self.MODEL, 'usage': {'input_tokens': 15, 'output_tokens': 1410}})
        # As the image run reads it: the bytes, typed by what they show, and one usage entry.
        generated = image_run.read_answer(self.provider(), self.MODEL, answer)
        self.assertIsNone(generated.error)
        (data, kind), = generated.images
        self.assertEqual((data, kind), (base64.b64decode(JPEG), 'image/jpeg'))
        self.assertEqual((generated.usage['provider'], generated.usage['model'], generated.usage['inputTokens'],
                          generated.usage['outputTokens']), ('gemini', self.MODEL, 15, 1410))

    def test_the_thoughts_are_counted_as_output_and_no_usage_is_none(self):
        usage = dict(IMAGES['reply']['usage'], total_thought_tokens=200)
        answer = self.generate(reply=image_reply({'type': 'image', 'data': JPEG, 'mime_type': 'image/jpeg'},
                                                 usage=usage))
        self.assertEqual(answer['usage'], {'input_tokens': 15, 'output_tokens': 1610})
        answer = self.generate(reply=dict(image_reply({'type': 'image', 'data': JPEG, 'mime_type': 'image/jpeg'}),
                                          usage=None))
        self.assertNotIn('usage', answer)
        self.assertIsNone(image_run.read_answer(self.provider(), self.MODEL, answer).usage)

    def test_text_beside_the_image_is_the_reply_s_text(self):
        reply = image_reply({'type': 'text', 'text': 'Here is your circle.'},
                            {'type': 'image', 'data': PNG, 'mime_type': 'image/png'})
        result = image_generation.parse_result(self.generate(reply=reply))
        self.assertEqual((result.text, result.images), ('Here is your circle.',
                                                         (image_generation.GeneratedImage(PNG, 'image/png'),)))
        # An image that came with no type is typed by its bytes.
        result = image_generation.parse_result(self.generate(reply=image_reply({'type': 'image', 'data': JPEG})))
        self.assertEqual(result.images, (image_generation.GeneratedImage(JPEG, 'image/jpeg'),))

    def test_a_reply_with_no_image_fails_in_words_and_keeps_the_model_s_text(self):
        for reply, words in ((image_reply({'type': 'text', 'text': 'I cannot draw that.'}), 'I cannot draw that.'),
                             (dict(IMAGES['reply'], steps=[IMAGES['reply']['steps'][0]]), ''),
                             ({'status': 'completed'}, '')):
            with self.subTest(words=words):
                generated = image_run.read_answer(self.provider(), self.MODEL, self.generate(reply=reply))
                self.assertEqual((generated.images, generated.error, generated.result.text),
                                 ([], 'The model answered without an image.', words))

    def test_each_error_in_tureen_s_words(self):
        for name, error in IMAGES['errors'].items():
            with self.subTest(error=name):
                self.server.replies = [(error['status'], error['body'])]
                with self.assertRaises(ProviderError) as caught:
                    self.provider().generate_image(self.MODEL, PROMPT, {'resolution': '1K'})
                self.assertEqual((str(caught.exception), caught.exception.status), (error['says'], error['status']))
        # The 429 came with a `retry-after`, which no type reads: it is a rate limit like any other.
        self.assertEqual((IMAGES['errors']['rate']['status'], IMAGES['errors']['rate']['retry_after']), (429, '26'))
        self.assertEqual(IMAGES['errors']['size_for_model']['says'], 'Image size 512 is not supported for this model')
        for code in ('image_safety', 'image_prohibited_content', 'image_recitation', 'image_other', 'safety'):
            with self.subTest(code=code):
                self.server.replies = [(400, {'error': {'message': 'Blocked.', 'code': code}})]
                with self.assertRaisesRegex(ProviderError, rf'^The host blocked this request or its reply \({code}\)\.$'):
                    self.provider().generate_image(self.MODEL, PROMPT, {})
        missing = 'The host has no such model, or this key may not use it: '
        for status, body, words in (
                (ERRORS['wrong_key']['status'], ERRORS['wrong_key']['body'],
                 'The server rejected the API key, or requires one. Edit this host to check its API key.'),
                (404, ERRORS['no_longer']['body'], missing + ERRORS['no_longer']['body']['error']['message'])):
            with self.subTest(status=status):
                self.server.replies = [(status, body)]
                with self.assertRaises(ProviderError) as caught:
                    self.provider().generate_image(self.MODEL, PROMPT, {})
                self.assertEqual((str(caught.exception), caught.exception.status), (words, status))

    def test_the_wait_sent_to_the_transport(self):
        provider = self.provider()
        self.assertEqual(gemini.IMAGE_WAIT, 600)
        with patch.object(provider.transport, 'request', wraps=provider.transport.request) as request:
            self.server.replies = [(200, IMAGES['reply']), (200, IMAGES['reply'])]
            provider.generate_image(self.MODEL, PROMPT, {})
            provider.generate_image(self.MODEL, PROMPT, {}, timeout=42)
        self.assertEqual([call.args[3] for call in request.call_args_list], [600, 42])
        self.assertEqual([call.args[2] for call in request.call_args_list], ['POST', 'POST'])


# The decision model of the fixture's list, the request kept from the real API, and the same questions as Tureen holds
# them (WP-249).
DECIDER = 'gemini-decision-1'
KEPT = DECISIONS['request']
CASE = KEPT['input'][0]['text']
SAMPLE = KEPT['input'][1]['data']
ASKED = {'is_red': {'type': 'noul', 'instructions': 'Is the sample in the picture red?'},
         'colour': {'type': 'choice', 'instructions': 'Which colour is the sample?',
                    'criteria': {'red': None, 'green': None, 'blue': None, 'other': 'Any other colour.'}},
         'mismatch': {'type': 'score', 'instructions': 'How far is the sample from what was ordered?',
                      'criteria': ['The same colour.', 'A near shade.', 'A different colour altogether.']}}
MISSING = 'The host has no such model, or this key may not use it: '


class DecisionTests(Loopback):
    """Decisions by the Decisions API, not streamed and with nothing stored, against the request, the replies and the
    errors kept from the real API."""

    def decide(self, questions=ASKED, state=CASE, images=(SAMPLE,), reply=None, **kwargs):
        self.server.replies = [(200, DECISIONS['reply'] if reply is None else reply)]
        return self.provider().decide(DECIDER, state, questions, list(images) or None, **kwargs)

    def decisions(self):
        """The decision requests: (body, headers) each."""
        return [(request[2], request[3]) for request in self.server.received if request[1] == '/v1beta/decisions']

    def sent(self):
        return self.decisions()[-1][0]

    def read(self, answer, questions=ASKED):
        return decision.parse_result(answer, decision.parse_questions(questions))

    def test_the_one_decision_model_comes_from_the_list_and_no_other_list_changes(self):
        provider = self.provider()
        entry = {'name': DECIDER, 'digest': gemini.fingerprint(DECIDER, BY_NAME[DECIDER]['version']),
                 'capabilities': ['decision', 'vision'], 'context_length': 262144}
        self.assertEqual(provider.list_decision_models(), [entry])
        self.assertEqual(self.server.received[-1][1], '/v1beta/models?pageSize=1000')
        # The other lists are as they were, and no model of the list is of two kinds.
        self.assertEqual([model['name'] for model in provider.list_models()], CHAT)
        self.assertEqual([model['name'] for model in provider.list_image_models()], IMAGERS)
        self.assertEqual([model['name'] for model in provider.list_embedding_models()],
                         ['gemini-embedding-001', 'gemini-embedding-2-preview', 'gemini-embedding-2'])
        for model in MODELS['models']:
            with self.subTest(model=model['name']):
                kinds = (gemini.is_chat(model), gemini.is_embedder(model), gemini.is_imager(model),
                         gemini.is_decider(model))
                self.assertLessEqual(sum(kinds), 1)
        # Never in a chat picker; its details are its entry's; the decision run asks neither the details nor the tag.
        self.assertFalse(base.generates(entry))
        self.assertEqual(provider.show_model(DECIDER), {key: value for key, value in entry.items()
                                                        if key not in ('name', 'digest')})
        self.assertIsNone(provider.model_tag(DECIDER))
        self.assertIs(provider.decision_capabilities(entry), provider.capabilities)
        self.assertFalse(self.decisions())

    def test_what_a_decision_may_ask(self):
        caps = GeminiProvider.capabilities
        self.assertEqual((caps.decisions, caps.decision_images, caps.decision_boxes, caps.decision_question_limit,
                          caps.decision_image_formats), (True, True, False, 1000, ()))
        many = decision.parse_questions({f'q{index}': {'type': 'noul'} for index in range(1001)})
        self.assertEqual(decision.check_request(many[:1000], [SAMPLE], caps), '')
        self.assertEqual(decision.check_request(many, [], caps), 'This model takes at most 1000 questions.')
        boxed = decision.parse_questions({'where': {'type': 'box'}})
        self.assertEqual(decision.check_request(boxed, [SAMPLE], caps), 'This model cannot answer box questions.')

    def test_the_kept_request_is_the_body_sent_with_no_store(self):
        self.decide()
        (body, headers), = self.decisions()
        self.assertEqual(body, KEPT)
        self.assertNotIn('store', body)
        self.assertEqual(headers, {'x-goog-api-key': SECRET, 'Authorization': None})
        # An image with its type from its bytes, bare or as a data URL, and no text where the state is empty.
        for kind in ('gif', 'webp'):
            with self.subTest(kind=kind):
                kept = DECISIONS['images'][kind]['request']
                self.decide(kept['questions'], '', [kept['input'][0]['data']], DECISIONS['images'][kind]['reply'])
                self.assertEqual(self.sent(), kept)
        jpeg = base64.b64encode(b'\xff\xd8\xff\xe0' + b'\0' * 16).decode()
        self.decide(images=['data:image/png;base64,' + PNG, jpeg])
        self.assertEqual(self.sent()['input'], [{'type': 'text', 'text': CASE},
                                                {'type': 'image', 'data': PNG, 'mime_type': 'image/png'},
                                                {'type': 'image', 'data': jpeg, 'mime_type': 'image/jpeg'}])
        self.decide(images=())
        self.assertEqual(self.sent()['input'], [{'type': 'text', 'text': CASE}])
        self.assertTrue(all(set(body) == {'model', 'input', 'questions'} for body, _headers in self.decisions()))

    def test_each_kind_of_question_with_and_without_criteria(self):
        self.decide({
            'paid': {'type': 'noul', 'instructions': 'Was it paid?', 'criteria': {'true': 'Money moved', 'false': None}},
            'moved': {'type': 'noul', 'criteria': {'true': 'Money moved', 'false': {'not': 'moved'}}},
            'bare': {'type': 'noul'},
            'kind': {'type': 'choice', 'instructions': {'ask': 'Which kind?'},
                     'criteria': {'refund': 'Money back', 'other': {'any': 'thing'}, 'none': None}},
            'size': {'type': 'score', 'criteria': ['small', {'label': 'large'}]}}, state={'ticket': 7, 'text': 'é'})
        self.assertEqual(self.sent()['questions'], {
            # A noul's meanings go into its instructions; one without instructions asks what its name says.
            'paid': {'type': 'noul', 'instructions': 'Was it paid?\n\ntrue: Money moved'},
            'moved': {'type': 'noul', 'instructions': 'moved\n\ntrue: Money moved\nfalse: {"not": "moved"}'},
            'bare': {'type': 'noul', 'instructions': 'bare'},
            # JSON is sent as its text, and an option with no description as the empty string.
            'kind': {'type': 'choice', 'instructions': '{"ask": "Which kind?"}',
                     'criteria': {'refund': 'Money back', 'other': '{"any": "thing"}', 'none': ''}},
            'size': {'type': 'score', 'instructions': 'size', 'criteria': ['small', '{"label": "large"}']}})
        self.assertEqual(self.sent()['input'][0], {'type': 'text', 'text': '{"ticket": 7, "text": "é"}'})

    def test_the_kept_reply_reads_to_system_one_s_shape_with_the_usage(self):
        answer = self.decide()
        reply = DECISIONS['reply']
        self.assertEqual(answer['answers'], reply['answers'])
        self.assertEqual(answer['usage'], {'total_tokens': 1319, 'input_tokens_by_modality': [
            {'modality': 'text', 'tokens': 230}, {'modality': 'image', 'tokens': 1089}],
            'input_tokens': 1319, 'output_tokens': 0})
        result = self.read(answer)
        self.assertEqual([(item.name, item.type) for item in result.answers],
                         [('is_red', 'noul'), ('colour', 'choice'), ('mismatch', 'score')])
        is_red, colour, mismatch = result.answers
        self.assertEqual((is_red.value, is_red.confidence), (reply['answers']['is_red']['noul'],
                                                             reply['answers']['is_red']['confidence']))
        self.assertEqual((colour.value, colour.confidence, colour.probabilities),
                         ('red', reply['answers']['colour']['confidence'], reply['answers']['colour']['probabilities']))
        self.assertEqual((mismatch.value, mismatch.probabilities, mismatch.legend),
                         (reply['answers']['mismatch']['score'], reply['answers']['mismatch']['probabilities'],
                          {'0': 'The same colour.', '1': 'A near shade.', '2': 'A different colour altogether.'}))
        self.assertEqual((result.input_tokens, result.output_tokens, result.cost), (1319, 0, None))
        self.assertEqual(result.extra, {'usage': {'total_tokens': 1319, 'input_tokens_by_modality': [
            {'modality': 'text', 'tokens': 230}, {'modality': 'image', 'tokens': 1089}]}})
        # A noul's confidence is its answer's, yes or no: the WebP was answered no.
        webp = DECISIONS['images']['webp']
        result = self.read(self.decide(webp['request']['questions'], reply=webp['reply']), webp['request']['questions'])
        self.assertEqual([(item.value, item.confidence) for item in result.answers],
                         [(webp['reply']['answers']['red']['noul'], webp['reply']['answers']['red']['confidence'])])
        # No usage is none.
        self.assertNotIn('usage', self.decide(reply={'answers': reply['answers']}))
        self.assertEqual(self.read(self.decide(reply={'answers': reply['answers']})).input_tokens, None)

    def test_a_question_not_answered_and_an_answer_of_the_wrong_kind(self):
        answers = DECISIONS['reply']['answers']
        result = self.read(self.decide(reply={'answers': {'is_red': answers['is_red'],
                                                          'colour': dict(answers['is_red'])}}))
        self.assertEqual([item.type for item in result.answers], ['noul', 'invalid', 'missing'])
        self.assertEqual(result.answers[1].note, 'The answer is not valid for this question.')
        self.assertEqual(result.answers[1].extra, answers['is_red'])
        # A choice of no option asked, and a score past the last level.
        wrong = copy.deepcopy(answers)
        wrong['colour']['choice'] = 'purple'
        wrong['mismatch']['score'] = 3.0
        self.assertEqual([item.type for item in self.read(self.decide(reply={'answers': wrong})).answers],
                         ['noul', 'invalid', 'invalid'])
        for reply in ({}, {'answers': list(answers.values())}, {'usage': DECISIONS['reply']['usage']}):
            with self.subTest(reply=reply):
                with self.assertRaisesRegex(ProviderError, r'^The response has no answers\.$'):
                    self.decide(reply=reply)

    def test_what_the_api_cannot_take_is_refused_before_sending(self):
        for questions, words in ((dict(ASKED, where={'type': 'box', 'instructions': 'Where is the red area?'}),
                                  'box questions'),
                                 ({'later': {'type': 'later'}}, 'later questions')):
            with self.subTest(words=words):
                with self.assertRaisesRegex(ProviderError, rf'^This server does not accept: {words}\.$'):
                    self.decide(questions)
        with self.assertRaisesRegex(ProviderError, r'^This server does not accept: keep_alive\.$'):
            self.decide(keep_alive=60)
        self.assertFalse(self.decisions())

    def test_each_error_in_tureen_s_words(self):
        key = 'The server rejected the API key, or requires one. Edit this host to check its API key.'
        cases = [(error['status'], error['body'], error['says']) for error in DECISIONS['errors'].values()]
        cases += [(ERRORS['wrong_key']['status'], ERRORS['wrong_key']['body'], key),
                  (404, ERRORS['unknown_model']['body'], MISSING + ERRORS['unknown_model']['body']['error']['message']),
                  (429, IMAGES['errors']['rate']['body'], 'The server reported a usage or rate limit. Try again later.')]
        cases += [(400, {'error': {'message': 'Blocked.', 'code': code}},
                   f'The host blocked this request or its reply ({code}).') for code in ('safety', 'prohibited_content')]
        for status, body, words in cases:
            with self.subTest(words=words):
                self.server.replies = [(status, body)]
                with self.assertRaises(ProviderError) as caught:
                    self.provider().decide(DECIDER, CASE, ASKED)
                self.assertEqual((str(caught.exception), caught.exception.status), (words, status))
        self.assertEqual(DECISIONS['errors']['store']['says'], "Unknown parameter 'store'.")

    def test_the_wait_and_the_address(self):
        provider = self.provider()
        with patch.object(provider.transport, 'request', wraps=provider.transport.request) as request:
            self.server.replies = [(200, DECISIONS['reply']), (200, DECISIONS['reply'])]
            provider.decide(DECIDER, CASE, ASKED)
            provider.decide(DECIDER, CASE, ASKED, timeout=42)
        self.assertEqual([(call.args[2], call.args[3]) for call in request.call_args_list], [('POST', 120), ('POST', 42)])
        self.assertEqual([request[:2] for request in self.server.received], [('POST', '/v1beta/decisions')] * 2)


SEARCHED = {'type': 'web_search', 'max_uses': 3}  # The host's search as Tureen's tools give it (`tools.host_search`).
SUGGESTION = {'url': 'https://www.google.com/search?q=tallest+mountain+in+Norway&client=app-vertex-grounding'
                     '&safesearch=active', 'title': 'tallest mountain in Norway'}
CITED = {'url': 'https://vertexaisearch.cloud.google.com/grounding-api-redirect/test-1', 'title': 'lifeinnorway.net'}


class SearchTests(Loopback):
    """The host's search (WP-254): `google_search` first beside the functions with no limit, its steps read into the
    query, the sources the text cites, Google's search suggestions and the count; nothing of it sent back."""

    def test_the_tool_goes_first_beside_the_functions_with_no_limit(self):
        data = interaction_body(LITE, USER, tools=TOOLS + [SEARCHED])
        self.assertEqual(data['tools'][0], {'type': 'google_search'})
        self.assertEqual([tool.get('name') for tool in data['tools'][1:]], ['get_weather'])
        self.assertEqual(interaction_body(LITE, USER, tools=[SEARCHED])['tools'], [{'type': 'google_search'}])

    def test_every_chat_model_can_and_details_that_say_no_cannot(self):
        provider = GeminiProvider(URL)
        self.assertTrue(provider.model_capabilities(describe({'name': 'models/' + LITE})).web_search)
        quiet = {'supports': {'tools': True, 'structured_output': True, 'thinking': True}, 'thinking_levels': []}
        self.assertFalse(provider.model_capabilities(quiet).web_search)
        with self.assertRaisesRegex(ValueError, 'Web search by the host'):
            provider.check(WireOptions(tools=[SEARCHED]), {'name': 'Gemini'}, LITE, quiet)

    def test_one_search_read_into_its_query_the_sources_the_suggestions_and_the_count(self):
        chunks = self.chat(SEARCH['found'], tools=[SEARCHED])
        last = chunks[-1]
        self.assertEqual(''.join(chunk['message']['content'] for chunk in chunks),
                         'The tallest mountain in Norway is Galdhøpiggen, standing at 2,469 meters (8,100 feet) above '
                         'sea level. Source: Wikipedia.')
        self.assertEqual(last['message']['searches'], [{'query': 'tallest mountain in Norway', 'results': [CITED]}])
        self.assertEqual(last['message']['sources'], [CITED])
        self.assertEqual(last['message']['suggestions'], [SUGGESTION])
        self.assertEqual(last['web_search_count'], 1)
        # A search's steps are not carried: the thought after them is, before the text.
        self.assertEqual([part['type'] for part in last['message']['carried']], ['thought'])
        self.assertEqual(self.sent()['tools'], [{'type': 'google_search'}])

    def test_the_next_request_has_no_step_of_the_search(self):
        last = self.chat(SEARCH['found'], tools=[SEARCHED])[-1]
        made = {'provider': 'gemini', 'hostId': 'host', 'model': LITE, 'summarised': False}
        history = [{'role': 'user', 'content': 'Norway?'},
                   {'role': 'assistant', 'content': 'Galdhøpiggen.',
                    'carried': [dict(made, **part) for part in last['message']['carried']]},
                   {'role': 'user', 'content': 'County?'}]
        given = carried_for(history, GeminiProvider.capabilities, 'host', 'gemini', LITE)
        body = json.dumps(interaction_body(LITE, given, tools=[SEARCHED]))
        for word in ('google_search_call', 'google_search_result', 'search_suggestions', 'call_test_s'):
            self.assertNotIn(word, body)

    def test_a_failed_search_and_one_whose_result_came_whole(self):
        lines = begun() + [step_start(0, id='c1', type='google_search_call', arguments={'queries': ['a', 'b']}),
                           step_stop(0), step_start(1, call_id='c1', type='google_search_result', is_error=True),
                           step_stop(1)] + text_step(2, 'None.') + [completed(), 'data: [DONE]']
        last = self.chat(lines, tools=[SEARCHED])[-1]
        # A step that failed fails each of its queries.
        self.assertEqual(last['message']['searches'], [{'query': 'a', 'results': [], 'error': 'error'},
                                                       {'query': 'b', 'results': [], 'error': 'error'}])
        self.assertNotIn('sources', last['message'])
        self.assertNotIn('web_search_count', last)

    def test_a_search_for_each_query_and_the_reply_s_sources_on_the_first_alone(self):
        cited = [{'url': 'https://a.example/', 'title': 'a'}]
        steps = [{'queries': {'queries': ['a', 'b']}, 'failed': False}, {'queries': {'queries': ['c']}, 'failed': True},
                 {'queries': {'queries': ['d']}, 'failed': False}, {'queries': None, 'failed': False}]
        self.assertEqual(gemini.searches_of(steps, cited), [
            {'query': 'a', 'results': cited}, {'query': 'b', 'results': None},
            {'query': 'c', 'results': [], 'error': 'error'}, {'query': 'd', 'results': None},
            {'query': '', 'results': None}])
        # The first that did not fail has them; a reply that cites none says nothing of any.
        failed_first = [steps[1], steps[3]]
        self.assertEqual(gemini.searches_of(failed_first, cited), [{'query': 'c', 'results': [], 'error': 'error'},
                                                                   {'query': '', 'results': cited}])
        self.assertEqual(gemini.searches_of(steps[:1], []), [{'query': 'a', 'results': None},
                                                             {'query': 'b', 'results': None}])
        # From a stream: two queries in one step, the reply's source on the first.
        lines = begun() + [step_start(0, id='c1', type='google_search_call', arguments={'queries': ['a', 'b']}),
                           step_stop(0), step_start(1, call_id='c1', type='google_search_result'), step_stop(1)] + \
            text_step(2, 'None.') + [completed(), 'data: [DONE]']
        self.assertEqual(self.chat(lines, tools=[SEARCHED])[-1]['message']['searches'],
                         [{'query': 'a', 'results': None}, {'query': 'b', 'results': None}])

    def test_suggestions_are_the_anchors_to_google_s_search_alone(self):
        block = json.loads(SEARCH['found'][6][5:])['delta']['result'][0]['search_suggestions']
        self.assertEqual(gemini.suggestions(block), [(SUGGESTION['url'], SUGGESTION['title'])])
        other = ('<div><a class="chip" href="https://example.com/search?q=x">x</a>'
                 '<a href="https://www.google.com/search?q=two&amp;x=1">  two\n words </a>'
                 '<a class="chip" href="http://www.google.com/search?q=plain">plain</a>'
                 '<a href="https://www.google.com/search?q=empty"></a><script>var a = "<a>";</script></div>')
        self.assertEqual(gemini.suggestions(other), [('https://www.google.com/search?q=two&x=1', 'two words')])
        # A block that does not parse, or is no text, gives none and fails nothing.
        for broken in ('<a href="https://www.google.com/search?q=1"', '<<<>>>&#', '', None, 3, ['<a>']):
            with self.subTest(broken=broken):
                self.assertIsInstance(gemini.suggestions(broken), list)
        self.assertEqual(gemini.suggestions('<a href="https://www.google.com/search?q=1"'), [])
        # A block too long to read gives none, not parsed.
        long = '<a href="https://www.google.com/search?q=1">one</a>' + ' ' * gemini.SUGGESTIONS_MOST
        self.assertEqual(gemini.suggestions(long), [])
        self.assertEqual(gemini.suggestions(long[:gemini.SUGGESTIONS_MOST]),
                         [('https://www.google.com/search?q=1', 'one')])


class FixtureTests(unittest.TestCase):
    def test_the_fixtures_hold_no_key_and_no_id(self):
        for name in ('gemini_models.json', 'gemini_streams.json', 'gemini_embeddings.json', 'gemini_images.json',
                     'gemini_decisions.json', 'gemini_search.json'):
            raw = (FIXTURES / name).read_text()
            for word in ('AIza', 'request_id', 'x-goog', 'organization', 'project'):
                self.assertNotIn(word, raw, name)
        # Each call's id was made up again, and each signature cut short.
        raw = (FIXTURES / 'gemini_streams.json').read_text()
        self.assertEqual(sorted(set(re.findall(r'call_[0-9a-z_]+', raw))), ['call_test_1', 'call_test_2'])
        self.assertEqual(set(re.findall(r'signature\\":\\"([^\\]*)', raw)),
                         {'EqQBCqEBAVjV-test', 'Es8RCswRAVjV-test'})
        self.assertEqual(copy.deepcopy(MODELS)['models'][2]['name'], 'models/gemma-4-26b-a4b-it')


if __name__ == '__main__':
    unittest.main()
