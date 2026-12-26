"""The Anthropic host type (WP-244) against a loopback server that answers as the Messages API did when it was measured
(WP-242): the model list and its pages, recorded streams of text, of thinking, of calls and of a dropped block, each
stop reason and error, the history as the API takes it, thinking by model from the list's own tree, what is left out,
and what a reply carries sent back at its place; a prompt cache's markers and the count of what was written to one
(WP-251). No GTK."""
import base64
import copy
import json
import threading
import unittest
from contextlib import nullcontext
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from gi.repository import Gio
from src import chat_run
from src.providers import (PROVIDERS, REFUSAL, AnthropicProvider, Declined, ProviderError, RequestCancelled,
                           carried_for, failure_code, supports, thinking_values)
from src.providers import anthropic, base
from src.providers.anthropic import (BINDING_BETA, FALLBACK_BETA, NOT_RUN, URL, VERSION, describe, fit_schema,
                                     history, mark_history, messages_body, thinking_field)
from src.providers.registry import ProviderRegistry
from src.providers.transport import ANSWER, STATUS, too_long
from src.records import WireOptions

FIXTURES = Path(__file__).parent / 'fixtures'
# A search's stream, cut down by hand from the kept reply (WP-242: `out/anthropic-search-web_search_20250305-1.json`,
# streamed in the shapes of `out/anthropic-search-stream.json`), and the stream of two failed searches
# (`out/anthropic-search-stream.json`): ids, signatures and encrypted values made up again.
SEARCH = json.loads((FIXTURES / 'anthropic_search.json').read_text())
MODELS = json.loads((FIXTURES / 'anthropic_models.json').read_text())
STREAMS = json.loads((FIXTURES / 'anthropic_streams.json').read_text())
BY_ID = {model['id']: model for model in MODELS['data']}
FABLE, SONNET, HAIKU, OPUS46, HAIKU45 = ('claude-fable-5-2', 'claude-sonnet-5-5', 'claude-haiku-5-5', 'claude-opus-4-6',
                                         'claude-haiku-4-5-20251001')
OPUS55 = 'claude-opus-5-5'
USER = [{'role': 'user', 'content': 'hello'}]
PNG = base64.b64encode(b'\x89PNG\r\n\x1a\n' + b'\0' * 16).decode()
TOOLS = [{'type': 'function', 'function': {'name': 'get_weather', 'description': 'The weather in one city.',
                                           'parameters': {'type': 'object', 'properties': {'city': {'type': 'string'}},
                                                          'required': ['city']}}}]
BINDING = {'prefix_mismatch_behavior': 'drop_block'}
SECRET = 'sk-ant-secret'
HOLD = 'hold'  # In a stream the server sends: wait here until the test lets it go on.
MARK = {'type': 'ephemeral'}  # A prompt cache's marker, five minutes.
# What each model's entry names as the models that may answer for it, given only with the fallback's beta (measured,
# WP-242: `out/anthropic-models-with-fallback-header.json`).
FALLBACKS = {'claude-fable-5-2': ['claude-fable-5-1', 'claude-opus-4-8', 'claude-opus-5'],
             'claude-sonnet-5-5': ['claude-sonnet-5'], 'claude-opus-5-5': ['claude-opus-4-8', 'claude-opus-5'],
             'claude-fable-5-1': ['claude-opus-4-8', 'claude-opus-5'], 'claude-opus-5': ['claude-opus-4-8'],
             'claude-fable-5': ['claude-opus-4-8', 'claude-opus-5']}


def event(kind, **fields):
    return 'data: ' + json.dumps(dict(type=kind, **fields))


def start(usage=None, **message):
    return event('message_start', message=dict({'id': 'msg_test', 'type': 'message', 'role': 'assistant',
                                               'content': [], 'stop_reason': None,
                                               'usage': usage or {'input_tokens': 9, 'output_tokens': 1}}, **message))


def block(index, **content):
    return event('content_block_start', index=index, content_block=content)


def delta(index, **step):
    return event('content_block_delta', index=index, delta=step)


def stop(index):
    return event('content_block_stop', index=index)


def end(reason='end_turn', usage=None, **details):
    return [event('message_delta', delta=dict({'stop_reason': reason, 'stop_sequence': None}, **details),
                  usage=usage or {'output_tokens': 5}), event('message_stop')]


def said(text='Hi.', reason='end_turn', usage=None):
    return [start(), block(0, type='text', text=''), delta(0, type='text_delta', text=text), stop(0)] + end(
        reason, usage)


def error_body(kind, message):
    return {'type': 'error', 'error': {'type': kind, 'message': message}, 'request_id': 'req_test'}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.do_POST()

    def do_POST(self):
        server = self.server
        raw = self.rfile.read(int(self.headers.get('Content-Length', 0)))
        server.received.append((self.command, self.path, json.loads(raw) if raw else None,
                                {name: self.headers.get(name) for name in ('x-api-key', 'anthropic-version',
                                                                           'anthropic-beta', 'Authorization')}))
        path = self.path.split('?', 1)[0]
        if path == '/v1/models':
            status, payload = 200, self.page()
        elif path.startswith('/v1/models/'):
            found = BY_ID.get(path.rsplit('/', 1)[1]) or server.extra.get(path.rsplit('/', 1)[1])
            status, payload = (200, self.fallbacks(found)) if found else (404, error_body('not_found_error',
                                                                                          'model: gone'))
        elif server.replies:
            status, payload = server.replies.pop(0)
        else:
            status, payload = 200, server.lines
        self.send_response(status)
        if status in (301, 302, 307, 308):
            self.send_header('Location', '/v1/elsewhere')
        self.end_headers()
        try:
            if not isinstance(payload, list):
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
        models = MODELS['data']
        after = query.get('after_id')
        begin = next(index for index, model in enumerate(models) if model['id'] == after) + 1 if after else 0
        size = self.server.page_size
        page = [self.fallbacks(model) for model in models[begin:begin + size]]
        return self.server.paged({'data': page, 'has_more': begin + size < len(models), 'first_id': page[0]['id'],
                                  'last_id': page[-1]['id']})

    def fallbacks(self, model):
        """A model's entry as the list gives it: with the models that may answer for it where the request sent the
        fallback's beta, as measured, and where the server says it does (`listed_fallbacks`)."""
        if FALLBACK_BETA not in (self.headers.get('anthropic-beta') or '').split(',') or not self.server.listed_fallbacks:
            return model
        return dict(model, allowed_fallback_models=list(FALLBACKS.get(model['id'], [])))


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
        server.received, server.replies, server.lines, server.page_size, server.extra = [], [], said(), 100, {}
        server.hold, server.paged, server.listed_fallbacks = threading.Event(), lambda page: page, True
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def close():
            server.hold.set()
            server.shutdown()
            server.server_close()
            thread.join()
        self.addCleanup(close)
        self.url = f'http://127.0.0.1:{server.server_port}'
        moved = patch.object(AnthropicProvider, 'fixed_url', self.url)
        moved.start()
        self.addCleanup(moved.stop)
        anthropic.forget_models()
        self.addCleanup(anthropic.forget_models)

    def provider(self, key=SECRET, fallback=False):
        return AnthropicProvider(self.url, 'host', 'reference', credentials=Keys(key), refusal_fallback=fallback)

    def chat(self, lines=None, model=HAIKU, messages=USER, fallback=False, **kwargs):
        if lines is not None:
            self.server.lines = lines
        return list(self.provider(fallback=fallback).chat(model, messages, **kwargs))

    def sent(self):
        """The last request to the Messages API: (its body, its headers)."""
        found = [request for request in self.server.received if request[1] == '/v1/messages']
        return found[-1][2], found[-1][3]


class DeclarationTests(unittest.TestCase):
    def test_the_type_says_what_the_host_editor_and_the_views_read(self):
        cls, caps = AnthropicProvider, AnthropicProvider.capabilities
        self.assertEqual((cls.kind, cls.label, cls.default_name, cls.name_example, cls.url_example, cls.fixed_url),
                         ('anthropic', 'Anthropic', 'Anthropic', 'Anthropic', '', URL))
        self.assertEqual(URL, 'https://api.anthropic.com')
        self.assertEqual((cls.requires_key, cls.key_optional, cls.is_paid), (True, False, True))
        self.assertEqual(cls.key_url, 'https://platform.claude.com/settings/keys')
        offered = {name for name, value in vars(caps).items() if value is True}
        self.assertEqual(offered, {'thinking_levels', 'structured_output', 'tools', 'thinking_text',
                                   'carries_reasoning', 'refusal_fallback', 'cache_hour', 'web_search',
                                   'documents', 'citations'})
        # No Knowledge, Images or Decisions on this type, and nothing carried past a summary.
        self.assertFalse(caps.embeddings or caps.image_generation or caps.decisions or caps.carries_past_summary)
        self.assertEqual(caps.left_out, ('temperature', 'top_p', 'seed'))
        self.assertIs(PROVIDERS['anthropic'], cls)
        self.assertEqual(list(PROVIDERS).index('anthropic'), list(PROVIDERS).index('openai_official') + 1)
        self.assertEqual(cls(URL)._address('/messages'), 'https://api.anthropic.com/v1/messages')
        with self.assertRaisesRegex(ValueError, 'Anthropic requires'):
            cls.check_url('https://example.com')
        cls.check_url(URL)
        with self.assertRaisesRegex(ProviderError, 'Anthropic requires'):
            cls('https://example.com').list_models()
        self.assertEqual(cls(URL).list_embedding_models(), [])


class ModelTests(Loopback):
    def test_the_list_is_read_page_after_page_with_the_key_and_the_version(self):
        self.server.page_size = 2
        models = self.provider().list_models()
        self.assertEqual([model['name'] for model in models], [model['id'] for model in MODELS['data']])
        self.assertEqual(len(models), 13)
        paths = [request[1] for request in self.server.received]
        self.assertEqual(paths[:3], ['/v1/models?limit=100', '/v1/models?limit=100&after_id=claude-haiku-5-5',
                                     '/v1/models?limit=100&after_id=claude-opus-5-5'])
        self.assertEqual(len(paths), 7)
        # The fallback's beta on every list request: with it alone the list says which models have one.
        for _method, _path, _body, headers in self.server.received:
            self.assertEqual(headers, {'x-api-key': SECRET, 'anthropic-version': VERSION,
                                       'anthropic-beta': FALLBACK_BETA, 'Authorization': None})
        self.assertEqual(models[0], {'name': FABLE, 'digest': anthropic.fingerprint(FABLE, '2026-11-09T18:30:00Z')})
        self.assertNotIn(SECRET, repr(self.provider()))
        self.assertEqual(self.provider().probe(), 'Connected\nAvailable models: 13')
        self.assertEqual(self.provider().model_tag(HAIKU)['name'], HAIKU)

    def test_details_come_from_the_tree_alone(self):
        show = self.provider().show_model
        self.assertEqual(self.server.received, [])
        self.assertEqual(show(FABLE), {'capabilities': ['completion', 'tools', 'vision', 'thinking'],
                                       'supports': {'structured_output': True, 'web_search': True,
                                                    'documents': True, 'citations': True},
                                       'thinking_levels': [True, 'low', 'medium', 'high', 'max'],
                                       'speeds': ['fast'], 'context_length': 1000000, 'max_completion_tokens': 128000})
        self.assertEqual(self.server.received[-1][1], '/v1/models/' + FABLE)
        levels = {FABLE: [None, True, 'low', 'medium', 'high', 'max'],  # Off is not offered: it cannot be.
                  SONNET: [None, False, True, 'low', 'medium', 'high', 'max'],  # Off is its between_tools.
                  HAIKU: [None, False, True, 'low', 'medium', 'high', 'max'],
                  OPUS46: [None, False, True, 'low', 'medium', 'high', 'max'],  # Its xhigh is not Tureen's.
                  HAIKU45: [None, False, True]}  # A budget, and no effort.
        for model, values in levels.items():
            with self.subTest(model=model):
                details = show(model)
                self.assertEqual(thinking_values(details), values)
                self.assertEqual([supports(details, name) for name in ('vision', 'tools', 'thinking')], [True] * 3)
                record = self.provider().model_capabilities(details)
                self.assertTrue(record.thinking_levels and record.structured_output and record.thinking_text)
        self.assertEqual((show(HAIKU45)['context_length'], show(HAIKU45)['max_completion_tokens']), (200000, 64000))
        with self.assertRaisesRegex(ProviderError, 'no such model.*model: gone'):
            show('gone')

    def test_a_model_the_list_does_not_describe_is_read_with_care(self):
        bare = {'id': 'claude-new', 'max_tokens': 32000}
        details = describe(bare)
        self.assertEqual(details, {'capabilities': ['completion', 'tools'], 'supports': {'structured_output': False},
                                   'thinking_levels': [], 'max_completion_tokens': 32000})
        self.assertEqual(thinking_values(details), [None])
        self.assertIs(supports(details, 'vision'), False)
        record = AnthropicProvider(URL).model_capabilities(details)
        self.assertFalse(record.thinking_levels or record.structured_output or record.thinking_text)
        # While details load, or where they are not this type's, the type's own record stands.
        for given in (None, {}, {'supported_parameters': ['temperature']}, 'text'):
            self.assertIs(AnthropicProvider(URL).model_capabilities(given), AnthropicProvider.capabilities)
        # Nothing is known of how it thinks: its default alone, and nothing sent.
        self.assertEqual(thinking_field(None, bare, 1000), (None, None))
        for setting in (False, True, 'low'):
            with self.assertRaisesRegex(ProviderError, 'Invalid thinking setting'):
                thinking_field(setting, bare, 1000)


