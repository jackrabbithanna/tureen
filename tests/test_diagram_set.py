"""What Mermaid draws, byte for byte (WP-395): each source under `fixtures/diagrams` has the SVG expected in light, its
text form where the type has one, and for two of them the SVG in dark. The same bytes are expected on GNOME 50 and 51, on
ARM and x86, and in CI's core job on Ubuntu's own JavaScriptCore, which this test needs and does not skip without.

Run as a script, `python3 tests/test_diagram_set.py compare` draws the set and says which files differ, by whatever
runtime it is run in, and `write` writes them anew: after an update of Mermaid, or a change of `src/diagrams/settings.py`,
`git diff` then shows what changed."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if __name__ == '__main__':
    sys.path.insert(0, str(ROOT))

from src.diagrams import settings  # noqa: E402
from src.diagrams.renderer import Renderer  # noqa: E402

FOLDER = ROOT / 'tests' / 'fixtures' / 'diagrams'
# Each source, and Mermaid's name of its type.
KINDS = {'flowchart': 'flowchart-v2', 'sequence': 'sequence', 'class': 'classDiagram', 'state': 'stateDiagram',
         'er': 'er', 'agentflow': 'agentflow', 'gantt': 'gantt', 'pie': 'pie', 'mindmap': 'mindmap',
         'scripts': 'flowchart-v2'}
IN_DARK = ('flowchart', 'sequence')
MOST_BYTES = 300 * 1024


def drawn(renderer, name):
    """The result of a source in light, and the files expected of it: each name, and its text."""
    source = (FOLDER / f'{name}.mmd').read_text(encoding='utf-8')
    light = renderer.draw(source, settings.LIGHT)
    files = {f'{name}.light.svg': light.get('svg')}
    if 'text' in light:
        files[f'{name}.txt'] = light['text']
    if name in IN_DARK:
        files[f'{name}.dark.svg'] = renderer.draw(source, settings.DARK).get('svg')
    return light, files


def read(path):
    """The text of a file as it is, no line's end changed, or None."""
    return path.read_bytes().decode('utf-8') if path.exists() else None


class DiagramSetTests(unittest.TestCase):
    maxDiff = 2000

    def test_each_source_gives_the_expected_type_and_bytes(self):
        renderer = Renderer()
        self.addCleanup(renderer.close)
        expected = {f'{name}.mmd' for name in KINDS}
        for name, kind in KINDS.items():
            with self.subTest(diagram=name):
                light, files = drawn(renderer, name)
                self.assertNotIn('error', light)
                self.assertEqual(light['type'], kind)
                expected |= set(files)
                for file, text in files.items():
                    self.assertTrue(text == read(FOLDER / file), f'{file} differs: tests/test_diagram_set.py compare')
        self.assertEqual({path.name for path in FOLDER.iterdir()}, expected)
        self.assertEqual(renderer.started, 1)

    def test_the_set_is_small(self):
        self.assertLessEqual(sum(path.stat().st_size for path in FOLDER.iterdir()), MOST_BYTES)


def main(word):
    renderer, wrong = Renderer(), 0
    try:
        for name in KINDS:
            light, files = drawn(renderer, name)
            if 'error' in light:
                sys.exit(f'{name}: {light["error"]}')
            for file, text in files.items():
                same = text == read(FOLDER / file)
                wrong += not same
                print(f'{file}: {"the same" if same else "differs"}')
                if word == 'write':
                    (FOLDER / file).write_bytes(text.encode('utf-8'))
    finally:
        renderer.close()
    return int(word == 'compare' and wrong > 0)


if __name__ == '__main__':
    if sys.argv[1:] in (['write'], ['compare']):
        sys.exit(main(sys.argv[1]))
    unittest.main()
