"""The card for a skill the agent wrote (`widgets.create_skill_card`, step 13, WP-312), and the boxes of any other approval on
the large card: what each shows of a question's fields and its call's arguments, in which order, and what its buttons answer
with; no engine. All of what is shown is a model's: a test feeds markup, an address, an escape sequence and hidden characters
through it. Needs a display."""
from gettext import gettext as _
import json
import os
import unittest

from gi.repository import Adw, Gdk, Gtk

from src import run_words
from src.agent import presets
from src.agent.presets import CREATE_SKILL as NAME
from src.engine import events as ev
from src.engine import reader as rd
from src.engine import records as rec
from src.skills.making import skill_text
from src.skills.words import check_words
from src.widgets import timeline as tl
from src.widgets.approval_card import ApprovalCard
from src.widgets.create_skill_card import CreateSkillCard, written_question
from src.widgets.json_view import buffer_text
from test_agent_view import AgentCase
from test_chat_view import answer, calls
from test_timeline import all_widgets, shown
from test_ui import pump_until

DISPLAY = Gdk.Display.get_default()
WAIT = 30
HOSTILE = '<b>bold</b> <a href="https://evil.example/">x</a>\u202e\x1b[2J'
SEEN = '<b>bold</b> <a href="https://evil.example/">x</a>⟨U+202E⟩⟨U+001B⟩[2J'
OPTIONS = [ev.permission_option('allow_once', 'Allow Once', ev.ALLOW_ONCE),
           ev.permission_option('reject_once', 'No', ev.REJECT_ONCE)]
BOX = {'id': 'scripts', 'label': 'Its scripts may run', 'detail': 'A run may then run them.'}
WARNING = {'code': 'name_alike', 'level': 'warning', 'file': HOSTILE, 'line': 7, 'facts': {'names': [HOSTILE]}}
ARGUMENTS = {'name': 'tidy-notes', 'description': f'Tidies {HOSTILE}', 'body': f'# Tidy\n\n{HOSTILE}\n',
             'files': [{'path': 'scripts/sort.py', 'text': f'pass  # {HOSTILE}\n', 'executable': True},
                       {'path': 'notes.md', 'text': 'A line.\n'}]}


def facts(**changed):
    return {'hash': '0' * 64, 'hasScripts': True, 'findings': [], 'moreFindings': 0, 'addresses': [], 'moreAddresses': 0,
            'hides': [], 'replaces': None, **changed}


def question(boxes=(BOX,), state=rd.OPEN, payload=None, **changed):
    return {'interruptId': 'i-1', 'reason': ev.APPROVAL, 'message': 'Install the skill tidy-notes?', 'toolCallId': 'c-1',
            'expiresAt': '2026-12-03T10:05:00Z', 'options': OPTIONS, 'risk': 'write', 'state': state, 'payload': payload,
            'metadata': {'asker': 'executor', 'tool': 'create_skill', 'alwaysAsk': True, 'createSkill': facts(**changed),
                         **({'boxes': list(boxes)} if boxes else {})}}


def called(**changed):
    return {'name': 'create_skill', 'arguments': json.dumps({**ARGUMENTS, **changed})}


def order(card):
    """Every text of the card's part that is read, from the top."""
    made = []
    for widget in all_widgets(card.content):
        if isinstance(widget, Gtk.Label) and widget.get_text():
            made.append(widget.get_text())
        elif isinstance(widget, Gtk.TextView):
            made.append(buffer_text(widget))
    return made


