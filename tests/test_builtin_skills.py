"""Tureen's own skills as they ship (step 13, WP-297, `src/skills/builtin`): each is read with no warning, is named for
its folder, keeps the bounds its text is written to, has no program among its files, and is named whole in
`src/meson.build`.

**And each is true to the tools.** A skill's text marks what the tools are called, and the mark is held against the
registry of a runtime as it starts (`Tools`), so that a tool renamed or an argument taken away fails here:

- A word in backticks written as an identifier is a tool's name, `list_models`, or a tool with an argument of its input
  schema, `list_models.kind`. The few that are neither are listed below by skill (`OTHERS`).
- A name with an underscore is always in backticks.
- A block marked `json` holds the arguments of one call, of the tool the paragraph before it names last, and fits that
  tool's input schema.
- A path in backticks is a file of the skill, and the body names every file there is beside it.

**And to what Mermaid draws** (WP-398): each example of a diagram is drawn, by the real renderer, and the rules of a type's
page are those of Tureen's hints (`diagrams.hints`)."""
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import jsonschema

from skill_kit import BUILT_IN, BUILT_IN_NAMES as NAMES
from src.agent import skill_list, skill_tools
from src.agent.presets import SKILL_TOOLS
from src.diagrams import hints
from src.diagrams.renderer import Renderer
from src.runtime import Runtime
from src.skills import files, places, reading
from src.tools import finding, handles
from src.tools.registry import ToolSet

ROOT = Path(__file__).resolve().parents[1]
FOLDER = Path(BUILT_IN)
LINES_MOST, CHARACTERS_MOST, DESCRIPTION_MOST = 500, 17500, 300
# Words in backticks that are no tool's: fields of a skill's header, and the folder of the example.
OTHERS = {'tureen-skill-author': {'allowed-tools', 'hooks', 'model', 'context', 'trip-reports'}}
FENCE = re.compile(r'^```(\w*)\n(.*?)^```$', re.MULTILINE | re.DOTALL)
CODE = re.compile(r'`([^`\n]+)`')
IDENTIFIER = re.compile(r'[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*')


def argument(schema: dict, name: str) -> bool:
    """Whether a tool's input schema has the argument `name`."""
    return name in (schema.get('properties') or {})


class Tools:
    """What the skills' texts are held against: every tool's input schema by its name."""

    def __init__(self, schemas: dict):
        self.schemas = schemas

    @classmethod
    def registered(cls) -> 'Tools':
        with tempfile.TemporaryDirectory(prefix='tureen-builtin-skills-') as folder:
            runtime = Runtime(folder, kinds=()).start()
            try:
                registry = runtime.context.tools
                made = {name: registry.get(name).input_schema for name in registry.names()}
            finally:
                runtime.stop()
        # The loop's own, which no registry holds: the search among outside tools and the call of one found, and the tools of skills as a run whose
        # list was cut to names is offered them, which is every one of them.
        value = {'form': skill_list.NAMES, 'skills': []}
        skills = skill_tools.offering(ToolSet([], {}), value, None, None)
        finder = finding.FindTools([])
        return cls({**made, finding.NAME: finder.input_schema, finding.CALL: finding.CallTool(finder).input_schema,
                    **{name: skills.get(name).input_schema for name in skills.names()}})

    def wrong(self, text: str, own: Path, others=frozenset()) -> list:
        """What a text of the skill in the folder `own` says that the tools or its files do not bear out, a line each;
        `others` are the words in backticks that are neither."""
        found = []
        prose, ends = '', 0
        for fence in FENCE.finditer(text):
            before = text[ends:fence.start()]
            prose, ends = prose + before + '\n', fence.end()
            if fence[1] == 'json':
                found += self._call(before.strip().rpartition('\n\n')[2], fence[2])
        prose += text[ends:]
        for word in CODE.findall(prose):
            found += self._word(word, own, others)
        for word in re.findall(r'\b[a-z0-9]+(?:_[a-z0-9]+)+\b', CODE.sub('', prose)):
            found.append(f'{word} is not in backticks')
        return found

    def _word(self, word: str, own: Path, others) -> list:
        if word in others:
            return []
        if '/' in word:
            return [] if (own / word).is_file() else [f'`{word}` is no file of the skill']
        if IDENTIFIER.fullmatch(word):
            tool, _dot, name = word.partition('.')
            if tool not in self.schemas:
                return [f'`{word}`: no tool is named {tool}']
            return [] if not name or argument(self.schemas[tool], name) else \
                [f'`{word}`: {tool} has no argument {name}']
        if handles.HANDLE.fullmatch(word) or word.startswith('{{') and word.endswith('}}'):
            return []
        try:
            return [] if isinstance(json.loads(word), dict) else [f'`{word}` is nothing known']
        except ValueError:
            return [f'`{word}` is nothing known']

    def _call(self, before: str, block: str) -> list:
        named = [word for word in CODE.findall(before) if word in self.schemas]
        if not named:
            return [f'no tool is named before the call {block.strip()[:60]}']
        try:
            arguments = json.loads(block)
            jsonschema.validate(arguments, self.schemas[named[-1]])
        except (ValueError, jsonschema.ValidationError) as exc:
            return [f'a call of {named[-1]} does not fit: {getattr(exc, "message", exc)}']
        lacking = [name for name in arguments if not argument(self.schemas[named[-1]], name)]
        lacking += [name for name in (arguments.get('tools') or ()) if name not in self.schemas]
        return [f'a call of {named[-1]} names {name}, which is not there' for name in lacking]


