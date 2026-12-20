"""The pages for users that step 11 changed (WP-274), read against the source: the Agents tab's pages, its fold, its
instructions, one kind of agent and saved agents in `documentation/agents.md`; a run in a folder in `os-agent.md`; a
recipe that works in a folder in `recipes.md`; `tureen agents` and `tureen run --agent` in `command-line.md`; and what
the other pages said of the New Agent as a kind.

What the pages quote in bold for what step 11 built is a msgid of the template, or an instance of one
(`test_step9_documentation.Words`). No page names New Conductor or its key, and "Conductor" is said only of a session
an earlier version kept. The key the pages give New Agent is the application's (`src/main.py`, read as text, since it
loads GTK). Every `tureen agents` and `tureen run --agent` the pages give is the parser's, with its options; the sizes
and the name's length the saved agents' section gives are the source's; the desktop's actions the pages list are the
desktop file's; and the index links the saved agents' section.

Headless: no `gi`. Nothing is started and nothing is written."""
import re
import shlex
import unittest

from src import export
from src.agent import recipe, saved
from src.cli import main as cli
from src.cli import run as cli_run
from test_step9_documentation import (BLOCK, DOCS, ROOT, SPAN, Words, anchors, command_lines, options, page, prose,
                                      reached, section, subcommands)

# The words each page quotes in bold from the app, for what step 11 built.
QUOTED = {
    'agents.md': (
        'New Agent', 'Agent', 'Toggle Bottom Panel', 'Server', 'Model', 'Thinking', 'More Actions', 'Save as Agent…',
        'Discard Draft', 'Save Run as Recipe…', 'Save Task as Recipe…', 'Revert All…',
        'Describe the task for the orchestrator.', 'Run', 'Stop',
        'Folders', 'Tools', 'Sub-agents', 'Models', 'Asking', 'Instructions',
        'Working Folder', 'No folder chosen', 'Choose Folder…', 'Further Folders', 'Add Folder…', 'Workspace Files',
        'Search tools', 'Files and Commands', 'Tools: 16/17', 'Plan', 'Recipes sub-agents may run',
        'Roles', 'Allowed Models', 'Only These Models', 'This session may use only the models chosen here.',
        'Add Model', 'Every model', 'Maximum reply length (tokens)',
        'A file tool is on, so the run needs a working folder. Choose one on the Folders page, or switch off Files '
        'and Commands on the Tools page.',
        'No folder is granted to the agent yet. Grant one with Choose Folder… on the Folders page, or switch off '
        'Files and Commands on the Tools page.',
        'Left empty, Tureen’s default instructions for an agent are used.', 'Start from the Default',
        'Name', 'Description', 'Agent saved',
        'The agent’s model, …, is not here, so the model chosen stays.',
        'Left out, as no saved prompt recipe has its name: ….',
        'This tab’s settings differ from the saved agent’s.', 'Save Changes to “…”',
        '“…” has changed since this tab took its settings.', 'Use Its New Settings',
        '“…” was deleted. This tab keeps the settings it took from it.',
        'Agents', 'Agent actions', 'Rename…', 'Rename Agent', 'Duplicate', '… (Copy)', 'Export…', 'Delete…',
        'Permanently delete the agent “…”? Sessions made from it keep their settings.',
        'Saved Agents', 'Import…', 'Import Recipe…', 'Import Agent…', 'Import Agent', 'Import', 'Agent imported',
        'name: Agent is the built-in agent’s name. Choose another.', 'target: names a host that does not exist.'),
    'os-agent.md': (
        'Files and Commands', 'Folders',
        'No folder is granted to the agent yet, so this recipe, which works in a folder, cannot run.',
        'Choose a working folder: this recipe works in one of the granted folders.', 'Save Task as Recipe…'),
    'recipes.md': ('New Agent', 'Files and Commands', 'Tools', 'Sub-agents', 'Recipes sub-agents may run',
                   'It works in a folder, and runs only where a working folder is chosen.', 'Import…',
                   'Import Recipe…'),
    'command-line.md': (
        'Save as Agent…', 'There is no agent named …. tureen agents list gives the agents.',
        '… is not one of the agent’s tools: with --agent, --tools can only narrow them.',
        'Without --folder, the agent’s tools for files and commands are left out: …',
        'Left out, as there is no tool by its name here: …',
        'Left out, as no saved prompt recipe has its name: ….',
        '--max-turns can only lower the limit of turns, which is … for this agent.',
        'No agent is saved. tureen agents import FILE adds one.', 'Nothing was imported.', 'Imported ….',
        '… can be imported. Nothing was kept.', 'Delete the agent “…”? This cannot be undone.',
        'Nothing was deleted.', 'New Agent'),
    'mcp-client.md': ('Tools', '2 of 9 chosen', 'Search tools'),
}
# Where a page may still say "Conductor": of a session or a draft an earlier version kept, which schema 37 marked.
CONDUCTOR = {'agents.md': ('A session of the kind that was called Conductor',)}
# What step 11 took away, which no page may name.
GONE = ('New Conductor', 'Ctrl+Shift+C', 'new-conductor', '#a-new-agent-run', '#a-recipe-for-the-new-agent',
        'recipe for the New Agent', 'New Agent run', 'New Agent’s', "New Agent's")
