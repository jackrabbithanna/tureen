"""Comparisons without widgets: the request a tab or a call fills in, what refuses one, and a run through the
engine, every target a subagent answering at once, from its request to its events, its rows and its export."""
import base64
import json
import subprocess
import sys
import tempfile
import threading
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

import engine_modes
import engine_kind as kit
import test_engine
import walkthroughs as walks
from engine_kind import WAIT, Reader, normal, until
from src.comparison import (ComparisonKind, check_targets, request_from_arguments, request_record, run_from_tree,
                            send_params, settings_from_record, snapshot)
from src.engine import events as ev
from src.engine import records as rec
from src.engine.errors import EngineError, TaskNotCancelableError, UnsupportedOperationError
from src.engine.feed import key_of
from src.engine.reader import Follower, SessionReader
from src.engine.run import RunContext
from src.export import export_json, export_markdown
from src.providers import REFUSAL, ProviderError, RequestCancelled
from src.records import RequestSettings, ViewState, WireOptions
from src.run_derived import derive_run
from src.run_store import replay
from src.runtime import APP_KINDS, Runtime
from provider_fixture import provider_patch
import store_reads
from test_chat_run import AS_TEXT, CUT_WORDS, DECLINED, DECLINED_PLAIN, REPLAYED, carrying, declined

ROOT = Path(__file__).resolve().parents[1]
GIF = base64.b64encode(b'GIF89a' + b'a picture').decode('ascii')
# The models every test host lists.
LISTED = ('one', 'two', 'three', 'qwen3.5:0.8b', 'google/gemma-3-4b-it')
TIMES = ('firstTokenSeconds', 'elapsedSeconds')


def piece(content='', thinking=''):
    return dict(message={'content': content, 'thinking': thinking}, done=False)


def done(prompt=None, output=None, cached=None, written=None):
    counts = {key: value for key, value in (('prompt_eval_count', prompt), ('eval_count', output),
                                            ('prompt_eval_cached_count', cached),
                                            ('prompt_eval_cache_write_count', written)) if value is not None}
    return dict(message={'content': ''}, done=True, done_reason='stop', **counts)


def untimed(value):
    """Events with the timings a column measures left out, and a metadata left empty by that, out."""
    if isinstance(value, dict):
        made = {}
        for key, inner in value.items():
            if key in TIMES:
                continue
            inner = untimed(inner)
            if key in ('metadata', ev.TUREEN) and inner in ({}, {ev.TUREEN: {}}):
                continue
            made[key] = inner
        return made
    if isinstance(value, (list, tuple)):
        return [untimed(inner) for inner in value]
    return value


class ComparisonCase(test_engine.EngineCase):
    """A runtime with the application's comparison kind and the scripted kinds under every other name, its hosts'
    model lists answered, and their chat replaced by `answer`: the model's name to a function of the call's
    keywords that yields its chunks."""
    leave_out = ('comparison',)

    def setUp(self):
        self.answers: dict = {}
        self.calls: list = []
        patcher = provider_patch('chat', side_effect=self.answer)
        self.chat = patcher.start()
        self.addCleanup(patcher.stop)
        super().setUp()
        self.addCleanup(lambda: until(lambda: self.context.services.models.active == {},
                                      message=f'Models still held: {self.context.services.models.active}'))

    def answer(self, host=None, **kwargs):
        self.calls.append((host, kwargs))
        return self.answers.get(kwargs['model'], lambda kwargs: iter([piece('answer ' + kwargs['model']), done()]))(kwargs)

    def open(self):
        runtime = Runtime(self.folder, kinds=[*self.kinds.values(), *APP_KINDS]).start()
        self.addCleanup(runtime.stop)
        self.engine = runtime.engine
        self.context = runtime.context
        self.storage = self.context.storage
        self.db = self.storage.db
        for host_id, name in test_engine.HOSTS:
            if self.db.hosts.get_host(host_id) is None:
                self.db.hosts.add_host(host_id, name, 'http://127.0.0.1:9', False)
        catalog = patch.object(self.context.services.catalog, 'models',
                               side_effect=lambda connection, cancel=None, refresh=False: self.listed(connection))
        catalog.start()
        self.addCleanup(catalog.stop)
        return runtime

    def listed(self, connection):
        return [(name, None) for name in LISTED]

    def targets(self, *models):
        models = models or ('one', 'two')
        return [dict(host_id=('a41d', 'b52e')[index % 2], model=model) for index, model in enumerate(models)]

    def settings(self, **wire):
        return RequestSettings(wire=WireOptions(**wire))

    def send(self, prompt='Name a blue flower.', models=(), images=(), context_id=None, settings=None, **kwargs):
        attached = store_reads.attach(self.storage, list(images), context_id).result() if images else []
        return self.engine.send(send_params(settings or self.settings(), self.targets(*models), prompt, attached,
                                            context_id, **kwargs))

    def made(self, *args, **kwargs):
        task = self.send(*args, **kwargs)
        return self.reach(task['id'], *rec.TERMINAL)

    def tree(self, task_id):
        reader, = SessionReader.fold([self.db.runs.get_run(task_id) | {'events': self.db.runs.read_events(task_id)}])
        return reader.tree()

    def run_of(self, task_id, position=0):
        return run_from_tree(self.tree(task_id), position, lambda host_id: dict(test_engine.HOSTS).get(host_id))

    def column_texts(self, task_id):
        return [(column['model'], column['status'], column['text']) for column in self.run_of(task_id)['columns']]

    def stored_of(self, task_id, kind):
        return [event for _s, event in self.stored(task_id) if event['type'] == kind]

    def busy(self, *models):
        models = models or ('one', 'two')
        return [self.context.services.models.busy(self.storage.get_host(target['host_id']), target['model'])
                for target in self.targets(*models)]


def waiting(entered=None, before=()):
    """A chat that yields `before`, says it has, and waits to be stopped."""
    def chat(kwargs):
        yield from before
        if entered is not None:
            entered.set()
        until(kwargs['cancellable'].is_cancelled, message='The column was never stopped')
        raise RequestCancelled()
    return chat


