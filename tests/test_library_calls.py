"""Tureen's own calls on the knowledge library, in both forms of the engine (`engine_modes`): collections made,
renamed and deleted with the notice each change gives; documents and chunks listed in pages to their end while
others are added; an index built, followed, failed and cancelled as a job; a document or index a job works on
refused its deletion; a file's bounds and a page's protections enforced by the call; a preview held, read and let
go; a host that hangs holding up no other host and no session call. Over the socket alone: a change made by one
connection told to another. Embedding hosts are patched (`provider_fixture`); pages come from a listener the test
opens on loopback; no model or outside service is called."""
import os
import shutil
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import engine_modes
import test_engine
from engine_kind import WAIT, until
from provider_fixture import provider_patch
from src import web_import
from src import knowledge_service as knowledge_module
from src.directory import text_params
from src.engine import hosts, imports, library, own
from src.engine.engine import Engine
from src.engine.artifacts import write_whole
from src.engine.calls import EngineService
from src.engine.client import EngineClient
from src.engine.connection import Connection, hello
from src.engine.errors import (ArtifactNotFoundError, HostTimedOutError, InvalidParamsError, KnowledgeBusyError,
                               KnowledgeNotFoundError, KnowledgeRefusedError)
from src.engine.server import Server
from src.knowledge import make_document, new_config
from src.providers import ProviderError, RequestCancelled
from src.runtime import Runtime
from web_fixture import GUIDE, WebServer

HOST = 'http://embed:11434'
TAG = {'name': 'embed:latest', 'digest': 'digest-one'}  # as `test_knowledge`'s, which is not headless
OTHER = 'http://other:11434'


def embedded(host, model, inputs, **kwargs):
    return {'embeddings': [[1., 0.] for _ in ([inputs] if isinstance(inputs, str) else inputs)]}


class LibraryCase(test_engine.EngineCase):
    """A runtime whose embedding host answers as the patches say, with a calls' results checked against their
    schemas as they come."""
    mode = 'in-process'

    def open(self):
        runtime = Runtime(self.folder, kinds=self.kinds.values()).start()
        self.addCleanup(runtime.stop)
        self.engine = runtime.engine
        self.db = runtime.context.storage.db
        self.storage = runtime.context.storage
        self.knowledge = runtime.context.knowledge
        return runtime

    def setUp(self):
        super().setUp()
        self.embedding_host = self.storage.add_host('Embedding host', HOST)
        self.config = new_config(TAG['name'], TAG['digest'])
        for made in (provider_patch('list_models', return_value=[TAG]),
                     provider_patch('show_model', return_value={'capabilities': ['embedding']}),
                     provider_patch('embedding_context', return_value=None),
                     # Every embedding a job asks, also those of the jobs a job starts; a test may nest its own.
                     provider_patch('embed', side_effect=embedded)):
            made.start()
            self.addCleanup(made.stop)

    def call(self, name, params=None):
        method = {value: key for key, value in own.CALLS.items()}[name]
        made = getattr(self.engine, name)(params if params is not None else {})
        own.result(method, made)
        return made

    def ended(self, job_id):
        until(lambda: self.call('get_job', {'id': job_id})['state'] not in ('queued', 'working'), WAIT)
        return self.call('get_job', {'id': job_id})

    def collection(self, name='Manuals', document_ids=()):
        with provider_patch('embed', side_effect=embedded):
            made = self.call('create_collection', {'name': name, 'host': HOST, 'model': TAG['name'],
                                                   'digest': TAG['digest'], 'documentIds': list(document_ids)})
            job = self.ended(made['jobId'])
        self.assertEqual((job['state'], job['result']), ('completed', {'id': made['id']}), job)
        until(lambda: self.knowledge.idle, WAIT)
        return made['id']

    def document(self, title='Guide', text='Alpha passage.\n\nBeta passage.', at=None):
        document = make_document(title, text)
        if at is not None:
            document['created_at'] = at
        self.db.knowledge.add_knowledge_document(document)
        return document


