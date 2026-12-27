"""Which providers a gateway's host may send a request on to (WP-352): its two privacy switches and, on the Vercel AI
Gateway, its region. Every kind of request a gateway's type sends holds them, found by the type's own methods; a refusal
said in words; the store and the upgrade, the calls and the settings file; and what is said of a model with no endpoint
in the region. No GTK."""
import ast
import contextlib
import inspect
import json
import sqlite3
import textwrap
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from src import database
from src.database import DatabaseManager
from src.engine.errors import InvalidParamsError
from src.model_summary import region_notice, summary_parts
from src.providers import PROVIDERS, ProviderError, openrouter, vercel
from src.providers.openrouter import OpenRouterProvider
from src.providers.registry import ProviderRegistry
from src.providers.vercel import VercelProvider
from src.search_reader import SCHEMA_VERSION
from test_settings_import import ImportCase
from test_upgrade import UpgradeCase

USER = [{'role': 'user', 'content': 'Hi'}]
PNG = 'iVBORw0KGgoAAAAAAAAAAAAAAAAAAAAA'
QUESTIONS = {'ok': {'type': 'noul', 'instructions': 'Is it?'}}
MODELS = [{'id': 'painter', 'type': 'image'}, {'id': 'writer', 'type': 'language', 'tags': ['image-generation']}]
STREAM = b'data: {"choices": [{"delta": {"content": "Yes."}, "finish_reason": "stop"}]}\n\ndata: [DONE]\n\n'
ALL_ON = {'keep_nothing': True, 'no_training': True, 'region': 'jp'}

PRIVACY = ('No provider of this model meets this host’s privacy switches. Choose another model, or change the switches of '
           'this host.\n')
REGION = ('No provider of this model runs it in this host’s region, Japan. Choose another model, or change the region of '
          'this host.\n')
# The gateways' refusals: each one's name, the fields it is explained for, its status, its body and its own words.
ZERO = ('No endpoints found matching your data policy (Zero data retention). Configure: '
        'https://openrouter.ai/settings/privacy')
TRAINS = ('No endpoints found matching your data policy (Free model training). Configure: '
          'https://openrouter.ai/settings/privacy')
NO_ZDR = ('No ZDR (Zero Data Retention) providers or ZDR-attested BYOK credentials available for model: painter. '
          'Providers considered: one. Switch to a ZDR-supported model or remove the ZDR requirement.')
NO_TRAINING = 'No providers that disallow prompt training available for model: painter.'
NO_REGION = ('No provider for painter supports the requested inference region. Providers considered: one, two. Choose a '
             'different model or relax the inference region constraint.')
PAID = ('Zero Data Retention (ZDR) requires a paid account. Current plan: hobby. Please purchase AI Gateway credits or '
        'upgrade your plan to access this feature.')


def policy(words, step=openrouter.DATA_POLICY):
    return {'error': {'message': words, 'code': 404, 'metadata': {
        'routing_funnel': [{'step': 'Initial Endpoints', 'endpoint_count': 1}], 'failed_routing_step': step}}}


def left_out(words, kind, name):
    return {'error': {'message': words, 'type': kind, 'param': {'message': words, 'statusCode': 400, 'name': name}}}


REFUSALS = {
    'openrouter': [({'keep_nothing': True}, 404, policy(ZERO), ZERO, PRIVACY),
                   ({'no_training': True}, 404, policy(TRAINS), TRAINS, PRIVACY)],
    'vercel': [({'keep_nothing': True}, 400, left_out(NO_ZDR, 'no_zdr_providers_available', 'NoZdrProvidersError'),
                NO_ZDR, PRIVACY),
               ({'no_training': True}, 400, left_out(NO_TRAINING, 'invalid_request_error', 'Other'), NO_TRAINING,
                PRIVACY),
               ({'region': 'jp'}, 400,
                left_out(NO_REGION, 'invalid_request_error', 'NoInferenceEndpointProvidersError'), NO_REGION, REGION)]}


