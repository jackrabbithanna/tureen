"""The OpenAI host type against a loopback server that answers with a recorded model list and recorded streams."""
import json
import re
import unittest
from pathlib import Path
from unittest.mock import patch

from gi.repository import Gdk
from src.credentials import CredentialError
from src.chat_run import reply_cost, usage_of
from src.host_manager import HostEditDialog
from src.providers import PROVIDERS, ProviderError, carried_for, generates, supports
from src.providers import openai_platform as platform
from src.providers.base import forget_refused, refused_before
from src.providers.openai import fingerprint
from src.providers.openai_platform import URL, OpenAIProvider, base_name, input_items, kind, thinking_levels
from src.providers.transport import STATUS
from src.records import WireOptions
from test_lmstudio import SCHEMA, HostFixture, KeyChecks, Loopback
from test_openai import PNG, TOOLS, USER, Handler, vectors
from test_ui import pump_until
from host_kit import host_types

NANO, MINI41, LUNA, SOL, GPT5, LATEST = 'gpt-5.4-nano', 'gpt-4.1-mini', 'gpt-6-luna', 'gpt-6.2-sol', 'gpt-5', 'chat-latest'
ASTRA = 'gpt-6.3-astra'
EMBEDDER, IMAGE = 'text-embedding-3-small', 'gpt-image-2.6-flare'
FIXTURES = Path(__file__).parent / 'fixtures'
MODEL_HINT = 'Not available for this model.'


def recorded_stream(name):
    """The nonblank lines of a stream recorded from the API."""
    return [line for line in (FIXTURES / f'openai_responses_{name}.txt').read_bytes().split(b'\n') if line.strip()]


def event(kind, **fields):
    return b'data: ' + json.dumps(dict(type=kind, **fields)).encode()


COMPLETED = event('response.completed', response={'status': 'completed', 'usage': {
    'input_tokens': 7, 'output_tokens': 2, 'input_tokens_details': {'cached_tokens': 3}}})
ANSWER = [b'event: response.output_text.delta', event('response.output_text.delta', delta='Hel'),
          event('response.output_text.delta', delta='lo'), COMPLETED]


class Platform(Loopback):
    """The one address the type accepts, moved to the loopback server."""
    RECORDED = 'openai_models.json'
    KIND = OpenAIProvider
    MODEL = NANO
    EMBEDDER = EMBEDDER
    NAME = 'OpenAI'

    def locate(self):
        self.url = self.fixture.host + '/openai'
        moved = patch.object(OpenAIProvider, 'fixed_url', self.url)
        moved.start()
        self.addCleanup(moved.stop)
        self.server.lines = ANSWER

    def save_host(self):
        return self.storage.save_host(self.NAME, self.url, True, provider='openai_official',
                                      api_key='sk-openai-test', session_only=True)

    def body(self, model=NANO, **kwargs):
        return self.provider().request_body(model, USER, **kwargs)

    def chat(self, lines, model=NANO, messages=USER, **kwargs):
        self.server.lines = lines
        return list(self.provider().chat(model, messages, **kwargs))


