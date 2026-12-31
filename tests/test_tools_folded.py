"""An outside MCP server's tools folded under their heading in the Tools panel of an agent's tab (step 24, WP-458).

`FoldTests` has the list alone (`ToolSwitches`) in a window of its own, with no engine: folded at first, opened by the
mouse and the keys, what the keyboard reaches, the switch and the count, the search in both forms of the list, and the
list read again. `PanelTests` has the panel in a real window over a real engine, the host's chat scripted (no model is
called) and no server's program started: a draft, a session and a saved agent, what a run is sent, a server removed,
the ways that lead to the panel, and its least width. Needs a display."""
import gettext
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from gi.repository import Gdk, Gtk

from src import run_instructions
from src.engine import records as rec
from src.widgets.tool_switches import ToolGroup, ToolSwitches
from test_agent_view import WAIT
from test_chat_view import answer
from test_mcp_runs_view import OutsideViewCase, tool
from test_ui import pump_until

KEYS = (Gdk.KEY_Return, Gdk.KEY_KP_Enter, Gdk.KEY_space, Gdk.KEY_KP_Space)


def unanimated(case):
    """Sections unfold at once: Broadway's server aborts now and then on one unfolding (see `test_session_words`)."""
    settings = Gtk.Settings.get_default()
    case.addCleanup(settings.set_property, 'gtk-enable-animations', settings.get_property('gtk-enable-animations'))
    settings.set_property('gtk-enable-animations', False)


def controllers(widget, kind):
    listed = widget.observe_controllers()
    return [each for each in (listed.get_item(i) for i in range(listed.get_n_items())) if isinstance(each, kind)]


def press(group):
    """The heading clicked, as the mouse does: on the line in it that has the arrow and the words."""
    line = group.title
    while line is not group.heading and not controllers(line, Gtk.GestureClick):
        line = line.get_parent()
    controllers(line, Gtk.GestureClick)[0].emit('released', 1, 1.0, 1.0)


def key(group, keyval):
    """That key pressed while the heading has the focus: the window's own shortcut for it, which activates what has it."""
    window = group.get_root()
    if not group.heading.grab_focus() or window.get_focus() is not group.heading:
        raise AssertionError('The heading does not take the focus.')
    for each in controllers(window, Gtk.ShortcutController):
        for shortcut in (each.get_item(i) for i in range(each.get_n_items())):
            trigger = shortcut.get_trigger()
            if isinstance(trigger, Gtk.KeyvalTrigger) and trigger.get_keyval() == keyval and not trigger.get_modifiers():
                shortcut.get_action().activate(Gtk.ShortcutActionFlags(0), window, None)
                return
    raise AssertionError(f'The window has no shortcut for {Gdk.keyval_name(keyval)}.')


def own(name):
    return {'name': name, 'title': name.capitalize(), 'description': f'The tool {name}.'}


def served(server, *names):
    return [{'name': f'{server}__{name}', 'title': name.capitalize(), 'description': f'The tool {name}.',
             'riskClass': 'read', 'outside': {'serverId': f'id-{server}', 'server': server, 'tool': name, 'readOnly': True,
                                                      'chat': 'marked'}}
            for name in names]