class FileTests(unittest.TestCase):
    def test_tureen_looks_for_them_there_and_the_suite_nowhere(self):
        self.assertIsNone(places.BUILTIN_FOLDER)
        # A process of no test's own making, as Tureen starts.
        code = 'from src.skills import places; print(places.BUILTIN_FOLDER)'
        made = subprocess.run([sys.executable, '-c', code], cwd=ROOT, capture_output=True, text=True, timeout=60)
        self.assertEqual((made.stdout, made.stderr), (BUILT_IN + '\n', ''))

    def test_these_are_the_built_in_skills_each_read_with_no_warning(self):
        self.assertEqual(sorted(path.name for path in FOLDER.iterdir()), NAMES)
        for name in NAMES:
            with self.subTest(skill=name):
                skill = reading.read_skill(str(FOLDER / name))
                self.assertIsInstance(skill, reading.Skill)
                self.assertEqual(skill.warnings, ())
                self.assertEqual(skill.name, name)
                self.assertTrue(name.startswith('tureen-'))
                header = (FOLDER / name / 'SKILL.md').read_text(encoding='utf-8').split('---\n')[1]
                self.assertEqual(re.findall(r'^([\w-]+):', header, re.MULTILINE), ['name', 'description', 'license'])
                self.assertEqual(skill.license, 'GPL-3.0-or-later')
                self.assertLess(len(skill.description), DESCRIPTION_MOST)
                self.assertNotIn('this skill', skill.description.lower())

    def test_the_licence_is_the_program_s(self):
        metainfo = (ROOT / 'data/io.github.jackrabbithanna.Tureen.metainfo.xml.in').read_text(encoding='utf-8')
        self.assertIn('<project_license>GPL-3.0-or-later</project_license>', metainfo)

    def test_each_text_is_within_its_bounds_and_its_body_names_every_file_beside_it(self):
        for name in NAMES:
            with self.subTest(skill=name):
                text = (FOLDER / name / 'SKILL.md').read_text(encoding='utf-8')
                self.assertLess(len(text.splitlines()), LINES_MOST)
                self.assertLess(len(text), CHARACTERS_MOST)
                beside = {str(path.relative_to(FOLDER / name)) for path in (FOLDER / name).rglob('*')
                          if path.is_file()} - {'SKILL.md'}
                self.assertEqual(beside - set(CODE.findall(FENCE.sub('', text))), set())

    def test_none_has_a_program_among_its_files(self):
        for name in NAMES:
            with self.subTest(skill=name):
                looked = files.look(str(FOLDER / name))
                self.assertFalse(files.has_scripts(looked))
                self.assertTrue(looked.watched)
                self.assertEqual({Path(file.name).suffix for file in looked.files}, {'.md'})

    def test_every_file_is_named_in_the_build_and_no_other(self):
        build = (ROOT / 'src/meson.build').read_text(encoding='utf-8')
        self.assertEqual(sorted(re.findall(r"'(skills/builtin/[^']+)'", build)),
                         sorted(str(path.relative_to(ROOT / 'src')) for path in FOLDER.rglob('*') if path.is_file()))


