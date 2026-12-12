"""The image tab: its models and settings, references, runs and their images, drafts, and its place in the window.

Everything a run shows is drawn from its events, live or read back; the runs are started and stopped through the
engine."""
import base64
import json
import os
import tempfile
import threading
import unittest
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from types import SimpleNamespace

from gi.repository import Adw, Gdk, Gio, GObject, Gtk

from src.engine import records as rec
from src.engine.reader import RunReader, SessionReader
from src.image_run import ImageKind, run_from_tree, send_params
from src.runtime import Runtime
from src.providers import OllamaProvider, ProviderError, RequestCancelled
from src.providers.registry import PROVIDERS
from src.records import ImageSettings, ModelTarget, has_saved_work
from src.widgets.image_results import ImageCard, ImageRunView
from src.widgets.image_view import ImageTab
from src.window import TureenWindow
from provider_fixture import LIMITED, limited_host, provider_patch
from test_image_run import crashed
from test_ui import pump_until
import image_kit
import store_reads
from src.widgets import image_view as image_view_module
import window_modes

ANSWER = json.loads((Path(__file__).parent / 'fixtures' / 'images_openrouter.json').read_text())['answer']
PNG = ANSWER['data'][0]['b64_json']
PAINTER = {'name': 'painter', 'capabilities': ['image', 'vision'], 'image_parameters': {
    'aspect_ratio': {'type': 'enum', 'values': ['1:1', '16:9']},
    'output_format': {'type': 'enum', 'values': ['png', 'webp']},
    'n': {'type': 'range', 'min': 1, 'max': 4}, 'seed': {'type': 'boolean'},
    'input_references': {'type': 'range', 'min': 0, 'max': 2}}}
PLAIN = {'name': 'plain', 'capabilities': ['image'], 'image_parameters': {
    'aspect_ratio': {'type': 'enum', 'values': ['16:9', '4:3']}}}
MODELS = [PLAIN, PAINTER]
IMAGING = replace(OllamaProvider.capabilities, image_generation=True, image_references=True)


def settled(tab):
    return tab.picker.input.get_selected_model() is not None


def drawn(tab):
    """Whether every image the tab's runs show has been read, on its worker, and drawn."""
    return all(card.seen is not None or card.placeholder.get_visible()
               for view in tab.runs.values() for card in view.cards)


def held(value, seen=None):
    """Every str and bytes value reachable from `value` through dicts, lists, tuples, sets and plain objects'
    attributes; widgets are not gone into, beyond those handed in."""
    seen = {} if seen is None else seen
    if id(value) in seen:
        return []
    seen[id(value)] = value  # kept, so that no id is used again while the walk goes on
    if isinstance(value, (str, bytes, bytearray)):
        return [value]
    if isinstance(value, dict):
        return [found for item in value.items() for found in held(item, seen)]
    if isinstance(value, (list, tuple, set, frozenset)):
        return [found for item in value for found in held(item, seen)]
    if isinstance(value, SimpleNamespace) or (hasattr(value, '__dict__') and not isinstance(value, GObject.Object)
                                              and type(value).__module__.startswith('src.')):
        return held(vars(value), seen)
    return []