ALPHA, BETA, GAMMA = served('alpha', 'moon', 'tide'), served('beta', 'moonlight', 'sun'), served('gamma', 'rain')
OWN = [own('fetch'), own('read')]


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class FoldTests(unittest.TestCase):
    def setUp(self):
        unanimated(self)
        self.changes = 0

    def made(self, *tools, flat=True):
        """The list with `tools`, in the agent's form or a chat's, in a window that is on screen."""
        box, listbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL), Gtk.ListBox()
        self.entry = Gtk.SearchEntry()
        for child in (self.entry, listbox):
            box.append(child)
        groups = Gtk.Box(orientation=Gtk.Orientation.VERTICAL) if flat else None
        if groups is not None:
            box.append(groups)
        self.window = Gtk.Window(child=Gtk.ScrolledWindow(child=box), default_width=400, default_height=600)
        self.addCleanup(self.window.destroy)
        switches = ToolSwitches(listbox, self.changed, flat=groups)
        switches.set_tool_list([*OWN, *tools], files=['read'])
        self.window.present()
        pump_until(self.window.get_mapped, timeout=WAIT)
        return switches

    def changed(self):
        self.changes += 1

    def open(self, switches):
        """The servers whose group is shown and open, by name."""
        found = [group.get_title() for group in switches.groups.values() if group.get_visible() and group.get_expanded()]
        for group in switches.groups.values():
            if isinstance(group, ToolGroup):
                self.assertEqual(group.list.get_visible(), group.get_expanded())
        return found

    def shown(self, switches):
        """The servers whose group is shown at all, by name."""
        return [group.get_title() for group in switches.groups.values() if group.get_visible()]

    def test_each_server_is_folded_at_first_and_no_other_group_is(self):
        for tools, names in ((ALPHA, ['alpha']), ([*GAMMA, *ALPHA, *BETA], ['alpha', 'beta', 'gamma'])):
            with self.subTest(servers=names):
                switches = self.made(*tools)
                self.assertEqual((self.shown(switches), self.open(switches)), (names, []))
                pump_until(switches.files_group.list.get_mapped, timeout=WAIT)
                self.assertIsNone(switches.files_group.heading)
                self.assertTrue(switches.list.get_mapped())
                for group in switches.groups.values():
                    self.assertTrue(group.title.get_mapped() and group.subtitle.get_mapped())
                    self.assertFalse(any(row.get_mapped() for row in group.rows))

    def test_the_mouse_and_the_keys_open_and_fold_it_and_change_nothing(self):
        switches = self.made(*ALPHA, *BETA)
        group = switches.groups['id-alpha']
        for way in (lambda: press(group), *(lambda each=each: key(group, each) for each in KEYS)):
            way()
            pump_until(lambda: all(row.get_mapped() for row in group.rows), timeout=WAIT)
            self.assertEqual(self.open(switches), ['alpha'])
            way()
            pump_until(lambda: not any(row.get_mapped() for row in group.rows), timeout=WAIT)
            self.assertEqual(self.open(switches), [])
        self.assertEqual((self.changes, switches.on()), (0, []))

    def test_a_screen_reader_is_told_its_name_and_whether_it_is_open(self):
        # GTK gives Python no reader of a value, only whether one is set (see `test_agent_pages`).
        group = self.made(*ALPHA).groups['id-alpha']
        self.assertTrue(Gtk.test_accessible_has_state(group.heading, Gtk.AccessibleState.EXPANDED))
        self.assertTrue(Gtk.test_accessible_has_property(group.heading, Gtk.AccessibleProperty.LABEL))
        self.assertFalse(Gtk.test_accessible_has_relation(group.heading, Gtk.AccessibleRelation.LABELLED_BY))

    def test_a_server_s_name_is_plain_text(self):
        tools = [{**each, 'outside': {**each['outside'], 'server': '<b>&amp;</b>'}} for each in ALPHA]
        group = self.made(*tools).groups['id-alpha']
        self.assertEqual((group.title.get_text(), group.title.get_use_markup()), ('<b>&amp;</b>', False))

    def reached(self, switches):
        """What Tab reaches from the first server's heading on, until it leaves the servers' groups."""
        first = switches.groups['id-alpha']
        self.assertTrue(first.heading.grab_focus())
        found = []
        while len(found) < 20:
            focus = self.window.get_focus()
            if focus is None or not focus.is_ancestor(switches.flat):
                break
            found.append(focus)
            if not self.window.child_focus(Gtk.DirectionType.TAB_FORWARD) or self.window.get_focus() is focus:
                break
        return found

    def test_the_keyboard_reaches_nothing_of_a_folded_group(self):
        switches = self.made(*ALPHA, *BETA)
        alpha, beta = switches.groups['id-alpha'], switches.groups['id-beta']
        reached = self.reached(switches)
        self.assertEqual(reached[:4], [alpha.heading, switches.server_switches['id-alpha'],
                                       beta.heading, switches.server_switches['id-beta']])
        self.assertFalse(any(each.is_ancestor(alpha.list) or each.is_ancestor(beta.list) for each in reached))
        alpha.set_expanded(True)
        pump_until(lambda: all(row.get_height() > 0 for row in alpha.rows), timeout=WAIT)
        reached = self.reached(switches)
        self.assertTrue(any(each.is_ancestor(alpha.list) for each in reached), reached)
        # Folded with the focus on a row in it: the heading has it.
        self.assertTrue(alpha.rows[1].grab_focus())
        press(alpha)
        self.assertEqual((alpha.get_expanded(), self.window.get_focus()), (False, alpha.heading))

    def test_the_switch_of_a_folded_group_switches_its_tools_and_does_not_open_it(self):
        switches = self.made(*ALPHA, *BETA)
        group, switch = switches.groups['id-alpha'], switches.server_switches['id-alpha']
        self.assertFalse(switch.is_ancestor(group.heading))
        self.assertEqual(group.get_subtitle(), '0 of 2 chosen')
        switch.set_active(True)
        self.assertGreater(self.changes, 0)
        self.assertEqual((switches.on(), group.get_subtitle(), self.open(switches)),
                         (['alpha__moon', 'alpha__tide'], '2 of 2 chosen', []))
        group.set_expanded(True)
        switch.set_active(False)
        self.changes = 0
        self.assertEqual((switches.on(), group.get_subtitle(), self.open(switches)), ([], '0 of 2 chosen', ['alpha']))
        # Set from a draft, a session or an agent: on and counted, and folded still.
        switches.set_names(['beta__sun'])
        self.assertEqual((switches.switches['beta__sun'].get_active(), switches.groups['id-beta'].get_subtitle(),
                          self.open(switches), self.changes), (True, '1 of 2 chosen', ['alpha'], 0))

    def test_the_search_opens_what_matches_and_leaves_each_group_as_it_was_in_both_forms(self):
        for flat in (True, False):
            with self.subTest(flat=flat):
                switches = self.made(*ALPHA, *BETA, *GAMMA, flat=flat)
                switches.groups['id-beta'].set_expanded(True)
                switches.groups['id-gamma'].set_expanded(True)
                self.assertEqual(self.open(switches), ['beta', 'gamma'])
                for words, found in (('MOON', ['alpha', 'beta']), ('tide', ['alpha']), ('rain', ['gamma']),
                                     ('no such tool', []), ('moon', ['alpha', 'beta'])):
                    switches.filter(words)
                    self.assertEqual((words, self.shown(switches), self.open(switches)), (words, found, found))
                self.assertFalse(switches.switches['alpha__tide'].get_visible())
                # A tool switched on meanwhile leaves a group the person folded as it is.
                switches.groups['id-alpha'].set_expanded(False)
                switches.switches['beta__moonlight'].set_active(True)
                self.assertEqual(self.open(switches), ['beta'])
                switches.filter('')
                self.assertEqual((self.shown(switches), self.open(switches)),
                                 (['alpha', 'beta', 'gamma'], ['beta', 'gamma']))
                self.assertTrue(all(row.get_visible() for row in switches.switches.values()))
                switches.filter('  ')  # no words
                self.assertEqual(self.open(switches), ['beta', 'gamma'])

    def test_the_list_read_again_keeps_what_is_open_and_forgets_a_server_that_is_gone(self):
        for flat in (True, False):
            with self.subTest(flat=flat):
                switches = self.made(*ALPHA, *BETA, flat=flat)
                switches.groups['id-alpha'].set_expanded(True)
                more = [*OWN, *ALPHA, *served('alpha', 'dusk'), *BETA]
                switches.set_tool_list(more, files=['read'])
                self.assertEqual(self.open(switches), ['alpha'])
                switches.set_tool_list(None)  # not read for a while
                switches.set_tool_list(more, files=['read'])
                self.assertEqual(self.open(switches), ['alpha'])
                # While there are words, and once they are gone.
                switches.filter('sun')
                switches.set_tool_list([*OWN, *ALPHA, *BETA, *GAMMA], files=['read'])
                self.assertEqual((self.shown(switches), self.open(switches)), (['beta'], ['beta']))
                switches.filter('')
                self.assertEqual((self.shown(switches), self.open(switches)), (['alpha', 'beta', 'gamma'], ['alpha']))
                # Gone, and there again: as a new one.
                switches.set_tool_list([*OWN, *BETA], files=['read'])
                self.assertEqual(self.shown(switches), ['beta'])
                switches.set_tool_list(more, files=['read'])
                self.assertEqual((self.shown(switches), self.open(switches)), (['alpha', 'beta'], []))

    def test_the_heading_has_the_focus_again_once_the_list_is_read_again(self):
        switches = self.made(*ALPHA, *BETA)
        switches.groups['id-alpha'].set_expanded(True)
        pump_until(switches.groups['id-alpha'].list.get_mapped, timeout=WAIT)
        for held in (switches.groups['id-alpha'].heading, None):
            self.assertTrue((held or switches.switches['alpha__tide']).grab_focus())
            switches.set_tool_list([*OWN, *ALPHA, *BETA], files=['read'])
            self.assertIs(self.window.get_focus(), switches.groups['id-alpha'].heading)
        switches.set_tool_list([*OWN, *BETA], files=['read'])  # its server gone: to none of the groups
        focus = self.window.get_focus()
        self.assertFalse(focus is not None and focus.is_ancestor(switches.flat))
        # Elsewhere it is not touched.
        self.entry.grab_focus()
        held = self.window.get_focus()
        switches.set_tool_list([*OWN, *ALPHA, *BETA], files=['read'])
        self.assertIs(self.window.get_focus(), held)


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class PanelTests(OutsideViewCase):
    def setUp(self):
        unanimated(self)
        super().setUp()

    def shown_group(self, tab, server_id):
        """The server's group with the panel in view."""
        self.group(tab.switches, server_id)
        self.show_panel(tab, 'tools')
        pump_until(lambda: tab.switches.groups[server_id].title.get_mapped(), timeout=WAIT)
        return tab.switches.groups[server_id]

    def state(self, tab, server_id):
        group = tab.switches.groups[server_id]
        return tab.switches.outside_on(), group.get_subtitle(), group.get_expanded()

    def ran(self, tab, task):
        """The names of the tools the host was sent for a run of `task`."""
        before = tab._newest().task_id if tab._newest() is not None else None
        self.begin(tab, task, answer('Done.'))
        pump_until(lambda: self.newest(tab) != before, timeout=WAIT)
        self.assertEqual(self.reach(tab, rec.COMPLETED)['status']['state'], rec.COMPLETED)
        self.settled(tab)
        return self.offered()

    def test_a_draft_a_session_and_a_saved_agent_have_a_folded_server_s_tools_on_and_a_run_is_sent_them(self):
        alpha, beta = self.serve('alpha', tool('moon'), tool('tide')), self.serve('beta', tool('sun'))
        self.held(running=True)
        window, _first = self.window()
        tab = self.conductor(window)
        self.group(tab.switches, beta)
        for name in ('alpha__tide', 'beta__sun'):
            tab.switches.switches[name].set_active(True)
        on = (['alpha__tide', 'beta__sun'], '1 of 2 chosen', False)
        self.assertEqual(self.state(tab, alpha), on)
        # To open and fold a group is no change of the draft.
        draft, group = tab.read_draft(), self.shown_group(tab, alpha)
        with patch.object(tab.switches, 'changed') as changed:
            for way in (lambda: press(group), lambda: key(group, Gdk.KEY_Return), lambda: key(group, Gdk.KEY_space)):
                was = group.get_expanded()
                way()
                self.assertNotEqual(group.get_expanded(), was)
        window.set_focus(None)  # nothing that goes with the tab keeps it
        changed.assert_not_called()
        self.assertTrue(group.get_expanded())
        self.assertEqual(tab.read_draft(), draft)
        # What a run is sent goes by the switches, whichever group is open.
        stored = self.runtime.engine.put_agent({'document': {'format': 1, 'name': 'Tides', **tab.agent_fields()}})['agent']
        sent = self.ran(tab, 'Look around.')  # alpha open, beta folded
        self.assertEqual([name for name in sent if '__' in name], ['alpha__tide', 'beta__sun'])
        self.assertTrue(tab.switches.groups[alpha].get_expanded())  # open still, the run over
        press(tab.switches.groups[alpha])
        self.assertEqual(self.ran(tab, 'Look again.'), sent)  # both folded
        press(tab.switches.groups[alpha])
        session = tab.strategy.chat_id
        self.close_agent(tab)
        again = self.reopen(window, session)
        pump_until(lambda: alpha in again.switches.groups and self.state(again, alpha) == on, timeout=WAIT)
        self.assertEqual(self.ran(again, 'Go on.'), sent)
        # A tab of the agent saved from this one, and one given its draft: folded, and on.
        saved = self.opened(window.new_agent_tab(stored['id']))
        pump_until(lambda: alpha in saved.switches.groups and self.state(saved, alpha) == on, timeout=WAIT)
        drafted = self.opened(window.new_agent_tab())
        drafted.restore_draft(draft)
        pump_until(lambda: alpha in drafted.switches.groups and self.state(drafted, alpha) == on, timeout=WAIT)

    def test_the_tools_read_again_leave_a_group_open_and_a_server_removed_is_gone(self):
        alpha, beta = self.serve('alpha', tool('moon')), self.serve('beta', tool('sun'))
        window, _first = self.window()
        tab = self.conductor(window)
        press(self.shown_group(tab, alpha))
        gamma = self.serve('gamma', tool('rain'))
        self.group(tab.switches, gamma)
        self.assertEqual([tab.switches.groups[each].get_expanded() for each in (alpha, beta, gamma)], [True, False, False])
        self.runtime.engine.remove_server({'id': alpha})
        pump_until(lambda: alpha not in tab.switches.groups, timeout=WAIT)
        self.assertEqual((list(tab.switches.groups), tab.switches.expanded), ([beta, gamma], set()))

    def test_show_tools_leads_to_the_panel_with_its_groups_folded(self):
        alpha = self.serve('alpha', tool('moon'))
        window, _first = self.window()
        tab = self.opened(window.new_agent_tab())  # a file tool on and no folder: the line says why Run is off
        self.group(tab.switches, alpha)
        self.type(tab, 'Look around.')
        for way in (lambda: self.click(tab.show_tools_button), lambda: tab._go_to_sent(run_instructions.SERVERS)):
            self.show_panel(tab, 'plan')
            way()
            pump_until(lambda: tab.switches.groups[alpha].title.get_mapped(), timeout=WAIT)
            self.assertEqual((tab.side.chosen, tab.switches.groups[alpha].get_expanded()), ('tools', False))

    def test_a_server_asks_for_no_wider_a_panel_folded_or_open_in_english_and_german(self):
        po = Path(os.environ['TUREEN_TEST_RESOURCE']).parents[1] / 'po'
        domain, folder = gettext.textdomain(), gettext.bindtextdomain('tureen')
        self.addCleanup(gettext.textdomain, domain)
        self.addCleanup(gettext.bindtextdomain, 'tureen', folder)
        gettext.bindtextdomain('tureen', str(po))
        gettext.textdomain('tureen')
        window, _first = self.window()
        tabs = {}

        def least(tab):
            return tab.tools_panel.measure(Gtk.Orientation.HORIZONTAL, -1).minimum
        for language, words in (('en', '0 of 2 chosen'), ('de', '0 von 2 gewählt')):
            with self.subTest(language=language), patch.dict(os.environ, LANGUAGE=language):
                tab = self.opened(window.new_agent_tab())
                self.assertEqual(tab.switches.groups, {})
                none = least(tab)
                # A name as long as a server's may be.
                server = self.serve(f'{language}-{"m" * 29}', tool('moon'), tool('tide'))
                group = self.shown_group(tab, server)
                self.assertEqual(group.get_subtitle(), words)
                folded = least(tab)
                press(group)
                pump_until(group.list.get_mapped, timeout=WAIT)
                tabs[language] = (none, folded, least(tab))
                self.assertEqual(tabs[language], (none, none, none))
                self.runtime.engine.remove_server({'id': server})
                pump_until(lambda: not any(each.switches.groups for each in self.agents), timeout=WAIT)


if __name__ == '__main__':
    unittest.main()
