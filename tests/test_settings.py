"""Typed request settings: what is sent, what is only kept, and what is stored."""
import json
import tempfile
import time
import unittest
from dataclasses import replace


from legacy_schema import downgrade_to_version_three
from src.database import DatabaseManager
from src.knowledge import DEFAULT_RAG
from src.providers.registry import PROVIDERS
from src.records import ModelTarget, RequestSettings, ViewState, WireOptions
from src.sending import ComposerInput
from src import chat_run, generate_run

SCHEMA = {'type': 'object'}
TOOLS = [{'type': 'function', 'function': {'name': 'lookup', 'parameters': {'type': 'object'}}}]

# A chat's options exactly as the old chat saved them before the settings were typed.
CHAT_OPTIONS = dict(
    temperature=0.2, num_ctx=4096, stop=['END'], thinking_val='high', logprobs=True, top_logprobs=3,
    show_stats=False, output_mode='schema', schema_text='{"type": "object"}', keep_alive=300,
    tools_enabled=True, tools_text='tools source', knowledge=dict(DEFAULT_RAG, enabled=False))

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

    stream_json = stream_lines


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
        settings = RequestSettings.from_chat_options(CHAT_OPTIONS)
        self.assertEqual(settings.to_chat_options(), CHAT_OPTIONS)
        self.assertEqual(settings.wire.options, {'temperature': 0.2, 'num_ctx': 4096, 'stop': ['END']})
        self.assertEqual(settings.wire.thinking, 'high')
        self.assertFalse(settings.view.show_stats)
        # Records from before unsent values were kept have none, and gain no key for them.
        self.assertEqual(settings.view.unsent, {})
        for stored in (COMPARISON_TARGET, PARTICIPANT):
            self.assertEqual(RequestSettings.from_stored(stored).view.unsent, {})

    def test_values_held_for_a_lacking_host_are_stored_apart_and_never_sent(self):
        settings = RequestSettings.from_chat_options(dict(CHAT_OPTIONS, unsent=UNSENT, **FUTURE))
        self.assertEqual(settings.view.unsent, UNSENT)
        self.assertEqual(settings.view.extra, FUTURE)
        # What is sent is as it was without them.
        self.assertEqual(settings.wire, RequestSettings.from_chat_options(CHAT_OPTIONS).wire)
        self.assertEqual(settings.to_chat_options(), dict(CHAT_OPTIONS, unsent=UNSENT, **FUTURE))
        self.assertEqual(RequestSettings.from_chat_options(settings.to_chat_options()), settings)
        self.assertEqual(settings.api_details(), RequestSettings.from_chat_options(CHAT_OPTIONS).api_details())
        # A stored null or empty table is none, and is not written back.
        for empty in (None, {}):
            self.assertEqual(RequestSettings.from_chat_options(dict(CHAT_OPTIONS, unsent=empty)).to_chat_options(),
                             CHAT_OPTIONS)
        for stored, sparse in ((COMPARISON_TARGET, False), (PARTICIPANT, True)):
            flat = RequestSettings.from_stored(dict(stored, unsent=UNSENT))
            self.assertEqual(flat.view.unsent, UNSENT)
            self.assertEqual(flat.to_stored(sparse=sparse), dict(stored, unsent=UNSENT))
            self.assertEqual(flat.api_details(), RequestSettings.from_stored(stored).api_details())
        composed = ComposerInput(host={'id': 'host-id'}, model='one', options={'seed': 1}, unsent=UNSENT)
        self.assertEqual(composed.settings('http://localhost:11434').view.unsent, UNSENT)
        self.assertEqual(composed.settings('http://localhost:11434').wire.options, {'seed': 1})

    def test_unknown_stored_keys_survive_and_are_never_sent(self):
        chat = RequestSettings.from_chat_options(dict(CHAT_OPTIONS, **FUTURE))
        self.assertEqual(chat.view.extra, FUTURE)
        self.assertEqual(chat.to_chat_options(), dict(CHAT_OPTIONS, **FUTURE))
        self.assertNotIn('future_option', chat.wire.options)
        flat = RequestSettings.from_stored(dict(COMPARISON_TARGET, **FUTURE))
        self.assertEqual(flat.to_stored(), dict(COMPARISON_TARGET, **FUTURE))
        self.assertNotIn('future_option', json.dumps(flat.api_details()))

    def test_stored_records_with_missing_or_null_keys_load_with_defaults(self):
        settings = RequestSettings.from_stored(dict(model='test', host='http://localhost:11434', options=None,
                                                    knowledge=None, tools_text=None))
        self.assertEqual(settings.wire, WireOptions())
        self.assertEqual(settings.view, ViewState())
        self.assertEqual(settings.target, ModelTarget(None, 'http://localhost:11434', 'test'))
        self.assertEqual(RequestSettings.from_chat_options(None), RequestSettings())

    def test_details_are_the_destination_and_wire_options_only(self):
        details = RequestSettings.from_stored(COMPARISON_TARGET).api_details()
        self.assertEqual(set(details), {'host', 'host_id', 'host_name', 'model', 'endpoint'}
                         | {f for f in WireOptions.__dataclass_fields__})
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
                      include=['message.output_text.logprobs'], top_logprobs=2,
                      text={'format': {'type': 'json_schema', 'name': 'response', 'schema': SCHEMA, 'strict': False}}))
        inference_manager = dict(lmstudio, names=lmstudio['names'] - {'reasoning_effort'} | {'chat_template_kwargs'},
                                 sent=dict(lmstudio['sent'], chat_template_kwargs={'enable_thinking': True}))
        del inference_manager['sent']['reasoning_effort']
        cases = dict(ollama=ollama, ollama_cloud=ollama, openai=openai, lmstudio=lmstudio, openrouter=openrouter,
                     vercel=vercel, openai_official=official,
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
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

    def test_chat_written_by_this_release_round_trips_through_a_request(self):
        # A chat the old path saved: its settings become a chat run's request record, which sends the same
        # wire options and keeps what the panel showed, with nothing unknown sent or kept in the record.
        written = dict(CHAT_OPTIONS, **FUTURE)
        stored = RequestSettings.from_chat_options(json.loads(json.dumps(written)))
        self.assertEqual(stored.view.extra, FUTURE)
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

    def test_legacy_database_options_survive_load_save_reload(self):
        legacy = dict(temperature=0.7, seed=42, thinking_val=True, logprobs=False, top_logprobs=None,
                      show_stats=True, repeat_penalty=1.1)
        path = self.temp.name + '/v3.db'
        db = DatabaseManager(path)
        db.chats.create_chat('chat', 'old chat', 1, 1, 'model')
        db.chats.update_chat('chat', 'model', legacy, 'system', None, time.time())
        with db._get_conn() as conn:
            downgrade_to_version_three(conn)
        db = DatabaseManager(path)
        loaded = RequestSettings.from_chat_options(db.chats.get_chat('chat')['options'])
        self.assertEqual(loaded.wire.options, {'temperature': 0.7, 'seed': 42})
        self.assertEqual(loaded.view.extra, {'repeat_penalty': 1.1})
        db.chats.update_chat('chat', 'model', loaded.to_chat_options(), 'system', None, time.time())
        saved = db.chats.get_chat('chat')['options']
        self.assertEqual({key: saved[key] for key in legacy}, legacy)
        self.assertEqual(RequestSettings.from_chat_options(saved), loaded)


if __name__ == '__main__':
    unittest.main()