class ModelTests(Platform, KeyChecks, unittest.TestCase):
    def test_one_list_is_split_by_what_each_model_does(self):
        provider = self.provider()
        listed = {model['id']: model for model in self.server.models['data']}
        chats = provider.list_models()
        self.assertEqual({request[0] for request in self.server.received}, {'/openai/v1/models'})
        names = [model['name'] for model in chats]
        self.assertEqual(len(names), 53)
        self.assertLessEqual({NANO, MINI41, LUNA, SOL, GPT5, LATEST, 'o3', 'gpt-5.3-codex', 'gpt-6-astra-healthcare',
                              'gpt-5.4-nano-2026-03-17'}, set(names))
        # Speech, transcription, realtime, moderation, and search are not chat models here.
        for left_out in ('tts-1', 'whisper-1', 'gpt-4o-mini-tts', 'gpt-4o-transcribe-diarize', 'gpt-audio',
                         'gpt-realtime-2.1-mini', 'gpt-live-1', 'omni-moderation-latest', 'gpt-5-search-api',
                         EMBEDDER, IMAGE):
            self.assertIn(left_out, listed)
            self.assertNotIn(left_out, names)
        self.assertEqual(chats[names.index(NANO)], {'name': NANO, 'digest': fingerprint(NANO, listed[NANO]['created'])})
        self.assertEqual([model['name'] for model in provider.list_embedding_models()],
                         ['text-embedding-3-small', 'text-embedding-ada-002', 'text-embedding-3-large'])
        self.assertEqual(provider.list_embedding_models()[0]['context_length'], 8191)
        self.assertEqual(provider.model_tag(EMBEDDER)['name'], EMBEDDER)
        self.assertEqual(provider.model_tag(NANO), chats[names.index(NANO)])
        self.assertIsNone(provider.model_tag(IMAGE))
        with self.assertRaisesRegex(ProviderError, 'no longer available'):
            provider.show_model('gone')
        with self.assertRaisesRegex(ProviderError, 'no longer available'):
            provider.show_model('whisper-1')
        with self.assertRaisesRegex(ProviderError, 'no longer available'):
            provider.embedding_context(NANO)
        self.assertEqual(provider.embedding_context(EMBEDDER), 8191)
        # A new release of the same name is another model.
        listed[NANO]['created'] += 1
        self.assertNotEqual(provider.model_tag(NANO)['digest'], chats[names.index(NANO)]['digest'])

    def test_names_are_read_without_their_date_variant_or_fine_tune(self):
        for name, base in (('gpt-5.4-nano-2026-03-17', NANO), ('gpt-6.2-astra-healthcare', 'gpt-6.2-astra'),
                           ('gpt-6-luna-healthcare-2026-12-01', LUNA), ('gpt-6-luna-2026-12-01-healthcare', LUNA),
                           ('ft:gpt-4.1-mini:acme::abc123', MINI41), (NANO, NANO)):
            self.assertEqual(base_name(name), base)
        self.assertEqual([kind(name) for name in ('ft:gpt-4.1-mini:acme::abc123', 'chatgpt-image-latest',
                                                  'text-embedding-ada-002', 'gpt-realtime', 'dall-e-3', 'whisper-1')],
                         ['chat', 'image', 'embedding', None, None, None])

    def test_details_come_from_the_table(self):
        show = self.provider().show_model
        self.assertEqual(show(MINI41), {
            'capabilities': ['completion', 'vision', 'documents', 'tools', 'web_search'],
            'supported_parameters': ['max_tokens', 'response_format', 'tools', 'temperature', 'top_p', 'logprobs'],
            'speeds': ['fast'], 'context_length': 1047576, 'max_completion_tokens': 32768,
            'shutdown_date': '2027-01-14'})
        self.assertEqual(show(SOL), {
            'capabilities': ['completion', 'vision', 'documents', 'tools', 'thinking', 'web_search'],
            'supported_parameters': ['max_tokens', 'response_format', 'tools', 'reasoning'],
            'thinking_levels': ['low', 'medium', 'high', 'max'], 'speeds': ['fast'], 'verbosities': ['low', 'medium', 'high'],
            'context_length': 1050000, 'max_completion_tokens': 128000})
        # A model with a shutdown date says so.
        self.assertEqual(show('o3-2025-04-16')['shutdown_date'], '2026-12-11')
        self.assertEqual(show(GPT5)['context_length'], 400000)
        for model in (NANO, LUNA, GPT5, LATEST):
            with self.subTest(model=model):
                details = show(model)
                self.assertEqual([supports(details, name) for name in ('vision', 'tools', 'thinking')], [True] * 3)
                self.assertTrue(generates(details))
        self.assertEqual(show(EMBEDDER), {'capabilities': ['embedding'], 'context_length': 8191})
        self.assertFalse(generates(show(EMBEDDER)))
        self.assertEqual(show(IMAGE)['capabilities'], ['image', 'vision'])
        # An image model's and an embedding model's day are said as a chat model's is.
        self.assertEqual(show('gpt-image-2')['shutdown_date'], '2027-02-10')
        self.assertNotIn('shutdown_date', show(IMAGE))
        self.assertEqual(platform.describe_embedding({'id': EMBEDDER, 'shutdown_date': '2027-06-01'})['shutdown_date'],
                         '2027-06-01')

    def test_the_newest_astra_and_the_healthcare_variants_take_what_their_row_says(self):
        details = platform.describe({'id': ASTRA})
        self.assertEqual(details['thinking_levels'], ['low', 'medium', 'high', 'max'])  # No way to stop.
        self.assertEqual(self.provider().model_capabilities(details).left_out, ('temperature', 'top_p', 'seed', 'stop'))
        self.assertEqual(self.body(ASTRA, thinking='max')['reasoning'], {'summary': 'auto', 'effort': 'max'})
        with self.assertRaisesRegex(ProviderError, 'Invalid thinking setting'):
            self.body(ASTRA, thinking=False)
        with self.assertRaisesRegex(ValueError, 'does not support: Temperature'):
            self.provider().check(WireOptions(options={'temperature': 0.5}), {'name': 'OpenAI'}, ASTRA, details)
        for base in ('gpt-6-astra', LUNA, 'gpt-6.1-sol', 'gpt-6.1-terra', 'gpt-6.2-astra', SOL, ASTRA):
            for ending in ('-healthcare', '-healthcare-2026-12-01', '-2026-12-01-healthcare'):
                with self.subTest(model=base + ending):
                    self.assertIn(base, platform.MODELS)
                    self.assertEqual(platform.describe({'id': base + ending}), platform.describe({'id': base}))

    def test_thinking_levels_follow_the_efforts_each_model_was_seen_to_take(self):
        show = self.provider().show_model
        expected = {NANO: [False, 'low', 'medium', 'high', 'max'],  # Max is its xhigh.
                    LUNA: [False, 'low', 'medium', 'high', 'max'],
                    SOL: ['low', 'medium', 'high', 'max'],  # No way to stop.
                    GPT5: ['low', 'medium', 'high'],  # Minimal is not offered.
                    'gpt-5-pro': ['high'], 'gpt-5.5-pro': ['medium', 'high', 'max'], LATEST: ['medium'],
                    'o3': ['low', 'medium', 'high'],
                    'gpt-6-astra-healthcare': ['low', 'medium', 'high', 'max']}
        for model, levels in expected.items():
            with self.subTest(model=model):
                self.assertEqual(show(model)['thinking_levels'], levels)
        self.assertNotIn('thinking_levels', show(MINI41))
        self.assertEqual(thinking_levels(('none', 'minimal', 'high')), [False, 'high'])

    def test_narrowing_leaves_out_what_a_model_refuses(self):
        provider = self.provider()

        def record(model):
            return provider.model_capabilities(provider.show_model(model))
        self.assertEqual(provider.capabilities.left_out, ('seed', 'stop'))
        for model in (NANO, MINI41, LUNA, SOL, GPT5):
            with self.subTest(model=model):
                self.assertLessEqual({'seed', 'stop'}, set(record(model).left_out))
        self.assertEqual(record(SOL).left_out, ('temperature', 'top_p', 'seed', 'stop'))
        self.assertFalse(record(SOL).logprobs)
        self.assertFalse(record(MINI41).thinking_levels or record(MINI41).thinking_text)
        self.assertTrue(record(MINI41).logprobs and record(NANO).logprobs and record(NANO).thinking_text)

    def test_sampling_on_a_reasoning_model_needs_thinking_off(self):
        provider, host = self.provider(), {'name': 'OpenAI'}

        def check(model, **wire):
            provider.check(WireOptions(**wire), host, model, provider.show_model(model))
        warm = {'options': {'temperature': 0.5}}
        for model, allowed in ((MINI41, (None, False)), (NANO, (None, False)), (LUNA, (False,))):
            for thinking in (None, False, 'low', 'max'):
                for wire in (warm, {'options': {'top_p': 0.5}}, {'logprobs': True}):
                    with self.subTest(model=model, thinking=thinking, wire=wire):
                        if model == MINI41 and thinking not in (None, False):
                            continue  # It does not think.
                        if thinking in allowed:
                            check(model, thinking=thinking, **wire)
                        else:
                            with self.assertRaisesRegex(ValueError, r'OpenAI \(.+\) takes Temperature, Top P, and '
                                                                    'logprobs only with thinking Off'):
                                check(model, thinking=thinking, **wire)
        # Where it never takes them, they are refused as any option a model lacks.
        with self.assertRaisesRegex(ValueError, 'does not support: Temperature'):
            check(SOL, thinking=False, **warm)
        with self.assertRaisesRegex(ValueError, 'does not support: Seed'):
            check(MINI41, options={'seed': 1})
        check(LUNA, thinking='max', options={'num_predict': 100})

    def test_request_is_a_responses_body_that_stores_nothing(self):
        body = self.body()
        self.assertEqual(body, {'model': NANO, 'input': [{'role': 'user', 'content': 'hello'}], 'stream': True,
                                'store': False, 'reasoning': {'summary': 'auto'},
                                'include': ['reasoning.encrypted_content']})
        self.assertNotIn('reasoning', self.body(MINI41))
        for model, setting, sent in ((NANO, False, 'none'), (NANO, 'low', 'low'), (NANO, 'max', 'xhigh'),
                                     (LUNA, 'max', 'max'), (SOL, 'high', 'high'), (LATEST, 'medium', 'medium')):
            with self.subTest(model=model, setting=setting):
                self.assertEqual(self.body(model, thinking=setting)['reasoning'], {'summary': 'auto', 'effort': sent})
        for model, refused in ((SOL, False), (GPT5, 'max'), (NANO, True), (NANO, 'xhigh'), (MINI41, 'low'),
                               (LATEST, 'low'), (NANO, 1)):
            with self.subTest(model=model, refused=refused), \
                    self.assertRaisesRegex(ProviderError, 'Invalid thinking setting'):
                self.body(model, thinking=refused)
        self.assertEqual(self.body(options={'temperature': 0.5, 'top_p': 0.9, 'num_predict': 64}),
                         dict(body, temperature=0.5, top_p=0.9, max_output_tokens=64))
        self.assertNotIn('max_output_tokens', self.body(options={'num_predict': -1}))
        with self.assertRaisesRegex(ProviderError, r'does not accept: seed, stop, keep_alive\.$'):
            self.body(options={'seed': 1, 'stop': ['x']}, keep_alive=60)
        self.assertEqual(self.body(format='json')['text'], {'format': {'type': 'json_object'}})
        self.assertEqual(self.body(format=SCHEMA)['text'], {'format': {
            'type': 'json_schema', 'name': 'response', 'schema': SCHEMA, 'strict': False}})
        with self.assertRaisesRegex(ProviderError, 'Invalid output format'):
            self.body(format='yaml')
        logprobs = self.body(MINI41, logprobs=True, top_logprobs=2)
        self.assertEqual((logprobs['include'], logprobs['top_logprobs']), (['message.output_text.logprobs'], 2))
        self.assertNotIn('top_logprobs', self.body(MINI41, logprobs=True))
        with self.assertRaisesRegex(ProviderError, 'between 0 and 20'):
            self.body(MINI41, logprobs=True, top_logprobs=21)
        # Strict mode would refuse a schema that leaves anything open, so it is off.
        self.assertEqual(self.body(tools=TOOLS)['tools'], [{'type': 'function', 'strict': False, 'name': 'lookup',
                                                            'parameters': TOOLS[0]['function']['parameters']}])
        with self.assertRaisesRegex(ProviderError, 'does not accept: file_search'):
            self.body(tools=[{'type': 'file_search'}])

    def test_history_becomes_input_items(self):
        history = [
            {'role': 'system', 'content': 'Be brief.'},
            {'role': 'user', 'content': 'Weather?', 'images': [PNG]},
            {'role': 'assistant', 'content': 'Checking.', 'tool_calls': [
                {'id': 'call_a', 'function': {'name': 'weather', 'arguments': {'city': 'Paris'}}},
                {'function': {'name': 'time', 'arguments': {}}}]},
            {'role': 'tool', 'content': 'Sunny', 'tool_name': 'weather'},
            {'role': 'tool', 'content': '12:00', 'tool_name': 'time'},
            {'role': 'assistant', 'content': ''},
            {'role': 'user', 'content': 'Thanks'}]
        self.assertEqual(input_items(history, images=[PNG]), [
            {'role': 'system', 'content': 'Be brief.'},
            {'role': 'user', 'content': [{'type': 'input_text', 'text': 'Weather?'},
                                         {'type': 'input_image', 'image_url': 'data:image/png;base64,' + PNG}]},
            {'role': 'assistant', 'content': 'Checking.'},
            {'type': 'function_call', 'call_id': 'call_a', 'name': 'weather', 'arguments': '{"city": "Paris"}'},
            {'type': 'function_call', 'call_id': 'call00001', 'name': 'time', 'arguments': '{}'},
            {'type': 'function_call_output', 'call_id': 'call_a', 'output': 'Sunny'},
            {'type': 'function_call_output', 'call_id': 'call00001', 'output': '12:00'},
            {'role': 'user', 'content': [{'type': 'input_text', 'text': 'Thanks'},
                                         {'type': 'input_image', 'image_url': 'data:image/png;base64,' + PNG}]}])

    def test_recorded_stream_with_a_reasoning_summary(self):
        chunks = self.chat(recorded_stream('think'), thinking='high')
        self.assertEqual(self.server.received[-1][0], '/openai/v1/responses')
        thinking = ''.join(chunk['message']['thinking'] for chunk in chunks)
        content = ''.join(chunk['message']['content'] for chunk in chunks)
        self.assertTrue(thinking.startswith('**'), thinking)
        self.assertIn('3', content)
        self.assertEqual({key: value for key, value in chunks[-1].items() if key != 'message'},
                         {'done': True, 'done_reason': 'stop', 'prompt_eval_count': 26, 'eval_count': 139,
                          'prompt_eval_cached_count': 0, 'prompt_eval_cache_write_count': 0,
                          'eval_reasoning_count': 103})
        self.assertNotIn('tool_calls', chunks[-1]['message'])
        # Its reasoning item, kept unread for the next request, before the text.
        part, phase = chunks[-1]['message']['carried']
        self.assertEqual((sorted(part), part['type']), (['type', 'value'], 'reasoning'))
        self.assertEqual(phase, {'value': json.dumps([['final_answer', len(content)]]), 'type': 'phase'})

    def test_summary_parts_are_paragraphs(self):
        part = event('response.reasoning_summary_part.added', item_id='rs', summary_index=0)
        lines = [part, event('response.reasoning_summary_text.delta', delta='One.'),
                 event('response.reasoning_summary_part.added', item_id='rs', summary_index=1),
                 event('response.reasoning_summary_text.delta', delta='Two.'), COMPLETED]
        self.assertEqual(''.join(chunk['message']['thinking'] for chunk in self.chat(lines)), 'One.\n\nTwo.')

    def test_recorded_stream_with_two_tool_calls(self):
        chunks = self.chat(recorded_stream('tool'), tools=TOOLS)
        last = chunks[-1]
        self.assertEqual((last['done'], last['done_reason']), (True, 'tool_calls'))
        self.assertEqual(last['message']['tool_calls'], [
            {'function': {'name': 'get_weather', 'arguments': {'city': 'Paris'}},
             'id': 'call_7fa957f5a641490fb69c9d74c19ef60e'},
            {'function': {'name': 'get_weather', 'arguments': {'city': 'Rome'}},
             'id': 'call_a4baa714963e4053a749dc70d9d58982'}])
        # Arguments built from deltas alone, where the item never says them whole.
        lines = [event('response.output_item.added', output_index=0,
                       item={'type': 'function_call', 'call_id': 'c1', 'name': 'lookup', 'arguments': ''}),
                 event('response.function_call_arguments.delta', output_index=0, delta='{"q": '),
                 event('response.function_call_arguments.delta', output_index=0, delta='"x"}'), COMPLETED]
        self.assertEqual(self.chat(lines)[-1]['message']['tool_calls'],
                         [{'function': {'name': 'lookup', 'arguments': {'q': 'x'}}, 'id': 'c1'}])

    def test_recorded_logprobs_and_a_response_cut_short(self):
        chunks = self.chat(recorded_stream('logprobs'), model=MINI41, logprobs=True, top_logprobs=2)
        tokens = [token for chunk in chunks for token in chunk.get('logprobs', [])]
        self.assertEqual(''.join(token['token'] for token in tokens),
                         ''.join(chunk['message']['content'] for chunk in chunks))
        self.assertEqual(len(tokens[0]['top_logprobs']), 2)
        cut = self.chat(recorded_stream('cut'), model=MINI41, options={'num_predict': 16})
        self.assertEqual((cut[-1]['done_reason'], cut[-1]['eval_count']), ('length', 16))

    def test_failures_in_the_stream_and_an_early_end(self):
        failed = event('response.failed', response={'status': 'failed', 'error': {
            'code': 'server_error', 'message': 'The model had an error.'}})
        for lines, message in (([event('response.output_text.delta', delta='Hi'), failed], 'The model had an error.'),
                               ([event('error', code='rate_limit_exceeded', message='Slow down.')], 'Slow down.'),
                               ([b'data: [1, 2]'], 'Invalid JSON')):
            with self.subTest(message=message), self.assertRaisesRegex(ProviderError, message):
                self.chat(lines)
        # Text that arrived is handed over; the missing end is left to the caller to report.
        chunks = self.chat([event('response.output_text.delta', delta='Hi')])
        self.assertEqual([chunk['message']['content'] for chunk in chunks], ['Hi'])
        self.assertNotIn('done', chunks[-1])

    def test_errors_in_openais_words_where_they_are_not_about_the_key(self):
        cases = ((403, {'message': 'Your organization must be verified to use the model `gpt-image-2`.',
                        'type': 'invalid_request_error', 'code': None}, 'must be verified'),
                 (429, {'message': 'You exceeded your current quota, please check your plan and billing details.',
                        'type': 'insufficient_quota', 'code': 'insufficient_quota'}, 'exceeded your current quota'),
                 (429, {'message': 'Rate limit reached for requests', 'type': 'requests',
                        'code': 'rate_limit_exceeded'}, 'usage or rate limit'),
                 (404, {'message': 'The model `gone` does not exist or you do not have access to it.',
                        'code': 'model_not_found'}, 'does not exist'))
        for status, error, says in cases:
            with self.subTest(status=status, says=says):
                self.server.status, self.server.body = status, json.dumps({'error': error}).encode()
                with self.assertRaisesRegex(ProviderError, says) as caught:
                    list(self.keyed().chat(NANO, USER))
                self.assertEqual(caught.exception.status, status)

    def test_embeddings_and_probe(self):
        provider = self.keyed()
        self.server.embeddings = vectors([0.25, 0.5], [1, 0], order=[1, 0])
        self.assertEqual(provider.embed(EMBEDDER, ['a', 'b'], dimensions=2), {'embeddings': [[0.25, 0.5], [1, 0]]})
        self.assertEqual(self.server.received[-1], ('/openai/v1/embeddings', {
            'model': EMBEDDER, 'input': ['a', 'b'], 'dimensions': 2}, 'Bearer sk-secret'))
        self.assertEqual(provider.probe(), 'Connected\nAvailable models: 53')
        self.assertEqual(self.server.received[-1], ('/openai/v1/models', None, 'Bearer sk-secret'))

    def test_only_the_fixed_address_is_accepted(self):
        elsewhere = OpenAIProvider(self.fixture.host)
        for call in self.calls(elsewhere) + (elsewhere.probe,):
            with self.assertRaisesRegex(ProviderError, 'OpenAI requires'):
                call()
        self.assertEqual(self.server.received, [])
        with self.assertRaisesRegex(ValueError, 'OpenAI requires'):
            OpenAIProvider.check_url(self.fixture.host)
        OpenAIProvider.check_url(self.url)