class RequestTests(ComparisonCase):
    """The request a tab or a call makes, and what refuses one."""

    def test_the_record_round_trips_as_json_and_is_refused_when_malformed(self):
        knowledge = {'enabled': True, 'config_id': 'c', 'collection_ids': ['k']}
        settings = RequestSettings(wire=WireOptions(options={'seed': 7, 'temperature': 0.2}, system='Be brief.',
                                                    thinking='high', format={'type': 'object'}, keep_alive='5m',
                                                    logprobs=True, top_logprobs=3),
                                   view=ViewState(show_stats=False, knowledge=knowledge, query_override='flowers'))
        editor = {'showStats': False, 'settings': {'panel': {'seed': '7'}, '_configured': True}}
        record = request_record(settings, self.targets('one', 'two', 'three'), editor)
        self.assertEqual(record, {
            'kind': 'comparison', 'targets': [{'hostId': 'a41d', 'model': 'one'}, {'hostId': 'b52e', 'model': 'two'},
                                              {'hostId': 'a41d', 'model': 'three'}],
            'system': 'Be brief.', 'thinking': 'high', 'options': {'seed': 7, 'temperature': 0.2},
            'format': {'type': 'object'}, 'keepAlive': '5m', 'logprobs': True, 'topLogprobs': 3,
            'knowledge': {**knowledge, 'query': 'flowers'}, 'editor': editor})
        self.assertEqual(rec.check_request(json.loads(json.dumps(record))), record)
        # Read back, it is what was sent and shown.
        back = settings_from_record(record)
        self.assertEqual((back.wire, back.view.knowledge, back.view.query_override, back.view.show_stats,
                          back.view.draft_settings), (settings.wire, knowledge, 'flowers', False, editor['settings']))
        # What is at its default is left out.
        self.assertEqual(request_record(self.settings(), self.targets()),
                         {'kind': 'comparison', 'targets': [{'hostId': 'a41d', 'model': 'one'},
                                                            {'hostId': 'b52e', 'model': 'two'}]})
        params = send_params(self.settings(), self.targets(), 'A prompt', [(str(uuid.uuid4()), 'image/png')])
        sent = rec.read_send(json.loads(json.dumps(params)))
        self.assertEqual((sent.use, sent.request), ('start', request_record(self.settings(), self.targets())))
        self.assertEqual([rec.part_kind(part) for part in sent.message['parts']], ['text', 'url'])
        for broken in ({**record, 'targets': record['targets'][:1]}, {**record, 'targets': record['targets'] * 2},
                       {**record, 'topLogprobs': 21}, {**record, 'keepAlive': ''}, {**record, 'logprobs': 'yes'},
                       {**record, 'editor': []}, {**record, 'prompt': 'the prompt goes in the message'}):
            with self.subTest(broken=broken), self.assertRaises(rec.InvalidRequest):
                rec.check_request(broken)
        # What the record's table passes and the kind does not: refused, and nothing is made.
        for broken in ({**record, 'targets': [record['targets'][0]] * 2}, {**record, 'tools': [walks.WEATHER]}):
            with self.subTest(broken=broken), self.assertRaises(EngineError) as raised:
                self.engine.send(rec.send_params(params['message'], broken))
            self.assertEqual(raised.exception.code, -32602)
        self.assertEqual(self.db.runs.list_runs()[1], 0)
        self.chat.assert_not_called()

    def test_a_call_makes_the_request_the_tab_would(self):
        image = str(uuid.uuid4())
        arguments = {'prompt': 'Name a blue flower.', 'targets': [{'hostId': 'a41d', 'model': 'one'},
                                                                  {'hostId': 'b52e', 'model': 'two'}],
                     'attachments': [{'ref': 'image#2'}], 'system': 'Be brief.', 'options': {'seed': 7}}
        params = request_from_arguments(arguments, {'image#2': (image, 'image/png')}.get)
        made = send_params(self.settings(system='Be brief.', options={'seed': 7}), self.targets(),
                           'Name a blue flower.', [(image, 'image/png')])
        self.assertEqual(params, made | {'message': params['message']})
        self.assertEqual(params['message']['parts'], made['message']['parts'])
        for broken in ({'prompt': 'x'}, {'prompt': '', 'targets': arguments['targets']},
                       {'prompt': 'x', 'targets': arguments['targets'][:1]},
                       {'prompt': 'x', 'targets': [arguments['targets'][0]] * 2},
                       {'prompt': 'x', 'targets': arguments['targets'], 'tools': []},
                       {'prompt': 'x', 'targets': arguments['targets'], 'topLogprobs': 30},
                       {'prompt': 'x', 'targets': arguments['targets'], 'attachments': [{'ref': 'image#1'}]},
                       {'prompt': 'x', 'targets': [{'hostId': 'a41d'}, {'hostId': 'b52e', 'model': 'two'}]}):
            with self.subTest(broken=broken), self.assertRaises(rec.InvalidRequest):
                request_from_arguments(broken)
        # And the engine runs what the call made.
        task = self.engine.send(request_from_arguments({k: v for k, v in arguments.items() if k != 'attachments'}))
        self.assertEqual(self.reach(task['id'], *rec.TERMINAL)['status']['state'], rec.COMPLETED)
        self.assertEqual(sorted(self.column_texts(task['id'])),
                         [('one', 'complete', 'answer one'), ('two', 'complete', 'answer two')])
        self.assertEqual(self.calls[-1][1]['messages'][0], {'role': 'system', 'content': 'Be brief.'})

    def test_request_level_settings_and_allowed_models_are_applied(self):
        message = send_params(self.settings(), self.targets(), 'Name a blue flower.')['message']
        record = request_record(self.settings(), self.targets())
        # A request may narrow the models allowed: a comparison with one target left out is refused whole.
        narrowed = {**record, 'allowedModels': [{'hostId': 'a41d', 'model': 'one'}]}
        task = self.reach(self.engine.send(rec.send_params(message, narrowed))['id'], rec.REJECTED)
        self.assertEqual(task['status']['message']['parts'][0]['text'], 'This model is not allowed.')
        self.assertEqual(self.types(task['id']), [])
        run = self.run_of(task['id'])
        self.assertEqual((run['status'], run['error'], [c['status'] for c in run['columns']]),
                         ('failed', 'This model is not allowed.', ['failed', 'failed']))
        self.chat.assert_not_called()
        # Its own values are the run's, as the layer they came from says, and are echoed with the request.
        overridden = {**record, 'overrides': {'limits.max_tool_calls': 3}}
        message = send_params(self.settings(), self.targets(), 'Name a blue flower.')['message']
        task = self.engine.send(rec.send_params(message, overridden))
        self.reach(task['id'], rec.COMPLETED)
        _task, echoed = ev.read_forwarded(self.stored(task['id'])[0][1]['input'])
        self.assertEqual(echoed['settings']['limits.max_tool_calls'], {'value': 3, 'layer': 'request'})

    def test_the_checks_refuse_what_a_target_cannot_do_and_nothing_is_sent(self):
        details = {'one': {'capabilities': ['completion']}, 'two': {'capabilities': ['completion', 'vision']}}
        self.listed = lambda connection: [(name, details.get(name)) for name in LISTED]
        # Two of one host and model: refused before the run is made, in the same words.
        twice = send_params(self.settings(), [dict(host_id='a41d', model='one')] * 2, 'Name a blue flower.')
        with self.assertRaisesRegex(EngineError, 'Each target must use a different host and model pair.'):
            self.engine.send(twice)
        cases = [(dict(models=('one', 'gone')), 'Selected model is no longer available.'),
                 (dict(images=[GIF]), 'Every target must support the shared images.'),
                 (dict(settings=self.settings(thinking=True)), 'Every target must support the selected thinking option.')]
        for kwargs, said in cases:
            with self.subTest(said=said):
                task = self.made(**kwargs)
                self.assertEqual((task['status']['state'], task['status']['message']['parts'][0]['text']),
                                 (rec.FAILED, said))
                self.assertEqual(self.types(task['id']), [ev.RUN_STARTED, ev.RUN_ERROR])
        # A host's address that is not one, in the words the tab used before.
        self.db.hosts.add_host('c63f', 'Broken', 'ftp://127.0.0.1:9', False)
        with self.assertRaisesRegex(ProviderError, r'^Enter a valid http:// or https:// server URL\.$'):
            check_targets(self.context, [dict(host_id='c63f', model='one'), dict(host_id='a41d', model='two')],
                          WireOptions())
        task = self.engine.send(send_params(self.settings(), [dict(host_id='c63f', model='one'),
                                                              dict(host_id='a41d', model='two')], 'Name a blue flower.'))
        task = self.reach(task['id'], *rec.TERMINAL)
        self.assertEqual((task['status']['state'], task['status']['message']['parts'][0]['text']),
                         (rec.FAILED, 'Enter a valid http:// or https:// server URL.'))
        # Sources that a tool's call names and the search refuses: the kind fails the run itself, and asks no one.
        from src.knowledge import DEFAULT_RAG
        knowledge = dict(DEFAULT_RAG, enabled=True, config_id='config', host='http://127.0.0.1:9', model='embed',
                         collection_ids=['source'])
        with patch.object(self.context.knowledge, 'retrieve', side_effect=ValueError('No passages met the criteria.')):
            task = self.made(settings=RequestSettings(view=ViewState(knowledge=knowledge)))
        self.assertEqual((task['status']['state'], task['status']['message']['parts'][0]['text']),
                         (rec.FAILED, 'No passages met the criteria.'))
        self.chat.assert_not_called()


