"""Collection import journeys, settings dialogs, and source-selection behavior."""
from contextlib import ExitStack
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from gi.repository import Adw, Gdk, Gio, Gtk
import window_modes
from src.providers import ProviderError
from provider_fixture import provider_patch
from src.knowledge import make_document, new_config
from src.app_context import AppContext
from src.widgets.knowledge_import import FileImportDialog, TextImportDialog
from src.widgets.collection_views import CollectionDestination, CollectionDialog
from src.widgets.knowledge_view import KnowledgeView
from src.widgets.source_views import SourcePicker
from src.widgets.url_import import URLImportDialog
from src.widgets.json_view import buffer_text
from src.host_manager import HostEditDialog
from src.widgets.chat_view import ChatTab
from test_collections import collection
from test_knowledge import TAG
from test_ui import pump_until
import store_reads
from host_kit import with_engine
from host_kit import host_types


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK requires a display')
class UsabilityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.context = AppContext(self.temp.name)
        with_engine(self.context)
        self.storage = self.context.storage
        self.storage.add_host('Embeddings', 'http://embed:11434')
        self.config = new_config(TAG['name'], TAG['digest'])
        self.stack = ExitStack()
        self.stack.enter_context(provider_patch('list_models', return_value=[TAG]))
        self.stack.enter_context(provider_patch('show_model', return_value={'capabilities': ['completion', 'embedding']}))
        self.stack.enter_context(provider_patch('embed', side_effect=lambda host, model, inputs, **kw:
            {'embeddings': [[1., 0.] for _ in ([inputs] if isinstance(inputs, str) else inputs)]}))
        self.window = Adw.Window(default_width=400, default_height=800)
        self.window.set_content(Gtk.Box())
        self.window.present()
        self.dialogs = []
        self.views = []
        self.tabs = []

    def drain(self):
        pump_until(lambda: self.context.knowledge.idle and store_reads.settled(self.storage) and self.context.services.idle, timeout=10)

    def present(self, dialog):
        self.dialogs.append(dialog)
        dialog.present(self.window)
        return dialog

    def tearDown(self):
        for dialog in self.dialogs:
            if dialog.get_mapped() and not getattr(dialog, 'closed', False):
                dialog.close()
        for view in self.views:
            view._destroyed()
        for tab in self.tabs:
            tab.chat_input.cancel_fetches()
            tab.draft.close(discard=True)
            tab.knowledge_control.close_dialog(dispose=True)
            if tab.options_panel._settings_dialog:
                tab.options_panel._settings_dialog.close()
        self.context.knowledge.cancel_all()
        self.drain()
        self.window.destroy()
        self.context.knowledge.shutdown()
        self.context.shutdown()
        self.stack.close()
        self.temp.cleanup()

    def test_text_import_requires_explicit_destination_and_preserves_draft(self):
        collection(self.storage.db, 'Manuals', self.config)
        dialog = self.present(TextImportDialog(self.context))
        dialog.title_entry.set_text('Getting started')
        dialog.editor.get_buffer().set_text('Install Tureen using GNOME Builder.')
        dialog.apply_text()
        self.assertIn('destination collection', dialog.error_label.get_text())
        self.assertEqual(self.storage.db.knowledge.knowledge_documents(), [])
        self.assertIn('GNOME Builder', buffer_text(dialog.editor))
        dialog.destination.refresh('Manuals')
        dialog.apply_text()
        pump_until(lambda: dialog.closed)
        self.drain()
        group = next(c for c in self.storage.db.knowledge.knowledge_collections() if c['id'] == 'Manuals')
        self.assertEqual((group['documents'], group['ready']), (1, 1))
        self.assertEqual(self.storage.db.knowledge.collection_documents('Manuals')[0]['title'], 'Getting started')

    def test_destination_creation_and_all_imports_share_selected_collection(self):
        view = KnowledgeView(self.context)
        self.views.append(view)
        self.assertEqual(view.library_scope, 'collections')
        dialog = self.present(TextImportDialog(self.context))
        with patch.object(CollectionDialog, 'present') as presented:
            dialog.destination.new_collection()
        self.assertTrue(presented.called)
        # Exercise the creation callback without depending on a dialog animation.
        job = self.context.knowledge.create_collection('Created while importing', 'http://embed:11434', TAG['name'],
                                                       self.config)
        pump_until(lambda: job['done'])
        self.assertIsNone(job['error'])
        id = job['result']
        dialog.destination._created(id)  # chosen once the window's directory has it
        pump_until(lambda: dialog.destination.selected() is not None)
        self.assertEqual(dialog.destination.require()['id'], id)
        files = self.present(FileImportDialog(self.context, id))
        urls = self.present(URLImportDialog(self.context, id))
        self.assertEqual(files.destination.require()['id'], id)
        self.assertEqual(urls.destination_picker.require()['id'], id)
        self.assertFalse(urls.selector_expander.get_expanded())
        dialog.close()
        files.close()
        urls.close()

    def test_file_queue_reviews_one_at_a_time_and_recovers_from_bad_file(self):
        collection(self.storage.db, 'Files', self.config)
        self.context.directory.load()  # written straight to the store: no notice told the window
        files = []
        for name, content in [('guide.md', b'# Guide\nFirst useful document.'), ('bad.txt', b'\xff\xfe\xff'), ('notes.py', b'print("Keep this source code")')]:
            path = Path(self.temp.name) / name
            path.write_bytes(content)
            files.append(Gio.File.new_for_path(str(path)))
        dialog = self.present(FileImportDialog(self.context, 'Files'))
        dialog.start_files(files)
        pump_until(lambda: dialog.items[0]['status'] == 'ready')
        self.assertEqual([i['status'] for i in dialog.items], ['ready', 'queued', 'queued'])
        self.assertEqual(self.storage.db.knowledge.knowledge_documents(), [])
        dialog.title_entry.set_text('Renamed guide')
        dialog.save()
        pump_until(lambda: dialog.items[1]['status'] == 'failed')
        self.assertEqual(len(self.storage.db.knowledge.knowledge_documents()), 1)
        dialog.skip()
        pump_until(lambda: dialog.items[2]['status'] == 'ready')
        dialog.save()
        pump_until(lambda: dialog.current is None)
        self.drain()
        dialog.update_saved()
        self.assertEqual([i['status'] for i in dialog.items], ['saved', 'skipped', 'saved'])
        self.assertEqual(next(c for c in self.storage.db.knowledge.knowledge_collections() if c['id'] == 'Files')['ready'], 2)
        self.assertIn('Ready to Search', dialog.items[0]['row'].get_text())
        self.assertIsNone(dialog.items[0]['document'])

    def test_closing_file_review_cancels_extraction_without_saving(self):
        collection(self.storage.db, 'Files', self.config)
        path = Path(self.temp.name) / 'draft.txt'
        path.write_text('Unsaved document')
        entered, release = threading.Event(), threading.Event()
        from src.engine import imports
        real = imports.extract_document
        def slow(filename, raw, cancel):
            entered.set()
            release.wait(5)
            return real(filename, raw, cancel)
        with patch.object(imports, 'extract_document', side_effect=slow):
            dialog = self.present(FileImportDialog(self.context, 'Files'))
            dialog.start_files([Gio.File.new_for_path(str(path))])
            pump_until(entered.is_set)
            dialog.close()
            pump_until(lambda: dialog.closed)
            pump_until(lambda: self.context.knowledge.jobs[dialog.job]['cancel'].is_cancelled())
            release.set()
            self.drain()
        self.assertEqual(self.storage.db.knowledge.knowledge_documents(), [])

    def file_dialog(self, content=b'# Guide\nFirst useful document.'):
        collection(self.storage.db, 'Files', self.config)
        self.context.directory.load()  # written straight to the store: no notice told the window
        path = Path(self.temp.name) / 'guide.md'
        path.write_bytes(content)
        dialog = self.present(FileImportDialog(self.context, 'Files'))
        return dialog, Gio.File.new_for_path(str(path))

    def closed_leaves_nothing(self, dialog):
        """Closed, the dialog leaves no preview in the engine and no job at work."""
        if not dialog.closed:
            dialog.close()
        pump_until(lambda: dialog.closed)
        engine = self.context.engine
        pump_until(lambda: not engine._previews and engine.idle and self.context.services.idle)

    def test_file_review_closed_while_its_extraction_is_asked_for_leaves_no_preview(self):
        dialog, file = self.file_dialog()
        engine, knowledge = self.context.engine, self.context.knowledge
        real, asked, go, jobs = engine.extract_document, threading.Event(), threading.Event(), []
        from src.engine import imports
        extracting, release = imports.extract_document, threading.Event()

        def extract(params):
            made = real(params)
            jobs.append(made['jobId'])
            asked.set()
            go.wait(5)  # its answer arrives once the dialog has closed
            return made

        def slow(*args):
            release.wait(5)
            return extracting(*args)
        with patch.object(engine, 'extract_document', side_effect=extract), \
                patch.object(imports, 'extract_document', side_effect=slow):
            dialog.start_files([file])
            pump_until(asked.is_set)
            dialog.close()
            pump_until(lambda: dialog.closed)
            go.set()
            pump_until(lambda: knowledge.jobs[jobs[0]]['cancel'].is_cancelled())  # cancelled once its id came
            release.set()
            self.closed_leaves_nothing(dialog)
        self.assertEqual(engine.get_job({'id': jobs[0]})['state'], 'canceled')

    def test_file_review_closed_while_its_preview_is_read_leaves_no_preview(self):
        dialog, file = self.file_dialog()
        from src.widgets import knowledge_import
        real, reading, go = knowledge_import.read_text, threading.Event(), threading.Event()

        def read(*args):
            reading.set()
            go.wait(5)
            return real(*args)
        with patch.object(knowledge_import, 'read_text', side_effect=read):
            dialog.start_files([file])
            pump_until(reading.is_set)
            self.assertTrue(self.context.engine._previews)
            dialog.close()
            pump_until(lambda: dialog.closed)
            go.set()
            self.closed_leaves_nothing(dialog)

    def test_file_review_closed_as_its_extraction_ends_leaves_no_preview(self):
        dialog, file = self.file_dialog()
        directory, engine = self.context.directory, self.context.engine
        real, waits = directory.wait_job, []
        with patch.object(directory, 'wait_job', side_effect=lambda *args: waits.append(args) or (lambda: None)):
            dialog.start_files([file])
            pump_until(lambda: waits)
        job_id, ended = waits[0]
        pump_until(lambda: engine.get_job({'id': job_id})['state'] == 'completed')
        dialog.close()  # its end is told only now
        pump_until(lambda: dialog.closed)
        real(job_id, ended)
        self.closed_leaves_nothing(dialog)

    def test_a_closed_test_search_ends_in_the_engine_and_lets_go_of_the_model(self):
        collection(self.storage.db, 'A', self.config)
        doc = make_document('Reference', 'Reference text for the search.')
        self.storage.db.knowledge.add_knowledge_document(doc)
        self.context.knowledge.build_collection('A', [doc['id']])
        self.drain()
        self.context.directory.load()
        picker = self.present(SourcePicker(self.context, {}, lambda r: None))
        picker.collection_checks['A'][0].set_active(True)
        pump_until(lambda: picker.host_models.model() is not None)
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def hanging(host, model, inputs, cancellable=None, **kwargs):
            entered.set()
            while not release.wait(.05):
                if cancellable is not None and cancellable.is_cancelled():
                    raise ProviderError('Operation stopped')
            return {'embeddings': [[1., 0.]]}
        knowledge = self.context.knowledge
        with provider_patch('embed', side_effect=hanging):
            picker.query.set_text('Reference')
            picker._search()
            pump_until(lambda: entered.is_set() and knowledge._active)
            picker.close()
            pump_until(lambda: picker.closed and not knowledge._active and self.context.services.idle)
            self.assertFalse(release.is_set())  # let go of while the host still had not answered

    def test_a_second_press_while_a_round_trip_is_pending_is_ignored(self):
        doc = make_document('Reference', 'Reference text for the pickers.')
        self.storage.db.knowledge.add_knowledge_document(doc)
        collection(self.storage.db, 'Picked', self.config)
        self.context.directory.load()
        engine = self.context.engine
        from src.widgets.collection_views import DocumentPicker
        from src.widgets.knowledge_common import IndexDialog
        from src.widgets.source_views import ChunkPicker
        view = KnowledgeView(self.context)
        self.views.append(view)
        shown = []
        with patch.object(view, 'present_dialog', side_effect=shown.append):
            view._delete(document=doc)
            view._delete(document=doc)
            pump_until(lambda: shown and self.context.services.idle)
        self.assertEqual(len(shown), 1)  # Delete: one confirmation
        with patch.object(engine, 'build_collection', return_value={'jobId': 'none'}) as build:
            picker = self.present(DocumentPicker(self.context, 'Picked', lambda: None))
            picker.selected.add(doc['id'])
            picker._add()
            picker._add()
            pump_until(lambda: build.called and self.context.services.idle)
            self.assertEqual(build.call_count, 1)  # Add of DocumentPicker
            del shown[:]
            from src.widgets import knowledge_view
            made, places, real = [], [], knowledge_view.button
            with patch.object(view, 'present_dialog', side_effect=shown.append), \
                    patch.object(knowledge_view, 'button', side_effect=lambda text, done: made.append(done) or real(text, done)), \
                    patch.object(knowledge_view, 'CollectionDestination',
                                 side_effect=lambda *args: places.append(CollectionDestination(*args)) or places[-1]):
                view.assign_document(doc)
            shown[0].present(self.window)
            self.dialogs.append(shown[0])
            places[0].refresh('Picked')
            made[-1]()  # Add, twice
            made[-1]()
            pump_until(lambda: build.call_count >= 2 and self.context.services.idle)
        self.assertEqual(build.call_count, 2)  # Add of Add to Collection: one more
        with patch.object(engine, 'read_vector', return_value={'values': [1.0, 0.0]}) as vector:
            chunks = self.present(ChunkPicker(self.context, {'id': 'none', 'title': 'Reference'}))
            chunks._vector({'id': 'chunk'})
            chunks._vector({'id': 'chunk'})
            pump_until(lambda: vector.called and self.context.services.idle)
        self.assertEqual(vector.call_count, 1)  # Inspect vector
        with patch.object(engine, 'create_index', return_value={'jobId': 'none'}) as create:
            creator = self.present(IndexDialog(self.context, doc, lambda: None))
            pump_until(lambda: creator.host_models.model() is not None)
            creator._start(lambda: None)
            creator._start(lambda: None)
            pump_until(lambda: create.called and self.context.services.idle)
        self.assertEqual(create.call_count, 1)  # Create of the index dialog

    def test_an_index_dialog_whose_configuration_is_gone_opens_with_its_sizes(self):
        doc = make_document('Reference', 'Reference text.')
        from src.widgets.knowledge_common import IndexDialog
        creator = self.present(IndexDialog(self.context, doc, lambda: None,
                                           defaults={'config_id': 'gone', 'chunk_size': 900, 'overlap': 90}))
        self.assertEqual((creator.size.get_value(), creator.overlap.get_value()), (900, 90))

    def test_a_destination_stops_waiting_for_a_collection_that_never_appears(self):
        dialog = self.present(TextImportDialog(self.context))
        listeners = len(self.context.directory._listeners['knowledge'])
        from src.widgets import collection_views
        with patch.object(collection_views, 'CREATED_SECONDS', 1):
            dialog.destination._created('never-made')
            self.assertEqual(len(self.context.directory._listeners['knowledge']), listeners + 1)
            pump_until(lambda: len(self.context.directory._listeners['knowledge']) == listeners, timeout=5)

    def test_import_reuses_vectors_and_deleted_destination_does_not_save(self):
        collection(self.storage.db, 'A', self.config)
        collection(self.storage.db, 'B', self.config)
        doc = make_document('Original', 'Content shared by two collections')
        self.context.knowledge.import_document(doc, 'A')
        self.drain()
        indexes = self.storage.db.knowledge.knowledge_indexes()
        self.context.knowledge.import_document(make_document('Duplicate', doc['text']), 'B')
        self.drain()
        self.assertEqual(len(self.storage.db.knowledge.knowledge_documents()), 1)
        self.assertEqual(self.storage.db.knowledge.knowledge_indexes(), indexes)
        self.assertEqual(next(c for c in self.storage.db.knowledge.knowledge_collections() if c['id'] == 'B')['ready'], 1)
        self.storage.db.knowledge.delete_knowledge_collection('B')
        job = self.context.knowledge.import_document(make_document('New', 'Different unsaved content'), 'B')
        self.drain()
        self.assertIn('deleted', job['error'])
        self.assertEqual(len(self.storage.db.knowledge.knowledge_documents()), 1)
        self.assertIsNone(self.storage.writer.error)

    def test_failed_preparation_preserves_source_and_membership(self):
        collection(self.storage.db, 'Failures', self.config)
        with provider_patch('embed', side_effect=ProviderError('Embedding server unavailable')):
            self.context.knowledge.import_document(make_document('Saved source', 'Retry this document after reconnecting.'), 'Failures')
            self.drain()
        members = self.storage.db.knowledge.collection_documents('Failures')
        self.assertEqual(len(members), 1)
        self.assertEqual(members[0]['status'], 'failed')
        self.context.knowledge.build_collection('Failures')
        self.drain()
        self.assertEqual(next(c for c in self.storage.db.knowledge.knowledge_collections() if c['id'] == 'Failures')['ready'], 1)

    def test_first_collection_selects_configuration_and_keeps_focused_rows(self):
        collection(self.storage.db, 'A', self.config)
        other = new_config(TAG['name'], TAG['digest'], 'custom', query_prefix='Find: ')
        collection(self.storage.db, 'B', other)
        picker = self.present(SourcePicker(self.context, {}, lambda r: None))
        a = picker.collection_checks['A'][0]
        b = picker.collection_checks['B'][0]
        self.assertTrue(a.get_sensitive())
        self.assertTrue(b.get_sensitive())
        b.set_active(True)
        self.assertEqual(picker.config()['id'], other['id'])
        self.assertIs(picker.collection_checks['B'][0], b)
        self.assertFalse(a.get_sensitive())
        self.assertIn('different embedding', a.get_child().get_text())
        b.set_active(False)
        self.assertTrue(a.get_sensitive())
        a.set_active(True)
        pump_until(lambda: picker.host_models.model() is not None)
        self.assertEqual(picker.current_options()['collection_ids'], ['A'])
        self.assertFalse(picker.settings_expander.get_expanded())

    def test_chat_settings_keep_layout_and_validate_fields_inline(self):
        tab = ChatTab(self.context, None)  # a new chat: nothing is sent, so no engine is asked
        self.tabs.append(tab)
        self.window.set_content(tab)
        tab.advanced.set_expanded(True)
        panel = tab.options_panel
        pump_until(lambda: panel.get_mapped() and self.context.services.idle and not tab.chat_input.capabilities_loading)
        end = time.monotonic() + .15
        pump_until(lambda: time.monotonic() >= end)
        height = tab.timeline.get_height()
        panel.open_settings()
        pump_until(lambda: panel._settings_dialog.get_mapped())
        self.assertEqual(tab.timeline.get_height(), height)
        panel.temperature_entry.set_text('wrong')
        panel._settings_done()
        self.assertIsNotNone(panel._settings_dialog)
        self.assertTrue(panel.field_errors['temperature_entry'].get_visible())
        panel.temperature_entry.set_text('0.4')
        panel.keep_alive_dropdown.set_selected(5)
        panel.keep_alive_entry.set_text('42')
        panel._settings_done()
        pump_until(lambda: panel._settings_dialog is None)
        panel.open_settings()
        self.assertEqual(panel.get_options_from_ui()['temperature'], .4)
        self.assertEqual(panel.get_keep_alive(), 42)
        self.assertEqual(tab.chat_input.send_button.get_icon_name(), 'system-search-symbolic')

    def test_host_editor_has_persistent_labels_and_disables_invalid_save(self):
        dialog = self.present(HostEditDialog(host_types()))
        self.assertFalse(dialog.get_response_enabled('save'))
        dialog.name_entry.set_text('Local')
        dialog.hostname_entry.set_text('ftp://localhost')
        self.assertFalse(dialog.get_response_enabled('save'))
        self.assertTrue(dialog.validation_error.get_visible())
        dialog.hostname_entry.set_text('http://localhost:11434')
        self.assertTrue(dialog.get_response_enabled('save'))


# With no database connection (`window_modes`): the library's views reach it through the engine's calls alone.
NO_DATABASE = {'UsabilityTests': (
    'test_destination_creation_and_all_imports_share_selected_collection',
    'test_file_queue_reviews_one_at_a_time_and_recovers_from_bad_file')}
NO_DATABASE_EXCLUDED: dict = {}
window_modes.no_database(globals(), NO_DATABASE, NO_DATABASE_EXCLUDED)