# The chat models OpenAI listed on 2026-12-20 (WP-291).
LISTED_2026_12_20 = (
    'chat-latest', 'gpt-4.1', 'gpt-4.1-2025-04-14', 'gpt-4.1-mini', 'gpt-4.1-mini-2025-04-14', 'gpt-4o',
    'gpt-4o-2024-08-06', 'gpt-4o-2024-11-20', 'gpt-4o-mini', 'gpt-4o-mini-2024-07-18', 'gpt-5.1', 'gpt-5.1-2025-11-13',
    'gpt-5.2', 'gpt-5.2-2025-12-11', 'gpt-5.2-pro', 'gpt-5.2-pro-2025-12-11', 'gpt-5.3-codex', 'gpt-5.4',
    'gpt-5.4-2026-03-05', 'gpt-5.4-mini', 'gpt-5.4-mini-2026-03-17', 'gpt-5.4-nano', 'gpt-5.4-nano-2026-03-17',
    'gpt-5.4-pro', 'gpt-5.4-pro-2026-03-05', 'gpt-5.5', 'gpt-5.5-2026-04-23', 'gpt-5.5-pro', 'gpt-5.5-pro-2026-04-23',
    'gpt-5.6-luna', 'gpt-5.6-sol', 'gpt-5.6-terra', 'gpt-6-astra', 'gpt-6-astra-healthcare', 'gpt-6-luna',
    'gpt-6-luna-healthcare', 'gpt-6-sol', 'gpt-6.1-sol', 'gpt-6.1-sol-healthcare', 'gpt-6.1-terra',
    'gpt-6.1-terra-healthcare', 'gpt-6.2-astra', 'gpt-6.2-astra-healthcare', 'gpt-6.2-sol', 'gpt-6.2-sol-healthcare',
    'gpt-6.3-astra', 'gpt-6.3-astra-healthcare')
