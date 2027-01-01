"""The switch for a project's plans (step 25, WP-466, `agent.presets.PROJECT_PLANS`) from a real window over a real engine, the
host's answers scripted: Project Plans on the Plan panel of an agent's tab and Read Project Plans among a chat's tools, there only
while the tab is in a project; what they say held by a draft, a session and a saved agent, and kept while the tab is moved out of
the project and back; and what the host is offered. Needs a display."""
from gettext import gettext as _
import unittest

from gi.repository import Gdk, Gtk

from src.agent import presets
from src.agent.saved import SMALL_ID
from test_chat_view import find
from test_session_projects import MARKUP, WAIT, ProjectWindowCase
from test_ui import pump_until

NAME = presets.PROJECT_PLANS


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class ProjectPlansTests(ProjectWindowCase):
    def setUp(self):
        super().setUp()
        self.one = self.put(MARKUP)

    def open(self, mode, project_id):
        self.shown, _tab = self.opens()
        if project_id is None:
            {'chat': self.shown.new_chat_tab, 'agent': self.shown.new_agent_tab}[mode]()
        else:
            self.shown.new_in_project(mode, project_id)
        return self.taken(self.shown, mode)

    def moved(self, tab, project_id):
        """The tab's session moved by another client, once the tab says so."""
        self.engine.update_session({'contextId': tab.strategy.chat_id, 'projectId': project_id})
        pump_until(lambda: tab.project.project_id == project_id and self.context.services.idle, timeout=WAIT)

    def sent(self, tab, words):
        """The tools the host was offered in the tab's next turn."""
        before = self.newest_run(tab)[0]
        self.write(tab, words)
        self.click(tab.run_button if tab.mode == 'agent' else tab.chat_input.send_button)
        pump_until(lambda: tab.strategy.chat_id is not None and self.newest_run(tab)[0] > before and tab.request is None
                   and self.engine.idle and self.context.services.idle, timeout=WAIT)
        return self.offered()

    def stored(self, tab):
        settings = self.engine.get_session({'contextId': tab.strategy.chat_id})['settings'] or {}
        return (settings.get('request') or {}).get('tools')

    # An agent's tab.

    def test_an_agent_s_switch_is_there_in_a_project_alone_and_is_on(self):
        tab = self.open('agent', None)
        switch = tab.plan_page.plans_switch
        self.show_panel(tab, 'plan')
        pump_until(lambda: tab.ask_switch.get_mapped(), timeout=WAIT)
        self.assertFalse(switch.get_visible())
        self.assertNotIn(NAME, self.sent(tab, 'Look around.'))
        # The next runs of a session that moved into one have the plans, and its count of tools does not change.
        count = tab.side.counts['tools'].get_text()
        self.moved(tab, self.one)
        pump_until(switch.get_mapped, timeout=WAIT)
        self.assertEqual((switch.get_title(), switch.get_subtitle(), switch.get_active(), switch.get_use_markup()),
                         (_('Project Plans'), _('The agent can read and change the plans of this project, and draw its diagrams.'), True, False))
        self.assertEqual(tab.side.counts['tools'].get_text(), count)
        self.assertIn(NAME, self.sent(tab, 'Go on.'))
        # It is between the plan's switches and the question's.
        parts = (tab.plan_page.switch, tab.guards.plan_first.row, switch, tab.ask_switch)
        pump_until(lambda: all(part.get_mapped() and part.get_height() > 0 for part in parts), timeout=WAIT)
        tops = [part.compute_bounds(tab.plan_panel.get_child())[1].get_y() for part in parts]
        self.assertEqual(tops, sorted(set(tops)))
        # The keyboard on it as the session moves out: handed on before it goes.
        switch.grab_focus()
        self.moved(tab, None)
        pump_until(lambda: not switch.get_visible(), timeout=WAIT)
        self.assertNotIn(NAME, self.sent(tab, 'And on.'))

    def test_off_is_held_by_the_draft_the_session_and_a_saved_agent_and_kept_out_of_the_project_and_back(self):
        tab = self.open('agent', self.one)
        self.show_panel(tab, 'plan')
        switch = tab.plan_page.plans_switch
        pump_until(lambda: switch.get_mapped() and switch.get_active(), timeout=WAIT)
        switch.set_active(False)
        self.assertNotIn(NAME, tab.tool_names())
        self.assertIn(presets.PLAN, tab.tool_names())
        self.assertNotIn(NAME, tab.read_draft()['settings']['tools'])
        stored = self.engine.put_agent({'document': {'format': 1, 'name': 'Reads None', **tab.agent_fields()}})['agent']
        self.assertNotIn(NAME, self.sent(tab, 'Look around.'))
        self.assertNotIn(NAME, self.stored(tab))
        self.moved(tab, None)
        self.moved(tab, self.one)
        pump_until(switch.get_mapped, timeout=WAIT)
        self.assertFalse(switch.get_active())
        # On again: stored, and sent with the next run; and kept so while the session is in no project.
        switch.set_active(True)
        pump_until(lambda: NAME in (self.stored(tab) or [NAME]), timeout=WAIT)
        self.assertIn(NAME, self.sent(tab, 'Go on.'))
        self.moved(tab, None)
        self.assertNotIn(NAME, self.sent(tab, 'Go on out of it.'))
        self.moved(tab, self.one)
        pump_until(switch.get_mapped, timeout=WAIT)
        self.assertTrue(switch.get_active())
        # A tab of the saved agent in the project has it off, as Small Model has.
        for agent_id in (stored['id'], SMALL_ID):
            with self.subTest(agent=agent_id):
                other = self.opened(self.shown.new_agent_tab(agent_id, project_id=self.one))
                pump_until(lambda: other._agent is not None and other._agent_now is not None and not other._agents_reading
                           and not other.tools_unread() and other.plan_page.plans_switch.get_visible(), timeout=WAIT)
                self.assertFalse(other.plan_page.plans_switch.get_active())
                self.assertFalse(other.agent_mark.get_visible())  # as the agent has it

    # A chat.

    def row(self, tab):
        return tab.options_panel.tool_switches.switches.get(NAME)

    def test_a_chat_s_row_is_there_in_a_project_alone_and_off_until_switched_on(self):
        tab = self.open('chat', self.one)
        pump_until(lambda: self.row(tab) is not None, timeout=WAIT)
        row = self.row(tab)
        self.assertEqual((row.get_title(), row.get_active(), row.get_use_markup()), (_('Read Project Plans'), False, False))
        self.assertNotIn(NAME, self.sent(tab, 'Hello.'))
        row = self.row(tab)
        row.set_active(True)
        self.assertIn(NAME, self.sent(tab, 'What is planned?'))
        # Out of the project it is not there and not sent, and what it said is kept for when the chat is back.
        self.moved(tab, None)
        pump_until(lambda: self.row(tab) is None, timeout=WAIT)
        self.assertNotIn(_('Read Project Plans'), [label.get_text() for label in find(tab.options_panel, Gtk.Label)])
        self.assertNotIn(NAME, self.sent(tab, 'And now?'))
        self.moved(tab, self.one)
        pump_until(lambda: self.row(tab) is not None and self.row(tab).get_active(), timeout=WAIT)
        self.assertIn(NAME, self.sent(tab, 'And here?'))

    def test_a_chat_s_row_that_was_on_is_on_again_after_its_tab_was_opened_anew_outside_the_project(self):
        tab = self.open('chat', self.one)
        pump_until(lambda: self.row(tab) is not None, timeout=WAIT)
        self.row(tab).set_active(True)
        self.assertIn(NAME, self.sent(tab, 'What is planned?'))
        session, words = tab.strategy.chat_id, ''
        # From its session as it was left, after a turn sent outside the project, and with a draft in it.
        for how in ('session', 'a turn outside', 'draft'):
            with self.subTest(how):
                self.moved(tab, None)
                pump_until(lambda: self.row(tab) is None, timeout=WAIT)
                if how == 'a turn outside':
                    self.assertNotIn(NAME, self.sent(tab, 'And now?'))
                if how == 'draft':
                    words = 'Not sent yet'
                    self.write(tab, words)
                    self.kept(tab, None, words)
                self.close_tab(tab)
                self.shown.open_session(session)
                tab = self.taken(self.shown, 'chat')
                pump_until(lambda: tab.strategy.chat_id == session and not tab.loading and tab.options_panel.tool_switches.switches
                           and self.context.services.idle and tab.chat_input.entry.get_text() == words, timeout=WAIT)
                self.assertIsNone(self.row(tab))
                self.assertNotIn(NAME, tab.options_panel.tool_names())
                self.moved(tab, self.one)
                pump_until(lambda: self.row(tab) is not None and self.row(tab).get_active(), timeout=WAIT)
                self.assertIn(NAME, tab.options_panel.tool_names())
        self.assertIn(NAME, self.sent(tab, 'And here?'))

    def test_a_chat_outside_a_project_has_no_row(self):
        tab = self.open('chat', None)
        pump_until(lambda: tab.options_panel.tool_switches.switches, timeout=WAIT)
        self.assertIsNone(self.row(tab))
        self.assertNotIn(NAME, self.sent(tab, 'Hello.'))


if __name__ == '__main__':
    unittest.main()