class Gateway(BaseHTTPRequestHandler):
    """Answers each kind of request in the fewest words, or refuses it where `server.refusal` says so."""
    def log_message(self, *args):
        pass

    def answer(self, status, body):
        self.send_response(status)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.answer(200, json.dumps({'data': MODELS}).encode())

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get('Content-Length', 0)))
        self.server.received.append((self.path, raw.decode()))
        if self.server.refusal is not None:
            status, body = self.server.refusal
            self.answer(status, json.dumps(body).encode())
        elif json.loads(raw).get('stream'):
            self.answer(200, STREAM)
        elif self.path.endswith('/embeddings'):
            self.answer(200, b'{"data": [{"index": 0, "embedding": [0.5]}]}')
        else:
            self.answer(200, b'{"answers": {}}')


# Each method of a gateway's type that sends a body, by its name, and how each kind of request it makes is asked; a
# method not here fails `test_every_kind_of_request`, so that a kind added later is asked here too.
COMMON = {
    'chat': [lambda host: list(host.chat('writer', USER))],
    'embed': [lambda host: host.embed('embedder', ['a'])],
    'decide': [lambda host: host.decide('decider', 'yes', QUESTIONS)],
}
ASKED = {
    'openrouter': {**COMMON, 'generate_image': [
        lambda host: host.generate_image('painter', 'A dog', {'aspect_ratio': '1:1'}, [PNG])]},
    'vercel': {**COMMON, 'generate_image': [
        lambda host: host.generate_image('painter', 'A dog', {'n': 1}),
        lambda host: host.generate_image('painter', 'A dog', {'n': 1}, [PNG]),
        lambda host: host.generate_image('writer', 'A dog', {'aspect_ratio': '1:1'})]},
}
# The same requests with every field off, as they were sent before the fields were made, byte for byte.
CHAT = ('{"model": "writer", "messages": [{"role": "user", "content": "Hi"}], "stream": true, '
        '"stream_options": {"include_usage": true}')
OTHERS = {'embed': '{"model": "embedder", "input": ["a"]}',
          'decide': '{"model": "decider", "state": "yes", "questions": {"ok": {"type": "noul", "instructions": "Is it?"}}}'}
OFF = {
    'openrouter': {'chat': [CHAT + ', "provider": {"require_parameters": true}}'], **{k: [v] for k, v in OTHERS.items()},
                   'generate_image': [
                       '{"model": "painter", "prompt": "A dog", "response_format": "b64_json", '
                       '"provider": {"require_parameters": true}, "aspect_ratio": "1:1", "input_references": '
                       '[{"type": "image_url", "image_url": {"url": "data:image/png;base64,' + PNG + '"}}]}']},
    'vercel': {'chat': [CHAT + '}'], **{k: [v] for k, v in OTHERS.items()}, 'generate_image': [
        '{"model": "painter", "prompt": "A dog", "response_format": "b64_json", "n": 1}',
        '{"model": "painter", "prompt": "A dog", "n": 1, "images": [{"image_url": "data:image/png;base64,' + PNG + '"}]}',
        '{"model": "writer", "messages": [{"role": "user", "content": "A dog"}], "modalities": ["text", "image"], '
        '"stream": false, "image_config": {"aspect_ratio": "1:1"}}']},
}
# What each field adds, where a request keeps it: OpenRouter's `provider`, Vercel's `providerOptions.gateway`.
RULES = {
    'openrouter': {'keep_nothing': {'zdr': True}, 'no_training': {'data_collection': 'deny'}, 'region': {}},
    'vercel': {'keep_nothing': {'zeroDataRetention': True}, 'no_training': {'disallowPromptTraining': True},
               'region': {'inferenceRegion': {'scope': 'zone', 'geoRegion': 'jp'}}},
}


def rules_of(kind, body):
    """What a request says of its routing, `require_parameters` aside."""
    found = body.get('provider') if kind == 'openrouter' else (body.get('providerOptions') or {}).get('gateway')
    return {name: value for name, value in (found or {}).items() if name != 'require_parameters'}


