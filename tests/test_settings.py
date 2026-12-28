"""Typed request settings: what is sent, what is only kept, and what is stored."""
import json
import unittest
from dataclasses import replace


from src.knowledge import DEFAULT_RAG
from src.providers.registry import PROVIDERS
from src.records import ModelTarget, RequestSettings, ViewState, WireOptions
from src.sending import ComposerInput
from src import chat_run, generate_run

SCHEMA = {'type': 'object'}
TOOLS = [{'type': 'function', 'function': {'name': 'lookup', 'parameters': {'type': 'object'}}}]

# A chat's options exactly as the old chat saved them before the settings were typed, as a chat's export gives them.
CHAT_OPTIONS = dict(
    temperature=0.2, num_ctx=4096, stop=['END'], thinking_val='high', logprobs=True, top_logprobs=3,
    show_stats=False, output_mode='schema', schema_text='{"type": "object"}', keep_alive=300,
    tools_enabled=True, tools_text='tools source', knowledge=dict(DEFAULT_RAG, enabled=False))
# The settings those options are of.
CHAT_SETTINGS = RequestSettings(None, WireOptions(options={'temperature': 0.2, 'num_ctx': 4096, 'stop': ['END']},
                                                  thinking='high', logprobs=True, top_logprobs=3, keep_alive=300),
                                ViewState(show_stats=False, output_mode='schema', schema_text='{"type": "object"}',
                                          tools_enabled=True, tools_text='tools source',
                                          knowledge=dict(DEFAULT_RAG, enabled=False)))


def chat_settings(unsent=None, extra=None):
    """`CHAT_SETTINGS` holding values not sent, or keys this version does not know."""
    return replace(CHAT_SETTINGS, view=replace(CHAT_SETTINGS.view, unsent=unsent or {}, extra=extra or {}))

# A comparison target's settings as prepare_run stored them.
COMPARISON_TARGET = dict(
    output_mode='schema', schema_text='{"type": "object"}', format=SCHEMA, keep_alive=300, tools=TOOLS,
    tools_enabled=True, tools_text='tools source', options={'num_ctx': 2048}, system='Be brief.',
    thinking=True, logprobs=True, top_logprobs=2, show_stats=False,
    knowledge=dict(DEFAULT_RAG, enabled=False), query_override='rewritten',
    draft_settings={'panel': {'fields': {}}, 'model': None}, host='http://localhost:11434',
    host_id='host-id', model='one', endpoint='chat')

# A model-conversation participant as validate_participants stored it.
PARTICIPANT = dict(
    host_id='host-id', model='one', system='You are A.', options={'temperature': 0.5}, thinking=None,
    keep_alive=None, logprobs=False, top_logprobs=None, show_stats=True, host='http://localhost:11434',
    endpoint='chat', format=None, tools=None)

FUTURE = {'future_option': {'nested': [1, 2]}}

# What a panel held for a host that took none of it, as OptionsPanel.get_unsent gives it.
UNSENT = dict(top_k='40', min_p='0.05', num_ctx='8192', keep_alive=300, output_mode='schema',
              tools_enabled=True, logprobs=True, top_logprobs='3', seed='7', stop='END, STOP')

# Anything a provider is sent besides the wire options, and the names those take, for each API.
ENVELOPE = {'model', 'messages', 'prompt', 'stream', 'images'}
WIRE_NAMES = {'options', 'system', 'think', 'format', 'keep_alive', 'tools', 'logprobs', 'top_logprobs'}
OPENAI_ENVELOPE = {'model', 'messages', 'stream', 'stream_options'}
OPENAI_WIRE_NAMES = {'temperature', 'max_tokens', 'reasoning_effort', 'response_format', 'tools', 'logprobs',
                     'top_logprobs'}


