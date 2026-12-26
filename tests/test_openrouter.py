"""The OpenRouter host type against a loopback server that answers with a recorded catalog."""
import json
import os
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from gi.repository import Gdk
from pdf_kit import TWO_PAGES, encoded, pdf
from src.credentials import CredentialError
from src.host_manager import HostEditDialog
from src.providers import PROVIDERS, OpenRouterProvider, ProviderError, supports
from src.providers import openrouter
from src.providers.openai import cache_marked, fingerprint
from src.providers.openrouter import thinking_levels
from test_lmstudio import SCHEMA, HostFixture, KeyChecks, Loopback
from test_openai import DONE, USER, Handler, event, vectors
from test_ui import pump_until
from host_kit import host_types

PNG = 'iVBORw0KGgoAAAAAAAAAAAAAAAAAAAAA'
TEXT, VISION, EFFORTS = 'inference-net/schematron-v2-turbo', 'mistralai/pixtral-large-2502', 'thinkingmachines/inkling-2-mini'
MANDATORY, ALWAYS, SWITCH = 'google/gemini-4-neon', 'liquid/lfm-3-1.7b', 'tencent/hy4-flash'
AUDIO, ROUTER, FREE = 'google/lyria-3-pro-preview', 'openrouter/auto', 'nvidia/nemotron-3.5-lightning:free'
LISTED = [TEXT, VISION, EFFORTS, MANDATORY, ALWAYS, SWITCH, AUDIO, ROUTER, FREE]
COHERE, NEMOTRON, VOYAGE, BGE = ('cohere/embed-5-fast', 'nvidia/nemotron-3.5-embed-1b:free',
                                 'mongodb/voyage-4-lite', 'baai/bge-m3')
EMBEDDERS = [COHERE, NEMOTRON, VOYAGE, BGE]


class Catalog(Loopback):
    """The one address the type accepts, moved to the loopback server."""
    RECORDED = 'openrouter_models.json'
    EMBEDDERS = 'openrouter_embeddings.json'
    KIND = OpenRouterProvider
    MODEL = EFFORTS
    EMBEDDER = NEMOTRON
    NAME = 'Router'

    def locate(self):
        self.url = self.fixture.host + '/api'
        moved = patch.object(OpenRouterProvider, 'fixed_url', self.url)
        moved.start()
        self.addCleanup(moved.stop)

    def save_host(self):
        return self.storage.save_host(self.NAME, self.url, True, provider='openrouter',
                                      api_key='sk-or-test', session_only=True)

    def embedder(self, name):
        return next(model for model in self.server.embedders['data'] if model['id'] == name)


