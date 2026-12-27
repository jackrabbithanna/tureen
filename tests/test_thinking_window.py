"""An agent's Thinking (WP-380): the list in its row, for a model that offers more than its default, Model default to
begin with; what is chosen sent in every request of a run, kept with the draft, the session and a saved agent, and set
back to Model default, and said, with a model that does not offer it. A real window over a real engine, the host's chat
scripted. Needs a display."""
from functools import partial
from gettext import gettext as _
import unittest
from unittest.mock import patch

from gi.repository import Gdk, GLib, Gtk

import store_reads
import test_saved_agents_view
import test_ui
from src.engine import records as rec
from src.providers import openai_platform
from src.records import FAST, MODEL_DEFAULT
from src.widgets.agent_list import agent_rows
from provider_fixture import provider_patch
from test_agent_view import WAIT, AgentCase, made, strings
from test_chat_view import answer, calls
from test_speed_window import Speeds
from test_ui import pump_until

SOL = 'gpt-6.2-sol'  # it always thinks, and takes Low to Max
PLAIN = {'capabilities': ['completion', 'tools']}
LOST = 'This model does not offer High for Thinking. Thinking is Model default again.'


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class AgentThinkingTests(Speeds, AgentCase):
    """A host whose first model, `alpha`, does not think; `gpt-6.2-sol` as OpenAI's is described, with Fast; `test`,
    which offers every setting; and `zeta`, whose details cannot be read."""
    ready = test_saved_agents_view.SavedAgentsTests.ready
    taken = test_saved_agents_view.SavedAgentsTests.taken
    chosen = staticmethod(test_saved_agents_view.SavedAgentsTests.chosen)

    def setUp(self):
        super().setUp()
        self.stack.enter_context(provider_patch('list_models', return_value=['alpha', SOL, 'test', 'zeta']))

    @staticmethod
    def details(provider=None, name=None, *args, host=None, **kwargs):
        if name == 'zeta':
            raise ValueError('no details')
        if name == SOL:
            return dict(openai_platform.describe({'id': SOL}), speeds=[FAST])
        return PLAIN if name == 'alpha' else {'capabilities': ['completion', 'thinking', 'tools']}

    def window(self):
        with patch.object(test_ui, 'wait_for_model', partial(test_ui.wait_for_model, model='alpha')):
            return super().window()

    def opened(self, tab):
        """As every agent's test waits, whatever model the tab starts on."""
        self.agents.append(tab)
        pump_until(lambda: tab.picker.input.get_selected_model() and not tab.picker.input._models_loading
                   and not tab.picker.input.capabilities_loading and not tab.picker.input.pending_model_selection
                   and not tab.loading and not tab._role_reading and not tab.tools_unread()
                   and self.context.services.idle, timeout=WAIT)
        return tab

    def on_model(self, window, model=SOL):
        tab = self.conductor(window)
        self.take(tab.picker.input, model)
        return tab

    def choose(self, tab, words):
        self.unfold(tab)  # Run folded it
        dropdown = tab.picker.input.thinking_dropdown
        pump_until(lambda: dropdown.get_mapped() and dropdown.get_sensitive(), timeout=WAIT)
        dropdown.set_selected(strings(dropdown).index(words))

    def shows(self, tab, words):
        dropdown = tab.picker.input.thinking_dropdown
        pump_until(lambda: tab.thinking_row.get_visible() and tab.thinking_cell.get_visible()
                   and dropdown.get_selected_item().get_string() == words, timeout=WAIT)

    def go(self, tab, task, *replies):
        self.begin(tab, task, *(replies or [answer('Hello.')]))
        pump_until(lambda: tab.sending is None and tab._newest() is not None
                   and tab.chat_input.entry.read_draft() == '', timeout=WAIT)
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)

    def record(self, tab):
        return self.storage.db.runs.get_run(self.newest(tab))['request']

    def kept(self, tab):
        """What the session's settings hold of thinking, or 'none'."""
        settings = self.runtime.engine.get_session({'contextId': tab.strategy.chat_id})['settings'] or {}
        return (settings.get('request') or {}).get('thinking', 'none')

    def thought(self):
        return [asked.kwargs['thinking'] for asked in self.chat.call_args_list]

    def test_a_model_that_always_thinks_offers_its_levels_and_high_is_in_every_request_of_a_run(self):
        window, _first = self.window()
        tab = self.on_model(window)
        self.shows(tab, _('Model default'))
        dropdown = tab.picker.input.thinking_dropdown
        self.assertEqual(strings(dropdown), [_('Model default'), _('Low'), _('Medium'), _('High'), _('Max')])
        self.assertTrue(dropdown.is_ancestor(tab.agent_row))
        self.assertTrue(Gtk.test_accessible_has_property(dropdown, Gtk.AccessibleProperty.LABEL))
        self.choose(tab, _('High'))
        self.use(tab, 'kit_read')
        self.go(tab, 'Read it.', calls(made('kit_read', key='a')), answer('Read.'))
        self.assertEqual((self.thought(), self.record(tab)['thinking']), (['high', 'high'], 'high'))

    def test_a_new_tab_sends_no_level_and_off_is_sent_once_chosen(self):
        window, _first = self.window()
        tab = self.on_model(window, 'test')
        self.shows(tab, _('Model default'))
        self.assertEqual(strings(tab.picker.input.thinking_dropdown),
                         [_('Model default'), _('Off'), _('On'), _('Low'), _('Medium'), _('High'), _('Max')])
        self.assertNotIn('thinking', tab.read_draft()['settings'])
        self.go(tab, 'One.')
        self.assertEqual((self.thought(), self.record(tab)['thinking'], self.kept(tab)),
                         ([None], MODEL_DEFAULT, 'none'))
        self.choose(tab, _('Off'))
        self.go(tab, 'Two.')
        self.assertEqual(self.thought(), [None, False])
        pump_until(lambda: self.kept(tab) is False, timeout=WAIT)

    def test_the_list_is_hidden_for_a_model_with_its_default_alone_and_one_whose_details_are_not_known(self):
        window, _first = self.window()
        tab = self.conductor(window)
        composer = tab.picker.input
        self.assertEqual(composer.get_selected_model(), 'alpha')
        self.assertFalse(tab.thinking_row.get_visible() or tab.thinking_cell.get_visible())
        self.go(tab, 'One.')
        self.assertEqual(self.thought(), [None])
        self.take(composer, 'test')
        self.shows(tab, _('Model default'))
        composer.model_dropdown.set_selected(strings(composer.model_dropdown).index('zeta'))
        pump_until(lambda: composer.get_selected_model() == 'zeta' and not composer.capabilities_loading, timeout=WAIT)
        self.assertIsNone(composer.model_details)
        self.assertFalse(tab.thinking_row.get_visible() or tab.thinking_cell.get_visible())
        self.assertEqual(self.said, [])

    def test_a_level_is_kept_with_the_draft_and_model_default_takes_it_out(self):
        window, _first = self.window()
        tab = self.on_model(window)
        self.choose(tab, _('High'))
        tab.chat_input.entry.restore_draft('Not sent yet.')
        tab.draft.changed()
        self.assertEqual(tab.read_draft()['settings']['thinking'], 'high')
        draft_id = tab.draft.id
        tab.draft.flush()
        pump_until(lambda: store_reads.settled(self.storage) and tab.draft.idle, timeout=WAIT)
        self.close_agent(tab)
        pump_until(lambda: draft_id in window.sections['agents'].history.draft_rows, timeout=WAIT)
        window.activate_action('win.draft_open', GLib.Variant('s', draft_id))
        pump_until(lambda: any(each.draft.id == draft_id for each in window.tabs()), timeout=WAIT)
        again = self.opened(next(each for each in window.tabs() if each.draft.id == draft_id))
        self.shows(again, _('High'))
        self.choose(again, _('Model default'))
        self.assertNotIn('thinking', again.read_draft()['settings'])
        self.assertEqual(self.said, [])

    def test_a_level_is_kept_with_the_session_and_model_default_is_sent_before_it_is_out_of_it(self):
        window, _first = self.window()
        tab = self.on_model(window)
        self.choose(tab, _('Max'))
        self.go(tab, 'One.')
        self.assertEqual((self.thought(), self.kept(tab)), (['max'], 'max'))
        session = tab.strategy.chat_id
        self.close_agent(tab)
        # Opened again it starts on the host's first model, which has no Max, until the session's runs are read.
        tab = self.reopen(window, session)
        self.shows(tab, _('Max'))
        self.assertEqual((tab.picker.input.get_selected_model(), self.said), (SOL, []))
        self.choose(tab, _('Model default'))
        self.go(tab, 'Two.')
        self.assertEqual((self.thought(), self.record(tab)['thinking']), (['max', None], MODEL_DEFAULT))
        pump_until(lambda: self.kept(tab) == 'none', timeout=WAIT)

    def test_a_model_that_lacks_the_level_sets_it_back_and_says_so_once(self):
        window, _first = self.window()
        tab = self.on_model(window)
        composer = tab.picker.input
        self.choose(tab, _('High'))
        self.go(tab, 'One.')
        self.assertEqual(self.kept(tab), 'high')
        # A model that only stands in the place of the one still being read takes nothing away.
        composer.await_model(True)
        self.take(composer, 'alpha')
        self.assertEqual((composer.thinking, self.said), ('high', []))
        composer.await_model(False)
        self.assertEqual((composer.thinking, self.said), (None, [LOST]))
        pump_until(lambda: self.kept(tab) == 'none', timeout=WAIT)
        self.go(tab, 'Two.')
        self.assertEqual(self.thought(), ['high', None])
        self.take(composer, SOL)
        self.shows(tab, _('Model default'))
        # With Fast, in one telling.
        self.choose(tab, _('High'))
        self.pick(composer, FAST)
        self.take(composer, 'alpha')
        self.assertEqual(self.said, [LOST, f'This model has no Fast speed. Speed is Standard again. {LOST}'])

    def test_a_level_is_in_an_agent_saved_from_the_tab_which_a_new_tab_shows_and_is_compared_with(self):
        window, _first = self.window()
        tab = self.on_model(window)
        self.choose(tab, _('High'))
        self.click(tab.save_agent_button)
        dialog = tab.save_dialog
        dialog.name_row.set_text('Thorough')
        self.click(dialog.save_button)
        pump_until(lambda: tab._agent is not None and tab.save_dialog is None, timeout=WAIT)
        stored = self.runtime.engine.get_agent({'name': 'Thorough'})
        self.assertEqual(stored['document']['thinking'], 'high')
        again = self.ready(self.opened(window.new_agent_tab()))
        pump_until(lambda: 'Thorough' in strings(again.agent_choice), timeout=WAIT)
        again.agent_choice.set_selected(strings(again.agent_choice).index('Thorough'))
        self.taken(again, 'Thorough')
        self.shows(again, _('High'))
        self.assertFalse(again.agent_mark.get_visible())
        self.go(again, 'One.')
        self.assertEqual(self.thought(), ['high'])
        self.choose(again, _('Model default'))
        pump_until(lambda: again.agent_mark.get_visible(), timeout=WAIT)
        self.assertNotIn('thinking', again.agent_fields())
        self.assertEqual(self.said, [_('Agent saved')])

    def test_a_saved_agent_s_thinking_is_the_run_s_and_nothing_and_default_are_alike_and_not_off(self):
        host = self.storage.get_all_hosts()[0]['id']
        window, _first = self.window()
        tab = self.ready(self.conductor(window))
        for name, fields, words, sent in (('On', {'thinking': True}, _('On'), True),
                                          ('Off', {'thinking': False}, _('Off'), False),
                                          ('Nothing', {}, _('Model default'), None),
                                          ('Default', {'thinking': MODEL_DEFAULT}, _('Model default'), None)):
            with self.subTest(name):
                self.runtime.engine.put_agent({'document': {
                    'format': 1, 'name': name, 'target': {'hostId': host, 'model': 'test'}, 'tools': [], **fields}})
                pump_until(lambda: name in strings(tab.agent_choice), timeout=WAIT)
                tab.agent_choice.set_selected(strings(tab.agent_choice).index(name))
                self.taken(tab, name)
                self.shows(tab, words)
                self.assertFalse(tab.agent_mark.get_visible())
                self.go(tab, f'As {name}.')
                self.assertIs(self.thought()[-1], sent)
        self.choose(tab, _('Off'))
        pump_until(lambda: tab.agent_mark.get_visible(), timeout=WAIT)

    def test_the_rows_of_an_agent_say_each_value_s_word(self):
        for fields, words in (({}, _('Model default')), ({'thinking': MODEL_DEFAULT}, _('Model default')),
                              ({'thinking': False}, _('Off')), ({'thinking': True}, _('On')),
                              ({'thinking': 'low'}, _('Low')), ({'thinking': 'medium'}, _('Medium')),
                              ({'thinking': 'high'}, _('High')), ({'thinking': 'max'}, _('Max'))):
            with self.subTest(fields):
                rows = agent_rows({'format': 1, 'name': 'One', **fields}, self.context.directory, [])
                row = next(row for row in rows if row.get_title() == _('Thinking'))
                self.assertEqual(row.get_subtitle(), words)


if __name__ == '__main__':
    unittest.main()
