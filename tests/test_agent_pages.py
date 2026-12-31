"""The Agents tab's editor drawn again (step 11, WP-268): the agent's row with Thinking beside the model and the menu,
Run at the task's right, the folders under it in a scroller of their own (WP-429), with nothing that opens; and one
kind of agent: a new tab's file tools on with Run waiting for a folder, the preset a run is sent following the working
folder, a draft and a session opened with every value, an old Conductor's session as it was, and no New Conductor
anywhere. Then the lower half folded to one line and opened again (WP-269): its button, the height it opens to, a
drag to its lowest, Run folding it once sent, an approval card read whole folded, and the line's words, Run and Stop.
And how much of a tall window a new chat's editor has, a half (WP-384), and an agent's, two fifths (WP-431); and the side
pane's ten buttons in a window as low as it goes.
A real window over a real engine, the host's chat scripted. Needs a display."""
from gettext import gettext as _, ngettext
import os
import tempfile
import threading
import unittest
import uuid
from unittest.mock import patch

from gi.repository import Adw, Gdk, GLib, Gtk, Pango

import store_reads
import test_ui
from src.agent import presets
from src.agent.loop import AgentKind
from src.engine import records as rec
from src.settings_policy import CHAT_TOOL_ROUNDS, COST_BUDGET, MAX_MINUTES, MAX_TOOL_CALLS, MAX_TURNS, unstopped_words
from src.settings_registry import (ASSUMED_CONTEXT, AUTOCOMPACT, CHAT_AUTOCOMPACT, LIMIT_KEYS, LIMIT_ROWS, MAX_OUTPUT, MAX_RESULT,
                                   NOTIFY_AGENT_MESSAGE, READING_FACTOR, RESULT_SHARE, SUMMARY_KEPT, SUMMARY_LIMITS,
                                   SUMMARY_MODEL)
from src.widgets.run_split import OPEN_DRAG
from src.widgets.session_guards import ASKING
from src.window import TureenWindow
from test_agent_view import WAIT, AgentCase, made, strings
from test_chat_view import answer, calls, find, script, silent
from test_ui import pump_until

# The handle's thickness at most, in pixels: what a tab's height leaves beside its two parts.
HANDLE = 8


