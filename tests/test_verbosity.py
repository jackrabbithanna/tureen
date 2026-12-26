"""Reply Detail (WP-348): which of OpenAI's models take it, `text.verbosity` in a request, beside an output's format too,
and nothing of it at Automatic; that no other host type offers or sends it; the records that hold it and those that may
not, a saved agent and an imported one among them; and a chat's and an agent's run through the engine, whose sub-agents
have it where their model does, and whose summaries, recipes and answers for a server are at Automatic. No GTK."""
import inspect
import json
import unittest
from dataclasses import replace
from unittest.mock import patch

from src import chat_run
from src.agent import presets, questions, recipe, request, saved
from src.agent.loop import send_params
from src.engine import records as rec
from src.providers import (PROVIDERS, OpenAICompatibleProvider, ProviderError, anthropic, sent_verbosity, takes_verbosity)
from src.providers import openai_platform as platform
from src.providers.openai_platform import OpenAIProvider, responses_body
from src.providers.transport import STATUS
from src.records import FAST, VERBOSITIES, ModelTarget, RequestSettings, WireOptions
from src.sending import ComposerInput
from test_agent_loop import AgentCase
from test_agent_subagents import ON, SubagentCase, recipe_doc, spawn, spawn_recipe, wait
from test_agent_summary import SummaryCase
from test_anthropic import BY_ID
from test_chat_run import LoopCase, answering, call, done, piece
from test_openai_search import MINI, NANO, TOOL, USER, EngineHost, Host, event
from test_saved_agent import AGENT, PROMPT, Fixture, changed

WITH = ('gpt-5', 'gpt-5-mini', 'gpt-5-nano', 'gpt-5-pro', 'gpt-5.1', 'gpt-5.2', 'gpt-5.2-pro', 'gpt-5.3-codex', 'gpt-5.4',
        'gpt-5.4-mini', 'gpt-5.4-nano', 'gpt-5.4-pro', 'gpt-5.5', 'gpt-5.5-pro', 'gpt-5.6-luna', 'gpt-5.6-sol',
        'gpt-5.6-terra', 'gpt-6-luna', 'gpt-6-sol', 'gpt-6-astra', 'gpt-6.1-sol', 'gpt-6.1-terra', 'gpt-6.2-sol',
        'gpt-6.2-astra', 'gpt-6.3-astra')
WITHOUT = ('gpt-4o', 'gpt-4o-mini', 'gpt-4.1', 'gpt-4.1-mini', 'gpt-4.1-nano', 'chat-latest', 'o3', 'gpt-7-nova')
SCHEMA = {'type': 'object', 'properties': {'yes': {'type': 'boolean'}}}
ALL = list(VERBOSITIES)


def answer(verbosity='medium'):
    """OpenAI's stream of a reply, its last event saying the `text` it was made with, as measured."""
    response = {'status': 'completed', 'usage': {'input_tokens': 7, 'output_tokens': 2},
                'text': {'format': {'type': 'text'}, 'verbosity': verbosity}}
    return [event('response.output_text.delta', delta='Yes.'), event('response.completed', response=response)]


class TableTests(unittest.TestCase):
    def test_openai_s_models_that_take_it_by_base_name(self):
        self.assertEqual(platform.VERBOSITY_MODELS, WITH)
        for name in WITH:
            for ending in ('', '-2026-03-17', '-healthcare'):
                self.assertEqual(platform.describe({'id': name + ending}).get('verbosities'), ALL, name + ending)
        for name in WITHOUT:
            self.assertNotIn('verbosities', platform.describe({'id': name}), name)
        for details in (platform.describe_image({'id': 'gpt-image-2'}),
                        platform.describe_embedding({'id': 'text-embedding-3-small'}),
                        *(anthropic.describe(model) for model in BY_ID.values())):
            self.assertFalse(takes_verbosity(details))

    def test_unknown_means_no(self):
        able = {'verbosities': ALL}
        for wish in ALL:
            self.assertEqual(sent_verbosity(wish, able), wish)
        for wish, details in ((None, able), ('automatic', able), (True, able), (['low'], able), ('low', None), ('low', {}),
                              ('low', 'low'), ('low', {'verbosities': None}), ('low', {'verbosities': 'low'}),
                              ('medium', {'verbosities': ['medium']})):
            self.assertIsNone(sent_verbosity(wish, details), (wish, details))

    def test_no_other_host_type_is_handed_it(self):
        self.assertEqual({kind for kind, provider in PROVIDERS.items()
                          if 'verbosity' in inspect.signature(provider.chat).parameters}, {'openai_official'})
        for provider in PROVIDERS.values():
            self.assertNotIn('verbosity', inspect.signature(provider.generate).parameters)
        self.assertNotIn('verbosity', inspect.signature(OpenAICompatibleProvider.chat).parameters)