ADAPTIVE = {'type': 'adaptive', 'display': 'summarized'}


class RequestTests(unittest.TestCase):
    def body(self, model=HAIKU, messages=USER, **kwargs):
        return messages_body(model, BY_ID.get(model, {}), messages, **kwargs)

    def test_thinking_by_model_for_each_of_tureen_s_levels(self):
        refused = 'refused'
        table = {
            FABLE: {None: (ADAPTIVE, None), False: refused, True: (ADAPTIVE, None), 'low': (ADAPTIVE, 'low'),
                    'medium': (ADAPTIVE, 'medium'), 'high': (ADAPTIVE, 'high'), 'max': (ADAPTIVE, 'max')},
            OPUS55: {None: (ADAPTIVE, None), False: refused, True: (ADAPTIVE, None), 'low': (ADAPTIVE, 'low'),
                     'medium': (ADAPTIVE, 'medium'), 'high': (ADAPTIVE, 'high'), 'max': (ADAPTIVE, 'max')},
            SONNET: {None: (ADAPTIVE, None), False: ({'type': 'between_tools'}, None), True: (ADAPTIVE, None),
                     'low': (ADAPTIVE, 'low'), 'medium': (ADAPTIVE, 'medium'), 'high': (ADAPTIVE, 'high'),
                     'max': (ADAPTIVE, 'max')},
            HAIKU: {None: (ADAPTIVE, None), False: ({'type': 'disabled'}, None), True: (ADAPTIVE, None),
                    'low': (ADAPTIVE, 'low'), 'medium': (ADAPTIVE, 'medium'), 'high': (ADAPTIVE, 'high'),
                    'max': (ADAPTIVE, 'max')},
            OPUS46: {None: (ADAPTIVE, None), False: ({'type': 'disabled'}, None), True: (ADAPTIVE, None),
                     'low': (ADAPTIVE, 'low'), 'medium': (ADAPTIVE, 'medium'), 'high': (ADAPTIVE, 'high'),
                     'max': (ADAPTIVE, 'max')},
            HAIKU45: {None: ({'type': 'disabled'}, None), False: ({'type': 'disabled'}, None),
                      True: ({'type': 'enabled', 'budget_tokens': 32000}, None), 'low': refused, 'medium': refused,
                      'high': refused, 'max': refused}}
        for model, settings in table.items():
            for setting, expected in settings.items():
                with self.subTest(model=model, setting=setting):
                    if expected == refused:
                        with self.assertRaisesRegex(ProviderError, 'Invalid thinking setting'):
                            self.body(model, thinking=setting)
                        continue
                    data, betas = self.body(model, thinking=setting)
                    thinking, effort = expected
                    on = thinking['type'] in ('adaptive', 'enabled')
                    # Thinking that is on asks the host to drop a block bound to a changed history, by its beta.
                    self.assertEqual(data['thinking'], dict(thinking, block_binding=BINDING) if on else thinking)
                    self.assertEqual(betas, [BINDING_BETA] if on else [])
                    self.assertEqual(data.get('output_config'), {'effort': effort} if effort else None)
        # A budget needs room under the cap: under 2,048 it is sent off.
        self.assertEqual(self.body(HAIKU45, thinking=True, options={'num_predict': 4096})[0]['thinking'],
                         {'type': 'enabled', 'budget_tokens': 2048, 'block_binding': BINDING})
        for cap in (2047, 1000):
            with self.subTest(cap=cap):
                self.assertEqual(self.body(HAIKU45, thinking=True, options={'num_predict': cap}),
                                 (dict(self.body(HAIKU45, options={'num_predict': cap})[0]), []))
        for setting in ('xhigh', 1, 0, 'none'):
            with self.subTest(setting=setting), self.assertRaisesRegex(ProviderError, 'Invalid thinking setting'):
                self.body(thinking=setting)

    def test_the_cap_is_always_sent(self):
        for options, model, cap in (({'num_predict': 300}, HAIKU, 300), ({'num_predict': 0}, HAIKU, 128000),
                                    ({'num_predict': -1}, HAIKU, 128000), (None, HAIKU, 128000),
                                    (None, HAIKU45, 64000), ({'num_predict': 0}, 'claude-new', 8192),
                                    ({'num_predict': 512.0}, HAIKU, 512)):
            with self.subTest(options=options, model=model):
                self.assertEqual(self.body(model, options=options)[0]['max_tokens'], cap)
        data = self.body()[0]
        self.assertEqual(list(data), ['model', 'max_tokens', 'stream', 'messages', 'thinking'])
        self.assertIs(data['stream'], True)

    def test_sampling_is_left_out_and_stop_words_are_sent(self):
        caps = AnthropicProvider.capabilities
        wire = WireOptions(options={'temperature': 0.5, 'top_p': 0.9, 'top_k': 5, 'min_p': 0.1, 'seed': 1,
                                    'stop': ['x'], 'num_predict': 64, 'num_ctx': 4096}, logprobs=True, keep_alive=60)
        self.assertEqual(caps.unsupported(wire), ['Top K', 'Min P', 'Context size (tokens)', 'Model Retention',
                                                  'Return token probabilities (logprobs)', 'Temperature', 'Top P',
                                                  'Seed'])
        with self.assertRaisesRegex(ValueError, r'^Claude does not support: Temperature\.$'):
            AnthropicProvider(URL).check(WireOptions(options={'temperature': 0.5}), {'name': 'Claude'}, 'm', None)
        for options in ({'temperature': 0.5}, {'top_p': 0.5}, {'top_k': 5}, {'seed': 1}, {'min_p': 0.1}):
            with self.subTest(options=options), self.assertRaisesRegex(ProviderError, 'does not accept'):
                self.body(options=options)
        with self.assertRaisesRegex(ProviderError, r'does not accept: keep_alive, logprobs\.$'):
            self.body(keep_alive=60, logprobs=True)
        self.assertEqual(self.body(options={'stop': ['x', 'y']})[0]['stop_sequences'], ['x', 'y'])
        self.assertEqual(self.body(options={'stop': 'x'})[0]['stop_sequences'], ['x'])
        self.assertNotIn('stop_sequences', self.body(options={'stop': []})[0])

    def test_a_schema_is_made_fit_and_json_without_one_is_refused(self):
        schema = {'type': 'object', 'properties': {
            'count': {'type': 'integer', 'minimum': 0, 'maximum': 9, 'description': 'How many.'},
            'minimum': {'type': 'string', 'minLength': 1, 'pattern': '^a'},  # a property, never a keyword
            'tags': {'type': 'array', 'items': {'type': 'object', 'properties': {'a': {'enum': ['x']}}},
                     'maxItems': 3, 'minItems': 1},
            'either': {'anyOf': [{'type': 'object'}, {'type': 'null'}]},
            'open': {'type': ['object', 'null'], 'additionalProperties': True}},
            'required': ['count'], '$defs': {'thing': {'type': 'object', 'properties': {}}}}
        fitted = fit_schema(schema)
        self.assertEqual(fitted, {'type': 'object', 'additionalProperties': False, 'required': ['count'], 'properties': {
            'count': {'type': 'integer', 'description': 'How many.'},
            'minimum': {'type': 'string', 'minLength': 1, 'pattern': '^a'},
            'tags': {'type': 'array', 'minItems': 1, 'items': {'type': 'object', 'additionalProperties': False,
                                                               'properties': {'a': {'enum': ['x']}}}},
            'either': {'anyOf': [{'type': 'object', 'additionalProperties': False}, {'type': 'null'}]},
            'open': {'type': ['object', 'null'], 'additionalProperties': True}},
            '$defs': {'thing': {'type': 'object', 'properties': {}, 'additionalProperties': False}}})
        self.assertIn('minimum', schema['properties']['count'])  # the person's own is left as it was
        data = self.body(format=schema)[0]
        self.assertEqual(data['output_config'], {'format': {'type': 'json_schema', 'schema': fitted}})
        self.assertEqual(self.body(format={'type': 'array', 'items': {'type': 'string'}})[0]['output_config'],
                         {'format': {'type': 'json_schema', 'schema': {'type': 'array', 'items': {'type': 'string'}}}})
        self.assertEqual(self.body(thinking='low', format=schema)[0]['output_config'],
                         {'effort': 'low', 'format': {'type': 'json_schema', 'schema': fitted}})
        words = 'takes structured output only with a JSON schema: it has no JSON mode'
        with self.assertRaisesRegex(ProviderError, '^Anthropic ' + words):
            self.body(format='json')
        with self.assertRaisesRegex(ValueError, r'^Claude \(m\) ' + words):
            AnthropicProvider(URL).check(WireOptions(format='json'), {'name': 'Claude'}, 'm', None)
        AnthropicProvider(URL).check(WireOptions(format=schema), {'name': 'Claude'}, 'm', None)
        with self.assertRaisesRegex(ProviderError, 'Invalid output format'):
            self.body(format='yaml')

    def test_tools_are_sent_whole_with_the_choice_left_to_the_model(self):
        data = self.body(tools=TOOLS + [{'type': 'function', 'function': {'name': 'bare'}}])[0]
        # No system prompt: the last tool has the cache marker (`CacheTests`).
        self.assertEqual(data['tools'], [
            {'name': 'get_weather', 'description': 'The weather in one city.',
             'input_schema': TOOLS[0]['function']['parameters']},
            {'name': 'bare', 'input_schema': {'type': 'object', 'properties': {}}, 'cache_control': MARK}])
        self.assertNotIn('tool_choice', data)
        self.assertNotIn('strict', json.dumps(data))
        with self.assertRaisesRegex(ProviderError, 'does not accept: code_execution'):
            self.body(tools=[{'type': 'code_execution'}])

    def test_a_history_of_every_shape(self):
        given = [
            {'role': 'system', 'content': 'Be brief.'},
            {'role': 'assistant', 'content': 'I begin.'},  # a history that begins with a reply
            {'role': 'user', 'content': 'Weather?', 'images': [PNG]},
            {'role': 'user', 'content': 'In two cities.'},  # two in a row stay two
            {'role': 'assistant', 'content': '', 'thinking': 'shown, never sent', 'tool_calls': [
                {'id': 'toolu_a', 'function': {'name': 'get_weather', 'arguments': {'city': 'Oslo'}}},
                {'function': {'name': 'get_weather', 'arguments': '{"city": "Lima"}'}},
                {'id': 'toolu_c', 'function': {'name': 'get_weather', 'arguments': 'not json'}}]},
            {'role': 'tool', 'content': '4 degrees', 'tool_call_id': 'toolu_a', 'images': [PNG]},
            {'role': 'tool', 'content': '12 degrees', 'tool_name': 'get_weather'},  # matched to the id-less call
            {'role': 'user', 'content': 'A note after the results.'},
            {'role': 'assistant', 'content': ''},  # nothing said
            {'role': 'user', 'content': 'Thanks', 'images': [PNG]}]
        system, sent = history(given)
        self.assertEqual(system, 'Be brief.')
        image_block = {'type': 'image', 'source': {'type': 'base64', 'media_type': 'image/png', 'data': PNG}}
        self.assertEqual(sent, [
            {'role': 'assistant', 'content': [{'type': 'text', 'text': 'I begin.'}]},
            {'role': 'user', 'content': [{'type': 'text', 'text': 'Weather?'}, image_block]},
            {'role': 'user', 'content': 'In two cities.'},
            {'role': 'assistant', 'content': [
                {'type': 'tool_use', 'id': 'toolu_a', 'name': 'get_weather', 'input': {'city': 'Oslo'}},
                {'type': 'tool_use', 'id': 'call00001', 'name': 'get_weather', 'input': {'city': 'Lima'}},
                {'type': 'tool_use', 'id': 'toolu_c', 'name': 'get_weather', 'input': {}}]},
            # Results gathered right after the reply, in its calls' order; the one with none answered as not run.
            {'role': 'user', 'content': [
                {'type': 'tool_result', 'tool_use_id': 'toolu_a',
                 'content': [{'type': 'text', 'text': '4 degrees'}, image_block]},
                {'type': 'tool_result', 'tool_use_id': 'call00001', 'content': '12 degrees'},
                {'type': 'tool_result', 'tool_use_id': 'toolu_c', 'content': NOT_RUN, 'is_error': True}]},
            {'role': 'user', 'content': 'A note after the results.'},
            {'role': 'assistant', 'content': ''},
            {'role': 'user', 'content': [{'type': 'text', 'text': 'Thanks'}, image_block]}])
        # The images of a request go on its last user message.
        _system, sent = history(USER, images=[PNG])
        self.assertEqual(sent, [{'role': 'user', 'content': [{'type': 'text', 'text': 'hello'}, image_block]}])
        data = messages_body(HAIKU, BY_ID[HAIKU], given)[0]
        # The system prompt as one block, and the last block of the last message, each with a cache marker.
        marked = history(given)[1]
        marked[-1]['content'][-1]['cache_control'] = MARK
        self.assertEqual((data['system'], data['messages']),
                         ([{'type': 'text', 'text': system, 'cache_control': MARK}], marked))
        self.assertNotIn('system', messages_body(HAIKU, BY_ID[HAIKU], USER)[0])


