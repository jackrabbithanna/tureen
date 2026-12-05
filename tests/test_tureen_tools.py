"""Tureen's own lookup tools (`tools.tureen`): `search_collection`, `list_models` and `view_image`, each as a `tool` run
against the test fixtures (a collection over a fake embedding host, whose provider calls are patched; hosts on a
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
from src.knowledge import new_config, passage
from src.providers import ProviderError, RequestCancelled
from src.tools import Caller, ToolContext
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
        self.assertEqual(found['kind'], 'chat')
        self.assertEqual(found['models'], [
            {'host': 'Local', 'hostId': 'a41d', 'name': 'qwen:latest', 'paid': False, 'roles': ['writer'],
             'vision': None, 'tools': True, 'structuredOutput': True},
            {'host': 'OpenRouter', 'hostId': 'b52e', 'name': 'qwen:latest', 'paid': False, 'roles': [],
             'vision': None, 'tools': True, 'structuredOutput': True},
            {'host': 'OpenRouter', 'hostId': 'b52e', 'name': 'llava:latest', 'paid': False, 'roles': [],
             'vision': True, 'tools': True, 'structuredOutput': True}])
        # `cli` keeps "any configured host": every host's every model; the default kind is chat.
        hosts = [host['id'] for host in self.runtime.context.storage.get_all_hosts()]
        found = self.listed(profile='cli')
        self.assertEqual(sorted((model['hostId'], model['name']) for model in found['models']),
                         sorted((host, entry['name']) for host in hosts for entry in CHAT_MODELS))
        # `mcp` is allowed nothing until the person allows something.
        with provider_patch('list_models', return_value=CHAT_MODELS) as asked:
            task = self.in_session('list_models', {}, profile='mcp')
            asked.assert_not_called()
        result = self.result(task)
        self.assertEqual((result['structured'], result['text'].split('\n')[0]),
                         ({'kind': 'chat', 'models': []},
                          'No models are allowed for this run. The user allows the models outside clients may use in '
                          'Tureen’s Preferences, on the MCP Clients page.'))

    def test_the_result_holds_no_address_key_or_secret(self):
        result = json.dumps(self.listed(profile='cli'))
        for word in ('127.0.0.1', 'http', 'hostname', 'credential', 'key', EMBED_HOST):
            self.assertNotIn(word, result.lower())

    def test_an_empty_catalogue_lists_nothing_and_says_so(self):
        with provider_patch('list_models', return_value=[]):
            task = self.in_session('list_models', {'kind': 'chat'})
        result = self.result(task)
        self.assertEqual(result['structured'], {'kind': 'chat', 'models': []})
        self.assertTrue(result['text'].startswith('No allowed chat models were found.'))

    def test_a_host_that_fails_is_named_and_the_others_listed(self):
        def listing(*_args, host=None, **_kwargs):
            if host.host_id == 'b52e':
                raise ProviderError('down')
            return CHAT_MODELS
        with provider_patch('list_models', side_effect=listing):
            task = self.in_session('list_models', {})
        found = self.result(task)['structured']
        self.assertEqual(found['unavailable'], ['OpenRouter'])
        self.assertNotIn('b52e', {model['hostId'] for model in found['models']})
        self.assertIn('a41d', {model['hostId'] for model in found['models']})

    def test_the_collections_are_listed_by_kind(self):
        found = self.listed({'kind': 'collections'})
        self.assertEqual(found, {'kind': 'collections', 'collections': [
            {'name': 'Notes', 'id': self.collection, 'documents': 1, 'ready': True}]})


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

    def test_three_read_tools_with_titles_descriptions_and_schemas(self):
        stores = SimpleNamespace(settings=None, runs=None)
        tools = tureen_tools(SimpleNamespace(storage=SimpleNamespace(db=stores)))[:3]  # then the model tools
        self.assertEqual([tool.name for tool in tools], ['search_collection', 'list_models', 'view_image'])
        self.assertEqual([tool.title for tool in tools], ['Search Collection', 'List Models', 'View Image'])
        self.assertEqual([tool.kind for tool in tools], ['passages', None, 'image'])
        for tool in tools:
            with self.subTest(tool=tool.name):
                self.assertEqual(tool.risk({}, ToolContext()), 'read')
                self.assertTrue(tool.description)
                self.assertEqual(tool.input_schema['type'], 'object')
                self.assertFalse(tool.input_schema['additionalProperties'])
        # One form of a handle as a value, for every tool that takes one.
        self.assertIs(tools[2].input_schema['properties']['image'], REF)
        self.assertFalse(REF['additionalProperties'])


engine_modes.over_socket(globals(), test_engine.EngineCase, {})


if __name__ == '__main__':
    unittest.main()
