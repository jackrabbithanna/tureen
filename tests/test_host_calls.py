"""Tureen's own calls on hosts, models, jobs and settings, in both forms of the engine (`engine_modes`): a host added,
changed and removed with its key, which no answer, refusal, log line or message from the daemon ever holds; a host
tested before it is saved, which stores nothing; a host that never answers, which holds up no other host and no
other call and is answered at the engine's time; models listed, described and loaded, a model in use refused, and
a pull followed to its end, its failure and its cancel as a job; settings read, set and refused; and every notice
reaching another connection. Hosts here are listeners the test opens on loopback; no provider is called."""
import http.server
import json
import logging
import os
import shutil
import socket
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import engine_modes
import test_engine
from engine_kind import WAIT, until
from host_kit import MemoryKeys
from provider_fixture import provider_patch
from src.engine import hosts as hosts_module
from src.engine import own
from src.engine.calls import EngineService
from src.engine.client import EngineClient
from src.engine.connection import Connection, hello
from src.engine.errors import (CredentialRefusedError, EngineError, HostNotFoundError, InvalidParamsError,
                               JobNotFoundError, ModelBusyError, SettingRefusedError)
from src.engine.server import Server
from src.providers import ProviderError, RequestCancelled
from src.runtime import Runtime
from test_socket import Checker

# A key planted in every call that may carry one: found nowhere it must not be.
KEY = 'sk-planted-7f3c2a9e41d0'
CLOUD = 'https://openrouter.ai/api'


class _Answering(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps({'version': '9.9.9'}).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def answering(case):
    """An Ollama-like server on loopback that says its version; its URL."""
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), _Answering)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    case.addCleanup(lambda: (server.shutdown(), server.server_close()))
    return f'http://127.0.0.1:{server.server_address[1]}'


class _Recording(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.server.authorizations.append(self.headers.get('Authorization'))
        body = json.dumps({'data': [{'id': 'scripted'}]}).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def recording(case):
    """An OpenAI-like server on loopback that lists one model and keeps each request's `Authorization` header (None
    for a request with none): its URL, and that list."""
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), _Recording)
    seen: list = []
    server.authorizations = seen
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    case.addCleanup(lambda: (server.shutdown(), server.server_close()))
    return f'http://127.0.0.1:{server.server_address[1]}', seen


def silent(case):
    """A server on loopback that takes connections and never answers; its URL."""
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(('127.0.0.1', 0))
    listener.listen(16)
    held, stop = [], threading.Event()

    def accept():
        listener.settimeout(0.2)
        while not stop.is_set():
            try:
                held.append(listener.accept()[0])
            except OSError:
                continue

    thread = threading.Thread(target=accept, daemon=True)
    thread.start()

    def close():
        stop.set()
        thread.join(WAIT)
        for sock in held:
            sock.close()
        listener.close()
    case.addCleanup(close)
    return f'http://127.0.0.1:{listener.getsockname()[1]}'


class Seen(logging.Handler):
    """Every log record's whole text, its traceback among it."""

    def __init__(self):
        super().__init__(logging.DEBUG)
        self.lines = []

    def emit(self, record):
        self.lines.append(logging.Formatter().format(record))


class HostCase(test_engine.EngineCase):
    """A runtime whose keys are kept in memory, and the log, gathered."""
    mode = 'in-process'

    def open(self):
        self.keys = MemoryKeys()
        runtime = Runtime(self.folder, kinds=self.kinds.values(), credentials=self.keys).start()
        self.addCleanup(runtime.stop)
        self.engine = runtime.engine
        self.context = runtime.context
        self.db = runtime.context.storage.db
        return runtime

    def setUp(self):
        self.seen = Seen()
        root = logging.getLogger()
        level = root.level
        root.addHandler(self.seen)
        root.setLevel(logging.DEBUG)
        self.addCleanup(lambda: (root.removeHandler(self.seen), root.setLevel(level)))
        super().setUp()

    def call(self, name, params=None):
        method = {value: key for key, value in own.CALLS.items()}[name]
        made = getattr(self.engine, name)(params if params is not None else {})
        own.result(method, made)
        return made

    def notices(self):
        """Listen for the engine's notices of hosts, models, settings and jobs: the list they arrive in, from now on
        (`engine_modes.heard`)."""
        return engine_modes.heard(self.engine, WAIT)

    def assertNoKey(self, *where):
        self.assertNotIn(KEY, json.dumps(where, default=repr))
        self.assertNotIn(KEY, '\n'.join(self.seen.lines))


