"""A field of a settings row left, or closed, with an edit not applied (WP-425): written as if it had been, on an agent
tab's Limits panel (a session's own value and a draft's) and in Preferences; the word for an empty value only once an empty
one is stored; a value refused never written, nor one the row was only offered."""
import unittest
from unittest.mock import Mock, patch

from gi.repository import Adw, Gdk, Gtk

from src.agent import context as contexts
from src.model_manager import ModelDetailsView
from src.settings_policy import MAX_TOOL_CALLS, MAX_TURNS
from src.widgets.setting_rows import SettingRow
from test_agent_view import WAIT, AgentCase
from test_chat_view import answer, find
from test_ui import pump_until


def tick(row):
    """Whether the row shows its button to apply what is typed."""
    return any(button.get_visible() and button.get_child_visible() for button in find(row, Gtk.Button)
               if button.get_icon_name() == 'adw-entry-apply-symbolic')


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class LimitKeptTests(AgentCase):
    def limits_tab(self, window):
        tab = self.opened(window.new_agent_tab())
        self.show_panel(tab, 'limits')
        pump_until(lambda: all(row.loaded for row in tab.guards.limits.values()) and not tab.guards._reading,
                   timeout=WAIT)
        return tab

    def session_tab(self, window):
        """A tab whose session holds 50 turns of its own, its Limits panel shown."""
        tab = self.limits_tab(window)
        tab.switches.files_switch.set_active(False)  # no folder needed
        turns = tab.guards.limits[MAX_TURNS]
        turns.row.set_text('50')
        turns.row.emit('apply')
        self.begin(tab, 'Hello.', answer('Hi.'))
        self.settled(tab)
        self.show_panel(tab, 'limits')
        pump_until(lambda: self.held(tab) == {MAX_TURNS: 50} and tab.guards.session == tab.strategy.chat_id
                   and self.quiet(tab) and turns.row.get_text() == '50', timeout=WAIT)
        return tab

    def quiet(self, tab):
        return not tab.guards.writing and not tab.guards._reading and self.context.services.idle

    def held(self, tab):
        """The session's own overrides, as the store has them."""
        session = self.runtime.engine.get_session({'contextId': tab.strategy.chat_id})
        return (session['settings'] or {}).get('overrides') or {}

    def focus(self, row):
        """The keyboard focus put in the field of `row`, a widget, as its window has it whether or not it is active."""
        window = row.get_root()
        window.set_focus(row.get_delegate())
        self.assertTrue(window.get_focus() is not None and window.get_focus().is_ancestor(row))

    def edit(self, setting, text):
        self.focus(setting.row)
        setting.row.set_text(text)

    def stored(self, key):
        return {row['profile']: row['value'] for row in self.storage.db.settings.rows(key)}

    def preferences(self, window):
        self.runtime.engine.set_setting({'key': MAX_TURNS, 'value': 50})
        dialog = window.show_preferences()
        pump_until(lambda: dialog.get_mapped() and dialog.loaded and dialog.lane.idle
                   and dialog.setting_rows[MAX_TURNS].row.get_text() == '50', timeout=WAIT)
        dialog.set_visible_page_name(dialog.setting_rows[MAX_TURNS].descriptor.group.page.id)
        pump_until(lambda: dialog.setting_rows[MAX_TURNS].row.get_mapped(), timeout=WAIT)
        return dialog

    def counted(self, setting):
        """The calls of the engine's that write `setting`, a row's, from here on."""
        setting.engine = Mock(wraps=setting.engine)
        return setting.engine.set_setting

    def closed(self, dialog):
        dialog.force_close()
        pump_until(lambda: dialog.closed and dialog.lane.idle, timeout=WAIT)

    def test_a_session_s_limit_emptied_and_left_is_unlimited_and_says_so_once_it_is_stored(self):
        window, _first = self.window()
        tab = self.session_tab(window)
        turns, calls = tab.guards.limits[MAX_TURNS], tab.guards.limits[MAX_TOOL_CALLS]
        self.edit(turns, '')
        self.assertFalse(turns.empty.get_visible())
        self.assertTrue(tick(turns.row))
        self.assertEqual(self.held(tab), {MAX_TURNS: 50})
        self.focus(calls.row)
        self.assertFalse(turns.empty.get_visible())  # asked, not told
        # An edit begun meanwhile in the next row outlives what is told of the first.
        calls.row.set_text('12')
        pump_until(lambda: self.held(tab) == {MAX_TURNS: None} and turns.empty.get_visible() and self.quiet(tab),
                   timeout=WAIT)
        self.assertEqual((turns.row.get_text(), calls.row.get_text()), ('', '12'))
        self.assertFalse(tick(turns.row))
        self.assertTrue(tick(calls.row))

    def test_a_session_s_limit_emptied_is_kept_as_its_tab_closes(self):
        window, _first = self.window()
        tab = self.session_tab(window)
        self.edit(tab.guards.limits[MAX_TURNS], '')
        self.close_agent(tab)
        pump_until(lambda: self.held(tab) == {MAX_TURNS: None}, timeout=WAIT)

    def test_a_session_s_limit_is_kept_as_another_panel_is_chosen_and_as_the_pane_closes(self):
        window, _first = self.window()
        tab = self.session_tab(window)
        turns = tab.guards.limits[MAX_TURNS]
        for text, value, button in (('7', 7, 'asking'), ('', None, 'limits')):  # its own button closes the pane
            with self.subTest(button=button):
                self.show_panel(tab, 'limits')
                self.edit(turns, text)
                self.click(tab.side.buttons[button])
                pump_until(lambda: not turns.row.get_mapped() and self.held(tab) == {MAX_TURNS: value} and self.quiet(tab),
                           timeout=WAIT)

    def test_two_limits_edited_as_the_application_quits_are_both_kept(self):
        window, _first = self.window()
        tab = self.session_tab(window)
        tab.guards.limits[MAX_TOOL_CALLS].row.set_text('7')
        self.edit(tab.guards.limits[MAX_TURNS], '')
        with patch.object(self.context, 'shutdown'):
            window.request_shutdown()
            pump_until(lambda: window._allow_close, timeout=WAIT)
        self.assertEqual(self.storage.db.runs.get_session(tab.strategy.chat_id)['settings']['overrides'],
                         {MAX_TURNS: None, MAX_TOOL_CALLS: 7})

    def test_a_draft_s_limit_emptied_and_left_or_closed_is_the_draft_s(self):
        self.runtime.engine.set_setting({'key': MAX_TURNS, 'value': 50})
        window, _first = self.window()
        tab = self.limits_tab(window)
        turns = tab.guards.limits[MAX_TURNS]
        self.edit(turns, '')
        self.assertFalse(turns.empty.get_visible())
        self.focus(tab.guards.limits[MAX_TOOL_CALLS].row)
        self.assertEqual(tab.read_draft()['settings']['guards'], {'overrides': {MAX_TURNS: None}})
        self.assertTrue(turns.empty.get_visible())
        self.assertFalse(tick(turns.row))
        # Closed in the middle of another edit: kept with the draft, which a task makes one worth keeping.
        tab.chat_input.entry.restore_draft('Not sent yet.')
        tab.draft.changed()
        self.edit(tab.guards.limits[MAX_TOOL_CALLS], '9')
        draft_id = tab.draft.id
        self.close_agent(tab)
        kept = self.runtime.engine.get_draft({'id': draft_id})
        self.assertEqual(kept['settings']['guards'], {'overrides': {MAX_TURNS: None, MAX_TOOL_CALLS: 9}})

    def test_a_limit_in_preferences_emptied_and_left_or_closed_is_unlimited(self):
        window, _first = self.window()
        dialog = self.preferences(window)
        turns = dialog.setting_rows[MAX_TURNS]
        self.edit(turns, '')
        self.assertFalse(turns.empty.get_visible())
        self.assertEqual(self.stored(MAX_TURNS), {'': 50})
        self.focus(dialog.setting_rows[MAX_TOOL_CALLS].row)
        pump_until(lambda: self.stored(MAX_TURNS) == {'': None} and turns.empty.get_visible(), timeout=WAIT)
        self.assertFalse(tick(turns.row))
        self.closed(dialog)
        dialog = self.preferences(window)
        self.edit(dialog.setting_rows[MAX_TURNS], '')
        self.closed(dialog)
        self.assertEqual(self.stored(MAX_TURNS), {'': None})

    def test_a_limit_refused_says_why_as_it_is_left_and_is_never_written(self):
        window, _first = self.window()
        dialog = self.preferences(window)
        turns = dialog.setting_rows[MAX_TURNS]
        written = self.counted(turns)
        for text in ('0', 'many'):
            with self.subTest(text=text):
                self.edit(turns, text)
                self.focus(dialog.setting_rows[MAX_TOOL_CALLS].row)
                self.assertTrue(turns.error)
                self.assertEqual(turns.row.get_text(), text)
                turns.row.emit('apply')  # the same words as Apply has
                said = turns.error
                self.focus(turns.row)
                self.focus(dialog.setting_rows[MAX_TOOL_CALLS].row)
                self.assertEqual(turns.error, said)
                turns.refresh(50, 'global')
                self.assertEqual((turns.row.get_text(), turns.error), (text, said))
        # Another value told, one refused and left gives way to it.
        self.runtime.engine.set_setting({'key': MAX_TURNS, 'value': 20})
        pump_until(lambda: turns.row.get_text() == '20' and turns.error is None, timeout=WAIT)
        self.edit(turns, '0')
        self.closed(dialog)
        written.assert_not_called()
        self.assertEqual(self.stored(MAX_TURNS), {'': 20})

    def test_a_row_left_as_it_was_writes_nothing_and_one_applied_is_written_once(self):
        window, _first = self.window()
        dialog = self.preferences(window)
        turns, other = dialog.setting_rows[MAX_TURNS], dialog.setting_rows[MAX_TOOL_CALLS]
        written = self.counted(turns)
        self.focus(turns.row)
        self.focus(other.row)
        self.edit(turns, '60')
        turns.row.set_text(' 50 ')
        self.focus(other.row)
        pump_until(lambda: dialog.lane.idle, timeout=WAIT)
        written.assert_not_called()
        self.edit(turns, '60')
        turns.row.get_delegate().emit('activate')  # Enter
        self.focus(other.row)
        pump_until(lambda: self.stored(MAX_TURNS) == {'': 60} and turns._shown == 60, timeout=WAIT)
        self.focus(turns.row)
        self.closed(dialog)
        written.assert_called_once_with({'key': MAX_TURNS, 'value': 60})

    def test_a_value_reset_is_not_written_as_the_row_is_left(self):
        window, _first = self.window()
        dialog = self.preferences(window)
        turns = dialog.setting_rows[MAX_TURNS]
        written = self.counted(turns)
        self.edit(turns, '60')
        turns.reset.emit('clicked')
        self.focus(dialog.setting_rows[MAX_TOOL_CALLS].row)
        pump_until(lambda: self.stored(MAX_TURNS) == {} and turns.row.get_text() == '' and turns.empty.get_visible(),
                   timeout=WAIT)
        written.assert_not_called()

    def test_a_model_s_context_size_typed_is_kept_as_its_page_closes(self):
        window, _first = self.window()
        host = self.storage.get_all_hosts()[0]
        window.show_context_size(host['id'], 'test')
        pump_until(lambda: isinstance(window.get_visible_dialog(), ModelDetailsView), timeout=WAIT)
        view, (manager,) = window.get_visible_dialog(), window.model_managers
        pump_until(lambda: view.context_size.loaded and view.context_size.row.get_mapped()
                   and self.context.services.idle, timeout=WAIT)
        view.context_size.row.set_text('8192')
        view.close()
        manager.close()
        asked = {'hostId': host['id'], 'model': 'test'}
        pump_until(lambda: self.runtime.engine.get_model_settings(asked)['contextSize'] == 8192, timeout=WAIT)

    def test_a_value_offered_is_written_when_applied_or_changed_not_as_the_row_is_left(self):
        written = []
        window = Adw.Window()
        self.windows.append(window)
        offered, other = (SettingRow(None, lambda work: None, contexts.SIZE, write=written.append, layer='model',
                                     check=contexts.check_size) for _each in range(2))
        box = Gtk.ListBox()
        for setting in (offered, other):
            box.append(setting.row)
            setting.refresh(None, None)
        window.set_content(box)
        window.present()
        pump_until(offered.row.get_mapped, timeout=WAIT)
        offered.offer(8192)
        self.assertEqual(offered.row.get_text(), '8192')
        self.focus(other.row)
        self.assertEqual(written, [])
        self.edit(offered, '4096')
        self.focus(other.row)
        self.assertEqual(written, [4096])
        self.edit(other, '2048')
        other.close()
        self.assertEqual(written, [4096, 2048])


if __name__ == '__main__':
    unittest.main()