def senders(cls):
    """The methods of a provider type that send a body, by its source and its parents': one that asks the transport for
    anything but a list (no data), or hands itself to a helper that does (`systemone.post(self, …)`); each with the
    endpoints it names."""
    found: dict = {}
    for owner in cls.__mro__:
        for name, function in vars(owner).items():
            if not inspect.isfunction(function):
                continue
            try:
                tree = ast.parse(textwrap.dedent(inspect.getsource(function)))
            except (OSError, TypeError):
                continue  # what a dataclass makes of itself has no source
            sends = False
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                called = node.func
                if (isinstance(called, ast.Attribute) and isinstance(called.value, ast.Attribute)
                        and called.value.attr == 'transport'):
                    data = node.args[1] if len(node.args) > 1 else next(
                        (word.value for word in node.keywords if word.arg == 'data'), None)
                    sends |= data is not None and not (isinstance(data, ast.Constant) and data.value is None)
                elif isinstance(called, ast.Attribute) and any(
                        isinstance(given, ast.Name) and given.id == 'self' for given in node.args):
                    sends = True
            if sends:
                found.setdefault(name, set()).update(
                    node.value for node in ast.walk(tree) if isinstance(node, ast.Constant)
                    and isinstance(node.value, str) and node.value.startswith('/'))
    return found


class Asked(unittest.TestCase):
    """A type bound to the loopback gateway; `sent` makes one request and gives the bodies it posted."""
    def setUp(self):
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Gateway)
        self.server.daemon_threads = True
        self.server.received, self.server.refusal = [], None
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.url = f'http://127.0.0.1:{self.server.server_port}/api'
        for cls in (OpenRouterProvider, VercelProvider):
            moved = patch.object(cls, 'fixed_url', self.url)
            moved.start()
            self.addCleanup(moved.stop)

    def host(self, kind, **fields):
        return PROVIDERS[kind](self.url, 'host', **fields)

    def sent(self, kind, ask, **fields):
        del self.server.received[:]
        ask(self.host(kind, **fields))
        return [raw for _path, raw in self.server.received]


class RequestTests(Asked):
    def test_the_gateways_alone_have_them(self):
        self.assertEqual({kind for kind, cls in PROVIDERS.items() if cls.capabilities.privacy_switches}, set(ASKED))
        self.assertEqual({kind: cls.capabilities.regions for kind, cls in PROVIDERS.items() if cls.capabilities.regions},
                         {'vercel': ('us', 'eu', 'au', 'jp')})

    def test_every_kind_of_request_a_gateway_s_type_makes_holds_every_field(self):
        for kind, asked in ASKED.items():
            found = senders(PROVIDERS[kind])
            with self.subTest(kind=kind):
                self.assertEqual(set(found), set(asked), 'a method that sends a body: ask it here, with its routing part')
            paths = set()
            whole = {name: value for rule in RULES[kind].values() for name, value in rule.items()}
            for name, asks in asked.items():
                for number, ask in enumerate(asks):
                    with self.subTest(kind=kind, method=name, request=number):
                        bodies = self.sent(kind, ask, **ALL_ON)
                        paths |= {path for path, _raw in self.server.received}
                        self.assertEqual(len(bodies), 1)
                        self.assertEqual([rules_of(kind, json.loads(raw)) for raw in bodies], [whole])
            for endpoint in set().union(*found.values()):
                with self.subTest(kind=kind, endpoint=endpoint):
                    self.assertTrue([path for path in paths if endpoint in path], 'an endpoint asked nothing here')

    def test_a_kind_of_request_added_later_is_found(self):
        class Later(OpenRouterProvider):
            def speak(self, words):
                return self.transport.request(lambda: self._address('/speech'), lambda: {'input': words}, 'POST')

            def voices(self):
                return self.transport.request(lambda: self._address('/voices'), None, 'GET')
        self.assertEqual(set(senders(Later)) - set(senders(OpenRouterProvider)), {'speak'})

    def test_each_field_alone_and_all_off_as_before(self):
        for kind, asked in ASKED.items():
            for name, asks in asked.items():
                for number, ask in enumerate(asks):
                    with self.subTest(kind=kind, method=name, request=number):
                        off = self.sent(kind, ask)
                        self.assertEqual(off, [OFF[kind][name][number]])
                        for field, rule in RULES[kind].items():
                            raw, = self.sent(kind, ask, **{field: ALL_ON[field]})
                            body = json.loads(raw)
                            self.assertEqual(rules_of(kind, body), rule)
                            # Nothing else of the request changes.
                            had = json.loads(off[0]).get('provider')
                            body.pop('providerOptions', None)
                            body.pop('provider', None)
                            self.assertEqual(dict(body, **({'provider': had} if had else {})), json.loads(off[0]))

    def test_a_region_is_nothing_to_a_type_without_one_nor_a_switch_to_one_that_is_no_gateway(self):
        for kind, cls in PROVIDERS.items():
            if cls.capabilities.privacy_switches or not hasattr(cls, 'routed'):
                continue
            with self.subTest(kind=kind):
                data = {'model': 'a'}
                self.assertIs(cls('http://127.0.0.1:9', 'h', **ALL_ON).routed(data), data)

    def test_the_connection_of_a_host_has_them_and_one_that_says_nothing_has_them_off(self):
        registry = ProviderRegistry(None, None)
        host = {'provider': 'vercel', 'hostname': self.url, 'id': 'h'}
        made = [registry.connection(record) for record in (host, dict(host, region=''), dict(host, **ALL_ON))]
        self.assertEqual([(one.keep_nothing, one.no_training, one.region) for one in made],
                         [(False, False, None)] * 2 + [(True, True, 'jp')])