class HostCallTests(HostCase):
    def test_a_host_and_its_key_are_added_changed_and_removed_and_no_answer_holds_the_key(self):
        found = self.notices()
        added = self.call('add_host', {'name': 'Router', 'url': CLOUD, 'provider': 'openrouter', 'apiKey': KEY,
                                       'shortName': 'router', 'paid': False})
        self.assertEqual((added['hasKey'], added['keyForSessionOnly'], added['shortName'], added['paid']),
                         (True, False, 'router', False))
        self.assertIn(KEY, self.keys.saved.values())
        listed = self.call('list_hosts')
        self.assertEqual(listed['keyring'], 'available')
        self.assertIn('openrouter', [kind['provider'] for kind in listed['types']])
        got = self.call('get_host', {'id': added['id']})
        self.assertTrue(got['capabilities']['image_generation'])
        renamed = self.call('update_host', {'id': added['id'], 'name': 'Renamed', 'isDefault': True})
        self.assertEqual((renamed['name'], renamed['isDefault'], renamed['hasKey']), ('Renamed', True, True))
        session = self.call('update_host', {'id': added['id'], 'apiKey': KEY, 'sessionOnly': True})
        self.assertEqual((session['hasKey'], session['keyForSessionOnly']), (True, True))
        refusals = []
        for params in ({'name': 5, 'url': CLOUD, 'provider': 'openrouter', 'apiKey': KEY},
                       {'name': 'Bad', 'url': CLOUD, 'provider': 'openrouter', 'apiKey': KEY + ' x'},
                       {'name': 'Bad', 'url': 'not a url', 'provider': 'openrouter', 'apiKey': KEY}):
            with self.assertRaises(EngineError) as refused:
                self.engine.add_host(params)
            refusals.append(refused.exception.to_error())
        with self.assertRaises(InvalidParamsError) as refused:
            self.engine.update_host({'id': added['id'], 'apiKey': [KEY]})
        refusals.append(refused.exception.to_error())
        self.assertEqual(refusals[1]['code'], CredentialRefusedError.code)
        self.assertEqual(self.call('delete_host', {'id': added['id']}), {'deleted': True})
        self.assertEqual(self.call('delete_host', {'id': added['id']}), {'deleted': False})
        self.assertIsNone(self.call('get_host', {'id': added['id']}))
        until(lambda: len(found) >= 5)
        self.assertEqual({notice['method'] for notice in found}, {own.HOSTS_CHANGED})
        self.assertNoKey(added, listed, got, renamed, session, refusals, found)

    def test_a_host_s_switch_for_a_declined_request_is_taken_and_given_and_reaches_its_provider(self):
        # WP-245: on to begin with, for every host; set by add and update, alone or beside other values; given by
        # list, get and update; refused where it is no boolean; the provider made for the host is given it.
        plain = self.call('add_host', {'name': 'Plain', 'url': 'http://127.0.0.1:9', 'provider': 'ollama'})
        claude = self.call('add_host', {'name': 'Claude', 'url': 'https://api.anthropic.com', 'provider': 'anthropic',
                                        'apiKey': KEY, 'refusalFallback': False})
        self.assertEqual((plain['refusalFallback'], claude['refusalFallback']), (True, False))
        self.assertTrue(claude['capabilities']['refusal_fallback'])
        self.assertFalse(plain['capabilities']['refusal_fallback'])
        anthropic, = [kind for kind in self.call('list_hosts')['types'] if kind['provider'] == 'anthropic']
        self.assertTrue(anthropic['capabilities']['refusal_fallback'])

        def connection():
            return self.context.connection(self.db.hosts.get_host(claude['id']))
        self.assertIs(connection().refusal_fallback, False)
        found = self.notices()  # from here on: the switch alone is a change of the host
        changed = self.call('update_host', {'id': claude['id'], 'refusalFallback': True})
        self.assertEqual((changed['refusalFallback'], changed['hasKey'], changed['keyRemoved']), (True, True, False))
        until(lambda: {'method': own.HOSTS_CHANGED, 'params': {'hostIds': [claude['id']]}} in found)
        self.assertIs(connection().refusal_fallback, True)
        both = self.call('update_host', {'id': claude['id'], 'name': 'Claude 2', 'refusalFallback': False})
        self.assertEqual((both['name'], both['refusalFallback']), ('Claude 2', False))
        listed = {host['id']: host['refusalFallback'] for host in self.call('list_hosts')['hosts']}
        self.assertEqual((listed[plain['id']], listed[claude['id']]), (True, False))
        self.assertIs(self.call('get_host', {'id': claude['id']})['refusalFallback'], False)
        self.assertIs(self.call('update_host', {'id': claude['id'], 'name': 'Claude'})['refusalFallback'], False)
        for value in (None, 1, 'yes'):
            with self.subTest(value=value), self.assertRaises(InvalidParamsError):
                self.engine.update_host({'id': claude['id'], 'refusalFallback': value})
        self.assertIs(connection().refusal_fallback, False)
        self.assertNoKey(plain, claude, changed, both)

    def test_a_key_the_keyring_refuses_leaves_no_host_and_is_kept_for_the_session_when_asked(self):
        self.keys.unavailable = True
        before = self.call('list_hosts')['hosts']
        with self.assertRaises(CredentialRefusedError) as refused:
            self.engine.add_host({'name': 'Router', 'url': CLOUD, 'provider': 'openrouter', 'apiKey': KEY})
        self.assertEqual(self.call('list_hosts')['hosts'], before)
        added = self.call('add_host', {'name': 'Router', 'url': CLOUD, 'provider': 'openrouter', 'apiKey': KEY,
                                       'sessionOnly': True})
        self.assertTrue(added['keyForSessionOnly'])
        self.assertNoKey(refused.exception.to_error(), added)

    def test_a_host_tested_before_it_is_saved_stores_nothing(self):
        url = answering(self)
        before, saved = self.call('list_hosts'), dict(self.keys.saved)
        tested = self.call('test_host', {'provider': 'ollama', 'url': url, 'apiKey': KEY})
        refused = self.call('test_host', {'provider': 'ollama', 'url': 'not a url', 'apiKey': KEY})
        self.assertEqual((tested['ok'], refused['ok']), (True, False))
        self.assertEqual((self.call('list_hosts'), self.keys.saved), (before, saved))
        self.assertNoKey(tested, refused)

    def test_a_host_that_never_answers_is_answered_at_the_engine_s_time_and_holds_up_nothing_else(self):
        quiet = self.call('add_host', {'name': 'Quiet', 'url': silent(self), 'provider': 'ollama'})
        loud = self.call('add_host', {'name': 'Loud', 'url': answering(self), 'provider': 'ollama'})
        answers: dict = {}
        with patch.object(hosts_module, 'HOST_SECONDS', 3.0):
            begun = time.monotonic()
            # As many asks of the quiet host as its lane runs at once: every worker of that lane is held.
            lanes = self.runtime.context.services.discovery
            asking = [threading.Thread(target=lambda n=n: answers.update({n: self.engine.test_host({'id': quiet['id']})}))
                      for n in range(lanes.count)]
            for thread in asking:
                thread.start()
            until(lambda: len(lanes._futures) == lanes.count)
            loud_answer = self.engine.test_host({'id': loud['id']})
            self.engine.list_sessions({})
            # Answered while the quiet host's asks still wait, however slow the machine.
            self.assertEqual(answers, {})
            for thread in asking:
                thread.join(WAIT)
        self.assertTrue(loud_answer['ok'], loud_answer)
        self.assertIn('9.9.9', loud_answer['message'])
        for n in range(lanes.count):
            self.assertEqual(answers[n]['ok'], False)
            self.assertIn('did not answer within 3 seconds', answers[n]['error'])
        self.assertGreaterEqual(time.monotonic() - begun, 3.0)

    def test_a_call_is_given_its_time_from_when_it_starts_not_from_when_it_was_queued(self):
        host = self.call('add_host', {'name': 'Busy', 'url': answering(self), 'provider': 'ollama'})
        connection = self.runtime.context.connection(self.runtime.context.storage.get_host(host['id']))
        lanes = self.runtime.context.services.discovery
        slow = [threading.Thread(target=self.engine.on_host, args=(connection, lambda cancel: time.sleep(1.5)))
                for _n in range(lanes.count)]
        with patch.object(hosts_module, 'HOST_SECONDS', 2.0):
            for thread in slow:
                thread.start()
            until(lambda: len(lanes._futures) == lanes.count)
            # Queued behind both for 1.5 s, then 0.8 s of its own: within its 2 s, counted from its start.
            self.assertEqual(self.engine.on_host(connection, lambda cancel: time.sleep(0.8) or 'quick'), 'quick')
            for thread in slow:
                thread.join(WAIT)

    def test_hosts_tested_before_they_are_saved_leave_no_threads_behind(self):
        url = answering(self)
        lanes = self.runtime.context.services.discovery
        before = threading.active_count()
        for n in range(200):
            answer = self.call('test_host', {'provider': 'ollama', 'url': f'{url}/p{n}'})
            self.assertIn('ok', answer)
        until(lambda: lanes.idle and lanes.lanes == 0)
        self.assertLess(threading.active_count() - before, 10)

    def test_an_address_with_a_user_and_password_is_given_whole_to_the_window_alone(self):
        found = self.notices()
        host = self.call('add_host', {'name': 'Guarded', 'url': 'http://planted:s3cret@127.0.0.1:9',
                                      'provider': 'ollama'})
        self.assertEqual((host['url'], host['urlHasCredentials']), ('http://127.0.0.1:9', True))
        updated = self.call('update_host', {'id': host['id'], 'name': 'Guarded again'})
        listed = self.call('list_hosts')
        got = self.call('get_host', {'id': host['id']})
        until(lambda: len(found) >= 2)
        self.assertNotIn('s3cret', json.dumps([host, updated, listed, got, found]))
        self.assertEqual(self.call('host_address', {'id': host['id']}), {'url': 'http://planted:s3cret@127.0.0.1:9'})
        # The engine keeps it whole for its requests.
        self.assertEqual(self.runtime.context.storage.get_host(host['id'])['hostname'],
                         'http://planted:s3cret@127.0.0.1:9')