# The table's rows before WP-291, which it keeps as they were.
EARLIER_LIMITS = {'gpt-4.1': (1047576, 32768), 'gpt-4.1-mini': (1047576, 32768), 'gpt-4.1-nano': (1047576, 32768),
                  'gpt-4o': (128000, 16384), 'gpt-4o-mini': (128000, 16384), 'o3': (200000, 100000),
                  'gpt-5': (400000, 128000), 'gpt-5-mini': (400000, 128000), 'gpt-5-nano': (400000, 128000),
                  'gpt-5-pro': (400000, 128000), 'gpt-5.1': (400000, 128000), 'gpt-5.2': (400000, 128000),
                  'gpt-5.2-pro': (400000, 128000), 'gpt-5.3-codex': (400000, 128000)}


class LimitTests(unittest.TestCase):
    """What the type knows of a chat model's context and most reply, with no request (WP-291)."""

    def figures(self, name):
        details = platform.describe({'id': name})
        self.assertEqual(platform.limits(name), {key: details[key] for key in ('context_length', 'max_completion_tokens')
                                                 if key in details})
        return details.get('context_length'), details.get('max_completion_tokens')

    def test_every_chat_model_listed_on_2026_12_20_and_in_the_recorded_list_has_a_known_context(self):
        self.assertEqual(len(LISTED_2026_12_20), 47)
        recorded = [model['id'] for model in json.loads((FIXTURES / 'openai_models.json').read_text())['data']]
        for name in (*LISTED_2026_12_20, *[name for name in recorded if kind(name) == 'chat']):
            with self.subTest(model=name):
                self.assertEqual(kind(name), 'chat')
                context, most = self.figures(name)
                self.assertTrue(type(context) is int and context > 0 and type(most) is int and most > 0)

    def test_the_figures_of_each_family_a_snapshot_and_a_healthcare_variant(self):
        for name, expected in (('gpt-5.4', (1050000, 128000)), ('gpt-5.5-pro', (1050000, 128000)),
                               ('gpt-5.4-mini', (400000, 128000)), ('gpt-5.4-nano', (400000, 128000)),
                               ('gpt-5.6-cyber', (400000, 128000)), ('gpt-5.6-terra-pro', (1050000, 128000)),
                               ('gpt-6-astra', (1050000, 128000)), ('gpt-6-sol-pro', (1050000, 128000)),
                               ('gpt-6.1-terra', (1050000, 128000)), ('gpt-6.2-sol', (1050000, 128000)),
                               ('gpt-6.2-astra-pro', (1050000, 128000)), ('gpt-6.3-astra', (1050000, 128000)),
                               ('gpt-5.4-nano-2026-03-17', (400000, 128000)),
                               ('gpt-6.1-sol-healthcare', (1050000, 128000)),
                               ('ft:gpt-5.4-mini:acme::abc123', (400000, 128000))):
            with self.subTest(model=name):
                self.assertEqual(self.figures(name), expected)
                self.assertIn(base_name(name), platform.LIMITS)

    def test_a_chat_model_no_table_names_takes_the_default_and_others_are_as_before(self):
        self.assertEqual(platform.DEFAULT_LIMITS, (400000, 128000))
        for name in ('gpt-7-nova', LATEST, 'gpt-7-nova-2027-01-01'):
            with self.subTest(model=name):
                self.assertNotIn(base_name(name), platform.LIMITS)
                self.assertEqual(self.figures(name), platform.DEFAULT_LIMITS)
        self.assertEqual(platform.describe_embedding({'id': EMBEDDER}),
                         {'capabilities': ['embedding'], 'context_length': 8191})
        self.assertNotIn('context_length', platform.describe_image({'id': IMAGE}))
        for name in (EMBEDDER, IMAGE, 'whisper-1'):
            with self.subTest(model=name):
                self.assertEqual(platform.limits(name), {})

    def test_the_earlier_rows_are_unchanged(self):
        self.assertEqual({name: platform.LIMITS[name] for name in EARLIER_LIMITS}, EARLIER_LIMITS)