@unittest.skipUnless(DISPLAY, 'GTK tests require a display')
class CreateSkillCardTests(unittest.TestCase):
    def card(self):
        self.answers, self.stops = [], []
        card = CreateSkillCard(self.answers.append, lambda: self.stops.append(True))
        shown(self, card, width=700, height=900)
        return card

    def test_the_whole_skill_is_there_to_read_in_its_order_each_text_as_it_stands(self):
        card = self.card()
        card.draw(question(addresses=[{'address': 'https://example.org/one', 'file': 'SKILL.md'}]), called(), {'ready': True})
        self.assertTrue(written_question(question()))
        texts = order(card)
        places = [texts.index(text) for text in (
            'tidy-notes', f'Tidies {SEEN}', _('What Would Change'), _('A new skill.'), _('What the Check Found'), check_words(),
            _('Addresses It Names'), 'https://example.org/one', 'SKILL.md', _('Files'),
            _('{0}, may be run by its own path').format('scripts/sort.py'), 'notes.md')]
        self.assertEqual(places[:8], sorted(places[:8]))
        self.assertEqual(places[9:], sorted(places[9:]))
        self.assertLess(places[7], places[9])
        # `SKILL.md` is open and whole, as it is installed; a file's text is made as it is opened, and is whole too.
        self.assertEqual(list(card.texts), ['SKILL.md'])
        whole = skill_text(ARGUMENTS['name'], ARGUMENTS['description'], ARGUMENTS['body'])
        self.assertIn(f'\n# Tidy\n\n{SEEN}\n', buffer_text(card.texts['SKILL.md']))
        self.assertEqual(buffer_text(card.texts['SKILL.md']).count('\n'), whole.count('\n'))
        card.files[0].set_expanded(True)
        pump_until(lambda: 'scripts/sort.py' in card.texts, WAIT)
        self.assertEqual(buffer_text(card.texts['scripts/sort.py']), f'pass  # {SEEN}\n')
        self.assertFalse(any(view.get_editable() for view in card.texts.values()))

    def test_nothing_of_it_is_markup_or_a_link(self):
        card = self.card()
        old = {'on': True, 'added': [HOSTILE], 'removed': [], 'changed': ['SKILL.md'], 'more': 0, 'compared': True,
               'changedSinceInstall': True, 'hash': '1' * 64, 'session': 's', 'title': HOSTILE}
        fields = question(findings=[WARNING], addresses=[{'address': HOSTILE, 'file': HOSTILE}], replaces=old)
        fields['message'] = f'Install {HOSTILE}?'
        card.draw(fields, called(), {'ready': True})
        for expander in card.files:
            expander.set_expanded(True)
        pump_until(lambda: len(card.texts) == 3, WAIT)
        for widget in all_widgets(card):
            if isinstance(widget, Gtk.Label):
                self.assertNotIn('\u202e', widget.get_text())
                self.assertNotIn('\x1b', widget.get_text())
                self.assertFalse(widget.get_use_markup() and 'bold' in widget.get_text(), widget.get_text())
            self.assertFalse(isinstance(widget, Adw.PreferencesRow) and widget.get_use_markup())
            self.assertNotIsInstance(widget, Gtk.LinkButton)
        self.assertIn(f'It replaces the one made in the session {SEEN}.', order(card))
        self.assertEqual(card.message.get_text(), f'Install {SEEN}?')

    def test_what_it_replaces_is_said_with_the_files_that_differ_and_its_switch(self):
        card = self.card()
        old = {'on': False, 'added': ['scripts/sort.py'], 'removed': ['old.md'], 'changed': ['SKILL.md'], 'more': 2,
               'compared': True, 'changedSinceInstall': False, 'hash': '1' * 64, 'session': 's', 'title': 'Notes'}
        card.draw(question(replaces=old, hides=[{'place': 'agents'}]), called(), {'ready': True})
        texts = order(card)
        for text in (_('It replaces the one made in the session {0}.').format('Notes'), _('Files added'), 'scripts/sort.py',
                     _('Files removed'), 'old.md', _('Files changed'), _('and {0} more').format(2),
                     _('The one in your library is moved to the trash. It keeps its switch: it stays off.')):
            self.assertIn(text, texts)
        self.assertNotIn(_('A new skill.'), texts)
        self.assertTrue(any(text.startswith(_('It would hide the one in {0}.').split('{0}')[0]) for text in texts))

    def test_install_and_no_answer_with_the_box_as_the_person_left_it(self):
        card = self.card()
        card.draw(question(), called(), {'ready': True})
        self.assertEqual([button.get_label() for button in card.buttons.values()], [_('Install'), 'No'])
        self.assertTrue(card.buttons['allow_once'].has_css_class('suggested-action'))
        check = card.boxes.checks['scripts']
        self.assertFalse(check.get_active())
        card.buttons['allow_once'].emit('clicked')
        self.assertEqual(self.answers, [{'optionId': 'allow_once', 'ticked': []}])
        self.assertFalse(any(button.get_sensitive() for button in card.buttons.values()))
        self.assertTrue(card.stop_button.get_sensitive())
        # Drawn again it is as the person left it, not made again.
        check.set_active(True)
        card.draw(question(), called(), {'ready': True})
        self.assertIs(card.boxes.checks['scripts'], check)
        card.buttons['allow_once'].emit('clicked')
        card.stop_button.emit('clicked')
        self.assertEqual((self.answers[1], self.stops), ({'optionId': 'allow_once', 'ticked': ['scripts']}, [True]))
        # With no script there is no box, and an answer that says none.
        card = self.card()
        card.draw(question(boxes=()), called(), {'ready': True})
        self.assertFalse(card.boxes.get_visible())
        card.buttons['reject_once'].emit('clicked')
        self.assertEqual(self.answers, [{'optionId': 'reject_once'}])

    def test_where_the_check_has_a_warning_it_is_install_anyway_and_destructive(self):
        card = self.card()
        card.draw(question(findings=[WARNING]), called(), {'ready': True})
        button = card.buttons['allow_once']
        self.assertEqual((button.get_label(), button.has_css_class('destructive-action'), button.has_css_class('suggested-action')),
                         (_('Install Anyway'), True, False))

    def test_what_cannot_be_shown_whole_cannot_be_installed(self):
        for call in (None, {'name': 'create_skill', 'arguments': '{"name": "tidy'}, called(body=None), called(files=[{'path': 'a'}])):
            with self.subTest(call=call):
                card = self.card()
                card.draw(question(), call, {'ready': True})
                self.assertFalse(card.buttons['allow_once'].get_sensitive())
                self.assertTrue(card.buttons['reject_once'].get_sensitive())
                self.assertFalse(card.boxes.get_visible())
                self.assertEqual(order(card), [_('What the agent wrote cannot be shown here, so it cannot be installed from here.')])

    def test_not_ready_not_offered_and_answered(self):
        card = self.card()
        card.draw(question(), called(), {'ready': False})
        self.assertFalse(any(button.get_sensitive() for button in card.buttons.values()))
        self.assertFalse(card.boxes.checks['scripts'].get_sensitive())
        card.draw(question(), called(), {'offer': False})
        self.assertEqual((card.buttons, card.boxes.get_visible(), card.part.get_visible()), ({}, False, True))
        card.draw(question(state=ev.RESOLVED, payload={'optionId': 'allow_once', 'ticked': []}), called(), {})
        self.assertEqual((card.part.get_visible(), card.actions.get_visible(), card.boxes.get_visible()), (False, False, False))
        self.assertEqual(card.answered.get_text(), _('Answered: {0}').format('Allow Once'))

    def test_the_card_is_no_taller_than_its_part_with_a_long_skill(self):
        card = self.card()
        card.draw(question(), called(body='A line.\n' * 3000), {'ready': True})
        pump_until(lambda: card.part.get_height() > 0, WAIT)
        self.assertLessEqual(card.part.get_height(), card.part.get_max_content_height())


