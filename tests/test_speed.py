"""Fast (WP-347): which models of OpenAI and of Anthropic have it, what is sent for it and at Standard, against loopback
servers that answer in the measured shapes; the speed a reply says served it; a Fast request Anthropic has no room for,
sent once more without it; that no other host type offers or sends it; the records that hold it and those that may not,
a recipe and an imported agent among them; and a chat's and an agent's run through the engine, whose sub-agents,
summaries and answers for a server are at Standard. No GTK."""
import inspect
import json
import unittest
from dataclasses import replace
from unittest.mock import patch

from src import chat_run
from src.agent import presets, questions, recipe, request, saved, subagents
from src.agent.loop import send_params
from src.engine import events as ev
from src.engine import records as rec
from src.providers import (PROVIDERS, OpenAICompatibleProvider, ProviderError, anthropic, sent_speed, takes_fast)
from src.providers import openai_platform as platform
from src.providers.openai_platform import OpenAIProvider, responses_body
from src.providers.transport import STATUS
from src.records import FAST, METRIC_KEYS, ModelTarget, RequestSettings, WireOptions
from src.sending import ComposerInput
from src.tools import host_search
from test_agent_loop import AgentCase
from test_agent_subagents import ON, SubagentCase, spawn, wait
from test_agent_summary import SummaryCase
from test_anthropic import (BY_ID, OPUS55, PLACED, PLAIN, Loopback, carried_history, delta, end, error_body, start, stop)
from test_anthropic import USER as HELLO
from test_anthropic import block as begun
from test_chat_run import LoopCase, answering, call, done, piece
from test_openai_search import MINI, NANO, TOOL, USER, EngineHost, Host, event
from test_saved_agent import AGENT, PROMPT, STEPS, Fixture, changed

WITH = ('gpt-4o', 'gpt-4o-mini', 'gpt-4.1', 'gpt-4.1-mini', 'gpt-5.1', 'gpt-5.2', 'gpt-5.3-codex', 'gpt-5.4', 'gpt-5.4-mini',
        'gpt-5.5', 'gpt-5.6-luna', 'gpt-5.6-sol', 'gpt-5.6-terra', 'gpt-6-luna', 'gpt-6-sol', 'gpt-6-astra', 'gpt-6.1-sol',
        'gpt-6.1-terra', 'gpt-6.2-sol', 'gpt-6.2-astra', 'gpt-6.3-astra')
WITHOUT = ('gpt-5.4-nano', 'chat-latest', 'gpt-5.2-pro', 'gpt-5.4-pro', 'gpt-5.5-pro', 'gpt-5', 'gpt-5-mini', 'gpt-5-nano',
           'gpt-5-pro', 'gpt-4.1-nano', 'o3', 'gpt-7-nova')
SPEED_REFUSED = (400, error_body('invalid_request_error', "'claude-opus-5-5' does not support the `speed` parameter. This "
                                                          'feature is only available on supported models.'))
CARRY_REFUSED = (400, error_body('invalid_request_error', 'messages.1.content.0: Invalid `signature` in `thinking` block.'))
FULL = (429, error_body('rate_limit_error', 'This request would exceed your fast mode rate limit.'))
OVERLOADED = (529, error_body('overloaded_error', 'Overloaded'))


def answer(tier=None, text='Yes.'):
    """OpenAI's stream of a reply, its last event naming the tier that served it."""
    response = dict({'status': 'completed', 'usage': {'input_tokens': 7, 'output_tokens': 2}},
                    **({'service_tier': tier} if tier else {}))
    return [event('response.output_text.delta', delta=text), event('response.completed', response=response)]


def ran(speed=None, reason='end_turn', text='Yes.'):
    """Anthropic's stream of a reply, whose first event says the speed it ran at; its usage's own `service_tier`,
    another matter, always says `standard`."""
    usage = dict({'input_tokens': 9, 'output_tokens': 1, 'service_tier': 'standard'}, **({'speed': speed} if speed else {}))
    return [start(usage), begun(0, type='text', text=''), delta(0, type='text_delta', text=text), stop(0)] + end(reason)


