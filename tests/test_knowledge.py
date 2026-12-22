import copy
import io
import tempfile
import json
import sqlite3
import threading
import time
import unittest
from unittest.mock import patch

from gi.repository import Gdk, Gio
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject


import window_modes
from src.providers import OllamaProvider, ProviderError, RequestCancelled

from engine_kind import result_of, stored_result
from legacy_schema import database_at
from provider_fixture import LIMITED, provider_patch
from src.providers.registry import PROVIDERS
from src.database import DatabaseManager
from src.knowledge import DEFAULT_RAG, chunk_text, extract_document, make_document, new_config
from src.vectors import vector_blob
from src.app_context import AppContext
from src.widgets.knowledge_common import IndexDialog
from src.widgets.source_views import ChunkPicker, SourcePicker, SourcesView
from test_transport import Server
import test_ui
from test_ui import pump_until
import store_reads
from host_kit import with_engine


TAG = {'name': 'embed:latest', 'digest': 'digest-one'}


def indexed(storage, id='index', text='Alpha reference.\n\nBeta reference.', vectors=None):
    if not any(h['hostname'] == 'http://embed:11434' for h in storage.get_all_hosts()):
        storage.add_host('Embedding host', 'http://embed:11434')
    document = make_document('Reference ' + id, text, pages=[dict(page=1, start=0, end=len(text))])
    config = new_config(TAG['name'], TAG['digest'])
    storage.db.knowledge.add_knowledge_document(document)
    storage.db.knowledge.add_embedding_config(config)
    index = dict(id=id, document_id=document['id'], config_id=config['id'], host='http://embed:11434', model=TAG['name'],
                 chunk_size=1600, overlap=200, created_at=time.time())
    storage.db.knowledge.begin_knowledge_index(index)
    vectors = vectors or [[1, 0], [0, 1]]
    middle = len(text) // len(vectors)
    storage.db.knowledge.save_embedding_batch(id, config['id'], len(vectors[0]), [
        dict(id=id + str(n), ordinal=n, start=n * middle, end=(n+1)*middle if n+1 < len(vectors) else len(text), vector=vector_blob(v))
        for n, v in enumerate(vectors)])
    storage.db.knowledge.finish_knowledge_index(id, 'complete')
    config = storage.db.knowledge.embedding_config(config['id'])
    options = dict(copy.deepcopy(DEFAULT_RAG), enabled=True, config_id=config['id'], host=index['host'],
                   model=TAG['name'], selection={id: None})
    return document, config, index, options


class KnowledgeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.context = AppContext(self.temp.name)
        with_engine(self.context)
        self.storage = self.context.storage
        self.storage.add_host('Embedding host', 'http://embed:11434')

    def tearDown(self):
        self.context.knowledge.cancel_all()
        pump_until(lambda: self.context.knowledge.idle and self.storage.writer.idle)
        self.context.knowledge.shutdown()
        self.context.shutdown()
        self.temp.cleanup()

    def test_embedding_transport_validates_response_and_cancels(self):
        fixture = Server('json')
        self.addCleanup(fixture.close)
        fixture.server.payload = {'embeddings': [[1., 0.], [0., 1.]], 'model': TAG['name']}
        response = OllamaProvider(fixture.host).embed(TAG['name'], ['one', 'two'], dimensions=2, keep_alive=0)
        self.assertEqual(len(response['embeddings']), 2)
        path, payload = fixture.server.received[-1]
        self.assertEqual(path, '/api/embed')
        self.assertEqual(payload, dict(model=TAG['name'], input=['one', 'two'], dimensions=2, keep_alive=0, truncate=False))
        for vectors in ([], [[1, 0]], [[0, 0], [1, 0]], [[1, 0], [1, 2, 3]], [[float('nan'), 0], [1, 0]], [[True, 1], [1, 0]]):
            fixture.server.payload = {'embeddings': vectors}
            with self.assertRaises(ProviderError):
                OllamaProvider(fixture.host).embed(TAG['name'], ['one', 'two'])
        cancel = Gio.Cancellable()
        cancel.cancel()
        with self.assertRaises(RequestCancelled):
            OllamaProvider(fixture.host).embed(TAG['name'], 'one', cancellable=cancel)
        fixture.server.mode = 'error'
        with self.assertRaisesRegex(ProviderError, 'pull this model'):
            OllamaProvider(fixture.host).embed(TAG['name'], 'one')

    def test_extraction_pdf_pages_unicode_and_rejections(self):
        text = 'Café 🌻\r\nsource'
        doc, notices = extract_document('source.py', text.encode())
        self.assertEqual(doc['text'], 'Café 🌻\nsource')
        self.assertEqual(notices, [])
        writer = PdfWriter()
        page = writer.add_blank_page(300, 300)
        font = DictionaryObject({NameObject('/Type'): NameObject('/Font'), NameObject('/Subtype'): NameObject('/Type1'), NameObject('/BaseFont'): NameObject('/Helvetica')})
        page[NameObject('/Resources')] = DictionaryObject({NameObject('/Font'): DictionaryObject({NameObject('/F1'): writer._add_object(font)})})
        content = DecodedStreamObject()
        content.set_data(b'BT /F1 12 Tf 30 250 Td (A searchable PDF sentence.) Tj ET')
        page[NameObject('/Contents')] = writer._add_object(content)
        writer.add_blank_page(300, 300)
        output = io.BytesIO()
        writer.write(output)
        doc, notices = extract_document('reference.pdf', output.getvalue())
        self.assertIn('searchable PDF', doc['text'])
        self.assertEqual([p['page'] for p in doc['pages']], [1, 2])
        self.assertEqual(len(notices), 1)
        writer.encrypt('secret')
        output = io.BytesIO()
        writer.write(output)
        with self.assertRaisesRegex(ValueError, 'Password'):
            extract_document('encrypted.pdf', output.getvalue())
        for raw in (b'\x00binary', b'\xff', b'   '):
            with self.assertRaises(ValueError):
                extract_document('bad.txt', raw)

    def test_chunks_preserve_coverage_offsets_and_overlap(self):
        text = ('First paragraph with Unicode 🌻.\n\nSecond paragraph.\n' * 70) + 'tail'
        chunks = list(chunk_text(text, 160, 20))
        covered = set()
        for chunk in chunks:
            self.assertEqual(chunk['text'], text[chunk['start']:chunk['end']])
            self.assertLessEqual(len(chunk['text']), 160)
            covered.update(range(chunk['start'], chunk['end']))
        self.assertEqual(covered, set(range(len(text))))
        self.assertTrue(all(a['end'] - b['start'] == 20 for a, b in zip(chunks, chunks[1:])))
        with self.assertRaises(ValueError):
            list(chunk_text(text, 160, 160))

    def test_ranking_selection_isolation_budget_and_missing_sources(self):
        document, config, index, options = indexed(self.storage)
        indexed(self.storage, 'other', 'Another document, not selected.', [[1, 0]])
        def search(selection, **kwargs):
            return self.storage.db.knowledge.search_knowledge(config['id'], selection, [1, 0], **kwargs)
        hits = search(options['selection'])
        self.assertEqual(hits[0]['id'], 'index0')
        self.assertEqual(len(hits), 2)
        self.assertTrue(all(h['document_id'] == document['id'] for h in hits))
        self.assertEqual(search({'index': ['index1']})[0]['id'], 'index1')
        self.assertEqual(search(options['selection'], minimum=.9)[0]['id'], 'index0')
        short = search(options['selection'], budget=5)
        self.assertEqual(short[0]['text'], document['text'][:5])
        self.assertTrue(short[0]['truncated'])
        self.assertEqual(short[0]['pages'], [1])
        self.assertEqual(search({'index': ['index1']}, minimum=.9), [])
        for selection in ({}, {'index': ['deleted']}, {'index': []}, {'missing': None}):
            with self.assertRaises(ValueError):
                search(selection)
        with self.assertRaises(ValueError):
            self.storage.db.knowledge.search_knowledge('different-config', options['selection'], [1, 0])
        self.storage.db.knowledge.finish_knowledge_index('index', 'failed')
        with self.assertRaises(ValueError):
            search(options['selection'])

    def test_model_changes_and_snapshot_survive_cleanup(self):
        doc, config, index, options = indexed(self.storage)
        with provider_patch('list_models', return_value=[TAG]), provider_patch('embed', return_value={'embeddings': [[1, 0]]}):
            snapshot = self.context.knowledge.retrieve(options, 'Question', Gio.Cancellable())
        with provider_patch('list_models', return_value=[dict(TAG, digest='changed')]), provider_patch('embed') as embed:
            with self.assertRaisesRegex(ValueError, 'changed'):
                self.context.knowledge.retrieve(options, 'Question', Gio.Cancellable())
            embed.assert_not_called()
        with provider_patch('list_models', side_effect=[[TAG], [dict(TAG, digest='changed')]]), provider_patch('embed', return_value={'embeddings': [[1, 0]]}):
            with self.assertRaisesRegex(ValueError, 'changed'):
                self.context.knowledge.retrieve(options, 'Question', Gio.Cancellable())
        answered = stored_result(self.temp.name, snapshot)
        self.assertEqual(self.storage.db.knowledge.model_embedding_usage(TAG['digest'])['vectors'], 2)
        self.storage.db.knowledge.delete_model_embeddings(TAG['digest'])
        self.assertIsNotNone(self.storage.db.knowledge.knowledge_document(doc['id']))
        self.assertEqual(self.storage.db.knowledge.knowledge_indexes(), [])
        self.storage.db.knowledge.delete_knowledge_document(doc['id'])
        self.assertEqual(result_of(self.storage.db, answered), snapshot)

    def test_index_queue_splits_oversized_input_and_retries_interruption(self):
        document = make_document('Long', 'searchable source ' * 80)
        self.storage.db.knowledge.add_knowledge_document(document)
        config = new_config(TAG['name'], TAG['digest'], 'nomic')
        seen = []
        def embed(host, model, input, **kwargs):
            inputs = [input] if isinstance(input, str) else input
            seen.extend(inputs)
            if any(len(t) > 400 for t in inputs):
                raise ProviderError('input length exceeds context length')
            return {'embeddings': [[1, 0] for t in inputs]}
        with provider_patch('list_models', return_value=[TAG]), provider_patch('embed', side_effect=embed):
            job = self.context.knowledge.create_index(document['id'], 'http://embed:11434', TAG['name'], config)
            pump_until(lambda: job['done'] and self.storage.writer.idle, timeout=8)
        self.assertIsNone(job['error'])
        index = self.storage.db.knowledge.knowledge_indexes()[0]
        self.assertEqual(index['status'], 'complete')
        self.assertGreater(index['chunks'], 1)
        self.assertTrue(all(t.startswith('search_document: ') for t in seen))
        started, release = threading.Event(), threading.Event()
        def stalled(*args, **kwargs):
            started.set()
            release.wait(3)
            if kwargs['cancellable'].is_cancelled():
                raise RequestCancelled('stopped')
            return {'embeddings': [[1, 0]]}
        with provider_patch('list_models', return_value=[TAG]), provider_patch('embed', side_effect=stalled):
            second = self.context.knowledge.create_index(document['id'], 'http://embed:11434', TAG['name'], config)
            pump_until(started.is_set)
            host = next(h for h in self.storage.get_all_hosts() if h['hostname'] == 'http://embed:11434')
            self.assertTrue(self.context.knowledge.busy(host, TAG['name']))
            self.assertTrue(self.context.knowledge.busy(dict(host, hostname='http://embed:11434/'), 'embed'))
            # A host of another type at the same address is not held up by the job, whether or not it embeds.
            with patch.dict(PROVIDERS, LIMITED):
                for kind in ('limited', 'openai'):
                    self.assertFalse(self.context.knowledge.busy(dict(host, provider=kind), TAG['name']))
            second['cancel'].cancel()
            release.set()
            pump_until(lambda: second['done'] and self.storage.writer.idle)
        interrupted = next(i for i in self.storage.db.knowledge.knowledge_indexes() if i['id'] == second['index_id'])
        self.assertEqual(interrupted['status'], 'interrupted')
        self.assertEqual(next(i for i in self.storage.db.knowledge.knowledge_indexes() if i['id'] == index['id'])['status'], 'complete')
        with provider_patch('list_models', return_value=[TAG]), provider_patch('embed', side_effect=embed):
            retry = self.context.knowledge.create_index(document['id'], interrupted['host'], TAG['name'], config, index_id=interrupted['id'])
            pump_until(lambda: retry['done'] and self.storage.writer.idle, timeout=8)
        self.assertIsNone(retry['error'])
        self.assertEqual(len(self.storage.db.knowledge.knowledge_indexes()), 2)

    def test_v5_upgrade_adds_the_knowledge_tables_and_the_backup_keeps_the_chat(self):
        path = self.temp.name + '/v5.db'
        old = database_at(path, 5)
        with old._get_conn() as conn:
            conn.execute("INSERT INTO chats(id,title,created_at,updated_at,model) VALUES ('old','Old',0,0,'chat')")
            conn.execute("INSERT INTO messages(chat_id,role,content,order_index) VALUES ('old','assistant','saved',0)")
            conn.commit()
        old.close()
        migrated = DatabaseManager(path)
        self.addCleanup(migrated.close)
        self.assertEqual(migrated.knowledge.knowledge_documents(), [])
        with migrated._get_conn() as conn:
            self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], 43)
        with sqlite3.connect(migrated.backup_path) as backup:
            self.assertEqual(backup.execute('SELECT content FROM messages').fetchall(), [('saved',)])

    def test_index_write_failure_waits_for_retry_and_digest_change_never_publishes(self):
        document = make_document('Retryable', 'Saved source text for indexing.')
        self.storage.db.knowledge.add_knowledge_document(document)
        config = new_config(TAG['name'], TAG['digest'])
        original = self.storage.db.knowledge.save_embedding_batch
        fail = [True]
        def write(*args):
            if fail[0]:
                raise OSError('disk full')
            return original(*args)
        with provider_patch('list_models', return_value=[TAG]), provider_patch('embed', return_value={'embeddings': [[1, 0]]}) as embed, patch.object(self.storage.db.knowledge, 'save_embedding_batch', side_effect=write):
            job = self.context.knowledge.create_index(document['id'], 'http://embed:11434', TAG['name'], config)
            pump_until(lambda: self.storage.writer.error is not None)
            self.assertFalse(job['done'])
            self.assertEqual(self.storage.db.knowledge.knowledge_indexes()[0]['status'], 'indexing')
            fail[0] = False
            self.storage.writer.retry()
            pump_until(lambda: job['done'] and self.storage.writer.idle)
        self.assertIsNone(job['error'])
        self.assertEqual(embed.call_count, 1)
        self.assertEqual(self.storage.db.knowledge.knowledge_indexes()[0]['chunks'], 1)
        with provider_patch('list_models', side_effect=[[TAG], [dict(TAG, digest='replacement')]]), provider_patch('embed', return_value={'embeddings': [[1, 0]]}):
            changed = self.context.knowledge.create_index(document['id'], 'http://embed:11434', TAG['name'], config)
            pump_until(lambda: changed['done'] and self.storage.writer.idle)
        self.assertIn('changed', changed['error'])
        statuses = {i['id']: i['status'] for i in self.storage.db.knowledge.knowledge_indexes()}
        self.assertEqual(statuses[job['index_id']], 'complete')
        self.assertEqual(statuses[changed['index_id']], 'failed')


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class KnowledgeUITests(unittest.TestCase):
    setUp = test_ui.UITests.setUp
    make_tab = test_ui.UITests.make_tab
    make_window = test_ui.UITests.make_window

    def tearDown(self):
        self.context.knowledge.cancel_all()
        pump_until(lambda: self.context.knowledge.idle)
        self.context.knowledge.shutdown()
        test_ui.UITests.tearDown(self)

    def test_rag_chat_json_tools_and_restored_continuation(self):
        from src.engine import reader as rd
        from src.widgets.chat_view import ChatReplyRow
        doc, config, index, options = indexed(self.storage)
        collection = dict(id='tool-sources', name='Tool sources', config_id=config['id'], host=index['host'],
                          model=index['model'], chunk_size=1600, overlap=200, created_at=0, updated_at=0)
        self.storage.db.knowledge.create_knowledge_collection(collection)
        self.storage.db.knowledge.prepare_collection_indexes(collection['id'], [doc['id']])
        options.update(selection={}, collection_ids=[collection['id']])
        window, tab = self.make_window()
        tab.knowledge_control.load(options)
        tab.knowledge_control.query.set_text('standalone query')
        tab.chat_input.entry.set_text('What about that?')
        tab.options_panel.system_prompt_entry.set_text('My system instructions.')
        tab.options_panel.output_dropdown.set_selected(2)
        tab.options_panel.schema_text = '{"type":"object"}'
        tab.options_panel.tools_text = json.dumps([{'type': 'function', 'function': {
            'name': 'lookup', 'parameters': {'type': 'object', 'properties': {}}}}])
        tab.options_panel.tools_check.set_active(True)
        calls = [{'function': {'name': 'lookup', 'arguments': {}}}]
        payloads = []
        def chat(**kwargs):
            payloads.append(kwargs)
            return iter([{'message': {'tool_calls': calls}, 'done': True}])

        def settled(view):
            pump_until(lambda: view.sending is None and view.request is None and not view.answers.answering
                       and self.runtime.engine.idle and self.storage.writer.idle)
        with provider_patch('list_models', return_value=[TAG]), provider_patch(
                'embed', return_value={'embeddings': [[1, 0]]}) as embed, provider_patch('chat', side_effect=chat):
            tab.chat_input.entry.emit('activate')  # Enter
            settled(tab)
        self.assertEqual(embed.call_args.args[2], 'standalone query')
        self.assertEqual(payloads[0]['host'].url, 'http://localhost:11434')
        self.assertEqual(payloads[0]['format'], {'type': 'object'})
        self.assertTrue(payloads[0]['messages'][0]['content'].startswith('My system instructions.'))
        self.assertIn('<reference_passages>', payloads[0]['messages'][-1]['content'])
        kept = store_reads.export_snapshot(self.storage, tab.session_id)['messages']
        self.assertEqual(kept[0]['content'], 'What about that?')
        self.assertEqual(tab.knowledge_control.query.get_text(), '')
        snapshot = kept[-1]['response_metadata']['retrieval']
        self.assertEqual(snapshot['collections'][0]['id'], collection['id'])
        # A result is kept in the draft; the tab is closed and the sources' document deleted.
        session = tab.session_id
        run, = [reader for reader in rd.SessionReader.fold(self.runtime.engine.run_store.read_session(session)[0])]
        call_id, = [item['id'].rpartition(rd.TOOL_CALL + ':')[2] for item in rd.find_all(run.tree(), rd.TOOL_CALL)
                    if item['fields'].get('origin') != 'engine']
        pump_until(lambda: tab.waiting)

        def round_view(view):
            def found():
                return next((widget.round_view for widget in view.timeline.widgets()
                             if isinstance(widget, ChatReplyRow) and widget.round_view is not None
                             and widget.round_view.continue_button.get_visible()), None)
            pump_until(lambda: found() is not None and found().buttons[0].get_sensitive())
            return found()
        playground = round_view(tab)
        playground.buttons[0].emit('clicked')  # the call's result editor
        playground.dialog.editor.get_buffer().set_text('result')
        playground.dialog.apply_button.emit('clicked')  # its Save
        pump_until(lambda: tab.tool_results == {call_id: 'result'} and self.storage.writer.idle)
        window.close_tab(tab)
        pump_until(lambda: tab._disposed and self.storage.writer.idle)
        self.storage.db.knowledge.delete_knowledge_document(doc['id'])
        restored = window.open_chat_tab(store_reads.conversation_page(self.storage, session))
        self.tabs.append(restored)
        pump_until(lambda: not restored.loading and restored.waiting and self.context.services.idle)
        self.assertEqual(restored.tool_results, {call_id: 'result'})
        with provider_patch('embed') as embed, provider_patch(
                'chat', return_value=iter([{'message': {'content': '{}'}, 'done': True}])) as chat:
            continuing = round_view(restored)
            pump_until(lambda: continuing.continue_button.get_sensitive())
            continuing.continue_button.emit('clicked')  # Continue
            settled(restored)
        embed.assert_not_called()
        self.assertIn('<reference_passages>',
                      next(m['content'] for m in chat.call_args.kwargs['messages'] if m['role'] == 'user'))
        kept = store_reads.export_snapshot(self.storage, session)['messages']
        self.assertEqual(kept[-1]['content'], '{}')
        self.assertEqual(kept[-1]['response_metadata']['validation']['status'], 'valid')

    def test_library_dialogs_select_chunks_validate_hosts_and_search(self):
        doc, config, index, options = indexed(self.storage)
        self.storage.db.knowledge.create_knowledge_collection(dict(id='sources', name='Sources', config_id=config['id'],
            host=index['host'], model=index['model'], chunk_size=1600, overlap=200, created_at=0, updated_at=0))
        self.storage.db.knowledge.prepare_collection_indexes('sources', [doc['id']])
        self.context.directory.load()  # written straight to the store: no notice told the window
        options.update(selection={}, collection_ids=['sources'])
        window, tab = self.make_window()
        with provider_patch('list_models', return_value=[TAG]), provider_patch('show_model', return_value={'capabilities': ['embedding']}):
            picker = SourcePicker(self.context, options, lambda value: None)
            picker.present(window)
            pump_until(lambda: self.context.services.idle)
            current = picker.current_options()
            self.assertEqual(current['selection'], {})
            self.assertEqual(current['collection_ids'], ['sources'])
            index_row = self.storage.db.knowledge.knowledge_indexes()[0]
            selected = []
            chunks = ChunkPicker(self.context, index_row, [], selected.append)
            chunks.present(picker)
            chunks._all(True)
            chunks._apply()
            self.assertEqual(selected, [None])
            picker.query.set_text('Alpha')
            with provider_patch('embed', return_value={'embeddings': [[1, 0]]}):
                picker._search()
                pump_until(lambda: picker.search_button.get_sensitive() and self.context.services.idle)
            self.assertIsInstance(picker.results.get_first_child(), SourcesView)
            picker.host_models.models[0] = dict(TAG, digest='wrong')
            with self.assertRaisesRegex(ValueError, 'digest'):
                picker.current_options()
            picker.close()
            creator = IndexDialog(self.context, doc, lambda: None)
            creator.present(window)
            pump_until(lambda: self.context.services.idle)
            creator.preset.set_selected(1)
            self.assertEqual(creator.query_prefix.get_text(), 'task: search result | query: ')
            creator.host_models.models = [dict(TAG, name='qwen3-embedding:0.6b')]
            creator._model_changed()
            self.assertEqual(creator.preset.get_selected(), 3)
            self.assertEqual(creator.document_prefix.get_text(), '')
            self.assertTrue(creator.query_prefix.get_text().endswith('\nQuery:'))
            # As the command line chooses it (`collections.preset_for`): Google's words for gemini-embedding-2.
            for name, selected, prefix in (('gemini-embedding-2', 1, 'title: none | text: '),
                                           ('gemini-embedding-001', 0, '')):
                creator.host_models.models = [dict(TAG, name=name)]
                creator._model_changed()
                self.assertEqual((creator.preset.get_selected(), creator.document_prefix.get_text()),
                                 (selected, prefix), name)
            creator.overlap.set_value(2000)
            creator._start(lambda: None)
            self.assertTrue(creator.error.get_visible())
            creator.close()

    def test_model_delete_keeps_data_by_default_and_cleans_only_on_success(self):
        from src.model_manager import ModelManagerDialog
        doc, config, index, options = indexed(self.storage)
        self.stack.enter_context(provider_patch('list_models', return_value=[]))
        self.stack.enter_context(patch('src.model_manager.Adw.AlertDialog.close'))
        manager = ModelManagerDialog(self.context)
        dialogs = []

        def confirm():
            # What uses the model is read first, through the engine; then it asks.
            seen = len(dialogs)
            manager.on_model_delete_clicked(None, TAG)
            pump_until(lambda: any(d.get_heading() == 'Delete Model?' for d in dialogs[seen:]))
            return next(d for d in dialogs[seen:] if d.get_heading() == 'Delete Model?')
        with patch('src.model_manager.Adw.AlertDialog.present', lambda d, parent: dialogs.append(d)), provider_patch('delete', return_value=True):
            dialog = confirm()
            self.assertIn('2 vectors', dialog.get_body())
            self.assertFalse(dialog.get_extra_child().get_active())
            dialog.emit('response', 'delete')
            pump_until(lambda: self.context.services.idle and self.storage.writer.idle)
        self.assertEqual(self.storage.db.knowledge.model_embedding_usage(TAG['digest'])['vectors'], 2)
        with patch('src.model_manager.Adw.AlertDialog.present', lambda d, parent: dialogs.append(d)), provider_patch('delete', side_effect=ProviderError('offline')):
            dialog = confirm()
            dialog.get_extra_child().set_active(True)
            dialog.emit('response', 'delete')
            pump_until(lambda: self.context.services.idle and self.storage.writer.idle)
        self.assertEqual(self.storage.db.knowledge.model_embedding_usage(TAG['digest'])['vectors'], 2)
        with patch('src.model_manager.Adw.AlertDialog.present', lambda d, parent: dialogs.append(d)), provider_patch('delete', return_value=True):
            dialog = confirm()
            dialog.get_extra_child().set_active(True)
            dialog.emit('response', 'delete')
            pump_until(lambda: self.context.services.idle and self.storage.writer.idle)
        self.assertEqual(self.storage.db.knowledge.model_embedding_usage(TAG['digest'])['vectors'], 0)
        self.assertIsNotNone(self.storage.db.knowledge.knowledge_document(doc['id']))
        manager.requests.close()


# With no database connection (`window_modes`): the library's views reach it through the engine's calls alone.
NO_DATABASE = {'KnowledgeUITests': ('test_library_dialogs_select_chunks_validate_hosts_and_search',)}
NO_DATABASE_EXCLUDED: dict = {}
window_modes.no_database(globals(), NO_DATABASE, NO_DATABASE_EXCLUDED)