class RecordingTransport:
    """Stands in for Transport and keeps each request body instead of sending it."""
    def __init__(self):
        self.bodies = []

    def stream_lines(self, url, data, timeout=300, cancellable=None, decode=None, **hooks):
        self.bodies.append(data())
        if decode is None:
            yield {'message': {'content': 'ok'}, 'response': 'ok', 'done': True}
        else:
            yield decode(b'data: {"choices": [{"delta": {"content": "ok"}, "finish_reason": "stop"}]}')
            # The end of a Responses API stream; a Chat Completions stream reads it as an event without choices.
            yield decode(b'data: {"type": "response.completed", "response": {}}')
            # The end of a Messages API stream, which the other types read as events they do not know.
            yield decode(b'data: {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {}}')
            yield decode(b'data: {"type": "message_stop"}')
            # The end of an Interactions API stream, which the other types read as an event they do not know.
            yield decode(b'data: {"event_type": "interaction.completed", "interaction": {"status": "completed"}}')

    stream_json = stream_lines

    def request(self, url, data=None, method='GET', timeout=10, cancellable=None, **hooks):
        # A model as Anthropic's list describes one, the only type that asks for it before a chat.
        return {'id': 'test', 'max_tokens': 64000, 'capabilities': {
            'thinking': {'types': {'adaptive': {'supported': True}, 'disabled': {'supported': True}}},
            'effort': {'high': {'supported': True}}, 'structured_outputs': {'supported': True}}}