class CollectionCallTests(LibraryCase):
    def test_a_collection_is_made_prepared_renamed_and_deleted_and_each_change_is_told(self):
        told: list = []
        self.engine.listen_changes(told.append)
        doc = self.document()
        collection_id = self.collection(document_ids=[doc['id']])
        listed = self.call('list_collections')
        self.assertEqual([(c['id'], c['name'], c['documents'], c['ready']) for c in listed['collections']],
                         [(collection_id, 'Manuals', 1, 1)])
        self.assertEqual([c['id'] for c in listed['configs']], [self.config['id']])
        found = self.call('get_collection', {'id': collection_id})
        self.assertEqual([(m['id'], m['status'], m['chunks']) for m in found['documents']], [(doc['id'], 'complete', 1)])
        self.assertEqual(self.call('list_collections', {'documentId': doc['id']})['collections'][0]['id'], collection_id)
        until(lambda: any(n['method'] == own.COLLECTIONS_CHANGED for n in told), WAIT)
        del told[:]
        renamed = self.call('update_collection', {'id': collection_id, 'name': 'Handbooks'})
        self.assertEqual(renamed['name'], 'Handbooks')
        until(lambda: any(n['method'] == own.COLLECTIONS_CHANGED for n in told), WAIT)
        with self.assertRaises(KnowledgeNotFoundError):
            self.engine.update_collection({'id': 'none', 'name': 'x'})
        with self.assertRaises(KnowledgeRefusedError):  # the library's own refusal, its message for the view
            self.engine.create_collection({'name': ' ', 'host': HOST, 'model': TAG['name'], 'digest': TAG['digest']})
        self.assertEqual(self.call('remove_from_collection', {'id': collection_id, 'documentId': doc['id']}), {})
        self.assertEqual(self.call('get_collection', {'id': collection_id})['documents'], [])
        self.assertEqual(self.call('delete_collection', {'id': collection_id}), {'deleted': True})
        self.assertEqual(self.call('delete_collection', {'id': collection_id}), {'deleted': False})
        self.assertIsNone(self.call('get_collection', {'id': collection_id}))
        # Its document stays in the library, with its index.
        self.assertEqual(len(self.call('list_indexes', {'documentId': doc['id']})['indexes']), 1)

    def test_a_search_and_a_send_s_check_answer_as_the_library_does(self):
        doc = self.document()
        collection_id = self.collection(document_ids=[doc['id']])
        options = {'enabled': True, 'config_id': self.config['id'], 'host': HOST, 'model': TAG['name'],
                   'collection_ids': [collection_id], 'selection': {}, 'count': 3, 'budget': 4000,
                   'metric': 'cosine', 'minimum': None, 'maximum': None}
        self.assertEqual(self.call('check_sources', {'options': options, 'query': 'Alpha'}), {})
        with self.assertRaisesRegex(KnowledgeRefusedError, 'search query'):
            self.engine.check_sources({'options': options, 'query': ' '})
        with provider_patch('embed', side_effect=embedded):
            snapshot = self.call('search_collections', {'options': options, 'query': 'Alpha'})['snapshot']
        self.assertEqual(snapshot['hits'][0]['document_id'], doc['id'])
        self.assertEqual(snapshot['collections'][0]['id'], collection_id)


class DocumentCallTests(LibraryCase):
    def test_documents_page_to_their_end_once_each_while_others_are_added(self):
        made = [self.document(f'Document {n}', f'Text {n}', at=1000.0 + n)['id'] for n in range(7)]
        found, cursor, pages = [], None, 0
        while True:
            page = self.call('list_documents', {'limit': 3, **({'cursor': cursor} if cursor else {})})
            found += [d['id'] for d in page['documents']]
            pages += 1
            if pages == 1:
                self.document('Newer', 'Newer text', at=5000.0)  # before the first page: never in this listing
            cursor = page.get('nextCursor')
            if cursor is None:
                break
        self.assertEqual(found, list(reversed(made)))
        self.assertEqual(pages, 3)
        self.assertEqual([d['title'] for d in self.call('list_documents', {'query': 'document 3'})['documents']],
                         ['Document 3'])
        with self.assertRaises(InvalidParamsError):
            self.engine.list_documents({'cursor': 'not a cursor'})
        with self.assertRaises(InvalidParamsError):
            self.engine.list_documents({'limit': own.PAGE_MOST + 1})

    def test_a_document_is_read_in_pieces_renamed_and_deleted(self):
        doc = self.document(text='x' * 2500)
        piece = self.call('get_document', {'id': doc['id'], 'length': 1000})
        self.assertEqual((len(piece['text']), piece['characters'], piece['offset']), (1000, 2500, 0))
        rest = self.call('get_document', {'id': doc['id'], 'offset': 2000})
        self.assertEqual(len(rest['text']), 500)
        self.call('update_document', {'id': doc['id'], 'title': 'Renamed'})
        self.assertEqual(self.call('get_document', {'id': doc['id']})['title'], 'Renamed')
        self.assertEqual(self.call('delete_document', {'id': doc['id']}), {'deleted': True})
        self.assertIsNone(self.call('get_document', {'id': doc['id']}))
        self.assertIsNone(self.call('document_media', {'documentId': doc['id']}))

    def test_a_text_is_imported_into_a_collection_by_a_job(self):
        collection_id = self.collection()
        with provider_patch('embed', side_effect=embedded):
            job = self.ended(self.call('import_document', {'text': 'Imported text.', 'title': 'Note',
                                                           'collectionId': collection_id})['jobId'])
        self.assertEqual(job['state'], 'completed', job)
        self.assertEqual(job['about'], {'collectionId': collection_id})
        until(lambda: self.knowledge.idle, WAIT)
        members = self.call('get_collection', {'id': collection_id})['documents']
        self.assertEqual([m['id'] for m in members], [job['result']['id']])
        with self.assertRaises(KnowledgeNotFoundError):
            self.engine.import_document({'text': 'x', 'title': 'Lost', 'collectionId': 'none'})
        with self.assertRaises(InvalidParamsError):  # longer than the library keeps
            self.engine.import_document({'text': 'x' * (own.MOST_TEXT + 1), 'title': 'Long',
                                         'collectionId': collection_id})