REFUSED ={'error': {'code': 'invalid_encrypted_content', 'type': 'invalid_request_error', 'param': None, 'message': (
    'The encrypted content for item rs_test_1 could not be verified. Reason: Encrypted content could not be '
    'decrypted or parsed.')}}
CALL = {'id': 'call_test_c1', 'function': {'name': 'get_weather', 'arguments': {'city': 'Oslo'}}}


def reasoning(value):
    """A reasoning item as it is sent back."""
    return {'type': 'reasoning', 'encrypted_content': value, 'summary': []}


def reasoned(encrypted, output_index=0):
    """A reasoning item's end, as the stream gives it."""
    item = {'type': 'reasoning', 'id': 'rs_test_x', 'summary': [], 'content': []}
    if encrypted is not ...:
        item['encrypted_content'] = encrypted
    return event('response.output_item.done', output_index=output_index, item=item)


def carried_history(*more):
    """A reply that reasoned and called, its result, a reply that reasoned and said, and the user's next words."""
    return [USER[0], {'role': 'assistant', 'content': '', 'tool_calls': [CALL],
                      'carried': [{'value': 'enc-1', 'type': 'reasoning', 'call': 0}]},
            {'role': 'tool', 'content': '4 degrees, snow', 'tool_call_id': 'call_test_c1'},
            {'role': 'assistant', 'content': 'Snow in Oslo.', 'carried': [{'value': 'enc-2', 'type': 'reasoning'}]},
            {'role': 'user', 'content': 'And tomorrow?'}, *more]


