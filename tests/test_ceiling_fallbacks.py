"""A host's price ceiling and a model's fallbacks (WP-353), on the gateways: what each adds to a chat request and to no
other, and what a refusal for it says; which of the fallbacks a request is sent with; the context, the reply's cap and the
price by them; who answered; the store and the upgrade, the calls and the settings file; and the runs of every kind that
ask a model. No GTK."""
import contextlib
import json
import sqlite3
import unittest
from dataclasses import replace
from unittest.mock import patch

import test_gateway_routing
from src import chat_run, database, fallbacks
from src.agent import context as contexts
from src.agent import summary as summaries
from src.database import DatabaseManager
from src.engine import events as ev
from src.engine import records as rec
from src.engine.errors import InvalidParamsError, SettingRefusedError
from src.model_summary import ceiling_notice, summary_parts
from src.providers import LOCAL_SERVER, PROVIDERS, OllamaProvider, ProviderError
from src.providers.openai import answered_by, named_as
from src.providers.registry import ProviderRegistry
from src.records import ModelTarget, RequestSettings, ViewState, WireOptions, ceiling_words
from src.search_reader import SCHEMA_VERSION
from src.settings_descriptors import SettingRefused
from test_agent_cost import CAPABLE
from test_agent_summary import SummaryCase, reading, summary
from test_chat_run import ChatCase, answering, done, piece
from test_gateway_routing import ASKED, OFF, USER, Asked, CallCase, policy
from test_model_tools import ModelCase
from test_settings_import import ImportCase
from test_upgrade import UpgradeCase

PRICE_STEP = 'Filter by Max Price'
OVER = 'No endpoints found that satisfy the max price for this request'
TOOLS = [{'type': 'function', 'function': {'name': 'ls', 'parameters': {'type': 'object'}}}]
# A gateway's type on the scripted local host: takes fallbacks and tools, reports a context.
GATEWAY = replace(LOCAL_SERVER, context_size=False, running_models=False, fallback_models=3)
WIDE, NARROW, NO_TOOLS = ({'capabilities': CAPABLE, 'context_length': 100000, 'max_completion_tokens': 30000},
                          {'capabilities': CAPABLE, 'context_length': 40000, 'max_completion_tokens': 5000},
                          {'capabilities': ['completion'], 'context_length': 9000, 'max_completion_tokens': 900})


def body_of(raw):
    return json.loads(raw)


def fallback(name, details=None, given=None):
    return fallbacks.of(name, details, GATEWAY, given)


def said_by(model):
    """The stream of a reply that names `model`."""
    chunk = {'model': model, 'choices': [{'delta': {'content': 'Yes.'}, 'finish_reason': 'stop'}]}
    return f'data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n'.encode()