class IndexJobTests(LibraryCase):
    def test_an_index_is_a_job_followed_to_its_end_then_its_chunks_and_vectors_read_in_pages(self):
        doc = self.document(text='\n\n'.join(f'Paragraph {n} ' + 'word ' * 30 for n in range(12)))
        told: list = []
        self.engine.listen_changes(told.append)
        with provider_patch('embed', side_effect=embedded):
            job_id = self.call('create_index', {'documentId': doc['id'], 'host': HOST, 'model': TAG['name'],
                                                'digest': TAG['digest'], 'chunkSize': 200, 'overlap': 0})['jobId']
            job = self.ended(job_id)
        self.assertEqual(job['state'], 'completed', job)
        self.assertEqual(job['kind'], 'embedding')
        self.assertIn('indexId', job['about'])
        def progress():
            return [n['params'] for n in told if n['method'] == own.JOB_PROGRESS and n['params']['id'] == job_id]
        until(lambda: any(p['state'] == 'completed' for p in progress()), WAIT)  # told after the job's record
        progress = progress()
        self.assertTrue(any(p['status'] for p in progress), progress)
        self.assertEqual(progress[-1]['state'], 'completed')
        until(lambda: self.knowledge.idle, WAIT)
        index = self.call('list_indexes', {'documentId': doc['id']})['indexes'][0]
        self.assertEqual(index['status'], 'complete')
        chunks, cursor = [], None
        while True:
            page = self.call('list_chunks', {'indexId': index['id'], 'limit': 4, **({'cursor': cursor} if cursor else {})})
            chunks += page['chunks']
            cursor = page.get('nextCursor')
            if cursor is None:
                break
        self.assertEqual([c['ordinal'] for c in chunks], list(range(index['chunks'])))
        self.assertEqual(set(self.call('chunk_ids', {'indexId': index['id']})['ids']), {c['id'] for c in chunks})
        self.assertEqual(self.call('read_vector', {'chunkId': chunks[0]['id']}), {'values': [1.0, 0.0]})
        self.assertIsNone(self.call('read_vector', {'chunkId': 'none'}))
        checked = self.call('check_indexes', {'ids': [index['id']]})['indexes']
        self.assertEqual(checked, [{'id': index['id'], 'state': 'available'}])
        with provider_patch('list_models', return_value=[dict(TAG, digest='another')]):
            checked = self.call('check_indexes', {'ids': [index['id']]})['indexes'][0]
        self.assertEqual(checked['state'], 'changed')

    def test_a_build_that_fails_says_why_and_one_cancelled_ends_cancelled_and_its_index_interrupted(self):
        doc = self.document()
        with provider_patch('embed', side_effect=ProviderError('Embedding server unavailable')):
            failed = self.ended(self.call('create_index', {'documentId': doc['id'], 'host': HOST, 'model': TAG['name'],
                                                           'digest': TAG['digest']})['jobId'])
        self.assertEqual(failed['state'], 'failed')
        self.assertIn('Embedding server unavailable', failed['error'])
        until(lambda: self.knowledge.idle, WAIT)
        index = self.call('list_indexes', {'documentId': doc['id']})['indexes'][0]
        self.assertEqual(index['status'], 'failed')
        entered, release = threading.Event(), threading.Event()

        def held(*args, **kwargs):
            entered.set()
            release.wait(WAIT)
            return embedded(*args, **kwargs)
        with provider_patch('embed', side_effect=held):
            job_id = self.call('build_index', {'id': index['id']})['jobId']
            until(entered.is_set, WAIT)
            # The same build asked again is the one at work.
            self.assertEqual(self.call('build_index', {'id': index['id']}), {'jobId': job_id})
            self.assertFalse(self.engine.idle)
            # A job of the library works on the document and its index: neither may be deleted.
            with self.assertRaises(KnowledgeBusyError):
                self.engine.delete_document({'id': doc['id']})
            with self.assertRaises(KnowledgeBusyError):
                self.engine.delete_index({'id': index['id']})
            self.assertEqual(self.call('cancel_job', {'id': job_id}), {'canceled': True})
            release.set()
            job = self.ended(job_id)
        self.assertEqual(job['state'], 'canceled')
        until(lambda: self.knowledge.idle and self.storage.writer.idle, WAIT)
        self.assertEqual(self.call('list_indexes', {'documentId': doc['id']})['indexes'][0]['status'], 'interrupted')
        self.assertEqual(self.call('delete_index', {'id': index['id']}), {'deleted': True})
        until(lambda: self.engine.idle, WAIT)

    def test_a_queued_build_cancelled_ends_at_once_and_one_build_works_at_a_time(self):
        doc, other = self.document(), self.document('Other', 'Gamma passage.')
        entered, release = threading.Event(), threading.Event()

        def held(*args, **kwargs):
            entered.set()
            release.wait(WAIT)
            return embedded(*args, **kwargs)
        params = {'host': HOST, 'model': TAG['name'], 'digest': TAG['digest']}
        try:
            with provider_patch('embed', side_effect=held):
                first = self.call('create_index', dict(params, documentId=doc['id']))['jobId']
                until(entered.is_set, WAIT)
                second = self.call('create_index', dict(params, documentId=other['id']))['jobId']
                self.assertEqual(self.call('get_job', {'id': second})['state'], 'queued')
                self.call('cancel_job', {'id': second})
                self.assertEqual(self.call('get_job', {'id': second})['state'], 'canceled')
                release.set()
                self.assertEqual(self.ended(first)['state'], 'completed')
        finally:
            release.set()
        until(lambda: self.knowledge.idle and self.storage.writer.idle, WAIT)
        # Cancelled before it began, the build reserved no index.
        self.assertEqual(self.call('list_indexes', {'documentId': other['id']})['indexes'], [])