CALLED = {'role': 'assistant', 'content': 'Checking.', 'tool_calls': [
    {'id': 'toolu_1', 'function': {'name': 'get_weather', 'arguments': {'city': 'Oslo'}}},
    {'id': 'toolu_2', 'function': {'name': 'get_weather', 'arguments': {'city': 'Lima'}}}]}


def thought(text, signature='sig'):
    return {'type': 'thinking', 'thinking': text, 'signature': signature}


def carried_history():
    """A reply that carried a block before its text, one before each call and a redacted one, as `carried_for` gives
    it to the provider."""
    parts = [{'value': json.dumps(thought('First.')), 'type': 'thinking'},
             {'value': json.dumps(thought('Oslo.')), 'type': 'thinking', 'call': 0},
             {'value': json.dumps({'type': 'redacted_thinking', 'data': 'opaque'}), 'type': 'redacted_thinking',
              'call': 1},
             {'value': 'not json', 'type': 'thinking'},
             {'value': json.dumps({'type': 'text', 'text': 'never a block of ours'})}]
    return [{'role': 'user', 'content': 'Weather in Oslo and Lima?'}, dict(CALLED, carried=parts),
            {'role': 'tool', 'content': '4', 'tool_call_id': 'toolu_1'},
            {'role': 'tool', 'content': '20', 'tool_call_id': 'toolu_2'}]


PLACED = [thought('First.'), {'type': 'text', 'text': 'Checking.'}, thought('Oslo.'),
          {'type': 'tool_use', 'id': 'toolu_1', 'name': 'get_weather', 'input': {'city': 'Oslo'}},
          {'type': 'redacted_thinking', 'data': 'opaque'},
          {'type': 'tool_use', 'id': 'toolu_2', 'name': 'get_weather', 'input': {'city': 'Lima'}}]
PLAIN = [block for block in PLACED if block['type'] not in ('thinking', 'redacted_thinking')]


class CarriedTests(Loopback):
    def test_what_a_reply_carried_goes_back_at_its_place_only_with_thinking_on(self):
        given = carried_history()
        for setting in (None, True, 'high'):
            with self.subTest(setting=setting):
                data, betas = messages_body(HAIKU, BY_ID[HAIKU], given, thinking=setting)
                self.assertEqual(data['messages'][1], {'role': 'assistant', 'content': PLACED})
                self.assertEqual((data['thinking']['block_binding'], betas), (BINDING, [BINDING_BETA]))
        # Thinking off: no part at all, and no binding, which the API refuses beside it.
        for model in (HAIKU, SONNET):
            with self.subTest(model=model):
                data, betas = messages_body(model, BY_ID[model], given, thinking=False)
                self.assertEqual((data['messages'][1]['content'], betas), (PLAIN, []))
                self.assertNotIn('block_binding', data['thinking'])
        # A budget too small for the cap sends thinking off, and so no part.
        data, betas = messages_body(HAIKU45, BY_ID[HAIKU45], given, thinking=True, options={'num_predict': 1000})
        self.assertEqual((data['messages'][1]['content'], data['thinking'], betas), (PLAIN, {'type': 'disabled'}, []))
        data, betas = messages_body(HAIKU, BY_ID[HAIKU], given, carry=False)
        self.assertEqual(data['messages'][1]['content'], PLAIN)

    def test_the_type_is_given_only_what_its_host_and_model_made_and_nothing_from_before_a_summary(self):
        made = {'provider': 'anthropic', 'hostId': 'host', 'model': HAIKU, 'summarised': False}
        message = dict(CALLED, carried=[dict(made, value='A', type='thinking'),
                                        dict(made, value='B', type='thinking', summarised=True),
                                        dict(made, value='C', type='thinking', model=SONNET, call=0)])
        given = carried_for([message], AnthropicProvider.capabilities, 'host', 'anthropic', HAIKU)
        self.assertEqual(given[0]['carried'], [{'value': 'A', 'type': 'thinking'}])

    def test_a_stream_s_blocks_come_back_whole_with_their_places(self):
        thinking = self.chat(STREAMS['thinking'], thinking='high')
        last = thinking[-1]
        part, = last['message']['carried']
        self.assertEqual(part['type'], 'thinking')
        self.assertNotIn('call', part)
        made = json.loads(part['value'])
        self.assertEqual(set(made), {'type', 'thinking', 'signature'})
        self.assertEqual(made['thinking'], ''.join(chunk['message']['thinking'] for chunk in thinking))
        self.assertTrue(made['thinking'].startswith("I'm working out the sheep count"))
        self.assertEqual(made['signature'], 'CAQSqgcKEAgUGAI4AUIIdGhpbmtpbmcSDKuoasku')
        # A block before a call goes with that call; a redacted one the same; one at the end before the text.
        lines = [start(), block_start(0, 'thinking'), delta(0, type='thinking_delta', thinking='Oslo first.'),
                 delta(0, type='signature_delta', signature='s1'), stop(0),
                 block(1, type='tool_use', id='toolu_1', name='get_weather', input={}),
                 delta(1, type='input_json_delta', partial_json='{"city": "Oslo"}'), stop(1),
                 block(2, type='redacted_thinking', data='opaque'), stop(2),
                 block(3, type='tool_use', id='toolu_2', name='get_weather', input={}),
                 delta(3, type='input_json_delta', partial_json='{"city": "Lima"}'), stop(3)] + end('tool_use')
        last = self.chat(lines, tools=TOOLS)[-1]
        self.assertEqual([call['id'] for call in last['message']['tool_calls']], ['toolu_1', 'toolu_2'])
        self.assertEqual([(json.loads(part['value']), part['type'], part.get('call'))
                          for part in last['message']['carried']],
                         [(thought('Oslo first.', 's1'), 'thinking', 0),
                          ({'type': 'redacted_thinking', 'data': 'opaque'}, 'redacted_thinking', 1)])
        # The request asked for the binding by its beta, beside the version and the key.
        body, headers = self.sent()
        self.assertEqual(headers, {'x-api-key': SECRET, 'anthropic-version': VERSION, 'anthropic-beta': BINDING_BETA,
                                   'Authorization': None})
        self.assertEqual(body['thinking'], dict(ADAPTIVE, block_binding=BINDING))
        self.assertEqual(body['messages'], [{'role': 'user', 'content': [{'type': 'text', 'text': 'hello',
                                                                          'cache_control': MARK}]}])

    def test_a_dropped_block_is_counted(self):
        last = self.chat(STREAMS['drop'], messages=carried_history())[-1]
        self.assertEqual(last['reasoning_dropped_count'], 1)
        self.assertEqual(''.join(chunk['message']['content'] for chunk in self.chat(STREAMS['drop'])),
                         'Oslo is 4°C with snow.')
        self.assertNotIn('reasoning_dropped_count', self.chat(STREAMS['text'])[-1])

    def test_a_request_refused_for_what_it_carried_is_sent_once_more_without_any(self):
        refused = (400, error_body('invalid_request_error', 'messages.1.content.0: Invalid `signature` in `thinking` '
                                                            'block.'))
        self.server.replies = [refused]
        chunks = self.chat(said('Again.'), messages=carried_history())
        first, second = [request for request in self.server.received if request[1] == '/v1/messages']
        self.assertEqual(first[2]['messages'][1]['content'], PLACED)
        self.assertEqual(first[3]['anthropic-beta'], BINDING_BETA)
        self.assertEqual(second[2]['messages'][1]['content'], PLAIN)
        self.assertNotIn('block_binding', second[2]['thinking'])
        self.assertIsNone(second[3]['anthropic-beta'])
        self.assertEqual((chunks[-1]['reasoning_resent_count'], chunks[0]['message']['content']), (1, 'Again.'))
        anthropic.forget_models()  # What was refused is not carried again (`RefusedTests`); here each request carries it.
        # A second refusal is the request's failure, in the API's words; never a third request.
        self.server.received.clear()
        self.server.replies = [refused, (400, error_body('invalid_request_error', 'messages: still refused'))]
        with self.assertRaisesRegex(ProviderError, '^messages: still refused$') as caught:
            self.chat(messages=carried_history())
        self.assertEqual((caught.exception.status, caught.exception.kind), (400, STATUS))
        self.assertEqual(len([request for request in self.server.received if request[1] == '/v1/messages']), 2)
        # Never for a request that held no part, nor one refused as too long, nor for another status.
        too = (400, error_body('invalid_request_error', 'prompt is too long: 2200057 tokens > 1000000 maximum'))
        for replies, messages, says in (([refused], USER, 'Invalid `signature`'),
                                        ([refused], carried_history()[:1], 'Invalid `signature`'),
                                        ([too], carried_history(), 'prompt is too long'),
                                        ([(529, error_body('overloaded_error', 'Overloaded'))], carried_history(),
                                         'busy')):
            with self.subTest(says=says):
                anthropic.forget_models()
                self.server.received.clear()
                self.server.replies = list(replies)
                with self.assertRaisesRegex(ProviderError, says):
                    self.chat(said('Never.'), messages=messages)
                self.assertEqual(len([request for request in self.server.received if request[1] == '/v1/messages']),
                                 1)
        # Thinking off sends no part, so nothing is sent again.
        self.server.received.clear()
        self.server.replies = [refused]
        with self.assertRaisesRegex(ProviderError, 'Invalid `signature`'):
            self.chat(messages=carried_history(), thinking=False)


def block_start(index, kind):
    return block(index, type=kind, thinking='', signature='') if kind == 'thinking' else block(index, type=kind)