class ModelTests(Catalog, KeyChecks, unittest.TestCase):
    def test_list_is_read_without_a_key_and_holds_models_that_answer_in_text(self):
        models = self.provider().list_models()
        self.assertEqual(self.server.received[-1], ('/api/v1/models', None, None))
        self.assertEqual([model['name'] for model in models], LISTED)
        self.assertEqual(models[2], {
            'name': EFFORTS, 'digest': fingerprint('thinkingmachines/inkling-2-mini-20261120'),
            'pricing': self.entry(EFFORTS)['pricing']})
        # Text beside another kind of output is still a chat model; no text is not.
        self.assertEqual(self.entry(AUDIO)['architecture']['output_modalities'], ['text', 'audio'])
        self.entry(AUDIO)['architecture']['output_modalities'] = ['audio']
        self.entry(VISION)['architecture']['output_modalities'] = ['image']
        self.assertEqual([model['name'] for model in self.provider().list_models()],
                         [name for name in LISTED if name not in (AUDIO, VISION)])
        with self.assertRaisesRegex(ProviderError, 'no longer available'):
            self.provider().show_model(VISION)
        self.assertEqual(self.provider().probe(), 'Connected\nAvailable models: 7')

    def test_details_are_a_complete_capability_list(self):
        show = self.provider().show_model
        text = show(TEXT)
        self.assertEqual(text, {'capabilities': ['completion'], 'reasoning': None, 'context_length': 128000,
                                'max_completion_tokens': 8192,
                                'supported_parameters': self.entry(TEXT)['supported_parameters'],
                                'pricing': {'prompt': '0.00000003', 'completion': '0.00000015',
                                            'input_cache_read': '0.00000003'}})
        self.assertEqual([supports(text, name) for name in ('vision', 'tools', 'thinking')], [False] * 3)
        self.assertEqual(show(VISION)['capabilities'], ['completion', 'vision'])
        efforts = show(EFFORTS)
        self.assertEqual(efforts['capabilities'], ['completion', 'vision', 'tools', 'thinking'])
        self.assertEqual(efforts['thinking_levels'], [False, 'low', 'medium', 'high', 'max'])
        # Phase 3b narrows the options from these two, so they arrive as the catalog gave them.
        self.assertEqual(efforts['reasoning'], {'mandatory': False, 'default_enabled': True, 'default_effort': 'high',
                                                'supported_efforts': ['max', 'high', 'medium', 'low', 'minimal', 'none']})
        self.assertIn('top_k', efforts['supported_parameters'])
        self.assertNotIn('top_k', show(MANDATORY)['supported_parameters'])
        router = show(ROUTER)
        self.assertEqual((router['context_length'], 'max_completion_tokens' in router), (2000000, False))

    def test_thinking_levels_for_each_kind_of_model(self):
        show = self.provider().show_model
        expected = {TEXT: None, VISION: None, AUDIO: None,
                    EFFORTS: [False, 'low', 'medium', 'high', 'max'],
                    MANDATORY: ['low', 'medium', 'high', 'max'],  # Its highest effort is xhigh.
                    ALWAYS: [True], SWITCH: [False, True],
                    ROUTER: [False, True]}  # No reasoning object, but it lists the parameter.
        for model, levels in expected.items():
            with self.subTest(model=model):
                details = show(model)
                self.assertEqual(details.get('thinking_levels'), levels)
                self.assertEqual('thinking' in details['capabilities'], levels is not None)
        for reasoning, levels in (
                ({'mandatory': True, 'supported_efforts': ['high', 'minimal', 'none']}, ['high']),
                ({'mandatory': False, 'supported_efforts': ['xhigh', 'max', 'minimal']}, ['max']),
                ({'mandatory': False, 'supported_efforts': None}, [False, 'low', 'medium', 'high', 'max']),
                ({'mandatory': True, 'supported_efforts': None}, ['low', 'medium', 'high', 'max']),
                ({'mandatory': False, 'supported_efforts': []}, [])):
            with self.subTest(reasoning=reasoning):
                self.assertEqual(thinking_levels(reasoning, []), levels)
        self.assertIsNone(thinking_levels(None, ['temperature']))
        self.assertEqual(thinking_levels(None, ['reasoning_effort']), [False, True])

    def test_fingerprint_is_the_permanent_slug(self):
        def digests():
            return {model['name']: model.get('digest') for model in self.provider().list_models()}
        first = digests()
        self.assertEqual(first, digests())
        self.assertEqual(len(set(first.values())), len(LISTED))
        self.entry(TEXT).update(context_length=1, name='Renamed', supported_parameters=[])
        self.assertEqual(first, digests())
        self.entry(TEXT)['canonical_slug'] += '-v2'
        changed = digests()
        self.assertNotEqual(changed[TEXT], first[TEXT])
        self.assertEqual(changed[VISION], first[VISION])
        del self.entry(TEXT)['canonical_slug']
        self.assertNotIn('digest', self.provider().list_models()[0])

    def test_embedding_models_come_from_their_own_list(self):
        provider = self.provider()
        models = provider.list_embedding_models()
        self.assertEqual(self.server.received, [('/api/v1/embeddings/models', None, None)])
        self.assertEqual([model['name'] for model in models], EMBEDDERS)
        # It takes images as well as text, so it sees them.
        self.assertEqual(models[1], {'name': NEMOTRON, 'digest': fingerprint('nvidia/nemotron-3.5-embed-1b-20261021'),
                                     'context_length': 32768, 'capabilities': ['embedding', 'vision']})
        # The model list is as it was: neither list holds a model of the other.
        self.assertEqual([model['name'] for model in provider.list_models()], LISTED)
        self.assertEqual(self.server.received[-1][0], '/api/v1/models')
        self.embedder(BGE).update(context_length=None, canonical_slug='')
        self.assertEqual(provider.list_embedding_models()[3], {'name': BGE, 'capabilities': ['embedding']})
        self.server.embedders = {'error': {'message': 'Catalog unavailable'}}
        with self.assertRaisesRegex(ProviderError, '^Catalog unavailable$'):
            provider.list_embedding_models()
        self.server.embedders = {'data': None}
        with self.assertRaisesRegex(ProviderError, 'did not return a model list'):
            provider.list_embedding_models()

    def test_a_chat_or_embedding_model_is_found_with_its_fingerprint(self):
        provider = self.provider()
        self.assertEqual(provider.model_tag(NEMOTRON), provider.list_embedding_models()[1])
        self.assertEqual(provider.model_tag(COHERE)['digest'], fingerprint('cohere/embed-5-fast-20261029'))
        self.assertEqual(provider.model_tag(EFFORTS)['digest'], provider.list_models()[2]['digest'])
        self.assertEqual(provider.model_tag(FREE)['digest'], fingerprint(self.entry(FREE)['canonical_slug']))
        for unknown in ('gone', NEMOTRON.removesuffix(':free'), AUDIO + ':free'):
            with self.subTest(model=unknown):
                self.assertIsNone(provider.model_tag(unknown))
        # An embedding model is found without reading the long list.
        del self.server.received[:]
        provider.model_tag(VOYAGE)
        self.assertEqual([request[0] for request in self.server.received], ['/api/v1/embeddings/models'])
        before = provider.model_tag(VOYAGE)['digest']
        self.embedder(VOYAGE).update(context_length=1, name='Renamed', pricing={})
        self.assertEqual(provider.model_tag(VOYAGE)['digest'], before)
        self.embedder(VOYAGE)['canonical_slug'] += '-v2'
        self.assertNotEqual(provider.model_tag(VOYAGE)['digest'], before)
        self.assertEqual(provider.model_tag(COHERE)['digest'], fingerprint('cohere/embed-5-fast-20261029'))

    def test_embedding_context_and_details_come_from_the_embedding_list(self):
        provider = self.provider()
        self.assertEqual([provider.embedding_context(name) for name in EMBEDDERS], [128000, 32768, 32000, 8194])
        self.assertEqual({request[0] for request in self.server.received}, {'/api/v1/embeddings/models'})
        for unknown in ('gone', EFFORTS):
            with self.subTest(model=unknown), self.assertRaisesRegex(ProviderError, 'no longer available'):
                provider.embedding_context(unknown)
        free = provider.show_model(NEMOTRON)
        self.assertEqual(free, {'capabilities': ['embedding', 'vision'], 'context_length': 32768,
                                'pricing': {'prompt': '0', 'completion': '0'}})
        self.assertEqual([supports(free, name) for name in ('embedding', 'completion', 'tools')], [True, False, False])
        self.assertEqual(provider.show_model(COHERE), {
            'capabilities': ['embedding', 'vision'], 'context_length': 128000,
            'pricing': {'prompt': '0.00000008', 'completion': '0', 'image_token': '0.0000004'}})
        # It lists no parameters, so nothing about the host's options is narrowed by it; it reads no PDF.
        self.assertEqual(provider.model_capabilities(free), replace(provider.capabilities, documents=False))
        self.embedder(BGE).update(context_length='8194', pricing=None)
        self.assertEqual(provider.show_model(BGE), {'capabilities': ['embedding']})
        self.assertIsNone(provider.embedding_context(BGE))
        # A chat model is still described from the model list alone.
        del self.server.received[:]
        self.assertEqual(provider.show_model(TEXT)['capabilities'], ['completion'])
        self.assertEqual([request[0] for request in self.server.received], ['/api/v1/models'])
        with self.assertRaisesRegex(ProviderError, 'no longer available'):
            provider.show_model('gone')

    def test_embeddings_go_to_the_fixed_address_without_the_routing_rule_of_a_chat(self):
        self.server.embeddings = vectors([0.25, 0.5], [1, 0], order=[1, 0])
        self.assertEqual(self.keyed().embed(NEMOTRON, ['a', 'b'], dimensions=2), {'embeddings': [[0.25, 0.5], [1, 0]]})
        self.assertEqual(self.server.received[-1], ('/api/v1/embeddings', {
            'model': NEMOTRON, 'input': ['a', 'b'], 'dimensions': 2}, 'Bearer sk-secret'))
        with self.assertRaisesRegex(ProviderError, 'returned 2 dimensions where 8 were requested'):
            self.keyed().embed(NEMOTRON, ['a', 'b'], dimensions=8)
        with self.assertRaisesRegex(ProviderError, 'does not accept: keep_alive'):
            self.keyed().embed(NEMOTRON, 'a', keep_alive=0)
        self.server.status, self.server.body = 429, b'{"error": {"message": "Rate limit exceeded: free-models-per-day"}}'
        with self.assertRaisesRegex(ProviderError, 'usage or rate limit'):
            self.keyed().embed(NEMOTRON, 'a')
        self.server.status = 200
        with self.assertRaisesRegex(ProviderError, 'OpenRouter requires'):
            OpenRouterProvider('https://example.com/api').embed(NEMOTRON, 'a')

    def test_thinking_settings_are_sent_as_the_reasoning_object(self):
        self.assertFalse({'reasoning', 'reasoning_effort'} & set(self.body()))
        for setting, sent in ((False, {'effort': 'none'}), (True, {'enabled': True}), ('low', {'effort': 'low'}),
                              ('medium', {'effort': 'medium'}), ('high', {'effort': 'high'}), ('max', {'effort': 'max'})):
            with self.subTest(setting=setting):
                body = self.body(thinking=setting)
                self.assertEqual(body['reasoning'], sent)
                self.assertNotIn('reasoning_effort', body)
        for refused in ('none', 'xhigh', 'minimal', 1, 0, {'effort': 'high'}):
            with self.subTest(thinking=refused), self.assertRaisesRegex(ProviderError, 'Invalid thinking setting'):
                self.body(thinking=refused)

    def test_json_mode_and_sampling_extras(self):
        self.assertEqual(self.body(format='json')['response_format'], {'type': 'json_object'})
        self.assertEqual(self.body(format=SCHEMA)['response_format'],
                         {'type': 'json_schema', 'json_schema': {'name': 'response', 'schema': SCHEMA}})
        body = self.body(options={'top_k': 40, 'min_p': 0.05, 'num_predict': 64})
        self.assertEqual((body['top_k'], body['min_p'], body['max_tokens']), (40, 0.05, 64))
        with self.assertRaisesRegex(ProviderError, r'does not accept: num_ctx\.$'):
            self.body(options={'num_ctx': 4096})

    def test_chat_address_and_no_header_naming_the_application(self):
        headers = []

        class Recording(Handler):
            def do_POST(self):
                headers.append({name.lower() for name in self.headers.keys()})
                super().do_POST()
        self.server.RequestHandlerClass = Recording
        list(self.keyed().chat(EFFORTS, USER))
        self.assertEqual(self.server.received[-1][0], '/api/v1/chat/completions')
        self.assertIn('authorization', headers[-1])
        self.assertFalse({'http-referer', 'x-title'} & headers[-1])

    def test_only_the_fixed_address_is_accepted(self):
        elsewhere = OpenRouterProvider(self.fixture.host)
        for call in self.calls(elsewhere):
            with self.assertRaisesRegex(ProviderError, 'OpenRouter requires'):
                call()
        self.assertEqual(self.server.received, [])
        with self.assertRaisesRegex(ValueError, 'OpenRouter requires'):
            OpenRouterProvider.check_url(self.fixture.host)
        OpenRouterProvider.check_url(self.url)


