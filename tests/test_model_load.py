"""Models loaded and unloaded on an LM Studio host (WP-355), against a loopback server that answers as one did on
2026-12-26: what the type reads of the loaded copies, a load with a size and without, an unload, its refusals and a server
too old for them; the engine's calls, a load being a job that holds the model; and the context a request is measured by
after a load. No GTK."""
import contextlib
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from engine_kind import until
from src import chat_run
from src.agent import context as contexts
from src.engine import own
from src.engine.errors import (HostError, HostNotFoundError, InvalidParamsError, ModelBusyError,
                               UnsupportedOperationError)
from src.providers import PROVIDERS, LMStudioProvider, ProviderError
from src.tools.tureen import cannot_send
from test_settings_import import ImportCase

GEMMA, OTHER, EMBEDDER = 'google/gemma-4-e2b', 'other/small', 'text-embedding-one'
MOST, DEFAULT = 131072, 8192
NOT_LOADED = "Model with instance identifier 'no-such-instance' is not loaded."
NOT_FOUND = 'Model bogus/no-such-model not found in downloaded models'
TOO_LARGE = ("Failed to load LLM 'google/gemma-4-e2b': Error: Model loading was stopped due to insufficient system "
             'resources. Under the current settings, this model requires approximately 1.23 TB of memory.')
TOO_OLD = ('This LM Studio is too old to say which models are loaded, and to load and unload them. Update LM Studio.')
BUSY = 'A chat or embedding job is using this model in Tureen.'
LIST = '/api/v1/models'


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def answer(self, status, body):
        raw = json.dumps(body).encode()
        self.send_response(status)
        self.send_header('Content-Length', str(len(raw)))
        self.end_headers()
        with contextlib.suppress(BrokenPipeError, ConnectionResetError):  # an asker that went away
            self.wfile.write(raw)

    def do_GET(self):
        self.server.studio.received.append((self.path, None))
        self.answer(200, {'models': self.server.studio.listing()})

    def do_POST(self):
        studio = self.server.studio
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        studio.received.append((self.path, body))
        action = {LIST + '/load': studio.load, LIST + '/unload': studio.unload}.get(self.path)
        if action is None or studio.old:
            self.answer(studio.old or 404, {'error': f'Unexpected endpoint or method. (POST {self.path})'})
        else:
            self.answer(*action(body))


class Studio:
    """A scripted LM Studio: a load adds a copy each time, whatever is loaded, as the real one does."""

    def __init__(self):
        self.copies = {GEMMA: [], OTHER: [], EMBEDDER: []}  # key -> [(id, context)]
        self.received: list = []
        self.old = None          # the status an old one answers the calls with; its list says nothing of copies
        self.refusal = None      # (status, type, words) for the next loads
        self.free = threading.Event()  # a load waits for it
        self.free.set()
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.server.studio = self
        self.url = f'http://127.0.0.1:{self.server.server_address[1]}'
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.free.set()
        self.server.shutdown()
        self.server.server_close()

    def listing(self):
        return [{'key': key, 'type': 'embedding' if key == EMBEDDER else 'llm', 'max_context_length': MOST,
                 **({} if self.old else {'loaded_instances': [
                     {'id': name, 'config': {'context_length': size, 'parallel': 4}} for name, size in copies]})}
                for key, copies in self.copies.items()]

    def load(self, body):
        self.free.wait(20)
        if self.refusal:
            status, kind, words = self.refusal
            return status, {'error': {'type': kind, 'message': words}}
        copies = self.copies.get(body['model'])
        if copies is None:
            return 404, {'error': {'type': 'model_not_found', 'message': NOT_FOUND}}
        taken, number = {name for name, _size in copies}, 1
        while (name := body['model'] if number == 1 else f'{body["model"]}:{number}') in taken:
            number += 1
        size = body.get('context_length', DEFAULT)
        copies.append((name, size))
        return 200, {'type': 'llm', 'instance_id': name, 'load_time_seconds': 3.06, 'status': 'loaded',
                     'load_config': {'context_length': size, 'parallel': 4}}

    def unload(self, body):
        name = body['instance_id']
        for copies in self.copies.values():
            for copy in copies:
                if copy[0] == name:
                    copies.remove(copy)
                    return 200, {'instance_id': name}
        return 404, {'error': {'type': 'model_not_found',
                               'message': f"Model with instance identifier '{name}' is not loaded."}}

    @property
    def sent(self):
        """The loads and unloads asked, in order: the action and the body."""
        return [(path.rsplit('/', 1)[1], body) for path, body in self.received if body is not None]