class TableTests(unittest.TestCase):
    def test_openai_s_models_with_a_fast_tier_by_base_name(self):
        self.assertEqual(platform.FAST_MODELS, WITH)
        for name in WITH:
            for ending in ('', '-2026-03-17', '-healthcare'):
                self.assertEqual(platform.describe({'id': name + ending}).get('speeds'), [FAST], name + ending)
        for name in WITHOUT:
            self.assertNotIn('speeds', platform.describe({'id': name}), name)
        for details in (platform.describe_image({'id': 'gpt-image-2'}),
                        platform.describe_embedding({'id': 'text-embedding-3-small'})):
            self.assertFalse(takes_fast(details))

    def test_anthropic_s_by_name_a_snapshot_taking_its_base_s(self):
        fast = [name for name in BY_ID if takes_fast(anthropic.describe(BY_ID[name]))]
        self.assertEqual(sorted(fast), sorted(set(anthropic.FAST_MODELS) & set(BY_ID)))
        for name in ('claude-fable-5-2', 'claude-mythos-5-2', 'claude-opus-5-5', 'claude-opus-5-5-20261001'):
            self.assertTrue(takes_fast(anthropic.describe({'id': name})), name)
        for name in ('claude-opus-5', 'claude-opus-5-6', 'claude-haiku-5-5', 'claude-opus-5-20261001', 'claude-opus-5-55'):
            self.assertFalse(takes_fast(anthropic.describe({'id': name})), name)

    def test_unknown_means_no(self):
        able = {'speeds': [FAST]}
        self.assertEqual(sent_speed(FAST, able), FAST)
        for wish, details in ((None, able), ('standard', able), (True, able), (FAST, None), (FAST, {}), (FAST, 'fast'),
                              (FAST, {'speeds': None}), (FAST, {'speeds': 'fast'}), (FAST, {'speeds': ['slow']})):
            self.assertIsNone(sent_speed(wish, details), (wish, details))

    def test_no_other_host_type_is_handed_a_speed_or_names_one(self):
        """No other type's `chat` takes the word, so that one sent it would fail and not be charged in silence."""
        takers = {kind for kind, provider in PROVIDERS.items()
                  if 'speed' in inspect.signature(provider.chat).parameters}
        self.assertEqual(takers, {'openai_official', 'anthropic'})
        for kind, provider in PROVIDERS.items():
            if kind not in takers:
                self.assertNotIn('speed', inspect.signature(provider.generate).parameters)
        self.assertNotIn('speed', inspect.signature(OpenAICompatibleProvider.chat).parameters)


class RecordTests(unittest.TestCase):
    def test_the_wire_says_a_speed_only_where_fast_is_asked_for(self):
        plain, fast = WireOptions(), WireOptions(speed=FAST)
        self.assertNotIn('speed', plain.provider_args())
        self.assertEqual(fast.provider_args(), dict(plain.provider_args(), speed=FAST))
        target = ModelTarget('a41d', None, 'one')
        for wire in (plain, fast):
            settings = RequestSettings(target=target, wire=wire)
            for kept in (settings.to_stored(), settings.to_chat_options(), settings.api_details()):
                self.assertEqual(kept.get('speed', 'left out'), wire.speed or 'left out')
            self.assertEqual(RequestSettings.from_stored(settings.to_stored()).wire.speed, wire.speed)
        self.assertIsNone(RequestSettings.from_stored({'model': 'one'}).wire.speed)

    def test_the_composer_s_speed_reaches_the_chat_s_record_and_back(self):
        for speed in (None, FAST):
            settings = ComposerInput(host={'id': 'a41d'}, model='one', speed=speed).settings('http://x', 'chat')
            record = chat_run.request_record(settings)
            self.assertEqual(record.get('speed', 'left out'), speed or 'left out')
            self.assertEqual(chat_run.settings_from_record(record).wire.speed, speed)

    def test_only_a_chat_s_and_an_agent_s_request_may_hold_it_and_only_fast(self):
        target = rec.target('a41d', 'one')
        for kind in ('chat', 'agent'):
            base = {'kind': kind, 'target': target}
            self.assertEqual(rec.check_request(dict(base, speed=FAST))['speed'], FAST)
            for bad in ('standard', 'Fast', 'priority', '', True, 1, None, [FAST]):
                with self.subTest(kind=kind, speed=bad), self.assertRaisesRegex(rec.InvalidRequest, 'speed'):
                    rec.check_request(dict(base, speed=bad))
        with self.assertRaisesRegex(rec.InvalidRequest, 'speed'):
            rec.check_request({'kind': 'recipe', 'recipeId': 'r', 'speed': FAST})

    def test_a_session_s_speed_is_fast_or_nothing(self):
        for value, kept in ((FAST, {'speed': FAST}), ('standard', {}), (True, {}), (None, {})):
            self.assertEqual(presets.requested({'request': {'kind': 'agent', 'speed': value}}), kept)

    def test_the_figure_is_kept_with_a_reply(self):
        self.assertIn('speed', METRIC_KEYS)