class DeclarationTests(unittest.TestCase):
    def test_class_declares_what_the_host_editor_and_panel_read(self):
        cls, caps = OpenRouterProvider, OpenRouterProvider.capabilities
        self.assertEqual((cls.kind, cls.label, cls.default_name, cls.key_url, cls.fixed_url),
                         ('openrouter', 'OpenRouter', 'OpenRouter', 'https://openrouter.ai/keys', 'https://openrouter.ai/api'))
        self.assertEqual((cls.requires_key, cls.key_optional), (True, False))
        self.assertEqual(cls(cls.fixed_url)._address('/chat/completions'), 'https://openrouter.ai/api/v1/chat/completions')
        self.assertEqual(cls(cls.fixed_url)._address('/models'), 'https://openrouter.ai/api/v1/models')
        offered = {name for name, value in vars(caps).items() if value is True}
        self.assertEqual(offered, {'embeddings', 'thinking_levels', 'structured_output', 'tools', 'logprobs',
                                   'thinking_text', 'sampling_extras', 'decisions', 'decision_images',
                                   'decision_boxes', 'image_generation', 'image_references', 'image_embeddings',
                                   'documents', 'privacy_switches', 'price_ceiling', 'account'})
        self.assertEqual(cls(cls.fixed_url)._address('/embeddings/models'),
                         'https://openrouter.ai/api/v1/embeddings/models')
        self.assertEqual(caps.options_notice, '')
        self.assertIs(PROVIDERS['openrouter'], cls)

    @unittest.skipUnless(Gdk.Display.get_default(), 'GTK smoke tests require a display')
    def test_host_editor_fixes_the_address_and_demands_a_key(self):
        dialog = HostEditDialog(host_types())
        dialog.provider_dropdown.set_selected(list(PROVIDERS).index('openrouter'))
        self.assertEqual((dialog.hostname_entry.get_text(), dialog.name_entry.get_text()),
                         ('https://openrouter.ai/api', 'OpenRouter'))
        self.assertFalse(dialog.hostname_entry.get_editable())
        self.assertEqual((dialog.key_box.get_visible(), dialog.key_link.get_visible(), dialog.key_link.get_uri()),
                         (True, True, 'https://openrouter.ai/keys'))
        self.assertEqual(dialog.key_hint.get_text(), 'Stored securely in your desktop keyring.')
        self.assertFalse(dialog.remove_key_check.get_visible())
        self.assertFalse(dialog.get_response_enabled('save'))
        dialog.api_key_entry.set_text('sk-or-test')
        self.assertTrue(dialog.get_response_enabled('save'))


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK smoke tests require a display')
class HostTests(Catalog, HostFixture, unittest.TestCase):
    def test_host_needs_a_key_and_the_fixed_address(self):
        with self.assertRaises(CredentialError):
            self.storage.save_host('Keyless', self.url, provider='openrouter')
        with self.assertRaisesRegex(ValueError, 'OpenRouter requires'):
            self.storage.save_host('Elsewhere', self.fixture.host, provider='openrouter',
                                   api_key='sk-or-test', session_only=True)

    def test_composer_shows_what_the_catalog_says(self):
        tab = self.make_tab(TEXT)
        self.assertEqual(self.server.received[0], ('/api/v1/models', None, 'Bearer sk-or-test'))
        # The summary beside the selector says what the model lacks; the notice is for what stops a send.
        without = ''
        self.assertEqual(self.shown(tab.chat_input), (False, False, without, True, [None]))
        self.assertEqual(tab.chat_input.attach_button.get_tooltip_text(), 'Attach a PDF')
        self.assertFalse(tab.chat_input.thinking_dropdown.get_sensitive())
        self.assertFalse(tab.options_panel.provider_notice.get_visible())
        for model, shown in ((VISION, (True, False, '', True, [None])),
                             (EFFORTS, (True, True, '', True, [None, False, 'low', 'medium', 'high', 'max'])),
                             (MANDATORY, (True, True, '', True, [None, 'low', 'medium', 'high', 'max'])),
                             (ALWAYS, (False, True, without, True, [None, True])),
                             (SWITCH, (True, True, '', True, [None, False, True])),
                             (ROUTER, (True, True, '', True, [None, False, True]))):
            with self.subTest(model=model):
                self.assertEqual(self.shown(self.select(tab, model)), shown)

    def test_the_composer_takes_a_pdf_for_every_model_as_text_for_one_that_lists_no_files(self):
        tab = self.make_tab(TEXT)
        path = os.path.join(self.temp.name, 'birds.pdf')
        Path(path).write_bytes(TWO_PAGES)
        composer = tab.chat_input
        for model in (TEXT, EFFORTS):
            with self.subTest(model=model):
                self.select(tab, model)
                self.assertFalse(composer.document_support)
                composer.import_images([path])
                pump_until(lambda: composer.document_tokens() and not composer.pending_imports)
                self.assertEqual(composer.get_images(), [encoded()])
                composer.restore_images([])
        self.select(tab, MANDATORY)
        self.assertTrue(composer.document_support)
        composer.import_images([path])
        pump_until(lambda: composer.document_pages() == {encoded(): 2} and not composer.pending_imports)
        self.assertEqual(composer.document_tokens(), {})
        body = self.send(tab, 'What colour is the heron?')[1]
        self.assertEqual([part['type'] for part in body['messages'][-1]['content']], ['file', 'text'])
        self.assertNotIn('birds', json.dumps(body))

    def test_tab_sends_the_key_and_the_reasoning_object(self):
        tab = self.make_tab(TEXT)
        composer = self.select(tab, EFFORTS)
        composer.thinking_dropdown.set_selected(composer._thinking_values.index('max'))
        path, body, authorization = self.send(tab, 'hello')
        self.assertEqual((path, authorization), ('/api/v1/chat/completions', 'Bearer sk-or-test'))
        self.assertEqual((body['model'], body['reasoning']), (EFFORTS, {'effort': 'max'}))
        composer = self.select(tab, ALWAYS)
        # Max is not a level of this model, so the control went back to the model's default.
        self.assertNotIn('reasoning', self.send(tab, 'again')[1])
        composer.thinking_dropdown.set_selected(1)
        self.assertEqual(self.send(tab, 'think')[1]['reasoning'], {'enabled': True})

    def test_what_a_model_lacks_is_refused_for_a_shared_setting(self):
        for check in (self.prepare, self.validate):
            with self.subTest(check=check.__name__):
                with self.assertRaisesRegex(ValueError, 'support the selected thinking option'):
                    check(self.targets(EFFORTS, TEXT), thinking='high')
                check(self.targets(EFFORTS, TEXT), thinking=False)
                # A model that must think is never told not to.
                with self.assertRaisesRegex(ValueError, 'thinking level is incompatible'):
                    check(self.targets(EFFORTS, MANDATORY), thinking=False)
                with self.assertRaisesRegex(ValueError, 'thinking level is incompatible'):
                    check(self.targets(EFFORTS, SWITCH), thinking='high')
                check(self.targets(EFFORTS, MANDATORY), thinking='max')
        with self.assertRaisesRegex(ValueError, 'must support the shared images'):
            self.prepare(self.targets(VISION, TEXT), images=[PNG])
        self.prepare(self.targets(SWITCH, EFFORTS), images=[PNG], options={'top_k': 5}, format='json')


