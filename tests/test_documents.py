"""A PDF attached to a chat (WP-253), with no GTK: its pages counted once, as it is attached or stored, and kept with
its artifact (schema 35); a password and a broken file refused in words; the context's measure counting it by its
pages at each type's figure; the bodies of the two types that read one, from the PDF of two pages measured (WP-242:
`out/anthropic-pdf.json`, `out/google-pdf.json`, the same bytes as `pdf_kit.TWO_PAGES`), each limit said in words; and
every other type never given one. The runs themselves are `test_chat_run.DocumentTests`."""
import base64
import contextlib
import hashlib
import io
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from pdf_kit import BROKEN, HERON, KETTLE, TWO_PAGES, encoded, locked, pdf
from src import chat_run, sent_files
from src.agent import context as contexts
from src.context import estimate_context
from src.database import DatabaseManager
from src.providers import PROVIDERS, AnthropicProvider, GeminiProvider, ProviderError, supports
from src.providers import anthropic, gemini
from src.records import WireOptions
from src.sending import is_document

# The measured file's sha256: the two pages of `a3.py`'s `pdf_bytes`, sent to both hosts (WP-242, WP-253's brief).
MEASURED = '886f3fce294114460a8a0bce0c9815032e0f498d48f891f906eee5ec287474d6'
PNG = base64.b64encode(b'\x89PNG\r\n\x1a\n' + b'\0' * 16).decode()
DOCUMENT = {'data': encoded(), 'pages': 2}
QUESTION = 'What colour is the heron, and how much does the kettle hold? One line.'
NARROW, WIDE = {'max_input_tokens': 200000, 'max_tokens': 64000}, {'max_input_tokens': 1000000, 'max_tokens': 64000}
MARK = {'type': 'ephemeral'}


class PagesTests(unittest.TestCase):
    def test_the_measured_file_is_the_one_made_here_and_its_pages_are_counted(self):
        self.assertEqual(hashlib.sha256(TWO_PAGES).hexdigest(), MEASURED)
        self.assertEqual(sent_files.pdf_pages(TWO_PAGES), 2)
        self.assertEqual(sent_files.pdf_pages(io.BytesIO(pdf(HERON, KETTLE, HERON))), 3)
        self.assertEqual(sent_files.pdf_pages(pdf()), 1)

    def test_a_password_a_broken_file_and_one_that_is_no_pdf_are_refused_in_words(self):
        cases = [(locked(), '“notes.pdf” has a password. Attach a copy without one.',
                  'This PDF has a password. Attach a copy without one.'),
                 (BROKEN, '“notes.pdf” cannot be read as a PDF.', 'This PDF cannot be read.'),
                 (b'\x89PNG\r\n\x1a\n', '“notes.pdf” cannot be read as a PDF.', 'This PDF cannot be read.'),
                 (b'', '“notes.pdf” cannot be read as a PDF.', 'This PDF cannot be read.')]
        for data, named, bare in cases:
            with self.subTest(data=data[:12]):
                with self.assertRaises(ValueError) as raised:
                    sent_files.pdf_pages(data, 'notes.pdf')
                self.assertEqual(str(raised.exception), named)
                with self.assertRaises(ValueError) as raised:
                    sent_files.pdf_pages(data)
                self.assertEqual(str(raised.exception), bare)

    def test_a_pdf_is_known_by_its_first_bytes_as_base64_and_as_a_turn_s_attachment(self):
        self.assertTrue(sent_files.is_pdf(TWO_PAGES))
        self.assertFalse(sent_files.is_pdf(b'\x89PNG'))
        self.assertTrue(is_document(encoded()))
        self.assertTrue(is_document('data:application/pdf;base64,' + encoded()))
        self.assertFalse(is_document(PNG))
        self.assertTrue(is_document(('id', 'application/pdf')))
        self.assertFalse(is_document(('id', 'image/png')))
        self.assertFalse(is_document('not base64 at all'))


