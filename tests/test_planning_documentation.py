"""The user's page on planning (`documentation/planning.md`, step 12, WP-288), read against the source: what the page
quotes of the card, its endings and the terminal is the source's; the card's three answers, the three endings of a plan
not approved and the terminal's keys are the source's, in its order; the bounds of a plan, of its document, of a
comment's quote and of a question with options, the setting's key, label and words, and the role's name are the
source's; the classes a planning run refuses are the policy's; every `tureen` the page gives is the parser's, with its
options; every link of the page, and every link to it, reaches a heading.

Headless: no `gi`. Nothing is started and nothing is written."""
from dataclasses import replace
import re
import shlex
import unittest

from src import plan_comments, run_store, run_words
from src.agent import ask_user, plan as plans, plan_document, plan_first
from src.cli import approver, statuses
from src.rule_words import risk_words
from src.settings_policy import PLAN_FIRST
from src.settings_registry import default_registry
from src.settings_store import BUILTIN_ROLES, PLANNER
from src.tools import PAID, RISKS, WRITE
from src.tools.policy import PLANNING, Refuse, check
from test_step9_documentation import (BLOCK, DOCS, LINK, ROOT, SPAN, anchors, options, page, prose,
                                      reached, section)
from test_step11_documentation import tables
from test_tool_policy import CHANGES, call

NAME = 'planning.md'
# The setting a question waits for.
WAIT = 'approval.wait_seconds'
# The numbers the page writes in words.
WORDS = {1: 'one', 2: 'two', 3: 'three', 4: 'four'}


class _Asking:
    """What `plan_first.question` asks through: the interrupt it makes, as given."""

    @staticmethod
    def interrupt(reason, message=None, tool_call_id=None, response_schema=None, options=None, **_rest):
        return {'reason': reason, 'message': message, 'options': options}

    @staticmethod
    def ask(items):
        return list(items)


def plan_question() -> dict:
    return plan_first.question(_Asking(), {'plan': [{'step': 'Read', 'status': plans.PENDING}]}, 'The plan.', None)[0]


class WordsTests(unittest.TestCase):
    def test_the_card_s_heading_and_three_answers_are_the_question_s_in_its_order(self):
        asked = plan_question()
        self.assertIn(f'**{asked["message"]}**', page(NAME))
        rows = tables(section(NAME, 'Approving the plan'))[0]
        self.assertEqual([row[0] for row in rows], [f'**{option["name"]}**' for option in asked['options']])
        self.assertEqual([option['optionId'] for option in asked['options']], list(plan_first.OPTIONS))

    def test_the_three_endings_are_the_source_s_in_its_order(self):
        rows = tables(section(NAME, 'When the plan is not approved'))[0]
        self.assertEqual([row[1] for row in rows],
                         [f'**{plan_first.unapproved_words(why)}**'
                          for why in (plan_first.NOBODY, plan_first.LATE, plan_first.UNANSWERED)])
        said = section(NAME, 'When the plan is not approved')
        self.assertIn(f'**{default_registry().get(WAIT).label()}**', said)
        self.assertIn(f'ends with status {statuses.REFUSED}', said)

    def test_the_terminal_s_keys_and_words_are_the_command_s(self):
        said = section(NAME, 'On the command line')
        keys = approver.KEYS
        self.assertIn(f'`{keys[approver.PLAN_APPROVE]}` approves it, `{keys[approver.PLAN_REVISE]}` sends it back, '
                      f'with a line of words read next (**What to change:**), and `{keys[approver.PLAN_STOP]}` stops '
                      'the run.', said)
        self.assertIn(f'**{approver.plan_needs_words()}**', said)
        self.assertIn(f'such a run plans and ends with status {statuses.REFUSED}', said)
        self.assertEqual((approver.PLAN_APPROVE, approver.PLAN_REVISE, approver.PLAN_STOP), plan_first.OPTIONS)


