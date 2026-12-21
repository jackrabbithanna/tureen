"""Decisions without widgets: the request a form or a `decide` call fills in, what refuses one, and a run through
the engine from its request to its events, its rows and its artifacts."""
import base64
import json
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import engine_modes
import engine_kind as kit
import test_engine
import walkthroughs as walks
from engine_kind import WAIT, Reader, normal, until
from src.decision_run import (DecisionKind, prepare, read_state, request_from_decide, request_record, run_from_tree,
                              send_params, snapshot)
from src.engine import events as ev
from src.engine import records as rec
from src.engine.errors import EngineError
from src.engine.feed import key_of
from src.engine.reader import SessionReader
from src.export import export_markdown
from src.run_derived import derive_run
from src.run_store import replay
from src.providers import OllamaProvider, ProviderError, RequestCancelled
from src.providers.registry import PROVIDERS
from src.records import DecisionSettings, ModelTarget
from src.runtime import APP_KINDS, Runtime
from provider_fixture import LIMITED, limited_host, provider_patch
import store_reads

ROOT = Path(__file__).resolve().parents[1]
ANSWER = json.loads((Path(__file__).parent / 'fixtures' / 'systemone_ollama.json').read_text())
QUESTIONS = {'billing': {'type': 'noul'},
             'tone': {'type': 'choice', 'criteria': {'angry': None, 'calm': None, 'excited': None}},
             'urgency': {'type': 'score', 'criteria': ['low', 'middle', 'high']}}
BLIND = {'name': 'blind', 'capabilities': ['decision']}
MODELS = [{'name': 'seeing', 'capabilities': ['decision', 'vision']}, BLIND,
          {'name': 'qwen3.5:0.8b', 'capabilities': ['decision']}]
PNG = base64.b64encode(b'\x89PNG\r\n\x1a\n' + b'a picture').decode('ascii')
GIF = base64.b64encode(b'GIF89a' + b'another').decode('ascii')
THIRD = base64.b64encode(b'GIF89a' + b'a third').decode('ascii')


class DecisionCase(test_engine.EngineCase):
    """A runtime with the application's decision kind and the scripted kinds under every other name, its
    provider's `decide` and model list replaced."""
    leave_out = ('decision',)

    def setUp(self):
        for name, value in (('decide', ANSWER), ('list_decision_models', MODELS)):
            patcher = provider_patch(name, return_value=value)
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)
        super().setUp()
        self.addCleanup(self._models_free)

    def _models_free(self):
        """No model is left held. A run just stopped lets go as its host call returns, a moment after its state."""
        models = self.runtime.context.services.models
        deadline = time.monotonic() + 10
        while models.active and time.monotonic() < deadline:
            time.sleep(0.005)
        self.assertEqual(models.active, {})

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
        self.host = self.storage.get_host('a41d')
        return runtime

    def settings(self, questions=QUESTIONS, model='seeing', mode='text', host_id='a41d'):
        return DecisionSettings(ModelTarget(host_id, model=model), questions, mode)

    def send(self, text='The invoice was charged twice.', images=(), context_id=None, **settings):
        attached = store_reads.attach(self.storage, list(images), context_id).result() if images else []
        return self.engine.send(send_params(self.settings(**settings), text, attached, context_id))

    def decided(self, *args, **kwargs):
        task = self.send(*args, **kwargs)
        return self.reach(task['id'], *rec.TERMINAL)

    def tree(self, task_id):
        reader, = SessionReader.fold([self.db.runs.get_run(task_id) | {'events': self.db.runs.read_events(task_id)}])
        return reader.tree()

    def stalled(self):
        """A `decide` that waits until it is cancelled."""
        entered = threading.Event()
        def decide(provider, model, state, questions, images=None, cancellable=None, **kwargs):
            entered.set()
            while not cancellable.is_cancelled():
                time.sleep(0.005)
            raise RequestCancelled()
        self.decide.side_effect = decide
        return entered


