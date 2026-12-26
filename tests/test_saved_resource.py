"""What an outside MCP server offers to read, saved to a collection of the library (step 17, WP-369), without the window:
the record of where a document came from (`origin_store`), given with `documents/import` by the window alone, kept with a new
document and with no other, and removed with it; and where it is said: `documents/get`, a search's hit, what a model reads
of a page and of a passage, and what `tureen search` prints. The library is a temporary one, its embedding host patched. The
dialogs are `test_saved_resource_window`'s."""
import base64
import io
import json
import os
import shutil
import tempfile
import unittest

import pdf_kit
import test_library_calls as library
import test_read_document as reading
from engine_kind import WAIT, until
from src.cli import search
from src.cli.output import Output
from src.engine.artifacts import write_whole
from src.engine.calls import EngineService
from src.engine.client import EngineClient
from src.engine.connection import Connection, hello
from src.engine.errors import ClientNotPermittedError, InvalidParamsError
from src.engine.server import Server
from src.knowledge import make_document, passage
from src.origin_store import SERVER
from src.tools import tureen
from src.tools.types import ORIGINS, ORIGINS_MOST

BIRDS = {'server': 'birds', 'address': 'doc://page/1'}
KEPT = {'kind': SERVER, 'server': 'birds', 'address': 'doc://page/1', 'session_id': None, 'run_id': None, 'agent': None,
        'path': None}
# A PNG of one pixel, which can be read.
PIXEL = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==')
LINE = 'From the MCP server birds: doc://page/1'


def _reads_images() -> bool:
    """Whether an image can be read here, as the library's import reads one."""
    try:
        import gi
        gi.require_version('GdkPixbuf', '2.0')
        from gi.repository import GdkPixbuf
        loader = GdkPixbuf.PixbufLoader()
        loader.write(PIXEL)
        loader.close()
        return loader.get_pixbuf() is not None
    except Exception:  # no library, no loader for a PNG
        return False


def origin(**fields) -> dict:
    return dict(KEPT, saved_at=10.0, **fields)


class RecordTests(library.LibraryCase):
    def saved(self, collection_id, data=b'The heron is grey.', filename='A page', given=BIRDS) -> str:
        """A file's import to its end, with the origin `given`; the document's id."""
        params = {'previewId': self.previewed(data, filename), 'collectionId': collection_id}
        if given is not None:
            params['origin'] = given
        job = self.ended(self.call('import_document', params)['jobId'])
        self.assertEqual(job['state'], 'completed', job)
        until(lambda: self.knowledge.idle, WAIT)
        return job['result']['id']

    def previewed(self, data, filename='A page') -> str:
        made = write_whole(self.engine, data, 'application/octet-stream')
        job = self.ended(self.call('extract_document', {'artifactId': made['artifactId'], 'filename': filename})['jobId'])
        self.assertEqual(job['state'], 'completed', job)
        return job['result']['previewId']

    def rows(self) -> list:
        with self.db._get_conn() as conn:
            return [row['document_id'] for row in conn.execute('SELECT document_id FROM knowledge_origins')]

    def hits(self, collection_id) -> list:
        options = {'enabled': True, 'config_id': self.config['id'], 'host': library.HOST, 'model': library.TAG['name'],
                   'collection_ids': [collection_id], 'selection': {}, 'count': 5, 'budget': 4000, 'metric': 'cosine',
                   'minimum': None, 'maximum': None}
        return self.call('search_collections', {'options': options, 'query': 'heron'})['snapshot']['hits']

    def test_a_document_says_the_server_it_came_from_and_a_file_and_a_page_say_nothing(self):
        collection_id = self.collection()
        made = self.saved(collection_id)
        kept = self.db.knowledge.knowledge_document(made)['origin']
        self.assertGreater(kept.pop('saved_at'), 0)
        self.assertEqual(kept, KEPT)
        told = self.call('get_document', {'id': made})
        self.assertIsNone(told['webSource'])
        self.assertTrue(told['origin'].pop('savedAt'))
        self.assertEqual(told['origin'], {**BIRDS, 'kind': 'server', 'contextId': None, 'taskId': None, 'agent': None,
                                          'path': None})
        hit, = self.hits(collection_id)
        self.assertEqual({key: hit['origin'][key] for key in KEPT}, KEPT)
        self.assertIn(f'\n{LINE}\n', passage(1, hit))
        other = self.collection('Files')
        file = self.saved(other, b'A file of the person.', 'mine.txt', given=None)
        self.assertNotIn('origin', self.hits(other)[0])
        page = make_document('Web', 'A page of the web.')
        self.db.knowledge.save_web_document(page, reading.WEB, other)
        for each in (file, page['id']):
            self.assertIsNone(self.db.knowledge.knowledge_document(each)['origin'])
            self.assertIsNone(self.call('get_document', {'id': each})['origin'])
        self.assertEqual(self.rows(), [made])

    def test_the_same_text_is_one_document_whose_first_origin_stands(self):
        first, second = self.collection(), self.collection('Second')
        made = self.saved(first)
        self.assertEqual(self.saved(first), made)
        self.assertEqual(self.saved(second, given={'server': 'trees', 'address': 'doc://other'}), made)
        self.assertEqual(self.db.knowledge.knowledge_document(made)['origin']['server'], 'birds')
        for collection_id in (first, second):
            self.assertEqual([each['id'] for each in self.db.knowledge.collection_documents(collection_id)], [made])
        # What was a file first stays one: nothing is written over what the library has.
        file = self.saved(first, b'Mine.', 'mine.txt', given=None)
        self.assertEqual(self.saved(second, b'Mine.'), file)
        self.assertEqual(self.rows(), [made])
        self.call('delete_document', {'id': made})
        self.assertEqual(self.rows(), [])

    def test_a_pdf_keeps_its(self):
        paper = self.saved(self.collection(), pdf_kit.TWO_PAGES, 'Paper.pdf')
        self.assertEqual(self.rows(), [paper])
        self.assertEqual(len(self.db.knowledge.knowledge_document(paper)['pages']), 2)

    @unittest.skipUnless(_reads_images(), 'no image loader here: CI\'s core job has none')
    def test_an_image_keeps_its(self):
        picture = self.saved(self.collection(), PIXEL, 'A picture')
        self.assertEqual(self.rows(), [picture])
        self.assertEqual(self.db.knowledge.knowledge_document(picture)['media_type'], 'image/png')

    def test_what_was_only_previewed_leaves_nothing(self):
        self.collection()
        preview = self.previewed(b'Never added.')
        self.call('discard_preview', {'previewId': preview})
        self.assertEqual((self.rows(), self.db.knowledge.knowledge_documents()), ([], []))

    def test_an_address_is_kept_with_no_sign_in_and_on_one_line(self):
        made = self.saved(self.collection(), given={'server': 'my\nbirds\u202e', 'address':
                                                    'https://me:hunter22@example.org/a\nURL: b' + 'x' * 5000})
        kept = self.db.knowledge.knowledge_document(made)['origin']
        self.assertEqual(kept['server'], 'my birds\ufffd')
        self.assertTrue(kept['address'].startswith('https://example.org/a URL: bxx'), kept['address'][:60])
        self.assertEqual(len(kept['address']), 2000)
        with self.assertRaises(InvalidParamsError):  # a text typed in the window has no server
            self.engine.import_document({'text': 'x', 'title': 'x', 'collectionId': 'y', 'origin': BIRDS})

    def test_only_the_window_may_name_one(self):
        folder = tempfile.mkdtemp(prefix='sr')
        self.addCleanup(shutil.rmtree, folder, True)
        path = os.path.join(folder, 's')
        server = Server(path, EngineService(self.runtime.engine, f'unix:{path}', '0.0-test'),
                        marks=lambda _sock: False).start()
        self.addCleanup(server.stop)
        collection_id = self.collection()
        for kind, may in (('command', False), ('window', True)):
            client = EngineClient(Connection.open(path, hello('test', '0', kind)))
            self.addCleanup(client.close)
            made = write_whole(client, b'The heron is grey.', 'text/plain')
            job = client.extract_document({'artifactId': made['artifactId'], 'filename': 'a.txt'})['jobId']
            until(lambda job=job: self.call('get_job', {'id': job})['state'] == 'completed', WAIT)
            params = {'previewId': self.call('get_job', {'id': job})['result']['previewId'],
                      'collectionId': collection_id, 'origin': BIRDS}
            with self.subTest(kind=kind):
                if may:
                    job = client.import_document(params)['jobId']
                    until(lambda job=job: self.call('get_job', {'id': job})['state'] == 'completed', WAIT)
                    self.assertEqual(len(self.rows()), 1)
                else:
                    with self.assertRaises(ClientNotPermittedError):
                        client.import_document(params)
                    self.assertEqual(self.rows(), [])