SENT = [{'role': 'user', 'content': 'hello'}, reasoning('enc-1'),
        {'type': 'function_call', 'call_id': 'call_test_c1', 'name': 'get_weather', 'arguments': '{"city": "Oslo"}'},
        {'type': 'function_call_output', 'call_id': 'call_test_c1', 'output': '4 degrees, snow'},
        reasoning('enc-2'), {'role': 'assistant', 'content': 'Snow in Oslo.'},
        {'role': 'user', 'content': 'And tomorrow?'}]


class Refusing(Handler):
    """The loopback server, answering a request for a response with the next of `replies` while any is left."""
    def do_POST(self):
        server = self.server
        if not (self.path.endswith('/responses') and server.replies):
            return super().do_POST()
        raw = self.rfile.read(int(self.headers.get('Content-Length', 0)))
        server.received.append((self.path, json.loads(raw) if raw else None, self.headers.get('Authorization')))
        status, body = server.replies.pop(0)
        payload = json.dumps(body).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


class CarriedTests(Platform, unittest.TestCase):
    """A reasoning model's encrypted reasoning, asked for, kept unread on the reply's last chunk with its place, and
    sent back at that place; a request refused for an item it carried is sent once more without any (WP-250)."""

    def setUp(self):
        super().setUp()
        self.server.RequestHandlerClass = Refusing
        self.server.replies = []
        forget_refused()
        self.addCleanup(forget_refused)

    def sent(self):
        return [body for path, body, _key in self.server.received if path.endswith('/responses')]

    def test_a_reply_s_reasoning_is_carried_with_the_place_of_its_call_or_before_its_text(self):
        chunks = self.chat(recorded_stream('carry_call'), tools=TOOLS)
        last = chunks[-1]
        self.assertEqual(last['message']['tool_calls'], [CALL])
        # The item's end holds the content to keep; the one it began with is not it.
        self.assertEqual(last['message']['carried'], [{'value': 'enc-c-2', 'type': 'reasoning', 'call': 0}])
        thinking = ''.join(chunk['message']['thinking'] for chunk in chunks)
        self.assertTrue(thinking.startswith('**'), thinking)
        self.assertNotIn('enc-c', thinking)
        self.assertEqual({key: last[key] for key in ('done_reason', 'eval_count', 'eval_reasoning_count')},
                         {'done_reason': 'tool_calls', 'eval_count': 44, 'eval_reasoning_count': 23})
        chunks = self.chat(recorded_stream('carry_text'))
        last, content = chunks[-1], ''.join(chunk['message']['content'] for chunk in chunks)
        self.assertEqual(last['message']['carried'], [
            {'value': 'enc-t-2', 'type': 'reasoning'},
            {'value': json.dumps([['final_answer', len(content)]]), 'type': 'phase'}])
        self.assertEqual((last['eval_count'], last['eval_reasoning_count'], last['prompt_eval_count']), (41, 26, 22))
        # Between a text and a call, and two before one call: each with the call it came before.
        lines = [reasoned('a', 0), event('response.output_item.added', output_index=1, item={
            'type': 'message', 'role': 'assistant', 'content': []}), event('response.output_text.delta', delta='Hm.'),
                 reasoned('b', 2), reasoned('c', 3),
                 event('response.output_item.added', output_index=4, item={
                     'type': 'function_call', 'call_id': 'c1', 'name': 'lookup', 'arguments': ''}),
                 event('response.function_call_arguments.delta', output_index=4, delta='{}'),
                 reasoned('d', 5), event('response.output_item.done', output_index=6, item={
                     'type': 'function_call', 'call_id': 'c2', 'name': 'lookup', 'arguments': '{}'}), COMPLETED]
        last = self.chat(lines)[-1]
        self.assertEqual([part.get('call') for part in last['message']['carried']], [None, 0, 0, 1])
        self.assertEqual([part['value'] for part in last['message']['carried']], ['a', 'b', 'c', 'd'])
        # A reply that ended early carries nothing.
        chunks = self.chat([reasoned('a'), event('response.output_text.delta', delta='Hi')])
        self.assertEqual([chunk['message'] for chunk in chunks], [{'content': 'Hi', 'thinking': ''}])

    def test_an_item_with_no_encrypted_content_is_not_carried(self):
        for encrypted in ('', None, ..., 7):
            with self.subTest(encrypted=encrypted):
                last = self.chat([reasoned(encrypted), event('response.output_text.delta', delta='Hi'), COMPLETED])[-1]
                self.assertNotIn('carried', last['message'])
        # Its beginning is not its end: only an item done is kept.
        began = event('response.output_item.added', output_index=0, item={'type': 'reasoning',
                                                                           'encrypted_content': 'early'})
        self.assertNotIn('carried', self.chat([began, COMPLETED])[-1]['message'])

    def test_the_next_request_holds_each_item_before_its_call_or_its_text(self):
        self.chat(ANSWER, messages=carried_history())
        self.assertEqual(self.sent()[-1]['input'], SENT)
        self.assertEqual(input_items(carried_history()), SENT)
        self.assertEqual(input_items(carried_history(), carry=False),
                         [item for item in SENT if item.get('type') != 'reasoning'])
        # A text sent as parts, two calls with one item each, one whose call is not there before the first call, and
        # one of no call before the text.
        reply = {'role': 'assistant', 'content': 'Let me look.', 'images': [PNG],
                 'tool_calls': [CALL, dict(CALL, id='call_test_c2')],
                 'carried': [{'value': 'one', 'type': 'reasoning', 'call': 1}, {'value': 'lost', 'call': 9},
                             {'value': 'zero', 'call': 0}, {'value': 'text'}, {'value': ''}, {'value': None},
                             {'value': 'odd', 'call': '0'}]}
        made = input_items([USER[0], reply])
        self.assertEqual([item.get('type', item.get('role')) if item.get('type') != 'reasoning'
                          else item['encrypted_content'] for item in made],
                         ['user', 'text', 'assistant', 'lost', 'odd', 'zero', 'function_call', 'one', 'function_call'])
        self.assertEqual(made[2]['content'][0], {'type': 'output_text', 'text': 'Let me look.'})
        # A user's message never sends what it holds.
        self.assertEqual(input_items([dict(USER[0], carried=[{'value': 'x'}])]), USER)

    def test_a_model_that_does_not_reason_is_asked_for_none(self):
        self.assertEqual(self.body()['include'], ['reasoning.encrypted_content'])
        self.assertEqual(self.body(thinking=False)['include'], ['reasoning.encrypted_content'])
        self.assertNotIn('include', self.body(MINI41))
        self.assertEqual(self.body(MINI41, logprobs=True)['include'], ['message.output_text.logprobs'])
        self.assertEqual(self.body(thinking=False, logprobs=True)['include'],
                         ['message.output_text.logprobs', 'reasoning.encrypted_content'])
        for model in (LUNA, SOL, GPT5, LATEST, 'o3', 'some-new-model'):
            with self.subTest(model=model):
                self.assertEqual(self.body(model)['include'], ['reasoning.encrypted_content'])

    def test_a_change_of_model_host_or_type_sends_none(self):
        caps = OpenAIProvider.capabilities
        made = {'provider': 'openai_official', 'hostId': 'host', 'model': NANO, 'summarised': True}
        history = carried_history()
        for message in history:
            for part in message.get('carried', ()):
                part.update(made)
        given = carried_for(history, caps, 'host', 'openai_official', NANO)
        self.assertEqual(input_items(given), SENT)  # also from before a summary
        for host, made_by, model in (('other', 'openai_official', NANO), ('host', 'openai', NANO),
                                     ('host', 'openai_official', MINI41), ('host', 'openai_official', 'gpt-5.4-mini')):
            with self.subTest(host=host, kind=made_by, model=model):
                given = carried_for(history, caps, host, made_by, model)
                self.assertFalse(any('carried' in message for message in given))
                self.chat(ANSWER, model=model, messages=given)
                self.assertNotIn('reasoning', [item.get('type') for item in self.sent()[-1]['input']])

    def test_a_request_refused_for_an_item_is_sent_once_more_without_any(self):
        self.server.replies = [(400, REFUSED)]
        chunks = self.chat(ANSWER, messages=carried_history(), tools=TOOLS)
        first, second = self.sent()
        self.assertEqual(first['input'], SENT)
        self.assertEqual(second, dict(first, input=[item for item in SENT if item.get('type') != 'reasoning']))
        self.assertEqual(second['include'], ['reasoning.encrypted_content'])  # this reply's own is still asked for
        self.assertEqual((''.join(chunk['message']['content'] for chunk in chunks), chunks[-1]['reasoning_resent_count']),
                         ('Hello', 1))
        # Not carried again while the application runs: the next request of the same history is sent once, without.
        self.server.received.clear()
        last = self.chat(ANSWER, messages=carried_history())[-1]
        sent, = self.sent()
        self.assertNotIn('reasoning', [item.get('type') for item in sent['input']])
        self.assertNotIn('reasoning_resent_count', last)
        self.assertTrue(refused_before('enc-1') and refused_before('enc-2'))
        # A part made later is carried as any other.
        self.server.received.clear()
        self.chat(ANSWER, messages=carried_history({'role': 'assistant', 'content': 'Rain.', 'carried': [
            {'value': 'enc-3'}]}, {'role': 'user', 'content': 'Thanks'}))
        self.assertEqual([item for item in self.sent()[-1]['input'] if item.get('type') == 'reasoning'],
                         [reasoning('enc-3')])

    def test_no_resend_but_for_that_refusal_of_a_request_that_carried(self):
        # Refused again after the resend: its error, and no third request.
        self.server.replies = [(400, REFUSED), (400, REFUSED)]
        with self.assertRaisesRegex(ProviderError, 'could not be verified') as caught:
            self.chat(ANSWER, messages=carried_history())
        self.assertEqual((caught.exception.status, caught.exception.kind, len(self.sent())), (400, STATUS, 2))
        other = {'error': {'code': 'missing_required_parameter', 'type': 'invalid_request_error', 'param':
                           'input[1].summary', 'message': "Missing required parameter: 'input[1].summary'."}}
        for replies, messages, says in (([(400, other)], carried_history(), 'Missing required parameter'),
                                        ([(400, REFUSED)], USER, 'could not be verified'),  # nothing carried
                                        ([(429, dict(REFUSED, error=dict(REFUSED['error'], code='rate_limit_exceeded')))],
                                         carried_history(), 'usage or rate limit')):
            with self.subTest(says=says):
                forget_refused()
                self.server.received.clear()
                self.server.replies = list(replies)
                with self.assertRaisesRegex(ProviderError, says):
                    self.chat(ANSWER, messages=messages)
                self.assertEqual(len(self.sent()), 1)
                self.assertFalse(refused_before('enc-1'))
        # The same code in the stream after bytes came: the request was taken, and is not sent again.
        self.server.received.clear()
        lines = [event('response.output_text.delta', delta='Hi'),
                 event('error', code='invalid_encrypted_content', message='Could not be verified.')]
        with self.assertRaisesRegex(ProviderError, 'Could not be verified'):
            self.chat(lines, messages=carried_history())
        self.assertEqual(len(self.sent()), 1)
        self.assertFalse(refused_before('enc-1'))

    def test_the_reasoning_tokens_in_the_usage(self):
        for details, expected in (({'reasoning_tokens': 9}, 9), ({'reasoning_tokens': 0}, 0), ({}, None),
                                  ({'reasoning_tokens': '9'}, None), (None, None)):
            with self.subTest(details=details):
                usage = {'input_tokens': 7, 'output_tokens': 12}
                if details is not None:
                    usage['output_tokens_details'] = details
                last = self.chat([event('response.completed', response={'status': 'completed', 'usage': usage})])[-1]
                self.assertEqual((last['eval_count'], last.get('eval_reasoning_count')), (12, expected))

    def test_the_tokens_written_to_the_cache_and_what_they_cost(self):
        priced = {'pricing': {'prompt': '0.000001', 'completion': '0', 'input_cache_read': '0.0000001',
                              'input_cache_write': '0.00000125'}}
        for written, expected, cost in ((0, 0, 0.0009 + 0.00001), (400, 400, 0.0005 + 0.00001 + 0.0005),
                                        (..., None, 0.00091), ('400', None, 0.00091), (True, None, 0.00091),
                                        (-1, None, 0.00091)):
            with self.subTest(written=written):
                details = {'cached_tokens': 100, **({} if written is ... else {'cache_write_tokens': written})}
                last = self.chat([event('response.completed', response={'status': 'completed', 'usage': {
                    'input_tokens': 1000, 'output_tokens': 2, 'input_tokens_details': details}})])[-1]
                self.assertEqual((last['prompt_eval_count'], last['prompt_eval_cached_count'],
                                  last.get('prompt_eval_cache_write_count')), (1000, 100, expected))
                self.assertAlmostEqual(reply_cost(priced, usage_of('openai_official', NANO, last), last), cost)

    def test_the_fixtures_hold_no_id_and_no_encrypted_content_of_openai_s(self):
        for name in ('carry_call', 'carry_text'):
            raw = (FIXTURES / f'openai_responses_{name}.txt').read_text()
            self.assertEqual(re.findall(r'\b(?:rs|fc|call|msg|resp)_[0-9a-f]{8,}', raw), [], name)
            self.assertNotIn('gAAAA', raw)
            self.assertEqual(set(re.findall(r'"encrypted_content":"([^"]*)"', raw)),
                             {f'enc-{name[6]}-1', f'enc-{name[6]}-2'})


