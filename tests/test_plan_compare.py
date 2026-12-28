"""What changed between two versions of a plan document (step 14, WP-332, `plan_compare`): the blocks a Markdown source is
split into, the blocks added, removed and changed, in order, and their counts, and that texts at the document's bound compare
in good time. No widgets."""
import time
import unittest

from src import plan_compare
from src.plan_compare import (ADDED, CHANGED, CODE, HEADING, LIST, REMOVED, RULE, SAME, TABLE, TEXT, blocks, compare,
                              drawable, references)
from src.run_store import MOST_DOCUMENT_BYTES

OLD = '# Tidy\n\nThe notes are in three places.\n\n## Approach\n\n- Read them\n- Sort them\n\nThe end.'


def marks(old, new):
    return [(entry.mark, entry.text, entry.before) for entry in compare(old, new).entries]


def counts(old, new):
    found = compare(old, new)
    return found.added, found.removed, found.changed


class BlockTests(unittest.TestCase):
    def split(self, text, *expected):
        self.assertEqual([tuple(block) for block in blocks(text)], list(expected))

    def test_a_fenced_block_is_one_with_the_blank_lines_and_the_marks_in_it(self):
        code = '```python\n# no heading\n\n- no list\n~~~\n\nend\n```'
        self.split(f'Before.\n{code}\nAfter.', (TEXT, 'Before.'), (CODE, code), (TEXT, 'After.'))
        self.split('````\n```\n\nx\n````\n\ny', (CODE, '````\n```\n\nx\n````'), (TEXT, 'y'))
        self.split('~~~\nnever\n\nclosed', (CODE, '~~~\nnever\n\nclosed'))

    def test_a_list_is_one_with_its_further_paragraphs_its_code_and_the_blank_lines_between_its_items(self):
        listed = ('- One\n  more\n\n  A second paragraph.\n\n- Two\n  - Under it\n\n    ```\n    code\n\n    code\n    ```\n'
                  '- Three')
        self.split(f'{listed}\n\nAfter.', (LIST, listed), (TEXT, 'After.'))
        self.split('1. a\n\n2. b\n\n- c', (LIST, '1. a\n\n2. b'), (LIST, '- c'))
        self.split('- a\n## Next\ntext', (LIST, '- a'), (HEADING, '## Next'), (TEXT, 'text'))

    def test_a_table_is_one_and_so_is_each_heading_paragraph_and_rule(self):
        table = '| a | b |\n| - | - |\n| 1 | 2 |'
        self.split(f'Said:\n{table}\nAfter.', (TEXT, 'Said:'), (TABLE, table), (TEXT, 'After.'))
        self.split('# A\ntext\non two lines\n\n\n***\n\nB\n---\n#nothing', (HEADING, '# A'), (TEXT, 'text\non two lines'),
                   (RULE, '***'), (HEADING, 'B\n---'), (TEXT, '#nothing'))
        self.split('    code\n\n    more\n\nText.', (TEXT, '    code\n\n    more'), (TEXT, 'Text.'))
        for empty in ('', '\n \n'):
            self.split(empty)

    def test_a_part_drawn_by_itself_has_the_addresses_of_its_links_by_name(self):
        text = 'See [the page][p].\n\n```\n[no]: such\n```\n\n[p]: https://example.org/\n'
        links = references(text)
        self.assertEqual(links, '[p]: https://example.org/')
        self.assertEqual(drawable('See [the page][p].', links), f'See [the page][p].\n\n{links}')
        self.assertEqual(drawable('No link.', links), 'No link.')
        self.assertEqual(drawable(links, links), f'```\n{links}\n```')  # else it would draw as nothing