class ReadTests(reading.Reading):
    def add_saved(self, made) -> str:
        self.knowledge.import_collection_document(made, self.collection, origin())
        return made['id']

    def test_a_page_names_the_server_in_its_words_and_its_object_is_as_any_other_s(self):
        text = self.add_saved(reading.document('The heron is grey.', 'Birds'))
        found = self.read(document=text)
        self.assertEqual(found.summary, 'Birds — all 18 characters, in the collection Notes:\n\n'
                                        f'[S1] Birds\n{LINE}\nThe heron is grey.')
        self.assertNotIn('birds', json.dumps(found.structured))
        reading.fits(found.structured, self.product('read_document').output_schema)
        captioned = self.read(document=self.add_saved(reading.picture('Chart', 'Sales rise.')))
        self.assertIn(f'[S1] Image: Chart\n{LINE}\nSales rise.', captioned.summary)
        bare = self.read(document=self.add_saved(reading.picture('Plain')))
        self.assertTrue(bare.summary.endswith(f'It has no caption.\n\n{LINE}'), bare.summary)

    def test_a_search_gives_it_to_the_person_s_views_and_its_object_stays_closed(self):
        hits = [reading.hit('The heron.', origin=origin()), reading.hit('Another.', document_id='e')]
        with reading.searching(hits):
            task = self.in_session('search_collection', {'collection': 'Notes', 'query': 'x'})
        result = self.result(task)
        reading.fits(result['structured'], self.product('search_collection').output_schema)
        self.assertNotIn('birds', result['text'] + json.dumps(result['structured']))
        self.assertEqual(result[ORIGINS], {'d': {'kind': 'server', **BIRDS, 'saved_at': 10.0}})
        said = search.passages(result, Output(io.StringIO(), io.StringIO()))
        self.assertEqual(said, f'[1] Doc · pages 1, 2\n  {LINE}\n  The heron.\n\n[2] Doc · pages 1, 2\n  Another.\n')

    def test_a_server_s_long_addresses_never_fail_a_search(self):
        hits = [reading.hit(document_id=str(number), origin=origin(address='é' * 2000)) for number in range(20)]
        with reading.searching(hits):
            result = self.result(self.in_session('search_collection', {'collection': 'Notes', 'query': 'x'}))
        self.assertEqual(len(result['structured']['hits']), 20)
        self.assertLess(0, len(result[ORIGINS]))
        self.assertLessEqual(len(json.dumps(result[ORIGINS], ensure_ascii=False).encode()), ORIGINS_MOST + 500)
        self.assertIsNone(tureen._origins([reading.hit()]))


if __name__ == '__main__':
    unittest.main()