class OpenAITests(Host, unittest.TestCase):
    def last(self, tier, model=MINI, **kwargs):
        self.server.replies = [answer(tier)]
        return list(OpenAIProvider(self.url).chat(model, USER, **kwargs))[-1]

    def test_fast_adds_one_field_and_standard_none(self):
        plain = json.dumps(responses_body(MINI, USER, tools=[TOOL]))
        self.assertEqual(json.dumps(responses_body(MINI, USER, tools=[TOOL], speed=None)), plain)
        self.assertEqual(responses_body(MINI, USER, tools=[TOOL], speed=FAST), dict(json.loads(plain), service_tier=FAST))
        self.assertNotIn('service_tier', plain)
        # Never for a model without it, nor for another word.
        for model, speed in ((NANO, FAST), (MINI, 'priority'), (MINI, True)):
            self.assertNotIn('service_tier', responses_body(model, USER, speed=speed))
        self.last('fast', speed=FAST)
        self.last('default')
        self.assertEqual([body.get('service_tier') for body in self.bodies()], [FAST, None])

    def test_the_reply_s_own_tier_is_its_speed(self):
        for tier, asked, speed in (('fast', FAST, FAST), ('priority', FAST, FAST), ('default', FAST, 'standard'),
                                   (None, FAST, 'standard'), ('flex', FAST, 'standard'), ('default', None, None),
                                   (None, None, None), ('priority', None, FAST)):
            with self.subTest(tier=tier, asked=asked):
                self.assertEqual(self.last(tier, speed=asked).get('speed'), speed)

    def test_the_request_sent_again_without_its_reasoning_is_fast_still(self):
        history = [*USER, {'role': 'assistant', 'content': 'Yes.', 'carried': [{'value': 'sealed', 'type': 'reasoning'}]},
                   *USER]
        sent = []

        given = OpenAIProvider._stream

        def stream(provider, data, *args):
            sent.append(('sealed' in json.dumps(data), data.get('service_tier')))
            if len(sent) == 1:
                raise ProviderError('Not verified.', kind=STATUS, status=400, code=platform.NOT_VERIFIED)
            return given(provider, data, *args)
        self.server.replies = [answer('fast')]
        with patch.object(OpenAIProvider, '_stream', stream):
            last = list(OpenAIProvider(self.url).chat('gpt-6-luna', history, speed=FAST))[-1]
        self.assertEqual(sent, [(True, FAST), (False, FAST)])
        self.assertEqual((last['speed'], last['reasoning_resent_count']), (FAST, 1))