class MovedAddressTests(HostCase):
    """A host's address changed to another server (another scheme, host or port) keeps no key (step 9, WP-223)."""

    def asked(self, host):
        """Ask the host whether it answers (`hosts/test`), which sends it the key it has."""
        answer = self.call('test_host', {'id': host['id']})
        self.assertTrue(answer['ok'], answer)

    def test_an_address_moved_to_another_server_removes_the_key_and_the_next_request_carries_none(self):
        first, first_seen = recording(self)
        second, second_seen = recording(self)
        host = self.call('add_host', {'name': 'Moving', 'url': first, 'provider': 'openai', 'apiKey': KEY})
        self.asked(host)
        self.assertEqual(first_seen, ['Bearer ' + KEY])
        moved = self.call('update_host', {'id': host['id'], 'url': second})
        self.assertEqual((moved['hasKey'], moved['keyRemoved']), (False, True))
        self.assertEqual(self.keys.saved, {})
        self.assertIsNone(self.db.hosts.get_host(host['id'])['credential_id'])
        self.asked(host)
        self.assertEqual(second_seen, [None])
        # A key for the session only is forgotten the same way.
        session = self.call('update_host', {'id': host['id'], 'apiKey': KEY, 'sessionOnly': True})
        self.assertEqual((session['keyForSessionOnly'], session['keyRemoved']), (True, False))
        back = self.call('update_host', {'id': host['id'], 'url': first})
        self.assertEqual((back['hasKey'], back['keyForSessionOnly'], back['keyRemoved']), (False, False, True))
        self.assertFalse(self.keys.has_session(host['id']))
        self.asked(host)
        self.assertEqual(first_seen, ['Bearer ' + KEY, None])
        # A host with no key has nothing removed, and nothing is said.
        again = self.call('update_host', {'id': host['id'], 'url': second})
        self.assertEqual((again['hasKey'], again['keyRemoved']), (False, False))
        self.assertNoKey(moved, session, back, again)

    def test_a_change_of_path_alone_keeps_the_key_and_it_is_still_sent(self):
        url, seen = recording(self)
        host = self.call('add_host', {'name': 'Proxied', 'url': url, 'provider': 'openai', 'apiKey': KEY})
        for path in (url + '/proxy', url + '/proxy/', url):
            with self.subTest(path=path):
                kept = self.call('update_host', {'id': host['id'], 'url': path})
                self.assertEqual((kept['hasKey'], kept['keyRemoved']), (True, False))
                self.asked(host)
        self.assertEqual(seen, ['Bearer ' + KEY] * 3)
        self.assertEqual(list(self.keys.saved.values()), [KEY])
        # The rule is the server's: another port is another server.
        other = url.rsplit(':', 1)[0] + ':9'
        self.assertTrue(self.call('update_host', {'id': host['id'], 'url': other})['keyRemoved'])
        self.assertEqual(self.keys.saved, {})

    def test_a_default_port_and_the_case_of_the_scheme_and_name_are_the_same_server(self):
        for saved, same, other in (('https://Models.example.test', 'HTTPS://models.EXAMPLE.test:443/api',
                                    'https://models.example.test:8443'),
                                   ('http://models.example.test', 'http://MODELS.example.test:80/',
                                    'https://models.example.test'),
                                   ('http://models.example.test:8080', 'http://models.example.test:8080/v2',
                                    'http://other.example.test:8080')):
            with self.subTest(saved=saved):
                host = self.call('add_host', {'name': 'Named', 'url': saved, 'provider': 'openai', 'apiKey': KEY})
                kept = self.call('update_host', {'id': host['id'], 'url': same})
                self.assertEqual((kept['hasKey'], kept['keyRemoved']), (True, False))
                self.assertEqual(list(self.keys.saved.values()), [KEY])
                moved = self.call('update_host', {'id': host['id'], 'url': other})
                self.assertEqual((moved['hasKey'], moved['keyRemoved']), (False, True))
                self.assertEqual(self.keys.saved, {})
                self.call('delete_host', {'id': host['id']})

    def test_a_new_key_given_with_the_move_is_saved_and_sent_to_the_new_address(self):
        first, first_seen = recording(self)
        second, second_seen = recording(self)
        new = 'sk-planted-second-5b81c0'
        host = self.call('add_host', {'name': 'Moving', 'url': first, 'provider': 'openai', 'apiKey': KEY})
        moved = self.call('update_host', {'id': host['id'], 'url': second, 'apiKey': new})
        self.assertEqual((moved['hasKey'], moved['keyRemoved']), (True, False))
        self.assertEqual(list(self.keys.saved.values()), [new])
        self.asked(host)
        self.assertEqual((first_seen, second_seen), ([], ['Bearer ' + new]))
        self.assertNoKey(moved)
        self.assertNotIn(new, json.dumps(moved))