class ImportCallTests(LibraryCase):
    def test_a_file_crosses_as_an_artifact_is_extracted_held_and_imported_and_its_artifact_removed(self):
        collection_id = self.collection()
        made = write_whole(self.engine, b'# Guide\nFirst useful document.', 'application/octet-stream')
        job = self.ended(self.call('extract_document', {'artifactId': made['artifactId'], 'filename': 'guide.md'})['jobId'])
        self.assertEqual(job['state'], 'completed', job)
        preview = job['result']
        self.assertEqual((preview['title'], preview['characters']), ('guide.md', 30))
        self.assertIsNone(self.db.artifacts.get(made['artifactId']))  # read once, then removed
        read = self.call('read_preview', {'previewId': preview['previewId'], 'length': 7})
        self.assertEqual((read['text'], read['characters']), ('# Guide', 30))
        with provider_patch('embed', side_effect=embedded):
            added = self.ended(self.call('import_document', {'previewId': preview['previewId'],
                                                             'collectionId': collection_id, 'title': 'Renamed'})['jobId'])
        self.assertEqual(added['state'], 'completed', added)
        with self.assertRaises(KnowledgeNotFoundError):  # let go once added
            self.engine.read_preview({'previewId': preview['previewId']})
        until(lambda: self.knowledge.idle, WAIT)
        self.assertEqual(self.call('get_document', {'id': added['result']['id']})['title'], 'Renamed')

    def test_a_file_too_large_or_unreadable_is_refused_and_previews_are_bounded(self):
        made = write_whole(self.engine, b'0123456789', 'application/octet-stream')
        with patch.object(imports, 'MAX_FILE', 5):
            with self.assertRaisesRegex(KnowledgeRefusedError, 'no larger than 50 MiB'):
                self.engine.extract_document({'artifactId': made['artifactId'], 'filename': 'big.txt'})
        self.assertIsNone(self.db.artifacts.get(made['artifactId']))
        with self.assertRaises(ArtifactNotFoundError):
            self.engine.extract_document({'artifactId': made['artifactId'], 'filename': 'big.txt'})
        bad = write_whole(self.engine, b'\xff\xfe\xff', 'application/octet-stream')
        job = self.ended(self.call('extract_document', {'artifactId': bad['artifactId'], 'filename': 'bad.txt'})['jobId'])
        self.assertEqual(job['state'], 'failed')
        self.assertTrue(job['error'])
        self.assertEqual(self.engine._previews, {})  # a failed extraction holds nothing
        with patch.object(imports, 'MOST_PREVIEWS', 1):
            first = write_whole(self.engine, b'One', 'text/plain')
            held = self.ended(self.call('extract_document', {'artifactId': first['artifactId'], 'filename': 'a.txt'})['jobId'])
            second = write_whole(self.engine, b'Two', 'text/plain')
            with self.assertRaisesRegex(KnowledgeRefusedError, 'waiting for review'):
                self.engine.extract_document({'artifactId': second['artifactId'], 'filename': 'b.txt'})
            self.assertEqual(self.call('discard_preview', {'previewId': held['result']['previewId']}), {'discarded': True})
            self.assertEqual(self.call('discard_preview', {'previewId': held['result']['previewId']}), {'discarded': False})

    def test_a_page_is_fetched_held_extracted_again_and_saved_into_a_collection(self):
        collection_id = self.collection()
        fixture = WebServer()
        self.addCleanup(fixture.close)
        job = self.ended(self.call('fetch_document', {'url': fixture.host + '/guide'})['jobId'])
        self.assertEqual(job['state'], 'completed', job)
        preview = job['result']
        self.assertEqual((preview['contentType'], preview['size']), ('text/html', len(GUIDE.encode())))
        again = self.ended(self.call('fetch_document', {'previewId': preview['previewId'], 'selector': 'no-such'})['jobId'])
        self.assertTrue(again['result']['error'])  # the page is kept, to be extracted again
        again = self.ended(self.call('fetch_document', {'previewId': preview['previewId'], 'selector': ''})['jobId'])
        self.assertNotIn('error', again['result'])
        with provider_patch('embed', side_effect=embedded):
            saved = self.ended(self.call('save_web_document', {'previewId': preview['previewId'], 'collectionId': collection_id,
                                                               'title': 'Edited', 'text': 'Reviewed text.'})['jobId'])
        self.assertEqual(saved['state'], 'completed', saved)
        until(lambda: self.knowledge.idle and not self.engine._previews, WAIT)
        document = self.call('get_document', {'id': saved['result']['id']})
        self.assertEqual((document['title'], document['text'], document['webSource']['edited']),
                         ('Edited', 'Reviewed text.', True))
        # Fetched again, the page names the document it would replace.
        job = self.ended(self.call('fetch_document', {'url': fixture.host + '/guide'})['jobId'])
        self.assertEqual(job['result']['expected']['id'], document['id'])

    def test_a_page_s_protections_hold_through_the_call(self):
        fixture = WebServer()
        self.addCleanup(fixture.close)
        for url in ('ftp://127.0.0.1/file', 'file:///etc/passwd', 'http://user:secret@127.0.0.1/', 'http://exa mple/',
                    'http://' + 'a' * 9000):
            with self.subTest(url=url[:40]), self.assertRaises((KnowledgeRefusedError, InvalidParamsError)):
                self.engine.fetch_document({'url': url})
        for path, why in (('/unsafe', 'HTTPS URL'), ('/loop', 'redirect'), ('/error', 'HTTP 403')):
            with self.subTest(path=path):
                job = self.ended(self.call('fetch_document', {'url': fixture.host + path})['jobId'])
                self.assertEqual(job['state'], 'failed')
                self.assertIn(why, job['error'])
        with patch.object(web_import, 'MAX_DOWNLOAD', 100):
            job = self.ended(self.call('fetch_document', {'url': fixture.host + '/guide'})['jobId'])
        self.assertEqual(job['state'], 'failed')
        self.assertIn('50 MiB', job['error'])
        with patch.object(imports, 'HELD_BYTES', web_import.MAX_DOWNLOAD - 1):
            with self.assertRaisesRegex(KnowledgeRefusedError, 'make room'):
                self.engine.fetch_document({'url': fixture.host + '/guide'})
        self.assertEqual(self.engine._previews, {})


