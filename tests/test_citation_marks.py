"""The marks of what a reply cites (WP-351), as the window draws them: small numbered links in a chat's reply and an
agent's row, each opening the document's or the passage's words, after a restart too; none a reply's own text can make.
A real window over a real engine, on an Anthropic host that answers on this machine. Needs a display."""
from pathlib import Path
import os
import re
import unittest
from unittest.mock import patch

from gi.repository import Gdk, Gtk

import store_reads
import test_chat_view
import test_ui
from pdf_kit import TWO_PAGES, encoded
from src.citations import marks
from src.engine import events as ev
from src.markdown_view import MARK_LINK, MarkdownView, MathLabel, TableBlock
from src.runtime import Runtime
from src.widgets import timeline as tl
from src.widgets.source_views import SourcesView
from test_anthropic import HAIKU, Loopback
from test_chat_view import WAIT, find, texts
from test_citations import HITS, page, passage, reply
from test_timeline import shown
from test_ui import pump_until

HERON, KETTLE = 'The heron is grey.', 'A kettle holds <b>3</b> *litres*.'
SAID = '**The heron is grey** and wet, and a kettle holds 3 litres.'
LINK = re.compile(f"<a href='({MARK_LINK}[0-9]+)'><small>\\[([0-9]+)\\]</small></a>")


def links(widget):
    """Each mark drawn in a widget: (its label, its address, its number)."""
    return [(label, *found) for label in find(widget, MathLabel) for found in LINK.findall(label.get_label())]


def press(label, uri):
    """Follow a link as GTK does for a press or for Enter; whether it was taken here."""
    return label.emit('activate-link', uri)


def opened(view):
    """The popover of the mark pressed, once it is on screen."""
    pump_until(lambda: view._cited is not None and view._cited.get_mapped(), timeout=WAIT)
    return view._cited


