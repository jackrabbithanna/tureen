"""The choice of a speed (WP-347) in a chat's composer and in an agent's row: shown for a model that has Fast and hidden
for any other, sent, kept with the draft, the session and a saved agent, set back to Standard, and said, with a model
that has none; and a reply's figure. A real window over a real engine, the host's chat scripted. Needs a display."""
from gettext import gettext as _
import unittest
from unittest.mock import patch

from gi.repository import Adw, Gdk

import store_reads
import test_saved_agents_view
from src.bubbles import format_statistics
from src.engine import records as rec
from src.records import FAST
from src.widgets.agent_list import agent_rows
from src.widgets.chat_input import ChatInput
from provider_fixture import provider_patch
from test_agent_view import WAIT, AgentCase
from test_chat_view import ViewCase, answer, done, piece
from test_ui import pump_until

LOST = 'This model has no Fast speed. Speed is Standard again.'


class Speeds:
    """A host of two models, `test` with Fast and `zeta` without; and what the windows' toasts say."""

    def setUp(self):
        super().setUp()
        self.stack.enter_context(provider_patch('list_models', return_value=['test', 'zeta']))
        self.stack.enter_context(provider_patch('show_model', side_effect=self.details))
        self.said = []
        given = Adw.ToastOverlay.add_toast
        self.stack.enter_context(patch.object(
            Adw.ToastOverlay, 'add_toast',
            lambda overlay, toast: (self.said.append(toast.get_title()), given(overlay, toast))[1]))

    @staticmethod
    def details(provider=None, name=None, *args, host=None, **kwargs):
        details = {'capabilities': ['completion', 'thinking', 'tools', 'vision']}
        return dict(details, speeds=[FAST]) if name == 'test' else details

    def sent(self):
        """The speed the host was asked for last, or 'none'."""
        return self.chat.call_args.kwargs.get('speed', 'none')

    def take(self, composer, model):
        """Choose a model, its details then read."""
        listed = composer.model_dropdown.get_model()
        names = [listed.get_string(index) for index in range(listed.get_n_items())]
        composer.model_dropdown.set_selected(names.index(model))
        pump_until(lambda: composer.get_selected_model() == model and not composer.capabilities_loading
                   and composer.model_details is not None, timeout=WAIT)

    def pick(self, composer, speed):
        pump_until(lambda: composer.speed_dropdown.get_mapped() and composer.speed_dropdown.get_sensitive(), timeout=WAIT)
        composer.speed_dropdown.set_selected(1 if speed else 0)
        self.assertEqual(composer.speed, speed)

    def shows(self, composer, speed):
        pump_until(lambda: composer.speed_box.get_visible() and composer.speed == speed
                   and composer.speed_dropdown.get_selected_item().get_string() == (_('Fast') if speed else _('Standard')),
                   timeout=WAIT)


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class ChatSpeedTests(Speeds, ViewCase):
    def test_it_is_beside_thinking_for_a_model_with_fast_sent_and_standard_in_a_new_chat(self):
        window, tab = self.window()
        composer = tab.chat_input
        self.shows(composer, None)
        self.assertIs(composer.speed_box.get_prev_sibling(), composer.thinking_dropdown.get_parent())
        self.assertIs(composer.speed_box.get_parent(), tab.editor.row)  # which nothing folds away
        self.send(tab, 'One.')
        self.settled(tab)
        self.assertEqual(self.sent(), 'none')
        self.pick(composer, FAST)

        def fast(**kwargs):
            yield piece('Two.')
            yield done(speed='standard')
        self.chat.side_effect = fast
        self.send(tab, 'Two?')
        self.settled(tab)
        self.assertEqual(self.sent(), FAST)
        bubble = self.reply(tab, 'Two.')
        self.assertIn('Speed: Standard (Fast was asked for and not given)', bubble._stats_label.get_text())
        # Reopened, the chat has the speed it was last sent with; a new one is at Standard.
        session = tab.session_id
        self.close_tab(tab)
        self.shows(self.reopen(window, session).chat_input, FAST)
        fresh = window.new_chat_tab()
        self.tabs.append(fresh)
        self.shows(fresh.chat_input, None)
        self.assertEqual(self.said, [])

    def test_a_model_without_fast_hides_it_and_sets_it_back_once_said(self):
        _window, tab = self.window()
        composer = tab.chat_input
        self.take(composer, 'zeta')
        self.assertFalse(composer.speed_box.get_visible())
        self.take(composer, 'test')
        self.assertEqual(self.said, [])  # Standard already: nothing to say.
        self.pick(composer, FAST)
        self.take(composer, 'zeta')
        self.assertEqual((composer.speed, composer.speed_box.get_visible(), self.said), (None, False, [LOST]))
        self.assertNotIn('speed', tab.editor.read_draft().get('settings') or {})
        self.send(tab, 'Hi.')
        self.settled(tab)
        self.assertEqual(self.sent(), 'none')
        self.take(composer, 'test')
        self.shows(composer, None)  # Fast does not come back with the first model.
        self.assertEqual(self.said, [LOST])

    def test_it_is_kept_with_the_draft(self):
        window, tab = self.window()
        self.send(tab, 'Seed')
        self.settled(tab)
        session = tab.session_id
        self.pick(tab.chat_input, FAST)
        self.type(tab, 'Unsent')
        self.close_tab(tab)
        pump_until(lambda: store_reads.settled(self.storage), timeout=WAIT)
        again = self.reopen(window, session)
        pump_until(lambda: again.chat_input.entry.read_draft() == 'Unsent', timeout=WAIT)
        self.shows(again.chat_input, FAST)
        self.assertEqual(self.said, [])

    def test_a_composer_that_does_not_offer_it_never_shows_it(self):
        composer = ChatInput()
        composer.set_model_details({'capabilities': ['completion'], 'speeds': [FAST]})
        self.assertFalse(composer.speed_cell.get_visible() or composer.speed_box.get_visible())

    def test_the_figure_s_words(self):
        for stats, words in (({'speed': 'fast'}, 'Speed: Fast'),
                             ({'speed': 'standard'}, 'Speed: Standard (Fast was asked for and not given)'),
                             ({'speed': 'slow'}, ''), ({}, '')):
            self.assertEqual(format_statistics(stats), words)


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class AgentSpeedTests(Speeds, AgentCase):
    def kept(self, tab):
        return ((self.runtime.engine.get_session({'contextId': tab.strategy.chat_id}).get('settings') or {})
                .get('request') or {}).get('speed')

    def go(self, tab, task):
        count = self.chat.call_count
        self.begin(tab, task, answer('Hello.'))
        pump_until(lambda: self.chat.call_count > count, timeout=WAIT)
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)

    def test_it_is_in_the_agent_s_row_sent_kept_with_the_session_and_taken_out_before_a_run(self):
        window, _first = self.window()
        tab = self.conductor(window)
        composer = tab.picker.input
        self.shows(composer, None)
        self.assertTrue(composer.speed_box.is_ancestor(tab.agent_row))
        self.assertIs(composer.speed_cell.get_parent(), tab.thinking_cell.get_parent())
        self.assertGreater(composer.speed_cell.get_index(), tab.thinking_cell.get_index())
        self.pick(composer, FAST)
        self.go(tab, 'One.')
        self.assertEqual((self.sent(), self.kept(tab)), (FAST, FAST))
        session = tab.strategy.chat_id
        self.close_agent(tab)
        tab = self.reopen(window, session)
        composer = tab.picker.input
        self.shows(composer, FAST)
        # Standard chosen and run at once: the run is never at the speed the session held.
        self.pick(composer, None)
        self.go(tab, 'Two.')
        self.assertEqual((self.sent(), self.kept(tab)), ('none', None))
        self.go(tab, 'Three.')
        self.assertEqual((self.sent(), self.said), ('none', []))

    def test_a_model_without_fast_hides_it_sets_it_back_and_says_so_once(self):
        window, _first = self.window()
        tab = self.conductor(window)
        composer = tab.picker.input
        self.pick(composer, FAST)
        self.go(tab, 'One.')
        self.take(composer, 'zeta')
        self.assertEqual((composer.speed, composer.speed_box.get_visible(), self.said), (None, False, [LOST]))
        pump_until(lambda: self.kept(tab) is None, timeout=WAIT)
        self.go(tab, 'Two.')
        self.assertEqual(self.sent(), 'none')
        self.take(composer, 'test')
        self.shows(composer, None)
        self.assertEqual(self.said, [LOST])


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class SavedSpeedTests(Speeds, AgentCase):
    ready = test_saved_agents_view.SavedAgentsTests.ready
    taken = test_saved_agents_view.SavedAgentsTests.taken
    chosen = staticmethod(test_saved_agents_view.SavedAgentsTests.chosen)

    def test_a_saved_agent_s_speed_is_laid_in_the_tab_compared_and_shown_in_its_rows(self):
        host = self.storage.get_all_hosts()[0]
        document = {'format': 1, 'name': 'Quick', 'speed': FAST, 'target': {'hostId': host['id'], 'model': 'test'}}
        self.runtime.engine.put_agent({'document': document})
        window, _first = self.window()
        tab = self.ready(self.opened(window.new_agent_tab()))
        names = tab.agent_choice.get_model()
        pump_until(lambda: names.get_n_items() == 3, timeout=WAIT)
        tab.agent_choice.set_selected(2)
        self.taken(tab, 'Quick')
        self.shows(tab.picker.input, FAST)
        self.assertEqual(tab.agent_fields()['speed'], FAST)
        self.assertFalse(tab.agent_mark.get_visible())
        self.pick(tab.picker.input, None)
        pump_until(lambda: tab.agent_mark.get_visible(), timeout=WAIT)
        self.assertNotIn('speed', tab.agent_fields())
        for each, words in ((document, _('Fast')), ({'format': 1, 'name': 'Plain'}, _('Standard'))):
            row = next(row for row in agent_rows(each, self.context.directory, []) if row.get_title() == _('Speed'))
            self.assertEqual(row.get_subtitle(), words)
        # Agent, at Standard, takes Fast away without a word.
        self.pick(tab.picker.input, FAST)
        tab.agent_choice.set_selected(0)
        pump_until(lambda: tab._agent is None and tab.picker.input.speed is None, timeout=WAIT)
        self.assertEqual(self.said, [])