class CeilingTests(Asked):
    def test_a_chat_request_alone_holds_the_figures_given_beside_the_rest_of_its_routing(self):
        self.assertEqual([kind for kind, cls in PROVIDERS.items() if cls.capabilities.price_ceiling], ['openrouter'])
        off = body_of(OFF['openrouter']['chat'][0])
        for fields, most in (({'max_input_price': 0.5, 'max_output_price': 2.0}, {'prompt': 0.5, 'completion': 2.0}),
                             ({'max_input_price': 0.5}, {'prompt': 0.5}), ({'max_output_price': 3}, {'completion': 3})):
            with self.subTest(fields=fields):
                raw, = self.sent('openrouter', ASKED['openrouter']['chat'][0], **fields)
                self.assertEqual(body_of(raw), dict(off, provider={'require_parameters': True, 'max_price': most}))
        both = {'max_input_price': 0.5, 'max_output_price': 2.0}
        for kind, asked in ASKED.items():
            for name, asks in asked.items():
                for number, ask in enumerate(asks):
                    if (kind, name) != ('openrouter', 'chat'):
                        with self.subTest(kind=kind, method=name):
                            self.assertEqual(self.sent(kind, ask, **both), [OFF[kind][name][number]])
        raw, = self.sent('openrouter', ASKED['openrouter']['chat'][0], keep_nothing=True, max_input_price=1)
        self.assertEqual(body_of(raw)['provider'], {'require_parameters': True, 'zdr': True, 'max_price': {'prompt': 1}})

    def test_a_connection_has_its_host_s_ceiling_and_name(self):
        host = {'provider': 'openrouter', 'hostname': self.url, 'id': 'h', 'name': 'Router'}
        registry = ProviderRegistry(None, None)
        made = [registry.connection(record) for record in (host, dict(host, max_input_price=0.5, max_output_price=2.0))]
        self.assertEqual([(one.max_input_price, one.max_output_price, one.host_name) for one in made],
                         [(None, None, 'Router'), (0.5, 2.0, 'Router')])

    def refused(self, status, body, **fields):
        self.server.refusal = status, body
        with self.assertRaises(ProviderError) as caught:
            list(self.host('openrouter', **{'host_name': 'Router', **fields}).chat('writer', USER))
        return str(caught.exception)

    def test_a_request_over_it_is_refused_in_words_with_the_figures_and_the_host(self):
        words = ('No provider of this model is within the price ceiling of the host Router: {}. Choose another model, or '
                 'change the ceiling: open Manage hosts and edit Router.\n' + OVER)
        over = policy(OVER, PRICE_STEP)
        self.assertEqual(self.refused(404, over, max_input_price=0.5, max_output_price=2.0),
                         words.format('$0.50 input and $2 output per 1M tokens'))
        self.assertEqual(self.refused(404, over, max_input_price=0.075), words.format('$0.075 input per 1M tokens'))
        self.assertEqual(self.refused(404, over, max_output_price=12.0), words.format('$12 output per 1M tokens'))
        self.assertEqual(self.refused(404, over), OVER)
        self.assertEqual(self.refused(404, policy(OVER, 'Another Step'), max_input_price=0.5), OVER)

    def test_a_model_s_listed_price_over_a_figure_is_said(self):
        priced = {'capabilities': ['completion'], 'pricing': {'prompt': '0.0000005', 'completion': '0.000002'}}
        said = 'Over the host’s price ceiling ($0.40 input per 1M tokens): requests to it will be refused'
        self.assertEqual(ceiling_notice(priced, (0.4, None)), said)
        self.assertEqual(summary_parts(priced, None, (0.4, None))[-1], said)
        self.assertNotIn(said, summary_parts(priced))
        self.assertTrue(ceiling_notice(priced, (5, 1.99)))
        for details, ceiling in ((priced, (None, None)), (priced, (0.5, 2.0)), (None, (0.1, 0.1)),
                                 ({'pricing': {'prompt': '0', 'completion': '0'}}, (0.0001, 0.0001)),
                                 ({'pricing': {'prompt': '-1', 'completion': 'soon'}}, (0.1, 0.1)),
                                 (dict(priced, capabilities=['image']), (0.1, 0.1))):
            with self.subTest(details=details, ceiling=ceiling):
                self.assertEqual(ceiling_notice(details, ceiling), '')
        self.assertEqual(ceiling_words(None, None), '')


