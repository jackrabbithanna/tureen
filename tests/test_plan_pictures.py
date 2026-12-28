"""A plan saved with its diagrams as pictures (step 20, WP-399), without the window: which blocks become a line that shows one,
the names and the words of the lines, what stays as it was, and names that are taken. The drawing is scripted
(with the real one: `test_export_diagram.PlanTests`)."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from gi.repository import Gio, GLib

from src import plan_pictures
from src.diagrams import files
from test_diagram_faults import fenced

SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 20" width="100%"><g/></svg>'


def draw(source):
    """A scripted drawing: a source that begins with `bad` is faulty, and one may give its title after a colon."""
    if source.startswith('bad'):
        return {'error': {'reason': 'syntax', 'message': 'No.'}}
    _word, _colon, title = source.partition(':')
    return {'type': 'flowchart-v2', 'width': 40, 'height': 20, 'svg': SVG, **({'title': title} if title else {})}


class DocumentTests(unittest.TestCase):
    def document(self, text, name='Plan', kind='svg'):
        found = plan_pictures.drawn(text, kind, draw)
        made = found.named(name)
        self.assertEqual(list(made)[-1], f'{name}.md')
        return made.pop(f'{name}.md').decode(), list(made), found.left

    def test_a_block_that_is_drawn_becomes_a_line_and_everything_else_stays(self):
        text = (f'# Plan  \r\n\n\n{fenced("a:One [1]")}\ntext\n\n- item\n  ```mermaid\n  b\n  ```\n\n{fenced("bad")}\n'
                f'{fenced("x = 1", "python")}\n~~~ Mermaid\nc:Two\n lines\n~~~\t\n\ttail')
        said, names, left = self.document(text, 'My plan')
        self.assertEqual(said, '# Plan  \r\n\n\n![One \\[1\\]](My%20plan-1.svg)\ntext\n\n- item\n'
                               f'  ![{files.label_of(draw("b"))}](My%20plan-2.svg)\n\n{fenced("bad")}\n'
                               f'{fenced("x = 1", "python")}\n![Two lines](My%20plan-3.svg)\n\ttail')
        self.assertEqual((names, left), (['My plan-1.svg', 'My plan-2.svg', 'My plan-3.svg'], 1))

    def test_the_ends_of_lines_and_a_fence_that_is_not_closed(self):
        self.assertEqual(self.document('A\r\n```mermaid\r\na:T\r\n```\r\nB\r\n')[0], 'A\r\n![T](Plan-1.svg)\r\nB\r\n')
        self.assertEqual(self.document('A\n```mermaid\na:T\n')[0], 'A\n![T](Plan-1.svg)\n')
        self.assertEqual(self.document('A\n```mermaid\na:T\n```')[0], 'A\n![T](Plan-1.svg)')
        self.assertEqual(self.document('No diagram.\n'), ('No diagram.\n', [], 0))

    def test_past_the_bounds_the_rest_stay(self):
        text = '\n'.join(fenced(word) for word in 'abc')
        with patch.object(plan_pictures, 'MOST', 2):
            said, names, left = self.document(text)
        self.assertEqual((len(names), left), (2, 1))
        self.assertTrue(said.endswith('\n' + fenced('c')))
        with patch.object(plan_pictures, 'SECONDS', -1):
            self.assertEqual(self.document(text), (text, [], 3))


class SaveTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='tureen-pictures-')
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)

    def save(self, text, name='Plan', kind='svg', drawing=draw):
        return plan_pictures.save(plan_pictures.drawn(text, kind, drawing), Gio.File.new_for_path(str(self.folder)), name)

    def files(self):
        return sorted(os.listdir(self.folder))

    def test_nothing_that_exists_is_replaced(self):
        text = f'{fenced("a:T")}\n{fenced("b:U")}\n'
        (self.folder / 'Plan-2.svg').write_text('mine')
        self.assertEqual(self.save(text), 'Plan-2.md')
        self.assertEqual(self.save(text), 'Plan-3.md')
        self.assertEqual(self.files(), ['Plan-2-1.svg', 'Plan-2-2.svg', 'Plan-2.md', 'Plan-2.svg', 'Plan-3-1.svg',
                                        'Plan-3-2.svg', 'Plan-3.md'])
        self.assertEqual((self.folder / 'Plan-2.svg').read_text(), 'mine')
        self.assertEqual((self.folder / 'Plan-3.md').read_text(), '![T](Plan-3-1.svg)\n![U](Plan-3-2.svg)\n')

    def test_a_name_taken_meanwhile_and_a_file_that_cannot_be_written_leave_nothing_behind(self):
        os.symlink('nowhere', self.folder / 'Plan.md')  # not there to who asks, and taken for who writes
        self.assertEqual(self.save(fenced('a:T')), 'Plan-2.md')
        self.assertEqual(self.files(), ['Plan-2-1.svg', 'Plan-2.md', 'Plan.md'])
        with self.assertRaises(GLib.Error):
            self.save(fenced('a:T'), 'no such folder/Plan')
        self.assertEqual(len(self.files()), 3)


if __name__ == '__main__':
    unittest.main()