def walk(widget, popovers=True):
    """`widget` and every widget in it; without `popovers`, not those of a popover, which shows over the page."""
    yield widget
    child = widget.get_first_child()
    while child is not None:
        if popovers or not isinstance(child, Gtk.Popover):
            yield from walk(child, popovers)
        child = child.get_next_sibling()


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class AgentPagesTests(AgentCase):
    SIZE = (1374, 1047)  # of the screenshot's window (`sized`)

    def setUp(self):
        super().setUp()
        temp = tempfile.TemporaryDirectory(prefix='tureen-agent-pages-')
        self.addCleanup(temp.cleanup)
        root = os.path.realpath(temp.name)
        self.work, self.other = (os.path.join(root, name) for name in ('work', 'other'))
        for folder in (self.work, self.other):
            os.makedirs(folder)

    def sized(self):
        """A window of the screenshot's size, and its first tab's model read."""
        window = TureenWindow(context=self.runtime.window_context())
        self.windows.append(window)
        self.lowest = window.get_size_request().height  # the window's own least height
        self.frame = (0, 0)
        self.resize(window, *self.SIZE)
        window.present()
        first = window.tab_view.get_nth_page(0).get_child()
        self.tabs.append(first)
        test_ui.wait_for_model(first)
        # X11 gives a window less than it asks, by what it keeps for the window's frame: asked again with that added.
        pump_until(lambda: window.get_width() > 0 and window.get_height() > 0, timeout=WAIT)
        self.frame = (self.SIZE[0] - window.get_width(), self.SIZE[1] - window.get_height())
        self.resize(window, *self.SIZE)
        return window

    def resize(self, window, width, height):
        """The window asked for `width` by `height` pixels, with what the display keeps of it (`frame`, measured by
        `sized`); once it is shown, waited for. Broadway's screen is 1024 by 768, which a window's default size is held
        to; a size asked for is not."""
        asked = (width + self.frame[0], height + self.frame[1])
        window.set_size_request(*asked)
        window.set_default_size(*asked)
        if window.get_mapped():
            pump_until(lambda: (window.get_width(), window.get_height()) == (width, height), timeout=WAIT)

    def ready(self, tab):
        pump_until(lambda: not tab.tools_unread() and tab.switches.switches and tab.folders.loaded
                   and self.context.services.idle, timeout=WAIT)
        return tab

    def request(self, tab):
        session = self.runtime.engine.get_session({'contextId': tab.strategy.chat_id})
        return (session['settings'] or {}).get('request') or {}

    def sent(self, tab):
        """The newest run's request record, as the engine keeps it."""
        return self.storage.db.runs.get_run(self.newest(tab))['request']

    def test_the_tools_panel_shows_six_rows_in_a_window_of_its_size(self):
        window = self.sized()
        tab = self.ready(self.opened(window.new_agent_tab()))
        self.six_rows(window, tab)

    def test_a_new_chat_s_editor_has_half_of_a_tall_window_and_a_new_agent_s_two_fifths(self):
        window = self.sized()
        self.resize(window, 1374, 1300)
        chat = window.new_chat_tab()
        self.tabs.append(chat)
        test_ui.wait_for_model(chat)
        found = [self.given_of(chat, chat.editor.split)]
        agent = self.ready(self.opened(window.new_agent_tab()))
        found.append(self.given_of(agent, agent.split))
        self.assertEqual(found[0][1], found[1][1])
        for (given, height, least), share in zip(found, (1 / 2, 2 / 5)):
            self.assertLess(least + OPEN_DRAG, height * share, found)  # so its least height does not decide
            self.assertLessEqual(abs(given - height * share), HANDLE, found)

    def given_of(self, tab, split):
        """The height a new tab's editor is given, its margins with it, the tab's height, and the editor's least."""
        editor = tab.editor
        pump_until(lambda: split.placed and split.get_height() > 0
                   and split.get_start_child().get_height() == split.get_position(), timeout=WAIT)
        return (editor.get_height() + editor.get_margin_top() + editor.get_margin_bottom(), tab.get_height(),
                editor.measure(Gtk.Orientation.VERTICAL, editor.get_width())[0])

    def test_a_saved_agent_s_long_name_chosen_costs_the_tools_panel_none_of_its_six_rows(self):
        """WP-272: the agent's drop-down, with a saved agent chosen whose name is longer than it shows, ellipsized,
        neither widens the agent's row past the picker's room nor lowers the tools, in the side pane since WP-415."""
        name = 'A saved agent whose name is much longer than the drop-down shows'
        stored = self.runtime.engine.put_agent({'document': {'format': 1, 'name': name}})['agent']
        window = self.sized()
        tab = self.ready(self.opened(window.new_agent_tab(stored['id'])))
        pump_until(lambda: tab._agent is not None and tab.agent_choice.get_selected() == 2
                   and not tab._agents_reading and tab.agent_choice.get_mapped(), timeout=WAIT)
        self.assertEqual(strings(tab.agent_choice), [_('Agent'), _('Small Model'), name])
        self.six_rows(window, tab)
        self.assertLessEqual(tab.agent_row.get_height(), tab.picker.get_height())

    def six_rows(self, window, tab):
        """The Tools panel of `tab`, in a window of the screenshot's size, has the tab's whole height and shows six rows of
        tools under its search, not scrolled."""
        self.assertEqual((window.get_width(), window.get_height()), self.SIZE)
        self.show_panel(tab, 'tools')
        scroller, rows = tab.tools_panel, list(tab.switches.switches.values())[:6]
        pump_until(lambda: tab.split.placed and tab.timeline.get_height() == tab.split.get_position()
                   and all(row.get_mapped() and row.get_height() > 0 for row in rows), timeout=WAIT)
        found, sixth = rows[-1].compute_bounds(scroller)
        self.assertTrue(found)
        said = (scroller.get_height(), sixth.get_y(), sixth.get_height(), tab.get_height())
        self.assertEqual((scroller.get_height(), scroller.get_vadjustment().get_value()), (tab.get_height(), 0), said)
        self.assertLessEqual(sixth.get_y() + sixth.get_height(), scroller.get_height(), said)

    def test_neither_the_folders_nor_the_tools_hold_an_expander_or_a_scroller_of_their_own(self):
        window, _first = self.window()
        tab = self.ready(self.opened(window.new_agent_tab()))
        pump_until(lambda: tab.guards.roles is not None and tab.guards.pickers, timeout=WAIT)
        self.show_folders(tab)
        scroller = tab.folders_scroller
        self.assertTrue(tab.folders.is_ancestor(scroller))
        self.assertEqual(scroller.get_policy(), (Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC))
        self.assertEqual(scroller.get_max_content_height(), -1)
        self.assertFalse([widget for widget in walk(scroller.get_child(), popovers=False)
                          if isinstance(widget, (Gtk.Expander, Adw.ExpanderRow, Gtk.ScrolledWindow))])
        # The tools, in the side pane (WP-415), the lower half folded: Tureen's own, then the file tools' group with its one
        # switch.
        tab.fold()
        self.show_panel(tab, 'tools')
        self.assertEqual(tab.tools_panel.get_policy(), (Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC))
        self.assertFalse([widget for widget in walk(tab.tools_panel.get_child(), popovers=False)
                          if isinstance(widget, (Gtk.Expander, Adw.ExpanderRow, Gtk.ScrolledWindow))])
        files = tab.switches.files_switch
        self.assertTrue(files.get_active())
        self.assertEqual(tab.switches.files_group.get_title(), _('Files and Commands'))
        self.assertIn('read', tab.switches.files)
        self.assertEqual(tab.side.buttons['tools'].get_tooltip_text(), _('Tools'))
        self.assertEqual(tab.side.counts['tools'].get_text(), f'{len(tab.switches.on())}/{len(tab.switches.switches)}')
        # The search shows the rows whose title holds what is written, and the groups with one.
        tab.tool_search.set_text('Read')
        pump_until(lambda: tab.switches.words == 'Read', timeout=WAIT)
        shown = [name for name, row in tab.switches.switches.items() if row.get_visible()]
        self.assertTrue(shown)
        self.assertTrue(all('read' in tab.switches.switches[name].get_title().casefold() for name in shown))
        tab.tool_search.set_text('')
        pump_until(lambda: all(row.get_visible() for row in tab.switches.switches.values()), timeout=WAIT)
        # The menu, the search, Thinking, the group's switch and a further folder's remove button have names a screen
        # reader says.
        for widget in (tab.menu_button, tab.tool_search, files, tab.picker.input.thinking_dropdown):
            self.assertTrue(Gtk.test_accessible_has_property(widget, Gtk.AccessibleProperty.LABEL), widget)

    def test_thinking_sits_right_of_the_model_in_the_agent_s_row_and_run_at_the_task_s_right(self):
        # In a window with room for the row on one line: at the default width, 900 px since step 22 (WP-420), with the side
        # pane's strip beside the run, the row wraps and Thinking stands under the model (CI, 2026-12-28).
        window = self.sized()
        tab = self.ready(self.opened(window.new_agent_tab()))
        model, thinking = tab.picker.input.model_dropdown, tab.picker.input.thinking_dropdown
        pump_until(lambda: thinking.get_mapped() and thinking.get_width() > 0
                   and model.get_width() > 0, timeout=WAIT)
        self.assertTrue(thinking.is_ancestor(tab.agent_row) and model.is_ancestor(tab.agent_row))
        self.assertIs(tab.thinking_cell.get_parent(), model.get_parent().get_parent().get_parent())
        found, listed = thinking.compute_bounds(tab.agent_row)
        found_model, dropped = model.compute_bounds(tab.agent_row)
        self.assertTrue(found and found_model)
        self.assertGreater(listed.get_x(), dropped.get_x() + dropped.get_width() - 1,
                           (listed.get_x(), listed.get_width(), dropped.get_x(), dropped.get_width()))
        self.assertLess(listed.get_y(), dropped.get_y() + dropped.get_height())
        self.assertGreater(listed.get_y() + listed.get_height(), dropped.get_y())
        self.assertTrue(tab.menu_button.is_ancestor(tab.agent_row))
        # Run, and Stop in its place, in the task's row at its right.
        self.assertIs(tab.run_button.get_parent(), tab.chat_input.entry.get_parent())
        self.assertIs(tab.stop_button.get_parent(), tab.run_button.get_parent())
        found, run = tab.run_button.compute_bounds(tab.editor)
        found_entry, entry = tab.chat_input.entry.compute_bounds(tab.editor)
        self.assertTrue(found and found_entry)
        self.assertGreater(run.get_x(), entry.get_x() + entry.get_width() - 1)
        # The menu holds the draft's and the run's actions, and closes as one is clicked.
        popover = tab.menu_button.get_popover()
        for button in (tab.discard_button, tab.save_run_button, tab.save_task_button, tab.revert_all_button):
            self.assertTrue(button.is_ancestor(popover))
        tab.menu_button.popup()
        pump_until(lambda: tab.discard_button.get_mapped(), timeout=WAIT)
        tab.discard_button.emit('clicked')
        pump_until(lambda: not popover.get_visible(), timeout=WAIT)

    def test_a_new_tab_waits_for_a_folder_while_a_file_tool_is_on_and_sends_no_preset(self):
        self.storage.db.folders.add(self.work, trust='ask')
        window, _first = self.window()
        tab = self.ready(self.opened(window.new_agent_tab()))
        tab.chat_input.entry.restore_draft('Look around.')
        tab.draft.changed()
        words = _('A file tool is on, so the run needs a working folder. Choose one under the task, or switch '
                  'off Files and Commands under Tools in the side pane.')
        pump_until(lambda: tab.folders.note.get_text() == words and tab.folders.note.get_mapped(), timeout=WAIT)
        self.assertFalse(tab.run_button.get_sensitive())
        self.assertFalse(tab.works_in_folders())
        # Files and Commands off: no folder is needed, and the run is sent none of them, and no preset.
        tab.switches.files_switch.set_active(False)
        self.assertFalse([name for name in tab.switches.files if tab.switches.switches[name].get_active()])
        pump_until(lambda: tab.run_button.get_sensitive() and not tab.folders.note.get_visible(), timeout=WAIT)
        self.begin(tab, 'Look around.', answer('Looked.'))
        self.settled(tab)
        record = self.sent(tab)
        self.assertNotIn('preset', record)
        self.assertFalse(set(record['tools']) & set(tab.switches.files))
        # No folder, and no further folder named: the run's folders are none, whatever the session keeps (WP-270).
        self.assertEqual(('folder' in record, record['allowedFolders']), (False, []))
        self.assertNotIn('preset', self.request(tab))
        # On again, with a working folder: the file tools and the folder sent, and still no preset.
        tab.switches.files_switch.set_active(True)
        pump_until(lambda: not tab.run_button.get_sensitive() and tab.folders.note.get_text() == words, timeout=WAIT)
        self.show_folders(tab)
        pump_until(lambda: len(strings(tab.folders.working_choice)) == 2, timeout=WAIT)
        tab.folders.working_choice.set_selected(1)
        pump_until(lambda: tab.works_in_folders() and self.request(tab).get('folder') == self.work, timeout=WAIT)
        self.assertNotIn('preset', self.request(tab))
        first = self.newest(tab)
        self.begin(tab, 'Read the notes.', answer('Read.'))
        pump_until(lambda: self.newest(tab) != first, timeout=WAIT)
        self.settled(tab)
        record = self.sent(tab)
        self.assertEqual(('preset' in record, record['folder']), (False, self.work))
        self.assertTrue(set(tab.switches.files) <= set(record['tools']))

    def test_files_and_commands_holds_the_file_tools_alone_and_a_run_with_no_folder_has_an_agent_s_others(self):
        """An agent's tools that are no file tools and that Tureen's list leaves out are rows of the plain list, which
        Files and Commands does not switch and no folder is needed for."""
        others = {'read_resource', 'create_collection', 'add_to_collection', 'notify', 'remember', 'recall', 'forget', 'create_skill'}
        self.storage.db.folders.add(self.work, trust='trusted')
        window, _first = self.window()
        tab = self.ready(self.opened(window.new_agent_tab()))
        switches, default = tab.switches, {tool['name'] for tool in tab._default_tools}
        files = default & set(presets.FILE_TOOLS)
        self.assertTrue({'read', 'write', 'edit'} <= files)
        self.assertEqual(set(switches.files), files)
        self.assertEqual({name for name, row in switches.switches.items() if row in switches.files_group.rows}, files)
        self.assertLessEqual(others, set(switches.on()))
        self.assertEqual([switches.switches[name].get_parent() for name in others], [switches.list] * len(others))
        # As it came: nothing is named, and a file tool on waits for a folder.
        self.assertEqual((tab.tool_names(), tab.needs_folder()), (None, True))
        before = set(switches.on())
        switches.files_switch.set_active(False)
        self.assertEqual(set(switches.on()), before - files)
        self.assertEqual((tab.needs_folder(), tab.folder_chosen()), (False, True))
        # Run with no folder, where a server can be read: offered these and no file tool.
        with patch.object(AgentKind, '_reads_resources', return_value=True):
            self.begin(tab, 'Look around.', answer('Looked.'))
            self.reach(tab, rec.COMPLETED)
            self.settled(tab)
        self.assertNotIn('folder', self.sent(tab))
        self.assertEqual(set(self.offered()) & (others | files), others)
        self.assertEqual(set(self.sent(tab)['tools']) & (others | files), others)
        # With notify's switch in Preferences off and no server to read: the page lists both, a run is offered neither.
        self.runtime.engine.set_setting({'key': NOTIFY_AGENT_MESSAGE, 'value': False})
        tab._read_default()
        self.ready(tab)
        self.assertLessEqual(others, set(switches.on()))
        first = self.newest(tab)
        self.begin(tab, 'Once more.', answer('Looked.'))
        pump_until(lambda: self.newest(tab) != first, timeout=WAIT)
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.assertEqual(set(self.offered()) & (others | files), {'create_collection', 'add_to_collection',
                                                                      'remember', 'recall', 'forget', 'create_skill'})
        self.runtime.engine.clear_setting({'key': NOTIFY_AGENT_MESSAGE})
        # A new tab with a folder and its switches as they came: no tools named, and the run has them all.
        tab = self.ready(self.opened(window.new_agent_tab()))
        self.show_folders(tab)
        pump_until(lambda: len(strings(tab.folders.working_choice)) == 2, timeout=WAIT)
        tab.folders.working_choice.set_selected(1)
        pump_until(lambda: tab.works_in_folders() and tab.folder_chosen(), timeout=WAIT)
        self.assertIsNone(tab.tool_names())
        self.begin(tab, 'Look here.', answer('Looked.'))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.assertNotIn('tools', self.request(tab))
        self.assertLessEqual(others | files, set(self.sent(tab)['tools']))
        self.assertLessEqual((others - {'read_resource'}) | files, set(self.offered()))

    def test_run_waits_while_the_tools_are_read_and_says_so_when_the_folders_cannot_be(self):
        engine = self.context.engine
        gate, real = threading.Event(), engine.list_tools
        self.addCleanup(gate.set)

        def held(params=None):
            if params and params.get('preset'):
                gate.wait(WAIT)  # the tab's own read of the New Agent's list, held
            return real(params) if params is not None else real()

        def failing(params=None):
            raise OSError('not now')
        window, _first = self.window()
        with patch.object(engine, 'list_tools', held), patch.object(engine, 'list_folders', failing):
            tab = window.new_agent_tab()
            self.agents.append(tab)
            tab.chat_input.entry.restore_draft('Look around.')
            tab.draft.changed()
            pump_until(lambda: tab.picker.input.get_selected_model() == 'test'
                       and not tab.picker.input.capabilities_loading and tab.folders.failed, timeout=WAIT)
            # Whether a file tool is on is not known yet: Run waits, and no names are kept for the session.
            self.assertTrue(tab.tools_unread())
            self.assertEqual(tab.switches.files, [])
            self.assertFalse(tab.run_button.get_sensitive())
            self.assertIsNone(tab.tool_names())
            gate.set()
            pump_until(lambda: not tab.tools_unread() and tab.switches.files, timeout=WAIT)
            # A file tool on and the granted folders not read: Run stays off, and the line says why.
            pump_until(lambda: tab.folders.note.get_mapped()
                       and tab.folders.note.get_text() == _('The granted folders could not be read.'), timeout=WAIT)
            self.assertFalse(tab.run_button.get_sensitive())

    def test_save_run_as_recipe_follows_the_run_s_folder_not_the_folder_chosen_since(self):
        self.storage.db.folders.add(self.work, trust='trusted')
        window, _first = self.window()
        tab = self.ready(self.opened(window.new_agent_tab()))
        refused = _('A run that worked in a folder is not saved as steps: a recipe’s fixed steps write no file and '
                    'run no command. Save Task as Recipe saves its task instead.')
        # A run with no folder and Files and Commands off, whose call succeeded: saved as steps ...
        tab.switches.files_switch.set_active(False)
        self.begin(tab, 'Read it.', calls(made('kit_read', key='a')), answer('Read.'), tools=('kit_read',))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.assertNotIn('folder', self.sent(tab))
        pump_until(lambda: tab.save_run_button.get_sensitive(), timeout=WAIT)
        # ... whatever folder is chosen since.
        self.show_folders(tab)
        pump_until(lambda: len(strings(tab.folders.working_choice)) == 2, timeout=WAIT)
        tab.folders.working_choice.set_selected(1)
        pump_until(lambda: tab.works_in_folders() and tab.folder_chosen(), timeout=WAIT)
        self.assertTrue(tab.save_run_button.get_sensitive())
        # A run sent with the folder: refused, and still refused once the folder is taken away.
        first = self.newest(tab)
        self.begin(tab, 'Read it again.', calls(made('kit_read', key='b')), answer('Read.'))
        pump_until(lambda: self.newest(tab) != first, timeout=WAIT)
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.assertEqual(self.sent(tab)['folder'], self.work)
        pump_until(lambda: not tab.save_run_button.get_sensitive()
                   and tab.save_run_button.get_tooltip_text() == refused, timeout=WAIT)
        tab.folders.working_choice.set_selected(0)
        pump_until(lambda: tab._folder is None and not tab.works_in_folders(), timeout=WAIT)
        self.assertFalse(tab.save_run_button.get_sensitive())
        self.assertEqual(tab.save_run_button.get_tooltip_text(), refused)
        self.assertIsNone(tab.save_run(), 'not saved')

    def test_a_draft_and_a_session_open_with_every_value(self):
        engine = self.runtime.engine
        self.storage.db.folders.add(self.work, trust='ask')
        self.storage.db.folders.add(self.other, trust='read_only')
        recipe = engine.put_recipe({'document': {'format': 1, 'name': 'Sum', 'prompt': 'Sum it up.'}})['recipe']
        engine.set_role({'name': 'orchestrator', 'hostId': self.storage.get_all_hosts()[0]['id'], 'model': 'test'})
        window, _first = self.window()
        tab = self.ready(self.opened(window.new_agent_tab()))
        tab.chat_input.entry.restore_draft('Not sent yet.')
        tab.draft.changed()
        self.use(tab, 'kit_read')
        thinking = tab.picker.input.thinking_dropdown
        thinking.set_selected(strings(thinking).index(_('On')))
        self.show_folders(tab)
        picker = tab.folders
        pump_until(lambda: len(strings(picker.working_choice)) == 3, timeout=WAIT)
        picker.working_choice.set_selected(strings(picker.working_choice).index(f'{self.work} (Ask Before Writing)'))
        pump_until(lambda: self.other in picker.offers, timeout=WAIT)
        picker.offers[self.other].emit('clicked')
        pump_until(lambda: picker.further == [self.other] and self.other in picker.removers, timeout=WAIT)
        self.assertTrue(Gtk.test_accessible_has_property(picker.removers[self.other], Gtk.AccessibleProperty.LABEL))
        self.show_panel(tab, 'agents')
        pump_until(lambda: recipe['id'] in tab.agent_switches.recipe_switches
                   and tab.agent_switches.recipe_switches[recipe['id']].get_sensitive(), timeout=WAIT)
        tab.agent_switches.recipe_switches[recipe['id']].set_active(True)
        self.show_panel(tab, 'asking')
        guards = tab.guards
        read, longest = guards.asking['approval.read'], guards.limits[MAX_OUTPUT]
        # What a model reads of a tool's result, where the reply's length is (WP-278).
        share, most = guards.limits[RESULT_SHARE], guards.limits[MAX_RESULT]
        assumed = guards.limits[ASSUMED_CONTEXT]  # the context assumed where nobody says (WP-324)
        pump_until(lambda: read.loaded and longest.loaded and share.loaded and most.loaded and assumed.loaded, timeout=WAIT)
        read.row.set_selected(read.descriptor.choices.index('always'))
        self.show_panel(tab, 'limits')
        for row, text in ((longest, '2048'), (share, '6.5'), (most, '1024')):
            row.row.set_text(text)
            row.row.emit('apply')
        assumed.row.set_value(32000)
        chosen = {'approval.read': 'always', MAX_OUTPUT: 2048, RESULT_SHARE: 6.5, MAX_RESULT: 1024,
                  ASSUMED_CONTEXT: 32000}
        pump_until(lambda: tab.read_draft()['settings']['guards'].get('overrides') == chosen, timeout=WAIT)
        draft_id = tab.draft.id
        tab.draft.flush()
        pump_until(lambda: store_reads.settled(self.storage) and tab.draft.idle, timeout=WAIT)
        self.close_agent(tab)
        pump_until(lambda: draft_id in window.sections['agents'].history.draft_rows, timeout=WAIT)
        window.activate_action('win.draft_open', GLib.Variant('s', draft_id))
        pump_until(lambda: any(t.draft.id == draft_id for t in window.tabs()), timeout=WAIT)
        opened = self.ready(self.opened(next(t for t in window.tabs() if t.draft.id == draft_id)))

        def shown(again):
            """Every value as chosen above, shown in `again`."""
            return (again.switches.switches['kit_read'].get_active() and again.switches.files_switch.get_active()
                    and again.picker.input.thinking is True and again.folders.working == self.work
                    and again.folders.further == [self.other] and again.agent_switches.on()
                    and again.agent_switches.recipe_ids() == [recipe['id']]
                    and again.guards.own_overrides == chosen
                    and again.guards.limits[MAX_OUTPUT].row.get_text() == '2048'
                    and again.guards.limits[RESULT_SHARE].row.get_text() == '6.5'
                    and again.guards.limits[MAX_RESULT].row.get_text() == '1024'
                    and again.guards.limits[ASSUMED_CONTEXT].row.get_value() == 32000
                    and again.guards.asking['approval.read'].row.get_selected()
                    == read.descriptor.choices.index('always'))
        self.show_panel(opened, 'agents')
        pump_until(lambda: shown(opened) and opened.run_button.get_sensitive(), timeout=WAIT)
        self.assertEqual(opened.chat_input.entry.read_draft(), 'Not sent yet.')
        self.assertTrue(opened.works_in_folders())
        self.assertNotIn('preset', opened.read_draft()['settings'])
        # Run: the session keeps them, and opens with them.
        self.chat.side_effect = script(answer('Summed.'))
        self.click(opened.run_button)
        self.settled(opened)
        session = opened.strategy.chat_id
        record = self.sent(opened)
        self.assertEqual(('preset' in record, record['folder'], record['allowedFolders'], record['thinking'],
                          record['agentRecipes']), (False, self.work, [self.other], True, [recipe['id']]))
        self.assertIn('kit_read', record['tools'])
        self.close_agent(opened)
        again = self.ready(self.reopen(window, session))
        self.show_panel(again, 'agents')
        pump_until(lambda: shown(again), timeout=WAIT)

    def limits_tab(self, window):
        """A new tab at its Limits panel, every row with its value."""
        tab = self.ready(self.opened(window.new_agent_tab()))
        self.show_panel(tab, 'limits')
        pump_until(lambda: all(row.loaded for row in tab.guards.limits.values()), timeout=WAIT)
        return tab

    def test_the_limits_panel_has_preferences_five_groups_and_asking_only_when_to_ask(self):
        window, _first = self.window()
        tab = self.limits_tab(window)
        guards = tab.guards

        def titled(page):
            return [row.get_title() for row in find(page, Adw.PreferencesRow) if row.get_title()]
        # A chat's rounds of tool calls and its Autocompact are a chat's: an agent's run never reads them.
        chat = (CHAT_TOOL_ROUNDS, CHAT_AUTOCOMPACT)
        # Preferences has compacting last, the tab first (WP-420); the others are in Preferences' order.
        *others, compacting = [(group, [key for key in keys if key not in chat]) for group, keys in LIMIT_ROWS]
        self.assertEqual(compacting, (SUMMARY_LIMITS, [AUTOCOMPACT, SUMMARY_MODEL, SUMMARY_KEPT]))
        shown = [compacting, *others]
        self.assertEqual(list(guards.limits), [key for _group, keys in shown for key in keys])
        self.assertEqual(set(guards.limits), set(LIMIT_KEYS) - set(chat))
        self.assertEqual([label.get_text() for label in find(guards.limits_page, Gtk.Label)
                          if label.has_css_class('heading')], [group.title() for group, _keys in shown])
        for group, keys in shown:
            with self.subTest(group=group.id):
                self.assertEqual(titled(guards.limits_lists[group.id]),
                                 [guards.limits[key].descriptor.label() for key in keys])
        self.assertEqual(titled(guards.asking_page),
                         [guards.asking[key].descriptor.label() for key in ASKING])
        # With nothing set each row shows the profile's value, with nothing to take back and no warning.
        self.assertFalse(any(row.reset.get_visible() for row in guards.limits.values()))
        self.assertFalse(any(note.get_visible() for note in guards.unstopped.notes.values()))

    def test_a_limit_typed_is_the_draft_s_then_the_session_s_own_and_goes_back_to_the_profile_s(self):
        engine = self.runtime.engine
        engine.set_setting({'key': MAX_TURNS, 'value': 30})  # the profile's own, which a session inherits
        window, _first = self.window()
        tab = self.limits_tab(window)
        tab.switches.files_switch.set_active(False)  # no folder needed
        turns, factor = tab.guards.limits[MAX_TURNS], tab.guards.limits[READING_FACTOR]
        self.assertEqual((turns.row.get_text(), turns.reset.get_visible()), ('30', False))
        turns.row.set_text('7')
        turns.row.emit('apply')
        pump_until(lambda: tab.read_draft()['settings']['guards'].get('overrides') == {MAX_TURNS: 7}
                   and turns.reset.get_visible(), timeout=WAIT)
        self.begin(tab, 'Hello.', answer('Hi.'))
        self.settled(tab)

        def held():
            return (engine.get_session({'contextId': tab.strategy.chat_id})['settings'] or {}).get('overrides')
        self.assertEqual(held(), {MAX_TURNS: 7})
        # In the session: another, written to it alone.
        self.show_panel(tab, 'limits')
        pump_until(lambda: tab.guards.session == tab.strategy.chat_id and tab.guards.own_overrides == {MAX_TURNS: 7}
                   and not tab.guards._reading and turns.reset.get_visible(), timeout=WAIT)
        factor.row.set_value(3)
        pump_until(lambda: held() == {MAX_TURNS: 7, READING_FACTOR: 3} and factor.reset.get_visible(), timeout=WAIT)
        self.assertEqual(engine.get_settings({'keys': [READING_FACTOR], 'profile': 'agent'})['values'][READING_FACTOR],
                         {'value': 2, 'layer': 'default'})
        # Each taken back: what the session inherits, shown as not its own.
        self.click(turns.reset)
        pump_until(lambda: held() == {READING_FACTOR: 3} and turns.row.get_text() == '30'
                   and not turns.reset.get_visible(), timeout=WAIT)
        self.click(factor.reset)
        pump_until(lambda: not held() and factor.row.get_value() == 2 and not factor.reset.get_visible(), timeout=WAIT)

    def test_a_session_s_unlimited_turns_warn_by_the_values_its_runs_would_have(self):
        engine = self.runtime.engine
        window, _first = self.window()
        tab = self.limits_tab(window)
        limits, notes = tab.guards.limits, tab.guards.unstopped.notes
        self.assertEqual(list(notes), [MAX_TURNS, MAX_TOOL_CALLS])

        def enter(key, text):
            limits[key].row.set_text(text)
            limits[key].row.emit('apply')
        for key, note in notes.items():
            with self.subTest(key=key):
                self.assertIs(limits[key].row.get_next_sibling(), note)
                self.assertEqual([label.get_text() for label in find(note, Gtk.Label)], [unstopped_words(key)])
                enter(key, '')
                pump_until(lambda: note.get_visible() and limits[key].empty.get_visible(), timeout=WAIT)
                self.assertEqual([other for other in notes if notes[other].get_visible()], [key])
                # The session's own budget hides it, and its time limit.
                for stop in (COST_BUDGET, MAX_MINUTES):
                    enter(stop, '5')
                    pump_until(lambda: not note.get_visible(), timeout=WAIT)
                    self.click(limits[stop].reset)
                    pump_until(lambda: note.get_visible(), timeout=WAIT)
                self.click(limits[key].reset)
                pump_until(lambda: not note.get_visible(), timeout=WAIT)
        # And one set in Preferences for every session, which a new tab's runs would have.
        engine.set_setting({'key': COST_BUDGET, 'value': 2})
        other = self.limits_tab(window)
        other.guards.limits[MAX_TURNS].row.set_text('')
        other.guards.limits[MAX_TURNS].row.emit('apply')
        pump_until(lambda: other.guards.limits[MAX_TURNS].empty.get_visible(), timeout=WAIT)
        self.assertFalse(other.guards.unstopped.notes[MAX_TURNS].get_visible())
        # Taken away there while the tab is open, the warning comes, and the budget's row shows what it now is.
        budget = other.guards.limits[COST_BUDGET]
        self.assertEqual(budget.row.get_text(), '2')
        engine.clear_setting({'key': COST_BUDGET})
        pump_until(lambda: other.guards.unstopped.notes[MAX_TURNS].get_visible() and budget.row.get_text() == '',
                   timeout=WAIT)

    def test_the_default_of_no_limit_has_no_warning_and_one_a_person_emptied_has(self):
        for key in (MAX_TURNS, MAX_TOOL_CALLS):  # the fixture's numbers away: the window's own default (WP-410)
            self.runtime.engine.clear_setting({'key': key})
        window, _first = self.window()
        tab = self.limits_tab(window)
        turns, note = tab.guards.limits[MAX_TURNS], tab.guards.unstopped.notes[MAX_TURNS]
        pump_until(lambda: all(tab.guards.limits[key].empty.get_visible() for key in (MAX_TURNS, MAX_TOOL_CALLS)),
                   timeout=WAIT)
        self.assertFalse(any(one.get_visible() for one in tab.guards.unstopped.notes.values()))
        for text in ('6', ''):
            turns.row.set_text(text)
            turns.row.emit('apply')
            pump_until(lambda: turns.empty.get_visible() == (not text) and note.get_visible() == (not text)
                       and turns.reset.get_visible(), timeout=WAIT)
        minutes = tab.guards.limits[MAX_MINUTES].row
        minutes.set_text('30')
        minutes.emit('apply')
        pump_until(lambda: not note.get_visible(), timeout=WAIT)

    def test_an_old_conductor_s_session_opens_with_no_file_tool_on_and_runs_with_no_folder(self):
        window, _first = self.window()
        tab = self.ready(self.old_conductor(window))
        self.assertEqual(tab._kind, presets.CONDUCTOR)
        # Sent as its names, since no preset is sent (WP-270).
        self.assertEqual(tab.tool_names(), self.default())
        self.assertFalse(tab.switches.files_on())
        self.assertFalse(tab.switches.files_switch.get_active())
        self.assertFalse(tab.agent_switches.on())
        self.assertTrue(tab.plan_page.on())
        self.assertEqual(tab.folders.note.get_text(), '')
        first = self.newest(tab)
        self.begin(tab, 'Again.', answer('Again.'))
        pump_until(lambda: self.newest(tab) != first, timeout=WAIT)
        self.settled(tab)
        record = self.sent(tab)
        self.assertNotIn('preset', record)
        self.assertEqual(record['tools'], [*self.default()])
        # The session's mark kept as it was, and no tools named.
        self.assertEqual(self.request(tab), {'kind': 'agent', 'preset': presets.CONDUCTOR})

    def test_old_drafts_of_each_preset_open_with_the_tools_they_had_and_are_kept_with_none(self):
        """WP-270: a draft of before as it is kept: one that named no tools marked with
        Conductor's preset, and one of the New Agent's with its folder. Each opens with the tools it had; the
        Conductor's is sent and kept as their names, with no preset."""
        self.storage.db.folders.add(self.work, trust='ask')
        host = self.storage.get_all_hosts()[0]
        target = {'host_id': host['id'], 'model': 'test'}
        # The Conductor's opened last, so that its tab is the one shown and its run button can be clicked.
        drafts = {'agent': {'preset': presets.AGENT, 'tools': None, 'folder': self.work, 'target': target},
                  'conductor': {'preset': presets.CONDUCTOR, 'tools': None, 'target': target}}
        ids = {}
        for name, settings in drafts.items():
            ids[name] = str(uuid.uuid4())
            self.runtime.engine.save_draft({'draft': {'id': ids[name], 'mode': 'agent', 'text': f'From {name}.',
                                                      'settings': settings, 'revision': 1}})
        window, _first = self.window()
        opened = {}
        for name, draft_id in ids.items():
            pump_until(lambda: draft_id in window.sections['agents'].history.draft_rows, timeout=WAIT)
            window.activate_action('win.draft_open', GLib.Variant('s', draft_id))
            pump_until(lambda: any(t.draft.id == draft_id for t in window.tabs()), timeout=WAIT)
            opened[name] = self.ready(self.opened(next(t for t in window.tabs() if t.draft.id == draft_id)))
        # The New Agent's: the one default, its folder chosen and the file tools on; nothing named, no preset kept.
        agent = opened['agent']
        self.assertEqual((agent._kind, agent._folder, agent.tool_names()), (presets.AGENT, self.work, None))
        self.assertTrue(agent.switches.files_on() and agent.agent_switches.on())
        self.assertNotIn('preset', agent.read_draft()['settings'])
        # The Conductor's: its default, the file tools and the tools of sub-agents off, sent as their names.
        conductor = opened['conductor']
        self.assertEqual((conductor._kind, conductor._folder), (presets.CONDUCTOR, None))
        self.assertFalse(conductor.switches.files_on() or conductor.agent_switches.on())
        self.assertTrue(conductor.plan_page.on())
        self.assertEqual(conductor.tool_names(), self.default())
        kept = conductor.read_draft()['settings']
        self.assertEqual((kept['tools'], 'preset' in kept), (self.default(), False))
        pump_until(lambda: conductor.run_button.get_sensitive(), timeout=WAIT)
        self.chat.side_effect = script(answer('Done.'))
        self.click(conductor.run_button)
        self.settled(conductor)
        record = self.sent(conductor)
        self.assertEqual((record['tools'], 'preset' in record, 'folder' in record), (self.default(), False, False))
        self.assertNotIn('preset', self.request(conductor))

    def test_the_window_offers_one_new_agent(self):
        from test_agent_view import menu_items
        window, _first = self.window()
        # One New in the window's menu for an agent, and one button on the Agents section's empty page.
        button, = [button for button in find(window, Gtk.MenuButton) if button.get_primary()]
        items = menu_items(button.get_menu_model())
        self.assertEqual([item for item in items if 'agent' in item[1]], [(_('New Agent'), 'win.new_agent')])
        section = window.sections['agents']
        buttons = [widget for widget in walk(section.empty) if isinstance(widget, Gtk.Button)]
        self.assertEqual([(button.get_label(), button.get_action_name()) for button in buttons],
                         [(_('New Agent'), 'win.new_agent')])
        tab = self.opened(window.new_agent_tab())
        self.assertEqual(tab.title, _('New Agent'))

    def test_a_long_path_of_the_working_folder_widens_nothing_and_is_cut_at_its_front(self):
        # As deep as the names of a folder may be: 120 characters and more.
        long = os.path.join(self.other, 'p' * 60, 'q' * 50, 'last-part')
        os.makedirs(long)
        for folder in (self.work, long):
            self.storage.db.folders.add(folder, trust='trusted')
        self.SIZE = (900, 800)
        window = self.sized()
        tab = self.ready(self.opened(window.new_agent_tab()))
        self.show_folders(tab)
        picker, choice = tab.folders, tab.folders.working_choice
        pump_until(lambda: len(strings(choice)) == 3, timeout=WAIT)

        def least():
            return tab.editor.measure(Gtk.Orientation.HORIZONTAL, -1).minimum

        def closed():
            """The label of the closed row, which is no part of the open list's."""
            return [label for label in walk(choice, popovers=False) if isinstance(label, Gtk.Label) and label.get_mapped()]
        none = least()
        self.assertIsNone(choice.get_tooltip_text())
        for folder in (self.work, long):
            choice.set_selected(picker._choices.index(folder))
            pump_until(lambda: tab._folder == folder and self.context.services.idle, timeout=WAIT)
            self.assertEqual((least(), choice.get_tooltip_text()), (none, folder))
        words = f'{long} ({_("Write Without Asking")})'
        pump_until(lambda: [label.get_text() for label in closed()] == [words] and closed()[0].get_width() > 0, timeout=WAIT)
        label, = closed()
        self.assertEqual(label.get_ellipsize(), Pango.EllipsizeMode.START)
        self.assertTrue(label.get_layout().is_ellipsized())
        # What is left of it holds the whole trust level, at its end.
        trust = label.create_pango_layout(f'…({_("Write Without Asking")})').get_pixel_size()[0]
        self.assertGreater(label.get_width(), trust)
        choice.emit('activate')
        popover, = find(choice, Gtk.Popover)

        def rows():
            return [each for each in find(popover, Gtk.Label) if each.get_mapped() and each.get_width() > 0]
        pump_until(lambda: popover.get_mapped() and [each.get_text() for each in rows()] == strings(choice), timeout=WAIT)
        self.assertEqual([(each.get_ellipsize(), each.get_layout().is_ellipsized()) for each in rows()],
                         [(Pango.EllipsizeMode.START, each.get_text() == words) for each in rows()])
        self.assertEqual([bool(each.get_next_sibling().get_opacity()) for each in rows()],
                         [each.get_text() == words for each in rows()])
        popover.popdown()
        pump_until(lambda: not popover.get_mapped(), timeout=WAIT)
        # A long path among the further folders wraps in its row, and widens nothing either.
        picker.set_values(self.work, [long])
        pump_until(lambda: long in picker.removers, timeout=WAIT)
        self.assertEqual(least(), none)

    def test_a_long_list_of_folders_scrolls_and_the_task_stays_where_it_is(self):
        further = [os.path.join(self.other, str(number)) for number in range(12)]
        for folder in further:
            os.makedirs(folder)
            self.storage.db.folders.add(folder, trust='ask')
        window = self.sized()
        tab = self.ready(self.opened(window.new_agent_tab()))
        pump_until(lambda: self.at_first(tab), timeout=WAIT)
        tab.folders.set_values(further[0], further[1:])
        tab.folders.emit('changed')
        bar = tab.folders_scroller.get_vadjustment()
        pump_until(lambda: len(tab.folders.removers) == 11 and self.context.services.idle
                   and tab.folders.further_list.get_mapped() and bar.get_upper() > 2 * bar.get_page_size() > 0
                   and not tab.folders.note.get_visible() and self.laid(tab), timeout=WAIT)

        def task():
            found, box = tab.chat_input.compute_bounds(tab)
            return found and tab.chat_input.get_mapped() and (box.get_y(), box.get_height())
        before, position = task(), tab.split.get_position()
        self.assertTrue(before)
        last = tab.folders.removers[further[-1]]

        def seen():
            found, box = last.compute_bounds(tab.folders_scroller)
            return found and 0 <= box.get_y() and box.get_y() + box.get_height() <= tab.folders_scroller.get_height()
        self.assertFalse(seen())
        bar.set_value(last.compute_bounds(tab.folders)[1].get_y())
        pump_until(seen, timeout=WAIT)
        self.assertEqual((task(), tab.split.get_position()), (before, position))

    def test_the_ten_buttons_are_whole_in_a_window_as_low_as_it_goes_with_three_numbers(self):
        window = self.sized()
        tab = self.ready(self.opened(window.new_agent_tab()))
        tab.fold()
        for name in ('plan', 'changes', 'tools'):
            tab.side.set_count(name, '16/18')
        self.resize(window, 900, self.lowest)
        strip = tab.side.strip
        pump_until(lambda: self.one_line(tab) and tab.side.get_height() == tab.get_height() > 0, timeout=WAIT)
        self.assertEqual((len(tab.side.buttons), sum(count.get_visible() for count in tab.side.counts.values())), (10, 3))
        self.assertLessEqual(strip.measure(Gtk.Orientation.VERTICAL, -1).minimum, tab.get_height())
        found, last = tab.side.buttons['instructions'].compute_bounds(window)
        self.assertTrue(found and last.get_y() + last.get_height() <= window.get_height())

    # The lower part folded to one line and opened again (WP-269).

    def given(self, tab):
        """The lower half's height: the editor's, with its margins."""
        editor = tab.editor
        return editor.get_height() + editor.get_margin_top() + editor.get_margin_bottom()

    def laid(self, tab):
        """Whether the tab is allocated as its handle stands: the run's area has the handle's position."""
        split = tab.split
        return split.placed and tab.editor.get_height() > 0 \
            and split.get_start_child().get_height() == split.get_position()

    def one_line(self, tab):
        """Whether the tab is laid out folded: the lower half is its line, within a few pixels, the handle at its
        lowest."""
        editor = tab.editor
        line = tab.line.get_height() + editor.get_margin_top() + editor.get_margin_bottom()
        return tab.folded and self.laid(tab) and tab.line.get_height() > 0 and abs(self.given(tab) - line) <= 2 \
            and tab.split.get_position() == tab.split.get_property('max-position')

    def at_first(self, tab):
        """Whether the tab is laid out open with the lower part at its first height: two fifths of the tab's, or its least
        where that is more."""
        least = tab.editor.measure(Gtk.Orientation.VERTICAL, tab.split.get_width()).minimum
        return not tab.folded and self.laid(tab) \
            and abs(self.given(tab) - max(least, tab.split.get_height() * 2 / 5)) <= HANDLE

    def test_a_new_tab_begins_at_two_fifths_open_its_button_first_in_the_agent_s_row(self):
        window = self.sized()
        tab = self.ready(self.opened(window.new_agent_tab()))
        pump_until(lambda: self.at_first(tab) and tab.fold_button.get_mapped(), timeout=WAIT)
        self.assertTrue(tab.fold_button.get_active())
        self.assertFalse(tab.split.folded)
        # The project starts the agent's row (WP-434) and the button is next, so the keyboard reaches it before the agent and
        # the model; it has a tooltip and a name, and its icon is the sidebar's turned on its side.
        self.assertIs(tab.line, tab.agent_row)
        self.assertIs(tab.agent_row.get_first_child(), tab.project)
        self.assertIs(tab.project.get_next_sibling(), tab.fold_button)
        self.assertEqual(tab.fold_button.get_icon_name(), 'tureen-bottom-panel-symbolic')
        icon = Gtk.IconTheme.get_for_display(tab.get_display()).lookup_icon(
            'tureen-bottom-panel-symbolic', None, 16, 1, Gtk.TextDirection.LTR, Gtk.IconLookupFlags.FORCE_SYMBOLIC)
        self.assertEqual(icon.get_file().get_uri(), 'resource:///io/github/jackrabbithanna/Tureen/icons/scalable/'
                                                    'actions/tureen-bottom-panel-symbolic.svg')
        self.assertEqual(tab.fold_button.get_tooltip_text(), _('Toggle Bottom Panel'))
        self.assertTrue(Gtk.test_accessible_has_property(tab.fold_button, Gtk.AccessibleProperty.LABEL))
        # Open, the line's words are not shown, and Run is at the task's right.
        self.assertFalse(tab.line_label.get_visible())
        self.assertIs(tab.run_button.get_parent(), tab.chat_input.entry.get_parent())
        # Each tab has its own fold: another opened while this one is folded begins at two fifths, open, and this one stays
        # folded.
        self.click(tab.fold_button)
        pump_until(lambda: self.one_line(tab), timeout=WAIT)
        other = self.ready(self.opened(window.new_agent_tab()))
        pump_until(lambda: self.at_first(other), timeout=WAIT)
        section = window.sections['agents']
        section.tab_view.set_selected_page(section.tab_view.get_page(tab))
        pump_until(lambda: self.one_line(tab), timeout=WAIT)
        self.assertFalse(other.folded)

    def test_the_button_s_pressed_state_is_said_to_a_screen_reader(self):
        """GTK's toggle button says its pressed state itself, from its `active`: its role is a toggle button, and the
        pressed state is set on it. GTK gives Python no reader of a state's value (`gtk_test_accessible_check_state`
        takes a variable list of arguments, which PyGObject cannot call), so `active`, which GTK says, is read with
        it."""
        window, _first = self.window()
        tab = self.ready(self.opened(window.new_agent_tab()))
        button = tab.fold_button
        self.assertIsInstance(button, Gtk.ToggleButton)
        self.assertTrue(Gtk.test_accessible_has_role(button, Gtk.AccessibleRole.TOGGLE_BUTTON))
        self.assertTrue(Gtk.test_accessible_has_state(button, Gtk.AccessibleState.PRESSED))
        self.assertTrue(button.get_active())
        self.click(button)
        pump_until(lambda: tab.folded and tab.split.folded, timeout=WAIT)
        self.assertFalse(button.get_active())
        self.assertTrue(Gtk.test_accessible_has_state(button, Gtk.AccessibleState.PRESSED))
        self.click(button)
        pump_until(lambda: not tab.folded and not tab.split.folded, timeout=WAIT)
        self.assertTrue(button.get_active())

    def test_folded_and_opened_by_its_button_the_lower_half_has_the_height_it_was_dragged_to(self):
        window = self.sized()
        tab = self.ready(self.opened(window.new_agent_tab()))
        split = tab.split
        pump_until(lambda: self.at_first(tab), timeout=WAIT)
        dragged = split.get_position() - 120  # the lower half given more of the height
        split.set_position(dragged)
        pump_until(lambda: self.laid(tab) and split.get_position() == dragged, timeout=WAIT)
        height = self.given(tab)
        self.click(tab.fold_button)
        pump_until(lambda: self.one_line(tab), timeout=WAIT)
        self.assertGreater(split.get_position(), dragged)
        self.click(tab.fold_button)
        pump_until(lambda: not tab.folded and self.laid(tab) and split.get_position() == dragged, timeout=WAIT)
        self.assertEqual(self.given(tab), height)

    def test_folded_the_run_s_area_has_all_but_one_line_as_the_window_shrinks_and_grows(self):
        window = self.sized()
        tab = self.ready(self.opened(window.new_agent_tab()))
        split = tab.split
        pump_until(lambda: self.at_first(tab), timeout=WAIT)
        self.click(tab.fold_button)
        pump_until(lambda: self.one_line(tab) and tab.timeline.get_height() == split.get_position(), timeout=WAIT)

        def rest():
            """What the tab's height leaves beside the timeline and the folded line: the handle."""
            return split.get_height() - tab.timeline.get_height() - self.given(tab)
        self.assertTrue(0 <= rest() <= HANDLE, rest())
        # Nothing of the lower half shows but the line: the button, the words and Run.
        for shown in (tab.fold_button, tab.line_label, tab.run_button):
            self.assertTrue(shown.get_mapped(), shown)
        for hidden in (tab.agent_choice, tab.picker, tab.menu_button, tab.chat_input, tab.folders.note, tab.folders,
                       tab.guards.notice):
            self.assertFalse(hidden.get_mapped(), hidden)
        # The window made lower, then higher: the line stays one line, and the run's area takes the change.
        for height in (900, 1047):
            before, timeline = window.get_height(), tab.timeline.get_height()
            self.resize(window, 1374, height)
            pump_until(lambda: window.get_height() == height and self.one_line(tab)
                       and tab.timeline.get_height() == split.get_position(), timeout=WAIT)
            self.assertEqual(tab.timeline.get_height() - timeline, height - before)
            self.assertTrue(0 <= rest() <= HANDLE, rest())

    def test_folded_by_run_an_approval_card_with_a_diff_of_forty_lines_is_read_whole_without_a_drag(self):
        self.storage.db.folders.add(self.work, trust='ask')
        window = self.sized()
        tab = self.ready(self.opened(window.new_agent_tab()))
        split = tab.split
        pump_until(lambda: self.at_first(tab), timeout=WAIT)
        choice = tab.folders.working_choice
        pump_until(lambda: len(strings(choice)) == 2, timeout=WAIT)
        choice.set_selected(1)
        pump_until(lambda: tab.works_in_folders() and tab.folder_chosen(), timeout=WAIT)
        content = ''.join(f'Line {number} of the notes, written whole.\n' for number in range(1, 41))
        self.begin(tab, 'Write the notes.', calls(made('write', path='notes.txt', content=content)),
                   answer('Written.'))
        self.reach(tab, *rec.WAITING)
        card = self.question(tab)
        # Folded by Run, the handle untouched since: the card, scrolled to, lies whole in the timeline's view.
        self.assertTrue(tab.folded)

        def whole():
            found, box = card.compute_bounds(tab.timeline)
            return found and card.get_mapped() and box.get_height() > 0 and box.get_y() >= 0 \
                and box.get_y() + box.get_height() <= tab.timeline.get_height() + 1
        pump_until(lambda: self.one_line(tab) and whole(), timeout=WAIT)
        self.assertEqual(split.get_position(), split.get_property('max-position'))
        # The diff is the forty lines written.
        self.assertEqual(len([line for line in find(card, Gtk.Label) if line.get_text().startswith('+Line ')]), 40)

    def test_run_folds_it_once_sent_its_end_leaves_it_folded_and_only_the_button_opens_it(self):
        window = self.sized()
        tab = self.conductor(window)
        pump_until(lambda: self.at_first(tab), timeout=WAIT)
        # A send that fails leaves it open.
        with patch.object(self.context.engine, 'send', side_effect=OSError('not now')):
            self.begin(tab, 'Wait, then answer.')
            pump_until(lambda: tab.sending is None and tab.error == 'not now' and self.context.services.idle,
                       timeout=WAIT)
        self.assertFalse(tab.folded)
        # Sent, it folds.
        waiting = self.kit['kit_wait']
        self.begin(tab, 'Wait, then answer.', calls(made('kit_wait')), answer('Waited.'), tools=('kit_wait',))
        self.assertTrue(waiting.reached.wait(WAIT))
        self.status(tab, 'running')
        pump_until(lambda: self.one_line(tab) and tab.stop_button.get_mapped(), timeout=WAIT)
        # Opened by its button while the run works, it stays open through the run's end.
        self.click(tab.fold_button)
        pump_until(lambda: not tab.folded and tab.chat_input.get_mapped(), timeout=WAIT)
        waiting.release()
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.assertFalse(tab.folded)
        # The next run folds it again, and its end leaves it folded.
        first = self.newest(tab)
        self.begin(tab, 'Again.', answer('Again.'))
        pump_until(lambda: self.newest(tab) != first, timeout=WAIT)
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        pump_until(lambda: self.one_line(tab) and tab.run_button.get_mapped(), timeout=WAIT)
        self.assertTrue(tab.folded)

    def test_a_drag_of_the_handle_to_its_lowest_folds_it_and_opening_gives_its_first_height(self):
        window = self.sized()
        tab = self.ready(self.opened(window.new_agent_tab()))
        split = tab.split
        pump_until(lambda: self.at_first(tab), timeout=WAIT)
        first = split.get_position()
        split.set_position(first - 80)
        pump_until(lambda: self.laid(tab) and split.get_position() == first - 80, timeout=WAIT)
        split.set_position(split.get_property('max-position'))
        pump_until(lambda: self.one_line(tab), timeout=WAIT)
        self.assertFalse(tab.fold_button.get_active())  # the button follows
        self.click(tab.fold_button)
        pump_until(lambda: self.at_first(tab), timeout=WAIT)
        self.assertEqual(split.get_position(), first)
        # Folded, a drag a little way up leaves it folded; one past where the opened lower half's least would put the
        # handle opens it there, the button following.
        split.set_position(split.get_property('max-position'))
        pump_until(lambda: self.one_line(tab), timeout=WAIT)
        split.set_position(split.get_property('max-position') - 4)
        pump_until(lambda: self.one_line(tab), timeout=WAIT)
        split.set_position(first - 40)
        pump_until(lambda: not tab.folded and self.laid(tab) and split.get_position() == first - 40
                   and tab.chat_input.get_mapped(), timeout=WAIT)
        self.assertTrue(tab.fold_button.get_active())

    def test_folded_run_and_stop_act_as_open_and_the_line_says_what_the_tab_will_run(self):
        self.storage.db.folders.add(self.work, trust='trusted')
        window, _first = self.window()
        tab = self.ready(self.opened(window.new_agent_tab()))
        self.click(tab.fold_button)
        pump_until(lambda: tab.folded and tab.run_button.get_mapped() and tab.line_label.get_mapped(), timeout=WAIT)
        self.assertIs(tab.run_button.get_parent(), tab.line)
        self.assertIs(tab.stop_button.get_parent(), tab.line)

        def words(folder):
            # The tab is in no project, where no run has the tool of a project's plans: the line does not count it (WP-466).
            count = len([name for name in tab._offered() if name != presets.PROJECT_PLANS])
            return ' · '.join([_('Agent'), 'test', folder, ngettext('{0} tool', '{0} tools', count).format(count)])
        pump_until(lambda: tab.line_label.get_text() == words(_('No folder chosen')), timeout=WAIT)
        # No task: Run is off, as it is open.
        self.assertFalse(tab.run_button.get_sensitive())
        # A task with a file tool on and no folder: still off, and the line on why is shown only once it is opened.
        tab.chat_input.entry.restore_draft('Wait for it.')
        tab.draft.changed()
        pump_until(lambda: tab.folders.note.get_text() and self.context.services.idle, timeout=WAIT)
        self.assertFalse(tab.folders.note.get_visible())
        self.assertFalse(tab.run_button.get_sensitive())
        self.click(tab.fold_button)
        pump_until(lambda: not tab.folded and tab.folders.note.get_mapped(), timeout=WAIT)
        self.assertFalse(tab.run_button.get_sensitive())
        self.click(tab.fold_button)
        pump_until(lambda: tab.folded and not tab.folders.note.get_visible(), timeout=WAIT)
        # A folder chosen, and a tool switched off: Run is on, and the words follow.
        tab.folders.working_choice.set_selected(1)
        pump_until(lambda: tab.run_button.get_sensitive() and tab.line_label.get_text() == words('work'),
                   timeout=WAIT)
        before = len(tab._offered())
        name = next(name for name, row in tab.switches.switches.items()
                    if row.get_active() and name not in tab.switches.files)
        tab.switches.switches[name].set_active(False)
        pump_until(lambda: len(tab._offered()) == before - 1 and tab.line_label.get_text() == words('work'),
                   timeout=WAIT)
        # Run from the line: Stop in its place there, and it stops the run.
        entered = threading.Event()
        self.chat.side_effect = silent(entered)
        self.click(tab.run_button)
        self.assertTrue(entered.wait(WAIT))
        self.status(tab, 'running')
        pump_until(lambda: tab.stop_button.get_mapped() and not tab.run_button.get_visible(), timeout=WAIT)
        self.assertIs(tab.stop_button.get_parent(), tab.line)
        self.click(tab.stop_button)
        self.reach(tab, rec.CANCELED)
        self.settled(tab)
        pump_until(lambda: tab.run_button.get_mapped() and not tab.stop_button.get_visible(), timeout=WAIT)
        # Opened, the two are back at the task's right.
        self.click(tab.fold_button)
        pump_until(lambda: not tab.folded and tab.chat_input.get_mapped(), timeout=WAIT)
        self.assertIs(tab.run_button.get_parent(), tab.chat_input.entry.get_parent())
        self.assertIs(tab.stop_button.get_parent(), tab.run_button.get_parent())


if __name__ == '__main__':
    unittest.main()