class StoredTests(unittest.TestCase):
    """The column of schema 35: a PDF's pages, counted by the store as its file is written, whoever wrote it."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = DatabaseManager(str(Path(folder.name) / 'tureen.db'))
        self.addCleanup(self.db.close)

    def test_a_pdf_s_pages_are_kept_with_it_and_every_other_file_has_none(self):
        store = self.db.artifacts
        cases = [(TWO_PAGES, 'application/pdf', 2), (pdf(), 'application/pdf', 1), (BROKEN, 'application/pdf', None),
                 (locked(), 'application/pdf', None), (TWO_PAGES, 'application/octet-stream', None),
                 (base64.b64decode(PNG), 'image/png', None)]
        for data, media, pages in cases:
            with self.subTest(media=media, pages=pages):
                written = store.write(data, media)
                self.assertEqual(written.pages, pages)
                row = store.add(written)
                self.assertEqual((row['pages'], row['media_type']), (pages, media))
                self.assertEqual(store.get(written.id)['pages'], pages)
                self.assertEqual(store.read(written.id), data)
        with self.db._get_conn() as conn:
            column, = [tuple(row)[1:5] for row in conn.execute('PRAGMA table_info(artifacts)') if row[1] == 'pages']
        self.assertEqual(column, ('pages', 'INTEGER', 0, None))

    def test_a_message_s_attachments_give_their_pages_to_the_next_turn(self):
        runs = self.db.runs
        runs.create_session('s1', 'chat', 'Kept')
        made = [runs.adopt(self.db.artifacts.write(data, media), 's1') for data, media in
                ((TWO_PAGES, 'application/pdf'), (base64.b64decode(PNG), 'image/png'))]
        with self.db._get_conn() as conn:
            from src.run_store import _context_messages
            conn.execute("INSERT INTO runs(id, session_id, ordinal, kind, state, generation, last_sequence, request, "
                         "created_at, updated_at) VALUES ('r1', 's1', 1, 'chat', 'completed', 1, 0, '{}', 0, 0)")
            conn.execute("INSERT INTO messages(uid, session_id, run_id, position, role, content) VALUES "
                         "('m1', 's1', 'r1', 0, 'user', 'Look')")
            conn.executemany('INSERT INTO message_artifacts(message_uid, position, artifact_id) VALUES (?,?,?)',
                             [('m1', place, artifact_id) for place, (artifact_id, _media) in enumerate(made)])
            found, = _context_messages(conn, 's1')
        self.assertEqual(found['artifacts'], [{'id': made[0][0], 'media_type': 'application/pdf', 'pages': 2},
                                              {'id': made[1][0], 'media_type': 'image/png', 'pages': None}])


class MeasureTests(unittest.TestCase):
    """A PDF counted by its pages at the figure its host's type gives, never by its bytes."""

    def test_each_type_s_figure_is_its_own(self):
        self.assertEqual((AnthropicProvider.capabilities.page_tokens, GeminiProvider.capabilities.page_tokens),
                         (1600, 520))
        self.assertEqual((anthropic.PAGE_TOKENS, gemini.PAGE_TOKENS), (1600, 520))
        for kind, cls in PROVIDERS.items():
            with self.subTest(kind=kind):
                self.assertEqual(cls.capabilities.documents, kind in ('anthropic', 'gemini'))
                self.assertEqual(bool(cls.capabilities.page_tokens), kind in ('anthropic', 'gemini'))

    def test_the_agent_s_measure_counts_pages_and_leaves_the_bytes_out(self):
        plain = [{'role': 'user', 'content': QUESTION}]
        with_pdf = [{'role': 'user', 'content': QUESTION, 'documents': [DOCUMENT, {'data': encoded(pdf()), 'pages': 1}]}]
        base = contexts.estimate(plain)
        for figure in (1600, 520, 0):
            with self.subTest(figure=figure):
                self.assertEqual(contexts.estimate(with_pdf, page_tokens=figure), base + 3 * figure)
                self.assertEqual(contexts.measure(with_pdf, None, 10000, page_tokens=figure).used, base + 3 * figure)
        # As the context keeps them, before they are read: by id and pages, one with none counted as one.
        kept = [{'role': 'user', 'content': QUESTION, 'documents': [{'id': 'a', 'pages': 2}, {'id': 'b', 'pages': None}]}]
        self.assertEqual(contexts.pages(kept[0]), 3)

    def test_the_window_s_estimate_counts_pages_in_the_part_they_are_in(self):
        wire = WireOptions()
        latest = {'role': 'user', 'content': 'Which page?', 'documents': [{'pages': 2}]}
        earlier = {'role': 'user', 'content': 'Look', 'documents': [{'id': 'a', 'pages': 3}]}
        reply = {'role': 'assistant', 'content': 'Seen.'}
        made = estimate_context([earlier, reply, latest], wire, page_tokens=520)
        bare = estimate_context([dict(earlier, documents=[]), reply, dict(latest, documents=[])], wire)
        self.assertEqual(made['parts']['prompt'] - bare['parts']['prompt'], 2 * 520)
        self.assertEqual(made['parts']['history'] - bare['parts']['history'], 3 * 520)
        self.assertEqual(estimate_context([latest], wire)['parts'], estimate_context([dict(latest, documents=[])],
                                                                                     wire)['parts'])


