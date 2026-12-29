"""The pages for users that step 11 changed (WP-274), read against the source: the Agents tab, its side pane's panels in
their order (step 22, WP-416), its fold, its instructions, one kind of agent and saved agents in
`documentation/agents.md`; a run in a folder in `os-agent.md`; a recipe that works in a folder in `recipes.md`;
`tureen agents` and `tureen run --agent` in `command-line.md`; and what the other pages said of the New Agent as a kind. And what step 12 added to `agents.md` (WP-281): `list_models`'s
parameters and Read Stored Result in its tools, the two settings of what a model reads of a tool's result in its
limits, with each limit's label and default, and its table of that figure by context, held to the source's names,
schema and function. The Plan panel's words, which WP-283 put here, moved with the plan to `planning.md` (WP-288) and are
held by `test_planning_documentation`.

What the pages quote in bold for what step 11 built is a msgid of the template, or an instance of one
(`test_step9_documentation.Words`). The key the pages give New Agent is the application's (`src/main.py`, read as
text, since it loads GTK). Every `tureen agents` and `tureen run --agent` the pages give is the parser's, with its options; the sizes
and the name's length the saved agents' section gives are the source's; the desktop's actions the pages list are the
desktop file's; and the index links the saved agents' section.

What the pages say of the connection a run on a ChatGPT plan keeps open (WP-408) has the figures, the log's line and the
link of `src/chatgpt_lines.py` and `src/providers/sockets.py`.

Headless: no GTK. Nothing is started and nothing is written."""
import re
import shlex
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from src import chatgpt_lines, chatgpt_reasons, export
from src.agent import context as contexts
from src.agent import recipe, saved
from src.cli import main as cli
from src.cli import run as cli_run
from src.import_words import thinking_labels
from src.providers import openai_platform, sockets
from src.settings_policy import CHAT_TOOL_ROUNDS, MAX_TOOL_CALLS, MAX_TURNS
from src.settings_registry import (CHAT_AUTOCOMPACT, DEFAULT_ASSUMED_CONTEXT, LIMIT_KEYS, MAX_RESULT, RESULT_SHARE,
                                   default_registry)
from src.tools import tureen
from src.tools.types import READ_RESULT
from test_step9_documentation import (BLOCK, DOCS, ROOT, SPAN, Words, anchors, command_lines, options, page, prose,
                                      reached, section, subcommands)

# The words each page quotes in bold from the app, for what step 11 built.
QUOTED = {
    'agents.md': (
        'Undo', 'Rebuild from the full history', 'Model for Compact',
        'This compact was undone: the model is sent the earlier work again.', 'New Agent', 'Agent', 'Toggle Bottom Panel', 'Server', 'Model', 'Thinking', 'More Actions', 'Save as Agent…',
        'Discard Draft', 'Save Run as Recipe…', 'Save Task as Recipe…', 'Revert All…',
        'Describe the task for the orchestrator.', 'Run', 'Stop',
        'Tools', 'Sub-agents', 'Skills', 'Model Chooses', 'Always Loaded', 'Search skills', 'Models', 'Asking', 'Instructions',
        'Working Folder', 'No folder chosen', 'Choose Folder…', 'Further Folders', 'Add Folder…', 'Workspace Files',
        'Search tools', 'Files and Commands', 'Plan', 'Recipes sub-agents may run',
        'Roles', 'Allowed Models', 'Only These Models', 'This session may use only the models chosen here.',
        'Add Model', 'Every model', 'Maximum reply length (tokens)',
        'A file tool is on, so the run needs a working folder. Choose one under the task, or switch off Files '
        'and Commands under Tools in the side pane.',
        'No folder is granted to the agent yet. Grant one with Choose Folder… under the task, or switch off '
        'Files and Commands under Tools in the side pane.', 'Show Tools', 'Show Plan', 'Show Models', 'Show Asking', 'Show Limits',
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
        'name: Agent is a built-in agent’s name. Choose another.', 'target: names a host that does not exist.',
        'Read Stored Result', 'Tool result share of the context (%)', 'Maximum tool result (tokens)',
        'The call named the model “…”, which … lists as ….',
        'The call named the model “…”. … is the only model of … this run may use with that in its name.',
        'Plan tool', 'Plan first'),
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
        'Nothing was deleted.', 'New Agent', 'There is too little earlier work to compact.',
        'A run is under way: the compact is made before its next request.'),
    'chats.md': ('Undo', 'Rebuild from the full history', 'Earlier messages compacted',
                 'This takes about 3 requests to the model.', 'Let the host search the web', 'Fetch Web Page',
                 'Allowed earlier in this chat, so it was not asked again.',
                 'Allow … to search the web as the model answers, in this chat? The host charges for each search beside '
                 'the tokens.'),
    'mcp-client.md': ('Tools', '2 of 9 chosen', 'Search tools'),
}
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