class StreamTests(Loopback):
    def test_recorded_text_with_the_usage(self):
        chunks = self.chat(STREAMS['text'])
        self.assertEqual([chunk['message']['content'] for chunk in chunks[:-1]], ['Red\nY', 'ellow\nBlue'])
        self.assertEqual({key: value for key, value in chunks[-1].items() if key != 'message'},
                         {'done': True, 'done_reason': 'stop', 'prompt_eval_count': 20, 'prompt_eval_cached_count': 0,
                          'prompt_eval_cache_write_count': 0, 'eval_count': 13, 'eval_reasoning_count': 0})
        self.assertEqual(chunks[-1]['message'], {'content': '', 'thinking': ''})
        # The model's entry was asked for once, and is kept for the next requests.
        self.chat(STREAMS['text'])
        self.assertEqual([request[1] for request in self.server.received],
                         ['/v1/models/' + HAIKU, '/v1/messages', '/v1/messages'])

    def test_recorded_thinking_then_text(self):
        chunks = self.chat(STREAMS['thinking'], thinking='high')
        thinking = ''.join(chunk['message']['thinking'] for chunk in chunks)
        content = ''.join(chunk['message']['content'] for chunk in chunks)
        self.assertTrue(thinking.endswith('24 in one line.\n\n'), thinking)
        self.assertTrue(content.startswith('**24 sheep.**'), content)
        self.assertEqual((chunks[-1]['eval_count'], chunks[-1]['eval_reasoning_count']), (195, 141))
        self.assertEqual(self.sent()[0]['output_config'], {'effort': 'high'})

    def test_recorded_calls_and_one_call_and_malformed_arguments(self):
        last = self.chat(STREAMS['tool'], tools=TOOLS)[-1]
        self.assertEqual((last['done'], last['done_reason']), (True, 'tool_calls'))
        calls = last['message']['tool_calls']
        self.assertEqual([call['function'] for call in calls], [{'name': 'get_weather', 'arguments': {'city': 'Oslo'}},
                                                                {'name': 'get_weather', 'arguments': {'city': 'Lima'}}])
        self.assertTrue(all(call['id'].startswith('toolu_test_') for call in calls))
        self.assertNotEqual(calls[0]['id'], calls[1]['id'])
        # No system prompt: the last tool has the cache marker.
        self.assertEqual(self.sent()[0]['tools'], [{'name': 'get_weather', 'description': 'The weather in one city.',
                                                   'input_schema': TOOLS[0]['function']['parameters'],
                                                   'cache_control': MARK}])
        one = [start(), block(0, type='tool_use', id='toolu_1', name='get_weather', input={}),
               delta(0, type='input_json_delta', partial_json='{"city": '),
               delta(0, type='input_json_delta', partial_json='"Oslo"}'), stop(0)] + end('tool_use')
        self.assertEqual(self.chat(one)[-1]['message']['tool_calls'],
                         [{'function': {'name': 'get_weather', 'arguments': {'city': 'Oslo'}}, 'id': 'toolu_1'}])
        # Arguments that do not parse are handed on as text, for the loop's malformed-call path; none is an object.
        broken = [start(), block(0, type='tool_use', id='toolu_1', name='get_weather', input={}),
                  delta(0, type='input_json_delta', partial_json='{"city": "Os'), stop(0),
                  block(1, type='tool_use', id='toolu_2', name='now', input={}), stop(1)] + end('tool_use')
        self.assertEqual(self.chat(broken)[-1]['message']['tool_calls'], [
            {'function': {'name': 'get_weather', 'arguments': '{"city": "Os'}, 'id': 'toolu_1'},
            {'function': {'name': 'now', 'arguments': {}}, 'id': 'toolu_2'}])

    def test_each_stop_reason(self):
        for reason, done in (('end_turn', 'stop'), ('stop_sequence', 'stop'), ('tool_use', 'tool_calls'),
                             ('max_tokens', 'length'), ('model_context_window_exceeded', 'length'),
                             ('pause_turn', 'stop'), ('something_new', 'something_new')):
            with self.subTest(reason=reason):
                self.assertEqual(self.chat(said(reason=reason))[-1]['done_reason'], done)
        lines = said('I will not')[:-2] + end('refusal', stop_details={'type': 'refusal', 'category': 'cyber'})
        with self.assertRaisesRegex(ProviderError, r'^The model declined to answer \(category: cyber\)\.$') as caught:
            self.chat(lines)
        self.assertEqual(caught.exception.kind, ANSWER)
        with self.assertRaisesRegex(ProviderError, r'^The model declined to answer\.$'):
            self.chat(said('No')[:-2] + end('refusal', stop_details=None))

    def test_pings_and_what_is_not_known_are_skipped_and_an_early_end_is_left_to_the_caller(self):
        lines = [': comment', 'event: ping', event('ping'), start(), event('something_new', x=1),
                 block(0, type='server_tool_use', id='s1', name='x', input={}), stop(0),
                 block(1, type='text', text=''), delta(1, type='citations_delta', citation={}),
                 delta(1, type='text_delta', text='Hi'), stop(1)] + end()
        chunks = self.chat(lines)
        self.assertEqual([chunk['message']['content'] for chunk in chunks], ['Hi', ''])
        self.assertTrue(chunks[-1]['done'])
        chunks = self.chat(said()[:-2])
        self.assertEqual([chunk['message']['content'] for chunk in chunks], ['Hi.'])
        self.assertNotIn('done', chunks[-1])
        cut = [start(), block(0, type='tool_use', id='toolu_1', name='now', input={})]
        self.assertEqual(self.chat(cut)[-1], {'message': {'content': '', 'thinking': '', 'tool_calls': [
            {'function': {'name': 'now', 'arguments': {}}, 'id': 'toolu_1'}]}})

    def test_the_prompt_is_what_was_sent_with_what_was_cached(self):
        usage = {'input_tokens': 67, 'cache_creation_input_tokens': 100, 'cache_read_input_tokens': 6192,
                 'output_tokens': 12, 'output_tokens_details': {'thinking_tokens': 4}}
        last = self.chat([start(usage={'input_tokens': 67, 'output_tokens': 1})] + said()[1:-2] + end(usage=usage))[-1]
        self.assertEqual({key: last[key] for key in ('prompt_eval_count', 'prompt_eval_cached_count', 'eval_count',
                                                     'eval_reasoning_count', 'prompt_eval_cache_write_count')},
                         {'prompt_eval_count': 6359, 'prompt_eval_cached_count': 6192, 'eval_count': 12,
                          'eval_reasoning_count': 4, 'prompt_eval_cache_write_count': 100})
        # As a reply's usage: the cached and the written counts within the prompt's.
        usage = chat_run.usage_of('anthropic', HAIKU, last)
        self.assertEqual((usage['inputTokens'], usage['cachedInputTokens'], usage['cacheWriteInputTokens'],
                          usage['outputTokens']), (6359, 6192, 100, 12))

    def test_a_reply_cut_as_it_reasoned_with_an_empty_summary_is_seen(self):
        # The summary of a block may be empty: the count of its tokens says the model reasoned.
        lines = [start(), block_start(0, 'thinking'), delta(0, type='signature_delta', signature='s'), stop(0)] + end(
            'max_tokens', usage={'output_tokens': 40, 'output_tokens_details': {'thinking_tokens': 40}})
        chunks = self.chat(lines, options={'num_predict': 40})
        last = chunks[-1]
        self.assertEqual((last['done_reason'], last['eval_reasoning_count']), ('length', 40))
        reply = SimpleNamespace(text='', thought=''.join(chunk['message']['thinking'] for chunk in chunks), calls=[])
        self.assertEqual(reply.thought, '')
        self.assertIs(chat_run.cut_reasoning(reply, last), False)
        self.assertEqual(chat_run.said_nothing(reply, last, False, 'Anthropic'), (True, False, None))
        self.assertEqual(json.loads(last['message']['carried'][0]['value']), thought('', 's'))

    def test_two_blocks_of_a_summary_are_paragraphs(self):
        lines = [start(), block_start(0, 'thinking'), delta(0, type='thinking_delta', thinking='One.'), stop(0),
                 block_start(1, 'thinking'), delta(1, type='thinking_delta', thinking='Two.'), stop(1)] + said()[1:]
        self.assertEqual(''.join(chunk['message']['thinking'] for chunk in self.chat(lines)), 'One.\n\nTwo.')


class ErrorTests(Loopback):
    def test_each_error_in_tureen_s_words(self):
        key = 'The server rejected the API key, or requires one. Edit this host to check its API key.'
        busy = 'The host is busy or could not answer. Try again later.'
        for status, kind, message, words, long in (
                (401, 'authentication_error', 'invalid x-api-key', key, False),
                (403, 'permission_error', 'This organization may not use this model.',
                 'This organization may not use this model.', False),
                (404, 'not_found_error', 'model: claude-not-a-model',
                 'The host has no such model, or this key may not use it: model: claude-not-a-model', False),
                (413, 'request_too_large', 'Request exceeds the maximum size', 'Request exceeds the maximum size',
                 True),
                (400, 'invalid_request_error', 'prompt is too long: 2200057 tokens > 1000000 maximum',
                 'prompt is too long: 2200057 tokens > 1000000 maximum', True),
                (429, 'rate_limit_error', 'Number of requests has exceeded your rate limit.',
                 'The server reported a usage or rate limit. Try again later.', False),
                (529, 'overloaded_error', 'Overloaded', busy, False),
                (500, 'api_error', 'Internal server error', busy, False),
                (400, 'invalid_request_error', 'max_tokens: Field required', 'max_tokens: Field required', False)):
            with self.subTest(kind=kind, message=message):
                self.server.replies = [(status, error_body(kind, message))]
                with self.assertRaises(ProviderError) as caught:
                    self.chat()
                self.assertEqual((str(caught.exception), caught.exception.status), (words, status))
                self.assertIs(too_long(caught.exception, 'anthropic'), long)
        # An error inside a stream is the request's failure, in the words of an HTTP error of its type.
        for kind, words in (('overloaded_error', busy), ('invalid_request_error', 'Bad thing.')):
            with self.subTest(stream=kind):
                lines = said()[:3] + ['event: error', event('error', error={'type': kind, 'message': 'Bad thing.'})]
                with self.assertRaises(ProviderError) as caught:
                    self.chat(lines)
                self.assertEqual((str(caught.exception), caught.exception.kind), (words, ANSWER))
        with self.assertRaisesRegex(ProviderError, 'Invalid JSON'):
            self.chat(['data: [1, 2]'])

    def test_the_key_never_shows_and_none_is_explained(self):
        # The API's own words are given on, so a key they echo must be taken out: in an HTTP error and in a stream's.
        echoed = 'x-api-key ' + SECRET + ' is not valid here'
        for name, replies, lines in (
                ('http', [(400, error_body('invalid_request_error', echoed))], None),
                ('stream', [], said()[:3] + ['event: error', event('error', error={'type': 'invalid_request_error',
                                                                                   'message': echoed})])):
            with self.subTest(name):
                self.server.replies = replies
                with self.assertRaises(ProviderError) as caught:
                    self.chat(lines)
                self.assertEqual(str(caught.exception), 'x-api-key [redacted] is not valid here')
                self.assertNotIn(SECRET, str(caught.exception) + repr(caught.exception.args))
        keyless = AnthropicProvider(self.url)
        self.server.replies = [(401, error_body('authentication_error', 'x-api-key header is required'))]
        with self.assertRaisesRegex(ProviderError, 'rejected the API key'):
            list(keyless.chat(HAIKU, USER))
        self.assertIsNone(self.server.received[-1][3]['x-api-key'])
        self.assertEqual(self.server.received[-1][3]['anthropic-version'], VERSION)


class ForeignHistoryTests(unittest.TestCase):
    """A history made on another host, as the API was measured to take it (WP-242, `a8.py`)."""

    def test_call_ids_are_made_fit_and_unique_in_their_reply(self):
        for ids, sent in (
                (['call_abc123', '0b7d4c1e-8f2a-4c5e-9d3b-1a2b3c4d5e6f', 'x', 'a' * 200],
                 ['call_abc123', '0b7d4c1e-8f2a-4c5e-9d3b-1a2b3c4d5e6f', 'x', 'a' * 200]),  # each fits: as it is
                (['functions.get_weather:0', 'a b', 'a/b+c=', 'café'],
                 ['functions_get_weather_0', 'a_b', 'a_b_c_', 'caf_']),
                (['dup', 'dup', 'dup'], ['dup', 'dup_2', 'dup_3']),  # unique within the reply
                (['a b', 'a_b'], ['a_b_2', 'a_b']),  # one that fits keeps its id; the one made to fit moves
                (['', None, ''], ['call_2', 'call_3', 'call_4'])):
            with self.subTest(ids=ids):
                self.assertEqual(anthropic.fit_ids(ids), sent)
                self.assertTrue(all(anthropic.ID_UNFIT.search(made) is None for made in sent))
                self.assertEqual(len(set(sent)), len(sent))

    def test_a_reply_s_calls_and_their_results_share_the_ids_sent(self):
        def turn(*ids):
            return [{'role': 'assistant', 'content': '', 'tool_calls': [
                        {'id': given, 'function': {'name': 'get_weather', 'arguments': {'city': given}}}
                        for given in ids]}] + [{'role': 'tool', 'content': 'r-' + given, 'tool_call_id': given}
                                               for given in ids]
        given = USER + turn('functions.get_weather:0', 'functions.get_weather:1') + turn('call_1') + turn('call_1') + [
            {'role': 'user', 'content': 'Thanks'}]
        _system, sent = history(given)
        uses = [[(part['id'], part['input']['city']) for part in message['content']]
                for message in sent if message['role'] == 'assistant']
        results = [[(part['tool_use_id'], part['content']) for part in message['content']]
                   for message in sent if message['role'] == 'user' and isinstance(message['content'], list)]
        self.assertEqual(uses, [[('functions_get_weather_0', 'functions.get_weather:0'),
                                 ('functions_get_weather_1', 'functions.get_weather:1')],
                                [('call_1', 'call_1')], [('call_1', 'call_1')]])  # the same id in two turns is taken
        self.assertEqual(results, [[('functions_get_weather_0', 'r-functions.get_weather:0'),
                                    ('functions_get_weather_1', 'r-functions.get_weather:1')],
                                   [('call_1', 'r-call_1')], [('call_1', 'r-call_1')]])

    def test_text_of_spaces_alone_is_left_out_and_an_empty_user_message_says_so(self):
        given = [{'role': 'user', 'content': '   '},
                 {'role': 'assistant', 'content': ' \n ', 'tool_calls': [
                     {'id': 'call_1', 'function': {'name': 'not.a/listed_tool', 'arguments': {}}}]},
                 {'role': 'tool', 'content': '', 'tool_call_id': 'call_1'},  # an empty result is taken
                 {'role': 'user', 'content': ''},
                 {'role': 'assistant', 'content': '  '},  # nothing left: sent as an empty reply was
                 {'role': 'user', 'content': 'Hi', 'images': [PNG]},
                 {'role': 'user', 'content': ' ', 'images': [PNG]}]
        _system, sent = history(given)
        image = {'type': 'image', 'source': {'type': 'base64', 'media_type': 'image/png', 'data': PNG}}
        self.assertEqual(sent, [
            {'role': 'user', 'content': '(empty)'},
            {'role': 'assistant', 'content': [{'type': 'tool_use', 'id': 'call_1', 'name': 'not.a/listed_tool',
                                               'input': {}}]},
            {'role': 'user', 'content': [{'type': 'tool_result', 'tool_use_id': 'call_1', 'content': ''}]},
            {'role': 'user', 'content': '(empty)'},
            {'role': 'assistant', 'content': ''},
            {'role': 'user', 'content': [{'type': 'text', 'text': 'Hi'}, image]},
            {'role': 'user', 'content': [image]}])
        # Calls in the history with no tools sent, and a history that ends with a reply, are sent as they are: the
        # API takes the first and refuses the second ("prefill"), in its own words.
        data = messages_body(HAIKU, BY_ID[HAIKU], given[:3] + [{'role': 'assistant', 'content': 'So'}])[0]
        self.assertNotIn('tools', data)
        self.assertEqual(data['messages'][-1], {'role': 'assistant', 'content': [{'type': 'text', 'text': 'So',
                                                                                  'cache_control': MARK}]})

    def test_a_result_no_call_in_the_history_asked_for_is_not_sent(self):
        given = [{'role': 'user', 'content': 'One'}, {'role': 'tool', 'content': 'orphan', 'tool_call_id': 'call_9'},
                 {'role': 'user', 'content': 'Two'}]
        self.assertEqual(history(given)[1], [{'role': 'user', 'content': 'One'}, {'role': 'user', 'content': 'Two'}])