def body(messages, entry=NARROW):
    return anthropic.messages_body('claude-haiku-5-5', entry, messages)[0]


class AnthropicTests(unittest.TestCase):
    """A `document` block before the message's text and its images, as the measured request had it."""

    def test_a_document_alone_with_text_and_with_an_image_and_text(self):
        block = {'type': 'document', 'source': {'type': 'base64', 'media_type': 'application/pdf', 'data': encoded()}}
        alone = body([{'role': 'user', 'content': '', 'documents': [DOCUMENT]}])['messages']
        # With no text the document is the message's last block and takes the history's marker (WP-251).
        self.assertEqual(alone, [{'role': 'user', 'content': [dict(block, cache_control=MARK)]}])
        asked = body([{'role': 'user', 'content': QUESTION, 'documents': [DOCUMENT]}])['messages']
        # The measured request's content, with the marker on its text.
        self.assertEqual(asked, [{'role': 'user', 'content': [
            block, {'type': 'text', 'text': QUESTION, 'cache_control': MARK}]}])
        both = body([{'role': 'user', 'content': QUESTION, 'images': [PNG], 'documents': [DOCUMENT]}])['messages']
        self.assertEqual([part['type'] for part in both[0]['content']], ['document', 'text', 'image'])
        self.assertEqual(both[0]['content'][0], block)

    def test_across_two_turns_the_document_stays_with_its_own_message(self):
        sent = body([{'role': 'user', 'content': QUESTION, 'documents': [DOCUMENT]},
                     {'role': 'assistant', 'content': 'Grey, and 3 litres.'},
                     {'role': 'user', 'content': 'Which page spoke of the kettle?'}])['messages']
        self.assertEqual([[part['type'] for part in message['content']] if isinstance(message['content'], list) else
                          message['content'] for message in sent],
                         [['document', 'text'], ['text'], ['text']])
        self.assertNotIn('cache_control', sent[0]['content'][0])

    def test_the_pages_of_a_request_are_held_to_its_model_s_context(self):
        def asking(*pages):
            return [{'role': 'user', 'content': 'Q', 'documents': [{'data': 'AAAA', 'pages': count} for count in pages]}]
        body(asking(100))
        body(asking(60, 40))
        with self.assertRaisesRegex(ProviderError, r'^The PDFs of this chat have 101 pages; this model reads at most '
                                                   r'100 pages in one request\. Start a new chat'):
            body(asking(60, 41))
        with self.assertRaisesRegex(ProviderError, 'at most 100 pages'):
            body(asking(101), {})  # a context not known is a narrow one
        body(asking(600), WIDE)
        with self.assertRaisesRegex(ProviderError, 'have 601 pages; this model reads at most 600 pages'):
            body(asking(300, 301), WIDE)
        # Across the turns of a history, every one counts.
        with self.assertRaisesRegex(ProviderError, 'have 102 pages'):
            body(asking(51) + [{'role': 'assistant', 'content': 'Yes.'}] + asking(51))

    def test_what_several_files_hold_is_held_to_the_request_s_limit(self):
        message = [{'role': 'user', 'content': 'Q', 'images': ['A' * 40], 'documents': [{'data': 'A' * 60, 'pages': 1}]}]
        with patch.object(anthropic, 'MOST_REQUEST', 100):
            body(message)
            with self.assertRaisesRegex(ProviderError, r'^The PDFs and images of this chat hold more than 0 MB, the most '
                                                       r'one request may hold\.'):
                body([dict(message[0], images=['A' * 41])])

    def test_the_list_says_which_models_read_one(self):
        tree = {'id': 'claude-a', 'capabilities': {'pdf_input': {'supported': True}}}
        self.assertIs(supports(anthropic.describe(tree), 'documents'), True)
        for silent in ({'id': 'claude-b', 'capabilities': {'pdf_input': {'supported': False}}}, {'id': 'claude-c'}):
            with self.subTest(model=silent['id']):
                details = anthropic.describe(silent)
                self.assertFalse(supports(details, 'documents'))
                self.assertNotIn('documents', details['supports'])
                self.assertFalse(AnthropicProvider(anthropic.URL).model_capabilities(details).documents)
        self.assertTrue(AnthropicProvider(anthropic.URL).model_capabilities(anthropic.describe(tree)).documents)