class PricingTests(Catalog, unittest.TestCase):
    def test_prices_arrive_as_the_catalog_gave_them(self):
        show = self.provider().show_model
        self.assertEqual(show(EFFORTS)['pricing'], {'prompt': '0.000000075', 'completion': '0.0000003',
                                                    'input_cache_read': '0.000000015'})
        self.assertEqual(show(FREE)['pricing'], {'prompt': '0', 'completion': '0'})
        self.assertEqual(show(ROUTER)['pricing'], {'prompt': '-1', 'completion': '-1'})
        self.assertEqual(show(MANDATORY)['pricing'], self.entry(MANDATORY)['pricing'])
        # Prices at another size of prompt are a list, not a price, and are left out with anything else that is not text.
        self.entry(TEXT)['pricing'].update(overrides=[{'min_prompt_tokens': 272000, 'prompt': '0.000016'}],
                                           request=0.5, image=None)
        self.assertEqual(set(show(TEXT)['pricing']), {'prompt', 'completion', 'input_cache_read'})
        for absent in (None, [], {}, {'overrides': []}):
            with self.subTest(pricing=absent):
                self.entry(TEXT)['pricing'] = absent
                self.assertNotIn('pricing', show(TEXT))


MARK = {'type': 'ephemeral'}
SYSTEM = {'role': 'system', 'content': 'Be brief.'}
CALLS = [{'role': 'assistant', 'content': '', 'tool_calls': [
    {'id': 'toolu_1', 'function': {'name': 'ls', 'arguments': {}}}]},
    {'role': 'tool', 'content': 'alpha.txt\nbeta.txt', 'tool_call_id': 'toolu_1'}]