class LaneTests(LibraryCase):
    def test_a_host_that_hangs_holds_up_no_other_host_and_no_session_call(self):
        self.storage.add_host('Other host', OTHER)
        doc = self.document()
        first, second = self.collection('First', [doc['id']]), None
        release = threading.Event()

        def embedding(host, model, inputs, **kwargs):
            if host.host_id == self.embedding_host['id']:
                release.wait(WAIT)
            return embedded(host, model, inputs)
        with provider_patch('embed', side_effect=embedded):
            second = self.call('create_collection', {'name': 'Second', 'host': OTHER, 'model': TAG['name'],
                                                     'digest': TAG['digest'], 'documentIds': [doc['id']]})['id']
            until(lambda: self.knowledge.idle, WAIT)
        options = {'enabled': True, 'config_id': self.config['id'], 'model': TAG['name'], 'selection': {}, 'count': 3,
                   'budget': 4000, 'metric': 'cosine', 'minimum': None, 'maximum': None}
        answers: dict = {}
        try:
            with provider_patch('embed', side_effect=embedding), patch.object(library, 'SEARCH_SECONDS', 3.0):
                lanes = self.runtime.context.services.discovery
                asking = [threading.Thread(target=lambda n=n: answers.update({n: self._search(
                    dict(options, host=HOST, collection_ids=[first]))})) for n in range(lanes.count)]
                for thread in asking:
                    thread.start()
                until(lambda: len(lanes._futures) == lanes.count, WAIT)
                found = self.call('search_collections', {'options': dict(options, host=OTHER, collection_ids=[second]),
                                                         'query': 'Alpha'})
                self.call('list_sessions', {})
                self.call('list_collections')
                self.assertEqual(answers, {})  # answered while the hanging host's searches wait
                for thread in asking:
                    thread.join(WAIT)
        finally:
            release.set()
        self.assertTrue(found['snapshot']['hits'])
        self.assertEqual({type(answer) for answer in answers.values()}, {HostTimedOutError})

    def _search(self, options):
        try:
            return self.engine.search_collections({'options': options, 'query': 'Alpha'})
        except HostTimedOutError as exc:
            return exc


def hanging(entered, release):
    """An embedding, or a model's tag, that waits until released or cancelled, as a slow host's would."""
    def answer(host, model, *args, cancellable=None, **kwargs):
        entered.set()
        while not release.wait(.05):
            if cancellable is not None and cancellable.is_cancelled():
                raise RequestCancelled('Operation stopped')
        return embedded(host, model, *args) if args else {'name': model, 'digest': TAG['digest']}
    return answer