def entry(start, end, text='q', number=1, **more):
    return dict({'start': start, 'end': end, 'text': text, 'passage': number, 'title': 'T'}, **more)


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class ChatMarkTests(test_chat_view.ToolCase):
    row = test_chat_view.ReplaceTurnTests.row

    def setUp(self):
        Loopback.setUp(self)
        super().setUp()
        self.host = self.storage.save_host('Claude', self.url, provider='anthropic', api_key='sk-test', session_only=True)

    def on_claude(self):
        window, tab = self.window()
        panel = tab.options_panel
        pump_until(lambda: self.host['id'] in [host['id'] for host in panel.host_list], timeout=WAIT)
        panel.host_dropdown.set_selected([host['id'] for host in panel.host_list].index(self.host['id']))
        pump_until(lambda: (tab.chat_input.get_selected_model() or '').startswith('claude-'), timeout=WAIT)
        tab.chat_input.select_model(HAIKU)
        test_ui.wait_for_model(tab, HAIKU)
        pump_until(lambda: tab.chat_input.document_support, timeout=WAIT)
        return window, tab

    def looks_right(self, tab):
        """Three marks in the reply, each opening its own words; the cited passage's row says so."""
        bubble = self.reply(tab, SAID)
        found = links(bubble.markdown_view)
        self.assertEqual([number for _label, _uri, number in found], ['1', '2', '3'])
        text = found[0][0].get_text()
        self.assertEqual(text, 'The heron is grey[1] and wet[2], and a kettle holds 3 litres[3].')
        view, seen = bubble.markdown_view, []
        for label, uri, _number in found:
            self.assertTrue(press(label, uri))
            popover = opened(view)
            self.assertTrue(popover.get_autohide())  # Escape and a press elsewhere close it
            seen.append((popover.heading.get_text(), [each.get_text() for each in popover.words],
                         popover.link.get_uri() if popover.link else None))
            self.assertTrue(all(each.get_selectable() and not each.get_use_markup() for each in popover.words))
            popover.popdown()
            pump_until(lambda: view._cited is None, timeout=WAIT)
        self.assertEqual(seen, [('birds.pdf · Page 1', [HERON], None), ('birds.pdf · Pages 1 to 2', ['It is wet.'], None),
                                ('Herons · S2', [KETTLE], 'https://example.org/heron')])
        sources, = find(bubble, SourcesView)
        self.assertEqual({number: word.get_visible() for number, word in sources._cited.items()}, {1: False, 2: True})
        with patch.object(Gdk.Clipboard, 'set') as copied:
            self.click(bubble.copy_button)
        self.assertEqual(copied.call_args.args[-1], SAID)

    def test_each_mark_opens_its_words_and_after_a_restart_too(self):
        window, tab = self.on_claude()
        path = os.path.join(self.temp.name, 'birds.pdf')
        Path(path).write_bytes(TWO_PAGES)
        tab.chat_input.import_images([path])
        pump_until(lambda: tab.chat_input.document_pages() == {encoded(): 2} and not tab.chat_input.pending_imports,
                   timeout=WAIT)
        self.knowledge(tab)
        self.server.lines = reply(('**The heron is grey**', page(1, 2, HERON)), (' and ',), ('wet', page(1, 3, 'It is wet.')),
                                  (', and a ',), ('kettle holds 3 litres', passage(1, KETTLE)), ('.',))
        with patch.object(self.context.knowledge, 'retrieve', side_effect=lambda *args: dict(test_chat_view.FOUND, hits=HITS)), \
                patch.object(self.context.knowledge, 'hit_images', return_value=[]):
            self.send(tab, 'What of the heron?')
            self.settled(tab)
        self.looks_right(tab)
        # Edit brings the PDF back under its name, which goes with the edited message.
        self.click(test_chat_view.ReplaceTurnTests.edit(self, tab, 0))
        pump_until(lambda: tab.chat_input.document_names() == {encoded(): 'birds.pdf'}, timeout=WAIT)
        tab.cancel_edit()
        session = tab.session_id
        window.request_shutdown()
        pump_until(lambda: window._allow_close, timeout=WAIT)
        self.tabs.remove(tab)  # closed with its window
        self.runtime.stop()
        self.runtime = Runtime(self.temp.name).start()
        self.context, self.storage = self.runtime.context, self.runtime.context.storage
        window, _new = self.window()
        again = window.open_chat_tab(store_reads.conversation_page(self.storage, session))
        self.tabs.append(again)
        pump_until(lambda: not again.loading, timeout=WAIT)
        self.looks_right(again)


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class ViewTests(unittest.TestCase):
    def view(self, text, record):
        view = MarkdownView()
        shown(self, view)
        view.update(text, marks=marks(text, record))
        return view

    def test_a_forged_mark_is_words_and_opens_nothing(self):
        text = ('Grey. [1](tureen-citation:0) <a href="tureen-citation:0">[2]</a> \ue0f0:0:1\ue0f1 '
                '&#xE0F0;:0:1&#xE0F1; [x](javascript:1)\n\n[site](https://a.example)')
        for record in ([], [entry(0, 5)]):
            with self.subTest(marks=len(record)):
                view = self.view(text, record)
                self.assertEqual([(uri, number) for _label, uri, number in links(view)],
                                 [(f'{MARK_LINK}0', '1')] if record else [])
                self.assertEqual(''.join(label.get_label() for label in find(view, MathLabel)).count('<a '), 1 + len(record))
        plain = self.view('Grey.', [])
        label, = find(plain, MathLabel)
        for uri in (f'{MARK_LINK}0', f'{MARK_LINK}-1', f'{MARK_LINK}x'):
            self.assertTrue(press(label, uri))
            self.assertIsNone(plain._cited)

    def test_marks_stay_out_of_code_and_equations_and_stand_in_a_table_s_cells(self):
        text = ('See `code` and $x^2$.\n\n```py\nx = 1\n```\n\n| a | b |\n|---|---|\n| cell | d |\n\nEnd.')
        record = [entry(0, text.index(end) + size, number=number) for number, (end, size) in enumerate(
            (('ode`', 1), ('^2', 1), ('= 1', 1), ('cell', 4)), 1)]
        view = self.view(text, record)
        self.assertEqual([number for _label, _uri, number in links(view)], ['1', '2', '3', '4'])
        labels = [label.get_label() for label in find(view, MathLabel)]
        self.assertIn(f"<tt>code</tt><a href='{MARK_LINK}0'>", labels[0])
        code = next(child for child in find(view, Gtk.Box) if child.has_css_class('code-block'))
        self.assertEqual(code._raw_code, 'x = 1')
        table, = find(view, TableBlock)
        self.assertEqual(table.raw, '| a | b |\n|---|---|\n| cell | d |')
        cell = next(label for label, _uri, number in links(view) if number == '4')
        self.assertTrue(press(cell, f'{MARK_LINK}3'))
        self.assertEqual(opened(view).heading.get_text(), 'T · S4')
        # Drawn again, with none: the popover goes, and so do the marks.
        view.update('End.')
        self.assertIsNone(view._cited)
        self.assertEqual(links(view), [])

    def test_the_popover_points_at_its_mark_says_what_was_cut_and_goes_with_its_view(self):
        text = 'One. Two and more words here.'
        view = self.view(text, [entry(0, 4), entry(5, 28, 'long ' * 400, 2, cut=True, url='javascript:1')])
        (label, uri, _one), (_label, second, _two) = links(view)
        first, last = label.link_place(uri), label.link_place(second)
        self.assertGreater(last.x, first.x + first.width)
        label.grab_focus()
        press(label, second)
        popover = opened(view)
        self.assertIn('The quoted words are cut here.', texts(popover))
        self.assertIsNone(popover.link)
        self.assertFalse(popover.words[0].get_selection_bounds()[0])
        _pointed, at = popover.get_pointing_to()
        self.assertEqual(at.x, last.x)
        # Closed, the keyboard is back where it was.
        popover.popdown()
        pump_until(lambda: view._cited is None, timeout=WAIT)
        self.assertIs(view.get_root().get_focus(), label)
        self.assertEqual((label.get_current_uri(), label.get_selection_bounds()[0]), (second, False))
        press(label, second)
        opened(view)
        view.get_root().set_child(None)
        self.assertIsNone(view._cited)


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class RowTests(unittest.TestCase):
    def test_an_agent_s_row_marks_a_finished_reply_alone_and_copies_it_without(self):
        timeline = tl.Timeline()
        shown(self, timeline)
        row = tl.AssistantRow(timeline)
        ours = {'citations': [{'start': 0, 'end': 4, 'text': HERON, 'artifact': 'a', 'name': 'birds.pdf', 'pages': [1, 1]}]}
        fields = {'role': 'assistant', 'text': 'Grey.', 'open': True, 'metadata': {ev.TUREEN: ours}}
        row.bind(tl.Row('s/message:m', tl.ASSISTANT, 't', dict(fields)))
        self.assertEqual(links(row), [])
        row.unbind()
        row.bind(tl.Row('s/message:m', tl.ASSISTANT, 't', dict(fields, open=False)))
        (label, uri, number), = links(row)
        self.assertEqual((label.get_text(), number), ('Grey[1].', '1'))
        with patch('src.widgets.timeline.copy_text') as copied:
            row.copy.emit('clicked')
        self.assertEqual(copied.call_args.args[1], 'Grey.')


if __name__ == '__main__':
    unittest.main()