class RefusalTests(Asked):
    def refused(self, kind, ask, status, body, **fields):
        self.server.refusal = status, body
        with self.assertRaises(ProviderError) as caught:
            ask(self.host(kind, **fields))
        self.assertEqual(caught.exception.status, status)
        return str(caught.exception)

    def kinds(self, kind):
        return [(name, ask) for name, asks in ASKED[kind].items() for ask in asks]

    def test_each_is_said_in_words_for_every_kind_of_request_and_only_where_its_field_is_on(self):
        for kind, refusals in REFUSALS.items():
            for fields, status, body, own, words in refusals:
                others = {name: value for name, value in ALL_ON.items() if name not in fields} if kind == 'vercel' else {
                    'region': 'jp'}
                for name, ask in self.kinds(kind):
                    with self.subTest(kind=kind, fields=fields, method=name):
                        self.assertEqual(self.refused(kind, ask, status, body, **fields), words + own)
                        self.assertEqual(self.refused(kind, ask, status, body), own)
                        self.assertEqual(self.refused(kind, ask, status, body, **others), own)

    def test_another_refusal_is_the_gateway_s_own_words(self):
        price = 'No endpoints found that satisfy the max price for this request'
        for _name, ask in self.kinds('openrouter'):
            self.assertEqual(self.refused('openrouter', ask, 404, policy(price, 'Filter by Max Price'), **ALL_ON), price)
        other = 'No available providers match the \'only\' filter: one.'
        for _name, ask in self.kinds('vercel'):
            self.assertEqual(self.refused('vercel', ask, 400, left_out(other, 'invalid_request_error', 'Other'),
                                          **ALL_ON), other)

    def test_an_account_that_may_not_ask_for_it_is_told_in_vercel_s_words_whole(self):
        body = {'error': PAID, 'type': 'permission_denied', 'statusCode': 403}
        for name, ask in self.kinds('vercel'):
            with self.subTest(method=name):
                self.assertEqual(self.refused('vercel', ask, 403, body, keep_nothing=True), PAID)


class ModelTests(unittest.TestCase):
    def test_a_model_s_regions_are_read_and_one_with_none_there_says_so(self):
        entry = {'id': 'a', 'type': 'language', 'tags': [], 'context_window': 8192, 'regions': ['eu', 'us']}
        details = vercel.describe(entry)
        self.assertEqual(details['regions'], ['eu', 'us'])
        plain = summary_parts(details)
        said = 'No endpoint in the host’s region (Japan): requests to it will be refused'
        self.assertEqual(summary_parts(details, 'eu'), plain)
        self.assertEqual(summary_parts(details, 'jp'), [*plain, said])
        for odd in (None, [], 'jp', [3], {}):
            with self.subTest(regions=odd):
                silent = vercel.describe(dict(entry, regions=odd))
                self.assertNotIn('regions', silent)
                self.assertEqual((region_notice(silent, 'jp'), region_notice(silent, None)), (said, ''))
        # Nothing before the details are known, nor of a model that does not chat.
        for unknown in (None, {'capabilities': ['image']}, {'capabilities': ['embedding']}):
            self.assertEqual(region_notice(unknown, 'jp'), '')


