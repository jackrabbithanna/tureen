"""A person's comments on a plan document (step 14, WP-333, `plan_comments`): how one is kept, whether a version still has
the words it quotes, and the one message they are sent as, word for word. No widgets."""
import unittest

from src import plan_comments
from src.plan_comments import ANSWER, LONGEST, comment, find, kept, message, missing, project_message, standing
from src.records import has_saved_work

DRAWN = 'Tidy\nThe notes are in three places.\nApproach\nRead them,\nthen   sort them.'


class PlanCommentTests(unittest.TestCase):
    def test_the_message_names_each_quote_its_heading_and_what_the_version_no_longer_has(self):
        comments = [comment('three places', 'Approach', 3, 'Which three?\n\nName them.'),
                    comment('', '', 2, 'Shorter, please.'),
                    comment('four  "odd" places', 'Risks', 2, 'Is this so?'),
                    comment('The notes', '', 1, 'All of them?')]
        self.assertEqual(message(comments, 3, DRAWN), (
            'Comments on the plan document, version 3:\n\n'
            '1. On "three places" (under "Approach"):\nWhich three?\n\nName them.\n\n'
            '2. On the whole plan:\nShorter, please.\n\n'
            '3. On "four "odd" places" (under "Risks", written on version 2 and not in version 3):\nIs this so?\n\n'
            '4. On "The notes":\nAll of them?\n\n'
            'Revise the plan document with write_plan to answer these comments.'))

    def test_one_on_a_diagram_says_so_and_is_kept_so(self):
        source = 'flowchart TD\n  A --> B'
        one = comment(source, 'Steps', 1, 'And back?', diagram=True)
        self.assertEqual(one, {'quote': source, 'heading': 'Steps', 'version': 1, 'text': 'And back?', 'diagram': True})
        self.assertIn('1. On the diagram "flowchart TD A --> B" (under "Steps"):\nAnd back?', message([one], 1, source))
        self.assertIn('1. On the diagram "flowchart TD A --> B" (under "Steps", written on version 1 and not in version 2):\n',
                      message([one], 2, DRAWN))
        self.assertEqual(kept([one, {**one, 'diagram': 'yes'}]), [one, comment(source, 'Steps', 1, 'And back?')])
        self.assertTrue(comment('A --> B\n' * 200, '', 1, 'x', diagram=True)['quote'].endswith('…'))

    def test_the_last_line_is_left_out_where_the_run_cannot_write_the_plan(self):
        one = [comment('', '', 1, 'Go on.')]
        self.assertEqual(message(one, 1, DRAWN, writes=False),
                         'Comments on the plan document, version 1:\n\n1. On the whole plan:\nGo on.')
        self.assertTrue(message(one, 1, DRAWN).endswith('\n\n' + plan_comments.REVISE))

    def test_one_to_a_project_s_plan_says_which_and_holds_its_name_and_every_quote_as_data(self):
        comments = [comment('three places', 'Approach', 3, 'Which three?\n\nName "them".'), comment('', '', 2, 'Shorter, please.'),
                    comment('four "odd"\nplaces', 'Risks" on', 2, 'Is this so?'), comment('store', '', 1, 'And back?', diagram=True, named=True)]
        self.assertEqual(project_message(comments, 3, DRAWN + '\n' + plan_comments.named_text('store'), 4, '<b>The "Store"</b>\u200b'), (
            'Comments on version 3 of the document of plan 4, "<b>The \\"Store\\"</b>\u27e8U+200B\u27e9":\n\n'
            '1. On "three places" (under "Approach"):\nWhich three?\n\nName "them".\n\n'
            '2. On the whole plan:\nShorter, please.\n\n'
            '3. On "four \\"odd\\" places" (under "Risks\\" on", written on version 2 and not in version 3):\nIs this so?\n\n'
            '4. On the diagram named "store":\nAnd back?\n\n'
            'If you can change the plan, answer these in its document with write_project_plan, else answer here.'))

    def test_the_longest_quote_is_whole_in_it(self):
        for mark in ('\U0001f600', '"'):
            self.assertNotIn('\u2026', project_message([comment(mark * LONGEST, '', 1, 'x')], 1, '', 1, 'One'))

    def test_one_with_no_heading_that_is_no_longer_there_says_that_alone(self):
        self.assertIn('1. On "gone" (written on version 1 and not in version 2):\n',
                      message([comment('gone', '', 1, 'x')], 2, DRAWN))

    def test_which_of_them_a_message_that_the_person_changed_still_has(self):
        def stands(comments, change=lambda text: text, of=None):
            text = change(project_message(comments, 3, DRAWN, 4, 'The "Store"'))
            left = list(range(len(of or comments)))
            found = standing(of or comments, text)
            return [number for number in left if any(each is (of or comments)[number] for each in found)]
        odd = 'Is\nthis (so)?\n\n- "a" \\d+'
        several = [comment('three places', 'Approach', 3, 'Why?'), comment('', '', 2, 'Why?'), comment('four  "odd"\nplaces', 'Risks', 2, odd), comment('store', 'Steps', 1, 'Why?', diagram=True, named=True),
                   comment('flowchart TD\n  A --> B', '', 3, 'Why?', diagram=True), comment('gone', '', 1, 'Why?'), comment('three places', 'Risks', 3, 'Why?')]
        self.assertEqual(stands(several), list(range(7)))
        # The same words on another passage, or under another heading, are another comment.
        for left_out in range(7):
            with self.subTest(left_out=left_out):
                rest = [each for number, each in enumerate(several) if number != left_out]
                self.assertEqual(stands(rest, of=several), [number for number in range(7) if number != left_out])
        # One whose words are a line of a longer one's, its first, or all up to an empty line.
        short, long = comment('The notes', '', 3, 'Why?'), comment('The notes', '', 3, 'Why?\n\nAnd when?\nWhy?')
        self.assertEqual((stands([short, long]), stands([long], of=[short, long]), stands([short], of=[short, long])), ([0, 1], [1], [0]))
        # Alike in all but the version, each place is for one.
        alike = [comment('The notes', '', 3, 'Why?'), comment('The notes', '', 2, 'Why?')]
        self.assertEqual((stands(alike), len(stands(alike[:1], of=alike))), ([0, 1], 1))
        # What the person wrote before or after, or took away of what ends it, changes none; a comment they changed, or wrote on right after it, is none that was sent.
        two = [comment('The notes', '', 3, 'One'), comment('', '', 3, 'Two')]
        for change, left in ((lambda text: 'First of all:\n\n' + text + '\n\nAnd hurry.', [0, 1]), (lambda text: text.replace(ANSWER, ''), [0, 1]), (lambda text: text.replace('Two', 'Two!'), [0]),
                             (lambda text: text.replace('Two', 'Two\n\nand three'), [0]), (lambda text: text.replace('The notes', 'The note'), [1]), (lambda _text: 'One\n\nTwo', [])):
            self.assertEqual(stands(two, change), left)

    def test_a_quote_of_several_lines_is_kept_as_selected_and_sent_on_one(self):
        one = comment(' Read them,\n then sort them. ', 'Approach', 1, ' Why? \n')
        self.assertEqual((one['quote'], one['text']), ('Read them,\n then sort them.', 'Why?'))
        self.assertIn('On "Read them, then sort them." (under "Approach"):\nWhy?', message([one], 1, DRAWN))

    def test_a_long_quote_is_cut_and_still_found(self):
        text = 'word ' * 400
        one = comment(text, '', 1, 'Long.')
        self.assertLessEqual(len(one['quote']), LONGEST)
        self.assertTrue(one['quote'].endswith('word…') or one['quote'].endswith('…'))
        self.assertEqual(find(one['quote'], 'Before. ' + text), 8)
        self.assertFalse(missing(one, 2, text))
        self.assertEqual(comment('x' * LONGEST, '', 1, 'y')['quote'], 'x' * LONGEST)

    def test_a_version_has_a_quote_however_it_is_spaced_and_from_where_it_is_looked_for(self):
        self.assertEqual(find('them, then sort', DRAWN), DRAWN.index('them,'))
        self.assertEqual(find('them', DRAWN, DRAWN.index('sort')), DRAWN.rindex('them'))
        self.assertIsNone(find('five places', DRAWN))
        self.assertIsNone(find('', DRAWN))
        self.assertEqual(find('a.b (c)*', 'aXb a.b (c)*'), 4)  # its marks are not a pattern's
        self.assertEqual(find('and so on…', 'and so on…'), 0)
        self.assertTrue(missing(comment('five places', '', 1, 'x'), 2, DRAWN))
        self.assertFalse(missing(comment('five places', '', 2, 'x'), 2, DRAWN))  # written on this very version
        self.assertFalse(missing(comment('', '', 1, 'x'), 2, DRAWN))

    def test_a_draft_s_comments_are_read_back_and_what_is_none_is_left_out(self):
        one = comment('three', 'Tidy', 1, 'Which?')
        self.assertEqual(kept([one, {'quote': 'x'}, 'x', {**one, 'version': '1'}, {**one, 'more': 1}]), [one, one])
        self.assertEqual(kept(None), [])

    def test_a_draft_of_comments_alone_is_saved_work(self):
        self.assertTrue(has_saved_work({'text': '', 'settings': {'planComments': [comment('', '', 1, 'x')]}}))
        self.assertFalse(has_saved_work({'text': '', 'settings': {'planComments': []}}))


if __name__ == '__main__':
    unittest.main()
