"""Images without widgets: the request a tab or a `generate_image` call fills in, what refuses one, and a run
through the engine from its request to its events, its rows and its artifacts."""
import base64
import json
import os
import sqlite3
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
from src.artifact_ids import artifact_url
from src.engine import events as ev
from src.engine import records as rec
from src.engine.errors import EngineError, TaskNotCancelableError
from src.engine.feed import key_of
from src.engine.reader import SessionReader
from src.engine.run import RunContext
from src.export import export_json, export_markdown
from src.image_run import (REFERENCE_FORMATS, ImageKind, prepare, request_from_generate_image, request_record,
                           run_from_tree, send_params, snapshot)
from src.providers import OllamaProvider, ProviderError, RequestCancelled
from src.providers.registry import PROVIDERS
from src.records import ImageSettings, ModelTarget
from src.run_derived import derive_run
from src.run_store import replay
from src.runtime import APP_KINDS, Runtime
from provider_fixture import LIMITED, limited_host, provider_patch
import store_reads

ROOT = Path(__file__).resolve().parents[1]
ANSWER = json.loads((Path(__file__).parent / 'fixtures' / 'images_openrouter.json').read_text())['answer']
PNG = ANSWER['data'][0]['b64_json']
GIF = base64.b64encode(b'GIF89a' + b'a reference').decode('ascii')
# An image model as a host lists it: every setting, and up to two references.
ENTRY = {'name': 'painter', 'capabilities': ['image', 'vision'], 'image_parameters': {
    'aspect_ratio': {'type': 'enum', 'values': ['1:1', '16:9']},
    'output_format': {'type': 'enum', 'values': ['png', 'webp']},
    'n': {'type': 'range', 'min': 1, 'max': 4}, 'seed': {'type': 'boolean'},
    'input_references': {'type': 'range', 'min': 0, 'max': 2}}}
# One that takes nothing but a prompt.
PLAIN = {'name': 'plain', 'capabilities': ['image'], 'image_parameters': {}}
# The model of walk-through 4, which takes an aspect ratio.
WALKED = {'name': 'qwen3.5:0.8b', 'capabilities': ['image'], 'image_parameters': {
    'aspect_ratio': {'type': 'enum', 'values': ['1:1', '16:9']}}}
MODELS = [ENTRY, PLAIN, WALKED]
# Ollama's capabilities with image generation, as the gateways have it.
IMAGING = replace(OllamaProvider.capabilities, image_generation=True, image_references=True)
# A chat answer with text beside its image, and the cost the host reported: walk-through 4's.
SAID = {'choices': [{'message': {'content': 'Here is the lighthouse.',
                                 'images': [{'image_url': {'url': 'data:image/png;base64,' + PNG}}]}}],
        'usage': {'cost': 0.04}}


class ImageCase(test_engine.EngineCase):
    """A runtime with the application's image kind and the scripted kinds under every other name, its provider's
    `generate_image` and image model list replaced, and image generation offered by its hosts."""
    leave_out = ('image',)

    def setUp(self):
        for name, value in (('generate_image', ANSWER), ('list_image_models', MODELS)):
            patcher = provider_patch(name, return_value=value)
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)
        capabilities = patch.object(OllamaProvider, 'capabilities', IMAGING)
        capabilities.start()
        self.addCleanup(capabilities.stop)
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

    def settings(self, options=None, model='painter', host_id='a41d'):
        return ImageSettings(ModelTarget(host_id, model=model), dict(options or {}))

    def send(self, prompt='A lighthouse at dusk', references=(), context_id=None, options=None, **settings):
        attached = store_reads.attach(self.storage, list(references), context_id).result() if references else []
        return self.engine.send(send_params(self.settings(options, **settings), prompt, attached, context_id))

    def made(self, *args, **kwargs):
        task = self.send(*args, **kwargs)
        return self.reach(task['id'], *rec.TERMINAL)

    def tree(self, task_id):
        reader, = SessionReader.fold([self.db.runs.get_run(task_id) | {'events': self.db.runs.read_events(task_id)}])
        return reader.tree()

    def run_of(self, task_id, position=0):
        return run_from_tree(self.tree(task_id), position)

    def image_bytes(self, run):
        return [base64.b64encode(store_reads.read_artifact(self.storage, image['id'])).decode('ascii') for image in run['images']]

    def stalled(self, answer=None):
        """A `generate_image` that waits until it is cancelled; or, with `answer`, a host that does not hear the
        cancel, and answers once `release` is set. Returns (entered, release)."""
        entered, release = threading.Event(), threading.Event()
        def generate(provider, model, prompt, options, references=None, cancellable=None, **kwargs):
            entered.set()
            if answer is not None:
                release.wait(WAIT)
                return answer
            while not cancellable.is_cancelled():
                time.sleep(0.005)
            raise RequestCancelled()
        self.generate_image.side_effect = generate
        return entered, release