class AnthropicTests(Loopback):
    def requests(self):
        return [(body, headers) for _method, path, body, headers in self.server.received if path == '/v1/messages']

    def speeds(self):
        return [body.get('speed') for body, _headers in self.requests()]

    def ask(self, *replies, model=OPUS55, speed=FAST, **kwargs):
        self.server.received.clear()
        self.server.replies = [reply if isinstance(reply, tuple) else (200, reply) for reply in replies]
        return self.chat(model=model, speed=speed, **kwargs)

    def test_fast_adds_one_field_and_no_beta_and_standard_none(self):
        self.ask(ran('fast'))
        self.ask(ran())
        (fast, fast_headers), = self.requests()
        self.ask(ran(), speed=None)
        (plain, plain_headers), = self.requests()
        self.assertEqual(fast, dict(plain, speed=FAST))
        self.assertNotIn('speed', plain)
        self.assertEqual(fast_headers, plain_headers)
        self.server.received.clear()
        self.chat(ran(), model=OPUS55)
        self.assertEqual(json.dumps(self.requests()[0][0]), json.dumps(plain))
        self.ask(ran(), model='claude-haiku-5-5')
        self.assertEqual(self.speeds(), [None])

    def test_the_first_event_s_speed_is_the_reply_s(self):
        for said_, asked, speed in (('fast', FAST, FAST), ('standard', FAST, 'standard'), (None, FAST, 'standard'),
                                    ('standard', None, None), (None, None, None), ('fast', None, FAST)):
            with self.subTest(said=said_, asked=asked):
                self.assertEqual(self.ask(ran(said_), speed=asked)[-1].get('speed'), speed)

    def test_no_room_for_fast_is_sent_once_more_at_standard(self):
        for refused in (FULL, OVERLOADED):
            chunks = self.ask(refused, ran('standard'))
            self.assertEqual(self.speeds(), [FAST, None])
            self.assertEqual(self.requests()[1][0], {key: value for key, value in self.requests()[0][0].items()
                                                     if key != 'speed'})
            self.assertEqual((chunks[-1]['speed'], chunks[0]['message']['content']), ('standard', 'Yes.'))
            self.assertNotIn('reasoning_resent_count', chunks[-1])
            # Refused again, that refusal is the request's failure; at Standard, nothing is sent again.
            for speed, count in ((FAST, 2), (None, 1)):
                with self.assertRaises(ProviderError) as caught:
                    self.ask(refused, OVERLOADED, ran(), speed=speed)
                self.assertEqual((len(self.requests()), caught.exception.status), (count, OVERLOADED[0] if speed else
                                                                                   refused[0]))

    def test_with_a_refusal_of_what_it_carried_each_is_dropped_once_in_either_order(self):
        for order in ((CARRY_REFUSED, FULL), (OVERLOADED, CARRY_REFUSED)):
            with self.subTest(first=order[0][0]):
                anthropic.forget_models()
                chunks = self.ask(*order, ran('standard'), messages=carried_history())
                sent = [(body['messages'][1]['content'] == PLACED, body.get('speed')) for body, _h in self.requests()]
                middle = (False, FAST) if order[0] is CARRY_REFUSED else (True, None)
                self.assertEqual(sent, [(True, FAST), middle, (False, None)])
                self.assertEqual(self.requests()[2][0]['messages'][1]['content'], PLAIN)
                self.assertEqual((chunks[-1]['speed'], chunks[-1]['reasoning_resent_count']), ('standard', 1))
        # Neither is dropped twice: a fourth request is never made.
        anthropic.forget_models()
        with self.assertRaises(ProviderError):
            self.ask(CARRY_REFUSED, FULL, FULL, ran(), messages=carried_history())
        self.assertEqual(len(self.requests()), 3)

    def test_a_paused_reply_goes_on_at_the_speed_it_had_come_to(self):
        for first, speeds, speed in (((ran('fast', 'pause_turn'), ran('fast')), [FAST, FAST], FAST),
                                     ((FULL, ran('standard', 'pause_turn'), ran('standard')), [FAST, None, None], 'standard'),
                                     ((ran('fast', 'pause_turn'), ran('standard')), [FAST, FAST], 'standard')):
            with self.subTest(speeds=speeds, speed=speed):
                last = self.ask(*first, tools=[host_search.entry(3, 3)])[-1]
                self.assertEqual((self.speeds(), last['speed']), (speeds, speed))

    def test_a_model_that_refuses_the_parameter_says_so_and_is_not_asked_again(self):
        for messages in (HELLO, carried_history()):
            with self.assertRaisesRegex(ProviderError, r'^This server does not accept: speed\.$'):
                self.ask(SPEED_REFUSED, ran(), messages=messages)
            self.assertEqual(len(self.requests()), 1)


