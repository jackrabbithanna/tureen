"""What the window shows of a project's approval rules (step 23, WP-439): the card's answers in a project and out of one, which project
that is and the folders an allowance would hold in, all as plain text; the rule a pressed answer writes; and what a project's
deletion says of its rules. The rules themselves are `test_project_rules`'. Needs a display."""
import os
import unittest

from gi.repository import Gdk

from src.engine import events as ev
from src.engine import records as rec
from src.settings_policy import ASKING
from src.widgets.approval_card import ApprovalCard
from src.widgets.project_page import delete_words
from test_agent_view import AgentCase, made
from test_approval_card import approval
from test_chat_view import WAIT, answer, calls
from test_os_steps import BY_RULE, FolderCase
from test_session_projects import ProjectWindowCase
from test_timeline import shown
from test_ui import pump_until

MARKUP = '<b>Heron</b> & Co'
IN_PROJECT = 'Always Allow in This Project'
NEVER_IN_PROJECT = 'Never Allow in This Project'
HOLD = 'Always Allow in This Project would hold in these folders alone:'
PLAIN = [('allow_once', 'Allow Once', ev.ALLOW_ONCE), ('allow_run', 'Allow for This Run', ev.ALLOW_ALWAYS),
         ('allow_always', 'Always Allow', ev.ALLOW_ALWAYS), ('reject_once', "Don't Allow", ev.REJECT_ONCE),
         ('reject_always', 'Never Allow', ev.REJECT_ALWAYS)]
FORMS = [*PLAIN[:3], ('allow_project', IN_PROJECT, ev.ALLOW_ALWAYS), *PLAIN[3:],
         ('reject_project', NEVER_IN_PROJECT, ev.REJECT_ALWAYS)]


def command(options, project=None) -> dict:
    """A question about `make check`, as the reader gives it."""
    return approval(message='Allow the agent to run a command?', risk='execute',
                    options=[ev.permission_option(*option) for option in options],
                    metadata={'asker': 'executor', 'tool': 'shell', 'alwaysAsk': False, 'site': None, 'hostId': None,
                              'model': None, 'command': 'make check', 'prefix': ['make', 'check'],
                              **({'inProject': project} if project else {})})


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class CardTests(unittest.TestCase):
    def drawn(self, options, project=None):
        self.answers = []
        card = ApprovalCard(lambda *given: self.answers.append(given), lambda: None)
        shown(self, card, width=700, height=800)
        card.draw(command(options, project), {'name': 'shell', 'arguments': '{"command": "make check"}'},
                  {'title': 'Run Command', 'ready': True})
        pump_until(lambda: len(card.buttons) == len(options) + 1 and card.buttons[0].get_mapped(), timeout=WAIT)
        return card

    def test_the_answers_in_a_project_and_out_of_one(self):
        card = self.drawn(PLAIN)
        self.assertFalse(card.project.get_visible())
        self.assertFalse([button for button in card.buttons if 'Project' in button.get_label()])
        card = self.drawn(FORMS, {'id': 'p', 'name': 'Heron', 'folders': ['/work/a']})
        self.assertEqual(card.project.get_text().split('\n'), ['This project: Heron', HOLD, '/work/a'])
        by_words = {button.get_label(): button for button in card.buttons}
        for words in (IN_PROJECT, NEVER_IN_PROJECT):
            self.assertIn('make check', by_words[words].get_tooltip_text())
        self.assertEqual(len([label for label in by_words if 'make check' in label]), 2)  # the forms for everywhere, as before
        # A refusal alone, as for a line no allowance is offered for: no folder is spoken of.
        card = self.drawn([*PLAIN, FORMS[-1]], {'id': 'p', 'name': 'Heron'})
        self.assertEqual(card.project.get_text(), 'This project: Heron')

    def test_the_name_and_every_folder_are_plain_text_each_a_line(self):
        folders = [f'/work/<i>{n}</i> & more' for n in range(5)]
        card = self.drawn(FORMS, {'id': 'p', 'name': MARKUP, 'folders': folders})
        self.assertFalse(card.project.get_use_markup())
        self.assertEqual(card.project.get_text().split('\n'),
                         [f'This project: {MARKUP}', HOLD, *folders])


class AnswerTests(FolderCase, ProjectWindowCase):
    def setUp(self):
        super().setUp()
        self.runtime.engine.containment = BY_RULE
        self.storage.db.settings.set('approval.execute', ASKING[-1])
        with open(os.path.join(self.work, 'ok.sh'), 'w', encoding='utf-8') as stream:
            stream.write('#!/bin/sh\ntrue\n')
        os.chmod(stream.name, 0o755)

    def test_the_answer_pressed_writes_the_rule_for_the_project_and_its_folders(self):
        more = [os.path.join(self.root, f'<i>more & {n}') for n in range(4)]
        for folder in more:
            os.mkdir(folder)
        for words, effect, folders, state in ((IN_PROJECT, 'allow', [self.work, *more], rec.COMPLETED),
                                              (NEVER_IN_PROJECT, 'deny', None, None)):
            with self.subTest(words=words):
                project = self.put(f'{MARKUP} {effect}', folder=self.work, folders=more)
                window, _first = self.opens()
                tab = self.opened(window.new_in_project('agent', project))
                pump_until(lambda: tab._folder == self.work, timeout=WAIT)
                self.begin(tab, 'Check it.', calls(made('shell', command='./ok.sh')), answer('Done.'), tools=['shell'])
                task = self.reach(tab, rec.AUTH_REQUIRED, *rec.TERMINAL)
                self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED, task['status'])

                def button():
                    card = AgentCase.question(self, tab).large
                    return next((each for each in card.buttons if each.get_label() == words and each.get_sensitive()), None)
                pump_until(lambda: button() is not None, timeout=WAIT)
                said = AgentCase.question(self, tab).large.project.get_text().split('\n')
                self.assertEqual(said[2:], [self.work, *more])  # each folder the rule is written for, one for one
                self.click(button())
                task = self.reach(tab, *rec.TERMINAL)
                if state is not None:
                    self.assertEqual(task['status']['state'], state, task['status'])
                rules = self.storage.db.rules
                rule, = rules.rules(project_id=project)
                self.assertEqual((rule['effect'], rule['prefix'], rule['folders']), (effect, ['./ok.sh'], folders))
                self.assertEqual(rules.rules(), [])
                self.assertIn('Its 1 approval rule is deleted with it.', delete_words(self.engine.get_project({'id': project})))

    def test_a_deletion_says_nothing_of_rules_where_there_are_none(self):
        self.assertNotIn('rule', delete_words(self.engine.get_project({'id': self.put('Bare')})))


if __name__ == '__main__':
    unittest.main()