class ModelCallTests(HostCase):
    def host(self):
        return self.call('add_host', {'name': 'Local', 'url': 'http://127.0.0.1:9', 'provider': 'ollama'})

    def test_models_are_listed_described_and_loaded_with_whether_each_is_in_use(self):
        host = self.host()
        with provider_patch('list_models', return_value=[{'name': 'gemma:2b', 'digest': 'd1'}, 'x']), \
             provider_patch('show_model', return_value={'capabilities': ['completion', 'vision']}), \
             provider_patch('running', return_value=[{'name': 'gemma:2b'}]):
            listed = self.call('list_models', {'hostId': host['id'], 'kind': 'chat'})
            got = self.call('get_model', {'hostId': host['id'], 'model': 'gemma:2b'})
            again = self.call('list_models', {'hostId': host['id'], 'kind': 'chat'})
            claim = self.runtime.context.services.models.claim(self.runtime.context.storage.get_host(host['id']),
                                                               'gemma:2b')
            running = self.call('running_models', {'hostId': host['id']})
            claim.release()
        self.assertEqual([entry['name'] for entry in listed['models']], ['gemma:2b', 'x'])
        self.assertEqual(listed['details'], {})
        self.assertEqual(got['details'], {'capabilities': ['completion', 'vision']})
        self.assertEqual((got['busy'], got['usedBy']['indexes']), (False, 0))
        self.assertIn('gemma:2b', again['details'])  # the engine's catalog keeps what it was told
        self.assertEqual([(entry['name'], entry['busy']) for entry in running['models']], [('gemma:2b', True)])
        with self.assertRaises(HostNotFoundError):
            self.engine.list_models({'hostId': 'gone', 'kind': 'chat'})

    def test_a_model_in_use_is_refused_an_unload_and_a_delete_saying_what_uses_it(self):
        host = self.host()
        row = self.runtime.context.storage.get_host(host['id'])
        claim = self.runtime.context.services.models.claim(row, 'gemma:2b')
        with provider_patch('unload') as unload, provider_patch('delete') as delete:
            for name, message in (('unload_model', 'A chat or embedding job is using this model'),
                                  ('delete_model', 'Wait for active chats and embedding jobs')):
                with self.assertRaises(ModelBusyError) as refused:
                    getattr(self.engine, name)({'hostId': host['id'], 'model': 'gemma:2b'})
                self.assertIn(message, refused.exception.message)
            self.assertTrue(self.call('get_model', {'hostId': host['id'], 'model': 'gemma:2b',
                                                    'details': False})['busy'])
            claim.release()
            found = self.notices()
            self.call('unload_model', {'hostId': host['id'], 'model': 'gemma:2b'})
            self.call('delete_model', {'hostId': host['id'], 'model': 'gemma:2b'})
        self.assertEqual((unload.call_count, delete.call_count), (1, 1))
        self.assertFalse(self.runtime.context.services.models.reserved)

        def models():
            return [notice['params'] for notice in found if notice['method'] == own.MODELS_CHANGED]
        until(lambda: len(models()) >= 2)
        self.assertEqual(models(), [{'hostId': host['id']}] * 2)
        # The library is told too: what its indexes' models are may have changed with the delete.
        self.assertEqual([notice['method'] for notice in found if notice['method'] != own.MODELS_CHANGED],
                         [own.COLLECTIONS_CHANGED])

    def pulling(self, chunks, release, failure=None):
        def pull(host, model, insecure=False, cancellable=None, **kwargs):
            for chunk in chunks:
                yield chunk
            while not release.wait(0.05):
                if cancellable.is_cancelled():
                    raise RequestCancelled()
            if failure:
                raise ProviderError(failure)
            yield {'status': 'success'}
        return provider_patch('pull', side_effect=pull)

    def test_a_pull_is_a_job_followed_to_its_end_by_a_client_that_attaches_later(self):
        host = self.host()
        release = threading.Event()
        found = self.notices()
        with self.pulling([{'status': 'pulling', 'total': 100, 'completed': 40}], release):
            job_id = self.call('pull_model', {'hostId': host['id'], 'model': 'gemma:2b'})['jobId']
            until(lambda: any(n['params'].get('done') == 40 for n in found))
            self.assertFalse(self.engine.idle)
            job = self.call('get_job', {'id': job_id})
            self.assertEqual((job['state'], job['done'], job['total'], job['model']), ('working', 40, 100, 'gemma:2b'))
            later = self.notices()
            release.set()
            until(lambda: self.call('get_job', {'id': job_id})['state'] == 'completed')
        until(lambda: self.engine.idle)
        self.assertEqual([job['id'] for job in self.call('list_jobs')['jobs']], [job_id])
        # The host's models are told changed after the job's end.
        until(lambda: any(n['method'] == own.MODELS_CHANGED for n in later))
        methods = [notice['method'] for notice in later]
        self.assertIn(own.JOBS_CHANGED, methods)
        self.assertLess(methods.index(own.JOBS_CHANGED), methods.index(own.MODELS_CHANGED))
        # Over a socket the first listener's notices come on their own thread: the end is waited for, not read at once.
        def ended():
            return [n['params'] for n in found if n['method'] == own.JOB_PROGRESS and n['params']['state'] != 'working']
        until(ended)
        self.assertEqual([end['state'] for end in ended()], ['completed'])

    def test_a_pull_that_fails_says_why_and_one_canceled_ends_canceled(self):
        host = self.host()
        release = threading.Event()
        with self.pulling([], release, failure='manifest unknown'):
            failing = self.call('pull_model', {'hostId': host['id'], 'model': 'nothing'})['jobId']
            release.set()
            until(lambda: self.call('get_job', {'id': failing})['state'] == 'failed')
        self.assertEqual(self.call('get_job', {'id': failing})['error'], 'manifest unknown')
        held = threading.Event()
        with self.pulling([{'status': 'pulling'}], held):
            canceled = self.call('pull_model', {'hostId': host['id'], 'model': 'gemma:2b'})['jobId']
            self.assertEqual(self.call('cancel_job', {'id': canceled}), {'canceled': True})
            until(lambda: self.call('get_job', {'id': canceled})['state'] == 'canceled')
        self.assertEqual(self.call('cancel_job', {'id': canceled}), {'canceled': False})
        with self.assertRaises(JobNotFoundError):
            self.engine.cancel_job({'id': 'none'})
        until(lambda: self.engine.idle)


    def test_embedding_models_are_read_through_the_catalog_each_within_its_own_time(self):
        host = self.host()

        def show(connection, name, **kwargs):
            return {'capabilities': ['embedding'] if name == 'embed' else ['completion'], 'context_length': 512}
        with provider_patch('list_models', return_value=[{'name': 'embed'}, {'name': 'chat'}]) as listed, \
             provider_patch('show_model', side_effect=show) as shown:
            first = self.call('list_models', {'hostId': host['id'], 'kind': 'embedding'})
            again = self.call('list_models', {'hostId': host['id'], 'kind': 'embedding'})
        self.assertEqual(first, again)
        self.assertEqual([(m['name'], m.get('context_length')) for m in first['models']], [('embed', 512)])
        # The list asked afresh, each model's details cached.
        self.assertEqual((listed.call_count, shown.call_count), (2, 2))

    def test_pulls_wait_their_turn_and_the_same_pull_is_one_job(self):
        host = self.host()
        release = threading.Event()
        self.addCleanup(release.set)
        with self.pulling([{'status': 'pulling manifest'}], release):
            first, second, third = (self.call('pull_model', {'hostId': host['id'], 'model': name})['jobId']
                                    for name in ('a', 'b', 'c'))
            until(lambda: self.call('get_job', {'id': second})['state'] == 'working')
            self.assertEqual(self.call('get_job', {'id': third})['state'], 'queued')
            self.assertFalse(self.engine.idle)
            # The same model on the same host: the download already asked.
            self.assertEqual(self.call('pull_model', {'hostId': host['id'], 'model': 'a'})['jobId'], first)
            self.assertEqual(self.call('pull_model', {'hostId': host['id'], 'model': 'c'})['jobId'], third)
            fourth = self.call('pull_model', {'hostId': host['id'], 'model': 'd'})['jobId']
            self.assertEqual(self.call('cancel_job', {'id': fourth}), {'canceled': True})
            self.assertEqual(self.call('get_job', {'id': fourth})['state'], 'canceled')
            release.set()
            until(lambda: all(self.call('get_job', {'id': job})['state'] == 'completed'
                              for job in (first, second, third)))
        until(lambda: self.engine.idle)
        self.assertEqual(len(self.call('list_jobs')['jobs']), 4)

    def test_only_the_last_jobs_that_ended_are_kept(self):
        from src.engine import jobs as jobs_module
        host = self.host()
        release = threading.Event()
        release.set()
        with patch.object(jobs_module, 'KEPT', 2), self.pulling([], release):
            made = []
            for name in ('a', 'b', 'c'):
                made.append(self.call('pull_model', {'hostId': host['id'], 'model': name})['jobId'])
                until(lambda: self.call('get_job', {'id': made[-1]})['state'] == 'completed')
        self.assertEqual([job['id'] for job in self.call('list_jobs')['jobs']], made[1:])
        self.assertIsNone(self.call('get_job', {'id': made[0]}))

    def test_a_status_without_sizes_is_told_without_the_last_layer_s(self):
        host = self.host()
        release = threading.Event()
        release.set()
        found = self.notices()
        lines = [{'status': 'pulling manifest'}, {'status': 'pulling abc', 'total': 100, 'completed': 50},
                 {'status': 'verifying sha256 digest'}, {'status': 'writing manifest'}]
        with self.pulling(lines, release):
            job = self.call('pull_model', {'hostId': host['id'], 'model': 'm'})['jobId']
            until(lambda: self.call('get_job', {'id': job})['state'] == 'completed')
        until(lambda: any(n['method'] == own.MODELS_CHANGED for n in found))
        told = [(n['params']['status'], n['params']['done'], n['params']['total']) for n in found
                if n['method'] == own.JOB_PROGRESS and n['params']['state'] == 'working' and n['params']['status']]
        self.assertEqual(told, [('pulling manifest', 0, 0), ('pulling abc', 50, 100), ('verifying sha256 digest', 0, 0),
                                ('writing manifest', 0, 0), ('success', 0, 0)])