class ToolTests(unittest.TestCase):
    maxDiff = None  # each line of what is wrong is wanted

    @classmethod
    def setUpClass(cls):
        cls.tools = Tools.registered()

    def all_wrong(self, tools) -> list:
        return [f'{path.relative_to(FOLDER)}: {said}' for name in NAMES
                for path in sorted((FOLDER / name).rglob('*.md'))
                for said in tools.wrong(path.read_text(encoding='utf-8'), FOLDER / name,
                                        OTHERS.get(name, frozenset()))]

    def test_every_tool_and_argument_a_skill_names_is_there(self):
        self.assertEqual(self.all_wrong(self.tools), [])

    def test_the_author_s_skill_names_each_tool_that_reads_a_skill(self):
        text = (FOLDER / 'tureen-skill-author' / 'SKILL.md').read_text(encoding='utf-8')
        for name in SKILL_TOOLS:
            self.assertIn(name, self.tools.schemas)
            self.assertIn(f'`{name}`', text)

    def test_a_tool_renamed_and_an_argument_taken_away_are_found(self):
        schemas = dict(self.tools.schemas)
        schemas['pick_up_agent'] = schemas.pop('wait_agent')
        found = self.all_wrong(Tools(schemas))
        self.assertIn('tureen-sub-agents/SKILL.md: `wait_agent.seconds`: no tool is named wait_agent', found)
        self.assertIn('tureen-sub-agents/SKILL.md: `wait_agent`: no tool is named wait_agent', found)
        schemas = dict(self.tools.schemas)
        schemas['decide'] = {**schemas['decide'], 'properties': {
            key: value for key, value in schemas['decide']['properties'].items() if key != 'state'}}
        self.assertIn('tureen-tools/SKILL.md: `decide.state`: decide has no argument state',
                      self.all_wrong(Tools(schemas)))

    def test_what_is_wrong_is_said(self):
        own = FOLDER / 'tureen-tools'
        for text, said in (('Use read_result.', ['read_result is not in backticks']),
                           ('Read `references/none.md`.', ['`references/none.md` is no file of the skill']),
                           ('`Decide`', ['`Decide` is nothing known']),
                           ('Go:\n\n```json\n{"a": 1}\n```', ['no tool is named before the call {"a": 1}']),
                           ('Call `view_image` with:\n\n```json\n{"image": 1}\n```',
                            ["a call of view_image does not fit: 1 is not of type 'object'"]),
                           ('Call `spawn_agent` with:\n\n```json\n{"task": "Go.", "tools": ["none_such"]}\n```',
                            ['a call of spawn_agent names none_such, which is not there'])):
            with self.subTest(text=text):
                self.assertEqual([line[:len(end)] for line, end in zip(self.tools.wrong(text, own), said)], said)

    def test_the_question_types_told_are_the_tool_s(self):
        text = (FOLDER / 'tureen-tools' / 'references' / 'decisions.md').read_text(encoding='utf-8')
        table = text.split('## The four types')[1].split('\n\n')[1]
        questions = self.tools.schemas['decide']['properties']['questions']['additionalProperties']
        self.assertEqual([row.split()[1] for row in table.splitlines()[2:]], questions['properties']['type']['enum'])