@unittest.skipUnless(DISPLAY, 'GTK tests require a display')
class BoxTests(unittest.TestCase):
    def test_another_approval_s_boxes_are_on_the_large_card_and_one_without_has_none(self):
        answers: list = []
        card = ApprovalCard(lambda option_id: answers.append(card.payload(option_id)))
        shown(self, card, width=700, height=700)
        fields = question(boxes=[{'id': 'a', 'label': HOSTILE, 'detail': ''}, {'id': 'b', 'label': 'B', 'detail': 'Why.'}])
        del fields['metadata']['createSkill']
        card.draw(fields, called(), {'ready': True})
        self.assertEqual([check.get_active() for check in card.boxes.checks.values()], [False, False])
        self.assertIn(SEEN, [widget.get_text() for widget in all_widgets(card.boxes) if isinstance(widget, Gtk.Label)])
        card.boxes.checks['b'].set_active(True)
        card.buttons[0].emit('clicked')
        del fields['metadata']['boxes']
        card.draw(fields, called(), {'ready': True})
        self.assertFalse(card.boxes.get_visible())
        card.buttons[0].emit('clicked')
        self.assertEqual(answers, [{'optionId': 'allow_once', 'ticked': ['b']}, {'optionId': 'allow_once'}])
        self.assertEqual(run_words.boxes_of(fields['metadata']), [])
        self.assertTrue(tl.plain('x'))