class BoundTests(LibraryCase):
    def test_a_queued_import_cancelled_lets_go_of_its_preview_its_room_and_its_file(self):
        fixture = WebServer()
        self.addCleanup(fixture.close)
        stalled = [self.call('fetch_document', {'url': fixture.host + '/stall'})['jobId'] for _ in range(2)]
        until(lambda: all(self.call('get_job', {'id': job})['state'] == 'working' for job in stalled), WAIT)
        made = write_whole(self.engine, b'Queued text', 'text/plain')
        queued = [self.call('fetch_document', {'url': fixture.host + '/guide'})['jobId'],
                  self.call('extract_document', {'artifactId': made['artifactId'], 'filename': 'q.txt'})['jobId']]
        self.assertEqual([self.call('get_job', {'id': job})['state'] for job in queued], ['queued', 'queued'])
        self.assertEqual(len(self.engine._previews), 4)
        for job in queued:  # the third and fourth, behind the import pool's two
            self.call('cancel_job', {'id': job})
        until(lambda: len(self.engine._previews) == 2, WAIT)
        with self.engine._previews_lock:
            self.assertEqual(self.engine._used(), 2 * web_import.MAX_DOWNLOAD)  # the stalled fetches' alone
        self.assertIsNone(self.db.artifacts.get(made['artifactId']))  # the file sent is removed too
        fixture.release.set()
        for job in stalled:
            self.ended(job)

    def test_extracted_text_counts_toward_what_is_held_and_a_refused_file_is_removed(self):
        first = write_whole(self.engine, b'x' * 1000, 'text/plain')
        self.assertEqual(self.ended(self.call('extract_document', {'artifactId': first['artifactId'],
                                                                   'filename': 'a.txt'})['jobId'])['state'], 'completed')
        second = write_whole(self.engine, b'y' * 1000, 'text/plain')
        with patch.object(imports, 'HELD_BYTES', 1999):
            with self.assertRaisesRegex(KnowledgeRefusedError, 'make room'):
                self.engine.extract_document({'artifactId': second['artifactId'], 'filename': 'b.txt'})
        self.assertIsNone(self.db.artifacts.get(second['artifactId']))
        third = write_whole(self.engine, b'z', 'text/plain')
        with patch.object(imports, 'MOST_PREVIEWS', 1):
            with self.assertRaisesRegex(KnowledgeRefusedError, 'waiting for review'):
                self.engine.extract_document({'artifactId': third['artifactId'], 'filename': 'c.txt'})
        self.assertIsNone(self.db.artifacts.get(third['artifactId']))

    def test_previews_waiting_too_long_are_swept_by_the_timer(self):
        made = write_whole(self.engine, b'Waiting text', 'text/plain')
        with patch.object(imports, 'SWEEP_SECONDS', 0.3), patch.object(imports, 'PREVIEW_SECONDS', 0.1):
            self.ended(self.call('extract_document', {'artifactId': made['artifactId'], 'filename': 'w.txt'})['jobId'])
            until(lambda: not self.engine._previews, WAIT)

    def test_a_failed_add_keeps_its_preview_to_be_added_again(self):
        collection_id = self.collection()
        made = write_whole(self.engine, b'Kept until added', 'text/plain')
        preview = self.ended(self.call('extract_document', {'artifactId': made['artifactId'],
                                                            'filename': 'k.txt'})['jobId'])['result']
        params = {'previewId': preview['previewId'], 'collectionId': collection_id}
        with patch.object(self.knowledge.library, 'import_collection_document',
                          side_effect=ValueError('The collection was deleted.')):
            failed = self.ended(self.call('import_document', params)['jobId'])
        self.assertEqual(failed['state'], 'failed')
        self.assertEqual(self.call('read_preview', {'previewId': preview['previewId']})['text'], 'Kept until added')
        added = self.ended(self.call('import_document', params)['jobId'])
        self.assertEqual(added['state'], 'completed', added)
        until(lambda: not self.engine._previews, WAIT)

    def test_an_error_names_no_file_of_the_engine_s(self):
        made = write_whole(self.engine, b'Text', 'text/plain')
        missing = FileNotFoundError(2, 'No such file or directory', '/tmp/tureen-urls-secret/page-1')
        with patch.object(imports, 'extract_document', side_effect=missing):
            job = self.ended(self.call('extract_document', {'artifactId': made['artifactId'], 'filename': 't.txt'})['jobId'])
        self.assertEqual(job['state'], 'failed')
        self.assertIn('No such file or directory', job['error'])
        self.assertNotIn('tureen-urls-secret', job['error'])

    def test_a_long_text_crosses_as_an_artifact_and_bounds_hold(self):
        collection_id = self.collection()
        text = '\U0001F600' * (own.TEXT_PIECE + 10)  # four bytes each: more than a line holds, escaped
        made = write_whole(self.engine, text.encode('utf-8'), 'text/plain')
        job = self.ended(self.call('import_document', {'textArtifactId': made['artifactId'], 'title': 'Long',
                                                       'collectionId': collection_id})['jobId'])
        self.assertEqual(job['state'], 'completed', job)
        self.assertEqual(self.call('get_document', {'id': job['result']['id'], 'length': 1})['characters'], len(text))
        self.assertIsNone(self.db.artifacts.get(made['artifactId']))
        until(lambda: self.knowledge.idle, WAIT)
        self.assertEqual(text_params(self.engine, 'short'), {'text': 'short'})  # as the views send a text
        self.assertEqual(set(text_params(self.engine, 'x' * (own.TEXT_PIECE + 1))), {'textArtifactId'})
        with self.assertRaises(InvalidParamsError):  # a longer text in the call itself
            self.engine.import_document({'text': 'x' * (own.TEXT_PIECE + 1), 'title': 'Long',
                                         'collectionId': collection_id})
        with self.assertRaises(InvalidParamsError):
            self.engine.fetch_document({'url': 'http://127.0.0.1/', 'selector': 'p' * 1001})
        with self.assertRaises(KnowledgeRefusedError):  # a host that is not configured, or not of that type
            self.engine.update_collection({'id': collection_id, 'host': 'http://nowhere:1', 'model': TAG['name'],
                                           'digest': TAG['digest']})
        with self.assertRaises(KnowledgeRefusedError):
            self.engine.update_collection({'id': collection_id, 'host': HOST, 'hostKind': 'openai',
                                           'model': TAG['name'], 'digest': TAG['digest']})

    def test_what_a_crash_left_in_the_engine_s_downloads_is_removed_at_its_start(self):
        folder = os.path.join(os.path.dirname(self.db.db_path), imports.DOWNLOADS)
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, 'page-left'), 'wb') as left:
            left.write(b'left by a crash')
        starting = Engine.__new__(Engine)  # another engine of this data folder, as it starts its imports
        starting.storage = self.storage
        starting._init_imports()
        self.assertFalse(os.path.exists(folder))