class StoredSettingsTests(unittest.TestCase):
    def test_stored_forms_round_trip(self):
        for stored, sparse in ((COMPARISON_TARGET, False), (PARTICIPANT, True)):
            with self.subTest(sparse=sparse):
                settings = RequestSettings.from_stored(stored)
                self.assertEqual(settings.to_stored(sparse=sparse), stored)
                self.assertEqual(RequestSettings.from_stored(settings.to_stored()), settings)
        # A record from before the host name was kept loads without one and is written back unchanged.
        self.assertIsNone(RequestSettings.from_stored(PARTICIPANT).target.host_name)
        self.assertNotIn('host_name', RequestSettings.from_stored(COMPARISON_TARGET).to_stored())
        named = dict(COMPARISON_TARGET, host_name='Study box')
        settings = RequestSettings.from_stored(named)
        self.assertEqual(settings.target, ModelTarget('host-id', 'http://localhost:11434', 'one', 'Study box'))
        self.assertEqual(settings.to_stored(), named)
        self.assertEqual(settings.view.extra, {})
        self.assertEqual(CHAT_SETTINGS.to_chat_options(), CHAT_OPTIONS)
        # Records from before unsent values were kept have none, and gain no key for them.
        for stored in (COMPARISON_TARGET, PARTICIPANT):
            self.assertEqual(RequestSettings.from_stored(stored).view.unsent, {})

    def test_values_held_for_a_lacking_host_are_stored_apart_and_never_sent(self):
        settings = chat_settings(UNSENT, FUTURE)
        # What is sent is as it was without them.
        self.assertEqual(settings.to_chat_options(), dict(CHAT_OPTIONS, unsent=UNSENT, **FUTURE))
        self.assertEqual(settings.api_details(), CHAT_SETTINGS.api_details())
        # None is not written.
        self.assertNotIn('unsent', chat_settings({}).to_chat_options())
        for stored, sparse in ((COMPARISON_TARGET, False), (PARTICIPANT, True)):
            flat = RequestSettings.from_stored(dict(stored, unsent=UNSENT))
            self.assertEqual(flat.view.unsent, UNSENT)
            self.assertEqual(flat.to_stored(sparse=sparse), dict(stored, unsent=UNSENT))
            self.assertEqual(flat.api_details(), RequestSettings.from_stored(stored).api_details())
        composed = ComposerInput(host={'id': 'host-id'}, model='one', options={'seed': 1}, unsent=UNSENT)
        self.assertEqual(composed.settings('http://localhost:11434').view.unsent, UNSENT)
        self.assertEqual(composed.settings('http://localhost:11434').wire.options, {'seed': 1})

    def test_unknown_stored_keys_survive_and_are_never_sent(self):
        chat = chat_settings(extra=FUTURE)
        self.assertEqual(chat.to_chat_options(), dict(CHAT_OPTIONS, **FUTURE))
        self.assertNotIn('future_option', json.dumps(chat.api_details()))
        flat = RequestSettings.from_stored(dict(COMPARISON_TARGET, **FUTURE))
        self.assertEqual(flat.to_stored(), dict(COMPARISON_TARGET, **FUTURE))
        self.assertNotIn('future_option', json.dumps(flat.api_details()))

    def test_stored_records_with_missing_or_null_keys_load_with_defaults(self):
        settings = RequestSettings.from_stored(dict(model='test', host='http://localhost:11434', options=None,
                                                    knowledge=None, tools_text=None))
        self.assertEqual(settings.wire, WireOptions())
        self.assertEqual(settings.view, ViewState())
        self.assertEqual(settings.target, ModelTarget(None, 'http://localhost:11434', 'test'))

    def test_details_are_the_destination_and_wire_options_only(self):
        details = RequestSettings.from_stored(COMPARISON_TARGET).api_details()
        self.assertEqual(set(details), {'host', 'host_id', 'host_name', 'model', 'endpoint'}
                         # A model's fallbacks are looked up for each request and are no part of what a response records.
                         | {f for f in WireOptions.__dataclass_fields__} - {'speed', 'verbosity', 'fallbacks'})
        self.assertEqual(details['format'], SCHEMA)
        self.assertEqual(details['host'], 'http://localhost:11434')
        self.assertEqual((details['host_id'], details['host_name']), ('host-id', None))
        named = RequestSettings.from_stored(dict(COMPARISON_TARGET, host_name='Study box')).api_details()
        self.assertEqual(named['host_name'], 'Study box')

    def test_composer_values_are_sorted_once_and_copied(self):
        knowledge, options = dict(DEFAULT_RAG, enabled=True), {'seed': 1}
        input = ComposerInput(host={'id': 'host-id'}, model='one', options=options, knowledge=knowledge,
                              request=dict(format=SCHEMA, tools=TOOLS, keep_alive=5, output_mode='schema',
                                           schema_text='source', tools_enabled=True, tools_text='tools'),
                              show_stats=False, query_override='query')
        settings = input.settings('http://localhost:11434', 'chat', extra=FUTURE)
        knowledge['enabled'] = False
        options['seed'] = 2
        self.assertEqual(settings.wire, WireOptions(options={'seed': 1}, format=SCHEMA, tools=TOOLS, keep_alive=5))
        self.assertEqual(settings.view, ViewState(
            show_stats=False, output_mode='schema', schema_text='source', tools_enabled=True, tools_text='tools',
            knowledge=dict(DEFAULT_RAG, enabled=True), query_override='query', extra=FUTURE))
        self.assertEqual(settings.target, ModelTarget('host-id', 'http://localhost:11434', 'one'))
        named = replace(input, host={'id': 'host-id', 'name': 'Study box'}).settings('http://localhost:11434')
        self.assertEqual(named.target.host_name, 'Study box')

    def test_capabilities_name_what_a_provider_cannot_be_sent(self):
        from src.providers import Capabilities, OllamaCloudProvider, OllamaProvider
        wire = WireOptions(options=dict(temperature=0.5, top_k=5, min_p=0.1, num_ctx=4096, seed=1, stop=['x']),
                           system='Be brief.', thinking='high', format=SCHEMA, keep_alive=60, tools=TOOLS,
                           logprobs=True, top_logprobs=2)
        self.assertEqual(OllamaProvider.capabilities.unsupported(wire), [])
        self.assertEqual(OllamaCloudProvider.capabilities.unsupported(wire), ['Structured output', 'Model Retention'])
        self.assertEqual(Capabilities().unsupported(wire), [
            'Top K', 'Min P', 'Context size (tokens)', 'Structured output', 'Model Retention', 'Tool Calling',
            'Return token probabilities (logprobs)'])
        self.assertEqual(Capabilities().unsupported(WireOptions(options=dict(temperature=0.5, seed=1), system='x')), [])
        with self.assertRaisesRegex(ValueError, '^Mine does not support: Top K, Min P.$'):
            Capabilities(context_size=True).require(WireOptions(options=dict(top_k=1, min_p=0, num_ctx=1)),
                                                    dict(name='Mine'))
        OllamaProvider.capabilities.require(wire, dict(name='Local'))

    def test_request_bodies_hold_only_wire_options(self):
        view = ViewState(output_mode='schema', schema_text='VIEW-schema', tools_enabled=True,
                         tools_text='VIEW-tools', knowledge={'note': 'VIEW-knowledge'},
                         query_override='VIEW-query', draft_settings={'note': 'VIEW-draft'},
                         extra={'VIEW-key': 'VIEW-extra'})
        wire = WireOptions(options={'temperature': 0.5, 'num_predict': 64}, system='Be brief.', thinking=True,
                           format=SCHEMA, keep_alive=60, tools=TOOLS, logprobs=True, top_logprobs=2)
        ollama = dict(kinds=('chat', 'generate'), wire=wire, names=ENVELOPE | WIRE_NAMES,
                      sent=dict(options=wire.options, think=True, logprobs=True, top_logprobs=2))
        # Each provider is sent what its capabilities take, under its own API's names.
        openai = dict(
            kinds=('chat',), wire=replace(wire, thinking='high', keep_alive=None),
            names=OPENAI_ENVELOPE | OPENAI_WIRE_NAMES,
            sent=dict(temperature=0.5, max_tokens=64, reasoning_effort='high', tools=TOOLS, logprobs=True,
                      top_logprobs=2, response_format={'type': 'json_schema', 'json_schema': {
                          'name': 'response', 'schema': SCHEMA}}))
        # The named types also take Top K and Min P, and every thinking setting in their own form.
        extras = replace(wire, keep_alive=None, options=dict(wire.options, top_k=5, min_p=0.1))
        lmstudio = dict(openai, wire=extras, names=openai['names'] | {'top_k', 'min_p'},
                        sent=dict(openai['sent'], top_k=5, min_p=0.1, reasoning_effort='medium'))
        # It also names how the service may route, so no upstream leaves out an option sent.
        openrouter = dict(lmstudio, names=lmstudio['names'] - {'reasoning_effort'} | {'reasoning', 'provider'},
                          sent=dict(lmstudio['sent'], reasoning={'enabled': True},
                                    provider={'require_parameters': True}))
        del openrouter['sent']['reasoning_effort']
        # The gateway takes the same reasoning object, with no routing rule, Top K, Min P, or logprobs.
        vercel = dict(openai, wire=replace(wire, keep_alive=None, logprobs=False, top_logprobs=None),
                      names=openai['names'] - {'reasoning_effort', 'logprobs', 'top_logprobs'} | {'reasoning'},
                      sent=dict(temperature=0.5, max_tokens=64, reasoning={'enabled': True}, tools=TOOLS,
                                response_format=openai['sent']['response_format']))
        # OpenAI's own API is the Responses API: input items, nothing stored, and its own names throughout.
        official = dict(
            kinds=('chat',), wire=replace(wire, thinking='high', keep_alive=None),
            names={'model', 'input', 'stream', 'store', 'temperature', 'max_output_tokens', 'reasoning', 'text',
                   'tools', 'include', 'top_logprobs'},
            sent=dict(store=False, temperature=0.5, max_output_tokens=64, reasoning={'summary': 'auto', 'effort': 'high'},
                      tools=[{'type': 'function', 'strict': False, 'name': 'lookup', 'parameters': {'type': 'object'}}],
                      include=['message.output_text.logprobs', 'reasoning.encrypted_content'], top_logprobs=2,
                      text={'format': {'type': 'json_schema', 'name': 'response', 'schema': SCHEMA, 'strict': False}}))
        inference_manager = dict(lmstudio, names=lmstudio['names'] - {'reasoning_effort'} | {'chat_template_kwargs'},
                                 sent=dict(lmstudio['sent'], chat_template_kwargs={'enable_thinking': True}))
        del inference_manager['sent']['reasoning_effort']
        # Anthropic's Messages API: no sampling, the cap always, thinking with its binding, the schema made fit; with
        # no system prompt, a prompt cache's marker on the last tool (and one on the history's end).
        anthropic = dict(
            kinds=('chat',), wire=replace(wire, options={'num_predict': 64, 'stop': ['x']}, thinking='high',
                                          keep_alive=None, logprobs=False, top_logprobs=None),
            names={'model', 'max_tokens', 'stream', 'system', 'messages', 'thinking', 'output_config',
                   'stop_sequences', 'tools'},
            sent=dict(max_tokens=64, stop_sequences=['x'],
                      thinking={'type': 'adaptive', 'display': 'summarized',
                                'block_binding': {'prefix_mismatch_behavior': 'drop_block'}},
                      output_config={'effort': 'high', 'format': {'type': 'json_schema', 'schema': dict(
                          SCHEMA, additionalProperties=False)}},
                      tools=[{'name': 'lookup', 'input_schema': {'type': 'object'},
                              'cache_control': {'type': 'ephemeral'}}],
                      messages=[{'role': 'user', 'content': [{'type': 'text', 'text': 'hello',
                                                              'cache_control': {'type': 'ephemeral'}}]}]))
        # Google's Interactions API: nothing stored, the options and thinking in generation_config, JSON by a schema.
        gemini = dict(
            kinds=('chat',), wire=replace(wire, keep_alive=None, logprobs=False, top_logprobs=None),
            names={'model', 'store', 'stream', 'system_instruction', 'input', 'tools', 'generation_config',
                   'response_format'},
            sent=dict(store=False, generation_config={'temperature': 0.5, 'max_output_tokens': 64,
                                                      'thinking_summaries': 'auto'},
                      tools=[{'type': 'function', 'name': 'lookup', 'parameters': {'type': 'object'}}],
                      response_format={'type': 'text', 'mime_type': 'application/json', 'schema': SCHEMA}))
        plan = dict(kinds=('chat',), wire=WireOptions(system='Be brief.'),
                    names={'model', 'input', 'stream', 'store', 'prompt_cache_key'},
                    sent={'store': False, 'stream': True})
        cases = dict(chatgpt=plan, ollama=ollama, ollama_cloud=ollama, openai=openai, lmstudio=lmstudio, openrouter=openrouter,
                     vercel=vercel, openai_official=official, anthropic=anthropic, gemini=gemini,
                     # LM Studio's wire, but llama.cpp behind the proxy switches thinking in the chat template.
                     inference_manager=inference_manager)
        self.assertEqual(set(cases), set(PROVIDERS), 'every provider has a case here')
        for kind, cls in PROVIDERS.items():
            case = cases[kind]
            self.assertEqual(cls.capabilities.unsupported(replace(case['wire'], format=None, keep_alive=None)), [])
            for kind_name in case['kinds']:
                with self.subTest(provider=kind, kind=kind_name):
                    transport = RecordingTransport()
                    provider = cls(cls.fixed_url or 'http://localhost:11434', 'host', transport=transport)
                    settings = RequestSettings(ModelTarget('VIEW-host-id', provider.url, 'test'), case['wire'], view,
                                               history_images_omitted=True)
                    # What the kind is given is its request record; it sends the wire options read back from it.
                    module = chat_run if kind_name == 'chat' else generate_run
                    sent = module.settings_from_record(module.request_record(settings))
                    wire = sent.wire
                    if kind == 'chatgpt':
                        # The plan has a separate credential protocol, tested in test_chatgpt_provider.
                        body = provider.request_body('test', [{'role': 'user', 'content': 'hello'}], **wire.provider_args())
                        self.assertEqual(set(body), case['names'])
                        self.assertFalse(body['store'])
                        self.assertNotIn('VIEW-', json.dumps(body))
                        continue
                    if kind_name == 'chat':
                        chunks = list(provider.chat(model='test', messages=[{'role': 'user', 'content': 'hello'}],
                                                    tools=wire.tools, **wire.provider_args()))
                    else:
                        chunks = list(provider.generate(model='test', prompt='hello', system=wire.system,
                                                        **wire.provider_args()))
                    self.assertTrue(chunks[-1]['done'])
                    body, = transport.bodies
                    self.assertLessEqual(set(body), case['names'])
                    for name, value in case['sent'].items():
                        self.assertEqual(body[name], value, name)
                    self.assertNotIn('VIEW-', json.dumps(body))


