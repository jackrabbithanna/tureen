"""Behavioral regressions discovered during the stabilization review."""
import tempfile
import unittest
from unittest.mock import patch

from gi.repository import Gdk
from src.database import DatabaseManager
from src.markdown_view import MarkdownView
from provider_fixture import provider_patch
import test_ui
from test_ui import pump_until


class CleanupTests(unittest.TestCase):
    def test_collection_only_chat_survives_cleanup(self):
        with tempfile.TemporaryDirectory() as directory:
            db = DatabaseManager(directory + '/test.db')
            db.chats.create_chat('configured', 'New Chat', 0, 0, '')
            db.chats.save_tool_state('configured', options={'knowledge': {'selection': {}, 'collection_ids': ['manuals']}})
            db.chats.create_chat('unused', 'New Chat', 0, 0, '')
            db.chats.cleanup_empty_chats()
            self.assertIsNotNone(db.chats.get_chat('configured'))
            self.assertIsNone(db.chats.get_chat('unused'))

    def test_scoped_cleanup_leaves_other_open_empty_chats(self):
        with tempfile.TemporaryDirectory() as directory:
            db = DatabaseManager(directory + '/test.db')
            for chat_id in ('closing', 'open'):
                db.chats.create_chat(chat_id, 'New Chat', 0, 0, '')
            db.chats.cleanup_empty_chats('closing')
            self.assertIsNone(db.chats.get_chat('closing'))
            self.assertIsNotNone(db.chats.get_chat('open'))

    def test_fences_preserve_literal_content(self):
        class Parser:
            _parse_blocks = MarkdownView._parse_blocks
        parser = Parser()
        for content in ('python\nprint(42)', 'bash\necho hello', '# A literal heading'):
            blocks = parser._parse_blocks('```\n' + content + '\n```')
            self.assertEqual(blocks, [{'type': 'code', 'lang': '', 'content': content}])
        self.assertEqual(parser._parse_blocks('```markdown\n# Heading\n```'),
                         [{'type': 'code', 'lang': 'markdown', 'content': '# Heading'}])


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK requires a display')
class LifecycleTests(unittest.TestCase):
    setUp = test_ui.UITests.setUp
    tearDown = test_ui.UITests.tearDown
    make_tab = test_ui.UITests.make_tab
    make_window = test_ui.UITests.make_window

    def test_collection_only_tab_survives_close(self):
        # A tab never sent, with only its sources chosen, keeps them as a draft when it closes.
        window, tab = self.make_window()
        tab.knowledge_control.load({'collection_ids': ['manuals'], 'selection': {}})
        tab.knowledge_control.toggle.set_active(True)  # its Use Knowledge check, clicked
        window.close_tab(tab)
        pump_until(lambda: window.tab_view.get_n_pages() == 0 and self.storage.writer.idle)
        draft = self.storage.get_draft(tab.draft.id)
        self.assertEqual((draft['settings']['knowledge']['collection_ids'], draft['settings']['knowledge']['enabled']),
                         (['manuals'], True))

    def test_delete_requires_confirmation(self):
        window, tab = self.make_window()
        self.chat = self.stack.enter_context(provider_patch('chat', return_value=iter(
            [{'message': {'content': 'Kept'}, 'done': True}])))
        test_ui.UITests.sent(self, tab, 'Keep me')
        session = tab.session_id
        self.assertIsNotNone(self.storage.get_chat(session))
        with patch('src.window.Adw.AlertDialog.present') as presented:
            dialog = window.delete_chat(session)
        self.assertTrue(presented.called)
        dialog.emit('response', 'cancel')
        self.assertIsNotNone(self.storage.get_chat(session))
        with patch('src.window.Adw.AlertDialog.present'):
            dialog = window.delete_chat(session)
        dialog.emit('response', 'delete')
        pump_until(lambda: self.storage.writer.idle and self.storage.get_chat(session) is None)




if __name__ == '__main__':
    unittest.main()