class GeminiTests(unittest.TestCase):
    """A `document` part before the text, as the measured request had it."""

    def test_a_document_alone_with_text_and_with_an_image_and_text(self):
        part = {'type': 'document', 'data': encoded(), 'mime_type': 'application/pdf'}
        asked = gemini.interaction_body('gemini-3.5-flash-lite', [
            {'role': 'user', 'content': QUESTION, 'documents': [DOCUMENT]}])
        # The measured request's input, word for word.
        self.assertEqual(asked['input'], [{'type': 'user_input', 'content': [part, {'type': 'text', 'text': QUESTION}]}])
        alone = gemini.interaction_body('gemini-3.5-flash-lite', [{'role': 'user', 'content': '', 'documents': [DOCUMENT]}])
        self.assertEqual(alone['input'], [{'type': 'user_input', 'content': [part]}])
        both = gemini.interaction_body('gemini-3.5-flash-lite', [
            {'role': 'user', 'content': QUESTION, 'images': [PNG], 'documents': [DOCUMENT]}])
        self.assertEqual([item['type'] for item in both['input'][0]['content']], ['document', 'text', 'image'])

    def test_across_two_turns_the_document_stays_with_its_own_message(self):
        sent = gemini.interaction_body('gemini-3.5-flash-lite', [
            {'role': 'user', 'content': QUESTION, 'documents': [DOCUMENT]},
            {'role': 'assistant', 'content': 'Grey, and 3 litres.'},
            {'role': 'user', 'content': 'Which page spoke of the kettle?'}])['input']
        users = [step for step in sent if step['type'] == 'user_input']
        self.assertEqual([[item['type'] for item in step['content']] for step in users], [['document', 'text'], ['text']])

    def test_one_pdf_s_pages_and_bytes_are_held_to_the_limits(self):
        def asking(pages, data='AAAA'):
            return [{'role': 'user', 'content': 'Q', 'documents': [{'data': data, 'pages': pages}]}]
        gemini.interaction_body('gemini-3.5-flash-lite', asking(1000))
        # The limit is a document's: two of 600 are taken.
        gemini.interaction_body('gemini-3.5-flash-lite', asking(600) + asking(600))
        with self.assertRaisesRegex(ProviderError, r'^A PDF of this chat has 1001 pages; this model reads at most 1000 '
                                                   r'pages of one PDF\.$'):
            gemini.interaction_body('gemini-3.5-flash-lite', asking(1001))
        with patch.object(gemini, 'DOCUMENT_BYTES', 3):
            gemini.interaction_body('gemini-3.5-flash-lite', asking(1))
            with self.assertRaisesRegex(ProviderError, r'^A PDF of this chat holds more than 0 MB, the most this model '
                                                       r'reads of one PDF\.$'):
                gemini.interaction_body('gemini-3.5-flash-lite', asking(1, 'AAAAAAAA'))

    def test_every_chat_model_reads_one(self):
        provider = GeminiProvider(gemini.URL)
        for name in ('gemini-4-neon', 'gemma-4-31b-it', 'gemini-other'):
            with self.subTest(name=name):
                details = gemini.describe({'name': 'models/' + name})
                self.assertIs(supports(details, 'documents'), True)
                self.assertTrue(provider.model_capabilities(details).documents)
        quiet = {'supports': {'tools': True}, 'thinking_levels': []}
        self.assertFalse(provider.model_capabilities(quiet).documents)