class Served:
    """A test case with a scripted LM Studio, `self.studio`."""

    def serve_studio(self):
        self.studio = Studio()
        self.addCleanup(self.studio.close)


class TypeTests(Served, unittest.TestCase):
    def setUp(self):
        self.serve_studio()
        self.provider = LMStudioProvider(self.studio.url)

    def test_the_list_is_read_into_what_is_loaded_the_first_copy_first(self):
        self.assertEqual(self.provider.running(), [])
        self.assertEqual(self.provider.load_state(GEMMA), (MOST, []))
        self.studio.copies[GEMMA] = [(GEMMA, 4096), (GEMMA + ':2', 8192)]
        self.studio.copies[EMBEDDER] = [(EMBEDDER, 2048)]
        copies = [{'name': GEMMA, 'instance': GEMMA, 'context_length': 4096},
                  {'name': GEMMA, 'instance': GEMMA + ':2', 'context_length': 8192}]
        self.assertEqual(self.provider.running(), copies + [
            {'name': EMBEDDER, 'instance': EMBEDDER, 'context_length': 2048}])
        self.assertEqual(self.provider.load_state(GEMMA), (MOST, copies))
        self.assertEqual(self.provider.load_state('nothing'), (None, []))
        self.assertEqual(self.provider.show_model(GEMMA)['context_length'], 4096)
        self.assertEqual({path for path, _body in self.studio.received}, {LIST})
        # A size that is no size is left out, and what is no copy.
        with patch.object(self.studio, 'listing', return_value=[{'key': GEMMA, 'loaded_instances': [
                {'id': 'a', 'config': {'context_length': '9'}}, {'id': 'b'}, {'config': {}}, 'c']}]):
            self.assertEqual(self.provider.running(), [{'name': GEMMA, 'instance': 'a'}, {'name': GEMMA, 'instance': 'b'}])

    def test_a_load_with_a_size_and_without_and_an_unload(self):
        self.assertEqual(self.provider.load(GEMMA, 32768), {'name': GEMMA, 'instance': GEMMA, 'context_length': 32768})
        self.assertEqual(self.provider.load(GEMMA), {'name': GEMMA, 'instance': GEMMA + ':2', 'context_length': DEFAULT})
        self.provider.unload(GEMMA + ':2')
        self.assertEqual(self.studio.sent, [
            ('load', {'model': GEMMA, 'context_length': 32768, 'echo_load_config': True}),
            ('load', {'model': GEMMA, 'echo_load_config': True}), ('unload', {'instance_id': GEMMA + ':2'})])
        self.assertEqual(self.studio.copies[GEMMA], [(GEMMA, 32768)])
        # An address written with the suffix is the same server.
        self.assertEqual(LMStudioProvider(self.studio.url + '/v1').load(OTHER)['instance'], OTHER)

    def test_its_refusals_are_said_in_its_own_words(self):
        def refused(words, status, call, *args):
            with self.subTest(words=words), self.assertRaises(ProviderError) as caught:
                call(*args)
            self.assertEqual((str(caught.exception), caught.exception.status), (words, status))
        refused(NOT_LOADED, 404, self.provider.unload, 'no-such-instance')
        refused(NOT_FOUND, 404, self.provider.load, 'bogus/no-such-model')
        self.studio.refusal = (500, 'model_load_failed', TOO_LARGE)
        refused(TOO_LARGE, 500, self.provider.load, GEMMA, 100_000_000)

    def test_an_old_server_is_said_to_be_one(self):
        for status in (404, 405):
            self.studio.old = status
            for call in (self.provider.running, lambda: self.provider.load_state(GEMMA),
                         lambda: self.provider.load(GEMMA), lambda: self.provider.unload(GEMMA)):
                with self.assertRaises(ProviderError) as caught:
                    call()
                self.assertEqual(str(caught.exception), TOO_OLD)
        self.assertEqual([entry['name'] for entry in self.provider.list_models()], [GEMMA, OTHER, EMBEDDER])
        with patch.object(self.studio, 'listing', return_value=[]):  # a server with no model is not an old one
            self.assertEqual(self.provider.running(), [])

    def test_a_load_that_is_not_answered_in_time_says_that_it_may_go_on(self):
        self.studio.free.clear()
        with self.assertRaisesRegex(ProviderError, 'not loaded within 0 minutes. The server may still be loading it.'):
            self.provider.load(GEMMA, timeout=1)

    def test_only_this_type_loads_when_asked(self):
        self.assertEqual([kind for kind, cls in PROVIDERS.items() if cls.capabilities.loads_models], ['lmstudio'])
        self.assertFalse(LMStudioProvider.capabilities.context_size or LMStudioProvider.capabilities.model_management)


