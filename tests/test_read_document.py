"""`read_document` (`tools.documents`, WP-362): the store's piece of a document, its search of a title and its paged list
of a collection; the tool under a profile of the person's own and under `mcp`, where only the shared collections are
seen; an agent that goes from a search's hit to the text around it; an image document shown to a model that sees; and an
outside client of Tureen's MCP server, in both forms. Every kind of answer of it and of `search_collection` is held to
the tool's output schema (WP-364), read as JSON Schema 2020-12 and as draft-07. The library is a temporary one, its
embedding host patched; no model or outside service is called."""
import base64
import json
import re
import unittest
import uuid
from unittest.mock import patch

from jsonschema import Draft7Validator, Draft202012Validator, ValidationError

import test_agent_loop as loop_tests
import test_mcp_server as mcp_tests
import test_tureen_tools as product_tests
from provider_fixture import provider_patch
from src.engine import records as rec
from src.knowledge import passage
from src.mcp import server as mcp_server
from src.settings_registry import MCP_COLLECTIONS
from src.tools import Caller, ToolContext, shared, tureen
from src.tools.types import CARRIED, RESULT_BYTES
from test_chat_run import call, done, piece
from tool_kit import Cancel

PNG = product_tests.PNG
TAG = product_tests.TAG
# Characters of one, two, three and four bytes, a letter with a combining mark, and a family joined by joiners.
MIXED = 'aé漢𝔘e\u0301👩\u200d👩\u200d👧 '
AT = re.compile(r'read_document (\{[^}]*\})')


def document(text, title='Report', pages=(), **fields):
    return {'id': str(uuid.uuid4()), 'title': title, 'filename': 'report.txt', 'text': text, 'pages': list(pages),
            'content_hash': str(uuid.uuid4()), 'file_hash': None, 'created_at': 10.0, **fields}


def paged(*texts):
    """A PDF's text and pages, as an import makes them (`knowledge.extract_document`)."""
    whole, pages = '', []
    for number, text in enumerate(texts, 1):
        pages.append({'page': number, 'start': len(whole), 'end': len(whole) + len(text)})
        whole += text + '\n\n'
    return whole, pages


def picture(title='Chart', caption='', data=PNG):
    return document(caption, title, media_type='image/png',
                    media={'mime': 'image/png', 'data': data, 'width': 40, 'height': 30})


def fits(value, schema):
    """Raise `ValidationError` unless `value`, as JSON carries it, fits `schema` in both of the drafts clients read."""
    value = json.loads(json.dumps(value, allow_nan=False))
    for draft in (Draft202012Validator, Draft7Validator):
        draft.check_schema(schema)
        draft(schema).validate(value)


WEB = {'source_url': 'https://example.org/a', 'final_url': 'https://example.org/b', 'fetched_at': 1.0,
       'content_type': 'text/html', 'selector': '', 'extractor': 'x', 'edited': 0}


def hit(text='Words.', **fields):
    """A hit as the store's search gives one."""
    return {'id': 'c', 'index_id': 'i', 'document_id': 'd', 'title': 'Doc', 'ordinal': 0, 'start': 0, 'end': len(text),
            'pages': [1, 2], 'score': 0.5, 'text': text, 'truncated': False, **fields}


# What a search finds, by the case's name; None where no passage meets it.
FOUND = {'hits': [hit(), hit(pages=[], score=1)], 'none': None, 'told': [hit('words ' * 4000), hit()],
         'web': [hit(web_source=WEB, truncated=True)],
         'image': [hit('A caption.', media={'type': 'image/png', 'document_id': 'd'})]}


def searching(hits):
    """The library's search finding `hits`."""
    return patch.object(tureen, 'search', **({'return_value': {'hits': hits}} if hits is not None else
                                             {'side_effect': tureen.NothingFound('None.')}))


class Library:
    """Documents put in a case's library, and its collections."""

    @property
    def knowledge(self):
        return self.db.knowledge

    def add(self, made, *collection_ids):
        for collection_id in collection_ids:
            self.knowledge.import_collection_document(made, collection_id)
        if not collection_ids:
            self.knowledge.add_knowledge_document(made)
        return made['id']

    def of_each_kind(self, collection, empty) -> dict:
        """A call of `read_document` for each kind of its answers, by name; `empty` is a collection of no documents."""
        whole, pages = paged('One', 'Two', 'Three')
        made = document('From the web.', 'Page')
        self.knowledge.save_web_document(made, WEB, collection)
        for each in self.knowledge.collection_documents(empty):
            self.knowledge.remove_collection_document(empty, each['id'])
        return {'text': {'document': self.add(document('Words of it.'), collection)}, 'web': {'document': made['id']},
                'pages': {'document': self.add(document(whole, 'Paged', pages), collection), 'pages': '2-3'},
                'empty': {'document': self.add(document('', 'Empty'), collection)},
                'image': {'document': self.add(picture(caption='Sales rise.'), collection)},
                'list': {'collection': collection}, 'empty list': {'collection': empty}}

    def share(self, *collection_ids):
        self.engine.set_setting({'key': MCP_COLLECTIONS, 'value': list(collection_ids)})


