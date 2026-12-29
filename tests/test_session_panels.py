"""Sub-agents, Models, Asking, Limits (step 22, WP-423) and Instructions (WP-429) in an agent tab's side pane, from a real
window over a real engine: the ten buttons and what each of the five opens; the least width of each, and a model's long name whole in a
picker's open list; the recipes read again as the Sub-agents
panel comes into view; the button beside the guardrails' error; and the panels not to be used while the tab is read. That
a draft, a session and a saved agent keep and send what is chosen in them is in `test_agent_pages`, `test_agent_view` and
`test_saved_agents_view`; that a recipe's tab has Changes alone, in `test_recipe_view`. Needs a display."""
import unittest
from gettext import gettext as _
from unittest.mock import Mock, patch

from gi.repository import Adw, Gdk, Gtk

from src.settings_policy import MAX_TURNS, PLAN_FIRST
from src.settings_registry import SUMMARY_INSTRUCTIONS, SUMMARY_MODEL
from src.window_state import PANE_LEAST
from test_agent_view import WAIT, AgentCase, strings
from test_chat_view import answer, find
from test_ui import provider_patch, pump_until

FIVE = ('agents', 'models', 'asking', 'limits', 'instructions')
LONG = 'a-model-whose-name-is-much-longer-than-a-drop-down-shows-480b-instruct:latest'


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class SessionPanelsTests(AgentCase):
    def tab(self, window):
        tab = self.opened(window.new_agent_tab())
        guards = tab.guards
        pump_until(lambda: guards.pickers and not guards._reading and self.context.services.idle
                   and all(row.loaded for row in (*guards.asking.values(), *guards.limits.values())), timeout=WAIT)
        return tab

    def session_tab(self, window):
        """A tab with a session, one run ended, its lower half open."""
        tab = self.tab(window)
        tab.switches.files_switch.set_active(False)  # no folder needed
        self.begin(tab, 'Hello.', answer('Hi.'))
        self.settled(tab)
        pump_until(lambda: tab.guards.session == tab.strategy.chat_id and self.quiet(tab), timeout=WAIT)
        self.unfold(tab)
        return tab

    def quiet(self, tab):
        return not tab.guards.writing and not tab.guards._reading and self.context.services.idle

    def test_each_of_the_five_is_opened_by_its_button_with_the_lower_part_folded_and_no_switcher_is_left_below(self):
        window, _first = self.window()
        tab = self.tab(window)
        side, guards = tab.side, tab.guards
        self.assertEqual([button.get_tooltip_text() for button in side.buttons.values()],
                         [_('Plan'), 'Changes', _('Memory'), _('Tools'), _('Skills'), _('Sub-agents'), _('Models'),
                          _('Asking'), _('Limits'), _('Instructions')])
        self.assertFalse(find(tab, Adw.InlineViewSwitcher) or find(tab, Adw.ViewStack))
        icons = Gtk.IconTheme.get_for_display(window.get_display())
        for button in side.buttons.values():
            self.assertTrue(icons.has_icon(button.get_icon_name()), button.get_icon_name())
        # The strip asks for no more height than the tab has: every button is whole.
        pump_until(lambda: tab.get_height() > 0, timeout=WAIT)
        self.assertLessEqual(side.strip.measure(Gtk.Orientation.VERTICAL, -1).minimum, tab.get_height())
        tab.fold()
        held = {'agents': (tab.agent_switches.switch,), 'models': (guards.roles_list, guards.models_list, guards.limited),
                'asking': tuple(guards.asking[key].row for key in guards.asking if key != PLAN_FIRST),
                'limits': tuple(row.row for row in guards.limits.values()),
                # The line that says what an empty field means is there whenever the panel is.
                'instructions': (tab.instructions, tab.instructions_line, tab.from_default, tab.own_words.open,
                                 *(words.row for words in guards.words.values()))}
        for name in FIVE:
            with self.subTest(panel=name):
                self.click(side.buttons[name])
                pump_until(lambda: all(each.get_mapped() for each in held[name]), timeout=WAIT)
                self.assertTrue(tab.folded)
                self.assertFalse(side.counts[name].get_visible())
                panel = side.stack.get_child_by_name(name)
                self.assertTrue(all(each.is_ancestor(panel) and each.is_sensitive() for each in held[name]))
                self.assertEqual(panel.get_policy(), (Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC))
                # The four texts of the session's alone are folded (WP-431).
                self.assertEqual([row.get_expanded() for row in find(panel, Adw.ExpanderRow)],
                                 [False] * 4 if name == 'instructions' else [])

    def test_each_of_the_five_is_as_narrow_as_the_pane_may_be_whatever_a_model_is_called(self):
        window, _first = self.window()
        tab = self.tab(window)
        side, guards, host = tab.side, tab.guards, self.context.directory.hosts[0]['id']
        for role in guards.roles:
            role['binding'] = {'hostId': host, 'model': LONG}
        guards.own_allowed = [(host, LONG)]
        guards._draw()
        guards.pickers['writer'].select((host, LONG))
        guards.limits[SUMMARY_MODEL].picker.select((host, LONG))
        for note in guards.unstopped.notes.values():
            note.set_visible(True)
        side.pane_width = PANE_LEAST
        for name in FIVE:
            with self.subTest(panel=name):
                self.show_panel(tab, name)
                self.assertLessEqual(side.pane.measure(Gtk.Orientation.HORIZONTAL, -1).minimum, PANE_LEAST)
                pump_until(lambda: side.pane.get_width() == PANE_LEAST, timeout=WAIT)

    def test_a_narrow_picker_s_open_lists_have_every_choice_whole_with_a_tick_at_the_one_chosen(self):
        name = f'z{LONG}'  # after "test", which the tabs begin with
        self.stack.enter_context(provider_patch('list_models', return_value=['test', name]))
        window, _first = self.window()
        tab = self.tab(window)
        guards, host = tab.guards, self.context.directory.hosts[0]
        for role in guards.roles:
            role['binding'] = {'hostId': host['id'], 'model': name}
        guards._draw()
        tab.side.pane_width = PANE_LEAST
        self.show_panel(tab, 'models')
        picker = guards.pickers['writer']
        picker.hosts.set_selected(strings(picker.hosts).index(host['name']))
        pump_until(lambda: name in strings(picker.models), timeout=WAIT)
        for dropdown, at in ((picker.hosts, 1), (picker.models, 0), (picker.models, 2)):
            with self.subTest(choices=strings(dropdown), chosen=at):
                dropdown.set_selected(at)
                pump_until(lambda: self.quiet(tab) and dropdown.get_selected() == at, timeout=WAIT)
                popover, = find(dropdown, Gtk.Popover)
                dropdown.emit('activate')

                def rows():
                    return [label for label in find(popover, Gtk.Label) if label.get_mapped() and label.get_width() > 0]
                pump_until(lambda: popover.get_mapped() and [label.get_text() for label in rows()] == strings(dropdown),
                           timeout=WAIT)
                self.assertGreater(max(len(words) for words in strings(dropdown)), 40)
                for label in rows():
                    self.assertFalse(label.get_layout().is_ellipsized(), label.get_text())
                    self.assertGreaterEqual(label.get_width(), label.get_layout().get_pixel_size()[0], label.get_text())
                self.assertEqual([bool(label.get_next_sibling().get_opacity()) for label in rows()],
                                 [place == at for place in range(len(strings(dropdown)))])
                popover.popdown()
                pump_until(lambda: not popover.get_mapped(), timeout=WAIT)

    def test_a_read_of_the_recipes_that_failed_is_made_again_as_the_sub_agents_panel_comes_into_view(self):
        recipe = self.runtime.engine.put_recipe({'document': {'format': 1, 'name': 'Sum', 'prompt': 'Sum it.'}})['recipe']
        window, _first = self.window()
        tab = self.tab(window)
        failed = Mock(side_effect=RuntimeError('Not now.'))
        with patch.dict(tab.engine.__dict__, list_recipes=failed):
            tab._recipes_key = None
            tab._recipes_for()
            pump_until(lambda: failed.called and tab._recipes_key is None and self.context.services.idle, timeout=WAIT)
        tab.agent_switches.set_recipes(None)
        self.show_panel(tab, 'tools')
        self.assertIsNone(tab.agent_switches.recipes)
        self.show_panel(tab, 'agents')
        pump_until(lambda: recipe['id'] in tab.agent_switches.recipe_switches, timeout=WAIT)

    def test_the_guardrails_error_has_a_button_to_the_panel_of_what_was_refused(self):
        window, _first = self.window()
        tab = self.session_tab(window)
        guards, button, side = tab.guards, tab.show_refused_button, tab.side
        host = self.context.directory.hosts[0]['id']
        network = guards.asking['approval.network']
        refuse = Mock(side_effect=RuntimeError('No room is left.'))
        cases = ((lambda: guards._bound('writer', (host, 'test')), 'models', _('Show Models')),
                 (lambda: guards._set_allowed([]), 'models', _('Show Models')),
                 (lambda: network.row.set_selected(network.descriptor.choices.index('never')), 'asking', _('Show Asking')),
                 (lambda: (guards.limits[MAX_TURNS].row.set_text('7'), guards.limits[MAX_TURNS].row.emit('apply')),
                  'limits', _('Show Limits')),
                 (lambda: (guards.words[SUMMARY_INSTRUCTIONS].field.get_buffer().set_text('Be short.'),
                           guards.words[SUMMARY_INSTRUCTIONS].flush()), 'instructions', _('Show Instructions')),
                 (lambda: tab.instructions.get_buffer().set_text('Use short words.'), 'instructions',
                  _('Show Instructions')),
                 (lambda: guards.plan_first.row.set_active(not guards.plan_first.row.get_active()), 'plan',
                  _('Show Plan')))
        for change, place, label in cases:
            with self.subTest(place=place):
                guards._say('')
                self.show_panel(tab, 'changes')
                with patch.dict(tab.engine.__dict__, update_session=refuse, set_role=refuse, set_allowed_models=refuse):
                    change()
                    pump_until(lambda: guards.notice.get_mapped() and button.get_mapped() and self.quiet(tab), timeout=WAIT)
                self.assertEqual((guards.notice.get_text(), button.get_label()), ('No room is left.', label))
                self.assertEqual(side.chosen, 'changes')  # nothing opens by itself
                self.click(button)
                pump_until(side.stack.get_child_by_name(place).get_mapped, timeout=WAIT)
        # Folded, neither shows; an error of none of the panels has no button; and none is left once it is taken back.
        tab.fold()
        pump_until(lambda: not button.get_mapped() and not guards.notice.get_mapped(), timeout=WAIT)
        self.unfold(tab)
        pump_until(button.get_mapped, timeout=WAIT)
        with patch.dict(tab.engine.__dict__, update_session=refuse):
            guards.change_parts({'agent': None})
            pump_until(lambda: guards.notice.get_mapped() and not button.get_mapped() and self.quiet(tab), timeout=WAIT)
        guards.change_parts({'agent': None})
        pump_until(lambda: not guards.notice.get_parent().get_visible() and self.quiet(tab), timeout=WAIT)

    def test_the_five_are_not_to_be_used_while_the_tab_is_read(self):
        window, _first = self.window()
        tab = self.tab(window)
        controls = (tab.agent_switches.switch, tab.guards.limited, tab.guards.asking['approval.read'].row,
                    tab.guards.limits[MAX_TURNS].row, tab.instructions, tab.from_default,
                    *(words.row for words in tab.guards.words.values()), tab.own_words.open)
        self.assertTrue(all(each.is_sensitive() for each in controls))
        tab.loading = True
        tab._changed()
        self.assertFalse(any(each.is_sensitive() for each in controls))
        tab.loading = False
        tab._changed()
        self.assertTrue(all(each.is_sensitive() for each in controls))

    def test_instructions_typed_are_kept_as_the_pane_and_the_tab_close_and_sent_with_the_next_run(self):
        window, _first = self.window()
        tab = self.session_tab(window)
        session = tab.strategy.chat_id

        def system():
            return (self.runtime.engine.get_session({'contextId': session})['settings']['request']).get('system')
        self.show_panel(tab, 'instructions')
        tab.instructions.get_buffer().set_text('Use short words.')
        self.click(tab.side.buttons['instructions'])  # closes the pane
        pump_until(lambda: not tab.side.shown and system() == 'Use short words.', timeout=WAIT)
        tab.fold()  # nor does the fold touch them
        self.assertEqual(tab._system, 'Use short words.')
        self.unfold(tab)
        self.show_panel(tab, 'instructions')
        tab.instructions.get_buffer().set_text('Use long words.')
        self.close_agent(tab)
        pump_until(lambda: system() == 'Use long words.', timeout=WAIT)
        again = self.reopen(window, session)
        self.show_panel(again, 'instructions')
        self.assertEqual((again._system, again.from_default.get_visible()), ('Use long words.', False))
        first = self.newest(again)
        self.begin(again, 'Again.', answer('Again.'))
        pump_until(lambda: self.newest(again) != first, timeout=WAIT)
        self.settled(again)
        self.assertEqual(self.storage.db.runs.get_run(self.newest(again))['request']['system'], 'Use long words.')

    def test_instructions_typed_as_the_application_quits_are_kept_to_the_last_letter(self):
        window, _first = self.window()
        tab = self.session_tab(window)
        session = tab.strategy.chat_id
        self.show_panel(tab, 'instructions')
        with patch.object(self.context, 'shutdown'):
            for words in ('Use', 'Use short', 'Use short words.'):  # the first write is still being made
                tab.instructions.get_buffer().set_text(words)
            window.request_shutdown()
            pump_until(lambda: window._allow_close, timeout=WAIT)
        self.assertEqual(self.runtime.engine.get_session({'contextId': session})['settings']['request'].get('system'),
                         'Use short words.')


if __name__ == '__main__':
    unittest.main()