class PrepareTests(DecisionCase):
    """What blocks a request before it is sent: the same checks in the tab and in the run."""

    def test_a_request_is_resolved_or_refused_with_the_reason(self):
        request = prepare(self.context, self.host, self.settings(), 'state')
        target = request.settings.target
        self.assertEqual((target.host_id, target.url, target.model, target.host_name),
                         ('a41d', 'http://127.0.0.1:9', 'seeing', 'Local'))
        self.assertEqual((request.state, request.images, request.settings.questions), ('state', [], QUESTIONS))
        self.assertEqual([question.name for question in request.questions], list(QUESTIONS))
        self.assertEqual(request.connection.url, 'http://127.0.0.1:9')
        refused = [
            (dict(host=None), 'Select an available model'),
            (dict(settings=self.settings(model=None)), 'Select an available model'),
            (dict(settings=DecisionSettings(None, QUESTIONS)), 'Select an available model'),
            (dict(settings=self.settings({})), 'at least one named question'),
            (dict(settings=self.settings({'a': {'type': 'choice'}})), 'between 1 and 255'),
            (dict(settings=self.settings({f'q{n}': {'type': 'noul'} for n in range(65)})), 'at most 64 questions'),
            (dict(settings=self.settings(dict(QUESTIONS, where={'type': 'box'})), images=['aGVsbG8=']), 'box questions'),
            (dict(images=['aGVsbG8='], entry=BLIND), 'does not accept images'),
            (dict(settings=self.settings(mode='json'), text='{"a": '), 'The state is not valid JSON'),
        ]
        for changes, reason in refused:
            values = dict(dict(host=self.host, settings=self.settings(), text='state'), **changes)
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                prepare(self.context, **values)
        with patch.dict(PROVIDERS, LIMITED):
            limited = limited_host(self.storage)
            with self.assertRaisesRegex(ValueError, 'does not offer decision models'):
                prepare(self.context, limited, self.settings(host_id=limited['id']), 'state')
            # The host the settings name is the one that is asked.
            with self.assertRaisesRegex(ValueError, 'Select an available model'):
                prepare(self.context, limited, self.settings(), 'state')

    def test_json_state_is_parsed_and_text_is_sent_as_written(self):
        self.assertEqual(read_state(' {"a": [1, null]} ', 'json'), {'a': [1, None]})
        self.assertEqual(read_state('"text"', 'json'), 'text')
        self.assertEqual(read_state(' {"a": 1} ', 'text'), ' {"a": 1} ')
        for text in ('', '{"a": NaN}', '{"a": 1, "a": 2}'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                read_state(text, 'json')


class RequestTests(DecisionCase):
    """The request record: what the form fills in, what a `decide` call makes, and what the engine refuses."""

    def test_the_record_round_trips_as_json_and_is_refused_when_malformed(self):
        record = request_record(self.settings(mode='json'))
        self.assertEqual(record, {'kind': 'decision', 'target': {'hostId': 'a41d', 'model': 'seeing'},
                                  'questions': QUESTIONS, 'stateMode': 'json'})
        self.assertEqual(rec.check_request(json.loads(json.dumps(record))), record)
        params = send_params(self.settings(), 'A state', [(str(uuid.uuid4()), 'image/png')])
        sent = rec.read_send(json.loads(json.dumps(params)))
        self.assertEqual((sent.use, sent.request), ('start', request_record(self.settings())))
        self.assertEqual([rec.part_kind(part) for part in sent.message['parts']], ['text', 'url'])
        for broken in ({**record, 'stateMode': 'yaml'}, {k: v for k, v in record.items() if k != 'target'},
                       {**record, 'target': {'hostId': 'a41d'}}, {**record, 'state': 'the state goes in the message'}):
            with self.subTest(broken=broken), self.assertRaises(rec.InvalidRequest):
                rec.check_request(broken)
        # What the record's table passes and the questions do not: refused by the kind, and nothing is made.
        for questions in ({}, {'tone': {'type': 'choice'}}, {'a': {'type': 'sometimes'}}):
            with self.subTest(questions=questions), self.assertRaises(EngineError) as raised:
                self.send(questions=questions)
            self.assertEqual(raised.exception.code, -32602)
        self.assertEqual(self.db.runs.list_runs()[1], 0)
        self.decide.assert_not_called()

    def test_a_decide_call_makes_the_request_the_form_would(self):
        image = str(uuid.uuid4())
        arguments = {'role': 'judge', 'state': 'A bedtime story about owls.', 'images': [{'ref': 'image#2'}],
                     'questions': {'suitable': {'type': 'noul', 'criteria': 'Suitable for a 5-year-old'},
                                   'tone': {'type': 'choice', 'options': [{'name': 'calm', 'description': 'Quiet'},
                                                                          {'name': 'scary'}]},
                                   'length': {'type': 'score', 'levels': ['short', 'long']}}}
        params = request_from_decide(arguments, ('a41d', 'seeing'), {'image#2': (image, 'image/png')}.get)
        asked = {'suitable': {'type': 'noul', 'instructions': 'Suitable for a 5-year-old'},
                 'tone': {'type': 'choice', 'criteria': {'calm': 'Quiet', 'scary': None}},
                 'length': {'type': 'score', 'criteria': ['short', 'long']}}
        self.assertEqual(params, send_params(self.settings(asked), 'A bedtime story about owls.', [(image, 'image/png')])
                         | {'message': params['message']})
        self.assertEqual(rec.read_send(params).request, request_record(self.settings(asked)))
        self.assertEqual(params['message']['parts'][1], rec.url_part('tureen:artifact/' + image, 'image/png'))
        # A model named in the call stands for the resolved target.
        named = request_from_decide({'state': 'x', 'questions': {'q': {'type': 'noul'}},
                                     'model': {'host': 'b52e', 'name': 'other'}})
        self.assertEqual(rec.read_send(named).request['target'], {'hostId': 'b52e', 'model': 'other'})
        for broken in ({'state': '', 'questions': {'q': {'type': 'noul'}}}, {'state': 'x', 'questions': {}},
                       {'state': 'x', 'questions': {'q': {'type': 'maybe'}}}, {'state': 'x', 'questions': {'q': {'type': 'noul'}},
                                                                               'extra': 1},
                       {'state': 'x', 'questions': {'q': {'type': 'choice'}}},
                       {'state': 'x', 'questions': {'q': {'type': 'noul'}}, 'images': [{'ref': 'image#1'}]}):
            with self.subTest(broken=broken), self.assertRaises(rec.InvalidRequest):
                request_from_decide(broken, ('a41d', 'seeing'))
        with self.assertRaises(rec.InvalidRequest):
            request_from_decide({'state': 'x', 'questions': {'q': {'type': 'noul'}}})
        # And the engine runs what the call made.
        made = request_from_decide({'state': 'Owls hoot.', 'questions': {'billing': {'type': 'noul'}}}, ('a41d', 'seeing'))
        task = self.engine.send(made)
        self.assertEqual(self.reach(task['id'], *rec.TERMINAL)['status']['state'], rec.COMPLETED)
        self.assertEqual(self.decide.call_args.args[1:], ('seeing', 'Owls hoot.', {'billing': {'type': 'noul'}}))

    def test_request_level_settings_are_applied(self):
        record = request_record(self.settings())
        # A request may narrow the models allowed: one it leaves out is refused, and never sent.
        narrowed = {**record, 'allowedModels': [{'hostId': 'a41d', 'model': 'blind'}]}
        message = send_params(self.settings(), 'state')['message']
        task = self.engine.send(rec.send_params(message, narrowed))
        task = self.reach(task['id'], rec.REJECTED)
        self.assertEqual(task['status']['message']['parts'][0]['text'], 'This model is not allowed.')
        self.decide.assert_not_called()
        # Its own values are the run's, as the layer they came from says, and are echoed with the request.
        overridden = {**record, 'overrides': {'limits.max_tool_calls': 3}}
        task = self.engine.send(rec.send_params(send_params(self.settings(), 'state')['message'], overridden))
        self.reach(task['id'], rec.COMPLETED)
        started = self.stored(task['id'])[0][1]
        _task, echoed = ev.read_forwarded(started['input'])
        self.assertEqual(echoed['settings']['limits.max_tool_calls'], {'value': 3, 'layer': 'request'})
        self.assertEqual(self.db.runs.get_run(task['id'])['request']['settings']['limits.max_tool_calls']['layer'],
                         'request')


class DecisionRunTests(DecisionCase):
    """A decision through the engine with no widgets: its events, its rows and its artifacts."""

    def check_walk(self, walk, task_id, reader):
        """The engine's walk-through check (`test_engine.WalkThroughTests.check_walk`), each text keyed by what it
        belongs to as `normal` names it: the run makes the ids a script is given."""
        def texts(found):
            return normal(list(found.items()))
        self.assertEqual(normal(reader.events()), normal(walk.events))
        for event in self.assertWellFormed(task_id):
            self.assertNotIn(None, event.values())
        self.assertEqual(normal(self.stored(task_id)), normal(walk.stored_events()))
        replayed = replay(self.db.runs.read_events(task_id))
        self.assertEqual(normal([e for s, e in replayed if s is not None]),
                         normal([e for s, e in walk.events if s is not None]))
        self.assertEqual(texts(kit.texts_of(replayed)), texts(kit.texts_of(walk.events)))
        self.assertEqual(normal(self.changes(task_id)), normal(walk.changes))
        self.assertEqual(texts(reader.texts), texts(kit.texts_of(walk.events)))
        joined = [(event['type'], event, kit.texts_of(walk.events).get((event['type'], key_of(event)))
                   if event['type'] in ev.CONTENT else None) for _sequence, event in walk.stored_events()]
        derived = derive_run(walk.task_id, walk.request, joined, 0, [])
        self.assertEqual(normal([(m['role'], m['name'], m['content'], m['tool_calls'], m['tool_call_id'])
                                 for m in self.db.runs.context_messages(walk.thread_id)]),
                         normal([(m.role, m.name, m.content, m.tool_calls, m.tool_call_id) for m in derived.messages]))

    def test_a_decision_is_walk_through_three(self):
        walk = kit.fresh(walks.decision())
        self.decide.return_value = walks.ANSWERS
        task = self.engine.send(walk.sent[0])
        reader = Reader(self.engine, task['id'])
        self.reach(task['id'], *rec.TERMINAL)
        reader.wait()
        self.check_walk(walk, task['id'], reader)
        self.assertEqual(self.decide.call_args.args[1:], ('qwen3.5:0.8b', 'Thank you for your letter of the 3rd.',
                                                          walks.QUESTIONS))
        self.assertEqual(self.decide.call_args.kwargs['images'], None)

    def test_a_run_read_back_is_what_was_asked_and_answered(self):
        task = self.decided(mode='json', text='{"n": 1}')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.decide.call_args.args[1:], ('seeing', {'n': 1}, QUESTIONS))
        artifact, = task['artifacts']
        self.assertEqual((artifact['name'], artifact['parts']), ('decision#1', [rec.data_part(ANSWER)]))
        run = run_from_tree(self.tree(task['id']), 0)
        self.assertEqual({key: run[key] for key in ('status', 'state', 'state_mode', 'questions', 'result', 'error',
                                                     'images', 'target')},
                         dict(status='done', state='{"n": 1}', state_mode='json', questions=QUESTIONS, result=ANSWER,
                              error=None, images=[], target=dict(host_id='a41d', model='seeing')))
        finished = self.stored(task['id'])[-1][1]
        self.assertEqual(finished['usage'], [ev.token_usage('ollama', 'd3', 449, 0)])
        self.assertNotIn('metadata', finished)  # the host reported no cost
        self.assertEqual(store_reads.get_chat(self.storage, task['contextId'])['title'], '{"n": 1}')

    def test_images_go_in_as_artifacts_and_are_read_back(self):
        # A draft's image is an artifact no run has taken; sending names it, and the run takes it.
        store_reads.save_draft(self.storage, dict(id='draft', mode='decision', text='written', settings={}, revision=3,
                                     images=[PNG])).result()
        held, = store_reads.draft_with_files(self.db.runs, 'draft')['files']
        self.assertIsNone(self.db.artifacts.get(held['id'])['run_id'])
        attached = store_reads.attach(self.storage, [PNG, GIF], draft_id='draft').result()
        self.assertEqual(attached[0], (held['id'], 'image/png'))
        self.assertEqual(attached[1][1], 'image/gif')
        # The draft's image cannot be named but by a send written in that draft.
        with self.assertRaises(EngineError) as raised:
            self.engine.send(send_params(self.settings(), 'Not mine.', attached[:1]))
        self.assertEqual(raised.exception.code, -32602)
        task = self.engine.send(send_params(self.settings(), 'See these.', attached, draft=('draft', 3)))
        task = self.reach(task['id'], rec.COMPLETED)
        self.assertEqual(self.decide.call_args.kwargs['images'], [PNG, GIF])
        for artifact_id, _type in attached:
            row = self.db.artifacts.get(artifact_id)
            self.assertEqual((row['run_id'], row['session_id']), (task['id'], task['contextId']))
        self.assertEqual(base64.b64encode(store_reads.read_artifact(self.storage, attached[1][0])).decode('ascii'), GIF)
        tree = self.tree(task['id'])
        self.assertEqual(tree['fields']['artifacts'], [artifact_id for artifact_id, _type in attached])
        self.assertEqual(run_from_tree(tree, 0)['images'], [artifact_id for artifact_id, _type in attached])
        user = self.db.runs.context_messages(task['contextId'])[0]
        self.assertEqual([artifact['id'] for artifact in user['artifacts']], [held['id'], attached[1][0]])
        # The run consumed the draft it was written in, and keeps what it took.
        self.assertIsNone(store_reads.draft_with_files(self.db.runs, 'draft'))
        self.assertEqual(self.db.artifacts.get(held['id'])['run_id'], task['id'])
        # The next run of the session names the same images again, and they stay the first run's.
        again = self.engine.send(send_params(self.settings(), 'Again.', store_reads.attach(self.storage, 
            [PNG], task['contextId']).result(), task['contextId']))
        self.reach(again['id'], rec.COMPLETED)
        self.assertEqual(self.db.artifacts.get(held['id'])['run_id'], task['id'])
        self.assertEqual(self.decide.call_args.kwargs['images'], [PNG])
        # An artifact of another session cannot be named.
        with self.assertRaises(EngineError) as raised:
            self.engine.send(send_params(self.settings(), 'Theirs.', [attached[0]]))
        self.assertEqual(raised.exception.code, -32602)
        # A draft that drops an image removes it, if no run took it.
        store_reads.save_draft(self.storage, dict(id='other', mode='decision', text='', settings={}, revision=1,
                                     images=[THIRD])).result()
        dropped, = store_reads.draft_with_files(self.db.runs, 'other')['files']
        store_reads.save_draft(self.storage, dict(id='other', mode='decision', text='', settings={}, revision=2, images=[])).result()
        self.assertIsNone(self.db.artifacts.get(dropped['id']))

    def test_images_are_converted_for_a_host_that_names_formats_and_sent_as_given_otherwise(self):
        made = []
        def converted(images, formats):
            made.append((list(images), formats))
            return ['cG5n' for image in images]
        with patch('src.decision_run.in_formats', converted):
            self.decided(images=[GIF])
            self.assertEqual((made, self.decide.call_args.kwargs['images']), ([], [GIF]))
            limited = replace(OllamaProvider.capabilities, decision_image_formats=('png', 'jpeg'))
            with patch.object(OllamaProvider, 'capabilities', limited):
                task = self.decided(images=[GIF])
                self.assertEqual(made, [([GIF], ('png', 'jpeg'))])
                self.assertEqual(self.decide.call_args.kwargs['images'], ['cG5n'])
                # The run keeps the image as it was attached.
                image, = run_from_tree(self.tree(task['id']), 0)['images']
                self.assertEqual(base64.b64encode(store_reads.read_artifact(self.storage, image)).decode('ascii'), GIF)
        # One that cannot be converted is sent as it is, for the server to refuse.
        with patch.object(OllamaProvider, 'capabilities', limited), patch('src.decision_run.in_formats',
                                                                          side_effect=ValueError):
            self.decided(images=[GIF])
        self.assertEqual(self.decide.call_args.kwargs['images'], [GIF])

    def test_a_failure_ends_the_run_with_its_reason(self):
        failures = [
            (dict(side_effect=ProviderError('No such model.')), {}, 'No such model.'),
            (dict(return_value={'answers': 'none'}), {}, 'The response has no answers.'),
            (dict(), dict(questions=dict(QUESTIONS, where={'type': 'box'})), 'This model cannot answer box questions.'),
            (dict(), dict(model='blind', images=[PNG]), 'This model does not accept images.'),
        ]
        for mock, settings, reason in failures:
            with self.subTest(reason=reason):
                self.decide.reset_mock(side_effect=True, return_value=True)
                self.decide.return_value = ANSWER
                for key, value in mock.items():
                    setattr(self.decide, key, value)
                task = self.decided(**settings)
                self.assertEqual(task['status']['state'], rec.FAILED)
                self.assertEqual(task['status']['message']['parts'][0]['text'], reason)
                events = self.assertWellFormed(task['id'])
                self.assertEqual((events[-1]['type'], events[-1]['message']), (ev.RUN_ERROR, reason))
                self.assertEqual(run_from_tree(self.tree(task['id']), 0)['status'], 'failed')
                self.assertEqual(run_from_tree(self.tree(task['id']), 0)['error'], reason)
        # A model being unloaded refuses the run when it is sent.
        self.decide.reset_mock(side_effect=True)
        models = self.context.services.models
        self.assertTrue(models.reserve(self.host, 'seeing'))
        task = self.decided()
        models.release(self.host, 'seeing')
        self.assertEqual(task['status']['message']['parts'][0]['text'], 'Wait for the model operation to finish.')
        self.decide.assert_not_called()
        # The decide call is answered with the reason too.
        self.assertEqual(self.stored(task['id'])[-2][1]['content'], 'Wait for the model operation to finish.')

    def test_a_run_cancelled_mid_request_is_cancelled_and_its_model_free(self):
        entered = self.stalled()
        task = self.send()
        until(entered.is_set)
        self.assertTrue(self.context.services.models.busy(self.host, 'seeing'))
        self.engine.cancel_task({'id': task['id']})
        task = self.reach(task['id'], rec.CANCELED)
        until(lambda: not self.context.services.models.busy(self.host, 'seeing'))
        events = self.assertWellFormed(task['id'])
        self.assertEqual([event['type'] for event in events], [ev.RUN_STARTED, ev.TOOL_CALL_START, ev.TOOL_CALL_END,
                                                               ev.TOOL_CALL_RESULT, ev.RUN_FINISHED])
        self.assertEqual((events[-2]['content'], events[-1]['outcome']), ('Stopped', ev.cancelled()))
        self.assertEqual(task['artifacts'] if 'artifacts' in task else [], [])
        self.assertEqual(run_from_tree(self.tree(task['id']), 0)['status'], 'cancelled')

    def test_the_model_is_busy_from_start_until_each_kind_of_end(self):
        models, seen = self.context.services.models, []
        def checked(*args, **kwargs):
            seen.append(models.busy(self.host, 'seeing'))  # before anything is asked of the host
            return prepare(*args, **kwargs)
        stack = patch('src.decision_run.prepare', checked)
        stack.start()
        self.addCleanup(stack.stop)
        entered = threading.Event()
        endings = {
            'done': dict(),
            'failed': dict(side_effect=ProviderError('No such model.')),
            'refused before it was sent': dict(),
            'cancelled': dict(side_effect=lambda *a, cancellable=None, **k: (
                entered.set(), until(cancellable.is_cancelled), (_ for _ in ()).throw(RequestCancelled()))),
        }
        for ending, mock in endings.items():
            with self.subTest(ending=ending):
                seen.clear()
                self.decide.reset_mock(side_effect=True)
                self.decide.side_effect = mock.get('side_effect')
                questions = dict(QUESTIONS, where={'type': 'box'}) if ending.startswith('refused') else QUESTIONS
                task = self.send(questions=questions)
                if ending == 'cancelled':
                    until(entered.is_set)
                    self.assertTrue(models.busy(self.host, 'seeing'))
                    self.engine.cancel_task({'id': task['id']})
                self.reach(task['id'], *rec.TERMINAL)
                until(lambda: not models.busy(self.host, 'seeing'))
                self.assertEqual(seen, [True])
                self.assertEqual(models.active, {})

    def test_a_stop_while_images_are_converted_ends_the_run_cancelled_and_nothing_reaches_the_host(self):
        converting, release = threading.Event(), threading.Event()
        def slow(images, formats):
            converting.set()
            release.wait(WAIT)
            return list(images)
        limited = replace(OllamaProvider.capabilities, decision_image_formats=('png', 'jpeg'))
        with patch('src.decision_run.in_formats', slow), patch.object(OllamaProvider, 'capabilities', limited):
            task = self.send(images=[GIF])
            until(converting.is_set)
            self.engine.cancel_task({'id': task['id']})
            release.set()
            task = self.reach(task['id'], rec.CANCELED)
            until(lambda: self.engine.idle)
        self.decide.assert_not_called()
        self.assertEqual(self.types(task['id']), [ev.RUN_STARTED, ev.TOOL_CALL_START, ev.TOOL_CALL_END,
                                                  ev.TOOL_CALL_RESULT, ev.RUN_FINISHED])
        self.assertEqual(run_from_tree(self.tree(task['id']), 0)['status'], 'cancelled')

    def test_a_missing_image_file_leaves_the_draft_openable_and_the_export_written(self):
        store_reads.save_draft(self.storage, dict(id='lost', mode='decision', text='kept', settings={}, revision=1,
                                     images=[PNG])).result()
        held, = store_reads.draft_with_files(self.db.runs, 'lost')['files']
        self.db.artifacts.remove_files([held['id']])
        self.assertEqual((store_reads.draft_with_files(self.db.runs, 'lost')['files'], store_reads.get_draft(self.storage, 'lost')['text']), ([], 'kept'))
        task = self.decided(images=[GIF])
        image, = run_from_tree(self.tree(task['id']), 0)['images']
        self.db.artifacts.remove_files([image])
        made = store_reads.export_snapshot(self.storage, task['contextId'])
        self.assertEqual((made['runs'][0]['images'], made['runs'][0]['status']), ([], 'done'))
        self.assertIn('Status: done', export_markdown(made))

    def test_two_decisions_in_one_session_are_in_order(self):
        first = self.decided()
        second = self.decided('A second message, calmer.', context_id=first['contextId'], model='blind',
                              questions={'tone': QUESTIONS['tone']})
        self.assertEqual(second['contextId'], first['contextId'])
        runs, before = self.db.runs.read_session(first['contextId'])
        self.assertEqual(([run['id'] for run in runs], [run['ordinal'] for run in runs], before),
                         ([first['id'], second['id']], [1, 2], None))
        session = SessionReader(first['contextId'])
        session.add_page(runs, before)
        made = [run_from_tree(child, index) for index, child in enumerate(session.tree()['children'])]
        self.assertEqual([(run['position'], run['state'], run['target']['model'], list(run['questions'])) for run in made],
                         [(0, 'The invoice was charged twice.', 'seeing', list(QUESTIONS)),
                          (1, 'A second message, calmer.', 'blind', ['tone'])])
        # A page at a time, newest first.
        page, before = self.db.runs.read_session(first['contextId'], 1)
        self.assertEqual(([run['id'] for run in page], before), ([second['id']], 2))
        self.assertEqual(store_reads.get_chat(self.storage, first['contextId'])['title'], 'The invoice was charged twice.')

    def test_the_derived_rows_are_what_search_and_export_need(self):
        attached = store_reads.attach(self.storage, [PNG]).result()
        task = self.engine.send(send_params(self.settings(), 'Something ate the invoice.\nIt was an aardvark.', attached))
        task = self.reach(task['id'], rec.COMPLETED)
        session = task['contextId']
        user, call, result = self.db.runs.context_messages(session)
        self.assertEqual((user['role'], user['content'], [a['id'] for a in user['artifacts']]),
                         ('user', 'Something ate the invoice.\nIt was an aardvark.', [attached[0][0]]))
        self.assertEqual((call['role'], call['content'], [c['function']['name'] for c in call['tool_calls']]),
                         ('assistant', '', ['decide']))
        self.assertEqual((result['role'], json.loads(result['content'])), ('tool', ANSWER))
        # The state is found, and names the run's message; the title too.
        found = store_reads.sidebar_snapshot(self.storage, 'aardvark', kinds=('decision',), modes=('decision',))['groups']['decision']
        self.assertEqual([(row['id'], row['match_uid']) for row in found], [(session, user['uid'])])
        self.assertEqual(run_from_tree(self.tree(task['id']), 0)['messages'], [user['uid']])
        titled = store_reads.sidebar_snapshot(self.storage, 'Something', kinds=('decision',), modes=('decision',))
        self.assertEqual([row['id'] for row in titled['groups']['decision']], [session])
        # Export reads the log: today's markdown, with the image the run was sent.
        made = store_reads.export_snapshot(self.storage, session)
        self.assertEqual(made, snapshot(self.db.runs.get_session(session), self.db.runs.read_session(session)[0],
                                        self.storage.db.artifacts.read, lambda host_id: 'Local'))
        text = export_markdown(made)
        self.assertTrue(text.startswith('# Something ate the invoice.\n\n## Run 1 · seeing · Local\n\nStatus: done\n'))
        self.assertIn(f'![Attachment 1](data:image/png;base64,{PNG})', text)
        self.assertIn('| billing | noul | 99.3% yes |', text)
        # Renamed, pinned and deleted through the seam: its rows, artifacts and search entries go with it.
        store_reads.update_title(self.storage, session, 'Renamed owl').result()
        self.assertEqual(store_reads.get_chat(self.storage, session)['title'], 'Renamed owl')
        store_reads.update_chat_pinned(self.storage, session, True).result()
        self.assertEqual(store_reads.sidebar_snapshot(self.storage, kinds=('decision',))['groups']['pinned'][0]['id'], session)
        self.engine.delete_session({'contextId': session})
        self.assertIsNone(store_reads.get_chat(self.storage, session))
        self.assertEqual(self.db.runs.context_messages(session), [])
        self.assertIsNone(self.db.artifacts.get(attached[0][0]))
        self.assertEqual(store_reads.sidebar_snapshot(self.storage, 'aardvark')['groups']['decision'], [])


