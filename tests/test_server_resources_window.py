"""Attach from a Server (step 17, WP-367) in the window: the composer's second button (`widgets.server_button`), shown while
there is a server to read from; the dialog From a Server (`widgets.server_resources`), its list, its templates, its
previews and what it attaches; and, in an agent's tab, the line it writes. A real window over a real engine, the scripted
server of `mcp_server_script` and a scripted host. The two calls and what is sent are `test_server_resources`'. Needs a
display."""
import json
import os
import re
import sys
import tempfile
import unittest

from gi.repository import Gdk, GLib, Gtk

import pdf_kit
import store_reads
import test_mcp_tools
from host_kit import MemoryKeys
from src import attached_text
from src.drafts import read_draft
from src.widgets import timeline as tl
from src.widgets.server_button import resource_line
from test_agent_view import AgentCase
from test_chat_view import WAIT, ViewCase
from test_mcp_tools import SCRIPT, Holder, script_of
from test_read_resource import PAGE, SECRET, SHOWN, entry, text
from test_server_resources import ANY, FILE, PICTURE, SEVERAL, SOUND, blob
from test_ui import pump_until

LISTS = [entry(PAGE, '<b>A page</b>', mimeType='text/plain', description='Of a heron.'), entry(PICTURE, 'A picture'),
         entry(FILE, 'A file'), entry(SOUND, 'A sound'), entry(SEVERAL, 'Several'), entry(SECRET, 'Private')]
READS = {PAGE: [text(PAGE, 'The <i>heron</i> is grey. ' + 'x' * 3000)], SOUND: [blob(SOUND, b'RIFF', 'audio/wav')],
         FILE: [blob(FILE, pdf_kit.TWO_PAGES, 'application/pdf')], SECRET: [text(SECRET, 'Private words.')],
         SEVERAL: [text(SEVERAL, 'The first.'), text(SEVERAL, 'The second.')], 'db://birds/7': [text('db://birds/7', 'A tern.')]}


def png() -> bytes:
    """A picture that can be drawn."""
    pixels = GLib.Bytes.new(bytes([200, 30, 30]) * 16)
    return Gdk.MemoryTexture.new(4, 4, Gdk.MemoryFormat.R8G8B8, pixels, 12).save_to_png_bytes().get_data()


def descendants(widget):
    child = widget.get_first_child()
    while child is not None:
        yield child
        yield from descendants(child)
        child = child.get_next_sibling()


