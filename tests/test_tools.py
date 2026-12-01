import copy
import json
import sqlite3
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from gi.repository import Gdk, Gio, Gtk
from src.providers import OllamaProvider
from legacy_schema import database_at
from src.database import DatabaseManager
from src.widgets.chat_view import GenerateTab
from src.tool_calling import EXAMPLE_TOOLS, InvalidTools, inspect_calls, parse_tools
from src.widgets.json_view import buffer_text
import test_ui
from test_transport import Server
import store_reads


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
        test_ui.pump_until(lambda: store_reads.settled(self.storage))
        # Kept with the tab's draft until a turn is sent.
        self.assertEqual(store_reads.get_draft(self.storage, tab.draft.id)['settings']['panel']['tools_text'], EXAMPLE_TOOLS)
        self.assertIn('Enabled tools: 5', tab.options_panel.tools_notice.get_text())
        self.assertIn('no tool support', tab.options_panel.tools_notice.get_text())
        other = self.make_tab()
        self.assertFalse(other.options_panel.tools_check.get_active())
        self.assertEqual(other.options_panel.tools_text, '')
        response = GenerateTab(self.context, self.runtime.engine)
        self.tabs.append(response)
        self.assertFalse(response.options_panel.tools_box.get_visible())

    def test_version_4_upgrades_through_the_tool_columns_and_the_backup_keeps_its_chat(self):
        path = str(Path(self.temp.name) / 'old.db')
        old = database_at(path, 4)
        with old._get_conn() as conn:
            self.assertNotIn('tool_calls', [row[1] for row in conn.execute('PRAGMA table_info(messages)')])
            conn.execute("INSERT INTO chats(id,title,created_at,updated_at,model,options) VALUES ('old','old',1,1,'model',?)",
                         ('{"temperature": 0.7, "schema_text": "{}"}',))
            conn.execute("INSERT INTO messages(chat_id,role,content,order_index,response_metadata) "
                         "VALUES ('old','assistant','answer',0,'{\"status\": \"complete\"}')")
            conn.commit()
        old.close()
        db = DatabaseManager(path)
        self.addCleanup(db.close)
        with db._get_conn() as conn:
            self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], 20)
        with sqlite3.connect(db.backup_path) as backup:
            self.assertEqual(backup.execute('PRAGMA user_version').fetchone()[0], 4)
            self.assertEqual(backup.execute('SELECT content, response_metadata FROM messages').fetchall(),
                             [('answer', '{"status": "complete"}')])
            self.assertEqual(backup.execute('SELECT options FROM chats').fetchone()[0], '{"temperature": 0.7, "schema_text": "{}"}')


if __name__ == '__main__':
    unittest.main()
