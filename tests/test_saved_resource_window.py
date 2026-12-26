"""Save to Collection… (step 17, WP-369) in the window: from the dialog From a Server, from a text attached in the
composer and from one a message holds, into the library's own import; and where a saved document says the server it came
from. A real window over a real engine, the scripted server of `mcp_server_script`, and scripted hosts, the embedding one
among them. The record itself is `test_saved_resource`'s. Needs a display."""
import unittest
from unittest.mock import patch

from gi.repository import Gdk, Gtk

import store_reads
from provider_fixture import provider_patch
from src import attached_text
from src.engine import events as ev
from src.engine import imports
from src.knowledge import new_config
from src.tools.types import ORIGINS
from src.widgets import timeline as tl
from src.widgets import tool_view
from src.widgets.knowledge_import import FileImportDialog
from src.widgets.knowledge_view import KnowledgeView
from src.widgets.source_views import SourcesView
from test_chat_view import WAIT, ViewCase, texts
from test_collections import collection
from test_knowledge import TAG
from test_read_resource import PAGE, entry, text
from test_server_resources_window import Offering, descendants
from test_ui import pump_until, shown_row

HOST = 'http://embed:11434'
SAVE = 'Save to Collection…'
LINE = f'From the MCP server birds: {PAGE}'


def embedded(host, model, inputs, **kwargs):
    return {'embeddings': [[1., 0.] for _ in ([inputs] if isinstance(inputs, str) else inputs)]}


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class SaveTests(Offering, ViewCase):
    def setUp(self):
        super().setUp()
        self.hold()
        self.stack.enter_context(provider_patch('embed', side_effect=embedded))
        self.config = new_config(TAG['name'], TAG['digest'])

    def ready(self, **offered):
        """A window with a server and two collections, their host's model as they were made with."""
        self.server_id = self.offer(**offered)
        window, tab = self.window()
        self.storage.add_host('Embeddings', HOST)
        for name in ('Birds', 'Second'):
            collection(self.storage.db, name, self.config)
        window.context.directory.load()
        pump_until(lambda: window.context.directory.collection('Second') is not None, timeout=WAIT)
        self.stack.enter_context(provider_patch('list_models', side_effect=lambda host, *args, **kw:
                                                [TAG] if host.url == HOST else ['test']))
        return window, tab

    def importing(self, window):
        """The import a press opened, alone on the window."""
        pump_until(lambda: isinstance(window.get_visible_dialog(), FileImportDialog)
                   and window.get_visible_dialog().get_mapped(), timeout=WAIT)
        return window.get_visible_dialog()

    def reviewed(self, dialog, name, state='ready'):
        """The collection `name` chosen, Import pressed, and the resource extracted."""
        dialog.destination.refresh(name)
        self.click(dialog.choose)
        pump_until(lambda: dialog.items and dialog.items[0]['status'] == state, timeout=WAIT)

    def saved(self, dialog, name) -> str:
        """What the import holds added to the collection `name`, and ready to be searched; the document's id."""
        self.reviewed(dialog, name)
        self.click(dialog.add)
        pump_until(lambda: dialog.items[0]['status'] == 'saved' and 'Ready to Search' in dialog.items[0]['row'].get_text(),
                   timeout=WAIT)
        made = dialog.items[0]['saved_id']
        self.shut(dialog)
        return made

    def shut(self, dialog):
        dialog.close()
        pump_until(lambda: dialog.closed and not self.engine._previews and self.context.knowledge.idle
                   and store_reads.settled(self.storage), timeout=WAIT)

    def documents(self, *names) -> list:
        return [[each['id'] for each in self.storage.db.knowledge.collection_documents(name)] for name in names]

    def pick(self, tab, name):
        """From the dialog From a Server, the resource `name` read, and Save to Collection… pressed."""
        dialog = self.open(tab)
        self.choose(dialog, name)
        self.click(self.button(dialog))
        self.closed(tab)

    def unfolded(self, widget):
        """Every expander of `widget` opened, whose children are there only then."""
        if isinstance(widget, Gtk.Expander):
            widget.set_expanded(True)
        for each in list(descendants(widget)):
            if isinstance(each, Gtk.Expander) and not each.get_expanded():
                self.unfolded(each)

    def button(self, widget):
        return next(each for each in descendants(widget) if isinstance(each, Gtk.Button)
                    and SAVE in (each.get_label(), each.get_tooltip_text()))

    def test_a_text_is_saved_from_the_dialog_found_by_a_search_and_says_its_server(self):
        window, tab = self.ready()
        self.pick(tab, '<b>A page</b>')
        dialog = self.importing(window)
        self.assertEqual(dialog.get_title(), 'Save to Collection')
        self.assertIn(LINE, texts(dialog))
        self.click(dialog.choose)  # with no collection chosen it says so, and nothing is begun
        self.assertTrue(dialog.error.get_visible())
        self.assertEqual(dialog.items, [])
        made = self.saved(dialog, 'Birds')
        self.assertEqual(tab.chat_input.restored_images, [])  # saved, and not attached
        # Found by a search, and beside the passage where it came from.
        found = self.context.engine.search_collections({'query': 'heron', 'options': {
            'enabled': True, 'config_id': self.config['id'], 'host': HOST, 'model': TAG['name'], 'collection_ids': ['Birds'],
            'selection': {}, 'count': 3, 'budget': 4000, 'metric': 'cosine', 'minimum': None, 'maximum': None}})['snapshot']
        self.assertEqual({hit['document_id'] for hit in found['hits']}, {made})
        sources = SourcesView(found)
        self.unfolded(sources)
        self.assertEqual([each.get_text() for each in descendants(sources) if isinstance(each, Gtk.Label)].count(LINE),
                         len(found['hits']))
        # On the document's page, as plain text, with when it was saved and no way to fetch it again.
        view = KnowledgeView(window.context)
        self.addCleanup(view._destroyed)
        view.open_document(made)
        pump_until(lambda: LINE in texts(view.detail), timeout=WAIT)
        shown = texts(view.detail)
        self.assertIn('<b>A page</b>', shown)
        self.assertTrue(any(each.startswith('Saved: ') for each in shown))
        buttons = [each for each in descendants(view.detail) if isinstance(each, Gtk.Button)]
        self.assertFalse(any(isinstance(each, Gtk.LinkButton) or each.get_label() == 'Fetch Again…' for each in buttons))
        # The same text again is the same document, in the second collection too.
        for name in ('Birds', 'Second'):
            self.pick(tab, '<b>A page</b>')
            self.assertEqual(self.saved(self.importing(window), name), made)
        self.assertEqual(self.documents('Birds', 'Second'), [[made], [made]])

    def test_an_attached_text_is_saved_from_the_composer_and_from_its_message_with_the_server_gone(self):
        window, tab = self.ready()
        dialog = self.open(tab)
        self.choose(dialog, 'Private')
        self.click(dialog.default)
        self.closed(tab)
        composer = tab.chat_input
        pump_until(lambda: composer.image_preview_box.get_first_child() is not None, timeout=WAIT)
        self.click(self.button(composer.image_preview_box))
        made = self.saved(self.importing(window), 'Birds')
        self.assertEqual(len(composer.restored_images), 1)
        self.send(tab, 'What is this?')
        self.settled(tab)
        self.engine.remove_server({'id': self.server_id})
        pump_until(lambda: not tab.from_server.servers, timeout=WAIT)
        before = self.asked()
        row_id = self.shown(tab, tl.USER)[0]
        pump_until(lambda: shown_row(tab.timeline, row_id) is not None, timeout=WAIT)
        self.click(self.button(shown_row(tab.timeline, row_id)))
        self.assertEqual(self.saved(self.importing(window), 'Second'), made)
        self.assertEqual(self.documents('Birds', 'Second'), [[made], [made]])
        self.assertEqual(self.asked(), before)
        kept = self.storage.db.knowledge.knowledge_document(made)
        self.assertEqual((kept['title'], kept['text'], kept['origin']['server']), ('Private', 'Private words.', 'birds'))
        self.assertNotIn('hunter22', str(kept))

    def test_a_search_s_card_says_it_beside_the_passage(self):
        ours = {'structured': {'hits': [{'title': 'Birds', 'text': 'A heron.', 'score': 0.5, 'pages': [], 'document_id': 'd'}]},
                'facts': {ORIGINS: {'d': {'kind': 'server', 'server': 'birds\u202e', 'address': PAGE}}}}
        card = tool_view.passages_result({'ending': 'ok', 'metadata': {ev.TUREEN: ours}})
        self.assertEqual(texts(card)[1:], [f'From the MCP server birds\ufffd: {PAGE}', 'A heron.'])

    def test_a_text_no_server_is_known_of_has_no_button(self):
        _window, tab = self.ready()
        tab.chat_input.restore_images([attached_text.held(b'Mine.', attached_text.Served('Mine'))])
        pump_until(lambda: tab.chat_input.image_preview_box.get_first_child() is not None, timeout=WAIT)
        self.assertFalse([each for each in descendants(tab.chat_input.image_preview_box)
                          if isinstance(each, Gtk.Button) and each.get_tooltip_text() == SAVE])

    def test_a_pdf_and_an_image_are_reviewed_as_files_are(self):
        window, tab = self.ready()
        self.pick(tab, 'A file')
        dialog = self.importing(window)
        paper = self.saved(dialog, 'Birds')
        found = self.storage.db.knowledge.knowledge_document(paper)
        self.assertEqual((found['title'], len(found['pages']), found['origin']['address']), ('A file.pdf', 2, 'doc://file'))
        self.pick(tab, 'A picture')
        dialog = self.importing(window)
        self.reviewed(dialog, 'Second')
        self.assertTrue(dialog.picture.get_visible())
        self.click(dialog.add)
        pump_until(lambda: dialog.items[0]['status'] == 'saved', timeout=WAIT)
        picture = dialog.items[0]['saved_id']
        self.shut(dialog)
        found = self.storage.db.knowledge.knowledge_document(picture)
        self.assertEqual((found['media_type'], found['origin']['address']), ('image/png', 'doc://picture'))

    def test_one_the_library_refuses_and_one_given_up_leave_nothing(self):
        window, tab = self.ready(resources=[entry(PAGE, 'notes.pdf')], templates=[], reads={PAGE: [text(PAGE, 'A heron.')]})
        self.pick(tab, 'notes.pdf')
        dialog = self.importing(window)
        with patch.object(imports, 'MAX_FILE', 4):
            self.reviewed(dialog, 'Birds', 'failed')
        self.assertEqual(dialog.notice.get_text(), 'Files must be no larger than 50 MiB.')
        self.click(dialog.retry_button)  # as a file's import is tried again
        pump_until(lambda: dialog.items[0]['status'] == 'ready', timeout=WAIT)
        self.assertEqual(dialog.title_entry.get_text(), 'notes.pdf.txt')  # a text, whatever its name ends in
        self.shut(dialog)
        knowledge = self.storage.db.knowledge
        self.assertEqual((knowledge.knowledge_documents(), self.documents('Birds')), ([], [[]]))
        with self.storage.db._get_conn() as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM knowledge_origins').fetchone()[0], 0)


if __name__ == '__main__':
    unittest.main()