class StoreTests(UpgradeCase):
    def test_a_host_added_has_them_off_until_they_are_set(self):
        db = self.open()
        db.hosts.add_host('h1', 'Gate', vercel.URL, False, 'vercel')

        def fields():
            host = db.hosts.get_host('h1')
            return host['keep_nothing'], host['no_training'], host['region']
        self.assertEqual(fields(), (False, False, None))
        for change, value in ((db.settings.set_keep_nothing, True), (db.settings.set_no_training, True),
                              (db.settings.set_region, 'eu')):
            self.assertTrue(change('h1', value))
            self.assertFalse(change('h1', value))
            with self.assertRaises(KeyError):
                change('gone', value)
            with self.assertRaises(ValueError):
                change('h1', 1)
        self.assertEqual(fields(), (True, True, 'eu'))
        self.assertTrue(db.settings.set_region('h1', None))
        self.assertEqual(fields(), (True, True, None))

    def test_a_database_at_48_is_backed_up_and_its_hosts_come_out_off(self):
        at = database.MIGRATIONS.index(database.migrate_engine) + 2
        with patch.object(database, 'MIGRATIONS', database.MIGRATIONS[:at]):
            old = DatabaseManager(str(self.path))
            old.hosts.add_host('h1', 'Claude', 'https://api.anthropic.com', False, 'anthropic')
            old.settings.set_cache_hour('h1', True)
            old.close()
        self.assertEqual(self.version(self.path), 48)
        db = self.open()
        self.assertEqual((self.version(self.path), db.upgraded_from), (SCHEMA_VERSION, 48))
        with contextlib.closing(sqlite3.connect(db.backup_path)) as backup:
            self.assertFalse({'keep_nothing', 'no_training', 'region'} & {
                row[1] for row in backup.execute('PRAGMA table_info(hosts)')})
        host = db.hosts.get_host('h1')
        self.assertEqual((host['cache_hour'], host['keep_nothing'], host['no_training'], host['region']),
                         (True, False, False, None))


FIELDS = ('keepNothing', 'noTraining', 'region')


class CallCase(ImportCase):
    def gateway(self, provider='vercel', **given):
        return self.engine.add_host({'name': 'Gate', 'url': PROVIDERS[provider].fixed_url, 'provider': provider,
                                     'apiKey': 'gateway-secret', **given})

    def fields(self, host):
        return tuple(host[name] for name in FIELDS)


class CallTests(CallCase):
    def test_the_calls_take_them_give_them_and_the_next_connection_has_them(self):
        made = self.gateway()
        self.assertEqual(self.fields(made), (False, False, None))
        self.assertEqual((made['capabilities']['privacy_switches'], made['capabilities']['regions']),
                         (True, ['us', 'eu', 'au', 'jp']))
        changed = self.engine.update_host({'id': made['id'], 'keepNothing': True, 'region': 'jp'})
        self.assertEqual((self.fields(changed), changed['hasKey']), ((True, False, 'jp'), True))

        def connection():
            return self.runtime.context.connection(self.db.hosts.get_host(made['id']))
        self.assertEqual((connection().keep_nothing, connection().no_training, connection().region), (True, False, 'jp'))
        self.assertEqual(self.fields(self.engine.update_host({'id': made['id'], 'name': 'Gate 2'})), (True, False, 'jp'))
        listed, = [host for host in self.engine.list_hosts()['hosts'] if host['id'] == made['id']]
        self.assertEqual(self.fields(listed), (True, False, 'jp'))
        self.engine.update_host({'id': made['id'], 'keepNothing': False, 'noTraining': True, 'region': None})
        self.assertEqual((connection().keep_nothing, connection().no_training, connection().region), (False, True, None))
        for name, value in (('keepNothing', None), ('noTraining', 1), ('region', 3)):
            with self.subTest(name=name), self.assertRaises(InvalidParamsError):
                self.engine.update_host({'id': made['id'], name: value})

    def test_a_type_without_one_refuses_it_in_words_and_nothing_of_the_host_is_written(self):
        plain = self.engine.add_host({'name': 'Desk', 'url': 'http://127.0.0.1:9', 'provider': 'ollama',
                                      'keepNothing': False, 'noTraining': False, 'region': None})
        router, gate = self.gateway('openrouter', name='Router'), self.gateway()
        keeps = 'A host of the type {} has no switch “Only Providers That Keep Nothing”.'
        trains = 'A host of the type {} has no switch “Only Providers That Do Not Train on Requests”.'
        for host, given, words in (
                (plain, {'keepNothing': True}, keeps.format('Ollama Server')),
                (plain, {'noTraining': True}, trains.format('Ollama Server')),
                (plain, {'region': 'eu'}, 'A host of the type Ollama Server takes no region.'),
                (router, {'region': 'eu'}, 'A host of the type OpenRouter takes no region.'),
                (gate, {'region': 'mars'},
                 'A host of the type Vercel AI Gateway has no region “mars”. It has: us, eu, au, jp.')):
            with self.subTest(words=words):
                with self.assertRaises(InvalidParamsError) as caught:
                    self.engine.update_host({'id': host['id'], 'name': 'Other', **given})
                self.assertEqual(caught.exception.message, words)
                kept = self.engine.get_host({'id': host['id']})
                self.assertEqual((kept['name'], self.fields(kept)), (host['name'], (False, False, None)))
        with self.assertRaisesRegex(InvalidParamsError, 'takes no region'):
            self.engine.add_host({'name': 'New', 'url': 'http://127.0.0.1:8', 'provider': 'lmstudio', 'region': 'eu'})
        self.assertNotIn('New', [host['name'] for host in self.engine.list_hosts()['hosts']])

    def test_a_host_given_another_type_keeps_only_what_that_type_has(self):
        made = self.gateway(keepNothing=True, noTraining=True, region='eu')
        self.assertEqual(self.fields(made), (True, True, 'eu'))
        moved = self.engine.update_host({'id': made['id'], 'provider': 'openrouter', 'apiKey': 'other-secret',
                                         'url': PROVIDERS['openrouter'].fixed_url})
        self.assertEqual(self.fields(moved), (True, True, None))
        moved = self.engine.update_host({'id': made['id'], 'provider': 'ollama', 'url': 'http://127.0.0.1:9'})
        self.assertEqual(self.fields(moved), (False, False, None))


