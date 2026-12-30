"""The Instructions panel's texts under the tab's own field (step 22, WP-431), from a real window over a real engine: the
four an agent is given that a person may change, each written as it is left, read back in a new tab, emptied and gone; whose
text is used while a field is empty, and Start from the Default from each; a text refused, by the setting and by the engine;
a draft's, sent with its first run; an edit kept as the pane, the tab and the application close; and Your Instructions, whose button
opens Preferences there. Then the four in a saved agent. The panel among the other four is in `test_session_panels`, the
texts for every agent in `test_preferences`, and what an agent is sent in `test_given_words`. Needs a display."""
import unittest
from gettext import gettext as _
from unittest.mock import Mock, patch

from gi.repository import Gdk, Gtk

import test_saved_agents_view as saved_agents
from src.settings_policy import PLAN_FIRST
from src.settings_registry import (DELEGATING_INSTRUCTIONS, LATER_TASK_INSTRUCTIONS, OWN_INSTRUCTIONS,
                                   OWN_INSTRUCTIONS_BYTES, PLANNING_INSTRUCTIONS, SUMMARY_INSTRUCTIONS, default_registry)
from src.widgets.own_instructions import OwnInstructions
from src.window_state import PANE_LEAST
from test_agent_view import WAIT, AgentCase, strings
from test_chat_view import answer
from test_ui import pump_until

FOUR = (PLANNING_INSTRUCTIONS, DELEGATING_INSTRUCTIONS, LATER_TASK_INSTRUCTIONS, SUMMARY_INSTRUCTIONS)
TUREEN_S = 'Left empty, Tureen’s own text is used.'
EVERYONE_S = 'Left empty, the text set for every agent in Preferences is used.'