class FallbackBodyTests(Asked):
    def chat(self, kind, model='writer', stream=None, tools=None, names=('second', 'third:free'), **fields):
        with patch.object(test_gateway_routing, 'STREAM', stream or test_gateway_routing.STREAM):
            del self.server.received[:]
            named = {'fallbacks': list(names)} if names else {}
            chunks = list(self.host(kind, **fields).chat(model, USER, tools=tools, **named))
        raw, = [raw for _path, raw in self.server.received]
        return body_of(raw), chunks[-1]

    def test_each_gateway_is_told_them_in_order_where_it_reads_them_and_its_routing_once(self):
        self.assertEqual({kind for kind, cls in PROVIDERS.items() if cls.capabilities.fallback_models}, set(ASKED))
        names = ['second', 'third:free']
        body, _last = self.chat('openrouter', max_input_price=1)
        self.assertEqual(body, dict(body_of(OFF['openrouter']['chat'][0]), models=names,
                                    provider={'require_parameters': True, 'max_price': {'prompt': 1}}))
        body, _last = self.chat('vercel')
        self.assertEqual(body, dict(body_of(OFF['vercel']['chat'][0]), providerOptions={'gateway': {'models': names}}))
        body, _last = self.chat('vercel', keep_nothing=True, region='jp')
        self.assertEqual(body['providerOptions'], {'gateway': {
            'models': names, 'zeroDataRetention': True, 'inferenceRegion': {'scope': 'zone', 'geoRegion': 'jp'}}})
        for kind in ASKED:
            self.chat(kind, names=())
            self.assertEqual([raw for _path, raw in self.server.received], OFF[kind]['chat'])

    def test_who_answered_is_told_only_where_it_was_a_fallback(self):
        dated = 'maker/quick-20261208:free'
        for kind in ASKED:
            for said, names, answered in (
                    ('second', ('second', 'third'), 'second'), ('writer', ('second',), None),
                    ('writer-2026-12-08', ('second',), None), (dated, ('maker/quick:free',), 'maker/quick:free'),
                    ('maker/quick-20261208', ('maker/quick:free',), None), ('somebody/else', ('second',), None),
                    ('second', (), None), (dated, ('maker/quick:free', dated), dated)):
                with self.subTest(kind=kind, said=said, names=names):
                    _body, last = self.chat(kind, stream=said_by(said), names=names)
                    self.assertEqual((last.get('answered_by'), last['done']), (answered, True))
        self.assertIsNone(answered_by(None, 'writer', ['second']))
        self.assertIsNone(answered_by('a-20261208', 'a', ['a-20261208']))
        self.assertFalse(named_as('second-large', 'second'))

    def test_a_fallback_the_gateway_no_longer_knows_is_named_with_the_page_to_change(self):
        def refused(words, status=400, names=('second', 'gone/model')):
            self.server.refusal = status, {'error': {'message': words, 'code': status}}
            with self.assertRaises(ProviderError) as caught:
                self.chat('openrouter', names=names)
            return str(caught.exception)
        own = 'gone/model is not a valid model ID'
        self.assertEqual(refused(own), (
            'gone/model, a fallback of writer, is not a model OpenRouter has any more, and it refuses every request that '
            'names it. Open Manage models and take it out of the Fallback Models of writer.\n' + own))
        for words, status, names in ((own, 400, ()), (own, 404, ('gone/model',)),
                                     ('writer is not a valid model ID', 400, ('second',))):
            with self.subTest(words=words, status=status, names=names):
                self.assertEqual(refused(words, status, names), words)