class SettingsFileTests(CallCase):
    def entry(self, document, name):
        return next(host for host in document['hosts'] if host['name'] == name)

    def test_the_file_carries_them_and_one_without_them_changes_nothing(self):
        ids = self.gateway(keepNothing=True)['id']
        document = self.document()
        entry = self.entry(document, 'Gate')
        self.assertEqual(self.fields(entry), (True, False, None))
        entry.update(keepNothing=False, noTraining=True, region='au')
        made = self.imported(document)
        change, = made['waiting']
        self.assertEqual((change['now'], change['becomes']), (
            {'keepNothing': True, 'noTraining': False, 'region': None},
            {'keepNothing': False, 'noTraining': True, 'region': 'au'}))
        self.assertEqual(self.confirmed(made['importId'], [change['id']])['refused'], [])
        self.assertEqual(self.fields(self.engine.get_host({'id': ids})), (False, True, 'au'))
        document = self.document()
        for host in document['hosts']:
            for name in FIELDS:
                del host[name]
        self.assertEqual(self.imported(document)['waiting'], [])
        self.assertEqual(self.fields(self.engine.get_host({'id': ids})), (False, True, 'au'))

    def test_one_a_type_does_not_have_is_not_importable_and_says_why(self):
        self.engine.add_host({'name': 'Plain', 'url': 'http://127.0.0.1:9', 'provider': 'ollama'})
        self.gateway()
        document = self.document()
        self.entry(document, 'Plain')['keepNothing'] = True
        self.entry(document, 'Gate')['region'] = 'mars'
        document['hosts'].append({'name': 'New', 'provider': 'lmstudio', 'shortName': None, 'url': 'http://127.0.0.1:8',
                                  'isDefault': False, 'paid': False, 'region': 'eu'})
        waiting = {change['named']['name']: change for change in self.imported(document)['waiting']}
        self.assertEqual({name: (change['importable'], change['reason']) for name, change in waiting.items()}, {
            'Plain': (False, 'A host of the type Ollama Server has no switch “Only Providers That Keep Nothing”.'),
            'Gate': (False, 'A host of the type Vercel AI Gateway has no region “mars”. It has: us, eu, au, jp.'),
            'New': (False, 'A host of the type LM Studio takes no region.')})


if __name__ == '__main__':
    unittest.main()