class SavedAgentTests(Fixture):
    def test_fast_is_the_person_s_own_to_save_and_not_an_import_s(self):
        self.assertEqual(saved.FIELDS.index('speed'), saved.FIELDS.index('thinking') + 1)
        document = changed(AGENT, speed=FAST)
        self.assertEqual(self.found(document), [])
        finding, = self.found(changed({'format': 1, 'name': 'Quick'}, speed=FAST), imported=True)
        self.assertEqual(finding['field'], 'speed')
        for words in ('may not ask for Fast', 'about twice as much', 'after importing it'):
            self.assertIn(words, finding['message'])
        for value in ('standard', 'Fast', True, 7):
            self.assertIn('must be fast', [item['message'] for item in self.found(changed(AGENT, speed=value))
                                           if item['field'] == 'speed'][0])

    def test_a_recipe_naming_a_speed_is_refused_in_its_own_words(self):
        for document in (PROMPT, STEPS):
            for value in (FAST, 'standard'):
                finding, = recipe.check(changed(document, speed=value), self.tools, self.settings, 'agent')
                self.assertEqual(finding['field'], 'speed')
                self.assertIn('may not ask for Fast', finding['message'])
        self.assertEqual((recipe.FORMAT, saved.FORMAT), (1, 1))
        self.assertNotIn('speed', recipe.FIELDS)


class ChatTests(EngineHost, LoopCase):
    def ask(self, *tiers, model=MINI, speed=FAST, context_id=None):
        self.server.replies += [answer(tier) for tier in tiers]
        wire = WireOptions(speed=speed)
        settings = replace(self.settings(), target=ModelTarget(self.HOST, None, model), wire=wire)
        return self.made('Why?', context_id, settings)

    def figures(self, task):
        return self.ours(self.stored_of(task['id'], ev.TEXT_MESSAGE_END)[-1])['metrics']

    def test_a_turn_is_sent_at_its_speed_and_keeps_what_served_it(self):
        task = self.ask('fast')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.db.runs.get_run(task['id'])['request']['speed'], FAST)
        again = self.ask('default', context_id=task['contextId'])
        plain = self.ask('default', speed=None, context_id=task['contextId'])
        self.assertEqual([body.get('service_tier') for body in self.bodies()], [FAST, FAST, None])
        self.assertEqual([self.figures(each).get('speed') for each in (task, again, plain)], [FAST, 'standard', None])
        self.assertNotIn('speed', self.db.runs.get_run(plain['id'])['request'])

    def test_a_model_without_it_is_sent_none_though_the_record_asks(self):
        task = self.ask('default', model=NANO)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertNotIn('service_tier', self.bodies()[0])
        self.assertNotIn('speed', self.figures(task))


class FastHost:
    """The scripted host, its models' details saying they have Fast, but those named in `slow`."""
    slow = ()

    def open(self):
        runtime = super().open()
        catalog = runtime.context.services.catalog
        listed = catalog.models.side_effect
        fast = patch.object(catalog, 'models', side_effect=lambda connection, cancel=None, refresh=False: [
            (name, details if name in self.slow else dict(details, speeds=[FAST]))
            for name, details in listed(connection, cancel, refresh)])
        fast.start()
        self.addCleanup(fast.stop)
        return runtime


