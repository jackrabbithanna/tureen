"""What the window shows of the notes an agent keeps between sessions (step 17, WP-374): the card of the question, the note's
words whole; and the switch Memory of an agent's tab, kept with its other choices. The notes themselves are `test_memory`'s.
Needs a display."""
import unittest

from gi.repository import Gdk

from src.agent import saved
from src.engine import events as ev
from src.notes_store import EVERYWHERE
from src.tools import policy
from src.tools.types import REMEMBER, WRITE, Keeps, Risk
from src.widgets.approval_card import ApprovalCard
from test_approval_card import approval
from test_chat_view import WAIT
from test_skills_page import SkillsCase
from test_timeline import shown
from test_tool_policy import call as policy_call
from test_ui import pump_until
from tool_kit import KitTool


class Keeper(KitTool):
    name = REMEMBER
    title = 'Save Note'


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class CardTests(unittest.TestCase):
    def test_the_card_shows_the_words_whole_and_offers_no_always(self):
        old, new = 'Old ' + 'words ' * 80 + '<b>end', 'New ' + 'words ' * 80 + 'a\u202eb'
        changed = policy.check(policy_call(Risk(WRITE, always_ask=True, keeps=Keeps('/work', '/work')), tool=Keeper(), kind='agent'))
        self.assertEqual(changed.options, (policy.ALLOW_ONCE, policy.REJECT_ONCE))
        verdict = policy.check(policy_call(Risk(WRITE, keeps=Keeps('/work', '/work')), tool=Keeper(), kind='agent'))
        self.assertEqual(verdict.options, (policy.ALLOW_ONCE, policy.ALLOW_RUN, policy.REJECT_ONCE))
        options = [ev.permission_option('allow_once', 'Allow Once', ev.ALLOW_ONCE),
                   ev.permission_option('allow_run', 'Allow for This Run', ev.ALLOW_ALWAYS),
                   ev.permission_option('reject_once', "Don't Allow", ev.REJECT_ONCE)]
        card = ApprovalCard(lambda *_given: None, lambda: None)
        shown(self, card, width=700, height=700)
        both = [options[0], options[2]]
        for note, lines in (({'folder': '/work', 'words': new}, ['For this folder: /work', f'Note: {new}']),
                            ({'folder': None, 'id': 7, 'was': old, 'words': new},
                             ['For every folder', f'Note #7 now: {old}', f'Its new words: {new}']),
                            ({'folder': '/work', 'id': 7, 'was': old}, ['For this folder: /work', f'Note #7: {old}'])):
            with self.subTest(note=sorted(note)):
                every = 'was' in note  # a change and a forgetting: once or no
                card.draw(approval(message='Allow the agent to save this note for later sessions?', risk=WRITE,
                                   options=both if every else options,
                                   metadata={'asker': 'executor', 'tool': REMEMBER, 'alwaysAsk': every, 'site': None,
                                             'hostId': None, 'model': None, 'note': note}),
                          {'name': REMEMBER, 'arguments': '{}'}, {'title': 'Save Note', 'ready': True})
                wanted = [line.replace('\u202e', '⟨U+202E⟩') for line in lines]
                pump_until(lambda: set(wanted) <= set(card.facts.get_text().split('\n')), timeout=WAIT)
                self.assertEqual([button.get_label() for button in card.buttons],
                                 ['Allow Once', *([] if every else ['Allow for This Run']), "Don't Allow", 'Stop Run'])



class TabTests(SkillsCase):
    def test_the_switch_is_kept_with_the_tab_s_choices_and_its_runs_go_by_it(self):
        engine = self.runtime.engine
        self.storage.db.notes.add('Sizes in cm.', EVERYWHERE, 'person')
        engine.set_role({'name': 'orchestrator', 'hostId': self.storage.get_all_hosts()[0]['id'], 'model': 'test'})
        stored = engine.put_agent({'document': {'format': 1, 'name': 'Forgetful', 'memory': {'on': False}}})['agent']
        tab = self.tab()
        self.no_files(tab)
        self.assertTrue(tab.memory_switch.get_active())
        self.assertNotIn('memory', tab.read_draft()['settings'])
        self.assertIn('Sizes in cm.', self.ran(tab, 'Begin.'))
        self.show_panel(tab, 'memory')
        tab.memory_switch.set_active(False)
        self.assertEqual(tab.agent_fields()['memory'], {'on': False})
        pump_until(lambda: self.request(tab).get('memory') == {'on': False}, timeout=WAIT)
        self.assertNotIn('Sizes in cm.', self.ran(tab, 'Go on.'))
        self.assertEqual(self.record(tab)['memory'], {'on': False})
        self.show_panel(tab, 'memory')
        tab.memory_switch.set_active(True)
        pump_until(lambda: 'memory' not in self.request(tab), timeout=WAIT)
        self.assertIn('Sizes in cm.', self.ran(tab, 'And on.'))
        # A saved agent's comes with it, and the tab is marked as another once it is switched.
        again = self.opened(tab.get_root().new_agent_tab(stored['id']))
        pump_until(lambda: again._agent is not None and again._agent_now is not None and not again._agents_reading
                   and not again.picker.input.pending_model_selection and not again.tools_unread()
                   and not again.memory_switch.get_active() and not again.agent_mark.get_visible(), timeout=WAIT)
        self.assertEqual(again.read_draft()['settings']['memory'], {'on': False})
        again.memory_switch.set_active(True)
        pump_until(lambda: again.agent_mark.get_visible(), timeout=WAIT)

    def test_a_session_made_from_small_model_before_there_were_notes_shows_memory_off_until_switched_on(self):
        engine, small = self.runtime.engine, saved.small_model()
        window, _first = self.window()
        tab = self.tab(window)
        self.no_files(tab)
        self.ran(tab, 'Begin.')
        session = tab.strategy.chat_id
        self.close_agent(tab)
        engine.update_session({'contextId': session, 'settings': {  # as it was kept: no member `memory`
            'agent': {name: small[name] for name in ('id', 'name', 'updatedAt')},
            'request': {'kind': 'agent', 'tools': ['kit_read'], 'skills': {'on': False}}}})
        old = self.reopen(window, session)
        pump_until(lambda: not old.tools_unread() and not old.memory_switch.get_active(), timeout=WAIT)
        self.storage.db.notes.add('Sizes in cm.', EVERYWHERE, 'person')
        self.assertNotIn('Sizes in cm.', self.ran(old, 'Go on.'))
        self.show_panel(old, 'memory')
        old.memory_switch.set_active(True)
        pump_until(lambda: self.request(old).get('memory') == {'on': True}, timeout=WAIT)
        self.assertIn('Sizes in cm.', self.ran(old, 'And on.'))


if __name__ == '__main__':
    unittest.main()
