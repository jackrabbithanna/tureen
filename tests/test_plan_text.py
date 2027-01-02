"""The text of a plan as the editor reads it, and a link as it is put into it (step 25, WP-471a, `plan_text`): its size and its headings, the one a place is under, its diagrams and where they are, and the
words of a link, which stay what they are as it is read again. No engine and no display."""
import time
import unittest

from src import plan_text
from src.agent.plan import cleaned
from src.plan_sections import Link, links

TEXT = 'Opening é.\n\n# One\n\n```mermaid\nflowchart TD\n```\n\n## Two\n\n> ```diagram\n> flow\n> ```\n\n```diagram\nflow\n```\n'


class TextTests(unittest.TestCase):
    def test_it_is_measured_as_the_engine_keeps_it_with_its_headings(self):
        found = plan_text.measured('# é\x07\r\n', cleaned('# é\x07\r\n'))
        self.assertEqual(found.size, len('# é\ufffd\n'.encode()))
        self.assertEqual([(each.level, each.words, each.name, TEXT[each.start:each.start + 5].strip()) for each in plan_text.headings(TEXT)], [(1, 'One', 'one', '# One'), (2, 'Two', 'two', '## Tw')])

    def test_a_place_is_under_the_last_heading_before_it(self):
        places = plan_text.headings(TEXT)
        one, two = TEXT.index('# One'), TEXT.index('## Two')
        self.assertEqual([plan_text.above(places, at) for at in (0, one - 1, one, two - 1, two, len(TEXT))], [None, None, 0, 0, 1, 1])
        self.assertIsNone(plan_text.above([], 3))

    def test_its_diagrams_are_named_or_drawn_in_their_order(self):
        found = plan_text.diagrams(TEXT)
        self.assertEqual([(each.named, each.source.strip()) for each in found if not TEXT[each.start:].startswith('>')], [(False, 'flowchart TD'), (True, 'flow')])
        self.assertEqual([TEXT.split('\n')[each.line - 1].strip('> ') for each in found], [TEXT[each.start:].split('\n')[0].strip('> ') for each in found])
        self.assertEqual(plan_text.diagrams('# One\n'), [])


class LinkTests(unittest.TestCase):
    def test_what_was_selected_stays_markdown_and_closes_no_link(self):
        for words, made in (('the store', 'the store'), ('a[0]', 'a&#91;0&#93;'), ('`a[0]` and ]', '`a[0]` and &#93;'), ('**bold**\n  and more', '**bold** and more'), ('kept \\]', 'kept \\]'), ('at its end \\', 'at its end &#92;'), ('twice \\\\', 'twice &#92;'), ('and \\\\\\', 'and \\\\&#92;')):
            with self.subTest(words=words):
                link = plan_text.link(words, 3, 'tests-1')
                self.assertEqual(link, f'[{made}](plan:3#tests-1)')
                self.assertEqual(links(f'See {link}.'), [Link(3, 'tests-1')])
        self.assertEqual(plan_text.link('All', 12, None), '[All](plan:12)')

    def test_a_name_has_no_marks_left(self):
        self.assertEqual(plan_text.named('a_b *c* `d` <b>R&D</b> [1] \\( $x$ ~~e~~'), 'a\\_b \\*c\\* \\`d\\` &#60;b>R&D&#60;/b> &#91;1&#93; &#92;( &#36;x&#36; \\~\\~e\\~\\~')
        self.assertEqual(plan_text.named('&lt; & &#93;'), '&#38;lt; & &#38;#93;')

    def test_no_text_takes_longer_for_what_is_in_it(self):
        for unit in ('\\', '[', '\\]', '`', '` ', '&a'):
            words = (unit * 262144)[:262144]
            with self.subTest(unit=unit):
                began = time.monotonic()
                plan_text.link(plan_text.named(words), 3, None)
                plan_text.link(words, 3, None)
                self.assertLess(time.monotonic() - began, 5)


if __name__ == '__main__':
    unittest.main()
