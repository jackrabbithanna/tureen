import copy
import json
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from gi.repository import Gdk, Gio, Gtk
from src.providers import OllamaProvider
from src.database import DatabaseManager
from src.widgets.chat_view import GenerateTab
from src.tool_calling import EXAMPLE_TOOLS, InvalidTools, inspect_calls, parse_tools
from src.widgets.json_view import buffer_text
import test_ui
from test_transport import Server


def call(path='calculator.py', id=None, name='read_file'):
    result = {'function': {'index': 0, 'name': name, 'arguments': {'path': path}}}
    if id:
        result['id'] = id
    return result


class ToolProtocolTests(unittest.TestCase):
    def test_definitions_and_offline_schema_validation(self):
        self.assertEqual([tool['function']['name'] for tool in parse_tools(EXAMPLE_TOOLS)],
                         ['list_files', 'read_file', 'search_code', 'replace_in_file', 'run_command'])
        for text in ('', '[]', '{}', '[{"type":"other"}]', '[{"type":"function"}]', '{'):
            with self.subTest(text=text), self.assertRaises(InvalidTools):
                parse_tools(text)
        tool = parse_tools(EXAMPLE_TOOLS)[0]
        with self.assertRaisesRegex(InvalidTools, 'unique'):
            parse_tools(json.dumps([tool, tool]))
        tool['function']['parameters']['properties']['path'] = {'$ref': 'https://example.invalid/path.json'}
        with self.assertRaisesRegex(InvalidTools, 'self-contained'):
            parse_tools(json.dumps([tool]))

    def test_argument_checks_are_advisory_but_malformed_calls_cannot_continue(self):
        tools = parse_tools(EXAMPLE_TOOLS)
        checks = inspect_calls([call(), call(3), call(name='unknown')], tools, 'complete')
        self.assertEqual(checks['state'], 'pending')
        self.assertEqual([c['status'] for c in checks['validation']], ['valid', 'mismatch', 'unknown'])
        for malformed in ({}, 'raw', {'function': {'name': 'tool', 'arguments': '{}'}}, call(float('nan'))):
            self.assertEqual(inspect_calls([malformed], tools, 'complete')['state'], 'invalid')
        self.assertEqual(inspect_calls([call()], tools, 'stopped')['state'], 'incomplete')

    def test_transport_passes_tools_and_structured_output_together(self):
        fixture = Server()
        self.addCleanup(fixture.close)
        tools = parse_tools(EXAMPLE_TOOLS)
        original = copy.deepcopy(tools)
        messages = [{'role': 'user', 'content': 'weather'}]
        list(OllamaProvider(fixture.host).chat('test', messages, tools=tools, format={'type': 'object'}, thinking=True))
        path, payload = fixture.server.received[-1]
        self.assertEqual(path, '/api/chat')
        self.assertEqual(payload['tools'], original)
        self.assertEqual(payload['format'], {'type': 'object'})
        self.assertEqual(tools, original)
        list(OllamaProvider(fixture.host).chat('test', messages))
        self.assertNotIn('tools', fixture.server.received[-1][1])


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class ToolUITests(unittest.TestCase):
    setUp = test_ui.UITests.setUp
    tearDown = test_ui.UITests.tearDown
    make_tab = test_ui.UITests.make_tab
    make_window = test_ui.UITests.make_window

    def test_definition_editor_import_export_and_automatic_open(self):
        tab = self.make_tab()
        window = Gtk.Window(child=tab)
        self.windows.append(window)
        window.present()
        self.assertIsNone(tab.options_panel._settings_dialog)
        tab.advanced.set_expanded(True)
        test_ui.pump_until(lambda: tab.options_panel.get_mapped())
        tab.options_panel.tools_check.set_active(True)
        test_ui.pump_until(lambda: tab.options_panel._tools_dialog is not None)
        editor = tab.options_panel._tools_dialog
        self.assertLessEqual(editor.get_child().measure(Gtk.Orientation.HORIZONTAL, -1).minimum, 360)
        tab.chat_input.entry.set_text('keep prompt')
        tab.chat_input.entry.emit('activate')  # Enter
        self.assertEqual(tab.chat_input.entry.get_text(), 'keep prompt')
        self.assertTrue(editor.error_label.get_visible())
        editor.content_box.get_first_child().get_child_at_index(0).get_child().emit('clicked')
        self.assertEqual(buffer_text(editor.editor), EXAMPLE_TOOLS)
        editor.editor.get_buffer().set_text('')
        path = Path(self.temp.name) / 'tools.json'
        path.write_text(EXAMPLE_TOOLS)
        file_dialog = Mock()
        file_dialog.open.side_effect = lambda parent, cancel, callback: callback(file_dialog, None)
        file_dialog.open_finish.return_value = Gio.File.new_for_path(str(path))
        with patch.object(Gtk, 'FileDialog', return_value=file_dialog):
            editor.import_text()
            test_ui.pump_until(lambda: buffer_text(editor.editor) == EXAMPLE_TOOLS)
        output = Path(self.temp.name) / 'export.json'
        file_dialog.save.side_effect = lambda parent, cancel, callback: callback(file_dialog, None)
        file_dialog.save_finish.return_value = Gio.File.new_for_path(str(output))
        with patch.object(Gtk, 'FileDialog', return_value=file_dialog):
            editor.export_text('Tools', 'tools.json')
            test_ui.pump_until(lambda: output.exists() and output.stat().st_size > 0)
        self.assertEqual(parse_tools(output.read_text()), parse_tools(EXAMPLE_TOOLS))
        editor.apply_text()
        test_ui.pump_until(lambda: tab.options_panel._tools_dialog is None)
        tab.draft.flush()
        test_ui.pump_until(lambda: self.storage.writer.idle)
        # Kept with the tab's draft until a turn is sent.
        self.assertEqual(self.storage.get_draft(tab.draft.id)['settings']['panel']['tools_text'], EXAMPLE_TOOLS)
        self.assertIn('Enabled tools: 5', tab.options_panel.tools_notice.get_text())
        self.assertIn('no tool support', tab.options_panel.tools_notice.get_text())
        other = self.make_tab()
        self.assertFalse(other.options_panel.tools_check.get_active())
        self.assertEqual(other.options_panel.tools_text, '')
        response = GenerateTab(self.context, self.runtime.engine)
        self.tabs.append(response)
        self.assertFalse(response.options_panel.tools_box.get_visible())

    def test_v4_migration_and_tool_state_merge_preserve_other_settings(self):
        path = str(Path(self.temp.name) / 'old.db')
        db = DatabaseManager(path)
        db.chats.create_chat('old', 'old', 1, 1, 'model')
        db.chats.save_chat('old', [{'role': 'assistant', 'content': 'answer', 'response_metadata': {'status': 'complete'}}],
                     options={'temperature': 0.7, 'schema_text': '{}'})
        with db._get_conn() as conn:
            from legacy_schema import remove_runs, remove_workspace
            remove_runs(conn)
            for column in ('tool_calls', 'tool_name', 'tool_call_id'):
                conn.execute('ALTER TABLE messages DROP COLUMN ' + column)
            for table in ('knowledge_media', 'knowledge_web_sources', 'knowledge_collection_documents', 'knowledge_collections', 'knowledge_chunks', 'knowledge_indexes', 'embedding_configs', 'knowledge_documents'):
                conn.execute('DROP TABLE ' + table)
            conn.execute('ALTER TABLE hosts DROP COLUMN provider')
            conn.execute('ALTER TABLE hosts DROP COLUMN credential_id')
            remove_workspace(conn)
            conn.execute('PRAGMA user_version = 4')
            conn.commit()
        db = DatabaseManager(path)
        db.chats.save_tool_state('old', options={'tools_text': EXAMPLE_TOOLS, 'tools_enabled': True})
        saved = db.chats.get_chat('old')
        self.assertEqual(saved['options']['temperature'], 0.7)
        self.assertEqual(saved['options']['schema_text'], '{}')
        self.assertEqual(saved['messages'][0]['content'], 'answer')
        with db._get_conn() as conn:
            self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], 18)
        db.chats.delete_chat('old')
        db.chats.save_tool_state('old', messages=[], options={'tools_text': EXAMPLE_TOOLS})
        self.assertIsNone(db.chats.get_chat('old'))


if __name__ == '__main__':
    unittest.main()