class StoreTests(Library, product_tests.TureenCase):
    def test_a_piece_is_cut_by_characters_as_python_cuts_them(self):
        text = MIXED * 50
        made = self.add(document(text))
        for start, count in ((0, 7), (3, 1), (len(MIXED) * 20 + 5, 90), (len(text) - 3, 3), (len(text) - 3, 90),
                             (len(text), 5), (len(text) + 9, 5), (10 ** 30, 5), (0, 0)):
            with self.subTest(start=start, count=count):
                piece = self.knowledge.document_piece(made, count, start)
                self.assertEqual((piece['text'], piece['start']), (text[start:start + count], start))
                self.assertEqual((piece['characters'], piece['title'], piece['pages'], piece['media_type'],
                                  piece['web_source']), (len(text), 'Report', [], None, None))
        self.assertIsNone(self.knowledge.document_piece('none', 5))

    def test_a_piece_from_a_page_and_of_a_text_with_a_nul_in_it(self):
        text, pages = paged('One 𝔘', 'Two\x00 é', 'Three')
        made = self.add(document(text, pages=pages))
        self.assertEqual([self.knowledge.document_piece(made, 6, page=number)['text'] for number in (1, 2, 3, 4)],
                         [text[p['start']:p['start'] + 6] for p in pages] + [''])
        self.assertEqual(self.knowledge.document_piece(made, 90, 2)['text'], text[2:])
        self.assertEqual(self.knowledge.document_piece(made, 1)['characters'], len(text))

    def test_a_title_is_looked_for_in_the_collections_given_alone_and_a_list_is_paged(self):
        other = product_tests.add_collection(self.runtime.context.storage, 'Papers')
        first = self.add(document('a', ' Straße ', created_at=1.0), self.collection)
        second = self.add(document('b', 'STRASSE', created_at=2.0), other)
        self.add(document('c', 'Strasse'))  # in no collection
        titled = self.knowledge.documents_titled
        self.assertEqual(titled('strasse ', [self.collection, other], 9), [second, first])
        self.assertEqual(titled('strasse', [self.collection, other], 1), [second])
        self.assertEqual(titled('strasse', [self.collection], 9), [first])
        self.assertEqual((titled('strasse', [], 9), titled('stras', [other], 9)), ([], []))
        more = [self.add(document('x', f'T{number}', pages=paged(*'xy')[1], created_at=float(number)), other)
                for number in range(3, 8)]
        seen = [self.knowledge.document_page(scope=other, limit=2, offset=offset) for offset in (1, 3, 5, 7)]
        self.assertEqual([[row['id'] for row in rows] for rows in seen],
                         [[more[4], more[3]], [more[2], more[1]], [more[0], second], []])
        self.assertEqual((seen[0][0]['page_count'], seen[2][1]['page_count']), (2, 0))


class Reading(Library, product_tests.TureenCase):
    profile = 'tab'

    def ctx(self, **fields):
        return ToolContext(profile=self.profile, **fields)

    def read(self, ctx=None, cancel=None, **arguments):
        return self.product('read_document').run(arguments, ctx or self.ctx(), cancel)

    def refused(self, **arguments):
        made = self.read(**arguments)
        self.assertIsNotNone(made.error, made.summary)
        self.assertEqual((made.summary, made.structured, made.artifact), ('', None, None))
        return made.error

    def to_the_end(self, ctx, **arguments):
        """The pieces of a document read on from where each note says, and each result."""
        pieces, results = [], []
        while True:
            made = self.read(ctx, **arguments)
            self.assertIsNone(made.error)
            results.append(made)
            pieces.append(made.content[0]['text'])
            self.assertEqual(made.structured['end'] - made.structured['offset'], len(pieces[-1]))
            self.assertIn(pieces[-1], made.summary)
            onward = AT.search(made.summary.rsplit('\n\n[', 1)[-1])
            self.assertEqual(bool(onward), made.structured['more'])
            if onward is None:
                return pieces, results
            arguments = json.loads(onward[1])
            self.assertLess(len(results), 2000)