# The names of a key's modifiers in GTK's accelerators, as the pages write them.
MODIFIERS = {'control': 'Ctrl', 'primary': 'Ctrl', 'shift': 'Shift', 'alt': 'Alt', 'super': 'Super'}
DESKTOP = ROOT / 'data' / 'io.github.jackrabbithanna.Tureen.desktop.in'


def pages() -> list:
    return sorted(path.name for path in DOCS.glob('*.md'))


def key_words(action: str) -> str:
    """The key `src/main.py` binds to the window's `action`, as the pages write a key: `Ctrl+Shift+A`."""
    found = re.search(rf"set_accels_for_action\('{re.escape(action)}', \['([^']+)'\]\)",
                      (ROOT / 'src' / 'main.py').read_text(encoding='utf-8'))
    assert found is not None, action
    accel = found.group(1)
    key = re.sub(r'<\w+>', '', accel)
    return '+'.join([*(MODIFIERS[name.lower()] for name in re.findall(r'<(\w+)>', accel)),
                     key.upper() if len(key) == 1 else key])


def desktop_actions() -> list:
    """The desktop file's actions, in its order: (id, name)."""
    text = DESKTOP.read_text(encoding='utf-8')
    ids = re.search(r'^Actions=(.*)$', text, re.M).group(1).strip(';').split(';')  # type: ignore[union-attr]
    return [(each, re.search(rf'^\[Desktop Action {re.escape(each)}\]\nName=(.*)$', text, re.M).group(1))  # type: ignore[union-attr]
            for each in ids]


def spoken(name: str) -> list:
    """Each `tureen …` a page's text names in a span, as words, `tureen` left out."""
    made = []
    for span in SPAN.findall(BLOCK.sub('', page(name))):
        try:
            made.append(shlex.split(span)[1:])
        except ValueError:
            made.append(span.split()[1:])
    return made


def agent_commands(name: str) -> tuple:
    """(The spans, the lines of `sh` blocks) of a page that give `tureen agents` or `tureen run --agent`."""
    wanted = lambda words: bool(words) and (words[0] == 'agents' or words[0] == 'run' and '--agent' in words)  # noqa: E731
    return ([words for words in spoken(name) if wanted(words)],
            [line for line in command_lines(name) if wanted(shlex.split(line)[1:])])


def bold_after(text: str, opening: str) -> list:
    """The bold names of the sentence of `text` that begins with `opening`, in order."""
    found = re.search(re.escape(opening) + r'(.*?\.)(?: |\n|$)', text, re.S)
    assert found is not None, opening
    return re.findall(r'\*\*(.+?)\*\*', found.group(1))


class WordsTests(unittest.TestCase):
    def setUp(self):
        self.words = Words()

    def test_the_words_each_page_quotes_from_the_app_are_its_own(self):
        for name, quoted in QUOTED.items():
            text = page(name)
            for words in quoted:
                with self.subTest(page=name, words=words):
                    self.assertIn(f'**{words}**', text)
                    self.assertTrue(self.words.source(words), words)

    def test_the_command_line_quotes_the_run_s_words_for_a_file_tool_without_a_folder(self):
        self.assertIn(f'**{cli_run.file_tool_words()}**', page('command-line.md'))

    def test_no_page_names_the_conductor_but_of_a_session_an_earlier_version_kept(self):
        for name in pages():
            text = page(name)
            for words in GONE:
                with self.subTest(page=name, gone=words):
                    self.assertNotIn(words, text)
            said = [line for line in text.splitlines() if re.search(r'\bConductor', line)]
            allowed = CONDUCTOR.get(name, ())
            with self.subTest(page=name):
                self.assertEqual(len(said), len(allowed), said)
                for line, words in zip(said, allowed):
                    self.assertIn(words, line)
                    self.assertIn('earlier version', line)

    def test_the_key_the_pages_give_new_agent_is_the_application_s(self):
        key = key_words('win.new_agent')
        given = [(name, found) for name in pages()
                 for found in re.findall(r'\*\*New Agent\*\* \((Ctrl[^,)]*)', page(name))]
        self.assertTrue(given)
        self.assertIn('agents.md', [name for name, _found in given])
        for name, found in given:
            with self.subTest(page=name):
                self.assertEqual(found, key)