# A decision left working when its process dies: the host never answers.
CRASH = """
import sys, threading, time, uuid
sys.path[:0] = [sys.argv[1], sys.argv[1] + '/tests']
from provider_fixture import provider_patch
from src.decision_run import send_params
from src.records import DecisionSettings, ModelTarget
from src.runtime import Runtime

def decide(*args, **kwargs):
    threading.Event().wait(60)
provider_patch('list_decision_models', return_value=[]).start()
provider_patch('decide', side_effect=decide).start()
import runner_home
runner_home.skills_of_a_child()
runtime = Runtime(sys.argv[2]).start()
host = runtime.context.storage.get_all_hosts()[0]
settings = DecisionSettings(ModelTarget(host['id'], model='seeing'), {'billing': {'type': 'noul'}}, 'text')
task = runtime.engine.send(send_params(settings, 'Left working'))
store = runtime.context.storage.db.runs
for _ in range(1000):
    if any(row['type'] == 'TOOL_CALL_END' for row in store.read_events(task['id'])):
        break
    time.sleep(0.01)
print(task['id'], flush=True)
threading.Event().wait(60)
"""


def crashed(folder):
    """The task id of a decision left working in `folder` by a process that died during its request."""
    process = subprocess.Popen([sys.executable, '-c', CRASH, str(ROOT), folder], cwd=ROOT,
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    guard = threading.Timer(60, process.kill)
    guard.start()
    try:
        for line in process.stdout:  # the migration says what it does on the way
            if kit.UUID.fullmatch(line.strip()):
                return line.strip()
        return None
    finally:
        process.kill()
        process.wait(10)
        guard.cancel()
        process.stdout.close()


class RestartTests(unittest.TestCase):
    def test_a_run_working_when_its_process_dies_is_closed_as_failed_by_the_restart(self):
        temp = tempfile.TemporaryDirectory(prefix='tureen-decision-')
        self.addCleanup(temp.cleanup)
        task_id = crashed(temp.name)
        self.assertIsNotNone(task_id)
        runtime = Runtime(temp.name).start()
        self.addCleanup(runtime.stop)
        task = runtime.engine.get_task({'id': task_id})
        self.assertEqual(task['status']['state'], rec.FAILED)
        rows = runtime.context.storage.db.runs.read_events(task_id)
        self.assertEqual([row['type'] for row in rows], [ev.RUN_STARTED, ev.TOOL_CALL_START, ev.TOOL_CALL_END,
                                                         ev.TOOL_CALL_RESULT, ev.RUN_ERROR])
        self.assertEqual(rows[-1]['event']['code'], 'interrupted')
        reader, = SessionReader.fold([runtime.context.storage.db.runs.get_run(task_id) | {'events': rows}])
        self.assertEqual(run_from_tree(reader.tree(), 0)['status'], 'interrupted')


class KindTests(unittest.TestCase):
    def test_the_kind_is_the_applications_and_registered_by_the_runtime(self):
        self.assertIn(DecisionKind, APP_KINDS)
        self.assertEqual(DecisionKind.name, 'decision')
        self.assertIn('decision', rec.KINDS)


# The tests that cannot apply over the socket: the mark in each one's source, and why (see `engine_modes`).
EXCLUDED: dict = {}
engine_modes.over_socket(globals(), test_engine.EngineCase, EXCLUDED)


if __name__ == '__main__':
    unittest.main()