def answer(*images, text=None):
    """An images API answer with these images, as base64."""
    raw = {'data': [{'b64_json': image, 'media_type': 'image/png'} for image in images]}
    if text is not None:
        raw = {'choices': [{'message': {'content': text, 'images': []}}]}
    return raw


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class ImageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.runtime = Runtime(self.temp.name).start()
        self.context = self.runtime.context
        self.storage = self.context.storage
        self.host = self.storage.get_all_hosts()[0]
        self.stack = ExitStack()
        self.stack.enter_context(patch.object(OllamaProvider, 'capabilities', IMAGING))
        self.listed = self.stack.enter_context(provider_patch('list_image_models', return_value=MODELS))
        self.stack.enter_context(provider_patch('list_models', return_value=['test']))
        self.stack.enter_context(provider_patch('show_model', return_value={'capabilities': ['completion']}))
        self.generate = self.stack.enter_context(provider_patch('generate_image', return_value=ANSWER))
        self.tabs, self.windows = [], []
        self.addCleanup(self.close)

    def close(self):
        for tab in self.tabs:
            tab.draft.close(discard=True)
            tab.chat_input.cancel_fetches()
            if hasattr(tab, 'picker'):
                tab.picker.input.cancel_fetches()
            if isinstance(tab, ImageTab):
                tab.stop()
            elif tab.request:
                tab.request.cancellable.cancel()
        pump_until(lambda: self.context.services.idle and all(t.request is None for t in self.tabs))
        pump_until(lambda: store_reads.settled(self.storage) and not self.storage.pending_callbacks)
        self.runtime.stop()
        for window in self.windows:
            window.destroy()
        self.stack.close()
        self.temp.cleanup()

    def make_tab(self, prompt='A lighthouse at dusk', **kwargs):
        tab = ImageTab(self.context, self.runtime.engine, **kwargs)
        self.tabs.append(tab)
        pump_until(lambda: settled(tab) and not tab.loading)
        if not kwargs:
            tab.chat_input.entry.restore_draft(prompt)
        return tab

    def run_tab(self, tab):
        tab.run_button.emit('clicked')
        pump_until(lambda: tab.request is None and store_reads.settled(self.storage) and not self.storage.pending_callbacks
                   and drawn(tab))
        return self.stored_runs(tab.strategy.chat_id)

    def stored_runs(self, session_id):
        """A session's runs as the run store keeps them, read back as the view reads them: references and images
        as base64."""
        if session_id is None:
            return []
        runs, _before = self.runtime.engine.run_store.read_session(session_id)
        made = []
        for run, reader in zip(runs, SessionReader.fold(runs)):
            record = run_from_tree(reader.tree(), run['ordinal'] - 1)
            read = lambda artifact_id: base64.b64encode(store_reads.read_artifact(self.storage, artifact_id)).decode('ascii')  # noqa: E731
            record['references'] = [read(artifact_id) for artifact_id in record['references']]
            record['images'] = [dict(data=read(image['id']), media_type=image['media_type']) for image in record['images']]
            made.append(record)
        return made

    def seed(self, prompt, session=None, model='painter', options=None, answer=ANSWER):
        """A run stored through the engine, as another tab would have sent it; its task."""
        engine = self.runtime.engine
        settings = ImageSettings(ModelTarget(self.host['id'], model=model), dict(options or {}))
        kept = self.generate.return_value
        self.generate.return_value = answer
        task = engine.send(send_params(settings, prompt, (), session))
        pump_until(lambda: engine.get_task({'id': task['id']})['status']['state'] in rec.TERMINAL)
        self.generate.return_value = kept
        return task

    def saved(self, tab):
        pump_until(lambda: store_reads.settled(self.storage) and not self.storage.pending_callbacks)
        return store_reads.conversation_page(self.storage, tab.strategy.chat_id)

    def stalled(self):
        """A `generate_image` that waits until it is released or cancelled."""
        entered, release = threading.Event(), threading.Event()
        def generate(provider, model, prompt, options, references=None, cancellable=None, **kwargs):
            entered.set()
            while not release.wait(0.01):
                if cancellable.is_cancelled():
                    raise RequestCancelled()
            return ANSWER
        self.generate.side_effect = generate
        return entered, release

    def find(self, widget, kind):
        found = [widget] if isinstance(widget, kind) else []
        child = widget.get_first_child()
        while child:
            found += self.find(child, kind)
            child = child.get_next_sibling()
        return found

    def card(self, view):
        card, = view.cards
        pump_until(lambda: card.seen is not None or card.placeholder.get_visible())
        return card

    # Models and settings.

    def test_models_are_the_hosts_image_models_and_the_form_offers_what_each_takes(self):
        tab = self.make_tab()
        self.assertEqual(tab.picker.input.kind, 'image')
        dropdown = tab.picker.input.model_dropdown
        names = [dropdown.get_model().get_string(i) for i in range(dropdown.get_model().get_n_items())]
        self.assertEqual(names, ['painter', 'plain'])
        self.assertEqual(tab.picker.input.get_selected_model(), 'painter')
        # Nothing is said of tools, thinking, or seeing images.
        self.assertFalse(tab.picker.input.model_summary_cell.get_visible())
        self.assertEqual(tab.picker.image_parameters().references, 2)
        form = tab.form
        self.assertEqual(list(form.rows), ['aspect_ratio', 'output_format', 'n', 'seed'])
        self.assertEqual([form.rows[name].get_title() for name in form.rows],
                         ['Aspect ratio', 'Output format', 'Number of images', 'Seed'])
        aspect = form.rows['aspect_ratio']
        self.assertIsInstance(aspect, Adw.ComboRow)
        self.assertEqual([aspect.get_model().get_string(i) for i in range(3)], ['Model default', '1:1', '16:9'])
        # PNG stands for the model's own output format.
        output = form.rows['output_format']
        self.assertEqual([output.get_model().get_string(i) for i in range(output.get_model().get_n_items())],
                         ['png', 'webp'])
        self.assertEqual((output.get_selected(), form.rows['n'].get_value()), (0, 1))
        self.assertEqual(form.options(), {'output_format': 'png'})
        self.assertTrue(tab.run_button.get_sensitive())
        self.assertEqual(tab.run_button.get_label(), 'Generate')
        self.assertFalse(tab.chat_input.send_button.get_visible())
        tab.picker.input.select_model('plain')
        self.assertEqual(list(form.rows), ['aspect_ratio'])
        self.assertEqual(form.options(), {})

    def test_chosen_settings_are_sent_and_kept_for_the_next_model_that_takes_them(self):
        tab = self.make_tab()
        form = tab.form
        form.rows['aspect_ratio'].set_selected(2)
        form.rows['n'].set_value(3)
        form.rows['seed'].set_text('42')
        self.assertEqual(form.options(), {'aspect_ratio': '16:9', 'output_format': 'png', 'n': 3, 'seed': 42})
        self.assertTrue(tab.draft.dirty)
        tab.picker.input.select_model('plain')
        self.assertEqual(form.options(), {'aspect_ratio': '16:9'})
        tab.picker.input.select_model('painter')
        self.assertEqual(form.options(), {'aspect_ratio': '16:9', 'output_format': 'png', 'n': 3, 'seed': 42})
        # Back at its default, a setting is not sent.
        form.rows['n'].set_value(1)
        form.rows['aspect_ratio'].set_selected(0)
        self.assertEqual(form.options(), {'output_format': 'png', 'seed': 42})
        runs = self.run_tab(tab)
        self.assertEqual(self.generate.call_args.args[1:], ('painter', 'A lighthouse at dusk',
                                                            {'output_format': 'png', 'seed': 42}))
        self.assertEqual((runs[0]['options'], runs[0]['chosen']), ({'output_format': 'png', 'seed': 42},) * 2)
        # A seed that is no number is named and holds the run back.
        form.rows['seed'].set_text('soon')
        self.assertIn('error', form.rows['seed'].get_css_classes())
        self.assertEqual(tab.notice.get_text(), 'This model does not take that value for Seed.')
        self.assertFalse(tab.run_button.get_sensitive())
        form.rows['seed'].set_text('')
        self.assertNotIn('error', form.rows['seed'].get_css_classes())
        self.assertEqual(form.options(), {'output_format': 'png'})
        self.assertTrue(tab.run_button.get_sensitive())

    def test_an_empty_prompt_holds_generate_back_without_a_notice(self):
        tab = self.make_tab('')
        self.assertFalse(tab.run_button.get_sensitive())
        self.assertFalse(tab.notice.get_visible())
        tab.run()
        pump_until(lambda: self.context.services.idle)
        self.generate.assert_not_called()

    def test_a_host_without_image_generation_is_listed_and_blocked_with_the_reason(self):
        with patch.dict(PROVIDERS, LIMITED):
            limited_host(self.storage)
            tab = self.make_tab()
            calls = self.listed.call_count
            names = [host['name'] for host in tab.picker.panel.host_list]
            tab.picker.panel.host_dropdown.set_selected(names.index('Limited'))
            notice = tab.picker.input.capability_notice
            self.assertEqual(notice.get_text(), 'This server does not offer image generation.')
            self.assertTrue(notice.get_visible())
            self.assertIsNone(tab.picker.input.get_selected_model())
            self.assertFalse(tab.form.get_visible())
            self.assertFalse(tab.run_button.get_sensitive())
            tab.run()
            pump_until(lambda: self.context.services.idle)
            self.assertEqual(self.listed.call_count, calls)
            self.generate.assert_not_called()
            tab.picker.panel.host_dropdown.set_selected(names.index(self.host['name']))
            pump_until(lambda: settled(tab))
            self.assertFalse(notice.get_visible())
            self.assertTrue(tab.run_button.get_sensitive())

    def test_ollama_lists_no_image_models(self):
        self.stack.enter_context(patch.object(OllamaProvider, 'capabilities', replace(IMAGING, image_generation=False)))
        tab = ImageTab(self.context, self.runtime.engine)
        self.tabs.append(tab)
        notice = tab.picker.input.capability_notice
        self.assertEqual(notice.get_text(), 'This server does not offer image generation.')
        self.listed.assert_not_called()

    def test_a_host_with_no_image_models_says_so(self):
        self.listed.return_value = []
        tab = ImageTab(self.context, self.runtime.engine)
        self.tabs.append(tab)
        notice = tab.picker.input.capability_notice
        pump_until(lambda: notice.get_text() == 'No image models found on this server.')
        self.assertIsNone(tab.picker.input.get_selected_model())

    # References.

    def test_references_are_attached_where_the_model_takes_them_and_say_why_where_not(self):
        tab = self.make_tab()
        attach = tab.chat_input.attach_button
        self.assertIs(attach.get_parent().get_parent(), tab.attachments)
        self.assertTrue(attach.get_sensitive())
        self.assertEqual(attach.get_tooltip_text(), 'Attach Image')
        tab.chat_input.restore_images([PNG])
        self.assertEqual(tab.references(), [PNG])
        tab.picker.input.select_model('plain')
        self.assertFalse(attach.get_sensitive())
        self.assertEqual(attach.get_tooltip_text(), 'This model does not take reference images.')
        self.assertEqual(tab.notice.get_text(), 'This model does not take reference images.')
        self.assertFalse(tab.run_button.get_sensitive())
        tab.picker.input.select_model('painter')
        tab.chat_input.restore_images([PNG] * 3)
        self.assertEqual(tab.notice.get_text(), 'This model takes at most 2 reference images.')
        tab.chat_input.restore_images([PNG])
        runs = self.run_tab(tab)
        self.assertEqual(self.generate.call_args.kwargs['references'], [PNG])
        self.assertEqual(runs[0]['references'], [PNG])
        view = tab.runs[runs[0]['id']]
        self.assertTrue(view.references.get_visible())
        # Drawn from the reference the run was sent, read from its artifact.
        named, = tab.run_record(runs[0]['id'])['references']
        self.assertEqual(store_reads.read_artifact(self.storage, named), base64.b64decode(PNG))
        picture, = self.find(view.references, Gtk.Picture)
        pump_until(picture.get_visible)

    # Runs.

    def test_a_run_shows_its_images_settings_and_cost_and_is_saved_as_done(self):
        tab = self.make_tab()
        tab.form.rows['aspect_ratio'].set_selected(1)
        updates = []
        tab.connect('chat-updated', lambda tab, id, title: updates.append((id, title)))
        self.assertEqual(tab.title, 'New Image')
        runs = self.run_tab(tab)
        self.assertEqual([(run['status'], run['prompt']) for run in runs], [('done', 'A lighthouse at dusk')])
        self.assertEqual(tab.title, 'A lighthouse at dusk')
        self.assertEqual(updates[-1], (tab.strategy.chat_id, 'A lighthouse at dusk'))
        view = tab.runs[runs[0]['id']]
        self.assertIn('Run 1', view.title.get_text())
        self.assertIn('painter', view.title.get_text())
        self.assertFalse(view.spinner.get_visible())
        self.assertEqual(view.prompt.get_text(), 'A lighthouse at dusk')
        self.assertEqual(view.settings.get_text(), 'Aspect ratio: 1:1 · Output format: png')
        self.assertEqual(view.usage.get_text(), 'Cost: $0')
        self.assertFalse(view.error.get_visible() or view.text.get_visible() or view.references.get_visible())
        card = self.card(view)
        self.assertTrue(card.picture.get_visible())
        self.assertFalse(card.placeholder.get_visible())
        self.assertEqual(card.picture.get_alternative_text(), 'A lighthouse at dusk')
        self.assertTrue(card.save_button.get_sensitive() and card.copy_button.get_sensitive())
        # The editor keeps what was asked, for the next run.
        self.assertEqual(tab.prompt(), 'A lighthouse at dusk')
        self.assertEqual(tab.form.options(), {'aspect_ratio': '1:1', 'output_format': 'png'})
        self.assertTrue(tab.run_button.get_sensitive())
        self.assertIsNone(store_reads.get_draft(self.storage, tab.draft.id))
        # The image is the artifact the run stored, named by its id, read on a worker.
        self.assertEqual(view.run['images'], [dict(id=view.run['images'][0]['id'], media_type='image/png')])
        self.assertEqual(self.storage.db.artifacts.get(view.run['images'][0]['id'])['name'], 'image#1')

    def test_an_image_is_saved_as_it_came_and_copied_at_full_size(self):
        tab = self.make_tab()
        runs = self.run_tab(tab)
        card = self.card(tab.runs[runs[0]['id']])
        self.assertEqual(card.file_name(), 'image-1.png')
        path = os.path.join(self.temp.name, 'saved.png')
        errors = []
        card.write(Gio.File.new_for_path(path), errors.append)
        pump_until(lambda: errors)
        self.assertEqual(errors, [None])
        self.assertEqual(Path(path).read_bytes(), base64.b64decode(PNG))
        copied = []
        card.copy(lambda: copied.append(True))
        pump_until(lambda: copied)
        self.assertTrue(card.get_clipboard().get_formats().contain_gtype(Gdk.Texture))
        self.assertEqual(ImageCard(dict(id='x', media_type='image/webp'), 2, '', read=lambda artifact_id: b'').file_name(),
                         'image-3.webp')
        # Each is read again from the artifact: a file gone since says so.
        self.storage.db.artifacts.remove_files([card.image['id']])
        card.write(Gio.File.new_for_path(path + '.again'), errors.append)
        pump_until(lambda: len(errors) == 2)
        self.assertEqual(errors[1], 'This image could not be read.')
        self.assertFalse(os.path.exists(path + '.again'))

    def test_an_image_over_the_bound_cannot_be_shown_or_copied_and_is_never_decoded(self):
        from src.widgets import decision_images
        decision_images._seen.clear()
        with image_kit.watched_decoding() as seen:
            card = ImageCard(dict(id='huge', media_type='image/png'), 0, '', read=lambda artifact_id: image_kit.HUGE)
            # Shown as an image that cannot be shown here, still to be saved; not copied at full size either.
            self.assertTrue(card.placeholder.get_visible())
            self.assertFalse(card.picture.get_visible())
            self.assertEqual(card.unshown.get_text(),
                             'This image cannot be shown here. Use Save Image… to open it in another app.')
            self.assertTrue(card.save_button.get_sensitive())
            self.assertFalse(card.copy_button.get_sensitive())
            copied = []
            with patch.object(card, 'get_clipboard') as clipboard:
                card.copy(lambda: copied.append(True))
            self.assertEqual(copied, [True])
            clipboard.assert_not_called()
            small = ImageCard(dict(id='small', media_type='image/png'), 1, '',
                              read=lambda artifact_id: base64.b64decode(PNG))
            self.assertTrue(small.picture.get_visible())
        self.assertFalse(image_kit.reached(seen))
        self.assertIn(base64.b64decode(PNG), seen)

    def test_an_image_is_used_as_a_reference_where_the_model_takes_references(self):
        tab = self.make_tab()
        runs = self.run_tab(tab)
        view = tab.runs[runs[0]['id']]
        card = self.card(view)
        self.assertTrue(card.use_button.get_sensitive())
        card.use_button.emit('clicked')
        pump_until(lambda: tab.references())
        self.assertEqual(tab.references(), [PNG])
        self.assertTrue(tab.draft.dirty)
        # Added beside what is attached, without discarding files still being read.
        generation = tab.chat_input._image_generation
        tab.use_reference(PNG)
        self.assertEqual((tab.references(), tab.chat_input._image_generation), ([PNG, PNG], generation))
        tab.chat_input.restore_images([PNG])
        tab.picker.input.select_model('plain')
        self.assertFalse(card.use_button.get_sensitive())
        card.use_button.emit('clicked')
        self.assertEqual(tab.references(), [PNG])
        tab.picker.input.select_model('painter')
        tab.chat_input.restore_images([])
        # Not while a run is on its way.
        entered, release = self.stalled()
        tab.run_button.emit('clicked')
        pump_until(entered.is_set)
        self.assertFalse(card.use_button.get_sensitive())
        tab.use_reference(PNG)
        self.assertEqual(tab.references(), [])
        release.set()
        pump_until(lambda: tab.request is None and store_reads.settled(self.storage) and drawn(tab))
        self.assertTrue(card.use_button.get_sensitive())
        # Sent, a made image used as a reference names a made image's own artifact, not a copy.
        used = []
        card.reference(lambda: used.append(True))
        pump_until(lambda: used)
        runs = self.run_tab(tab)
        last = self.runtime.engine.run_store.read_session(tab.strategy.chat_id)[0][-1]
        reader, = SessionReader.fold([last])
        named, = run_from_tree(reader.tree(), 2)['references']
        row = self.storage.db.artifacts.get(named)
        self.assertEqual((row['name'], row['run_id'] in [run['id'] for run in runs[:2]]), ('image#2', True))
        self.assertEqual(runs[-1]['references'], [PNG])

    def test_an_image_that_cannot_be_shown_can_still_be_saved(self):
        self.generate.return_value = answer('aGVsbG8=')
        tab = self.make_tab()
        runs = self.run_tab(tab)
        self.assertEqual(runs[0]['status'], 'done')
        card = self.card(tab.runs[runs[0]['id']])
        self.assertTrue(card.placeholder.get_visible())
        self.assertFalse(card.picture.get_visible())
        self.assertIn('This image cannot be shown here. Use Save Image… to open it in another app.', [label.get_text() for label in self.find(card, Gtk.Label)])
        self.assertTrue(card.save_button.get_sensitive())
        self.assertFalse(card.copy_button.get_sensitive() or card.use_button.get_sensitive())

    def test_an_answer_without_an_image_and_a_failure_say_so(self):
        self.generate.return_value = dict(answer(text='I cannot draw that.'), usage={'cost': 0.01})
        tab = self.make_tab()
        runs = self.run_tab(tab)
        self.generate.side_effect = ProviderError('No such model.')
        runs = self.run_tab(tab)
        first, second = (tab.runs[run['id']] for run in runs)
        self.assertIn('Failed', first.title.get_text())
        self.assertEqual((first.text.get_text(), first.error.get_text()),
                         ('I cannot draw that.', 'The model answered without an image.'))
        # What it cost is shown though it made no image.
        self.assertEqual(first.usage.get_text(), 'Cost: $0.01')
        self.assertFalse(first.gallery.get_visible())
        self.assertEqual((second.error.get_text(), second.text.get_visible()), ('No such model.', False))

    def test_stop_cancels_the_run_and_a_second_cannot_start_meanwhile(self):
        tab = self.make_tab()
        entered, release = self.stalled()
        tab.run_button.emit('clicked')
        pump_until(entered.is_set)
        view, = tab.runs.values()
        self.assertTrue(view.spinner.get_visible())
        self.assertIn('Running…', view.title.get_text())
        self.assertEqual(tab.run_button.get_label(), 'Stop')
        self.assertFalse(tab.chat_input.get_sensitive() or tab.form.get_sensitive() or tab.picker.get_sensitive())
        tab.run()
        tab.run_button.emit('clicked')
        pump_until(lambda: tab.request is None and store_reads.settled(self.storage) and not self.storage.pending_callbacks)
        release.set()
        run, = self.stored_runs(tab.strategy.chat_id)
        self.assertEqual((run['status'], run['images']), ('cancelled', []))
        self.assertIn('Cancelled', view.title.get_text())
        self.assertEqual(self.generate.call_count, 1)
        pump_until(lambda: not self.context.services.models.busy(self.host, 'painter'))
        self.assertEqual(tab.run_button.get_label(), 'Generate')

    def test_a_reopened_session_shows_its_runs_and_restores_the_editor(self):
        tab = self.make_tab()
        tab.form.rows['aspect_ratio'].set_selected(2)
        self.run_tab(tab)
        self.generate.side_effect = ProviderError('Gone.')
        tab.chat_input.entry.restore_draft('A second lighthouse')
        tab.chat_input.restore_images([PNG])
        runs = self.run_tab(tab)
        page = self.saved(tab)
        tab.draft.close(discard=True)
        again = self.make_tab(saved=page)
        pump_until(lambda: again.picker.input.get_selected_model() == 'painter')
        self.assertEqual((again.strategy.chat_id, again.title, again.mode), (page['id'], 'A lighthouse at dusk', 'image'))
        self.assertEqual(list(again.runs), [run['id'] for run in runs])
        first, second = (again.runs[run['id']] for run in runs)
        self.assertEqual(len(first.cards), 1)
        self.assertEqual(store_reads.read_artifact(self.storage, first.cards[0].image['id']), base64.b64decode(PNG))
        self.assertIn('Failed', second.title.get_text())
        self.assertEqual(second.error.get_text(), 'Gone.')
        self.assertEqual((again.prompt(), again.references()), ('A second lighthouse', [PNG]))
        self.assertEqual(again.form.options(), {'aspect_ratio': '16:9', 'output_format': 'png'})
        self.assertFalse(again.draft.dirty)
        self.assertTrue(again.run_button.get_sensitive())
        self.generate.side_effect = None
        self.assertEqual(len(self.run_tab(again)), 3)

    def test_a_run_left_running_reads_as_interrupted_after_a_restart(self):
        # A run left working by a process that died, closed by the engine when it started again.
        folder = tempfile.TemporaryDirectory(prefix='tureen-image-')
        self.addCleanup(folder.cleanup)
        task_id = crashed(folder.name)
        runtime = Runtime(folder.name).start()
        self.addCleanup(runtime.stop)
        session = runtime.engine.get_task({'id': task_id})['contextId']
        again = ImageTab(runtime.context, runtime.engine, saved=store_reads.conversation_page(runtime.context.storage, session))
        self.addCleanup(again.draft.close, discard=True)
        pump_until(lambda: not again.loading)
        self.assertEqual(list(again.runs), [task_id])
        view = next(iter(again.runs.values()))
        self.assertIn('Interrupted', view.title.get_text())
        self.assertFalse(view.spinner.get_visible())
        self.assertEqual(view.cards, [])

    def long_session(self):
        """A session of seventy runs; their task ids, and the message id of each one's prompt."""
        failed = {'choices': [{'message': {'content': 'No.'}}]}
        first = self.seed('Prompt 0', answer=failed)
        tasks = [first] + [self.seed(f'Prompt {index}', first['contextId'], answer=failed) for index in range(1, 70)]
        ids = [task['id'] for task in tasks]
        uids = [run['messages'][0] for run in self.stored_runs(first['contextId'])]
        return first['contextId'], ids, uids

    def test_earlier_runs_are_loaded_on_request_and_a_found_run_is_brought_up(self):
        session, ids, uids = self.long_session()
        tab = self.make_tab(saved=store_reads.conversation_page(self.storage, session))
        self.assertEqual(list(tab.runs), ids[20:])
        self.assertTrue(tab.older.get_visible())
        self.assertEqual(tab.prompt(), 'Prompt 69')
        tab.older.emit('clicked')
        pump_until(lambda: len(tab.runs) == 70)
        self.assertFalse(tab.older.get_visible())
        self.assertEqual([view.run['id'] for view in self.find(tab.results, ImageRunView)], ids)
        # A search hit on a page that is not shown: earlier pages are read until it is.
        other = self.make_tab(saved=store_reads.conversation_page(self.storage, session))
        other.show_message(uids[3])
        pump_until(lambda: ids[3] in other.runs)
        self.assertEqual(list(other.runs), ids)
        other.show_message('nothing')
        pump_until(lambda: self.context.services.idle)
        self.assertEqual([view.run['id'] for view in self.find(other.results, ImageRunView)], ids)

    def test_a_session_opened_at_a_search_hit_edits_its_last_run_and_new_runs_follow_it(self):
        session, ids, uids = self.long_session()
        tab = self.make_tab(saved=store_reads.conversation_page(self.storage, session, uids[3]))
        tab.show_message(uids[3])  # as the window does
        pump_until(lambda: ids[3] in tab.runs)
        self.assertEqual(list(tab.runs), ids)
        # The editor holds the session's last run.
        self.assertEqual(tab.prompt(), 'Prompt 69')
        tab.chat_input.entry.restore_draft('Prompt 70')
        pump_until(lambda: tab.run_button.get_sensitive())
        runs = self.run_tab(tab)
        # The new run follows the session's last.
        self.assertEqual(len(runs), 71)
        self.assertEqual(list(tab.runs), ids + [runs[-1]['id']])
        self.assertEqual(runs[-1]['prompt'], 'Prompt 70')

    # Drafts.

    def test_an_untouched_tab_saves_nothing_and_edits_are_saved_restored_and_discarded(self):
        tab = ImageTab(self.context, self.runtime.engine)
        self.tabs.append(tab)
        pump_until(lambda: settled(tab))
        self.assertFalse(has_saved_work(draft=tab.draft.snapshot()))
        self.assertFalse(tab.draft.dirty)
        tab.picker.input.select_model('plain')
        self.assertTrue(tab.draft.dirty)
        tab.picker.input.select_model('painter')
        tab.chat_input.entry.restore_draft('A draft lighthouse')
        tab.chat_input.restore_images([PNG])
        tab.form.rows['seed'].set_text('7')
        tab.draft.flush()
        pump_until(lambda: store_reads.settled(self.storage))
        draft = store_reads.get_draft(self.storage, tab.draft.id)
        self.assertEqual((draft['mode'], draft['text'], draft['images'], draft['chat_id']),
                         ('image', 'A draft lighthouse', [PNG], None))
        settings = ImageSettings.from_stored(draft['settings'])
        self.assertEqual((settings.options, settings.target.host_id, settings.target.model),
                         ({'output_format': 'png', 'seed': 7}, self.host['id'], 'painter'))
        restored = self.make_tab(draft=draft)
        pump_until(lambda: restored.picker.input.get_selected_model() == 'painter')
        self.assertEqual(restored.draft.id, tab.draft.id)
        self.assertEqual((restored.prompt(), restored.references(), restored.form.options()),
                         ('A draft lighthouse', [PNG], {'output_format': 'png', 'seed': 7}))
        self.assertFalse(restored.draft.dirty)
        self.assertEqual(restored.title, 'New Image')
        # An open editor keeps edits newer than the draft handed to it.
        restored.chat_input.entry.restore_draft('Newer')
        restored.restore_draft(draft)
        self.assertEqual(restored.prompt(), 'Newer')
        restored.discard_button.emit('clicked')
        pump_until(lambda: store_reads.settled(self.storage))
        self.assertIsNone(store_reads.get_draft(self.storage, tab.draft.id))
        self.assertEqual((restored.prompt(), restored.references(), restored.form.options()), ('', [], {'output_format': 'png'}))
        self.assertFalse(restored.draft.dirty)

    def test_edits_after_a_run_are_the_sessions_draft_and_return_when_it_is_reopened(self):
        tab = self.make_tab()
        tab.chat_input.restore_images([PNG])
        first = tab.draft.id
        self.run_tab(tab)
        session = tab.strategy.chat_id
        self.assertIsNone(store_reads.get_draft(self.storage, first))
        self.assertEqual((tab.draft.id, tab.draft.chat_id), (session, session))
        self.assertFalse(tab.draft.dirty)
        tab.chat_input.entry.restore_draft('Not sent yet')
        tab.form.rows['seed'].set_text('9')
        tab.draft.flush()
        page = self.saved(tab)
        kept = store_reads.get_draft(self.storage, session)
        self.assertEqual((kept['text'], kept['images']), ('Not sent yet', [PNG]))
        # The draft's reference is the run's own artifact, named again.
        # The draft's reference is the session's own artifact of those bytes, named again, not a copy.
        held, = store_reads.draft_with_files(self.storage.db.runs, session)['files']
        self.assertEqual(self.storage.db.artifacts.get(held['id'])['run_id'], self.stored_runs(session)[0]['id'])
        # A session's draft is not listed beside it.
        self.assertEqual(store_reads.sidebar_snapshot(self.storage)['groups']['drafts'], [])
        tab.draft.close()
        again = self.make_tab(saved=page)
        pump_until(lambda: again.prompt() == 'Not sent yet')
        self.assertEqual((again.form.options()['seed'], again.references()), (9, [PNG]))
        self.assertFalse(again.draft.dirty)
        # Discarding goes back to what the last run asked.
        again.discard_button.emit('clicked')
        pump_until(lambda: store_reads.settled(self.storage))
        self.assertIsNone(store_reads.get_draft(self.storage, session))
        self.assertEqual((again.prompt(), again.references(), again.form.options()),
                         ('A lighthouse at dusk', [PNG], {'output_format': 'png'}))
        # The next run consumes the draft made before it, once the host restored with the settings has listed its
        # models again (through the engine's `models/list`, which may be the daemon's).
        pump_until(lambda: settled(again))
        again.chat_input.entry.restore_draft('Sent now')
        again.draft.flush()
        runs = self.run_tab(again)
        self.assertEqual([run['prompt'] for run in runs], ['A lighthouse at dusk', 'Sent now'])
        self.assertIsNone(store_reads.get_draft(self.storage, session))

    def test_a_draft_saved_again_while_its_run_was_sent_is_kept_and_none_is_left_over(self):
        tab = self.make_tab()
        sent_draft = tab.draft.id
        entered, release = self.stalled()
        holding = threading.Event()
        send = self.runtime.engine.send
        def slow_send(params):
            holding.wait(10)
            return send(params)
        with patch.object(self.runtime.engine, 'send', slow_send):
            tab.run_button.emit('clicked')
            pump_until(lambda: store_reads.settled(self.storage))
            # Typed, and the model changed, while the send was on the way; the flush timer saves it.
            tab.chat_input.entry.restore_draft('Typed while sending')
            tab.picker.input.select_model('plain')
            tab.draft.flush()
            pump_until(lambda: store_reads.settled(self.storage))
            holding.set()
            pump_until(entered.is_set)
        release.set()
        pump_until(lambda: tab.request is None and store_reads.settled(self.storage) and not self.storage.pending_callbacks)
        session = tab.strategy.chat_id
        # The draft that was sent is gone; what was typed since is the session's draft, and nothing else is left.
        self.assertIsNone(store_reads.get_draft(self.storage, sent_draft))
        self.assertEqual(store_reads.get_draft(self.storage, session)['text'], 'Typed while sending')
        self.assertEqual(store_reads.sidebar_snapshot(self.storage)['groups']['drafts'], [])
        with self.runtime.engine.run_store._get_conn() as conn:
            self.assertEqual([row[0] for row in conn.execute('SELECT id FROM drafts')], [session])

    def test_a_failure_of_any_kind_while_sending_leaves_the_tab_ready(self):
        tab = self.make_tab()
        tab.chat_input.restore_images([PNG])
        for owner, name in ((self.runtime.engine, 'send'), (image_view_module, 'attach')):
            with self.subTest(failing=name):
                def broken(*args, name=name):
                    raise RuntimeError(f'Broken in {name} (a test)')
                with patch.object(owner, name, broken):
                    tab.run_button.emit('clicked')
                    pump_until(lambda: tab.request is None)
                self.assertIn('(a test)', tab.notice.get_text())
                self.assertTrue(tab.run_button.get_sensitive())
                self.assertTrue(tab.chat_input.get_sensitive())
                # What was written stays.
                self.assertEqual((tab.prompt(), tab.references()), ('A lighthouse at dusk', [PNG]))
        tab.draft.close(discard=True)
        pump_until(lambda: store_reads.settled(self.storage))

    def test_nothing_is_edited_while_a_session_is_read(self):
        task = self.seed('Read me')
        page = store_reads.conversation_page(self.storage, task['contextId'])
        reading, release = threading.Event(), threading.Event()
        read = self.runtime.engine.read_session
        def slow(params):
            reading.set()
            release.wait(10)
            return read(params)
        with patch.object(self.runtime.engine, 'read_session', slow):
            tab = ImageTab(self.context, self.runtime.engine, saved=page)
            self.tabs.append(tab)
            pump_until(reading.is_set)
            self.assertTrue(tab.loading)
            for widget in (tab.chat_input, tab.form, tab.picker, tab.attachments):
                self.assertFalse(widget.get_sensitive())
            self.assertFalse(tab.run_button.get_sensitive())
            release.set()
            pump_until(lambda: not tab.loading)
        self.assertEqual(tab.prompt(), 'Read me')
        self.assertTrue(tab.chat_input.get_sensitive() and tab.form.get_sensitive())

    def test_images_are_read_off_the_main_thread_and_once(self):
        tab = self.make_tab()
        reads = []
        read = self.runtime.engine.read_artifact
        def reading(params):
            reads.append((params['artifactId'], threading.current_thread() is threading.main_thread()))
            return read(params)
        with patch.object(self.runtime.engine, 'read_artifact', reading):
            tab.run_button.emit('clicked')
            pump_until(lambda: tab.request is None and tab.runs and next(iter(tab.runs.values())).cards)
            task_id, = tab.runs
            for _ in range(3):
                tab._draw(task_id)
            pump_until(lambda: self.context.services.idle)
        made = tab.run_record(task_id)['images'][0]['id']
        self.assertEqual(reads, [(made, False)])

    def test_a_drawn_page_holds_no_image_bytes_in_the_tab(self):
        tab = self.make_tab()
        tab.form.rows['n'].set_value(2)
        self.generate.return_value = answer(PNG, PNG)
        self.run_tab(tab)
        tab.chat_input.restore_images([PNG])
        runs = self.run_tab(tab)
        again = self.make_tab(saved=self.saved(tab))
        pump_until(lambda: drawn(again) and len(again.runs) == 2)
        self.assertEqual(sum(len(view.cards) for view in again.runs.values()), 4)
        raw = base64.b64decode(PNG)
        for tab in (tab, again):
            # The editor's references are its own, as any draft's are; nothing else of the tab holds bytes.
            values = held([{key: value for key, value in vars(tab).items() if key != '_saved'},
                           *map(vars, tab.runs.values()),
                           *(vars(card) for view in tab.runs.values() for card in view.cards)])
            self.assertTrue(any(isinstance(value, str) and value.startswith('image/') for value in values))
            self.assertEqual([value for value in values if PNG in str(value) or raw in bytes(
                value if isinstance(value, (bytes, bytearray)) else b'')], [])
        # The cards are still saved, copied and used from their artifacts.
        card = again.runs[runs[1]['id']].cards[1]
        path = os.path.join(self.temp.name, 'kept.png')
        done = []
        card.write(Gio.File.new_for_path(path), done.append)
        card.copy(lambda: done.append('copied'))
        again.chat_input.restore_images([])
        card.reference(lambda: done.append('used'))
        pump_until(lambda: len(done) == 3)
        self.assertEqual((sorted(map(str, done)), Path(path).read_bytes(), again.references()),
                         (['None', 'copied', 'used'], raw, [PNG]))

    def test_an_image_that_cannot_be_read_is_shown_missing_and_read_again_with_the_page(self):
        tab = self.make_tab()
        runs = self.run_tab(tab)
        made = tab.run_record(runs[0]['id'])['images'][0]
        page = self.saved(tab)
        with self.subTest('read once, and failing'):
            read, failed = self.runtime.engine.read_artifact, []
            def once(params):
                if params['artifactId'] == made['id'] and not failed:
                    failed.append(params['artifactId'])
                    raise OSError('Not now (a test)')
                return read(params)
            # Not the texture kept from the tab before: a new name for the same image.
            from src.widgets import decision_images
            decision_images._seen.clear()
            with patch.object(self.runtime.engine, 'read_artifact', once):
                again = self.make_tab(saved=page)
                pump_until(lambda: len(again.runs) == 1 and drawn(again))
                card = self.card(again.runs[runs[0]['id']])
                self.assertTrue(card.placeholder.get_visible() and card.missing)
                self.assertEqual(card.unshown.get_text(), 'This image could not be read.')
                self.assertFalse(card.save_button.get_sensitive() or card.copy_button.get_sensitive())
                # The next read of the page reads it again, and it is shown.
                again._read_page(None, again._add_page)
                pump_until(lambda: card.seen is not None)
            self.assertTrue(card.picture.get_visible() and not card.placeholder.get_visible())
            self.assertTrue(card.save_button.get_sensitive())
        with self.subTest('its file removed'):
            decision_images._seen.clear()
            self.storage.db.artifacts.remove_files([made['id']])
            gone = self.make_tab(saved=page)
            pump_until(lambda: len(gone.runs) == 1 and drawn(gone))
            card = self.card(gone.runs[runs[0]['id']])
            self.assertEqual((card.missing, card.unshown.get_text(), card.picture.get_visible()),
                             (True, 'This image could not be read.', False))
            self.assertIn('Run 1', gone.runs[runs[0]['id']].title.get_text())

    def test_an_image_the_host_names_wrongly_is_the_type_its_bytes_show_and_used_as_its_own_artifact(self):
        self.generate.return_value = {'data': [{'b64_json': PNG, 'media_type': 'image/jpeg'}]}
        tab = self.make_tab()
        runs = self.run_tab(tab)
        card = self.card(tab.runs[runs[0]['id']])
        self.assertEqual((card.image['media_type'], card.file_name()), ('image/png', 'image-1.png'))
        # Every time: a made image of those bytes is named, never a copy of them.
        for _number in range(2):
            used: list = []
            tab.chat_input.restore_images([])
            card.reference(lambda: used.append(True))
            pump_until(lambda: used)
            runs = self.run_tab(tab)
            named, = tab.run_record(runs[-1]['id'])['references']
            row = self.storage.db.artifacts.get(named)
            self.assertIn(row['run_id'], [run['id'] for run in runs[:-1]])
            self.assertTrue(row['name'].startswith('image#'))

    def test_a_refused_run_is_drawn_failed_with_its_refusal_and_the_editor_keeps_what_was_asked(self):
        first = self.seed('Asked first')
        session = first['contextId']
        with patch.object(ImageKind, 'refuse', lambda kind, record, settings: 'Refused here (a test).', create=True):
            refused = self.seed('Asked and refused', session)['id']
        self.assertEqual(self.runtime.engine.get_task({'id': refused})['status']['state'], rec.REJECTED)
        tab = self.make_tab(saved=store_reads.conversation_page(self.storage, session))
        view = tab.runs[refused]
        record = tab.run_record(refused)
        self.assertEqual((record['status'], record['error']), ('failed', 'Refused here (a test).'))
        self.assertFalse(view.spinner.get_visible())
        self.assertEqual(view.error.get_text(), 'Refused here (a test).')
        # What it was sent is not kept: the editor holds the run before it.
        self.assertEqual(tab.prompt(), 'Asked first')
        # A last run with nothing to say what it asked leaves the editor with the run before it too.
        know, feed_rows = RunReader.know_task, RunReader.feed_rows
        def unknown(reader, state, request=None, status_message=None):
            return know(reader, state, None, status_message)
        with patch.object(RunReader, 'know_task', unknown), \
                patch.object(RunReader, 'feed_rows', lambda reader, rows: [] if reader.task_id == refused
                             else feed_rows(reader, rows)):
            again = self.make_tab(saved=store_reads.conversation_page(self.storage, session))
        self.assertEqual(again.prompt(), 'Asked first')
        # Refused as it is sent: drawn failed, and the editor keeps what was written.
        with patch.object(ImageKind, 'refuse', lambda kind, record, settings: 'Refused now (a test).', create=True):
            tab.chat_input.entry.restore_draft('Refused now')
            runs = self.run_tab(tab)
        self.assertEqual((runs[-1]['status'], runs[-1]['error']), ('failed', 'Refused now (a test).'))
        self.assertEqual(tab.runs[runs[-1]['id']].error.get_text(), 'Refused now (a test).')
        self.assertEqual(tab.prompt(), 'Refused now')

    def test_a_session_deleted_during_a_run_is_not_brought_back(self):
        tab = self.make_tab()
        self.run_tab(tab)
        session = tab.strategy.chat_id
        entered, release = self.stalled()
        tab.run_button.emit('clicked')
        pump_until(entered.is_set)
        # Deleted as the window does: on a worker, through the engine, which stops the run first.
        deleting = threading.Thread(target=self.runtime.engine.delete_session, args=({'contextId': session},))
        deleting.start()
        pump_until(lambda: not deleting.is_alive())
        release.set()
        pump_until(lambda: tab.request is None and store_reads.settled(self.storage))
        self.assertIsNone(store_reads.conversation_page(self.storage, session))
        self.assertEqual(self.stored_runs(session), [])
        # Nor by a run started after it was deleted.
        self.generate.reset_mock(side_effect=True)
        self.generate.return_value = ANSWER
        tab.run_button.emit('clicked')
        pump_until(lambda: tab.request is None and store_reads.settled(self.storage) and not self.storage.pending_callbacks)
        self.generate.assert_not_called()
        self.assertIsNone(store_reads.conversation_page(self.storage, session))
        self.assertEqual(tab.notice.get_text(), 'Conversation no longer exists.')

    def test_closing_during_a_run_cancels_it_and_keeps_the_session(self):
        entered, release = self.stalled()
        tab = self.make_tab()
        tab.run_button.emit('clicked')
        pump_until(entered.is_set)
        closed = []
        tab.close_session(lambda: closed.append(True))
        self.assertTrue(tab.closing)
        pump_until(lambda: closed)
        self.assertIsNone(tab.request)
        self.assertEqual([run['status'] for run in self.stored_runs(tab.strategy.chat_id)], ['cancelled'])
        self.assertTrue(tab.draft.closed)
        self.assertIsNotNone(store_reads.get_chat(self.storage, tab.strategy.chat_id))

    def test_shutdown_stops_a_run_and_leaves_nothing_pending(self):
        entered, release = self.stalled()
        tab = self.make_tab()
        tab.run_button.emit('clicked')
        pump_until(entered.is_set)
        tab.prepare_shutdown()
        pump_until(lambda: tab.request is None and self.context.idle and store_reads.settled(self.storage))
        self.assertFalse(tab.chat_input.pending_imports)
        self.assertEqual([run['status'] for run in self.stored_runs(tab.strategy.chat_id)], ['cancelled'])
        # Had the application stayed open, the tab works again.
        tab.on_host_changed()
        pump_until(lambda: settled(tab))
        release.set()
        self.generate.side_effect = None
        self.assertEqual([run['status'] for run in self.run_tab(tab)], ['cancelled', 'done'])


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class ImageWindowTests(unittest.TestCase):
    setUp = ImageTests.setUp
    close = ImageTests.close
    run_tab = ImageTests.run_tab
    stored_runs = ImageTests.stored_runs
    stalled = ImageTests.stalled

    def make_window(self):
        window = TureenWindow(context=self.runtime.window_context())
        self.windows.append(window)
        self.tabs.append(window.tab_view.get_nth_page(0).get_child())
        pump_until(lambda: store_reads.settled(self.storage) and not window.sections['images'].history.pending)
        return window

    def image(self, window):
        window.lookup_action('new_image').activate(None)
        tab = window.sections['images'].tab_view.get_selected_page().get_child()
        self.tabs.append(tab)
        pump_until(lambda: settled(tab))
        return tab

    def test_the_action_opens_a_tab_and_its_runs_appear_under_recent_images(self):
        window = self.make_window()
        tab = self.image(window)
        self.assertIsInstance(tab, ImageTab)
        page = window.sections['images'].tab_view.get_page(tab)
        self.assertEqual((page.get_title(), page.get_icon().get_names()[0]), ('New Image', 'tureen-image-symbolic'))
        self.assertEqual(window.recent_images_section.get_title(), 'Recent images')
        tab.chat_input.entry.restore_draft('A lighthouse at dusk')
        entered, release = self.stalled()
        tab.run_button.emit('clicked')
        pump_until(entered.is_set)
        self.assertTrue(page.get_loading())
        self.assertTrue(self.context.services.models.busy(self.host, 'painter'))
        release.set()
        self.run_tab(tab)
        self.assertFalse(page.get_loading())
        self.assertFalse(self.context.services.models.busy(self.host, 'painter'))
        session = tab.strategy.chat_id
        pump_until(lambda: session in window.chat_rows and not window.sections['images'].history.pending)
        item = window.chat_rows[session]
        self.assertEqual((item.get_title(), item.get_icon_name(), item.get_section()),
                         ('A lighthouse at dusk', 'tureen-image-symbolic', window.recent_images_section))
        theme = Gtk.IconTheme.get_for_display(Gdk.Display.get_default())
        icon = theme.lookup_icon(item.get_icon_name(), None, 16, 1, Gtk.TextDirection.LTR, Gtk.IconLookupFlags.FORCE_SYMBOLIC)
        self.assertEqual(icon.get_file().get_uri(),
                         'resource:///io/github/jackrabbithanna/Tureen/icons/scalable/actions/tureen-image-symbolic.svg')
        window.close_tab(tab)
        pump_until(lambda: tab not in window.tabs())
        window._open_history_item(item)
        pump_until(lambda: any(isinstance(t, ImageTab) for t in window.tabs()))
        again = next(t for t in window.tabs() if isinstance(t, ImageTab))
        self.tabs.append(again)
        pump_until(lambda: not again.loading)
        self.assertEqual((again.strategy.chat_id, len(again.runs)), (session, 1))
        self.assertIs(window.open_chat_tab(dict(id=session, kind='image')), again)
        # Opened by the application's action too.
        window.close_tab(again)
        pump_until(lambda: again not in window.tabs())
        window.open_session(session)
        pump_until(lambda: any(isinstance(t, ImageTab) and t.strategy.chat_id == session for t in window.tabs()))
        self.tabs.extend(t for t in window.tabs() if t not in self.tabs)

    def test_clearing_history_closes_every_tab_with_a_session(self):
        window = self.make_window()
        saved = self.image(window)
        saved.chat_input.entry.restore_draft('A lighthouse at dusk')
        self.assertTrue(self.run_tab(saved))
        finished = saved.strategy.chat_id
        other = self.image(window)
        other.chat_input.entry.restore_draft('Running when cleared')
        entered, release = self.stalled()
        other.run_button.emit('clicked')
        pump_until(lambda: entered.is_set() and other.strategy.chat_id is not None)
        running = other.strategy.chat_id
        fresh = self.image(window)
        window.clear_history()
        engine = self.runtime.engine
        pump_until(lambda: engine.get_session({'contextId': running}) is None
                   and engine.get_session({'contextId': finished}) is None and engine.idle)
        pump_until(lambda: saved not in window.tabs() and other not in window.tabs() and store_reads.settled(self.storage)
                   and not self.storage.pending_callbacks and not window.sections['images'].history.pending)
        # A tab with nothing saved stays, and a new chat tab is opened.
        self.assertIn(fresh, window.tabs())
        self.tabs.extend(tab for tab in window.tabs() if tab not in self.tabs)
        # The running image was stopped, and every image session is gone with its runs and images.
        self.assertFalse(self.context.services.models.busy(self.host, 'painter'))
        self.assertEqual(engine.run_store.list_runs()[1], 0)
        with self.storage.db._get_conn() as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM artifacts').fetchone()[0], 0)
        # Nothing is left: the new chat tab makes no session until it sends.
        self.assertEqual(store_reads.listed_sessions(self.storage).result(), [])
        window.load_history_sidebar()
        pump_until(lambda: not window.sections['images'].history.pending)
        self.assertEqual([key for key in (running, finished) if key in window.chat_rows], [])
        release.set()

    def test_deleting_a_session_closes_its_tab_and_removes_its_runs_and_images(self):
        window = self.make_window()
        tab = self.image(window)
        tab.chat_input.entry.restore_draft('To be deleted')
        runs = self.run_tab(tab)
        session = tab.strategy.chat_id
        made = tab.run_record(runs[0]['id'])['images'][0]['id']
        entered, release = self.stalled()
        tab.run_button.emit('clicked')
        pump_until(entered.is_set)
        window._delete_chat_confirmed(session)
        pump_until(lambda: tab not in window.tabs() and store_reads.settled(self.storage))
        # The run was stopped through the engine before its session went: its request is cancelled, its model free.
        pump_until(lambda: not self.context.services.models.busy(self.host, 'painter'))
        self.assertEqual(self.runtime.engine.run_store.list_runs()[1], 0)
        self.assertIsNone(store_reads.get_chat(self.storage, session))
        self.assertEqual(self.stored_runs(session), [])
        self.assertIsNone(self.storage.db.artifacts.get(made))
        self.assertIsNone(store_reads.get_draft(self.storage, session))
        release.set()

    def test_a_session_is_renamed_pinned_and_exported_from_the_sidebar(self):
        window = self.make_window()
        tab = self.image(window)
        tab.chat_input.entry.restore_draft('To be renamed')
        self.run_tab(tab)
        session = tab.strategy.chat_id
        store_reads.update_title(self.storage, session, 'A renamed lighthouse').result()
        store_reads.update_chat_pinned(self.storage, session, True).result()
        window.load_history_sidebar()
        pump_until(lambda: session in window.chat_rows and not window.sections['images'].history.pending
                   and window.chat_rows[session].get_title() == 'A renamed lighthouse')
        self.assertTrue(window.chat_rows[session].is_pinned)
        snapshot = store_reads.export_snapshot(self.storage, session)
        self.assertEqual((snapshot['title'], snapshot['kind'], len(snapshot['runs'])), ('A renamed lighthouse', 'image', 1))
        self.assertEqual(snapshot['runs'][0]['images'], [dict(data=PNG, media_type='image/png')])
        # Exported through the window: the file the user chose holds the text, and the store keeps no copy of it.
        path = os.path.join(self.temp.name, 'exported.md')
        with patch.object(Gtk.FileDialog, 'save', lambda dialog, parent, cancel, chosen: chosen(dialog, None)), \
                patch.object(Gtk.FileDialog, 'save_finish', lambda dialog, result: Gio.File.new_for_path(path)):
            window.export_chat(session, 'markdown')
            pump_until(lambda: os.path.exists(path) and self.context.services.idle)
        self.assertIn('A renamed lighthouse', Path(path).read_text(encoding='utf-8'))
        with self.storage.db._get_conn() as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM artifacts WHERE media_type='text/markdown'").fetchone()[0], 0)

    def test_a_search_hit_opens_the_session_at_its_run(self):
        window = self.make_window()
        tab = self.image(window)
        tab.chat_input.entry.restore_draft('A lighthouse\nguarded by an aardvark')
        runs = self.run_tab(tab)
        window.close_tab(tab)
        pump_until(lambda: tab not in window.tabs())
        window.sections['images'].history.search.set_text('aardvark')
        session = tab.strategy.chat_id
        pump_until(lambda: not window.sections['images'].history.pending and getattr(window.chat_rows.get(session), 'match_uid', None))
        item = window.chat_rows[session]
        self.assertEqual((item.match_uid, item.get_section()), (runs[0]['messages'][0], window.recent_images_section))
        with patch.object(ImageTab, 'show_message') as show:
            window._open_history_item(item)
            pump_until(lambda: show.called)
        show.assert_called_once_with(runs[0]['messages'][0])
        self.tabs.append(window.sections['images'].tab_view.get_selected_page().get_child())

    def test_a_closed_draft_is_listed_reopened_and_discarded_from_the_sidebar(self):
        window = self.make_window()
        tab = self.image(window)
        tab.chat_input.entry.restore_draft('An unsent lighthouse')
        draft_id = tab.draft.id
        window.close_tab(tab)
        pump_until(lambda: tab not in window.tabs() and draft_id in window.draft_rows and not window.sections['images'].history.pending)
        item = window.draft_rows[draft_id]
        self.assertEqual((item.get_title(), item.get_section()), ('An unsent lighthouse', window.sections['images'].history.sections['drafts']))
        window.open_draft(draft_id)
        pump_until(lambda: any(t.draft.id == draft_id for t in window.tabs()))
        again = next(t for t in window.tabs() if t.draft.id == draft_id)
        self.tabs.append(again)
        self.assertIsInstance(again, ImageTab)
        self.assertEqual(again.prompt(), 'An unsent lighthouse')
        window.discard_draft(draft_id)
        pump_until(lambda: store_reads.settled(self.storage) and draft_id not in window.draft_rows)
        self.assertIsNone(store_reads.get_draft(self.storage, draft_id))
        self.assertEqual(again.prompt(), '')

    def test_the_shortcut_is_registered_and_listed(self):
        root = Path(__file__).resolve().parents[1]
        main = (root / 'src/main.py').read_text()
        self.assertIn("set_accels_for_action('win.new_image', ['<control><shift>g'])", main)
        self.assertEqual(main.lower().count('<control><shift>g'), 1)
        self.assertIn('win.new_image', (root / 'src/shortcuts-dialog.ui').read_text())
        self.assertIn('win.new_image', (root / 'src/window.ui').read_text())


# The tests run again with no database connection (`window_modes`): the window's calls over a socket, the store
# guarded. Those of history, drafts, artifacts and sessions; `test_window_modes` holds the tables to the tests.
NO_DATABASE = {'ImageWindowTests': window_modes.ALL, 'ImageTests': (
    'test_a_reopened_session_shows_its_runs_and_restores_the_editor',
    'test_edits_after_a_run_are_the_sessions_draft_and_return_when_it_is_reopened',
    'test_an_image_that_cannot_be_read_is_shown_missing_and_read_again_with_the_page')}
NO_DATABASE_EXCLUDED: dict = {}
window_modes.no_database(globals(), NO_DATABASE, NO_DATABASE_EXCLUDED)


if __name__ == '__main__':
    unittest.main()