def tables(text: str) -> list:
    """Each table of `text`, in order: its rows, each a list of its cells, the header and rule left out."""
    made, rows = [], []
    for line in [*text.splitlines(), '']:
        if line.startswith('|'):
            rows.append(line)
        elif rows:
            made.append([[cell.strip() for cell in row.strip().strip('|').split('|')] for row in rows[2:]])
            rows = []
    return made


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

    def test_the_web_on_by_default_its_tools_and_what_it_costs(self):
        """WP-379: the tools a page names are the source's, and the figures of the pages are one another's."""
        self.assertIn('`web_search`', section('agents.md', 'Web search by the host'))
        self.assertIn('`web_search`', section('command-line.md', 'run'))
        self.assertIn('**Fetch Web Page**', section('chats.md', 'Web search by the host'))
        openai = section('hosts-and-providers.md', 'OpenAI')
        self.assertIn('about 4,400 tokens on a model that reasons', openai)
        prices = {int(price) for price in re.findall(r'\$(\d+) per 1,000', page('hosts-and-providers.md'))}
        for name in ('agents.md', 'chats.md'):
            with self.subTest(page=name):
                said = section(name, 'Web search by the host')
                self.assertIn('about 4,400 tokens', said)
                self.assertIn('(hosts-and-providers.md#openai)', said)
                self.assertIn(f'${min(prices)} to ${max(prices)} per 1,000 searches', said)
                self.assertIn('**Network access**', said)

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
        for name in saved.BUILT_INS:
            self.assertIn(f'**{name}**', said)
        # A saved agent holds no folder and no task, as the page says.
        self.assertIn('It holds no folder and no task.', said)
        self.assertFalse({'folder', 'allowedFolders', 'task', 'prompt', 'preset'} & set(saved.FIELDS))

    def test_thinking_s_choices_are_the_list_s_and_a_lost_one_goes_back(self):
        said = section('agents.md', 'Thinking')
        listed = said.split('of these:')[1].split('The list is not shown')[0]
        self.assertEqual(re.findall(r'\*\*([^*]+)\*\*', listed), thinking_labels())
        self.assertIn('sets the choice back to **Model default**, and says so', said)
        self.assertIn('a-reply-cut-off-at-its-length-limit', anchors(DOCS / 'agents.md'))
        self.assertIn('No option of `run` sets a level', section('command-line.md', 'run'))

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


class SidePaneTests(unittest.TestCase):
    """The side pane of an agent's tab (step 22), by `agent_view.py` and `main.py`, read as text, as they load GTK."""

    def test_the_table_has_the_panels_of_the_source_in_their_order_and_the_key_is_the_application_s(self):
        source = (ROOT / 'src' / 'widgets' / 'agent_view.py').read_text(encoding='utf-8')
        found = re.search(r'\n( +)self\.side = SidePane\(.*?\n\1self\.append\(self\.side\)', source, re.S)
        assert found is not None
        # Each panel's title where it is added, and those of the session's own, added in a loop.
        titles = re.findall(r"(?:add_panel\('\w+', |\('\w+', )(?:_\(|pgettext\('window', )'([^']+)'\)", found.group(0))
        self.assertEqual(len(titles), 10)
        said = section('agents.md', 'The side pane')
        rows = tables(said)[0]
        self.assertEqual([row[0] for row in rows], [f'**{title}**' for title in titles])
        for row in rows:
            with self.subTest(panel=row[0]):
                self.assertRegex(row[2], r'\]\([^)]+\)')
        self.assertIn(f'**{key_words("win.toggle_side_pane")}** closes it too', said)
        self.assertIn(f'**{key_words("win.toggle_side_pane")}** toggles the pane', section('chats.md', 'Navigation'))