class PureTests(unittest.TestCase):
    def test_the_context_and_the_cap_are_the_smallest_among_those_sent(self):
        wide, narrow, plain = fallback('wide', WIDE), fallback('narrow', NARROW), fallback('plain', NO_TOOLS)
        unknown, given = fallback('unknown'), fallback('given', None, 20000)
        for others, limit, source, most in (
                ((), 100000, contexts.HOST, 30000), ((unknown,), 100000, contexts.HOST, 30000),
                ((wide, narrow), 40000, contexts.HOST, 5000), ((narrow, given), 20000, contexts.PERSON, 5000)):
            with self.subTest(others=[each.model for each in others]):
                found = contexts.window(WIDE, None, False, fallbacks=others)
                self.assertEqual((found.limit, found.source), (limit, source))
                self.assertEqual(contexts.most_written(WIDE, others), most)
        self.assertEqual(contexts.window(None, None, False, assumed=128000, fallbacks=[narrow]).limit, 40000)
        self.assertEqual(contexts.window(None, None, False, fallbacks=[narrow]).limit, 40000)
        wire = WireOptions(fallbacks=(narrow, plain))
        self.assertEqual([each.model for each in wire.sent_fallbacks()], ['narrow', 'plain'])
        self.assertEqual([each.model for each in replace(wire, tools=TOOLS).sent_fallbacks()], ['narrow'])
        window = contexts.window(WIDE, None, False)
        for setting in (None, 9000):
            self.assertEqual(contexts.output_cap(setting, window, WIDE, True, 25, 32000, (narrow,)), 5000)
        self.assertEqual(contexts.output_cap(None, window, WIDE, True, 25, 32000), 25000)
        self.assertIsNone(contexts.output_cap(0, window, WIDE, True, 25, 32000, (narrow,)))

    def test_they_go_with_a_request_by_name_and_are_never_kept_with_its_settings(self):
        wire = WireOptions(options={'seed': 1}, fallbacks=(fallback('narrow', NARROW), fallback('plain', NO_TOOLS)))
        self.assertEqual(wire.provider_args()['fallbacks'], ['narrow', 'plain'])
        self.assertEqual(replace(wire, tools=TOOLS).provider_args()['fallbacks'], ['narrow'])
        self.assertNotIn('fallbacks', replace(wire, fallbacks=(fallback('plain', NO_TOOLS),), tools=TOOLS).provider_args())
        self.assertNotIn('fallbacks', WireOptions().provider_args())
        settings = RequestSettings(target=ModelTarget('h', None, 'one'), wire=wire, view=ViewState())
        stored = json.loads(json.dumps(settings.to_stored()))
        self.assertNotIn('fallbacks', stored)
        self.assertEqual(stored, replace(settings, wire=replace(wire, fallbacks=())).to_stored())
        self.assertEqual(RequestSettings.from_stored(dict(stored, fallbacks=['narrow'])).wire.fallbacks, ())

    def test_a_reply_a_fallback_gave_is_priced_as_that_model_s(self):
        def priced(prompt, completion):
            return {'pricing': {'prompt': prompt, 'completion': completion}}
        others = (fallback('dear', priced('0.01', '0.02')), fallback('unknown'))
        usage = ev.token_usage('openrouter', 'one', 100, 10)

        def cost(**last):
            return chat_run.reply_cost(priced('0.001', '0.001'), usage, dict(done(), **last), others)
        self.assertAlmostEqual(cost(), 0.11)
        self.assertAlmostEqual(cost(answered_by='dear'), 1.2)
        self.assertEqual(cost(answered_by='dear', cost=0.5), 0.5)
        self.assertIsNone(cost(answered_by='unknown'))

    def test_what_cannot_be_a_fallback_is_refused_in_words(self):
        for names, most, words in (
                (['a'], 0, 'A host of the type Ollama takes no fallback models.'),
                (list('abcd'), 3, 'A model may have at most 3 fallback models.'),
                (['one'], 3, 'one cannot be its own fallback.'), (['a', 'a'], 3, 'a is among the fallback models twice.')):
            with self.subTest(names=names), self.assertRaises(SettingRefused) as caught:
                fallbacks.check(names, 'one', most, 'Ollama')
            self.assertEqual(str(caught.exception), words)
        fallbacks.check([], 'one', 0, 'Ollama')
        with self.assertRaisesRegex(SettingRefused, 'c is not a chat model of this host.'):
            fallbacks.check_listed(['a', 'c'], ['a', 'b'])

    def test_the_page_s_warnings_each_only_where_it_holds(self):
        def model(prompt, completion, **more):
            return dict(WIDE, pricing={'prompt': prompt, 'completion': completion}, **more)
        free, cheap, dear = model('0', '0'), model('0.000001', '0.000002'), model('0.000001', '0.000003')
        own = contexts.window(WIDE, None, False)

        def said(details, *others, listed=None):
            return fallbacks.warnings(details, own, others, listed)
        paid = '{} is paid, and comes after a free model: a request may then cost.'
        self.assertEqual(said(free, fallback('b', cheap)), [paid.format('b')])
        self.assertEqual(said(cheap, fallback('f', free), fallback('b', cheap)), [paid.format('b')])
        self.assertEqual(said(cheap, fallback('b', dear)), ['b costs more than this model: $1 / $3 per 1M tokens.'])
        self.assertEqual(said(dear, fallback('b', cheap), fallback('unknown')), [])
        self.assertEqual(said(WIDE, fallback('p', NO_TOOLS)), [
            'p takes no tools: a request with tools, as an agent’s are, is sent without it.',
            'p has a smaller context than this model: 9K tokens.'])
        self.assertEqual(said(free, fallback('b', cheap), listed=['c']),
                         ['b is no longer listed by the host: requests are sent without it.'])