class EntryTests(Loopback):
    """The model's entry, read once a while and from the list."""

    def paths(self):
        return [request[1] for request in self.server.received]

    def test_the_list_and_a_look_at_a_model_fill_what_requests_read(self):
        self.provider().list_models()
        self.server.received.clear()
        self.chat(model=FABLE)
        self.chat(model=SONNET)
        self.assertEqual(self.paths(), ['/v1/messages', '/v1/messages'])
        anthropic.forget_models()
        self.provider().show_model(OPUS46)
        self.server.received.clear()
        self.chat(model=OPUS46)
        self.assertEqual(self.paths(), ['/v1/messages'])
        self.assertEqual(anthropic.SEEN_SECONDS, 300)

    def test_an_old_entry_is_read_again_and_held_where_that_fails(self):
        self.server.extra['claude-x'] = dict(BY_ID[HAIKU], id='claude-x')
        self.chat(model='claude-x')
        with patch.object(anthropic, 'SEEN_SECONDS', -1):
            self.server.received.clear()
            self.chat(model='claude-x')
            self.assertEqual(self.paths(), ['/v1/models/claude-x', '/v1/messages'])
            # Gone from the list, or the list could not be read: the entry held is used.
            del self.server.extra['claude-x']
            self.server.received.clear()
            self.assertEqual(self.chat(model='claude-x')[0]['message']['content'], 'Hi.')
            self.assertEqual(self.paths(), ['/v1/models/claude-x', '/v1/messages'])
            # A stop is a stop, held entry or not.
            cancel = Gio.Cancellable()
            cancel.cancel()
            self.server.received.clear()
            with self.assertRaises(RequestCancelled):
                list(self.provider().chat('claude-x', USER, cancellable=cancel))
            self.assertNotIn('/v1/messages', self.paths())
        # Nothing held: the chat fails in the not-found words.
        with self.assertRaisesRegex(ProviderError, '^The host has no such model, or this key may not use it: '
                                                   'model: gone$'):
            self.chat(model='claude-gone')

    def test_the_list_s_guard_and_a_page_with_no_last_id(self):
        self.server.page_size = 2
        with patch.object(anthropic, 'PAGES', 2):
            self.assertEqual(len(self.provider().list_models()), 4)
        self.assertEqual(len(self.paths()), 2)
        self.server.received.clear()
        self.server.paged = lambda page: dict(page, last_id=None)
        self.assertEqual(len(self.provider().list_models()), 2)
        self.assertEqual(len(self.paths()), 1)


class RefusedTests(Loopback):
    def test_what_was_refused_is_not_carried_again_and_what_comes_after_is(self):
        refused = (400, error_body('invalid_request_error', 'messages.1.content.0: Invalid `signature` in `thinking` '
                                                            'block.'))
        self.server.replies = [refused]
        self.chat(said('Again.'), messages=carried_history())
        self.assertEqual(len([request for request in self.server.received if request[1] == '/v1/messages']), 2)
        later = carried_history() + [
            {'role': 'assistant', 'content': 'Done.', 'carried': [{'value': json.dumps(thought('New.')),
                                                                   'type': 'thinking'}]},
            {'role': 'user', 'content': 'And?'}]
        self.server.received.clear()
        self.chat(messages=later)
        sent = [request for request in self.server.received if request[1] == '/v1/messages']
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0][2]['messages'][1]['content'], PLAIN)
        self.assertEqual(sent[0][2]['messages'][3]['content'], [thought('New.'), {'type': 'text', 'text': 'Done.'}])
        self.assertEqual(sent[0][3]['anthropic-beta'], BINDING_BETA)  # thinking is on: the binding is still asked
        # Forgotten with the model entries; and bounded.
        anthropic.forget_models()
        self.assertEqual(base._refused, set())
        # The fingerprints are kept where every type that carries reads them (WP-246).
        self.assertIs(anthropic.keep_refused, base.keep_refused)
        with patch.object(base, 'REFUSED_MOST', 2):
            base.keep_refused([{'carried': [{'value': 'a'}, {'value': 'b'}]}])
            self.assertEqual(len(base._refused), 2)
            base.keep_refused([{'carried': [{'value': 'c'}]}])
            self.assertEqual(len(base._refused), 1)
            self.assertTrue(base.refused_before('c') and not base.refused_before('a'))


class PlaceTests(Loopback):
    def lines(self, *kinds):
        made, index, calls = [start()], 0, 0
        for kind in kinds:
            if kind == 'text':
                made += [block(index, type='text', text=''), delta(index, type='text_delta', text=f'T{index}.')]
            elif kind == 'call':
                calls += 1
                made += [block(index, type='tool_use', id=f'toolu_{calls}', name='now', input={})]
            else:
                made += [block_start(index, 'thinking'), delta(index, type='signature_delta', signature=f's{index}')]
            made.append(stop(index))
            index += 1
        return made + end('tool_use' if calls else 'end_turn')

    def test_a_block_is_carried_before_the_text_or_before_a_call_only(self):
        for kinds, places in (
                (('thinking', 'text', 'thinking', 'text'), [('s0', None)]),  # between two texts: not carried
                (('text', 'thinking'), []),  # last in the reply, after its text
                (('thinking', 'text', 'thinking'), [('s0', None)]),
                (('thinking', 'text', 'thinking', 'call'), [('s0', None), ('s2', 0)]),  # before a call, after text
                (('text', 'thinking', 'text', 'call', 'thinking'), [('s1', 0)]),
                (('thinking', 'call', 'thinking', 'text'), [('s0', 0), ('s2', None)]),  # before the text
                (('thinking',), [('s0', None)])):  # no text at all: carried, as a reply cut as it reasoned
            with self.subTest(kinds=kinds):
                last = self.chat(self.lines(*kinds))[-1]
                self.assertEqual([(json.loads(part['value'])['signature'], part.get('call'))
                                  for part in last['message'].get('carried', [])], places)


class EndTests(Loopback):
    def test_a_body_with_no_event_ends_before_completion(self):
        self.assertEqual(self.chat([]), [])
        app = SimpleNamespace(services=SimpleNamespace(models=SimpleNamespace(using=lambda *_: nullcontext())))
        sending = SimpleNamespace(tools=None, provider_args=lambda: {})
        with self.assertRaisesRegex(ProviderError, '^Response ended before completion.$'):
            chat_run.stream_model(app, self.provider(), HAIKU, USER, sending, Gio.Cancellable(), lambda *_: None)

    def test_a_stop_reason_with_no_message_stop_after_it_still_ends_the_reply(self):
        last = self.chat(said()[:-1])[-1]
        self.assertEqual((last['done'], last['done_reason'], last['eval_count']), (True, 'stop', 5))

    def test_a_stop_in_the_middle_of_a_stream(self):
        self.server.lines = said()[:3] + [HOLD] + said()[3:]
        cancel = Gio.Cancellable()
        chunks = self.provider().chat(HAIKU, USER, cancellable=cancel)
        self.assertEqual(next(chunks)['message']['content'], 'Hi.')
        cancel.cancel()
        with self.assertRaises(RequestCancelled):
            next(chunks)
        self.server.hold.set()

    def test_a_redirect_is_not_followed(self):
        # Soup's NO_REDIRECT flag is set by `_prepare` on the real message, so the loopback shows it: the 307
        # comes back as the request's failure and the address it names is never asked.
        self.server.replies = [(307, {})]
        with self.assertRaises(ProviderError) as caught:
            self.chat()
        self.assertEqual(caught.exception.status, 307)
        self.assertNotIn('/v1/elsewhere', [request[1] for request in self.server.received])


SONNET5 = 'claude-sonnet-5'  # The model the list names as answering for Sonnet 5.5.


def switch(index, asked=SONNET, answering=SONNET5):
    """A `fallback` block: the model asked declined at this place, and `answering` goes on (the reference's shape)."""
    return [block(index, type='fallback', **{'from': {'model': asked}, 'to': {'model': answering}}), stop(index)]


def attempts(*kinds, model=SONNET5):
    """`usage.iterations`, one entry for each model that ran: `message` for the one asked, `fallback_message` for one
    that answered for it, as measured (`model` null with no fallback) and as the reference has it."""
    return [{'type': kind, 'model': model if kind == 'fallback_message' else None, 'input_tokens': 9,
             'output_tokens': 4} for kind in kinds]


def served(*middle, iterations=('message', 'fallback_message'), reason='end_turn', model=SONNET5):
    """A reply whose message `model` made, its blocks `middle`, with the usage's attempts."""
    usage = {'input_tokens': 9, 'output_tokens': 12, 'iterations': attempts(*iterations, model=model)}
    return [start(model=model)] + list(middle) + end(reason, usage=usage)


def text_block(index, words):
    return [block(index, type='text', text=''), delta(index, type='text_delta', text=words), stop(index)]


def thinking_block(index, words, signature):
    return [block_start(index, 'thinking'), delta(index, type='thinking_delta', thinking=words),
            delta(index, type='signature_delta', signature=signature), stop(index)]


def call_block(index, call_id, city):
    return [block(index, type='tool_use', id=call_id, name='get_weather', input={}),
            delta(index, type='input_json_delta', partial_json=json.dumps({'city': city})), stop(index)]


class FallbackRequestTests(Loopback):
    """The host's switch, and the model's entry: what a request asks for."""

    def test_on_a_model_with_a_fallback_asks_for_it_by_its_beta_and_nothing_otherwise(self):
        for model, on, asked in ((SONNET, True, True), (FABLE, True, True), (OPUS55, True, True),
                                 (HAIKU, True, False), (OPUS46, True, False), (SONNET, False, False),
                                 (FABLE, False, False)):
            with self.subTest(model=model, on=on):
                anthropic.forget_models()
                self.chat(said(), model=model, fallback=on, thinking=True)
                body, headers = self.sent()
                betas = headers['anthropic-beta'].split(',')
                self.assertEqual(body.get('fallbacks'), 'default' if asked else None)
                self.assertEqual(betas, [BINDING_BETA, FALLBACK_BETA] if asked else [BINDING_BETA])
        # Thinking off: the binding's beta goes, the fallback's stays.
        self.chat(said(), model=SONNET, fallback=True, thinking=False)
        body, headers = self.sent()
        self.assertEqual((body['fallbacks'], headers['anthropic-beta']), ('default', FALLBACK_BETA))
        self.chat(said(), model=HAIKU, fallback=True, thinking=False)
        body, headers = self.sent()
        self.assertEqual((body.get('fallbacks'), headers['anthropic-beta']), (None, None))

    def test_the_entry_is_read_with_the_beta_and_one_that_names_none_asks_for_none(self):
        self.chat(said(), model=SONNET, fallback=True)
        entry, message = self.server.received
        self.assertEqual((entry[1], entry[3]['anthropic-beta']), ('/v1/models/' + SONNET, FALLBACK_BETA))
        self.assertEqual(message[2]['fallbacks'], 'default')
        # A list that does not say which models have one: none is asked.
        anthropic.forget_models()
        self.server.listed_fallbacks = False
        self.provider().list_models()
        self.chat(said(), model=SONNET, fallback=True)
        self.assertNotIn('fallbacks', self.sent()[0])
        for entry, names in (({'allowed_fallback_models': []}, []), ({'allowed_fallback_models': None}, []),
                             ({'allowed_fallback_models': ['x', '', 3]}, ['x']), ({}, [])):
            with self.subTest(entry=entry):
                self.assertEqual(anthropic.fallback_models(entry), names)

    def test_a_request_sent_again_without_what_it_carried_still_asks_for_it(self):
        refused = (400, error_body('invalid_request_error', 'messages.1.content.0: Invalid `signature` in `thinking` '
                                                            'block.'))
        self.server.replies = [refused]
        self.chat(said('Again.'), model=SONNET, fallback=True, messages=carried_history())
        first, second = [request for request in self.server.received if request[1] == '/v1/messages']
        self.assertEqual((first[2]['fallbacks'], first[3]['anthropic-beta']),
                         ('default', f'{BINDING_BETA},{FALLBACK_BETA}'))
        self.assertEqual((second[2]['fallbacks'], second[3]['anthropic-beta']), ('default', FALLBACK_BETA))

    def test_the_provider_is_given_the_host_s_switch_as_a_host_s_other_values(self):
        registry = ProviderRegistry(None, Keys())
        host = {'provider': 'anthropic', 'hostname': URL, 'id': 'h', 'credential_id': 'c'}
        for given, found in ((True, True), (False, False), (None, True)):
            with self.subTest(given=given):
                record = host if given is None else dict(host, refusal_fallback=given)
                self.assertIs(registry.connection(record).refusal_fallback, found)
        # The type says it can; one that cannot is never asked, whatever its host's switch.
        self.assertTrue(AnthropicProvider.capabilities.refusal_fallback)
        self.assertEqual([kind for kind, cls in PROVIDERS.items() if cls.capabilities.refusal_fallback], ['anthropic'])
        self.assertFalse(AnthropicProvider(URL).refusal_fallback)