class RecordTests(unittest.TestCase):
    def test_the_wire_says_it_only_where_one_is_asked_for(self):
        plain, low = WireOptions(), WireOptions(verbosity='low')
        self.assertNotIn('verbosity', plain.provider_args())
        self.assertEqual(low.provider_args(), dict(plain.provider_args(), verbosity='low'))
        self.assertEqual(WireOptions(speed=FAST, verbosity='high').asked(), {'speed': FAST, 'verbosity': 'high'})
        for wire in (plain, low):
            settings = RequestSettings(target=ModelTarget('a41d', None, 'one'), wire=wire)
            for kept in (settings.to_stored(), settings.to_chat_options(), settings.api_details()):
                self.assertEqual(kept.get('verbosity', 'left out'), wire.verbosity or 'left out')
            self.assertEqual(RequestSettings.from_stored(settings.to_stored()).wire.verbosity, wire.verbosity)
        self.assertIsNone(RequestSettings.from_stored({'model': 'one'}).wire.verbosity)

    def test_the_composer_s_reaches_the_chat_s_record_and_back(self):
        for value in (None, *ALL):
            settings = ComposerInput(host={'id': 'a41d'}, model='one', verbosity=value).settings('http://x', 'chat')
            record = chat_run.request_record(settings)
            self.assertEqual(record.get('verbosity', 'left out'), value or 'left out')
            self.assertEqual(chat_run.settings_from_record(record).wire.verbosity, value)

    def test_only_a_chat_s_and_an_agent_s_request_may_hold_it(self):
        target = rec.target('a41d', 'one')
        for kind in ('chat', 'agent'):
            base = {'kind': kind, 'target': target}
            for value in ALL:
                self.assertEqual(rec.check_request(dict(base, verbosity=value))['verbosity'], value)
            for bad in ('automatic', 'Low', '', True, 1, None, ['low']):
                with self.subTest(kind=kind, verbosity=bad), self.assertRaisesRegex(rec.InvalidRequest, 'verbosity'):
                    rec.check_request(dict(base, verbosity=bad))
        for record in ({'kind': 'recipe', 'recipeId': 'r'}, {'kind': 'generate', 'target': target}):
            with self.assertRaisesRegex(rec.InvalidRequest, 'verbosity'):
                rec.check_request(dict(record, verbosity='low'))

    def test_a_session_s_is_one_of_the_three_or_nothing(self):
        for value, kept in (*((value, {'verbosity': value}) for value in ALL), ('automatic', {}), (True, {}), (None, {}),
                            (['low'], {})):
            self.assertEqual(presets.requested({'request': {'kind': 'agent', 'verbosity': value}}), kept)


class RequestTests(Host, unittest.TestCase):
    def test_each_value_adds_one_field_and_automatic_none(self):
        plain = json.dumps(responses_body(NANO, USER, tools=[TOOL]))
        self.assertEqual(json.dumps(responses_body(NANO, USER, tools=[TOOL], verbosity=None)), plain)
        self.assertNotIn('text', json.loads(plain))
        for value in ALL:
            self.assertEqual(responses_body(NANO, USER, tools=[TOOL], verbosity=value),
                             dict(json.loads(plain), text={'verbosity': value}))
        for model, value in ((MINI, 'low'), ('gpt-7-nova', 'low'), (NANO, 'automatic'), (NANO, True)):
            self.assertNotIn('text', responses_body(model, USER, verbosity=value))

    def test_beside_a_format_both_are_in_the_one_text_object(self):
        for given in (SCHEMA, 'json'):
            plain = responses_body(NANO, USER, format=given)
            self.assertEqual(set(plain['text']), {'format'})
            self.assertEqual(json.dumps(responses_body(NANO, USER, format=given, verbosity=None)), json.dumps(plain))
            for value in ALL:
                self.assertEqual(responses_body(NANO, USER, format=given, verbosity=value),
                                 dict(plain, text={'format': plain['text']['format'], 'verbosity': value}))
            self.assertEqual(responses_body(MINI, USER, format=given, verbosity='low')['text'], plain['text'])

    def test_it_is_what_the_host_receives(self):
        for value in (*ALL, None):
            self.server.replies = [answer(value or 'medium')]
            list(OpenAIProvider(self.url).chat(NANO, USER, format=SCHEMA, **({'verbosity': value} if value else {})))
        self.assertEqual([body['text'].get('verbosity') for body in self.bodies()], [*ALL, None])
        self.assertEqual({body['text']['format']['type'] for body in self.bodies()}, {'json_schema'})

    def test_the_request_sent_again_without_its_reasoning_has_it_still(self):
        history = [*USER, {'role': 'assistant', 'content': 'Yes.', 'carried': [{'value': 'sealed', 'type': 'reasoning'}]},
                   *USER]
        sent, given = [], OpenAIProvider._stream

        def stream(provider, data, *args):
            sent.append(('sealed' in json.dumps(data), data.get('text')))
            if len(sent) == 1:
                raise ProviderError('Not verified.', kind=STATUS, status=400, code=platform.NOT_VERIFIED)
            return given(provider, data, *args)
        self.server.replies = [answer('low')]
        with patch.object(OpenAIProvider, '_stream', stream):
            list(OpenAIProvider(self.url).chat(NANO, history, verbosity='low'))
        self.assertEqual(sent, [(True, {'verbosity': 'low'}), (False, {'verbosity': 'low'})])


