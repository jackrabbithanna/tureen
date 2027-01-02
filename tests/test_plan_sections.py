"""The sections of a text (step 25, WP-465, `plan_sections`): which there are, their words and names as a link has them, their two
texts and what a changed word changes of each; one kept by its heading and found again, gone, or no longer told apart; the plans a text
links to, and what one address names; the headings as they are drawn, each with its section; and a long text with thousands of headings, many alike, in bounded
time. Pure: no engine and no display."""
import time
import unittest

from src.context import estimate_tokens
from src.plan_sections import FOUND, GONE, LOST, Link, Sections, links, outer_tokens, paired, place, titles
from src.run_store import MOST_DOCUMENT_BYTES

PLAN = '''Opening words.

# The plan

First.

## The store

Tables.

### Migration

One step.

## Tests

All.

# After

Rest.
'''


class ListTests(unittest.TestCase):
    def test_nested_headings_each_with_its_two_texts(self):
        found = Sections(PLAN)
        self.assertEqual([(each.level, each.words, each.above, each.name, each.below) for each in found.all],
                         [(0, '', (), '', ()), (1, 'The plan', (), 'the-plan', (2, 4)),
                          (2, 'The store', ('The plan',), 'the-store', (3,)),
                          (3, 'Migration', ('The plan', 'The store'), 'migration', ()), (2, 'Tests', ('The plan',), 'tests', ()),
                          (1, 'After', (), 'after', ())])
        store = found.named('the-store')
        self.assertEqual((found.own(store), found.whole(store)),
                         ('## The store\n\nTables.', '## The store\n\nTables.\n\n### Migration\n\nOne step.'))
        self.assertEqual((found.opening, found.own(found.opening)), (found.all[0], 'Opening words.'))
        for each in found.all:
            self.assertEqual(each.tokens, estimate_tokens(found.whole(each)))
        # Its place in the text is where it is replaced.
        self.assertEqual(PLAN[:store.start] + 'X' + PLAN[store.end:], PLAN.replace(found.whole(store), 'X'))

    def test_a_word_changed_in_a_small_section_changes_its_own_text_and_the_whole_of_each_above(self):
        before, after = Sections(PLAN), Sections(PLAN.replace('One step.', 'Two steps.'))

        def changed(text):
            return [one.name for one, two in zip(before.all, after.all) if getattr(before, text)(one) != getattr(after, text)(two)]
        self.assertEqual(changed('own'), ['migration'])
        self.assertEqual(changed('whole'), ['the-plan', 'the-store', 'migration'])
        # A section added after one, and blank lines at its end, are no change of it.
        longer = Sections(PLAN.replace('All.\n', 'All.\n\n\n\n## More\n\nNew.\n'))
        self.assertEqual(longer.whole(longer.named('tests')), before.whole(before.named('tests')))

    def test_no_heading_in_a_fenced_block_an_underlined_one_and_a_text_with_none(self):
        found = Sections('Title\n=====\n\nx\n\n```\n# no\n```\n\nSmaller\n---\n\n    # nor this\n')
        self.assertEqual([(each.level, each.words) for each in found.all], [(1, 'Title'), (2, 'Smaller')])
        self.assertIsNone(found.opening)
        alone = Sections('Only words.\n\nMore of them.\n')
        self.assertEqual([(each.level, alone.whole(each)) for each in alone.all], [(0, 'Only words.\n\nMore of them.')])
        self.assertEqual([Sections(text).all for text in ('', '\n \n')], [[], []])

    def test_a_name_for_each_also_for_two_alike(self):
        text = '# A\n\n## Tests\n\n# B\n\n## Tests\n\n## Tests\n\n## Tests 1\n\n# Tests-1\n'
        self.assertEqual([each.name for each in Sections(text).all],
                         ['a', 'tests', 'b', 'tests-1', 'tests-2', 'tests-1-1', 'tests-1-2'])

    def test_marks_links_and_other_scripts_in_a_heading(self):
        for written, words, name in (
                ('The *store* and __more__', 'The store and more', 'the-store-and-more'),
                ('`run_store` & <b>', 'run_store & <b>', 'run_store--b'),
                ('See [the *plan*](plan:3#x) now', 'See the plan now', 'see-the-plan-now'),
                ('snake_case, 2 * 3', 'snake_case, 2 * 3', 'snake_case-2--3'),
                ('Über den Čas', 'Über den Čas', 'über-den-čas'), ('योजना का भाग', 'योजना का भाग', 'योजना-का-भाग'),
                ('計画 の 節', '計画 の 節', '計画-の-節'), ('hid\u200bden', 'hid\u200bden', 'hidden'), ('!!!', '!!!', 'section'),
                ('[a](`x`) and `y`', 'a and y', 'a-and-y'), ('[`x`](`y`) `z` \ue000 `1`', 'x z \ue000 1', 'x-z--1'),
                ('a ** b __ c ~~~ d', 'a ** b __ c ~~~ d', 'a--b-__-c--d'), ('__init__ and a__b', 'init and a__b', 'init-and-a__b'),
                ('\\*as written\\*', '*as written*', 'as-written'),
                ('Closed ##', 'Closed', 'closed'), ('C#', 'C#', 'c')):
            with self.subTest(written=written):
                section, = Sections(f'## {written}\n').all
                self.assertEqual((section.words, section.name), (words, name))

    def test_a_long_text_is_listed_in_bounded_time(self):
        rounds = [''.join(f'{"#" * (n % 6 + 1)} Heading {n}\n\nWords of it.\n\n' for n in range(5000)),
                  '## Tests\n\nThe same.\n\n' * 5000, '# ' + '`a``b' * 40000, '# ' + '[a](' * 60000, '# ' + '*a' * 100000]
        for text in rounds:
            self.assertLessEqual(len(text), MOST_DOCUMENT_BYTES)
            with self.subTest(begins=text[:20]):
                began = time.monotonic()
                found = Sections(text)
                for each in found.all[:50]:
                    self.assertEqual(found.find(found.keep(each)), (FOUND, each))
                links(text + 'plan:')
                self.assertLess(time.monotonic() - began, 5)  # a small part of a second on the slowest machine it is used on
        self.assertEqual(len(Sections(rounds[0]).all), 5000)


    def test_a_text_of_one_mark_over_and_over_takes_no_longer(self):
        most = MOST_DOCUMENT_BYTES - 20
        for said, text in (('blanks', '[a](' + ' ' * most + 'x plan:'), ('blanks after a line', '[a](\n' + ' ' * most + 'x plan:'),
                           ('underscores', '# a' + '_' * most + 'b plan:'), ('asterisks', '# a ' + '*' * most + ' b plan:'),
                           ('tildes', '# a ' + '~' * most + ' b plan:'), ('backticks', '# ' + '`' * most + ' plan:'),
                           ('backticks apart', '# ' + '` ' * (most // 2) + 'plan:'), ('brackets', '# ' + '[' * most + ' plan:'),
                           ('brackets closed', '# ' + '](' * (most // 2) + ' plan:'), ('parentheses', '# [a]' + '(' * most + ' plan:'),
                           ('backslashes', '# ' + '\\' * most + ' plan:'), ('items', '- `\n' * (most // 4) + 'plan:')):
            self.assertLessEqual(len(text), MOST_DOCUMENT_BYTES)
            with self.subTest(said=said):
                began = time.monotonic()
                Sections(text)
                self.assertEqual(links(text), [])
                self.assertLess(time.monotonic() - began, 10)  # half a second on a slow machine; one that is quadratic takes minutes


class ListedTests(unittest.TestCase):
    """What a window makes of the list of a version's sections (`projectPlans/version`), which has the level, the words, the name and the tokens of each (WP-469)."""
    SECTIONS = [{'level': level, 'words': words, 'name': name, 'tokens': tokens} for level, words, name, tokens in (
        (0, '', '', 5), (1, 'Plan', 'plan', 100), (2, 'Goal', 'goal', 30), (3, 'Tests', 'tests', 10), (2, 'Store', 'store', 40), (3, 'Tests', 'tests-1', 7), (3, 'Tests', 'tests-2', 8),
        (2, 'End', 'end', 3))]

    def test_one_inside_another_is_counted_once_and_one_after_it_by_itself(self):
        for names, tokens in (((), 0), (('tests',), 10), (('goal', 'tests'), 30), (('goal', 'tests-1', 'end'), 40), (('plan', 'goal', 'tests-2'), 100), (('tests', 'store', 'tests-2', 'end'), 53),
                              (('gone',), 0)):
            with self.subTest(names=names):
                self.assertEqual(outer_tokens(self.SECTIONS, names), tokens)

    def test_two_with_the_same_words_are_listed_with_those_above_and_with_which_it_is(self):
        self.assertEqual(titles(self.SECTIONS), [
            ('plan', 'Plan'), ('goal', 'Goal'), ('tests', 'Plan › Goal › Tests'), ('store', 'Store'), ('tests-1', 'Plan › Store › Tests (1)'), ('tests-2', 'Plan › Store › Tests (2)'),
            ('end', 'End')])
        self.assertEqual(titles([]), [])


class KeptTests(unittest.TestCase):
    def find(self, before, name, after):
        old, new = Sections(before), Sections(after)
        state, section = new.find(old.keep(old.named(name)))
        return state, section and section.name

    def test_one_is_found_by_its_words_wherever_it_is_and_gone_once_reworded_or_taken_out(self):
        moved = PLAN.replace('## The store', '# The store')
        self.assertEqual(self.find(PLAN, 'the-store', moved), (FOUND, 'the-store'))
        self.assertEqual(self.find(PLAN, 'tests', PLAN.replace('All.', 'None.')), (FOUND, 'tests'))
        self.assertEqual(self.find(PLAN, 'tests', PLAN.replace('## Tests', '## The tests')), (GONE, None))
        self.assertEqual(self.find(PLAN, 'tests', PLAN.replace('## Tests\n\nAll.\n', '')), (GONE, None))
        self.assertEqual(self.find(PLAN, 'tests', ''), (GONE, None))
        self.assertEqual(Sections(PLAN).keep(Sections(PLAN).named('tests')), {'words': 'Tests', 'above': ['The plan']})
        with self.assertRaises(ValueError):
            Sections(PLAN).keep(Sections(PLAN).opening)

    def test_two_alike_under_other_headings_are_told_apart_by_those(self):
        text = '# A\n\n## Tests\n\none\n\n# B\n\n## Tests\n\ntwo\n'
        turned = '# B\n\n## Tests\n\ntwo\n\n# A\n\n## Tests\n\nother\n'
        self.assertEqual([self.find(text, name, turned) for name in ('tests', 'tests-1')], [(FOUND, 'tests-1'), (FOUND, 'tests')])
        # Of the two, the one that is left is not taken for the other.
        left = '# A\n\n# B\n\n## Tests\n\ntwo\n'
        self.assertEqual([self.find(text, name, left) for name in ('tests', 'tests-1')], [(GONE, None), (FOUND, 'tests')])
        # A second one with its words came since: the headings above say which it is, and where they do not, nothing does.
        self.assertEqual(self.find('# A\n\n## Tests\n', 'tests', text), (FOUND, 'tests'))
        self.assertEqual(self.find('# C\n\n## Tests\n', 'tests', text), (LOST, None))

    def test_two_with_the_same_words_and_the_same_above_are_lost_once_they_are_not_as_they_were(self):
        text = '# A\n\n## Tests\n\none\n\n## Tests\n\ntwo\n'
        both = ('tests', 'tests-1')
        self.assertEqual([self.find(text, name, text + '\n# B\n') for name in both], [(FOUND, name) for name in both])
        for said, after in (('changed places', '# A\n\n## Tests\n\ntwo\n\n## Tests\n\none\n'),
                            ('one taken out', '# A\n\n## Tests\n\ntwo\n'),
                            ('one heading reworded', '# A\n\n## Checks\n\none\n\n## Tests\n\ntwo\n'),
                            ('a third', text + '\n## Tests\n\nthree\n')):
            with self.subTest(said=said):
                self.assertEqual([self.find(text, name, after) for name in both], [(LOST, None)] * 2)
        # The text of the one changed: the other stands where it stood, as it was.
        self.assertEqual([self.find(text, name, text.replace('one', 'more')) for name in both], [(LOST, None), (FOUND, 'tests-1')])


class LinkTests(unittest.TestCase):
    def test_the_target_of_a_link_is_one_and_words_and_code_are_none(self):
        self.assertEqual(links('See [the store](plan:3#the-store), [it](plan:12 "Title"), <plan:4> and [again](plan:12).\n\n[ref]: plan:5\n'),
                         [Link(3, 'the-store'), Link(12, None), Link(4, None), Link(5, None)])
        for text in ('plan:3', '`[a](plan:3)`', '``[a](plan:3) ` ``', '```\n[a](plan:3)\n```', '- a\n\n  ```\n  [a](plan:3)\n  ```', '    [a](plan:3)',
                     '[a](myplan:3)', '[a](plan:x)', '[a](plan:3x)', '[a](https://a.example/plan:3)', '[^1]: plan:3 is one', '\\[a\\](plan:3)', ''):
            with self.subTest(text=text):
                self.assertEqual(links(text), [])
        self.assertEqual(links('# On [it](plan:2)\n\n| a |\n| --- |\n| [b](plan:7) |\n\n```\nx\n```\n\n`x` [c](plan:9)'),
                         [Link(2, None), Link(7, None), Link(9, None)])


    def test_a_code_span_ends_with_its_paragraph_item_or_row(self):
        for text in ('- a ` b\n- [x](plan:3) ` c', '1. a ` b\n2. [x](plan:3) ` c', '- a ` b\n  - [x](plan:3) ` c', '- a ` b\n\n  [x](plan:3) ` c',
                     'Words `:\n- [x](plan:3) ` c', '> - a ` b\n> - [x](plan:3) ` c', '> a ` b\n>\n> [x](plan:3) ` c',
                     '- a ` b\n  ```\n  x\n  ```\n  [x](plan:3) ` c', '| a |\n| --- |\n| ` |\n| [x](plan:3) ` |'):
            with self.subTest(text=text):
                self.assertEqual(links(text), [Link(3, None)])
        for text in ('- a ` b\n  [x](plan:3) ` c', 'a ` b\n[x](plan:3) ` c', '- a\n- ` [x](plan:3) `'):  # it goes on over a line of one
            with self.subTest(text=text):
                self.assertEqual(links(text), [])

    def test_an_address_names_a_plan_a_section_of_one_or_a_section_here(self):
        for address, names in (('plan:3', (3, None)), ('plan:3#the-store', (3, 'the-store')), ('plan:3#', (3, None)), ('#the-store', (None, 'the-store')),
                               ('#', None), ('plan:', None), ('plan:x', None), ('plan:3 x', None), ('plan:3\n', None), ('Plan:3', None), ('docs/a.md', None),
                               ('docs/a.md#the-store', None), ('file:///etc/passwd', None), ('javascript:plan:3', None), ('https://a.example/#x', None), ('', None)):
            with self.subTest(address=address):
                self.assertEqual(place(address), names)


class PairedTests(unittest.TestCase):
    """The headings as they are drawn, each `(size, words)`, 0 for the two largest levels, 1 for the third, 2 for the rest, with True for one in a quotation or an item."""
    def names(self, text, *drawn):
        found = Sections(text).all
        return [found[index].name if index is not None else None for index in
                paired([(*each, False)[:3] for each in drawn], [(each.level, each.words) for each in found])]

    def test_each_drawn_is_of_the_section_in_its_place(self):
        self.assertEqual(self.names(PLAN, (0, 'The plan'), (0, 'The store'), (1, 'Migration'), (0, 'Tests'), (0, 'After')),
                         ['the-plan', 'the-store', 'migration', 'tests', 'after'])
        self.assertEqual((self.names(''), self.names('Words.'), self.names('Words.', (0, 'A'))), ([], [], [None]))

    def test_one_in_a_quotation_or_an_item_is_of_none_also_with_the_words_of_one(self):
        text = '# Plan\n\n> # Tests\n\n- # Item\n\n## Tests\n\nAll.\n\n## Tests\n\nMore.\n\n# End\n'
        self.assertEqual(self.names(text, (0, 'Plan'), (0, 'Tests', True), (0, 'Item', True), (0, 'Tests'), (0, 'Tests'), (0, 'End')),
                         ['plan', None, None, 'tests', 'tests-1', 'end'])
        # One that is a heading to the one reading alone, as `#Tests` is, is told from the one beside it by its size.
        self.assertEqual(self.names('# Plan\n\n###Tests\n\n## Tests\n', (0, 'Plan'), (1, 'Tests'), (0, 'Tests')), ['plan', None, 'tests'])

    def test_marks_tags_and_signs_in_the_words_are_no_matter_and_a_section_not_drawn_is_left_out(self):
        self.assertEqual(self.names('# A & B <b>bold</b>\n\n## `code` and *more*\n\n## ???\n\n## Of $x^2$\n\n## 日本 語\n\n#### End',
                                    (0, 'A & B bold'), (0, 'code and more'), (0, '???'), (0, 'Of'), (0, '日本 語'), (2, 'End')),
                         ['a--b-bboldb', 'code-and-more', 'section', None, '日本-語', 'end'])

    def test_thousands_are_paired_in_bounded_time(self):
        for text, drawn in ((''.join(f'## Heading {n}\n\n' for n in range(9000)), [(0, f'Heading {n}', False) for n in range(9000)]),
                            ('## Tests\n\n' * 20000, [(0, 'Tests', False)] * 20001),
                            (''.join(f'## {n % 90}\n\n' for n in range(20000)), [(0, str(n * 7 % 90), False) for n in range(20000)])):
            sections = [(each.level, each.words) for each in Sections(text).all]
            with self.subTest(begins=text[:20]):
                began = time.monotonic()
                found = paired(drawn, sections)
                self.assertLess(time.monotonic() - began, 5)
                self.assertEqual(len(found), len(drawn))


if __name__ == '__main__':
    unittest.main()