class RefusalTests(Loopback):
    """A reply the model declined: `stop_reason: refusal`, read by the reason alone."""

    def stream(self, lines, fallback=False):
        """(the chunks that came, the error the request ended with)."""
        self.server.lines = lines
        chunks = []
        with self.assertRaises(Declined) as caught:
            for chunk in self.provider(fallback=fallback).chat(SONNET, USER):
                chunks.append(chunk)
        return chunks, caught.exception

    def test_before_any_output_and_mid_stream_with_and_without_a_category(self):
        named = 'The model declined to answer (category: cyber).'
        plain = 'The model declined to answer.'
        for details, words in (({'type': 'refusal', 'category': 'cyber', 'explanation': 'Not this.'}, named),
                               ({'type': 'refusal', 'category': None}, plain), ({'type': 'refusal'}, plain),
                               (None, plain), ({'category': ''}, plain), ('odd', plain)):
            for name, middle in (('before any output', []),
                                 ('mid-stream', thinking_block(0, 'Hmm.', 's0') + text_block(1, 'Part of it')
                                  + call_block(2, 'toolu_1', 'Oslo'))):
                with self.subTest(name, details=details):
                    usage = {'input_tokens': 9, 'output_tokens': 3}
                    chunks, error = self.stream([start()] + middle + end('refusal', usage=usage,
                                                                         stop_details=details))
                    self.assertEqual((str(error), error.kind, failure_code(error)), (words, ANSWER, REFUSAL))
                    self.assertIsInstance(error, ProviderError)
                    # What streamed came as it was: text and thinking, and no last chunk, so nothing carried and no
                    # call.
                    self.assertEqual(''.join(chunk['message']['content'] for chunk in chunks),
                                     'Part of it' if middle else '')
                    self.assertEqual(''.join(chunk['message']['thinking'] for chunk in chunks),
                                     'Hmm.' if middle else '')
                    self.assertFalse(any('done' in chunk or 'carried' in chunk['message'] or
                                         'tool_calls' in chunk['message'] for chunk in chunks))
        # Read by the stop reason alone, never by `stop_details`: details beside another reason change nothing.
        last = self.chat(said()[:-2] + end('end_turn', stop_details={'type': 'refusal', 'category': 'bio'}))[-1]
        self.assertEqual(last['done_reason'], 'stop')
        # The code is the transport's, for every type; no other error has it.
        self.assertEqual(REFUSAL, 'refusal')
        for error in (ProviderError('x'), RequestCancelled(), ValueError('x'), ProviderError('x', code='refusal')):
            self.assertIsNone(failure_code(error))

    def test_a_chain_that_refused_whole_is_a_refusal(self):
        # The model that answered for it declined too: a refusal still, after the switch.
        lines = served(*text_block(0, 'Part'), *switch(1), *text_block(2, ' and more'), reason='refusal')
        chunks, error = self.stream(lines, fallback=True)
        self.assertEqual((str(error), failure_code(error)), ('The model declined to answer.', REFUSAL))
        self.assertEqual(''.join(chunk['message']['content'] for chunk in chunks), 'Part and more')
        # It is not asked again: one request.
        self.assertEqual(len([request for request in self.server.received if request[1] == '/v1/messages']), 1)


class ServedTests(Loopback):
    """A reply another model answered: named on its last chunk, its earlier calls gone, nothing carried."""

    def test_a_switch_before_any_output(self):
        lines = served(*switch(0), *thinking_block(1, 'Hmm.', 's1'), *text_block(2, 'Hello.'))
        chunks = self.chat(lines, model=SONNET, fallback=True, thinking=True)
        last = chunks[-1]
        self.assertEqual(last['answered_by'], SONNET5)
        self.assertNotIn('carried', last['message'])
        self.assertEqual(''.join(chunk['message']['content'] for chunk in chunks), 'Hello.')
        self.assertEqual(''.join(chunk['message']['thinking'] for chunk in chunks), 'Hmm.')
        # The usage is the message's own, the attempt that made it, not the sum of the attempts.
        self.assertEqual((last['prompt_eval_count'], last['eval_count'], last['done_reason']), (9, 12, 'stop'))

    def test_a_switch_mid_stream_after_text_a_call_and_thinking_keeps_the_text_and_drops_the_rest(self):
        before = thinking_block(0, 'Declined thought.', 's0') + text_block(1, 'Checking. ') + call_block(
            2, 'toolu_1', 'Oslo') + thinking_block(3, 'Again.', 's3')
        after = thinking_block(5, 'Answering.', 's5') + text_block(6, 'It is cold.') + call_block(7, 'toolu_2', 'Lima')
        lines = served(*before, *switch(4), *after, reason='tool_use', model=SONNET)  # message_start named the asked
        chunks = self.chat(lines, model=SONNET, fallback=True, thinking=True, tools=TOOLS)
        last = chunks[-1]
        self.assertEqual([call['id'] for call in last['message']['tool_calls']], ['toolu_2'])
        self.assertEqual(last['message']['tool_calls'][0]['function']['arguments'], {'city': 'Lima'})
        self.assertNotIn('carried', last['message'])
        self.assertEqual(''.join(chunk['message']['content'] for chunk in chunks), 'Checking. It is cold.')
        # The model that went on, from the block, over the message's own model as the stream began.
        self.assertEqual((last['answered_by'], last['done_reason']), (SONNET5, 'tool_calls'))

    def test_a_sticky_turn_has_no_block_and_is_known_by_its_attempt(self):
        lines = served(*thinking_block(0, 'Hmm.', 's0'), *text_block(1, 'Hello.'), iterations=('fallback_message',))
        last = self.chat(lines, model=SONNET, fallback=True, thinking=True)[-1]
        self.assertEqual(last['answered_by'], SONNET5)
        self.assertNotIn('carried', last['message'])

    def test_a_reply_the_model_asked_made_names_no_other_and_carries_as_before(self):
        # Asked for the fallback and not used (`model` null in its one attempt, as measured), and a message whose model
        # is named otherwise than it was asked (a dated name) with no fallback: neither names another.
        for model, iterations in ((SONNET, ('message',)), ('claude-sonnet-5-5-20261101', ('message',)),
                                  (SONNET, ())):
            with self.subTest(model=model, iterations=iterations):
                lines = served(*thinking_block(0, 'Hmm.', 's0'), *text_block(1, 'Hello.'), iterations=iterations,
                               model=model)
                last = self.chat(lines, model=SONNET, fallback=True, thinking=True)[-1]
                self.assertNotIn('answered_by', last)
                self.assertEqual([json.loads(part['value'])['signature'] for part in last['message']['carried']],
                                 ['s0'])
        # Served by the model asked itself, by the host's word: nothing to name.
        lines = served(*text_block(0, 'Hello.'), iterations=('fallback_message',), model=SONNET)
        self.assertNotIn('answered_by', self.chat(lines, model=SONNET, fallback=True)[-1])


def marks(data):
    """Where a body holds a cache marker, in order: the system prompt's block, a tool by its place, a message's block
    by the message's place and the block's; each marker the five minutes' one, and none anywhere else."""
    found = []
    system = data.get('system')
    found += [('system', place) for place, part in enumerate(system if isinstance(system, list) else [])
              if 'cache_control' in part]
    found += [('tool', place) for place, tool in enumerate(data.get('tools') or []) if 'cache_control' in tool]
    for place, message in enumerate(data['messages']):
        content = message['content']
        found += [('message', place, index) for index, part in enumerate(content if isinstance(content, list) else [])
                  if 'cache_control' in part]
    text = json.dumps(data)
    if not text.count('"cache_control"') == len(found) == text.count(json.dumps({'cache_control': MARK})[1:-1]):
        raise AssertionError(f'a marker out of its place, or not the five minutes\' one: {text}')
    return found


def unmarked(data):
    """A body with its cache markers taken out, a text block made for one sent as the string it was."""
    data = copy.deepcopy(data)
    for message in data['messages']:
        content = message['content']
        for part in content if isinstance(content, list) else []:
            part.pop('cache_control', None)
        if isinstance(content, list) and len(content) == 1 and set(content[0]) == {'type', 'text'} and (
                message['role'] == 'user'):
            message['content'] = content[0]['text']
    return data['messages']


# The usage of the second request of a loop on Haiku 5.5 with both markers, as kept (WP-242, `c2.py`): the tokens
# written to the cache, the system prompt's read from it.
KEPT_USAGE = {'input_tokens': 2, 'cache_creation_input_tokens': 161, 'cache_read_input_tokens': 2682,
              'cache_creation': {'ephemeral_5m_input_tokens': 161, 'ephemeral_1h_input_tokens': 0},
              'output_tokens': 76, 'output_tokens_details': {'thinking_tokens': 25}}