class PrepareTests(ImageCase):
    """What blocks a request before it is sent: the same checks in the tab and in the run."""

    def test_a_request_is_resolved_with_png_output_or_refused_with_the_reason(self):
        request = prepare(self.context, self.host, self.settings({'n': 2}), 'A lighthouse', [PNG], ENTRY)
        target = request.settings.target
        self.assertEqual((target.host_id, target.url, target.model, target.host_name),
                         ('a41d', 'http://127.0.0.1:9', 'painter', 'Local'))
        # A model that offers PNG is asked for it unless another format was chosen.
        self.assertEqual(request.settings.options, {'n': 2, 'output_format': 'png'})
        self.assertEqual((request.prompt, request.references, request.parameters.references), ('A lighthouse', [PNG], 2))
        self.assertEqual(prepare(self.context, self.host, self.settings({'output_format': 'webp'}), 'A', (),
                                 ENTRY).settings.options, {'output_format': 'webp'})
        self.assertEqual(prepare(self.context, self.host, self.settings(), 'A', (), PLAIN).settings.options, {})
        refused = [
            (dict(host=None), 'Select an available model'),
            (dict(settings=self.settings(model=None)), 'Select an available model'),
            (dict(settings=ImageSettings(None)), 'Select an available model'),
            (dict(prompt=' \n'), 'Enter a prompt'),
            (dict(references=[PNG], entry=PLAIN), 'does not take reference images'),
            (dict(references=[PNG] * 3), 'at most 2 reference images'),
            (dict(settings=self.settings({'quality': 'high'})), 'does not take the setting Quality'),
            (dict(settings=self.settings({'n': 5})), 'that value for Number of images'),
            (dict(settings=self.settings({'seed': 'soon'})), 'that value for Seed'),
            (dict(entry=None, settings=self.settings({'n': 2})), 'does not take the setting'),
        ]
        for changes, reason in refused:
            values = dict(dict(host=self.host, settings=self.settings(), prompt='A lighthouse', entry=ENTRY), **changes)
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                prepare(self.context, **values)
        with patch.object(OllamaProvider, 'capabilities', replace(IMAGING, image_references=False)):
            with self.assertRaisesRegex(ValueError, 'does not take reference images'):
                prepare(self.context, self.host, self.settings(), 'A', [PNG], ENTRY)
        with patch.dict(PROVIDERS, LIMITED):
            limited = limited_host(self.storage)
            with self.assertRaisesRegex(ValueError, 'does not offer image generation'):
                prepare(self.context, limited, self.settings(host_id=limited['id']), 'A', (), ENTRY)
            # The host the settings name is the one that is asked.
            with self.assertRaisesRegex(ValueError, 'Select an available model'):
                prepare(self.context, limited, self.settings(), 'A', (), ENTRY)


class RequestTests(ImageCase):
    """The request record: what the tab fills in, what a `generate_image` call makes, and what the engine refuses."""

    def test_the_record_round_trips_as_json_and_is_refused_when_malformed(self):
        options = {'aspect_ratio': '16:9', 'resolution': '2K', 'quality': 'high', 'output_format': 'webp',
                   'background': 'transparent', 'n': 2, 'seed': 7}
        record = request_record(self.settings(options))
        self.assertEqual(record, {'kind': 'image', 'target': {'hostId': 'a41d', 'model': 'painter'},
                                  'options': options})
        self.assertEqual(rec.check_request(json.loads(json.dumps(record))), record)
        params = send_params(self.settings(), 'A prompt', [(str(uuid.uuid4()), 'image/png')])
        sent = rec.read_send(json.loads(json.dumps(params)))
        self.assertEqual((sent.use, sent.request), ('start', request_record(self.settings())))
        self.assertEqual([rec.part_kind(part) for part in sent.message['parts']], ['text', 'url'])
        for broken in ({k: v for k, v in record.items() if k != 'target'}, {**record, 'target': {'hostId': 'a41d'}},
                       {**record, 'options': ['n']}, {**record, 'prompt': 'the prompt goes in the message'}):
            with self.subTest(broken=broken), self.assertRaises(rec.InvalidRequest):
                rec.check_request(broken)
        # What the record's table passes and the kind does not: refused, and nothing is made.
        for options in ({'n': [2]}, {'seed': None}, {'n': True}, {'': 1}):
            with self.subTest(options=options), self.assertRaises(EngineError) as raised:
                self.send(options=options)
            self.assertEqual(raised.exception.code, -32602)
        self.assertEqual(self.db.runs.list_runs()[1], 0)
        self.generate_image.assert_not_called()

    def test_a_generate_image_call_makes_the_request_the_tab_would(self):
        image = str(uuid.uuid4())
        arguments = {'role': 'illustrator', 'prompt': 'An owl at night.', 'references': [{'ref': 'image#2'}],
                     'aspect_ratio': '16:9', 'count': 2, 'options': {'seed': 7}}
        params = request_from_generate_image(arguments, ('a41d', 'painter'), {'image#2': (image, 'image/png')}.get)
        asked = {'seed': 7, 'aspect_ratio': '16:9', 'n': 2}
        self.assertEqual(params, send_params(self.settings(asked), 'An owl at night.', [(image, 'image/png')])
                         | {'message': params['message']})
        self.assertEqual(rec.read_send(params).request, request_record(self.settings(asked)))
        self.assertEqual(params['message']['parts'][1], rec.url_part('tureen:artifact/' + image, 'image/png'))
        # A model named in the call stands for the resolved target.
        named = request_from_generate_image({'prompt': 'x', 'model': {'host': 'b52e', 'name': 'other'}})
        self.assertEqual(rec.read_send(named).request['target'], {'hostId': 'b52e', 'model': 'other'})
        for broken in ({'prompt': ''}, {}, {'prompt': 'x', 'count': 5}, {'prompt': 'x', 'count': 0},
                       {'prompt': 'x', 'extra': 1}, {'prompt': 'x', 'references': [{'ref': 'image#1', 'more': 1}]},
                       {'prompt': 'x', 'references': [{'ref': 'image#1'}]}, {'prompt': 'x', 'aspect_ratio': 1},
                       {'prompt': 'x', 'count': 2, 'options': {'n': 3}}, {'prompt': 'x', 'options': {'seed': [7]}}):
            with self.subTest(broken=broken), self.assertRaises(rec.InvalidRequest):
                request_from_generate_image(broken, ('a41d', 'painter'))
        with self.assertRaises(rec.InvalidRequest):
            request_from_generate_image({'prompt': 'x'})
        # And the engine runs what the call made; a setting the model does not take is refused in the tab's words.
        task = self.engine.send(request_from_generate_image({'prompt': 'Owls hoot.', 'count': 2}, ('a41d', 'painter')))
        self.assertEqual(self.reach(task['id'], *rec.TERMINAL)['status']['state'], rec.COMPLETED)
        self.assertEqual(self.generate_image.call_args.args[1:],
                         ('painter', 'Owls hoot.', {'n': 2, 'output_format': 'png'}))
        task = self.engine.send(request_from_generate_image({'prompt': 'Owls.', 'options': {'quality': 'high'}},
                                                            ('a41d', 'painter')))
        task = self.reach(task['id'], *rec.TERMINAL)
        self.assertEqual(task['status']['message']['parts'][0]['text'], 'This model does not take the setting Quality.')

    def test_request_level_settings_are_applied(self):
        record = request_record(self.settings())
        # A request may narrow the models allowed: one it leaves out is refused, and never sent.
        narrowed = {**record, 'allowedModels': [{'hostId': 'a41d', 'model': 'plain'}]}
        message = send_params(self.settings(), 'A lighthouse')['message']
        task = self.engine.send(rec.send_params(message, narrowed))
        task = self.reach(task['id'], rec.REJECTED)
        self.assertEqual(task['status']['message']['parts'][0]['text'], 'This model is not allowed.')
        self.assertEqual(self.types(task['id']), [])
        self.assertEqual((self.run_of(task['id'])['status'], self.run_of(task['id'])['error']),
                         ('failed', 'This model is not allowed.'))
        self.generate_image.assert_not_called()
        # Its own values are the run's, as the layer they came from says, and are echoed with the request.
        overridden = {**record, 'overrides': {'limits.max_tool_calls': 3}}
        task = self.engine.send(rec.send_params(send_params(self.settings(), 'A lighthouse')['message'], overridden))
        self.reach(task['id'], rec.COMPLETED)
        started = self.stored(task['id'])[0][1]
        _task, echoed = ev.read_forwarded(started['input'])
        self.assertEqual(echoed['settings']['limits.max_tool_calls'], {'value': 3, 'layer': 'request'})