class StoreTests(UpgradeCase):
    def test_a_ceiling_is_none_until_it_is_set_and_holds_numbers_over_nothing(self):
        db = self.open()
        db.hosts.add_host('h1', 'Router', 'https://openrouter.ai/api', False, 'openrouter')

        def fields():
            host = db.hosts.get_host('h1')
            return host['max_input_price'], host['max_output_price']
        self.assertEqual(fields(), (None, None))
        self.assertTrue(db.settings.set_price_ceiling('h1', 'input', 0.25))
        self.assertFalse(db.settings.set_price_ceiling('h1', 'input', 0.25))
        self.assertTrue(db.settings.set_price_ceiling('h1', 'output', 3))
        self.assertEqual(fields(), (0.25, 3.0))
        for part, price in (('input', 0), ('input', -1), ('output', float('nan')), ('output', float('inf')),
                            ('output', True), ('output', '1'), ('cache', 1.0)):
            with self.subTest(part=part, price=price), self.assertRaises(ValueError):
                db.settings.set_price_ceiling('h1', part, price)
        with self.assertRaises(KeyError):
            db.settings.set_price_ceiling('gone', 'input', 1.0)
        self.assertTrue(db.settings.set_price_ceiling('h1', 'input', None))
        self.assertEqual(fields(), (None, 3.0))

    def test_a_database_at_49_is_backed_up_and_its_hosts_come_out_with_none(self):
        at = database.MIGRATIONS.index(database.migrate_engine) + 3
        with patch.object(database, 'MIGRATIONS', database.MIGRATIONS[:at]):
            old = DatabaseManager(str(self.path))
            old.hosts.add_host('h1', 'Router', 'https://openrouter.ai/api', False, 'openrouter')
            old.settings.set_keep_nothing('h1', True)
            old.close()
        self.assertEqual(self.version(self.path), 49)
        db = self.open()
        self.assertEqual((self.version(self.path), db.upgraded_from), (SCHEMA_VERSION, 49))
        with contextlib.closing(sqlite3.connect(db.backup_path)) as backup:
            self.assertFalse({'max_input_price', 'max_output_price'} & {
                row[1] for row in backup.execute('PRAGMA table_info(hosts)')})
        host = db.hosts.get_host('h1')
        self.assertEqual((host['keep_nothing'], host['max_input_price'], host['max_output_price']), (True, None, None))


def ceiling(host):
    return host['maxInputPrice'], host['maxOutputPrice']