class ResultTests(unittest.TestCase):
    """What step 12 added to `agents.md`, by the source's own names (WP-281)."""

    def test_the_tools_name_read_stored_result_and_list_models_parameters_as_the_source_does(self):
        said = section('agents.md', 'Tools')
        rows = {row[1].strip('`'): row[0] for row in tables(said)[0]}
        self.assertEqual(rows[READ_RESULT], f'**{tureen.ReadResult().title}**')
        self.assertEqual(rows[tureen.ListModels.name], f'**{tureen.ListModels(None, None).title}**')
        properties = tureen.ListModels.input_schema['properties']
        for name in ('host', 'query', 'limit'):
            with self.subTest(parameter=name):
                self.assertIn(name, properties)
                self.assertIn(f'`{name}`', said)
        self.assertEqual(properties['limit']['maximum'], tureen.LIMIT_MOST)
        self.assertIn(f'at most {tureen.LIMIT_MOST}', said)
        self.assertIn(f'`{READ_RESULT}`', said)

    def test_the_limits_table_names_each_limit_by_its_label_and_default(self):
        registry = default_registry()
        rows = tables(section('agents.md', 'Limits'))[0]
        keys = []
        for row in rows:
            found = re.fullmatch(r'\*\*(.+)\*\* \(`([a-z_.]+)`\)', row[0])
            self.assertIsNotNone(found, row)
            label, key = found.groups()  # type: ignore[union-attr]
            descriptor = registry.get(key)
            default = descriptor.default
            with self.subTest(key=key):
                self.assertEqual(label, descriptor.label())
                self.assertEqual(row[1], 'On' if default is True else (descriptor.empty() if descriptor.empty else 'None') if default is None
                                 else f'{default:,}')
            keys.append(key)
        self.assertLessEqual({RESULT_SHARE, MAX_RESULT}, set(keys))
        # Every limit an agent's run has; a chat's rounds and its Autocompact are a chat's.
        self.assertEqual(set(keys), set(LIMIT_KEYS) - {CHAT_TOOL_ROUNDS, CHAT_AUTOCOMPACT})
        said = section('agents.md', 'Limits')
        self.assertIn(f'Empty is automatic: {contexts.AUTO_SHARE:g}, an eighth', said)
        self.assertEqual(contexts.AUTO_SHARE, 100 / 8)
        self.assertIn(f'Empty is automatic: {contexts.AUTO_RESULT:,} |', said)
        self.assertIn(f'at least {registry.get(MAX_RESULT).minimum:g}', said)

    def test_the_other_pages_give_the_defaults_of_the_limits(self):
        """WP-327: a chat's rounds, a command's turns, and what an upgrade changes of a limit never set."""
        registry = default_registry()
        at_once, rounds = (registry.get(key).default for key in ('limits.parallel_tool_calls', CHAT_TOOL_ROUNDS))
        # The window has no limit of these two (WP-410): the numbers are a terminal's.
        self.assertEqual([registry.get(key).default for key in (MAX_TURNS, MAX_TOOL_CALLS)], [None, None])
        turns, calls = (registry.get(key).profile_defaults['cli'] for key in (MAX_TURNS, MAX_TOOL_CALLS))
        self.assertEqual(rounds, 20)
        said = section('tool-calling.md', 'Rounds of Tureen\'s tools in a chat')
        self.assertIn('tools twenty times in one turn', said)
        self.assertIn(f'**Stopped after {rounds} rounds of tool calls.**', said)
        self.assertIn(f'`limits.max_turns`, which is {turns} for a command unless changed', page('command-line.md'))
        self.assertIn(f'its limit of turns: {turns}. Allow {turns} more?', section('agents.md', 'Limits'))
        said = section('data-and-upgrades.md', 'Database upgrades')
        for key, now, before in ((MAX_TURNS, turns, 12), (MAX_TOOL_CALLS, calls, 20)):
            self.assertRegex(said, rf'\*\*{registry.get(key).label()}:\*\* no limit in the window, was {before}\. '
                                   rf'From a terminal .*\b{now}\b')
        for key, now, before in (('limits.parallel_tool_calls', at_once, 2), (CHAT_TOOL_ROUNDS, rounds, 8)):
            self.assertIn(f'**{registry.get(key).label()}:** {now}, was {before}.', said)
        self.assertIn(f'still {registry.get(MAX_TOOL_CALLS).profile_defaults["mcp"]}.', said)

    def test_the_result_table_is_what_the_function_gives_for_each_context(self):
        said = section('agents.md', 'Limits')
        rows = tables(said)[1]
        windows = {'8,192 tokens': 8192, '32,768 tokens': 32768, '131,072 tokens': 131072,
                   '262,144 tokens and more': 262144,
                   f'{DEFAULT_ASSUMED_CONTEXT:,} tokens, assumed': DEFAULT_ASSUMED_CONTEXT, 'Not known': None}
        self.assertEqual([row[0] for row in rows], list(windows))
        for row in rows:
            tokens = contexts.result_tokens(None, None, windows[row[0]])
            size = contexts.RESULT_BYTES_PER_TOKEN * tokens
            with self.subTest(context=row[0]):
                self.assertEqual(row[1], f'{tokens:,} tokens, {size / 1024:g} KiB')
        self.assertEqual(contexts.result_tokens(None, None, 4 * 262144), contexts.result_tokens(None, None, 262144))
        self.assertIn(f'an eighth and {contexts.AUTO_RESULT:,} tokens while both are empty', said)
        assumed = f'{DEFAULT_ASSUMED_CONTEXT:,} tokens, or what **Assumed Context Size (tokens)** says'
        self.assertIn(assumed, said)
        self.assertIn(f'the assumed context gives it: {DEFAULT_ASSUMED_CONTEXT // 4:,} with', said)
        self.assertIn(f'it is {contexts.UNKNOWN_RESULT:,} tokens, or the maximum where that is lower; it is never '
                      f'under {contexts.RESULT_FLOOR}', said)
        self.assertEqual(contexts.RESULT_BYTES_PER_TOKEN, 4)
        self.assertIn('A token is counted as four bytes.', said)

    def test_an_openai_host_s_models_take_the_type_s_figures_and_a_newer_one_the_default(self):
        """WP-291: the pages give the OpenAI type's figures and its default as its table holds them."""
        context, most = openai_platform.DEFAULT_LIMITS
        self.assertIn(f'a model newer than them a default of {context:,} tokens (see [Hosts and providers]'
                      f'(hosts-and-providers.md#openai))', section('agents.md', 'Limits'))
        said = section('hosts-and-providers.md', 'OpenAI')
        self.assertIn(f'takes {context:,} tokens of context and {most:,} of reply', said)
        for model, words in (('gpt-6.2-sol', '1,050,000 tokens for most models'), ('gpt-5.4-mini', '400,000 for'),
                             ('gpt-5.4', '128,000 tokens of reply for each')):
            with self.subTest(model=model):
                self.assertIn(words, said)
        self.assertEqual(openai_platform.LIMITS['gpt-6.2-sol'], (1050000, 128000))
        self.assertEqual(openai_platform.LIMITS['gpt-5.4-mini'], (400000, 128000))
        self.assertIn('openai', anchors(DOCS / 'hosts-and-providers.md'))

    def test_the_connection_a_plan_s_run_keeps_has_the_source_s_figures(self):
        """WP-408: how long it rests and lasts, how many rest, its signal and its line in the log."""
        within, after, age = (seconds // 60 for seconds in (
            chatgpt_lines.RUN_REST_SECONDS, chatgpt_lines.KEPT_REST_SECONDS, chatgpt_lines.RENEW_SECONDS))
        numbers = {8: 'eight'}
        said = section('hosts-and-providers.md', 'The connection a run keeps open')
        for words in (f'up to {within} minutes', f'{after} minutes more', f'{age} minutes old',
                      f'At most {numbers[chatgpt_lines.RESTING]} stay open',
                      f'up to {chatgpt_lines.OPEN_SECONDS} seconds'):
            with self.subTest(words=words):
                self.assertIn(words, said)
        line = SimpleNamespace(task='…', key=SimpleNamespace(agent=None), cancel=Mock(),
                               socket=SimpleNamespace(age=chatgpt_lines.RUN_REST_SECONDS, sent=6))
        with self.assertLogs(chatgpt_lines.log, 'INFO') as told:
            chatgpt_lines.Lines()._close(line, chatgpt_reasons.RESTED)
        self.assertIn(f'`{told.records[0].getMessage()}`', said)
        notice = section('hosts-and-providers.md', 'ChatGPT privacy notice')
        for words in (f'up to {within} minutes at a time', f'up to {after} minutes after',
                      f'every {sockets.KEEPALIVE_SECONDS} seconds', '(#the-connection-a-run-keeps-open)'):
            with self.subTest(notice=words):
                self.assertIn(words, notice)
        cost = section('agents.md', 'Cost and context')
        for words in (f'more than {within} minutes within a run', f'more than {after} minutes between two runs',
                      f'within {after} minutes', '(hosts-and-providers.md#the-connection-a-run-keeps-open)',
                      '(hosts-and-providers.md#when-tureen-asks-before-using-the-plan)', '**Ask before each use**'):
            with self.subTest(cost=words):
                self.assertIn(words, cost)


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