class LeftOutTests(unittest.TestCase):
    """A model that reads no PDF is never sent one: `chat_run.prepare` leaves them out of every message, for every
    type but the two that read them, and the reply's end says so."""

    def prepare(self, connection, reads):
        said = [{'role': 'user', 'content': 'Look', 'documents': [{'id': 'gone', 'pages': 2}], 'images': []},
                {'role': 'assistant', 'content': 'Seen.'}, {'role': 'user', 'content': 'Which page?'}]
        context = SimpleNamespace(message={'parts': []}, task_id='t1', settings={},
                                  read_artifact=lambda artifact_id: (TWO_PAGES, 'application/pdf'))
        return chat_run.prepare(SimpleNamespace(), context, said, WireOptions(), None, True, True, connection, 'm',
                                reads)

    def test_every_type_but_the_two_that_read_them_is_sent_none(self):
        for kind, cls in PROVIDERS.items():
            with self.subTest(kind=kind):
                connection = cls(cls.fixed_url or 'http://127.0.0.1:9', 'h1')
                reads = chat_run.reads_documents(connection, None)
                self.assertEqual(reads, kind in ('anthropic', 'gemini'))
                messages, base = self.prepare(connection, reads)
                held = [message.get('documents') for message in messages if message.get('documents')]
                if reads:
                    self.assertEqual(held, [[{'data': encoded(), 'pages': 2}]])
                    self.assertIsNone(base['historyDocumentsOmitted'])
                else:
                    self.assertEqual(held, [])
                    self.assertIs(base['historyDocumentsOmitted'], True)
                self.assertFalse(any('documents' in message for message in messages) and not reads)

    def test_a_model_its_details_say_reads_none_is_sent_none_on_a_type_that_reads_them(self):
        connection = AnthropicProvider(anthropic.URL, 'h1')
        details = anthropic.describe({'id': 'claude-old'})
        self.assertFalse(chat_run.reads_documents(connection, details))
        messages, base = self.prepare(connection, chat_run.reads_documents(connection, details))
        self.assertFalse(any('documents' in message for message in messages))
        self.assertIs(base['historyDocumentsOmitted'], True)
        # What is not sent is not counted.
        self.assertEqual(base['contextEstimate'], estimate_context(
            [{'role': 'user', 'content': 'Look', 'images': []}, {'role': 'assistant', 'content': 'Seen.'},
             {'role': 'user', 'content': 'Which page?'}], WireOptions()))

    def test_a_pdf_stored_with_no_pages_is_counted_as_it_is_read_and_held_to_the_limit(self):
        kept = []
        long = pdf(*['A page.'] * 101)
        context = SimpleNamespace(message={'parts': []}, task_id='t1', settings={},
                                  keep_pages=lambda *given: kept.append(given),
                                  read_artifact=lambda artifact_id: (long, 'application/pdf'))
        said = [{'role': 'user', 'content': 'Look', 'documents': [{'id': 'old', 'pages': None}]}]
        connection = AnthropicProvider(anthropic.URL, 'h1')
        messages, base = chat_run.prepare(SimpleNamespace(), context, said, WireOptions(), None, True, True,
                                          connection, 'm', True)
        self.assertEqual((messages[0]['documents'][0]['pages'], kept), (101, [('old', 101)]))
        self.assertEqual(base['contextEstimate']['parts']['prompt'] - estimate_context(
            [{'role': 'user', 'content': 'Look'}], WireOptions())['parts']['prompt'], 101 * 1600)
        with self.assertRaisesRegex(ProviderError, 'have 101 pages; this model reads at most 100 pages'):
            anthropic.messages_body('claude-haiku-5-5', NARROW, messages)

    def test_a_turn_s_parts_say_whether_it_attaches_images_and_pdfs(self):
        url = 'tureen:artifact/' + '0' * 36
        for parts, found in (([], (False, False)), ([{'text': 'Hi'}], (False, False)),
                             ([{'url': url, 'mediaType': 'image/png'}], (True, False)),
                             ([{'url': url, 'mediaType': 'application/pdf'}], (False, True)),
                             ([{'url': url, 'mediaType': 'application/pdf'}, {'url': url, 'mediaType': 'image/gif'}],
                              (True, True))):
            with self.subTest(parts=parts):
                self.assertEqual(chat_run.attached_kinds({'parts': parts}), found)
        self.assertEqual(chat_run.attached_kinds(None), (False, False))

    def test_a_note_joined_to_a_message_keeps_its_pdfs(self):
        joined = chat_run._joined([{'role': 'user', 'content': 'Note', chat_run.NOTE: 'x'},
                                   {'role': 'user', 'content': 'Look', 'documents': [DOCUMENT]}])
        self.assertEqual(joined, [{'role': 'user', 'content': 'Note\n\nLook', 'documents': [DOCUMENT]}])


if __name__ == '__main__':
    with contextlib.suppress(SystemExit):
        unittest.main()
