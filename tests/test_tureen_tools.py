"""Tureen's own lookup tools (`tools.tureen`): `search_collection`, `list_models`, `view_image` and `read_result`, each
as a `tool` run against the test fixtures (a collection over a fake embedding host, whose provider calls are patched; hosts on a
loopback port nothing listens on), in process and over the socket. No provider is called."""
import base64
import json
import threading
import time
import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import patch

import engine_modes
import test_engine
import test_tool_executor as executor_tests
import test_tool_run as run_tests
from engine_kind import WAIT, until
from provider_fixture import provider_patch
from src import tool_run
from src.engine import events as ev
from src.engine import reader as rd
from src.engine import records as rec
from src.engine.errors import ClientNotPermittedError, SettingRefusedError
from src.knowledge import new_config, passage
from src.providers import ProviderError, RequestCancelled
from src.settings_registry import MCP_COLLECTIONS
from src.tools import Caller, ToolContext, shared
from src.tools.types import RESULT_BYTES
from src.tools.tureen import REF, ViewImage, tureen_tools
from src.vectors import vector_blob
from tool_kit import handle_tools

TUREEN = ev.TUREEN
EMBED_HOST = 'http://embed:11434'
TAG = {'name': 'embed:latest', 'digest': 'digest-one'}
TEXT = 'Alpha reference.\n\nBeta reference.'
PNG = b'\x89PNG\r\n\x1a\n' + bytes(range(64))
CHAT_MODELS = [{'name': 'qwen:latest'}, {'name': 'llava:latest', 'capabilities': ['completion', 'vision']}]


def ours(event):
    return (event.get('metadata') or {}).get(TUREEN) or {}


def add_collection(storage, name='Notes'):
    """A collection of one document, its index complete with two vectors, over the embedding host: its id."""
    db = storage.db
    if not any(host['hostname'] == EMBED_HOST for host in storage.get_all_hosts()):
        storage.add_host('Embedding host', EMBED_HOST)
    document = {'id': str(uuid.uuid4()), 'title': 'Reference', 'filename': 'reference.txt', 'text': TEXT,
                'pages': [{'page': 1, 'start': 0, 'end': len(TEXT)}], 'content_hash': str(uuid.uuid4()),
                'file_hash': None, 'created_at': time.time()}
    config = new_config(TAG['name'], TAG['digest'])
    db.knowledge.add_knowledge_document(document)
    db.knowledge.add_embedding_config(config)
    index_id = str(uuid.uuid4())
    db.knowledge.begin_knowledge_index({'id': index_id, 'document_id': document['id'], 'config_id': config['id'],
                                        'host': EMBED_HOST, 'model': TAG['name'], 'chunk_size': 1600,
                                        'overlap': 200, 'created_at': time.time()})
    middle = len(TEXT) // 2
    db.knowledge.save_embedding_batch(index_id, config['id'], 2, [
        {'id': index_id + '0', 'ordinal': 0, 'start': 0, 'end': middle, 'vector': vector_blob([1, 0])},
        {'id': index_id + '1', 'ordinal': 1, 'start': middle, 'end': len(TEXT), 'vector': vector_blob([0, 1])}])
    db.knowledge.finish_knowledge_index(index_id, 'complete')
    collection = {'id': str(uuid.uuid4()), 'name': name, 'config_id': config['id'], 'host': EMBED_HOST,
                  'host_kind': 'ollama', 'model': TAG['name'], 'chunk_size': 1600, 'overlap': 200,
                  'created_at': time.time(), 'updated_at': time.time()}
    db.knowledge.create_knowledge_collection(collection, [document['id']])
    assert db.knowledge.prepare_collection_indexes(collection['id'], [document['id']]) == []
    return collection['id']


class TureenCase(run_tests.ToolCase):
    """`tool` runs of the product's tools, with the kit's tools (those that store and take artifacts among them)
    beside them, and one collection in the library."""

    def open(self):
        self.kit.update((tool.name, tool) for tool in self.__dict__.setdefault('extra', handle_tools()))
        runtime = super().open()
        if not runtime.context.storage.db.knowledge.knowledge_collections():
            self.collection = add_collection(runtime.context.storage)
        return runtime

    def in_session(self, name, arguments, context_id=None, state=rec.COMPLETED, profile='tab'):
        """A `tool` run in the session `context_id` (a new one when None) from `profile`, reached `state`."""
        params = tool_run.send_params(name, arguments, context_id=context_id or str(uuid.uuid4()))
        engine = self.engine if profile == 'tab' else getattr(self.engine, 'inner', self.engine)
        task = engine.send(params) if profile == 'tab' else engine.send(params, profile)
        return self.reach(task['id'], state)

    def result(self, task):
        return self.last(task['id'])['result']

    def product(self, name):
        return self.runtime.context.tools.tool_set([name]).get(name)