class Offering:
    """What both cases share: servers of the scripted program, held as the daemon holds them."""

    def hold(self):
        self.engine = self.runtime.engine
        self.folder = self.enterContext(tempfile.TemporaryDirectory())
        holder = Holder(self.folder, MemoryKeys(), '0.0-test', start_seconds=lambda: WAIT, ending=(5.0, 5.0), kill_seconds=5.0)
        self.runtime.context.outside_tools.attach(holder)
        self.addCleanup(self._ended, holder)

    def _ended(self, holder):
        holder.end_all()
        for made in holder.made:
            if getattr(made, 'pid', None) is not None:
                pump_until(lambda: test_mcp_tools.gone(made.pid), timeout=WAIT)

    def offer(self, name='birds', on=True, **script) -> str:
        """A server that offers `LISTS`, its switch as `on` says; its id."""
        self.record = os.path.join(self.folder, f'record-{name}')
        given = dict({'resources': LISTS, 'templates': [ANY], 'reads': dict(
            READS, **{PICTURE: [blob(PICTURE, png(), 'image/png')]})}, **script)
        made = self.engine.add_server({'name': name, 'transport': 'stdio', 'command': sys.executable,
                                       'arguments': [str(SCRIPT), json.dumps(script_of(self.record, **given))]})['id']
        if on:
            self.engine.update_server({'id': made, 'resources': True})
        return made

    def lines(self) -> list:
        try:
            with open(self.record, encoding='utf-8') as file:
                return [json.loads(line) for line in file if line.strip()]
        except FileNotFoundError:
            return []

    def asked(self) -> list:
        return [line['method'] for line in self.lines() if (line.get('method') or '').startswith('resources/')]

    def open(self, tab):
        """The dialog, opened with the button, its list read."""
        self.click(tab.chat_input.server_button)
        dialog = tab.from_server.dialog
        self.listed(dialog)
        return dialog

    def listed(self, dialog):
        pump_until(lambda: dialog.get_mapped() and not dialog.spinner.get_visible() and dialog._stop is None, timeout=WAIT)

    def names(self, dialog) -> list:
        return [entry['name'] for entry in dialog._entries]

    def choose(self, dialog, name):
        """The row of `name`, activated as Enter or a click does; its preview then stands, or why there is none."""
        index = self.names(dialog).index(name)
        dialog.rows.get_row_at_index(index).emit('activate')
        if dialog.insert is None:
            pump_until(lambda: dialog.preview.get_visible() or dialog.said.get_visible(), timeout=WAIT)

    def closed(self, tab):
        pump_until(lambda: tab.from_server.dialog is None, timeout=WAIT)


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class ChatTests(Offering, ViewCase):
    def setUp(self):
        super().setUp()
        self.hold()

    def chips(self, tab) -> list:
        return tab.chat_input.restored_images

    def test_the_button_is_there_while_a_server_may_be_read(self):
        _window, tab = self.window()
        button = tab.chat_input.server_button
        self.assertFalse(button.get_visible())
        server_id = self.offer(on=False)
        self.engine.update_server({'id': server_id, 'resources': True})
        pump_until(button.get_mapped, timeout=WAIT)
        self.assertEqual(button.get_tooltip_text(), 'Attach from a Server')
        self.engine.update_server({'id': server_id, 'isEnabled': False})
        pump_until(lambda: not button.get_visible(), timeout=WAIT)
        self.engine.update_server({'id': server_id, 'isEnabled': True})
        pump_until(button.get_mapped, timeout=WAIT)
        self.assertEqual(self.asked(), [])

    def test_a_list_is_searched_and_its_words_are_plain(self):
        self.offer()
        _window, tab = self.window()
        dialog = self.open(tab)
        self.assertFalse(dialog.picker.get_visible())
        self.assertEqual(self.names(dialog), ['<b>A page</b>', 'A picture', 'A file', 'A sound', 'Several', 'Private', 'Row'])
        row = dialog.rows.get_row_at_index(0)
        self.assertEqual((row.get_title(), row.get_use_markup(), row.get_subtitle(), row.get_tooltip_text()),
                         ('<b>A page</b>', False, f'{PAGE} · text/plain', 'Of a heron.'))
        self.assertEqual(dialog.rows.get_row_at_index(5).get_subtitle(), SHOWN)
        dialog.search.set_text('FILE')
        pump_until(lambda: self.names(dialog) == ['A file'], timeout=WAIT)
        dialog.search.set_text('nowhere')
        pump_until(lambda: dialog.empty.get_mapped(), timeout=WAIT)
        self.assertEqual(dialog.empty.get_text(), 'Nothing it offers holds these words.')
        self.assertFalse(dialog.default.get_sensitive())
        self.assertEqual(self.asked(), ['resources/list', 'resources/templates/list'])

    def test_each_kind_is_previewed_as_it_can_be_attached(self):
        self.offer()
        _window, tab = self.window()
        dialog = self.open(tab)
        self.choose(dialog, '<b>A page</b>')
        shown = 'The <i>heron</i> is grey. ' + 'x' * 3000
        self.assertEqual((dialog.heading.get_text(), dialog.text.get_text()), ('<b>A page</b>', shown[:2000]))
        self.assertFalse(dialog.text.get_use_markup())
        self.assertEqual(dialog.note.get_text(), attached_text.size_words(len(shown)))
        self.assertTrue(dialog.default.get_sensitive())
        self.choose(dialog, 'A picture')
        pump_until(lambda: dialog.picture.get_mapped() and dialog.picture.get_paintable() is not None, timeout=WAIT)
        self.assertFalse(dialog.text.get_visible())
        self.choose(dialog, 'A file')
        self.assertEqual((dialog.heading.get_text(), dialog.note.get_text()), ('A file', '2 pages'))
        self.choose(dialog, 'Several')
        self.assertIn('1 more part is not attached', dialog.note.get_text())
        self.choose(dialog, 'A sound')
        self.assertEqual(dialog.note.get_text(), 'This resource is audio/wav, which cannot be attached.')
        self.assertFalse(dialog.default.get_sensitive())
        dialog.cancel.emit('clicked')
        self.closed(tab)
        self.assertEqual((self.chips(tab), self.chat.call_count), ([], 0))

    def test_a_text_and_an_image_are_attached_drawn_removed_and_sent(self):
        self.offer()
        _window, tab = self.window()
        for name in ('Private', 'A picture', 'Several'):
            dialog = self.open(tab)
            self.choose(dialog, name)
            before = len(self.chips(tab))
            self.click(dialog.default)
            self.closed(tab)
            pump_until(lambda: len(self.chips(tab)) == before + 1, timeout=WAIT)
        labels = [each.get_text() for each in descendants(tab.chat_input.image_preview_box) if isinstance(each, Gtk.Label)]
        size = attached_text.size_words
        self.assertEqual([each for each in labels if ', from ' in each],
                         [f'Private, from birds, {size(14)}', f'Several, from birds, {size(10)}'])
        remove = [each for each in descendants(tab.chat_input.image_preview_box)
                  if isinstance(each, Gtk.Button) and each.get_tooltip_text() == 'Remove Text']
        self.assertEqual(len(remove), 2)
        self.click(remove[-1])
        pump_until(lambda: len(self.chips(tab)) == 2, timeout=WAIT)
        self.send(tab, 'What bird?')
        self.settled(tab)
        message = self.chat.call_args.kwargs['messages'][-1]
        self.assertTrue(message['content'].startswith('[The user attached the following text, Private, which the MCP server '
                                                      'birds gave.'))
        self.assertTrue(message['content'].endswith('[End of the attached text]\n\nWhat bird?'))
        self.assertEqual(len(message['images']), 1)
        self.assertNotIn('hunter22', json.dumps(message))
        # The message as it is drawn, its text apart from its words.
        drawn = self.drawn(tab, tl.USER)[0]
        said = [each.get_text() for each in descendants(drawn) if isinstance(each, Gtk.Label)]
        self.assertIn(f'Private, from birds, {size(14)}', said)
        self.assertFalse(any('Private words.' in each for each in said))
        self.assertEqual(self.chips(tab), [])

    def test_the_meter_a_draft_an_edit_and_run_again_hold_a_text(self):
        _window, tab = self.window()
        composer = tab.chat_input
        served = attached_text.Served('Birds', 'birds', PAGE)
        held = attached_text.held(b'word ' * 4000, served)
        self.type(tab, 'What bird?')
        tab.editor.context_expander.set_expanded(True)

        def counted() -> int:
            return max([int(each.replace(',', '')) for each in re.findall(r'Estimated text[^0-9]*([0-9,]+)',
                                                                          tab.editor.context_label.get_text())] or [0])
        pump_until(lambda: 0 < counted() < 1000, timeout=WAIT)
        self.assertEqual(composer.attach_served('text', b'word ' * 4000, served), '')
        pump_until(lambda: counted() > 5000, timeout=WAIT)
        tab.draft.changed()
        tab.draft.flush()
        pump_until(lambda: tab.draft.id is not None and store_reads.settled(self.storage)
                   and (read_draft(self.engine, tab.draft.id) or {}).get('images') == [held], timeout=WAIT)
        found = read_draft(self.engine, tab.draft.id)
        composer.restore_images([])
        tab.restore_draft(found)
        self.assertEqual(self.chips(tab), [held])
        self.click(composer.send_button)
        self.settled(tab)
        sent = self.chat.call_args.kwargs['messages'][-1]
        self.assertTrue(sent['content'].startswith('[The user attached the following text, Birds,'))
        self.click(self.drawn(tab, tl.ASSISTANT)[-1].bubble.run_again_button)
        pump_until(lambda: self.chat.call_count == 2, timeout=WAIT)
        self.settled(tab)
        self.assertEqual(self.chat.call_args.kwargs['messages'][-1], sent)
        self.click(self.drawn(tab, tl.USER)[0].edit_button)
        pump_until(lambda: self.chips(tab) == [held] and composer.entry.get_text() == 'What bird?', timeout=WAIT)

    def test_the_ninth_from_a_server_is_refused_and_the_same_text_twice(self):
        many = [entry(f'doc://{number}', f'Page {number}') for number in range(9)]
        self.offer(resources=many, reads={each['uri']: [text(each['uri'], each['name'])] for each in many})
        _window, tab = self.window()
        for number in range(8):
            served = attached_text.Served(f'Page {number}', 'birds', f'doc://{number}')
            self.assertEqual(tab.chat_input.attach_served('text', f'Page {number}'.encode(), served), '')
        self.assertEqual(tab.chat_input.attach_served('text', b'Page 9', attached_text.Served('Nine', 'birds', 'doc://9')),
                         'At most 8 attachments from servers go with one message.')
        dialog = self.open(tab)
        self.choose(dialog, 'Page 8')
        self.click(dialog.default)
        pump_until(dialog.said.get_mapped, timeout=WAIT)
        self.assertEqual(dialog.said.get_text(), 'At most 8 attachments from servers go with one message.')
        self.assertEqual(len(self.chips(tab)), 8)
        dialog.cancel.emit('clicked')
        self.closed(tab)
        self.chips(tab)[4:] = []
        tab.chat_input.update_image_preview()
        self.assertEqual(tab.chat_input.attach_served('text', b'Page 1', attached_text.Served('Again', 'birds', 'doc://1')),
                         'This text is attached already.')

    def test_a_template_s_blanks_make_the_address(self):
        self.offer(templates=[ANY, {'uriTemplate': 'x://{+any}', 'name': 'Odd'}])
        _window, tab = self.window()
        dialog = self.open(tab)
        row = dialog.rows.get_row_at_index(self.names(dialog).index('Row'))
        fields = [each for each in descendants(row) if isinstance(each, Gtk.Entry)]
        button = next(each for each in descendants(row) if isinstance(each, Gtk.Button))
        self.assertEqual((button.get_label(), button.get_sensitive(), len(fields)), ('Open', False, 2))
        fields[0].set_text('birds')
        self.assertFalse(button.get_sensitive())
        fields[1].set_text('7')
        self.assertTrue(button.get_sensitive())
        fields[1].emit('activate')
        pump_until(dialog.text.get_mapped, timeout=WAIT)
        self.assertEqual(dialog.text.get_text(), 'A tern.')
        self.click(dialog.default)
        self.closed(tab)
        self.assertEqual(attached_text.origin(self.chips(tab)[0]).address, 'db://birds/7')
        odd = self.open(tab)
        row = odd.rows.get_row_at_index(self.names(odd).index('Odd'))
        self.assertIn('Tureen does not read this form of address, so it cannot be opened.',
                      [each.get_text() for each in descendants(row) if isinstance(each, Gtk.Label)])

    def test_cancel_ends_a_read_that_waits(self):
        self.offer(reads={PAGE: {'hang': True}})
        _window, tab = self.window()
        dialog = self.open(tab)
        dialog.rows.get_row_at_index(0).emit('activate')
        pump_until(lambda: 'resources/read' in self.asked() and dialog.spinner.get_visible(), timeout=WAIT)
        self.assertFalse(dialog.default.get_sensitive())
        dialog.cancel.emit('clicked')
        self.closed(tab)
        pump_until(lambda: any(line.get('method') == 'notifications/cancelled' for line in self.lines()), timeout=WAIT)
        self.assertEqual(self.chips(tab), [])

    def test_an_error_is_said_as_the_server_s_and_a_switch_turned_off_as_tureen_s(self):
        server_id = self.offer(reads={PAGE: {'error': {'code': -32002, 'message': 'No <such> page.'}}})
        _window, tab = self.window()
        dialog = self.open(tab)
        self.choose(dialog, '<b>A page</b>')
        self.assertEqual(dialog.said.get_text(), 'The server birds said: No <such> page.')
        self.engine.update_server({'id': server_id, 'resources': False})
        dialog.rows.get_row_at_index(1).emit('activate')
        pump_until(lambda: dialog.said.get_text() == 'The switch Resources and Prompts of the server birds is off.',
                   timeout=WAIT)
        self.assertEqual(self.asked().count('resources/read'), 1)

    def test_an_image_is_not_attached_for_a_model_that_sees_none(self):
        self.offer()
        _window, tab = self.window()
        tab.chat_input.image_support = False
        tab.chat_input.update_capability_controls()
        dialog = self.open(tab)
        self.choose(dialog, 'A picture')
        self.assertIn('This model does not support images.', dialog.note.get_text())
        self.assertFalse(dialog.default.get_sensitive())
        other = dialog.add_action('Keep', lambda found: '')
        self.choose(dialog, 'A picture')
        pump_until(other.get_sensitive, timeout=WAIT)
        self.assertIs(other.get_next_sibling(), dialog.default)

    def test_of_two_servers_one_is_picked_and_the_keyboard_is_enough(self):
        self.offer()
        self.offer('trees', resources=[entry('doc://oak', 'An oak')], templates=[],
                   reads={'doc://oak': [text('doc://oak', 'It is old.')]})
        _window, tab = self.window()
        pump_until(lambda: len(tab.from_server.servers) == 2, timeout=WAIT)
        dialog = self.open(tab)
        pump_until(dialog.picker.get_mapped, timeout=WAIT)
        self.assertIsNotNone(dialog.search.get_focus_child())
        self.assertEqual(dialog.picker.get_model().get_n_items(), 2)
        dialog.picker.set_selected(1)
        pump_until(lambda: self.names(dialog) == ['An oak'], timeout=WAIT)
        row = dialog.rows.get_row_at_index(0)
        self.assertTrue(row.grab_focus())
        row.emit('activate')  # what Enter on the row does
        pump_until(lambda: dialog.default.is_focus(), timeout=WAIT)
        dialog.default.activate()
        self.closed(tab)
        self.assertEqual(attached_text.origin(self.chips(tab)[0]),
                         attached_text.Served('An oak', 'trees', 'doc://oak', 10))


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class AgentTests(Offering, AgentCase):
    def setUp(self):
        super().setUp()
        self.hold()

    def test_insert_writes_a_line_and_nothing_is_read(self):
        self.offer()
        window, _chat = self.window()
        tab = self.opened(window.new_agent_tab())
        self.unfold(tab)
        self.type(tab, 'Look at this.')
        dialog = self.open(tab)
        self.assertEqual([each.get_label() for each in (dialog.cancel, dialog.default)], ['Cancel', 'Insert'])
        self.assertFalse(dialog.default.get_sensitive())
        self.choose(dialog, 'Private')
        self.assertFalse(dialog.preview.get_visible())
        self.click(dialog.default)
        self.closed(tab)
        line = f'Resource "Private" of the server birds: {SHOWN}'
        self.assertEqual(tab.chat_input.entry.get_text().strip(), f'Look at this.\n{line}')
        dialog = self.open(tab)
        row = dialog.rows.get_row_at_index(self.names(dialog).index('Row'))
        for field, words in zip([each for each in descendants(row) if isinstance(each, Gtk.Entry)], ('birds', '7')):
            field.set_text(words)
        self.click(next(each for each in descendants(row) if isinstance(each, Gtk.Button)))
        self.closed(tab)
        self.assertIn('\nResource "Row" of the server birds: db://birds/7', tab.chat_input.entry.get_text())
        self.assertEqual(self.asked(), ['resources/list', 'resources/templates/list'])

    def test_the_line_is_one_line_whatever_its_name(self):
        self.assertEqual(resource_line(attached_text.Served('A\nname', 'one  two', 'doc://x')),
                         'Resource "A name" of the server one two: doc://x')


if __name__ == '__main__':
    unittest.main()