class SavedAgentTests(Fixture):
    def test_an_agent_may_hold_it_an_imported_one_too(self):
        self.assertEqual(saved.FIELDS.index('verbosity'), saved.FIELDS.index('speed') + 1)
        for value in ALL:
            self.assertEqual(self.found(changed(AGENT, verbosity=value)), [])
            self.assertEqual(self.found(changed({'format': 1, 'name': 'Brief'}, verbosity=value), imported=True), [])
        for value in ('automatic', 'Low', True, ['low']):
            for imported in (False, True):
                finding, = self.found(changed({'format': 1, 'name': 'Brief'}, verbosity=value), imported=imported)
                self.assertEqual((finding['field'], finding['message']),
                                 ('verbosity', 'verbosity: must be low, medium or high, or left out for Automatic.'))

    def test_a_recipe_naming_it_is_refused_as_any_unknown_field(self):
        finding, = recipe.check(changed(PROMPT, verbosity='low'), self.tools, self.settings, 'agent')
        self.assertEqual((finding['field'], finding['message']), ('verbosity', 'verbosity: a recipe has no such field.'))


class ChatTests(EngineHost, LoopCase):
    def ask(self, model, verbosity, context_id=None):
        self.server.replies.append(answer())
        settings = replace(self.settings(), target=ModelTarget(self.HOST, None, model), wire=WireOptions(verbosity=verbosity))
        return self.made('Why?', context_id, settings)

    def test_a_turn_is_sent_with_its_own_to_a_model_that_takes_it(self):
        task = self.ask(NANO, 'high')
        plain = self.ask(NANO, None, task['contextId'])
        unable = self.ask(MINI, 'high')
        self.assertEqual([each['status']['state'] for each in (task, plain, unable)], [rec.COMPLETED] * 3)
        self.assertEqual([body.get('text') for body in self.bodies()], [{'verbosity': 'high'}, None, None])
        self.assertEqual(self.db.runs.get_run(task['id'])['request']['verbosity'], 'high')
        self.assertNotIn('verbosity', self.db.runs.get_run(plain['id'])['request'])


class DetailHost:
    """The scripted host, its models' details saying they take a Reply Detail, but those named in `unable`."""
    unable = ('two',)

    def open(self):
        runtime = super().open()
        catalog = runtime.context.services.catalog
        listed = catalog.models.side_effect
        able = patch.object(catalog, 'models', side_effect=lambda connection, cancel=None, refresh=False: [
            (name, details if name in self.unable else dict(details, verbosities=ALL))
            for name, details in listed(connection, cancel, refresh)])
        able.start()
        self.addCleanup(able.stop)
        return runtime

    def sent_details(self):
        return [made.get('verbosity') for made in self.calls]

    def record(self, task):
        return self.db.runs.get_run(task['id'])['request']