class SearchTests(TureenCase):
    def searched(self, arguments, session=None, state=rec.COMPLETED):
        with provider_patch('list_models', return_value=[TAG]), \
                provider_patch('embed', return_value={'embeddings': [[1, 0]]}) as embed:
            task = self.in_session('search_collection', arguments, session, state)
        return task, embed

    def test_passages_are_found_stored_as_passages_1_read_back_whole_and_put_in_by_a_later_call(self):
        session = str(uuid.uuid4())
        task, embed = self.searched({'collection': 'Notes', 'query': 'Alpha?'}, session)
        self.assertEqual(embed.call_args.args[1:], (TAG['name'], 'Alpha?'))
        result = self.result(task)
        self.assertEqual((result['tool'], result['artifact']), ('search_collection', 'passages#1'))
        hits = result['structured']['hits']
        self.assertEqual([(hit['title'], hit['text'], hit['score']) for hit in hits],
                         [('Reference', TEXT[:len(TEXT) // 2], 1.0), ('Reference', TEXT[len(TEXT) // 2:], 0.0)])
        self.assertEqual(hits[0]['pages'], [1])
        joined = '\n\n'.join(passage(number, hit) for number, hit in enumerate(hits, 1))
        self.assertEqual(result['content'], [{'type': 'text', 'text': joined}])
        summary = '2 passages found in the collection Notes, stored as passages#1.'
        self.assertEqual(result['text'], summary + '\n' + json.dumps(result['structured'], separators=(',', ':'),
                                                                     ensure_ascii=False))
        self.assertEqual(result['model'], TAG['name'])
        # Stored whole, and the task points at it.
        stored = self.db.artifacts.find(session, 'passages#1')
        self.assertEqual((stored['media_type'], json.loads(self.db.artifacts.read(stored['id']))),
                         ('application/json', {'hits': hits}))
        artifact, = task['artifacts']
        self.assertEqual(artifact['name'], 'passages#1')
        self.assertEqual(artifact['parts'][1]['url'], 'tureen:artifact/' + stored['id'])
        # A later call of the session puts the passages in, whole or by a path.
        self.in_session('kit_tags', {'tags': ['{{passages#1}}', '{{passages#1.hits[1].text}}']}, session)
        self.assertEqual(self.kit['kit_tags'].calls, [{'tags': [joined, TEXT[len(TEXT) // 2:]]}])
        # By its id as well as its name; a second search of the session is passages#2.
        task, _embed = self.searched({'collection': self.collection, 'query': 'Beta?', 'count': 1}, session)
        self.assertEqual((self.result(task)['artifact'], len(self.result(task)['structured']['hits'])),
                         ('passages#2', 1))

    def test_nothing_found_is_a_result_with_no_hits_that_says_so_and_stores_nothing(self):
        session = str(uuid.uuid4())
        library = self.runtime.context.storage.library
        with patch.object(library, 'search_knowledge', return_value=[]):
            task, _embed = self.searched({'collection': 'notes', 'query': 'Gamma?'}, session)
        result = self.result(task)
        self.assertEqual(result['structured'], {'hits': []})
        self.assertTrue(result['text'].startswith('No passage in the collection Notes met the search criteria'))
        self.assertNotIn('artifact', result)
        self.assertIsNone(self.db.artifacts.find(session, 'passages#1'))
        call, = self.tool_calls(task['id'])
        self.assertEqual(call['fields']['ending'], 'ok')

    def test_an_unknown_collection_is_an_error_that_names_the_collections(self):
        with provider_patch('embed') as embed:
            task = self.in_session('search_collection', {'collection': 'Nope', 'query': 'x'}, state=rec.FAILED)
        self.assertEqual(self.failed(task['id'])[:2],
                         ('There is no collection named Nope. The collections are: Notes.', tool_run.ERROR))
        embed.assert_not_called()

    def test_the_embedding_host_failing_and_its_model_gone_are_errors_a_model_reads(self):
        for listed, embedding, words in (
                ([TAG], {'side_effect': ProviderError('The embedding server failed.')},
                 'The embedding server failed.'),
                ([], {'return_value': {'embeddings': [[1, 0]]}}, 'The embedding model is unavailable')):
            with self.subTest(words=words), provider_patch('list_models', return_value=listed), \
                    provider_patch('embed', **embedding):
                task = self.in_session('search_collection', {'collection': 'Notes', 'query': 'x'}, state=rec.FAILED)
                message, code, _figures = self.failed(task['id'])
                self.assertEqual(code, tool_run.ERROR)
                self.assertTrue(message.startswith('The search of the collection Notes failed: '), message)
                self.assertIn(words, message)
                call, = self.tool_calls(task['id'])
                self.assertEqual(call['fields']['ending'], 'error')

    def test_a_stop_during_the_search_ends_the_run_cancelled_with_nothing_left_running(self):
        reached = threading.Event()

        def embed(_provider, *_args, cancellable=None, **_kwargs):
            reached.set()
            until(lambda: cancellable.is_cancelled(), message='the search was never stopped')
            raise RequestCancelled()
        with provider_patch('list_models', return_value=[TAG]), provider_patch('embed', side_effect=embed):
            task = self.engine.send(tool_run.send_params('search_collection', {'collection': 'Notes', 'query': 'x'}))
            self.assertTrue(reached.wait(WAIT))
            self.engine.cancel_task({'id': task['id']})
            self.reach(task['id'], rec.CANCELED)
        until(lambda: not [thread for thread in threading.enumerate()
                           if thread.name == 'TureenTool search_collection'])
        call, = self.tool_calls(task['id'])
        self.assertEqual(call['fields']['state'], rd.CALL_ANSWERED)
        until(lambda: self.runtime.context.knowledge.idle)


def flat(structured):
    """The models of a `list_models` answer, each with its host's id, in order."""
    return [dict(model, hostId=host['hostId']) for host in structured['hosts'] for model in host['models']]


def store(total):
    """A scripted catalogue of `total` chat models over eight hosts, one of them OpenAI (`OPENAI`) with 95 of them
    (all of them when `total` is less), three of which hold `luna`: by host id, its names, in order."""
    openai = min(total, 95)
    names = [f'gpt-{number}-sol' for number in range(openai)]
    for place, name in zip((10, 40, 70), LUNAS):
        if place < openai:
            names[place] = name
    lists = {OPENAI: names}
    others = total - openai
    for number, (host_id, _name) in enumerate(BIG_HOSTS[1:]):
        share = others // 7 + (1 if number < others % 7 else 0)
        lists[host_id] = [f'{host_id}-model-{index:04d}' for index in range(share)]
    return lists


OPENAI = 'c0a1'
LUNAS = ('gpt-6-luna', 'gpt-5.6-luna', 'gpt-6-luna-healthcare')
# The eight hosts of the scripted catalogue: OpenAI, the test's own two, and five more, each at its own address.
BIG_HOSTS = ((OPENAI, 'OpenAI'), ('a41d', 'Local'), ('b52e', 'OpenRouter'), ('c0a2', 'Studio'), ('c0a3', 'Gateway'),
             ('c0a4', 'Lab'), ('c0a5', 'Cloud'), ('c0a6', 'Spare'))
# What the executor writes in place of a result too large to read.
UNREAD = ('too large', 'cannot be read', 'not stored')


class ListModelsTests(TureenCase):
    def listed(self, arguments=None, profile='tab', entries=CHAT_MODELS):
        with provider_patch('list_models', return_value=entries):
            task = self.in_session('list_models', arguments or {}, profile=profile)
        return self.result(task)['structured']

    def test_only_the_allowed_models_are_listed_for_each_profile_with_their_roles(self):
        settings = self.db.settings
        settings.remove_allowed_model('tab')
        settings.add_allowed_model('tab', 'a41d', 'qwen:latest')
        settings.add_allowed_model('tab', 'b52e')  # any model on that host
        settings.bind_role('writer', 'a41d', 'qwen:latest')
        found = self.listed({'kind': 'chat'})
        self.assertEqual(found, {'kind': 'chat', 'count': 3, 'listed': 3, 'hosts': [
            {'host': 'Local', 'hostId': 'a41d', 'paid': False, 'count': 1, 'models': [
                {'name': 'qwen:latest', 'roles': ['writer'], 'vision': None, 'tools': True,
                 'structuredOutput': True}]},
            {'host': 'OpenRouter', 'hostId': 'b52e', 'paid': False, 'count': 2, 'models': [
                {'name': 'qwen:latest', 'roles': [], 'vision': None, 'tools': True, 'structuredOutput': True},
                {'name': 'llava:latest', 'roles': [], 'vision': True, 'tools': True, 'structuredOutput': True}]}]})
        # `cli` keeps "any configured host": every host's every model; the default kind is chat.
        hosts = [host['id'] for host in self.runtime.context.storage.get_all_hosts()]
        found = self.listed(profile='cli')
        self.assertEqual(sorted((model['hostId'], model['name']) for model in flat(found)),
                         sorted((host, entry['name']) for host in hosts for entry in CHAT_MODELS))
        # `mcp` is allowed nothing until the person allows something.
        with provider_patch('list_models', return_value=CHAT_MODELS) as asked:
            task = self.in_session('list_models', {}, profile='mcp')
            asked.assert_not_called()
        result = self.result(task)
        self.assertEqual((result['structured'], result['text'].split('\n')[0]),
                         ({'kind': 'chat', 'count': 0, 'listed': 0, 'hosts': []},
                          'No models are allowed for this run. The user allows the models outside clients may use in '
                          'Tureen’s Preferences, on the MCP Clients page.'))

    def test_a_chat_model_says_the_thinking_it_takes_where_its_details_are_held(self):
        held = {'both': {'thinking_levels': [False, True]}, 'levels': {'thinking_levels': ['low', 'medium', 'high', 'max']},
                'none': {'capabilities': ['completion', 'tools']}, 'silent': {'context_length': 8192},
                'thinks': {'capabilities': ['completion', 'thinking']}}
        with patch.object(self.runtime.context.services.catalog, 'cached_details',
                          side_effect=lambda _connection, name: held.get(name)):
            found = self.listed({'host': 'Local'}, entries=[{'name': name} for name in (*held, 'unheld')])
        self.assertEqual({model['name']: model.get('thinking', 'left out') for model in flat(found)},
                         {'both': ['off', 'on'], 'levels': ['low', 'medium', 'high', 'max'], 'none': 'left out',
                          'silent': 'left out', 'thinks': ['off', 'on', 'low', 'medium', 'high', 'max'],
                          'unheld': 'left out'})

    def test_the_result_holds_no_address_key_or_secret(self):
        result = json.dumps(self.listed(profile='cli'))
        for word in ('127.0.0.1', 'http', 'hostname', 'credential', 'key', EMBED_HOST):
            self.assertNotIn(word, result.lower())

    def test_an_empty_catalogue_lists_nothing_and_says_so(self):
        with provider_patch('list_models', return_value=[]):
            task = self.in_session('list_models', {'kind': 'chat'})
        result = self.result(task)
        self.assertEqual(result['structured'], {'kind': 'chat', 'count': 0, 'listed': 0, 'hosts': []})
        self.assertTrue(result['text'].startswith('No allowed chat models were found.'))

    def test_a_host_that_fails_is_named_and_the_others_listed(self):
        def listing(*_args, host=None, **_kwargs):
            if host.host_id == 'b52e':
                raise ProviderError('down')
            return CHAT_MODELS
        with provider_patch('list_models', side_effect=listing):
            task = self.in_session('list_models', {})
        result = self.result(task)
        found = result['structured']
        self.assertEqual(found['unavailable'], ['OpenRouter'])
        self.assertNotIn('b52e', [host['hostId'] for host in found['hosts']])
        self.assertIn('a41d', [host['hostId'] for host in found['hosts']])
        count = found['count']
        self.assertEqual((count, found['listed']), (2 * len(found['hosts']), count))
        self.assertTrue(result['text'].startswith(f'{count} chat models may be used. These hosts did not answer: '
                                                  'OpenRouter.\n'), result['text'])

    def test_a_stop_while_the_hosts_are_asked_ends_the_run_cancelled(self):
        reached = threading.Event()

        def listing(*_args, cancellable=None, **_kwargs):
            reached.set()
            until(lambda: cancellable.is_cancelled(), message='the list was never stopped')
            raise RequestCancelled()
        with provider_patch('list_models', side_effect=listing):
            task = self.engine.send(tool_run.send_params('list_models', {}))
            self.assertTrue(reached.wait(WAIT))
            self.engine.cancel_task({'id': task['id']})
            self.reach(task['id'], rec.CANCELED)
        call, = self.tool_calls(task['id'])
        self.assertEqual(call['fields']['state'], rd.CALL_ANSWERED)

    def test_the_collections_are_listed_by_kind(self):
        found = self.listed({'kind': 'collections'})
        self.assertEqual(found, {'kind': 'collections', 'count': 1, 'listed': 1, 'collections': [
            {'name': 'Notes', 'id': self.collection, 'documents': 1, 'ready': True}]})

    def test_the_description_and_schema_say_how_to_ask_for_a_part(self):
        tool = self.product('list_models')
        for word in ('host', 'query', 'limit', 'grouped by host', 'count', 'roles', '{"host": host, "name": name}'):
            self.assertIn(word, tool.description)
        properties = tool.input_schema['properties']
        self.assertEqual(sorted(properties), ['host', 'kind', 'limit', 'query'])
        self.assertEqual((properties['limit']['minimum'], properties['limit']['maximum']), (1, 500))
        self.assertEqual(properties['query']['maxLength'], 200)
        for name in properties:
            self.assertTrue(properties[name]['description'], name)
        self.assertFalse(tool.input_schema['additionalProperties'])


class LargeListTests(TureenCase):
    """`list_models` over a scripted catalogue of eight hosts, as large as it is made (`store`), through `tool` runs:
    what the model reads (the result's text) is held to the executor's bound and to saying more than a count."""

    def open(self):
        runtime = super().open()
        for host_id, name in BIG_HOSTS:
            if self.db.hosts.get_host(host_id) is None:
                self.db.hosts.add_host(host_id, name, f'http://127.0.0.{len(name)}:9', False)
        return runtime

    def asked(self, total, arguments=None):
        """The `tool` run's result over a catalogue of `total` models; the catalogue's held lists dropped first."""
        lists = store(total)
        self.runtime.context.services.catalog.invalidate()

        def listing(*args, host=None, **_kwargs):
            return [{'name': name} for name in lists.get((args[0] if args else host).host_id, [])]
        with provider_patch('list_models', side_effect=listing) as asked:
            task = self.in_session('list_models', arguments or {})
        result = self.result(task)
        self.read_in_full(result)
        return result, asked

    def read_in_full(self, result):
        """What the model reads is within the executor's bound, the structured answer whole after the summary."""
        text = result['text']
        self.assertLessEqual(len(text.encode('utf-8')), RESULT_BYTES)
        for word in UNREAD:
            self.assertNotIn(word, text)
        summary, _newline, structured = text.partition('\n')
        self.assertEqual(json.loads(structured), result['structured'])
        self.assertTrue(summary)

    def in_order(self, total) -> list:
        """(host's name, its models) of the catalogue of `total`, in the order the store gives the hosts."""
        lists = store(total)
        return [(host['name'], lists[host['id']]) for host in self.runtime.context.storage.get_all_hosts()
                if lists.get(host['id'])]

    def bind(self):
        settings = self.db.settings
        settings.bind_role('writer', OPENAI, 'gpt-6-luna')
        settings.bind_role('orchestrator', 'c0a3', 'c0a3-model-0007')

    def test_871_models_give_every_host_s_count_and_the_roles_models(self):
        self.bind()
        result, _asked = self.asked(871)
        found = result['structured']
        self.assertEqual((found['count'], found['listed']), (871, 2))
        self.assertEqual([(host['host'], host['count']) for host in found['hosts']],
                         [(name, len(models)) for name, models in self.in_order(871)])
        self.assertIn(('OpenAI', 95), [(host['host'], host['count']) for host in found['hosts']])
        self.assertEqual(sum(host['count'] for host in found['hosts']), 871)
        self.assertEqual(sorted((model['hostId'], model['name'], model['roles']) for model in flat(found)),
                         [(OPENAI, 'gpt-6-luna', ['writer']), ('c0a3', 'c0a3-model-0007', ['orchestrator'])])
        self.assertTrue(result['text'].startswith(
            '871 chat models may be used, on 8 hosts: too many to list at once. Each host\'s count is given, and the '
            'models bound to roles. To list a part, give host, or query with a word of the name, or both; limit lists '
            'the first of them.\n'), result['text'])

    def test_a_host_and_a_word_find_the_three_names_case_aside(self):
        for arguments, names in (({'host': 'OpenAI', 'query': 'luna'}, list(LUNAS)),
                                 ({'host': 'OpenAI', 'query': 'LUNA'}, list(LUNAS)),
                                 ({'host': OPENAI, 'query': 'gpt luna'}, list(LUNAS)),
                                 ({'host': 'openai', 'query': 'luna health'}, ['gpt-6-luna-healthcare']),
                                 ({'query': 'luna'}, list(LUNAS))):
            with self.subTest(arguments=arguments):
                result, _asked = self.asked(871, arguments)
                self.assertEqual([model['name'] for model in flat(result['structured'])], names)
                self.assertEqual(result['structured']['count'], len(names))
        result, _asked = self.asked(871, {'host': 'OpenAI', 'query': 'luna'})
        self.assertTrue(result['text'].startswith('3 chat models on OpenAI whose name holds luna may be used.\n'))
        # One host's 95 fit: every one is listed, and that host alone is asked.
        result, asked = self.asked(871, {'host': 'openai'})
        found = result['structured']
        self.assertEqual((found['count'], found['listed'], [host['host'] for host in found['hosts']]),
                         (95, 95, ['OpenAI']))
        self.assertEqual([model['name'] for model in flat(found)], store(871)[OPENAI])
        self.assertEqual({call.kwargs['host'].host_id for call in asked.call_args_list}, {OPENAI})
        self.assertTrue(result['text'].startswith('95 chat models on OpenAI may be used.\n'))

    def test_every_size_fits_and_says_more_than_a_count(self):
        self.bind()
        for total in (1, 90, 5000):
            with self.subTest(total=total):
                result, _asked = self.asked(total)
                found = result['structured']
                self.assertEqual(found['count'], total)
                self.assertTrue(found['hosts'])
                if total < 100:  # these fit: every model is listed, in order
                    names = [name for _host, models in self.in_order(total) for name in models]
                    self.assertEqual([model['name'] for model in flat(found)], names)
                    self.assertEqual(found['listed'], total)
                else:
                    self.assertEqual(len(found['hosts']), 8)
                    self.assertEqual(found['listed'], 2)

    def test_a_limit_lists_the_first_and_says_how_many_of_how_many(self):
        result, _asked = self.asked(871, {'host': 'OpenAI', 'limit': 20})
        found = result['structured']
        self.assertEqual((found['count'], found['listed']), (95, 20))
        self.assertEqual([model['name'] for model in flat(found)], store(871)[OPENAI][:20])
        self.assertTrue(result['text'].startswith(
            '20 of 95 chat models on OpenAI are listed. A larger limit lists more; to find others, give query with a '
            'word of the name.\n'), result['text'])
        result, _asked = self.asked(5000, {'limit': 500})
        found = result['structured']
        listed = found['listed']
        self.assertTrue(100 < listed < 500, listed)
        names = [name for _host, models in self.in_order(5000) for name in models]
        self.assertEqual([model['name'] for model in flat(found)], names[:listed])
        self.assertEqual(found['count'], 5000)
        self.assertTrue(result['text'].startswith(f'{listed} of 5000 chat models are listed, as many as fit at once. '
                                                  'To find others, give host, or query with a word of the name, or '
                                                  'both.\n'), result['text'])

    def test_hundreds_of_hosts_still_fit_with_how_many_are_not_shown(self):
        for number in range(300):
            self.db.hosts.add_host(f'd{number:03d}', f'Many host {number}', f'http://10.0.{number // 250}.{number % 250}'
                                   ':9', False)
        every = len(self.runtime.context.storage.get_all_hosts())
        self.runtime.context.services.catalog.invalidate()
        with provider_patch('list_models', return_value=[{'name': 'm'}]):
            task = self.in_session('list_models', {})
        result = self.result(task)
        self.read_in_full(result)
        found = result['structured']
        shown = len(found['hosts'])
        self.assertTrue(0 < shown < every, shown)
        self.assertEqual((found['count'], found['listed']), (every, 0))
        self.assertIn(f'too many to list at once. The counts of {shown} of {every} hosts are given. To list a part, ',
                      result['text'])

    def test_hundreds_of_hosts_that_do_not_answer_are_named_in_part(self):
        from src.tools import tureen as tools
        for number in range(300):
            self.db.hosts.add_host(f'd{number:03d}', f'Down host {number}', f'http://10.1.{number // 250}.{number % 250}'
                                   ':9', False)
        self.runtime.context.services.catalog.invalidate()
        with provider_patch('list_models', side_effect=ProviderError('down')):
            task = self.in_session('list_models', {})
        result = self.result(task)
        self.read_in_full(result)
        found = result['structured']
        every = len(self.runtime.context.storage.get_all_hosts())
        self.assertEqual((found['count'], found['hosts'], len(found['unavailable'])), (0, [], tools.NAMED))
        self.assertTrue(result['text'].partition('\n')[0].endswith(f' and {every - tools.NAMED} more.'), result['text'])

    def test_a_host_that_is_not_one_two_of_a_name_and_one_with_nothing_allowed(self):
        self.db.hosts.add_host('e1', 'Twin', 'http://127.0.0.7:9', False)
        self.db.hosts.add_host('e2', 'twin', 'http://127.0.0.8:9', False)
        every = ', '.join(host['name'] for host in self.runtime.context.storage.get_all_hosts())
        for named, words in (
                ('Nowhere', f'There is no host named Nowhere. The hosts this run may use are: {every}.'),
                ('TWIN', 'More than one host is named TWIN. Name one by its id: e1, e2.')):
            with self.subTest(named=named), provider_patch('list_models') as asked:
                task = self.in_session('list_models', {'host': named}, state=rec.FAILED)
                self.assertEqual(self.failed(task['id'])[:2], (words, tool_run.ERROR))
                asked.assert_not_called()
                # The same words as the tools that ask a model.
                task = self.in_session('generate_text', {'prompt': 'Hi', 'model': {'host': named, 'name': 'x'}},
                                       state=rec.FAILED)
                self.assertEqual(self.failed(task['id'])[0], words)
        settings = self.db.settings
        settings.remove_allowed_model('tab')
        settings.add_allowed_model('tab', 'a41d')
        with provider_patch('list_models') as asked:
            task = self.in_session('list_models', {'host': 'OpenRouter'})
            asked.assert_not_called()
        result = self.result(task)
        self.assertEqual(result['structured'], {'kind': 'chat', 'count': 0, 'listed': 0, 'hosts': []})
        self.assertTrue(result['text'].startswith('This run may use no model on OpenRouter.'), result['text'])


class CollectionListTests(TureenCase):
    def test_collections_by_a_word_with_a_limit_as_many_as_fit_and_never_by_host(self):
        library = self.runtime.context.storage.library
        rows = library.knowledge_collections()
        more = [dict(rows[0], name=f'Archive {number:04d}', id=f'{number:08d}-0000-0000-0000-000000000000')
                for number in range(2000)]
        with patch.object(library, 'knowledge_collections', return_value=rows + more):
            whole = self.result(self.in_session('list_models', {'kind': 'collections'}))
            found = self.result(self.in_session('list_models', {'kind': 'collections', 'query': 'notes'}))
            limited = self.result(self.in_session('list_models', {'kind': 'collections', 'limit': 3}))
        for result in (whole, found, limited):
            text = result['text']
            self.assertLessEqual(len(text.encode('utf-8')), RESULT_BYTES)
            for word in UNREAD:
                self.assertNotIn(word, text)
        listed = whole['structured']['listed']
        self.assertEqual(whole['structured']['count'], 2001)
        self.assertTrue(0 < listed < 2001)
        self.assertEqual([entry['name'] for entry in whole['structured']['collections']],
                         ['Notes', *(f'Archive {number:04d}' for number in range(listed - 1))])
        self.assertTrue(whole['text'].startswith(f'{listed} of 2001 collections are listed. To find others, give '
                                                 'query with a word of the name.\n'), whole['text'])
        self.assertEqual(found['structured'], {'kind': 'collections', 'count': 1, 'listed': 1, 'collections': [
            {'name': 'Notes', 'id': self.collection, 'documents': 1, 'ready': True}]})
        self.assertTrue(found['text'].startswith('1 collection whose name holds notes.\n'), found['text'])
        self.assertEqual((limited['structured']['count'], limited['structured']['listed']), (2001, 3))
        task = self.in_session('list_models', {'kind': 'collections', 'host': 'Local'}, state=rec.FAILED)
        self.assertEqual(self.failed(task['id'])[:2], ('Collections have no host: list_models with kind '
                                                       '"collections" takes none.', tool_run.ERROR))


class ViewImageTests(TureenCase):
    def store_image(self, session):
        task = self.in_session('kit_store', {'kind': 'image', 'data': base64.b64encode(PNG).decode(),
                                             'media_type': 'image/png'}, session)
        return self.result(task)['artifact']

    def test_an_image_of_the_session_is_returned_as_an_image_part_naming_the_same_artifact(self):
        session = str(uuid.uuid4())
        self.assertEqual(self.store_image(session), 'image#1')
        tool = self.product('view_image')
        given = []
        original = tool.run

        def run(args, ctx, cancel):
            made = original(args, ctx, cancel)
            given.append(made)
            return made
        tool.run = run
        try:
            task = self.in_session('view_image', {'image': {'ref': 'image#1'}}, session)
        finally:
            del tool.run
        made, = given
        self.assertEqual(made.content, [{'type': 'image', 'data': base64.b64encode(PNG).decode(),
                                         'mimeType': 'image/png'}])
        self.assertEqual(made.artifact, 'image#1')
        result = self.result(task)
        self.assertEqual((result['artifact'], result['text']), ('image#1', f'image#1: a image/png image of {len(PNG)} bytes.'))
        self.assertNotIn('content', result)  # bytes are not kept in the log
        stored = self.db.artifacts.find(session, 'image#1')
        artifact, = task['artifacts']
        self.assertEqual((artifact['name'], artifact['parts'][1]['url']), ('image#1', 'tureen:artifact/' + stored['id']))
        self.assertIsNone(self.db.artifacts.find(session, 'image#2'))  # no copy
        log = json.dumps([event for _s, event in self.stored(task['id'])])
        self.assertNotIn(base64.b64encode(PNG).decode(), log)

    def test_a_ref_that_is_no_image_is_an_error(self):
        session = str(uuid.uuid4())
        self.in_session('kit_store', {'kind': 'text', 'text': 'a fox'}, session)
        task = self.in_session('view_image', {'image': {'ref': 'text#1'}}, session, rec.FAILED)
        self.assertEqual(self.failed(task['id'])[:2],
                         ('text#1 is text/plain, not an image, so it cannot be viewed.', tool_run.ERROR))

    def test_a_ref_with_anything_beside_its_handle_does_not_fit_and_the_run_is_rejected(self):
        session = str(uuid.uuid4())
        self.store_image(session)
        self.in_session('view_image', {'image': {'ref': 'image#1', 'artifactId': 'x'}}, session, rec.REJECTED)

    def test_an_unknown_handle_is_an_argument_error_from_the_executor(self):
        task = self.in_session('view_image', {'image': {'ref': 'image#9'}}, state=rec.FAILED)
        message, code, _figures = self.failed(task['id'])
        self.assertEqual(code, tool_run.INVALID)
        self.assertTrue(message.startswith('There is no artifact image#9 in this session.'), message)

    def test_a_model_that_cannot_see_is_refused_and_one_that_can_or_is_not_known_is_shown(self):
        tool = ViewImage()
        value = {'ref': 'image#1', 'artifactId': 'a', 'url': 'tureen:artifact/a', 'mediaType': 'image/png',
                 'size': len(PNG)}

        def context(caller):
            return ToolContext(read_artifact=lambda _id: (PNG, 'image/png'), caller=caller)
        refused = tool.run({'image': value}, context(Caller('a41d', 'qwen', sees_images=False)), None)
        self.assertEqual(refused.error, 'The model qwen cannot see images, so it cannot view image#1.')
        self.assertEqual(refused.content, [])
        for caller in (None, Caller('a41d', 'llava', True), Caller('a41d', 'mystery')):
            with self.subTest(caller=caller):
                shown = tool.run({'image': value}, context(caller), None)
                self.assertIsNone(shown.error)
                self.assertEqual(shown.content[0]['type'], 'image')


class CallerTests(executor_tests.ExecutorCase):
    """The calling model reaches `view_image` through the executor, as the chat's loop will hand it (`caller=`)."""

    def open(self):
        self.kit.update((tool.name, tool) for tool in self.__dict__.setdefault('extra', handle_tools()))
        return super().open()

    def viewing(self, caller):
        def action(context):
            tools = self.runtime.context.tools.tool_set(['view_image'])
            made = self.executor.run_calls(context, tools, [executor_tests.call('view_image',
                                                                                  {'image': {'ref': 'image#1'}})],
                                           caller=caller)
            self.rounds.append(made)
            return made.ask
        return action

    def test_a_calling_model_that_cannot_see_gets_an_error_and_one_that_sees_gets_the_image(self):
        session = str(uuid.uuid4())
        stored = executor_tests.call('kit_store', {'kind': 'image', 'data': base64.b64encode(PNG).decode(),
                                                   'media_type': 'image/png'})
        self.run_script([[self.calling([stored])]], context_id=session)
        self.run_script([[self.viewing(Caller('a41d', 'qwen', sees_images=False))]], context_id=session)
        refused, = self.rounds[-1].settled
        self.assertEqual((refused.ending, refused.content),
                         ('error', 'The model qwen cannot see images, so it cannot view image#1.'))
        self.run_script([[self.viewing(Caller('a41d', 'llava', sees_images=True))]], context_id=session)
        shown, = self.rounds[-1].settled
        self.assertEqual((shown.ending, shown.metadata['artifact']), ('ok', 'image#1'))
        self.assertEqual(shown.result.content[0]['mimeType'], 'image/png')


NOT_SHARED = ('No collection is shared with outside clients. The user shares collections in Tureen’s Preferences, on the MCP '
              'Clients page.')


class SharedCollectionTests(TureenCase):
    """What a run of an outside client meets of the library (`tools.shared`, step 17, WP-361): the collections the person
    shares, and nothing of the others, their names and ids among it."""

    def setUp(self):
        super().setUp()
        self.secret = self.add('Secret papers')

    def add(self, name):
        return add_collection(self.runtime.context.storage, name)

    def share(self, *collection_ids):
        self.engine.set_setting({'key': MCP_COLLECTIONS, 'value': list(collection_ids)})

    def ask(self, name, arguments, state=rec.COMPLETED, profile='mcp'):
        with provider_patch('list_models', return_value=[TAG]), \
                provider_patch('embed', return_value={'embeddings': [[1, 0]]}):
            return self.in_session(name, arguments, state=state, profile=profile)

    def collections(self, profile='mcp', **arguments):
        """`list_models`'s collections: (their names, the first line of the words)."""
        task = self.ask('list_models', {'kind': 'collections', **arguments}, profile=profile)
        result = self.result(task)
        found = result['structured']
        self.assertEqual((found['count'], found['listed']), (len(found['collections']),) * 2)
        if profile == 'mcp':
            self.assertNotIn(self.secret, json.dumps(self.stored(task['id'])))
            self.assertNotIn('Secret', json.dumps(self.stored(task['id'])))
        return [entry['name'] for entry in found['collections']], result['text'].split('\n')[0]

    def refused(self, named):
        """The words that refuse a search of `named`, and everything the run's log holds."""
        task = self.ask('search_collection', {'collection': named, 'query': 'x'}, rec.FAILED)
        return self.failed(task['id'])[0], json.dumps(self.stored(task['id']), ensure_ascii=False)

    def test_the_one_place_gives_a_client_the_shared_and_every_other_run_all(self):
        app = self.runtime.context
        self.share(self.collection)
        for profile, seen in (('mcp', [self.collection]), *((each, [self.collection, self.secret])
                                                           for each in ('tab', 'cli', 'agent', None))):
            with self.subTest(profile=profile):
                self.assertEqual([row['id'] for row in shared.collections(app, self.db.settings, profile)], seen)
                self.assertEqual([shared.may_see(app, self.db.settings, profile, each) for each in (self.collection, self.secret, 'none')],
                                 [True, self.secret in seen, False])
        # One shared whose collection is gone is passed over; the next change of the list is not kept from being made.
        self.share(self.collection, self.secret)
        self.engine.delete_collection({'id': self.collection})
        self.assertEqual([row['id'] for row in shared.collections(app, self.db.settings, 'mcp')], [self.secret])
        self.assertFalse(shared.may_see(app, self.db.settings, 'mcp', self.collection))
        self.share(self.collection)
        self.assertEqual(shared.collections(app, self.db.settings, 'mcp'), [])

    def test_no_other_run_reads_the_setting(self):
        settings, asked = self.db.settings, []
        kept = settings.resolve_global

        def resolve(key, profile):
            asked.append(key)
            return kept(key, profile)
        with patch.object(settings, 'resolve_global', resolve):
            for profile in ('tab', 'cli', 'agent'):
                with self.subTest(profile=profile):
                    if profile != 'agent':  # no client starts a `tool` run from it
                        self.assertEqual(self.collections(profile), (['Notes', 'Secret papers'], '2 collections.'))
                        task = self.ask('search_collection', {'collection': 'secret papers', 'query': 'x'},
                                        profile=profile)
                        self.assertIn('found in the collection Secret papers', self.result(task)['text'])
                    self.assertEqual(len(shared.collections(self.runtime.context, settings, profile)), 2)
            self.assertNotIn(MCP_COLLECTIONS, asked)
            shared.collections(self.runtime.context, settings, 'mcp')
            self.assertIn(MCP_COLLECTIONS, asked)

    def test_a_client_lists_the_shared_alone(self):
        self.assertEqual(self.collections(), ([], NOT_SHARED))
        said = 'No collection whose name holds notes was found.'
        self.assertEqual(self.collections(query='notes'), ([], said + NOT_SHARED[NOT_SHARED.index(' The user'):]))
        self.share(self.collection)
        self.assertEqual(self.collections(), (['Notes'], '1 collection.'))
        self.assertEqual(self.collections(query='notes'), (['Notes'], '1 collection whose name holds notes.'))
        self.assertEqual(self.collections(query='papers'), ([], 'No collection whose name holds papers was found.'))
        self.share()
        self.engine.delete_collection({'id': self.collection})
        self.engine.delete_collection({'id': self.secret})
        self.assertEqual(self.collections(), ([], NOT_SHARED))
        self.assertEqual(self.collections('tab'), ([], 'The library has no collections.'))

    def test_a_client_searches_the_shared_and_meets_any_other_as_one_there_is_not(self):
        self.assertEqual(self.refused('Notes')[0], f'There is no collection named Notes. {NOT_SHARED}')
        self.share(self.collection)
        for named in ('notes', self.collection):
            task = self.ask('search_collection', {'collection': named, 'query': 'Alpha?'})
            self.assertTrue(self.result(task)['text'].startswith('2 passages found in the collection Notes'))
        nobody = self.refused('Nobody')[0]
        self.assertEqual(nobody, 'There is no collection named Nobody. The collections are: Notes.')
        for named, other in (('Secret papers', self.secret), (self.secret, 'Secret papers')):
            with self.subTest(named=named):
                said, logged = self.refused(named)
                self.assertEqual(said, nobody.replace('Nobody', named))
                self.assertNotIn(other, logged)

    def test_two_of_one_name_are_told_apart_only_where_both_are_shared(self):
        twin = self.add('Notes')
        self.share(twin)
        task = self.ask('search_collection', {'collection': 'Notes', 'query': 'Alpha?'})
        self.assertTrue(self.result(task)['text'].startswith('2 passages found in the collection Notes'))
        self.assertNotIn(self.collection, json.dumps(self.stored(task['id'])))
        self.share(twin, self.collection)
        said, _logged = self.refused('Notes')
        self.assertTrue(said.startswith('More than one collection is named Notes. Name one by its id: '), said)
        self.assertEqual({part.strip(' .') for part in said.split('id:')[1].split(',')}, {twin, self.collection})

    def test_a_change_holds_from_the_next_call_of_a_run_under_way(self):
        self.share(self.collection)
        ctx, tool = ToolContext(profile='mcp', settings={MCP_COLLECTIONS: [self.collection, self.secret]}), \
            self.product('list_models')
        self.assertEqual(tool.run({'kind': 'collections'}, ctx, None).structured['count'], 1)
        self.share()
        self.assertEqual(tool.run({'kind': 'collections'}, ctx, None).summary, NOT_SHARED)
        self.assertEqual(self.product('search_collection').run({'collection': 'Notes', 'query': 'x'}, ctx, None).error,
                         f'There is no collection named Notes. {NOT_SHARED}')

    def test_the_setting_names_collections_there_are_and_is_the_window_s_to_set(self):
        with self.assertRaises(SettingRefusedError) as raised:
            self.share(self.collection, 'elsewhere')
        self.assertEqual(str(raised.exception), f'{MCP_COLLECTIONS}: no collection here has the id elsewhere.')
        self.assertEqual(self.db.settings.resolve(MCP_COLLECTIONS, 'mcp').value, [])
        command = self.client_of('command')
        for method, params in (('set_setting', {'key': MCP_COLLECTIONS, 'value': [self.collection]}),
                               ('clear_setting', {'key': MCP_COLLECTIONS})):
            with self.subTest(method=method), self.assertRaises(ClientNotPermittedError):
                getattr(command, method)(params)


class RestartTests(TureenCase):
    def test_a_run_waiting_across_a_restart_finds_the_product_s_tool_without_registering_it_again(self):
        self.db.settings.set('approval.read', 'always')
        task = self.in_session('list_models', {'kind': 'collections'}, state=rec.AUTH_REQUIRED)
        item, = self.asked(task['id'])
        self.assertEqual((ours(item)['tool'], ours(item)['risk']), ('list_models', 'read'))
        self.restart()  # the test registers only the kit again; the product's tools are the runtime's own
        self.assertIn('list_models', self.runtime.context.tools.names('tureen'))
        self.respond(task['id'], 'allow_once')
        self.reach(task['id'], rec.COMPLETED)
        self.assertEqual(self.result(task)['structured']['collections'][0]['name'], 'Notes')


class SourceTests(unittest.TestCase):
    """The source as made, with no runtime."""

    def test_four_read_tools_with_titles_descriptions_and_schemas(self):
        stores = SimpleNamespace(settings=None, runs=None)
        tools = tureen_tools(SimpleNamespace(storage=SimpleNamespace(db=stores)))[:4]  # then the model tools
        self.assertEqual([tool.name for tool in tools], ['search_collection', 'list_models', 'view_image',
                                                         'read_result'])
        self.assertEqual([tool.title for tool in tools], ['Search Collection', 'List Models', 'View Image',
                                                          'Read Stored Result'])
        self.assertEqual([tool.kind for tool in tools], ['passages', None, 'image', None])
        self.assertEqual([tool.read_only for tool in tools], [True, True, True, True])
        for tool in tools:
            with self.subTest(tool=tool.name):
                self.assertEqual(tool.risk({}, ToolContext()), 'read')
                self.assertTrue(tool.description)
                self.assertEqual(tool.input_schema['type'], 'object')
                self.assertFalse(tool.input_schema['additionalProperties'])
        # One form of a handle as a value, for every tool that takes one.
        self.assertIs(tools[2].input_schema['properties']['image'], REF)
        self.assertEqual(tools[3].input_schema['properties']['result'], dict(REF, description='The stored result, as '
                                                                                          '{"ref": "text#3"}.'))
        self.assertEqual(tools[3].input_schema['required'], ['result'])
        self.assertFalse(REF['additionalProperties'])


engine_modes.over_socket(globals(), test_engine.EngineCase, {})


if __name__ == '__main__':
    unittest.main()