class HostCallTests(CallCase):
    def test_the_calls_take_it_give_it_and_the_next_connection_has_it(self):
        made = self.gateway('openrouter')
        self.assertEqual((ceiling(made), made['capabilities']['price_ceiling'], made['capabilities']['fallback_models']),
                         ((None, None), True, 3))
        changed = self.engine.update_host({'id': made['id'], 'maxInputPrice': 0.5})
        self.assertEqual(ceiling(changed), (0.5, None))
        self.assertEqual(ceiling(self.engine.update_host({'id': made['id'], 'maxOutputPrice': 2, 'name': 'R'})), (0.5, 2))
        connection = self.runtime.context.connection(self.db.hosts.get_host(made['id']))
        self.assertEqual((connection.max_input_price, connection.max_output_price, connection.host_name), (0.5, 2.0, 'R'))
        for value in (0, -1, '1', True, float('nan'), float('inf')):
            with self.subTest(value=value), self.assertRaises(InvalidParamsError):
                self.engine.update_host({'id': made['id'], 'maxInputPrice': value, 'name': 'Other'})
        kept = self.engine.get_host({'id': made['id']})
        self.assertEqual((kept['name'], ceiling(kept)), ('R', (0.5, 2)))
        # Another type's has none, and one given another type loses it.
        gate = self.gateway(name='Gate 2')
        with self.assertRaises(InvalidParamsError) as caught:
            self.engine.update_host({'id': gate['id'], 'maxOutputPrice': 1})
        self.assertEqual(caught.exception.message, 'A host of the type Vercel AI Gateway takes no price ceiling.')
        moved = self.engine.update_host({'id': made['id'], 'provider': 'vercel', 'apiKey': 'other-secret',
                                         'url': PROVIDERS['vercel'].fixed_url})
        self.assertEqual(ceiling(moved), (None, None))

    def test_the_settings_file_carries_it_and_no_model_s_fallbacks(self):
        made = self.gateway('openrouter', maxInputPrice=0.5)
        self.db.settings.set_model_setting(made['id'], 'one', fallbacks.KEY, ['two'])
        document = self.document()
        self.assertNotIn('allback_models', json.dumps(document))
        entry, = [host for host in document['hosts'] if host['name'] == 'Gate']
        self.assertEqual(ceiling(entry), (0.5, None))
        entry.update(maxInputPrice=None, maxOutputPrice=4)
        found = self.imported(document)
        change, = found['waiting']
        self.assertEqual((change['now'], change['becomes']), ({'maxInputPrice': 0.5, 'maxOutputPrice': None},
                                                              {'maxInputPrice': None, 'maxOutputPrice': 4}))
        self.assertEqual(self.confirmed(found['importId'], [change['id']])['refused'], [])
        self.assertEqual(ceiling(self.engine.get_host({'id': made['id']})), (None, 4))
        document = self.document()
        for host in document['hosts']:
            del host['maxInputPrice'], host['maxOutputPrice']
        self.assertEqual(self.imported(document)['waiting'], [])


class ModelCallTests(ImportCase):
    def setUp(self):
        super().setUp()
        made = self.engine.add_host({'name': 'Gate', 'url': PROVIDERS['vercel'].fixed_url, 'provider': 'vercel',
                                     'apiKey': 'gateway-secret'})
        self.model = {'hostId': made['id'], 'model': 'one'}
        self.asked, self.names = [], ['one', 'two', 'three', 'four', 'five']

        def listed(connection, cancel=None, timeout=10, cancellable=None):
            self.asked.append(connection.kind)
            if self.names is None:
                raise ProviderError('The gateway is away.')
            return [{'name': name} for name in self.names]
        able = patch.object(PROVIDERS['vercel'], 'list_models', listed)
        able.start()
        self.addCleanup(able.stop)

    def change(self, *names):
        return self.engine.set_model_settings({**self.model, 'fallbacks': list(names)})['changed']

    def kept(self):
        return self.engine.get_model_settings(self.model)['fallbacks']

    def test_they_are_set_read_put_in_order_and_removed(self):
        self.assertEqual(self.kept(), [])
        self.assertTrue(self.change('two', 'three', 'four'))
        self.assertEqual(self.kept(), ['two', 'three', 'four'])
        self.assertFalse(self.change('two', 'three', 'four'))
        # The host away and a model gone from it, those kept may still be moved and taken out.
        self.names = None
        self.runtime.context.services.catalog.invalidate()
        self.assertTrue(self.change('four', 'two'))
        self.assertEqual((self.kept(), len(self.asked)), (['four', 'two'], 1))
        self.assertTrue(self.change())
        self.assertIsNone(self.db.settings.model_setting(self.model['hostId'], 'one', fallbacks.KEY))
        with self.assertRaisesRegex(Exception, 'The gateway is away.'):
            self.change('two')
        self.assertEqual(self.kept(), [])

    def test_what_cannot_be_one_is_refused_in_words_and_writes_nothing(self):
        for names, words in ((['one'], 'one cannot be its own fallback.'),
                             (['two', 'two'], 'two is among the fallback models twice.'),
                             (['two', 'gone'], 'gone is not a chat model of this host.'),
                             (['two', 'three', 'four', 'five'], 'A model may have at most 3 fallback models.')):
            with self.subTest(names=names):
                with self.assertRaises(SettingRefusedError) as caught:
                    self.engine.set_model_settings({**self.model, 'fallbacks': names, 'contextSize': 4096})
                self.assertEqual(caught.exception.message, words)
        with self.assertRaisesRegex(SettingRefusedError, 'A host of the type .* takes no fallback models'):
            desk = self.engine.add_host({'name': 'Desk', 'url': 'http://127.0.0.1:9', 'provider': 'ollama'})
            self.engine.set_model_settings({'hostId': desk['id'], 'model': 'one', 'fallbacks': ['two']})
        for wrong in (None, 'two', [3], ['']):
            with self.subTest(wrong=wrong), self.assertRaises(InvalidParamsError):
                self.engine.set_model_settings({**self.model, 'fallbacks': wrong})
        found = self.engine.get_model_settings(self.model)
        self.assertEqual((found['fallbacks'], found['contextSize']), ([], None))