class SourceTests(unittest.TestCase):
    def test_a_plan_s_bounds_are_the_tool_s(self):
        said = section(NAME, 'The steps')
        self.assertIn(f'**{plans.UpdatePlan().title}** (`{plans.NAME}`)', said)
        self.assertIn(f'A plan has at most {plans.MOST_STEPS} steps of {plans.STEP_CHARS} characters each, and an '
                      f'explanation of at most {plans.EXPLANATION_CHARS:,}.', said)
        self.assertEqual(plans.STATUSES, ('pending', 'in_progress', 'completed'))
        self.assertIn('pending, in progress or completed', said)

    def test_the_document_s_bounds_and_tool_are_the_source_s(self):
        said = section(NAME, 'The plan document')
        self.assertIn(f'**{plan_document.WritePlan().title}** (`{plan_document.NAME}`)', said)
        kept = section(NAME, 'What is kept')
        self.assertIn(f'at most {run_store.MOST_DOCUMENT_BYTES // 1024} KiB', kept)
        self.assertIn(f'The newest {run_store.MOST_DOCUMENT_VERSIONS} versions are kept', kept)

    def test_when_a_run_asks_and_how_long_a_comment_s_quote_is_are_the_source_s(self):
        self.assertIn(f'it has at least {plan_first.PLAN_CHARS} characters, a heading or a list',
                      section(NAME, 'Approving the plan'))
        self.assertIn(f'**{plan_first.still_planning_words()}**', section(NAME, 'Approving the plan'))
        self.assertIn(f'at most {plan_comments.LONGEST} characters', section(NAME, 'Comments'))

    def test_the_line_over_the_document_is_the_command_s(self):
        row = {'version': 1, 'size': 9, 'superseded': False}
        self.assertIn(f'under **{run_words.plan_version_words(row)}**', section(NAME, 'On the command line'))
        self.assertIn(f'**{run_words.plan_version_words(row)}**', section('command-line.md', 'run'))
        cleared = run_words.plan_version_words({'version': 4, 'size': 0, 'superseded': False})
        self.assertIn(f'**{cleared}**', section('command-line.md', 'history'))

    def test_a_question_s_bounds_are_the_tool_s(self):
        said = section(NAME, 'Questions with options')
        self.assertIn(f'**{ask_user.AskUser().title}** (`{ask_user.NAME}`)', said)
        self.assertIn(f'one to {WORDS[ask_user.MOST_QUESTIONS]} questions, each with '
                      f'{WORDS[ask_user.FEWEST_OPTIONS]} to {WORDS[ask_user.MOST_OPTIONS]} options', said)
        self.assertIn(f'`tureen tools call {ask_user.NAME}` ends in words', said)

    def test_the_setting_is_the_registry_s_by_its_key_label_and_words(self):
        descriptor = default_registry().get(PLAN_FIRST)
        self.assertIs(descriptor.default, False)
        self.assertEqual(descriptor.group.title(), 'When to Ask')
        self.assertEqual(descriptor.group.page.title(), 'Tools')
        said = section(NAME, 'Plan first')
        self.assertIn(f'**{descriptor.label()}** (`{PLAN_FIRST}`, **{descriptor.help()}**)', said)
        self.assertIn(f'with the key `{PLAN_FIRST}` in [the settings file](settings-file.md)', said)
        self.assertIn(f'on the **{descriptor.group.page.title()}** page under **{descriptor.group.title()}**', said)

    def test_the_role_is_the_store_s_built_in_planner(self):
        self.assertIn((PLANNER, 'chat'), BUILTIN_ROLES)
        self.assertIn(f'The role `{PLANNER}` names a model', section(NAME, 'A model for planning'))
        self.assertIn(f'a model bound to the role `{PLANNER}` planned', section(NAME, 'Approving the plan'))

    def test_the_classes_refused_while_planning_are_the_policy_s(self):
        refused = {risk for risk in RISKS
                   if isinstance(check(call(risk, planning=True)), Refuse)
                   and check(call(risk, planning=True)).code == PLANNING}
        self.assertEqual(refused, {WRITE, PAID})
        # What changes though its class is neither: git's fetch and push.
        changes = check(replace(call(CHANGES.risk_class, planning=True), risk=CHANGES))
        self.assertIsInstance(changes, Refuse)
        self.assertEqual(changes.code, PLANNING)  # type: ignore[union-attr]
        said = section(NAME, 'While the run plans')
        row = next(row for row in tables(said)[0] if row[0].startswith('A call that'))
        self.assertEqual(row[1], 'Refused')
        named = re.findall(r'(?<!\*)\*([^*]+)\*(?!\*)', row[0])
        self.assertEqual(sorted(named), sorted(risk_words(risk) for risk in refused))
        for risk in set(RISKS) - refused:
            with self.subTest(risk=risk):
                self.assertNotIn(f'*{risk_words(risk)}*', said)
        self.assertIn("git's `fetch` and `push`", said)

    def test_with_nobody_to_ask_the_option_taken_is_the_recommended_else_the_first(self):
        said = section(NAME, 'Questions with options')
        self.assertIn('told to take the option it recommended for each question, or the first where it recommended '
                      'none', said)
        options = [{'label': label, 'description': 'What follows.'} for label in ('Keep', 'Drop')]
        self.assertEqual(ask_user.taken({'question': 'Which?', 'options': options}), 'Keep')
        self.assertEqual(ask_user.taken({'question': 'Which?', 'options': options, 'recommended': 1}), 'Drop')
        self.assertIn('Enter alone takes the one recommended, or the first where none is', said)
        self.assertEqual(approver.recommended({'options': options}), 0)


