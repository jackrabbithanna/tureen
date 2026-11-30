"""Behavioral regressions discovered during the stabilization review."""
import unittest
from unittest.mock import patch

from gi.repository import Gdk
from src.markdown_view import MarkdownView
from provider_fixture import provider_patch
import test_ui
from test_ui import pump_until
import store_reads


class CleanupTests(unittest.TestCase):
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
        pump_until(lambda: window.tab_view.get_n_pages() == 0 and store_reads.settled(self.storage))
        draft = store_reads.get_draft(self.storage, tab.draft.id)
        self.assertEqual((draft['settings']['knowledge']['collection_ids'], draft['settings']['knowledge']['enabled']),
                         (['manuals'], True))

    def test_delete_requires_confirmation(self):
        window, tab = self.make_window()
        self.chat = self.stack.enter_context(provider_patch('chat', return_value=iter(
            [{'message': {'content': 'Kept'}, 'done': True}])))
        test_ui.UITests.sent(self, tab, 'Keep me')
        session = tab.session_id
        self.assertIsNotNone(store_reads.get_chat(self.storage, session))
        with patch('src.window.Adw.AlertDialog.present') as presented:
            dialog = window.delete_chat(session)
        self.assertTrue(presented.called)
        dialog.emit('response', 'cancel')
        self.assertIsNotNone(store_reads.get_chat(self.storage, session))
        with patch('src.window.Adw.AlertDialog.present'):
            dialog = window.delete_chat(session)
        dialog.emit('response', 'delete')
        pump_until(lambda: store_reads.settled(self.storage) and store_reads.get_chat(self.storage, session) is None)




if __name__ == '__main__':
    unittest.main()
