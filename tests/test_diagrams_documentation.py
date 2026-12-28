"""The user's page on diagrams (`documentation/diagrams.md`, step 20, WP-400, WP-403) and what other pages say of them, held to
the source: the page's own diagram is drawn by the commands the pages give, and what they show is what is printed; the command's
options, statuses and the bounds are the source's, those of named diagrams and of an agent's or a run's drawing among them; the words quoted from the app are its own; the files `development.md`
names are there; every link reaches a heading. Needs JavaScriptCore; no picture's file is made."""
import os
import re
import shlex
import unittest

from src import diagram_store
from src.agent import diagram_faults, draw_diagram, presets
from src.agent.saved import SMALL
from src.cli import statuses
from src.diagrams import agentflow, raster, renderer, settings
from src.markdown_syntax import named_blocks
from src.tools import diagram, os_write
from test_cli_commands import Case, setUpModule, tearDownModule  # noqa: F401  (the commands' folders)
from test_step9_documentation import (BLOCK, BOLD, DOCS, LINK, ROOT, Words, anchors, blocks, options, prose, reached,
                                      section, table)

NAME = 'diagrams.md'
COMMANDS = 'command-line.md'
MIB = 1024 * 1024


class CommandTests(Case):
    def written(self) -> str:
        """The page's own diagram."""
        source, = blocks(NAME, 'mermaid')
        return source

    def ran(self, line: str) -> tuple:
        """A line of a page run in a folder that holds its `login.mmd`, and `broken.mmd`, which lacks a bracket."""
        source = self.written()
        for name, text in (('login.mmd', source), ('broken.mmd', source.replace('form[Sign in]', 'form[Sign in'))):
            with open(os.path.join(self.base, name), 'w', encoding='utf-8') as out:
                out.write(text)
        before = os.getcwd()
        os.chdir(self.base)
        try:
            return self.tureen(*shlex.split(line)[1:])
        finally:
            os.chdir(before)

    def test_the_page_s_diagram_is_printed_as_it_shows(self):
        line, = blocks(NAME, 'sh')
        shown, = blocks(NAME, 'text')
        self.assertEqual(self.ran(line), (statuses.OK, shown, ''))

    def test_the_command_line_s_examples_run_and_say_what_is_shown(self):
        said = section(COMMANDS, 'diagram')
        found = [(language, text) for language, _role, text in BLOCK.findall(said)]
        self.assertEqual([language for language, _text in found], ['sh', 'sh', 'text'])
        for line in found[0][1].splitlines():
            with self.subTest(line=line):
                self.assertEqual(self.ran(line)[::2], (statuses.OK, ''))
        self.assertEqual(self.ran(found[1][1]), (statuses.FAILED, '', found[2][1]))