class CacheTests(unittest.TestCase):
    """A prompt cache's markers, by one rule: at the end of the system prompt, or of the tools where there is none,
    and at the end of the history; never on a thinking block or an empty text (WP-251)."""
    SYSTEM = {'role': 'system', 'content': 'Be brief.'}

    def body(self, messages, **kwargs):
        return messages_body(HAIKU, BY_ID[HAIKU], messages, **kwargs)[0]

    def test_the_system_prompt_is_one_marked_block_and_the_history_s_end_is_marked(self):
        data = self.body([self.SYSTEM] + USER)
        self.assertEqual(data['system'], [{'type': 'text', 'text': 'Be brief.', 'cache_control': MARK}])
        self.assertEqual(data['messages'], [{'role': 'user', 'content': [{'type': 'text', 'text': 'hello',
                                                                          'cache_control': MARK}]}])
        self.assertEqual(marks(data), [('system', 0), ('message', 0, 0)])
        # The system prompt is still one: two system messages are joined, then marked.
        data = self.body([self.SYSTEM, {'role': 'system', 'content': 'Be kind.'}] + USER)
        self.assertEqual(data['system'], [{'type': 'text', 'text': 'Be brief.\n\nBe kind.', 'cache_control': MARK}])

    def test_a_system_prompt_of_spaces_alone_is_sent_no_block_and_no_marker(self):
        # Before WP-251 it went as the string of spaces; a text block of spaces is refused, so nothing is sent.
        spaces = {'role': 'system', 'content': '  \n '}
        data = self.body([spaces] + USER)
        self.assertNotIn('system', data)
        self.assertEqual(marks(data), [('message', 0, 0)])
        data = self.body([spaces] + USER, tools=TOOLS)
        self.assertNotIn('system', data)
        self.assertEqual(marks(data), [('tool', 0), ('message', 0, 0)])

    def test_the_last_block_of_the_last_message_for_a_text_an_image_and_a_tool_result(self):
        image = {'type': 'image', 'source': {'type': 'base64', 'media_type': 'image/png', 'data': PNG}}
        data = self.body([self.SYSTEM, {'role': 'user', 'content': 'Look.', 'images': [PNG]}])
        self.assertEqual(data['messages'][-1]['content'], [{'type': 'text', 'text': 'Look.'},
                                                           dict(image, cache_control=MARK)])
        results = [self.SYSTEM] + USER + [CALLED, {'role': 'tool', 'content': '4', 'tool_call_id': 'toolu_1'},
                                          {'role': 'tool', 'content': '20', 'tool_call_id': 'toolu_2'}]
        data = self.body(results, tools=TOOLS)
        self.assertEqual(data['messages'][-1]['content'], [
            {'type': 'tool_result', 'tool_use_id': 'toolu_1', 'content': '4'},
            {'type': 'tool_result', 'tool_use_id': 'toolu_2', 'content': '20', 'cache_control': MARK}])
        self.assertEqual(marks(data), [('system', 0), ('message', 2, 1)])
        # A result with an image: the result's block is marked, not what is inside it.
        results[-1] = {'role': 'tool', 'content': '20', 'tool_call_id': 'toolu_2', 'images': [PNG]}
        last = self.body(results)['messages'][-1]['content'][-1]
        self.assertEqual(last, {'type': 'tool_result', 'tool_use_id': 'toolu_2', 'cache_control': MARK,
                                'content': [{'type': 'text', 'text': '20'}, image]})

    def test_never_a_thinking_block_nor_an_empty_text(self):
        thinking = {'type': 'thinking', 'thinking': 'Hm.', 'signature': 's'}
        for content, marked in (
                ([{'type': 'text', 'text': 'A'}, thinking], 0),
                ([{'type': 'text', 'text': 'A'}, {'type': 'redacted_thinking', 'data': 'x'}], 0),
                ([{'type': 'text', 'text': 'A'}, {'type': 'text', 'text': ''}], 0),
                ([{'type': 'image', 'source': {}}, {'type': 'text', 'text': '  '}, thinking], 0),
                ([thinking, {'type': 'tool_use', 'id': 't', 'name': 'n', 'input': {}}], 1),
                ([thinking], None), ([{'type': 'text', 'text': ''}], None), ([], None)):
            with self.subTest(content=content):
                sent = [{'role': 'assistant', 'content': copy.deepcopy(content)}]
                mark_history(sent)
                self.assertEqual([place for place, part in enumerate(sent[0]['content']) if 'cache_control' in part],
                                 [] if marked is None else [marked])
        # A history that ends in a reply of thinking alone, or one that said nothing: no marker on the history.
        alone = [{'role': 'user', 'content': 'Hi'}, {'role': 'assistant', 'content': '', 'carried': [
            {'value': json.dumps(thought('Hm.')), 'type': 'thinking'}]}]
        data = self.body([self.SYSTEM] + alone, thinking=True)
        self.assertEqual(data['messages'][-1]['content'], [thought('Hm.')])
        self.assertEqual(marks(data), [('system', 0)])
        data = self.body([self.SYSTEM] + USER + [{'role': 'assistant', 'content': ''}])
        self.assertEqual(marks(data), [('system', 0)])
        # A user message left with nothing is sent in words, which are marked.
        data = self.body([{'role': 'user', 'content': ' '}])
        self.assertEqual(data['messages'], [{'role': 'user', 'content': [
            {'type': 'text', 'text': anthropic.EMPTY_USER, 'cache_control': MARK}]}])

    def test_with_no_system_prompt_the_last_tool_or_only_the_history(self):
        tools = TOOLS + [{'type': 'function', 'function': {'name': 'bare'}}]
        data = self.body(USER, tools=tools)
        self.assertNotIn('system', data)
        self.assertEqual(marks(data), [('tool', 1), ('message', 0, 0)])
        self.assertEqual(data['tools'][1], {'name': 'bare', 'input_schema': {'type': 'object', 'properties': {}},
                                            'cache_control': MARK})
        self.assertEqual(marks(self.body(USER)), [('message', 0, 0)])
        # With a system prompt, the tools are not marked: they come before it, and its marker holds them.
        self.assertEqual(marks(self.body([self.SYSTEM] + USER, tools=tools)), [('system', 0), ('message', 0, 0)])
        # Never more than two, whatever the request.
        for messages in ([self.SYSTEM] + USER, USER, carried_history(), [self.SYSTEM] + carried_history()):
            for given in (None, tools):
                for setting in (None, False, 'high'):
                    with self.subTest(messages=len(messages), tools=bool(given), thinking=setting):
                        self.assertLessEqual(len(marks(self.body(messages, tools=given, thinking=setting))), 2)

    def test_a_loop_s_next_request_has_the_marker_at_its_new_end_and_none_where_the_first_had_it(self):
        first = [self.SYSTEM] + carried_history()
        second = first + [{'role': 'assistant', 'content': '', 'tool_calls': [
            {'id': 'toolu_3', 'function': {'name': 'get_weather', 'arguments': {'city': 'Rome'}}}], 'carried': [
            {'value': json.dumps(thought('Rome.')), 'type': 'thinking', 'call': 0}]},
            {'role': 'tool', 'content': '18', 'tool_call_id': 'toolu_3'}]
        one, two = self.body(first, tools=TOOLS, thinking=True), self.body(second, tools=TOOLS, thinking=True)
        self.assertEqual(marks(one), [('system', 0), ('message', 2, 1)])
        self.assertEqual(marks(two), [('system', 0), ('message', 4, 0)])
        self.assertNotIn('cache_control', json.dumps(two['messages'][:4]))
        # Up to the marker, the second sends what the first did, the same blocks in the same order.
        self.assertEqual(unmarked(two)[:3], unmarked(one))
        self.assertEqual((two['system'], two['tools']), (one['system'], one['tools']))
        self.assertEqual(two['messages'][3]['content'][0], thought('Rome.'))



class CacheCountTests(Loopback):
    def test_the_written_count_from_a_kept_reply_and_a_zero_kept_as_the_cached_one_is(self):
        last = self.chat([start(usage={'input_tokens': 2, 'output_tokens': 1})] + said()[1:-2]
                         + end(usage=KEPT_USAGE))[-1]
        self.assertEqual({key: last[key] for key in ('prompt_eval_count', 'prompt_eval_cached_count',
                                                     'prompt_eval_cache_write_count')},
                         {'prompt_eval_count': 2845, 'prompt_eval_cached_count': 2682,
                          'prompt_eval_cache_write_count': 161})
        usage = chat_run.usage_of('anthropic', HAIKU, last)
        self.assertEqual((usage['inputTokens'], usage['cachedInputTokens'], usage['cacheWriteInputTokens']),
                         (2845, 2682, 161))
        # A zero is a figure, as the cached count's zero is; a count that is not a whole number of zero or more is none.
        self.assertEqual(anthropic.counts({'input_tokens': 5, 'cache_creation_input_tokens': 0,
                                           'cache_read_input_tokens': 0}, 0, 0),
                         {'prompt_eval_count': 5, 'prompt_eval_cached_count': 0, 'prompt_eval_cache_write_count': 0})
        for written in (None, -1, 1.5, '3', True):
            with self.subTest(written=written):
                self.assertNotIn('prompt_eval_cache_write_count', anthropic.counts(
                    {'input_tokens': 5, 'cache_creation_input_tokens': written}, 0, 0))


class FixtureTests(unittest.TestCase):
    def test_the_fixtures_name_no_account_and_no_request(self):
        for name in ('anthropic_models.json', 'anthropic_streams.json'):
            raw = (FIXTURES / name).read_text()
            for word in ('wrkspc_', 'workspace', 'request_id', 'organization', 'sk-ant'):
                self.assertNotIn(word, raw, name)
        self.assertEqual(copy.deepcopy(MODELS)['data'][0]['id'], FABLE)


SEARCHED = {'type': 'web_search', 'max_uses': 3}  # The host's search as Tureen's tools give it (`tools.host_search`).
SEARCH_SENT = {'type': 'web_search_20250305', 'name': 'web_search', 'max_uses': 3}
NORWAY = 'Search the web once: what is the tallest mountain in Norway? One line, with the source.'


def searched_reply(last, model=HAIKU, host='host'):
    """The reply a last chunk makes, as a chat keeps it and `carried_for` reads it: its text, and its parts marked
    with the host, type and model that made them."""
    made = {'provider': 'anthropic', 'hostId': host, 'model': model, 'summarised': False}
    return {'role': 'assistant', 'content': 'Galdhøpiggen.',
            'carried': [dict(made, **part) for part in last['message']['carried']]}


