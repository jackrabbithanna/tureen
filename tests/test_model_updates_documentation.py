"""What to update as new models come out (`documentation/model-updates.md`, step 12, WP-292), read against the source:
each row's id is a `# model-updates: <id>` comment above the constant or function it names, every name a row gives is
defined in its file, every table of models under `src/providers/` is a row's or allowed here, and the page's prompt
holds the standing rules."""
import ast
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / 'documentation'
PAGE = DOCS / 'model-updates.md'
SOURCE = ROOT / 'src'

# A row: its id in code face, its title in bold, then where it is: a file in code face and the names it holds there,
# another file and its names after a semicolon.
ROW = re.compile(r'^\*\*`([a-z0-9]+(?:-[a-z0-9]+)*)`: [^*]+\*\* (.+)$', re.M)
SPAN = re.compile(r'`([^`]+)`')
MARKER = re.compile(r'^# model-updates: (\S+)\s*$')
CONSTANT = re.compile(r'^_*[A-Z][A-Z0-9_]*$')
# Words of a table of models: a family's or a kind's, as the marked rows hold them.
WORDS = ('gpt-', 'gemini', 'claude', 'gemma', 'embedding', 'image', 'banana', 'anthropic/')
# Tables under `src/providers/` that hold such a word and know nothing of particular models, each with its reason.
ALLOWED = {
    ('__init__.py', 'LAZY'): 'the host types\' modules, by name',
    ('registry.py', 'PROVIDERS'): 'the host types, by name',
    ('gemini.py', 'IMAGE_FIELDS'): 'Tureen\'s image settings as the API\'s fields',
    ('gemini.py', 'SAFETY_CODES'): 'the reasons of a blocked request, by the documentation',
    ('openai.py', 'IMAGE_TYPES'): 'how an image file\'s bytes begin',
}
# The standing rules, as words the prompt must hold.
RULES = (('real data',), ('daemon',), ('tureen.db',), ('keyring',), ('key file', 'never print'),
         ('free requests',), ('expected to cost',), ('process group',), ('kill -1',), ('killall',), ('pkill',),
         ('sudo',), ('installs',), ('model loaded',), ('names me or this project',), ('commit or push',))


def page() -> str:
    return PAGE.read_text(encoding='utf-8')


def rows() -> list:
    """Each row: (id, {file: [names]}, the files in the order given)."""
    found = []
    for row_id, where in ROW.findall(page()):
        files: dict = {}
        current = None
        for span in SPAN.findall(where):
            if span.endswith('.py'):
                current = span
                files[current] = []
            elif current is not None:
                files[current].append(span)
        found.append((row_id, files, list(files)))
    return found


def markers() -> list:
    """Each marker in `src/`: (id, file, the name defined on the first line after it that is not a comment)."""
    found = []
    for path in sorted(SOURCE.rglob('*.py')):
        lines = path.read_text(encoding='utf-8').splitlines()
        for number, line in enumerate(lines):
            marked = MARKER.match(line)
            if not marked:
                continue
            after = next((each for each in lines[number + 1:] if not each.lstrip().startswith('#')), '')
            name = re.match(r'(?:def |class )?(\w+)', after)
            found.append((marked.group(1), str(path.relative_to(ROOT)), name.group(1) if name else None))
    return found


def defined(path: Path) -> set:
    """The names a module defines: assigned at its top, and every function, method and class."""
    tree = ast.parse(path.read_text(encoding='utf-8'))
    names = {node.name for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.ClassDef))}
    for node in tree.body:
        targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []
        for target in targets:
            names.update(each.id for each in ast.walk(target) if isinstance(each, ast.Name))
    return names