class SearchCancelTests(LibraryCase):
    def options(self):
        doc = self.document()
        collection_id = self.collection(document_ids=[doc['id']])
        return {'enabled': True, 'config_id': self.config['id'], 'host': HOST, 'model': TAG['name'],
                'collection_ids': [collection_id], 'selection': {}, 'count': 3, 'budget': 4000,
                'metric': 'cosine', 'minimum': None, 'maximum': None}

    def test_a_search_cancelled_lets_go_of_its_host_and_model_and_the_next_is_answered(self):
        options = self.options()
        answers: dict = {}
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def search(name):
            try:
                answers[name] = self.engine.search_collections({'options': options, 'query': 'Alpha',
                                                                 'searchId': name})
            except KnowledgeRefusedError as exc:
                answers[name] = exc
        with provider_patch('embed', side_effect=hanging(entered, release)), patch.object(hosts, 'HOST_SECONDS', 5.0):
            asking = [threading.Thread(target=search, args=(name,)) for name in ('one', 'two')]  # the lane's two
            for thread in asking:
                thread.start()
                until(entered.is_set, WAIT)
                entered.clear()
            until(lambda: sum(self.knowledge._active.values()) == 2, WAIT)  # each holds the model
            for name in ('one', 'two'):
                self.assertEqual(self.call('cancel_search', {'searchId': name}), {'canceled': True})
            for thread in asking:
                thread.join(WAIT)
            self.assertEqual({type(answer) for answer in answers.values()}, {KnowledgeRefusedError})
            until(lambda: not self.knowledge._active, WAIT)
        found = self.call('search_collections', {'options': options, 'query': 'Alpha', 'searchId': 'three'})
        self.assertTrue(found['snapshot']['hits'])  # answered at once: the lane is free
        # One cancelled before it began ends as it begins; one not at work is not cancelled twice.
        self.assertEqual(self.call('cancel_search', {'searchId': 'early'}), {'canceled': False})
        with self.assertRaisesRegex(KnowledgeRefusedError, 'Operation stopped'):
            self.engine.search_collections({'options': options, 'query': 'Alpha', 'searchId': 'early'})

    def test_a_check_of_indexes_cancelled_ends_at_once(self):
        doc = self.document()
        self.collection(document_ids=[doc['id']])
        index = self.call('list_indexes', {'documentId': doc['id']})['indexes'][0]
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        answers: list = []

        def check():
            try:
                answers.append(self.engine.check_indexes({'ids': [index['id']], 'searchId': 'check'}))
            except KnowledgeRefusedError as exc:
                answers.append(exc)
        with provider_patch('model_tag', side_effect=hanging(entered, release)):
            thread = threading.Thread(target=check)
            thread.start()
            until(entered.is_set, WAIT)
            begun = time.monotonic()
            self.assertEqual(self.call('cancel_search', {'searchId': 'check'}), {'canceled': True})
            thread.join(WAIT)
        self.assertLess(time.monotonic() - begun, 5)
        self.assertIsInstance(answers[0], KnowledgeRefusedError)


class KeptJobTests(LibraryCase):
    def test_an_ended_job_keeps_no_work_and_the_library_keeps_its_last_jobs_alone(self):
        doc = self.document()
        with patch.object(knowledge_module, 'KEPT_JOBS', 1):
            jobs = [self.ended(self.call('create_index', {'documentId': doc['id'], 'host': HOST, 'model': TAG['name'],
                                                          'digest': TAG['digest']})['jobId'])['id'] for _ in range(3)]
            until(lambda: self.knowledge.idle, WAIT)
            self.assertLessEqual(sum(1 for job in self.knowledge.jobs.values() if job['done']), 1)
        for job_id in jobs:
            job = self.runtime.engine._jobs[job_id]
            self.assertEqual((job.work, job.ended), (None, None))

    def test_a_queued_job_on_a_host_with_a_password_uses_its_model(self):
        keyed = self.storage.add_host('Keyed host', 'http://user:secret@embed2:11434')
        doc, other = self.document(), self.document('Other', 'Gamma passage.')
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        with provider_patch('embed', side_effect=hanging(entered, release)):
            first = self.call('create_index', {'documentId': doc['id'], 'host': HOST, 'model': TAG['name'],
                                               'digest': TAG['digest']})['jobId']
            until(entered.is_set, WAIT)
            second = self.call('create_index', {'documentId': other['id'], 'host': 'http://embed2:11434',
                                                'model': TAG['name'], 'digest': TAG['digest']})['jobId']
            self.assertEqual(self.call('get_job', {'id': second})['state'], 'queued')
            row = self.storage.get_host(keyed['id'])
            self.assertIn('secret', row['hostname'])
            self.assertTrue(self.knowledge.busy(row, TAG['name']))  # its model is in use: not to be unloaded
            release.set()
            self.ended(first)
            self.ended(second)
        until(lambda: self.knowledge.idle, WAIT)
        self.assertFalse(self.knowledge.busy(row, TAG['name']))


EXCLUDED: dict = {}
engine_modes.over_socket(globals(), LibraryCase, EXCLUDED)