class ImageRunTests(ImageCase):
    """An image through the engine with no widgets: its events, its rows and its artifacts."""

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
        made = self.db.runs.get_run(task_id)
        derived = derive_run(walk.task_id, walk.request, joined, 0, [])
        self.assertEqual(normal([(m['role'], m['name'], m['content'], m['tool_calls'], m['tool_call_id'])
                                 for m in self.db.runs.context_messages(made['session_id'])]),
                         normal([(m.role, m.name, m.content, m.tool_calls, m.tool_call_id) for m in derived.messages]))

    def test_an_image_is_walk_through_four(self):
        walk = kit.fresh(walks.image_generation(artifact_url))
        self.generate_image.return_value = SAID
        task = self.engine.send(walk.sent[0])
        reader = Reader(self.engine, task['id'])
        self.reach(task['id'], *rec.TERMINAL)
        reader.wait()
        self.check_walk(walk, task['id'], reader)
        self.assertEqual(self.generate_image.call_args.args[1:], ('qwen3.5:0.8b', 'A lighthouse at dusk.',
                                                                  {'aspect_ratio': '1:1'}))
        self.assertIsNone(self.generate_image.call_args.kwargs['references'])
        # The image is the bytes the host sent, under the handle the task names it by.
        artifact, = self.task(task['id'])['artifacts']
        stored = self.db.artifacts.find(task['contextId'], 'image#1')
        self.assertEqual((artifact['name'], artifact['parts'][0]['url']), ('image#1', 'tureen:artifact/' + stored['id']))
        self.assertEqual(base64.b64encode(store_reads.read_artifact(self.storage, stored['id'])).decode('ascii'), PNG)
        self.assertEqual((stored['run_id'], stored['media_type']), (task['id'], 'image/png'))

    def test_a_run_read_back_is_what_was_asked_and_made(self):
        task = self.made('A lighthouse\nat dusk', options={'aspect_ratio': '16:9'})
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.generate_image.call_args.args[1:],
                         ('painter', 'A lighthouse\nat dusk', {'aspect_ratio': '16:9', 'output_format': 'png'}))
        run = self.run_of(task['id'])
        self.assertEqual({key: run[key] for key in ('status', 'prompt', 'options', 'chosen', 'error', 'text', 'target',
                                                     'references')},
                         dict(status='done', prompt='A lighthouse\nat dusk', error=None, text='', references=[],
                              # What was sent, the PNG default included; and what was chosen.
                              options={'aspect_ratio': '16:9', 'output_format': 'png'}, chosen={'aspect_ratio': '16:9'},
                              target=dict(host_id='a41d', model='painter')))
        self.assertEqual([image['media_type'] for image in run['images']], ['image/png'])
        self.assertEqual(self.image_bytes(run), [PNG])
        self.assertEqual(run['result'], dict(media_types=['image/png'], cost=0.0,
                                             extra={key: value for key, value in ANSWER.items() if key != 'data'}))
        finished = self.stored(task['id'])[-1][1]
        # The tokens and the cost the host reported.
        self.assertEqual(finished['usage'], [ev.token_usage('ollama', 'painter', 9, 4175)])
        self.assertEqual(finished['metadata'], ev.figures(cost=ev.cost(0.0)))
        self.assertEqual(store_reads.get_chat(self.storage, task['contextId'])['title'], 'A lighthouse')
        self.assertEqual(self.db.runs.get_session(task['contextId'])['kind'], 'image')

    def test_the_bytes_are_stored_before_the_event_that_names_them(self):
        order = []
        emit, write = RunContext.emit, RunContext.write_artifact
        def emitting(context, event, artifacts=()):
            if event['type'] == ev.TOOL_CALL_RESULT:
                for file in artifacts:
                    path = self.db.artifacts._path(file.id)
                    order.append(('event', os.path.exists(path), self.db.artifacts.get(file.id)))
            return emit(context, event, artifacts)
        def writing(context, data, media_type, kind=None):
            file = write(context, data, media_type, kind)
            order.append(('bytes', file.kind))
            return file
        with patch.object(RunContext, 'emit', emitting), patch.object(RunContext, 'write_artifact', writing):
            self.made()
        # Written and synced, with no row, when the event that stores the row is written.
        self.assertEqual(order, [('bytes', 'image'), ('event', True, None)])

    def test_a_crash_between_the_bytes_and_the_event_leaves_a_stray_and_no_event(self):
        temp = tempfile.TemporaryDirectory(prefix='tureen-image-')
        self.addCleanup(temp.cleanup)
        task_id = crashed(temp.name, BETWEEN)
        self.assertIsNotNone(task_id)
        folder = Path(temp.name) / 'artifacts'
        strays = [path for path in folder.glob('*/*') if path.is_file()]
        self.assertEqual(len(strays), 1)
        with sqlite3.connect(Path(temp.name) / 'tureen.db') as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM artifacts').fetchone()[0], 0)
        runtime = Runtime(temp.name).start()
        self.addCleanup(runtime.stop)
        rows = runtime.context.storage.db.runs.read_events(task_id)
        self.assertEqual([row['type'] for row in rows], [ev.RUN_STARTED, ev.TOOL_CALL_START, ev.TOOL_CALL_END,
                                                         ev.TOOL_CALL_RESULT, ev.RUN_ERROR])
        # The restart answered the call; nothing names the image, and its file is swept.
        self.assertEqual(rows[-1]['event']['code'], 'interrupted')
        self.assertNotIn('tureen:artifact/', json.dumps([row['event'] for row in rows]))
        self.assertFalse(any(path.exists() for path in strays))

    def test_several_images_are_each_an_artifact_of_the_task(self):
        self.generate_image.return_value = {'data': [{'b64_json': PNG}, {'b64_json': GIF, 'media_type': 'image/gif'}],
                                            'usage': {'input_tokens': 3, 'output_tokens': 8}, 'id': 'gen-1'}
        task = self.made(options={'n': 2})
        self.assertEqual([artifact['name'] for artifact in task['artifacts']], ['image#1', 'image#2'])
        run = self.run_of(task['id'])
        self.assertEqual([image['media_type'] for image in run['images']], ['image/png', 'image/gif'])
        self.assertEqual(self.image_bytes(run), [PNG, GIF])
        self.assertEqual([part['parts'][0]['url'] for part in task['artifacts']],
                         ['tureen:artifact/' + image['id'] for image in run['images']])
        self.assertEqual(run['result']['extra'], {'id': 'gen-1', 'usage': {'input_tokens': 3, 'output_tokens': 8}})
        self.assertEqual(self.stored(task['id'])[-1][1]['usage'], [ev.token_usage('ollama', 'painter', 3, 8)])
        self.assertNotIn('metadata', self.stored(task['id'])[-1][1])  # the host reported no cost
        # The next run's are numbered on in the session.
        again = self.made('Again', context_id=task['contextId'])
        self.assertEqual([artifact['name'] for artifact in again['artifacts']], ['image#3', 'image#4'])

    def test_references_go_in_as_artifacts_and_are_read_back(self):
        # A draft's image is an artifact no run has taken; sending names it, and the run takes it.
        store_reads.save_draft(self.storage, dict(id='draft', mode='image', text='written', settings={}, revision=3,
                                     images=[PNG])).result()
        held, = store_reads.draft_with_files(self.db.runs, 'draft')['files']
        attached = store_reads.attach(self.storage, [PNG, GIF], draft_id='draft').result()
        self.assertEqual(attached[0], (held['id'], 'image/png'))
        task = self.engine.send(send_params(self.settings(), 'See these.', attached, draft=('draft', 3)))
        task = self.reach(task['id'], rec.COMPLETED)
        # Sent as PNG or JPEG: the GIF is made PNG on the way, and kept as it was attached.
        sent = self.generate_image.call_args.kwargs['references']
        self.assertEqual((len(sent), sent[0]), (2, PNG))
        for artifact_id, _type in attached:
            self.assertEqual(self.db.artifacts.get(artifact_id)['run_id'], task['id'])
        run = self.run_of(task['id'])
        self.assertEqual(run['references'], [artifact_id for artifact_id, _type in attached])
        self.assertEqual(base64.b64encode(store_reads.read_artifact(self.storage, attached[1][0])).decode('ascii'), GIF)
        self.assertIsNone(store_reads.draft_with_files(self.db.runs, 'draft'))
        # A made image used as a reference names that image's own artifact, which stays its run's.
        made, = run['images']
        reused = store_reads.attach(self.storage, self.image_bytes(run), task['contextId']).result()
        self.assertEqual(reused, [(made['id'], 'image/png')])
        again = self.engine.send(send_params(self.settings(), 'Again.', reused, task['contextId']))
        self.reach(again['id'], rec.COMPLETED)
        self.assertEqual(self.generate_image.call_args.kwargs['references'], [PNG])
        self.assertEqual(self.db.artifacts.get(made['id'])['run_id'], task['id'])
        self.assertEqual(self.run_of(again['id'], 1)['references'], [made['id']])

    def test_references_are_converted_and_one_that_cannot_be_is_sent_as_it_is(self):
        made = []
        def converted(images, formats):
            made.append((list(images), formats, threading.current_thread() is threading.main_thread()))
            return ['cG5n' for image in images]
        with patch('src.image_run.in_formats', converted):
            task = self.made(references=[GIF])
            self.assertEqual(made, [([GIF], REFERENCE_FORMATS, False)])
            self.assertEqual(self.generate_image.call_args.kwargs['references'], ['cG5n'])
            # The run keeps the reference as it was attached.
            reference, = self.run_of(task['id'])['references']
            self.assertEqual(base64.b64encode(store_reads.read_artifact(self.storage, reference)).decode('ascii'), GIF)
            # One without references has nothing to convert.
            self.made()
            self.assertEqual(len(made), 1)
        with patch('src.image_run.in_formats', side_effect=ValueError):
            self.made(references=[GIF])
        self.assertEqual(self.generate_image.call_args.kwargs['references'], [GIF])
        self.assertEqual(REFERENCE_FORMATS, ('png', 'jpeg'))

    def test_a_failure_ends_the_run_with_its_reason(self):
        failures = [
            (dict(side_effect=ProviderError('No such model.')), {}, 'No such model.', None),
            # What the model wrote instead is kept, as the call's result.
            (dict(return_value={'choices': [{'message': {'content': 'I cannot draw that.'}}]}), {},
             'The model answered without an image.', 'I cannot draw that.'),
            (dict(return_value=['not an answer']), {}, 'The server did not return an image.', None),
            (dict(return_value={'data': [{'b64_json': 'not base64!', 'media_type': 'image/png'}]}), {},
             'The server returned an image that cannot be read.', None),
            (dict(), dict(options={'quality': 'high'}), 'This model does not take the setting Quality.', None),
            (dict(), dict(model='plain', references=[PNG]), 'This model does not take reference images.', None),
        ]
        for mock, settings, reason, said in failures:
            with self.subTest(reason=reason):
                self.generate_image.reset_mock(side_effect=True, return_value=True)
                self.generate_image.return_value = ANSWER
                for key, value in mock.items():
                    setattr(self.generate_image, key, value)
                task = self.made(**settings)
                self.assertEqual(task['status']['state'], rec.FAILED)
                self.assertEqual(task['status']['message']['parts'][0]['text'], reason)
                self.assertEqual(task.get('artifacts', []), [])
                events = self.assertWellFormed(task['id'])
                self.assertEqual((events[-1]['type'], events[-1]['message']), (ev.RUN_ERROR, reason))
                run = self.run_of(task['id'])
                self.assertEqual((run['status'], run['error'], run['images']), ('failed', reason, []))
                self.assertEqual(run['text'], said or '')
                # Nothing is stored of an image that could not be read.
                self.assertEqual(self.db.artifacts.find(task['contextId'], 'image#1'), None)
        # A model being unloaded refuses the run when it is sent.
        self.generate_image.reset_mock(side_effect=True)
        models = self.context.services.models
        self.assertTrue(models.reserve(self.host, 'painter'))
        task = self.made()
        models.release(self.host, 'painter')
        self.assertEqual(task['status']['message']['parts'][0]['text'], 'Wait for the model operation to finish.')
        self.generate_image.assert_not_called()
        self.assertEqual(self.stored(task['id'])[-2][1]['content'], 'Wait for the model operation to finish.')

    def test_a_run_cancelled_mid_request_is_cancelled_and_its_model_free(self):
        entered, _release = self.stalled()
        task = self.send()
        until(entered.is_set)
        self.assertTrue(self.context.services.models.busy(self.host, 'painter'))
        self.engine.cancel_task({'id': task['id']})
        task = self.reach(task['id'], rec.CANCELED)
        until(lambda: not self.context.services.models.busy(self.host, 'painter'))
        events = self.assertWellFormed(task['id'])
        self.assertEqual([event['type'] for event in events], [ev.RUN_STARTED, ev.TOOL_CALL_START, ev.TOOL_CALL_END,
                                                               ev.TOOL_CALL_RESULT, ev.RUN_FINISHED])
        self.assertEqual((events[-2]['content'], events[-1]['outcome']), ('Stopped', ev.cancelled()))
        self.assertEqual(task.get('artifacts', []), [])
        run = self.run_of(task['id'])
        self.assertEqual((run['status'], run['images'], run['error']), ('cancelled', [], None))

    def test_a_stop_after_the_host_answered_keeps_the_images_and_one_before_drops_the_answer(self):
        # Stopped between the answer and storing it: the stop waits, every image and the cost are kept, the run
        # is done, and the cancel finds it finished.
        self.generate_image.return_value = dict(ANSWER, data=ANSWER['data'] * 2, usage={'cost': 0.08})
        storing, go = threading.Event(), threading.Event()
        write = RunContext.write_artifact
        def writing(context, data, media_type, kind=None):
            storing.set()
            go.wait(WAIT)
            return write(context, data, media_type, kind)
        with patch.object(RunContext, 'write_artifact', writing):
            task = self.send()
            until(storing.is_set)
            refused: list = []
            cancelling = threading.Thread(target=lambda: refused.append(self.cancel(task['id'])))
            cancelling.start()
            until(lambda: self.engine._runs[task['id']].stop.is_set())
            self.assertEqual(self.state(task['id']), rec.WORKING)
            go.set()
            cancelling.join(WAIT)
        self.assertEqual(refused, [TaskNotCancelableError])
        task = self.reach(task['id'], rec.COMPLETED)
        run = self.run_of(task['id'])
        self.assertEqual((run['status'], self.image_bytes(run), run['result']['cost']), ('done', [PNG, PNG], 0.08))
        self.assertEqual([artifact['name'] for artifact in task['artifacts']], ['image#1', 'image#2'])
        self.assertEqual(self.types(task['id'])[-2:], [ev.TOOL_CALL_RESULT, ev.RUN_FINISHED])
        self.assertIn('Cost: $0.080000', export_markdown(store_reads.export_snapshot(self.storage, task['contextId'])))
        # Stopped while the host is answering: what it answers later is not stored.
        entered, release = self.stalled(answer=ANSWER)
        late = self.send(context_id=task['contextId'])
        until(entered.is_set)
        self.engine.cancel_task({'id': late['id']})
        self.reach(late['id'], rec.CANCELED)
        release.set()
        until(lambda: self.engine.idle and not self.context.services.models.busy(self.host, 'painter'))
        run = self.run_of(late['id'], 1)
        self.assertEqual((run['status'], run['images'], run['result']), ('cancelled', [], None))
        self.assertIsNone(self.db.artifacts.find(task['contextId'], 'image#3'))
        self.assertEqual(self.types(late['id'])[-2:], [ev.TOOL_CALL_RESULT, ev.RUN_FINISHED])

    def cancel(self, task_id):
        try:
            self.engine.cancel_task({'id': task_id})
        except TaskNotCancelableError as exc:
            return type(exc)
        return None

    def test_an_answer_without_an_image_keeps_what_it_cost(self):
        self.generate_image.return_value = {'choices': [{'message': {'content': 'I cannot draw that.'}}],
                                            'usage': {'cost': 0.01, 'prompt_tokens': 12, 'completion_tokens': 5}}
        task = self.made()
        self.assertEqual(task['status']['state'], rec.FAILED)
        events = self.assertWellFormed(task['id'])
        self.assertEqual(events[-1]['usage'], [ev.token_usage('ollama', 'painter', 12, 5)])
        self.assertEqual(events[-1]['metadata'], ev.figures(cost=ev.cost(0.01)))
        run = self.run_of(task['id'])
        self.assertEqual((run['status'], run['text'], run['result']['cost']), ('failed', 'I cannot draw that.', 0.01))
        text = export_markdown(store_reads.export_snapshot(self.storage, task['contextId']))
        self.assertIn('I cannot draw that.', text)
        self.assertIn('Cost: $0.010000', text)
        self.assertEqual(json.loads(export_json(store_reads.export_snapshot(self.storage, task['contextId'])))[
            'conversation']['runs'][0]['result']['cost'], 0.01)

    def test_a_model_list_that_fails_or_lacks_the_model_fails_the_run_saying_so(self):
        self.list_image_models.side_effect = ProviderError('The server did not return a model list.')
        task = self.made()
        self.assertEqual((task['status']['state'], task['status']['message']['parts'][0]['text']),
                         (rec.FAILED, 'The server did not return a model list.'))
        self.list_image_models.side_effect = None
        task = self.made(model='retired')
        self.assertEqual((task['status']['state'], task['status']['message']['parts'][0]['text']),
                         (rec.FAILED, 'Selected model is no longer available.'))
        self.generate_image.assert_not_called()

    def test_an_image_is_stored_as_the_type_its_bytes_show(self):
        jpeg = base64.b64encode(b'\xff\xd8\xff\xe0' + b'a jpeg').decode('ascii')
        unknown = base64.b64encode(b'not an image anyone knows').decode('ascii')
        self.generate_image.return_value = {'data': [{'b64_json': PNG, 'media_type': 'image/jpeg'},
                                                     {'b64_json': jpeg, 'media_type': 'image/png'},
                                                     {'b64_json': unknown, 'media_type': 'image/webp'}]}
        task = self.made()
        run = self.run_of(task['id'])
        self.assertEqual([image['media_type'] for image in run['images']], ['image/png', 'image/jpeg', 'image/webp'])
        self.assertEqual([self.db.artifacts.get(image['id'])['media_type'] for image in run['images']],
                         ['image/png', 'image/jpeg', 'image/webp'])

    def test_the_model_is_busy_from_start_until_each_kind_of_end(self):
        models, seen = self.context.services.models, []
        def checked(*args, **kwargs):
            seen.append(models.busy(self.host, 'painter'))  # before anything is asked of the host
            return prepare(*args, **kwargs)
        stack = patch('src.image_run.prepare', checked)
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
                self.generate_image.reset_mock(side_effect=True)
                self.generate_image.side_effect = mock.get('side_effect')
                options = {'quality': 'high'} if ending.startswith('refused') else {}
                task = self.send(options=options)
                if ending == 'cancelled':
                    until(entered.is_set)
                    self.assertTrue(models.busy(self.host, 'painter'))
                    self.engine.cancel_task({'id': task['id']})
                self.reach(task['id'], *rec.TERMINAL)
                until(lambda: not models.busy(self.host, 'painter'))
                self.assertEqual(seen, [True])
                self.assertEqual(models.active, {})

    def test_a_stop_while_references_are_converted_ends_the_run_cancelled_and_nothing_reaches_the_host(self):
        converting, release = threading.Event(), threading.Event()
        def slow(images, formats):
            converting.set()
            release.wait(WAIT)
            return list(images)
        with patch('src.image_run.in_formats', slow):
            task = self.send(references=[GIF])
            until(converting.is_set)
            self.assertTrue(self.context.services.models.busy(self.host, 'painter'))
            self.engine.cancel_task({'id': task['id']})
            release.set()
            task = self.reach(task['id'], rec.CANCELED)
            until(lambda: self.engine.idle)
        self.generate_image.assert_not_called()
        self.assertEqual(self.types(task['id']), [ev.RUN_STARTED, ev.TOOL_CALL_START, ev.TOOL_CALL_END,
                                                  ev.TOOL_CALL_RESULT, ev.RUN_FINISHED])
        self.assertEqual(self.run_of(task['id'])['status'], 'cancelled')

    def test_a_missing_image_file_leaves_the_draft_openable_and_the_export_written(self):
        store_reads.save_draft(self.storage, dict(id='lost', mode='image', text='kept', settings={}, revision=1,
                                     images=[PNG])).result()
        held, = store_reads.draft_with_files(self.db.runs, 'lost')['files']
        self.db.artifacts.remove_files([held['id']])
        self.assertEqual((store_reads.draft_with_files(self.db.runs, 'lost')['files'], store_reads.get_draft(self.storage, 'lost')['text']), ([], 'kept'))
        task = self.made(references=[GIF])
        run = self.run_of(task['id'])
        self.db.artifacts.remove_files([run['references'][0], run['images'][0]['id']])
        made = store_reads.export_snapshot(self.storage, task['contextId'])
        self.assertEqual((made['runs'][0]['images'], made['runs'][0]['references'], made['runs'][0]['status']),
                         ([], [], 'done'))
        self.assertIn('Status: done', export_markdown(made))

    def test_two_images_in_one_session_are_in_order(self):
        first = self.made()
        second = self.made('A second, calmer.', context_id=first['contextId'], model='plain')
        self.assertEqual(second['contextId'], first['contextId'])
        runs, before = self.db.runs.read_session(first['contextId'])
        self.assertEqual(([run['id'] for run in runs], [run['ordinal'] for run in runs], before),
                         ([first['id'], second['id']], [1, 2], None))
        session = SessionReader(first['contextId'])
        session.add_page(runs, before)
        made = [run_from_tree(child, index) for index, child in enumerate(session.tree()['children'])]
        self.assertEqual([(run['position'], run['prompt'], run['target']['model'], run['options']) for run in made],
                         [(0, 'A lighthouse at dusk', 'painter', {'output_format': 'png'}),
                          (1, 'A second, calmer.', 'plain', {})])
        # A page at a time, newest first.
        page, before = self.db.runs.read_session(first['contextId'], 1)
        self.assertEqual(([run['id'] for run in page], before), ([second['id']], 2))
        self.assertEqual(store_reads.get_chat(self.storage, first['contextId'])['title'], 'A lighthouse at dusk')

    def test_the_derived_rows_are_what_search_and_export_need(self):
        self.generate_image.return_value = dict(SAID, usage={'cost': 0.0425})
        attached = store_reads.attach(self.storage, [GIF]).result()
        task = self.engine.send(send_params(self.settings({'n': 1}), 'A zeppelin over the bay\nin watercolour',
                                            attached))
        task = self.reach(task['id'], rec.COMPLETED)
        session = task['contextId']
        user, call, result = self.db.runs.context_messages(session)
        image = self.run_of(task['id'])['images'][0]['id']
        self.assertEqual((user['role'], user['content'], [a['id'] for a in user['artifacts']]),
                         ('user', 'A zeppelin over the bay\nin watercolour', [attached[0][0]]))
        self.assertEqual((call['role'], [c['function']['name'] for c in call['tool_calls']]),
                         ('assistant', ['generate_image']))
        self.assertEqual((result['role'], result['content'], [a['id'] for a in result['artifacts']]),
                         ('tool', 'Here is the lighthouse.', [image]))
        # The prompt is found, and names the run's message; the title too.
        found = store_reads.sidebar_snapshot(self.storage, 'watercol', kinds=('image',), modes=('image',))['groups']['image']
        self.assertEqual([(row['id'], row['match_uid']) for row in found], [(session, user['uid'])])
        self.assertEqual(self.run_of(task['id'])['messages'], [user['uid']])
        titled = store_reads.sidebar_snapshot(self.storage, 'zeppel', kinds=('image',), modes=('image',))
        self.assertEqual([row['id'] for row in titled['groups']['image']], [session])
        # What the model wrote beside its image is found too, and names the call's result.
        found = store_reads.sidebar_snapshot(self.storage, 'lighthouse', kinds=('image',), modes=('image',))['groups']['image']
        self.assertEqual([(row['id'], row['match_uid']) for row in found], [(session, result['uid'])])
        # Export reads the log: today's markdown, with the reference and the image.
        made = store_reads.export_snapshot(self.storage, session)
        self.assertEqual(made, snapshot(self.db.runs.get_session(session), self.db.runs.read_session(session)[0],
                                        self.storage.db.artifacts.read, lambda host_id: 'Local'))
        text = export_markdown(made)
        self.assertTrue(text.startswith('# A zeppelin over the bay\n\n## Run 1 · painter · Local\n\nStatus: done\n'))
        self.assertIn(f'![Reference 1](data:image/gif;base64,{GIF})', text)
        self.assertIn('### Settings\n\n- Number of images: 1\n- Output format: png\n', text)
        self.assertIn(f'### Result\n\nHere is the lighthouse.\n\n![Image 1](data:image/png;base64,{PNG})\n', text)
        self.assertIn('Cost: $0.042500', text)
        exported = json.loads(export_json(made))['conversation']
        self.assertEqual((exported['kind'], exported['runs'][0]['images']), ('image', [dict(data=PNG, media_type='image/png')]))
        self.assertEqual(ImageSettings.from_stored(exported['options']),
                         ImageSettings(ModelTarget('a41d', None, 'painter', 'Local'), {'n': 1}))
        # Renamed, pinned and deleted through the seam: its rows, artifacts and search entries go with it.
        store_reads.update_title(self.storage, session, 'Renamed owl').result()
        self.assertEqual(store_reads.get_chat(self.storage, session)['title'], 'Renamed owl')
        store_reads.update_chat_pinned(self.storage, session, True).result()
        self.assertEqual(store_reads.sidebar_snapshot(self.storage, kinds=('image',))['groups']['pinned'][0]['id'], session)
        self.engine.delete_session({'contextId': session})
        self.assertIsNone(store_reads.get_chat(self.storage, session))
        self.assertEqual(self.db.runs.context_messages(session), [])
        self.assertIsNone(self.db.artifacts.get(image))
        self.assertEqual(store_reads.sidebar_snapshot(self.storage, 'zeppel')['groups']['image'], [])