class CommandTests(unittest.TestCase):
    def test_every_tureen_agents_and_run_with_an_agent_the_pages_give_is_the_parser_s(self):
        root = subcommands(cli.parser('0.0-test'))
        self.assertIn('agents', root)
        named = set()
        for name in pages():
            spans, lines = agent_commands(name)
            for words in spans:
                with self.subTest(page=name, span=' '.join(words)):
                    parser, path = reached(words)
                    self.assertEqual(path, words[:len(path)])
                    self.assertEqual(path[0], words[0])
                    named.add(' '.join(path))
                    for word in words[len(path):]:
                        if re.match(r'--?[a-z]', word):
                            self.assertIn(word.split('=')[0], options(parser))
            for line in lines:
                with self.subTest(page=name, line=line):
                    words = shlex.split(line)[1:]
                    named.add(' '.join(reached(words)[1]))
                    try:
                        cli.parser('0.0-test').parse_args(words)
                    except cli.Stop as stop:
                        self.fail(f'{line}: status {stop.status}')
        # Each of the agents' commands, and a run from an agent, is given somewhere.
        agents, _path = reached(['agents'])
        self.assertLessEqual({f'agents {each}' for each in subcommands(agents)} | {'run'}, named)

    def test_the_options_the_agents_section_and_a_saved_agent_s_run_give_are_the_commands(self):
        agents, _path = reached(['agents'])
        given = set(re.findall(r'`(--?[a-z][a-z-]*)', section('command-line.md', 'agents')))
        self.assertLessEqual({'--dry-run', '--json', '-o', '--yes-delete', '--agent'}, given)
        known = set().union(*(options(each) for each in subcommands(agents).values())) | {'--agent'}
        self.assertLessEqual(given, known)
        run, _path = reached(['run'])
        self.assertIn('--agent', options(run))
        text = prose('command-line.md')
        part = text[text.index("**A saved agent's run.**"):]
        part = part[:part.index('**Output.**')]
        for word in set(re.findall(r'(?<![\w-])(--[a-z][a-z-]*)', part)):
            with self.subTest(option=word):
                self.assertIn(word, options(run))
        # The agents' commands are in the table of commands, each by its name.
        table = section('command-line.md', 'Commands')
        row = next(line for line in table.splitlines() if line.startswith('| `tureen agents'))
        self.assertEqual(sorted(re.findall(r'`(?:tureen agents )?(\w+)(?: [A-Z]+)?`', row.split('|')[1])),
                         sorted(subcommands(agents)))


class SourceTests(unittest.TestCase):
    def test_the_saved_agents_sizes_and_name_are_the_source_s(self):
        said = section('agents.md', 'Saved agents')
        self.assertIn(f'larger than {export.READ_TIMES * recipe.MOST_BYTES // 1024} KiB is refused in words', said)
        self.assertIn(f'a document larger than {recipe.MOST_BYTES // 1024} KiB', said)
        self.assertIn(f'longer than {recipe.MOST_NAME} characters', said)
        self.assertIn(f'**{saved.BUILT_IN}**', said)
        # A saved agent holds no folder and no task, as the page says.
        self.assertIn('It holds no folder and no task.', said)
        self.assertFalse({'folder', 'allowedFolders', 'task', 'prompt', 'preset'} & set(saved.FIELDS))

    def test_the_desktop_s_actions_the_pages_list_are_the_desktop_file_s(self):
        actions = desktop_actions()
        names = [name for _each, name in actions]
        self.assertEqual(bold_after(page('agents.md'), "Right-clicking Tureen's icon offers "), names)
        listed = bold_after(page('command-line.md'), "Right-clicking Tureen's icon in the dock or the app grid offers ")
        self.assertEqual(listed + ['Quick Ask'], names)
        said = re.search(r"They are the application's actions (.*?), which", page('command-line.md'))
        self.assertIsNotNone(said)
        self.assertEqual(re.findall(r'`([a-z-]+)`', said.group(1)),  # type: ignore[union-attr]
                         [each for each, _name in actions if each != 'quick-ask'])


class LinkTests(unittest.TestCase):
    def test_the_index_and_the_pages_link_the_saved_agents_section(self):
        self.assertIn('saved-agents', anchors(DOCS / 'agents.md'))
        self.assertIn('agents', anchors(DOCS / 'command-line.md'))
        self.assertIn('a-run-in-a-folder', anchors(DOCS / 'os-agent.md'))
        self.assertIn('a-recipe-that-works-in-a-folder', anchors(DOCS / 'recipes.md'))
        self.assertIn('(agents.md#saved-agents)', page('README.md'))
        self.assertIn('(agents.md#export-and-import)', page('recipes.md'))
        self.assertIn('(command-line.md#agents)', page('agents.md'))


if __name__ == '__main__':
    unittest.main()