@unittest.skipUnless(DISPLAY, 'GTK tests require a display')
class TabTests(AgentCase):
    """In an agent's tab: the switch, on until the person turns it off; the card, answered there; and what a recipe leaves out."""

    def setUp(self):
        super().setUp()
        self.db = self.storage.db
        home = os.path.join(os.path.dirname(self.db.skills.library), 'person')
        os.makedirs(home, exist_ok=True)
        self.db.skills.environ = {'HOME': home}

    def writing(self):
        return calls({'function': {'name': NAME, 'arguments': {**ARGUMENTS, 'description': 'Tidies notes.'}}})

    def test_the_switch_is_an_own_row_on_in_a_new_tab_and_switched_off_stays_off_in_the_draft_and_the_session(self):
        window, _first = self.window()
        tab = self.opened(window.new_agent_tab())
        row = tab.switches.switches[NAME]
        self.assertEqual((row.get_title(), row.get_tooltip_text(), row.get_active()), (
            _('Create skills'), _('The agent may write a new skill for your library. You are asked about each one.'), True))
        self.assertEqual((tab._offered().count(NAME), tab.tool_names()), (1, None))  # nothing named: the default
        self.assertNotIn(NAME, tab.file_tools())
        self.assertLessEqual(set(presets.OWN_TOOLS), set(tab._offered()))
        self.assertEqual(tab.side.counts['tools'].get_text(), f'{len(tab.switches.on())}/{len(tab.switches.switches)}')
        # Off is a choice, named; on again it is named once, and with nothing else chosen that is the default again.
        row.set_active(False)
        self.assertNotIn(NAME, tab.tool_names())
        self.assertEqual(tab.read_draft()['settings']['tools'], tab.tool_names())
        row.set_active(True)
        tab.ask_switch.set_active(False)
        self.assertEqual(tab.tool_names().count(NAME), 1)
        tab.ask_switch.set_active(True)
        self.assertIsNone(tab.tool_names())
        row.set_active(False)
        tab.switches.files_switch.set_active(False)  # no folder needed
        named = tab.tool_names()
        self.begin(tab, 'Look around.', answer('Looked.'))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        session = tab.strategy.chat_id
        self.assertEqual(tab._newest().root.fields['request']['tools'], named)
        self.assertEqual(self.runtime.engine.get_session({'contextId': session})['settings']['request']['tools'], named)
        self.close_agent(tab)
        again = self.reopen(window, session)
        pump_until(lambda: not again.tools_unread() and again._tools == named, timeout=WAIT)
        self.assertFalse(again.switches.switches[NAME].get_active())

    def test_a_task_saved_from_a_tab_that_names_no_tools_says_nothing_of_it(self):
        window, _first = self.window()
        tab = self.opened(window.new_agent_tab())
        tab.chat_input.entry.restore_draft('Tidy the notes.')
        tab.draft.changed()
        self.assertIn(NAME, tab._offered())
        self.click(tab.save_task_button)
        pump_until(lambda: tab.save_dialog is not None and tab.save_dialog.get_mapped(), timeout=WAIT)
        dialog = tab.save_dialog
        self.assertFalse(dialog.leaves)
        self.assertNotIn(NAME, dialog.prompt['tools'])
        dialog.close()
        pump_until(lambda: dialog.closed, timeout=WAIT)

    def test_the_card_in_the_tab_installs_what_it_shows_and_a_recipe_says_it_leaves_the_tool_out(self):
        window, _first = self.window()
        tab = self.conductor(window)
        self.use(tab, NAME)
        self.begin(tab, 'Write a skill.', self.writing(), answer('Written.'))
        self.reach(tab, rec.AUTH_REQUIRED)
        self.assertFalse(os.path.exists(self.db.skills.library))
        row = self.question(tab)
        pump_until(lambda: row.skill is not None and row.skill.get_mapped() and row.skill.buttons
                   and row.skill.buttons['allow_once'].get_sensitive(), timeout=WAIT)
        card = row.skill
        self.assertFalse(row.large.get_visible())
        self.assertIn('tidy-notes', order(card))
        self.assertEqual(card.message.get_text(), _('Install the skill {0}, which the agent wrote, in Tureen’s library?').format(
            'tidy-notes'))
        card.boxes.checks['scripts'].set_active(True)
        card.buttons['allow_once'].emit('clicked')
        self.reach(tab, rec.COMPLETED)
        skill, = [each for each in self.runtime.engine.list_skills()['skills'] if each['name'] == 'tidy-notes']
        self.assertEqual((skill['on'], skill['scriptsAllowed'], skill['source']['kind']), (True, True, 'session'))
        self.settled(tab)
        tab.chat_input.entry.restore_draft('Write another.')
        tab.draft.changed()
        self.click(tab.save_task_button)
        pump_until(lambda: tab.save_dialog is not None and tab.save_dialog.get_mapped(), timeout=WAIT)
        dialog = tab.save_dialog
        self.assertEqual([each.get_title() for each in dialog.changes.rows],
                         [_('Create skills is left out: a recipe’s run never has it.')])
        self.assertNotIn(NAME, dialog.prompt['tools'])
        dialog.close()
        pump_until(lambda: dialog.closed, timeout=WAIT)


if __name__ == '__main__':
    unittest.main()