class SettingCallTests(HostCase):
    def test_a_setting_is_read_set_refused_and_cleared_and_each_change_is_told(self):
        found = self.notices()
        key = 'limits.max_turns'
        self.assertEqual(self.call('get_settings', {'keys': [key]})['values'][key]['layer'], 'default')
        self.assertEqual(self.call('set_setting', {'key': key, 'value': 3}), {'changed': True})
        self.assertEqual(self.call('get_settings', {'keys': [key]})['values'][key], {'value': 3, 'layer': 'global'})
        with self.assertRaises(SettingRefusedError):
            self.engine.set_setting({'key': key, 'value': 'many'})
        with self.assertRaises(SettingRefusedError):
            self.engine.set_setting({'key': 'no.such.key', 'value': 1})
        self.assertEqual(self.call('clear_setting', {'key': key}), {'changed': True})
        until(lambda: len(found) >= 2)
        self.assertEqual([n['params'] for n in found], [{'keys': [key]}] * 2)

    def test_a_profile_s_own_value_is_read_where_the_call_names_the_profile(self):
        key = 'limits.max_tool_calls'
        self.assertEqual(self.call('get_settings', {'keys': [key], 'profile': 'mcp'})['values'][key],
                         {'value': 50, 'layer': 'profile_default'})
        self.assertEqual(self.call('set_setting', {'key': key, 'value': 30}), {'changed': True})
        self.assertEqual(self.call('set_setting', {'key': key, 'value': 7, 'profile': 'mcp'}), {'changed': True})
        self.assertEqual(self.call('get_settings', {'keys': [key], 'profile': 'mcp'})['values'][key],
                         {'value': 7, 'layer': 'profile'})
        # Without a profile, the value for every profile, as the rows for every profile show it.
        self.assertEqual(self.call('get_settings', {'keys': [key]})['values'][key], {'value': 30, 'layer': 'global'})
        self.assertEqual(self.call('get_settings', {'keys': [key], 'profile': 'tab'})['values'][key],
                         {'value': 30, 'layer': 'global'})
        self.assertEqual(self.call('clear_setting', {'key': key, 'profile': 'mcp'}), {'changed': True})
        self.assertEqual(self.call('get_settings', {'keys': [key], 'profile': 'mcp'})['values'][key],
                         {'value': 30, 'layer': 'global'})


