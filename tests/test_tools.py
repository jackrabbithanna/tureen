import copy
import json
import sqlite3
import unittest
import uuid
from pathlib import Path
from unittest.mock import Mock, patch

from gettext import gettext as _
from gi.repository import Gdk, Gio, GLib, Gtk
from src.artifact_ids import artifact_url
from src.engine import events as ev
from src.engine import reader as rd
from src.widgets import tool_view
from src.providers import OllamaProvider
from legacy_schema import database_at
from src.database import DatabaseManager
from src.widgets.chat_view import GenerateTab
from src.tool_calling import EXAMPLE_TOOLS, InvalidTools, inspect_calls, parse_tools
from src.widgets.json_view import buffer_text
from src.search_reader import SCHEMA_VERSION
import test_read_document as read_tests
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
            self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], SCHEMA_VERSION)
        with sqlite3.connect(db.backup_path) as backup:
            self.assertEqual(backup.execute('PRAGMA user_version').fetchone()[0], 4)
            self.assertEqual(backup.execute('SELECT content, response_metadata FROM messages').fetchall(),
                             [('answer', '{"status": "complete"}')])
            self.assertEqual(backup.execute('SELECT options FROM chats').fetchone()[0], '{"temperature": 0.7, "schema_text": "{}"}')


def answered(name, result, ending=ev.ENDED_OK, **ours):
    """A call of one of Tureen's tools as the reader holds it once its result came."""
    return {'name': name, 'state': rd.CALL_ANSWERED, 'result': result, 'ending': ending,
            'metadata': ev.tureen_metadata(ending=ending, **ours)}


def widgets(widget, kind):
    found = [widget] if isinstance(widget, kind) else []
    child = widget.get_first_child()
    while child is not None:
        found += widgets(child, kind)
        child = child.get_next_sibling()
    return found


def labels(widget):
    return [label.get_text() for label in widgets(widget, Gtk.Label) if label.get_visible()]


# A PNG of one pixel, as an artifact of the session holds an image.
PIXEL = Gdk.MemoryTexture.new(1, 1, Gdk.MemoryFormat.R8G8B8A8, GLib.Bytes.new(bytes([0, 255, 0, 255])),
                              4).save_to_png_bytes().get_data() if Gdk.Display.get_default() else b''