class CompareTests(unittest.TestCase):
    def test_the_same_text_has_no_differences_and_neither_has_one_with_other_blank_lines(self):
        for new in (OLD, OLD.replace('\n\n', '\n\n\n') + '\n'):
            found = compare(OLD, new)
            self.assertEqual((found.added, found.removed, found.changed), (0, 0, 0))
            self.assertEqual([entry.mark for entry in found.entries], [SAME])
        self.assertEqual(compare('', '').entries, [])

    def test_blocks_added_removed_and_changed_are_found_in_order(self):
        new = ('# Tidy\n\nThe notes are in four places.\n\n## Approach\n\nWhy this one.\n\n- Read them\n- Sort them\n\n'
               '```\nls\n```')
        self.assertEqual(marks(OLD, new), [
            (SAME, '# Tidy', None),
            (CHANGED, 'The notes are in four places.', 'The notes are in three places.'),
            (SAME, '## Approach', None),
            (ADDED, 'Why this one.', None),
            (SAME, '- Read them\n- Sort them', None),
            (REMOVED, 'The end.', None),
            (ADDED, '```\nls\n```', None)])
        self.assertEqual(counts(OLD, new), (2, 1, 1))
        # The other way round, what was added was removed.
        self.assertEqual(counts(new, OLD), (1, 2, 1))

    def test_two_diagrams_of_one_type_are_one_changed_however_few_words_they_share(self):
        def fence(source):
            return f'```mermaid\n{source}\n```'
        one, other = fence('graph TD\n  A --> B'), fence('%% Drawn anew\nflowchart LR\n  shop[Shop] ==> bank[Bank]')
        talk = fence('sequenceDiagram\n  A->>B: Hello')
        self.assertEqual(marks(f'# Plan\n\n{one}\n\nThe end.', f'# Plan\n\nFirst this.\n\n{other}\n\nThe end.'), [
            (SAME, '# Plan', None), (ADDED, 'First this.', None), (CHANGED, other, one), (SAME, 'The end.', None)])
        # Of another type, or code of another language, it is not.
        for before in (talk, one.replace('mermaid', 'text')):
            self.assertEqual(counts(before, f'First this.\n\n{other}'), (2, 1, 0))
        # One more like it is chosen before it.
        nearer = one.replace('B', 'C')
        self.assertEqual(marks(one, f'{other}\n\n{nearer}'), [(ADDED, other, None), (CHANGED, nearer, one)])

    def test_a_block_is_the_one_changed_that_it_shares_its_words_with(self):
        old = 'Read every note in the box.\n\nX'
        new = 'Something wholly new here.\n\nRead every old note in the box.\n\nX'
        self.assertEqual([mark for mark, _text, _before in marks(old, new)], [ADDED, CHANGED, SAME])
        # As many before as after: paired in turn, of one kind, even with no word in common.
        self.assertEqual(marks('One list.', 'Two lists!'), [(CHANGED, 'Two lists!', 'One list.')])
        self.assertEqual([mark for mark, _text, _before in marks('One list.', '# One list.')], [REMOVED, ADDED])

    def test_compared_with_a_document_cleared_every_block_is_added_or_removed(self):
        self.assertEqual(counts('', OLD), (5, 0, 0))
        self.assertEqual(counts(OLD, ''), (0, 5, 0))

    def test_documents_at_the_bound_compare_in_good_time(self):
        def filled(*parts):
            whole, size, index = [], 0, 0
            while size < MOST_DOCUMENT_BYTES and index < MOST_DOCUMENT_BYTES:
                part = parts[index % len(parts)].format(index)
                whole.append(part)
                size += len(part) + 2
                index += 1
            return '\n\n'.join(whole)[:MOST_DOCUMENT_BYTES]
        usual = filled('## Part {0}', 'What part {0} does, and why it is done so, in a sentence or two.', '- a {0}\n- b')
        for name, old, new in (('usual', usual, usual.replace('part 3', 'piece 3').replace('- b', '- c', 50)),
                               ('nothing the same', filled('a{0}'), filled('b{0}')),
                               ('every other block', filled('a{0}', 'same {0}'), filled('b{0}', 'same {0}')),
                               ('one short block again and again', filled('a'), 'b\n\n' + filled('a', 'a', 'c') + '\n\nb')):
            with self.subTest(name):
                began = time.monotonic()
                found = compare(old, new)
                self.assertLess(time.monotonic() - began, 20)  # a second or two here; it ends, whatever the texts
                self.assertGreater(found.added + found.removed + found.changed, 0)
                self.assertLessEqual(len(found.entries), 2 * plan_compare.MOST)  # few enough to be drawn


if __name__ == '__main__':
    unittest.main()