EXCLUDED: dict = {}
engine_modes.over_socket(globals(), HostCase, EXCLUDED)


class TrafficTests(HostCase):
    """Over the socket alone: what another connection is told, and what crosses the socket."""

    def connect(self):
        folder = tempfile.mkdtemp(prefix='tc')
        self.addCleanup(shutil.rmtree, folder, True)
        path = os.path.join(folder, 's')
        server = Server(path, EngineService(self.runtime.engine, f'unix:{path}', '0.0-test'),
                        marks=lambda _sock: False).start()
        self.addCleanup(server.stop)
        return path

    def client(self, path, tap=None):
        made = EngineClient(Connection.open(path, hello('test', '0', 'window'), tap=tap))
        self.addCleanup(made.close)
        return made

    def test_a_host_changed_by_one_connection_is_told_to_another_and_no_message_holds_the_key(self):
        path = self.connect()
        lines: list = []
        checker = Checker()

        def tap(direction, message, method):
            checker(direction, message, method)
            lines.append((direction, method, json.dumps(message)))
        writer, reader = self.client(path, tap), self.client(path)
        told: list = []
        reader.listen_changes(told.append)
        added = writer.add_host({'name': 'Router', 'url': CLOUD, 'provider': 'openrouter', 'apiKey': KEY})
        writer.update_host({'id': added['id'], 'apiKey': KEY + 'b'})
        writer.test_host({'provider': 'ollama', 'url': 'http://127.0.0.1:9', 'apiKey': KEY})
        writer.list_hosts()
        writer.get_host({'id': added['id']})
        writer.delete_host({'id': added['id']})
        until(lambda: len(told) >= 3)
        self.assertEqual({notice['method'] for notice in told}, {own.HOSTS_CHANGED})
        self.assertIn([added['id']], [notice['params']['hostIds'] for notice in told])
        carried = [method for direction, method, line in lines if KEY in line]
        self.assertEqual(set(carried), {'hosts/add', 'hosts/update', 'hosts/test'})
        self.assertTrue(all(direction == 'out' for direction, _method, line in lines if KEY in line))
        self.assertNoKey(told)
        checker.assertClean(self)


if __name__ == '__main__':
    unittest.main()