HOSTILE = '<b>bold</b> &amp; <a href="javascript:alert(1)">click</a> <span foreground="red">red</span>'


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class ToolResultTests(unittest.TestCase):
    """How the result of each of Tureen's tools is shown on its card: images as images, passages as a list, a page
    with its title and address, the text of the model tools with their host, model and cost; and all of it as plain
    text, an address never a link."""

    def render(self, fields, read=None):
        renderers = tool_view.tool_renderers(read or (lambda artifact_id: PIXEL), None,
                                             lambda host_id: {'h1': 'Local'}.get(host_id))
        widget = renderers[fields['name']](fields)
        for label in widgets(widget, Gtk.Label):
            self.assertFalse(label.get_use_markup(), label.get_text())
        self.assertEqual(widgets(widget, Gtk.LinkButton), [])
        return widget

    def test_images_are_read_from_their_artifacts_and_the_handles_named(self):
        image = str(uuid.uuid4())
        read = []
        widget = self.render(answered('view_image', 'image#1', artifact='image#1', artifactUrl=artifact_url(image)),
                             read=lambda artifact_id: read.append(artifact_id) or PIXEL)
        picture, = widgets(widget, Gtk.Picture)
        self.assertEqual(read, [image])
        self.assertIsNotNone(picture.get_paintable())
        self.assertIn('image#1', labels(widget))
        made = self.render(answered('generate_image', 'Made two.', artifact='image#2', artifactUrl=artifact_url(str(uuid.uuid4())),
                                    structured={'images': ['image#2', 'image#3']}, host='h1', model='flux',
                                    cost={'amount': '0.04', 'currency': 'USD'}))
        self.assertEqual(len(widgets(made, Gtk.Picture)), 1)
        self.assertIn('image#2, image#3', labels(made))
        self.assertIn('Local · flux\n' + _('Cost: ${0}').format('0.04'), labels(made))
        # A call that failed shows what the model read, and no image.
        failed = self.render(answered('view_image', 'No such image.', ending=ev.ENDED_ERROR))
        self.assertEqual(widgets(failed, Gtk.Picture), [])
        self.assertEqual(labels(failed), ['No such image.'])

    def test_a_model_named_otherwise_is_shown_with_the_name_the_call_gave(self):
        # WP-276: the result keeps the name given beside the model asked.
        widget = self.render(answered('generate_text', 'gpt-6-luna on Local replied (you named Luna), stored as '
                                      'text#1:\nOnce.', artifact='text#1', artifactUrl=artifact_url(str(uuid.uuid4())),
                                      host='h1', model='gpt-6-luna', namedModel='Luna'))
        expected = 'Local · ' + _('{0} (named “{1}”)').format('gpt-6-luna', 'Luna')
        test_ui.pump_until(lambda: expected in labels(widget))
        self.assertIn(expected, labels(widget))
        plain = self.render(answered('generate_text', 'Once.', host='h1', model='one'))
        self.assertIn('Local · one', labels(plain))

    def test_a_message_is_shown_as_text_with_what_became_of_it(self):
        fields = answered('notify', 'The notification was sent.')
        for arguments, shown in (({'message': HOSTILE, 'title': 'Tests\u202e'}, ['Tests\ufffd', HOSTILE]),
                                 ({'message': 'Only this.'}, ['Only this.']), ({'message': 7}, []), ([], [])):
            with self.subTest(arguments=arguments):
                self.assertEqual(labels(self.render({**fields, 'arguments': json.dumps(arguments)})),
                                 [*shown, 'The notification was sent.'])

    def test_an_image_is_shown_at_most_its_side_and_a_small_one_at_its_own_size(self):
        large = Gdk.MemoryTexture.new(1200, 600, Gdk.MemoryFormat.R8G8B8A8, GLib.Bytes.new(bytes(1200 * 600 * 4)),
                                      1200 * 4).save_to_png_bytes().get_data()
        sizes = []
        for raw in (PIXEL, large):
            widget = self.render(answered('view_image', 'image#1', artifact='image#1',
                                          artifactUrl=artifact_url(str(uuid.uuid4()))), read=lambda _id, raw=raw: raw)
            picture, = widgets(widget, Gtk.Picture)
            paintable = picture.get_paintable()
            sizes.append((paintable.get_intrinsic_width(), paintable.get_intrinsic_height()))
        self.assertEqual(sizes, [(1, 1), (tool_view.IMAGE_SIDE, tool_view.IMAGE_SIDE // 2)])

    def test_passages_are_a_list_and_their_text_and_addresses_plain(self):
        hits = [{'title': HOSTILE, 'text': 'A passage <i>in italics</i>.', 'score': 0.5, 'pages': [1, 2],
                 'document_id': 'd', 'web_source': {'final_url': 'javascript:alert(1)'}},
                {'title': 'Second', 'text': 'Another.', 'score': 0.25, 'pages': [], 'document_id': 'e'}]
        widget = self.render(answered('search_collection', 'Found 2.', structured={'hits': hits}, artifact='passages#1'))
        shown = labels(widget)
        self.assertEqual(shown[:3], ['[1] ' + HOSTILE + ' · ' + _('Similarity: {0:.4f}').format(0.5) + ' · '
                                     + _('Pages: {0}').format('1, 2'), 'javascript:alert(1)',
                                     'A passage <i>in italics</i>.'])
        self.assertIn('[2] Second · ' + _('Similarity: {0:.4f}').format(0.25), shown)
        # With no passages kept (too large for the log), the words the model read.
        self.assertEqual(labels(self.render(answered('search_collection', 'Found 300.'))), ['Found 300.'])

    def test_a_page_shows_its_title_its_address_as_text_and_its_text_cut_with_its_handle(self):
        text = 'x' * 50_000 + ' end'
        structured = {'url': 'file:///etc/passwd', 'title': HOSTILE, 'truncated': True, 'contentType': 'text/html'}
        words = (f'{HOSTILE}\nfile:///etc/passwd (text/html, {len(text)} characters, stored as text#4)\n\n{text}'
                 '\n' + json.dumps(structured, ensure_ascii=False, separators=(',', ':')))
        widget = self.render(answered('fetch_url', words, structured=structured, artifact='text#4'))
        shown = labels(widget)
        self.assertEqual(shown[:2], [HOSTILE, 'file:///etc/passwd'])
        address = next(label for label in widgets(widget, Gtk.Label) if label.get_text() == 'file:///etc/passwd')
        self.assertTrue(address.get_selectable())
        self.assertEqual(widgets(widget, Gtk.LinkButton), [])
        self.assertIn(_('The whole text is {0}.').format('text#4'), shown)
        # The text is cut, its whole behind an expander, and nothing of the header or the JSON is in it.
        self.assertFalse(any(label.endswith(' end') for label in shown))
        self.assertTrue(widgets(widget, Gtk.Expander))
        self.assertFalse(any('"contentType"' in label for label in shown))
        refused = self.render(answered('fetch_url', 'The user did not allow it.', ending=ev.ENDED_REFUSED))
        self.assertEqual(labels(refused), ['The user did not allow it.'])

    def test_a_document_shows_its_title_pages_address_and_the_text_alone_and_an_image_document_its_image(self):
        text = 'First <b>line</b>.\n\nSecond [S1] line.'
        about = {'id': 'd', 'title': HOSTILE, 'characters': 900, 'pages': 9}
        structured = {'kind': 'text', 'document': about, 'collection': {'id': 'c', 'name': 'Notes'}, 'offset': 40,
                      'end': 40 + len(text), 'pages': [2, 3], 'more': True, 'url': 'javascript:alert(1)'}
        tail = '\n' + json.dumps(structured, ensure_ascii=False, separators=(',', ':'))
        words = (f'{HOSTILE} — characters 40 to {40 + len(text)} of 900:\n\n[S1] {HOSTILE}\nURL: javascript:alert(1)\n{text}'
                 f'\n\n[More follows: read_document {{}} goes on from there.]{tail}')
        shown = labels(self.render(answered('read_document', words, structured=structured, artifact='text#1')))
        self.assertEqual(shown, [HOSTILE, _('Pages: {0}').format('2, 3'), 'javascript:alert(1)', text, 'text#1'])
        # An image document: its image, read by its artifact, and its caption.
        structured = {'kind': 'image', 'document': dict(about, title='Chart'), 'caption': 'Rising.', 'width': 1, 'height': 1,
                      'collection': {'id': 'c', 'name': 'Notes'}}
        widget = self.render(answered('read_document', 'Chart — an image', structured=structured, artifact='image#1',
                                      artifactUrl=artifact_url(str(uuid.uuid4()))))
        self.assertEqual(len(widgets(widget, Gtk.Picture)), 1)
        self.assertEqual(labels(widget), ['Chart', 'Rising.', 'image#1'])
        # A list: the collection and its documents' titles.
        structured = {'kind': 'documents', 'collection': {'id': 'c', 'name': 'Notes'}, 'count': 2, 'offset': 0, 'listed': 2,
                      'documents': [about, dict(about, title='Second')]}
        self.assertEqual(labels(self.render(answered('read_document', '2 documents', structured=structured))),
                         ['Notes', HOSTILE + '\nSecond'])
        refused = self.render(answered('read_document', 'There is no document x.', ending=ev.ENDED_ERROR))
        self.assertEqual(labels(refused), ['There is no document x.'])

    def test_model_tools_show_their_text_host_model_and_cost(self):
        for name in ('generate_text', 'decide', 'list_models'):
            with self.subTest(name=name):
                widget = self.render(answered(name, HOSTILE + '\n' + 'y' * 5000, host='h1', model='qwen',
                                              cost={'amount': '0.0012', 'currency': 'USD'}))
                shown = labels(widget)
                self.assertTrue(shown[0].startswith(HOSTILE))
                self.assertEqual(shown[-1], 'Local · qwen\n' + _('Cost: ${0}').format('0.0012'))
        # A host no longer known is named by its id; a call with no host names neither.
        self.assertEqual(labels(self.render(answered('generate_text', 'Hi.', host='gone', model='m')))[-1], 'gone · m')
        self.assertEqual(labels(self.render(answered('list_models', 'Two models.'))), ['Two models.'])


class DocumentCardTests(read_tests.Reading):
    def test_a_document_s_card_shows_the_very_piece_its_call_gave(self):
        """The card finds the text in the words a model reads (`document_result`), whose frame `knowledge.passage` makes:
        real calls through the executor, of a web document and of one with no address, in the middle and at the end."""
        text = '\nFirst line.\n\n[S1] Second\nURL: none\n\n[More follows: x]\nThe last.\n'
        source = {'source_url': 'https://example.org/a', 'final_url': 'https://example.org/b', 'fetched_at': 1.0,
                  'content_type': 'text/html', 'selector': '', 'extractor': 'x', 'edited': 0}
        web, plain = (read_tests.document(text, title) for title in ('Of the\nweb', 'Of a\nfile'))
        self.knowledge.save_web_document(web, source, self.collection)
        self.add(plain, self.collection)
        for made, address in ((web, ['https://example.org/b']), (plain, [])):
            for where in ({}, {'limit': 30}, {'offset': 14}, {'offset': 5, 'limit': 20}):
                with self.subTest(title=made['title'], where=where):
                    task = self.in_session('read_document', {'document': made['id'], **where})
                    fields = self.tool_calls(task['id'])[0]['fields']
                    # The piece itself, as the call stored it: a page is cut at a line's end, so not always at its limit.
                    given = self.db.artifacts.read(self.db.artifacts.find(task['contextId'], 'text#1')['id']).decode()
                    structured = self.result(task)['structured']
                    self.assertEqual(given, text[structured['offset']:structured['end']])
                    widget = tool_view.tool_renderers(None, None)['read_document'](fields)
                    self.assertEqual(labels(widget), [' '.join(made['title'].split()), *address, given, 'text#1'])


if __name__ == '__main__':
    unittest.main()