class ReadTests(Reading):
    def test_a_long_document_is_read_to_its_end_with_no_character_lost_or_given_twice(self):
        for text in (MIXED * 1500, ''.join(f'line {number} é\n' for number in range(1200)), 'x' * 9000):
            made = self.add(document(text), self.collection)
            for most in (1024, 2048, 16384):
                with self.subTest(text=text[:8], most=most):
                    ctx = self.ctx(result_bytes=most)
                    with patch.object(self.knowledge, 'knowledge_document', side_effect=AssertionError('read whole')):
                        pieces, results = self.to_the_end(ctx, document=made)
                    self.assertEqual(''.join(pieces), text)
                    self.assertGreater(len(results), 1 if most < 9000 else 0)
                    for each in results:
                        given = each.summary + '\n' + json.dumps(each.structured, ensure_ascii=False, separators=(',', ':'))
                        # What a model reads, the object counted; at the smallest a page keeps a quarter for its text.
                        self.assertLessEqual(len(given.encode('utf-8')), most + (300 if most == 1024 else 0))
                    if text.startswith('line'):
                        self.assertTrue(all(each.endswith('\n') for each in pieces))

    def test_a_page_says_where_it_stands_and_quotes_the_text_as_a_passage(self):
        source = {'source_url': 'https://example.org/a', 'final_url': 'https://example.org/b', 'fetched_at': 1.0,
                  'content_type': 'text/html', 'selector': '', 'extractor': 'x', 'edited': 0}
        made = document('The sky is blue.\nThe sea too.', 'Colours')
        self.knowledge.save_web_document(made, source, self.collection)
        found = self.read(document=made['id'], offset=4, limit=6)
        follow = 'read_document ' + json.dumps({'document': made['id'], 'offset': 10})
        quoted = passage(1, {'title': 'Colours', 'text': 'sky is', 'web_source': source})
        self.assertIn('URL: https://example.org/b\n', quoted)
        self.assertEqual(found.summary, 'Colours — characters 4 to 10 of 29, in the collection Notes:\n\n' + quoted
                         + f'\n\n[More follows: {follow} goes on from there.]')
        self.assertEqual(found.structured, {
            'kind': 'text', 'document': {'id': made['id'], 'title': 'Colours', 'characters': 29, 'pages': 0},
            'collection': {'id': self.collection, 'name': 'Notes'}, 'offset': 4, 'end': 10, 'pages': [], 'more': True,
            'url': 'https://example.org/b'})
        self.assertTrue(self.read(document=made['id']).summary.startswith('Colours — all 29 characters, in the collection'))
        self.assertTrue(self.read(document=made['id'], offset=20).summary.endswith('\n\n[That is the end of the document.]'))
        self.assertEqual(self.refused(document=made['id'], offset=29), 'Colours has 29 characters; offset 29 is past its end.')

    def test_pages_are_those_pages(self):
        texts = [f'Page {number} text 𝔘.\n' + 'word ' * 30 for number in range(1, 7)]
        whole, pages = paged(*texts)
        made = self.add(document(whole, pages=pages), self.collection)
        found = self.read(document=made, pages='3-5')
        self.assertEqual(found.content[0]['text'], '\n\n'.join(texts[2:5]))
        self.assertEqual((found.structured['pages'], found.structured['more']), ([3, 4, 5], True))
        self.assertIn(', pages 3-5, in the collection Notes', found.summary)
        self.assertIn('[That is the end of page 5. The document goes on: read_document ', found.summary)
        self.assertEqual(self.read(document=made, pages=' 2 ').content[0]['text'], texts[1])
        # The last page's goes to the document's end.
        last = self.read(document=made, pages='6')
        self.assertEqual((last.content[0]['text'], last.structured['more']), (texts[5] + '\n\n', False))
        # Past what one result holds, it ends where it must and says where to go on.
        cut = self.read(self.ctx(result_bytes=1024), document=made, pages='2-6')
        self.assertIn('[More of pages 2-6 follows: read_document ', cut.summary)
        self.assertEqual(cut.content[0]['text'], whole[pages[1]['start']:cut.structured['end']])
        for asked, said in (('7', 'Report has 6 pages, so page 7 cannot be read.'),
                            ('5-9', 'Report has 6 pages, so pages 5-9 cannot be read.'),
                            ('5-3', 'counting from 1. Report has 6 pages.'), ('0', 'Report has 6 pages.'),
                            ('all', 'Report has 6 pages.')):
            with self.subTest(pages=asked):
                self.assertTrue(self.refused(document=made, pages=asked).endswith(said))
        plain = self.add(document('No pages here.', 'Plain'), self.collection)
        for asked in ('1', 'x'):
            self.assertIn('Plain has no pages: read it by offset, a character to begin at.',
                          self.refused(document=plain, pages=asked))

    def test_a_page_and_a_document_with_no_text_say_so_and_store_nothing(self):
        whole, pages = paged('One', '', 'Three', '')
        made = self.add(document(whole, pages=pages), self.collection)
        kept = []
        ctx = self.ctx(store_artifact=lambda *args, **kwargs: kept.append(args) or 'text#1')
        for number in ('2', '4'):
            found = self.read(ctx, document=made, pages=number)
            self.assertIn(f'(Page {number}: no text.)', found.summary)
        self.assertIn('(It holds no text.)', self.read(ctx, document=self.add(document('', 'Empty'), self.collection)).summary)
        self.assertEqual(kept, [])

    def test_calls_that_name_too_little_or_too_much_are_refused(self):
        self.assertIn('Give document', self.refused())
        self.assertIn('a list of a collection\'s documents takes offset and limit', self.refused(collection='Notes', pages='1'))
        for more in ({'offset': 0}, {'limit': 5}):
            self.assertEqual(self.refused(document='Reference', pages='1', **more),
                             'Give pages, or offset and limit, not both.')

    def test_by_title_in_every_collection_or_in_one(self):
        other = product_tests.add_collection(self.runtime.context.storage, 'Papers')
        one, two = self.add(document('one', 'Twin'), self.collection), self.add(document('two', 'twin '), other)
        only = self.add(document('only', 'Only one'), other, self.collection)
        said = self.refused(document='TWIN')
        self.assertTrue(said.startswith('More than one document is named TWIN. Name one by its id: '))
        self.assertIn(f'{one} (Notes)', said)
        self.assertIn(f'{two} (Papers)', said)
        self.assertEqual(self.read(document='twin', collection='papers').content[0]['text'], 'two')
        found = self.read(document=' only ONE ')
        self.assertEqual((found.structured['document']['id'], found.structured['collection']['name']), (only, 'Notes'))
        self.assertEqual(self.read(document=only, collection='Papers').structured['collection']['name'], 'Papers')
        self.assertIn('There is no document Nobody in the collections you can read.', self.refused(document='Nobody'))
        self.assertEqual(self.refused(document='twin', collection='Nowhere'),
                         'There is no collection named Nowhere. The collections are: Notes, Papers.')
        for number in range(25):
            self.add(document(str(number), 'Many'), self.collection)
        said = self.refused(document='many')
        self.assertEqual((said.count('(Notes)'), said[-1]), (20, '…'))

    def test_the_piece_is_stored_and_a_later_call_puts_it_in(self):
        made, session = self.add(document('0123456789'), self.collection), str(uuid.uuid4())
        task = self.in_session('read_document', {'document': made, 'offset': 2, 'limit': 5}, session)
        result = self.result(task)
        self.assertEqual(result['artifact'], 'text#1')
        self.assertIn(', stored as text#1:\n\n', result['text'])
        self.assertEqual(result['text'].count('23456'), 1)
        self.in_session('kit_tags', {'tags': ['{{text#1}}']}, session)
        self.assertEqual(self.kit['kit_tags'].calls, [{'tags': ['23456']}])

    def test_an_image_document_is_its_image_and_its_caption(self):
        made, kept = self.add(picture(caption='Sales rise.'), self.collection), []

        def store(kind, **what):
            kept.append((kind, what))
            return 'image#1'
        for caller, shown in ((Caller('a41d', 'one', True), True), (Caller('a41d', 'one', None), True),
                              (Caller('a41d', 'blind', False), False), (None, True)):
            with self.subTest(caller=caller):
                kept.clear()
                found = self.read(self.ctx(store_artifact=store, caller=caller), document=made)
                self.assertEqual(kept, [('image', {'data': PNG, 'media_type': 'image/png'})])
                self.assertEqual([part['type'] for part in found.content], ['image'] if shown else [])
                self.assertEqual('The model blind cannot see images' in found.summary, not shown)
                self.assertEqual(found.facts, None if shown else {'shown': False})
                self.assertTrue(found.summary.startswith('Chart — an image of 40 by 30 pixels, in the collection Notes, '
                                                         'stored as image#1.'))
                self.assertTrue(found.summary.endswith('[S1] Image: Chart\nSales rise.'))
                self.assertEqual(found.structured, {
                    'kind': 'image', 'document': {'id': made, 'title': 'Chart', 'characters': 11, 'pages': 0},
                    'collection': {'id': self.collection, 'name': 'Notes'}, 'caption': 'Sales rise.', 'width': 40, 'height': 30})
        self.assertIn('has no pages', self.refused(document=made, pages='1'))
        self.assertTrue(self.read(document=self.add(picture('Bare'), self.collection)).summary.endswith('It has no caption.'))
        # A long caption goes on by its offset.
        long = self.add(picture('Long', 'c' * 20000), self.collection)
        found = self.read(document=long)
        follow = json.loads(AT.search(found.summary)[1])
        self.assertEqual(follow, {'document': long, 'offset': len(found.structured['caption'])})
        self.assertLessEqual(len(found.summary) + len(json.dumps(found.structured)), RESULT_BYTES)
        self.assertGreater(len(self.read(**follow).structured['caption']), 5000)

    def test_a_list_is_paged_and_fits(self):
        whole, pages = paged('One', 'Two')
        self.add(document(whole, 'Paged', pages, created_at=1.0), self.collection)
        shown = self.add(picture(caption='abc'), self.collection)
        made = self.read(collection=self.collection, offset=1)
        reference = self.knowledge.collection_documents(self.collection)[-1]['id']
        self.assertEqual(made.structured, {
            'kind': 'documents', 'collection': {'id': self.collection, 'name': 'Notes'}, 'count': 3, 'offset': 1, 'listed': 2,
            'documents': [{'id': shown, 'title': 'Chart', 'characters': 3, 'pages': 0, 'image': True},
                          {'id': self.knowledge.documents_titled('Paged', [self.collection], 1)[0], 'title': 'Paged',
                           'characters': len(whole), 'pages': 2}]})
        self.assertEqual(self.read(collection='notes').structured['documents'][0]['id'], reference)
        self.assertEqual(self.refused(collection='Notes', offset=3), 'The collection Notes has 3 documents; offset 3 is past '
                                                                     'its end.')
        for number in range(300):
            self.add(document('x', f'Title {number} ' + 'w' * 60, created_at=100.0 + number), self.collection)
        seen, arguments = [], {'collection': 'Notes'}
        while arguments:
            found = self.read(**arguments)
            self.assertLessEqual(len(json.dumps(found.structured, separators=(',', ':'))), RESULT_BYTES * 3 // 4)
            seen += [each['id'] for each in found.structured['documents']]
            onward = AT.search(found.summary)
            arguments = json.loads(onward[1]) if onward else None
        self.assertEqual((len(seen), len(set(seen))), (303, 303))
        self.assertTrue(self.read(collection='Notes', limit=4).summary.startswith(
            '4 of 303 documents in the collection Notes, the newest first, from 0. read_document {'))
        for each in self.knowledge.collection_documents(self.collection):
            self.knowledge.remove_collection_document(self.collection, each['id'])
        self.assertEqual(self.read(collection='Notes').summary, 'The collection Notes has no documents.')

    def test_a_stopped_call_says_so_and_stores_nothing(self):
        made, cancel, kept = self.add(document('text'), self.collection), Cancel(), []
        ctx = self.ctx(store_artifact=lambda *args, **kwargs: kept.append(args) or 'text#1')
        cancel.cancel()
        for arguments in ({'document': made}, {'collection': 'Notes'}):
            self.assertEqual(self.read(ctx, cancel, **arguments).error, 'The reading was stopped.')
        # Stopped while the store is read.
        late = Cancel()
        kept_piece = self.knowledge.document_piece

        def slow(*args, **kwargs):
            late.cancel()
            return kept_piece(*args, **kwargs)
        with patch.object(self.knowledge, 'document_piece', slow):
            self.assertEqual(self.read(ctx, late, document=made).error, 'The reading was stopped.')
        self.assertEqual(kept, [])

    def test_a_hit_has_its_offset_and_its_passage_is_the_text_it_was(self):
        with provider_patch('list_models', return_value=[TAG]), \
                provider_patch('embed', return_value={'embeddings': [[1, 0]]}):
            result = self.result(self.in_session('search_collection', {'collection': 'Notes', 'query': 'Beta?'}))
        hits, text = result['structured']['hits'], product_tests.TEXT
        self.assertEqual([hit['offset'] for hit in hits], [0, len(text) // 2])
        for number, hit in enumerate(hits, 1):
            self.assertEqual(self.read(document=hit['document_id'], offset=hit['offset'],
                                       limit=len(hit['text'])).structured['offset'], hit['offset'])
            self.assertEqual(passage(number, hit), f'[S{number}] Reference\n{hit["text"]}')


class SchemaTests(Reading):
    """What the two tools give, held to their output schemas, as it is and with what the server adds."""

    def held(self, name, made, stored):
        schema = self.product(name).output_schema
        self.assertIsNone(made.error)
        self.assertNotIn(CARRIED, made.structured)
        fits(made.structured, schema)
        sent = mcp_server._structured({'structured': made.structured, 'artifact': made.artifact}, [made.summary])
        self.assertEqual(sent[CARRIED], {'note': made.summary, **({'handle': made.artifact} if stored else {})})
        fits(sent, schema)

    def test_every_kind_of_search_fits(self):
        ctx = self.ctx(store_artifact=lambda kind, **what: f'{kind}#1', result_bytes=4096)
        for case, hits in FOUND.items():
            with self.subTest(case=case), searching(hits):
                made = self.product('search_collection').run({'collection': 'Notes', 'query': 'x'}, ctx, None)
                self.assertEqual((len(made.structured['hits']), made.told), (len(hits or ()), case == 'told'))
                self.held('search_collection', made, hits is not None)

    def test_every_kind_of_reading_fits(self):
        ctx = self.ctx(store_artifact=lambda kind, **what: f'{kind}#1')
        empty = product_tests.add_collection(self.runtime.context.storage, 'Bare')
        for case, arguments in self.of_each_kind(self.collection, empty).items():
            with self.subTest(case=case):
                made = self.read(ctx, **arguments)
                self.assertEqual('url' in made.structured, case == 'web')
                self.held('read_document', made, case in ('text', 'web', 'pages', 'image'))

    def test_what_neither_gives_does_not_fit(self):
        reads, finds = self.product('read_document').output_schema, self.product('search_collection').output_schema
        page = self.read(document='Reference').structured
        listed = self.read(collection='Notes').structured
        good = tureen._hit(hit())
        for schema, wrong in (
                (reads, {**page, 'kind': 'image'}), (reads, {**page, 'kind': 'other'}), (reads, {**page, 'text': 'x'}),
                (reads, {**page, 'pages': ['1']}), (reads, {**page, 'more': None}), (reads, {**listed, 'end': 1}),
                (reads, {key: value for key, value in page.items() if key != 'end'}),
                (reads, {**page, CARRIED: {'more': 'x'}}), (reads, {**page, CARRIED: {'handle': 1}}),
                (finds, {}), (finds, {'hits': [], 'count': 0}), (finds, {'hits': [{**good, 'score': '1'}]}),
                (finds, {'hits': [{**good, 'web_source': WEB}]}), (finds, {'hits': [], CARRIED: {'note': None}})):
            for draft in (Draft202012Validator, Draft7Validator):
                with self.subTest(wrong=str(wrong)[:80], draft=draft.__name__), self.assertRaises(ValidationError):
                    draft(schema).validate(wrong)


class OutsideTests(Reading):
    """Under `mcp`: the shared collections alone."""
    profile = 'mcp'

    def setUp(self):
        super().setUp()
        self.secret = product_tests.add_collection(self.runtime.context.storage, 'Secret papers')

    def test_a_document_not_shared_reads_as_one_there_is_not(self):
        shown = self.add(document('Open words.', 'Open'), self.collection)
        hidden = self.add(document('Hidden words.', 'Hidden'), self.secret)
        loose = self.add(document('Loose words.', 'Loose'))
        self.share(self.collection)
        self.assertEqual(self.read(document='open').structured['document']['id'], shown)
        nobody = self.refused(document='nobody')
        self.assertTrue(nobody.startswith('There is no document nobody in the collections you can read. '))
        for named in (hidden, loose, 'Hidden', 'Loose', str(uuid.uuid4())):
            for more in ({}, {'pages': '9'}, {'offset': 999}):
                with self.subTest(named=named, more=more):
                    self.assertEqual(self.refused(document=named, **more), nobody.replace('nobody', named))
        # A list, and a title in a collection, of one not shared: `search_collection`'s own words.
        for named in ('Secret papers', self.secret):
            said = f'There is no collection named {named}. The collections are: Notes.'
            self.assertEqual((self.refused(collection=named), self.refused(collection=named, document=shown)), (said, said))
        self.share()
        self.assertEqual(self.refused(document='nobody'), nobody)
        self.assertEqual(self.refused(collection='Notes'), f'There is no collection named Notes. {shared.NONE_SHARED}')

    def test_a_document_in_two_collections_names_the_shared_one_alone(self):
        both = self.add(document('0123456789' * 9, 'Both'), self.collection, self.secret)
        self.add(document('other', 'Both'), self.secret)  # its twin is not seen, so the title names one
        self.share(self.secret)
        twins = self.refused(document='Both')
        self.assertNotIn('Notes', twins)
        self.share(self.collection)
        found = self.read(document='Both', limit=5)
        self.assertEqual(found.structured['collection'], {'id': self.collection, 'name': 'Notes'})
        self.assertNotIn('Secret', found.summary + json.dumps(found.structured))
        self.assertNotIn(self.secret, found.summary + json.dumps(found.structured))
        # Taken back between two reads of one document.
        self.share()
        self.assertIn(f'There is no document {both} in', self.refused(**json.loads(AT.search(found.summary)[1])))


class AgentTests(Library, loop_tests.AgentCase):
    def setUp(self):
        super().setUp()
        self.collection = product_tests.add_collection(self.runtime.context.storage)

    def test_an_agent_goes_from_a_hit_to_the_text_around_it(self):
        with provider_patch('embed', return_value={'embeddings': [[0, 1]]}), \
                patch('src.knowledge_service.KnowledgeService.retrieve') as retrieve:
            held, = self.knowledge.collection_documents(self.collection)
            retrieve.return_value = {'hits': [{'title': 'Reference', 'text': 'Beta', 'score': 0.9, 'pages': [1],
                                               'document_id': held['id'], 'start': 18, 'end': 22}]}
            self.script += [loop_tests.answering(piece(calls=[call('search_collection', collection='Notes', query='Beta?')]),
                                                 done())]

            def reading(*args, **kwargs):
                hit, = json.loads(self.given()[-1]['content'].split('\n', 1)[1])['hits']
                return loop_tests.answering(piece(calls=[call('read_document', document=hit['document_id'],
                                                              offset=hit['offset'])]), done())(*args, **kwargs)
            self.script += [reading, loop_tests.answering(piece('Read.'), done())]
            task = self.sent(loop_tests.send_params('Look.', loop_tests.TARGET))
            task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(self.ended(task['id']), [('search_collection', 'ok', None), ('read_document', 'ok', None)])
        self.assertIn('[S1] Reference\nBeta reference.\n\n[That is the end of the document.]', self.given()[-1]['content'])
        self.assertIn('read_document', [tool['function']['name'] for tool in self.calls[0]['tools']])  # by default

    def test_a_list_of_tools_that_does_not_name_it_does_not_get_it(self):
        self.run_agent([piece('Hi.'), done()], tools=['search_collection'])
        self.assertEqual([tool['function']['name'] for tool in self.calls[0]['tools']], ['search_collection'])

    def test_a_model_that_sees_is_shown_the_image_after_the_result(self):
        self.add(picture(caption='Sales rise.'), self.collection)
        self.run_agent([piece(calls=[call('read_document', document='Chart')]), done()], [piece('I see.'), done()])
        self.assertEqual(self.given()[-1], {'role': 'user', 'content': 'The image image#1, from read_document.',
                                            'images': [base64.b64encode(PNG).decode('ascii')]})
        # A text it reads is no image.
        self.run_agent([piece(calls=[call('read_document', document='Reference')]), done()], [piece('Read.'), done()])
        self.assertEqual(self.given()[-1]['role'], 'tool')

    def test_a_model_that_does_not_see_is_given_the_caption_and_no_image_then_or_later(self):
        self.add(picture(caption='Sales rise.'), self.collection)
        listed = self.context.services.catalog.models.side_effect
        catalog = patch.object(self.context.services.catalog, 'models', side_effect=lambda connection, cancel=None,
                               refresh=False: [*listed(connection, cancel, refresh),
                                               ('seeless', {'capabilities': ['completion', 'tools']})])
        catalog.start()
        self.addCleanup(catalog.stop)
        task = self.run_agent([piece(calls=[call('read_document', document='Chart')]), done()], [piece('Read.'), done()],
                              target=rec.target(loop_tests.TARGET['hostId'], 'seeless'))
        self.assertEqual(self.ended(task['id']), [('read_document', 'ok', None)])
        last = self.given()[-1]
        self.assertEqual(last['role'], 'tool')
        self.assertIn('stored as image#1. The model seeless cannot see images, so it is not shown: only its caption is '
                      'given.\n\n[S1] Image: Chart\nSales rise.', last['content'])
        self.assertIsNotNone(self.db.artifacts.find(task['contextId'], 'image#1'))
        # No image was left out of the request, and the reply's end does not say that one was.
        self.assertNotIn('historyImagesOmitted', json.dumps([event for _s, event in self.stored(task['id'])]))
        # Nor is a later turn's model that sees given what this call did not show.
        self.run_agent([piece('Fine.'), done()], prompt='And now?', context_id=task['contextId'])
        for asked in self.calls[-2:]:
            self.assertFalse(any('images' in message or 'from read_document.' in message['content']
                                 for message in asked['messages']))


class ServerTests(Library, mcp_tests.McpCase):
    """An outside client, in the first form."""

    def setUp(self):
        super().setUp()
        self.collection = product_tests.add_collection(self.runtime.context.storage)
        self.share(self.collection)

    def test_a_client_reads_a_document_and_an_image_inline_or_as_a_link(self):
        client = self.client()
        listed = {tool['name']: tool for tool in client.result('tools/list')['tools']}
        self.assertEqual(listed['read_document']['annotations'], {'readOnlyHint': True})
        result = client.tool('read_document', {'document': 'Reference'})['result']
        self.assertFalse(result['isError'], result)
        self.assertEqual(len(result['content']), 1)
        self.assertEqual(result['content'][0]['text'].count(product_tests.TEXT), 1)
        # A client that gives its model the object alone has the text in the note, and the handle.
        self.assertIn(product_tests.TEXT, result['structuredContent']['_tureen']['note'])
        self.assertEqual((result['structuredContent']['kind'], result['structuredContent']['_tureen']['handle']),
                         ('text', 'text#1'))
        large = mcp_tests.padded(mcp_server.INLINE_MOST + 1)
        for title, data, kind in (('Small', PNG, 'image'), ('Large', large, 'resource_link')):
            with self.subTest(title=title):
                self.add(picture(title, 'Words.', data), self.collection)
                result = client.tool('read_document', {'document': title})['result']
                self.assertEqual([part['type'] for part in result['content']], ['text', kind])
                self.assertEqual(result['structuredContent']['caption'], 'Words.')
        self.assertEqual(base64.b64decode(client.result('resources/read', {'uri': result['content'][1]['uri']})
                                          ['contents'][0]['blob']), large)

    def test_each_answer_fits_the_schema_the_client_is_given_and_names_what_was_stored(self):
        empty = product_tests.add_collection(self.runtime.context.storage, 'Bare')
        self.share(self.collection, empty)
        client = self.client()
        schemas = {tool['name']: tool['outputSchema'] for tool in client.result('tools/list')['tools']
                   if tool['name'] in ('search_collection', 'read_document')}
        self.assertEqual(schemas, {name: self.runtime.context.tools.get(name).output_schema for name in schemas})
        self.assertEqual(len(schemas), 2)

        def held(name, arguments, kind):
            result = client.tool(name, arguments)['result']
            self.assertFalse(result['isError'], result)
            made = result['structuredContent']
            fits(made, schemas[name])
            self.assertTrue(made[CARRIED]['note'])
            self.assertEqual('handle' in made[CARRIED], kind is not None)
            if kind is not None:
                stored = self.db.artifacts.find(self.newest()['session_id'], made[CARRIED]['handle'])
                data = self.db.artifacts.read(stored['id'])
                if kind == 'image':
                    self.assertEqual(data, PNG)
                elif kind == 'text':
                    self.assertIn(data.decode(), made[CARRIED]['note'])
                else:
                    self.assertEqual(json.loads(data), {'hits': made['hits']})
            return made
        for case, hits in FOUND.items():
            with self.subTest(search=case), searching(hits):
                made = held('search_collection', {'collection': 'Notes', 'query': 'x'},
                            None if hits is None else 'passages')
                self.assertEqual(len(made['hits']), len(hits or ()))
        kinds = {'text': 'text', 'web': 'text', 'pages': 'text', 'image': 'image'}
        for case, arguments in self.of_each_kind(self.collection, empty).items():
            with self.subTest(reading=case):
                held('read_document', arguments, kinds.get(case))
        # What a tool refuses has no object, and is marked an error.
        for name, arguments in (('search_collection', {'collection': 'Nowhere', 'query': 'x'}),
                                ('read_document', {'document': 'Nobody'})):
            with self.subTest(refused=name):
                result = client.tool(name, arguments)['result']
                self.assertEqual((result['isError'], 'structuredContent' in result), (True, False))


class SecondFormServerTests(mcp_tests.SecondForm, ServerTests):
    pass


if __name__ == '__main__':
    unittest.main()