TOOLS = [{'type': 'function', 'function': {'name': 'ls', 'description': 'List the files of the folder.',
                                           'parameters': {'type': 'object', 'properties': {}}}}]
# The usage of the second request of a marked loop on Haiku 5.5 through the service, as kept (WP-242, `c1.py`).
KEPT_USAGE = {'prompt_tokens': 2821, 'completion_tokens': 50, 'total_tokens': 2871, 'cost': 0.00005914,
              'is_byok': False, 'prompt_tokens_details': {'cached_tokens': 2769, 'cache_write_tokens': 50,
                                                          'audio_tokens': 0, 'video_tokens': 0},
              'cost_details': {'upstream_inference_cost': 0.00005914, 'upstream_inference_prompt_cost': 0.00003414,
                               'upstream_inference_completions_cost': 0.000025},
              'completion_tokens_details': {'reasoning_tokens': 0, 'image_tokens': 0, 'audio_tokens': 0}}


class CacheTests(Catalog, unittest.TestCase):
    """A prompt cache's markers on a text part, for Anthropic's models alone, and the count of what was
    written to a cache (WP-251)."""
    MARKED = ('anthropic/claude-haiku-5.5', '~anthropic/claude-haiku-latest', 'anthropic/claude-fable-5')
    PLAIN = ('openai/gpt-5.4-nano', 'mistralai/mistral-5-nano', 'nvidia/nemotron-3-nano-30b-a3b', 'test', VISION,
             'google/gemma-4-31b', 'anthropic', 'x/anthropic/claude', '~~anthropic/claude', '',
             # A Gemini model caches by itself; a marker that moves makes it write everything again (measured).
             'google/gemini-3.1-flash-lite', MANDATORY, '~google/gemini-flash-latest')

    def unmarked(self, model, messages, **kwargs):
        with patch.object(openrouter.OpenRouterProvider, 'caches', lambda provider, model: False):
            return self.provider().request_body(model, messages, **kwargs)

    def test_the_constant_and_the_models_it_names(self):
        self.assertEqual(openrouter.CACHE_MARKED, ('anthropic/',))
        provider = self.provider()
        for model in self.MARKED:
            with self.subTest(model=model):
                self.assertIs(provider.caches(model), True)
        for model in self.PLAIN:
            with self.subTest(model=model):
                self.assertIs(provider.caches(model), False)

    def test_the_system_message_and_a_last_user_message(self):
        for model in self.MARKED:
            with self.subTest(model=model):
                body = self.provider().request_body(model, [SYSTEM] + USER, tools=TOOLS)
                self.assertEqual(body['messages'], [
                    {'role': 'system', 'content': [{'type': 'text', 'text': 'Be brief.', 'cache_control': MARK}]},
                    {'role': 'user', 'content': [{'type': 'text', 'text': 'hello', 'cache_control': MARK}]}])
                # Nothing else changes: no field at the top of the request, the tools as they were.
                plain = self.unmarked(model, [SYSTEM] + USER, tools=TOOLS)
                self.assertEqual(dict(body, messages=plain['messages']), plain)
                self.assertEqual(list(body), list(plain))
                self.assertEqual(json.dumps(body).count('cache_control'), 2)

    def test_a_last_tool_message_as_the_kept_request_sent_it(self):
        body = self.provider().request_body(self.MARKED[0], [SYSTEM] + USER + CALLS, tools=TOOLS)
        self.assertEqual(body['messages'][1:], [
            {'role': 'user', 'content': 'hello'},  # an earlier message as it was
            {'role': 'assistant', 'content': '', 'tool_calls': [
                {'id': 'toolu_1', 'type': 'function', 'function': {'name': 'ls', 'arguments': '{}'}}]},
            {'role': 'tool', 'content': [{'type': 'text', 'text': 'alpha.txt\nbeta.txt', 'cache_control': MARK}],
             'tool_call_id': 'toolu_1'}])

    def test_a_last_message_whose_content_is_a_list_and_an_empty_text(self):
        model = self.MARKED[0]
        body = self.provider().request_body(model, [SYSTEM, {'role': 'user', 'content': 'Look.', 'images': [PNG]}])
        self.assertEqual(body['messages'][-1]['content'], [
            {'type': 'text', 'text': 'Look.', 'cache_control': MARK},
            {'type': 'image_url', 'image_url': {'url': 'data:image/png;base64,' + PNG}}])
        # The last text part that is not empty, where the list has one; none where it has none.
        given = {'role': 'user', 'content': [{'type': 'text', 'text': 'A'}, {'type': 'text', 'text': ' '},
                                             {'type': 'image_url', 'image_url': {'url': 'u'}}]}
        self.assertEqual(cache_marked({'messages': [given]})['messages'][0]['content'][0],
                         {'type': 'text', 'text': 'A', 'cache_control': MARK})
        self.assertEqual(given['content'][0], {'type': 'text', 'text': 'A'})  # what was given is not changed
        for last in ({'role': 'user', 'content': ''}, {'role': 'user', 'content': '  '},
                     {'role': 'user', 'content': '', 'images': [PNG]}, {'role': 'assistant', 'content': ''}):
            with self.subTest(last=last):
                body = self.provider().request_body(model, [SYSTEM, last])
                self.assertEqual(body['messages'][1], self.unmarked(model, [SYSTEM, last])['messages'][1])
                self.assertEqual(json.dumps(body).count('cache_control'), 1)
        # No system prompt: only the history's marker. A history of the system prompt alone: one.
        body = self.provider().request_body(model, USER)
        self.assertEqual(body['messages'], [{'role': 'user', 'content': [{'type': 'text', 'text': 'hello',
                                                                          'cache_control': MARK}]}])
        self.assertEqual(json.dumps(self.provider().request_body(model, [SYSTEM])).count('cache_control'), 1)

    def test_a_loop_s_second_request_sends_the_first_s_messages_and_moves_the_history_s_marker(self):
        first = self.provider().request_body(self.MARKED[0], [SYSTEM] + USER, tools=TOOLS)
        second = self.provider().request_body(self.MARKED[0], [SYSTEM] + USER + CALLS, tools=TOOLS)

        def unmarked(message):
            content = message['content']
            if isinstance(content, list):
                content = [{key: value for key, value in part.items() if key != 'cache_control'} for part in content]
                if len(content) == 1 and content[0]['type'] == 'text':
                    content = content[0]['text']  # a string made a part to be marked: the same text as sent
            return dict(message, content=content)
        self.assertEqual([unmarked(message) for message in second['messages'][:2]],
                         [unmarked(message) for message in first['messages']])
        # The system's marker where it was; the history's on the new last message, none on the one it was on.
        self.assertEqual(second['messages'][0], first['messages'][0])
        self.assertEqual(second['messages'][1], {'role': 'user', 'content': 'hello'})
        self.assertIn('cache_control', json.dumps(first['messages'][1]))
        self.assertEqual(second['messages'][-1]['content'][-1]['cache_control'], MARK)
        self.assertEqual(json.dumps(second).count('cache_control'), 2)
        self.assertEqual((second['tools'], len(second['messages'])), (first['tools'], 4))

    def test_a_model_that_takes_none_is_sent_the_body_it_was_byte_for_byte(self):
        for model in self.PLAIN:
            for messages in ([SYSTEM] + USER, [SYSTEM] + USER + CALLS, USER):
                with self.subTest(model=model, messages=len(messages)):
                    body = self.provider().request_body(model, messages, tools=TOOLS, thinking='high')
                    self.assertEqual(json.dumps(body), json.dumps(self.unmarked(model, messages, tools=TOOLS,
                                                                                thinking='high')))
                    self.assertNotIn('cache_control', json.dumps(body))

    def test_the_written_count_from_the_kept_usage(self):
        self.server.lines = [event({'role': 'assistant', 'content': 'OK'}), event({}, 'stop'),
                             event(usage=KEPT_USAGE), DONE]
        last = list(self.provider().chat(self.MARKED[0], [SYSTEM] + USER))[-1]
        self.assertEqual((last['prompt_eval_count'], last['prompt_eval_cached_count'],
                          last['prompt_eval_cache_write_count'], last['cost']), (2821, 2769, 50, 0.00005914))
        sent = self.server.received[-1][1]
        self.assertEqual(sent['messages'][0]['content'][0]['cache_control'], MARK)
        # A zero is a figure, as the cached count's zero is.
        self.server.lines = [event({}, 'stop'), event(usage={'prompt_tokens': 9, 'completion_tokens': 1,
                                                              'prompt_tokens_details': {'cached_tokens': 0,
                                                                                        'cache_write_tokens': 0}}),
                             DONE]
        last = list(self.provider().chat(self.MARKED[0], USER))[-1]
        self.assertEqual((last['prompt_eval_cached_count'], last['prompt_eval_cache_write_count']), (0, 0))


