"""The model that writes a summary (step 15, WP-340), as a person sets and sees it, in a real window over a real engine:
the row of **Model for Compact** in Preferences and in the agent tab's Limits panel, a draft's and a session's, and the
line of the compact's dialog that names another model than the session's own. Needs a display."""
from gettext import gettext as _
import unittest

from gi.repository import Adw, Gdk, Gtk

from src.engine import records as rec
from src.preferences import PreferencesDialog
from src.run_words import model_words
from src.settings_registry import SUMMARY_MODEL, default_registry
from src.widgets import timeline as tl
from src.widgets.compact_dialog import ACTION, CompactDialog
from src.widgets.setting_rows import ModelSettingRow
from provider_fixture import provider_patch
from test_agent_view import WAIT, AgentCase, pick, strings
from test_chat_view import answer
from test_compact_dialog import SAID, reading
from test_ui import pump_until

OWN = _('The session’s own')


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class DialogTests(unittest.TestCase):
    FIGURES = {'tokens': 12345, 'older': 9000, 'least': 200}
    WRITER = {'hostId': 'h', 'model': '<b>tiny</b>', 'hostName': 'Cheap'}

    def test_it_names_the_other_model_and_that_the_conversation_is_sent_to_its_host(self):
        for chat in (False, True):
            with self.subTest(chat=chat):
                dialog = CompactDialog('ready', self.FIGURES, lambda words: None, chat=chat, writer=self.WRITER)
                self.assertTrue(dialog.writer.get_visible())
                self.assertEqual(dialog.writer.get_text(), _('{0} writes the summary: the conversation is sent to that '
                                                             'model’s host.').format(_('{0} on {1}').format(
                                                                 '<b>tiny</b>', 'Cheap')))
                self.assertFalse(CompactDialog('ready', self.FIGURES, lambda words: None, chat=chat).writer.get_visible())
        # Nothing to win: nothing is sent.
        self.assertFalse(CompactDialog('nothing', self.FIGURES, lambda words: None, writer=self.WRITER)
                         .writer.get_visible())


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class RowTests(AgentCase):
    def setUp(self):
        super().setUp()
        self.engine = self.runtime.engine
        self.enterContext(provider_patch('list_models', return_value=['test', 'tiny']))
        self.other = self.storage.add_host('Cheap', 'http://cheap:11434', False)
        self.named = {'hostId': self.other['id'], 'model': 'tiny'}

    def test_in_preferences(self):
        window = Adw.Window(content=Gtk.Box())
        self.addCleanup(window.destroy)
        window.present()
        dialog = PreferencesDialog(self.runtime.window_context())
        self.addCleanup(dialog.force_close)
        dialog.present(window)
        pump_until(lambda: dialog.get_mapped() and dialog.loaded, timeout=WAIT)
        row = dialog.setting_rows[SUMMARY_MODEL]
        self.assertIsInstance(row, ModelSettingRow)
        self.assertEqual(row.row.get_title(), default_registry().get(SUMMARY_MODEL).label())
        self.assertEqual((strings(row.picker.hosts)[0], row.picker.selection(), row.reset.get_visible()), (OWN, None, False))

        def stored():
            return [one['value'] for one in self.storage.db.settings.rows(SUMMARY_MODEL)]
        pick(row.picker, 'Cheap', 'tiny')
        pump_until(lambda: stored() == [self.named] and row.reset.get_visible(), timeout=WAIT)
        row.picker.hosts.set_selected(0)
        pump_until(lambda: stored() == [] and not row.reset.get_visible(), timeout=WAIT)
        # Written elsewhere, it is shown here; Reset to Default takes it away.
        self.engine.set_setting({'key': SUMMARY_MODEL, 'value': self.named})
        pump_until(lambda: row.picker.selection() == (self.other['id'], 'tiny') and row.reset.get_visible(), timeout=WAIT)
        row.reset.emit('clicked')
        pump_until(lambda: stored() == [] and row.picker.selection() is None, timeout=WAIT)

    def held(self, tab):
        return (self.engine.get_session({'contextId': tab.strategy.chat_id})['settings'] or {}).get('overrides')

    def test_on_the_limits_page_a_draft_s_a_session_s_and_the_session_s_own_over_preferences(self):
        self.storage.db.settings.set('agent.max_output_tokens', 100)
        details = {'capabilities': ['completion', 'thinking', 'tools'], 'context_length': 131072,
                   'parameters': 'num_ctx                        65536'}
        self.enterContext(provider_patch('show_model', return_value=details))
        self.engine.set_setting({'key': SUMMARY_MODEL, 'value': self.named})
        window, _first = self.window()
        tab = self.conductor(window)
        row = tab.guards.limits[SUMMARY_MODEL]
        # What Preferences says, not the session's own.
        pump_until(lambda: row.loaded and row.picker.selection() == (self.other['id'], 'tiny'), timeout=WAIT)
        self.assertFalse(row.reset.get_visible())
        # The empty word is a choice here: it holds over Preferences.
        row.picker.hosts.set_selected(strings(row.picker.hosts).index(OWN))
        pump_until(lambda: tab.read_draft()['settings']['guards'].get('overrides') == {SUMMARY_MODEL: None}
                   and row.reset.get_visible(), timeout=WAIT)
        self.begin(tab, 'Read them.', reading('a'), reading('b'), reading('c'), answer('All read.'), tools=('kit_read',))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.assertEqual(self.held(tab), {SUMMARY_MODEL: None})
        self.assertFalse(self.dialog(tab).writer.get_visible())
        # Taken back: Preferences' again, and the dialog names it.
        pump_until(lambda: row.reset.get_visible() and not tab.guards._reading, timeout=WAIT)
        row.reset.emit('clicked')
        pump_until(lambda: not self.held(tab) and row.picker.selection() == (self.other['id'], 'tiny'), timeout=WAIT)
        dialog = self.dialog(tab, close=False)
        self.assertIn(model_words({'model': 'tiny', 'hostName': 'Cheap'}), dialog.writer.get_text())
        self.chat.side_effect = answer(SAID)
        dialog.emit('response', ACTION)
        dialog.force_close()
        words = _('The summary was written by {0}.').format(_('{0} on {1}').format('tiny', 'Cheap'))
        pump_until(lambda: any(words in self.widget(tab, note).content.get_text() for note in self.rows(tab, tl.NOTE)
                               if self.widget(tab, note) is not None), timeout=WAIT)
        self.assertEqual(self.chat.call_args.kwargs['model'], 'tiny')
        self.settled(tab)

    def dialog(self, tab, close=True):
        pump_until(lambda: tab.compact_button.get_sensitive() and tab.save_dialog is None, timeout=WAIT)
        self.click(tab.compact_button)
        pump_until(lambda: isinstance(tab.save_dialog, CompactDialog), timeout=WAIT)
        dialog = tab.save_dialog
        if close:
            dialog.force_close()
        return dialog


if __name__ == '__main__':
    unittest.main()