# An image left working when its process dies. `WAIT` leaves the host never answering; `BETWEEN` answers, and
# the process dies once the image's bytes are written, before the event that names them.
CRASH = """
import os, sys, threading, time
from dataclasses import replace
from unittest.mock import patch
sys.path[:0] = [sys.argv[1], sys.argv[1] + '/tests']
from provider_fixture import provider_patch
from src.engine import events as ev
from src.engine.run import RunContext
from src.image_run import send_params
from src.providers import OllamaProvider
from src.records import ImageSettings, ModelTarget
from src.runtime import Runtime

PNG = %r
def generate(*args, **kwargs):
    if sys.argv[3] == 'between':
        return {'data': [{'b64_json': PNG}]}
    threading.Event().wait(60)
emit = RunContext.emit
def dying(context, event, artifacts=()):
    if event['type'] == ev.TOOL_CALL_RESULT:
        os._exit(3)
    return emit(context, event, artifacts)
patch.object(RunContext, 'emit', dying).start()
patch.object(OllamaProvider, 'capabilities', replace(OllamaProvider.capabilities, image_generation=True)).start()
provider_patch('list_image_models', return_value=[{'name': 'painter', 'capabilities': ['image'],
                                                   'image_parameters': {}}]).start()
provider_patch('generate_image', side_effect=generate).start()
import runner_home
runner_home.skills_of_a_child()
runtime = Runtime(sys.argv[2]).start()
host = runtime.context.storage.get_all_hosts()[0]
settings = ImageSettings(ModelTarget(host['id'], model='painter'), {})
task = runtime.engine.send(send_params(settings, 'Left working'))
print(task['id'], flush=True)
store = runtime.context.storage.db.runs
for _ in range(1000):
    if any(row['type'] == 'TOOL_CALL_END' for row in store.read_events(task['id'])):
        break
    time.sleep(0.01)
print('waiting', flush=True)
threading.Event().wait(60)
""" % PNG
WAITING, BETWEEN = 'waiting', 'between'