class DocumentTests(Catalog, unittest.TestCase):
    """A PDF through the service (WP-320): who reads one, by the list, and the body that holds one."""
    # The one engine that is never charged; no other is ever named.
    ENGINE = [{'id': 'file-parser', 'pdf': {'engine': 'native'}}]
    DOCUMENT = {'data': encoded(), 'pages': 2}

    def part(self, data=TWO_PAGES):
        return {'type': 'file', 'file': {'filename': 'document.pdf',
                                         'file_data': 'data:application/pdf;base64,' + encoded(data)}}

    def asked(self, *messages, model=MANDATORY):
        return self.provider().request_body(model, list(messages))

    def test_a_model_whose_entry_lists_files_reads_one_and_no_other_does(self):
        provider = self.provider()
        for model in LISTED:
            with self.subTest(model=model):
                details = provider.show_model(model)
                reads = model in (MANDATORY, ROUTER)
                self.assertIs('file' in self.entry(model)['architecture']['input_modalities'], reads)
                self.assertIs(supports(details, 'documents'), reads)
                self.assertIs(provider.model_capabilities(details).documents, reads)
        self.entry(MANDATORY)['architecture'] = None
        self.assertIs(supports(provider.show_model(MANDATORY), 'documents'), False)
        # No embedding or decision model, whatever its entry lists.
        files = {'id': 'x', 'architecture': {'input_modalities': ['text', 'file']}}
        for details in (openrouter.describe_embedding(files), openrouter.describe_decision(files),
                        openrouter.describe_image(files), None, {}):
            with self.subTest(details=details):
                self.assertFalse(provider.model_capabilities(details).documents)

    def test_the_part_before_the_text_and_the_images(self):
        user = {'role': 'user', 'content': 'Q', 'documents': [self.DOCUMENT]}
        text, picture = {'type': 'text', 'text': 'Q'}, {'type': 'image_url', 'image_url': {
            'url': 'data:image/png;base64,' + PNG}}
        other = pdf('One page.')
        for message, content in ((user, [self.part(), text]), (dict(user, content=''), [self.part()]),
                                 (dict(user, images=[PNG]), [self.part(), text, picture]),
                                 (dict(user, documents=[{'data': encoded(other), 'pages': 1}, self.DOCUMENT]),
                                  [self.part(other), self.part(), text])):
            with self.subTest(content=[part['type'] for part in content]):
                body = self.asked(message)
                self.assertEqual(body['messages'], [{'role': 'user', 'content': content}])
                self.assertEqual((body['plugins'], body['provider']), (self.ENGINE, {'require_parameters': True}))
        # One of an earlier turn stays with its own message, and is sent again.
        later = self.asked(user, {'role': 'assistant', 'content': 'A'}, {'role': 'user', 'content': 'And?'})
        self.assertEqual(later['messages'], [{'role': 'user', 'content': [self.part(), text]},
                                             {'role': 'assistant', 'content': 'A'}, {'role': 'user', 'content': 'And?'}])
        self.assertEqual(later['plugins'], self.ENGINE)
        # A cache's marker goes on the text, never on the file.
        marked = self.asked(user, model='anthropic/claude-haiku-5.5')
        self.assertEqual(marked['messages'][0]['content'], [self.part(), dict(text, cache_control=MARK)])

    def test_a_request_with_no_pdf_is_the_same_bytes_as_before(self):
        history = [SYSTEM, {'role': 'user', 'content': 'Look', 'images': [PNG], 'documents': []},
                   {'role': 'assistant', 'content': 'Seen.'}, {'role': 'user', 'content': 'Then?'}]
        self.assertEqual(json.dumps(self.asked(*history)), (
            '{"model": "' + MANDATORY + '", "messages": [{"role": "system", "content": "Be brief."}, '
            '{"role": "user", "content": [{"type": "text", "text": "Look"}, {"type": "image_url", "image_url": '
            '{"url": "data:image/png;base64,' + PNG + '"}}]}, {"role": "assistant", "content": "Seen."}, '
            '{"role": "user", "content": "Then?"}], "stream": true, "stream_options": {"include_usage": true}, "provider": {"require_parameters": true}}'))


if __name__ == '__main__':
    unittest.main()
