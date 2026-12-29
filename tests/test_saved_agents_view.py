"""Saved agents in the window (step 11, WP-272): the tab's drop-down, Save as Agent… and Save Changes, the mark, the
line over the pages, the Instructions page, the sidebar's Agents section and the new-tab ways; and (WP-273) an agent
exported to a file and imported from one, with the sidebar header's Import… menu. A real window over a real engine,
the host's chat scripted. Needs a display."""
from gettext import gettext as _, ngettext
import json
import os
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from gi.repository import Gdk, GLib, Gtk

import store_reads
from src.agent import presets, saved
from src.engine import records as rec
from src.import_words import not_on_words, value_words
from src.settings_policy import HOST_SEARCHES, MAX_TURNS
from src.settings_registry import AGENT_PROMPT, DEFAULT_AGENT_PROMPT, LIST_SHARE, MAX_OUTPUT, default_registry
from src.widgets.agent_list import SaveAgentDialog
from test_agent_view import WAIT, AgentCase, pick, strings
from test_chat_view import answer
from test_recipe_view import chosen_file, saved_to
from provider_fixture import provider_patch
from test_ui import pump_until

BUILT_IN = (_('Agent'), _('Small Model'))  # what the drop-down offers before the saved agents


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class SavedAgentsTests(AgentCase):

    def setUp(self):
        super().setUp()
        # Two models on the host: the agent's own, and the one a new tab starts on.
        self.stack.enter_context(provider_patch('list_models', return_value=['test', 'zeta']))
        self.host = self.storage.get_all_hosts()[0]
        engine = self.runtime.engine
        self.recipe = engine.put_recipe({'document': {'format': 1, 'name': 'Sum', 'prompt': 'Sum it up.'}})['recipe']
        engine.set_role({'name': 'orchestrator', 'hostId': self.host['id'], 'model': 'test'})
        temp = tempfile.TemporaryDirectory(prefix='tureen-saved-agents-')
        self.addCleanup(temp.cleanup)
        self.work = os.path.join(os.path.realpath(temp.name), 'work')
        os.makedirs(self.work)

    # Helpers.

    def ready(self, tab):
        pump_until(lambda: not tab.tools_unread() and tab.switches.switches and tab.folders.loaded
                   and not tab.picker.input._models_loading and not tab.picker.input.pending_model_selection
                   and self.context.services.idle, timeout=WAIT)
        return tab

    def taken(self, tab, name):
        """A tab of the agents section, once it has the saved agent `name` chosen and its settings shown, and the
        agent read again as stored since (`_read_agents`)."""
        if tab not in self.agents:
            self.agents.append(tab)
        pump_until(lambda: tab._agent is not None and tab._agent['name'] == name and not tab._agents_reading
                   and tab._agent_now == self.runtime.engine.get_agent({'id': tab._agent['id']})
                   and self.chosen(tab) == name and not tab.loading, timeout=WAIT)
        return self.ready(tab)

    @staticmethod
    def chosen(tab):
        choice = tab.agent_choice
        return strings(choice)[choice.get_selected()] if choice.get_selected() < len(strings(choice)) else None

    def agent(self, name):
        return self.runtime.engine.get_agent({'name': name})

    def put(self, document, agent_id=None):
        return self.runtime.engine.put_agent({'document': {'format': 1, **document},
                                              **({'id': agent_id} if agent_id else {})})['agent']

    def settings(self, tab):
        return self.runtime.engine.get_session({'contextId': tab.strategy.chat_id})['settings'] or {}

    def sent(self, tab):
        """The newest run's request record, as the engine keeps it."""
        return self.storage.db.runs.get_run(self.newest(tab))['request']

    def instructions(self, tab):
        buffer = tab.instructions.get_buffer()
        return buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), False)

    def in_folder(self, tab):
        """The granted folder chosen as the tab's working folder."""
        choice = tab.folders.working_choice
        pump_until(lambda: len(strings(choice)) == 2, timeout=WAIT)
        choice.set_selected(1)
        pump_until(lambda: tab.works_in_folders() and tab.folder_chosen(), timeout=WAIT)

    def ran(self, tab, task, reply):
        self.begin(tab, task, answer(reply))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)

    def opened_from_agent(self, window, agent_id, name):
        """A new Agents tab with the agent chosen, as the window's action opens one."""
        section = window.sections['agents']
        before = list(section.tabs())
        window.activate_action('win.new_agent_from', GLib.Variant('s', agent_id))
        pump_until(lambda: len(section.tabs()) == len(before) + 1, timeout=WAIT)
        return self.taken(next(tab for tab in section.tabs() if tab not in before), name)

    # Done when 1: saved from a tab, opened from the sidebar with every page.

    def test_an_agent_saved_from_a_tab_opens_from_the_sidebar_with_every_page_as_saved(self):
        self.storage.db.folders.add(self.work, trust='ask')
        window, _first = self.window()
        tab = self.ready(self.opened(window.new_agent_tab()))
        self.assertTrue(Gtk.test_accessible_has_property(tab.agent_choice, Gtk.AccessibleProperty.LABEL))
        self.assertEqual((strings(tab.agent_choice), self.chosen(tab)), ([*BUILT_IN], _('Agent')))
        host = self.host['id']
        tab.picker.select({'host_id': host, 'model': 'zeta'})
        pump_until(lambda: tab.picker.value()['model'] == 'zeta' and tab.thinking_row.get_visible(), timeout=WAIT)
        thinking = tab.picker.input.thinking_dropdown
        thinking.set_selected(strings(thinking).index(_('On')))
        tab.instructions.get_buffer().set_text('Answer in one line.')
        self.use(tab, 'kit_decide')
        self.show_panel(tab, 'agents')
        pump_until(lambda: self.recipe['id'] in tab.agent_switches.recipe_switches
                   and tab.agent_switches.recipe_switches[self.recipe['id']].get_sensitive(), timeout=WAIT)
        tab.agent_switches.recipe_switches[self.recipe['id']].set_active(True)
        self.show_panel(tab, 'models')
        pump_until(lambda: 'writer' in tab.guards.pickers, timeout=WAIT)
        pick(tab.guards.pickers['writer'], self.host['name'], 'test')
        tab.guards.limited.set_active(True)
        pump_until(lambda: tab.guards.whole.get(host) is not None and tab.guards.whole[host].get_mapped()
                   and tab.guards.whole[host].get_sensitive(), timeout=WAIT)
        tab.guards.whole[host].activate()
        self.show_panel(tab, 'asking')
        read, longest = tab.guards.asking['approval.read'], tab.guards.limits[MAX_OUTPUT]
        pump_until(lambda: read.loaded and longest.loaded, timeout=WAIT)
        read.row.set_selected(read.descriptor.choices.index('always'))
        self.show_panel(tab, 'limits')
        longest.row.set_text('2048')
        longest.row.emit('apply')
        guards = {'roles': {'writer': {'hostId': host, 'model': 'test'}},
                  'allowedModels': [{'hostId': host, 'model': None}],
                  'overrides': {'approval.read': 'always', MAX_OUTPUT: 2048}}
        pump_until(lambda: tab.guards.values() == guards, timeout=WAIT)
        # Its folder and task, which an agent never keeps.
        self.in_folder(tab)
        tab.chat_input.entry.restore_draft('Not this.')
        tab.draft.changed()
        # Save as Agent…: a name the built-in has is said under the field, and nothing is stored.
        self.click(tab.save_agent_button)
        dialog = tab.save_dialog
        self.assertIsInstance(dialog, SaveAgentDialog)
        self.assertFalse(dialog.save_button.get_sensitive())
        dialog.name_row.set_text('agent')
        self.click(dialog.save_button)
        pump_until(lambda: dialog.notice.get_visible() and dialog.save_button.get_sensitive(), timeout=WAIT)
        self.assertTrue(dialog.notice.get_text().startswith('name: '), dialog.notice.get_text())
        self.assertEqual(self.runtime.engine.list_agents()['agents'], [])
        dialog.name_row.set_text('Writer')
        dialog.description_row.set_text('Writes in one line.')
        told = []
        with patch.object(window, 'say', told.append):
            self.click(dialog.save_button)
            pump_until(lambda: self.agent('Writer') is not None and tab._agent is not None
                       and self.chosen(tab) == 'Writer' and tab.save_dialog is None, timeout=WAIT)
        self.assertEqual(told, [_('Agent saved')])
        stored = self.agent('Writer')
        self.assertEqual(stored['document'], {
            'format': 1, 'name': 'Writer', 'description': 'Writes in one line.',
            'target': {'hostId': host, 'model': 'zeta'}, 'thinking': True, 'system': 'Answer in one line.',
            'tools': tab.tool_names(), 'agentRecipes': ['Sum'], 'roles': guards['roles'],
            'allowedModels': guards['allowedModels'], 'settings': guards['overrides']})
        self.assertIn('kit_decide', stored['document']['tools'])
        took = {'id': stored['id'], 'name': 'Writer', 'updatedAt': stored['updatedAt']}
        self.assertEqual(tab._agent, took)
        self.assertEqual(tab.read_draft()['settings']['agent'], took)
        # Read again as stored once saved: no mark, and Save Changes not offered.
        pump_until(lambda: not tab._agents_reading and tab._agent_now == self.agent('Writer'), timeout=WAIT)
        self.assertFalse(tab.agent_mark.get_visible())
        self.assertFalse(tab.save_changes_button.get_visible())
        # The sidebar lists it; its row opens a new tab with every page as saved, its folder and task the new tab's.
        section = window.sections['agents']
        saved = window.saved_agents
        pump_until(lambda: stored['id'] in saved.items and saved.section.get_sidebar() is section.sidebar, timeout=WAIT)
        item = saved.items[stored['id']]
        self.assertEqual((item.get_title(), item.get_subtitle()), ('Writer', 'Writes in one line.'))
        before = list(section.tabs())
        section.sidebar.emit('activated', item.get_index())
        pump_until(lambda: len(section.tabs()) == len(before) + 1, timeout=WAIT)
        again = self.taken(next(each for each in section.tabs() if each not in before), 'Writer')
        self.show_panel(again, 'agents')
        pump_until(lambda: again.picker.value() == {'host_id': host, 'model': 'zeta'}
                   and again.picker.input.thinking is True and again.agent_switches.recipe_ids() == [self.recipe['id']]
                   and again.guards.values() == guards, timeout=WAIT)
        self.assertEqual(self.instructions(again), 'Answer in one line.')
        self.assertEqual(again.tool_names(), stored['document']['tools'])
        self.assertTrue(again.switches.switches['kit_decide'].get_active())
        self.assertEqual((again._folder, again.chat_input.entry.read_draft()), (None, ''))
        self.assertFalse(again.agent_mark.get_visible())
        self.assertEqual(again.line_words().split(' · ')[0], 'Writer')

    def test_the_limits_set_in_a_tab_are_kept_by_an_agent_saved_from_it_and_come_back_when_it_is_chosen(self):
        """WP-328: the limits new on the tab, an empty one among them."""
        window, _first = self.window()
        tab = self.ready(self.opened(window.new_agent_tab()))
        self.show_panel(tab, 'limits')
        limits = tab.guards.limits
        pump_until(lambda: all(row.loaded for row in limits.values()), timeout=WAIT)
        limits[MAX_TURNS].row.set_text('')
        limits[MAX_TURNS].row.emit('apply')
        limits[HOST_SEARCHES].row.set_value(2)
        limits[LIST_SHARE].row.set_value(7)
        chosen = {MAX_TURNS: None, HOST_SEARCHES: 2, LIST_SHARE: 7}
        pump_until(lambda: tab.guards.own_overrides == chosen, timeout=WAIT)
        self.click(tab.save_agent_button)
        tab.save_dialog.name_row.set_text('Limited')
        self.click(tab.save_dialog.save_button)
        pump_until(lambda: self.agent('Limited') is not None and self.chosen(tab) == 'Limited'
                   and tab.save_dialog is None, timeout=WAIT)
        self.assertEqual(self.agent('Limited')['document']['settings'], chosen)
        # In another tab, whose rows show the profile's until it is chosen.
        again = self.ready(self.opened(window.new_agent_tab()))
        self.show_panel(again, 'limits')
        limits = again.guards.limits
        pump_until(lambda: all(row.loaded for row in limits.values()) and 'Limited' in strings(again.agent_choice),
                   timeout=WAIT)
        self.assertEqual((limits[MAX_TURNS].row.get_text(), limits[HOST_SEARCHES].row.get_value(),
                          limits[LIST_SHARE].row.get_value()), ('50', 5, 2))
        again.agent_choice.set_selected(strings(again.agent_choice).index('Limited'))
        self.taken(again, 'Limited')
        pump_until(lambda: again.guards.values() == {'overrides': chosen} and limits[MAX_TURNS].empty.get_visible()
                   and limits[HOST_SEARCHES].row.get_value() == 2 and limits[LIST_SHARE].row.get_value() == 7
                   and all(limits[key].reset.get_visible() for key in chosen), timeout=WAIT)
        self.assertEqual([key for key, row in limits.items() if row.reset.get_visible()], list(chosen))
        self.assertTrue(again.guards.unstopped.notes[MAX_TURNS].get_visible())
        self.assertFalse(again.agent_mark.get_visible())

    # The built-in Small Model (WP-329).

    def small(self, tab):
        """Whether the tab has Small Model's tools and Thinking, no skills, and its limits as the session's own."""
        held = saved.SMALL
        return (tab._agent is not None and tab._agent['id'] == saved.SMALL_ID and self.chosen(tab) == BUILT_IN[1]
                and set(tab.tool_names() or ()) == set(held['tools']) and tab.picker.input.thinking is True
                and self.instructions(tab) == held['system'] and tab._skill_choice == {'on': False}
                and tab.guards.values() == {'overrides': held['settings']})

    def test_small_model_is_offered_after_agent_and_choosing_it_gives_the_tab_its_tools_and_limits(self):
        self.put({'name': 'Brief', 'target': {'hostId': self.host['id'], 'model': 'test'}})
        window, _first = self.window()
        tab = self.ready(self.opened(window.new_agent_tab()))
        self.show_panel(tab, 'limits')
        limits = tab.guards.limits
        pump_until(lambda: strings(tab.agent_choice) == [*BUILT_IN, 'Brief'] and tab.agent_choice.get_sensitive()
                   and all(row.loaded for row in limits.values()), timeout=WAIT)
        tab.picker.select({'host_id': self.host['id'], 'model': 'zeta'})
        pump_until(lambda: tab.picker.value()['model'] == 'zeta' and tab.agent_choice.get_sensitive(), timeout=WAIT)
        tab.agent_choice.set_selected(1)
        own = [key for key in saved.SMALL['settings'] if key in limits]
        pump_until(lambda: self.small(tab) and all(limits[key].reset.get_visible() for key in own)
                   and limits[MAX_TURNS].row.get_text() == '20' and not tab._agents_reading, timeout=WAIT)
        self.assertEqual(len(own), 5)
        self.assertEqual({key for key, row in limits.items() if row.reset.get_visible()}, set(own))
        self.assertEqual([name for name, switch in tab.switches.switches.items() if switch.get_active()],
                         [name for name in tab.switches.switches if name in saved.SMALL['tools']])
        self.assertEqual(set(saved.SMALL['tools']) - set(tab.switches.switches), set())
        self.assertFalse(tab.agent_switches.on())
        self.assertEqual(tab.picker.value()['model'], 'zeta')  # the model chosen stays
        self.assertEqual(tab.line_words().split(' · ')[0], BUILT_IN[1])
        # Changed, it has no mark and no Save Changes, as Agent has none; Save as Agent… keeps a copy.
        tab.instructions.get_buffer().set_text('Be brief.')
        pump_until(lambda: tab._system == 'Be brief.' and self.context.services.idle, timeout=WAIT)
        self.assertFalse(tab.agent_mark.get_visible() or tab.save_changes_button.get_visible()
                         or tab.agent_line.get_visible())
        tab.save_changes()
        self.assertFalse(tab._saving_agent)
        self.click(tab.save_agent_button)
        dialog = tab.save_dialog
        dialog.name_row.set_text('Small Model')
        self.click(dialog.save_button)
        pump_until(lambda: dialog.notice.get_visible() and dialog.save_button.get_sensitive(), timeout=WAIT)
        self.assertIsNone(self.agent('Small Model'))
        dialog.name_row.set_text('Mine')
        self.click(dialog.save_button)
        pump_until(lambda: self.agent('Mine') is not None and self.chosen(tab) == 'Mine' and tab.save_dialog is None,
                   timeout=WAIT)
        self.assertEqual((sorted(self.agent('Mine')['document']['tools']), self.agent('Mine')['document']['settings']),
                         (sorted(saved.SMALL['tools']), saved.SMALL['settings']))
        # Listed nowhere else: the sidebar and the ways to a new tab are the saved agents'.
        pump_until(lambda: len(window.saved_agents.items) == 2, timeout=WAIT)
        self.assertNotIn(saved.SMALL_ID, window.saved_agents.items)
        # Back to Agent: a new tab's settings.
        pump_until(lambda: tab.agent_choice.get_sensitive() and not tab._agents_reading, timeout=WAIT)
        tab.agent_choice.set_selected(0)
        pump_until(lambda: tab._agent is None and self.instructions(tab) == '' and tab.guards.values() == {},
                   timeout=WAIT)

    def test_a_session_of_small_model_opens_with_it_chosen_beside_a_saved_agent_of_the_name(self):
        self.storage.db.folders.add(self.work, trust='ask')
        # The person's own of the name, from before the built-in was there.
        mine, _created = self.runtime.engine.agent_store.put({'format': 1, 'name': 'Small Model', 'system': 'Mine.'})
        window, _first = self.window()
        tab = self.ready(self.opened(window.new_agent_tab()))
        pump_until(lambda: strings(tab.agent_choice) == [*BUILT_IN, 'Small Model']
                   and tab.agent_choice.get_sensitive(), timeout=WAIT)
        tab.agent_choice.set_selected(1)
        pump_until(lambda: self.small(tab) and not tab._agents_reading, timeout=WAIT)
        self.in_folder(tab)
        self.ran(tab, 'Hello.', 'Hi.')
        self.assertEqual((sorted(self.sent(tab)['tools']), self.sent(tab)['system'], self.settings(tab)['agent']['id']),
                         (sorted(saved.SMALL['tools']), saved.SMALL['system'], saved.SMALL_ID))
        session = tab.strategy.chat_id
        self.close_agent(tab)
        again = self.reopen(window, session)
        pump_until(lambda: self.small(again) and again.agent_choice.get_selected() == 1 and not again._agents_reading
                   and not again._tools_reading and again.agent_choice.get_sensitive(), timeout=WAIT)
        self.assertFalse(again._agent_gone or again.agent_line.get_visible() or again.agent_mark.get_visible())
        # The person's own is another: chosen, it is that one, and Save Changes on it still works.
        again.agent_choice.set_selected(2)
        pump_until(lambda: again._agent is not None and again._agent['id'] == mine['id']
                   and again.agent_choice.get_selected() == 2 and self.instructions(again) == 'Mine.'
                   and not again._agents_reading and again._agent_now is not None, timeout=WAIT)
        self.assertFalse(again.agent_line.get_visible())
        again.instructions.get_buffer().set_text('Mine, changed.')
        pump_until(lambda: again.save_changes_button.get_visible(), timeout=WAIT)
        self.click(again.save_changes_button)
        pump_until(lambda: self.runtime.engine.agent_store.get(mine['id'])['document'].get('system') == 'Mine, changed.'
                   and not again.save_changes_button.get_visible(), timeout=WAIT)

    # Done when 2: a change marks the agent; Save Changes clears the mark and stores it.

    def test_a_change_marks_the_agent_and_save_changes_clears_the_mark_and_stores_the_change(self):
        stored = self.put({'name': 'Plain', 'description': 'Kept.', 'system': 'Be brief.'})
        window, _first = self.window()
        tab = self.opened_from_agent(window, stored['id'], 'Plain')
        self.assertEqual(self.instructions(tab), 'Be brief.')
        self.assertFalse(tab.agent_mark.get_visible())
        described = Gtk.AccessibleProperty.DESCRIPTION
        self.assertFalse(Gtk.test_accessible_has_property(tab.agent_choice, described))
        self.assertEqual(tab.picker.value()['model'], 'test')  # no model of its own: the role orchestrator's
        tab.instructions.get_buffer().set_text('Be thorough.')
        pump_until(lambda: tab.agent_mark.get_visible() and tab.save_changes_button.get_visible()
                   and Gtk.test_accessible_has_property(tab.agent_choice, described), timeout=WAIT)
        self.assertEqual(tab.agent_mark.get_tooltip_text(), _('This tab’s settings differ from the saved agent’s.'))
        self.assertTrue(Gtk.test_accessible_has_property(tab.agent_mark, described))
        self.assertEqual(tab.save_changes_button.get_label(), _('Save Changes to “{name}”').format(name='Plain'))
        self.click(tab.save_changes_button)
        pump_until(lambda: self.agent('Plain')['document'].get('system') == 'Be thorough.'
                   and not tab.agent_mark.get_visible() and not tab.save_changes_button.get_visible()
                   and not Gtk.test_accessible_has_property(tab.agent_choice, described)
                   and not tab._agents_reading and tab._agent_now == self.agent('Plain'), timeout=WAIT)
        self.assertFalse(tab.agent_mark.get_visible())
        now = self.agent('Plain')
        self.assertEqual(now['document'], {'format': 1, 'name': 'Plain', 'description': 'Kept.',
                                           'system': 'Be thorough.'})
        self.assertEqual(tab._agent['updatedAt'], now['updatedAt'])
        self.assertFalse(tab.agent_line.get_visible())
        # A tool switched on marks it; off again, it is the agent's once more.
        self.use(tab, 'kit_decide')
        pump_until(lambda: tab.agent_mark.get_visible(), timeout=WAIT)
        tab.switches.switches['kit_decide'].set_active(False)
        pump_until(lambda: not tab.agent_mark.get_visible(), timeout=WAIT)

    # Done when 3: a later change is said and taken only when asked; a deleted agent is said.

    def test_a_session_made_from_an_agent_keeps_what_it_took_until_asked_and_says_its_agent_was_deleted(self):
        self.storage.db.folders.add(self.work, trust='ask')
        stored = self.put({'name': 'Brief', 'system': 'Be brief.'})
        window, _first = self.window()
        tab = self.opened_from_agent(window, stored['id'], 'Brief')
        self.in_folder(tab)
        self.ran(tab, 'Hello.', 'Hi.')
        took = {'id': stored['id'], 'name': 'Brief', 'updatedAt': stored['updatedAt']}
        self.assertEqual(self.settings(tab).get('agent'), took)
        self.assertEqual(self.settings(tab)['request']['system'], 'Be brief.')
        self.assertEqual(self.sent(tab)['system'], 'Be brief.')
        # Changed by another client: said, with Use Its New Settings; nothing of it reaches the session.
        changed = self.put({'name': 'Brief', 'system': 'Be thorough.'}, stored['id'])
        words = _('“{name}” has changed since this tab took its settings.').format(name='Brief')
        pump_until(lambda: tab.agent_line.get_visible() and tab.agent_words.get_text() == words
                   and tab.use_new_button.get_visible(), timeout=WAIT)
        self.assertEqual(self.instructions(tab), 'Be brief.')
        self.assertEqual((self.settings(tab)['request']['system'], self.settings(tab)['agent']), ('Be brief.', took))
        self.assertTrue(tab.agent_mark.get_visible())
        self.click(tab.use_new_button)
        pump_until(lambda: self.instructions(tab) == 'Be thorough.' and not tab.agent_line.get_visible()
                   and self.settings(tab).get('agent', {}).get('updatedAt') == changed['updatedAt']
                   and self.settings(tab)['request'].get('system') == 'Be thorough.'
                   and store_reads.settled(self.storage), timeout=WAIT)
        self.assertFalse(tab.agent_mark.get_visible())
        self.assertEqual(self.settings(tab)['request']['folder'], self.work)  # its folder kept
        # Deleted: said, with no button, and the tab and the session keep what they took.
        self.runtime.engine.delete_agent({'id': stored['id']})
        gone = _('“{name}” was deleted. This tab keeps the settings it took from it.').format(name='Brief')
        pump_until(lambda: tab.agent_words.get_text() == gone and tab.agent_line.get_visible()
                   and not tab.use_new_button.get_visible(), timeout=WAIT)
        self.assertEqual((strings(tab.agent_choice), self.chosen(tab)), ([*BUILT_IN, 'Brief'], 'Brief'))
        self.assertEqual(self.settings(tab)['agent']['id'], stored['id'])
        self.assertEqual(self.instructions(tab), 'Be thorough.')
        self.assertFalse(tab.agent_mark.get_visible())
        session = tab.strategy.chat_id
        self.close_agent(tab)
        again = self.reopen(window, session)
        pump_until(lambda: again.agent_words.get_text() == gone and self.instructions(again) == 'Be thorough.',
                   timeout=WAIT)

    # Done when 4: the Instructions page.

    def test_instructions_are_kept_in_the_draft_and_the_session_sent_with_the_first_run_and_none_sends_none(self):
        window, _first = self.window()
        tab = self.ready(self.opened(window.new_agent_tab()))
        self.assertIn('instructions', tab.page_scrollers)
        self.assertFalse(tab.instructions_line.get_visible())
        self.show_page(tab, 'instructions')
        pump_until(lambda: tab.instructions_line.get_mapped() and tab.from_default.get_mapped(), timeout=WAIT)
        self.assertIs(tab.page_scrollers['instructions'].get_child(), tab.instructions)
        self.assertTrue(Gtk.test_accessible_has_property(tab.instructions, Gtk.AccessibleProperty.LABEL))
        # Start from the Default: the setting's text, to be edited.
        self.click(tab.from_default)
        pump_until(lambda: self.instructions(tab) == DEFAULT_AGENT_PROMPT and not tab.from_default.get_visible(),
                   timeout=WAIT)
        self.assertEqual(self.runtime.engine.get_settings({'keys': [AGENT_PROMPT], 'profile': 'agent'})['values'][
            AGENT_PROMPT]['value'], DEFAULT_AGENT_PROMPT)
        tab.instructions.get_buffer().set_text('Use short words.')
        tab.chat_input.entry.restore_draft('Kept as a draft.')
        tab.draft.changed()
        self.assertEqual(tab.read_draft()['settings']['system'], 'Use short words.')
        # The draft keeps them.
        draft_id = tab.draft.id
        tab.draft.flush()
        pump_until(lambda: store_reads.settled(self.storage) and tab.draft.idle, timeout=WAIT)
        self.close_agent(tab)
        section = window.sections['agents']
        pump_until(lambda: draft_id in section.history.draft_rows, timeout=WAIT)
        window.activate_action('win.draft_open', GLib.Variant('s', draft_id))
        pump_until(lambda: any(t.draft.id == draft_id for t in window.tabs()), timeout=WAIT)
        opened = self.ready(self.opened(next(t for t in window.tabs() if t.draft.id == draft_id)))
        self.assertEqual(self.instructions(opened), 'Use short words.')
        # Sent with the first run, as the request's and as the new session's.
        opened.switches.files_switch.set_active(False)  # no folder needed
        self.ran(opened, 'Hello.', 'Hi.')
        self.assertEqual(self.sent(opened)['system'], 'Use short words.')
        self.assertEqual(self.settings(opened)['request']['system'], 'Use short words.')
        # A tool switched writes the request again, the instructions with it.
        self.use(opened, 'kit_decide')
        pump_until(lambda: 'kit_decide' in (self.settings(opened)['request'].get('tools') or ())
                   and store_reads.settled(self.storage), timeout=WAIT)
        self.assertEqual(self.settings(opened)['request']['system'], 'Use short words.')
        # Read back when the session opens.
        session = opened.strategy.chat_id
        self.close_agent(opened)
        again = self.reopen(window, session)
        pump_until(lambda: self.instructions(again) == 'Use short words.', timeout=WAIT)
        # Only spaces are none: the session keeps none, and the next run sends none.
        again.instructions.get_buffer().set_text('   ')
        pump_until(lambda: 'system' not in self.settings(again)['request'] and store_reads.settled(self.storage),
                   timeout=WAIT)
        self.assertTrue(again.from_default.get_visible())
        first = self.newest(again)
        self.begin(again, 'Again.', answer('Again.'))
        pump_until(lambda: self.newest(again) != first, timeout=WAIT)
        self.reach(again, rec.COMPLETED)
        self.settled(again)
        self.assertNotIn('system', self.sent(again))
        # A recipe's tab has no Instructions page and no saved agents.
        window.recipes.run(self.recipe['id'])
        pump_until(lambda: any(t.recipe is not None for t in section.tabs()), timeout=WAIT)
        recipe_tab = next(t for t in section.tabs() if t.recipe is not None)
        self.agents.append(recipe_tab)
        self.assertNotIn('instructions', recipe_tab.page_scrollers)
        # Nor a Plan button, so that its pane has Changes alone (WP-414), nor the plan's switches (WP-413).
        self.assertEqual(list(recipe_tab.side.buttons), ['changes'])
        self.assertFalse(recipe_tab.plan_page.list.get_visible())
        self.assertFalse(recipe_tab.save_agent_button.get_visible())
        self.assertIsNone(recipe_tab._agents)

    # Done when 5: "Agent" puts the defaults.

    def test_choosing_agent_after_a_saved_agent_puts_the_defaults_and_clears_the_agent_part(self):
        host = self.host['id']
        stored = self.put({'name': 'Full', 'system': 'Be full.', 'thinking': True, 'tools': ['kit_decide', 'update_plan'],
                           'roles': {'writer': {'hostId': host, 'model': 'test'}},
                           'settings': {MAX_OUTPUT: 1024}})
        window, _first = self.window()
        tab = self.ready(self.opened(window.new_agent_tab()))
        pump_until(lambda: 'Full' in strings(tab.agent_choice), timeout=WAIT)
        tab.agent_choice.set_selected(strings(tab.agent_choice).index('Full'))
        self.taken(tab, 'Full')
        pump_until(lambda: self.instructions(tab) == 'Be full.' and tab.picker.input.thinking is True
                   and tab.guards.values() == {'roles': {'writer': {'hostId': host, 'model': 'test'}},
                                               'overrides': {MAX_OUTPUT: 1024}}, timeout=WAIT)
        self.assertEqual(tab.tool_names(), ['kit_decide', 'update_plan'])
        self.assertFalse(tab.agent_mark.get_visible())
        self.assertEqual(tab.line_words().split(' · ')[0], 'Full')
        self.ran(tab, 'Hello.', 'Hi.')
        settings = self.settings(tab)
        self.assertEqual((settings['agent']['id'], settings['overrides'], settings['request']['system']),
                         (stored['id'], {MAX_OUTPUT: 1024}, 'Be full.'))
        tab.agent_choice.set_selected(0)
        pump_until(lambda: tab._agent is None and self.instructions(tab) == '' and tab._tools is None
                   and tab.picker.input.thinking is None and tab.guards.values() == {}
                   and 'agent' not in self.settings(tab) and 'overrides' not in self.settings(tab)
                   and 'roles' not in self.settings(tab) and store_reads.settled(self.storage), timeout=WAIT)
        self.assertEqual(self.settings(tab).get('request'), None)
        self.assertEqual(tab.tool_names(), None)
        self.assertEqual(self.chosen(tab), _('Agent'))
        self.assertEqual(tab.line_words().split(' · ')[0], _('Agent'))
        self.assertFalse(tab.agent_mark.get_visible() or tab.save_changes_button.get_visible())

    # Fix round 1.

    def test_a_renamed_agent_is_nothing_new_and_the_tabs_that_took_it_keep_its_new_name_quietly(self):
        """A rename changes the agent's `updatedAt` but none of its settings: no line in the tabs that took it, and
        its new name and `updatedAt` kept, in the session's settings and in the draft."""
        self.storage.db.folders.add(self.work, trust='ask')
        stored = self.put({'name': 'Brief', 'system': 'Be brief.'})
        window, _first = self.window()
        tab = self.opened_from_agent(window, stored['id'], 'Brief')
        self.in_folder(tab)
        self.ran(tab, 'Hello.', 'Hi.')
        self.assertEqual(self.settings(tab)['agent'], {'id': stored['id'], 'name': 'Brief',
                                                       'updatedAt': stored['updatedAt']})
        drafted = self.opened_from_agent(window, stored['id'], 'Brief')
        renamed = self.put({'name': 'Short', 'system': 'Be brief.'}, stored['id'])
        part = {'id': stored['id'], 'name': 'Short', 'updatedAt': renamed['updatedAt']}
        pump_until(lambda: self.settings(tab).get('agent') == part and tab._agent == part and drafted._agent == part
                   and self.chosen(tab) == 'Short' and self.chosen(drafted) == 'Short'
                   and store_reads.settled(self.storage), timeout=WAIT)
        self.assertEqual(drafted.read_draft()['settings']['agent'], part)
        for each in (tab, drafted):
            self.assertFalse(each.agent_line.get_visible())
            self.assertFalse(each.use_new_button.get_visible())
            self.assertFalse(each.agent_mark.get_visible())
        self.assertEqual(self.settings(tab)['request']['system'], 'Be brief.')

    def test_recipes_an_agent_names_are_compared_and_saved_as_chosen_whether_or_not_they_can_run_now(self):
        """A recipe that works in a folder, in a tab with none, cannot run there; and an agent whose sub-agents'
        tools are off runs none. Neither marks the tab, and Save Changes keeps them."""
        engine = self.runtime.engine
        files = engine.put_recipe({'document': {'format': 1, 'name': 'Files', 'prompt': 'Look around.',
                                                'tools': ['read']}})['recipe']
        reader = self.put({'name': 'Reader', 'agentRecipes': ['Files', 'Sum']})
        lone = self.put({'name': 'Lone', 'tools': ['kit_decide'], 'agentRecipes': ['Sum']})
        window, _first = self.window()
        tab = self.opened_from_agent(window, reader['id'], 'Reader')
        self.assertIsNone(tab._folder)
        self.show_panel(tab, 'agents')
        switches = tab.agent_switches.recipe_switches
        pump_until(lambda: files['id'] in switches and self.recipe['id'] in switches
                   and not switches[files['id']].get_sensitive() and switches[self.recipe['id']].get_active(),
                   timeout=WAIT)
        self.assertEqual(tab._agent_recipes, [files['id'], self.recipe['id']])
        self.assertFalse(tab.agent_mark.get_visible())
        # The plan switched off on the Tools panel, saved: the recipe that cannot run without a folder is kept.
        tab.plan_page.switch.set_active(False)
        pump_until(lambda: tab.agent_mark.get_visible() and tab.save_changes_button.get_visible(), timeout=WAIT)
        self.assertEqual(tab._agent_recipes, [files['id'], self.recipe['id']])
        self.click(tab.save_changes_button)
        pump_until(lambda: presets.PLAN not in (self.agent('Reader')['document'].get('tools') or [presets.PLAN])
                   and not tab.agent_mark.get_visible() and not tab._agents_reading, timeout=WAIT)
        self.assertEqual(self.agent('Reader')['document']['agentRecipes'], ['Files', 'Sum'])
        # Its sub-agents' tools off: its recipe kept as well.
        other = self.opened_from_agent(window, lone['id'], 'Lone')
        self.assertFalse(other.agents_on())
        self.assertFalse(other.agent_mark.get_visible())
        other.instructions.get_buffer().set_text('Be alone.')
        pump_until(lambda: other.agent_mark.get_visible() and other.save_changes_button.get_visible(), timeout=WAIT)
        self.click(other.save_changes_button)
        pump_until(lambda: self.agent('Lone')['document'].get('system') == 'Be alone.'
                   and not other.agent_mark.get_visible() and not other._agents_reading, timeout=WAIT)
        self.assertEqual(self.agent('Lone')['document']['agentRecipes'], ['Sum'])

    def test_what_an_agent_chooses_of_skills_is_carried_compared_and_kept_by_save_changes(self):
        """The member `skills` (WP-303), untouched on the Skills panel: taken with the agent, kept through an edit, Save
        Changes, a run and its session, another client's change of it said, and gone with the agent."""
        self.storage.db.folders.add(self.work, trust='ask')
        chosen = {'choices': {'sums': 'off', 'tidy': 'always'}}
        stored = self.put({'name': 'Skilled', 'skills': chosen})
        window, _first = self.window()
        tab = self.opened_from_agent(window, stored['id'], 'Skilled')
        self.assertFalse(tab.agent_mark.get_visible())
        self.assertEqual(tab.read_draft()['settings']['skills'], chosen)
        tab.instructions.get_buffer().set_text('Be brief.')
        pump_until(lambda: tab.agent_mark.get_visible() and tab.save_changes_button.get_visible(), timeout=WAIT)
        self.click(tab.save_changes_button)
        pump_until(lambda: self.agent('Skilled')['document'].get('system') == 'Be brief.'
                   and not tab.agent_mark.get_visible() and not tab._agents_reading
                   and tab._agent_now == self.agent('Skilled'), timeout=WAIT)
        self.assertEqual(self.agent('Skilled')['document']['skills'], chosen)
        self.in_folder(tab)
        self.ran(tab, 'Hello.', 'Hi.')
        self.assertEqual((self.sent(tab)['skills'], self.settings(tab)['request']['skills']), (chosen, chosen))
        # An edit of a page once there is a session: the session keeps it, and the next run is sent it.
        tab.instructions.get_buffer().set_text('Be thorough.')
        pump_until(lambda: self.settings(tab)['request'].get('system') == 'Be thorough.', timeout=WAIT)
        self.assertEqual(self.settings(tab)['request']['skills'], chosen)
        self.ran(tab, 'Again.', 'Hi.')
        self.assertEqual(self.sent(tab)['skills'], chosen)
        # A tab opened on the session reads it. A choice changed by another client is a difference, whatever the order.
        other = self.opened_from_agent(window, stored['id'], 'Skilled')
        self.put({'name': 'Skilled', 'system': 'Be brief.',
                  'skills': {'on': True, 'choices': {'tidy': 'always', 'sums': 'off'}}}, stored['id'])
        pump_until(lambda: other._agent_now == self.agent('Skilled') and not other._agents_reading, timeout=WAIT)
        self.assertFalse(other.agent_mark.get_visible())
        self.put({'name': 'Skilled', 'system': 'Be brief.', 'skills': {'on': False}}, stored['id'])
        pump_until(lambda: other.use_new_button.get_visible(), timeout=WAIT)
        other.agent_choice.set_selected(0)
        pump_until(lambda: other._agent is None, timeout=WAIT)
        self.assertIsNone(other._skill_choice)

    def test_the_drop_down_is_off_while_the_session_s_settings_are_read_and_a_choice_made_then_is_not_taken(self):
        self.storage.db.folders.add(self.work, trust='ask')
        stored = self.put({'name': 'Brief', 'system': 'Be brief.'})
        self.put({'name': 'Other', 'system': 'Be other.'})
        window, _first = self.window()
        tab = self.opened_from_agent(window, stored['id'], 'Brief')
        self.in_folder(tab)
        self.ran(tab, 'Hello.', 'Hi.')
        session, took = tab.strategy.chat_id, self.settings(tab)['agent']
        self.close_agent(tab)
        # The tab's read of the session's settings (`_read_saved`, on a worker), held until the gate opens.
        gate, entered, real = threading.Event(), threading.Event(), self.context.engine.get_session
        self.addCleanup(gate.set)

        def held(params=None):
            if sys._getframe(1).f_code.co_qualname.endswith('_read_saved.<locals>.work') and not gate.is_set():
                entered.set()
                gate.wait(WAIT)
            return real(params)
        with patch.object(self.context.engine, 'get_session', held):
            window.open_session(session)
            pump_until(lambda: any(getattr(t.strategy, 'chat_id', None) == session and not t.closing
                                   for t in window.tabs()), timeout=WAIT)
            again = next(t for t in window.tabs() if getattr(t.strategy, 'chat_id', None) == session and not t.closing)
            self.agents.append(again)
            pump_until(lambda: entered.is_set() and again._tools_reading
                       and strings(again.agent_choice) == [*BUILT_IN, 'Brief', 'Other']
                       and not again.agent_choice.get_sensitive() and not again.use_new_button.get_sensitive(),
                       timeout=WAIT)
            # A choice made now is no choice: the drop-down is back on the agent the tab has, and nothing is read.
            asked = again._choosing
            again.agent_choice.set_selected(3)
            self.assertEqual((again.agent_choice.get_selected(), again._choosing), (0, asked))
            gate.set()
            pump_until(lambda: not again._tools_reading and again._agent == took and self.chosen(again) == 'Brief'
                       and again.agent_choice.get_sensitive() and self.instructions(again) == 'Be brief.',
                       timeout=WAIT)
        self.ready(again)
        self.assertTrue(again.agent_choice.get_sensitive())
        self.assertEqual((self.settings(again)['agent'], self.settings(again)['request']['system']),
                         (took, 'Be brief.'))
        self.assertEqual(again._folder, self.work)

    def test_what_choosing_an_agent_leaves_out_is_said_over_the_pages(self):
        """Its model, which the host does not have: the model chosen stays. A recipe it names that no saved prompt
        recipe has any longer: left out."""
        stored = self.put({'name': 'Away', 'target': {'hostId': self.host['id'], 'model': 'absent'},
                           'agentRecipes': ['Sum']})
        self.runtime.engine.delete_recipe({'id': self.recipe['id']})
        window, _first = self.window()
        tab = self.opened_from_agent(window, stored['id'], 'Away')
        model = _('The agent’s model, {model}, is not here, so the model chosen stays.').format(model='absent')
        left = _('Left out, as no saved prompt recipe has its name: {names}.').format(names='Sum')
        pump_until(lambda: tab.agent_line.get_visible() and tab.agent_words.get_text() == '\n'.join([model, left]),
                   timeout=WAIT)
        self.assertEqual(tab.picker.value()['model'], 'test')
        self.assertFalse(tab.use_new_button.get_visible())
        self.assertIsNone(tab._agent_recipes)
        # "Agent" chosen: what was left out is no longer said.
        tab.agent_choice.set_selected(0)
        pump_until(lambda: tab._agent is None and not tab.agent_line.get_visible(), timeout=WAIT)

    def test_an_item_of_the_split_button_s_menu_opens_a_tab_with_its_agent_and_its_name_keeps_its_underscore(self):
        self.put({'name': 'code_review', 'system': 'Review the code.'})
        window, _first = self.window()
        section = window.sections['agents']
        menu = section.agents_menu
        pump_until(lambda: section.bar.get_end_action_widget() is section.split_button and menu.get_n_items() == 1,
                   timeout=WAIT)
        # A menu's label is read with mnemonics: the underscore doubled, so that it shows as itself.
        self.assertEqual(menu.get_item_attribute_value(0, 'label', None).get_string(), 'code__review')
        action = menu.get_item_attribute_value(0, 'action', None).get_string()
        target = menu.get_item_attribute_value(0, 'target', None)
        before = list(section.tabs())
        self.assertTrue(section.split_button.activate_action(action, target))
        pump_until(lambda: len(section.tabs()) == len(before) + 1, timeout=WAIT)
        tab = self.taken(next(each for each in section.tabs() if each not in before), 'code_review')
        self.assertEqual(self.instructions(tab), 'Review the code.')
        self.assertIn('code_review', strings(tab.agent_choice))

    # Done when 6: the sidebar's section, its actions, the split button and the empty page.

    def test_the_sidebar_section_its_actions_the_split_button_and_the_empty_page_follow_the_saved_agents(self):
        window, _first = self.window()
        section, saved = window.sections['agents'], window.saved_agents
        tab = self.ready(self.opened(window.new_agent_tab()))
        self.assertIsNone(saved.section.get_sidebar())
        self.assertIs(section.bar.get_end_action_widget(), section.new_button)
        self.assertFalse(section.agents_list.get_visible())
        # Another client's put shows at once: in the sidebar, above the recipes, in the tab's drop-down, in the split
        # button's menu and on the empty page.
        stored = self.put({'name': 'One', 'description': 'The first.'})
        pump_until(lambda: stored['id'] in saved.items and saved.section.get_sidebar() is section.sidebar
                   and strings(tab.agent_choice) == [*BUILT_IN, 'One']
                   and section.bar.get_end_action_widget() is section.split_button, timeout=WAIT)
        sections = section.sidebar.get_sections()
        order = [sections.get_item(index) for index in range(sections.get_n_items())]
        self.assertLess(order.index(saved.section), order.index(window.recipes.section))
        menu = section.agents_menu
        self.assertEqual([(menu.get_item_attribute_value(0, 'label', None).get_string(),
                           menu.get_item_attribute_value(0, 'action', None).get_string(),
                           menu.get_item_attribute_value(0, 'target', None).get_string())],
                         [('One', 'win.new_agent_from', stored['id'])])
        row = section.agents_list.get_row_at_index(0)
        self.assertTrue(section.agents_list.get_visible())
        self.assertEqual((row.get_title(), row.get_subtitle(), row.get_action_name()),
                         ('One', 'The first.', 'win.new_agent_from'))
        # The empty page's row opens a new tab with it chosen, activated as a click or Enter activates it (the row's
        # own `activate` is Adw.ActionRow's, which only says it was activated).
        before = list(section.tabs())
        Gtk.Widget.activate(row)
        pump_until(lambda: len(section.tabs()) == len(before) + 1, timeout=WAIT)
        self.taken(next(each for each in section.tabs() if each not in before), 'One')
        # The row's menu, on a right click too.
        item = saved.items[stored['id']]
        window._setup_sidebar_menu(section.sidebar, item)
        labels = [window._sidebar_menu.get_item_attribute_value(index, 'label', None).get_string()
                  for index in range(window._sidebar_menu.get_n_items())]
        self.assertEqual(labels, [_('Rename…'), _('Duplicate'), _('Export…'), _('Show as Diagram'), _('Delete…')])
        # Duplicate: a free name, then one with a number.
        for _turn in range(2):
            window.activate_action('win.agent_duplicate', GLib.Variant('s', stored['id']))
            pump_until(lambda: len(self.runtime.engine.list_agents()['agents']) == 2 + _turn
                       and len(saved.items) == 2 + _turn, timeout=WAIT)
        copy = _('{name} (Copy)').format(name='One')
        self.assertEqual(sorted(agent['name'] for agent in self.runtime.engine.list_agents()['agents']),
                         sorted(['One', copy, _('{name} (Copy) {number}').format(name='One', number=2)]))
        self.assertEqual(self.agent(copy)['document'], {'format': 1, 'name': copy, 'description': 'The first.'})
        # Rename, and a name the built-in has refused in a toast.
        asked = saved.rename(stored['id'])
        asked.get_extra_child().set_text('Uno')
        asked.emit('response', 'save')
        pump_until(lambda: saved.items[stored['id']].get_title() == 'Uno' and 'Uno' in strings(tab.agent_choice),
                   timeout=WAIT)
        asked = saved.rename(stored['id'])
        asked.get_extra_child().set_text('Agent')
        told = []
        with patch.object(window, 'say', told.append):
            asked.emit('response', 'save')
            pump_until(lambda: told and self.context.services.idle, timeout=WAIT)
        self.assertTrue(told[0].startswith('name: '), told)
        self.assertEqual(self.runtime.engine.get_agent({'id': stored['id']})['name'], 'Uno')
        # Delete asks first, saying sessions made from it keep their settings.
        asked = saved.delete(stored['id'])
        self.assertEqual(asked.get_body(), _('Permanently delete the agent “{0}”? Sessions made from it keep their '
                                             'settings.').format('Uno'))
        asked.emit('response', 'cancel')
        pump_until(lambda: self.context.services.idle, timeout=WAIT)
        self.assertIsNotNone(self.runtime.engine.get_agent({'id': stored['id']}))
        for agent in self.runtime.engine.list_agents()['agents']:
            asked = saved.delete(agent['id'])
            asked.emit('response', 'delete')
        # None left: the section goes, and the plain button and an empty list are back.
        pump_until(lambda: not saved.items and saved.section.get_sidebar() is None
                   and section.bar.get_end_action_widget() is section.new_button
                   and not section.agents_list.get_visible() and strings(tab.agent_choice) == [*BUILT_IN],
                   timeout=WAIT)


    # WP-273: an agent in a file.

    def import_agent(self, window, path):
        """Import Agent… with the file dialog answered with `path`: the dialog it opens."""
        saved = window.saved_agents
        saved.dialog = None
        opening, finishing = chosen_file(path)
        with opening, finishing:
            window.activate_action('win.agent_import', None)
            pump_until(lambda: saved.dialog is not None, timeout=WAIT)
        return saved.dialog

    def written(self, name, content):
        path = os.path.join(self.temp.name, name)
        with open(path, 'wb') as stream:
            stream.write(content if isinstance(content, bytes) else json.dumps(content).encode('utf-8'))
        return path

    @staticmethod
    def titles(listed):
        return [(row.get_title(), row.get_subtitle()) for row in listed.rows]

    def test_an_agent_exported_and_imported_again_from_the_window_has_every_field(self):
        window, _first = self.window()
        saved = window.saved_agents
        # The sidebar header's import button: Import…, a menu of the recipe's import and the agent's.
        button = window.recipes.import_button
        self.assertIsInstance(button, Gtk.MenuButton)
        self.assertEqual(button.get_tooltip_text(), _('Import…'))
        menu = button.get_menu_model()
        self.assertEqual([(menu.get_item_attribute_value(index, 'label', None).get_string(),
                           menu.get_item_attribute_value(index, 'action', None).get_string())
                          for index in range(menu.get_n_items())],
                         [(_('Import Recipe…'), 'win.recipe_import'), (_('Import Agent…'), 'win.agent_import')])
        host = self.host['id']
        document = {'format': 1, 'name': 'Reviewer', 'description': 'Reads a change.',
                    'target': {'hostId': host, 'model': 'test'}, 'thinking': True, 'system': 'Be exact.',
                    'tools': ['kit_decide'], 'agentRecipes': ['Sum'],
                    'roles': {'writer': {'hostId': host, 'model': 'zeta'}},
                    'allowedModels': [{'hostId': host, 'model': None}],
                    'skills': {'choices': {'sums': 'always', 'tidy': 'off'}},
                    'settings': {'limits.max_turns': 5, 'approval.read': 'always'}}
        stored = self.put(document)
        pump_until(lambda: stored['id'] in saved.items, timeout=WAIT)
        path = os.path.join(self.temp.name, 'exported.json')
        told = []
        saving, finishing = saved_to(path)
        with saving, finishing, patch.object(window, 'say', told.append):
            window.activate_action('win.agent_export', GLib.Variant('s', stored['id']))
            pump_until(lambda: told == [_('Agent exported')], timeout=WAIT)
        with open(path, encoding='utf-8') as stream:
            text = stream.read()
        self.assertEqual(json.loads(text), document)
        self.assertIn('\n  "format": 1', text)  # pretty-printed
        self.runtime.engine.delete_agent({'id': stored['id']})
        pump_until(lambda: not saved.items, timeout=WAIT)
        dialog = self.import_agent(window, path)
        pump_until(lambda: dialog.clean and dialog.action_button.get_visible() and dialog.summary.get_visible(),
                   timeout=WAIT)
        model = _('{0} on {1}')
        title = self.context.directory.tool('kit_decide')['title']
        registry = default_registry()
        self.assertEqual(self.titles(dialog.summary), [
            (_('Name'), 'Reviewer'), (_('Description'), 'Reads a change.'),
            (_('Model'), model.format('test', self.host['name'])), (_('Thinking'), _('On')),
            (_('Speed'), _('Standard')), (_('Reply Detail'), _('Automatic')),
            (_('Tools'), _('{0}: {1}').format(ngettext('{0} tool', '{0} tools', 1).format(1), title)),
            (_('Recipes sub-agents may run'), 'Sum'),
            (_('Skills'), 'On · sums: Always Loaded, tidy: Off'),
            (_('Roles'), _('{0}: {1}').format('writer', model.format('zeta', self.host['name']))),
            (_('Allowed Models'), _('Every model of {0}').format(self.host['name'])),
            (_('Settings'), ', '.join(_('{0}: {1}').format(registry.get(key).label(), value_words(registry.get(key), value))
                                      for key, value in document['settings'].items())),
            (_('Instructions'), 'Be exact.'),
            (not_on_words(['sums']), '')])
        told.clear()
        with patch.object(window, 'say', told.append):
            self.click(dialog.action_button)
            pump_until(lambda: dialog.closed and saved.dialog is None and told == [_('Agent imported')]
                       and len(saved.items) == 1, timeout=WAIT)
        self.assertEqual(self.agent('Reviewer')['document'], document)

    def test_import_agent_refuses_a_file_that_would_widen_by_field_and_one_that_is_no_agent_in_words(self):
        window, _first = self.window()
        settings = self.storage.db.settings
        settings.set('approval.read', 'always', 'cli')
        settings.set_allowed_models('agent', [(self.host['id'], None)])
        host = self.host['id']
        for field, document, strict in (
                ('folder', {'format': 1, 'name': 'Here', 'folder': self.work}, None),
                ('settings.approval.read', {'format': 1, 'name': 'Loose', 'settings': {'approval.read': 'never'}},
                 None),
                ('allowedModels[1]', {'format': 1, 'name': 'Wide', 'allowedModels': [{'hostId': None, 'model': None}]},
                 None),
                # Its model one a profile a run of it may have does not allow (a command's, here).
                ('target', {'format': 1, 'name': 'Other', 'target': {'hostId': host, 'model': 'zeta'}},
                 lambda: settings.set_allowed_models('cli', [(host, 'test')]))):
            with self.subTest(field=field):
                if strict is not None:
                    strict()
                dialog = self.import_agent(window, self.written(f'{field}.json', document))
                pump_until(lambda: dialog.findings.get_visible() and not dialog.busy, timeout=WAIT)
                self.assertEqual([title for title, _words in self.titles(dialog.findings)], [field])
                self.assertFalse(dialog.action_button.get_visible())
                self.assertFalse(dialog.summary.get_visible())
                dialog.close()
                pump_until(lambda: window.saved_agents.dialog is None, timeout=WAIT)
        dialog = self.import_agent(window, self.written('broken.json', b'{not json'))
        pump_until(lambda: dialog.notice.get_visible(), timeout=WAIT)
        self.assertEqual(dialog.notice.get_text(), _('This file is not JSON: line {0}, column {1}.').format(1, 2))
        self.assertFalse(dialog.action_button.get_visible())
        self.assertEqual(self.runtime.engine.list_agents()['agents'], [])


if __name__ == '__main__':
    unittest.main()
