"""The Tools panel of an agent tab's side pane (step 22, WP-415), from a real window over a real engine, the host's chat
scripted (no model is called): every tool switched with the lower half folded, the same names kept and sent through a
draft, a session and a saved agent; the panel's order; the switch of the agent's question to the person
(WP-290, WP-421); an outside server's group and the search; the count under the button and the panel's least width; the
button in the line on why Run is off; and the panel not to be used while the tab is read. That the pages below are six,
and the six rows of tools seen in a window of a screenshot's size, are in `test_agent_pages`. Needs a display."""
import os
import tempfile
import unittest
from gettext import gettext as _

from gi.repository import Gdk

from src.agent import presets
from src.engine import records as rec
from src.window_state import PANE_LEAST
from test_agent_view import WAIT, strings
from test_chat_view import answer
from test_mcp_runs_view import OutsideViewCase, tool
from test_ui import pump_until


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class ToolsPanelTests(OutsideViewCase):
    def setUp(self):
        super().setUp()
        temp = tempfile.TemporaryDirectory(prefix='tureen-tools-panel-')
        self.addCleanup(temp.cleanup)
        self.work = os.path.join(os.path.realpath(temp.name), 'work')
        os.makedirs(self.work)

    def tab(self, window):
        return self.ready(self.opened(window.new_agent_tab()))

    def ready(self, tab):
        pump_until(lambda: not tab.tools_unread() and tab.folders.loaded and self.context.services.idle, timeout=WAIT)
        return tab

    def panel(self, tab):
        """The panel, opened by its button."""
        self.click(tab.side.buttons['tools'])
        pump_until(tab.tools_panel.get_mapped, timeout=WAIT)

    def count(self, tab):
        return tab.side.counts['tools'].get_text()

    def counted(self, tab):
        return f'{len(tab.switches.on())}/{len(tab.switches.switches)}'

    def sent(self, tab):
        return self.storage.db.runs.get_run(self.newest(tab))['request']

    def ran(self, tab, task):
        first = tab._newest().task_id if tab._newest() is not None else None
        self.begin(tab, task, answer('Done.'))
        pump_until(lambda: self.newest(tab) != first, timeout=WAIT)
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        return self.sent(tab)

    def test_every_tool_is_switched_with_the_lower_half_folded_and_a_draft_a_session_and_a_saved_agent_keep_them(self):
        window, _first = self.window()
        tab = self.tab(window)
        tab.fold()
        self.panel(tab)
        self.assertTrue(tab.folded)
        self.assertEqual(self.count(tab), self.counted(tab))
        switches = tab.switches
        for control in (tab.tool_search, switches.files_switch, tab.plan_page.switch, tab.guards.plan_first.row,
                        tab.memory_switch, tab.ask_switch, *switches.switches.values()):
            self.assertTrue(control.is_ancestor(tab.tools_panel) and control.get_mapped() and control.is_sensitive(),
                            control)
        # Each switched off, and two on: named in the draft, the loop's own that stay on after them.
        for row in switches.switches.values():
            row.set_active(False)
        self.assertEqual((switches.on(), self.count(tab)), ([], f'0/{len(switches.switches)}'))
        for name in ('kit_read', 'kit_decide'):
            switches.switches[name].set_active(True)
        named = [*switches.on(), *tab._own_part()]
        self.assertEqual((set(switches.on()), self.count(tab)), ({'kit_read', 'kit_decide'}, f'2/{len(switches.switches)}'))
        self.assertIn(presets.PLAN, named)
        tab.memory_switch.set_active(False)
        settings = tab.read_draft()['settings']
        self.assertEqual((settings['tools'], settings['memory']), (named, {'on': False}))
        # Saved as an agent, then run: the run's record and the session's settings have the same.
        stored = self.runtime.engine.put_agent({'document': {'format': 1, 'name': 'Two Tools', **tab.agent_fields()}})['agent']
        record = self.ran(tab, 'Look around.')
        self.assertEqual((record['tools'], record['memory']), (named, {'on': False}))
        session = tab.strategy.chat_id
        self.close_agent(tab)
        again = self.ready(self.reopen(window, session))
        pump_until(lambda: self.count(again) == f'2/{len(again.switches.switches)}', timeout=WAIT)
        self.assertEqual(self.ran(again, 'Go on.')['tools'], named)
        # A tab of the saved agent, the pane open there too: shown the same, and sends the same.
        saved = self.opened(window.new_agent_tab(stored['id']))
        pump_until(lambda: saved._agent is not None and saved._agent_now is not None and not saved._agents_reading
                   and not saved.picker.input.pending_model_selection, timeout=WAIT)
        self.ready(saved)
        self.assertEqual((self.count(saved), saved.memory_switch.get_active(), saved.agent_mark.get_visible()),
                         (f'2/{len(saved.switches.switches)}', False, False))
        self.assertEqual(self.ran(saved, 'Look around.')['tools'], named)

    def test_the_plan_memory_and_the_question_come_first_and_the_search_stands_over_the_tools_it_filters(self):
        alpha = self.serve('alpha', tool('moon'))
        window, _first = self.window()
        tab = self.tab(window)
        group = self.group(tab.switches, alpha)
        self.panel(tab)
        parts = (tab.plan_page.switch, tab.guards.plan_first.row, tab.memory_switch, tab.ask_switch, tab.tool_search,
                 tab.tools_list, tab.switches.files_group, group)
        pump_until(lambda: all(part.get_mapped() and part.get_height() > 0 for part in parts), timeout=WAIT)

        def tops():
            return [part.compute_bounds(tab.tools_panel)[1].get_y() for part in parts]
        self.assertEqual(tops(), sorted(set(tops())))
        # What the search leaves out is of the tools alone.
        tab.tool_search.set_text('no such tool')
        pump_until(lambda: not group.get_visible(), timeout=WAIT)
        self.assertTrue(all(part.get_mapped() for part in parts[:5]))

    def test_the_question_s_switch_off_and_on_is_what_a_draft_a_session_and_a_saved_agent_hold(self):
        window, _first = self.window()
        tab = self.tab(window)
        self.panel(tab)
        self.assertEqual((tab.ask_switch.get_title(), tab.ask_switch.get_active()), (_('Ask a Question'), True))
        tab.switches.files_switch.set_active(False)  # no folder needed
        self.assertIn(presets.ASK, tab.tool_names())
        count = self.count(tab)
        tab.ask_switch.set_active(False)
        named = tab.tool_names()
        self.assertNotIn(presets.ASK, named)
        self.assertIn(presets.PLAN, named)  # the plan's switch is its own
        self.assertEqual((tab.read_draft()['settings']['tools'], self.count(tab)), (named, count))  # not of the count
        stored = self.runtime.engine.put_agent({'document': {'format': 1, 'name': 'Asks Nothing',
                                                             **tab.agent_fields()}})['agent']
        self.assertEqual(self.ran(tab, 'Look around.')['tools'], named)

        def kept():
            settings = self.runtime.engine.get_session({'contextId': tab.strategy.chat_id})['settings']
            return settings['request']['tools']
        self.assertEqual(kept(), named)
        tab.ask_switch.set_active(True)
        pump_until(lambda: presets.ASK in kept(), timeout=WAIT)
        self.assertIn(presets.ASK, self.ran(tab, 'Go on.')['tools'])
        # A tab of the saved agent has it off, and its run is not sent it.
        saved = self.opened(window.new_agent_tab(stored['id']))
        pump_until(lambda: saved._agent is not None and saved._agent_now is not None and not saved._agents_reading
                   and not saved.picker.input.pending_model_selection, timeout=WAIT)
        self.ready(saved)
        self.assertEqual((saved.ask_switch.get_active(), saved.agent_mark.get_visible()), (False, False))
        self.assertEqual(self.ran(saved, 'Look around.')['tools'], named)

    def test_a_server_s_group_and_the_search_in_a_panel_as_narrow_as_the_pane_may_be(self):
        alpha = self.serve('alpha', tool('moon'), tool('tide'))
        window, _first = self.window()
        tab = self.tab(window)
        group = self.group(tab.switches, alpha)
        self.panel(tab)
        tab.side.pane_width = PANE_LEAST
        pump_until(lambda: tab.side.pane.get_width() == PANE_LEAST, timeout=WAIT)
        self.assertTrue(group.is_ancestor(tab.tools_panel))
        before = len(tab.switches.on())
        tab.switches.server_switches[alpha].set_active(True)
        self.assertEqual((group.get_subtitle(), self.count(tab)),
                         ('2 of 2 chosen', f'{before + 2}/{len(tab.switches.switches)}'))
        # The search leaves the rows with its words, and the group that has one; it changes no switch.
        tab.tool_search.set_text(tab.switches.switches['alpha__moon'].get_title())
        pump_until(lambda: not tab.switches.switches['alpha__tide'].get_visible(), timeout=WAIT)
        self.assertTrue(group.get_visible() and tab.switches.switches['alpha__moon'].get_visible())
        self.assertFalse(tab.switches.files_group.get_visible())
        self.assertEqual(self.count(tab), f'{before + 2}/{len(tab.switches.switches)}')

    def test_the_line_on_why_run_is_off_has_a_button_to_the_tools_where_a_file_tool_is_why(self):
        window, _first = self.window()
        tab = self.tab(window)
        note, button = tab.folders.note, tab.show_tools_button
        self.type(tab, 'Look around.')
        pump_until(lambda: note.get_mapped() and button.get_mapped(), timeout=WAIT)  # with no folder granted
        self.assertEqual((tab.side.open, tab.run_button.get_sensitive()), (False, False))
        # Folded, neither shows; opened, both.
        tab.fold()
        pump_until(lambda: not button.get_mapped() and not note.get_mapped(), timeout=WAIT)
        self.unfold(tab)
        pump_until(button.get_mapped, timeout=WAIT)
        self.runtime.engine.add_folder({'path': self.work, 'trust': 'ask'})
        pump_until(lambda: len(strings(tab.folders.working_choice)) == 2 and button.get_mapped(), timeout=WAIT)
        # It opens the pane at the tools; pressed again it leaves them there, and another panel gives way to them.
        self.click(button)
        pump_until(tab.tools_panel.get_mapped, timeout=WAIT)
        for panel in ('tools', 'plan'):
            self.show_panel(tab, panel)
            self.click(button)
            pump_until(tab.tools_panel.get_mapped, timeout=WAIT)
            self.assertEqual((tab.side.open, tab.side.chosen), (True, 'tools'))
        tab.switches.files_switch.set_active(False)
        pump_until(lambda: tab.run_button.get_sensitive() and not note.get_mapped() and not button.get_mapped(),
                   timeout=WAIT)
        # A folder chosen and then granted no more: the line says so, and no tool is why.
        tab.switches.files_switch.set_active(True)
        tab.folders.working_choice.set_selected(1)
        pump_until(lambda: tab.run_button.get_sensitive() and not note.get_mapped(), timeout=WAIT)
        folder = self.runtime.engine.list_folders()['folders'][0]
        self.runtime.engine.remove_folder({'id': folder['id']})
        pump_until(lambda: note.get_mapped() and not tab.run_button.get_sensitive(), timeout=WAIT)
        self.assertIn(self.work, note.get_text())
        self.assertFalse(button.get_mapped())

    def test_the_panel_is_not_to_be_used_while_the_tab_is_read(self):
        window, _first = self.window()
        tab = self.tab(window)
        self.panel(tab)
        self.assertTrue(tab.memory_switch.is_sensitive() and tab.ask_switch.is_sensitive())
        tab.loading = True
        tab._changed()
        self.assertFalse(tab.memory_switch.is_sensitive() or tab.ask_switch.is_sensitive() or tab.tool_search.is_sensitive())
        tab.loading = False
        tab._changed()
        self.assertTrue(tab.memory_switch.is_sensitive() and tab.ask_switch.is_sensitive() and tab.tool_search.is_sensitive())


if __name__ == '__main__':
    unittest.main()