class ComparisonRunTests(ComparisonCase):
    """A comparison through the engine with no widgets: its subagents, its events, its rows and its export."""

    def check_walk(self, walk, task_id, reader):
        """The engine's walk-through check (`test_engine.WalkThroughTests.check_walk`) with each column's timings
        left out, each text keyed by what it belongs to as `normal` names it."""
        def texts(found):
            return normal(list(found.items()))
        self.assertEqual(normal(untimed(reader.events())), normal(walk.events))
        for event in self.assertWellFormed(task_id):
            self.assertNotIn(None, event.values())
        self.assertEqual(normal(untimed(self.stored(task_id))), normal(walk.stored_events()))
        replayed = replay(self.db.runs.read_events(task_id))
        self.assertEqual(normal(untimed([e for s, e in replayed if s is not None])),
                         normal([e for s, e in walk.events if s is not None]))
        self.assertEqual(texts(kit.texts_of(replayed)), texts(kit.texts_of(walk.events)))
        self.assertEqual(normal(self.changes(task_id)), normal(walk.changes))
        self.assertEqual(texts(reader.texts), texts(kit.texts_of(walk.events)))
        joined = [(event['type'], event, kit.texts_of(walk.events).get((event['type'], key_of(event)))
                   if event['type'] in ev.CONTENT else None) for _sequence, event in walk.stored_events()]
        derived = derive_run(walk.task_id, walk.request, joined, 0, [])
        self.assertEqual(normal([(m['role'], m['name'], m['content']) for m in self.db.runs.context_messages(
                         self.db.runs.get_run(task_id)['session_id'])]),
                         normal([(m.role, m.name, m.content) for m in derived.messages]))

    def test_a_comparison_is_walk_through_five(self):
        walk = kit.fresh(walks.comparison(provider='ollama'))
        b_said, a_said = threading.Event(), threading.Event()
        def gemma(kwargs):
            yield piece('Cornflower.')
            b_said.set()
            until(a_said.is_set)
            yield done(9, 3)
        def qwen(kwargs):
            until(b_said.is_set)
            yield piece('The')
            a_said.set()
            until(lambda: ev.SUBAGENT_FINISHED in self.types(task['id']))
            raise ProviderError('Connection refused')
        self.answers.update({'google/gemma-3-4b-it': gemma, 'qwen3.5:0.8b': qwen})
        task = self.engine.send(walk.sent[0])
        reader = Reader(self.engine, task['id'])
        self.reach(task['id'], *rec.TERMINAL)
        reader.wait()
        self.check_walk(walk, task['id'], reader)
        # Each target was asked the prompt, as a chat of one message.
        self.assertEqual(sorted((kwargs['model'], kwargs['messages']) for _host, kwargs in self.calls),
                         [(model, [{'role': 'user', 'content': 'Name a blue flower.'}])
                          for model in ('google/gemma-3-4b-it', 'qwen3.5:0.8b')])
        artifact, = self.task(task['id'])['artifacts']
        self.assertEqual((artifact['name'], artifact['parts']), ('text#1', [rec.text_part('Cornflower.')]))
        # Every model failing fails the run.
        walk = kit.fresh(walks.comparison(every_model_fails=True))
        def stopped(kwargs):
            yield piece('Cornflower.')
            raise ProviderError('The model stopped answering.')
        def refused(kwargs):
            raise ProviderError('Connection refused')
        self.answers.update({'google/gemma-3-4b-it': stopped, 'qwen3.5:0.8b': refused})
        task = self.reach(self.engine.send(walk.sent[0])['id'], *rec.TERMINAL)
        self.assertEqual((task['status']['state'], task['status']['message']['parts'][0]['text']),
                         (rec.FAILED, 'Every model failed.'))
        self.assertEqual(self.types(task['id'])[-1], ev.RUN_ERROR)
        self.assertEqual(sorted(self.column_texts(task['id'])),
                         [('google/gemma-3-4b-it', 'failed', 'Cornflower.'), ('qwen3.5:0.8b', 'failed', '')])

    def test_the_columns_are_asked_at_once(self):
        # Each waits until every other has been asked: they pass only if all are asked together.
        models = ('one', 'two', 'three')
        asked = {model: threading.Event() for model in models}
        def chat(kwargs):
            asked[kwargs['model']].set()
            for other in asked.values():
                if not other.wait(WAIT):
                    raise AssertionError('The columns were not asked at once')
            yield piece(kwargs['model'] + ' answers')
            yield done()
        self.answers.update(dict.fromkeys(models, chat))
        task = self.made(models=models)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.column_texts(task['id']),
                         [(model, 'complete', model + ' answers') for model in models])
        self.assertEqual([artifact['name'] for artifact in task['artifacts']], ['text#1', 'text#2', 'text#3'])

    def test_a_column_that_fails_leaves_the_others_answering(self):
        failed, said, go = threading.Event(), threading.Event(), threading.Event()
        def failing(kwargs):
            yield piece('Half an ')
            failed.set()
            raise ProviderError('The model stopped answering.')
        def slow(kwargs):
            until(failed.is_set)
            # The other column has ended, and this one goes on.
            until(lambda: ev.SUBAGENT_ERROR in self.types(task['id']))
            yield piece('A whole answer.')
            said.set()
            go.wait(WAIT)
            yield done()
        self.answers.update(one=failing, two=slow)
        task = self.send()
        self.assertTrue(said.wait(WAIT))
        self.assertEqual(self.state(task['id']), rec.WORKING)
        go.set()
        task = self.reach(task['id'], *rec.TERMINAL)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        run = self.run_of(task['id'])
        self.assertEqual(self.column_texts(task['id']),
                         [('one', 'failed', 'Half an '), ('two', 'complete', 'A whole answer.')])
        self.assertEqual(run['columns'][0]['response_metadata']['error'], 'The model stopped answering.')
        self.assertEqual([artifact['parts'] for artifact in task['artifacts']], [[rec.text_part('A whole answer.')]])

    def test_a_column_cut_off_as_it_reasoned_fails_in_words_and_the_other_answers(self):
        # WP-241: the stored run's second turn, replayed in one column; not asked again.
        self.answers['one'] = lambda kwargs: iter([piece('', REPLAYED), dict(done(4, 512), done_reason='length')])
        task = self.made(settings=self.settings(thinking=True, options={'num_predict': 512}))
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.column_texts(task['id']), [('one', 'failed', ''), ('two', 'complete', 'answer two')])
        words = CUT_WORDS.format(512) + AS_TEXT
        error, = self.stored_of(task['id'], ev.SUBAGENT_ERROR)
        self.assertEqual((error['message'], error['code']), (words, 'length'))
        one, _two = self.run_of(task['id'])['columns']
        self.assertEqual((one['response_metadata']['error'], one['thinking']), (words, REPLAYED))
        self.assertEqual([artifact['parts'] for artifact in task['artifacts']], [[rec.text_part('answer two')]])
        self.assertEqual(len(self.calls), 2)
        self.assertWellFormed(task['id'])

    def test_a_column_the_model_declined_fails_with_its_code_and_the_other_answers(self):
        # WP-245: before any output and mid-stream, its text kept as written; not asked again, nothing carried.
        for before, text, words in (((), '', DECLINED), ((carrying('', 'Hmm.'), carrying('Part')), 'Part',
                                                        DECLINED_PLAIN)):
            with self.subTest(text=text):
                asked = len(self.calls)
                self.answers['one'] = declined(*before, message=words)
                task = self.made()
                self.assertEqual(task['status']['state'], rec.COMPLETED)
                self.assertEqual(self.column_texts(task['id']), [('one', 'failed', text),
                                                                 ('two', 'complete', 'answer two')])
                error, = self.stored_of(task['id'], ev.SUBAGENT_ERROR)
                self.assertEqual((error['message'], error['code']), (words, REFUSAL))
                one, _two = self.run_of(task['id'])['columns']
                self.assertEqual(one['response_metadata']['error'], words)
                self.assertEqual(self.stored_of(task['id'], ev.REASONING_ENCRYPTED_VALUE), [])
                self.assertEqual(len(self.calls), asked + 2)
                self.assertWellFormed(task['id'])

    def test_a_column_another_model_answered_names_it_in_its_figures(self):
        self.answers['one'] = lambda kwargs: iter([piece('Hello.'), dict(done(9, 4), answered_by='claude-sonnet-5')])
        task = self.made()
        one, two = self.run_of(task['id'])['columns']
        self.assertEqual(one['response_metadata']['metrics'],
                         {'prompt_eval_count': 9, 'eval_count': 4, 'answered_by': 'claude-sonnet-5'})
        self.assertNotIn('answered_by', two['response_metadata'].get('metrics') or {})

    def test_a_host_that_refuses_at_the_start_fails_its_column_only(self):
        def refused(kwargs):
            raise ProviderError('Connection refused')
        self.answers['two'] = refused
        task = self.made()
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.column_texts(task['id']), [('one', 'complete', 'answer one'), ('two', 'failed', '')])
        error, = self.stored_of(task['id'], ev.SUBAGENT_ERROR)
        self.assertEqual(error['message'], 'Connection refused')
        # It wrote no message: only the answer is a row.
        self.assertEqual([(m['role'], m['name'], m['content']) for m in self.db.runs.context_messages(task['contextId'])],
                         [('user', None, 'Name a blue flower.'), ('assistant', 'Local / one', 'answer one')])

    def test_a_stop_mid_stream_keeps_the_text_of_every_column(self):
        entered = {model: threading.Event() for model in ('one', 'two')}
        self.answers.update(one=waiting(entered['one'], [piece('Blue '), piece('bells')]),
                            two=waiting(entered['two'], [piece('', 'Thinking of '), piece('Corn')]))
        task = self.send()
        for event in entered.values():
            self.assertTrue(event.wait(WAIT))
        self.assertEqual(self.busy(), [True, True])
        self.engine.cancel_task({'id': task['id']})
        task = self.reach(task['id'], rec.CANCELED)
        until(lambda: self.busy() == [False, False])
        self.assertWellFormed(task['id'])
        run = self.run_of(task['id'])
        self.assertEqual(run['status'], 'cancelled')
        self.assertEqual(self.column_texts(task['id']), [('one', 'stopped', 'Blue bells'), ('two', 'stopped', 'Corn')])
        self.assertEqual(run['columns'][1]['thinking'], 'Thinking of ')
        self.assertEqual([e['code'] for e in self.stored_of(task['id'], ev.SUBAGENT_ERROR)], ['cancelled'] * 2)
        first, *answers = self.db.runs.context_messages(task['contextId'])
        self.assertEqual((first['content'], sorted(m['content'] for m in answers)),
                         ('Name a blue flower.', ['Blue bells', 'Corn']))
        self.assertEqual(task.get('artifacts', []), [])

    def test_one_column_stopped_alone_keeps_its_text_and_the_others_answer(self):
        entered, go = threading.Event(), threading.Event()
        def slow(kwargs):
            yield piece('Corn')
            go.wait(WAIT)
            yield piece('flower.')
            yield done(4, 2)
        self.answers.update(one=waiting(entered, [piece('Blue')]), two=slow)
        task = self.send()
        self.assertTrue(entered.wait(WAIT))
        subagent = self.run_of(task['id'])['columns'][0]['id']
        self.engine.stop_subagent({'taskId': task['id'], 'subagentRunId': subagent})
        until(lambda: self.run_of(task['id'])['columns'][0]['status'] == 'stopped')
        # Its model is free; the other's is still in use, and the run goes on.
        until(lambda: self.busy() == [False, True])
        self.assertEqual(self.state(task['id']), rec.WORKING)
        with self.assertRaises(UnsupportedOperationError):
            self.engine.stop_subagent({'taskId': task['id'], 'subagentRunId': subagent})
        go.set()
        task = self.reach(task['id'], *rec.TERMINAL)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.column_texts(task['id']), [('one', 'stopped', 'Blue'), ('two', 'complete', 'Cornflower.')])
        error, = self.stored_of(task['id'], ev.SUBAGENT_ERROR)
        self.assertEqual((error['message'], error['code']), ('Stopped', 'cancelled'))
        self.assertEqual(self.stored(task['id'])[-1][1]['usage'], [ev.token_usage('ollama', 'two', 4, 2)])

    def test_a_last_chunk_that_comes_with_a_stop_of_its_column_is_kept_whole(self):
        sent, stopped = threading.Event(), []

        def stopped_with_the_last(kwargs):
            yield piece('Blue.')
            # The column is stopped as its last chunk is on its way: the answer it ends is kept.
            self.assertTrue(sent.wait(WAIT))
            column = self.run_of(self.task_id)['columns'][0]
            stopped.append(self.engine.stop_subagent({'taskId': self.task_id, 'subagentRunId': column['id']}))
            stopped.append(kwargs['cancellable'].is_cancelled())
            yield done(12, 5)
        self.answers.update(one=stopped_with_the_last, two=lambda kwargs: iter([piece('Corn.'), done(8, 3)]))
        task = self.send()
        self.task_id = task['id']
        sent.set()
        task = self.reach(task['id'], *rec.TERMINAL)
        self.assertEqual(stopped, [{}, True])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.column_texts(task['id']), [('one', 'complete', 'Blue.'), ('two', 'complete', 'Corn.')])
        self.assertEqual(self.stored(task['id'])[-1][1]['usage'],
                         [ev.token_usage('ollama', 'one', 12, 5), ev.token_usage('ollama', 'two', 8, 3)])
        self.assertEqual(self.stored_of(task['id'], ev.SUBAGENT_ERROR), [])

    def test_a_stop_of_the_run_while_a_last_chunk_is_written_keeps_that_answer_whole(self):
        from src import comparison
        entered, sent, writing = threading.Event(), threading.Event(), []
        self.answers.update(one=lambda kwargs: iter([piece('Blue.'), done(12, 5)]),
                            two=waiting(entered, [piece('Corn')]))
        validate = comparison.validate_response

        def stopped_meanwhile(*args, **kwargs):
            # Stop All comes while the answer that has ended is written: the stop waits for it.
            self.assertTrue(entered.wait(WAIT) and sent.wait(WAIT))
            run = self.engine._runs[self.task_id]
            writing.append(test_engine.in_thread(self.engine.cancel_task, {'id': self.task_id}))
            until(run.stop.is_set)
            return validate(*args, **kwargs)
        with patch.object(comparison, 'validate_response', stopped_meanwhile):
            task = self.send(settings=self.settings(format='json'))
            self.task_id = task['id']
            sent.set()
            task = self.reach(task['id'], *rec.TERMINAL)
        (thread, outcome), = writing
        self.assertEqual(test_engine.joined(thread, outcome)['status']['state'], rec.CANCELED)
        self.assertEqual(task['status']['state'], rec.CANCELED)
        self.assertEqual(self.column_texts(task['id']), [('one', 'complete', 'Blue.'), ('two', 'stopped', 'Corn')])
        finished, = self.stored_of(task['id'], ev.SUBAGENT_FINISHED)
        self.assertEqual(finished['metadata'][ev.TUREEN]['usage'], ev.token_usage('ollama', 'one', 12, 5))
        closing = self.stored(task['id'])[-1][1]
        self.assertEqual((closing['outcome'], closing['usage']), (ev.cancelled(), [ev.token_usage('ollama', 'one', 12, 5)]))
        self.assertWellFormed(task['id'])

    def test_a_stop_after_every_column_answered_keeps_the_result(self):
        stopping = []
        artifact = RunContext.artifact

        def stopped_meanwhile(context, *args, **kwargs):
            # Every column has answered; Stop All comes as the result is kept, and finds the run finished.
            if not stopping:
                run = self.engine._runs[context.task_id]
                stopping.append(test_engine.in_thread(self.engine.cancel_task, {'id': context.task_id}))
                until(run.stop.is_set)
            return artifact(context, *args, **kwargs)
        with patch.object(RunContext, 'artifact', stopped_meanwhile):
            task = self.made()
        (thread, outcome), = stopping
        self.assertIsInstance(test_engine.joined(thread, outcome), TaskNotCancelableError)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual([artifact['parts'][0]['text'] for artifact in task['artifacts']], ['answer one', 'answer two'])
        self.assertEqual(self.types(task['id'])[-1], ev.RUN_FINISHED)
        self.assertEqual(len(self.stored_of(task['id'], ev.SUBAGENT_FINISHED)), 2)

    def test_what_was_spent_is_never_replaced_by_an_older_count(self):
        first_said, second_said = threading.Event(), threading.Event()
        spent = RunContext.spent
        entered = threading.Event()

        def said(context, usage=None, metadata=None):
            models = [one['model'] for one in usage or []]
            if models == ['one']:
                first_said.set()
                # The second column's count cannot come while this one is said (the lock): this wait ends
                # unanswered, and the count said after it is the newer one.
                second_said.wait(0.5)
            spent(context, usage, metadata)
            if 'two' in models:
                second_said.set()
        def second(kwargs):
            yield piece('Corn.')
            first_said.wait(WAIT)
            yield done(8, 3)
        self.answers.update(one=lambda kwargs: iter([piece('Blue.'), done(12, 5)]), two=second,
                            three=waiting(entered, [piece('Bell')]))
        with patch.object(RunContext, 'spent', said):
            task = self.send(models=('one', 'two', 'three'))
            self.assertTrue(entered.wait(WAIT))
            until(lambda: len(self.stored_of(task['id'], ev.SUBAGENT_FINISHED)) == 2)
            self.engine.cancel_task({'id': task['id']})
            task = self.reach(task['id'], rec.CANCELED)
        self.assertEqual(self.stored(task['id'])[-1][1]['usage'],
                         [ev.token_usage('ollama', 'one', 12, 5), ev.token_usage('ollama', 'two', 8, 3)])

    def test_a_run_whose_columns_were_each_stopped_is_stopped_and_one_with_a_failure_fails(self):
        for failing in (False, True):
            with self.subTest(failing=failing):
                entered = {model: threading.Event() for model in ('one', 'two')}
                self.answers.update(one=waiting(entered['one'], [piece('Blue')]),
                                    two=waiting(entered['two'], [piece('Corn')]))
                if failing:
                    def broken(kwargs):
                        entered['two'].set()
                        yield piece('Corn')
                        raise ProviderError('The model stopped answering.')
                    self.answers['two'] = broken
                task = self.send()
                for event in entered.values():
                    self.assertTrue(event.wait(WAIT))
                one = self.run_of(task['id'])['columns'][0]['id']
                self.engine.stop_subagent({'taskId': task['id'], 'subagentRunId': one})
                if not failing:
                    until(lambda: self.run_of(task['id'])['columns'][0]['status'] == 'stopped')
                    two = self.run_of(task['id'])['columns'][1]['id']
                    self.engine.stop_subagent({'taskId': task['id'], 'subagentRunId': two})
                task = self.reach(task['id'], *rec.TERMINAL)
                run = self.run_of(task['id'])
                if failing:
                    self.assertEqual((task['status']['state'], run['status'], run['error']),
                                     (rec.FAILED, 'failed', 'Every model failed.'))
                    self.assertEqual([c['status'] for c in run['columns']], ['stopped', 'failed'])
                else:
                    self.assertEqual((task['status']['state'], run['status'], run['error']),
                                     (rec.CANCELED, 'cancelled', None))
                    self.assertEqual(self.stored(task['id'])[-1][1]['outcome'], ev.cancelled())
                    self.assertEqual([c['status'] for c in run['columns']], ['stopped', 'stopped'])
                self.assertEqual([c['text'] for c in run['columns']], ['Blue', 'Corn'])
                self.assertWellFormed(task['id'])

    def test_sources_are_searched_once_and_every_target_is_sent_the_same(self):
        found = dict(query='question', hits=[dict(title='Reference', text='A shared passage.', id='passage')])
        from src.knowledge import DEFAULT_RAG
        knowledge = dict(DEFAULT_RAG, enabled=True, config_id='config', host='http://127.0.0.1:9', model='embed',
                         collection_ids=['source'])
        settings = RequestSettings(wire=WireOptions(options={'num_ctx': 2048}, system='Shared instructions',
                                                    format={'type': 'object'}, keep_alive=30, logprobs=True,
                                                    top_logprobs=2),
                                   view=ViewState(knowledge=knowledge))
        with patch.object(self.context.knowledge, 'retrieve', return_value=found) as retrieve:
            task = self.made('question', images=[GIF], settings=settings)
        self.assertEqual(task['status']['state'], rec.COMPLETED, task['status'])
        self.assertEqual(retrieve.call_count, 1)
        self.assertEqual(retrieve.call_args.args[:2], (knowledge, 'question'))
        (_one, a), (_two, b) = self.calls
        self.assertEqual(a['messages'], b['messages'])
        self.assertTrue(a['messages'][0]['content'].startswith('Shared instructions'))
        self.assertIn('A shared passage.', json.dumps(a['messages']))
        self.assertEqual(a['messages'][-1]['images'], [GIF])
        self.assertEqual({key: a[key] for key in ('format', 'options', 'keep_alive', 'logprobs', 'top_logprobs')},
                         dict(format={'type': 'object'}, options={'num_ctx': 2048}, keep_alive=30, logprobs=True,
                              top_logprobs=2))
        # The search is the engine's own call, and what it found is the run's from then on.
        start, = self.stored_of(task['id'], ev.TOOL_CALL_START)
        self.assertEqual((start['toolCallName'], start['metadata'][ev.TUREEN]['origin']), ('search_collection', 'engine'))
        found['hits'][0]['text'] = 'changed later'
        run = self.run_of(task['id'])
        self.assertEqual(run['retrieval']['hits'][0]['text'], 'A shared passage.')
        self.assertEqual(run['context_estimate']['parts']['retrieval'], 5)
        # A query typed for the search is searched instead of the prompt.
        with patch.object(self.context.knowledge, 'retrieve', return_value=found) as retrieve:
            self.made('question', settings=RequestSettings(view=ViewState(knowledge=knowledge, query_override='flowers')))
        self.assertEqual(retrieve.call_args.args[1], 'flowers')

    def test_reasoning_is_streamed_apart_from_the_answer(self):
        self.answers['one'] = lambda kwargs: iter([piece('', 'The sky '), piece('', 'is blue. '), piece('Blue.'),
                                                   piece('', 'And again.'), done()])
        task = self.made(settings=self.settings(thinking=True))
        self.assertEqual(self.calls[0][1]['thinking'], True)
        one, two = self.run_of(task['id'])['columns']
        self.assertEqual((one['thinking'], one['text'], two['thinking']), ('The sky is blue. And again.', 'Blue.', ''))
        types = [event['type'] for event in self.stored_of(task['id'], ev.REASONING_START)]
        self.assertEqual(len(types), 2)  # reopened after the answer began
        self.assertWellFormed(task['id'])

    def test_attachments_go_to_every_target_and_are_read_back(self):
        task = self.made(images=[GIF])
        attached = self.db.runs.get_run(task['id'])
        for _host, kwargs in self.calls:
            self.assertEqual(kwargs['messages'], [{'role': 'user', 'content': 'Name a blue flower.', 'images': [GIF]}])
        run = self.run_of(task['id'])
        self.assertEqual(len(run['references']), 1)
        self.assertEqual(base64.b64encode(store_reads.read_artifact(self.storage, run['references'][0])).decode('ascii'), GIF)
        self.assertEqual(attached['state'], rec.COMPLETED)
        made = store_reads.export_snapshot(self.storage, task['contextId'])
        self.assertEqual(made['messages'][0]['images'], [GIF])
        # A file gone leaves the export written, without it.
        (Path(self.db.artifacts._path(run['references'][0]))).unlink()
        self.assertNotIn('images', store_reads.export_snapshot(self.storage, task['contextId'])['messages'][0])

    def test_usage_is_each_columns_and_totalled_and_kept_by_a_stop(self):
        # What was read from a cache and written to one within the prompt's count; a count above it is left out.
        self.answers.update(one=lambda kwargs: iter([piece('Blue.'), done(12, 5, 4, 2)]),
                            two=lambda kwargs: iter([piece('Corn.'), done(8, 3, written=9)]))
        task = self.made()
        expected = [ev.token_usage('ollama', 'one', 12, 5, cached_input_tokens=4, cache_write_input_tokens=2),
                    ev.token_usage('ollama', 'two', 8, 3)]
        self.assertEqual(self.stored(task['id'])[-1][1]['usage'], expected)
        self.assertEqual([column['usage'] for column in self.run_of(task['id'])['columns']], expected)
        self.assertEqual(self.changes(task['id'])[-1]['statusUpdate']['status']['state'], rec.COMPLETED)
        ended, = [e for e in self.stored_of(task['id'], ev.TEXT_MESSAGE_END) if 'metadata' in e and
                  e['metadata'][ev.TUREEN].get('metrics', {}).get('eval_count') == 5]
        self.assertEqual(ended['metadata'][ev.TUREEN]['doneReason'], 'stop')
        # One column answered, the other stopped with the run: what the answer used is the stopped run's.
        entered = threading.Event()
        self.answers.update(one=lambda kwargs: iter([piece('Blue.'), done(12, 5)]),
                            two=waiting(entered, [piece('Corn')]))
        task = self.send()
        self.assertTrue(entered.wait(WAIT))
        until(lambda: ev.SUBAGENT_FINISHED in self.types(task['id']))
        self.engine.cancel_task({'id': task['id']})
        task = self.reach(task['id'], rec.CANCELED)
        closing = self.stored(task['id'])[-1][1]
        self.assertEqual((closing['outcome'], closing['usage']), (ev.cancelled(), [ev.token_usage('ollama', 'one', 12, 5)]))
        self.assertEqual(self.run_of(task['id'])['usage'], [ev.token_usage('ollama', 'one', 12, 5)])

    def test_a_failed_run_keeps_what_its_columns_used(self):
        # Both columns answered and were counted; the run then fails as it ends: the failing end keeps the counts.
        self.answers.update(one=lambda kwargs: iter([piece('Blue.'), done(12, 5)]),
                            two=lambda kwargs: iter([piece('Corn.'), done(8, 3)]))
        with patch.object(RunContext, 'finish', side_effect=RuntimeError('The disk is full')):
            task = self.made()
        self.assertEqual(task['status']['state'], rec.FAILED)
        closing = self.stored(task['id'])[-1][1]
        self.assertEqual((closing['type'], closing['usage']),
                         (ev.RUN_ERROR, [ev.token_usage('ollama', 'one', 12, 5), ev.token_usage('ollama', 'two', 8, 3)]))
        self.assertEqual(self.run_of(task['id'])['usage'], closing['usage'])

    def test_two_runs_in_a_session_are_in_order(self):
        first = self.made('Name a blue flower.')
        self.answers['one'] = lambda kwargs: iter([piece('Red.'), done()])
        second = self.made('Name a red flower.', context_id=first['contextId'])
        self.assertEqual(second['contextId'], first['contextId'])
        runs, before = self.db.runs.read_session(first['contextId'])
        self.assertEqual(([run['id'] for run in runs], before), ([first['id'], second['id']], None))
        readers = SessionReader.fold(runs)
        self.assertEqual([run_from_tree(reader.tree(), index)['prompt'] for index, reader in enumerate(readers)],
                         ['Name a blue flower.', 'Name a red flower.'])
        self.assertEqual(store_reads.get_chat(self.storage, first['contextId'])['title'], 'Name a blue flower.')
        made = store_reads.export_snapshot(self.storage, first['contextId'])
        self.assertEqual([(m['role'], m['content']) for m in made['messages']],
                         [('user', 'Name a blue flower.'), ('assistant', 'answer one'), ('assistant', 'answer two'),
                          ('user', 'Name a red flower.'), ('assistant', 'Red.'), ('assistant', 'answer two')])

    def test_the_derived_rows_are_what_search_and_export_need(self):
        self.answers.update(one=lambda kwargs: iter([piece('A cornflower, also called bachelor button.'), done(9, 3)]),
                            two=lambda kwargs: iter([piece('Forget-me-not.'), done()]))
        task = self.made('Name a blue flower\nfor the garden')
        session = task['contextId']
        # The answers are the session's messages in the order they ended, which the columns' race decides.
        user, *answers = self.db.runs.context_messages(session)
        one, two = sorted(answers, key=lambda message: message['name'])
        self.assertEqual([(m['role'], m['name'], m['content']) for m in (user, one, two)],
                         [('user', None, 'Name a blue flower\nfor the garden'),
                          ('assistant', 'Local / one', 'A cornflower, also called bachelor button.'),
                          ('assistant', 'OpenRouter / two', 'Forget-me-not.')])
        run = self.run_of(task['id'])
        self.assertEqual(run['messages'], [user['uid']])
        self.assertEqual(run['answers'], [one['uid'], two['uid']])
        # The prompt is found, and each column's answer, each naming its own message; the title too.
        modes = dict(kinds=('comparison',), modes=('comparison',))
        for query, uid in (('garde', user['uid']), ('bachelor', one['uid']), ('forget', two['uid'])):
            with self.subTest(query=query):
                found = store_reads.sidebar_snapshot(self.storage, query, **modes)['groups']['comparison']
                self.assertEqual([(row['id'], row['match_uid']) for row in found], [(session, uid)])
        self.assertEqual([row['id'] for row in store_reads.sidebar_snapshot(self.storage, 'blue', **modes)['groups']['comparison']],
                         [session])
        # Open goes to the run store's session; export reads the log.
        self.assertEqual(store_reads.conversation_page(self.storage, session)['kind'], 'comparison')
        made = store_reads.export_snapshot(self.storage, session)
        self.assertEqual(made, snapshot(self.db.runs.get_session(session), self.db.runs.read_session(session)[0],
                                        self.storage.db.artifacts.read, lambda host_id: dict(test_engine.HOSTS)[host_id]))
        text = export_markdown(made)
        self.assertTrue(text.startswith('# Name a blue flower\n\n## User\n\nName a blue flower\nfor the garden\n'))
        self.assertIn('## one\n\nA cornflower, also called bachelor button.\n', text)
        self.assertIn('## two\n\nForget-me-not.\n', text)
        exported = json.loads(export_json(made))['conversation']
        self.assertEqual([target['status'] for target in exported['targets']], ['complete', 'complete'])
        self.assertEqual(exported['messages'][1]['api_details']['host_name'], 'Local')
        # Renamed, pinned and deleted through the seam: its rows and search entries go with it.
        store_reads.update_title(self.storage, session, 'Renamed flowers').result()
        self.assertEqual(store_reads.get_chat(self.storage, session)['title'], 'Renamed flowers')
        store_reads.update_chat_pinned(self.storage, session, True).result()
        self.assertEqual(store_reads.sidebar_snapshot(self.storage, kinds=('comparison',))['groups']['pinned'][0]['id'], session)
        self.engine.delete_session({'contextId': session})
        self.assertIsNone(store_reads.get_chat(self.storage, session))
        self.assertEqual(self.db.runs.context_messages(session), [])
        self.assertEqual(store_reads.sidebar_snapshot(self.storage, 'bachelor')['groups']['comparison'], [])

    def test_the_models_are_busy_from_the_start_until_each_kind_of_end(self):
        from src import comparison
        models, seen = self.context.services.models, []
        check = comparison.check_targets
        def checked(app, targets, *args, **kwargs):
            seen.append(self.busy(*[target['model'] for target in targets]))  # before anything is asked of a host
            return check(app, targets, *args, **kwargs)
        stack = patch('src.comparison.check_targets', checked)
        stack.start()
        self.addCleanup(stack.stop)
        entered = threading.Event()
        endings = {
            'done': {},
            'one failed': dict(one=lambda kwargs: (_ for _ in ()).throw(ProviderError('No such model.'))),
            'refused by the checks': dict(models=('one', 'gone')),
            'cancelled': dict(one=waiting(entered), two=waiting()),
        }
        for ending, answers in endings.items():
            with self.subTest(ending=ending):
                seen.clear()
                entered.clear()
                self.answers.clear()
                self.answers.update({key: value for key, value in answers.items() if key != 'models'})
                task = self.send(models=answers.get('models', ()))
                if ending == 'cancelled':
                    self.assertTrue(entered.wait(WAIT))
                    self.assertEqual(self.busy(), [True, True])
                    self.engine.cancel_task({'id': task['id']})
                self.reach(task['id'], *rec.TERMINAL)
                until(lambda: models.active == {})
                self.assertEqual(seen, [[True, True]])

    def test_a_reader_joining_mid_stream_sees_what_a_replay_does(self):
        said = {model: threading.Event() for model in ('one', 'two')}
        go = threading.Event()
        def gated(text):
            def chat(kwargs):
                yield piece('', 'Hmm. ')
                yield piece(text)
                said[kwargs['model']].set()  # once the kind has written the piece
                go.wait(WAIT)
                yield piece(' More.')
                yield done(2, 2)
            return chat
        self.answers.update(one=gated('Blue.'), two=gated('Corn.'))
        task = self.send()
        for event in said.values():
            self.assertTrue(event.wait(WAIT))
        follower = Follower(self.engine, task['id']).start()
        # What is open when it joins comes to it as the text so far.
        until(lambda: [(c['thinking'], c['text']) for c in run_from_tree(follower.reader.tree(), 0)['columns']] ==
              [('Hmm. ', 'Blue.'), ('Hmm. ', 'Corn.')], message='The reader did not see the text so far')
        go.set()
        self.reach(task['id'], *rec.TERMINAL)
        self.assertEqual(follower.wait(WAIT), Follower.FINISHED)
        replayed, = SessionReader.fold([self.db.runs.get_run(task['id']) | {'events': self.db.runs.read_events(task['id'])}])
        self.assertEqual(follower.reader.tree(), replayed.tree())
        self.assertEqual([c['text'] for c in run_from_tree(follower.reader.tree(), 0)['columns']],
                         ['Blue. More.', 'Corn. More.'])