class DeclarationTests(unittest.TestCase):
    def test_class_declares_what_the_host_editor_and_panel_read(self):
        cls, caps = OpenAIProvider, OpenAIProvider.capabilities
        self.assertEqual((cls.kind, cls.label, cls.default_name, cls.name_example, cls.url_example, cls.fixed_url),
                         ('openai_official', 'OpenAI', 'OpenAI', 'OpenAI', '', URL))
        self.assertEqual(URL, 'https://api.openai.com')
        self.assertEqual((cls.requires_key, cls.key_optional), (True, False))
        self.assertEqual(cls.key_url, 'https://platform.openai.com/api-keys')
        for endpoint in ('/responses', '/models', '/embeddings', '/images/generations'):
            self.assertEqual(cls(URL)._address(endpoint), 'https://api.openai.com/v1' + endpoint)
        offered = {name for name, value in vars(caps).items() if value is True}
        self.assertEqual(offered, {'embeddings', 'thinking_levels', 'structured_output', 'tools', 'logprobs',
                                   'thinking_text', 'image_generation', 'image_references', 'decisions',
                                   'decision_images', 'carries_reasoning', 'carries_past_summary', 'web_search',
                                   'documents', 'exact_count'})
        self.assertEqual((caps.options_notice, caps.left_out), ('', ('seed', 'stop')))
        self.assertIs(PROVIDERS['openai_official'], cls)
        self.assertEqual(list(PROVIDERS).index('openai_official'), list(PROVIDERS).index('vercel') + 1)

    @unittest.skipUnless(Gdk.Display.get_default(), 'GTK smoke tests require a display')
    def test_host_editor_fixes_the_address_and_demands_a_key(self):
        dialog = HostEditDialog(host_types())
        model = dialog.provider_dropdown.get_model()
        index = list(PROVIDERS).index('openai_official')
        self.assertEqual(model.get_string(index), 'OpenAI')
        dialog.provider_dropdown.set_selected(index)
        self.assertEqual((dialog.hostname_entry.get_text(), dialog.name_entry.get_text()), (URL, 'OpenAI'))
        self.assertFalse(dialog.hostname_entry.get_editable())
        self.assertEqual((dialog.key_box.get_visible(), dialog.key_link.get_visible(), dialog.key_link.get_uri()),
                         (True, True, OpenAIProvider.key_url))
        self.assertFalse(dialog.get_response_enabled('save'))
        dialog.api_key_entry.set_text('sk-openai-test')
        self.assertTrue(dialog.get_response_enabled('save'))


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK smoke tests require a display')
class HostTests(Platform, HostFixture, unittest.TestCase):
    def send(self, tab, text):
        self.server.lines = ANSWER
        tab.chat_input.entry.set_text(text)
        tab.chat_input.entry.emit('activate')  # Enter
        pump_until(lambda: tab.sending is None and tab.request is None and self.runtime.engine.idle
                   and self.storage.writer.idle)
        return self.server.received[-1]

    def test_host_needs_a_key_and_the_fixed_address(self):
        with self.assertRaises(CredentialError):
            self.storage.save_host('Keyless', self.url, provider='openai_official')
        with self.assertRaisesRegex(ValueError, 'OpenAI requires'):
            self.storage.save_host('Elsewhere', self.fixture.host, provider='openai_official',
                                   api_key='sk-openai-test', session_only=True)

    def test_composer_and_panel_show_what_the_table_says(self):
        tab = self.make_tab(NANO)
        self.assertEqual(self.server.received[0], ('/openai/v1/models', None, 'Bearer sk-openai-test'))
        self.assertEqual(self.shown(tab.chat_input), (True, True, '', True, [None, False, 'low', 'medium', 'high',
                                                                             'max']))
        self.assertTrue(tab.chat_input.document_support)
        panel = tab.options_panel

        def lacking():
            return {name for name, (label, hint) in panel.field_hints.items()
                    if not getattr(panel, name).get_parent().get_sensitive() and label.get_text() == MODEL_HINT}
        self.assertLessEqual({'seed_entry'}, lacking())
        self.assertNotIn('temperature_entry', lacking())
        self.assertEqual(self.shown(self.select(tab, SOL))[4], [None, 'low', 'medium', 'high', 'max'])
        self.assertLessEqual({'temperature_entry', 'top_p_entry', 'seed_entry'}, lacking())
        self.assertEqual(self.shown(self.select(tab, MINI41))[4], [None])

    def test_tab_sends_a_responses_request_with_the_effort(self):
        tab = self.make_tab(NANO)
        composer = tab.chat_input
        composer.thinking_dropdown.set_selected(composer._thinking_values.index('max'))
        path, body, authorization = self.send(tab, 'hello')
        self.assertEqual((path, authorization), ('/openai/v1/responses', 'Bearer sk-openai-test'))
        self.assertEqual((body['model'], body['reasoning'], body['store']),
                         (NANO, {'summary': 'auto', 'effort': 'xhigh'}, False))
        self.assertEqual(body['input'][-1], {'role': 'user', 'content': 'hello'})
        # The answer streamed back is shown, and the history sent next holds it.
        body = self.send(tab, 'again')[1]
        self.assertEqual(body['input'][-2:], [{'role': 'assistant', 'content': 'Hello'},
                                              {'role': 'user', 'content': 'again'}])