class CommandTests(unittest.TestCase):
    def test_every_tureen_the_page_gives_is_the_parser_s(self):
        named = set()
        for span in SPAN.findall(prose(NAME)):
            words = shlex.split(span)[1:]
            with self.subTest(span=span):
                parser, path = reached(words)
                self.assertTrue(path, span)
                named.add(' '.join(path))
                for word in words[len(path):]:
                    if word.startswith('-'):
                        self.assertIn(word, options(parser))
        self.assertLessEqual({'run', 'history show', 'history plan', 'tools call'}, named)

    def test_every_option_the_page_names_is_one_of_the_commands_it_names(self):
        known = set().union(*(options(reached(path.split())[0])
                              for path in ('run', 'history show', 'history plan')))
        for word in set(re.findall(r'`(--[a-z][a-z-]*)`', prose(NAME))):
            with self.subTest(option=word):
                self.assertIn(word, known)


class LinkTests(unittest.TestCase):
    def test_every_link_of_the_page_reaches_a_heading(self):
        for target in LINK.findall(prose(NAME)):
            if re.match(r'[a-z]+:', target):
                continue
            with self.subTest(link=target):
                where, _hash, anchor = target.partition('#')
                found = (DOCS / where).resolve() if where else DOCS / NAME
                self.assertTrue(found.exists(), found)
                if anchor:
                    self.assertIn(anchor, anchors(found))

    def test_every_link_to_the_page_reaches_a_heading_and_the_index_lists_it(self):
        linking = [*sorted(DOCS.glob('*.md')), ROOT / 'README.md']
        seen = 0
        for path in linking:
            for target in LINK.findall(BLOCK.sub('', path.read_text(encoding='utf-8'))):
                where, _hash, anchor = target.partition('#')
                if not where.endswith(NAME):
                    continue
                seen += 1
                with self.subTest(page=path.name, link=target):
                    self.assertEqual((path.parent / where).resolve(), DOCS / NAME)
                    if anchor:
                        self.assertIn(anchor, anchors(DOCS / NAME))
        self.assertGreater(seen, 10)
        self.assertIn('- [Planning](planning.md): ', page('README.md'))
        self.assertIn('(documentation/planning.md)', (ROOT / 'README.md').read_text(encoding='utf-8'))


class AgentsPageTests(unittest.TestCase):
    """`agents.md`, which says where the plan is and leaves the rest to the page."""

    def test_the_side_pane_s_table_sends_the_plan_s_row_to_the_panel_s_section(self):
        row = next(row for row in tables(section('agents.md', 'The side pane'))[0] if row[0] == '**Plan**')
        for words in ('**Plan tool**', '**Plan first**', '**Ask a Question**'):
            self.assertIn(words, row[1])
        self.assertIn('(planning.md#the-plan-panel)', row[2])
        self.assertIn('the-plan-panel', anchors(DOCS / NAME))


if __name__ == '__main__':
    unittest.main()