def crashed(folder, how=WAITING):
    """The task id of an image left working in `folder` by a process that died during its request, or, `BETWEEN`,
    once the image's bytes were written."""
    process = subprocess.Popen([sys.executable, '-c', CRASH, str(ROOT), folder, how], cwd=ROOT,
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    guard = threading.Timer(60, process.kill)
    guard.start()
    found = None
    try:
        for line in process.stdout:  # the migration says what it does on the way
            if kit.UUID.fullmatch(line.strip()):
                found = line.strip()
            elif found and line.strip() == WAITING:
                break
        if how == BETWEEN:
            process.wait(30)  # it dies by itself, at the event, and has said nothing more
        return found
    finally:
        process.kill()
        process.wait(10)
        guard.cancel()
        process.stdout.close()


class RestartTests(unittest.TestCase):
    def test_a_run_working_when_its_process_dies_is_closed_as_failed_by_the_restart(self):
        temp = tempfile.TemporaryDirectory(prefix='tureen-image-')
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
        self.assertIn(ImageKind, APP_KINDS)
        self.assertEqual(ImageKind.name, 'image')
        self.assertIn('image', rec.KINDS)


# The tests that cannot apply over the socket: the mark in each one's source, and why (see `engine_modes`).
EXCLUDED: dict = {}
engine_modes.over_socket(globals(), test_engine.EngineCase, EXCLUDED)


if __name__ == '__main__':
    unittest.main()