class AgentTests(FastHost, AgentCase):
    slow = ('two',)
    TARGET = rec.target('a41d', 'one')

    def sent_speeds(self):
        return [call.get('speed') for call in self.calls]

    def record(self, task):
        return self.db.runs.get_run(task['id'])['request']

    def test_a_run_asks_for_its_request_s_speed_in_every_request(self):
        task = self.run_agent([piece('Looking.', calls=[call('kit_read', key='a')]), done()], [piece('Done.'), done()],
                              speed=FAST)
        self.assertEqual((task['status']['state'], self.sent_speeds()), (rec.COMPLETED, [FAST, FAST]))
        self.assertEqual(self.record(task)['speed'], FAST)
        self.run_agent([piece('Done.'), done()])
        self.assertEqual(self.sent_speeds()[2:], [None])
        self.assertNotIn('speed', self.calls[-1])
        self.run_agent([piece('Done.'), done()], target=rec.target('a41d', 'two'), speed=FAST)
        self.assertNotIn('speed', self.calls[-1])

    def test_a_request_that_names_none_takes_the_session_s(self):
        task = self.run_agent([piece('Done.'), done()], session_settings={'request': {'kind': 'agent', 'speed': FAST}})
        context_id = task['contextId']
        self.assertEqual((self.record(task)['speed'], self.sent_speeds()), (FAST, [FAST]))
        self.engine.update_session({'contextId': context_id, 'settings': {'request': {'kind': 'agent'}}})
        task = self.run_agent([piece('Done.'), done()], context_id=context_id)
        self.assertNotIn('speed', self.record(task))
        self.assertEqual(self.sent_speeds(), [FAST, None])

    def test_the_answer_to_a_server_s_question_is_asked_at_standard(self):
        with patch.object(questions, 'prompt', lambda question: [{'role': 'user', 'content': 'x'}]), \
                patch.object(questions, 'stream_model', return_value=(['{"action": "decline"}'], {})) as stream:
            asked = questions.answerer(self.context, self.TARGET, WireOptions(speed=FAST), None)
            self.assertEqual(asked('question'), {'action': 'decline'})
        self.assertIsNone(stream.call_args.args[4].speed)


class ChildTests(FastHost, SubagentCase):
    def test_a_sub_agent_of_a_fast_run_is_at_standard(self):
        self.assertIn('speed', subagents.OWN)
        self.child('Look.', answering(piece('Seen.'), done()))
        self.script += [answering(piece(calls=[spawn('Look.', name='a')]), done()),
                        answering(piece(calls=[wait('a')]), done()), answering(piece('Done.'), done())]
        task = self.sent(send_params('Do it.', AgentTests.TARGET, tools=ON, speed=FAST))
        self.assertEqual(self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)['status']['state'], rec.COMPLETED)
        self.assertEqual({call.get('speed') for call in self.calls}, {FAST})
        asked, = self.asked['Look.']
        self.assertNotIn('speed', asked)


class SummaryTests(FastHost, SummaryCase):
    def go(self, *replies, **fields):
        return super().go(*replies, speed=FAST, **fields)

    def test_the_summary_of_a_fast_run_is_at_standard_and_the_run_goes_on_fast(self):
        task, _fourth = self.filled([piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        made = self.calls[self.first:]
        self.assertEqual([bool(call['tools']) for call in made], [True, True, True, False, True])
        self.assertEqual([call.get('speed') for call in made], [FAST, FAST, FAST, None, FAST])


class RecipeTests(FastHost, AgentCase):
    leave_out = ('chat', 'agent', 'recipe')

    def test_a_prompt_recipe_in_a_fast_session_runs_at_standard(self):
        task = self.run_agent([piece('Done.'), done()], session_settings={'request': {'kind': 'agent', 'speed': FAST}})
        self.script.append(answering(piece('Summed.'), done()))
        params = request.recipe_params(document={'format': 1, 'name': 'Asked', 'prompt': 'Sum it up.',
                                                 'roles': {'orchestrator': {'hostId': 'a41d', 'model': 'one'}}},
                                       context_id=task['contextId'])
        played = self.sent(params)
        self.assertEqual(self.reach(played['id'], *rec.TERMINAL, *rec.WAITING)['status']['state'], rec.COMPLETED)
        self.assertEqual([call.get('speed') for call in self.calls], [FAST, None])
        self.assertNotIn('speed', self.db.runs.get_run(played['id'])['request'])