class SourceTests(unittest.TestCase):
    def test_the_command_s_options_and_statuses_are_the_parser_s_and_the_source_s(self):
        said = section(COMMANDS, 'diagram')
        parser, path = reached(['diagram'])
        self.assertEqual(path, ['diagram'])
        named = set(re.findall(r'^- \*\*`(--?[a-z]+)', said, re.M))
        self.assertEqual(named, options(parser) - {'-h', '--help', '--output'})
        self.assertEqual([int(row[0]) for row in table(said)],
                         [statuses.OK, statuses.FAILED, statuses.USAGE, statuses.LIMIT, statuses.NO_SERVICE])
        self.assertIn(f'more than {settings.SOURCE_LIMIT:,} characters', said)
        for word in set(re.findall(r'`(-[a-z-]+)`', section(NAME, 'The command'))):
            self.assertIn(word, options(parser))

    def test_the_bounds_are_the_source_s(self):
        said = section(NAME, 'Limits')
        for words in (f'at most {settings.SOURCE_LIMIT:,} characters', f'at most {settings.SVG_LIMIT // MIB} MiB',
                      f'at most {renderer.DRAW_SECONDS:g} seconds', f'more than {renderer.MEMORY_LIMIT // MIB} MiB',
                      f'after {renderer.IDLE_SECONDS:g} seconds', f'the last {renderer.KEPT_COUNT} diagrams'):
            with self.subTest(words=words):
                self.assertIn(words, said)
        saved = section(NAME, 'Saving a diagram')
        self.assertIn(f'longer than {raster.LONGEST_SIDE:,} pixels', saved)
        self.assertIn(f'at most {raster.PNG_PIXELS // 1_000_000} million pixels', saved)
        self.assertEqual(raster.PNG_SCALE, 2, 'the page says twice')
        self.assertEqual(section(NAME, 'Diagrams in a plan').count(f'{diagram_faults.MOST} at most'), 2)
        self.assertIn(f'at most {diagram.LONGEST:,} pixels on its longer side, and is drawn smaller where it would be over '
                      f'{diagram.MOST_BYTES // MIB} MiB', section('mcp-server.md', 'The tools'))

    def test_the_tools_are_named_as_they_are(self):
        self.assertIn(f'`{diagram.NAME}`', section(NAME, "A program that uses Tureen's MCP server"))
        self.assertIn(f'(`{os_write.ExportDiagram.name}`)', section(NAME, "Diagrams in a project's files"))

    def test_a_named_diagram_s_tool_block_and_bounds_are_the_source_s(self):
        said = section(NAME, 'Named diagrams')
        self.assertIn(f'**{draw_diagram.DrawDiagram().title}** (`{draw_diagram.NAME}`)', said)
        for name in ('agents.md', 'planning.md', 'tool-calling.md'):
            self.assertIn(f'**{draw_diagram.DrawDiagram().title}** (`{draw_diagram.NAME}`)', prose(name))
        self.assertEqual(presets.with_document([presets.PLAN]), [presets.PLAN, presets.WRITE_PLAN, presets.DRAW_DIAGRAM],
                         'the page says one switch and three tools')
        self.assertNotIn(presets.PLAN, SMALL['tools'], 'the page says Small Model starts with the switch off')
        name, = blocks(NAME, 'diagram')
        self.assertEqual([block.source for block in named_blocks(f'```diagram\n{name}```')], [name.strip()])
        self.assertTrue(draw_diagram.is_name(name.strip()))
        self.assertIn(f'`{name.strip()}`', said)
        kept = section(NAME, 'How many are kept')
        most = diagram_store.MOST_VERSIONS
        for words in (f'the newest {most} of each', f'when the {most + 1}st is written',
                      f'at most {diagram_store.MOST_DIAGRAMS} in a session',
                      f'at most {diagram_store.MOST_CHARACTERS:,} characters and {diagram_store.MOST_BYTES // 1024} KiB',
                      f'at most {draw_diagram.NAME_MOST} characters long', f'cut at {draw_diagram.TITLE_CHARS}.'):
            with self.subTest(words=words):
                self.assertIn(words, kept)

    def test_the_bounds_of_an_agent_s_and_a_run_s_drawing_are_the_source_s(self):
        said = section(NAME, 'A diagram of an agent or a run')
        for words in (f'more than {agentflow.WHOLE} sub-agents',
                      f'At most {agentflow.TOOLS} tools are shown, {agentflow.CHILD_TOOLS} for a sub-agent, and at most '
                      f'{agentflow.CHILDREN} sub-agents', f'longer than {agentflow.LABEL} characters'):
            with self.subTest(words=words):
                self.assertIn(words, said)

    def test_a_saved_agent_s_menu_is_listed_as_it_is(self):
        source = (ROOT / 'src/widgets/agent_list.py').read_text(encoding='utf-8')
        entries = re.findall(r"\(_\('([^']+)'\), 'agent_\w+'\)", source)
        self.assertIn('Show as Diagram', entries)
        self.assertEqual(re.findall(r'^- \*\*([^*]+)\*\*', section('agents.md', 'In the sidebar'), re.M), entries)

    def test_the_words_quoted_are_the_app_s(self):
        """A bold span that begins a paragraph or an item is the page's own emphasis where it ends in a mark; every other
        is the app's."""
        words, own = Words(), set(re.findall(r'^(?:- )?\*\*([^*]+[.,:])\*\*', prose(NAME), re.M))
        self.assertIn('{0}%', words.ids)
        quoted = set(BOLD.findall(prose(NAME))) - own - {'100%'}
        self.assertGreater(len(quoted), 20)
        for each in sorted(quoted):
            with self.subTest(words=each):
                self.assertTrue(words.source(each), each)

    def test_the_kinds_are_those_the_skill_has_a_page_for(self):
        pages = {path.stem for path in (ROOT / 'src/skills/builtin/tureen-diagrams/references').glob('*.md')}
        self.assertEqual({row[0].lower() for row in table(section(NAME, 'The kinds of diagram'))}, pages)


class DevelopmentTests(unittest.TestCase):
    def test_the_files_and_names_of_an_update_are_there(self):
        said = section('development.md', 'Updating Mermaid')
        named = {name for row in table(said) for name in re.findall(r'`([^`]+)`', row[0])}
        kept = {path.name for path in (ROOT / 'src/diagrams/mermaid').iterdir() if path.is_file()}
        self.assertEqual(named, kept)
        for path in re.findall(r'`((?:src|tools|tests)/[\w./]+)`', said):
            self.assertTrue((ROOT / path).exists(), path)
        for name in re.findall(r'`(test_\w+\.py)`', said):
            self.assertTrue((ROOT / 'tests' / name).exists(), name)
        self.assertIn('`SECURE`', said)
        self.assertTrue(settings.SECURE)


class LinkTests(unittest.TestCase):
    def test_every_link_of_the_page_and_to_it_reaches_a_heading_and_the_indexes_list_it(self):
        linking = set()
        for path in (*sorted(DOCS.glob('*.md')), ROOT / 'README.md'):
            for target in LINK.findall(BLOCK.sub('', path.read_text(encoding='utf-8'))):
                where, _hash, anchor = target.partition('#')
                if re.match(r'[a-z]+:', target) or path.name != NAME and not where.endswith(NAME):
                    continue
                with self.subTest(page=path.name, link=target):
                    found = (path.parent / where).resolve() if where else path
                    self.assertTrue(found.exists(), found)
                    if anchor:
                        self.assertIn(anchor, anchors(found))
                if where.endswith(NAME):
                    linking.add(path.relative_to(ROOT).as_posix())
        self.assertLessEqual({'README.md', 'documentation/README.md', 'documentation/chats.md', 'documentation/agents.md',
                              'documentation/planning.md', 'documentation/skills.md', 'documentation/os-agent.md',
                              'documentation/command-line.md', 'documentation/mcp-server.md',
                              'documentation/development.md', 'documentation/tool-calling.md',
                              'documentation/data-and-upgrades.md'}, linking)


if __name__ == '__main__':
    unittest.main()