class TrafficTests(LibraryCase):
    """Over the socket alone: what another connection is told."""

    def client(self, path):
        made = EngineClient(Connection.open(path, hello('test', '0', 'window')))
        self.addCleanup(made.close)
        return made

    def test_a_change_made_by_one_connection_is_told_to_another(self):
        folder = tempfile.mkdtemp(prefix='tl')
        self.addCleanup(shutil.rmtree, folder, True)
        path = os.path.join(folder, 's')
        server = Server(path, EngineService(self.runtime.engine, f'unix:{path}', '0.0-test'),
                        marks=lambda _sock: False).start()
        self.addCleanup(server.stop)
        writer, reader = self.client(path), self.client(path)
        told: list = []
        reader.listen_changes(told.append)
        doc = self.document()
        with provider_patch('embed', side_effect=embedded):
            made = writer.create_collection({'name': 'Shared', 'host': HOST, 'model': TAG['name'],
                                             'digest': TAG['digest'], 'documentIds': [doc['id']]})
            until(lambda: any(n['method'] == own.JOB_PROGRESS and n['params']['state'] == 'completed'
                              for n in told), WAIT)
        until(lambda: any(n['method'] == own.COLLECTIONS_CHANGED for n in told), WAIT)
        self.assertIn(own.JOBS_CHANGED, {n['method'] for n in told})
        del told[:]
        writer.update_collection({'id': made['id'], 'name': 'Renamed'})
        until(lambda: any(n['method'] == own.COLLECTIONS_CHANGED for n in told), WAIT)
        self.assertEqual(reader.list_collections()['collections'][0]['name'], 'Renamed')
        # A preview is its connection's: let go when it closes.
        artifact = write_whole(writer, b'Held text', 'text/plain')
        job = writer.extract_document({'artifactId': artifact['artifactId'], 'filename': 'held.txt'})['jobId']
        until(lambda: reader.get_job({'id': job})['state'] == 'completed', WAIT)
        self.assertEqual(len(self.runtime.engine._previews), 1)
        writer.close()
        until(lambda: not self.runtime.engine._previews, WAIT)

    def server(self):
        folder = tempfile.mkdtemp(prefix='tl')
        self.addCleanup(shutil.rmtree, folder, True)
        path = os.path.join(folder, 's')
        server = Server(path, EngineService(self.runtime.engine, f'unix:{path}', '0.0-test'),
                        marks=lambda _sock: False).start()
        self.addCleanup(server.stop)
        return path

    def test_a_preview_is_its_connection_s_alone_and_one_connection_cannot_hold_them_all(self):
        path = self.server()
        writer, reader = self.client(path), self.client(path)
        script = EngineClient(Connection.open(path, hello('a script', '0', 'command')))
        self.addCleanup(script.close)
        collection_id = self.collection()
        made = write_whole(writer, b'Only the writer reads this', 'text/plain')
        job = writer.extract_document({'artifactId': made['artifactId'], 'filename': 'mine.txt'})['jobId']
        until(lambda: writer.get_job({'id': job})['state'] == 'completed', WAIT)
        preview_id = writer.get_job({'id': job})['result']['previewId']  # another may read the job record
        for call, params in ((reader.read_preview, {}), (reader.document_media, {}),
                             (reader.import_document, {'collectionId': collection_id}),
                             (reader.save_web_document, {'collectionId': collection_id, 'title': 'Taken'}),
                             (reader.fetch_document, {})):
            with self.subTest(call=call.__name__), self.assertRaises(KnowledgeNotFoundError):
                call(dict(params, previewId=preview_id))
        self.assertEqual(reader.discard_preview({'previewId': preview_id}), {'discarded': False})
        self.assertEqual(writer.read_preview({'previewId': preview_id})['text'], 'Only the writer reads this')
        with patch.object(imports, 'OWNER_MOST', 1), patch.object(imports, 'MOST_PREVIEWS', 3), \
                patch.object(imports, 'WINDOW_ROOM', 1):
            for n in range(2):
                held = write_whole(script, b'Script text', 'text/plain')
                if n == 0:
                    script.extract_document({'artifactId': held['artifactId'], 'filename': 's.txt'})
                else:  # one is all a connection that is not the window may hold
                    with self.assertRaisesRegex(KnowledgeRefusedError, 'waiting for review'):
                        script.extract_document({'artifactId': held['artifactId'], 'filename': 's.txt'})
            room = write_whole(writer, b'The window keeps room', 'text/plain')
            writer.extract_document({'artifactId': room['artifactId'], 'filename': 'w.txt'})
        self.assertEqual(len(self.runtime.engine._previews), 3)

    def test_a_closed_connection_s_search_ends_and_lets_go_of_the_model(self):
        path = self.server()
        script = EngineClient(Connection.open(path, hello('a script', '0', 'command')))
        doc = self.document()
        collection_id = self.collection(document_ids=[doc['id']])
        options = {'enabled': True, 'config_id': self.config['id'], 'host': HOST, 'model': TAG['name'],
                   'collection_ids': [collection_id], 'selection': {}, 'count': 3, 'budget': 4000,
                   'metric': 'cosine', 'minimum': None, 'maximum': None}
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def search():
            try:
                script.search_collections({'options': options, 'query': 'Alpha', 'searchId': 'mine'})
            except Exception:  # its connection closed under it
                pass
        with provider_patch('embed', side_effect=hanging(entered, release)):
            thread = threading.Thread(target=search)
            thread.start()
            until(entered.is_set, WAIT)
            self.assertTrue(self.knowledge._active)
            script.close()
            until(lambda: not self.knowledge._active, WAIT)
            thread.join(WAIT)


if __name__ == '__main__':
    unittest.main()