# A comparison left working when its process dies: both columns stream a piece and wait.
CRASH = """
import sys, threading, time
from unittest.mock import patch
sys.path[:0] = [sys.argv[1], sys.argv[1] + '/tests']
from provider_fixture import provider_patch
from src.comparison import send_params
from src.records import RequestSettings
from src.runtime import Runtime

def chat(host=None, **kwargs):
    yield dict(message={'content': 'Half'}, done=False)
    threading.Event().wait(60)
provider_patch('chat', side_effect=chat).start()
import runner_home
runner_home.skills_of_a_child()
runtime = Runtime(sys.argv[2]).start()
patch.object(runtime.context.services.catalog, 'models', return_value=[('one', None), ('two', None)]).start()
host = runtime.context.storage.get_all_hosts()[0]
targets = [dict(host_id=host['id'], model=model) for model in ('one', 'two')]
task = runtime.engine.send(send_params(RequestSettings(), targets, 'Left working'))
print(task['id'], flush=True)
store = runtime.context.storage.db.runs
for _ in range(1000):
    if sum(row['type'] == 'TEXT_MESSAGE_START' for row in store.read_events(task['id'])) == 2:
        break
    time.sleep(0.01)
print('waiting', flush=True)
threading.Event().wait(60)
"""


def crashed(folder):
    """The task id of a comparison left working in `folder` by a process that died while its columns answered."""
    process = subprocess.Popen([sys.executable, '-c', CRASH, str(ROOT), folder], cwd=ROOT,
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    guard = threading.Timer(60, process.kill)
    guard.start()
    found = None
    try:
        for line in process.stdout:  # the migration says what it does on the way
            if kit.UUID.fullmatch(line.strip()):
                found = line.strip()
            elif found and line.strip() == 'waiting':
                break
        return found
    finally:
        process.kill()
        process.wait(10)
        guard.cancel()
        process.stdout.close()


class RestartTests(unittest.TestCase):
    def test_a_run_working_when_its_process_dies_is_closed_as_failed_by_the_restart(self):
        temp = tempfile.TemporaryDirectory(prefix='tureen-comparison-')
        self.addCleanup(temp.cleanup)
        task_id = crashed(temp.name)
        self.assertIsNotNone(task_id)
        runtime = Runtime(temp.name).start()
        self.addCleanup(runtime.stop)
        task = runtime.engine.get_task({'id': task_id})
        self.assertEqual(task['status']['state'], rec.FAILED)
        rows = runtime.context.storage.db.runs.read_events(task_id)
        self.assertEqual([row['type'] for row in rows][:3], [ev.RUN_STARTED, ev.SUBAGENT_STARTED, ev.SUBAGENT_STARTED])
        self.assertEqual((rows[-1]['type'], rows[-1]['event']['code']), (ev.RUN_ERROR, 'interrupted'))
        reader, = SessionReader.fold([runtime.context.storage.db.runs.get_run(task_id) | {'events': rows}])
        run = run_from_tree(reader.tree(), 0)
        self.assertEqual((run['status'], [column['status'] for column in run['columns']]),
                         ('interrupted', ['failed', 'failed']))
        self.assertEqual(runtime.context.services.models.active, {})


class KindTests(unittest.TestCase):
    def test_the_kind_is_the_applications_and_registered_by_the_runtime(self):
        self.assertIn(ComparisonKind, APP_KINDS)
        self.assertEqual(ComparisonKind.name, 'comparison')
        self.assertIn('comparison', rec.KINDS)


# The tests that cannot apply over the socket: the mark in each one's source, and why (see `engine_modes`).
EXCLUDED: dict = {}
engine_modes.over_socket(globals(), test_engine.EngineCase, EXCLUDED)


if __name__ == '__main__':
    unittest.main()