class CallTests(Served, ImportCase):
    def setUp(self):
        super().setUp()
        self.serve_studio()
        self.host = self.engine.add_host({'name': 'Studio', 'url': self.studio.url, 'provider': 'lmstudio'})
        self.model = {'hostId': self.host['id'], 'model': GEMMA}
        self.models = self.runtime.context.services.models
        self.row = self.runtime.context.storage.get_host(self.host['id'])

    def give(self, size):
        self.engine.set_model_settings({**self.model, 'contextSize': size})

    def ended(self, answer):
        def job():
            return self.engine.get_job({'id': answer['jobId']})
        until(lambda: job()['state'] not in ('queued', 'working'))
        return job()

    def load(self, **given):
        return self.ended(self.engine.load_model({**self.model, **given}))

    def loaded(self):
        return [(each['name'], each['instance'], each.get('context_length'), each['busy'])
                for each in self.engine.running_models({'hostId': self.host['id']})['models']]

    def details(self):
        return self.engine.get_model(self.model)['details']

    def test_a_model_is_loaded_at_the_size_given_shown_so_and_measured_by_it(self):
        self.assertNotIn('context_length', self.details())  # in the catalog now, and told anew by the load
        self.give(32768)
        self.studio.received.clear()
        job = self.load()
        self.assertEqual((job['kind'], job['state'], job['title'], job['hostId'], job['result']),
                         ('load', 'completed', GEMMA, self.host['id'], {'instance': GEMMA, 'contextSize': 32768}))
        self.assertEqual(self.studio.sent, [('load', {'model': GEMMA, 'context_length': 32768, 'echo_load_config': True})])
        self.assertEqual(self.loaded(), [(GEMMA, GEMMA, 32768, False)])
        self.assertEqual(self.details()['context_length'], 32768)
        connection = self.runtime.context.connection(self.row)

        def window():
            sizes = contexts.Sizes(contexts.given_context(self.db.settings, self.host['id'], GEMMA), 128000)
            return chat_run.window_of(connection, self.details(), chat_run.WireOptions(), sizes)
        self.assertEqual(window(), contexts.Window(32768, 32768, contexts.PERSON))
        # With none given it is still the size it is loaded with, and a larger one does not raise it.
        self.give(None)
        self.assertEqual(window(), contexts.Window(32768, 32768, contexts.HOST))
        self.give(65536)
        self.assertEqual(window().limit, 32768)
        self.assertFalse(self.models.reserved or self.models.loading)

    def test_with_no_size_given_none_is_sent_and_what_is_loaded_is_not_loaded_again(self):
        self.assertEqual(self.load()['result'], {'instance': GEMMA, 'contextSize': DEFAULT})
        self.assertNotIn('context_length', self.studio.sent[0][1])
        for given, again in ((None, False), (None, True), (DEFAULT, False), (DEFAULT, True)):
            with self.subTest(given=given, again=again):
                self.give(given)
                self.assertEqual(self.load(reload=again)['state'], 'completed')
        self.assertEqual((len(self.studio.sent), self.studio.copies[GEMMA]), (1, [(GEMMA, DEFAULT)]))

    def test_at_another_size_it_is_refused_and_a_reload_unloads_every_copy_first(self):
        self.studio.copies[GEMMA] = [(GEMMA, 4096), (GEMMA + ':2', 32768)]
        self.studio.copies[OTHER] = [(OTHER, 4096)]
        self.give(32768)
        self.assertEqual(self.load()['error'], 'This model is loaded already, with another context size (4096). Reload it '
                                               'to load it with yours.')
        self.assertEqual(self.studio.sent, [])
        self.assertEqual(self.load(reload=True)['result'], {'instance': GEMMA, 'contextSize': 32768})
        self.assertEqual([action for action, _body in self.studio.sent], ['unload', 'unload', 'load'])
        self.assertEqual((self.studio.copies[GEMMA], self.studio.copies[OTHER]), ([(GEMMA, 32768)], [(OTHER, 4096)]))

    def test_a_size_over_the_most_the_model_takes_is_refused_before_anything_is_sent(self):
        self.studio.copies[GEMMA] = [(GEMMA, 4096)]
        self.give(MOST + 1)
        for again in (False, True):
            job = self.load(reload=again)
            self.assertEqual((job['state'], job['error']), (
                'failed', 'The context size you gave this model, 131073, is more than the 131072 it takes.'))
        self.assertEqual((self.studio.sent, self.studio.copies[GEMMA]), ([], [(GEMMA, 4096)]))

    def test_a_failed_load_says_the_server_s_words_and_lets_the_model_go(self):
        self.studio.refusal = (500, 'model_load_failed', TOO_LARGE)
        self.assertEqual(self.load()['error'], TOO_LARGE)
        self.studio.refusal = None
        self.assertEqual(self.ended(self.engine.load_model({**self.model, 'model': 'bogus/no-such-model'}))['error'],
                         NOT_FOUND)
        self.studio.old = 404
        self.assertEqual(self.load()['error'], TOO_OLD)
        self.assertFalse(self.models.reserved or self.models.loading)

    def test_a_model_at_work_is_neither_loaded_reloaded_nor_unloaded(self):
        self.studio.copies[GEMMA] = [(GEMMA, 4096)]
        self.give(32768)
        claim = self.models.claim(self.row, GEMMA)
        self.assertEqual(self.loaded(), [(GEMMA, GEMMA, 4096, True)])
        for call, params in ((self.engine.unload_model, {}), (self.engine.unload_model, {'instance': GEMMA}),
                             (self.engine.load_model, {}), (self.engine.load_model, {'reload': True})):
            with self.subTest(call=call.__name__, params=params), self.assertRaises(ModelBusyError) as caught:
                call({**self.model, **params})
            self.assertEqual(caught.exception.message, BUSY)
        self.assertEqual((self.studio.sent, self.engine.list_jobs()['jobs']), ([], []))
        claim.release()
        self.engine.unload_model(self.model)
        self.assertEqual(self.studio.copies[GEMMA], [])

    def test_a_load_asked_twice_is_one_job_that_holds_the_model_and_is_found_again(self):
        self.studio.free.clear()
        first = self.engine.load_model(self.model)
        self.assertEqual(self.engine.load_model({**self.model, 'reload': True}), first)
        until(lambda: self.studio.sent)
        # Read again by whoever comes later; the host's other requests go on, and the engine is not idle.
        job, = self.engine.list_jobs()['jobs']
        self.assertEqual((job['id'], job['kind'], job['state'], job['model']), (first['jobId'], 'load', 'working', GEMMA))
        self.assertEqual(self.loaded(), [])
        self.assertFalse(self.engine.idle)
        self.assertTrue(self.engine.get_model({**self.model, 'details': False})['unloading'])
        with self.assertRaises(ModelBusyError):
            self.engine.unload_model(self.model)
        with self.assertRaises(chat_run.CannotSend) as caught:
            chat_run.check_target(self.runtime.context, self.model, None)
        self.assertEqual((caught.exception.reason, str(caught.exception)),
                         (chat_run.LOADING, 'Wait for this model to finish loading before sending.'))
        self.assertEqual(cannot_send(caught.exception.reason, GEMMA, 'Studio'),
                         f'{GEMMA} on Studio is being loaded, so it cannot be asked now. Try again shortly.')
        # Another record of the same server finds the model held, by words that fit.
        twin = self.engine.add_host({'name': 'Twin', 'url': self.studio.url, 'provider': 'lmstudio'})
        with self.assertRaisesRegex(ModelBusyError, 'Wait for the model operation to finish.'):
            self.engine.load_model({**self.model, 'hostId': twin['id']})
        self.studio.free.set()
        self.assertEqual(self.ended(first)['state'], 'completed')
        self.assertEqual(len(self.studio.sent), 1)
        self.assertFalse(self.models.reserved or self.models.loading)

    def test_an_engine_stopped_during_a_load_closes_its_request_and_lets_the_model_go(self):
        self.studio.free.clear()
        self.engine.load_model(self.model)
        until(lambda: self.studio.sent)
        self.assertTrue(self.models.loading)
        self.engine.stop()
        until(lambda: not self.models.reserved and not self.models.loading)

    def test_the_views_are_told_after_a_load_and_an_unload(self):
        found: list = []
        self.engine.listen_changes(found.append)

        def told():
            return [each['params'] for each in found if each['method'] == own.MODELS_CHANGED]
        self.load()
        until(lambda: told() == [{'hostId': self.host['id']}])
        self.assertEqual(self.details()['context_length'], DEFAULT)
        self.engine.unload_model(self.model)
        until(lambda: told() == [{'hostId': self.host['id']}] * 2)
        self.assertNotIn('context_length', self.details())

    def test_an_unload_takes_every_copy_or_the_one_named_and_no_other_model_s(self):
        copies = [(GEMMA, 4096), (GEMMA + ':2', 8192), (GEMMA + ':3', 8192)]
        self.studio.copies[GEMMA], self.studio.copies[OTHER] = list(copies), [(OTHER, 4096)]
        self.engine.unload_model({**self.model, 'instance': GEMMA + ':2'})
        self.assertEqual(self.studio.copies[GEMMA], [copies[0], copies[2]])
        # Another model's copy is not what was held for this one.
        for instance in (OTHER, GEMMA + ':2'):
            with self.assertRaisesRegex(HostError, 'This model is no longer loaded.'):
                self.engine.unload_model({**self.model, 'instance': instance})
        self.engine.unload_model(self.model)
        self.assertEqual((self.studio.copies[GEMMA], self.studio.copies[OTHER]), ([], [(OTHER, 4096)]))
        self.engine.unload_model(self.model)  # nothing left: nothing asked
        self.assertEqual(len(self.studio.sent), 3)

    def test_a_host_of_another_type_and_wrong_params_are_refused(self):
        plain = self.engine.add_host({'name': 'Desk', 'url': 'http://127.0.0.1:9', 'provider': 'ollama'})
        for call, params in ((self.engine.load_model, {}), (self.engine.unload_model, {'instance': 'x'})):
            with self.assertRaises(UnsupportedOperationError):
                call({'hostId': plain['id'], 'model': 'm', **params})
        with self.assertRaises(HostNotFoundError):
            self.engine.load_model({'hostId': 'gone', 'model': 'm'})
        with self.assertRaises(InvalidParamsError):
            self.engine.load_model({**self.model, 'contextSize': 4096})


if __name__ == '__main__':
    unittest.main()