class StoredChatTests(unittest.TestCase):
    def test_chat_settings_round_trip_through_a_request(self):
        # A chat's settings become a chat run's request record, which sends the same wire options and keeps
        # what the panel showed, with nothing unknown sent or kept in the record.
        written = dict(CHAT_OPTIONS, **FUTURE)
        stored = chat_settings(extra=FUTURE)
        settings = RequestSettings(ModelTarget('host-id', None, 'test'),
                                   replace(stored.wire, system='Be brief.', format=SCHEMA, tools=TOOLS), stored.view)
        record = chat_run.request_record(settings)
        # What is not known is kept with the panel's state, never with what is sent.
        self.assertNotIn('future_option', json.dumps({key: value for key, value in record.items() if key != 'editor'}))
        again = chat_run.settings_from_record(record)
        self.assertEqual(again.view.extra, FUTURE)
        self.assertEqual(again.wire, settings.wire)
        for name in ('show_stats', 'output_mode', 'tools_enabled'):
            self.assertEqual(getattr(again.view, name), getattr(settings.view, name), name)
        # The options written come back whole: sources chosen though switched off, and the schema's and the
        # tools' text as they were written, among them.
        self.assertFalse(settings.view.knowledge.get('enabled'))
        self.assertEqual(again.to_chat_options(), written)
        self.assertEqual(again.target, ModelTarget('host-id', None, 'test'))


if __name__ == '__main__':
    unittest.main()