class DiagramTests(unittest.TestCase):
    # The page of each type, and Mermaid's name of it.
    PAGES = {'flowchart': 'flowchart-v2', 'sequence': 'sequence', 'class': 'classDiagram', 'state': 'stateDiagram', 'er': 'er',
             'agentflow': 'agentflow'}

    @classmethod
    def setUpClass(cls):
        cls.renderer = Renderer()
        cls.addClassCleanup(cls.renderer.close)
        folder = FOLDER / 'tureen-diagrams'
        cls.body = (folder / 'SKILL.md').read_text(encoding='utf-8')
        cls.pages = {path.stem: path.read_text(encoding='utf-8') for path in (folder / 'references').iterdir()}

    def examples(self, page):
        return [source for language, source in FENCE.findall(self.pages[page]) if language == 'mermaid']

    def fault(self, source):
        return self.renderer.draw(source, 'light', check=True).get('error')

    def test_each_type_taught_has_its_page_and_every_example_is_drawn(self):
        self.assertEqual(set(self.pages), set(self.PAGES))
        self.assertNotIn('```', self.body)
        for page, kind in self.PAGES.items():
            self.assertTrue(self.examples(page))
            for source in self.examples(page):
                with self.subTest(page=page, source=source[:40]):
                    drawn = self.renderer.draw(source, 'light', check=True)
                    self.assertNotIn('error', drawn)
                    self.assertEqual(drawn['type'], kind)

    def test_the_words_that_cannot_be_ids_are_those_the_hints_know(self):
        for page, kind in self.PAGES.items():
            with self.subTest(page=page):
                line = re.search(r'These words cannot be ids[^:]*: ((?:"\w+"(?:, )?)+)', self.pages[page])
                self.assertIsNotNone(line)
                self.assertEqual(re.findall(r'"(\w+)"', line[1]),
                                 sorted({word for place in hints.PLACES[kind] for word in place.words.split()}, key=str.lower))

    def test_the_rule_on_semicolons_is_the_hint_s_and_stands_with_its_own_types(self):
        self.assertEqual([page for page in sorted(self.pages) if 'semicolon' in self.pages[page]], ['sequence', 'state'])
        self.assertNotIn('semicolon', self.body)
        for said in ('ends the statement', 'a comma', '#59;'):
            self.assertIn(said, self.pages['sequence'])
            self.assertIn(said, hints.SEMICOLON)
        source, = self.examples('sequence')
        line = next(number for number, text in enumerate(source.split('\n'), 1) if 'Approved,' in text)
        self.assertEqual(self.fault(source.replace('Approved,', 'Approved;'))['hint'], hints.SEMICOLON.format(line=line))
        self.assertIsNone(self.fault(source.replace('Approved,', 'Approved#59;')))

    def test_what_the_pages_call_a_fault_is_one(self):
        for page, before, after in (
                ('flowchart', '["Order more (by mail)"]', '[Order more (by mail)]'),
                ('flowchart', '-- no -->', '-->|no (none)|'), ('flowchart', '[Pack it]', '[Pack "it"]'),
                ('sequence', 'S-)P: Send', 'P-->>-S: Send'), ('class', 'int count', 'dict count = {}'),
                ('state', 'Packing', 'being-packed'), ('er', ' : places', ''), ('er', ' : places', ' : belongs to'),
                ('er', 'int id PK', "enum('a') id"), ('agentflow', 'shape: tool', 'shape: agent'),
                ('agentflow', '["Sum it up"]', '[Sum (it) up]'), ('agentflow', 'refdoc }\nend', 'refdoc }')):
            source = self.examples(page)[0]
            with self.subTest(page=page, after=after):
                self.assertIn(before, source)
                self.assertEqual((self.fault(source.replace(before, after)) or {}).get('reason'), 'syntax')


if __name__ == '__main__':
    unittest.main()