class Gateway:
    """The scripted hosts as a gateway's: `details` by name are what the catalog gives, `listed` the list it holds (None for
    none held)."""
    details: dict
    listed: list | None = None

    def as_gateway(self, **details):
        self.details = details
        catalog = self.runtime.context.services.catalog

        def found(connection, name, cancel=None):
            if name not in self.details:
                raise ProviderError('Not known.')
            return self.details[name]
        for patched in (patch.object(OllamaProvider, 'capabilities', GATEWAY),
                        patch.object(catalog, 'details', found),
                        patch.object(catalog, 'cached_list', lambda connection, kind: self.listed)):
            patched.start()
            self.addCleanup(patched.stop)

    def fall(self, model, *names):
        self.runtime.context.storage.db.settings.set_model_setting('a41d', model, fallbacks.KEY, list(names))


class ChatRunTests(Gateway, ChatCase):
    def setUp(self):
        super().setUp()
        self.runtime = self  # its `context`, as the others' runtime has it
        self.as_gateway(two=NARROW, blind=NO_TOOLS)

    def sent_with(self, index=-1):
        return self.calls[index].get('fallbacks')

    def test_every_request_of_the_model_begins_again_with_it_and_says_who_answered(self):
        self.fall('one', 'two', 'blind')
        self.script.append(answering(piece('Hi.'), dict(done(100, 10), answered_by='two')))
        task = self.made()
        self.assertEqual((self.calls[-1]['model'], self.sent_with()), ('one', ['two', 'blind']))
        end, = [event for event in self.stored_of(task['id'], ev.TEXT_MESSAGE_END) if event.get('metadata')]
        self.assertIn('"answered_by": "two"', json.dumps(end))
        # Nothing of who answered is carried back: the next turn asks the first model again, of the same fallbacks.
        self.made('And then?', task['contextId'])
        self.assertEqual((self.calls[-1]['model'], self.sent_with()), ('one', ['two', 'blind']))
        self.assertNotIn('two', json.dumps(self.given()))
        # With tools, only those that take them; a name the host's list no longer holds is left out; and none without.
        self.made(settings=self.settings(tools=TOOLS))
        self.assertEqual(self.sent_with(), ['two'])
        self.listed = ['one', 'blind']
        self.made()
        self.assertEqual(self.sent_with(), ['blind'])
        self.fall('one')
        self.made()
        self.assertIsNone(self.sent_with())
        self.made(settings=self.settings('two'))
        self.assertIsNone(self.sent_with())

    def test_a_type_that_takes_none_is_sent_none(self):
        self.fall('one', 'two')
        with patch.object(OllamaProvider, 'capabilities', LOCAL_SERVER):
            self.made()
        self.assertIsNone(self.sent_with())

    def test_the_wire_holds_them_as_of_this_request_alone(self):
        self.fall('one', 'two', 'lost')
        connection = self.context.connection(self.db.hosts.get_host('a41d'))
        other = WireOptions(fallbacks=(fallback('stale', NARROW),))

        def sized(model, wire):
            return chat_run.with_sizes(self.context, connection, model, WIDE, wire)
        wire, sizes = sized('one', other)
        self.assertEqual([(each.model, each.details is None) for each in wire.fallbacks], [('two', False), ('lost', True)])
        self.assertEqual(chat_run.window_of(connection, WIDE, wire, sizes).limit, 40000)
        self.db.settings.set_model_setting('a41d', 'lost', contexts.KEY, 12000)
        wire, sizes = sized('one', other)
        self.assertEqual(chat_run.window_of(connection, WIDE, wire, sizes).limit, 12000)
        self.assertEqual(sized('two', other)[0].fallbacks, ())
        plain = WireOptions()
        self.assertIs(sized('two', plain)[0], plain)