class AgentTests(DetailHost, AgentCase):
    TARGET = rec.target('a41d', 'one')

    def test_a_run_asks_for_its_request_s_in_every_request(self):
        task = self.run_agent([piece('Looking.', calls=[call('kit_read', key='a')]), done()], [piece('Done.'), done()],
                              verbosity='low')
        self.assertEqual((task['status']['state'], self.sent_details()), (rec.COMPLETED, ['low', 'low']))
        self.assertEqual(self.record(task)['verbosity'], 'low')
        self.run_agent([piece('Done.'), done()])
        self.assertNotIn('verbosity', self.calls[-1])
        self.run_agent([piece('Done.'), done()], target=rec.target('a41d', 'two'), verbosity='low')
        self.assertNotIn('verbosity', self.calls[-1])

    def test_a_request_that_names_none_takes_the_session_s(self):
        task = self.run_agent([piece('Done.'), done()], session_settings={'request': {'kind': 'agent', 'verbosity': 'high'}})
        self.assertEqual((self.record(task)['verbosity'], self.sent_details()), ('high', ['high']))
        self.engine.update_session({'contextId': task['contextId'], 'settings': {'request': {'kind': 'agent'}}})
        task = self.run_agent([piece('Done.'), done()], context_id=task['contextId'])
        self.assertNotIn('verbosity', self.record(task))
        self.assertEqual(self.sent_details(), ['high', None])

    def test_the_answer_to_a_server_s_question_is_asked_at_automatic(self):
        with patch.object(questions, 'prompt', lambda question: [{'role': 'user', 'content': 'x'}]), \
                patch.object(questions, 'stream_model', return_value=(['{"action": "decline"}'], {})) as stream:
            asked = questions.answerer(self.context, self.TARGET, WireOptions(verbosity='low'), None)
            self.assertEqual(asked('question'), {'action': 'decline'})
        self.assertIsNone(stream.call_args.args[4].verbosity)


class RecipeTests(DetailHost, AgentCase):
    leave_out = ('chat', 'agent', 'recipe')

    def test_a_prompt_recipe_in_such_a_session_runs_at_automatic(self):
        task = self.run_agent([piece('Done.'), done()], session_settings={'request': {'kind': 'agent', 'verbosity': 'low'}})
        self.script.append(answering(piece('Summed.'), done()))
        played = self.sent(request.recipe_params(
            document={'format': 1, 'name': 'Asked', 'prompt': 'Sum it up.',
                      'roles': {'orchestrator': {'hostId': 'a41d', 'model': 'one'}}}, context_id=task['contextId']))
        self.assertEqual(self.reach(played['id'], *rec.TERMINAL, *rec.WAITING)['status']['state'], rec.COMPLETED)
        self.assertEqual(self.sent_details(), ['low', None])
        self.assertNotIn('verbosity', self.record(played))


class ChildTests(DetailHost, SubagentCase):
    def child_of(self, unable):
        self.unable = unable
        self.child('Look.', answering(piece('Seen.'), done()))
        self.script += [answering(piece(calls=[spawn('Look.', name='a')]), done()),
                        answering(piece(calls=[wait('a')]), done()), answering(piece('Done.'), done())]
        task = self.sent(send_params('Do it.', AgentTests.TARGET, tools=ON, verbosity='low', speed=FAST))
        self.assertEqual(self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)['status']['state'], rec.COMPLETED)
        asked, = self.asked['Look.']
        return asked

    def test_a_sub_agent_has_its_parent_s(self):
        asked = self.child_of(())
        self.assertEqual(asked.get('verbosity'), 'low')
        self.assertEqual(set(self.sent_details()), {'low'})
        self.assertNotIn('speed', asked)

    def test_where_its_model_takes_none_it_is_sent_none(self):
        self.assertNotIn('verbosity', self.child_of(('one',)))

    def test_a_recipe_s_sub_agent_is_at_automatic_as_the_recipe_alone_is(self):
        self.unable = ()
        row = self.engine.put_recipe({'document': recipe_doc()})['recipe']
        self.child('Sum up tides.', answering(piece('Seen.'), done()))
        self.script += [answering(piece(calls=[spawn_recipe('Summarise', {'topic': 'tides'}, name='s')]), done()),
                        answering(piece(calls=[wait('s')]), done()), answering(piece('Done.'), done())]
        task = self.sent(send_params('Do it.', AgentTests.TARGET, tools=ON, agent_recipes=[row['id']], verbosity='low'))
        self.assertEqual(self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)['status']['state'], rec.COMPLETED)
        asked, = self.asked['Sum up tides.']
        self.assertNotIn('verbosity', asked)
        self.assertEqual(set(self.sent_details()), {'low'})


class SummaryTests(DetailHost, SummaryCase):
    def go(self, *replies, **fields):
        return super().go(*replies, verbosity='low', **fields)

    def test_the_summary_is_at_automatic_and_the_run_goes_on_with_its_own(self):
        task, _fourth = self.filled([piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        made = self.calls[self.first:]
        self.assertEqual([bool(each['tools']) for each in made], [True, True, True, False, True])
        self.assertEqual([each.get('verbosity') for each in made], ['low', 'low', 'low', None, 'low'])