class SearchTests(Loopback):
    """The host's search (WP-254): the older tool sent first with the searches left, a search read into its query,
    what it found, the sources its text cites and the count, the blocks carried back whole in the order they came,
    and a turn the host paused sent again as one reply."""

    def test_the_tool_goes_first_with_what_is_left_and_the_marker_stays_on_a_function(self):
        data = messages_body(HAIKU, BY_ID[HAIKU], USER, tools=[SEARCHED] + TOOLS)[0]
        self.assertEqual(data['tools'][0], SEARCH_SENT)
        self.assertEqual(data['tools'][1]['name'], 'get_weather')
        # Where it is given after the functions it still goes first: one rule in every request.
        self.assertEqual(messages_body(HAIKU, BY_ID[HAIKU], USER, tools=TOOLS + [SEARCHED])[0]['tools'], data['tools'])
        # No system prompt: the cache's marker is on the last function, never on the search.
        self.assertEqual(marks(data), [('tool', 1), ('message', 0, 0)])
        alone = messages_body(HAIKU, BY_ID[HAIKU], USER, tools=[SEARCHED])[0]
        self.assertEqual(alone['tools'], [SEARCH_SENT])
        self.assertEqual(marks(alone), [('message', 0, 0)])
        system = [{'role': 'system', 'content': 'Be brief.'}] + USER
        self.assertEqual(marks(messages_body(HAIKU, BY_ID[HAIKU], system, tools=[SEARCHED] + TOOLS)[0]),
                         [('system', 0), ('message', 0, 0)])
        # At least one search; a limit that is no number is one.
        for given, most in ((0, 1), (-2, 1), ('5', 1), (5, 5)):
            sent = messages_body(HAIKU, BY_ID[HAIKU], USER, tools=[dict(SEARCHED, max_uses=given)])[0]['tools'][0]
            self.assertEqual(sent['max_uses'], most)

    def test_a_model_the_list_does_not_say_searches_is_never_sent_it(self):
        provider = AnthropicProvider(URL)
        self.assertTrue(provider.model_capabilities(describe(BY_ID[HAIKU])).web_search)
        tree = copy.deepcopy(BY_ID[HAIKU])
        del tree['capabilities']['server_tools']['web_search']
        details = describe(tree)
        self.assertNotIn('web_search', details['supports'])
        self.assertFalse(provider.model_capabilities(details).web_search)
        with self.assertRaisesRegex(ValueError, 'Web search by the host'):
            provider.check(WireOptions(tools=[SEARCHED]), {'name': 'Claude'}, HAIKU, details)
        provider.check(WireOptions(tools=[SEARCHED]), {'name': 'Claude'}, HAIKU, describe(BY_ID[HAIKU]))

    def test_one_search_read_into_its_query_what_it_found_the_sources_and_the_count(self):
        chunks = self.chat(SEARCH['found'], messages=[{'role': 'user', 'content': NORWAY}], thinking='high',
                           tools=[SEARCHED])
        last = chunks[-1]
        self.assertEqual(''.join(chunk['message']['content'] for chunk in chunks),
                         "Galdhøpiggen, rising 2,469 m in Jotunheimen, is the country's highest peak, according to "
                         "VisitNorway's mountains guide.\n\nSource: "
                         "https://www.visitnorway.com/things-to-do/nature-attractions/mountains/")
        self.assertEqual(last['message']['searches'], [{'query': 'tallest mountain in Norway', 'results': [
            {'title': 'Highest Mountains in Norway - Swedish Nomad',
             'url': 'https://www.swedishnomad.com/highest-mountains-in-norway/'},
            {'title': 'The Highest Mountains In Norway',
             'url': 'https://www.worldatlas.com/articles/the-highest-mountains-in-norway.html'},
            {'title': 'Mountains in Norway',
             'url': 'https://www.visitnorway.com/things-to-do/nature-attractions/mountains/'}]}])
        self.assertEqual(last['message']['sources'], [
            {'url': 'https://www.visitnorway.com/things-to-do/nature-attractions/mountains/',
             'title': 'Mountains in Norway'}])
        self.assertEqual(last['web_search_count'], 1)
        self.assertEqual(last['eval_reasoning_count'], 359)
        # Every block before the text is carried, in the order it came, whole: the result with what it found.
        parts = last['message']['carried']
        self.assertEqual([part['type'] for part in parts],
                         ['thinking', 'server_tool_use', 'web_search_tool_result', 'thinking'])
        self.assertTrue(all('call' not in part for part in parts))
        blocks = [json.loads(part['value']) for part in parts]
        self.assertEqual(blocks[1], {'type': 'server_tool_use', 'id': 'srvtoolu_test_1', 'name': 'web_search',
                                     'input': {'query': 'tallest mountain in Norway'}, 'caller': {'type': 'direct'}})
        self.assertEqual([item['encrypted_content'] for item in blocks[2]['content']], ['enc-1', 'enc-2', 'enc-3'])
        self.assertEqual(blocks[2]['tool_use_id'], 'srvtoolu_test_1')
        self.assertEqual([blocks[0]['signature'], blocks[3]['signature']], ['sig-a', 'sig-b'])
        # The request offered the tool first.
        self.assertEqual(self.sent()[0]['tools'], [SEARCH_SENT])

    def test_a_failed_search_is_read_as_failed(self):
        last = self.chat(SEARCH['failed'], thinking='high', tools=[SEARCHED])[-1]
        self.assertEqual(last['message']['searches'], [
            # The model wrote its query under another name (measured): the host refused it, and it names none.
            {'query': '', 'results': [], 'error': 'invalid_tool_input'},
            {'query': 'tallest mountain in Norway', 'results': [], 'error': 'max_uses_exceeded'}])
        self.assertNotIn('sources', last['message'])
        # A search with no result block came to nothing.
        lines = [start(), block(0, type='server_tool_use', id='s1', name='web_search', input={'query': 'q'}),
                 stop(0), block(1, type='text', text=''), delta(1, type='text_delta', text='None.'), stop(1)] + end()
        self.assertEqual(self.chat(lines, tools=[SEARCHED])[-1]['message']['searches'],
                         [{'query': 'q', 'results': [], 'error': 'no_result'}])

    def test_the_next_request_has_the_blocks_in_the_order_measured_with_thinking_on_and_off(self):
        last = self.chat(SEARCH['found'], thinking='high', tools=[SEARCHED])[-1]
        history = [{'role': 'user', 'content': NORWAY}, searched_reply(last),
                   {'role': 'user', 'content': 'Without searching again: in which county is it?'}]
        given = carried_for(history, AnthropicProvider.capabilities, 'host', 'anthropic', HAIKU)
        # As measured (`out/anthropic-search-back-carried-then-one-text.json`): thinking, the search, its result,
        # thinking, then the text.
        data, betas = messages_body(HAIKU, BY_ID[HAIKU], given, thinking='high', tools=[SEARCHED])
        content = data['messages'][1]['content']
        self.assertEqual([part['type'] for part in content],
                         ['thinking', 'server_tool_use', 'web_search_tool_result', 'thinking', 'text'])
        self.assertEqual(content[2], json.loads(last['message']['carried'][2]['value']))
        self.assertEqual(betas, [BINDING_BETA])
        # Thinking off: the search's blocks still go, and no thinking
        # (`out/anthropic-search-back-search-blocks-no-thinking-tool-gone.json`).
        data, betas = messages_body(HAIKU, BY_ID[HAIKU], given, thinking=False, tools=[SEARCHED])
        self.assertEqual([part['type'] for part in data['messages'][1]['content']],
                         ['server_tool_use', 'web_search_tool_result', 'text'])
        self.assertEqual(betas, [])
        # The search no longer offered: the blocks go all the same.
        for thinking, kinds in (('high', ['thinking', 'server_tool_use', 'web_search_tool_result', 'thinking',
                                          'text']),
                                (False, ['server_tool_use', 'web_search_tool_result', 'text'])):
            data = messages_body(HAIKU, BY_ID[HAIKU], given, thinking=thinking, tools=TOOLS)[0]
            self.assertEqual([part['type'] for part in data['messages'][1]['content']], kinds)
            self.assertEqual([tool.get('name') for tool in data['tools']], ['get_weather'])
        # The cache's markers are where they were: the last function, the history's end.
        self.assertEqual(marks(messages_body(HAIKU, BY_ID[HAIKU], given, thinking='high', tools=[SEARCHED] + TOOLS)[0]),
                         [('tool', 1), ('message', 2, 0)])

    def test_after_a_change_of_model_or_host_none_of_it_is_sent(self):
        last = self.chat(SEARCH['found'], thinking='high', tools=[SEARCHED])[-1]
        history = [{'role': 'user', 'content': NORWAY}, searched_reply(last), {'role': 'user', 'content': 'County?'}]
        for host, model in (('host', SONNET), ('other', HAIKU)):
            given = carried_for(history, AnthropicProvider.capabilities, host, 'anthropic', model)
            data = messages_body(model, BY_ID[model], given, thinking='high', tools=[SEARCHED])[0]
            self.assertEqual(data['messages'][1]['content'], [{'type': 'text', 'text': 'Galdhøpiggen.'}])

    def test_a_paused_turn_is_sent_again_with_what_it_made_and_read_as_one_reply(self):
        first = [start(), block(0, type='server_tool_use', id='s1', name='web_search', input={}),
                 delta(0, type='input_json_delta', partial_json='{"query": "Norway"}'), stop(0),
                 block(1, type='web_search_tool_result', tool_use_id='s1', content=[
                     {'type': 'web_search_result', 'title': 'A', 'url': 'https://a.example/', 'encrypted_content': 'e'}]),
                 stop(1)] + end('pause_turn', usage={'output_tokens': 3, 'server_tool_use': {'web_search_requests': 1}})
        second = [start(), block(0, type='text', text=''), delta(0, type='text_delta', text='Galdhøpiggen.'),
                  stop(0)] + end(usage={'output_tokens': 4, 'server_tool_use': {'web_search_requests': 0}})
        self.server.replies = [(200, first), (200, second)]
        chunks = self.chat(tools=[SEARCHED])
        self.assertEqual([chunk.get('done') for chunk in chunks], [None, True])
        last = chunks[-1]
        self.assertEqual((last['done_reason'], last['web_search_count'], last['eval_count']), ('stop', 1, 7))
        self.assertEqual(last['message']['searches'], [{'query': 'Norway', 'results': [
            {'title': 'A', 'url': 'https://a.example/'}]}])
        one, two = [request[2] for request in self.server.received if request[1] == '/v1/messages']
        # Sent again with the response so far as the assistant's message, its tools the same bytes (measured: a changed
        # `max_uses` drops the thinking carried).
        self.assertEqual(two['messages'][:-1], one['messages'])
        self.assertEqual(two['messages'][-1], {'role': 'assistant', 'content': [
            {'type': 'server_tool_use', 'id': 's1', 'name': 'web_search', 'input': {'query': 'Norway'}},
            {'type': 'web_search_tool_result', 'tool_use_id': 's1', 'content': [
                {'type': 'web_search_result', 'title': 'A', 'url': 'https://a.example/', 'encrypted_content': 'e'}]}]})
        self.assertEqual(json.dumps(two['tools']), json.dumps(one['tools']))
        self.assertEqual(two['tools'][0], SEARCH_SENT)
        # The blocks of both responses are carried, in order.
        self.assertEqual([part['type'] for part in last['message']['carried']],
                         ['server_tool_use', 'web_search_tool_result'])

    def test_a_pause_with_no_search_left_or_past_the_bound_ends_the_reply(self):
        paused = [start(), block(0, type='server_tool_use', id='s1', name='web_search', input={'query': 'q'}),
                  stop(0)] + end('pause_turn')
        self.server.replies = [(200, paused)]
        # What was left of the run's count when the turn began is read, and never sent.
        last = self.chat(tools=[dict(SEARCHED, left=1)])[-1]
        requests = [r[2] for r in self.server.received if r[1] == '/v1/messages']
        self.assertEqual(len(requests), 1)
        self.assertEqual(requests[0]['tools'], [SEARCH_SENT])
        self.assertEqual(last['done_reason'], 'stop')
        # The search with no result (the turn ended paused) is not carried; it is a search that came to nothing.
        self.assertNotIn('carried', last['message'])
        self.assertEqual(last['message']['searches'], [{'query': 'q', 'results': [], 'error': 'no_result'}])
        # A host that pauses each time is sent again `PAUSES` times at most.
        self.server.received.clear()
        paused = [start(), block(0, type='text', text=''), delta(0, type='text_delta', text='.'), stop(0)] + \
            end('pause_turn')
        self.server.replies = [(200, paused)] * (anthropic.PAUSES + 3)
        self.chat(tools=[dict(SEARCHED, max_uses=50)])
        self.assertEqual(len([r for r in self.server.received if r[1] == '/v1/messages']), anthropic.PAUSES + 1)

    def paused_search(self, number, reason='pause_turn'):
        """A response that made one search, `s<number>`, with its result, and ended `reason`."""
        name = f's{number}'
        return [start(), block(0, type='server_tool_use', id=name, name='web_search', input={'query': name}), stop(0),
                block(1, type='web_search_tool_result', tool_use_id=name, content=[
                    {'type': 'web_search_result', 'title': name, 'url': f'https://{name}.example/',
                     'encrypted_content': 'e'}]),
                stop(1)] + end(reason, usage={'output_tokens': 1, 'server_tool_use': {'web_search_requests': 1}})

    def test_two_pauses_in_one_turn_keep_the_entry_count_each_search_once_and_stop_at_what_was_left(self):
        answer = [start(), block(0, type='text', text=''), delta(0, type='text_delta', text='Done.'), stop(0)] + end(
            usage={'output_tokens': 1, 'server_tool_use': {'web_search_requests': 0}})
        self.server.replies = [(200, self.paused_search(1)), (200, self.paused_search(2)), (200, answer)]
        last = self.chat(tools=[dict(SEARCHED, left=3)])[-1]
        requests = [r[2] for r in self.server.received if r[1] == '/v1/messages']
        self.assertEqual(len(requests), 3)
        self.assertEqual({json.dumps(request['tools']) for request in requests}, {json.dumps([SEARCH_SENT])})
        self.assertEqual([search['query'] for search in last['message']['searches']], ['s1', 's2'])
        self.assertEqual(last['web_search_count'], 2)
        self.assertEqual([part['type'] for part in last['message']['carried']],
                         ['server_tool_use', 'web_search_tool_result'] * 2)
        # Two searches were all that was left when the turn began: the second pause is not sent again.
        self.server.received.clear()
        self.server.replies = [(200, self.paused_search(1)), (200, self.paused_search(2)), (200, answer)]
        last = self.chat(tools=[dict(SEARCHED, left=2)])[-1]
        self.assertEqual(len([r for r in self.server.received if r[1] == '/v1/messages']), 2)
        self.assertEqual((last['web_search_count'], len(last['message']['searches'])), (2, 2))

    def test_a_search_with_no_result_is_not_carried_and_blocks_after_the_text_are(self):
        found = {'type': 'web_search_result', 'title': 'A', 'url': 'https://a.example/', 'encrypted_content': 'e'}
        lines = [start(), block(0, type='text', text=''), delta(0, type='text_delta', text='Looking. '), stop(0),
                 block(1, type='server_tool_use', id='s1', name='web_search', input={'query': 'one'}), stop(1),
                 block(2, type='web_search_tool_result', tool_use_id='s1', content=[found]), stop(2),
                 block(3, type='text', text=''), delta(3, type='text_delta', text='Found.'), stop(3),
                 block(4, type='server_tool_use', id='s2', name='web_search', input={'query': 'two'}), stop(4)] + \
            end('max_tokens')
        last = self.chat(lines, tools=[SEARCHED])[-1]
        parts = last['message']['carried']
        # The pair after the first text is carried, before the text as carried parts are; the search cut short is not.
        self.assertEqual([(part['type'], json.loads(part['value']).get('id') or json.loads(part['value'])['tool_use_id'])
                          for part in parts], [('server_tool_use', 's1'), ('web_search_tool_result', 's1')])
        self.assertTrue(all('call' not in part for part in parts))
        self.assertEqual([search['query'] for search in last['message']['searches']], ['one', 'two'])
        given = carried_for([{'role': 'user', 'content': 'q'}, searched_reply(last), {'role': 'user', 'content': 'q2'}],
                            AnthropicProvider.capabilities, 'host', 'anthropic', HAIKU)
        content = messages_body(HAIKU, BY_ID[HAIKU], given, tools=[SEARCHED])[0]['messages'][1]['content']
        self.assertEqual([part['type'] for part in content], ['server_tool_use', 'web_search_tool_result', 'text'])
        # Before the call that follows them, where one does.
        lines = lines[:-len(end('max_tokens'))] + [
            block(5, type='web_search_tool_result', tool_use_id='s2', content=[found]), stop(5),
            block(6, type='tool_use', id='t1', name='get_weather', input={}), stop(6)] + end('tool_use')
        parts = self.chat(lines, tools=[SEARCHED] + TOOLS)[-1]['message']['carried']
        self.assertEqual([(part['type'], part.get('call')) for part in parts],
                         [('server_tool_use', 0), ('web_search_tool_result', 0), ('server_tool_use', 0),
                          ('web_search_tool_result', 0)])

    def test_a_switch_to_another_model_keeps_the_searches_made_before_it(self):
        lines = self.paused_search(1, 'end_turn')[:-len(end())] + [
            block(2, type='fallback', to={'model': SONNET}), stop(2),
            block(3, type='text', text=''), delta(3, type='text_delta', text='Galdhøpiggen.'), stop(3)] + \
            end(usage={'output_tokens': 1, 'server_tool_use': {'web_search_requests': 1}})
        last = self.chat(lines, tools=[SEARCHED])[-1]
        self.assertEqual([search['query'] for search in last['message']['searches']], ['s1'])
        self.assertEqual(last['web_search_count'], 1)
        self.assertNotIn('carried', last['message'])


if __name__ == '__main__':
    unittest.main()