class AgentRunTests(Gateway, SummaryCase):
    def setUp(self):
        super().setUp()
        self.runtime = self  # its `context`, as the others' runtime has it
        self.as_gateway(narrow=dict(NARROW, pricing={'prompt': '0.01', 'completion': '0.02'}), plain=NO_TOOLS)
        self.extra['small'] = WIDE

    def test_a_turn_is_sent_those_that_take_tools_and_measured_by_the_smallest(self):
        self.fall('small', 'narrow', 'plain')
        self.db.settings.set('agent.max_output_tokens', 20000)
        task = self.go(reading(1), [piece('Done.'), dict(done(100, 10), answered_by='narrow')])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual([call['fallbacks'] for call in self.calls], [['narrow']] * 2)
        self.assertEqual([call['model'] for call in self.calls], ['small'] * 2)
        self.assertEqual({call['options']['num_predict'] for call in self.calls}, {5000})
        self.assertEqual([end['context']['limit'] if 'context' in end else None for end in self.ends(task['id'])],
                         [40000] * 2)
        self.assertEqual([end.get('cost') for end in self.ends(task['id'])], [None, ev.cost(100 * 0.01 + 10 * 0.02)])

    def test_the_summary_is_asked_of_the_same_and_no_wider(self):
        sizes, _sent = self.sizes(reading(1), reading(2), reading(3), [piece('Done.'), done()])
        self.extra['small'] = WIDE
        self.details['narrow'] = dict(NARROW, context_length=self.between(sizes, 3))
        self.fall('small', 'narrow', 'plain')
        first = len(self.calls)
        task = self.go(reading(1), reading(2), reading(3), summary(), [piece('Done.'), done()])
        self.assertEqual([made['reason'] for made in self.summaries(task['id'])], [summaries.FULL])
        calls = self.calls[first:]
        self.assertEqual([call.get('fallbacks') for call in calls], [['narrow']] * 5)
        self.assertEqual([bool(call['tools']) for call in calls], [True, True, True, False, True])


class ToolRunTests(Gateway, ModelCase):
    def test_a_generate_text_call_s_request_has_them_and_names_the_one_that_answered(self):
        self.as_gateway(two=dict(NARROW, pricing={'prompt': '0.01', 'completion': '0.02'}))
        self.fall('one', 'two')
        self.script.append(lambda kwargs: iter([piece('Hi.'), dict(done(5, 7), answered_by='two')]))
        task = self.in_session('generate_text', {'prompt': 'Hi'})
        result = self.result(task)
        self.assertEqual(self.chats[-1]['fallbacks'], ['two'])
        self.assertEqual(result['text'], 'two on Local replied in place of one, stored as text#1:\nHi.')
        self.assertAlmostEqual(result['cost']['amount'], 5 * 0.01 + 7 * 0.02)


if __name__ == '__main__':
    unittest.main()
