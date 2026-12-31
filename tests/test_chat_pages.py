"""The composer of a chat, a response and a comparison in pages (WP-378): the pages and what is on each, the fold and its
handle, the lines that stay in sight, and that what is sent and stored is what it was."""
import dataclasses
import json
import re
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from gi.repository import Adw, Gdk, Gtk

import test_ui
from provider_fixture import provider_patch
from src.context import full_words
from src.providers import OllamaProvider
from src.tab import SHARE
from src.tools import switched_off
from src.widgets.chat_input import ChatInput
from src.widgets.chat_view import ChatTab, GenerateTab
from src.widgets.comparison_view import ComparisonTab
from src.widgets.model_target import TargetPicker
from src.widgets.run_split import OPEN_DRAG, RUN_AREA_LEAST, RunSplit, page_scroller
from test_chat_view import GIF, KNOWLEDGE, WAIT, WEATHER, ViewCase
from test_mcp_client_forms import tool as unmarked
from test_mcp_runs_view import OutsideViewCase, tool as marked
from test_ui import pump_until


# What each kind of tab sent at 52fbc75, before the composer was drawn in pages, for the settings below: the params of
# `message/send`, its ids numbered in the order they come.
REQUESTS = json.loads((Path(__file__).parent / 'composer_requests.json').read_text())
SCHEMA = '{"type": "object", "properties": {"city": {"type": "string"}}}'
ONE_OF_EACH = {
    'panel': {'fields': {'system_prompt_entry': 'Be brief.', 'num_ctx_entry': '8192', 'num_predict_entry': '512',
                         'stop_entry': 'END, STOP', 'temperature_entry': '0.4', 'seed_entry': '7', 'top_k_entry': '40',
                         'top_p_entry': '0.9', 'min_p_entry': '0.05', 'keep_alive_entry': '90', 'top_logprobs_entry': '3'},
              'output': 2, 'retention': 5, 'stats': False, 'logprobs': True, 'tools': True,
              'tools_text': json.dumps([WEATHER]), 'schema_text': SCHEMA, 'tool_names': ['fetch_url']},
    'model': 'test', 'thinking': 'high', 'knowledge': KNOWLEDGE, 'query_override': 'Rain in Leeds', '_configured': True}


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class FoldedSplitTests(unittest.TestCase):
    """`RunSplit` with a composer over pages, folded to the composer."""

    def setUp(self):
        self.composer = ChatInput()
        self.pages = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, vexpand=True)
        stack = Adw.ViewStack(vexpand=True)
        self.pages.append(Adw.InlineViewSwitcher(stack=stack, homogeneous=True))
        rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        for number in range(40):
            rows.append(Gtk.Label(label=f'Row {number}'))
        stack.add_titled(page_scroller(rows), 'rows', 'Rows')
        self.pages.append(stack)
        editor = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        editor.append(self.composer)
        editor.append(self.pages)
        self.top = Gtk.Box()
        self.top.set_size_request(-1, RUN_AREA_LEAST)
        self.dragged = []
        self.split = RunSplit(self.top, editor, share=SHARE, dragged=self.drag, opens=self.opens)
        self.window = Gtk.Window(child=self.split, default_width=700, default_height=900)
        self.window.present()
        self.addCleanup(self.window.destroy)
        pump_until(self.laid, timeout=WAIT)

    def opens(self):
        return sum(child.measure(Gtk.Orientation.VERTICAL, -1)[0] for child in self.pages)

    def drag(self, folded):
        self.dragged.append(folded)
        self.fold(folded, dragged=True)

    def fold(self, folded, dragged=False):
        self.pages.set_visible(not folded)
        self.split.fold(folded, dragged)

    def laid(self):
        return (self.split.placed and self.split.get_height() > 0
                and self.top.get_height() == self.split.get_position())

    def test_folded_the_message_grows_as_it_is_typed_and_what_is_attached_shows(self):
        self.fold(True)
        pump_until(lambda: self.laid() and not self.pages.get_mapped()
                   and self.split.get_position() == self.split.get_property('max-position'), timeout=WAIT)
        text = self.composer.entry.scrolled
        before, top = text.get_height(), self.top.get_height()
        self.composer.entry.restore_draft('One\nTwo\nThree\nFour')
        pump_until(lambda: self.laid() and text.get_height() > before, timeout=WAIT)
        self.assertEqual(top - self.top.get_height(), text.get_height() - before)
        self.composer.entry.restore_draft('word ' * 2000)
        pump_until(lambda: self.laid() and text.get_height() == 184, timeout=WAIT)
        full = self.top.get_height()
        self.composer.restore_images([GIF])
        preview = self.composer.image_preview_scrolled
        pump_until(lambda: self.laid() and preview.get_mapped() and self.top.get_height() < full, timeout=WAIT)
        self.assertEqual(text.get_height(), 184)
        self.composer.restore_images([])
        self.composer.entry.restore_draft('')
        pump_until(lambda: self.laid() and not preview.get_mapped() and self.top.get_height() > full
                   and text.get_height() == before, timeout=WAIT)
        self.assertEqual(self.dragged, [])

    def test_folded_with_a_long_message_a_small_drag_leaves_it_folded_and_a_long_one_opens_it(self):
        self.fold(True)
        self.composer.entry.restore_draft('word ' * 2000)
        pump_until(lambda: self.laid() and self.composer.entry.scrolled.get_height() == 184, timeout=WAIT)
        bottom = self.split.get_position()
        self.split.set_position(bottom - OPEN_DRAG + 2)
        pump_until(lambda: self.laid() and self.split.get_position() == bottom, timeout=WAIT)
        self.assertEqual(self.dragged, [])
        self.split.set_position(300)
        pump_until(lambda: self.laid() and self.split.get_position() == 300 and self.pages.get_mapped(), timeout=WAIT)
        self.assertEqual(self.dragged, [False])
        self.split.set_position(self.split.get_property('max-position'))
        pump_until(lambda: self.dragged == [False, True] and self.laid() and not self.pages.get_mapped(), timeout=WAIT)

    def test_with_no_room_the_part_above_keeps_its_least(self):
        self.window.set_default_size(700, 300)
        self.fold(True)
        self.composer.entry.restore_draft('word ' * 2000)
        pump_until(lambda: self.laid() and self.split.get_height() <= 420
                   and self.top.get_height() == RUN_AREA_LEAST, timeout=WAIT)


