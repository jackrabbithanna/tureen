"""Comparison runs without widgets: claimed, checked, saved, sent to each target, and saved again."""
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from gi.repository import GLib

from src.app_context import AppContext
from src.comparison import ComparisonController
from src.providers import ProviderError, RequestCancelled
from src.records import RequestSettings
from provider_fixture import provider_patch


def pump_until(predicate, timeout=4):
    deadline = time.monotonic() + timeout
    context = GLib.MainContext.default()
    while time.monotonic() < deadline:
        while context.pending():
            context.iteration(False)
        if predicate():
            return
        time.sleep(0.005)
    raise AssertionError('Timed out waiting for background work')


def until_cancelled(kwargs):
    while not kwargs['cancellable'].is_cancelled():
        threading.Event().wait(.005)
    raise RequestCancelled()


class ComparisonRunTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.context = AppContext(self.temp.name)
        self.storage = self.context.storage
        self.host = self.storage.get_all_hosts()[0]
        self.models = self.context.services.models
        catalog = patch.object(self.context.services.catalog, 'models',
                               return_value=[(name, None) for name in ('one', 'two')])
        catalog.start()
        self.addCleanup(catalog.stop)
        self.addCleanup(self.close)
        self.events = []
        self.runs = []
        self.controller = ComparisonController(
            self.context,
            changed=lambda: self.events.append(('changed', self.controller.request is not None)),
            started=self.started,
            chunk=lambda id, content, thinking, logprobs: self.events.append(('chunk', id, content)),
            target_finished=lambda id, state: self.events.append(('target_finished', id, state.metadata['status'])),
            finished=lambda run: self.events.append(('finished', run['id'])),
            failed=lambda error: self.events.append(('failed', str(error))))

    def started(self, run):
        self.runs.append(run)
        self.events.append(('started', run['id']))

    def close(self):
        self.controller.stop()
        self.settle()
        # However a test ended its run, none still holds a model.
        self.assertEqual(self.models.active, {})
        self.context.shutdown()
        self.temp.cleanup()

    def settle(self):
        pump_until(lambda: self.controller.request is None and self.context.idle and self.storage.writer.idle)

    def start(self, targets=('one', 'two')):
        return self.controller.start('question', [], RequestSettings(),
                                     [dict(host_id=self.host['id'], model=name) for name in targets])

    def busy(self):
        return [self.models.busy(self.host, name) for name in ('one', 'two')]

    def ids(self):
        return [target['id'] for target in self.runs[0]['targets']]

    def statuses(self, run):
        return [target['status'] for target in self.storage.export_snapshot(run.id)['targets']]

    def test_a_whole_run_is_saved_and_holds_each_model_until_its_target_ends(self):
        go = threading.Event()
        def chat(**kwargs):
            if kwargs['model'] == 'two':
                go.wait(4)
            yield dict(message={'content': 'answer ' + kwargs['model']}, done=True)
        with provider_patch('chat', side_effect=chat) as api:
            run = self.start()
            self.assertIs(self.controller.request, run)
            # Claimed when it starts, before the targets are checked on a worker.
            self.assertEqual(self.busy(), [True, True])
            # One run at a time.
            self.assertIsNone(self.start())
            pump_until(lambda: any(event[0] == 'target_finished' for event in self.events))
            one, two = self.ids()
            # The finished target's model is free while the other still runs.
            self.assertEqual(self.busy(), [False, True])
            self.assertIs(self.controller.request, run)
            go.set()
            self.settle()
        self.assertEqual(api.call_count, 2)
        self.assertEqual(self.events, [
            ('changed', True), ('started', run.id),
            ('chunk', one, 'answer one'), ('target_finished', one, 'complete'),
            ('chunk', two, 'answer two'), ('target_finished', two, 'complete'),
            ('finished', run.id), ('changed', False)])
        self.assertIsNone(self.controller.request)
        self.assertEqual(self.busy(), [False, False])
        saved = self.storage.export_snapshot(run.id)
        self.assertEqual((saved['kind'], saved['title']), ('comparison', 'question'))
        self.assertEqual([target['status'] for target in saved['targets']], ['complete', 'complete'])
        self.assertEqual([target['request']['model'] for target in saved['targets']], ['one', 'two'])
        self.assertEqual([(m['role'], m['content']) for m in saved['messages']],
                         [('user', 'question'), ('assistant', 'answer one'), ('assistant', 'answer two')])
        self.assertEqual([m.get('uid') for m in saved['messages'][1:]], [one, two])

    def test_stop_all_while_it_is_checked_saves_and_sends_nothing(self):
        entered, release = threading.Event(), threading.Event()
        def models(connection, cancellable=None):
            entered.set()
            release.wait(4)
            return [(name, None) for name in ('one', 'two')]
        with patch.object(self.context.services.catalog, 'models', side_effect=models), \
                provider_patch('chat') as api:
            run = self.start()
            self.assertTrue(entered.wait(4))
            self.controller.stop()
            release.set()
            self.settle()
            self.assertFalse(api.called)
        self.assertEqual(self.events, [('changed', True), ('changed', False)])
        self.assertIsNone(self.storage.export_snapshot(run.id))
        self.assertEqual(self.models.active, {})

    def test_stop_all_once_saved_saves_stopped_outcomes(self):
        # Stopped as soon as it is saved, before any target is sent.
        self.controller.started = lambda run: (self.runs.append(run), self.controller.stop())
        with provider_patch('chat') as api:
            run = self.start()
            self.settle()
            self.assertFalse(api.called)
        self.assertEqual(self.statuses(run), ['stopped', 'stopped'])

    def test_stop_all_while_streaming_saves_stopped_outcomes(self):
        calls = []
        def chat(**kwargs):
            calls.append(kwargs['model'])
            yield from until_cancelled(kwargs)
        with provider_patch('chat', side_effect=chat):
            run = self.start()
            pump_until(lambda: len(calls) == 2)
            self.assertEqual(self.busy(), [True, True])
            self.controller.stop()
            self.settle()
        one, two = self.ids()
        self.assertEqual(sorted(e for e in self.events if e[0] == 'target_finished'),
                         sorted([('target_finished', one, 'stopped'), ('target_finished', two, 'stopped')]))
        self.assertEqual(self.events[-2:], [('finished', run.id), ('changed', False)])
        self.assertEqual(self.statuses(run), ['stopped', 'stopped'])

    def test_one_target_stopped_while_the_other_finishes(self):
        go, calls = threading.Event(), []
        def chat(**kwargs):
            calls.append(kwargs['model'])
            if kwargs['model'] == 'one':
                yield from until_cancelled(kwargs)
            go.wait(4)
            yield dict(message={'content': 'answer'}, done=True)
        with provider_patch('chat', side_effect=chat):
            run = self.start()
            pump_until(lambda: len(calls) == 2)
            one, two = self.ids()
            self.controller.stop(one)
            pump_until(lambda: ('target_finished', one, 'stopped') in self.events)
            self.assertEqual(self.busy(), [False, True])
            self.assertIs(self.controller.request, run)
            go.set()
            self.settle()
        self.assertEqual([e for e in self.events if e[0] in ('target_finished', 'finished')], [
            ('target_finished', one, 'stopped'), ('target_finished', two, 'complete'), ('finished', run.id)])
        self.assertEqual(self.statuses(run), ['stopped', 'complete'])

    def test_a_refused_run_reports_why_and_saves_nothing(self):
        with provider_patch('chat') as api:
            run = self.start(('one', 'one'))
            self.settle()
            self.assertFalse(api.called)
        self.assertEqual(self.events, [('changed', True), ('failed', 'Each target must use a different host and model pair.'),
                                       ('changed', False)])
        self.assertIsNone(self.storage.export_snapshot(run.id))

    def test_a_failed_target_is_saved_beside_the_answer(self):
        def chat(**kwargs):
            if kwargs['model'] == 'one':
                raise ProviderError('target failed')
            yield dict(message={'content': 'answer'}, done=True)
        with provider_patch('chat', side_effect=chat):
            run = self.start()
            self.settle()
        self.assertEqual(self.events[-2:], [('finished', run.id), ('changed', False)])
        self.assertEqual(self.statuses(run), ['failed', 'complete'])
        saved = self.storage.export_snapshot(run.id)
        self.assertEqual(saved['messages'][1]['response_metadata']['error'], 'target failed')

    def test_a_run_ends_and_is_saved_with_no_one_listening(self):
        controller = ComparisonController(self.context)
        with provider_patch('chat', side_effect=lambda **kwargs: iter([dict(message={'content': 'answer'}, done=True)])):
            run = controller.start('question', [], RequestSettings(),
                                   [dict(host_id=self.host['id'], model=name) for name in ('one', 'two')])
            pump_until(lambda: controller.request is None and self.context.idle and self.storage.writer.idle)
        self.assertEqual(self.statuses(run), ['complete', 'complete'])