class WordsCase(AgentCase):
    def setUp(self):
        super().setUp()
        # Sections unfold at once: Broadway's server, which local runs draw on, aborts (`decode_nodes`) where the next one
        # unfolds after a text was put in a field on its way open.
        settings = Gtk.Settings.get_default()
        self.addCleanup(settings.set_property, 'gtk-enable-animations', settings.get_property('gtk-enable-animations'))
        settings.set_property('gtk-enable-animations', False)

    def quiet(self, tab):
        return not tab.guards.writing and not tab.guards._reading and self.context.services.idle

    def panel(self, tab):
        """The Instructions panel shown and read, its four sections in order."""
        self.show_panel(tab, 'instructions')
        words = tab.guards.words
        pump_until(lambda: all(each.stored is not None for each in words.values()) and self.quiet(tab), timeout=WAIT)
        return words

    def session_tab(self, window):
        """A tab with a session, one run ended, its Instructions panel shown."""
        tab = self.opened(window.new_agent_tab())
        tab.switches.files_switch.set_active(False)  # no folder needed
        self.begin(tab, 'Hello.', answer('Hi.'))
        self.settled(tab)
        pump_until(lambda: tab.guards.session == tab.strategy.chat_id and self.quiet(tab), timeout=WAIT)
        self.panel(tab)
        return tab

    def open(self, words):
        words.row.set_expanded(True)
        pump_until(lambda: words.field.get_mapped() and words.field.is_sensitive(), timeout=WAIT)
        return words

    def edit(self, words, text):
        """`text` typed in the section's field, which has the keyboard's focus."""
        self.open(words)
        window = words.field.get_root()
        window.set_focus(words.field)
        self.assertIs(window.get_focus(), words.field)
        words.field.get_buffer().set_text(text)

    def held(self, session):
        settings = self.runtime.engine.get_session({'contextId': session})['settings'] or {}
        return settings.get('overrides') or {}

    def elsewhere(self, key, value):
        self.runtime.engine.set_setting({'key': key, 'value': value})


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class SessionWordsTests(WordsCase):
    def test_each_of_the_four_is_written_as_it_is_left_read_back_in_a_new_tab_and_gone_once_emptied(self):
        window, _first = self.window()
        tab = self.session_tab(window)
        session, words = tab.strategy.chat_id, tab.guards.words
        self.assertEqual(tuple(words), FOUR)
        self.assertEqual([each.row.get_title() for each in words.values()],
                         [_('Planning'), _('Delegating'), _('A Later Task'), _('Summarising')])
        sent = {key: words[key].row.get_subtitle() for key in FOUR}
        kept = {}
        for key in FOUR:
            with self.subTest(key=key):
                self.edit(words[key], f'Mine for {key}.\nAnd more.')
                self.assertEqual(self.held(session), kept)  # not a write for each letter
                self.assertTrue(Gtk.test_accessible_has_property(words[key].field, Gtk.AccessibleProperty.LABEL))
                kept[key] = f'Mine for {key}.\nAnd more.'
                window.set_focus(tab.instructions)
                pump_until(lambda: self.held(session) == kept and self.quiet(tab), timeout=WAIT)
                self.assertEqual((words[key].row.get_subtitle(), words[key].line.get_visible()),
                                 (f'{sent[key]} · {_("This session’s own")}', False))
        self.close_agent(tab)
        again = self.reopen(window, session)
        words = self.panel(again)
        pump_until(lambda: {key: words[key].text() for key in FOUR} == kept, timeout=WAIT)
        for key in FOUR:
            with self.subTest(key=key, emptied=True):
                self.edit(words[key], ' \n')
                del kept[key]
                # Its section folded, as well as the focus gone, is a field left.
                words[key].row.set_expanded(False)
                pump_until(lambda: self.held(session) == kept and self.quiet(again)
                           and words[key].row.get_subtitle() == sent[key], timeout=WAIT)
                self.assertEqual(words[key].text(), '')

    def test_an_empty_field_says_whose_text_is_used_and_starts_from_that_one(self):
        window, _first = self.window()
        tab = self.session_tab(window)
        session, words = tab.strategy.chat_id, tab.guards.words
        for key in FOUR:
            with self.subTest(key=key):
                each, default = self.open(words[key]), default_registry().get(key).default
                self.assertEqual((each.whose.get_text(), each.count.get_text()), (_(TUREEN_S), '0 of 8,192 bytes used'))
                self.click(each.from_default)
                self.assertEqual((each.text(), each.line.get_visible(), self.held(session)), (default, False, {}))
                self.assertIs(window.get_focus(), each.field)
                each.field.get_buffer().set_text('')
                self.elsewhere(key, 'For every agent.')
                pump_until(lambda: each.whose.get_text() == _(EVERYONE_S) and self.quiet(tab), timeout=WAIT)
                self.assertEqual(each.row.get_subtitle(), words[key]._sent_words)  # none of the session's own
                self.click(each.from_default)
                self.assertEqual(each.text(), 'For every agent.')
                window.set_focus(tab.instructions)
                pump_until(lambda: self.held(session) == {key: 'For every agent.'} and self.quiet(tab), timeout=WAIT)
                self.edit(each, '')
                window.set_focus(tab.instructions)
                pump_until(lambda: self.held(session) == {} and self.quiet(tab), timeout=WAIT)

    def test_a_text_too_long_or_with_a_hidden_character_is_said_and_never_written_and_stays_in_its_field(self):
        window, _first = self.window()
        tab = self.session_tab(window)
        session, words = tab.strategy.chat_id, tab.guards.words[LATER_TASK_INSTRUCTIONS]
        for text, why in (('é' * (OWN_INSTRUCTIONS_BYTES // 2 + 1), 'must be at most 8192 bytes of text; this is 8194.'),
                          ('a\u202eb', 'holds a hidden character, U+202E. Remove it.')):
            with self.subTest(why=why):
                self.edit(words, text)
                self.assertEqual(words.count.has_css_class('error'), len(text) > 3)
                self.assertFalse(words.notice.get_text().endswith(why))  # said as it is left, not as it is typed
                with patch.object(tab.guards, 'change_parts', wraps=tab.guards.change_parts) as written:
                    window.set_focus(tab.instructions)
                    self.assertTrue(words.notice.get_text().endswith(why), words.notice.get_text())
                written.assert_not_called()
                # Something else written meanwhile leaves it as it is.
                self.elsewhere(SUMMARY_INSTRUCTIONS, f'For every agent, {len(text)}.')
                pump_until(lambda: tab.guards.words[SUMMARY_INSTRUCTIONS].below == f'For every agent, {len(text)}.'
                           and self.quiet(tab), timeout=WAIT)
                self.assertEqual((words.text(), words.notice.get_mapped(), self.held(session)), (text, True, {}))
        self.edit(words, 'Put right.')
        window.set_focus(tab.instructions)
        pump_until(lambda: self.held(session) == {LATER_TASK_INSTRUCTIONS: 'Put right.'} and self.quiet(tab), timeout=WAIT)
        self.assertFalse(words.notice.get_visible())

    def test_a_text_the_engine_refuses_is_said_in_the_panel_kept_and_written_as_it_is_left_again(self):
        window, _first = self.window()
        tab = self.session_tab(window)
        session, words = tab.strategy.chat_id, tab.guards.words[DELEGATING_INSTRUCTIONS]

        def system():
            return self.runtime.engine.get_session({'contextId': session})['settings']['request'].get('system')
        refuse = Mock(side_effect=RuntimeError('No room is left.'))
        with patch.dict(tab.engine.__dict__, update_session=refuse):
            self.edit(words, 'One at a time.')
            window.set_focus(tab.instructions)
            pump_until(lambda: words.notice.get_mapped() and self.quiet(tab), timeout=WAIT)
            self.assertEqual((words.notice.get_text(), words.text()), ('No room is left.', 'One at a time.'))
            tab.instructions.get_buffer().set_text('Use short words.')
            pump_until(lambda: tab.instructions_notice.get_mapped() and self.quiet(tab), timeout=WAIT)
            self.assertEqual(tab.instructions_notice.get_text(), 'No room is left.')
        self.edit(words, 'One at a time.')
        window.set_focus(tab.instructions)
        tab.instructions.get_buffer().set_text('Use long words.')
        pump_until(lambda: self.held(session) == {DELEGATING_INSTRUCTIONS: 'One at a time.'}
                   and system() == 'Use long words.' and self.quiet(tab), timeout=WAIT)
        pump_until(lambda: not words.notice.get_visible() and not tab.instructions_notice.get_visible(), timeout=WAIT)

    def test_a_draft_keeps_its_texts_and_its_first_run_is_sent_them(self):
        window, _first = self.window()
        tab = self.opened(window.new_agent_tab())
        tab.switches.files_switch.set_active(False)
        words = self.panel(tab)
        tab.guards.plan_first.row.set_active(True)
        for key in FOUR:
            self.edit(words[key], f'Mine for {key}.')
        window.set_focus(tab.instructions)
        mine = {key: f'Mine for {key}.' for key in FOUR}
        pump_until(lambda: tab.guards.own_overrides == {PLAN_FIRST: True, **mine}, timeout=WAIT)
        self.assertEqual(tab.read_draft()['settings']['guards']['overrides'], {PLAN_FIRST: True, **mine})
        self.begin(tab, 'Hello.', answer('Hi.'))
        self.settled(tab)
        self.assertEqual(self.held(tab.strategy.chat_id), {PLAN_FIRST: True, **mine})
        given = [message['content'] for call in self.chat.call_args_list for message in call.kwargs['messages']
                 if message['role'] == 'system']
        self.assertTrue(any(mine[PLANNING_INSTRUCTIONS] in text for text in given), given)
        self.assertFalse(any(default_registry().get(PLANNING_INSTRUCTIONS).default in text for text in given))

    def test_an_edit_is_kept_as_the_pane_and_the_tab_close_and_as_the_application_quits(self):
        window, _first = self.window()
        tab = self.session_tab(window)
        session = tab.strategy.chat_id
        self.edit(tab.guards.words[PLANNING_INSTRUCTIONS], 'As the pane closes.')
        self.click(tab.side.buttons['instructions'])  # closes the pane
        pump_until(lambda: self.held(session) == {PLANNING_INSTRUCTIONS: 'As the pane closes.'} and self.quiet(tab),
                   timeout=WAIT)
        self.panel(tab)
        self.edit(tab.guards.words[PLANNING_INSTRUCTIONS], 'As the tab closes.')
        self.close_agent(tab)
        pump_until(lambda: self.held(session) == {PLANNING_INSTRUCTIONS: 'As the tab closes.'}, timeout=WAIT)
        again = self.reopen(window, session)
        words = self.panel(again)
        words[SUMMARY_INSTRUCTIONS].field.get_buffer().set_text('Another, not left.')
        self.edit(words[PLANNING_INSTRUCTIONS], 'As all of it closes.')
        with patch.object(self.context, 'shutdown'):
            window.request_shutdown()
            pump_until(lambda: window._allow_close, timeout=WAIT)
        self.assertEqual(self.held(session), {PLANNING_INSTRUCTIONS: 'As all of it closes.',
                                              SUMMARY_INSTRUCTIONS: 'Another, not left.'})

    def test_the_panel_is_as_narrow_as_the_pane_may_be_with_each_section_open_and_scrolls_as_a_whole(self):
        window, _first = self.window()
        tab = self.session_tab(window)
        tab.side.pane_width = PANE_LEAST
        for key, words in tab.guards.words.items():
            with self.subTest(key=key):
                self.open(words)
                self.assertLessEqual(tab.side.pane.measure(Gtk.Orientation.HORIZONTAL, -1).minimum, PANE_LEAST)
        bar = tab.session_panels['instructions'].get_vadjustment()
        pump_until(lambda: bar.get_upper() > bar.get_page_size() > 0, timeout=WAIT)

        def seen():
            # Scrolled to its end at each look: the panel may still grow after the first (CI's display, `ab8ae6e`).
            bar.set_value(bar.get_upper() - bar.get_page_size())
            found, box = tab.own_words.open.compute_bounds(tab.session_panels['instructions'])
            return found and box.get_y() + box.get_height() <= tab.session_panels['instructions'].get_height()
        pump_until(seen, timeout=WAIT)

    def test_your_instructions_are_read_in_the_panel_and_its_button_opens_preferences_at_them(self):
        window, _first = self.window()
        tab = self.opened(window.new_agent_tab())
        self.panel(tab)
        own = tab.own_words
        pump_until(lambda: own.words.get_mapped() and own.words.get_text() == _('None.'), timeout=WAIT)
        self.elsewhere(OWN_INSTRUCTIONS, 'Answer in British English.')
        pump_until(lambda: own.words.get_text() == 'Answer in British English.', timeout=WAIT)
        self.assertTrue(own.words.get_selectable())
        self.click(own.open)
        pump_until(lambda: window.preferences is not None and window.preferences.get_mapped(), timeout=WAIT)
        dialog = window.preferences
        field = next(row for row in dialog.column_rows if type(row) is OwnInstructions).field
        pump_until(lambda: dialog.get_visible_page_name() == 'tools' and field.get_mapped() and field.is_focus(),
                   timeout=WAIT)
        dialog.force_close()
        pump_until(lambda: window.preferences is None, timeout=WAIT)


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class SavedAgentWordsTests(WordsCase):
    ready, taken, agent = (saved_agents.SavedAgentsTests.ready, saved_agents.SavedAgentsTests.taken,
                           saved_agents.SavedAgentsTests.agent)
    chosen = staticmethod(saved_agents.SavedAgentsTests.chosen)

    def test_a_saved_agent_keeps_the_four_gives_them_to_a_new_tab_and_differs_by_one_changed(self):
        window, _first = self.window()
        tab = self.ready(self.opened(window.new_agent_tab()))
        words = self.panel(tab)
        mine = {key: f'Mine for {key}.' for key in FOUR}
        for key in FOUR:
            self.edit(words[key], mine[key])
        window.set_focus(tab.instructions)
        pump_until(lambda: tab.guards.own_overrides == mine, timeout=WAIT)
        self.click(tab.save_agent_button)
        tab.save_dialog.name_row.set_text('Worded')
        self.click(tab.save_dialog.save_button)
        pump_until(lambda: self.agent('Worded') is not None and self.chosen(tab) == 'Worded' and tab.save_dialog is None,
                   timeout=WAIT)
        self.assertEqual(self.agent('Worded')['document']['settings'], mine)
        again = self.ready(self.opened(window.new_agent_tab()))
        words = self.panel(again)
        pump_until(lambda: 'Worded' in strings(again.agent_choice), timeout=WAIT)
        again.agent_choice.set_selected(strings(again.agent_choice).index('Worded'))
        self.taken(again, 'Worded')
        pump_until(lambda: {key: words[key].text() for key in FOUR} == mine, timeout=WAIT)
        self.assertFalse(again.agent_mark.get_visible())
        self.edit(words[SUMMARY_INSTRUCTIONS], 'Changed.')
        window.set_focus(again.instructions)
        pump_until(again.agent_mark.get_visible, timeout=WAIT)
        self.edit(words[SUMMARY_INSTRUCTIONS], mine[SUMMARY_INSTRUCTIONS])
        window.set_focus(again.instructions)
        pump_until(lambda: not again.agent_mark.get_visible(), timeout=WAIT)


if __name__ == '__main__':
    unittest.main()