def tables(path: Path) -> list:
    """The module's constants whose value is a dict, tuple, set, list or compiled pattern holding a word of `WORDS`."""
    text = path.read_text(encoding='utf-8')
    found = []
    for node in ast.parse(text).body:
        if not isinstance(node, (ast.Assign, ast.AnnAssign)) or node.value is None:
            continue
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        value = node.value
        table = isinstance(value, (ast.Dict, ast.Tuple, ast.Set, ast.List, ast.DictComp, ast.SetComp, ast.BinOp)) or (
            isinstance(value, ast.Call) and ast.unparse(value.func) == 're.compile')
        said = (ast.get_source_segment(text, value) or '').lower()
        if table and any(word in said for word in WORDS):
            found.extend(target.id for target in targets if isinstance(target, ast.Name) and CONSTANT.match(target.id))
    return found


class RowTests(unittest.TestCase):
    def test_every_row_has_one_marker_and_every_marker_a_row(self):
        given = [row_id for row_id, _files, _order in rows()]
        self.assertGreater(len(given), 30)
        self.assertEqual(len(given), len(set(given)), 'a row id given twice')
        marked = [row_id for row_id, _file, _name in markers()]
        for row_id in given:
            with self.subTest(row=row_id):
                self.assertEqual(marked.count(row_id), 1, 'markers in src/')
        self.assertEqual(sorted(set(marked) - set(given)), [], 'markers with no row on the page')

    def test_each_marker_is_in_its_row_s_first_file_above_a_name_the_row_gives(self):
        by_id = {row_id: (files, order) for row_id, files, order in rows()}
        for row_id, file, name in markers():
            with self.subTest(row=row_id):
                self.assertTrue(row_id in by_id, f'{file}: a marker with no row on the page')
                files, order = by_id[row_id]
                self.assertEqual(file, order[0])
                self.assertIn(name, files[file])

    def test_every_file_and_name_a_row_gives_is_defined_in_the_source(self):
        for row_id, files, order in rows():
            with self.subTest(row=row_id):
                self.assertTrue(order, 'a row names no file')
            for file, names in files.items():
                path = ROOT / file
                with self.subTest(row=row_id, file=file):
                    self.assertTrue(file.startswith('src/') and path.is_file(), file)
                    self.assertTrue(names, 'a file with no name')
                    have = defined(path)
                    for name in names:
                        self.assertIn(name, have, f'{name} is not defined in {file}')

    def test_every_table_of_models_under_the_providers_is_a_row_s_or_allowed(self):
        given = {(Path(file).name, name) for _row_id, files, _order in rows() for file, names in files.items()
                 if file.startswith('src/providers/') for name in names}
        seen = set()
        for path in sorted((SOURCE / 'providers').glob('*.py')):
            for name in tables(path):
                seen.add((path.name, name))
                with self.subTest(file=path.name, table=name):
                    self.assertTrue((path.name, name) in given or (path.name, name) in ALLOWED,
                                    'a table of models with no row on documentation/model-updates.md')
        self.assertIn(('openai_platform.py', 'LIMITS'), seen)
        self.assertEqual(sorted(set(ALLOWED) - seen), [], 'an allowed table that is gone')

    def test_the_tests_and_fixtures_the_rows_name_exist(self):
        for path in sorted(set(re.findall(r'`(tests/[\w/.]+)`', page()))):
            with self.subTest(path=path):
                self.assertTrue((ROOT / path).is_file(), path)


class PageTests(unittest.TestCase):
    def test_the_page_is_linked_from_the_development_page_and_the_index(self):
        for name in ('development.md', 'README.md'):
            with self.subTest(page=name):
                self.assertIn('(model-updates.md)', (DOCS / name).read_text(encoding='utf-8'))

    def test_the_prompt_is_one_block_that_holds_each_rule_s_words(self):
        prompt = re.search(r'^## The prompt\n(.*?)^## ', page(), re.M | re.S)
        assert prompt is not None
        blocks = re.findall(r'^```text\n(.*?)^```$', prompt.group(1), re.M | re.S)
        self.assertEqual(len(blocks), 1)
        text = blocks[0]
        self.assertIn('documentation/model-updates.md', text)
        for words in RULES:
            for word in words:
                with self.subTest(rule=word):
                    self.assertIn(word, text)


if __name__ == '__main__':
    unittest.main()
