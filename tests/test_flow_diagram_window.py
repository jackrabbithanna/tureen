"""Show as Diagram (step 20, WP-402) where a person finds it: a saved agent's menu in the sidebar, the agent tab's menu for the
agent chosen and for the newest run once it has ended, and the Activity window's page of a session. Each opens the diagrams'
window with the source Tureen wrote (`test_flow_diagram`), made on a worker, and again presents it. A real window over a real
engine, the host's chat scripted. Needs a display and JavaScriptCore."""
from gettext import gettext as _
import threading
import unittest
from unittest.mock import patch

from gi.repository import Gdk, GLib, Gtk

import test_activity_window
from src.diagrams import agentflow
from src.engine import records as rec
from src.widgets.diagram_window import DiagramWindow
from test_agent_view import WAIT, AgentCase, answer, calls, made
from test_ui import pump_until

DRAWN = 60


class FlowCase(AgentCase):
    def setUp(self):
        super().setUp()
        self.threads: list = []
        for name in ('read_agent', 'of_run'):
            self.enterContext(patch.object(agentflow, name, side_effect=self.noted(getattr(agentflow, name))))
        self.addCleanup(lambda: [window.close() for window in self.diagrams()])

    def noted(self, real):
        def call(*args):
            self.threads.append(threading.current_thread())
            return real(*args)
        return call

    def diagrams(self):
        return [window for window in Gtk.Window.list_toplevels() if isinstance(window, DiagramWindow) and not window.closed]

    def shown(self, count, parent):
        """The one diagram's window, once the source has been made `count` times: drawn, over `parent`."""
        pump_until(lambda: len(self.threads) == count and self.context.services.idle and len(self.diagrams()) == 1
                   and self.diagrams()[0].get_mapped() and not self.diagrams()[0].side.waiting.get_visible(), timeout=DRAWN)
        self.assertNotIn(threading.main_thread(), self.threads)
        window, = self.diagrams()
        self.assertFalse(window.side.fault.get_visible())
        self.assertIs(window.get_transient_for(), parent)
        return window


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class TabTests(FlowCase):
    def test_a_saved_agent_s_menu_opens_its_diagram_again_presents_it_and_once_changed_the_new_one(self):
        window, _first = self.window()
        engine = self.runtime.engine
        document = {'format': 1, 'name': 'Researcher', 'tools': ['fetch_url'], 'system': 'Never shown.'}
        agent = engine.put_agent({'document': document})['agent']
        pump_until(lambda: agent['id'] in window.saved_agents.items, timeout=WAIT)

        def ask():
            window.activate_action('win.agent_diagram', GLib.Variant('s', agent['id']))
        ask()
        first = self.shown(1, window)
        self.assertEqual(first.get_title(), 'Researcher')
        self.assertIn('flow a1["Researcher"]', first.source)
        self.assertNotIn('Never', first.source)
        ask()
        self.assertIs(self.shown(2, window), first)
        engine.put_agent({'document': {**document, 'tools': []}, 'id': agent['id']})
        ask()
        changed = self.shown(3, window)
        self.assertIsNot(changed, first)
        self.assertNotIn('t1', changed.source)
        # One gone meanwhile is said, and nothing opens.
        changed.close()
        with patch.object(window, 'say') as said:
            window.activate_action('win.agent_diagram', GLib.Variant('s', 'gone'))
            pump_until(lambda: said.called, timeout=WAIT)
        said.assert_called_once_with(_('This agent no longer exists.'))
        self.assertEqual(self.diagrams(), [])

    def test_the_tab_s_menu_has_the_agent_chosen_and_the_run_once_it_has_ended(self):
        window, _first = self.window()
        tab = self.conductor(window)
        self.assertFalse(tab.run_diagram_button.get_visible())
        self.click(tab.agent_diagram_button)
        built_in = self.shown(1, window)
        self.assertEqual(built_in.get_title(), _('Agent'))
        self.assertIn('Start a Sub-agent', built_in.source)  # as the agent is, not as the tab has changed it
        built_in.close()
        self.use(tab, 'kit_read')
        release = threading.Event()
        self.addCleanup(release.set)
        last = answer('Read.')

        def held(*args, **kwargs):
            release.wait(WAIT)
            yield from last(*args, **kwargs)
        turns = iter([calls(made('kit_read', key='secretkey')), held])
        self.begin(tab, 'Secretword.', lambda *args, **kwargs: next(turns)(*args, **kwargs))
        pump_until(lambda: tab._status(tab._newest()) == 'running' if tab._newest() is not None else False, timeout=WAIT)
        self.assertFalse(tab.run_diagram_button.get_visible())  # a run at work is not offered
        release.set()
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        pump_until(tab.run_diagram_button.get_visible, timeout=WAIT)
        self.click(tab.run_diagram_button)
        shown = self.shown(2, window)
        self.assertIn('"kit_read ×1"', shown.source)
        self.assertNotIn('ecret', shown.source)
        self.assertEqual(shown.get_title(), self.runtime.engine.get_session({'contextId': tab.strategy.chat_id})['title'])
        self.click(tab.run_diagram_button)
        self.assertIs(self.shown(3, window), shown)


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class ActivityPageTests(FlowCase):
    # The means of the Activity window's tests, and not the tests, which a class derived from theirs would run again.
    close_activity, command, agent_session, tool_session, activity, listed, row, page = (
        getattr(test_activity_window.ActivityTests, name) for name in (
            'close_activity', 'command', 'agent_session', 'tool_session', 'activity', 'listed', 'row', 'page'))

    def test_the_page_of_an_agent_s_session_has_it_and_a_tool_s_has_not(self):
        self.host = self.storage.get_all_hosts()[0]
        self.opened_windows: list = []
        self.addCleanup(self.close_activity)
        session, other, tool = self.agent_session('A task'), self.agent_session('Another task'), self.tool_session()
        window, _first = self.window()
        activity = self.activity(window)
        page = self.page(activity, session)
        pump_until(page.run_diagram_button.get_mapped, timeout=WAIT)
        self.click(page.run_diagram_button)
        shown = self.shown(1, activity)
        self.assertIn(f'"{_("completed")}"', shown.source)
        self.click(page.run_diagram_button)
        self.assertIs(self.shown(2, activity), shown)
        activity.navigation.pop()
        pump_until(lambda: activity.page is None, timeout=WAIT)
        # Another run that came to the same has a window of its own, titled by its own session.
        page = self.page(activity, other)
        pump_until(page.run_diagram_button.get_mapped, timeout=WAIT)
        self.click(page.run_diagram_button)
        pump_until(lambda: {each.get_title() for each in self.diagrams()} == {'A task', 'Another task'},
                   timeout=DRAWN)
        self.assertEqual({each.source for each in self.diagrams()}, {shown.source})
        activity.navigation.pop()
        pump_until(lambda: activity.page is None, timeout=WAIT)
        self.assertFalse(self.page(activity, tool).run_diagram_button.get_visible())


if __name__ == '__main__':
    unittest.main()
