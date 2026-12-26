"""Reply Detail (WP-348) in a chat's composer and in an agent's row: shown beside the speed for a model that takes it and
hidden for any other, sent, kept with the draft, the session and a saved agent, and set back to Automatic, and said, with
a model that takes none, in one telling with the speed where both go back. A real window over a real engine, the host's
chat scripted. Needs a display."""
from gettext import gettext as _
import unittest

from gi.repository import Gdk, Gtk

import store_reads
import test_saved_agents_view
from src.engine import records as rec
from src.records import FAST, VERBOSITIES
from src.widgets.agent_list import agent_rows
from src.widgets.chat_input import ChatInput
from provider_fixture import provider_patch
from test_agent_view import WAIT, AgentCase
from test_chat_view import ViewCase, answer
from test_speed_window import Speeds
from test_ui import pump_until

LOST = 'This model takes no Reply Detail. It is Automatic again.'
BOTH = ('This model has no Fast speed and takes no Reply Detail. Speed is Standard and Reply Detail is Automatic again.')
ALL = list(VERBOSITIES)


class Details(Speeds):
    """A host of three models: `test` with Fast and Reply Detail, `turbo` with Fast alone, `zeta` with neither."""

    def setUp(self):
        super().setUp()
        self.stack.enter_context(provider_patch('list_models', return_value=['test', 'turbo', 'zeta']))

    @staticmethod
    def details(provider=None, name=None, *args, host=None, **kwargs):
        found = {'capabilities': ['completion', 'thinking', 'tools', 'vision']}
        return dict(found, **({} if name == 'zeta' else {'speeds': [FAST]}), **({'verbosities': ALL} if name == 'test' else {}))

    def sent_detail(self):
        """The Reply Detail the host was asked for last, or 'none'."""
        return self.chat.call_args.kwargs.get('verbosity', 'none')

    def choose(self, composer, value):
        pump_until(lambda: composer.verbosity_dropdown.get_mapped() and composer.verbosity_dropdown.get_sensitive(),
                   timeout=WAIT)
        composer.verbosity_dropdown.set_selected([None, *ALL].index(value))
        self.assertEqual(composer.verbosity, value)

    def says(self, composer, value):
        words = {None: _('Automatic'), 'low': _('Low'), 'medium': _('Medium'), 'high': _('High')}[value]
        pump_until(lambda: composer.verbosity_box.get_visible() and composer.verbosity == value
                   and composer.verbosity_dropdown.get_selected_item().get_string() == words, timeout=WAIT)


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class ChatDetailTests(Details, ViewCase):
    def test_it_is_beside_the_speed_sent_and_automatic_in_a_new_chat(self):
        window, tab = self.window()
        composer = tab.chat_input
        self.says(composer, None)
        self.assertIs(composer.verbosity_box.get_prev_sibling(), composer.speed_box)
        # The three choices fit the narrowest window.
        row = composer.speed_box.get_parent()
        self.assertLessEqual(row.measure(Gtk.Orientation.HORIZONTAL, -1).minimum + 24, 360)
        self.send(tab, 'One.')
        self.settled(tab)
        self.assertEqual(self.sent_detail(), 'none')
        for value in ALL:
            self.choose(composer, value)
            self.send(tab, f'As {value}.')
            self.settled(tab)
            self.assertEqual((self.sent_detail(), self.sent()), (value, 'none'))
        # Reopened, the chat has what it was last sent with; a new one is at Automatic.
        session = tab.session_id
        self.close_tab(tab)
        self.says(self.reopen(window, session).chat_input, 'high')
        fresh = window.new_chat_tab()
        self.tabs.append(fresh)
        self.says(fresh.chat_input, None)
        self.assertEqual(self.said, [])

    def test_a_model_without_it_hides_it_and_sets_it_back_once_said(self):
        _window, tab = self.window()
        composer = tab.chat_input
        self.take(composer, 'zeta')
        self.assertFalse(composer.verbosity_box.get_visible())
        self.take(composer, 'test')
        self.assertEqual(self.said, [])  # Automatic already: nothing to say.
        self.pick(composer, FAST)
        self.choose(composer, 'low')
        self.take(composer, 'turbo')  # It keeps Fast.
        self.assertEqual((composer.verbosity, composer.verbosity_box.get_visible(), composer.speed, self.said),
                         (None, False, FAST, [LOST]))
        self.assertNotIn('verbosity', tab.editor.read_draft().get('settings') or {})
        self.send(tab, 'Hi.')
        self.settled(tab)
        self.assertEqual((self.sent_detail(), self.sent()), ('none', FAST))
        self.take(composer, 'test')
        self.says(composer, None)  # It does not come back with the first model.
        self.assertEqual(self.said, [LOST])

    def test_both_going_back_at_one_change_are_said_in_one_telling(self):
        _window, tab = self.window()
        composer = tab.chat_input
        self.pick(composer, FAST)
        self.choose(composer, 'high')
        self.take(composer, 'zeta')
        self.assertEqual((composer.speed, composer.verbosity, self.said), (None, None, [BOTH]))

    def test_it_is_kept_with_the_draft(self):
        window, tab = self.window()
        self.send(tab, 'Seed')
        self.settled(tab)
        session = tab.session_id
        self.choose(tab.chat_input, 'medium')
        self.type(tab, 'Unsent')
        self.close_tab(tab)
        pump_until(lambda: store_reads.settled(self.storage), timeout=WAIT)
        again = self.reopen(window, session)
        pump_until(lambda: again.chat_input.entry.read_draft() == 'Unsent', timeout=WAIT)
        self.says(again.chat_input, 'medium')
        self.assertEqual(self.said, [])

    def test_a_composer_that_does_not_offer_it_never_shows_it(self):
        composer = ChatInput()
        composer.set_model_details({'capabilities': ['completion'], 'verbosities': ALL})
        self.assertFalse(composer.verbosity_cell.get_visible() or composer.verbosity_box.get_visible())


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class AgentDetailTests(Details, AgentCase):
    def kept(self, tab):
        return ((self.runtime.engine.get_session({'contextId': tab.strategy.chat_id}).get('settings') or {})
                .get('request') or {}).get('verbosity')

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
        self.says(composer, None)
        self.assertTrue(composer.verbosity_box.is_ancestor(tab.agent_row))
        self.assertEqual(composer.verbosity_cell.get_index(), composer.speed_cell.get_index() + 1)
        self.choose(composer, 'low')
        self.go(tab, 'One.')
        self.assertEqual((self.sent_detail(), self.kept(tab)), ('low', 'low'))
        session = tab.strategy.chat_id
        self.close_agent(tab)
        tab = self.reopen(window, session)
        composer = tab.picker.input
        self.says(composer, 'low')
        # Automatic chosen and run at once: the run never takes what the session held.
        self.choose(composer, None)
        self.go(tab, 'Two.')
        self.assertEqual((self.sent_detail(), self.kept(tab)), ('none', None))
        self.assertEqual(self.said, [])

    def test_a_model_without_it_hides_it_sets_it_back_and_says_so_once(self):
        window, _first = self.window()
        tab = self.conductor(window)
        composer = tab.picker.input
        self.choose(composer, 'high')
        self.go(tab, 'One.')
        self.take(composer, 'zeta')
        self.assertEqual((composer.verbosity, composer.verbosity_box.get_visible(), self.said), (None, False, [LOST]))
        pump_until(lambda: self.kept(tab) is None, timeout=WAIT)
        self.go(tab, 'Two.')
        self.assertEqual(self.sent_detail(), 'none')
        self.assertEqual(self.said, [LOST])


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class SavedDetailTests(Details, AgentCase):
    ready = test_saved_agents_view.SavedAgentsTests.ready
    taken = test_saved_agents_view.SavedAgentsTests.taken
    chosen = staticmethod(test_saved_agents_view.SavedAgentsTests.chosen)

    def test_a_saved_agent_s_is_laid_in_the_tab_compared_and_shown_in_its_rows(self):
        host = self.storage.get_all_hosts()[0]
        document = {'format': 1, 'name': 'Brief', 'verbosity': 'low', 'target': {'hostId': host['id'], 'model': 'test'}}
        self.runtime.engine.put_agent({'document': document})
        window, _first = self.window()
        tab = self.ready(self.opened(window.new_agent_tab()))
        names = tab.agent_choice.get_model()
        pump_until(lambda: names.get_n_items() == 3, timeout=WAIT)
        tab.agent_choice.set_selected(2)
        self.taken(tab, 'Brief')
        self.says(tab.picker.input, 'low')
        self.assertEqual(tab.agent_fields()['verbosity'], 'low')
        self.assertFalse(tab.agent_mark.get_visible())
        self.choose(tab.picker.input, 'high')
        pump_until(lambda: tab.agent_mark.get_visible(), timeout=WAIT)
        self.assertEqual(tab.agent_fields()['verbosity'], 'high')
        self.choose(tab.picker.input, None)
        self.assertNotIn('verbosity', tab.agent_fields())
        for each, words in ((document, _('Low')), ({'format': 1, 'name': 'Plain'}, _('Automatic'))):
            row = next(row for row in agent_rows(each, self.context.directory, []) if row.get_title() == _('Reply Detail'))
            self.assertEqual(row.get_subtitle(), words)
        # Agent, at Automatic, takes it away without a word.
        self.choose(tab.picker.input, 'low')
        tab.agent_choice.set_selected(0)
        pump_until(lambda: tab._agent is None and tab.picker.input.verbosity is None, timeout=WAIT)
        self.assertEqual(self.said, [])