class ComposerCase(ViewCase):
    """A new chat as the application's starts, with the web on."""
    STARTED = True

    def setUp(self):
        self.enterContext(patch.object(OllamaProvider, 'capabilities',
                                       dataclasses.replace(OllamaProvider.capabilities, web_search=True)))
        super().setUp()

    def response(self):
        window, _chat = self.window()
        tab = window.new_tab()
        self.tabs.append(tab)
        test_ui.wait_for_model(tab)
        return window, tab

    def comparison(self, **kept):
        self.enterContext(provider_patch('list_models', return_value=['test', 'two']))
        self.context.services.catalog.invalidate()
        window, _chat = self.window()
        tab = window._add_tab(ComparisonTab(self.context, self.context.engine, **kept))
        self.tabs.append(tab)
        if not kept.get('saved'):
            pump_until(lambda: all(p.input.get_selected_model() for p in tab.targets), timeout=WAIT)
            tab.targets[1].input.select_model('two')
            pump_until(lambda: all(not p.input.capabilities_loading for p in tab.targets) and self.context.services.idle,
                       timeout=WAIT)
        return window, tab

    def placed(self, tab):
        """The handle where the tab put it, the two parts given the height it says."""
        split = tab.editor.split
        pump_until(lambda: split.placed and split.get_height() > 0
                   and split.get_start_child().get_height() == split.get_position(), timeout=WAIT)
        return split

    def open_at(self, tab, name):
        pump_until(lambda: not tab.editor.folded and tab.editor.pages.get_visible_child_name() == name
                   and tab.editor.page_scrollers[name].get_mapped(), timeout=WAIT)

    def focus_in(self, tab, part):
        focus = tab.get_root().get_focus()
        return focus is not None and (focus is part or focus.is_ancestor(part))


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class FoldTests(ComposerCase):
    def test_a_new_chat_is_open_at_its_tools_and_a_message_taken_folds_it_and_a_reopened_one_starts_so(self):
        window, tab = self.window()
        editor = tab.editor
        self.open_at(tab, 'tools')
        self.assertRegex(self.tools_title(tab), '^Tools: 2/[0-9]+$')
        tab.options_panel.web_search_row.set_active(False)  # which a turn would ask about
        with patch.object(self.runtime.engine, 'send', side_effect=OSError('not now')):
            self.send(tab, 'Refused')
            pump_until(lambda: tab.sending is None and tab.notice.get_text(), timeout=WAIT)
        self.open_at(tab, 'tools')  # not taken
        tab.chat_input.entry.view.grab_focus()
        self.send(tab, 'One')
        pump_until(lambda: editor.folded and not editor.pages_box.get_mapped(), timeout=WAIT)
        self.settled(tab)
        self.reply(tab, 'An answer')
        self.assertTrue(editor.folded)
        self.assertTrue(self.focus_in(tab, tab.chat_input.entry))
        for part in (editor.row, tab.chat_input.entry, tab.chat_input.send_button, tab.chat_input.attach_button):
            self.assertTrue(part.get_mapped())
        self.click(editor.fold_button)
        self.open_at(tab, 'tools')
        session = tab.session_id
        self.close_tab(tab)
        again = self.reopen(window, session)
        self.settled(again)
        self.assertTrue(again.editor.folded)
        self.assertFalse(again.editor.pages_box.get_mapped())
        # Its Tools page is titled by the tools of its last turn, which are set without a word to the draft.
        pump_until(lambda: self.tools_title(again).startswith('Tools: 1/'), timeout=WAIT)

    def test_a_draft_with_no_turn_is_open_and_holds_its_settings_in_their_places(self):
        window, _first = self.window()
        draft = dict(id=str(uuid.uuid4()), mode='chat', revision=0, text='Unsent', images=[], settings=ONE_OF_EACH)
        tab = window._add_tab(ChatTab(self.context, self.context.engine, draft=draft))
        self.tabs.append(tab)
        test_ui.wait_for_model(tab)
        self.open_at(tab, 'tools')
        panel, settings = tab.options_panel, tab.editor.page_scrollers['settings']
        pump_until(lambda: panel.tool_names() == ['fetch_url'], timeout=WAIT)
        self.assertRegex(self.tools_title(tab), '^Tools: 2/[0-9]+$')  # with Manual Tools
        self.assertTrue(panel.tools_check.get_active() and panel.tools_check.is_ancestor(tab.editor.page_scrollers['tools']))
        self.assertEqual(panel.output_dropdown.get_selected(), 2)
        for name, value in ONE_OF_EACH['panel']['fields'].items():
            field = getattr(panel, name)
            self.assertTrue(field.is_ancestor(settings), name)
            self.assertEqual(field.get_text(), value)
        self.assertEqual(tab.editor.pages.get_page(tab.editor.page_scrollers['knowledge']).get_title(), 'Knowledge: On')

    def test_the_handle_starts_at_half_folds_at_the_lowest_and_the_button_opens_to_the_height_it_had(self):
        window, tab = self.window()
        split, editor = self.placed(tab), tab.editor
        height, opened = split.get_height(), 100 + editor.get_height()
        fresh = window.new_chat_tab()
        self.tabs.append(fresh)
        test_ui.wait_for_model(fresh)
        first = self.placed(fresh)
        least = fresh.editor.measure(Gtk.Orientation.VERTICAL, fresh.editor.get_width())[0]
        handle = first.get_height() - first.get_start_child().get_height() - fresh.editor.get_height()
        self.assertAlmostEqual(fresh.editor.get_height(), max((first.get_height() - handle) / 2, least + OPEN_DRAG),
                               delta=2)
        self.assertGreaterEqual(first.get_position(), RUN_AREA_LEAST)
        section = window.section_of(tab)
        section.tab_view.set_selected_page(section.tab_view.get_page(tab))
        split.set_position(height - opened)
        self.placed(tab)
        self.click(editor.fold_button)
        pump_until(lambda: not editor.pages_box.get_mapped() and split.get_position() > height - opened, timeout=WAIT)
        self.click(editor.fold_button)
        pump_until(lambda: editor.pages_box.get_mapped() and split.get_position() == height - opened, timeout=WAIT)
        split.set_position(split.get_property('max-position'))
        pump_until(lambda: editor.folded and not editor.fold_button.get_active(), timeout=WAIT)
        split.set_position(200)
        self.open_at(tab, 'tools')
        self.assertTrue(editor.fold_button.get_active())
        self.assertGreaterEqual(tab.timeline.get_size_request().height, RUN_AREA_LEAST)

    def test_folding_with_the_focus_in_a_page_puts_it_on_the_button_and_opening_leaves_it(self):
        _window, tab = self.window()
        editor = tab.editor
        editor.show_page('settings')
        pump_until(tab.options_panel.temperature_entry.get_mapped, timeout=WAIT)
        tab.options_panel.temperature_entry.grab_focus()
        self.assertTrue(self.focus_in(tab, editor.pages_box))
        editor.fold()
        pump_until(lambda: not editor.pages_box.get_mapped(), timeout=WAIT)
        self.assertTrue(self.focus_in(tab, editor.fold_button))
        tab.chat_input.entry.view.grab_focus()
        editor.fold(False)
        self.open_at(tab, 'settings')
        self.assertTrue(self.focus_in(tab, tab.chat_input.entry))

    def test_a_comparison_folds_as_it_is_taken_and_opens_reopened_folded(self):
        _window, tab = self.comparison()
        self.open_at(tab, 'knowledge')
        self.send(tab, 'Compare')
        pump_until(lambda: tab.editor.folded and tab.request is None and self.runtime.engine.idle, timeout=WAIT)
        pump_until(lambda: not tab.editor.get_visible(), timeout=WAIT)
        page = test_ui.store_reads.conversation_page(self.storage, tab.strategy.chat_id)
        _window, again = self.comparison(saved=page)
        pump_until(lambda: not again.loading, timeout=WAIT)
        self.assertTrue(again.editor.folded)


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class PageTests(ComposerCase):
    def pages(self, tab, places):
        """The pages of `places` and no other, in order, each with its controls, on screen and focusable."""
        editor = tab.editor
        self.assertEqual([page.get_name() for page in editor.pages.get_pages()], list(places))
        for name, controls in places.items():
            editor.show_page(name)
            self.open_at(tab, name)
            for control in controls:
                self.assertTrue(control.is_ancestor(editor.page_scrollers[name]), control)
                pump_until(control.get_mapped, timeout=WAIT)
                self.assertTrue(control.grab_focus(), control)
                self.assertTrue(self.focus_in(tab, control), control)

    def settings(self, panel):
        return (panel.system_prompt_entry, panel.output_dropdown, panel.temperature_entry, panel.keep_alive_dropdown,
                panel.logprobs_check, panel.stats_check)

    def test_a_chat_s_pages_and_the_search_of_its_tools(self):
        _window, tab = self.window()
        panel = tab.options_panel
        tab.editor.show_page('context')
        pump_until(lambda: tab.editor.context_label.get_text(), timeout=WAIT)
        self.pages(tab, {'knowledge': (tab.knowledge_control.toggle,),
                         'tools': (panel.tool_search, panel._tool_switches['fetch_url'], panel.web_search_row,
                                   panel.tools_check),
                         'settings': self.settings(panel), 'context': (tab.editor.context_label,)})
        groups = panel.settings_content
        self.assertIs(panel.system_group, groups.get_first_child())
        self.assertIs(panel.output_group, panel.system_group.get_next_sibling())
        tab.editor.show_page('tools')
        row = panel._tool_switches['fetch_url']
        panel.tool_search.set_text(row.get_title().upper())
        pump_until(lambda: [each.get_title() for each in panel._tool_switches.values() if each.get_visible()]
                   == [row.get_title()], timeout=WAIT)
        self.assertRegex(self.tools_title(tab), '^Tools: 2/')
        panel.tool_search.set_text('')
        pump_until(lambda: all(each.get_visible() for each in panel._tool_switches.values()), timeout=WAIT)

    serve = OutsideViewCase.serve

    def counts(self, tab, server):
        """The composer's own count, what the group of the server says, and what a chat's model would be told of the server:
        how many are on, and how many of its tools a chat can choose."""
        panel = tab.options_panel
        told = next((each for each in switched_off.counted(
            self.runtime.context, SimpleNamespace(names=panel.tool_names), chat=True) if each['serverId'] == server), None)
        return (self.tools_title(tab), panel.tool_switches.groups[server].get_subtitle(),
                None if told is None else (told['on'], told['on'] + told['off']))

    def test_the_total_is_of_the_tools_a_chat_can_choose_whatever_is_searched_and_after_a_changed_mark(self):
        _window, tab = self.window()
        panel = tab.options_panel
        switches = panel.tool_switches
        pump_until(lambda: panel.tools_on() is not None, timeout=WAIT)
        on, total = panel.tools_on()
        self.assertEqual(total, len(panel.tool_list) + 2)  # Tureen's own, the host's search and Manual Tools
        notion = self.serve('notion', marked('find'), marked('read'), unmarked('write'), marked('change', read_only=False))
        pump_until(lambda: notion in switches.groups, timeout=WAIT)

        def title(more, chosen=0):
            return f'Tools: {on + chosen}/{total + more}'
        self.assertEqual(self.counts(tab, notion), (title(2), '0 of 2 chosen for chat · 2 more in Agents', (0, 2)))
        switches.server_switches[notion].set_active(True)
        # With each on, a chat's model is told of none switched off.
        full = (title(2, 2), '2 of 2 chosen for chat · 2 more in Agents', None)
        pump_until(lambda: self.counts(tab, notion) == full, timeout=WAIT)
        # A search for one a chat cannot choose shows it, with why, and leaves both counts and the switch.
        panel.tool_search.set_text('write')
        pump_until(lambda: [name for name, row in switches.switches.items() if row.get_visible()] == ['notion__write'],
                   timeout=WAIT)
        self.assertFalse(switches.switches['notion__write'].get_sensitive())
        self.assertTrue(switches.groups[notion].get_visible() and switches.switches['notion__write'].get_subtitle())
        self.assertEqual(self.counts(tab, notion), full)
        switches.server_switches[notion].set_active(False)
        pump_until(lambda: self.counts(tab, notion) == (title(2), '0 of 2 chosen for chat · 2 more in Agents', (0, 2)),
                   timeout=WAIT)
        switches.server_switches[notion].set_active(True)
        pump_until(lambda: self.counts(tab, notion) == full, timeout=WAIT)
        panel.tool_search.set_text('')
        pump_until(lambda: all(row.get_visible() for row in switches.switches.values()), timeout=WAIT)
        self.assertEqual(self.counts(tab, notion), full)
        # The server marks one more, and that is accepted: a chat can choose it, and has not.
        listed = [marked('find'), marked('read'), marked('write'), marked('change', read_only=False)]
        self.runtime.engine.write(lambda: self.storage.db.servers.keep_tool_list(notion, {
            each['name']: (each, f'notion-{each["name"]}' + ('-2' if each['name'] == 'write' else '')) for each in listed}))
        self.runtime.engine.accept_server_tools({'id': notion, 'tools': ['write']})
        pump_until(lambda: 'notion__write' in switches.switches and self.counts(tab, notion) ==
                   (title(3, 2), '2 of 3 chosen for chat · 1 more in Agents', (2, 3)), timeout=WAIT)
        self.assertFalse(switches.server_switches[notion].get_active())

    def test_a_restored_draft_does_not_switch_on_a_tool_a_chat_cannot_choose(self):
        notion = self.serve('notion', marked('find'), unmarked('write'))
        window, _first = self.window()
        settings = {**ONE_OF_EACH, 'panel': {**ONE_OF_EACH['panel'],
                                             'tool_names': ['fetch_url', 'notion__write', 'notion__find']}}
        draft = dict(id=str(uuid.uuid4()), mode='chat', revision=0, text='Unsent', images=[], settings=settings)
        tab = window._add_tab(ChatTab(self.context, self.context.engine, draft=draft))
        self.tabs.append(tab)
        test_ui.wait_for_model(tab)
        panel = tab.options_panel
        pump_until(lambda: sorted(panel.tool_names()) == ['fetch_url', 'notion__find'], timeout=WAIT)
        self.assertFalse(panel.tool_switches.switches['notion__write'].get_active())
        self.assertEqual(panel.tool_switches.groups[notion].get_subtitle(), '1 of 1 chosen for chat · 1 more in Agents')
        self.assertRegex(self.tools_title(tab), '^Tools: 3/')  # with Manual Tools

    def test_a_response_s_and_a_comparison_s_pages(self):
        _window, tab = self.response()
        self.open_at(tab, 'settings')
        self.assertFalse(tab.editor.compact_button.get_visible())
        tab.editor.show_page('context')
        pump_until(lambda: tab.editor.context_label.get_text(), timeout=WAIT)
        self.pages(tab, {'settings': self.settings(tab.options_panel), 'context': (tab.editor.context_label,)})
        _window, tab = self.comparison()
        self.pages(tab, {'knowledge': (tab.knowledge_control.toggle,), 'settings': self.settings(tab.options_panel)})
        for button in (tab.editor.fold_button, tab.editor.menu_button):
            self.assertTrue(button.get_mapped())
        self.assertFalse(tab.options_panel.host_row.get_mapped() or tab.chat_input.model_dropdown.get_mapped())

    def test_the_row_wraps_in_a_narrow_window_and_cuts_nothing(self):
        window, tab = self.window()
        window.set_default_size(360, 800)
        pump_until(lambda: window.get_width() <= 400, timeout=WAIT)
        self.placed(tab)
        row, tops = tab.editor.row, set()
        child = row.get_first_child()
        while child is not None:
            if child.get_visible():
                found, box = child.compute_bounds(tab)
                self.assertTrue(found)
                self.assertGreaterEqual(box.get_x(), 0)
                self.assertLessEqual(box.get_x() + box.get_width(), tab.get_width() + 1)
                tops.add(box.get_y())
            child = child.get_next_sibling()
        self.assertGreater(len(tops), 1)
        for name in tab.editor.page_scrollers:
            tab.editor.show_page(name)
            self.open_at(tab, name)
            self.assertLessEqual(tab.editor.measure(Gtk.Orientation.HORIZONTAL, -1)[0], 360)

    def test_tab_goes_through_it_in_the_order_it_is_drawn(self):
        window, tab = self.window()
        editor = tab.editor
        self.open_at(tab, 'tools')
        self.type(tab, 'Something to send')
        parts, passed = (editor.row, tab.chat_input, editor.switcher, editor.pages), []
        editor.fold_button.grab_focus()
        for _step in range(40):
            place = next((index for index, part in enumerate(parts) if self.focus_in(tab, part)), None)
            if place is None:
                break
            if not passed or passed[-1] != place:
                passed.append(place)
            window.get_focus().emit('move-focus', Gtk.DirectionType.TAB_FORWARD)
        self.assertEqual(passed, [0, 1, 2, 3])

    def test_the_menu_has_compact_and_discard_draft(self):
        _window, tab = self.window()
        self.assertFalse(tab.compact_button.get_sensitive())  # nothing sent yet
        self.assertFalse(tab.compact_button.get_mapped() or tab.discard_button.get_mapped())
        self.type(tab, 'Let go')
        self.click(tab.discard_button)
        pump_until(lambda: tab.chat_input.entry.read_draft() == '', timeout=WAIT)
        pump_until(lambda: not tab.discard_button.get_mapped(), timeout=WAIT)
        tab.options_panel.web_search_row.set_active(False)
        self.send(tab, 'One')
        self.settled(tab)
        self.click(tab.compact_button)
        pump_until(lambda: tab.compact_dialog is not None, timeout=WAIT)
        tab.compact_dialog.force_close()
        pump_until(lambda: tab.compact_dialog is None, timeout=WAIT)


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class WrongValueTests(ComposerCase):
    def test_a_wrong_value_at_send_opens_the_settings_at_the_field(self):
        _window, tab = self.window()
        panel = tab.options_panel
        panel.top_logprobs_entry.set_text('many')
        panel.logprobs_check.set_active(True)
        tab.editor.fold()
        self.send(tab, 'Keep this')
        self.open_at(tab, 'settings')
        self.assertTrue(self.focus_in(tab, panel.top_logprobs_entry))
        self.assertTrue(panel.field_errors['top_logprobs_entry'].get_visible())
        scroller = tab.editor.page_scrollers['settings']

        def in_view():
            found, box = panel.top_logprobs_entry.compute_bounds(scroller)
            return found and box.get_y() >= 0 and box.get_y() + box.get_height() <= scroller.get_height()
        pump_until(in_view, timeout=WAIT)
        self.assertIsNone(panel._settings_dialog)
        self.assertEqual((tab.chat_input.entry.read_draft(), self.chat.call_count), ('Keep this', 0))

    def test_a_wrong_schema_and_wrong_manual_tools_open_their_dialog_over_their_page(self):
        _window, tab = self.window()
        panel = tab.options_panel
        panel.schema_text = '{'
        panel.output_dropdown.set_selected(2)
        tab.editor.fold()
        self.send(tab, 'Keep this')
        self.open_at(tab, 'settings')
        pump_until(lambda: panel._schema_dialog is not None and panel._schema_dialog.error_label.get_visible(), timeout=WAIT)
        panel._schema_dialog.close()
        pump_until(lambda: panel._schema_dialog is None, timeout=WAIT)
        panel.output_dropdown.set_selected(0)
        panel.tools_text = '['
        panel.tools_check.set_active(True)
        tab.editor.fold()
        self.click(tab.chat_input.send_button)
        self.open_at(tab, 'tools')
        pump_until(lambda: panel._tools_dialog is not None and panel._tools_dialog.error_label.get_visible(), timeout=WAIT)
        panel._tools_dialog.close()
        pump_until(lambda: panel._tools_dialog is None, timeout=WAIT)
        self.assertEqual(self.chat.call_count, 0)

    def test_a_participant_s_advanced_settings_open_and_a_wrong_value_opens_them(self):
        picker = TargetPicker(self.context, lambda *args: None, participant=True)
        window = Adw.Window(content=picker, default_width=500, default_height=700)
        self.addCleanup(window.destroy)
        self.addCleanup(picker.input.cancel_fetches)
        window.present()
        self.click(picker.settings_button)
        pump_until(lambda: picker.panel._settings_dialog is not None and picker.panel._settings_dialog.get_mapped(),
                   timeout=WAIT)
        picker.panel._settings_dialog.close()
        pump_until(lambda: picker.panel._settings_dialog is None, timeout=WAIT)


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class ContextTests(ComposerCase):
    def test_it_is_measured_only_while_its_page_is_shown_and_the_pages_open(self):
        _window, tab = self.window()
        asked, real = [], tab.editor.estimate

        def estimate(*args):
            asked.append(args)
            real(*args)
        tab.editor.estimate = estimate
        self.type(tab, 'One')
        self.assertEqual(asked, [])
        tab.editor.show_page('context')
        self.assertEqual(len(asked), 1)
        self.type(tab, 'One two')
        made = len(asked)
        self.assertGreater(made, 1)
        tab.editor.fold()
        self.type(tab, 'One two three')
        self.assertEqual(len(asked), made)
        tab.editor.fold(False)
        self.assertEqual(len(asked), made + 1)

    def test_a_message_that_nearly_fills_it_is_said_by_the_message_with_compact(self):
        _window, tab = self.window()
        tab.options_panel.web_search_row.set_active(False)
        tab.options_panel.num_ctx_entry.set_text('16')
        self.send(tab, 'A prompt long enough to fill a context of sixteen tokens and more, many times over. ' * 4)
        self.settled(tab)
        line = tab.editor.offer_label
        pump_until(line.get_mapped, timeout=WAIT)
        self.assertEqual(line.get_text(), full_words({'near_share': 80}))
        self.assertTrue(tab.editor.folded)
        self.click(tab.editor.offer_button)
        pump_until(lambda: tab.compact_dialog is not None, timeout=WAIT)
        tab.compact_dialog.force_close()
        pump_until(lambda: tab.compact_dialog is None, timeout=WAIT)


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class RequestTests(ViewCase):
    maxDiff = None

    def sent(self, make, mode):
        window, _tab = self.window()
        draft = dict(id=str(uuid.uuid4()), mode=mode, revision=0, text='How is the weather?', images=[],
                     settings=ONE_OF_EACH)
        if mode == 'comparison':
            draft['targets'] = [{'model': 'test'}, {'model': 'test'}]
        tab = window._add_tab(make(self.context, self.context.engine, draft=draft))
        self.tabs.append(tab)
        if mode == 'comparison':
            pump_until(lambda: all(p.input.get_selected_model() == 'test' and not p.input.capabilities_loading
                                   for p in tab.targets) and self.context.services.idle, timeout=WAIT)
        else:
            test_ui.wait_for_model(tab)
            pump_until(lambda: mode != 'chat' or not tab.options_panel.tools_unread(), timeout=WAIT)
        kept, asked = tab.read_draft(), []

        def send(params):
            asked.append(params)
            raise OSError('not now')
        with patch.object(self.runtime.engine, 'send', side_effect=send), \
                patch.object(self.context.engine, 'check_sources', return_value={}), \
                patch('src.widgets.comparison_view.check_targets'):
            self.click(tab.chat_input.send_button)
            pump_until(lambda: asked and tab.error == 'not now', timeout=WAIT)
        # A comparison's models are its targets'.
        self.assertEqual({name: value for name, value in kept['settings'].items() if name != 'host_id'},
                         dict(ONE_OF_EACH, model=None if mode == 'comparison' else 'test'))
        words = json.dumps(asked[0], sort_keys=True, ensure_ascii=False)
        ids = {}
        return json.loads(re.sub(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}',
                      lambda found: ids.setdefault(found.group(0), f'id-{len(ids)}'), words))

    def test_a_draft_kept_before_is_sent_as_it_was_and_kept_as_it_was(self):
        makes = {'chat': ChatTab, 'generate': GenerateTab, 'comparison': ComparisonTab}
        for mode, make in makes.items():
            with self.subTest(mode=mode):
                self.assertEqual(self.sent(make, mode), REQUESTS[mode])


if __name__ == '__main__':
    unittest.main()
